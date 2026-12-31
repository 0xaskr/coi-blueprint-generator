"""沿一条不规则分界线收紧一格。用最小割选择需要重布的运输线。"""

from collections import defaultdict, deque
from dataclasses import replace


def _cut(graph, source, sink, bound):
    """增广路求低容量割。全刚性链一旦贯通即可排除该方向。"""
    cost = 0
    while cost <= bound:
        parent = {source: None}
        queue = deque([source])
        while queue and sink not in parent:
            u = queue.popleft()
            for v, capacity in graph[u].items():
                if capacity and v not in parent:
                    parent[v] = u
                    queue.append(v)
        if sink not in parent:
            return parent.keys()
        flow = bound+1
        v = sink
        while v != source:
            u = parent[v]
            flow = min(flow, graph[u][v])
            v = u
        cost += flow
        v = sink
        while v != source:
            u = parent[v]
            graph[u][v] -= flow
            graph[v][u] = graph[v].get(u, 0)+flow
            v = u


class Sweep:
    def __init__(self, layout, axis, sign):
        self.layout = layout
        self.axis, self.sign = axis, sign
        self.parts = layout.parts
        self.src, self.dst = -1, -2
        endpoints = set()
        self.nodes = []
        self.ids = []
        self.rules = {}
        self.flex = set()
        rows = defaultdict(dict)
        low, high = sorted((layout.bounds[axis]*sign, layout.bounds[axis+2]*sign))

        def bind(a, b, relaxed=None):
            if a == b:
                return
            key = a, b
            if key not in self.rules or relaxed is None:
                self.rules[key] = relaxed

        def together(a, b):
            bind(a, b)
            bind(b, a)

        for i, (part, record) in enumerate(zip(self.parts, layout.records)):
            start = len(self.ids)
            mapping = {xy: start+k for k, xy in enumerate(part.path)}
            self.nodes.append(mapping)
            self.ids.extend([i]*max(1, len(mapping)))
            if mapping:
                endpoints.update((start, start+len(mapping)-1))
                if all((i, j) in layout.peers for j in (0, 1)):
                    self.flex.add(i)
                pivots = record.pivots
                for p, q in zip(pivots, pivots[1:]):
                    a, b = mapping[p[:2]], mapping[q[:2]]
                    if p[axis] == q[axis] or p[2] != q[2]:
                        for k in range(a, b):
                            bind(k, k+1, i)
                            bind(k+1, k, i)
                    else:
                        # 不允许伸长。单格直段若夹在两个转角之间，不能继续缩短。
                        for k in range(a, b):
                            u, v = (k, k+1) if sign*p[axis] < sign*q[axis] else (k+1, k)
                            bind(v, u, i)
                            if b-a == 1 and len(pivots) > 2:
                                bind(u, v, i)
            for c in part.cells:
                x, y, z = c[axis]*sign, c[1-axis], c[2]
                k = mapping.get(c[:2], start)
                if x == low:
                    bind(self.src, k)
                if x == high:
                    bind(k, self.dst)
                rows[y, z][x] = k

        # 同一高度、同一扫描线上只有相邻的一对体素会在单步移动时产生新碰撞。
        for line in rows.values():
            for x, u in line.items():
                v = line.get(x+1)
                if v is None or self.ids[u] == self.ids[v]:
                    continue
                a, b = self.ids[u], self.ids[v]
                relaxed = tuple(k for node, k in ((u, a), (v, b)) if k in self.flex and node not in endpoints)
                bind(u, v, relaxed or None)
        starts = {}
        for k, i in enumerate(self.ids):
            starts.setdefault(i, k)

        def node(i, j):
            return self.nodes[i].get(self.parts[i].ports[j][:2], starts[i])

        for (i, j), (u, v) in layout.peers.items():
            together(node(i, j), node(u, v))
        # 对向空闲端口不得因为挪近一格而误接。
        ports = defaultdict(list)
        for i, part in enumerate(self.parts):
            for j, p in enumerate(part.ports):
                k = node(i, j)
                dx, dy = p[axis+3]*sign, p[4-axis]
                key = p[axis]*sign, p[1-axis], p[2], dx, dy, p[5]
                ports[key].append((k, p[6]))
        for (x, y, z, dx, dy, shape), ends in ports.items():
            for a, d in ends:
                for b, t in ports.get((x+dx+1, y+dy, z, -dx, -dy, shape), ()):
                    if self.ids[a] != self.ids[b] and (d != t or t == "Any"):
                        bind(a, b)
        self.starts = starts

    def solve(self, *, frozen=(), limit=48, minimal=False, target=None):
        graph = {i: {} for i in range(-2, len(self.ids))}
        allowed = {}
        for (a, b), relaxation in self.rules.items():
            if target is not None and b == self.dst:
                continue
            if isinstance(relaxation, int):
                movable = (relaxation,) if relaxation in self.flex else ()
            else:
                movable = relaxation or ()
            movable = tuple(k for k in movable if k not in frozen)
            if movable:
                allowed[a, b] = movable
            graph[a][b] = (2 if isinstance(relaxation, int) else 3) if movable else limit+1
        if target is not None:
            # 横移时只强制推动所选设备，外框可以暂时不缩小。
            graph[self.starts[target]][self.dst] = limit+1
        fixed = _cut(graph, self.src, self.dst, limit)
        if fixed is None:
            return
        if minimal:
            # 剩余网络中仍能抵达汇点的节点是所有最小割中必须移动的部分。
            incoming = defaultdict(list)
            for i, row in graph.items():
                for j, w in row.items():
                    if w:
                        incoming[j].append(i)
            todo = [self.dst]
            moving = set(todo)
            while todo:
                for i in incoming[todo.pop()]:
                    if i not in moving:
                        moving.add(i)
                        todo.append(i)
            fixed = graph.keys() - moving
        loose = set()
        for (a, b), choices in allowed.items():
            if a in fixed and b not in fixed and loose.isdisjoint(choices):
                loose.add(max(choices, key=lambda i: len(self.parts[i].path)))

        def shift(p, k):
            if k in fixed:
                return p
            point = list(p)
            point[self.axis] -= self.sign
            return tuple(point)

        records = []
        for i, (record, mapping) in enumerate(zip(self.layout.records, self.nodes)):
            if mapping:
                pivots = [shift(p, mapping[p[:2]]) for p in record.pivots]
                if len(pivots) == 2 and pivots[0] == pivots[1]:
                    pivots.pop()
                pillars = tuple(dict.fromkeys(shift(p, mapping[p]) for p in record.pillars))
                record = replace(record, pivots=tuple(pivots), pillars=pillars)
            elif self.starts[i] not in fixed:
                record = replace(record, transform=shift(record.transform, self.starts[i]),
                                 pillars=tuple(shift(p, self.starts[i]) for p in record.pillars))
            records.append(record)
        return records, loose


