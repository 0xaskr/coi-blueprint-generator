"""把每台机器的物料账匹配到互斥的原版端口，保留可供布局选择的朝向。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from math import ceil, gcd
from typing import Any, Mapping

from .blueprint import Blueprint, Entity, Port
from .production import EPSILON, PlanningRequest, ProductionPlan, plan_production
from .transport import available_transport, normalize_shape, transport_capacity


@dataclass(frozen=True)
class Link:
    source: str
    target: str
    output: int
    input: int
    material: str
    rate: float
    transport: str
    capacity: float
    adjacent: bool = False


@dataclass
class Network:
    variants: dict[str, list[Entity]]
    links: list[Link]
    diagnostics: list[str]
    reflections: dict[str, list[Entity]] = field(default_factory=dict)

    def with_reflections(self) -> Network:
        if not self.reflections:
            return self
        variants = {k: poses + self.reflections.get(k, []) for k, poses in self.variants.items()}
        return Network(variants, self.links, self.diagnostics)


def _parallel(request, plan):
    """一对一物料无法整分到现有端口时并联低负载机器，并重新检查严格预算。"""
    snapshot = request.prototype_snapshot
    if not plan.feasible or not snapshot:
        return plan
    producers, consumers = defaultdict(list), defaultdict(list)
    counts = {}
    for row in plan.recipe_runs:
        machine = snapshot["machines"].get(row["machine_id"], {})
        binding = machine.get("recipes", {}).get(row["source_recipe_id"])
        if not binding:
            return plan
        key = row["recipe_id"]
        counts[key] = row["machine_count"]
        for side, rates, groups in (("inputs", "input_rates", consumers), ("outputs", "output_rates", producers)):
            for material in row[rates]:
                groups[material].append((key, len(set(binding[side].get(material, [])))))
    channels = []
    for material, sources in producers.items():
        if (len(sources) != 1 or len(consumers[material]) != 1
                or plan.net_outputs.get(material) or plan.external_inputs.get(material)):
            continue
        channels.append((*sources[0], *consumers[material][0]))
    # 数量只会增加到本连通分量原有最大值。按相同利用率拆分时，
    # a→b 的每台上游最多需要 ceil((b-gcd(a,b))/a)+1 个出口。
    original = counts.copy()
    changed = True
    while changed:
        changed = False
        for src, outputs, dst, inputs in channels:
            a, b = counts[src], counts[dst]
            if a == b or not outputs or not inputs:
                continue
            common = gcd(a, b)
            if b-common > a*(outputs-1) or a-common > b*(inputs-1):
                counts[src] = counts[dst] = max(a, b)
                changed = True
    # 独立供料源只有一个出口时，按下游每台的实际需求分机，不强制均分。
    # 仅处理不消耗其他自产物料的源头，避免改变已建立的内部配比。
    fractions = {}
    rows = {r["recipe_id"]: r for r in plan.recipe_runs}
    for key, row in rows.items():
        if any(plan.internal_flow[m] - plan.external_inputs.get(m, 0) > EPSILON for m in row["input_rates"]):
            continue
        used = [m for m in row["output_rates"] if plan.internal_flow.get(m, 0) > plan.external_inputs.get(m, 0)]
        if len(used) != 1:
            continue
        material, = used
        if producers[material] != [(key, 1)] or plan.external_inputs.get(material):
            continue
        total = row["output_rates"][material]
        parts = []
        for dest, _ in consumers[material]:
            per_machine = rows[dest]["input_rates"][material] / counts[dest] / total
            parts.extend([per_machine] * counts[dest])
        extra = 1 - sum(parts)
        if extra > EPSILON:
            parts.append(extra)
        if len(parts) <= 1:
            continue
        loads = []
        for fraction in parts:
            n = max(1, ceil(fraction * row["machine_equivalents"] - EPSILON))
            loads.extend([fraction/n] * n)
        if len(loads) >= counts[key]:
            counts[key] = len(loads)
            fractions[key] = loads
    if counts == original:
        result = plan
    else:
        result = plan_production(request, minimum_counts=counts)
    if not result.feasible:
        plan.diagnostics.append("并联直连所需的额外设备超出预算，保留原生产计划")
        return plan
    if counts != original:
        result.diagnostics.append(f"为匹配独立端口，已增加 {sum(counts.values())-sum(original.values())} 台并联设备并重新核算功率")
    for row in result.recipe_runs:
        key = row["recipe_id"]
        if key in fractions:
            row["load_fractions"] = fractions[key]
    return result


def layout_production(request: PlanningRequest, *, shared=False) -> ProductionPlan:
    """沿用生产规划的工艺，只有缺原版端口时才在有端口的配方中重新规划。"""
    plan = plan_production(request)
    if not request.prototype_snapshot or not request.targets:
        return plan
    machines = request.prototype_snapshot["machines"]
    if not plan.feasible or any(row["source_recipe_id"] not in machines.get(row["machine_id"], {}).get("recipes", {})
                                for row in plan.recipe_runs):
        supported = [recipe for recipe in request.recipes
                     if (recipe.source_recipe_id or recipe.id) in machines.get(recipe.machine, {}).get("recipes", {})]
        if not supported or len(supported) == len(request.recipes):
            return plan
        request = replace(request, recipes=supported)
        native = plan_production(request)
        if not native.feasible:
            return plan
        plan = native
    return plan if shared else _parallel(request, plan)


def _assignments(choices: list[list[Port]], connected: set[int]):
    """求二分匹配。同一组外接端口的物料排列不影响占格，只保留一个。"""
    order = sorted(range(len(choices)), key=lambda i: (len(choices[i]), i))
    selected: dict[int, Port] = {}
    seen = set()

    def visit(used):
        if len(selected) == len(order):
            signature = (frozenset(used), tuple(selected[i].id for i in sorted(connected)))
            if signature not in seen:
                seen.add(signature)
                yield [selected[i] for i in range(len(order))]
            return
        index = order[len(selected)]
        for port in choices[index]:
            name = port.id.rsplit("@", 1)[1]
            if name in used:
                continue
            selected[index] = port
            yield from visit(used | {name})
            del selected[index]

    yield from visit(set())


def _port_choices(entity, rotation, bindings, slots, shapes, diagnostics, *, docked=False, locked=()):
    raw_by_name = defaultdict(list)
    for raw in rotation["ports"]:
        raw_by_name[raw["name"]].append(raw)
    choices = []
    for side, material in slots:
        role, prefix = ("Input", "in") if side == "inputs" else ("Output", "out")
        names = sorted(set(bindings[side].get(material, [])))
        label = f"{entity.id} {role} {material}"
        if not names:
            diagnostics.append(f"{label} 缺少原版端口关联")
        ports = []
        for name in names:
            if len(raw_by_name[name]) != 1:
                diagnostics.append(f"{label} 的原版端口 {name} 缺失或名称重复")
                continue
            raw = raw_by_name[name][0]
            if raw["dir"] != role:
                diagnostics.append(f"{label} 的原版端口 {name} 方向类型为 {raw['dir']}")
                continue
            shape = normalize_shape(shapes.get(material))
            if shape is None or normalize_shape(raw["shape"]) != shape:
                diagnostics.append(f"{label} 的原版端口 {name} 形状 {raw['shape']} 与物料不匹配")
                continue
            direction = {(0, -1): 0, (1, 0): 1, (0, 1): 2, (-1, 0): 3}.get((raw["dx"], -raw["dy"]))
            if direction is None:
                diagnostics.append(f"{label} 的原版端口 {name} 朝向无效")
                continue
            offset = (raw["x"] - rotation["l"], rotation["t"] - raw["y"], raw["z"])
            port = Port(f"{prefix}:{material}@{name}", offset, direction, material=material, entity_id=entity.id)
            if raw["z"]:
                lift = f"LiftIoPortShape_{shape}_{raw['z']}"
                location = f"机器 {entity.prototype} 的原版端口 {port.id} 位于 z={raw['z']}"
                if lift in locked:
                    diagnostics.append(f"{location}，尚未解锁传送带升降机")
                elif not (docked and side == "inputs"):
                    diagnostics.append(f"{location}，缺少可贴接的升降机或未启用自动地块")
            ports.append(port)
        choices.append(ports)
    return choices


def mouth_distance(port, view):
    """端口若在凹口内，沿法向穿过本机连续空地，到达格框外的第一格。"""
    x, y, z = port.offset
    cells = view.get("cells")
    if z or not cells:
        return 1
    x, y = view["l"]+x, view["t"]-y
    dx, dy = ((0, 1), (1, 0), (0, -1), (-1, 0))[port.direction]
    steps = 1
    while view["l"] <= x+dx <= view["r"] and view["b"] <= y+dy <= view["t"]:
        x, y = x+dx, y+dy
        if [x, y] in cells:
            return 1
        steps += 1
    return steps


def recessed_cells(entity, port, snapshot):
    """从设备端口向外的地面引线，不含格框外第一格。校验阶段按原型独立重算。"""
    model = (snapshot or {}).get("machines", {}).get(entity.prototype)
    if not model or "native_bounds" not in entity.metadata:
        return []
    views = model.get("reflections" if entity.mirror else "rotations", ())
    view = next((v for v in views if v["rot"] == entity.rotation), None)
    if not view:
        return []
    dx, dy = ((0, -1), (1, 0), (0, 1), (-1, 0))[port.direction]
    x, y, _ = port.offset
    return [(entity.x+x+i*dx, entity.y+y+i*dy, 0) for i in range(1, mouth_distance(port, view))]


def build_network(request: PlanningRequest, plan: ProductionPlan, entities: list[Entity],
                  snapshot: Mapping[str, Any], *, shared=False, feeds=(), single=False, docked=False) -> Network:
    """按生产计划的平均负载拆分流量。剩余的每一份进出料也需要可用的独立端口。"""
    shared = shared and bool(snapshot.get("mini_zips"))
    rows = {row["recipe_id"]: row for row in plan.recipe_runs}
    slots = defaultdict(list)
    remaining = {}
    suppliers, consumers = defaultdict(list), defaultdict(list)
    diagnostics = []
    links = []
    indexes = defaultdict(int)
    for entity in entities:
        row = rows[entity.recipe]
        fractions = row.get("load_fractions")
        fraction = fractions[indexes[entity.recipe]] if fractions else 1 / row["machine_count"]
        indexes[entity.recipe] += 1
        for side, rates, groups in (("inputs", "input_rates", consumers), ("outputs", "output_rates", suppliers)):
            for material, rate in sorted(row[rates].items()):
                if snapshot.get("products", {}).get(material, {}).get("type") == "VirtualProductProto":
                    continue
                slots[entity.id].append((side, material))
                groups[material].append(entity.id)
                remaining[entity.id, side, material] = rate * fraction

    connected = defaultdict(set)
    physical = {}
    if shared and not single and len(rows) > 2:
        for e in entities:
            binding = snapshot["machines"].get(e.prototype, {}).get("recipes", {}).get(rows[e.recipe]["source_recipe_id"])
            if binding:
                for side, m in slots[e.id]:
                    names = set(binding[side].get(m, ()))
                    other = set().union(*(binding[side].get(material, ()) for direction, material in slots[e.id]
                                          if direction == side and material != m))
                    physical[e.id, side, m] = len(names-other)

    def use(machine, side, material, flow):
        index = slots[machine].index((side, material))
        if index in connected[machine] and (not shared or physical.get((machine, side, material), 0) > 1):
            index = len(slots[machine])
            slots[machine].append((side, material))
        connected[machine].add(index)
        remaining[machine, side, material] -= flow
        return index

    sinks = {e.id for e in entities if rows[e.recipe]["source_recipe_id"] == "SmokeStackExhaust"}
    for material in sorted(consumers):
        if sinks:
            consumers[material].sort(key=sinks.__contains__)
        demand = plan.internal_flow[material] - plan.external_inputs.get(material, 0)
        if demand <= EPSILON:
            continue
        proto = available_transport(request.product_shapes.get(material), request, snapshot)
        if not proto and request.preferences.get("transport_tier") == "auto":
            diagnostics.append(f"物料 {material} 缺少已解锁且容量可核验的运输原型")
            continue
        capacity = transport_capacity(snapshot, proto) if proto else None
        if capacity is None:
            diagnostics.append(f"物料 {material} 的原版运输原型 {proto or '未知'} 缺少有效快照容量")
            continue
        if request.locked_prototypes and proto in request.locked_prototypes:
            diagnostics.append(f"物料 {material} 的运输原型 {proto} 尚未解锁")
            continue
        locked = request.locked_recipes.get(material)
        if locked:
            recipes = {e.id: e.recipe for e in entities}
            suppliers[material].sort(key=lambda key: recipes[key] != locked)
        sources = iter(suppliers[material])
        source = next(sources, None)
        for target in consumers[material]:
            while demand > EPSILON and remaining[target, "inputs", material] > EPSILON and source is not None:
                if source == target:
                    diagnostics.append(f"物料 {material} 需要单机回流，当前布局未处理")
                    break
                flow = min(demand, remaining[source, "outputs", material], remaining[target, "inputs", material])
                if flow > capacity + EPSILON:
                    diagnostics.append(f"物料 {material} 的流量 {flow:g}/min 超过 {proto} 的容量 {capacity:g}/min")
                out_slot = use(source, "outputs", material, flow)
                in_slot = use(target, "inputs", material, flow)
                links.append(Link(source, target, out_slot, in_slot, material, flow, proto, capacity))
                demand -= flow
                if remaining[source, "outputs", material] <= EPSILON:
                    source = next(sources, None)
        if demand > EPSILON:
            diagnostics.append(f"内部物料 {material} 还有 {demand:g}/min 未连接")

    for (machine, side, material), rate in remaining.items():
        if (rate > EPSILON and slots[machine].index((side, material)) in connected[machine]
                and not (request.buffer_io and shared and physical.get((machine, side, material), 0) <= 1)):
            slots[machine].append((side, material))

    # 在选择物理端口前声明要共用的外供。与内部连接一样，重新按原计划算每一支的负荷。
    extra = {}
    if request.buffer_io:
        from .buffers import attach

        if feeds:
            return Network({}, [], ["仓储模式不可绕过仓库合并外供"])
        attach(request, snapshot, remaining, slots, connected, links, extra, diagnostics, shared, single=single)
    if feeds:
        from .junctions import _poses
        if not isinstance(feeds, (list, tuple)) or len(feeds) > len(slots)*3:
            return Network({}, [], ["外供分流条目无效"])
        for i, feed in enumerate(feeds):
            if (not isinstance(feed, (list, tuple)) or len(feed) != 3 or not all(isinstance(v, str) for v in feed)
                    or feed[0] == feed[1] or not shared):
                return Network({}, [], ["外供分流条目无效"])
            a, b, material = feed
            rates = [remaining.get((k, "inputs", material), 0) for k in (a, b)]
            shape = request.product_shapes.get(material)
            proto = snapshot["mini_zips"].get(normalize_shape(shape))
            transport = available_transport(shape, request, snapshot) if shape else None
            capacity = transport_capacity(snapshot, transport) if transport else None
            if (not proto or not capacity or min(rates) <= EPSILON or sum(rates) > capacity + EPSILON
                    or sum(rates) > snapshot.get("max_port_per_60", 0) + EPSILON
                    or {proto["id"], transport} & set(request.locked_prototypes or ())):
                return Network({}, [], ["外供分流端口、负荷或科技不满足要求"])
            key = f"supply-{i+1}"
            extra[key] = _poses(proto, key, material, 3)
            for pose in extra[key]:
                pose.metadata["external_input"] = pose.ports[0].id
            for j, (target, rate) in enumerate(zip((a, b), rates), 1):
                port = slots[target].index(("inputs", material))
                if port in connected[target]:
                    return Network({}, [], ["外供分流与已有线路共用端口"])
                connected[target].add(port)
                remaining[target, "inputs", material] = 0
                links.append(Link(key, target, j, port, material, rate, transport, capacity))

    variants, reflections = {}, {}
    for entity in entities:
        machine = snapshot["machines"].get(entity.prototype)
        if not machine or not machine["rotations"]:
            diagnostics.append(f"机器 {entity.prototype} 缺少原版占格和端口")
            continue
        source_id = rows[entity.recipe]["source_recipe_id"]
        bindings = machine["recipes"].get(source_id)
        if bindings is None:
            diagnostics.append(f"机器 {entity.prototype} 缺少原版配方 {source_id} 的端口关联")
            continue
        poses = []
        errors = []
        views = [(False, r) for r in machine["rotations"]] + [(True, r) for r in machine.get("reflections", [])]
        for mirror, rotation in sorted(views, key=lambda pair: (pair[0], pair[1]["rot"])):
            l, r, b, t = (rotation[key] for key in ("l", "r", "b", "t"))
            rotated = replace(entity, x=0, y=0, mirror=mirror, rotation=rotation["rot"], width=r-l+1, length=t-b+1,
                              metadata={"native_bounds": [l, r, b, t]})
            failures = []
            choices = _port_choices(rotated, rotation, bindings, slots[entity.id], request.product_shapes, failures,
                                    docked=docked, locked=request.locked_prototypes or ())
            if not poses and not errors:
                entity.width, entity.length = rotated.width, rotated.length
                entity.metadata = rotated.metadata
                # 预览只展示能互斥绑定的端口。缺少独立出口时保留原诊断，不伪造重复出口。
                entity.ports = []
                if failures:
                    entity.ports = next(_assignments([ports for ports in choices if ports], set()), [])
            if failures:
                errors.extend(failures)
                continue
            for ports in _assignments(choices, connected[entity.id]):
                choices_for_pose = reflections.setdefault(entity.id, []) if mirror else poses
                mouths = {p.id: n for i, p in enumerate(ports)
                          if i not in connected[entity.id] and (n := mouth_distance(p, rotation)) > 1}
                meta = rotated.metadata | {"mouth_distances": mouths} if mouths else rotated.metadata
                choices_for_pose.append(replace(rotated, ports=ports, metadata=meta))
        if poses:
            variants[entity.id] = poses
            entity.ports = poses[0].ports
        else:
            materials = "、".join(material for _, material in slots[entity.id])
            diagnostics.extend(errors or [f"设备 {entity.id} 的 {materials} 没有足够的独立端口，需要分合流或调整外供"])
    network = Network(variants | extra, links, list(dict.fromkeys(diagnostics)), reflections)
    if (shared or request.buffer_io) and not diagnostics:
        from .junctions import expand

        expand(network, request, snapshot)
    # Any ↔ Any 没有指定输送方向。两个 MiniZip 之间必须有定向运输。
    if snapshot.get("max_port_per_60") and not network.diagnostics:
        def allowed(key, index):
            pose = network.variants[key][0]
            if pose.prototype in snapshot.get("balancers", {}):
                return False
            if not pose.recipe and "stored_product" not in pose.metadata:
                node = next(v for v in snapshot["mini_zips"].values() if v["id"] == pose.prototype)
                return all(not p.get("transport_only", True) for r in node["rotations"] for p in r["ports"])
            options = network.variants[key] + network.reflections.get(key, [])
            names = {p.ports[index].id.rsplit("@", 1)[-1] for p in options}
            definition = snapshot.get("storages", {}).get(pose.prototype) or snapshot["machines"][pose.prototype]
            return all(not p.get("transport_only", True)
                       for r in definition["rotations"] + definition.get("reflections", [])
                       for p in r["ports"] if p["name"] in names)

        network.links = [
            replace(k, adjacent=bool((network.variants[k.source][0].recipe or network.variants[k.target][0].recipe
                                      or "stored_product" in network.variants[k.source][0].metadata
                                      or "stored_product" in network.variants[k.target][0].metadata)
                                     and allowed(k.source, k.output) and allowed(k.target, k.input)))
            for k in network.links
        ]
        for k in network.links:
            if k.rate > snapshot["max_port_per_60"] + EPSILON:
                network.diagnostics.append(f"{k.material} 超过端口吞吐上限")
    return network


def verify_network(blueprint: Blueprint, network: Network) -> str | None:
    """独立检查允许的机器变换和每条实物流，避免重复运行优化器。"""
    if network.diagnostics:
        return "。".join(network.diagnostics)
    network = network.with_reflections()
    machines = {entity.id: entity for entity in blueprint.entities}
    if len(machines) != len(blueprint.entities) or machines.keys() != network.variants.keys():
        return "蓝图设备与生产计划不一致"
    for key, entity in machines.items():
        if not any(entity == replace(option, x=entity.x, y=entity.y) for option in network.variants[key]):
            return f"设备变换或端口绑定与当前原型快照不一致，{key}"
    lines = {c.id: c for c in blueprint.connections}
    if len(blueprint.connections) != len(network.links):
        return "蓝图线路数量与生产计划不一致"
    for i, link in enumerate(network.links, 1):
        line = lines.get(f"line-{i}")
        if (not line or (len(line.path) == 2 and not link.adjacent) or line.source_entity != link.source or line.target_entity != link.target
                or line.source_port != machines[link.source].ports[link.output].id
                or line.target_port != machines[link.target].ports[link.input].id
                or (line.material, line.flow, line.capacity, line.transport)
                != (link.material, link.rate, link.capacity, link.transport)):
            return f"线路 {i} 的端口、流量、运输原型或容量不一致"
    return None


def actual_contacts(entities, snapshot):
    """遍历快照中的全部原版端口，包括没有绑定到生产配方的端口。"""
    definitions = snapshot["machines"] | snapshot.get("storages", {}) | {p["id"]: p for p in snapshot.get("mini_zips", {}).values()}
    definitions.update(snapshot.get("lifts", {}))
    definitions.update(snapshot.get("balancers", {}))
    mouths = defaultdict(list)
    for e in entities:
        rot = next(r for r in definitions[e.prototype]["reflections" if e.mirror else "rotations"] if r["rot"] == e.rotation)
        for p in rot["ports"]:
            if not p.get("transport_only", True):
                point = e.x + p["x"] - rot["l"], e.y + rot["t"] - p["y"], e.z + p["z"]
                mouths[point].append(((e.id, p["name"]), p))
    matched = set()
    for (x, y, z), ports in mouths.items():
        for start, p in ports:
            if p["dir"] == "Input":
                continue
            for end, q in mouths.get((x+p["dx"], y-p["dy"], z), ()):
                if (start[0] != end[0] and normalize_shape(p["shape"]) == normalize_shape(q["shape"])
                        and p["dx"] == -q["dx"] and p["dy"] == -q["dy"]
                        and (p["dir"], q["dir"]) in (("Output", "Input"), ("Output", "Any"), ("Any", "Input"))):
                    matched.add((start, end))
    return matched


def check_contacts(blueprint: Blueprint, snapshot) -> str | None:
    """原版会连接相邻的可配对端口，连配方没有选中的空闲口也要核对。"""
    if not snapshot.get("max_port_per_60"):
        return None
    declared = {
        ((c.source_entity, c.source_port.rsplit("@", 1)[-1]), (c.target_entity, c.target_port.rsplit("@", 1)[-1]))
        for c in blueprint.connections if len(c.path) == 2
    }
    matched = actual_contacts(blueprint.entities, snapshot)
    if matched != declared:
        return "相邻原版端口与计划直连不一致，请检查空闲端口"
    return None
