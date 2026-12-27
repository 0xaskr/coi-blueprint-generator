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
from .production import PlanningRequest, ProductionPlan, plan_production
from .transport import choose_transport, normalize_shape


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


def _build_entities(request: PlanningRequest, plan: ProductionPlan, options: LayoutOptions) -> tuple[list[Entity], dict[str, list[tuple[str, str, float]]]]:
    entities: list[Entity] = []
    ports_by_material: dict[str, list[tuple[str, str, float]]] = {}
    y = 1
    row_count = max(1, len(plan.recipe_runs))
    for row_index, row in enumerate(plan.recipe_runs):
        machine = request.machines[row["machine_id"]]
        count = int(row["machine_count"])
        input_rates = row.get("input_rates", {})
        output_rates = row.get("output_rates", {})
        for index in range(count):
            row_offset = (options.width // row_count) * row_index
            x = 1 + row_offset + index * (machine.width + options.gap)
            if x + machine.width > options.width:
                x = 1 + (index % max(1, (options.width - 2) // (machine.width + options.gap))) * (machine.width + options.gap)
            entity_id = f"{row['recipe_id']}-{index + 1}"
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


def _snapshot_recipe(snapshot: Mapping[str, Any], machine_id: str, recipe_id: str) -> Mapping[str, Any] | None:
    machine = snapshot.get("machines", {}).get(machine_id)
    if not isinstance(machine, Mapping):
        return None
    recipes = machine.get("recipes", {})
    if not isinstance(recipes, Mapping):
        return None
    raw_id = recipe_id.split("@", 1)[0]
    recipe = recipes.get(raw_id) or recipes.get(recipe_id)
    return recipe if isinstance(recipe, Mapping) else None


def _native_machine(snapshot: Mapping[str, Any], machine_id: str, recipe_id: str) -> tuple[Mapping[str, Any], Mapping[str, Any]] | None:
    machine = snapshot.get("machines", {}).get(machine_id)
    if not isinstance(machine, Mapping):
        return None
    rotations = machine.get("rotations", [])
    rotation = next((item for item in rotations if isinstance(item, Mapping) and item.get("rot") == 0), None)
    recipe = _snapshot_recipe(snapshot, machine_id, recipe_id)
    if not isinstance(rotation, Mapping) or not isinstance(recipe, Mapping):
        return None
    if any(key not in rotation for key in ("l", "r", "b", "t", "ports")):
        return None
    return rotation, recipe


def _native_ports(rotation: Mapping[str, Any], recipe: Mapping[str, Any], *, inputs: Mapping[str, Any], outputs: Mapping[str, Any], entity_id: str) -> list[Port] | None:
    raw_ports = rotation.get("ports")
    if not isinstance(raw_ports, list):
        return None
    ports: list[Port] = []
    used: set[str] = set()
    names = {str(name) for name in inputs} | {str(name) for name in outputs}
    recipe_inputs = recipe.get("inputs", {})
    recipe_outputs = recipe.get("outputs", {})
    if not isinstance(recipe_inputs, Mapping) or not isinstance(recipe_outputs, Mapping):
        return None
    for material in sorted(names):
        requested = list(recipe_inputs.get(material, [])) + list(recipe_outputs.get(material, []))
        for name in sorted({str(value) for value in requested}):
            name = str(name)
            if name in used:
                continue
            raw = next((item for item in raw_ports if isinstance(item, Mapping) and item.get("name") == name), None)
            if raw is None or not all(key in raw for key in ("x", "y", "z", "dx", "dy", "shape")):
                return None
            l, t = int(rotation["l"]), int(rotation["t"])
            dx, dy = int(raw["dx"]), int(raw["dy"])
            direction = {(0, -1): 0, (1, 0): 1, (0, 1): 2, (-1, 0): 3}.get((dx, dy))
            if direction is None:
                return None
            material_inputs = material in inputs
            expected_role = "Input" if material_inputs else "Output"
            if str(raw.get("dir", "")) != expected_role:
                return None
            port_id = ("in:" if material_inputs else "out:") + f"{material}@{name}"
            ports.append(Port(port_id, (int(raw["x"]) - l, -(int(raw["y"]) + t), int(raw["z"])), direction,
                              material=material, entity_id=entity_id))
            used.add(name)
    return ports


def _build_native_entities(request: PlanningRequest, plan: ProductionPlan, options: LayoutOptions) -> tuple[list[Entity], list[Connection]] | None:
    snapshot = request.prototype_snapshot
    if not isinstance(snapshot, Mapping) or snapshot.get("library_version") != 7:
        return None
    if options.height != 1:
        return None
    if len(plan.recipe_runs) > 2 or any(int(row.get("machine_count", 0)) != 1 for row in plan.recipe_runs):
        return None
    rows = plan.recipe_runs
    if not rows:
        return [] , []
    entities: list[Entity] = []
    native: list[tuple[Mapping[str, Any], Mapping[str, Any], dict[str, float], dict[str, float]]] = []
    for row in rows:
        machine = request.machines.get(row["machine_id"])
        found = _native_machine(snapshot, row["machine_id"], row["recipe_id"])
        if machine is None or found is None:
            return None
        rotation, recipe = found
        inputs = {str(k): float(v) for k, v in row.get("input_rates", {}).items()}
        outputs = {str(k): float(v) for k, v in row.get("output_rates", {}).items()}
        ports = _native_ports(rotation, recipe, inputs=inputs, outputs=outputs, entity_id=str(row["recipe_id"]))
        if ports is None:
            return None
        width = int(rotation["r"]) - int(rotation["l"]) + 1
        length = int(rotation["t"]) - int(rotation["b"]) + 1
        native.append((rotation, recipe, inputs, outputs))
        entities.append(Entity(str(row["recipe_id"]), row["machine_id"], width=width, length=length,
                               ports=ports, recipe=row["recipe_id"], metadata={"native_bounds":
                               [int(rotation["l"]), int(rotation["r"]), int(rotation["b"]), int(rotation["t"])]}))
    if len(entities) == 1:
        entities[0].x, entities[0].y = 2, 2
        return entities, []
    # Place the producer left of the consumer and align their matched ports.
    shared_candidates = []
    for producer_index, producer_data in enumerate(native):
        for consumer_index, consumer_data in enumerate(native):
            if producer_index != consumer_index:
                shared_candidates.extend((material, producer_index, consumer_index)
                                         for material in sorted(set(producer_data[3]) & set(consumer_data[2])))
    if len(shared_candidates) != 1:
        return None
    material, producer_index, consumer_index = shared_candidates[0]
    producer, consumer = entities[producer_index], entities[consumer_index]
    producer_data, consumer_data = native[producer_index], native[consumer_index]
    out_port = next((p for p in producer.ports if p.material == material and p.id.startswith("out:")), None)
    in_port = next((p for p in consumer.ports if p.material == material and p.id.startswith("in:")), None)
    if out_port is None or in_port is None or out_port.direction != 1 or in_port.direction != 3:
        return None
    out_native_z, in_native_z = out_port.offset[2], in_port.offset[2]
    if out_native_z != 0 or in_native_z != 0:
        return None
    expected_shape = normalize_shape(request.product_shapes.get(material, ""))
    if expected_shape is None:
        return None
    snapshot_ports = []
    for entity in (producer, consumer):
        machine = snapshot.get("machines", {}).get(entity.prototype, {})
        rotation = next((item for item in machine.get("rotations", [])
                         if isinstance(item, Mapping) and item.get("rot") == 0), {})
        port_name = entity.port(next(p.id for p in entity.ports if p.material == material)).id.rsplit("@", 1)[-1]
        raw = next((item for item in rotation.get("ports", [])
                    if isinstance(item, Mapping) and item.get("name") == port_name), None)
        snapshot_ports.append(raw)
    if any(not isinstance(port, Mapping) or normalize_shape(port.get("shape")) != expected_shape for port in snapshot_ports):
        return None
    producer.x, producer.y = 2, 2
    producer_port_x = producer.x + out_port.offset[0]
    producer_port_y = producer.y + out_port.offset[1]
    consumer.x = producer_port_x + 3 - in_port.offset[0]
    consumer.y = producer_port_y - in_port.offset[1]
    if consumer.x < 0 or consumer.y < 0:
        return None
    path = [(producer_port_x, producer_port_y, 0),
            (producer_port_x + 1, producer_port_y, 0),
            (consumer.x + in_port.offset[0] - 1, producer_port_y, 0),
            (consumer.x + in_port.offset[0], producer_port_y, 0)]
    path = list(dict.fromkeys(path))
    if len(path) < 4 or consumer.x + consumer.width > options.width or consumer.y + consumer.length > options.length:
        return None
    flow = min(producer_data[3][material], consumer_data[2][material])
    shape = request.product_shapes.get(material, "")
    tier_raw = request.preferences.get("transport_tier", request.preferences.get("belt_tier", 1))
    try:
        tier = max(1, int(tier_raw))
    except (TypeError, ValueError):
        tier = 1
    selected = choose_transport(snapshot, shape, tier)
    if selected is None:
        return None
    _transport_id, capacity = selected
    if flow > capacity + 1e-9:
        return None
    connection = Connection("line-1", producer.id, out_port.id, consumer.id, in_port.id, path,
                            capacity=capacity, flow=flow, material=material)
    return entities, [connection]


def native_layout_matches(request: PlanningRequest, blueprint: Blueprint, plan: ProductionPlan | None = None) -> bool:
    """按当前快照重建受支持模板，防止篡改元数据绕过编码校验。"""
    if not isinstance(request.prototype_snapshot, Mapping):
        return False
    actual_plan = plan or plan_production(request)
    expected = _build_native_entities(request, actual_plan,
                                      LayoutOptions.from_request({"rectangle": request.preferences.get("rectangle", {})},
                                                                 len(actual_plan.recipe_runs)))
    if expected is None:
        return False
    entities, connections = expected
    if len(blueprint.entities) != len(entities) or len(blueprint.connections) != len(connections):
        return False
    def entity_key(entity: Entity) -> tuple[Any, ...]:
        return (entity.id, entity.prototype, entity.x, entity.y, entity.z, entity.width, entity.length,
                entity.recipe, tuple((p.id, p.offset, p.direction, p.material) for p in entity.ports))
    def connection_key(connection: Connection) -> tuple[Any, ...]:
        return (connection.id, connection.source_entity, connection.source_port, connection.target_entity,
                connection.target_port, tuple(connection.path), connection.material, connection.flow, connection.capacity)
    return sorted(map(entity_key, blueprint.entities)) == sorted(map(entity_key, entities)) and \
        sorted(map(connection_key, blueprint.connections)) == sorted(map(connection_key, connections))


def layout_plan(request: PlanningRequest, plan: ProductionPlan | None = None) -> Blueprint | None:
    plan = plan or plan_production(request)
    if not plan.feasible:
        return None
    options = LayoutOptions.from_request({"rectangle": request.preferences.get("rectangle", {})}, len(plan.recipe_runs))
    native_result = _build_native_entities(request, plan, options)
    if native_result is not None:
        entities, connections = native_result
        return Blueprint(options.width, options.length, options.height, entities, connections,
                         metadata={"layout_mode": "native_snapshot"})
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
            if report_dict["valid"] and request.game_version and request.product_shapes:
                from .blueprint_code import BlueprintCodeError, encode_blueprint

                try:
                    encoded = encode_blueprint(blueprint, request, validation_report=report)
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
                    "几何校验未通过，已阻止生成游戏蓝图码"
                ]
    return result
