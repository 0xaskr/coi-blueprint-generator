"""同料分合流树。搜索器只给出树形和高度，端口、流向、负荷与设备由原生产网络推导。"""

from collections import defaultdict
from dataclasses import dataclass, replace
from math import fsum

from . import junctions, lifts
from .elevation import max_level, transport_rule
from .native import Link, Network
from .production import EPSILON
from .transport import normalize_shape


@dataclass
class Trunk:
    edge: Link
    # 正流量为供端，负流量为需端。端口编号是该机器的逻辑端口，不是游戏中的编号。
    ends: list[tuple[str, int, float]]


def contract(network):
    """只收缩同一棵分合流树，不合并容量上限不同的干线。保留仓、烟囱和直管入口。"""
    variants = {k: v for k, v in network.with_reflections().variants.items() if not k.startswith("junction-")}
    nodes = defaultdict(list)
    for i, e in enumerate(network.links):
        for key in (e.source, e.target):
            if key not in variants:
                nodes[key].append(i)
    taken = set()
    trunks = []
    for i, edge in enumerate(network.links):
        if i in taken:
            continue
        ends = []
        queue = [i]
        while queue:
            j = queue.pop()
            if j in taken:
                continue
            taken.add(j)
            e = network.links[j]
            if (e.material, e.transport, e.capacity) != (edge.material, edge.transport, edge.capacity):
                raise ValueError("分合流物料或容量不一致")
            for key, slot, rate in ((e.source, e.output, e.rate), (e.target, e.input, -e.rate)):
                if key in variants:
                    ends.append((key, slot, rate))
                else:
                    queue.extend(nodes[key])
        if len(ends) < 2 or abs(fsum(rate for _, _, rate in ends)) > EPSILON:
            raise ValueError("干线供需不平衡")
        trunks.append(Trunk(edge, ends))
    return variants, trunks


def _walk(spec, n):
    if not isinstance(spec, list) or len(spec) != 2:
        raise ValueError("分支数据格式无效")
    kinds, edges = spec
    if not isinstance(kinds, list) or any(type(z) is not int for z in kinds):
        raise ValueError("分支高度格式无效")
    size = n + len(kinds)
    if not isinstance(edges, list) or len(edges) != size-1:
        raise ValueError("分支数量不符")
    graph = [[] for _ in range(size)]
    for row in edges:
        if not isinstance(row, list) or len(row) != 2 or any(type(i) is not int or not 0 <= i < size for i in row):
            raise ValueError("分支端点无效")
        a, b = row
        graph[a].append(b)
        graph[b].append(a)
    order = [0]
    parent = {0: None}
    for a in order:
        for b in graph[a]:
            if b not in parent:
                parent[b] = a
                order.append(b)
    if len(order) != size or any(len(v) != 1 for v in graph[:n]):
        raise ValueError("干线须为连通无环树，原端口只能作叶节点")
    return graph, order, parent


def expand(network, request, trees):
    if network.diagnostics or not request.preferences.get("buffer_io"):
        raise ValueError("需要有效的带仓生产网络")
    variants, groups = contract(network)
    if not isinstance(trees, list) or len(trees) != len(groups):
        raise ValueError("干线数量不符")
    snapshot = request.prototype_snapshot
    links = []
    for index, (group, spec) in enumerate(zip(groups, trees)):
        edge, ends = group.edge, group.ends
        n = len(ends)
        graph, order, parent = _walk(spec, n)
        kinds, branches = spec
        product = edge.material
        shape = normalize_shape(request.product_shapes[product])
        node = snapshot["mini_zips"].get(shape)
        rule = transport_rule(snapshot, edge.transport)
        limit = min(edge.capacity, snapshot["max_port_per_60"])
        balance = [e[2] for e in ends] + [0.] * len(kinds)
        for i in reversed(order[1:]):
            if not EPSILON < abs(balance[i]) <= limit + EPSILON:
                raise ValueError("干线存在空流或超出吞吐")
            balance[parent[i]] += balance[i]

        def source(a, b):
            return balance[a] > 0 if parent[a] == b else balance[b] < 0

        keys = [key for key, _, _ in ends]
        for i, kind in enumerate(kinds, n):
            neighbors = graph[i]
            key = f"branch-{index}-{i}"
            keys.append(key)
            if kind < 0:
                if len(neighbors) != 2:
                    raise ValueError("升降机必须恰有一进一出")
                height, down = divmod(-kind, 2)
                pair = lifts.pair(request, replace(edge, rate=abs(balance[i])), height)
                if not pair:
                    raise ValueError("升降机高度、科技或容量不符")
                variants[key] = lifts._poses(snapshot, pair[int(down)], key, product)
            else:
                if (not node or node["id"] in (request.locked_prototypes or ()) or len(neighbors) not in (3, 4)
                        or (kind and (not rule or kind > max_level(rule)))):
                    raise ValueError("分合流器端口、科技或高度无效")
                variants[key] = [replace(e, z=kind) for e in junctions._poses(node, key, product, len(neighbors))]

        def slot(a, b):
            if a < n:
                return ends[a][1]
            if kinds[a-n] < 0:
                return int(source(a, b))
            return graph[a].index(b)

        for a, b in branches:
            if not source(a, b):
                a, b = b, a
            load = abs(balance[a if parent[a] == b else b])
            # 原始物理口的直连权限必须来自快照。Any 与 Any 之间保持定向运输。
            direct = (edge.adjacent and any((i >= n and kinds[i-n] < 0)
                      or (i < n and not keys[i].startswith("header-")) for i in (a, b)))
            links.append(Link(keys[a], keys[b], slot(a, b), slot(b, a), product, load,
                              edge.transport, edge.capacity, direct))
    return Network(variants, links, [])
