"""把分合流树中同形的两条支路相向排列，再给共用设备选择插入位置。"""

from __future__ import annotations

from dataclasses import replace
from itertools import product
from math import inf

from .compact import (
    Candidate, _astar, _bounds, _copies, _front, _modules, _route, _stack, candidate, reachable,
)
from .native import Network


def _shape(e, flip_y=False, flip_x=False):
    """反射后的端口布局用来查找原版已提供的姿态。"""
    return e.width, e.length, tuple(
        (e.width-1-p.offset[0] if flip_x else p.offset[0],
         e.length-1-p.offset[1] if flip_y else p.offset[1],
         (p.direction+2) % 4 if (flip_x if p.direction % 2 else flip_y) else p.direction)
        for p in e.ports
    )


def _arms(network, keys, links):
    """移除三向接头后，寻找一台共用设备和两条配置相同的链。"""
    joints = [key for key in keys if not network.variants[key][0].recipe]
    if len(joints) != 1 or len(links) != len(keys) - 1:
        return None
    hub, = joints
    graph = {key: {} for key in keys}
    for link in links:
        for key, slot, peer in ((link.source, link.output, link.target), (link.target, link.input, link.source)):
            if peer in graph[key] or slot in graph[key].values() or not 0 <= slot < len(network.variants[key][0].ports):
                return None
            graph[key][peer] = slot
    if len(graph[hub]) != 3:
        return None
    leaves = [k for k in graph[hub] if len(graph[k]) == 1]
    if len(leaves) != 1:
        return None
    trunk, = leaves
    chains = []
    for root in graph[hub]:
        if root == trunk:
            continue
        seen = {hub, root}
        paths = []
        for start in graph[root]:
            if start == hub:
                continue
            path = []
            current = start
            while current not in seen:
                seen.add(current)
                path.append(current)
                following = [k for k in graph[current] if k not in seen]
                if not following:
                    break
                if len(following) != 1:
                    return None
                current, = following
            paths.append(path)
        if len(paths) > 2:
            return None
        if len(paths) == 1:
            paths.append([])
        # 优先让上游位于行首。
        paths.sort(key=lambda path: not any(l.target == root and l.source in path for l in links))
        chains.append(paths[0][::-1] + [root] + paths[1])
    if len(chains[0]) != len(chains[1]) or set(keys) != {hub, trunk, *chains[0], *chains[1]}:
        return None
    pairs = list(zip(*chains))
    for a, b in pairs:
        if network.variants[a][0].prototype != network.variants[b][0].prototype:
            return None
        if graph[a].get(hub) != graph[b].get(hub):
            return None
    return hub, trunk, graph, pairs


def _columns(network, arms):
    hub, trunk, graph, pairs = arms
    columns = []
    for i, (a, b) in enumerate(pairs):
        counterpart = {_shape(p): p for p in network.variants[b]}
        choices = {}
        for pose in network.variants[a]:
            other = counterpart.get(_shape(pose, flip_y=True))
            if not other:
                continue
            # 支路沿行方向输送，末端机器可以转向中间通道。
            for peer, slot in graph[a].items():
                facing = 2 if peer == hub else 3 if i and peer == pairs[i-1][0] else 1
                if pose.ports[slot].direction != facing and not (
                        i == len(pairs)-1 and len(graph[a]) == 1 and pose.ports[slot].direction == 2):
                    break
            else:
                choices.setdefault(_shape(pose), (pose, other))
        if not choices:
            return
        external = set(range(len(network.variants[a][0].ports))) - set(graph[a].values())
        columns.append(sorted(choices.values(), key=lambda pair: (
            pair[0].length, sum(_front(pair[0], j)[1] for j in external))))
    # 同一截面上下对称，共用设备可以在外侧，也可以插进支路的设备间隙。
    for row in product(*columns):
        yield row
        for shared in sorted(network.variants[trunk], key=lambda p: p.width):
            for i in (len(row), *range(1, len(row)), 0):
                yield row[:i] + ((shared, None),) + row[i:]


def _strips(columns, limit):
    """枚举一至两格的通道，先贴紧上下边界，留下连续的中间空隙。"""
    width = sum(a.width for a, _ in columns)
    height = max(a.length * (2 if b else 1) for a, b in columns)
    for gaps in product((1, 2), repeat=len(columns)-1):
        w = width + sum(gaps)
        for h in range(height, height+3):
            if w*h > limit:
                break
            row = {}
            shared = None
            x = 0
            for (a, b), gap in zip(columns, gaps+(0,)):
                if b is not None:
                    row[a.id] = replace(a, x=x, y=0)
                    row[b.id] = replace(b, x=x, y=h-b.length)
                else:
                    shared, offset = a, x
                x += a.width+gap
            if not shared:
                yield row, w, h
                continue
            for y in range(h-shared.length+1):
                row[shared.id] = replace(shared, x=offset, y=y)
                yield row, w, h


