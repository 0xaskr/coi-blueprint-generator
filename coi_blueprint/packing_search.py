"""并联子线的成对布局与异构拼接。局部位图只用于剪枝，整图重新寻路。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import product
from math import inf, isqrt
from random import Random

from .compact import Candidate, _bounds, _copies, _front, _modules, _route, _stack, candidate
from .native import Network
from .tree_search import squeeze

# 与小网络枚举相同，64 个位图分支或一次完整寻路消耗一轮。
_BATCH = 64


class _Stop(Exception):
    pass


@dataclass
class _Quota:
    left: int

    def use(self, n=1):
        if self.left < n:
            self.left = 0
            raise _Stop
        self.left -= n


def _rectangle(bits, width, height, stride, *, expand=False):
    """腐蚀得到矩形可放置的左上角，膨胀得到各可行位置覆盖的并集。"""
    for size, step in ((width, 1), (height, stride)):
        span = 1
        while span < size:
            offset = min(span, size-span)*step
            if expand:
                bits |= bits << offset
            else:
                bits &= bits >> offset
            span *= 2
    return bits


def _shape(pose, reverse=False):
    ports = []
    for p in pose.ports:
        x, y, _ = p.offset
        ports.append((pose.width-x-1, pose.length-y-1, (p.direction+2) % 4)
                     if reverse else (x, y, p.direction))
    return pose.width, pose.length, tuple(ports)


class _Pair:
    """只为第一条子线选择落点，第二条用快照里实际存在的反向姿态。"""

    def __init__(self, network, first, second):
        self.links = [link for link in network.links if link.source in first or link.source in second.values()]
        self.edges = {key: {} for key in first}
        self.direct = set()
        for link in self.links:
            if link.source in first:
                self.edges[link.source][link.output] = link.target, link.input
                self.edges[link.target][link.input] = link.source, link.output
                if link.adjacent:
                    self.direct.update(((link.source, link.output), (link.target, link.input)))
        self.options = {}
        self.rotatable = True
        for key in first:
            variants = {_shape(e): e for e in network.variants[second[key]]}
            self.options[key] = [(e, variants[_shape(e, True)]) for e in network.variants[key]
                                 if _shape(e, True) in variants]
            shapes = {_shape(e) for e, _ in self.options[key]}
            for w, h, ports in shapes:
                if (h, w, tuple((h-y-1, x, (side+1) % 4) for x, y, side in ports)) not in shapes:
                    self.rotatable = False
                    break
        self.body = 2*sum(options[0][0].width*options[0][0].length
                          for options in self.options.values() if options)
        self.choose_root()

    def choose_root(self, first=None):
        self.order = [first] if first else []
        while len(self.order) < len(self.options):
            def priority(key):
                edges = self.edges[key]
                pose = self.options[key][0][0] if self.options[key] else None
                attached = sum(other in self.order for other, _ in edges.values())
                return attached, len(edges), pose.width*pose.length if pose else 0

            self.order.append(max((key for key in self.options if key not in self.order), key=priority))

    def boxes(self, width, length, limit):
        if not all(self.options.values()):
            return []
        poses = [options[0][0] for options in self.options.values()]
        lower = self.body+sum(not l.adjacent for l in self.links)
        # 按一格宽的物流通道估算起始面积，允许直接交接的连接可省去进出两端的格子。
        # 得到首个解后，再试当前面积与纯设备占地之间的矩形。
        target = self.body+2*sum(e.width+e.length for e in poses)
        target -= 2*len(self.direct)
        if limit != inf:
            target = (self.body+limit+len(self.links))//2
        upper = min(limit, target+target//5, 4096)
        if upper < lower:
            return []
        boxes = []
        for h in range(1, min(upper, length)+1):
            for w in range((lower+h-1)//h, min(width, upper//h)+1):
                if w < h and width == length == inf and self.rotatable:
                    continue
                boxes.append((abs(w*h-target)+abs(w-h), w*h, abs(w-h), w, h))
        return sorted(boxes)


class _Box:
    def __init__(self, pair, width, height, quota):
        self.pair, self.quota = pair, quota
        self.width, self.height = width, height
        self.stride = width+2
        self.board = _rectangle(1 << (self.stride+1), width, height, self.stride, expand=True)
        self.border = self.board & self._neighbors(~self.board)
        self.coords = [(i % self.stride-1, i // self.stride-1) for i in range((height+2)*self.stride)]
        self.items = {}
        for key, variants in pair.options.items():
            self.items[key] = []
            for p, q in variants:
                if p.width > width or p.length > height:
                    continue
                mask = _rectangle(1, p.width, p.length, self.stride, expand=True)
                offsets = []
                for pose in (p, q):
                    points = [_front(pose, j) for j in range(len(pose.ports))]
                    offsets.append(tuple(x-pose.x+(y-pose.y)*self.stride for x, y in points))
                self.items[key].append((p, q, mask, *offsets))
        self.picked = []
        self.ends = {}
        self.back = {}

    def _neighbors(self, bits):
        return (bits >> 1) | (bits << 1) | (bits >> self.stride) | (bits << self.stride)

    def _reaches(self, wave, free, goals):
        while wave:
            near = self._neighbors(wave) | wave
            goals &= ~near
            if not goals:
                return True
            wave = near & free
            free &= ~wave
        return False

    def _positions(self, key, free, blocked, fits):
        choices = []
        edges = self.pair.edges[key]
        for index, (p, _, shape, offsets, _) in enumerate(self.items[key]):
            valid = fits[p.width, p.length]
            linked = []
            for j, offset in enumerate(offsets):
                available = ~blocked
                if j in edges:
                    available = free
                    if edges[j] in self.ends:
                        target = self.ends[edges[j]]
                        available |= 1 << target
                        if (key, j) in self.pair.direct:
                            x, y, _ = p.ports[j].offset
                            inside = self.back[edges[j]]
                            if inside-offset == target-(y*self.stride+x):
                                available |= 1 << inside
                        linked.append((offset, target))
                valid &= available >> offset if offset >= 0 else available << -offset
            if not self.picked:
                # 只在两个左角放首台机器。右边两个角由另一条子线占用。
                valid &= (1 << (self.stride+1)) | (1 << ((self.height-p.length+1)*self.stride+1))
            self.quota.use((valid.bit_count()+15)//16)
            while valid:
                bit = valid & -valid
                valid ^= bit
                pos = bit.bit_length()-1
                x, y = self.coords[pos]
                dx, dy = self.width-p.width-x, self.height-p.length-y
                opposite = (dy+1)*self.stride+dx+1
                if (shape << pos) & (shape << opposite):
                    continue
                distance = min(x, dx)+min(y, dy)
                for offset, target in linked:
                    a, b = self.coords[pos+offset]
                    u, v = self.coords[target]
                    distance += abs(a-u)+abs(b-v)
                choices.append((distance, index, pos, opposite))
        return sorted(choices)

    def search(self, bodies=0, fronts=0, external=0, paths=(), area=0):
        depth = len(self.picked)
        if depth == len(self.pair.order):
            self.quota.use(_BATCH)
            machines = {}
            for p, q, x, y in self.picked:
                machines[p.id] = replace(p, x=x, y=y)
                machines[q.id] = replace(q, x=self.width-p.width-x, y=self.height-p.length-y)
            return _route(machines, self.pair.links, self.width, self.height)

        blocked = bodies | fronts
        free = self.board & ~blocked
        # 允许相接的首格可以落进关联设备内部。这里放宽覆盖估计，落子后再核对双方端口。
        room = self.board & ~(bodies | external) if self.pair.direct else free
        fits, cover = {}, 0
        for name in self.pair.order[depth:]:
            for p, *_ in self.items[name]:
                size = p.width, p.length
                if size not in fits:
                    fits[size] = _rectangle(room, *size, self.stride)
                    cover |= _rectangle(fits[size], *size, self.stride, expand=True)
        if cover.bit_count() < self.pair.body-area:
            return None

        key = self.pair.order[depth]
        for _, index, pos, opposite in self._positions(key, free, blocked, fits):
            self.quota.use()
            p, q, shape, offsets, rotated = self.items[key][index]
            placed = (shape << pos) | (shape << opposite)
            occupied = bodies | placed
            blocked_fronts = placed & fronts
            mouths, added = external, 0
            attached = set()
            for j, (a, b) in enumerate(zip(offsets, rotated)):
                far = self.pair.edges[key].get(j)
                if (key, j) in self.pair.direct and self.back.get(far) == pos+a:
                    # _positions 已保证此处是面对面接触。另一条子线关于矩形中心对称。
                    target = self.ends[far]
                    blocked_fronts &= ~((1 << target) | (1 << (len(self.coords)-1-target)))
                    attached.add(j)
                    continue
                mask = (1 << (pos+a)) | (1 << (opposite+b))
                added |= mask
                if far is None:
                    mouths |= mask
            if blocked_fronts or added & occupied or added.bit_count() != 2*(len(offsets)-len(attached)):
                continue
            opened = free & ~(occupied | added)
            goals = mouths & self.board & ~self.border
            if goals and not self._reaches(opened & self.border, opened, goals):
                continue
            # 旧线路也可能被新设备截断。这里只验证连通性，独占格交给完整寻路。
            pairs = paths + tuple((1 << (pos+offsets[j]), 1 << self.ends[far])
                                  for j, far in self.pair.edges[key].items() if far in self.ends and j not in attached)
            if any(not self._reaches(start, opened, end) for start, end in pairs):
                continue
            self.picked.append((p, q, *self.coords[pos]))
            for j, d in enumerate(offsets):
                self.ends[key, j] = pos+d
                x, y, _ = p.ports[j].offset
                self.back[key, j] = pos+y*self.stride+x
            result = self.search(occupied, fronts | added, mouths, pairs, area+2*p.width*p.length)
            if result:
                return result
            for j in range(len(offsets)):
                del self.ends[key, j], self.back[key, j]
            self.picked.pop()
        return None


def _families(network):
    graph = {k: [] for k in network.variants}
    for link in network.links:
        graph[link.source].append(link.target)
        graph[link.target].append(link.source)
    seen = set()
    classes = defaultdict(list)
    for key in graph:
        if key in seen:
            continue
        keys = [key]
        seen.add(key)
        for k in keys:
            for other in graph[k]:
                if other not in seen:
                    keys.append(other)
                    seen.add(other)
        poses = (network.variants[k][0] for k in keys)
        signature = tuple(sorted((e.prototype, e.recipe or "") for e in poses))
        classes[signature].append(keys)
    for groups in classes.values():
        variants = {k: network.variants[k] for group in groups for k in group}
        links = [k for k in network.links if k.source in variants]
        maps = _copies(Network(variants, links, [])) if len(groups) > 1 else []
        yield groups, maps


def _search_boxes(pair, width, length, quota, best):
    upper = best.score[0] if best else inf
    first = best is None
    for _, area, diff, w, h in pair.boxes(width, length, upper):
        if best and (area, diff) >= best.score[:2]:
            continue
        if quota.left < _BATCH:
            break
        # 给各个宽高比尝试机会。某个矩形搜索不完时保留其他矩形中已经验证的解。
        limit = min(quota.left, 128*_BATCH)
        local = _Quota(limit)
        try:
            local.use()
            box = _Box(pair, w, h, local)
            if all(box.items.values()):
                trial = box.search()
                if trial and (best is None or trial.score < best.score):
                    best = trial
        except _Stop:
            pass
        quota.use(limit-local.left)
        if first and best:
            break
    return best


def _pair_search(pair, width, length, quota):
    # 首轮从分支多的设备出发，再试从链端起步。保留两种外形供整厂拼接。
    base = _search_boxes(pair, width, length, quota, None)
    if not base:
        return []
    pair.choose_root(min(pair.order, key=lambda key: len(pair.edges[key])))
    other = _search_boxes(pair, width, length, quota, base)
    return [base] if other is base else [base, other]


def _panels(network, width, length, incumbent, quota):
    families = list(_families(network))
    left = sum(bool(maps) and 2 <= len(keys[0]) <= 8 for keys, maps in families)
    for groups, maps in families:
        if maps and 2 <= len(groups[0]) <= 8:
            pair = _Pair(network, *maps[:2])
            allowance = quota.left * 3 // (4*left)
            local = _Quota(allowance)
            units = _pair_search(pair, width, length, local)
            quota.use(allowance-local.left)
            left -= 1
            if units:
                for a, b in zip(maps[::2], maps[1::2]):
                    mapping = {**a, **{maps[1][k]: v for k, v in b.items()}}
                    yield units, mapping
                if len(maps) % 2:
                    # 落单的子线沿用成对方案的一半，最终仍会单独分配端口并整图寻路。
                    halves = [candidate({k: unit.machines[k] for k in maps[0]},
                                        {l: v for l, v in unit.paths.items() if l.source in maps[0]})
                              for unit in units]
                    yield halves, maps[-1]
                continue
        for keys in groups:
            if len(keys) == 1:
                key, = keys
                unit = candidate({key: network.variants[key][0]}, {})
            elif incumbent:
                unit = candidate({k: incumbent.machines[k] for k in keys},
                                 {l: v for l, v in incumbent.paths.items() if l.source in keys})
            else:
                return
            yield [unit], {k: k for k in keys}


def _rows(panels):
    """先排规则行列。异构子线再按宽度分行，允许各行容纳不同数量的设备。"""
    n = len(panels)
    for gap in range(3):
        for i in range(max(map(len, panels))):
            modules = [panel[i % len(panel)] for panel in panels]
            for columns in dict.fromkeys([1, n, isqrt(n), (n+isqrt(n)-1)//isqrt(n)]):
                yield [modules[j:j+columns] for j in range(0, n, columns)], gap

    rng = Random(0)
    for _ in range(192):
        modules = [rng.choice(group) for group in panels]
        rng.shuffle(modules)
        widths = []
        for module in modules:
            l, t, r, b = _bounds(module.poses[0].values())
            widths.append(r-l)
        limit = rng.randint(max(widths), sum(widths))
        rows, length = [[]], 0
        for module, width in zip(modules, widths):
            if length+width > limit:
                rows.append([])
                length = 0
            rows[-1].append(module)
            length += width
        yield rows, rng.randrange(3)


def _bands(machines, axis):
    """沿空行或空列切成连续设备带。线路允许重走，因此不计入投影。"""
    spans = []
    for k, e in machines.items():
        start = e.position[axis]
        spans.append((start, start+(e.width if axis == 0 else e.length), k))
    bands = []
    for start, end, key in sorted(spans):
        if not bands or start > bands[-1][1]:
            bands.append((start, end, [key]))
        else:
            left, right, keys = bands[-1]
            keys.append(key)
            bands[-1] = left, max(right, end), keys
    return bands


def _shear(network, width, length, best, quota):
    """在相邻的两条过道之间斜切。两半错开，使各自的外接口仍可借另一侧通行。"""
    for axis in (0, 1):
        bands = _bands(best.machines, axis)
        for i in range(1, len(bands)-1):
            start, end, keys = bands[i]
            if len(keys) < 2:
                continue
            gap = min(start-bands[i-1][1], bands[i+1][0]-end)
            tail = {k for _, _, group in bands[i+1:] for k in group}
            l, t, r, b = _bounds([best.machines[k] for k in keys])
            centers = {}
            for k in keys:
                e = best.machines[k]
                offsets = 2*e.x+e.width-l-r, 2*e.y+e.length-t-b
                centers[k] = offsets[axis], offsets[1-axis]
            tried = set()
            for u, v in ((1, 1), (1, -1), (1, 2), (1, -2), (2, 1), (2, -1), (0, 1), (0, -1)):
                half = frozenset(k for k, (x, y) in centers.items() if u*x+v*y > 0)
                if not half or len(half) == len(keys) or half in tried:
                    continue
                tried.add(half)
                moving = tail | half
                for step in range(gap, 0, -1):
                    if quota.left < _BATCH:
                        return best
                    quota.use(_BATCH)
                    dx, dy = (step, 0) if axis == 0 else (0, step)
                    machines = {k: replace(e, x=e.x-dx, y=e.y-dy) if k in moving else e
                                for k, e in best.machines.items()}
                    trial = _route(machines, network.links, width, length)
                    if trial and trial.score < best.score:
                        # 移动后过道的位置和数量都可能改变。
                        return trial
    return best


def improve(network: Network, width, length, incumbent: Candidate | None, budget: int):
    """仅返回通过整图寻路的改进解。局部对称限制和预算裁剪不构成最优性证明。"""
    slots = [(k.source, k.output) for k in network.links]+[(k.target, k.input) for k in network.links]
    if (budget <= 0 or not network.variants or network.diagnostics or any(not p for p in network.variants.values())
            or len(set(slots)) != len(slots)):
        return incumbent, 0
    quota = _Quota(_BATCH*budget)
    best = incumbent
    sources = list(_panels(network, width, length, incumbent, quota))
    if sum(len(mapping) for _, mapping in sources) != len(network.variants):
        return best, budget-quota.left//_BATCH
    for i in range(max(len(units) for units, _ in sources)):
        panels = [list(_modules(network, [mapping], units[i % len(units)])) for units, mapping in sources]
        if not all(panels):
            continue
        seen = set()
        try:
            for rows, gap in _rows(panels):
                quota.use()
                lines = [_stack([[(m, 0, 0)] for m in row], 0, gap, 0) for row in rows]
                packed = _stack(lines, 1, gap, 0)
                signature = tuple((id(m), x, y) for m, x, y in packed)
                if signature in seen:
                    continue
                seen.add(signature)
                machines = {k: replace(e, x=x+e.x, y=y+e.y)
                            for module, x, y in packed for k, e in module.poses[0].items()}
                l, t, r, b = _bounds(machines.values())
                if r-l > width or b-t > length or (best and (r-l)*(b-t) > best.score[0]):
                    continue
                quota.use(_BATCH)
                result = _route(machines, network.links, width, length)
                if result and (best is None or result.score < best.score):
                    best = result
        except _Stop:
            pass
    # 规则行列的间距相同，但背靠背的模块往往可以贴合。逐缝收紧后再按原地块整图寻路。
    remaining = quota.left//_BATCH
    if best and not best.area_proven and remaining >= 2:
        packed, used = squeeze(network, best, min(remaining-1, 8*len(best.machines)))
        quota.use(_BATCH*used)
        if packed.score < best.score:
            quota.use(_BATCH)
            result = _route(packed.machines, network.links, width, length)
            if result and result.score < best.score:
                best = result
        while quota.left >= _BATCH:
            trial = _shear(network, width, length, best, quota)
            if trial is best:
                break
            best = trial
    return best, budget-quota.left//_BATCH
