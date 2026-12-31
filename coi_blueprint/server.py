"""极小的本地 HTTP 工作台。

它只负责把 JSON 请求转发给与 CLI 相同的核心函数，便于在 WSL 中
通过浏览器做离线验证。没有外部依赖，也不保存用户数据。
"""

from __future__ import annotations

import argparse
import json
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .cli import _jsonable

WEB = Path(__file__).with_name("web")
ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/app.css": ("app.css", "text/css"),
    "/NOTICE.txt": ("NOTICE.txt", "text/plain"),
}


def _run_plan(payload: dict[str, Any]) -> Any:
    from .production import plan_from_dict

    return plan_from_dict(payload)


def _catalog(use_game_data: bool = False) -> dict[str, Any]:
    """返回前端可用的物料目录，真实规则包需要显式选择。"""

    if not use_game_data:
        sample_path = Path(__file__).with_name("minimal_request.json")
        sample = json.loads(sample_path.read_text(encoding="utf-8"))
        return {
            "mode": "synthetic",
            "rule_package": "synthetic",
            "products": [{"id": key, "name": {"A": "甲材料", "B": "乙材料"}.get(key, key)}
                         for key in sorted(set(sample.get("targets", {})))],
            "machines": sample.get("rules", {}).get("machines", []),
            "recipes": [
                {
                    **recipe,
                    "name": recipe.get("name") or recipe.get("id"),
                    "primary_output": max(recipe.get("outputs", {}), key=recipe.get("outputs", {}).get)
                    if recipe.get("outputs") else None,
                }
                for recipe in sample.get("rules", {}).get("recipes", [])
            ],
            "technology": {"available": True, "tier_options": []},
            "defaults": {
                "targets": [{"id": key, "rate": str(rate)} for key, rate in sample["targets"].items()],
                "supply": [],
            },
            "request": {"rules": sample["rules"], "progress": sample["progress"]},
        }
    from .game_data import icon_files, load_rule_package
    from .localization import machine_name, product_name

    package = load_rule_package()

    icons = icon_files(package)
    products = [
        {
            "id": product_id,
            "name": product_name(product_id, name),
            **({"icon": f"/icons/products/{icons['products'][product_id]}"}
               if product_id in icons["products"] else {}),
        }
        for product_id, name in package.product_names.items()
    ]
    machines = [
        {
            **machine,
            "name": machine_name(machine["id"], machine["name"]),
            **({"icon": f"/icons/machines/{icons['machines'][machine['id']]}"}
               if machine["id"] in icons["machines"] else {}),
        }
        for machine in package.machines
    ]
    machine_by_id = {machine["id"]: machine for machine in machines}
    recipes = []
    for recipe in package.recipes:
        machine = machine_by_id.get(recipe["machine"], {})
        outputs = recipe.get("outputs", {})
        primary_output = max(outputs, key=outputs.get) if outputs else None
        output_name = product_name(primary_output, primary_output) if primary_output else "无产物"
        machine_label = machine.get("name", recipe["machine"])
        recipes.append({
            "id": recipe["id"],
            "name": f"{output_name} · {machine_label}",
            "machine": recipe["machine"],
            "inputs": recipe.get("inputs", {}),
            "outputs": outputs,
            "tier": recipe.get("tier"),
            "rate_source": recipe.get("rate_source"),
            "power": recipe.get("power"),
            "primary_output": primary_output,
        })
    target_id = next((key for key in package.product_names if key == "Product_Cement"), products[0]["id"])
    limestone = "Product_Limestone" if "Product_Limestone" in package.product_names else None
    coal = "Product_Coal" if "Product_Coal" in package.product_names else None
    supply = []
    if limestone:
        supply.append({"id": limestone, "rate": "9"})
    if coal:
        supply.append({"id": coal, "rate": "1.5"})
    target_rate = "3"
    if {"Product_Bread", "Product_Wheat"} <= package.product_names.keys():
        target_id, target_rate = "Product_Bread", "24"
        supply = [{"id": "Product_Wheat", "rate": "16"}]
    from .prototypes import research_available

    snapshot = package.prototype_snapshot
    available = research_available(snapshot)
    return {
        "mode": "community_export",
        "version": {
            "game_version": snapshot["game_version"] if snapshot else package.game_version,
            "game_display_version": snapshot.get("game_display_version") if snapshot else None,
            "steam_build": snapshot["steam_build"] if snapshot else None,
            "save_version": snapshot["save_version"] if snapshot else None,
            "library_version": snapshot["library_version"] if snapshot else None,
            "community_build_verified": False,
            "native_recipe_count": package.source.get("native_recipe_count", 0),
            "verified_on": "2026-12-31" if snapshot and snapshot["steam_build"] == "27648622" else None,
        },
        "rule_package": package.rule_package,
        "products": products,
        "machines": machines,
        "recipes": recipes,
        "technology": {
            "available": available,
            "nodes": [
                {key: node[key] for key in ("id", "parents", "initial", "any_parent")}
                for node in snapshot["research"]
            ] if available else [],
            "tier_options": list(package.tier_options),
            "tier_description": "机器阶段依据升级链和导出编号，与科技独立",
            "description": "仅核验机器和配方的静态直接解锁，未填进度时开放全目录"
                           if available else "缺少可用科技解锁图，仅可限制机器阶段",
        },
        "defaults": {"targets": [{"id": target_id, "rate": target_rate}], "supply": supply},
        "request": {"game_data": True, "progress": {"rule_package": package.rule_package}},
        "diagnostics": list(package.diagnostics),
    }