def _route(record, rule, occupied, bounds, preferred, blocked, *, ramps=True, budget=45000):
    """固定首尾的三维 A*。坡段必须直进直出，水平转向只能在平段发生。"""
    from heapq import heappop, heappush
    from .elevation import max_level

    start, goal = record.pivots[0], record.pivots[-1]
    if start in occupied or goal in occupied:
        return
    incoming, outgoing = record.directions
    radius = rule["max_pillar_support_radius"]
    first = (*start, -incoming[0], -incoming[1], False, radius+1 if start[:2] in blocked else 0)
    step = rule["z_step_length"]
    top = max_level(rule) if rule["can_go_up_down"] and "Pillars" in record.offsets else 0
    if step and not ramps:
        top = 0
    left, bottom, right, upper = bounds
    queue = [(0, 0, first)]
    cost = {first: 0}
    parent = {first: None}
    while queue and budget:
        _, g, state = heappop(queue)
        if g != cost[state]:
            continue
        budget -= 1
        x, y, z, vx, vy, ramp, gap = state
        if (x, y, z) == goal:
            if gap > radius:
                continue
            if (ramp and (vx, vy) != outgoing[:2]) or (-vx, -vy) == outgoing[:2]:
                continue
            turns = []
            while state:
                turns.append(state[:3])
                state = parent[state]
            points = turns[::-1]
            def delta(a, b):
                return b[0]-a[0], b[1]-a[1], b[2]-a[2]
            return tuple(p for i, p in enumerate(points) if i in (0, len(points)-1)
                         or delta(points[i-1], p) != delta(p, points[i+1]))

        moves = [(vx, vy, 0)]
        if not ramp:
            moves += [(-vy, vx, 0), (vy, -vx, 0)]
        if top:
            moves += [(vx, vy, h) for h in (-1, 1) if 0 <= z+h <= top]
        for dx, dy, dz in moves:
            distance = step if dz else 1
            u, v, w = x+distance*dx, y+distance*dy, z+dz
            if not (left <= u <= right and bottom <= v <= upper):
                continue
            if (u, v, w) in occupied:
                continue
            if dz and any((x+j*dx, y+j*dy, h) in occupied for j in range(step+1) for h in (z, w)):
                continue
            span = gap
            for t in range(1, distance+1):
                span = span+1 if (x+t*dx, y+t*dy) in blocked else 0
                if span > 2*radius:
                    break
            if span > 2*radius:
                continue
            key = u, v, w, dx, dy, bool(dz and step), span
            value = g + 10*max(1, distance) + 14*abs(dz) + 4*((vx, vy) != (dx, dy)) + 2*((u, v, w) not in preferred)
            if (u, v, w) == goal and (span > radius or (-dx, -dy) == outgoing[:2]):
                continue
            if value >= cost.get(key, 1 << 30):
                continue
            cost[key] = value
            parent[key] = state
            h = max(abs(goal[0]-u)+abs(goal[1]-v), abs(goal[2]-w)*step)
            heappush(queue, (value+13*h, value, key))


