"""按厂界物料聚合仓储，独立核算仓库两侧的端口、运输与分合流吞吐。"""

from collections import defaultdict
from dataclasses import replace
from math import ceil, fsum

from .blueprint import Entity
from .native import Link, _assignments, _port_choices
from .junctions import splitter
from .production import EPSILON
from .transport import normalize_shape, transport_capacity, transport_prototype


STEAM = frozenset(("Product_SteamHi", "Product_SteamLP", "Product_SteamDepleted", "Product_SteamSp"))


def pipe_boundary(side, material):
    return material in STEAM or (side == "inputs" and material == "Product_Exhaust")


def _poses(request, proto, views, key, side, material, rate, outside, inside):
    internal = "outputs" if side == "inputs" else "inputs"
    slots = [(side, material)] * outside + [(internal, material)] * inside
    poses = []
    for view in views:
        l, r, b, t = (view[k] for k in ("l", "r", "b", "t"))
        entity = Entity(key, proto, rotation=view["rot"], width=r-l+1, length=t-b+1,
                        metadata={"native_bounds": [l, r, b, t], "stored_product": material,
                                  "buffer_side": side, "buffer_rate": rate, "external_ports": outside})
        bindings = {s: {material: [p["name"] for p in view["ports"] if p["dir"] == direction and not p["z"]]}
                    for s, direction in (("inputs", "Input"), ("outputs", "Output"))}
        errors = []
        choices = _port_choices(entity, view, bindings, slots, request.product_shapes, errors)
        if not errors:
            poses.extend(replace(entity, ports=ports) for ports in _assignments(choices, set(range(outside, len(slots)))))
    return poses


def _trunks(group, lanes, limit):
    """先保留相邻支路。装不下时对称剪枝回溯，仍无法整分则在容量边界拆流。"""
    if lanes == 1:
        return [group]
    result = [[] for _ in range(lanes)]
    free = [limit] * lanes
    ordered = sorted(group, key=lambda item: -item[2])
    left = 10000

    def place(i):
        nonlocal left
        if i == len(ordered):
            return True
        if left <= 0:
            return False
        left -= 1
        item = ordered[i]
        seen = set()
        for k in range(lanes):
            if free[k] in seen or item[2] > free[k] + EPSILON:
                continue
            seen.add(free[k])
            result[k].append(item)
            free[k] -= item[2]
            if place(i+1):
                return True
            free[k] += item[2]
            result[k].pop()
        return False

    if len(group) < 500 and place(0):
        return result
    result = [[]]
    space = limit
    for owner, port, need in group:
        while need > EPSILON:
            if space <= EPSILON:
                result.append([])
                space = limit
            load = min(need, space)
            result[-1].append((owner, port, load))
            space -= load
            need -= load
    return result


def _stores(snapshot, request, material, shape, lanes):
    # 动态规划先最小化仓数，再最小化总占地。每条干线在两侧都要有足额吞吐。
    options = []
    for proto, definition in snapshot.get("storages", {}).items():
        if material not in definition["products"] or proto in (request.locked_prototypes or ()):
            continue
        view = definition["rotations"][0]
        capacity = min(sum(p["dir"] == role and p["z"] == 0 and normalize_shape(p["shape"]) == shape
                           for p in view["ports"]) for role in ("Input", "Output"))
        area = (view["r"]-view["l"]+1)*(view["t"]-view["b"]+1)
        if capacity:
            options.append((capacity, area, proto))
    if not options:
        return []
    best = [(0, 0, ())]
    for n in range(1, lanes+1):
        best.append(min((count+1, total+area, assignments+((proto, min(cap, n)),))
                        for cap, area, proto in options
                        for count, total, assignments in (best[max(0, n-cap)],)))
    return best[-1][2]


