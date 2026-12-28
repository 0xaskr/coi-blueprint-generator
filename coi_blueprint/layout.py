"""把生产方案展开为可校验的内部单层蓝图。

布局器是确定性的首版模板。它按配方行排列设备，给输入和输出端口
分配格点位置，再用轴对齐路径连接内部物料。它先输出项目内部模型，
COI 规则包模式随后由独立编码器附加游戏蓝图码。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .blueprint import Blueprint, Connection, Entity, Port
from .geometry import GeometryIssue, GeometryValidator
from .production import EPSILON, PlanningRequest, ProductionPlan, Recipe, plan_production
from .transport import normalize_shape, transport_capacity, transport_prototype


@dataclass(frozen=True)
class LayoutOptions:
    width: int
    length: int
    height: int = 1
    gap: int = 2

    @classmethod
    def from_request(cls, value: Mapping[str, Any], row_count: int) -> "LayoutOptions":
        raw = value.get("rectangle", value.get("area", {}))
        if isinstance(raw, Mapping):
            width = int(raw.get("width", 64))
            length = int(raw.get("length", max(16, row_count * 8)))
            height = int(raw.get("height", 1))
        elif isinstance(raw, (list, tuple)) and len(raw) >= 2:
            width, length = int(raw[0]), int(raw[1])
            height = int(raw[2]) if len(raw) > 2 else 1
        else:
            width, length, height = 64, max(16, row_count * 8), 1
        if width <= 0 or length <= 0 or height <= 0:
            raise ValueError("rectangle 的宽、长和高度必须为正数")
        return cls(width, length, height)


def _axis_path(source: tuple[int, int, int], target: tuple[int, int, int], corridor_y: int = 0) -> list[tuple[int, int, int]]:
    """经过设备行外的走廊，避免线路横穿同一行的设备。"""
    points = [source]
    if source[1] != corridor_y:
        points.append((source[0], corridor_y, source[2]))
    if source[0] != target[0]:
        points.append((target[0], corridor_y, source[2]))
    if target[1] != corridor_y or source[2] != target[2]:
        points.append(target)
    return list(dict.fromkeys(points))


def _direction_for_delta(delta: tuple[int, int, int], fallback: int) -> int:
    dx, dy, _ = delta
    if dx > 0:
        return 1
    if dx < 0:
        return 3
    if dy > 0:
        return 2
    if dy < 0:
        return 0
    return fallback


def _build_entities(request: PlanningRequest, plan: ProductionPlan, options: LayoutOptions, *,
                    template_ports: bool = True) -> tuple[list[Entity], dict[str, list[tuple[str, str, float]]]]:
    entities: list[Entity] = []
    ports_by_material: dict[str, list[tuple[str, str, float]]] = {}
    y = 1
    row_count = max(1, len(plan.recipe_runs))
    for row_index, row in enumerate(plan.recipe_runs):
        machine = request.machines[row["machine_id"]]
        count = int(row["machine_count"])
        input_rates = row["input_rates"] if template_ports else {}
        output_rates = row["output_rates"] if template_ports else {}
        for index in range(count):
            row_offset = (options.width // row_count) * row_index
            x = 1 + row_offset + index * (machine.width + options.gap)
            if x + machine.width > options.width:
                x = 1 + (index % max(1, (options.width - 2) // (machine.width + options.gap))) * (machine.width + options.gap)
            entity_id = row["recipe_id"] if not template_ports and count == 1 else f"{row['recipe_id']}-{index + 1}"
            ports: list[Port] = []
            for material, total_rate in sorted(input_rates.items()):
                rate = float(total_rate) / max(count, 1)
                port_id = f"in:{material}"
                ports.append(Port(port_id, (0, 0, 0), 3, material=material))
                ports_by_material.setdefault(f"in:{material}", []).append((entity_id, port_id, rate))
            for material, total_rate in sorted(output_rates.items()):
                rate = float(total_rate) / max(count, 1)
                port_id = f"out:{material}"
                ports.append(Port(port_id, (machine.width, 0, 0), 1, material=material))
                ports_by_material.setdefault(f"out:{material}", []).append((entity_id, port_id, rate))
            entities.append(Entity(entity_id, row["machine_id"], x=x, y=y, z=0,
                                   width=machine.width, length=machine.length,
                                   ports=ports, recipe=row["recipe_id"]))
        y += machine.length + options.gap
    return entities, ports_by_material


def is_game_rule_package(request: PlanningRequest) -> bool:
    return (request.progress.source == "community_export"
            or (request.progress.rule_package or "").startswith("coi-"))


def _bind_native_ports(
    entity: Entity, rotation: Mapping[str, Any], recipe: Recipe, bindings: Mapping[str, Any],
    product_shapes: Mapping[str, str], diagnostics: list[str],
) -> None:
    ports_by_name: dict[str, list[Mapping[str, Any]]] = {}
    for raw in rotation["ports"]:
        ports_by_name.setdefault(raw["name"], []).append(raw)
    bound: set[str] = set()
    for side, role, prefix in (("inputs", "Input", "in"), ("outputs", "Output", "out")):
        for material in sorted(getattr(recipe, side)):
            names = sorted(set(bindings[side].get(material, [])))
            label = f"{entity.prototype}/{recipe.source_recipe_id or recipe.id} {role} {material}"
            if not names:
                diagnostics.append(f"{label} 缺少原版端口关联")
            for name in names:
                raw_ports = ports_by_name.get(name, [])
                if len(raw_ports) != 1:
                    diagnostics.append(f"{label} 的原版端口 {name} 缺失或名称重复")
                    continue
                raw = raw_ports[0]
                if raw["dir"] != role:
                    diagnostics.append(f"{label} 的原版端口 {name} 方向类型为 {raw['dir']}")
                    continue
                shape = normalize_shape(product_shapes.get(material))
                if shape is None or normalize_shape(raw["shape"]) != shape:
                    diagnostics.append(f"{label} 的原版端口 {name} 形状 {raw['shape']} 与物料不匹配")
                    continue
                direction = {(0, -1): 0, (1, 0): 1, (0, 1): 2, (-1, 0): 3}.get((raw["dx"], -raw["dy"]))
                if direction is None:
                    diagnostics.append(f"{label} 的原版端口 {name} 朝向无效")
                    continue
                if name in bound:
                    diagnostics.append(f"{label} 的原版端口 {name} 还有其他物料关联")
                    continue
                bound.add(name)
                # 原版使用锚点偏移且 y 向北，内部使用占格左上角且 y 向南。
                offset = (raw["x"] - rotation["l"], rotation["t"] - raw["y"], raw["z"])
                entity.ports.append(Port(f"{prefix}:{material}@{name}", offset, direction,
                                         material=material, entity_id=entity.id))


def _native_connection(
    request: PlanningRequest, plan: ProductionPlan, blueprint: Blueprint, snapshot: Mapping[str, Any],
) -> str | None:
    rows = plan.recipe_runs
    required = {material: rate - plan.external_inputs.get(material, 0.0)
                for material, rate in plan.internal_flow.items()
                if rate - plan.external_inputs.get(material, 0.0) > EPSILON}
    entities = blueprint.entities
    if len(entities) == 1:
        if required:
            return "单机方案需要内部物料循环，当前原版布局无法布线"
        entities[0].x, entities[0].y = 2, 2
        return None

    candidates = [
        (material, producer_index, consumer_index)
        for material in required
        for producer_index, producer in enumerate(rows)
        for consumer_index, consumer in enumerate(rows)
        if producer_index != consumer_index
        and material in producer["output_rates"] and material in consumer["input_rates"]
    ]
    if len(required) != 1 or len(candidates) != 1:
        return "两机原版布局需要唯一的内部物料连接"
    material, producer_index, consumer_index = candidates[0]
    producer, consumer = entities[producer_index], entities[consumer_index]
    flow = required[material]
    if (flow > rows[producer_index]["output_rates"][material] + EPSILON
            or abs(flow - rows[consumer_index]["input_rates"][material]) > EPSILON):
        return f"物料 {material} 需要合流或循环，当前两机原版布局无法布线"

    source_ports = [p for p in producer.ports if p.material == material and p.id.startswith("out:") and p.direction == 1]
    target_ports = [p for p in consumer.ports if p.material == material and p.id.startswith("in:") and p.direction == 3]
    if not source_ports or not target_ports:
        return f"物料 {material} 缺少相向的东向输出和西向输入端口"

    prototype = transport_prototype(request.product_shapes.get(material), request.preferences)
    capacity = transport_capacity(snapshot, prototype) if prototype is not None else None
    if capacity is None:
        return f"物料 {material} 的原版运输原型 {prototype or '未知'} 缺少有效快照容量"
    if flow > capacity + EPSILON:
        return f"物料 {material} 的流量 {flow:g}/min 超过 {prototype} 的容量 {capacity:g}/min"

    for out_port in source_ports:
        for in_port in target_ports:
            out_x, out_y, _ = out_port.offset
            in_x, in_y, _ = in_port.offset
            producer_x = producer_y = 2
            port_x, port_y = producer_x + out_x, producer_y + out_y
            consumer_x, consumer_y = port_x + 3 - in_x, port_y - in_y
            if (out_x + 1 < producer.width or in_x - 1 >= 0
                    or consumer_x < producer_x + producer.width or consumer_y < 0
                    or max(producer_x + producer.width, consumer_x + consumer.width) > blueprint.width
                    or max(producer_y + producer.length, consumer_y + consumer.length) > blueprint.length
                    or not (0 <= port_x + 1 < port_x + 2 < blueprint.width and 0 <= port_y < blueprint.length)):
                continue
            producer.x, producer.y = producer_x, producer_y
            consumer.x, consumer.y = consumer_x, consumer_y
            blueprint.connections.append(Connection(
                "line-1", producer.id, out_port.id, consumer.id, in_port.id,
                [(port_x + step, port_y, 0) for step in range(4)],
                capacity=capacity, flow=flow, transport=prototype, material=material,
            ))
            return None
    return f"物料 {material} 的原版端口无法在指定矩形内留出两格直线运输空间"


def _layout_native(
    request: PlanningRequest, plan: ProductionPlan, options: LayoutOptions, snapshot: Mapping[str, Any],
) -> Blueprint:
    entities, _ = _build_entities(request, plan, options, template_ports=False)
    blueprint = Blueprint(options.width, options.length, options.height, entities)
    recipes = {(recipe.machine, recipe.id): recipe for recipe in request.recipes}
    diagnostics: list[str] = []
    for entity in entities:
        machine = snapshot["machines"].get(entity.prototype)
        rotation = next((item for item in machine["rotations"] if item["rot"] == 0), None) if machine else None
        if rotation is None:
            diagnostics.append(f"机器 {entity.prototype} 缺少原版 rot=0 占格和端口")
            continue
        left, right, bottom, top = (rotation[key] for key in ("l", "r", "b", "t"))
        entity.width, entity.length = right - left + 1, top - bottom + 1
        entity.metadata["native_bounds"] = [left, right, bottom, top]
        recipe = recipes.get((entity.prototype, entity.recipe))
        source_id = (recipe.source_recipe_id or recipe.id) if recipe else entity.recipe
        bindings = machine["recipes"].get(source_id)
        if recipe is None or bindings is None:
            diagnostics.append(f"机器 {entity.prototype} 缺少原版配方 {source_id} 的端口关联")
            continue
        _bind_native_ports(entity, rotation, recipe, bindings, request.product_shapes, diagnostics)
        for port in entity.ports:
            if port.offset[2] != 0:
                diagnostics.append(f"机器 {entity.prototype} 的原版端口 {port.id} 位于 z={port.offset[2]}，当前仅支持 z=0 端口")
    if snapshot.get("library_version") != 7:
        diagnostics.append("原型快照 library_version 不是已支持的 7")
    if options.height != 1:
        diagnostics.append("当前编码器只支持单层 z=0 布局")
    if not (1 <= len(entities) <= 2) or len(entities) != len(plan.recipe_runs):
        diagnostics.append("当前原版布局仅支持一台机器或两台使用不同配方的机器")
    if not diagnostics:
        failure = _native_connection(request, plan, blueprint, snapshot)
        if failure:
            diagnostics.append(failure)
    if diagnostics:
        blueprint.metadata.update(layout_mode="native_preview", native_diagnostics=list(dict.fromkeys(diagnostics)))
    else:
        blueprint.metadata["layout_mode"] = "native_snapshot"
    return blueprint


def native_layout_diagnostic(request: PlanningRequest, blueprint: Blueprint) -> str | None:
    """重建当前快照布局并核对蓝图，校验设备锚点、端口和运输规格。"""
    snapshot = request.prototype_snapshot
    if snapshot is None:
        return "当前规则包缺少原型快照"
    plan = plan_production(request)
    if not plan.feasible:
        return "当前规划不可行，无法生成游戏蓝图码"
    options = LayoutOptions.from_request({"rectangle": request.preferences.get("rectangle", {})}, len(plan.recipe_runs))
    expected = _layout_native(request, plan, options, snapshot)
    diagnostics = expected.metadata.get("native_diagnostics")
    if diagnostics:
        return "。".join(diagnostics)
    if (blueprint.metadata.get("layout_mode") != "native_snapshot"
            or (blueprint.width, blueprint.length, blueprint.height) != (expected.width, expected.length, expected.height)
            or sorted(blueprint.entities, key=lambda entity: entity.id)
            != sorted(expected.entities, key=lambda entity: entity.id)):
        return "蓝图布局标记、设备变换或端口绑定与当前原型快照不一致"
    if sorted(blueprint.connections, key=lambda connection: connection.id) != expected.connections:
        return "蓝图线路、运输原型或容量与当前原型快照不一致"
    return None


def layout_plan(request: PlanningRequest, plan: ProductionPlan | None = None) -> Blueprint | None:
    plan = plan or plan_production(request)
    if not plan.feasible:
        return None
    options = LayoutOptions.from_request({"rectangle": request.preferences.get("rectangle", {})}, len(plan.recipe_runs))
    if request.prototype_snapshot is not None:
        return _layout_native(request, plan, options, request.prototype_snapshot)
    if is_game_rule_package(request):
        entities, _ = _build_entities(request, plan, options, template_ports=False)
        return Blueprint(options.width, options.length, options.height, entities)
    entities, ports = _build_entities(request, plan, options)
    by_id = {entity.id: entity for entity in entities}
    connections: list[Connection] = []
    material_capacity = {
        material: sum(rate for _, _, rate in ports.get(f"in:{material}", []))
        for material in {key[3:] for key in ports if key.startswith("in:")}
    }
    for material in sorted({key[3:] for key in ports if key.startswith("in:")}):
        outputs = list(ports.get(f"out:{material}", []))
        inputs = list(ports.get(f"in:{material}", []))
        output_index = input_index = 0
        output_remaining = outputs[0][2] if outputs else 0.0
        input_remaining = inputs[0][2] if inputs else 0.0
        while output_index < len(outputs) and input_index < len(inputs):
            source_id, source_port_id, _ = outputs[output_index]
            target_id, target_port_id, _ = inputs[input_index]
            if source_id == target_id:
                input_index += 1
                input_remaining = inputs[input_index][2] if input_index < len(inputs) else 0.0
                continue
            source = by_id[source_id]
            target = by_id[target_id]
            source_location = (source.x + source.port(source_port_id).offset[0], source.y, source.z)
            target_location = (target.x + target.port(target_port_id).offset[0], target.y, target.z)
            path = _axis_path(source_location, target_location)
            flow = min(output_remaining, input_remaining)
            if flow <= 1e-9:
                break
            first_delta = tuple(path[1][i] - path[0][i] for i in range(3)) if len(path) > 1 else (0, 0, 0)
            last_delta = tuple(path[-1][i] - path[-2][i] for i in range(3)) if len(path) > 1 else (0, 0, 0)
            connection_number = len(connections) + 1
            source_base = source.port(source_port_id)
            target_base = target.port(target_port_id)
            source_port_id = f"{source_port_id}@{connection_number}"
            target_port_id = f"{target_port_id}@{connection_number}"
            source_port = Port(source_port_id, source_base.offset, _direction_for_delta(first_delta, 1),
                               source_base.capacity, source_base.material, source.id)
            target_port = Port(target_port_id, target_base.offset, _direction_for_delta(tuple(-value for value in last_delta), 3),
                               target_base.capacity, target_base.material, target.id)
            source.ports.append(source_port)
            target.ports.append(target_port)
            connections.append(Connection(
                id=f"line-{connection_number}", source_entity=source_id, source_port=source_port_id,
                target_entity=target_id, target_port=target_port_id, path=path,
                capacity=max(flow, material_capacity.get(material, flow), 1.0), flow=flow, material=material,
            ))
            output_remaining -= flow
            input_remaining -= flow
            if output_remaining <= 1e-9:
                output_index += 1
                output_remaining = outputs[output_index][2] if output_index < len(outputs) else 0.0
            if input_remaining <= 1e-9:
                input_index += 1
                input_remaining = inputs[input_index][2] if input_index < len(inputs) else 0.0
    return Blueprint(options.width, options.length, options.height, entities, connections)


def generate_from_dict(value: Mapping[str, Any]) -> dict[str, Any]:
    request = PlanningRequest.from_dict(value)
    plan = plan_production(request)
    result: dict[str, Any] = {
        "plan": plan.to_dict(),
        "blueprint": None,
        "report": None,
        "blueprint_code": None,
        "blueprint_code_diagnostics": [],
    }
    if plan.feasible:
        blueprint = layout_plan(request, plan)
        result["blueprint"] = blueprint.to_dict() if blueprint is not None else None
        if blueprint is not None:
            report = GeometryValidator().validate(blueprint)
            report_dict = report.to_dict()
            if not blueprint.entities:
                report_dict["valid"] = False
                report_dict["issues"].append(
                    GeometryIssue("empty_blueprint", "可行方案没有可布局的设备").to_dict()
                )
            result["report"] = report_dict
            if report_dict["valid"] and (request.game_version or is_game_rule_package(request)):
                from .blueprint_code import BlueprintCodeError, encode_blueprint

                try:
                    encoded = encode_blueprint(blueprint, request)
                except BlueprintCodeError as exc:
                    result["blueprint_code_diagnostics"] = [str(exc)]
                else:
                    result["blueprint_code"] = encoded.code
                    result["blueprint_code_diagnostics"] = list(encoded.diagnostics)
            elif report_dict["valid"]:
                result["blueprint_code_diagnostics"] = [
                    "当前为合成规则，机器原型不是 COI 游戏原型，未生成游戏蓝图码"
                ]
            else:
                result["blueprint_code_diagnostics"] = [
                    *blueprint.metadata.get("native_diagnostics", []),
                    "几何校验未通过，已阻止生成游戏蓝图码",
                ]
    return result
