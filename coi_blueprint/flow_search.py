"""共仓网络联合搜索。原生进程只处理几何，所有实体、物流和产能由 Python 独立复核。"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import math
import os
import subprocess

from . import lifts
from .blueprint import Blueprint, Connection
from .compact import footprint
from .dense import BINARY
from .elevation import max_level, transport_rule
from .geometry import GeometryValidator, _port_world
from .native import check_contacts, recessed_cells, verify_network


def describe(network, request, allow_height, *, low=False):
    ids = {k: i for i, k in enumerate(network.variants)}
    lines = []
    for poses in network.variants.values():
        lines.append(f"{poses[0].metadata.get('external_ports', 0)} {len(poses)}")
        for e in poses:
            lines.append(f"{e.width} {e.length} {len(e.ports)}")
            for p in e.ports:
                lead = recessed_cells(e, p, request.prototype_snapshot)
                x, y, _ = lead[-1] if lead else p.offset
                lines.append(f"{x} {y} {p.direction}")
    for edge in network.links:
        rule = transport_rule(request.prototype_snapshot, edge.transport) if allow_height else None
        level = radius = kind = 0
        if rule:
            radius = rule["max_pillar_support_radius"]
            if rule["z_step_length"]:
                for z in range(1, max_level(rule)+1):
                    if not lifts.pair(request, edge, z):
                        break
                    kind, level = 2, z
            else:
                kind, level = 1, max_level(rule)
        if low:
            level = min(level, 2 if kind == 2 else 3)
        lines.append(f"{ids[edge.source]} {ids[edge.target]} {edge.output} {edge.input} "
                     f"{int(edge.adjacent)} {kind} {level} {radius}")
    return "\n".join(lines)+"\n"


def _lift(poses, low, high):
    for pose in poses:
        a, b = sorted(pose.ports, key=lambda p: p.offset[2])
        x, y = low[0]-a.offset[0], low[1]-a.offset[1]
        if high == (x+b.offset[0], y+b.offset[1]):
            return replace(pose, x=x, y=y)
    raise ValueError("升降机姿态与快照不一致")


def materialize(network, request, width, length, rows, auto_size=True):
    n = len(network.variants)
    entities = {}
    for (key, poses), (x, y, v) in zip(network.variants.items(), rows[:n], strict=True):
        entities[key] = replace(poses[v], x=x, y=y)
    spans = [[i, z] for i, (z, left, *_) in enumerate(rows[n:]) if left]
    expanded = lifts.expand(network, request, spans)
    paths = []
    for i, (z, left, right, *tiles) in enumerate(rows[n:]):
        xy = [(c % width, c // width) for c in tiles]
        start, end, main = xy[:left], xy[left:left+right], xy[left+right:]
        path = [(x, y, z) for x, y in main]
        if left:
            for name, stub in (("up", start), ("down", end)):
                key = f"lift-{i}-{name}"
                entities[key] = _lift(expanded.variants[key], *stub[-2:])
            paths.extend(([(x, y, 0) for x, y in start[:-2]], path,
                          [(x, y, 0) for x, y in reversed(end[:-2])]))
        elif z:
            paths.append([*((*main[0], h) for h in range(z)), *path,
                          *((*main[-1], h) for h in reversed(range(z)))])
        else:
            paths.append(path)
    bp = Blueprint(width, length, 1, list(entities.values()), metadata={"layout_mode": "native_snapshot"})
    if spans:
        bp.metadata["lift_spans"] = spans
    for i, (link, path) in enumerate(zip(expanded.links, paths, strict=True), 1):
        a, b = entities[link.source], entities[link.target]
        out, inp = a.ports[link.output], b.ports[link.input]
        start = recessed_cells(a, out, request.prototype_snapshot)
        end = recessed_cells(b, inp, request.prototype_snapshot)
        points = [_port_world(a, out)[0], *start, *path, *reversed(end), _port_world(b, inp)[0]]
        bp.height = max(bp.height, 1+max(z for _, _, z in points))
        bp.connections.append(Connection(f"line-{i}", a.id, out.id, b.id, inp.id, points, capacity=link.capacity,
                                         flow=link.rate, transport=link.transport, material=link.material))
    if auto_size:
        box = footprint(bp)
        bp.width, bp.length = box["width"], box["length"]
        for e in bp.entities:
            e.x -= box["x"]
            e.y -= box["y"]
        for c in bp.connections:
            c.path = [(x-box["x"], y-box["y"], z) for x, y, z in c.path]
    snapshot = request.prototype_snapshot
    error = verify_network(bp, expanded) or check_contacts(bp, snapshot)
    if error:
        raise ValueError(error)
    report = GeometryValidator().validate(bp, snapshot=snapshot)
    if not report.valid:
        raise ValueError(str(report.issues[0]))
    return bp


def _score(bp):
    box = footprint(bp)
    return box["area"], abs(box["width"]-box["length"]), box["route_length"]


def _cut(seed, axis, cut):
    rows = []
    for x, y, v in seed:
        if axis:
            y -= y >= cut
        else:
            x -= x >= cut
        rows.append(f"{x} {y} {v}")
    return "1\n"+"\n".join(rows)+"\n"


def improve(bp, network, request, budget, auto_size):
    """以不同种子并行找可行解，再用多个切口逐行逐列缩框。没有固定地块上限。"""
    if not BINARY.is_file() or not network.links:
        return False
    group = network.with_reflections()
    n, m = len(group.variants), len(group.links)
    if not any(key.startswith("junction-") for key in group.variants):
        return False
    area = sum(min(e.width*e.length for e in poses) for poses in group.variants.values())
    deep = budget >= 30_000
    large = n >= 25
    samples = 12
    steps = min(4_950_000, 5*budget) if deep else 60_000 if budget >= 3000 else 15_000
    if not large:
        steps = min(steps, max(4000, budget))
    workers = min(samples, max(1, int(os.environ.get("COI_DENSE_WORKERS", min(samples, os.cpu_count() or 1)))))
    stats = dict(iterations=0, feasible=0, area_proven=False, dense_workers=workers, dense_moves=0,
                 method="共仓分合流 · 并行退火 + A* 重布线 + 逐行缩框")
    # 首轮优先尝试低层。后续缩框和放宽搜索均允许使用快照核验的所有高度。
    normal = describe(group, request, auto_size, low=True)
    full = describe(group, request, auto_size)

    def search(task):
        w, h, index, count, desc, start = task
        if min(w, h) < 1 or w*h < area or max(w, h) > 1024:
            return None
        data = f"{n} {m} {w} {h} {index} {count}\n"+desc+start
        try:
            reply = subprocess.run([str(BINARY), "--network"], input=data, text=True, capture_output=True,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            return None
        rows = reply.stdout.splitlines()
        if reply.returncode or len(rows) != 1+n+m or not rows[0].startswith("1 "):
            return None
        try:
            values = [list(map(int, row.split())) for row in rows[1:]]
            candidate = materialize(group, request, w, h, values, auto_size)
        except (ValueError, IndexError, KeyError):
            return None
        return candidate, values[:n]

    def batch(tasks):
        candidates = []
        for task, result in zip(tasks, pool.map(search, tasks)):
            stats["dense_moves"] += task[3]*(1 if task[-1] else 2)
            if result:
                stats["feasible"] += 1
                candidates.append(result)
        return min(candidates, key=lambda pair: _score(pair[0]), default=None)

    def shrink(trial, seed):
        rounds = 16 if deep else 6 if budget >= 3000 else 3
        for step in range(rounds):
            w, h = trial.width, trial.length
            # 先在低层保留原有通道，遇到瓶颈时才放开层数，延长退火。
            for attempt in range(2 if deep else 1):
                tasks = []
                for j in range(samples):
                    axis = (int(w < h)+j) % 2
                    cut = (j//2)*(w, h)[axis]//(samples//2-1)
                    count = min(12_000, steps//3)*(attempt+1)
                    desc = normal if deep and not attempt else full
                    tasks.append((w-int(not axis), h-axis, 1000+step*samples+j,
                                  count, desc, _cut(seed, axis, cut)))
                result = batch(tasks)
                if result and _score(result[0]) < _score(trial):
                    trial, seed = result
                    break
            else:
                break
        return trial

    # 每条连接预留初始走线空间，另试偶数边长的正方形，便于多支路对称放置。
    estimate = area+16*m
    width = math.ceil(math.sqrt(estimate))
    length = round(estimate/width)
    side = 2*round(math.sqrt(estimate)/2)
    # 同一方框用两种降温速度搜索。大网络深搜保留三次独立起点，不能凭当前密度提前剪枝。
    frames = [(width, length, normal, steps), (side, side, normal, steps+10_000),
              (side, side, normal, steps+20_000),
              (math.ceil(width*1.15), math.ceil(length*1.15), full, steps+30_000),
              (math.ceil(width*1.4), math.ceil(length*1.4), full, steps+40_000)]
    best = None
    with ThreadPoolExecutor(workers) as pool:
        for attempt, (w, h, desc, count) in enumerate(frames):
            if not auto_size:
                w, h = bp.width, bp.length
            result = batch([(w, h, i, count, desc, "") for i in range(samples)])
            if result:
                trial = shrink(*result) if auto_size else result[0]
                if best is None or _score(trial) < _score(best):
                    best = trial
            if best and (not (deep and large and auto_size) or attempt >= 2 or best.width*best.length == area):
                break
    if not best:
        return False
    bp.entities, bp.connections, bp.height = best.entities, best.connections, best.height
    if auto_size:
        bp.width, bp.length = best.width, best.length
    stats.update(buffer_count=sum("stored_product" in e.metadata for e in bp.entities),
                 raised_belts=len(best.metadata.get("lift_spans", [])),
                 raised_pipes=sum(c.transport.startswith("Pipe") and any(z for _, _, z in c.path)
                                  for c in bp.connections))
    bp.metadata.update(best.metadata, search=stats)
    return True