def attach(request, snapshot, remaining, slots, connected, links, extra, diagnostics, shared, *, single=False):
    groups = defaultdict(list)
    for (owner, side, material), rate in remaining.items():
        if rate <= EPSILON:
            continue
        port = next((i for i, slot in enumerate(slots[owner])
                     if slot == (side, material) and i not in connected[owner]), None)
        if port is None and shared:
            port = slots[owner].index((side, material))
        if port is None:
            diagnostics.append(f"{owner} 缺少独立的 {material} 缓冲接口")
            continue
        connected[owner].add(port)
        groups[side, material].append((owner, port, rate))

    for (side, material), group in sorted(groups.items()):
        shape = normalize_shape(request.product_shapes.get(material))
        proto = transport_prototype(shape, request.preferences)
        capacity = transport_capacity(snapshot, proto)
        if not capacity or proto in (request.locked_prototypes or ()):
            diagnostics.append(f"{material} 缓冲仓没有可用的运输原型")
            continue
        limit = min(capacity, snapshot.get("max_port_per_60", capacity))
        # 单台机器也可能提供多个同料口。先按运输上限拆槽，真实端口由后续匹配复核。
        branches = []
        for owner, port, rate in group:
            needed = max(1, ceil((rate-EPSILON)/limit))
            if needed > 1:
                available = max((len(r["ports"]) for machine in snapshot["machines"].values()
                                 for r in machine["rotations"]), default=0)
                if needed > available:
                    diagnostics.append(f"{owner} 的 {material} 至少需要 {needed} 个运输端口")
                    return
            for lane in range(needed):
                if lane:
                    port = len(slots[owner])
                    slots[owner].append((side, material))
                    connected[owner].add(port)
                branches.append((owner, port, min(rate, limit)))
                rate -= limit
        can_split = splitter(request, snapshot, shape)
        lanes = max(1, ceil((fsum(r for _, _, r in group)-EPSILON)/limit))
        trunks = _trunks(branches, lanes, limit) if can_split else [[item] for item in branches]
        stores = _stores(snapshot, request, material, shape, len(trunks))
        if ((pipe_boundary(side, material) or material in getattr(request, "comparison_pipes", ()))
                and can_split and shape == "Pipe"
                and not any(material in s["products"] for s in snapshot.get("storages", {}).values())):
            # 仅原版没有仓型才允许直管。禁止通过锁定仓库绕过缓冲约束。
            from .junctions import _poses as junction_poses

            for route in trunks:
                key = f"header-{len(extra)+1}"
                ports = 1 if single else min(3, len(route))
                extra[key] = junction_poses(can_split, key, material, ports+1)
                for pose in extra[key]:
                    pose.metadata["external_ports"] = 1
                for i, (owner, port, load) in enumerate(route, 1):
                    slot = min(i, ports)
                    ends = (key, owner, slot, port) if side == "inputs" else (owner, key, port, slot)
                    links.append(Link(*ends, material, load, proto, capacity))
            continue
        if not stores:
            diagnostics.append(f"{material} 没有可用的已解锁缓冲仓或匹配端口，请核对仓储快照")
            continue
        for model, count in stores:
            key = f"buffer-{len(extra)+1}"
            views = snapshot["storages"][model]["rotations"]
            routes, trunks = trunks[:count], trunks[count:]
            rate = fsum(r for line in routes for _, _, r in line)
            outside = max(1, ceil((rate-EPSILON)/limit))
            # 进出厂干线满足额定流量后，空闲的厂内端口也可以各带一棵分合流树。
            if not single and len(routes) == 1 and len(routes[0]) >= 4:
                middle = len(routes[0])//2
                both = _poses(request, model, views, key, side, material, rate, outside, 2)
                if both:
                    routes = [routes[0][:middle], routes[0][middle:]]
            poses = _poses(request, model, views, key, side, material, rate, outside, len(routes))
            if not poses:
                diagnostics.append(f"{material} 的仓库端口不足")
                break
            extra[key] = poses
            for slot, route in enumerate(routes, outside):
                for owner, port, load in route:
                    ends = (key, owner, slot, port) if side == "inputs" else (owner, key, port, slot)
                    links.append(Link(*ends, material, load, proto, capacity))
