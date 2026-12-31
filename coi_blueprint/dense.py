"""单棵或重复生产树的并行布局搜索。子进程只接收整数格框、端口、树边和初始布局。"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from math import inf
import os
from pathlib import Path
import subprocess

from .compact import _bounds, _copies, _front, _modules, _route, _stack
from .native import Network, actual_contacts


BINARY = Path(__file__).resolve().parents[1] / "local-data" / "bin" / (
    "dense_tree.exe" if os.name == "nt" else "dense_tree"
)


def _shape(e, rotate=False):
    if rotate:
        return (e.length, e.width, tuple((e.length-1-p.offset[1], p.offset[0], (p.direction+1) % 4)
                                         for p in e.ports))
    return e.width, e.length, tuple((p.offset[0], p.offset[1], p.direction) for p in e.ports)


def describe(group):
    ids = {k: i for i, k in enumerate(group.variants)}
    records = []
    for poses in group.variants.values():
        turns = {_shape(p): i for i, p in enumerate(poses)}
        records.append(str(len(poses)))
        for pose in poses:
            records.append(f"{pose.width} {pose.length} {turns.get(_shape(pose, True), -1)} {len(pose.ports)}")
            for j, port in enumerate(pose.ports):
                x, y = _front(pose, j)
                records.append(f"{x} {y} {port.direction}")
    for edge in group.links:
        records.append(f"{ids[edge.source]} {ids[edge.target]} {edge.output} {edge.input} {int(edge.adjacent)}")
    return "\n".join(records)+"\n"


def search(group, desc, binary, root, keep, radius, seed):
    data = f"{len(group.variants)} {root} {keep} {radius} {seed}\n"+desc
    reply = subprocess.run([str(binary)], input=data, stdout=subprocess.PIPE, text=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)
    lines = reply.stdout.splitlines()
    return int(lines[0]), [list(map(int, line.split())) for line in lines[1:]]


def materialize(group, row):
    keys = list(group.variants)
    machines = {}
    for i in range(3, len(row), 4):
        a, v, x, y = row[i:i+4]
        k = keys[a]
        machines[k] = replace(group.variants[k][v], x=x, y=y)
    if len(machines) == len(keys):
        return _route(machines, group.links, inf, inf)


def contacts_ok(trial, snapshot):
    if not snapshot or not snapshot.get("max_port_per_60"):
        return True
    expected = {
        ((k.source, trial.machines[k.source].ports[k.output].id.rsplit("@", 1)[-1]),
         (k.target, trial.machines[k.target].ports[k.input].id.rsplit("@", 1)[-1]))
        for k, path in trial.paths.items() if not path
    }
    return expected == actual_contacts(trial.machines.values(), snapshot)


def _rank(row):
    return row[0]*row[1], row[2], row


def _parallel(group, budget, stats):
    n = len(group.variants)
    large = n >= 10
    deep = budget >= 30_000
    if budget < 3000:
        trials, keep, radius = n, 24, 5
        parents, repeats, steps = 6, 1, 5000
    elif large and deep:
        trials, keep, radius = 4*n, 150, 10
        parents, repeats, steps = 64, 3, 175_000
    elif large or deep:
        trials, keep, radius = 2*n, 88, 8
        parents, repeats, steps = 24, 2, 55_000
    else:
        trials, keep, radius = n, 48, 6
        parents, repeats, steps = 10, 1, 20_000
    desc = describe(group)

    def tree(i):
        return search(group, desc, BINARY, i % n, keep, radius, i+5)

    def anneal(task):
        seed, row = task
        start = " ".join(map(str, row[3:]))
        return search(group, desc+start+"\n", BINARY, -1, steps, 0, seed)

    workers = min(trials, max(1, int(os.environ.get("COI_DENSE_WORKERS", min(8, os.cpu_count() or 1)))))
    stats.update(dense_workers=workers, dense_joins=0, dense_moves=0)
    with ThreadPoolExecutor(workers) as pool:
        # 按投递顺序归并，调度差异不影响同一构建的搜索顺序。
        rows = []
        for tested, result in pool.map(tree, range(trials)):
            stats["dense_joins"] += tested
            rows.extend(result[:10])
        # 同一摆法的端口排列可能有很多种，留出重启名额给其他空间形态。
        diverse = {}
        for row in sorted(rows, key=_rank):
            key = row[0], row[1], tuple(row[5::4]), tuple(row[6::4])
            diverse.setdefault(key, row)
        population = list(diverse.values())[:parents]
        # 分散重启以外，给最紧凑的空间形态追加独立冷却轨迹。
        # 不同的端口选择会影响整排能否贴合，即使子线面积相同。
        leaders = population[:10]
        for repeat in (repeats, 15 if deep and large else 2):
            elite = []
            for tested, result in pool.map(anneal, enumerate(population * repeat)):
                stats["dense_moves"] += tested
                elite.extend(result)
            rows.extend(elite)
            population = sorted(elite, key=_rank)[:12]
        if large and deep:
            for tested, result in pool.map(anneal, enumerate(leaders * 16)):
                stats["dense_moves"] += tested
                rows.extend(result)
    return sorted(rows, key=_rank)


def _strips(modules, count, width, length):
    # 以同向、对向及反射的轮廓互嵌。用格框先淘汰劣解，再整图寻路。
    sizes = [_bounds(m.poses[0].values()) for m in modules]
    seen = set()
    trials = []
    for i, (l, t, r, b) in enumerate(sizes):
        if i and width == length == inf:
            break  # 整条带旋转不改变目标
        for j, (u, v, s, e) in enumerate(sizes):
            if (r-l, b-t) != (s-u, e-v):
                continue
            for a, z in ((i, j), (j, i)):
                order = [a if k % 2 == 0 else z for k in range(count)]
                parts = [[(modules[k], 0, 0)] for k in order]
                for axis in (0, 1):
                    for gap, shift in ((0, 0), (1, 0), (2, 0), (0, -1), (0, 1), (0, -2), (0, 2)):
                        packed = _stack(parts, axis, gap, shift)
                        signature = tuple((k, x, y) for k, (_, x, y) in zip(order, packed))
                        if signature in seen:
                            continue
                        seen.add(signature)
                        w = max(sizes[k][2]+x for k, x, y in signature) - min(sizes[k][0]+x for k, x, y in signature)
                        h = max(sizes[k][3]+y for k, x, y in signature) - min(sizes[k][1]+y for k, x, y in signature)
                        if w <= width and h <= length:
                            trials.append(((w*h, abs(w-h)), packed))
    return sorted(trials, key=lambda t: t[0])


def improve(network, width, length, incumbent, budget, stats, snapshot=None):
    if budget < 3000 and (incumbent or not any("stored_product" in v[0].metadata for v in network.variants.values())):
        return incumbent
    # 整厂本身是一棵树时，也可换根搜索。先确认连通分量，再用边数排除环。
    maps = _copies(network, single=True)
    if not maps or not 4 <= len(maps[0]) <= 32:
        return incumbent
    network = network.with_reflections()
    group = Network({k: network.variants[k] for k in maps[0]},
                    [l for l in network.links if l.source in maps[0]], [])
    if len(group.links) != len(group.variants)-1:
        return incumbent
    if not BINARY.is_file():
        command = "python3 tools/build_dense.py" + (" --windows" if os.name == "nt" else "")
        stats["dense_diagnostic"] = f"缺少 {BINARY.name}，本次仅使用 Python 搜索。可在源码目录运行 {command}"
        return incumbent
    try:
        rows = _parallel(group, budget, stats)
    except (subprocess.CalledProcessError, OSError, ValueError, IndexError) as error:
        stats["dense_diagnostic"] = str(error)
        return incumbent

    best = incumbent
    seen = set()
    kept = 0
    for row in rows:
        key = tuple(row[3:])
        if key in seen:
            continue
        seen.add(key)
        unit = materialize(group, row)
        if not unit or not contacts_ok(unit, snapshot):
            continue
        modules = [m for m in _modules(network, maps, unit, mirrored=True) if all(m.poses)]
        for lower, packed in _strips(modules, len(maps), width, length):
            if best and lower > best.score[:2]:
                break
            machines = {k: replace(e, x=e.x+x, y=e.y+y)
                        for i, (m, x, y) in enumerate(packed) for k, e in m.poses[i].items()}
            trial = _route(machines, network.links, width, length)
            if trial and (not best or trial.score < best.score) and contacts_ok(trial, snapshot):
                best = trial
                stats["feasible"] += 1
        kept += 1
        if kept >= (48 if budget >= 30_000 else 12):
            break
    return best
