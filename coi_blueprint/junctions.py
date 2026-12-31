"""把同一物料端口上的多笔流量变成有实体、有容量的分合流树。"""

from collections import defaultdict
from dataclasses import replace
from itertools import permutations
from math import fsum

from .blueprint import Entity, Port
from .production import EPSILON
from .transport import normalize_shape


def splitter(request, snapshot, shape):
    locked = request.locked_prototypes or ()
    mini = snapshot.get("mini_zips", {}).get(shape)
    if mini and mini["id"] not in locked:
        return mini
    key = f"Zipper_IoPortShape_{shape}"
    if key in snapshot.get("balancers", {}) and key not in locked:
        return dict(snapshot["balancers"][key], id=key)
    return None


def _poses(proto, key, material, degree):
    # Any 端口可双向使用，直接枚举支路与物理口的绑定。
    rotation = next(r for r in proto["rotations"] if r["rot"] == 0)
    compass = {(0, 1): 0, (1, 0): 1, (0, -1): 2, (-1, 0): 3}
    l, r, b, t = (rotation[k] for k in ("l", "r", "b", "t"))
    ports = [Port(p["name"], (p["x"]-l, t-p["y"], 0), compass[p["dx"], p["dy"]], material=material, entity_id=key)
             for p in rotation["ports"]]
    return [Entity(key, proto["id"], width=r-l+1, length=t-b+1,
                   ports=list(order), metadata={"native_bounds": [l, r, b, t]})
            for order in permutations(ports, degree)]


def expand(network, request, snapshot):
    """两端独立展开。每条原始流量保留一条支路，干线承担所有剩余支路之和。"""
    links = network.links
    count = 0
    for split in (True, False):
        groups = defaultdict(list)
        for i, line in enumerate(links):
            owner = (line.source, line.output) if split else (line.target, line.input)
            groups[owner].append(i)
        for (owner, port), indices in groups.items():
            if len(indices) < 2:
                continue
            line = links[indices[0]]
            shape = normalize_shape(request.product_shapes.get(line.material))
            proto = splitter(request, snapshot, shape)
            if not proto:
                network.diagnostics.append(f"{line.material} 缺少可用的原版分合流器")
                continue
            while len(indices) > 1:
                rate = fsum(links[i].rate for i in indices)
                if rate > line.capacity + EPSILON:
                    network.diagnostics.append(f"{line.material} 合计 {rate:g}/min 超过 {line.transport} 容量")
                    break
                count += 1
                key = f"junction-{count}"
                # 中间节点预留一个端口级联，末端最多接三条支路。
                size = 2 if len(indices) > 3 else len(indices)
                if split and len(indices) == 3:
                    size = 1
                degree = size + 1 + int(size < len(indices))
                network.variants[key] = _poses(proto, key, line.material, degree)
                trunk = (replace(line, source=owner, output=port, target=key, input=0, rate=rate)
                         if split else replace(line, source=key, output=0, target=owner, input=port, rate=rate))
                links.append(trunk)
                for j, i in enumerate(indices[:size], 1):
                    links[i] = (replace(links[i], source=key, output=j) if split
                                else replace(links[i], target=key, input=j))
                indices = indices[size:]
                owner, port = key, size+1


def spine(network, width, length, budget):
    """沿一条直线分配同料支路。尝试单侧并排和双侧对放，之后仍由整图寻路。"""
    from .compact import _front, _route

    links = network.links
    if len(links) != len(network.variants)-1 or len(links) not in (3, 5):
        return None, 0
    outgoing = defaultdict(list)
    for k in links:
        outgoing[k.source].append(k)
    if sum(1 for k in links if k.source not in {l.target for l in links}) != 1:
        return None, 0
    head = next(k for k in links if k.source not in {l.target for l in links})
    if not network.variants[head.source][0].recipe:
        return None, 0
    branches = outgoing[head.target]
    if len(branches) != 2 or network.variants[head.target][0].recipe:
        return None, 0

    def pose(key, index, direction):
        return [p for p in network.variants[key] if p.ports[index].direction == direction]

    def tee(key, directions, x, y):
        for p in network.variants[key]:
            if tuple(v.direction for v in p.ports) == directions:
                return replace(p, x=x, y=y)

    def proposals(source):
        a, b = branches
        if len(links) == 3:
            # 两台下游机器并排，由位于第一台正上方或正下方的三通分配。
            for side in (0, 2):
                for p in pose(a.target, a.input, side):
                    for q in pose(b.target, b.input, side):
                        for gap in range(1, 4):
                            for y in (1, source.length-p.length-1, 0, source.length-p.length):
                                one = replace(p, x=source.width+gap, y=y)
                                two = replace(q, x=one.x+p.width, y=y)
                                x0, y0 = _front(one, a.input)
                                node = tee(head.target, (3, (side+2)%4, 1), x0, y0)
                                if node:
                                    yield [source, one, two, node]
        elif len(outgoing[b.target]) == 2 and not network.variants[b.target][0].recipe:
            # 上下两组三通共用一列。两侧的输送口即使错开一格也能接弯带。
            c, d = outgoing[b.target]
            x = source.width
            for p in pose(a.target, a.input, 3):
                for q in pose(c.target, c.input, 1):
                    for r in pose(d.target, d.input, 3):
                        one = replace(p, x=x+1)
                        two = replace(q, x=x-q.width, y=source.length)
                        three = replace(r, x=x+1, y=p.length)
                        for upper, lower in ((source, two), (one, three), (source, three), (one, two)):
                            port = {e.id: i for e, i in ((source, head.output), (one, a.input),
                                                        (two, c.input), (three, d.input))}
                            y1, y2 = (_front(e, port[e.id])[1] for e in (upper, lower))
                            for i, j in ((3, 1), (3, 2), (2, 1)):
                                first = tee(head.target, (3, 1, 2), x, y1)
                                last = tee(b.target, (0, i, j), x, y2)
                                if first and last:
                                    yield [source, one, two, three, first, last]

    best, used = None, 0
    for source in pose(head.source, head.output, 1):
        for layout in proposals(source):
            if used >= budget:
                return best, used
            used += 1
            machines = {e.id: e for e in layout}
            if machines.keys() != network.variants.keys():
                continue
            trial = _route(machines, links, width, length)
            if trial and (not best or trial.score < best.score):
                best = trial
    return best, used
