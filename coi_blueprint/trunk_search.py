"""以设备姿态和同料端口组为输入，并行搜索占地和三维分支。"""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import math
import os
import subprocess

from . import lifts, trunks
from .blueprint import Blueprint, Connection
from .compact import DIRECTIONS, footprint
from .dense import BINARY
from .elevation import max_level, transport_rule
from .flow_search import _score
from .geometry import GeometryValidator, _port_world
from .native import check_contacts, recessed_cells, verify_network
from .transport import normalize_shape


def _shape(s):
    return ("Pipe", "FlatConveyor", "LooseMaterialConveyor", "MoltenMetalChannel").index(normalize_shape(s))


def describe(variants, groups, request):
    snapshot = request.prototype_snapshot
    ids = {k: i for i, k in enumerate(variants)}
    lines = []
    for poses in variants.values():
        lines.append(f"{poses[0].metadata.get('external_ports', 0)} {len(poses)}")
        for e in poses:
            pins = []
            for p in e.ports:
                lead = recessed_cells(e, p, snapshot)
                x, y, _ = lead[-1] if lead else p.offset
                pins.append(f"{x} {y} {p.direction}")
            spare = []
            model = snapshot["machines"].get(e.prototype) or snapshot["storages"].get(e.prototype)
            heights = []
            if model:
                view = next(r for r in model["reflections" if e.mirror else "rotations"] if r["rot"] == e.rotation)
                heights = view.get("column_heights", [])
                used = {p.id.rsplit("@", 1)[-1] for p in e.ports}
                for p in view["ports"]:
                    if not p["z"] and not p.get("transport_only", True) and p["name"] not in used:
                        x, y = p["x"]-view["l"]+p["dx"], view["t"]-p["y"]-p["dy"]
                        spare.append(f"{x} {y} {1 << _shape(p['shape'])}")
            lines.append(f"{e.width} {e.length} {len(pins)} {len(spare)} {int(bool(heights))}")
            if heights:
                lines.append(" ".join(map(str, heights)))
            lines.extend(pins + spare)
    for group in groups:
        edge = group.edge
        shape = _shape(request.product_shapes[edge.material])
        rule = transport_rule(snapshot, edge.transport)
        kind = level = 0
        if rule:
            if rule["z_step_length"]:
                kind = 2
                bound = min(edge.capacity, sum(r for _, _, r in group.ends if r > 0))
                for z in range(1, max_level(rule)+1):
                    if not lifts.pair(request, replace(edge, rate=bound), z):
                        break
                    level = z
            else:
                kind, level = 1, max_level(rule)
        pins = " ".join(f"{ids[k]} {slot}" for k, slot, _ in group.ends)
        lines.append(f"{kind} {level} {shape} {len(group.ends)} {pins}")
    return "\n".join(lines)+"\n"


