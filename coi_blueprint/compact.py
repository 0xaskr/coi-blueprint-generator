"""紧凑布局。按连接关系逐台扩展，比较实际包围盒，再局部退火。"""

from __future__ import annotations

from collections.abc import Container
from dataclasses import dataclass, field, replace
from heapq import heappop, heappush, nsmallest
from itertools import chain
from math import exp, inf, isqrt
from random import Random

from .blueprint import Blueprint, Connection, Entity
from .native import Link, Network
from .junctions import spine

Cell = tuple[int, int]
Bounds = tuple[int, int, int, int]
DIRECTIONS = ((0, -1), (1, 0), (0, 1), (-1, 0))


def footprint(blueprint: Blueprint) -> dict[str, int] | None:
    if not blueprint.entities:
        return None
    left = min(e.x for e in blueprint.entities)
    top = min(e.y for e in blueprint.entities)
    right = max(e.x + e.rotated_size[0] for e in blueprint.entities)
    bottom = max(e.y + e.rotated_size[1] for e in blueprint.entities)
    distance = 0
    for line in blueprint.connections:
        for x, y, _ in line.path:
            left, top = min(left, x), min(top, y)
            right, bottom = max(right, x + 1), max(bottom, y + 1)
        distance += sum(abs(a[0]-b[0]) + abs(a[1]-b[1]) + abs(a[2]-b[2]) for a, b in zip(line.path, line.path[1:]))
    width, length = right - left, bottom - top
    return dict(x=left, y=top, width=width, length=length, area=width*length,
                machine_area=sum(e.width*e.length for e in blueprint.entities), route_length=distance)


def _neighbors(cell):
    x, y = cell
    for dx, dy in DIRECTIONS:
        yield x + dx, y + dy


def _inside(cell, bounds):
    x, y = cell
    l, t, r, b = bounds
    return l <= x < r and t <= y < b


