"""确定性的离线生产平衡器。

规则通过 JSON 传入，实物统一为每分钟，电力按 kW。配方的 ``inputs`` 和 ``outputs``
在 ``cycle_seconds`` 周期内给出时，模块会自动换算到每分钟。求解器针对
首版的合成规则采用需求展开，机器数量向上取整并保留利用率，适合小型
生产线和回归用例。未知规则、循环依赖和缺少上游配方都会以诊断返回。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import ceil, isfinite
from typing import Any, Mapping

from .prototypes import locked_prototypes, validate_snapshot

EPSILON = 1e-9
ELECTRICITY = "Product_Virtual_Electricity"


def _number(value: Any, name: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须是数字") from exc
    if not isfinite(result) or result < 0:
        raise ValueError(f"{name} 必须是非负有限数字")
    return result



def _rates(
    value: Any,
    name: str,
    factor: float = 1.0,
    *,
    keep_zero: bool = False,
) -> dict[str, float]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} 必须是对象")
    result: dict[str, float] = {}
    for material, amount in value.items():
        material = str(material)
        # 原版发电机显示的是额定 kW，只有燃料和副产物需要按工作周期折算。
        rate = _number(amount, f"{name}.{material}") * (1 if material == ELECTRICITY else factor)
        if rate > EPSILON or (keep_zero and rate == 0):
            result[material] = rate
    return result


@dataclass(frozen=True)
class MachineRule:
    id: str
    tech: str | None = None
    name: str | None = None
    power: float = 0.0
    width: int = 1
    length: int = 1
    tier: int | None = None


@dataclass(frozen=True)
class Recipe:
    id: str
    machine: str
    inputs: dict[str, float]
    outputs: dict[str, float]
    tech: str | None = None
    cycle_seconds: float = 60.0
    tier: int | None = None
    source_recipe_id: str | None = None
    power: float | None = None

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "Recipe":
        recipe_id = str(value.get("id", value.get("name", "recipe")))
        machine = str(value.get("machine", value.get("machine_id", "")))
        if not machine:
            raise ValueError(f"配方 {recipe_id} 缺少 machine")
        cycle = _number(value.get("cycle_seconds", value.get("cycle", 60)), f"配方 {recipe_id}.cycle_seconds")
        if cycle <= EPSILON:
            raise ValueError(f"配方 {recipe_id}.cycle_seconds 必须大于零")
        if value.get("per_minute", value.get("rates_per_minute", False)):
            factor = 1.0
        else:
            factor = 60.0 / cycle
        return cls(
            id=recipe_id,
            machine=machine,
            inputs=_rates(value.get("inputs", {}), f"配方 {recipe_id}.inputs", factor),
            outputs=_rates(value.get("outputs", {}), f"配方 {recipe_id}.outputs", factor),
            source_recipe_id=None if value.get("source_recipe_id") is None else str(value.get("source_recipe_id")),
            tech=None if value.get("tech") is None else str(value.get("tech")),
            cycle_seconds=cycle,
            power=None if value.get("power") is None else _number(value["power"], f"配方 {recipe_id}.power"),
            tier=None if value.get("tier") is None else int(value.get("tier")),
        )

    @property
    def primary_output(self) -> str | None:
        if not self.outputs:
            return None
        return max(self.outputs, key=lambda material: (self.outputs[material], material))


@dataclass(frozen=True)
class TechnologySnapshot:
    completed_tech: frozenset[str]
    rule_package: str | None = None
    source: str = "synthetic"

    def allows(self, tech: str | None) -> bool:
        return tech is None or tech in self.completed_tech or tech in {"base", "default"}


@dataclass
class PlanningRequest:
    machines: dict[str, MachineRule]
    recipes: list[Recipe]
    progress: TechnologySnapshot
    targets: dict[str, float]
    external_supply: dict[str, float] = field(default_factory=dict)
    auto_external_materials: set[str] = field(default_factory=set)
    disabled_recipes: set[str] = field(default_factory=set)
    locked_recipes: dict[str, str] = field(default_factory=dict)
    max_machine_tier: int | None = None
    preferences: dict[str, Any] = field(default_factory=dict)
    budget: dict[str, float] = field(default_factory=dict)
    budget_mode: str = "planning"
    data_diagnostics: list[str] = field(default_factory=list)
    product_shapes: dict[str, str] = field(default_factory=dict)
    game_version: str | None = None
    blueprint_save: int | None = None
    prototype_snapshot: dict[str, Any] | None = None
    locked_prototypes: set[str] | None = None
    # 厂界约束独立于可修改的搜索偏好。仅离线工序对照和无物料原型的合成测试允许裸端口。
    buffer_io: bool = True
    # 仅限离线复测作者的无仓管道边界。from_dict 不接受此字段，工作台始终按厂界规则建仓。
    comparison_pipes: frozenset[str] = field(default_factory=frozenset, init=False)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "PlanningRequest":
        if not isinstance(value, Mapping):
            raise ValueError("规划请求必须是 JSON 对象")
        if value.get("data_dir") or value.get("game_data"):
            try:
                from .game_data import request_with_game_data
                value = request_with_game_data(value)
            except (ImportError, OSError) as exc:
                raise ValueError(f"无法加载 COI 游戏规则包: {exc}") from exc
        data_diagnostics = [str(item) for item in value.get("_game_data_diagnostics", [])]
        rules = value.get("rules", {})
        if not isinstance(rules, Mapping):
            raise ValueError("rules 必须是对象")
        machines: dict[str, MachineRule] = {}
        for raw in rules.get("machines", []):
            if not isinstance(raw, Mapping):
                raise ValueError("rules.machines 的每项必须是对象")
            machine_id = str(raw.get("id", raw.get("name", "")))
            if not machine_id:
                raise ValueError("机器缺少 id")
            if machine_id in machines:
                raise ValueError(f"机器 ID 重复 {machine_id}")
            machines[machine_id] = MachineRule(
                id=machine_id,
                tech=None if raw.get("tech") is None else str(raw.get("tech")),
                name=None if raw.get("name") is None else str(raw.get("name")),
                power=_number(raw.get("power", 0), f"机器 {machine_id}.power"),
                width=int(raw.get("width", 1)), length=int(raw.get("length", 1)),
                tier=None if raw.get("tier") is None else int(raw.get("tier")),
            )
        recipes = [Recipe.from_dict(raw) for raw in rules.get("recipes", [])]
        if len({recipe.id for recipe in recipes}) != len(recipes):
            raise ValueError("规划配方 ID 重复")
        progress = value.get("progress", {})
        if not isinstance(progress, Mapping):
            raise ValueError("progress 必须是对象")
        completed = progress.get("completed_tech", progress.get("completed", []))
        if not isinstance(completed, (list, tuple, set, frozenset)):
            raise ValueError("progress.completed_tech 必须是数组")
        prototypes = rules.get("prototype_snapshot")
        version = value.get("_game_version", rules.get("game_version"))
        save = value.get("_blueprint_save", rules.get("blueprint_save"))
        if prototypes is not None:
            expected = {"game_version": version} if version is not None else {}
            if "steam_build" in value:
                expected["steam_build"] = value["steam_build"]
            validate_snapshot(prototypes, rules, expected)
            for recipe in recipes:
                bindings = prototypes["machines"].get(recipe.machine, {}).get("recipes", {})
                cycle = bindings.get(recipe.source_recipe_id or recipe.id, {}).get("cycle")
                if cycle is None:
                    continue
                factor = 60.0 / cycle["seconds"]
                if (recipe.cycle_seconds != cycle["seconds"] or recipe.power != cycle["power_kw"]
                        or recipe.inputs != _rates(cycle["inputs"], "cycle.inputs", factor)
                        or recipe.outputs != _rates(cycle["outputs"], "cycle.outputs", factor)):
                    raise ValueError(f"配方 {recipe.id} 的产消量、周期或功率与原版快照不一致")
            version = version or prototypes["game_version"]
            save = prototypes["save_version"]
        package = rules.get("rule_package", value.get("rule_package"))
        if package is None and prototypes is not None:
            package = f"coi-{version}"
        if package is not None and (progress.get("rule_package", package) != package
                                    or value.get("rule_package", package) != package):
            raise ValueError("progress.rule_package 与请求规则包不一致")
        restricted = None
        if prototypes is not None or (rules.get("rule_package") and "prototype_snapshot" in rules):
            if "completed_tech" in progress or "completed" in progress:
                if not all(isinstance(item, str) for item in completed):
                    raise ValueError("科技 ID 必须是字符串")
                if "completed_tech" in progress and "completed" in progress:
                    alias = progress["completed"]
                    if (not isinstance(alias, (list, tuple, set, frozenset))
                            or not all(isinstance(item, str) for item in alias)
                            or set(alias) != set(completed)):
                        raise ValueError("科技进度 completed 与 completed_tech 不一致")
                restricted = locked_prototypes(prototypes, frozenset(completed))
                data_diagnostics.append("按显式科技进度核验静态直接解锁，仅限制有关联的机器和配方")
            else:
                data_diagnostics.append("探索模式未核验玩家进度，科技不限制目录")
        snapshot = TechnologySnapshot(
            completed_tech=frozenset(str(item) for item in completed),
            rule_package=progress.get("rule_package", package),
            source=str(progress.get("source", "synthetic")),
        )
        targets = _rates(value.get("targets", {}), "targets")
        external = _rates(
            value.get("external_supply", value.get("external", {})),
            "external_supply",
            keep_zero=True,
        )
        preferences = dict(value.get("preferences", {})) if isinstance(value.get("preferences", {}), Mapping) else {}
        if restricted is not None and "belt_tier" not in preferences:
            preferences.setdefault("transport_tier", "auto")
        if type(preferences.get("buffer_io", True)) is not bool:
            raise ValueError("preferences.buffer_io 必须为布尔值")
        legacy_buffer = preferences.pop("buffer_io", None)
        buffer_io = legacy_buffer is True or (prototypes is not None and (
            "storages" in prototypes or "products" in prototypes or "_game_version" in value))
        if buffer_io and legacy_buffer is False:
            data_diagnostics.append("已忽略旧选项 buffer_io=false，进出厂实物必须经过兼容仓库")
        if "rectangle" in value and "rectangle" not in preferences:
            preferences["rectangle"] = value["rectangle"]
        iterations = value.get("layout_iterations", preferences.get("layout_iterations", 30_000 if prototypes else 3000))
        if type(iterations) is not int or iterations < 1:
            raise ValueError("layout_iterations 必须为正整数")
        preferences["layout_iterations"] = iterations
        disabled = {str(item) for item in value.get("disabled_recipes", [])}
        locked_raw = value.get("locked_recipes", {})
        locked = {str(material): str(recipe) for material, recipe in locked_raw.items()} if isinstance(locked_raw, Mapping) else {}
        auto_external_raw = value.get("auto_external_materials", [])
        if not isinstance(auto_external_raw, (list, tuple, set, frozenset)):
            raise ValueError("auto_external_materials 必须是数组")
        auto_external = {str(material) for material in auto_external_raw}
        max_tier_raw = value.get("max_machine_tier")
        if max_tier_raw in (None, "", "auto"):
            max_machine_tier = None
        else:
            try:
                max_machine_tier = int(max_tier_raw)
            except (TypeError, ValueError) as exc:
                raise ValueError("max_machine_tier 必须是正整数或 auto") from exc
            if max_machine_tier <= 0:
                raise ValueError("max_machine_tier 必须是正整数")
        budget_raw = value.get("budget", value.get("resources", {}))
        budget = (
            _rates(budget_raw, "budget", keep_zero=True)
            if isinstance(budget_raw, Mapping)
            else {}
        )
        budget_mode = str(value.get("budget_mode", preferences.get("budget_mode", "planning")))
        if budget_mode not in {"planning", "strict"}:
            raise ValueError("budget_mode 必须是 planning 或 strict")
        return cls(
            machines=machines,
            recipes=recipes,
            progress=snapshot,
            targets=targets,
            external_supply=external,
            auto_external_materials=auto_external,
            disabled_recipes=disabled,
            locked_recipes=locked,
            max_machine_tier=max_machine_tier,
            preferences=preferences,
            budget=budget,
            budget_mode=budget_mode,
            data_diagnostics=data_diagnostics,
            product_shapes={str(key): str(shape) for key, shape in (
                rules.get("product_shapes", value.get("_product_shapes", {}))
                if isinstance(rules.get("product_shapes", value.get("_product_shapes", {})), Mapping)
                else {}
            ).items()},
            game_version=str(version) if version is not None else None,
            blueprint_save=int(save) if save is not None else None,
            prototype_snapshot=prototypes,
            locked_prototypes=restricted,
            buffer_io=buffer_io,
        )


@dataclass
class ProductionPlan:
    feasible: bool
    total_machine_count: int
    machines_by_type: dict[str, int]
    recipe_runs: list[dict[str, Any]]
    gross_rates: dict[str, float]
    internal_flow: dict[str, float]
    external_inputs: dict[str, float]
    net_outputs: dict[str, float]
    shortfalls: dict[str, float]
    diagnostics: list[str]
    tech_snapshot: dict[str, Any]
    resource_usage: dict[str, float] = field(default_factory=dict)
    budget_shortfalls: dict[str, float] = field(default_factory=dict)
    budget_mode: str = "planning"

    def to_dict(self) -> dict[str, Any]:
        # 分支流量和总量分别舍入会制造未连接的余量。只在输出报表时限制小数位数。
        def rounded(rates):
            return {key: round(rate, 9) for key, rate in rates.items()}

        return {
            "valid": self.feasible,
            "feasible": self.feasible,
            "machine_count": self.total_machine_count,
            "total_machine_count": self.total_machine_count,
            "machines_by_type": self.machines_by_type,
            "recipe_runs": [dict(row, input_rates=rounded(row["input_rates"]),
                                 output_rates=rounded(row["output_rates"])) for row in self.recipe_runs],
            "gross_rates": rounded(self.gross_rates),
            "internal_flow": rounded(self.internal_flow),
            "external_inputs": rounded(self.external_inputs),
            "net_outputs": rounded(self.net_outputs),
            "shortfalls": rounded(self.shortfalls),
            "diagnostics": self.diagnostics,
            "tech_snapshot": self.tech_snapshot,
            "resource_usage": rounded(self.resource_usage),
            "budget_shortfalls": rounded(self.budget_shortfalls),
            "budget_mode": self.budget_mode,
        }


def _nonzero_rates(values: Mapping[str, float]) -> dict[str, float]:
    return {key: value for key, value in sorted(values.items()) if abs(value) > EPSILON}


def plan_production(request: PlanningRequest, *, _prefer_depth: bool = False,
                    minimum_counts: Mapping[str, int] | None = None) -> ProductionPlan:
    diagnostics: list[str] = list(request.data_diagnostics)
    missing_materials: set[str] = set()
    cycle_materials: set[str] = set()
    self_cycle_materials: set[str] = set()
    locked_unavailable: dict[str, str] = {}
    known_tech = {tech for tech in (machine.tech for machine in request.machines.values()) if tech}
    known_tech.update(recipe.tech for recipe in request.recipes if recipe.tech)
    if request.prototype_snapshot:
        known_tech.update(node["id"] for node in request.prototype_snapshot["research"])
    unknown_tech = sorted(set(request.progress.completed_tech) - known_tech - {"base", "default"})
    if unknown_tech:
        diagnostics.append(f"科技快照包含未识别 ID: {', '.join(unknown_tech)}")
    allowed: list[Recipe] = []
    filtered_for_tier = 0
    for recipe in request.recipes:
        machine = request.machines.get(recipe.machine)
        if machine is None:
            diagnostics.append(f"配方 {recipe.id} 引用未知设备 {recipe.machine}")
            continue
        if request.max_machine_tier is not None and (
            (machine.tier is not None and machine.tier > request.max_machine_tier)
            or (recipe.tier is not None and recipe.tier > request.max_machine_tier)
        ):
            filtered_for_tier += 1
            continue
        if request.locked_prototypes and (
            recipe.machine in request.locked_prototypes
            or (recipe.source_recipe_id or recipe.id) in request.locked_prototypes
        ):
            continue
        if not request.progress.allows(machine.tech) or not request.progress.allows(recipe.tech):
            continue
        if recipe.id in request.disabled_recipes:
            continue
        if not recipe.outputs:
            diagnostics.append(f"配方 {recipe.id} 没有产物")
            continue
        allowed.append(recipe)

    if request.max_machine_tier is not None:
        diagnostics.append(
            f"按机器阶段 {request.max_machine_tier} 过滤了 {filtered_for_tier} 个配方"
        )

    by_output: dict[str, list[Recipe]] = {}
    for recipe in allowed:
        for material in recipe.outputs:
            by_output.setdefault(material, []).append(recipe)

    def external_capacity(material: str) -> float:
        if material in request.external_supply:
            return request.external_supply[material]
        return float("inf") if material in request.auto_external_materials else 0.0

    # 回收料按原型识别。优先直接采集，避免为了取水展开高产的废水处理链。
    products = (request.prototype_snapshot or {}).get("products", {})
    for material, recipes in by_output.items():
        recipes.sort(key=lambda recipe: (
            sum(1 for m in recipe.inputs if products.get(m, {}).get("is_recyclable")),
            bool(recipe.inputs), -recipe.outputs[material],
            sum(recipe.inputs.values()), recipe.id,
        ))

    if _prefer_depth:
        # 外供可以让缺料的路线可行，但不能让某个中间品的工艺深度变成零。
        # 可达性考虑供料，深度只沿配方图从原料和采集工序计算。
        reachable = {m for m in request.external_supply.keys() | request.auto_external_materials
                     if external_capacity(m) > EPSILON}
        material_depth = {m: 0 for recipe in allowed for m in recipe.inputs if m not in by_output}
        depth_limit = len(allowed) + len(by_output) + 1
        for _ in range(depth_limit):
            changed = False
            for recipe in allowed:
                if any(input_material in recipe.outputs for input_material in recipe.inputs):
                    continue
                available = reachable.issuperset(recipe.inputs)
                recipe_depth = 1 + max((material_depth.get(m, depth_limit) for m in recipe.inputs), default=0)
                for output in recipe.outputs:
                    if request.locked_recipes.get(output) not in (None, recipe.id):
                        continue
                    if available and output not in reachable:
                        reachable.add(output)
                        changed = True
                    if recipe_depth < material_depth.get(output, depth_limit):
                        material_depth[output] = recipe_depth
                        changed = True
            if not changed:
                break

        for recipes in by_output.values():
            recipes.sort(key=lambda recipe: (
                not reachable.issuperset(recipe.inputs),
                max((material_depth.get(m, depth_limit) for m in recipe.inputs), default=-1),
            ))

    required = dict(request.targets)
    gross: dict[str, float] = {}
    internal: dict[str, float] = {}
    ext_used: dict[str, float] = {}
    run_rates: dict[str, float] = {}
    selected: dict[str, Recipe] = {}
    dependencies: dict[str, set[str]] = {}
    shortfalls: dict[str, float] = {}
    queue = list(sorted(required))
    queued = set(queue)
    iterations = 0
    max_iterations = max(1000, len(required) * max(10, len(allowed)) * 20)

    # 只根据已经实际选中的配方判断循环。外供是否存在由需求处理决定，
    # 这样有限外供可以截断循环，显式零上限也不会被自动外供覆盖。
    def candidate_is_cyclic(material: str, candidate: Recipe) -> bool:
        graph = {output: set(inputs) for output, inputs in dependencies.items()}
        for output in candidate.outputs:
            graph.setdefault(output, set()).update(candidate.inputs)

        visiting: set[str] = set()
        visited: set[str] = set()

        def has_cycle(current: str) -> bool:
            if current in visiting:
                return True
            if current in visited:
                return False
            visiting.add(current)
            if any(has_cycle(dependency) for dependency in graph.get(current, ())):
                return True
            visiting.remove(current)
            visited.add(current)
            return False

        return any(has_cycle(output) for output in candidate.outputs)

    def credited_output(material: str) -> float:
        # 锁定的需求必须由指定配方负责，其他配方的同名副产物仍计入净产出。
        locked = request.locked_recipes.get(material)
        if not locked:
            return gross.get(material, 0.0)
        return sum(recipe.outputs[material] * run_rates.get(locked, 0.0)
                   for recipe in by_output.get(material, []) if recipe.id == locked)

    while queue and iterations < max_iterations:
        iterations += 1
        material = queue.pop(0)
        queued.discard(material)
        demand = required.get(material, 0.0)
        ext_capacity = external_capacity(material)
        # 外供只能覆盖内部消耗。目标本身必须由配方产出，自动外供也遵守
        # 同一边界，避免把外部原料直接计入净产量。
        ext_used[material] = min(internal.get(material, 0.0), ext_capacity)
        covered = ext_used[material] + credited_output(material)
        deficit = demand - covered
        if deficit <= EPSILON:
            continue
        candidates = by_output.get(material, [])
        locked_id = request.locked_recipes.get(material)
        if locked_id:
            candidates = [recipe for recipe in candidates if recipe.id == locked_id]
            if not candidates:
                locked_unavailable[material] = locked_id
        if not candidates:
            missing_materials.add(material)
            continue

        if locked_id:
            if candidate_is_cyclic(material, candidates[0]):
                cycle_materials.add(material)
                if any(input_material == material for input_material in candidates[0].inputs):
                    self_cycle_materials.add(material)
                continue
        else:
            non_cyclic = [recipe for recipe in candidates if not candidate_is_cyclic(material, recipe)]
            if not non_cyclic:
                cycle_materials.add(material)
                if any(input_material == material for input_material in candidates[0].inputs):
                    self_cycle_materials.add(material)
                continue
            candidates = non_cyclic
        recipe = candidates[0]
        selected[material] = recipe
        for output in recipe.outputs:
            dependencies.setdefault(output, set()).update(recipe.inputs)
        output_rate = recipe.outputs[material]
        increment = deficit / output_rate
        run_rates[recipe.id] = run_rates.get(recipe.id, 0.0) + increment
        for output, rate in recipe.outputs.items():
            gross[output] = gross.get(output, 0.0) + rate * increment
            # 多产物配方的副产物可以直接外排。只有它同时是某个目标
            # 或下游输入时才继续展开，否则会把蒸汽、废气等副产物误当
            # 成必须继续加工的需求，导致真实规则包出现无意义的循环。
            if (
                output in required
                and credited_output(output) + ext_used.get(output, 0.0)
                < required[output] - EPSILON
                and output not in queued
            ):
                queue.append(output)
                queued.add(output)
        for input_material, rate in recipe.inputs.items():
            amount = rate * increment
            internal[input_material] = internal.get(input_material, 0.0) + amount
            required[input_material] = required.get(input_material, 0.0) + amount
            # 自身或互相依赖的循环在没有外供时无法由需求展开稳定收敛。
            if input_material == material and external_capacity(material) + EPSILON < amount:
                self_cycle_materials.add(material)
            if input_material not in queued:
                queue.append(input_material)
                queued.add(input_material)

    if queue:
        diagnostics.append("需求展开超过迭代预算，可能存在未解决的循环依赖")

    # 只有在实际消耗了内部物料时，外供边界才是输入。净产量由物料守恒计算。
    materials = set(request.targets) | set(required) | set(gross) | set(internal) | set(ext_used)
    for material in materials:
        ext_used[material] = min(internal.get(material, 0.0), external_capacity(material))

    shortfalls = {}
    net: dict[str, float] = {}
    for material in materials:
        net[material] = gross.get(material, 0.0) + ext_used.get(material, 0.0) - internal.get(material, 0.0)
        deficit = required.get(material, 0.0) - credited_output(material) - ext_used.get(material, 0.0)
        if deficit > EPSILON:
            shortfalls[material] = deficit

    for material in sorted(locked_unavailable):
        key = locked_unavailable[material]
        reason = f"物料 {material} 锁定的配方不可用: {key}"
        choice = next((r for r in request.recipes if r.id == key), None)
        if choice and request.locked_prototypes and request.prototype_snapshot:
            locked = {choice.machine, choice.source_recipe_id or choice.id} & request.locked_prototypes
            prerequisites = [node.get("name") or node["id"] for node in request.prototype_snapshot["research"]
                             if locked.intersection(node["unlocks"])]
            if prerequisites:
                reason += "，相关科技尚未解锁（" + "、".join(prerequisites) + "）"
        diagnostics.append(reason)
    for material in sorted(missing_materials):
        unit = " kW" if material == ELECTRICITY else "/min"
        diagnostics.append(f"物料 {material} 缺少可用配方，缺口 {shortfalls.get(material, 0.0):g}{unit}")
    for material in sorted(cycle_materials):
        diagnostics.append(f"物料 {material} 存在未解决的循环依赖")
    for material in sorted(self_cycle_materials - cycle_materials):
        diagnostics.append(f"物料 {material} 存在未截断的自循环")

    # 按各排放源的实际负荷配烟囱。生产目标或下游已消耗的部分不能重复排掉。
    sink = None
    exhaust = "Product_Exhaust"
    excess = net.get(exhaust, 0) - request.targets.get(exhaust, 0)
    if request.buffer_io and excess > EPSILON and not shortfalls:
        remaining = excess
        loads = []
        for key in sorted(run_rates, reverse=True):
            recipe = next(r for r in allowed if r.id == key)
            if exhaust not in recipe.outputs:
                continue
            count = max(1, ceil(run_rates[key]-EPSILON), (minimum_counts or {}).get(key, 1))
            per_machine = recipe.outputs[exhaust] * run_rates[key] / count
            for _ in range(count):
                if remaining <= EPSILON:
                    break
                loads.append(min(remaining, per_machine))
                remaining -= loads[-1]
        stacks = [r for r in allowed if r.source_recipe_id == "SmokeStackExhaust"
                  and set(r.inputs) == {exhaust} and r.inputs[exhaust] >= max(loads, default=0)-EPSILON
                  and r.id not in run_rates]
        if loads and stacks and remaining <= EPSILON:
            sink = min(stacks, key=lambda r: (r.inputs[exhaust], r.id))
            run_rates[sink.id] = excess / sink.inputs[exhaust]
            internal[exhaust] = internal.get(exhaust, 0) + excess
            net[exhaust] -= excess
            for material, rate in sink.outputs.items():
                produced = rate * run_rates[sink.id]
                gross[material] = gross.get(material, 0) + produced
                net[material] = net.get(material, 0) + produced
        else:
            shortfalls[exhaust] = excess
            diagnostics.append("没有可处理剩余废气的已解锁烟囱配方")

    machines_by_type: dict[str, int] = {}
    recipe_rows: list[dict[str, Any]] = []
    resource_usage: dict[str, float] = {}
    for recipe_id, machine_equivalents in sorted(run_rates.items()):
        recipe = next(recipe for recipe in allowed if recipe.id == recipe_id)
        count = max(1, ceil(machine_equivalents - EPSILON), (minimum_counts or {}).get(recipe_id, 1))
        if recipe is sink:
            count = len(loads)
        machines_by_type[recipe.machine] = machines_by_type.get(recipe.machine, 0) + count
        # 同一机器切换配方时功率可能变化，预算按各配方设备同时运行的需求核算。
        power = recipe.power if recipe.power is not None else request.machines[recipe.machine].power
        if power > EPSILON:
            resource_usage["power"] = resource_usage.get("power", 0.0) + power * count
        recipe_rows.append({
            "recipe_id": recipe.id,
            "source_recipe_id": recipe.source_recipe_id or recipe.id,
            "machine_id": recipe.machine,
            "machine_count": count,
            "utilization": round(machine_equivalents / count, 9),
            "machine_equivalents": round(machine_equivalents, 9),
            "input_rates": _nonzero_rates({key: value * machine_equivalents for key, value in recipe.inputs.items()}),
            "output_rates": _nonzero_rates({key: value * machine_equivalents for key, value in recipe.outputs.items()}),
        })
        if recipe is sink:
            recipe_rows[-1]["load_fractions"] = [rate/excess for rate in reversed(loads)]

    models = (request.prototype_snapshot or {}).get("machines", {})
    if any("crop_slots" in models.get(key, {}) for key in machines_by_type):
        diagnostics.insert(0, "雨养农场按额定收获量计算，降雨和连作造成的肥力变化会影响实际产量。请在有足够土层的地块放置")
    feasible = not shortfalls
    if not feasible:
        diagnostics.insert(0, "规划不可行，请先处理物料缺口或科技/配方约束")
    if not allowed and request.targets:
        diagnostics.insert(0, "当前科技快照没有可用配方")
    budget_shortfalls: dict[str, float] = {}
    for resource, limit in request.budget.items():
        used = resource_usage.get(resource, 0.0)
        if used > limit + EPSILON:
            budget_shortfalls[resource] = used - limit
            diagnostics.append(f"资源 {resource} 超出预算 {used - limit:g}")
    if request.budget_mode == "strict" and budget_shortfalls:
        feasible = False
        diagnostics.insert(0, "严格预算模式排除了当前方案")
    if not _prefer_depth and not feasible:
        depth_plan = plan_production(request, _prefer_depth=True, minimum_counts=minimum_counts)
        if depth_plan.feasible:
            return depth_plan
    return ProductionPlan(
        feasible=feasible,
        total_machine_count=sum(machines_by_type.values()),
        machines_by_type=dict(sorted(machines_by_type.items())),
        recipe_runs=recipe_rows,
        gross_rates=_nonzero_rates(gross),
        internal_flow=_nonzero_rates(internal),
        external_inputs=_nonzero_rates(ext_used),
        net_outputs=_nonzero_rates(net),
        shortfalls=_nonzero_rates(shortfalls),
        diagnostics=diagnostics,
        tech_snapshot={
            "completed_tech": sorted(request.progress.completed_tech),
            "static_unlocks_checked": request.locked_prototypes is not None,
            "rule_package": request.progress.rule_package,
            "source": request.progress.source,
            "max_machine_tier": request.max_machine_tier,
        },
        resource_usage=_nonzero_rates(resource_usage),
        budget_shortfalls=_nonzero_rates(budget_shortfalls),
        budget_mode=request.budget_mode,
    )


def plan_from_dict(value: Mapping[str, Any]) -> dict[str, Any]:
    return plan_production(PlanningRequest.from_dict(value)).to_dict()


def plan(value: Mapping[str, Any] | PlanningRequest) -> dict[str, Any]:
    if isinstance(value, PlanningRequest):
        return plan_production(value).to_dict()
    return plan_from_dict(value)


solve = plan_from_dict
