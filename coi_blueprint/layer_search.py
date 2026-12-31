"""对完整可行解做行列消减，联合重排受影响的接头和跨层运输。"""

from collections import defaultdict
from dataclasses import replace
from itertools import islice, product

from .compact import (DIRECTIONS, _astar, _bounds, _distance, _front, _inside, _routing_grid,
                      candidate, reachable)
from .dense import contacts_ok
from .elevation import (belt_pillars, belt_profile, escape, max_level, pillars, pipe_rule,
                        ramp, transport_rule)


def _bridge(start, end, directions, rule, bodies, layers, bounds):
    """从低到高试完整的桥，升降段和立柱也要检查所有经过的层。"""
    radius = rule["max_pillar_support_radius"]
    blocked = set().union(*layers.values())
    for z in range(1, max_level(rule)+1):
        overhead = bodies | layers[z]
        if directions:
            left, right = [ramp(cell, direction, z) for cell, direction in zip((start, end), directions)]
            # 坡顶沿原方向延伸一格后才允许转弯。
            ends = [(x+dx, y+dy) for (x, y, _), (dx, dy) in zip((left[-1], right[-1]), directions)]
            overhead.update((x, y) for x, y, _ in left+right)
        else:
            if start in layers[z] or end in layers[z]:
                break
            left, right = [[(*xy, level) for level in range(z)] for xy in (start, end)]
            ends = [start, end]
        if any((x, y) in bodies or not _inside((x, y), bounds) or (x, y) in layers[h]
               for x, y, h in left+right):
            break
        if any(xy in overhead or not _inside(xy, bounds) for xy in ends):
            continue
        path = _astar(*ends, overhead, bounds)
        if not path:
            continue
        tiles = [*left, *((x, y, z) for x, y in path), *reversed(right)]
        try:
            if directions:
                _, cells, columns = belt_profile(tiles)
                posts = belt_pillars(columns, radius, blocked)
            else:
                cells = set(tiles)
                posts = pillars(tiles, radius, blocked)
        except ValueError:
            continue
        if any((x, y) in layers[h] for x, y, h in cells):
            continue
        for x, y, h in cells:
            layers[h].add((x, y))
        post_set = set(posts)
        for x, y, h in tiles:
            if (x, y) in post_set:
                for level in range(h):
                    layers[level].add((x, y))
        return tiles
    return None


def route(machines, links, width, length, snapshot, access):
    grid = _routing_grid(machines, links, width, length)
    if not grid:
        return None
    bodies, mouths, paths, pairs, bounds, reserved = grid
    layers = defaultdict(set)
    floor = layers[0] = bodies | reserved
    heights = {}
    rules = {k: transport_rule(snapshot, k.transport) for k in pairs}

    def priority(link):
        rule = rules[link]
        # 熔融槽先占地面通道，坡道次之，最后安排能垂直升降的管道。
        return (0 if not rule else 1 if rule["z_step_length"] else 2, _distance(*pairs[link]))

    for link in sorted(pairs, key=priority):
        start, end = pairs[link]
        floor.difference_update((start, end))
        path = _astar(start, end, floor, bounds)
        if path:
            floor.update(path)
            paths[link] = path
            continue
        rule = rules[link]
        if not rule:
            return None
        directions = None
        if rule["z_step_length"]:
            directions = (DIRECTIONS[machines[link.source].ports[link.output].direction],
                          DIRECTIONS[machines[link.target].ports[link.input].direction])
        lifted = _bridge(start, end, directions, rule, bodies, layers, bounds)
        if not lifted:
            return None
        paths[link] = [(x, y) for x, y, _ in lifted]
        heights[link] = [z for _, _, z in lifted]

    floor -= mouths
    raised = []
    if mouths:
        high = bodies | layers[1]
        ports = {_front(e, i): (e.id, p) for e in machines.values() for i, p in enumerate(e.ports)
                 if _front(e, i) in mouths}
        for cell in sorted(mouths):
            if reachable(cell, floor, bounds, mouths):
                continue
            key, port = ports[cell]
            span = access.get(port.material)
            if not span or not escape(cell, high, bounds, span):
                return None
            raised.append([key, port.id, span])
    result = candidate(machines, paths)
    result.heights = heights
    result.pipe_access = raised
    return result


def _cuts(machines, axis):
    # 以设备起点为阈值平移后半组，允许跨过切口的设备留在前半组。
    boxes = [(e.position[axis], e.position[axis]+e.rotated_size[axis],
              e.position[1-axis], e.position[1-axis]+e.rotated_size[1-axis]) for e in machines.values()]
    points = sorted({x for x, *_ in boxes})
    # 仅初始时贴边的两个矩形可能在平移一格后重叠。
    touching = [(a, b) for a, right, low, high in boxes for b, _, top, bottom in boxes
                if right == b and low < bottom and top < high]
    return [cut for cut in points[1:] if not any(a < cut <= b for a, b in touching)]


