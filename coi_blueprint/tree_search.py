"""按物料树自底向上拼装子线。保留不同跨度的解，给后续合并留出端口。"""

from dataclasses import replace
from itertools import product
from math import inf

from .compact import _front, _modules, _route, candidate


def _align(root, attach, parts, gap, spacing, bend):
    """西侧汇入，按端口从北到南分配支路。外侧支路可转向，从上下两侧汇入。"""
    row = []
    for i, (key, slot, branch) in enumerate(parts):
        turn = bend[i]
        unit = branch[turn]
        if unit is None:
            return
        left, top, right, bottom = unit.bounds
        x, y = _front(unit.machines[key], slot)
        dx, dy = _front(root, attach[i])
        if turn:
            # 转向的支路压到端口上方或下方，绕过母机的占格。
            offset = min(dx, root.x-1)-x
            if not root.recipe:
                offset = dx-x
        else:
            offset = root.x-right-gap
        row.append((unit, offset, dy-y, top, bottom))

    # 中间支路先对准，随后将两边向外推至包围盒相离。
    mid = (len(row)-1)//2
    if len(row) == 2:
        top_edge = bottom_edge = root.length//2
    else:
        _, _, y, t, b = row[mid]
        top_edge, bottom_edge = y+t, y+b
    machines = {root.id: root}
    for i, (unit, x, y, t, b) in enumerate(row):
        if i < len(row)//2:
            y = min(y, top_edge-b-spacing)
        elif i > (len(row)-1)//2:
            y = max(y, bottom_edge-t+spacing)
        for key, pose in unit.machines.items():
            machines[key] = replace(pose, x=x+pose.x, y=y+pose.y)
    return machines


def _orientations(network, unit, key, slot):
    turned = [None]*4
    for module in _modules(network, [{k: k for k in unit.machines}], unit):
        poses = module.poses[0]
        if poses:
            direction = poses[key].ports[slot].direction
            turned[(direction-1) % 4] = candidate(poses, {})
    return turned


def _prune(options):
    # 仅比较面积会丢失细长支路。保留短、窄、接近方形的不同组合。
    seen = {}
    for layout in sorted(options, key=lambda c: c.score):
        l, t, r, b = layout.bounds
        seen.setdefault((r-l, b-t), layout)
    if len(seen) <= 5:
        return list(seen.values())
    sizes = list(seen)
    keep = dict.fromkeys([*sizes[:2], min(sizes), min(sizes, key=lambda d: d[1]), min(sizes, key=max)])
    return [seen[k] for k in keep]


def assemble(network, width, length, budget):
    """有唯一成品端的树，按后序求解。环或多出口图继续使用常规求解器。"""
    if len(network.links) != len(network.variants)-1 or budget < len(network.variants):
        return None, 0
    children = {key: [] for key in network.variants}
    exits = {}
    for link in network.links:
        if link.source in exits:
            return None, 0
        exits[link.source] = link.output
        children[link.target].append(link)
    root, = children.keys()-exits.keys()
    order = [root]
    for key in order:
        if len(children[key]) > 3:
            return None, 0
        order.extend(link.source for link in children[key])
    if len(order) != len(children):
        return None, 0
    costs = 0
    states = {}
    remaining = sum(bool(c) for c in children.values())
    for key in reversed(order):
        links = children[key]
        def suitable(e):
            if key in exits and e.ports[exits[key]].direction != 1:
                return False
            if e.recipe:
                return all(e.ports[l.input].direction == 3 for l in links)
            return all(e.ports[l.input].direction != 1 for l in links)

        poses = [p for p in network.variants[key] if suitable(p)]
        if not poses:
            return None, costs
        if not links:
            states[key] = [candidate({key: p}, {}) for p in poses]
            continue
        branches = {l: [_orientations(network, c, l.source, l.output) for c in states[l.source]] for l in links}
        limit = costs + (budget-costs)//remaining
        remaining -= 1
        options = []
        tested = set()
        bends = [(0,)*len(links)]
        if len(links) > 1:
            bends += [(a,) + (0,)*(len(links)-2) + (b,) for a, b in ((1, 3), (0, 3), (1, 0))]
        active = None
        for (gap, spacing), bend, pose in product(((1, 0), (0, 0), (1, 1), (2, 0), (2, 1), (3, 2)), bends, poses):
            ordered = sorted(links, key=lambda l: _front(pose, l.input)[1])
            attach = [l.input for l in ordered]
            for choices in product(*(branches[l] for l in ordered)):
                parts = [(l.source, l.output, c) for l, c in zip(ordered, choices)]
                machines = _align(pose, attach, parts, gap, spacing, bend)
                if not machines:
                    continue
                signature = tuple((e.id, e.x, e.y, e.rotation, tuple(p.id for p in e.ports))
                                  for e in machines.values())
                if signature in tested:
                    continue
                tested.add(signature)
                if active is None:
                    active = [l for l in network.links if l.target in machines and l.source in machines]
                costs += 1
                trial = _route(machines, active, inf, inf)
                if trial:
                    options.append(trial)
                if costs >= limit:
                    break
            if costs >= limit:
                break
        if not options:
            return None, costs
        states[key] = _prune(options)
    for result in states[root]:
        l, t, r, b = result.bounds
        if r-l <= width and b-t <= length:
            return result, costs
    return None, costs


def squeeze(network, best, budget):
    """沿水平或垂直切线整体推动一侧设备，同时迁移两端都在该侧的走线。"""
    used = 0
    while used < budget:
        old = best
        for axis in (0, 1):
            coords = {k: (p.x, p.x+p.width) if not axis else (p.y, p.y+p.length)
                      for k, p in best.machines.items()}
            cuts = sorted({a for a, _ in coords.values()})[1:]
            for cut in cuts:
                moved = {k for k, (a, _) in coords.items() if a >= cut}
                if not moved or len(moved) == len(coords):
                    continue
                gap = cut-max(b for k, (_, b) in coords.items() if k not in moved)
                for step in range(max(2, gap), 0, -1):
                    if used >= budget:
                        return best, used
                    used += 1
                    dx, dy = (0, step) if axis else (step, 0)
                    machines = {k: replace(e, x=e.x-dx, y=e.y-dy) if k in moved else e
                                for k, e in best.machines.items()}
                    reuse = {k: [(x-dx, y-dy) for x, y in path] if k.source in moved and k.target in moved else path
                             for k, path in best.paths.items()}
                    trial = _route(machines, network.links, inf, inf, reuse=reuse)
                    if trial and trial.score < best.score:
                        best = trial
                        break
        if old is best:
            break
    return best, used