def _segments(group, paths, width, length, ends):
    """压缩度为二的普通运输格，保留分叉和直升降点。返回的拓扑不包含流量。"""
    graph = defaultdict(list)
    for path in paths:
        for a, b in zip(path, path[1:]):
            graph[a].append(b)
            graph[b].append(a)
    n = len(ends)
    number = {-i-1: i for i in range(n)}
    kinds, branches, paths, fittings = [], [], [], {}
    area = width*length

    def point(c):
        if c < 0:
            return ends[-c-1]
        return c % width, c % area // width, c // area

    for c, near in graph.items():
        if c >= 0 and len(near) > 2:
            key = number[c] = n+len(kinds)
            kinds.append(c//area)
            fittings[key] = [point(c)]
    for a, i in number.items():
        for b in graph[a]:
            cells = [point(a), point(b)]
            prev = a
            while b not in number:
                u, v = graph[b]
                prev, b = b, (u if v == prev else v)
                cells.append(point(b))
                if len(cells) > len(graph):
                    raise ValueError("干线形成环")
            if number[b] <= i:
                continue
            current, segment = i, [cells[0]]
            for (x, y, z), p in zip(cells, cells[1:]):
                dx, dy = p[0]-x, p[1]-y
                if abs(dx)+abs(dy) == 3 and p[2] != z:
                    left = (x+dx//3, y+dy//3, z)
                    right = (p[0]-dx//3, p[1]-dy//3, p[2])
                    lift = n+len(kinds)
                    kinds.append(-2*max(z, p[2]))
                    fittings[lift] = sorted((left, right), key=lambda q: q[2])
                    branches.append([current, lift])
                    paths.append(segment + [left])
                    current, segment = lift, [right]
                segment.append(p)
            branches.append([current, number[b]])
            paths.append(segment)
    spec = [kinds, branches]
    _, order, parent = trunks._walk(spec, n)
    rate = [end[2] for end in group.ends] + [0.] * len(kinds)
    for i in reversed(order[1:]):
        rate[parent[i]] += rate[i]
    for (a, b), path in zip(branches, paths):
        outgoing = rate[a] > 0 if parent[a] == b else rate[b] < 0
        if not outgoing:
            path.reverse()
        dest = b if outgoing else a
        if dest >= n and kinds[dest-n] < 0 and path[-1][2]:
            kinds[dest-n] -= 1
    return spec, paths, fittings


def materialize(request, network, width, length, rows, *, single=True):
    variants, groups = trunks.contract(network)
    stream = iter(rows)
    devices = {}
    for key, poses in variants.items():
        x, y, v = next(stream)
        devices[key] = replace(poses[v], x=x, y=y)
    specs, routes, positions = [], [], {}
    for index, group in enumerate(groups):
        ends = []
        for key, slot, _ in group.ends:
            e = devices[key]
            p = e.ports[slot]
            lead = recessed_cells(e, p, request.prototype_snapshot)
            ends.append(lead[-1] if lead else _port_world(e, p)[0])
        result = _segments(group, [next(stream) for _ in range(len(ends)-1)], width, length, ends)
        spec, paths, fittings = result
        specs.append(spec)
        routes.extend(paths)
        positions.update({f"branch-{index}-{k}": item for k, item in fittings.items()})
    if next(stream, None) is not None:
        raise ValueError("干线输出行数不符")
    expanded = trunks.expand(network, request, specs)
    required = defaultdict(dict)
    for edge, path in zip(expanded.links, routes, strict=True):
        for key, slot, a, b in ((edge.source, edge.output, path[0], path[1]),
                                (edge.target, edge.input, path[-1], path[-2])):
            if key in positions:
                required[key][slot] = (a, DIRECTIONS.index((b[0]-a[0], b[1]-a[1])))
    for key, points in positions.items():
        x, y, _ = map(min, zip(*points))
        for pose in expanded.variants[key]:
            e = replace(pose, x=x, y=y)
            if all(_port_world(e, e.ports[i]) == value for i, value in required[key].items()):
                devices[key] = e
                break
        else:
            raise ValueError(f"分支口与原型方向不符 {key}")

    bp = Blueprint(width, length, 1, list(devices.values()), metadata={
        "layout_mode": "native_snapshot", "trunk_trees": specs, "single_trunk": single})
    for i, (edge, path) in enumerate(zip(expanded.links, routes), 1):
        a, b = devices[edge.source], devices[edge.target]
        out, inp = a.ports[edge.output], b.ports[edge.input]
        start = recessed_cells(a, out, request.prototype_snapshot)
        end = recessed_cells(b, inp, request.prototype_snapshot)
        points = [_port_world(a, out)[0], *start, *path[1:-1], *reversed(end), _port_world(b, inp)[0]]
        bp.height = max(bp.height, 1+max(z for _, _, z in points))
        bp.connections.append(Connection(f"line-{i}", a.id, out.id, b.id, inp.id, points, capacity=edge.capacity,
                                         flow=edge.rate, transport=edge.transport, material=edge.material))
    box = footprint(bp)
    bp.width, bp.length = box["width"], box["length"]
    for e in bp.entities:
        e.x -= box["x"]
        e.y -= box["y"]
    for c in bp.connections:
        c.path = [(x-box["x"], y-box["y"], z) for x, y, z in c.path]
    error = verify_network(bp, expanded) or check_contacts(bp, request.prototype_snapshot)
    if error:
        raise ValueError(error)
    report = GeometryValidator().validate(bp, snapshot=request.prototype_snapshot)
    if not report.valid:
        raise ValueError(str(report.issues[0]))
    return bp


def _free(area, density, seed):
    ratio = (1, 1.2, 1.8, 2.3, 1.45, 3, .8, 1.1)[seed % 8]
    w = max(1, round(math.sqrt(area*density*ratio)))
    return w, max(1, round(area*density/w)), {}


def _cuts(size, poses, count):
    # 将完整解沿不同切口压缩，保留机器相对顺序，允许所有设备重新调整。
    w, h = size
    for k in range(count):
        axis = (k+int(w < h)) % 2
        cut = (k//2)*size[axis]//max(1, count//2-1)
        seed = {key: (x-int(not axis and x >= cut), y-int(axis and y >= cut), j)
                for key, (x, y, j) in poses.items()}
        yield w-int(not axis), h-axis, seed


def search(request, network, budget):
    from .row_search import Rows

    if (not BINARY.is_file() or budget < 3000 or not network.links or network.diagnostics
            or not any(key.startswith("junction-") for key in network.variants)
            or not request.prototype_snapshot.get("max_port_per_60")
            or not all(link.adjacent for link in network.links
                       if not (link.source.startswith(("junction-", "header-"))
                               and link.target.startswith(("junction-", "header-"))))):
        return
    variants, groups = trunks.contract(network)
    if any(not group.edge.adjacent or normalize_shape(request.product_shapes[group.edge.material])
           not in request.prototype_snapshot["mini_zips"] for group in groups):
        return
    n, m = len(variants), len(groups)
    if n > 3000 or m > 6000 or not m:
        return
    try:
        description = describe(variants, groups, request)
    except (ValueError, KeyError, StopIteration):
        return
    rows = Rows(variants, groups)
    if not rows.longest:
        return
    workers = max(1, min(32, int(os.environ.get("COI_DENSE_WORKERS", min(12, os.cpu_count() or 1)))))
    stats = dict(method="成排布置 · 多端口树布线 + 拥堵重布线 + 切口压缩", iterations=0, feasible=0,
                 dense_workers=workers, dense_moves=0, area_proven=False)
    best = seed = None
    near = []
    cache = {}

    def parameters(task):
        box, index, steps, mode, flight, tries = task
        w, h, positions = box
        warm = mode if positions else 0
        initial = "".join("%d %d %d\n" % positions.get(key, (-1, -1, -1)) for key in variants) if warm else ""
        return w, h, index, steps, tries, warm, flight, initial

    def run(args):
        w, h, index, steps, tries, warm, flight, initial = args
        data = f"{n} {m} {w} {h} {index}\n"+description+f"{steps} {tries} {warm} {flight}\n"+initial
        try:
            reply = subprocess.run([str(BINARY), "--trunks"], input=data, text=True, capture_output=True,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            return
        if reply.returncode or not reply.stdout:
            return
        header, *lines = reply.stdout.splitlines()
        bad = int(header.split()[0])
        if not bad:
            return w, h, lines
        if 0 < bad <= 16 and steps and not tries:
            return w, h, lines, bad, flight

    def batch(tasks, *, reroute=False):
        nonlocal best, seed
        limit = _score(best)[0] if best else math.inf
        tasks = [parameters(task) for task in tasks if task[0] and rows.area <= task[0][0]*task[0][1] <= limit
                 and max(task[0][:2]) <= 2048 and task[0][0]*task[0][1] <= 1048576]
        pending = [task for task in tasks if task not in cache]
        stats["dense_moves"] += sum(task[3] for task in pending)
        stats["iterations"] += len(pending)
        results = dict(zip(pending, pool.map(run, pending)))
        if scale == 1 and budget >= 30000:
            cache.update(results)
        found, retry = [], []
        for task in tasks:
            result = results.get(task, cache.get(task))
            if not result:
                continue
            if len(result) == 3:
                found.append(result)
            else:
                near.append(result)
        # 原生进程只报几何候选。按框大小排序，独立复核后才替换已知解。
        for w, h, lines in sorted(found, key=lambda r: (r[0]*r[1], abs(r[0]-r[1]), len(r[2]))):
            if best and w*h > _score(best)[0]:
                continue
            try:
                values = [list(map(int, line.split())) for line in lines]
                bp = materialize(request, network, w, h, values)
            except (ValueError, IndexError, KeyError, StopIteration):
                if reroute and len(retry) < 12:
                    # 屋顶跨度、空闲口误接等在独立复核时才能完全确定。
                    # 固定设备再次变换布线顺序，避免丢掉难得的紧凑布置。
                    start = {key: tuple(map(int, line.split())) for key, line in zip(variants, lines)}
                    retry.append((w, h, start))
                continue
            stats["feasible"] += 1
            if best is None or _score(bp) < _score(best):
                best = bp
                seed = {key: (e.x, e.y, values[i][2])
                        for i, (key, e) in enumerate(zip(variants, bp.entities))}
        if retry:
            batch((box, i*16, 0, 2, 6+i % 3, 0) for box in retry for i in range(16*scale))

    def repair(count, tries):
        # 只对少数布线已有进展的布置做局部重排。优先处理少数冲突和较小的框。
        limit = _score(best)[0] if best else math.inf
        near.sort(key=lambda t: (t[3], t[0]*t[1]))
        tasks = []
        for w, h, lines, bad, flight in near:
            if w*h < limit:
                start = {key: tuple(map(int, line.split())) for key, line in zip(variants, lines)}
                tasks.append(((w, h, start), 1000+len(tasks), 0, 1, flight, tries))
                if len(tasks) == count:
                    break
        near.clear()
        batch(tasks)

    def schedule():
        if rows.chains:
            if rows.foldable:
                # 横向工序并列折叠，先尝试高度紧贴最长一列的外框。
                batch(((rows.folded(i), i, 9000, 2, 6+i % 3, 0) for i in range(2048*scale)), reroute=True)
            for factor in (1.4, 1.5, 1.55, 1.6, 1.65, 1.68, 1.75, 1.8, 1.85, 2., 2.3):
                batch((rows.line(i, factor), i, 9000, 2, i % 3, 0) for i in range(128*scale))
                if best:
                    break
            repair(24*scale, 16)
            # 弯折的扇出占用整条横向通道。左右偏移改变可安放外围设备的连通区域。
            if any(children for row, children in rows.chains):
                for factor in (1.625, 1.78):
                    if best and rows.area*factor > _score(best)[0]+best.length:
                        break
                    batch((rows.line(i, factor, shift=True), i, 9000, 2, offset+i % 3, tries)
                          for i in range(192*scale) for offset, tries in ((0, 0), (3, 3)))
                repair(12*scale, 16)
        elif len(rows.recipes) == 1 and rows.longest >= 4:
            batch((rows.aisle(i), i, 9000, 2, 3+i % 3, 0) for i in range(256*scale))
            for wide in (False, True):
                batch((rows.pair(i, wide), i, 9000, 2, i % 3, 0) for i in range(144*scale))
                if best and _score(best)[0] < rows.area*1.23:
                    break
            repair(24*scale, 16)
        elif rows.longest >= 4 and n > 20:
            for gap in (3, 4, 5):
                batch((rows.strips(i, gap), i, 9000, 2, i % 2, 0) for i in range(84*scale))
                if best:
                    break
            if n >= 50:
                batch((rows.strips(i, 4, narrow=True), i, 9000, 2, 6+i % 3, 0) for i in range(96*scale))
        if not best or (n < 20 and _score(best)[0] > rows.area*1.35):
            for factor in (1.13, 1.18, 1.23, 1.28, 1.35, 1.5, 1.65, 1.85, 2.1, 2.4):
                if n >= 30 and factor < 1.5:
                    continue
                batch((_free(rows.area, factor, i), i, 38000, 0, i % 3, 0) for i in range(48*scale))
                if best:
                    break
            repair(24*scale, 20)
        for step in range(12*scale if n < 50 else 4):
            if not best:
                break
            score = _score(best)
            near.clear()
            batch((box, 300+step*24+i, moves, 1, i % 3, 0)
                  for i, box in enumerate(_cuts((best.width, best.length), seed, 24))
                  for moves in (0, 1800 if n < 30 else 3600))
            if score == _score(best) and n < 50:
                repair(12, 8)
            if score == _score(best):
                break
    with ThreadPoolExecutor(workers) as pool:
        # 增加种子可能改变局部压缩的起点。完整保存基础档，再比较加深后的终局。
        # 两次使用同一个匿名网络，只复用相同初态、参数和种子的原生布线结果。
        scale = 1
        schedule()
        if budget >= 30000:
            initial = best
            best = seed = None
            near.clear()
            scale = 2
            schedule()
            if initial and (not best or _score(initial) < _score(best)):
                best = initial
    if best:
        stats.update(buffer_count=sum("stored_product" in e.metadata for e in best.entities),
                     raised_belts=sum(e.prototype.startswith("Lift") for e in best.entities),
                     raised_junctions=sum(e.z > 0 for e in best.entities),
                     raised_pipes=sum(c.transport.startswith("Pipe") and any(z for _, _, z in c.path)
                                      for c in best.connections))
        stats.update(total_feasible=stats["feasible"], total_iterations=stats["iterations"]+stats["dense_moves"])
        best.metadata.update(search=stats, shared_ports=True)
        from .repack import tighten

        return tighten(request, best)
