"""内部蓝图的确定性空间与线路校验。

这里使用项目内部的整数格坐标，不尝试猜测游戏二进制格式。校验结果
包含稳定的错误码和实体定位，方便 CLI、网页和后续独立校验器复用。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .blueprint import Blueprint, Connection, Entity, Point, Port


@dataclass
class GeometryIssue:
    code: str
    message: str
    entity_id: str | None = None
    connection_id: str | None = None
    location: Point | None = None

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        if self.location is not None:
            value["location"] = list(self.location)
        return value


@dataclass
class ValidationReport:
    valid: bool
    issues: list[GeometryIssue] = field(default_factory=list)
    checked_entities: int = 0
    checked_connections: int = 0

    @property
    def errors(self) -> list[GeometryIssue]:
        return self.issues

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "issues": [issue.to_dict() for issue in self.issues],
            "checked_entities": self.checked_entities,
            "checked_connections": self.checked_connections,
        }


def _direction_vector(direction: int) -> tuple[int, int, int]:
    return ((0, -1, 0), (1, 0, 0), (0, 1, 0), (-1, 0, 0))[direction % 4]


def _horizontal_direction(dx: int, dy: int) -> int | None:
    if dx > 0 and dy == 0:
        return 1
    if dx < 0 and dy == 0:
        return 3
    if dy > 0 and dx == 0:
        return 2
    if dy < 0 and dx == 0:
        return 0
    return None


def _port_world(entity: Entity, port: Port) -> tuple[Point, int]:
    """把局部端口换算成蓝图坐标。

    偏移允许落在占格边界上，因此使用连续格点变换而不是仅变换格心。
    """
    x, y, z = port.offset
    width, length = entity.width, entity.length
    direction = port.direction
    if entity.mirror:
        x = width - x
        direction = (-direction) % 4
    for _ in range(entity.rotation % 4):
        x, y = length - y, x
        width, length = length, width
        direction = (direction + 1) % 4
    return (entity.x + x, entity.y + y, entity.z + z), direction


def _rect(entity: Entity) -> tuple[int, int, int, int, int, int]:
    width, length = entity.rotated_size
    return entity.x, entity.y, entity.z, entity.x + width, entity.y + length, entity.z + max(1, entity.levels)


def _point_in_rect(point: Point, rect: tuple[int, int, int, int, int, int]) -> bool:
    x, y, z = point
    x0, y0, z0, x1, y1, z1 = rect
    return x0 <= x < x1 and y0 <= y < y1 and z0 <= z < z1


def _path_point_in_bounds(point: Point, blueprint: Blueprint, *, endpoint: bool = False) -> bool:
    """判断路径格点是否在可走空间内。

    x、y 使用格点边界，因此端口可以落在矩形的右边界和下边界。
    z 的顶边界只对端口端点开放，路径中间点必须落在已有层内。
    """
    x, y, z = point
    if x < 0 or x > blueprint.width or y < 0 or y > blueprint.length or z < 0:
        return False
    return blueprint.height is None or z < blueprint.height or (endpoint and z == blueprint.height)


def _segment_collision_location(first: Point, second: Point, rect: tuple[int, int, int, int, int, int]) -> Point | None:
    """返回轴向路径段在实体占格中的首个格点，避免按距离展开路径。"""
    if first[0] != second[0] and first[1] == second[1] and first[2] == second[2]:
        low, high = sorted((first[0], second[0]))
        x0, y0, z0, x1, y1, z1 = rect
        start = max(low, x0)
        end = min(high, x1 - 1)
        if start <= end and y0 <= first[1] < y1 and z0 <= first[2] < z1:
            x = start if second[0] > first[0] else end
            return (x, first[1], first[2])
    elif first[1] != second[1] and first[0] == second[0] and first[2] == second[2]:
        low, high = sorted((first[1], second[1]))
        x0, y0, z0, x1, y1, z1 = rect
        start = max(low, y0)
        end = min(high, y1 - 1)
        if start <= end and x0 <= first[0] < x1 and z0 <= first[2] < z1:
            y = start if second[1] > first[1] else end
            return (first[0], y, first[2])
    elif first[2] != second[2] and first[0] == second[0] and first[1] == second[1]:
        low, high = sorted((first[2], second[2]))
        x0, y0, z0, x1, y1, z1 = rect
        start = max(low, z0)
        end = min(high, z1 - 1)
        if start <= end and x0 <= first[0] < x1 and y0 <= first[1] < y1:
            z = start if second[2] > first[2] else end
            return (first[0], first[1], z)
    return None


def _material_id(value: object) -> str:
    return "" if value is None else str(value).strip()


class GeometryValidator:
    def validate(self, blueprint: Blueprint) -> ValidationReport:
        if not isinstance(blueprint, Blueprint):
            blueprint = Blueprint.from_dict(blueprint)
        issues: list[GeometryIssue] = []
        add = issues.append
        if blueprint.width <= 0 or blueprint.length <= 0:
            add(GeometryIssue("invalid_bounds", "蓝图宽度和长度必须为正数"))
        if blueprint.height is not None and blueprint.height <= 0:
            add(GeometryIssue("invalid_bounds", "蓝图高度必须为正数"))

        entities_by_id: dict[str, Entity] = {}
        rects: dict[str, tuple[int, int, int, int, int, int]] = {}
        valid_entities: set[str] = set()
        for entity in blueprint.entities:
            if entity.id in entities_by_id:
                add(GeometryIssue("duplicate_entity", f"实体 ID 重复: {entity.id}", entity_id=entity.id))
                continue
            entities_by_id[entity.id] = entity
            if entity.width <= 0 or entity.length <= 0 or entity.levels <= 0:
                add(GeometryIssue("invalid_footprint", "实体占格和层数必须为正数", entity_id=entity.id))
                continue
            rect = _rect(entity)
            rects[entity.id] = rect
            x0, y0, z0, x1, y1, z1 = rect
            if x0 < 0 or y0 < 0 or x1 > blueprint.width or y1 > blueprint.length or z0 < 0 or (blueprint.height is not None and z1 > blueprint.height):
                add(GeometryIssue("out_of_bounds", "实体超出指定矩形或高度", entity_id=entity.id, location=entity.position))
            else:
                valid_entities.add(entity.id)
            port_ids: set[str] = set()
            for port in entity.ports:
                if port.id in port_ids:
                    add(GeometryIssue("duplicate_port", f"端口 ID 重复: {port.id}", entity_id=entity.id))
                port_ids.add(port.id)
                if port.capacity is not None and port.capacity <= 0:
                    add(GeometryIssue("invalid_port_capacity", "端口容量必须为正数", entity_id=entity.id, location=entity.position))
                location, _ = _port_world(entity, port)
                if not _path_point_in_bounds(location, blueprint, endpoint=True):
                    add(GeometryIssue("port_out_of_bounds", "端口超出蓝图边界", entity_id=entity.id, location=location))

        active: list[tuple[str, tuple[int, int, int, int, int, int]]] = []
        for entity_id, rect in sorted(rects.items(), key=lambda item: (item[1][0], item[0])):
            active = [item for item in active if item[1][3] > rect[0]]
            for other_id, other in active:
                if (rect[2] < other[5] and other[2] < rect[5]
                        and rect[1] < other[4] and other[1] < rect[4]):
                    add(GeometryIssue(
                        "overlap", f"实体与 {other_id} 占格重叠", entity_id=entity_id,
                        location=entities_by_id[entity_id].position,
                    ))
                    break
            active.append((entity_id, rect))

        segment_intervals: dict[tuple[int, Point], list[tuple[int, int, float, float | None]]] = {}
        port_flows: dict[tuple[str, str], float] = {}
        connection_ids: set[str] = set()
        for connection in blueprint.connections:
            if connection.id in connection_ids:
                add(GeometryIssue("duplicate_connection", f"线路 ID 重复: {connection.id}", connection_id=connection.id))
            connection_ids.add(connection.id)
            source = entities_by_id.get(connection.source_entity)
            target = entities_by_id.get(connection.target_entity)
            if source is None or target is None:
                add(GeometryIssue("unknown_entity", "线路引用了不存在的实体", connection_id=connection.id))
                continue
            source_port = source.port(connection.source_port)
            target_port = target.port(connection.target_port)
            if source_port is None or target_port is None:
                add(GeometryIssue("unknown_port", "线路引用了不存在的端口", connection_id=connection.id))
                continue
            source_location, source_direction = _port_world(source, source_port)
            target_location, target_direction = _port_world(target, target_port)
            if connection.capacity is not None and connection.capacity <= 0:
                add(GeometryIssue("invalid_capacity", "线路容量必须为正数", connection_id=connection.id))
            if connection.flow < 0:
                add(GeometryIssue("invalid_flow", "线路流量不能为负数", connection_id=connection.id))
            if connection.capacity is not None and connection.flow > connection.capacity + 1e-9:
                add(GeometryIssue("capacity_exceeded", "线路流量超过容量", connection_id=connection.id))
            port_flows[(source.id, source_port.id)] = port_flows.get((source.id, source_port.id), 0.0) + connection.flow
            port_flows[(target.id, target_port.id)] = port_flows.get((target.id, target_port.id), 0.0) + connection.flow
            connection_material = _material_id(connection.material)
            source_material = _material_id(source_port.material)
            target_material = _material_id(target_port.material)
            material_values = {value for value in (connection_material, source_material, target_material) if value}
            if connection.material is not None and not connection_material:
                add(GeometryIssue("invalid_material", "线路物料 ID 不能只有空白", connection_id=connection.id))
            if material_values and (not connection_material or any(
                value and value != connection_material
                for value in (source_material, target_material)
            )):
                add(GeometryIssue("material_mismatch", "线路物料与两端端口物料不一致", connection_id=connection.id))
            path = connection.path or [source_location, target_location]
            path_bounds_reported = False
            if path[0] != source_location:
                add(GeometryIssue("path_start_mismatch", "线路起点与源端口不一致", connection_id=connection.id, location=path[0]))
            if path[-1] != target_location:
                add(GeometryIssue("path_end_mismatch", "线路终点与目标端口不一致", connection_id=connection.id, location=path[-1]))
            for first, second in zip(path, path[1:]):
                endpoint_flags = {first, second} & {source_location, target_location}
                if not _path_point_in_bounds(first, blueprint, endpoint=first in endpoint_flags) or not _path_point_in_bounds(second, blueprint, endpoint=second in endpoint_flags):
                    if not path_bounds_reported:
                        add(GeometryIssue("path_out_of_bounds", "线路路径超出蓝图边界", connection_id=connection.id, location=first if not _path_point_in_bounds(first, blueprint, endpoint=first in endpoint_flags) else second))
                        path_bounds_reported = True
                    continue
                delta = tuple(b - a for a, b in zip(first, second))
                non_zero = sum(value != 0 for value in delta)
                if non_zero != 1:
                    add(GeometryIssue("diagonal_path", "线路必须沿单一坐标轴连接相邻路径点", connection_id=connection.id, location=first))
                    continue
                if delta[2] != 0 and abs(delta[2]) != 1:
                    add(GeometryIssue("invalid_ramp", "高度变化必须逐层连接", connection_id=connection.id, location=first))
                axis = next(index for index, value in enumerate(delta) if value)
                low, high = sorted((first[axis], second[axis]))
                fixed = tuple(value for index, value in enumerate(first) if index != axis)
                segment_intervals.setdefault((axis, fixed), []).append(
                    (low, high, connection.flow, connection.capacity)
                )
            if len(path) >= 2:
                first_delta = tuple(path[1][index] - path[0][index] for index in range(3))
                last_delta = tuple(path[-1][index] - path[-2][index] for index in range(3))
                first_direction = _horizontal_direction(first_delta[0], first_delta[1])
                last_direction = _horizontal_direction(last_delta[0], last_delta[1])
                # 端口方向是必要条件。垂直段暂不强制方向，待游戏样本校准。
                if first_direction is not None and source_direction != first_direction:
                    add(GeometryIssue("source_direction", "线路没有沿源端口方向离开", connection_id=connection.id, location=source_location))
                if last_direction is not None and target_direction != (last_direction + 2) % 4:
                    add(GeometryIssue("target_direction", "线路没有沿目标端口方向进入", connection_id=connection.id, location=target_location))
            if connection.source_entity not in valid_entities or connection.target_entity not in valid_entities:
                continue
            for first, second in zip(path, path[1:]):
                if any(not _path_point_in_bounds(point, blueprint, endpoint=point in {source_location, target_location}) for point in (first, second)):
                    continue
                delta = tuple(b - a for a, b in zip(first, second))
                if sum(value != 0 for value in delta) != 1:
                    continue
                for entity_id, rect in rects.items():
                    if entity_id in {connection.source_entity, connection.target_entity} or entity_id not in valid_entities:
                        continue
                    location = _segment_collision_location(first, second, rect)
                    if location is not None:
                        add(GeometryIssue("path_collision", "线路路径穿过其他实体占格", connection_id=connection.id, entity_id=entity_id, location=location))

        for (entity_id, port_id), flow in port_flows.items():
            port = entities_by_id[entity_id].port(port_id)
            if port is not None and port.capacity is not None and flow > port.capacity + 1e-9:
                add(GeometryIssue("port_capacity_exceeded", "端口多线路总流量超过容量", entity_id=entity_id, location=_port_world(entities_by_id[entity_id], port)[0]))

        for (axis, fixed), intervals in sorted(segment_intervals.items(), key=lambda item: item[0]):
            events: dict[int, list[tuple[int, int]]] = {}
            for interval_id, (start, end, _flow, _capacity) in enumerate(intervals):
                events.setdefault(start, []).append((1, interval_id))
                events.setdefault(end, []).append((-1, interval_id))
            active_intervals: set[int] = set()
            points = sorted(events)
            for position, next_position in zip(points, points[1:]):
                for kind, interval_id in sorted(events[position], key=lambda item: item[0]):
                    if kind < 0:
                        active_intervals.discard(interval_id)
                for kind, interval_id in sorted(events[position], key=lambda item: item[0]):
                    if kind > 0:
                        active_intervals.add(interval_id)
                if next_position <= position or not active_intervals:
                    continue
                flow = sum(intervals[index][2] for index in active_intervals)
                capacities = [intervals[index][3] for index in active_intervals if intervals[index][3] is not None]
                capacity = min(capacities) if capacities else None
                if capacity is not None and flow > capacity + 1e-9:
                    location_values = list(fixed)
                    location_values.insert(axis, position)
                    add(GeometryIssue(
                        "shared_capacity_exceeded", "共享线路段总流量超过容量",
                        location=tuple(location_values),
                    ))
                    break
        return ValidationReport(not issues, issues, len(blueprint.entities), len(blueprint.connections))


def validate_from_dict(value: dict[str, Any]) -> dict[str, Any]:
    return GeometryValidator().validate(Blueprint.from_dict(value)).to_dict()


def validate_blueprint(value: dict[str, Any]) -> dict[str, Any]:
    return validate_from_dict(value)


def validate(value: dict[str, Any]) -> dict[str, Any]:
    return validate_from_dict(value)