def _supports(part, record, rule, blocked):
    radius = rule["max_pillar_support_radius"]
    path = part.path
    ground = {c[:2] for c in part.cells if c[2] == 0}
    posts = set(record.pillars).intersection(path) - blocked
    anchors = posts | ground
    # 在原有柱脚和落地段之间补齐空档。支承半径沿运输线量，不用曼哈顿捷径。
    covered = -1
    for i, xy in enumerate(path):
        if xy in anchors:
            covered = i+radius
        if covered >= i:
            continue
        j = next((j for j in range(min(len(path)-1, i+radius), i-1, -1) if path[j] in anchors), None)
        if j is None:
            j = next((j for j in range(min(len(path)-1, i+radius), max(-1, i-radius-1), -1) if path[j] not in blocked), None)
            if j is None or "Pillars" not in record.offsets:
                raise ValueError("架高段不能在支承范围内立柱")
            posts.add(path[j])
        covered = j+radius
    return replace(record, pillars=tuple(xy for xy in path if xy in posts))


def reconnect(layout, sweep, records, loose, *, compact=True, ramps=True):
    from .repack import Layout

    bounds = list(layout.bounds)
    if compact:
        bounds[sweep.axis+2*int(sweep.sign > 0)] -= sweep.sign
    occupied, solid = set(), set()
    parts = {}
    for i, record in enumerate(records):
        if i in loose:
            continue
        part = parts[i] = layout.factory.part(record)
        if not occupied.isdisjoint(part.cells):
            raise ValueError("压缩后碰撞")
        occupied.update(part.cells)
        if part.building:
            solid.update(c[:2] for c in part.cells)
    for i, part in parts.items():
        r = records[i]
        if not part.path and not part.building:
            if r.pillars and any(c[:2] in solid for c in part.cells):
                raise ValueError("架高设备无法在建筑上立柱")
    # 落地的升降机占用整列柱脚空间。架高设备可与低处运输共用柱脚。
    if not layout.factory.native:
        solid.update(c[:2] for i, p in parts.items() if records[i].prototype in layout.factory.snapshot["lifts"]
                     and not records[i].transform[2] for c in p.cells)
    for i, record in enumerate(records):
        if i in loose or not record.pivots:
            continue
        part = parts[i]
        try:
            records[i] = _supports(part, record, layout.factory.rules[record.prototype], solid)
        except ValueError:
            loose.add(i)
            occupied.difference_update(part.cells)
    for i in sorted(loose, key=lambda k: (len(layout.parts[k].path), k)):
        old = records[i]
        path = _route(old, layout.factory.rules[old.prototype], occupied, bounds, layout.parts[i].cells, solid, ramps=ramps)
        if not path:
            raise ValueError(f"运输 {i} 不能改道")
        record = replace(old, pivots=path)
        part = layout.factory.part(record)
        if not occupied.isdisjoint(part.cells):
            raise ValueError("改道后碰撞")
        occupied.update(part.cells)
        records[i] = _supports(part, record, layout.factory.rules[record.prototype], solid)
    result = Layout(layout.factory, records)
    layout.compatible(result)
    if compact and result.score >= layout.score:
        raise ValueError("候选未缩小")
    return result


