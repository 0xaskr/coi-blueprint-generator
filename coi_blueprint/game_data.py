"""读取版本化的 Captain of Industry 规则导出。

游戏导出的 JSON 不是项目内部的规划请求格式。这个模块只做确定性的
边界转换，并保留原始产品 ID、显示名和导出版本。原始文件放在被 git
忽略的 ``local-data/`` 下，避免把第三方导出或个人游戏文件提交到仓库。

原型快照可提供独立的版本证据、静态科技、几何数据及机器配方的实际周期和数量。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .localization import product_name
from .prototypes import research_available, validate_snapshot


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_ROOT = ROOT / "local-data" / "coi"
DATA_DIR_ENV = "COI_DATA_DIR"
_RAW_FILES = ("products.json", "machines_and_buildings.json")


class GameDataError(ValueError):
    """规则包缺失、格式错误或版本不一致。"""


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise GameDataError(f"缺少游戏规则文件: {path}") from exc
    except json.JSONDecodeError as exc:
        raise GameDataError(f"游戏规则文件 JSON 格式错误 {path}:{exc.lineno}:{exc.colno}: {exc.msg}") from exc
    if not isinstance(value, Mapping):
        raise GameDataError(f"游戏规则文件必须是 JSON 对象: {path}")
    return dict(value)


def _version_key(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", value)) or (0,)


def resolve_data_dir(path: str | os.PathLike[str] | None = None) -> Path:
    """解析 raw 目录、版本目录或 ``local-data/coi`` 根目录。"""

    requested = path or os.environ.get(DATA_DIR_ENV)
    candidate = Path(requested).expanduser() if requested else DEFAULT_DATA_ROOT
    if not candidate.exists():
        raise GameDataError(
            f"找不到 COI 规则包: {candidate}。请设置 {DATA_DIR_ENV}，或运行 tools/fetch_coi_data.py"
        )

    if all((candidate / name).is_file() for name in _RAW_FILES):
        return candidate
    raw = candidate / "raw"
    if all((raw / name).is_file() for name in _RAW_FILES):
        return raw

    versions = [
        child for child in candidate.iterdir()
        if child.is_dir() and all((child / "raw" / name).is_file() for name in _RAW_FILES)
    ]
    if versions:
        return (max(versions, key=lambda item: _version_key(item.name)) / "raw").resolve()
    raise GameDataError(
        f"目录中没有 {', '.join(_RAW_FILES)}: {candidate}。"
    )


def _slug_product(name: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", name)
    if not words:
        return "Product_Unknown"
    return "Product_" + "".join(word[:1].upper() + word[1:] for word in words)


def _product_ids(products: list[Mapping[str, Any]]) -> tuple[dict[str, str], dict[str, str]]:
    by_name: dict[str, str] = {}
    labels: dict[str, str] = {}
    for product in products:
        product_id = str(product.get("id", "")).strip()
        name = str(product.get("name", "")).strip()
        if not product_id or not name:
            continue
        by_name[name] = product_id
        by_name[product_id] = product_id
        labels[product_id] = name
    return by_name, labels


def _resolve_product(name: Any, by_name: Mapping[str, str], labels: dict[str, str], missing: set[str]) -> str:
    text = str(name).strip()
    if text in by_name:
        return by_name[text]
    product_id = _slug_product(text)
    missing.add(text)
    labels.setdefault(product_id, text)
    return product_id


def _rates(
    values: Any,
    by_name: Mapping[str, str],
    labels: dict[str, str],
    missing: set[str],
) -> dict[str, float]:
    if not isinstance(values, list):
        raise GameDataError("机器配方的 inputs/outputs 必须是数组")
    result: dict[str, float] = {}
    for row in values:
        if not isinstance(row, Mapping) or "name" not in row:
            raise GameDataError("机器配方的物料项必须包含 name")
        product = _resolve_product(row["name"], by_name, labels, missing)
        try:
            quantity = float(row.get("quantity", 0))
        except (TypeError, ValueError) as exc:
            raise GameDataError(f"物料 {row['name']} 的数量不是数字") from exc
        if quantity < 0:
            raise GameDataError(f"物料 {row['name']} 的数量不能为负数")
        if quantity:
            result[product] = result.get(product, 0.0) + quantity
    return result


@dataclass(frozen=True)
class RulePackage:
    """转换后的规则包，同时保留可供 UI 或诊断使用的目录信息。"""

    data_dir: Path
    game_version: str
    machines: list[dict[str, Any]]
    recipes: list[dict[str, Any]]
    product_names: dict[str, str]
    missing_products: tuple[str, ...]
    diagnostics: tuple[str, ...]
    source: dict[str, Any]
    product_icon_keys: dict[str, str]
    machine_icon_keys: dict[str, str]
    external_materials: tuple[str, ...] = ()
    tier_options: tuple[int, ...] = ()
    product_shapes: dict[str, str] | None = None

    prototype_snapshot: dict[str, Any] | None = None

    @property
    def rule_package(self) -> str:
        return f"coi-{self.game_version}"

    def rules(self) -> dict[str, Any]:
        return {
            "prototype_snapshot": self.prototype_snapshot,
            "rule_package": self.rule_package,
            "machines": self.machines,
            "recipes": self.recipes,
            "product_names": self.product_names,
            "product_shapes": self.product_shapes or {},
            "game_version": self.game_version,
            "source": self.source,
            "external_materials": list(self.external_materials),
        }


def _machine_tiers(machines: list[Mapping[str, Any]]) -> dict[str, int]:
    """根据导出中的 next_tier 链推导阶段编号。

    这不是游戏科技树。它只给界面和规划器提供一个可复现的机器升级链
    上限，真实解锁条件仍需同版本存档或游戏内数据核对。
    """

    ids = {str(machine.get("id", "")).strip() for machine in machines}
    previous: dict[str, str] = {}
    for machine in machines:
        machine_id = str(machine.get("id", "")).strip()
        next_tier = str(machine.get("next_tier", "") or "").strip()
        if machine_id and next_tier in ids and next_tier not in previous:
            previous[next_tier] = machine_id

    tiers: dict[str, int] = {}

    def visit(machine_id: str, path: set[str] | None = None) -> int:
        if machine_id in tiers:
            return tiers[machine_id]
        path = set() if path is None else path
        if machine_id in path:
            # 导出若出现环，保守地把环内机器当作同一阶段。
            return 1
        path.add(machine_id)
        parent = previous.get(machine_id)
        if parent:
            tier = visit(parent, path) + 1
        else:
            suffix = re.search(r"T(\d+)$", machine_id)
            tier = max(1, int(suffix.group(1))) if suffix else 1
        tiers[machine_id] = tier
        return tier

    for machine_id in ids:
        visit(machine_id)
    return tiers


def _icon_key(value: Any, fallback: str) -> str:
    """取原始导出中的图标文件名，保留资源名称而不猜测游戏内部路径。"""

    text = str(value or "").strip()
    return Path(text).stem if text else fallback


def _find_icon_file(directory: Path, key: str) -> Path | None:
    """在本地图标目录中按大小写不敏感方式寻找一个文件。"""

    if not directory.is_dir() or not key:
        return None
    for suffix in (".png", ".svg", ".webp"):
        exact = directory / f"{key}{suffix}"
        if exact.is_file():
            return exact
    folded = key.casefold()
    for candidate in directory.iterdir():
        if candidate.is_file() and candidate.suffix.casefold() in {".png", ".svg", ".webp"}:
            if candidate.stem.casefold() == folded:
                return candidate
    return None


def icon_files(package: RulePackage) -> dict[str, dict[str, str]]:
    """返回规则包中可供 HTTP/UI 使用的图标文件名。

    图标与 raw 规则包同处一个版本目录下的 ``icons`` 子目录。函数只返回
    已由规则包 ID 映射到的文件，调用方不应把用户提供的任意路径暴露出去。
    """

    root = (package.data_dir.parent if package.data_dir.name == "raw" else package.data_dir) / "icons"
    result: dict[str, dict[str, str]] = {"products": {}, "machines": {}}
    for kind, keys in (("products", package.product_icon_keys), ("machines", package.machine_icon_keys)):
        directory = root / kind
        for item_id, key in keys.items():
            path = _find_icon_file(directory, key)
            if path is not None:
                result[kind][item_id] = path.name
    return result


def load_rule_package(path: str | os.PathLike[str] | None = None) -> RulePackage:
    """从 raw 导出构造规划器使用的机器和配方规则。"""

    data_dir = resolve_data_dir(path)
    products_file = _read_json(data_dir / "products.json")
    machines_file = _read_json(data_dir / "machines_and_buildings.json")
    products = products_file.get("products")
    machines_raw = machines_file.get("machines_and_buildings")
    if not isinstance(products, list) or not isinstance(machines_raw, list):
        raise GameDataError("products.json 或 machines_and_buildings.json 缺少数组字段")

    versions = {
        str(value.get("game_version"))
        for value in (products_file, machines_file)
        if value.get("game_version")
    }
    if len(versions) > 1:
        raise GameDataError(f"规则文件版本不一致: {', '.join(sorted(versions))}")
    game_version = next(iter(versions), "unknown")
    by_name, labels = _product_ids(products)
    product_icon_keys = {
        str(product.get("id")): _icon_key(product.get("icon_path"), str(product.get("icon", "")))
        for product in products
        if isinstance(product, Mapping) and str(product.get("id", "")).strip()
    }
    shape_by_type = {
        "CountableProductProto": "FlatConveyor",
        "LooseProductProto": "LooseMaterialConveyor",
        "FluidProductProto": "Pipe",
        "MoltenProductProto": "MoltenMetalChannel",
    }
    missing: set[str] = set()
    diagnostics: list[str] = []
    source: dict[str, Any] = {"path": str(data_dir)}
    root = data_dir.parent if data_dir.name == "raw" else data_dir
    manifest = root / "manifest.json"
    raw_manifest = {}
    if manifest.is_file():
        try:
            raw_manifest = _read_json(manifest)
            source.update(raw_manifest.get("source", {}))
            source["status"] = raw_manifest.get("status")
        except GameDataError as exc:
            diagnostics.append(str(exc))

    path_snapshot = root / "prototypes.json"
    snapshot = None
    if path_snapshot.exists():
        try:
            snapshot = _read_json(path_snapshot)
            validate_snapshot(snapshot, {"game_version": game_version}, products_file,
                              machines_file, raw_manifest, source)
        except (ValueError, OSError) as exc:
            raise GameDataError(f"prototypes.json 无效，{exc}") from exc

    native_products = snapshot.get("products", {}) if snapshot else {}
    product_rules = {
        str(product["id"]): native_products.get(str(product["id"]), product)
        for product in products if str(product.get("id", "")).strip()
    }
    product_shapes = {
        key: shape_by_type[product["type"]]
        for key, product in product_rules.items() if product.get("type") in shape_by_type
    }
    machine_tiers = _machine_tiers(machines_raw)

    recipe_counts: dict[str, int] = {}
    for machine in machines_raw:
        if not isinstance(machine, Mapping):
            continue
        for recipe in machine.get("recipes", []):
            if isinstance(recipe, Mapping):
                recipe_id = str(recipe.get("id") or recipe.get("name") or "recipe")
                recipe_counts[recipe_id] = recipe_counts.get(recipe_id, 0) + 1

    machines: list[dict[str, Any]] = []
    recipes: list[dict[str, Any]] = []
    machine_icon_keys: dict[str, str] = {}
    skipped_no_output = 0
    missing_footprints = 0
    native_count = 0
    dynamic_outputs: set[str] = set()
    for raw_machine in machines_raw:
        if not isinstance(raw_machine, Mapping):
            raise GameDataError("machines_and_buildings 的每项必须是对象")
        machine_id = str(raw_machine.get("id", "")).strip()
        if not machine_id:
            raise GameDataError("机器缺少 id")
        native = snapshot["machines"].get(machine_id) if snapshot else None
        machine_icon_keys[machine_id] = _icon_key(raw_machine.get("icon_path"), machine_id)
        footprint = raw_machine.get("footprint")
        if isinstance(footprint, (list, tuple)) and len(footprint) >= 2:
            width, length = int(footprint[0]), int(footprint[1])
        else:
            width, length = 1, 1
            missing_footprints += 1
        machines.append({
            "id": machine_id,
            "name": raw_machine.get("name") or machine_id,
            "width": max(1, width),
            "length": max(1, length),
            "power": max(0.0, float(raw_machine.get("electricity_consumed", 0) or 0)),
            "source_category": raw_machine.get("category", ""),
            "tier": machine_tiers.get(machine_id),
        })
        for raw_recipe in raw_machine.get("recipes", []):
            if not isinstance(raw_recipe, Mapping):
                raise GameDataError(f"机器 {machine_id} 的配方必须是对象")
            raw_id = str(raw_recipe.get("id") or raw_recipe.get("name") or "recipe")
            recipe_id = f"{raw_id}@{machine_id}" if recipe_counts.get(raw_id, 0) > 1 else raw_id
            cycle = native["recipes"].get(raw_id, {}).get("cycle") if native else None
            if cycle is not None:
                duration = cycle["seconds"]
                inputs = dict(cycle["inputs"])
                outputs = {key: qty for key, qty in cycle["outputs"].items() if qty}
                dynamic_outputs.update(cycle["outputs"].keys() - outputs.keys())
                unknown = (inputs.keys() | outputs.keys()) - labels.keys()
                if unknown:
                    raise GameDataError(f"原版配方 {recipe_id} 引用了未知物料 {sorted(unknown)}")
            else:
                duration = float(raw_recipe.get("duration", 0) or 0)
                if duration < 0:
                    raise GameDataError(f"配方 {raw_id} 的 duration 不能为负数")
                inputs = _rates(raw_recipe.get("inputs", []), by_name, labels, missing)
                outputs = _rates(raw_recipe.get("outputs", []), by_name, labels, missing)
            if not outputs:
                skipped_no_output += 1
                continue
            if cycle is not None:
                native_count += 1
            recipes.append({
                "id": recipe_id,
                "name": raw_recipe.get("name") or raw_id,
                "machine": machine_id,
                # 社区包的零时长虚拟配方按每分钟的固定数量读取。
                "cycle_seconds": duration or 60.0,
                "per_minute": duration == 0,
                "rate_source": "prototype_snapshot" if cycle is not None else "community_export",
                **({"power": cycle["power_kw"]} if cycle is not None else {}),
                "inputs": inputs,
                "outputs": outputs,
                "source_recipe_id": raw_id,
                "tier": machine_tiers.get(machine_id),
            })

    if skipped_no_output:
        diagnostics.append(f"数据提示：{skipped_no_output} 个无固定产物的导出配方未纳入规划")
    if dynamic_outputs:
        diagnostics.append("原版中运行时决定的产量未计入固定产出：" + ", ".join(sorted(dynamic_outputs)))

    if missing:
        diagnostics.append(
            "数据提示：导出引用了未出现在 products.json 的物料，已按稳定生成 ID 保留: "
            + ", ".join(product_name(_slug_product(name), name) for name in sorted(missing))
        )
    if missing_footprints:
        diagnostics.append(f"数据提示：{missing_footprints} 台机器缺少 footprint，暂使用 1×1")
    diagnostics.append("机器阶段依据升级链和导出编号，与科技进度独立")

    input_materials = {
        material for recipe in recipes for material in recipe.get("inputs", {})
    }
    positive_outputs = {
        material for recipe in recipes for material, rate in recipe.get("outputs", {}).items()
        if float(rate) > 0
    }
    recyclable_materials = {key for key, product in product_rules.items() if product.get("is_recyclable")}
    external_materials = tuple(sorted((input_materials - positive_outputs) | recyclable_materials))
    tier_options = tuple(sorted(set(machine_tiers.values())))

    source["native_recipe_count"] = native_count
    if snapshot:
        covered = sum(m["id"] in snapshot["machines"] for m in machines)
        diagnostics.append(
            f"原型快照 {snapshot['game_version']}，Steam Build {snapshot['steam_build']}，"
            f"匹配 {covered}/{len(machines)} 台机器，{len(snapshot['transports'])} 种运输原型，"
            f"{len(snapshot['research'])} 个研究节点。"
            f"{native_count}/{len(recipes)} 条规划配方使用原版周期、产消量和功率，"
            "其余使用社区导出，社区包构建未核验"
        )
        if snapshot.get("gaps"):
            diagnostics.append(f"原型快照记录了 {len(snapshot['gaps'])} 项导出缺口")
    else:
        diagnostics.append("缺少原型快照，端口、朝向和碰撞规则未核验")
    if not snapshot or snapshot["save_version"] is None:
        diagnostics.append("蓝图存档版本未核验")
    diagnostics.append("科技仅覆盖静态直接解锁的机器和配方" if research_available(snapshot)
                       else "缺少可用科技解锁图，无法核验玩家进度")

    return RulePackage(
        prototype_snapshot=snapshot,
        data_dir=data_dir,
        game_version=game_version,
        machines=machines,
        recipes=recipes,
        product_names=dict(sorted(labels.items())),
        missing_products=tuple(sorted(missing)),
        diagnostics=tuple(diagnostics),
        source=source,
        product_icon_keys=product_icon_keys,
        machine_icon_keys=machine_icon_keys,
        product_shapes=product_shapes,
        external_materials=external_materials,
        tier_options=tier_options,
    )


def _resolve_materials(value: Any, package: RulePackage, field: str) -> dict[str, float]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise GameDataError(f"{field} 必须是对象")
    name_to_id = {name: product_id for product_id, name in package.product_names.items()}
    name_to_id.update({product_id: product_id for product_id in package.product_names})
    result: dict[str, float] = {}
    for material, amount in value.items():
        key = str(material)
        key = name_to_id.get(key, key if key.startswith("Product_") else _slug_product(key))
        result[key] = amount
    return result


def request_with_game_data(value: Mapping[str, Any]) -> dict[str, Any]:
    """将请求中的 ``game_data``/``data_dir`` 展开成标准规划请求。"""

    if not isinstance(value, Mapping):
        raise GameDataError("规划请求必须是 JSON 对象")
    raw_path = value.get("data_dir")
    game_data = value.get("game_data")
    if not raw_path and not game_data:
        return dict(value)
    if isinstance(game_data, Mapping):
        raw_path = game_data.get("data_dir", raw_path)
    elif isinstance(game_data, (str, os.PathLike)) and not raw_path:
        raw_path = game_data
    package = load_rule_package(raw_path if isinstance(raw_path, (str, os.PathLike)) else None)
    request = dict(value)
    request["rules"] = package.rules()
    request.pop("data_dir", None)
    request.pop("game_data", None)
    request["targets"] = _resolve_materials(request.get("targets", {}), package, "targets")
    request["external_supply"] = _resolve_materials(
        request.get("external_supply", request.get("external", {})), package, "external_supply"
    )
    auto_external = request.get("auto_external_materials", [])
    if not isinstance(auto_external, (list, tuple, set, frozenset)):
        raise GameDataError("auto_external_materials 必须是数组")
    auto_external_ids = set(package.external_materials)
    auto_external_ids.update(
        _resolve_materials({str(material): 1 for material in auto_external}, package, "auto_external_materials")
    )
    request["auto_external_materials"] = sorted(auto_external_ids)
    locked_raw = request.get("locked_recipes", {})
    if isinstance(locked_raw, Mapping):
        request["locked_recipes"] = {
            next(iter(_resolve_materials({str(material): 1}, package, "locked_recipes"))): str(recipe)
            for material, recipe in locked_raw.items()
        }
    if isinstance(request.get("external"), Mapping):
        request.pop("external", None)
    if not isinstance(request.get("progress", {}), Mapping):
        raise GameDataError("progress 必须是对象")
    progress = dict(request.get("progress", {}))
    if progress.get("rule_package", package.rule_package) != package.rule_package:
        raise GameDataError("progress.rule_package 与请求规则包不一致")
    progress.setdefault("rule_package", package.rule_package)
    progress.setdefault("source", "community_export")
    request["progress"] = progress
    request["_game_data_diagnostics"] = list(package.diagnostics)
    request["_product_names"] = package.product_names
    request["_product_shapes"] = package.product_shapes
    request["_game_version"] = package.game_version
    request["_blueprint_save"] = package.prototype_snapshot["save_version"] if package.prototype_snapshot else None
    return request