def _distance(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def _astar(start: Cell, end: Cell, blocked: set[Cell], bounds: Bounds) -> list[Cell] | None:
    """端口前一格为运输起终点。以曼哈顿距离作下界，同距离少转弯优先。"""
    if start == end:
        return [start]
    queue = [(_distance(start, end), 0, 0, start, None)]
    previous = {start: None}
    cost = {start: (0, 0)}
    while queue:
        _, turns, steps, current, direction = heappop(queue)
        if cost[current] != (steps, turns):
            continue
        if current == end:
            path = []
            while current is not None:
                path.append(current)
                current = previous[current]
            return path[::-1]
        for d, cell in enumerate(_neighbors(current)):
            if cell in blocked or not _inside(cell, bounds):
                continue
            bend = turns + int(direction is not None and d != direction)
            if cell in cost and cost[cell] <= (steps+1, bend):
                continue
            cost[cell] = steps+1, bend
            previous[cell] = current
            heappush(queue, (steps+1+_distance(cell, end), bend, steps+1, cell, d))
    return None


def reachable(start: Cell, obstacles: Container[Cell], bounds: Bounds, mouths: set[Cell]) -> bool:
    """检查外接口是否与包围盒外部连通，避免把它封在设备或线路中间。"""
    if start in obstacles:
        return False
    todo = [start]
    seen = {start}
    while todo:
        cell = todo.pop()
        if not _inside(cell, bounds):
            return True
        for neighbor in _neighbors(cell):
            if neighbor not in seen and neighbor not in mouths and neighbor not in obstacles:
                todo.append(neighbor)
                seen.add(neighbor)
    return False


def _front(e, i):
    p = e.ports[i]
    dx, dy = DIRECTIONS[p.direction]
    steps = e.metadata.get("mouth_distances", {}).get(p.id, 1)
    return e.x + p.offset[0] + dx*steps, e.y + p.offset[1] + dy*steps


def _bounds(entities, points=()):
    left = min(e.x for e in entities)
    top = min(e.y for e in entities)
    right = max(e.x + e.width for e in entities)
    bottom = max(e.y + e.length for e in entities)
    for x, y in points:
        left, top = min(left, x), min(top, y)
        right, bottom = max(right, x+1), max(bottom, y+1)
    return left, top, right, bottom


def _overlaps(e, x, y, machines):
    return any(x < m.x + m.width and m.x < x + e.width and
               y < m.y + m.length and m.y < y + e.length for m in machines)


@dataclass
class Candidate:
    machines: dict[str, Entity]
    paths: dict[Link, list[Cell]]
    bounds: Bounds
    score: tuple[int, ...]
    area_proven: bool = False
    heights: dict[Link, list[int]] = field(default_factory=dict)
    pipe_access: list = field(default_factory=list)


def candidate(machines, paths):
    actual = _bounds(machines.values(), chain.from_iterable(paths.values()))
    w, h = actual[2] - actual[0], actual[3] - actual[1]
    distance = sum(len(path)+1 for path in paths.values())
    turns = sum(a[0] != c[0] and a[1] != c[1]
                for path in paths.values() for a, c in zip(path, path[2:]))
    return Candidate(machines, paths, actual, (w*h, abs(w-h), distance, turns))


def _routing_grid(machines, links, width, length):
    bodies = {(x, y) for e in machines.values() for x in range(e.x, e.x+e.width)
              for y in range(e.y, e.y+e.length)}
    if len(bodies) != sum(e.width*e.length for e in machines.values()):
        return None
    terminals = {(e.id, i): _front(e, i) for e in machines.values() for i in range(len(e.ports))}
    pairs = {link: (terminals.pop((link.source, link.output)), terminals.pop((link.target, link.input)))
             for link in links}
    direct = {}
    for k in links:
        if not k.adjacent:
            continue
        first, last = pairs[k]
        if first not in bodies or last not in bodies:
            continue
        src, dst = machines[k.source], machines[k.target]
        p, q = src.ports[k.output], dst.ports[k.input]
        if (first == (dst.x+q.offset[0], dst.y+q.offset[1])
                and last == (src.x+p.offset[0], src.y+p.offset[1])):
            direct[k] = []
            del pairs[k]
    # 同一条线的两个端口可连接同一运输格，其余运输和外接口均需独占入口。
    mouths = set(terminals.values())
    reserved = mouths.copy()
    if len(reserved) != len(terminals) or reserved & bodies:
        return None
    for first, last in pairs.values():
        if first in reserved or last in reserved or first in bodies or last in bodies:
            return None
        reserved.update((first, last))
    bounds = _bounds(machines.values(), chain.from_iterable(pairs.values()))
    l, t, r, b = bounds
    if r-l > width or b-t > length:
        return None
    return bodies, mouths, direct, pairs, bounds, reserved


def _route(machines, links, width, length, *, reuse=None):
    grid = _routing_grid(machines, links, width, length)
    if not grid:
        return None
    bodies, mouths, direct, pairs, bounds, reserved = grid
    l, t, r, b = bounds
    if reuse:
        # 大型子线退火时锁定未移动且未被新占格穿过的线路，只修补受影响的连接。
        for k, path in reuse.items():
            if not path or pairs.get(k) != (path[0], path[-1]):
                continue
            if any(p in bodies or p in reserved for p in path[1:-1]):
                continue
            reserved.update(path)
            direct[k] = path
            del pairs[k]
    ordered = sorted(pairs, key=lambda link: _distance(*pairs[link]))
    # 先在必要的最小范围内走线，再尝试沿外侧绕行，按实际使用的格子计分。
    boxes = [bounds]
    if links and not reuse:
        for margin in (1, 2):
            boxes.append((l-margin, t-margin, r+margin, b+margin))
    orders = [ordered]
    if len(pairs) > 1 and not reuse:
        orders.append(ordered[::-1])
    for box in boxes:
        for order in orders:
            # 每条线的两个首格已独占。复用障碍集，避免按线路数复制整座工厂。
            obstacles = bodies | reserved
            paths = direct.copy()
            for link in order:
                start, end = pairs[link]
                obstacles.discard(start)
                obstacles.discard(end)
                path = _astar(start, end, obstacles, box)
                if not path:
                    break
                obstacles.update(path)
                paths[link] = path
            else:
                actual = _bounds(machines.values(), chain.from_iterable(paths.values()))
                w, h = actual[2] - actual[0], actual[3] - actual[1]
                if w > width or h > length:
                    continue
                obstacles.difference_update(mouths)
                if not all(reachable(point, obstacles, actual, mouths) for point in mouths):
                    continue
                return candidate(machines, paths)
    return None


def _order(network):
    pending = set(network.variants)
    neighbors = {key: set() for key in pending}
    for link in network.links:
        neighbors[link.source].add(link.target)
        neighbors[link.target].add(link.source)
    selected = set()
    while pending:
        def priority(key):
            options = network.variants[key]
            return (-len(neighbors[key] & selected), -len(neighbors[key]), len(options),
                    -options[0].width * options[0].length, key)
        choice = min(pending, key=priority)
        selected.add(choice)
        pending.remove(choice)
        yield choice


def _anchors(machines, links, pose):
    """优先对齐设备的端口前格，并考虑贴边、错位和留出走线空隙。"""
    if not machines:
        yield 0, 0
        return
    nearby = []
    for link in links:
        if link.source == pose.id:
            other, own, far = machines[link.target], link.output, link.input
        elif link.target == pose.id:
            other, own, far = machines[link.source], link.input, link.output
        else:
            continue
        nearby.append(other)
        x, y = _front(other, far)
        u, v = _front(pose, own)
        for delta in range(4):
            for dx in range(-delta, delta+1):
                dy = delta - abs(dx)
                yield x-u+dx, y-v+dy
                if dy:
                    yield x-u+dx, y-v-dy
    for m in nearby or machines.values():
        for gap in (0, 1, 2):
            for y in (m.y, m.y+m.length-pose.length, m.y+(m.length-pose.length)//2):
                yield m.x+m.width+gap, y
                yield m.x-pose.width-gap, y
            for x in (m.x, m.x+m.width-pose.width, m.x+(m.width-pose.width)//2):
                yield x, m.y+m.length+gap
                yield x, m.y-pose.length-gap


def _extend(machines, links, variants, width, length, limit):
    # 先排除会封住已有端口的摆法，避免狭窄地块的候选名额全被无效布局占用。
    existing = {_front(m, i) for m in machines.values() for i in range(len(m.ports))}
    bodies = {(x, y) for m in machines.values() for x in range(m.x, m.x+m.width)
              for y in range(m.y, m.y+m.length)}

    # 新实体的端口可以和指定相邻实体正对。其余遮挡仍交由逐格寻路拒绝。
    contacts = []
    for link in links:
        if not link.adjacent:
            continue
        if link.source == variants[0].id:
            contacts.append((link.output, _front(machines[link.target], link.input)))
        if link.target == variants[0].id:
            contacts.append((link.input, _front(machines[link.source], link.output)))

    def proposals():
        for variant, pose in enumerate(variants):
            fronts = [_front(pose, i) for i in range(len(pose.ports))]
            touching = {(u-pose.ports[i].offset[0], v-pose.ports[i].offset[1]) for i, (u, v) in contacts}
            for x, y in dict.fromkeys(_anchors(machines, links, pose)):
                if _overlaps(pose, x, y, machines.values()):
                    continue
                if (x, y) not in touching and (any(x <= u < x+pose.width and y <= v < y+pose.length for u, v in existing)
                        or any((x+u, y+v) in bodies for u, v in fronts)):
                    continue
                added = replace(pose, x=x, y=y)
                layout = {**machines, pose.id: added}
                l, t, r, b = _bounds(layout.values())
                if r-l > width or b-t > length:
                    continue
                wire = sum(_distance(_front(layout[k.source], k.output), _front(layout[k.target], k.input))
                           for k in links)
                yield ((r-l)*(b-t), wire, abs((r-l)-(b-t)), variant, x, y), layout
    for _, layout in nsmallest(limit, proposals(), key=lambda item: item[0]):
        yield layout


def _anneal(best, network, width, length, steps):
    """固定随机序列，允许暂时扩大包围盒脱离局部极小值，单独保留最好解。"""
    current = best
    rng = Random(0)
    ids = list(best.machines)
    accepted = 0
    repair = len(ids) >= 10 and any(not e.recipe for e in best.machines.values())
    branches = {}
    if repair:
        for k in ids:
            branch = {k}
            while True:
                sources = {e.source for e in network.links if e.target in branch}
                if sources <= branch:
                    break
                branch.update(sources)
            if 1 < len(branch) < len(ids):
                branches[k] = branch
    for i in range(steps):
        key = rng.choice(ids)
        old = current.machines[key]
        pose = rng.choice(network.variants[key]) if rng.randrange(3) == 0 else old
        dx, dy = rng.choice(DIRECTIONS)
        stride = rng.choice((0, 1, 1, 2, 3)) if pose is not old else rng.choice((1, 1, 2, 3))
        x, y = old.x + dx*stride, old.y + dy*stride
        others = [m for k, m in current.machines.items() if k != key]
        if _overlaps(pose, x, y, others):
            continue
        machines = {**current.machines, key: replace(pose, x=x, y=y)}
        if key in branches and rng.random() < .6:
            for node in branches[key] - {key}:
                m = machines[node]
                machines[node] = replace(m, x=m.x+x-old.x, y=m.y+y-old.y)
        trial = _route(machines, network.links, width, length, reuse=current.paths if repair else None)
        if not trial:
            continue
        accepted += 1
        temperature = max(1, best.score[0] * .08) * .02 ** ((i % 500) / 500)
        if trial.score < best.score:
            best = trial
        if trial.score < current.score or rng.random() < exp((current.score[0]-trial.score[0])/temperature):
            current = trial
        if i % 500 == 499:
            current = best
    return best, accepted


def _beam(network, width, length, budget, stats, beam_width=64):
    count = len(network.variants)
    beam = [None]
    selected = set()
    for index, key in enumerate(_order(network)):
        selected.add(key)
        links = [link for link in network.links if link.source in selected and link.target in selected]
        final = index + 1 == count
        remaining = budget - stats["iterations"]
        allowance = remaining if final else max(1, remaining // (count-index))
        if final and count > 1:
            allowance = max(1, allowance * 2 // 3)
        allowance = min(allowance, remaining)
        pool = []
        per_parent = max(1, allowance // len(beam))
        for parent in beam:
            machines = parent.machines if parent else {}
            for proposal in _extend(machines, links, network.variants[key], width, length, per_parent):
                if stats["iterations"] >= budget:
                    break
                stats["iterations"] += 1
                result = _route(proposal, links, width, length)
                if result:
                    pool.append(result)
                    if final:
                        stats["feasible"] += 1
        if not pool or (not final and stats["iterations"] >= budget):
            return None
        beam = nsmallest(max(1, min(beam_width, isqrt(budget))), pool, key=lambda c: c.score)
    return beam[0]


def _copies(network, *, single=False):
    """按连通分量匹配独立子线。端口槽位标识邻边，允许同一子线重复使用某种配方。"""
    edges = {key: {} for key in network.variants}
    for k in network.links:
        edge = (k.output, k.input, k.material, k.transport)
        edges[k.source][(True, *edge)] = k.target
        edges[k.target][(False, *edge)] = k.source

    def signature(key):
        pose = network.variants[key][0]
        return pose.recipe, pose.prototype, frozenset(edges[key])

    groups = []
    seen = set()
    for key in edges:
        if key in seen:
            continue
        group = [key]
        seen.add(key)
        for node in group:
            for neighbor in edges[node].values():
                if neighbor not in seen:
                    seen.add(neighbor)
                    group.append(neighbor)
        groups.append(group)
    if single and len(groups) == 1:
        return [{k: k for k in network.variants}]
    if len(groups) < 2 or any(len(g) != len(groups[0]) for g in groups):
        return []
    root = groups[0][0]
    maps = [{k: k for k in groups[0]}]
    for group in groups[1:]:
        for start in group:
            mapping = {root: start}
            for key in groups[0]:
                other = mapping[key]
                if signature(key) != signature(other):
                    break
                for edge, neighbor in edges[key].items():
                    mapping.setdefault(neighbor, edges[other][edge])
            else:
                if (len(set(mapping.values())) == len(group)
                        and all(mapping[neighbor] == edges[mapping[key]][edge]
                                for key in mapping for edge, neighbor in edges[key].items())):
                    maps.append(mapping)
                    break
        else:
            return []
    return maps


def _fill_rectangle(network, width, length, area, budget, stats):
    """同配方独立设备的无空隙排版。用位图记忆已试过的部分覆盖，允许混合朝向。"""
    ids = list(network.variants)
    if network.links or len({variants[0].recipe for variants in network.variants.values()}) != 1:
        return None
    # 每个展开节点都要保存位图，超出此大小时使用常规并联搜索。
    if area > 16384:
        return None
    for side in range(isqrt(area), 0, -1):
        if area % side:
            continue
        for w, h in ((area//side, side), (side, area//side)):
            if w > width or h > length:
                continue
            masks = {}
            visited = set()
            # 所有机器填满整个矩形，每次只需尝试将下一台放在首个空格。
            stack = [((1 << area)-1, 0, None)]
            while stack:
                free, i, chain_tail = stack.pop()
                if not free and i == len(ids):
                    machines = {}
                    while chain_tail:
                        pose, chain_tail = chain_tail
                        machines[pose.id] = pose
                    stats["feasible"] += 1
                    return candidate(machines, {})
                if not free or i == len(ids) or free in visited:
                    continue
                if stats["iterations"] >= budget:
                    return None
                stats["iterations"] += 1
                visited.add(free)
                origin = (free & -free).bit_length() - 1
                y, x = divmod(origin, w)
                for pose in network.variants[ids[i]]:
                    a, b = pose.width, pose.length
                    if x+a > w or y+b > h or a*b*len(ids) != area:
                        continue
                    fronts = [_front(pose, j) for j in range(len(pose.ports))]
                    if len(set(fronts)) != len(fronts) or any(0 <= x+u < w and 0 <= y+v < h for u, v in fronts):
                        continue
                    if (a, b) not in masks:
                        masks[a, b] = sum(((1 << a)-1) << (row*w) for row in range(b))
                    mask = masks[a, b] << origin
                    if free & mask == mask:
                        stack.append((free ^ mask, i+1, (replace(pose, x=x, y=y), chain_tail)))
    return None


@dataclass
class _Module:
    poses: list[dict[str, Entity]]
    outline: tuple[dict[int, tuple[int, int]], ...]


def _outline(machines, axis):
    """设备及全部端口首格的轮廓。走线可改道，不预占其余空格。"""
    rows = {}

    def add(y, l, r):
        a, b = rows.get(y, (l, r))
        rows[y] = min(l, a), max(r, b)

    for e in machines.values():
        x, y, w, h = (e.x, e.y, e.width, e.length) if axis == 0 else (e.y, e.x, e.length, e.width)
        for j in range(y, y+h):
            add(j, x, x+w)
        for i in range(len(e.ports)):
            cell = _front(e, i)
            add(cell[1-axis], cell[axis], cell[axis]+1)
    return rows


def _modules(network, maps, unit, *, mirrored=False):
    """整组旋转，逐台在原版候选中重新匹配端口和尺寸，不假定各设备都可旋转。"""
    def geometry(e):
        return e.width, e.length, tuple((p.offset, p.direction) for p in e.ports)

    options = {k: {geometry(e): e for e in poses} for k, poses in network.variants.items()}
    l, t, r, b = unit.bounds
    w, h = r-l, b-t
    pattern = {k: (geometry(e), e.x-l, e.y-t) for k, e in unit.machines.items()}
    patterns = []
    if len(pattern) == 1:
        key, = pattern
        shapes = dict.fromkeys(shape for mapping in maps for shape in options[mapping[key]])
        patterns.extend({key: (shape, 0, 0)} for shape in shapes)
    else:
        for _ in range(4):
            patterns.append(pattern)
            turned = {}
            for key, ((width, height, ports), x, y) in pattern.items():
                rotated = tuple(((height-v-1, u, z), (side+1) % 4) for (u, v, z), side in ports)
                turned[key] = ((height, width, rotated), h-y-height, x)
            pattern, w, h = turned, h, w
        if mirrored:
            for original in patterns[:]:
                right = max(x+shape[0] for shape, x, _ in original.values())
                reflected = {}
                for key, ((width, height, ports), x, y) in original.items():
                    flipped = tuple(((width-u-1, v, z), -side % 4) for (u, v, z), side in ports)
                    reflected[key] = ((width, height, flipped), right-x-width, y)
                patterns.append(reflected)
    for pattern in patterns:
        poses = []
        for mapping in maps:
            if any(shape not in options[mapping[k]] for k, (shape, _, _) in pattern.items()):
                poses.append({})
                continue
            poses.append({mapping[k]: replace(options[mapping[k]][shape], x=x, y=y)
                          for k, (shape, x, y) in pattern.items()})
        sample = next((pose for pose in poses if pose), None)
        if sample:
            yield _Module(poses, tuple(_outline(sample, axis) for axis in (0, 1)))


def _stack(parts, axis, gap, shift):
    """沿一个轴把各组推至轮廓相接，奇数组可横向错开。"""
    packed = []
    edge = {}
    for i, part in enumerate(parts):
        stagger = (i % 2)*shift
        offset = None
        for module, x, y in part:
            along, across = (x, y) if axis == 0 else (y, x)
            for row, (start, _) in module.outline[axis].items():
                end = edge.get(row+across+stagger)
                if end is not None:
                    delta = end+gap-start-along
                    offset = delta if offset is None else max(delta, offset)
        offset = offset if offset is not None else max(edge.values(), default=0)
        for module, x, y in part:
            along, across = (x, y) if axis == 0 else (y, x)
            along += offset
            across += stagger
            for row, (_, end) in module.outline[axis].items():
                index = row+across
                edge[index] = max(edge.get(index, along+end), along+end)
            packed.append((module, along, across) if axis == 0 else (module, across, along))
    return packed


def _patterns(n, columns, size):
    for k in range(size):
        yield (k,)*n
        for j in range(size):
            if k == j:
                continue
            for parity in (lambda i: i//columns, lambda i: i%columns, lambda i: sum(divmod(i, columns))):
                yield tuple(j if parity(i) % 2 else k for i in range(n))


def _arrangements(n, modules):
    from itertools import product

    # 对所有行列数先试紧贴和对向，避免某一形状的错位组合耗尽全部预算。
    for independent in (False, True):
        if independent and len(modules)**n > 256:
            break
        for gap, shift, columns in product(range(3), (0, 1, -1, 2, -2), range(1, n+1)):
            for dx in range(gap+1):
                dy = gap-dx
                if (dx and columns == 1) or (dy and columns == n):
                    continue
                orders = (product(range(len(modules)), repeat=n) if independent
                          else dict.fromkeys(_patterns(n, columns, len(modules))))
                for order in orders:
                    lines = [_stack([[(modules[i], 0, 0)] for i in order[j:j+columns]],
                                    0, dx, shift if columns == n else 0)
                             for j in range(0, n, columns)]
                    yield _stack(lines, 1, dy, shift)


def _translate_paths(unit, module, index, mapping, by_port):
    # 以一个已知端口的首格为锚点，整组刚性旋转已验证的走线。
    base = next(iter(unit.paths))
    ref = unit.machines[base.source]
    current = module.poses[index][mapping[base.source]]
    u, v = _front(ref, base.output)
    x, y = _front(current, base.output)
    turns = (current.ports[base.output].direction - ref.ports[base.output].direction) % 4
    def transform(point):
        a, b = point[0]-u, point[1]-v
        for _ in range(turns):
            a, b = -b, a
        return x+a, y+b
    return {by_port[mapping[k.source], k.output]: list(map(transform, path))
            for k, path in unit.paths.items()}


def _tile(network, width, length, budget, stats):
    from .exact import exact_search

    maps = _copies(network)
    if not maps:
        return None
    group = Network({key: network.variants[key] for key in maps[0]},
                    [k for k in network.links if k.source in maps[0]], [])
    n = len(maps)
    best = None
    # 先允许子线包围盒互嵌。指定地块下若仍放不下，再按规则网格限制单组尺寸。
    boxes = {(width, length): None}
    if width != inf and length != inf:
        for columns in range(1, n+1):
            rows = (n+columns-1)//columns
            boxes[width//columns, length//rows] = None
    for w, h in boxes:
        if best or stats["iterations"] >= budget:
            break
        if any(not any(e.width <= w and e.length <= h for e in variants)
               for variants in group.variants.values()):
            continue
        remaining = budget-stats["iterations"]-1
        if len(group.variants) <= 3:
            unit, cost, _ = exact_search(group, w, h, remaining, None)
        else:
            # 大型并联线先布局一个完整连通分量，局部退火后拼接。
            # 子问题可行不代表整张蓝图可行，分开统计并保留整体验证预算。
            local = dict(iterations=0, feasible=0)
            limit = remaining // 2
            from .tree_search import assemble, squeeze

            unit, cost = spine(group, w, h, limit//4)
            straight = unit is not None
            if not straight and any(not poses[0].recipe for poses in group.variants.values()):
                unit, used = assemble(group, w, h, min(limit//2, 2500))
                cost += used
            if not unit or (not straight and len(group.variants) < 10):
                alternative = _beam(group, w, h, min(limit-cost, limit*16//25), local,
                                    beam_width=12 if len(group.variants) > 6 else 32)
                cost += local["iterations"]
                if alternative and (not unit or alternative.score < unit.score):
                    unit = alternative
            if unit:
                if not straight and cost and not local["iterations"] and w == h == inf:
                    stats["method"] = "树形动态规划 + 切线压缩 + 模块拼接"
                    target = min(limit, 3*remaining//8)
                    unit, moves = squeeze(group, unit, min(600, max(0, target-cost)))
                    unit, _ = _anneal(unit, group, w, h, max(0, target-cost-moves))
                    unit, extra = squeeze(group, unit, min(400, limit-target))
                    cost = target+extra
                else:
                    unit, _ = _anneal(unit, group, w, h, limit-cost)
                    cost = limit
        stats["iterations"] += cost
        modules = list(_modules(network, maps, unit)) if unit else []
        if not modules:
            continue
        reuse = {}
        if len(group.variants) >= 10 and unit.paths:
            by_port = {(k.source, k.output): k for k in network.links}
            for module in modules:
                for i, mapping in enumerate(maps):
                    if module.poses[i]:
                        reuse[id(module), i] = _translate_paths(unit, module, i, mapping, by_port)
        seen = set()
        for packed in _arrangements(n, modules):
            if stats["iterations"] >= budget:
                return best
            stats["iterations"] += 1
            if any(not module.poses[i] for i, (module, _, _) in enumerate(packed)):
                continue
            signature = tuple((id(m), x, y) for m, x, y in packed)
            if signature in seen:
                continue
            seen.add(signature)
            machines = {k: replace(e, x=e.x+x, y=e.y+y)
                        for i, (module, x, y) in enumerate(packed)
                        for k, e in module.poses[i].items()}
            l, t, r, b = _bounds(machines.values())
            if r-l > width or b-t > length or (best and (r-l)*(b-t) > best.score[0]):
                continue
            routes = None
            if reuse:
                routes = {k: [(a+x, b+y) for a, b in path]
                          for i, (m, x, y) in enumerate(packed) for k, path in reuse[id(m), i].items()}
            result = _route(machines, network.links, width, length, reuse=routes)
            if result:
                stats["feasible"] += 1
                if best is None or result.score < best.score:
                    best = result
    return best


def solve(blueprint: Blueprint, network: Network, budget: int, *, auto_size: bool = True, snapshot=None, rebuild=None, access=None) -> str | None:
    # 未指定地块时不限定任何边长。寻路只访问候选布局周围的有限邻域。
    width, length = (inf, inf) if auto_size else (blueprint.width, blueprint.length)
    count = len(network.variants)
    lower_bound = sum(min(e.width*e.length for e in poses) for poses in network.variants.values()) + sum(not k.adjacent for k in network.links)
    if lower_bound > width*length:
        return f"设备格框及必要运输至少需要 {lower_bound} 格，超出地块 {width*length} 格"
    if not count:
        return "没有可布局的设备"
    from .exact import exact_search

    stats = dict(iterations=0, feasible=0, method="按面积枚举 + 位图回溯")
    blueprint.metadata["search"] = stats
    best, cost, found = exact_search(network, width, length, max(1, budget*2//3), None)
    stats.update(iterations=cost, feasible=found)
    if best is not None:
        # 精确枚举只优化面积，同一布局再以最短路去掉多余折返。
        shorter = _route(best.machines, network.links, width, length)
        if shorter and shorter.score < best.score:
            best = replace(shorter, area_proven=best.area_proven)
    if best is None and count > 3 and not network.links:
        stats["method"] = "等面积矩形枚举 + 位图回溯"
        best = _fill_rectangle(network, width, length, lower_bound, budget//3, stats)
    if best is None and count > 3 and any(not v[0].recipe for v in network.variants.values()):
        from .tree_search import assemble

        best, used = spine(network, width, length, budget//4)
        stats["iterations"] += used
        stats["method"] = "直线分流 + A*"
        if not best:
            best, used = assemble(network, width, length, budget//3)
            stats["iterations"] += used
            stats["method"] = "树形动态规划 + A*"
        if best:
            stats["feasible"] += 1
    if best is None and count > 3:
        stats["method"] = "并联模块排布 + A*"
        best = _tile(network, width, length, budget*2//3, stats)
    if best is None and stats["iterations"] < budget:
        stats["method"] = "束搜索 + A*"
        # 拥堵时缩窄保留的前缀集合，让每个前缀尝试更多朝向和落点。
        for beam_width in (64, 12, 3):
            best = _beam(network, width, length, budget, stats, beam_width)
            if best or stats["iterations"] >= budget:
                break
    # 对称排布也可独立构造首个可行解，不能因为束搜索失败就跳过。
    if best is None and count > 3:
        from .packing_search import improve

        best, used = improve(network, width, length, None, budget//10)
        stats["packing_iterations"] = used
        if best:
            stats["method"] = "对向子线拼接 + A*"
            stats["feasible"] += 1
    proven = best is not None and (best.area_proven or best.score[0] == lower_bound)
    if best and not proven and budget > stats["iterations"]:
        steps = budget - stats["iterations"]
        best, feasible = _anneal(best, network, width, length, steps)
        stats.update(method=stats["method"]+" + 模拟退火", iterations=budget, feasible=stats["feasible"]+feasible)
    if not proven and count > 3 and "packing_iterations" not in stats:
        from .packing_search import improve

        trial, used = improve(network, width, length, best, budget//10)
        stats["packing_iterations"] = used
        if trial and trial.score < best.score:
            best = trial
            stats["method"] += " + 对向子线拼接"
            stats["feasible"] += 1
    layer_seeds = []
    buffered = any("stored_product" in poses[0].metadata for poses in network.variants.values())
    if not proven and count > 3 and (budget >= 3000 or (buffered and not best)):
        from . import branch_packing, dense

        trial, used = branch_packing.improve(network, width, length, best, budget//3)
        stats["packing_iterations"] = stats.get("packing_iterations", 0) + used
        if trial and trial is not best and dense.contacts_ok(trial, snapshot):
            best = trial
            stats["method"] += " + 对称支线拼接"
            stats["feasible"] += 1
        paired, used = branch_packing.pair_repeats(network, width, length, budget//5)
        stats["packing_iterations"] += used
        if paired and dense.contacts_ok(paired, snapshot):
            layer_seeds.append((paired, network, "成对子线重复拼接"))
            if not best or paired.score < best.score:
                best = paired
                stats["method"] = "成对子线重复拼接"
                stats["feasible"] += 1
        trial = dense.improve(network, width, length, best, budget, stats, snapshot)
        if trial is not best:
            # 平面上稍大的摆法可能更便于跨层。保留不同构造法的种子，避免贪心淘汰。
            if best and best is not paired:
                layer_seeds.append((best, network, stats["method"]))
            best = trial
            stats["method"] += " + 并行树形动态规划与分组退火"
    if best is None:
        constraint = "" if auto_size else f" {width}×{length} "
        return f"在当前搜索预算内未找到可布线的{constraint}布局，请增加搜索量或调整外供"
    if not proven and rebuild and budget >= 3000:
        from .supply import tighten

        best, network, feeds = tighten(best, network, rebuild, snapshot, width, length)
        if feeds:
            blueprint.metadata["shared_feeds"] = feeds
            stats["method"] += " + 外供分流"
            stats["feasible"] += 1
    if not proven and auto_size and budget >= 3000 and snapshot and snapshot.get("transport_geometry"):
        from .layer_search import improve

        original = best
        if not any(seed is best for seed, _, _ in layer_seeds):
            layer_seeds.insert(0, (best, network, stats["method"]))
        for seed, graph, method in layer_seeds:
            trial, used = improve(seed, graph, width, length, snapshot, access or {}, budget//3)
            stats["packing_iterations"] = stats.get("packing_iterations", 0) + used
            if trial.score < best.score:
                if graph is not network:
                    blueprint.metadata.pop("shared_feeds", None)
                best, network = trial, graph
                stats["method"] = method + " + 行列压缩与分层布线"
        if best is not original:
            stats["feasible"] += 1
            stats["raised_pipes"] = sum(k.transport.startswith("Pipe") for k in best.heights)
            stats["raised_belts"] = len(best.heights)-stats["raised_pipes"]
            if best.pipe_access:
                blueprint.metadata["pipe_access"] = best.pipe_access
    stats["area_proven"] = proven or best.score[0] == lower_bound
    x0, y0 = best.bounds[:2]
    placed = (best.machines[key] for key in network.variants)
    blueprint.entities = [replace(m, x=m.x-x0, y=m.y-y0) for m in placed]
    if buffered:
        stats["buffer_count"] = sum("stored_product" in m.metadata for m in blueprint.entities)
    for number, link in enumerate(network.links, 1):
        source, target = best.machines[link.source], best.machines[link.target]
        out, inp = source.ports[link.output], target.ports[link.input]
        points = [(source.x + out.offset[0], source.y + out.offset[1]), *best.paths[link],
                  (target.x + inp.offset[0], target.y + inp.offset[1])]
        levels = [0, *best.heights.get(link, [0]*len(best.paths[link])), 0]
        blueprint.height = max(blueprint.height, max(levels)+1)
        blueprint.connections.append(Connection(
            f"line-{number}", source.id, out.id, target.id, inp.id,
            [(x-x0, y-y0, z) for (x, y), z in zip(points, levels, strict=True)], capacity=link.capacity,
            flow=link.rate, transport=link.transport, material=link.material,
        ))
    return None