def _lanes(grid, bounds, snapshot):
    # 不能升降的线路先在无接头的松弛问题中试走。用可能占用的通道给接头排序。
    bodies, _, _, pairs, _, reserved = grid
    lanes = set()
    for link, (start, end) in pairs.items():
        if pipe_rule(snapshot, link.transport):
            continue
        path = _astar(start, end, (bodies | reserved) - {start, end}, bounds)
        if not path:
            return None
        lanes.update(path)
    return lanes


def _hubs(key, variants, anchor, fixed, links, bodies, bounds, lanes):
    """切口可能穿过单格接头。允许平移一格或转向，优先对接邻居。"""
    adjacent = []
    for edge in links:
        if edge.source == key and edge.target in fixed:
            adjacent.append((edge.output, fixed[edge.target], edge.input, edge.adjacent))
        if edge.target == key and edge.source in fixed:
            adjacent.append((edge.input, fixed[edge.source], edge.output, edge.adjacent))
    options = []
    for dx, dy in ((0, 0), (-1, 0), (0, -1), (1, 0), (0, 1)):
        cell = anchor.x+dx, anchor.y+dy
        if cell in bodies or not _inside(cell, bounds):
            continue
        for pose in variants:
            trial = replace(pose, x=cell[0], y=cell[1])
            distance = int(cell in lanes)*len(bodies)
            for slot, peer, other, direct in adjacent:
                here, there = _front(trial, slot), _front(peer, other)
                if here in lanes:
                    distance += len(bodies)
                if here in bodies or there == cell:
                    p = peer.ports[other]
                    if not direct or there != cell or here != (peer.x+p.offset[0], peer.y+p.offset[1]):
                        break
                else:
                    distance += 1+_distance(here, there)
            else:
                options.append((distance, trial))
    return [p for _, p in sorted(options, key=lambda pair: pair[0])]


def improve(best, network, width, length, snapshot, access, budget):
    if not best or budget <= 0 or not any(transport_rule(snapshot, k.transport) for k in network.links):
        return best, 0
    used = 0
    if _bounds(best.machines.values()) != best.bounds:
        # 即使没有切口，也可以把绕到厂外的运输收回到机器的包围盒内。
        trial = route(best.machines, network.links, width, length, snapshot, access)
        used += 1
        if trial and trial.score < best.score and contacts_ok(trial, snapshot):
            best = trial
    while used < budget:
        base = best
        machines = base.machines
        fixed = {k: e for k, e in machines.items() if e.recipe or (e.width, e.length) != (1, 1)}
        if not fixed:
            break
        xcuts, ycuts = _cuts(fixed, 0), _cuts(fixed, 1)
        internal = [k for k in network.links if k.source in fixed and k.target in fixed]
        shifts = [*product(xcuts, ycuts), *((x, None) for x in xcuts), *((None, y) for y in ycuts)]
        for cx, cy in shifts:
            moved = {k: replace(e, x=e.x-int(cx is not None and e.x >= cx),
                                y=e.y-int(cy is not None and e.y >= cy)) for k, e in machines.items()}
            rigid = {k: moved[k] for k in fixed}
            bounds = _bounds(rigid.values())
            l, t, r, b = bounds
            if ((r-l)*(b-t), abs((r-l)-(b-t))) > best.score[:2]:
                continue
            grid = _routing_grid(rigid, internal, width, length)
            if not grid:
                continue
            bodies = grid[0]
            lanes = _lanes(grid, bounds, snapshot)
            if lanes is None:
                continue
            choices = []
            for key, e in moved.items():
                if key in rigid:
                    continue
                if (cx is None or abs(e.x-cx) > 1) and (cy is None or abs(e.y-cy) > 1):
                    choices.append([e])
                    continue
                options = _hubs(key, network.variants[key], e, rigid, network.links, bodies, bounds, lanes)
                if not options:
                    break
                choices.append(options)
            else:
                for hubs in islice(product(*choices), max(8, budget//len(shifts))):
                    used += 1
                    trial = route(rigid | {h.id: h for h in hubs}, network.links,
                                  width, length, snapshot, access)
                    if trial and trial.score < best.score and contacts_ok(trial, snapshot):
                        best = trial
                    if used >= budget:
                        return best, used
        if best is base:
            break
    return best, used
