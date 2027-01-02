"""把生产计划展开为蓝图。原版按实际端口搜索，合成规则保留模板用作回归。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from . import inlets
from .blueprint import Blueprint, Connection, Entity, Port
from .geometry import GeometryIssue, GeometryValidator
from .elevation import external_spans
from .production import PlanningRequest, ProductionPlan
from .compact import footprint, solve
from .native import build_network, check_contacts, layout_production, verify_network


@dataclass(frozen=True)
class LayoutOptions:
    width: int
    length: int
    height: int = 1
    gap: int = 2
    auto_size: bool = False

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
        return cls(width, length, height, auto_size=not raw)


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


def _layout_native(
    request: PlanningRequest, plan: ProductionPlan, options: LayoutOptions, snapshot: Mapping[str, Any], *, shared=False,
) -> Blueprint:
    original = request
    if options.auto_size:
        request = inlets.prepare(request, plan)
        snapshot = request.prototype_snapshot
    entities, _ = _build_entities(request, plan, options, template_ports=False)
    blueprint = Blueprint(options.width, options.length, options.height, entities)
    network = build_network(request, plan, entities, snapshot, shared=shared)
    if shared:
        blueprint.metadata["shared_ports"] = True
    diagnostics = network.diagnostics
    if snapshot.get("library_version") != 7:
        diagnostics.append("原型快照 library_version 不是已支持的 7")
    if options.height != 1:
        diagnostics.append("当前编码器只支持单层 z=0 布局")
    if not diagnostics:
        def rebuild(feeds):
            fresh, _ = _build_entities(request, plan, options, template_ports=False)
            return build_network(request, plan, fresh, snapshot, shared=True, feeds=feeds)

        from .flow_search import improve

        budget = request.preferences.get("layout_iterations", 30_000)
        buffered = request.buffer_io
        failure = None
        if not (buffered and improve(blueprint, network, request, budget, options.auto_size)):
            failure = solve(blueprint, network, budget, access=external_spans(request),
                            auto_size=options.auto_size, snapshot=snapshot,
                            rebuild=rebuild if shared and not buffered else None)
        if not failure:
            failure = check_contacts(blueprint, snapshot)
        if failure:
            diagnostics.append(failure)
        stats = blueprint.metadata.get("search")
        if stats:
            stats["total_iterations"] = (stats["iterations"] + stats.get("packing_iterations", 0)
                                         + stats.get("dense_joins", 0) + stats.get("dense_moves", 0))
            stats["total_feasible"] = stats["feasible"]
    if options.auto_size and entities:
        if diagnostics and not blueprint.connections:
            # 失败预览按实际占格换行。大设备不可绕回同一格，高位口也要计入预览层数。
            x = y = row_height = 0
            for entity in blueprint.entities:
                if x and x + entity.width > options.width:
                    x, y, row_height = 0, y + row_height + options.gap, 0
                entity.x, entity.y = x, y
                x += entity.width + options.gap
                row_height = max(row_height, entity.length)
                for port in entity.ports:
                    blueprint.height = max(blueprint.height, entity.z + port.offset[2] + 1)
        size = footprint(blueprint)
        blueprint.width = size["x"] + size["width"]
        blueprint.length = size["y"] + size["length"]
    if diagnostics:
        blueprint.metadata.update(layout_mode="native_preview", native_diagnostics=diagnostics)
    else:
        blueprint.metadata["layout_mode"] = "native_snapshot"
        if request is not original:
            _restore_inlets(original, plan, options, blueprint)
    return blueprint


def _physical_network(request, plan, options, blueprint, *, restore=False):
    shared = blueprint.metadata.get("shared_ports", False)
    entities, _ = _build_entities(request, plan, options, template_ports=False)
    trees = "trunk_trees" in blueprint.metadata
    single = blueprint.metadata.get("single_trunk", False)
    if type(single) is not bool or (single and not trees) or (trees and (
            not options.auto_size or "shared_feeds" in blueprint.metadata or "lift_spans" in blueprint.metadata)):
        raise ValueError("干线与端口模式不一致")
    network = build_network(request, plan, entities, request.prototype_snapshot, shared=shared, single=single,
                            feeds=blueprint.metadata.get("shared_feeds", ()), docked=options.auto_size and request.buffer_io)
    if network.diagnostics:
        return network
    if trees:
        from .trunks import expand

        network = expand(network, request, blueprint.metadata["trunk_trees"])
    if "lift_spans" in blueprint.metadata:
        from .lifts import expand

        network = expand(network, request, blueprint.metadata["lift_spans"])
    inlets.expand(network, request, blueprint if restore else None)
    return network


def _restore_inlets(request, plan, options, blueprint):
    try:
        network = _physical_network(request, plan, options, blueprint, restore=True)
        error = verify_network(blueprint, network) or check_contacts(blueprint, request.prototype_snapshot)
    except ValueError as exc:
        error = str(exc)
    if error:
        blueprint.metadata.update(layout_mode="native_preview", native_diagnostics=[error])


def native_layout_diagnostic(request: PlanningRequest, blueprint: Blueprint) -> str | None:
    """编码前从目标重算设备台数、端口和流量，不信任传入的搜索分数或校验报告。"""
    snapshot = request.prototype_snapshot
    if snapshot is None:
        return "当前规则包缺少原型快照"
    shared = blueprint.metadata.get("shared_ports", False)
    if shared and not (snapshot.get("mini_zips") or snapshot.get("balancers")):
        return "本快照未提供分合流原型"
    plan = layout_production(request, shared=shared)
    if not plan.feasible:
        return "当前规划不可行，无法生成游戏蓝图码"
    options = LayoutOptions.from_request(request.preferences, len(plan.recipe_runs))
    if (blueprint.metadata.get("layout_mode") != "native_snapshot" or options.height != 1
            or (not options.auto_size and blueprint.height != options.height)):
        return "蓝图布局标记或高度与请求不一致"
    if options.auto_size:
        size = footprint(blueprint)
        if not size or size["x"] or size["y"] or (blueprint.width, blueprint.length) != (size["width"], size["length"]):
            return "蓝图边界与设备和线路的实际包围盒不一致"
    elif (blueprint.width, blueprint.length) != (options.width, options.length):
        return "蓝图地块与请求不一致"
    try:
        network = _physical_network(request, plan, options, blueprint)
    except ValueError as exc:
        return str(exc)
    issue = verify_network(blueprint, network)
    if issue:
        return issue
    if request.buffer_io:
        from .buffers import boundary_diagnostic

        issue = boundary_diagnostic(blueprint, request, plan)
        if issue:
            return issue
    access = blueprint.metadata.get("pipe_access", [])
    if access:
        spans = external_spans(request)
        eligible = {(e.id, p.id): spans[p.material] for e in blueprint.entities
                    for p in e.ports if p.material in spans}
        if not options.auto_size or not isinstance(access, list) or any(
                not isinstance(row, list) or len(row) != 3 or type(row[2]) is not int or
                not all(isinstance(key, str) for key in row[:2]) or
                eligible.get(tuple(row[:2])) != row[2] for row in access):
            return "外接管道升降与原型不一致"
    return check_contacts(blueprint, snapshot)


def layout_plan(request: PlanningRequest, plan: ProductionPlan | None = None) -> Blueprint | None:
    if plan is None:
        return _best_layout(request)[1]
    if not plan.feasible:
        return None
    options = LayoutOptions.from_request(request.preferences, len(plan.recipe_runs))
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


def _best_layout(request):
    """共仓时先联合决定设备位置和分合流树。小网络同时保留固定连线布局参与比较。"""
    snapshot = request.prototype_snapshot
    budget = request.preferences.get("layout_iterations", 30_000)
    if (not request.buffer_io or budget < 3000 or not snapshot
            or snapshot.get("library_version") != 7 or not snapshot.get("mini_zips")):
        return _standard_layout(request)
    shared = layout_production(request, shared=True)
    options = LayoutOptions.from_request(request.preferences, len(shared.recipe_runs))
    if not shared.feasible or not options.auto_size or options.height != 1:
        return _standard_layout(request)
    from .trunk_search import search
    from .flow_search import _score

    prepared = inlets.prepare(request, shared)
    entities, _ = _build_entities(prepared, shared, options, template_ports=False)
    network = build_network(prepared, shared, entities, prepared.prototype_snapshot, shared=True, single=True)
    proposal = search(prepared, network, budget)
    if proposal and prepared is not request:
        _restore_inlets(request, shared, options, proposal)
    if not proposal:
        return _standard_layout(request)
    if len(entities) > 6 or len(network.links) > 24:
        return shared, proposal
    plan, original = _standard_layout(request)
    if original.metadata.get("layout_mode") != "native_snapshot" or _score(proposal) < _score(original):
        plan, original, proposal = shared, proposal, original
    stats = original.metadata.get("search")
    if stats:
        for key in ("total_iterations", "total_feasible"):
            stats[key] = stats.get(key, 0) + proposal.metadata.get("search", {}).get(key, 0)
    return plan, original


def _standard_layout(request):
    """先试配方最少台数，再比较原有独立端口网络。面积下界可排除必败的候选。"""
    plan = layout_production(request)
    snapshot = request.prototype_snapshot
    if not snapshot or not (snapshot.get("mini_zips") or snapshot.get("balancers")) or not plan.feasible:
        return plan, layout_plan(request, plan)
    shared = layout_production(request, shared=True)
    options = LayoutOptions.from_request(request.preferences, len(shared.recipe_runs))
    entities, _ = _build_entities(request, shared, options, template_ports=False)
    network = build_network(request, shared, entities, snapshot, shared=True)
    if network.diagnostics or len(network.variants) == len(entities):
        return plan, layout_plan(request, plan)
    if request.buffer_io and shared.recipe_runs == plan.recipe_runs:
        fresh, _ = _build_entities(request, plan, options, template_ports=False)
        if network == build_network(request, plan, fresh, snapshot):
            return plan, layout_plan(request, plan)
    proposal = _layout_native(request, shared, options, snapshot, shared=True)
    if (request.buffer_io and proposal.metadata["layout_mode"] == "native_snapshot"
            and shared.total_machine_count < plan.total_machine_count):
        return shared, proposal
    size = footprint(proposal)
    lower = sum(row["machine_count"] * min(((r["r"]-r["l"]+1)*(r["t"]-r["b"]+1)
                for r in snapshot["machines"].get(row["machine_id"], {}).get("rotations", ())), default=0)
                for row in plan.recipe_runs)
    if proposal.metadata["layout_mode"] != "native_snapshot" or size["area"] >= lower:
        independent = layout_plan(request, plan)

        def score(bp):
            if bp.metadata["layout_mode"] != "native_snapshot":
                return (float("inf"),)
            box = footprint(bp)
            return box["area"], abs(box["width"] - box["length"]), box["route_length"]

        if score(independent) <= score(proposal):
            result = independent
        else:
            plan, result = shared, proposal
        stats = result.metadata.get("search")
        if stats:
            searches = [b.metadata.get("search", {}) for b in (proposal, independent)]
            for field in ("total_iterations", "total_feasible"):
                stats[field] = sum(search.get(field, 0) for search in searches)
            for search in searches:
                if search.get("dense_diagnostic"):
                    stats.setdefault("dense_diagnostic", search["dense_diagnostic"])
        return plan, result
    return shared, proposal


def generate_from_dict(value: Mapping[str, Any]) -> dict[str, Any]:
    return generate_request(PlanningRequest.from_dict(value))


def generate_request(request: PlanningRequest) -> dict[str, Any]:
    plan, blueprint = _best_layout(request)
    result: dict[str, Any] = {
        "plan": plan.to_dict(),
        "blueprint": None,
        "footprint": None,
        "report": None,
        "blueprint_code": None,
        "blueprint_code_diagnostics": [],
    }
    if plan.feasible:
        result["blueprint"] = blueprint.to_dict() if blueprint is not None else None
        if blueprint is not None:
            report = GeometryValidator().validate(blueprint, snapshot=request.prototype_snapshot)
            report_dict = report.to_dict()
            if not blueprint.entities:
                report_dict["valid"] = False
                report_dict["issues"].append(
                    GeometryIssue("empty_blueprint", "可行方案没有可布局的设备").to_dict()
                )
            result["report"] = report_dict
            if report_dict["valid"]:
                result["footprint"] = footprint(blueprint)
            if report_dict["valid"] and (request.game_version or is_game_rule_package(request)):
                from .blueprint_code import BlueprintCodeError, encode_blueprint

                try:
                    encoded = encode_blueprint(blueprint, request)
                except BlueprintCodeError as exc:
                    result["blueprint_code_diagnostics"] = [str(exc)]
                else:
                    result["blueprint_code"] = encoded.code
                    result["surface"] = encoded.surface.to_dict()
                    if encoded.storage_logistics:
                        result["storage_logistics"] = encoded.storage_logistics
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
