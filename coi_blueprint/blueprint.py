"""可序列化的内部蓝图模型。

模型刻意保持和游戏编码解耦。坐标使用整数格点，实体的 ``(x, y)`` 是
左上锚点，方向为四分之一圈顺时针，0 表示北、1 东、2 南、3 西。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

Point = tuple[int, int, int]


def _point(value: Any, *, default: Point = (0, 0, 0)) -> Point:
    if value is None:
        return default
    if isinstance(value, Mapping):
        return (int(value.get("x", 0)), int(value.get("y", 0)), int(value.get("z", 0)))
    values = tuple(value)
    if len(values) == 2:
        return (int(values[0]), int(values[1]), 0)
    if len(values) != 3:
        raise ValueError("坐标必须有 2 或 3 个分量")
    return (int(values[0]), int(values[1]), int(values[2]))


@dataclass
class Port:
    id: str
    offset: Point = (0, 0, 0)
    direction: int = 0
    capacity: float | None = None
    material: str | None = None
    entity_id: str | None = None

    def __post_init__(self) -> None:
        self.id = str(self.id)
        self.offset = _point(self.offset)
        self.direction = int(self.direction) % 4
        if self.capacity is not None:
            self.capacity = float(self.capacity)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "Port":
        offset = value.get("offset", value.get("position", (0, 0, 0)))
        return cls(
            id=str(value.get("id", value.get("name", "port"))),
            offset=_point(offset),
            direction=int(value.get("direction", value.get("rotation", 0))),
            capacity=value.get("capacity"),
            material=value.get("material"),
            entity_id=value.get("entity_id", value.get("entity")),
        )


@dataclass
class Entity:
    id: str
    prototype: str
    x: int = 0
    y: int = 0
    z: int = 0
    width: int = 1
    length: int = 1
    rotation: int = 0
    mirror: bool = False
    ports: list[Port] = field(default_factory=list)
    recipe: str | None = None
    levels: int = 1
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.id = str(self.id)
        self.prototype = str(self.prototype)
        self.x, self.y, self.z = int(self.x), int(self.y), int(self.z)
        self.width, self.length, self.levels = int(self.width), int(self.length), int(self.levels)
        self.rotation = int(self.rotation) % 4
        self.mirror = bool(self.mirror)
        self.ports = [p if isinstance(p, Port) else Port.from_dict(p) for p in self.ports]
        for port in self.ports:
            if port.entity_id is None:
                port.entity_id = self.id

    @property
    def position(self) -> Point:
        return (self.x, self.y, self.z)

    @property
    def rotated_size(self) -> tuple[int, int]:
        # 原版快照直接给出每个朝向的边界和端口，不能重复应用旋转。
        if "native_bounds" in self.metadata:
            return self.width, self.length
        return (self.length, self.width) if self.rotation % 2 else (self.width, self.length)

    def port(self, port_id: str) -> Port | None:
        return next((port for port in self.ports if port.id == port_id), None)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "Entity":
        position = _point(value.get("position"), default=(
            int(value.get("x", 0)), int(value.get("y", 0)), int(value.get("z", 0))
        ))
        return cls(
            id=str(value.get("id", value.get("entity_id", "entity"))),
            prototype=str(value.get("prototype", value.get("type", "unknown"))),
            x=position[0], y=position[1], z=position[2],
            width=int(value.get("width", value.get("footprint", [1, 1])[0] if isinstance(value.get("footprint"), list) else 1)),
            length=int(value.get("length", value.get("footprint", [1, 1])[1] if isinstance(value.get("footprint"), list) and len(value.get("footprint")) > 1 else 1)),
            rotation=int(value.get("rotation", value.get("direction", 0))),
            mirror=bool(value.get("mirror", False)),
            ports=list(value.get("ports", [])),
            recipe=value.get("recipe"),
            levels=int(value.get("levels", value.get("height", 1))),
            metadata=dict(value.get("metadata", {})),
        )


@dataclass
class Connection:
    id: str
    source_entity: str
    source_port: str
    target_entity: str
    target_port: str
    path: list[Point] = field(default_factory=list)
    capacity: float | None = None
    flow: float = 0.0
    transport: str = "belt"
    material: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.id = str(self.id)
        self.source_entity, self.source_port = str(self.source_entity), str(self.source_port)
        self.target_entity, self.target_port = str(self.target_entity), str(self.target_port)
        self.path = [_point(point) for point in self.path]
        if self.capacity is not None:
            self.capacity = float(self.capacity)
        self.flow = float(self.flow)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "Connection":
        source = value.get("source", {})
        target = value.get("target", {})
        if isinstance(source, Mapping):
            source_entity = source.get("entity", source.get("entity_id", ""))
            source_port = source.get("port", source.get("port_id", ""))
        else:
            source_entity, source_port = value.get("source_entity", ""), value.get("source_port", "")
        if isinstance(target, Mapping):
            target_entity = target.get("entity", target.get("entity_id", ""))
            target_port = target.get("port", target.get("port_id", ""))
        else:
            target_entity, target_port = value.get("target_entity", ""), value.get("target_port", "")
        return cls(
            id=str(value.get("id", value.get("connection_id", "connection"))),
            source_entity=str(value.get("source_entity", source_entity)),
            source_port=str(value.get("source_port", source_port)),
            target_entity=str(value.get("target_entity", target_entity)),
            target_port=str(value.get("target_port", target_port)),
            path=list(value.get("path", [])), capacity=value.get("capacity"),
            flow=float(value.get("flow", value.get("rate", 0.0))),
            transport=str(value.get("transport", value.get("type", "belt"))),
            material=value.get("material"), metadata=dict(value.get("metadata", {})),
        )


@dataclass
class Blueprint:
    width: int
    length: int
    height: int | None = None
    entities: list[Entity] = field(default_factory=list)
    connections: list[Connection] = field(default_factory=list)
    revision: str | int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.width, self.length = int(self.width), int(self.length)
        self.height = None if self.height is None else int(self.height)
        self.entities = [entity if isinstance(entity, Entity) else Entity.from_dict(entity) for entity in self.entities]
        self.connections = [connection if isinstance(connection, Connection) else Connection.from_dict(connection) for connection in self.connections]

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "Blueprint":
        size = value.get("size", {})
        if isinstance(size, Mapping):
            width = value.get("width", size.get("width", 0))
            length = value.get("length", size.get("length", size.get("height", 0)))
            height = value.get("height", size.get("levels"))
        else:
            width = value.get("width", size[0] if size else 0)
            length = value.get("length", size[1] if len(size) > 1 else 0)
            height = value.get("height", size[2] if len(size) > 2 else None)
        return cls(
            width=int(width), length=int(length), height=None if height is None else int(height),
            entities=list(value.get("entities", value.get("buildings", []))),
            connections=list(value.get("connections", value.get("links", []))),
            revision=value.get("revision", value.get("request_revision")),
            metadata=dict(value.get("metadata", {})),
        )

    def entity(self, entity_id: str) -> Entity | None:
        return next((entity for entity in self.entities if entity.id == entity_id), None)

    def to_dict(self) -> dict[str, Any]:
        def port_dict(port: Port) -> dict[str, Any]:
            return {"id": port.id, "offset": list(port.offset), "direction": port.direction,
                    "capacity": port.capacity, "material": port.material, "entity_id": port.entity_id}
        return {
            "width": self.width, "length": self.length, "height": self.height,
            "revision": self.revision, "metadata": self.metadata,
            "entities": [{"id": e.id, "prototype": e.prototype, "position": [e.x, e.y, e.z],
                          "width": e.width, "length": e.length, "levels": e.levels,
                          "rotation": e.rotation, "mirror": e.mirror, "recipe": e.recipe,
                          "ports": [port_dict(p) for p in e.ports], "metadata": e.metadata} for e in self.entities],
            "connections": [{"id": c.id, "source_entity": c.source_entity, "source_port": c.source_port,
                             "target_entity": c.target_entity, "target_port": c.target_port,
                             "path": [list(point) for point in c.path], "capacity": c.capacity,
                             "flow": c.flow, "transport": c.transport, "material": c.material,
                             "metadata": c.metadata} for c in self.connections],
        }