def _slide(layout, axis, sign, target, *, minimal):
    sweep = Sweep(layout, axis, sign)
    move = sweep.solve(minimal=minimal, target=target)
    if move:
        try:
            return reconnect(layout, sweep, *move, compact=False)
        except ValueError:
            return None


def _sideways(layout, sweep, records, loose):
    """优先移开发生最多交叠的设备，再横移整排设备让出布线空间。"""
    from collections import Counter

    axis = sweep.axis
    hits = Counter()
    banks = defaultdict(list)
    tracks = {cell for i in loose for cell in layout.parts[i].cells}
    for i, record in enumerate(records):
        if not layout.parts[i].building or record == layout.records[i]:
            continue
        cells = layout.factory.part(record).cells
        overlap = cells & tracks
        if overlap:
            hits[i] = len(overlap)
        if record.recipes:
            banks[record.prototype, record.transform[axis]].append(i)
    if not hits or not banks:
        return
    blocker = hits.most_common(1)[0][0]
    bank = max(banks.values(), key=len)
    middle = records[blocker].transform[1-axis]
    overlap = layout.factory.part(records[blocker]).cells & tracks
    # 沿与切口垂直的方向退让。若受边界限制，还可从另一侧压回。
    away = -1 if sum(c[1-axis]-middle for c in overlap) <= 0 else 1
    for sign in (away, -away):
        shifted = _slide(layout, 1-axis, sign, blocker, minimal=False)
        if not shifted:
            continue
        yield shifted
        if len(bank) > 1 and blocker not in bank:
            for direction in (sign, -sign):
                other = shifted
                for _ in range(3):
                    other = _slide(other, 1-axis, direction, bank[0], minimal=True)
                    if not other:
                        break
                    yield other


def _reduce(layout, axis, *, deep=False):
    sweep = Sweep(layout, axis, 1)
    trial = sweep.solve()
    if not trial:
        return
    records, loose = trial
    if not deep:
        for minimal in (False, True):
            trial = sweep.solve(minimal=True) if minimal else (records, loose)
            try:
                yield reconnect(layout, sweep, *trial, ramps=not layout.factory.native)
            except ValueError:
                continue
        return
    if not loose:
        return
    for alternative in _sideways(layout, sweep, records, loose):
        for result in _reduce(alternative, axis):
            if result.score < layout.score:
                yield result


def compact(layout, *, accept, deep=False):
    """只接纳评分严格降低的候选，无法继续压缩时返回最后一个有效解。"""
    while True:
        best = layout
        for axis in (0, 1):
            for option in _reduce(layout, axis):
                if option.score < best.score and accept(option):
                    best = option
        if best is layout and deep:
            for axis in sorted((0, 1), key=lambda a: layout.size[a]):
                for option in _reduce(layout, axis, deep=True):
                    if accept(option):
                        best = option
                        break
                if best is not layout:
                    break
        if best is layout:
            return layout
        layout = best
