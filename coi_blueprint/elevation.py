"""原版跨层物流。按快照核对净高，只在可支承的列立柱。"""

from __future__ import annotations

from .compact import DIRECTIONS, _front, _inside
from .transport import available_transport


def transport_rule(snapshot, transport):
    if not snapshot or not transport:
        return None
    rule = snapshot.get("transport_geometry", {}).get(transport)
    if not (rule and rule["can_go_up_down"] and rule["needs_pillars"]
            and rule["max_pillar_height"] > 1 and rule["max_pillar_support_radius"] > 0):
        return None
    if transport.startswith("Pipe") and rule["z_step_length"] == 0:
        return rule
    if transport.startswith(("FlatConveyor", "LooseMaterialConveyor")) and rule["z_step_length"] == 2:
        return rule
    return None


def pipe_rule(snapshot, transport):
    return transport_rule(snapshot, transport) if transport and transport.startswith("Pipe") else None


def max_level(rule):
    # Build 27648622 的 TransportPillarProto.MAX_PILLAR_HEIGHT 为 6。
    # 原版接口文档指明平地支撑至 Z=5，顶部附件占一格。轨迹能解析不代表可立柱。
    return min(5, rule["max_pillar_height"] - 1)


def roof(entity, snapshot):
    """缺少原版高度时保守封闭整个运输高度，不能根据蓝图中的 levels 推测屋顶。"""
    snapshot = snapshot or {}
    model = (snapshot.get("machines", {}).get(entity.prototype) or snapshot.get("storages", {}).get(entity.prototype)
             or snapshot.get("lifts", {}).get(entity.prototype))
    if model:
        for view in model.get("reflections" if entity.mirror else "rotations", ()):
            if view["rot"] == entity.rotation:
                return view.get("column_heights")
    return None


def external_spans(request):
    spans = {}
    for material, shape in request.product_shapes.items():
        transport = available_transport(shape, request, request.prototype_snapshot)
        rule = pipe_rule(request.prototype_snapshot, transport)
        if rule:
            spans[material] = 2*rule["max_pillar_support_radius"]+1
    return spans


def pillars(tiles, radius, blocked=()):
    """支承距离按折线的水平格数计。同一根立管在地面只占一格。"""
    if not tiles or tiles[0][2] or tiles[-1][2] or radius < 1:
        raise ValueError("管道需从地面接入，且必须有支柱支撑范围")
    # 竖直段必须落地。保留弯头，不准同一管在自己的正上方折返。
    columns = []
    ground = []
    for x, y, z in tiles:
        xy = x, y
        if columns and xy == columns[-1]:
            if z == 0:
                ground[-1] = True
        else:
            columns.append(xy)
            ground.append(z == 0)
    if len(set(columns)) != len(columns):
        raise ValueError("立管不能在同一列折返")
    # 每个地面段的端点与立管均有支承。相邻两柱间的空格由两侧各覆盖 radius。
    last = 0
    result = [columns[0]]
    for end, at_ground in enumerate(ground):
        if not at_ground or end == 0:
            continue
        while end-last > 2*radius+1:
            for index in range(last+2*radius+1, last, -1):
                if columns[index] not in blocked:
                    result.append(columns[index])
                    last = index
                    break
            else:
                raise ValueError("高架管跨度超过支柱支撑范围，且中间无空地立柱")
        result.append(columns[end])
        last = end
    return result


def ramp(start, direction, height):
    """两格直线升一层。内部逐格路径在中点换层，写码时还原为原版斜坡主点。"""
    x, y = start
    dx, dy = direction
    path = [(x, y, 0)]
    for z in range(height):
        path.extend(((x+dx, y+dy, z), (x+dx, y+dy, z+1), (x+2*dx, y+2*dy, z+1)))
        x, y = x+2*dx, y+2*dy
    return path


