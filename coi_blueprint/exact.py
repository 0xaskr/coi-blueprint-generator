"""固定小型生产网络的单层包围盒搜索，按面积从小到大枚举。"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import NamedTuple

from .compact import Candidate, DIRECTIONS, candidate
from .native import Network

# 限制位图和简单路径的递归深度。更大的实例继续使用通用搜索。
_MAX_AREA = 512
_BATCH = 64


class _Exhausted(Exception):
    pass


@dataclass
class _Budget:
    remaining: int

    def spend(self, amount=1):
        self.remaining -= amount
        if self.remaining < 0:
            raise _Exhausted


class _Pose(NamedTuple):
    body: int
    fronts: int
    external: int
    ports: tuple[int, ...]
    variant: int
    x: int
    y: int


def _bits(mask):
    while mask:
        bit = mask & -mask
        yield bit
        mask ^= bit


class _Box:
    def __init__(self, width, height, budget):
        self.width, self.height, self.budget = width, height, budget
        # 四边各加一格，既区分地块外的外接端，也避免位移时发生跨行折返。
        self.stride = width + 2
        row = (1 << width) - 1
        self.board = sum(row << self.index(0, y) for y in range(height))
        self.border = self.neighbors(~self.board)

    def index(self, x, y):
        return (y + 1) * self.stride + x + 1

    def point(self, bit):
        y, x = divmod(bit.bit_length() - 1, self.stride)
        return x - 1, y - 1

    def neighbors(self, mask):
        return self.board & ((mask << 1) | (mask >> 1) | (mask << self.stride) | (mask >> self.stride))

    def reaches(self, start, goals, free):
        # 从边界同时寻找所有外接首格。触及一个首格后不得借它通向其他端口。
        terminals = goals
        while goals:
            if not start:
                return False
            goals &= ~start
            free &= ~start
            start = self.neighbors(start & ~terminals) & free
        return True

    def placements(self, variants, linked):
        for i, pose in enumerate(variants):
            self.budget.spend()
            w, h = pose.width, pose.length
            if w > self.width or h > self.height:
                continue
            rect = sum(((1 << w) - 1) << self.index(0, y) for y in range(h))
            ports = []
            external = fronts = internal = 0
            for j, p in enumerate(pose.ports):
                dx, dy = DIRECTIONS[p.direction]
                bit = 1 << self.index(p.offset[0] + dx, p.offset[1] + dy)
                ports.append(bit)
                fronts |= bit
                if (pose.id, j) in linked:
                    internal |= bit
                else:
                    external |= bit
            if fronts & rect or fronts.bit_count() != len(ports):
                continue
            for y in range(self.height - h + 1):
                self.budget.spend(1 + (self.width - w) // 16)
                for x in range(self.width - w + 1):
                    shift = y * self.stride + x
                    if (internal << shift) & ~self.board:
                        continue
                    yield _Pose(rect << shift, fronts << shift, external << shift,
                                tuple(b << shift for b in ports), i, x, y)

    def layouts(self, groups, adjacent):
        # 每对机器只做一次相容检查，第三台可用的位置由前两台的候选集合取交集。
        cache = {}

        def partners(i, k, j):
            key = i, k, j
            if key not in cache:
                a = groups[i][k]
                self.budget.spend(1 + len(groups[j]) // 32)
                blocked = a.body | (a.external if adjacent else a.fronts)
                cache[key] = sum(1 << n for n, b in enumerate(groups[j])
                                 if not (blocked & (b.body | b.external)
                                         or (a.external if adjacent else a.body | a.external) & b.fronts))
            return cache[key]

        def extend(i, feasible, chosen):
            if i == len(groups):
                yield chosen
                return
            for bit in _bits(feasible[i]):
                self.budget.spend()
                k = bit.bit_length() - 1
                remaining = feasible.copy()
                for j in range(i + 1, len(groups)):
                    remaining[j] &= partners(i, k, j)
                    if not remaining[j]:
                        break
                else:
                    yield from extend(i + 1, remaining, chosen + [groups[i][k]])

        yield from extend(0, [(1 << len(g)) - 1 for g in groups], [])

    def route(self, pairs, free, external):
        """简单路径逐格回溯。外接口在继续占格后只会失去通路，可提前剪枝。"""
        self.budget.spend()
        if not self.reaches(free & self.border, external, free):
            return None
        if not pairs:
            return {}
        (link, start, end), *others = pairs
        allowed = free & ~external
        for _, a, b in others:
            allowed &= ~(a | b)
        path = []

        def walk(head, available, unvisited):
            self.budget.spend()
            if not self.reaches(head, end, available):
                return None
            path.append(head)
            if head == end:
                result = self.route(others, unvisited & ~head, external)
                if result is not None:
                    result[link] = [self.point(bit) for bit in path]
                    return result
            else:
                # 若路径日后再次经过当前格的邻格，可把中间一段替换为一步。
                # 这只会释放占格，所以无需枚举有这种绕路的解。
                adjacent = self.neighbors(head) & available
                for neighbor in _bits(adjacent):
                    result = walk(neighbor, available & ~(adjacent | head), unvisited & ~head)
                    if result is not None:
                        return result
            path.pop()
            return None

        return walk(start, allowed, free)

    def search(self, network):
        linked = {(k.source, k.output) for k in network.links} | {(k.target, k.input) for k in network.links}
        groups = {}
        for key, variants in network.variants.items():
            groups[key] = list(self.placements(variants, linked))
            if not groups[key]:
                return None
        order = sorted(groups, key=lambda key: len(groups[key]))
        adjacent = any(k.adjacent for k in network.links)
        shifts = (-self.stride, 1, self.stride, -1)
        for poses in self.layouts([groups[key] for key in order], adjacent):
            layout = dict(zip(order, poses))
            pairs = []
            reserved = 0
            direct = {}
            free = self.board & ~sum(p.body for p in poses)
            for link in network.links:
                a = layout[link.source].ports[link.output]
                b = layout[link.target].ports[link.input]
                if (a | b) & ~free:
                    if link.adjacent:
                        src = network.variants[link.source][layout[link.source].variant].ports[link.output]
                        dst = network.variants[link.target][layout[link.target].variant].ports[link.input]
                        if ((src.direction-dst.direction) % 4 == 2
                                and a.bit_length()-b.bit_length() == shifts[src.direction]):
                            direct[link] = []
                            continue
                    break
                if reserved & (a | b):
                    break
                reserved |= a | b
                pairs.append((link, a, b))
            else:
                external = self.board & sum(p.external for p in poses)
                paths = self.route(pairs, free, external)
                if paths is not None:
                    devices = {key: replace(network.variants[key][pose.variant], x=pose.x, y=pose.y)
                               for key, pose in layout.items()}
                    return candidate(devices, paths | direct)
        return None


def exact_search(network: Network, width: int, length: int, limit: int,
                 incumbent: Candidate | None) -> tuple[Candidate | None, int, int]:
    """从已知可行上界向下找更紧凑布局。一次预算折算为 64 个小分支。

    证明限于给定设备、端口分配候选和固定的物料连接。所有坐标都可平移到
    原点，故枚举长宽即可覆盖候选包围盒。两轴的地块限制和可选旋转可能
    不对称，不合并转置后的矩形。
    """
    if (limit <= 0 or not 1 <= len(network.variants) <= 3 or network.diagnostics
            or any(not poses for poses in network.variants.values())
            or any(not (0 <= p.offset[0] < e.width and 0 <= p.offset[1] < e.length)
                   for poses in network.variants.values() for e in poses for p in e.ports)):
        return incumbent, 0, 0
    lower = sum(min(e.width * e.length for e in poses) for poses in network.variants.values()) + sum(not k.adjacent for k in network.links)
    upper = min(width * length, incumbent.score[0] - 1 if incumbent else _MAX_AREA, _MAX_AREA)
    budget = _Budget(limit * _BATCH)
    boxes = sorted((w * h, max(w, h), h, w) for h in range(1, min(length, upper) + 1)
                   for w in range((lower + h - 1) // h, min(width, upper // h) + 1))
    try:
        for _, _, h, w in boxes:
            budget.spend()
            found = _Box(w, h, budget).search(network)
            if found:
                return replace(found, area_proven=True), limit - budget.remaining // _BATCH, 1
    except _Exhausted:
        return incumbent, limit, 0
    if incumbent and upper >= incumbent.score[0] - 1:
        incumbent = replace(incumbent, area_proven=True)
    return incumbent, limit - budget.remaining // _BATCH, 0