@lru_cache(maxsize=2)
def _icon_index(raw_dir: Path, modified: tuple[int, ...]) -> dict[str, frozenset[str]]:
    """同一版目录共用白名单，避免每张图片反复加载原型和研究树。"""
    from .game_data import icon_files, load_rule_package

    return {kind: frozenset(files.values()) for kind, files in icon_files(load_rule_package(raw_dir)).items()}


def _icon_path(kind: str, filename: str) -> tuple[Path, str] | None:
    """解析已登记的本地图标，拒绝任意本地路径。"""

    if kind not in {"products", "machines"} or not filename or Path(filename).name != filename:
        return None
    from .game_data import resolve_data_dir

    raw = resolve_data_dir().resolve()
    icon_root = (raw.parent if raw.name == "raw" else raw) / "icons"
    files = [raw / "products.json", raw / "machines_and_buildings.json",
             icon_root / "products", icon_root / "machines", icon_root / "manifest.json"]
    modified = tuple(path.stat().st_mtime_ns if path.exists() else 0 for path in files)
    if filename not in _icon_index(raw, modified).get(kind, ()):
        return None
    path = (icon_root / kind / filename).resolve()
    root = (icon_root / kind).resolve()
    if root not in path.parents or not path.is_file():
        return None
    content_type = {".png": "image/png", ".svg": "image/svg+xml", ".webp": "image/webp"}.get(
        path.suffix.casefold(), "application/octet-stream"
    )
    return path, content_type


def _run_validate(payload: dict[str, Any]) -> Any:
    from .geometry import validate_from_dict

    try:
        return validate_from_dict(payload)
    except (AttributeError, IndexError, OverflowError) as exc:
        raise ValueError("蓝图数据格式错误，请检查设备、端口和线路") from exc


def _run_repack(payload: dict[str, Any]) -> Any:
    from .game_data import load_rule_package
    from .repack import repack

    code = payload.get("blueprint_code")
    if not isinstance(code, str) or not code.strip():
        raise ValueError("请提供单张游戏蓝图码")
    snapshot = load_rule_package().prototype_snapshot
    if not snapshot:
        raise ValueError("整图压缩需要本地原版快照")
    return repack(code, snapshot)


def _run_generate(payload: dict[str, Any]) -> Any:
    from .layout import generate_from_dict

    return generate_from_dict(payload)


class Handler(BaseHTTPRequestHandler):
    server_version = "coi-blueprint/0.1"

    def handle(self) -> None:
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # 编辑参数或关闭工作台时浏览器会主动取消仍在等待的请求。
            return

    def _send(self, status: int, value: Any, content_type: str = "application/json") -> None:
        body = value if isinstance(value, bytes) else (
            value.encode("utf-8") if isinstance(value, str) else
            json.dumps(_jsonable(value), ensure_ascii=False, indent=2).encode("utf-8")
        )
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        path = parsed.path
        if path == "/health":
            self._send(200, {"status": "ok", "service": "coi-blueprint", "version": "0.1.0"})
            return
        if path == "/catalog":
            try:
                use_game_data = parse_qs(parsed.query).get("data") == ["coi"]
                self._send(200, _catalog(use_game_data))
            except (ValueError, OSError, ImportError) as exc:
                self._send(400, {"valid": False, "error": str(exc)})
            return
        if path.startswith("/icons/"):
            parts = path.split("/")
            if len(parts) == 4:
                try:
                    resolved = _icon_path(parts[2], unquote(parts[3]))
                except (ValueError, OSError, ImportError):
                    resolved = None
                if resolved is not None:
                    file_path, content_type = resolved
                    self._send(200, file_path.read_bytes(), content_type)
                    return
            self._send(404, {"error": "未找到图标"})
            return
        if path not in ASSETS:
            self._send(404, {"error": "未找到资源"})
            return
        name, content_type = ASSETS[path]
        self._send(200, (WEB / name).read_bytes(), content_type)

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path not in {"/plan", "/generate", "/validate", "/repack"}:
            self._send(404, {"error": "未找到接口"})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0:
                raise ValueError("请提供 JSON 请求数据")
            if size > 4 * 1024 * 1024:
                raise ValueError("请求超过 4 MiB 限制")
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise ValueError("请求必须是 JSON 对象")
            if path == "/plan":
                result = _run_plan(payload)
            elif path == "/generate":
                result = _run_generate(payload)
            elif path == "/repack":
                result = _run_repack(payload)
            else:
                result = _run_validate(payload)
            self._send(200, result)
        except (ValueError, TypeError, KeyError, ImportError) as exc:
            self._send(400, {"valid": False, "error": str(exc)})

    def log_message(self, format: str, *args: Any) -> None:
        # 保持 CLI/测试输出干净，调用者可自行配置反向代理日志。
        return


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="启动本地离线 COI 规划工作台")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="启动后在默认浏览器打开 COI 工作台")
    args = parser.parse_args(argv)
    try:
        server = ThreadingHTTPServer((args.host, args.port), Handler)
    except OSError:
        if not args.open or args.host != "127.0.0.1":
            raise
        from urllib.request import urlopen
        import webbrowser

        url = f"http://127.0.0.1:{args.port}"
        try:
            with urlopen(url + "/health", timeout=1) as response:
                if json.load(response).get("service") == "coi-blueprint":
                    webbrowser.open(url + "/?data=coi")
                    return 0
        except (OSError, ValueError, AttributeError):
            pass
        server = ThreadingHTTPServer((args.host, 0), Handler)
    url = f"http://{args.host}:{server.server_port}/"
    if args.open:
        import webbrowser

        url += "?data=coi"
        webbrowser.open(url)
    print(url, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