def belt_profile(tiles):
    """仅接受两端直坡、中间等高的桥。返回原版主点、完整净空和按支撑顺序排列的列。"""
    height = max(z for _, _, z in tiles)
    run = 3*height
    if height < 1 or len(tiles) < 2*run+3:
        raise ValueError("传送带坡道长度不足")
    deck = tiles[run:-run]
    if any(z != height for _, _, z in deck):
        raise ValueError("坡道之间必须保持同一高度")
    for base, second, side in ((tiles[0], tiles[1], tiles[:run+2]),
                               (tiles[-1], tiles[-2], tiles[-1:-run-3:-1])):
        dx, dy = second[0]-base[0], second[1]-base[1]
        slope = ramp(base[:2], (dx, dy), height)
        x, y, z = slope[-1]
        if abs(dx)+abs(dy) != 1 or side != [*slope, (x+dx, y+dy, z)]:
            raise ValueError("传送带每层需要两格直坡，坡顶须直行一格")
    corners = [b for a, b, c in zip(deck, deck[1:], deck[2:]) if a[0] != c[0] and a[1] != c[1]]
    pivots = [tiles[0], deck[0], *corners, deck[-1], tiles[-1]]
    columns = {}
    for x, y, z in tiles:
        columns.setdefault((x, y), set()).add(z)
    if len(columns) != len(tiles)-2*height:
        raise ValueError("传送带坡道不能在同一列折返")

    # 原版 OccupiedTiles 中每个坡段的两层都延伸到两端。连续坡的交界格共占三层。
    cells = set(tiles)
    keys = list(columns)
    for index, levels in enumerate(columns.values()):
        if len(levels) > 1:
            for xy in (keys[index-1], keys[index+1]):
                cells.update((*xy, level) for level in levels)
    return pivots, cells, keys


def belt_pillars(columns, radius, blocked, *, deck=False):
    # TilesSupportInfo 中每个 XY 只计一次，坡底在地面，柱脚不得占用其他线路或外接点。
    result = []
    first = 0 if deck else 1
    end = len(columns) if deck else len(columns)-1
    while first < end:
        for i in range(min(first+radius, end-1), max(-1 if deck else 0, first-radius-1), -1):
            if columns[i] not in blocked:
                result.append(columns[i])
                first = i+radius+1
                break
        else:
            raise ValueError("传送带支撑范围内没有可用柱脚")
    return result


def supports(blueprint, connection, rule, *, buildings=None):
    if any(z > max_level(rule) for _, _, z in connection.path):
        raise ValueError("超过原版支柱高度上限")
    if "trunk_trees" in blueprint.metadata:
        # 同柱可承托不同层的水平运输。跨过建筑时，不能在建筑顶上立柱。
        # 每条支线独立覆盖首尾，不假定相邻分合流器能替代运输支承。
        columns = []
        ground = set()
        for x, y, z in connection.path[1:-1]:
            if not columns or (x, y) != columns[-1]:
                columns.append((x, y))
            if not z:
                ground.add((x, y))
        if len(columns) != len(set(columns)):
            raise ValueError("同一段运输不能在同一列折返")
        blocked = buildings
        if blocked is None:
            blocked = {(x, y) for e in blueprint.entities if not e.prototype.startswith("MiniZip_")
                       for x in range(e.x, e.x+e.width) for y in range(e.y, e.y+e.length)}
        posts = belt_pillars(columns, rule["max_pillar_support_radius"], blocked, deck=True)
        return [c for c in columns if c in posts or c in ground]
    blocked = {_front(e, i) for e in blueprint.entities for i in range(len(e.ports))}
    # 升降机前方属于高架段本身，可以在这里立柱。其他线路仍要避让。
    deck = (rule["z_step_length"] and connection.path[0][2]
            and all(p[2] == connection.path[0][2] for p in connection.path))
    if deck:
        blocked.difference_update((connection.path[1][:2], connection.path[-2][:2]))
    blocked.update((x, y) for other in blueprint.connections if other is not connection
                   for x, y, _ in other.path[1:-1])
    tiles = connection.path[1:-1]
    radius = rule["max_pillar_support_radius"]
    if deck:
        return belt_pillars([p[:2] for p in tiles], radius, blocked, deck=True)
    if rule["z_step_length"]:
        _, _, columns = belt_profile(tiles)
        for a, b, c in (connection.path[:3], connection.path[-3:]):
            if (b[0]-a[0], b[1]-a[1]) != (c[0]-b[0], c[1]-b[1]):
                raise ValueError("传送带坡底必须与端口同向")
        return belt_pillars(columns, radius, blocked)
    return pillars(tiles, radius, blocked)


def escape(cell, obstacles, bounds, span):
    """从端口正前方立管，能否在支承跨度内沿空廊直达厂外的下一根立柱。"""
    if cell in obstacles:
        return False
    for dx, dy in DIRECTIONS:
        x, y = cell
        for _ in range(span):
            x, y = x+dx, y+dy
            if not _inside((x, y), bounds):
                return True
            if (x, y) in obstacles:
                break
    return False