def _join(network, arms, links, row, w, h):
    """为中间通道预留竖线，先连各支路，再尝试共用设备的分接位置。"""
    hub, trunk, graph, pairs = arms
    a, b = next((a, b) for a, b in pairs if hub in graph[a])
    x, y1 = _front(row[a], graph[a][hub])
    _, y2 = _front(row[b], graph[b][hub])
    tx, ty = _front(row[trunk], graph[trunk][hub]) if trunk in row else (w, h//2)
    if y1 > y2 or (trunk in row and not (0 <= tx < w and 0 <= ty < h)):
        return
    ports = {(key, i): _front(e, i) for key, e in row.items() for i in range(len(e.ports))}
    inner = []
    for link in links:
        source = ports.pop((link.source, link.output), None)
        target = ports.pop((link.target, link.input), None)
        if source and target:
            inner.append((link, source, target))
    mouths = set(ports.values())
    if len(mouths) != len(ports):
        return
    reserved = {(x, y) for y in range(y1, y2+1)}
    if trunk in row:
        reserved.add((tx, ty))
    if reserved & mouths:
        return
    for _, first, last in inner:
        if {first, last} & (reserved | mouths):
            return
        reserved.update((first, last))
    blocked = {(u, v) for e in row.values() for u in range(e.x, e.x+e.width)
               for v in range(e.y, e.y+e.length)}
    if blocked & (reserved | mouths):
        return
    blocked.update(reserved | mouths)
    paths = {}
    for link, first, last in inner:
        blocked.discard(first)
        blocked.discard(last)
        path = _astar(first, last, blocked, (0, 0, w, h))
        if not path:
            return
        paths[link] = path
        blocked.update(path)
    blocked -= mouths
    if not all(reachable(pt, blocked, (0, 0, w, h), mouths) for pt in mouths):
        return

    # 优先尝试朝向共用设备的一侧。
    choices = []
    for p in network.variants[hub]:
        if p.ports[graph[hub][a]].direction != 0 or p.ports[graph[hub][b]].direction != 2:
            continue
        direction = p.ports[graph[hub][trunk]].direction
        choices.append(((tx < x) != (direction == 3), p))
    for y in sorted(range(y1, y2+1), key=lambda z: abs(z-ty)):
        for _, pose in sorted(choices, key=lambda pair: pair[0]):
            center = replace(pose, x=x, y=y)
            neighbor = _front(center, graph[hub][trunk])
            if neighbor != (tx, ty) and (neighbor in blocked or neighbor in mouths):
                continue
            yield {**row, hub: center}, paths


def _interleave(network, maps, left, arms, limit):
    """两个相对的子图共用中间的空地，交错放置各自的干线设备。"""
    hub, trunk, graph, _ = arms
    _, _, x, height = _bounds(left.values())
    peer = maps[1][trunk]
    candidates = {_shape(e): e for e in network.variants[peer]}
    right = {}
    for key, e in left.items():
        paired = maps[1][key]
        poses = {_shape(p): p for p in network.variants[paired]}
        other = poses.get(_shape(e, flip_x=True, flip_y=True))
        if not other:
            return
        right[paired] = replace(other, x=-e.x-e.width, y=height-e.y-e.length)
    slot = graph[trunk][hub]
    for shared in sorted(network.variants[trunk], key=lambda p: -_front(p, slot)[1]):
        if 2*shared.length > height or shared.ports[slot].direction != 3:
            continue
        other = candidates.get(_shape(shared, flip_x=True, flip_y=True))
        if not other:
            continue
        for gap in range(1, 4):
            width = 2*x + shared.width + gap
            if width*height > limit:
                break
            shifted = {k: replace(e, x=e.x+width) for k, e in right.items()}
            for offset in range(gap, 0, -1):
                for y in range(height//2-shared.length, -1, -1):
                    combined = left | shifted
                    combined[trunk] = replace(shared, x=x+offset, y=y)
                    combined[peer] = replace(other, x=x+gap-offset, y=height-y-other.length)
                    yield combined


def _fit(network, machines, width, length):
    """若指定地块只容得下纵向排布，查找整组的合法旋转。"""
    l, t, r, b = _bounds(machines.values())
    if r-l <= width and b-t <= length:
        return machines
    if r-l <= length and b-t <= width:
        identity = {k: k for k in machines}
        for rotated in _modules(network, [identity], candidate(machines, {})):
            group = rotated.poses[0]
            if not group:
                continue
            l, t, r, b = _bounds(group.values())
            if r-l <= width and b-t <= length:
                return group
    return None


def _combine(network, maps, unit, limit):
    """在全厂重新布线。同向与转向的间距取自所有首格的轮廓。"""
    options = [m for m in _modules(network, maps, unit) if all(m.poses)]
    if len(maps) == 1:
        for option in options:
            yield option.poses[0]
        return
    for axis in (0, 1):
        for i, first in enumerate(options):
            for second in (first, options[(i+2) % len(options)]):
                parts = [[(second if j % 2 else first, 0, 0)] for j in range(len(maps))]
                packed = _stack(parts, axis, 0, 0)
                machines = {
                    key: replace(e, x=e.x+x, y=e.y+y)
                    for j, (module, x, y) in enumerate(packed)
                    for key, e in module.poses[j].items()
                }
                l, t, r, b = _bounds(machines.values())
                if (r-l)*(b-t) <= limit:
                    yield machines


def improve(network: Network, width, length, incumbent: Candidate | None, budget: int):
    """任一预算截断点只返回经全图布线的改进解，保留原有候选不变。"""
    if budget <= 0 or not network.variants or not all(network.variants.values()) or network.diagnostics:
        return incumbent, 0
    network = network.with_reflections()
    maps = _copies(network) or [{k: k for k in network.variants}]
    links = [link for link in network.links if link.source in maps[0]]
    arms = _arms(network, maps[0], links)
    if not arms or len(arms[-1]) > 6:
        return incumbent, 0
    best = incumbent
    limit = min(width*length, best.score[0] if best else inf)
    used = 0
    trunk = arms[1]
    for columns in _columns(network, arms):
        combined = all(other is not None for _, other in columns)
        if combined and len(maps) != 2:
            continue
        if used >= budget:
            break
        used += 1
        for row, w, h in _strips(columns, limit/len(maps)):
            if used >= budget:
                return best, used
            used += 1
            if w*h*len(maps) > limit:
                continue
            if combined and not any(2*p.length <= h and (2*w+p.width)*h <= limit
                                    for p in network.variants[trunk]):
                continue
            for machines, paths in _join(network, arms, links, row, w, h):
                if used >= budget:
                    return best, used
                used += 1
                if combined:
                    arrangements = _interleave(network, maps, machines, arms, limit)
                else:
                    unit = _route(machines, links, w, h, reuse=paths)
                    if unit is None:
                        continue
                    arrangements = _combine(network, maps, unit, limit)
                for group in arrangements:
                    if used >= budget:
                        return best, used
                    used += 1
                    if combined:
                        group = _fit(network, group, width, length)
                        if not group:
                            continue
                    proposal = _route(group, network.links, width, length)
                    if proposal and (not best or proposal.score < best.score):
                        best, limit = proposal, proposal.score[0]
                break
    return best, used


def pair_repeats(network: Network, width, length, budget):
    """把成对交错的子线当作一个模块复用，奇数条时单独拼接末尾半组。"""
    maps = _copies(network)
    if len(maps) < 3 or budget < 2:
        return None, 0
    network = network.with_reflections()
    keys = set(maps[0]) | set(maps[1].values())
    pair = Network({k: v for k, v in network.variants.items() if k in keys},
                   [k for k in network.links if k.source in keys], [])
    unit, used = improve(pair, inf, inf, None, budget//2)
    if not unit:
        return None, used
    pairs = [a | {maps[1][key]: value for key, value in b.items()}
             for a, b in zip(maps[::2], maps[1::2])]
    tails = [None]
    if len(maps) % 2:
        half = candidate({k: unit.machines[k] for k in maps[0]}, {})
        tails = [m for m in _modules(network, [maps[-1]], half) if m.poses[0]]
    best = None
    for module in _modules(network, pairs, unit):
        if not all(module.poses):
            continue
        for end, axis in product(tails, (0, 1)):
            parts = [module]*len(pairs) + ([end] if end else [])
            packed = _stack([[(m, 0, 0)] for m in parts], axis, 0, 0)
            machines = {k: replace(e, x=e.x+x, y=e.y+y)
                        for i, (m, x, y) in enumerate(packed)
                        for k, e in m.poses[0 if m is end else i].items()}
            used += 1
            if not best or candidate(machines, {}).score[:2] <= best.score[:2]:
                trial = _route(machines, network.links, width, length)
                if trial and (not best or trial.score < best.score):
                    best = trial
            if used >= budget:
                return best, used
    return best, used
