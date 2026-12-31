"""用快照中的正反向升降机把一条带拆成两段地面接线和一段高架带。"""

from dataclasses import replace

from .blueprint import Entity, Port
from .compact import DIRECTIONS
from .elevation import max_level, transport_rule
from .native import Network
from .transport import normalize_shape


def pair(request, edge, z):
    snapshot = request.prototype_snapshot
    rule = transport_rule(snapshot, edge.transport)
    if not rule or not rule["z_step_length"] or not 1 <= z <= max_level(rule):
        return None
    shape = normalize_shape(request.product_shapes.get(edge.material))
    ids = (f"LiftIoPortShape_{shape}_{z}", f"LiftIoPortShape_{shape}__{z}")
    for proto in ids:
        lift = snapshot.get("lifts", {}).get(proto)
        if not lift or proto in (request.locked_prototypes or ()) or edge.rate > lift["capacity"]:
            return None
    return ids


def _poses(snapshot, proto, key, product):
    lift = snapshot["lifts"][proto]
    poses = []
    for view in lift["rotations"]:
        l, r, b, t = (view[k] for k in ("l", "r", "b", "t"))
        ports = []
        for p in sorted(view["ports"], key=lambda p: p["dir"]):
            direction = DIRECTIONS.index((p["dx"], -p["dy"]))
            offset = (p["x"]-l, t-p["y"], p["z"])
            ports.append(Port(p["name"], offset, direction, lift["capacity"], product, key))
        poses.append(Entity(key, proto, rotation=view["rot"], width=r-l+1, length=t-b+1,
                            levels=1+max(p.offset[2] for p in ports), ports=ports,
                            metadata={"native_bounds": [l, r, b, t]}))
    return poses


def expand(network, request, spans):
    """只接收原线路序号和高度。回读时从头推导原型、端口、三段流量及可用朝向。"""
    if not isinstance(spans, list) or any(not isinstance(s, list) or len(s) != 2
                                          or any(type(i) is not int for i in s) for s in spans):
        raise ValueError("升降机清单格式无效")
    levels = dict(spans)
    if len(levels) != len(spans) or any(not 0 <= i < len(network.links) for i in levels):
        raise ValueError("升降机线路重复或越界")
    variants = network.variants.copy()
    links = []
    for i, edge in enumerate(network.links):
        if i not in levels:
            links.append(edge)
            continue
        models = pair(request, edge, levels[i])
        if not models:
            raise ValueError("缺少满足高度、科技与吞吐的升降机")
        up, down = f"lift-{i}-up", f"lift-{i}-down"
        for model, key in zip(models, (up, down)):
            variants[key] = _poses(request.prototype_snapshot, model, key, edge.material)
        links.extend((replace(edge, target=up, input=0),
                      replace(edge, source=up, output=1, target=down, input=0, adjacent=False),
                      replace(edge, source=down, output=1)))
    return Network(variants, links, network.diagnostics, network.reflections)
