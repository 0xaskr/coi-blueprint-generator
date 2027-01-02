"""把已有厂区的实体和物流转成带层高的正交约束图。使用游戏坐标，Y 正向朝北。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from functools import lru_cache

from .blueprint_code import ConcreteSurface
from .elevation import max_level
from .library import LibraryBlueprint


@dataclass(frozen=True)
class Part:
    cells: frozenset
    ports: tuple
    path: tuple = ()
    building: bool = False


def _rotate(x, y, rotation, reflected):
    if reflected:
        x = -x
    for _ in range(rotation):
        x, y = -y, x
    return x, y


def _pose(layout, rotation, reflected):
    def rotate(x, y):
        return _rotate(x, y, rotation, reflected)

    cells = [(*rotate(x, y), z) for left, right, y, low, size in layout["runs"]
             for x in range(left, right+1) for z in range(low, low+size)]
    ox, oy = layout["origins"][4*reflected+rotation]
    ox -= min(c[0] for c in cells)
    oy -= min(c[1] for c in cells)
    ports = tuple((*rotate(p["x"], p["y"]), p["z"], *rotate(p["dx"], p["dy"]), p["shape"], p["dir"])
                  for p in layout["ports"])
    return cells, ports, ox, oy


def _line(record, rule):
    points = record.pivots
    step = rule["z_step_length"]
    if ((step not in (0, 2) and any(p[2] for p in points)) or any(abs(x)+abs(y) != 1 or z for x, y, z in record.directions)
            or any(z < 0 or z > max_level(rule) for _, _, z in points)):
        raise ValueError("不支持的运输方向或高度")
    cells = {points[0]}
    path = [points[0][:2]]
    flat = []
    for (x, y, z), (u, v, w) in zip(points, points[1:]):
        distance = abs(u-x)+abs(v-y)
        if x != u and y != v or (not distance and z == w) or (w != z and distance != step*abs(w-z)):
            raise ValueError("运输主点未按原版步长相连")
        if distance > 8192 or len(path)+distance > 65536:
            raise ValueError("运输段超出可读范围")
        if not distance:
            cells.update((x, y, h) for h in range(min(z, w), max(z, w)+1))
            flat.append((0, 0))
            continue
        dx, dy = (u-x)//distance, (v-y)//distance
        flat.append((dx, dy))
        if w == z:
            cells.update((x+i*dx, y+i*dy, z) for i in range(1, distance+1))
        else:
            # 传送带坡段的两层均延伸到端点，相连的坡段在交界处占三层。
            dz = 1 if w > z else -1
            for i in range(abs(w-z)):
                cells.update((x+j*dx, y+j*dy, z+h*dz) for j in range(step*i, step*(i+1)+1)
                             for h in (i, i+1))
        path.extend((x+i*dx, y+i*dy) for i in range(1, distance+1))
    if len(path) != len(set(path)):
        raise ValueError("不压缩在同一列折返的运输段")
    start, end = record.directions
    dirs = [(-start[0], -start[1]), *flat, end[:2]]
    for i, (a, b) in enumerate(zip(points, points[1:]), 1):
        if step and a[2] != b[2] and not dirs[i-1] == dirs[i] == dirs[i+1]:
            raise ValueError("坡道两端未保持直行")
    if any(a == (-b[0], -b[1]) and a != (0, 0) for a, b in zip(dirs, dirs[1:])):
        raise ValueError("运输路径回头")
    ports = ((*points[0], *start[:2], rule["shape"], "Input"),
             (*points[-1], *end[:2], rule["shape"], "Output"))
    return Part(frozenset(cells), ports, tuple(path))


def contacts(parts):
    """用端口序号而非物料或相邻设备计数。双向口只记录一次物理连接。"""
    seen = defaultdict(list)
    pairs = {}
    for i, part in enumerate(parts):
        for j, (x, y, z, dx, dy, shape, direction) in enumerate(part.ports):
            for k, d in seen[x+dx, y+dy, z, -dx, -dy, shape]:
                if k[0] == i or d == direction != "Any":
                    continue
                if k in pairs or (i, j) in pairs:
                    raise ValueError("端口存在多重连接")
                pairs[k] = i, j
                pairs[i, j] = k
            seen[x, y, z, dx, dy, shape].append(((i, j), direction))
    return pairs


class Factory:
    def __init__(self, snapshot, *, native=False):
        self.snapshot = snapshot
        self.native = native
        self.rules = snapshot["transport_geometry"]
        if not snapshot.get("static_layouts"):
            raise ValueError("请先用原版 SDK 更新带有实体占格的本地快照")
        self.devices = set(snapshot["lifts"]) | set(snapshot["balancers"]) | {
            s["id"] for s in snapshot["mini_zips"].values()}

        @lru_cache(None)
        def pose(prototype, rotation, reflected):
            model = snapshot["static_layouts"].get(prototype)
            if not model:
                raise ValueError(f"没有 {prototype} 的本机构建占格数据")
            tiles, ports, dx, dy = _pose(model, rotation, reflected)
            if native and prototype not in self.devices:
                # 自动规划器额外封闭设备矩形的地面凹口，只允许本机端口直行通过。
                xs, ys, _ = zip(*tiles)
                unused = {(x, y) for x in range(min(xs), max(xs)+1) for y in range(min(ys), max(ys)+1)}
                unused.difference_update((x, y) for x, y, z in tiles if z == 0)
                for x, y, _, vx, vy, *_ in ports:
                    while (x+vx, y+vy) in unused:
                        x, y = x+vx, y+vy
                        unused.remove((x, y))
                tiles.extend((x, y, 0) for x, y in sorted(unused))
            return tiles, ports, dx, dy

        self.pose = pose

    def part(self, record):
        key = record.prototype
        if record.pivots:
            if not self.rules.get(key, {}).get("shape"):
                raise ValueError(f"没有 {key} 的本机构建运输数据")
            return _line(record, self.rules[key])
        x, y, z, rotation, reflected = record.transform
        cells, ports, dx, dy = self.pose(key, rotation, reflected)
        x += dx
        y += dy
        return Part(frozenset((x+a, y+b, z+c) for a, b, c in cells),
                    tuple((x+a, y+b, z+c, *d) for a, b, c, *d in ports), building=key not in self.devices)


class Layout:
    def __init__(self, factory, records):
        self.factory = factory
        self.records = records
        self.parts = []
        self.occupied = set()
        self.solid = set()
        for record in records:
            part = factory.part(record)
            if part.path and not set(record.pillars).issubset(part.path):
                raise ValueError("柱脚不在所属运输线路上")
            self.parts.append(part)
            if len(part.cells)+len(self.occupied) > 1_000_000:
                raise ValueError("单图占格超过导入器的内存预算")
            if not self.occupied.isdisjoint(part.cells):
                raise ValueError("原版三维占格发生重叠")
            self.occupied.update(part.cells)
            if part.building:
                self.solid.update((x, y) for x, y, _ in part.cells)
        self.peers = contacts(self.parts)
        self.bounds = (min(c[0] for c in self.occupied), min(c[1] for c in self.occupied),
                       max(c[0] for c in self.occupied), max(c[1] for c in self.occupied))
        self.size = self.bounds[2]-self.bounds[0]+1, self.bounds[3]-self.bounds[1]+1
        self.length = sum(len(p.path) for p in self.parts)
        w, h = self.size
        self.score = w*h, abs(w-h), self.length

    def outside(self):
        left, bottom, right, top = self.bounds
        return {(i, j) for i, part in enumerate(self.parts)
                for j, (x, y, _, dx, dy, *_) in enumerate(part.ports)
                if not (left <= x+dx <= right and bottom <= y+dy <= top)}

    def summary(self):
        return dict(width=self.size[0], length=self.size[1], area=self.score[0],
                    entities=len(self.parts), connections=len(self.peers)//2,
                    transport_tiles=self.length, occupied=len(self.occupied), outside_ports=len(self.outside()))

    def for_paving(self):
        # 旧蓝图能有负坐标，库 7 的地表原点却会按 UInt16 读回。必要时整厂同移。
        border = ConcreteSurface.BORDER
        dx, dy = (border - v if not 0 <= v - border <= 65535 else 0 for v in self.bounds[:2])
        if not (dx or dy):
            return self

        def move(point):
            return (point[0] + dx, point[1] + dy, *point[2:]) if point else ()

        return Layout(self.factory, [
            replace(r, transform=move(r.transform), pivots=tuple(map(move, r.pivots)),
                    pillars=tuple(map(move, r.pillars))) for r in self.records
        ])

    def compatible(self, other):
        if self.peers != other.peers or len(self.parts) != len(other.parts):
            raise ValueError("物理端口连接发生变化")
        for old, new in zip(self.records, other.records):
            if (old.prototype, old.recipes, old.product, old.directions, old.transform[2:]) != (
                    new.prototype, new.recipes, new.product, new.directions, new.transform[2:]):
                raise ValueError("设备设置或线路方向发生变化")


def repack(code, snapshot):
    from .seam import compact

    original = LibraryBlueprint(code)
    if (snapshot.get("library_version") != 7 or original.writer_save > snapshot["save_version"]
            or original.save > snapshot["save_version"]):
        raise ValueError("本地原型快照早于蓝图写入版本")
    factory = Factory(snapshot)
    start = Layout(factory, original.records)
    if original.surface and not original.surface.matches_box(*start.bounds[:2], *start.size):
        raise ValueError("原有混凝土范围与厂区不匹配，保留自定义地表，未执行压缩")
    outside = start.outside()
    best = compact(start, deep=True, accept=lambda option: outside <= option.outside()).for_paving()
    surface = ConcreteSurface.cover(*best.bounds[:2], *best.size)
    encoded = (code.strip() if best is start and original.surface == surface
               else original.write(best.records, surface=surface))
    # 独立读回最终字节。按新的字段边界写回旧几何和地表应逐字节还原输入。
    decoded = LibraryBlueprint(encoded)
    end = Layout(factory, decoded.records)
    start.compatible(end)
    if not outside <= end.outside() or end.score != best.score or decoded.surface != surface:
        raise ValueError("写回后包围盒、厂界端口或混凝土范围发生变化")
    if LibraryBlueprint(decoded.write(original.records, surface=original.surface)).data != original.data:
        raise ValueError("原配置未通过逆向写回复核")
    return {
        "name": original.name, "source_version": original.version, "source_save": original.save,
        "game_version": snapshot["game_version"], "build": snapshot["steam_build"],
        "before": start.summary(), "after": end.summary(), "blueprint_code": encoded,
        "surface": surface.to_dict(),
        "moved": sum(a.transform != b.transform for a, b in zip(original.records, decoded.records)),
        "changed_routes": sum(a.pivots != b.pivots for a, b in zip(original.records, decoded.records)),
        "routes": sum(bool(r.pivots) for r in original.records),
        "warehouses": sum(r.prototype in snapshot["storages"] for r in original.records),
    }


def _rebuild(blueprint, original, layout):
    """把游戏坐标变换还原为工作台左上原点。保留每条边的流量和逻辑口身份。"""
    left, _, _, top = layout.bounds
    old_left, _, _, old_top = original.bounds
    offsets = {}
    entities = []
    for i, entity in enumerate(blueprint.entities):
        x, y = original.records[i].transform[:2]
        u, v = layout.records[i].transform[:2]
        dx, dy = (u-left) - (x-old_left), (top-v) - (old_top-y)
        entities.append(replace(entity, x=entity.x+dx, y=entity.y+dy))
        offsets[entity.id] = dx, dy

    def shift(point, key):
        dx, dy = offsets[key]
        return point[0]+dx, point[1]+dy, point[2]

    wires = iter(layout.records[len(entities):])
    edges = []
    for edge in blueprint.connections:
        path = [shift(edge.path[0], edge.source_entity)]
        if len(edge.path) > 2:
            wire = next(wires)
            if wire.prototype != edge.transport:
                raise ValueError("运输原型不一致")
            points = wire.pivots
            path.append((points[0][0]-left, top-points[0][1], points[0][2]))
            for a, b in zip(points, points[1:]):
                diff = [v-u for u, v in zip(a, b)]
                length = sum(map(abs, diff))
                if sum(bool(n) for n in diff) != 1:
                    raise ValueError("自动生成的干线只允许直升管或等高带")
                dx, dy, dz = (n//length for n in diff)
                path.extend((a[0]+k*dx-left, top-a[1]-k*dy, a[2]+k*dz) for k in range(1, length+1))
        path.append(shift(edge.path[-1], edge.target_entity))
        edges.append(replace(edge, path=path))
    if next(wires, None):
        raise ValueError("运输数量不一致")
    height = 1+max(z for c in edges for _, _, z in c.path)
    return replace(blueprint, width=layout.size[0], length=layout.size[1], height=height,
                   entities=entities, connections=edges)


def tighten(request, blueprint):
    """对独立生成的干线解复用同一组切口。每个接纳的解都重新走生产、几何与编码校验。"""
    from .blueprint_code import encode_blueprint
    from .flow_search import _score
    from .seam import compact

    snapshot = request.prototype_snapshot
    if not snapshot.get("static_layouts"):
        return blueprint
    try:
        original = LibraryBlueprint(encode_blueprint(blueprint, request).code)
        start = Layout(Factory(snapshot, native=True), original.records)
    except ValueError:
        return blueprint
    if start.size != (blueprint.width, blueprint.length):
        return blueprint
    best = blueprint

    def accept(option):
        nonlocal best
        try:
            candidate = _rebuild(blueprint, start, option)
            if _score(candidate) >= _score(best):
                return False
            encode_blueprint(candidate, request)
        except ValueError:
            return False
        best = candidate
        return True

    compact(start, accept=accept)
    if best is not blueprint:
        stats = best.metadata["search"]
        stats["before_compaction"] = list(start.size)
        stats["method"] += " + 最小割压缩"
    return best
