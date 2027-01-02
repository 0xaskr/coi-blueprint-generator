"""高位进料口。搜索时给贴口升降机预留位置，出码前还原并独立核对两台原版设备。"""

from dataclasses import replace

from . import lifts
from .elevation import max_level, transport_rule
from .transport import available_transport, normalize_shape


def _inlet(request, view):
    high = [p for p in view["ports"] if p["z"]]
    if len(high) != 1:
        return None
    p = high[0]
    if p["dir"] != "Input" or p.get("transport_only", True):
        return None
    x, y = p["x"] + p["dx"], p["y"] + p["dy"]
    if view["l"] <= x <= view["r"] and view["b"] <= y <= view["t"]:
        return None
    snapshot = request.prototype_snapshot
    shape = normalize_shape(p["shape"])
    proto = f"LiftIoPortShape_{shape}_{p['z']}"
    if proto not in snapshot.get("lifts", {}) or proto in (request.locked_prototypes or ()):
        return None
    rule = transport_rule(snapshot, available_transport(shape, request, snapshot))
    if rule and 0 < p["z"] <= max_level(rule):
        return p, proto


def _reserve(view, port, lift):
    # 升降机两格沿入口外法线排列。临时矩形封到二者较高的屋顶，禁止穿过预留格。
    x, y = port["x"] + 2*port["dx"], port["y"] + 2*port["dy"]
    l, r = min(view["l"], x), max(view["r"], x)
    b, t = min(view["b"], y), max(view["t"], y)
    top = max(v.get("top_z_exclusive", 6) for v in [view, *lift["rotations"]])
    return dict(view, l=l, r=r, b=b, t=t, top_z_exclusive=top,
                column_heights=[top] * ((r-l+1)*(t-b+1)),
                cells=[*view.get("cells", ()), [x, y], [x-port["dx"], y-port["dy"]]],
                ports=[dict(p, x=x, y=y, z=0) if p is port else p for p in view["ports"]])


def prepare(request, plan):
    """仅处理每种朝向都能贴接、每张配方都使用同一独占高位入口的设备。"""
    snapshot = request.prototype_snapshot
    if not request.buffer_io or not snapshot.get("max_port_per_60"):
        return request
    changed = {}
    for key in {r["machine_id"] for r in plan.recipe_runs}:
        machine = snapshot["machines"].get(key)
        if not machine or not machine["rotations"]:
            continue
        views = machine["rotations"] + machine.get("reflections", [])
        pairs = [_inlet(request, view) for view in views]
        if not all(pairs):
            continue
        port, proto = pairs[0]
        if (any(p["name"] != port["name"] or model != proto for p, model in pairs)
                or any([port["name"]] not in recipe["inputs"].values() for recipe in machine["recipes"].values())):
            continue
        reserved = [_reserve(v, p, snapshot["lifts"][proto]) for v, (p, _) in zip(views, pairs)]
        n = len(machine["rotations"])
        changed[key] = dict(machine, rotations=reserved[:n], reflections=reserved[n:])
    if not changed:
        return request
    return replace(request, prototype_snapshot=dict(snapshot, machines=snapshot["machines"] | changed))


def expand(network, request, blueprint=None):
    """从最终分合流树重建高位直连。生成时同步还原实体，校验时仅使用原型与生产网络。"""
    if network.diagnostics:
        return
    snapshot = request.prototype_snapshot
    if blueprint:
        entities = {e.id: e for e in blueprint.entities}
        lines = {line.id: line for line in blueprint.connections}
    for i, edge in enumerate(network.links.copy()):
        target = network.variants[edge.target][0]
        if not target.recipe or not target.ports[edge.input].offset[2]:
            continue
        model = snapshot["machines"][target.prototype]
        inlet = _inlet(request, model["rotations"][0])
        if not inlet or edge.rate > snapshot["lifts"][inlet[1]]["capacity"]:
            raise ValueError(f"{target.id} 高位入口缺少满足科技、高度和吞吐量的升降机")
        key = f"inlet-lift-{i+1}"
        poses = lifts._poses(snapshot, inlet[1], key, edge.material)
        network.variants[key] = poses
        network.links[i] = replace(edge, target=key, input=0)
        network.links.append(replace(edge, source=key, output=1, adjacent=True))
        if not blueprint:
            continue

        combined = entities[edge.target]
        options = network.variants[edge.target] + network.reflections.get(edge.target, [])
        machine = next(p for p in options if p.rotation == combined.rotation and p.mirror == combined.mirror
                       and [v.id for v in p.ports] == [v.id for v in combined.ports])
        old_l, _, _, old_t = combined.metadata["native_bounds"]
        l, _, _, t = machine.metadata["native_bounds"]
        machine = replace(machine, x=combined.x+l-old_l, y=combined.y+old_t-t)
        port = machine.ports[edge.input]
        lift = next(p for p in poses if p.ports[0].direction == port.direction)
        line = lines[f"line-{i+1}"]
        x, y, _ = line.path[-1]
        lift = replace(lift, x=x-lift.ports[0].offset[0], y=y-lift.ports[0].offset[1])
        blueprint.entities[blueprint.entities.index(combined)] = machine
        blueprint.entities.append(lift)
        blueprint.height = max(blueprint.height, lift.levels)
        path = [(e.x+p.offset[0], e.y+p.offset[1], p.offset[2]) for e, p in ((lift, lift.ports[1]), (machine, port))]
        blueprint.connections.append(replace(line, id=f"line-{len(network.links)}", source_entity=key,
                                             source_port=lift.ports[1].id, path=path))
        line.target_entity, line.target_port = key, lift.ports[0].id
