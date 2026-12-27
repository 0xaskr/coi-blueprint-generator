"""COI 游戏蓝图码编码。

COI 的蓝图文本不是项目内部 JSON，而是 ``B<base64 长度>:<base64>``。
本模块只实现已有库 7 样本中确认过的字段顺序和 varint 编码，保持编码器
与 ``bpforge`` 的 Writer 一致。端口偏移和碰撞规则不在公开规则包中，因此
线路使用布局器生成的格点路径，并把这项限制作为诊断返回。
"""

from __future__ import annotations

import base64
import zlib
from dataclasses import dataclass
from typing import Any, Mapping

from .blueprint import Blueprint, Connection, Entity, Point
from .geometry import GeometryValidator, ValidationReport
from .layout import native_layout_matches
from .production import PlanningRequest
from .transport import choose_transport


class BlueprintCodeError(ValueError):
    """蓝图码无法从当前内部蓝图生成。"""


class BlobWriter:
    """与 bpforge ``Writer`` 相同的无符号/有符号 varint 写入器。"""

    def __init__(self) -> None:
        self.data_bytes = bytearray()
        self._strings: dict[str, int] = {}

    @property
    def a(self) -> bytearray:
        """兼容 bpforge Writer 的公开字节数组名称。"""

        return self.data_bytes

    def u(self, value: int) -> None:
        value = int(value) & 0xFFFFFFFF
        while True:
            byte = value & 0x7F
            value >>= 7
            self.data_bytes.append(byte | (0x80 if value else 0))
            if not value:
                return

    def i(self, value: int) -> None:
        value = int(value)
        # JavaScript's ((n << 1) ^ (n >> 31)) >>> 0 for a signed int32.
        self.u(((value << 1) ^ (value >> 31)) & 0xFFFFFFFF)

    def raw(self, value: bytes | bytearray) -> None:
        self.u(len(value))
        self.data_bytes.extend(value)

    data = raw

    def string(self, value: str) -> None:
        value = str(value)
        index = self._strings.get(value)
        if index is not None:
            self.u(index)
            return
        index = len(self._strings) + 1
        self._strings[value] = index
        self.u(index)
        self.raw(value.encode("utf-8"))

    str = string

    def map(self, values: Mapping[str, Any], write_value) -> None:
        self.u(len(values))
        for key, value in values.items():
            self.string(key)
            write_value(value)


def _transform_blob(entity: Entity) -> bytes:
    writer = BlobWriter()
    bounds = entity.metadata.get("native_bounds") if isinstance(entity.metadata, Mapping) else None
    if isinstance(bounds, (list, tuple)) and len(bounds) == 4:
        left, _right, _bottom, top = (int(value) for value in bounds)
        writer.i(entity.x - left)
        writer.i(-(entity.y + top))
    else:
        writer.i(entity.x)
        writer.i(-entity.y)
    writer.i(entity.z)
    writer.i(entity.rotation)
    if entity.mirror:
        raise BlueprintCodeError(f"设备 {entity.id} 使用了未经验证的 mirror")
    writer.u(0)
    return bytes(writer.data_bytes)


def _add(point: Point, direction: Point, amount: int = 1) -> Point:
    return tuple(point[index] + direction[index] * amount for index in range(3))  # type: ignore[return-value]


def _unit_step(first: Point, second: Point) -> Point:
    delta = tuple(int(b) - int(a) for a, b in zip(first, second))
    if sum(value != 0 for value in delta) != 1:
        raise BlueprintCodeError(f"运输路径不是轴向折线: {first} -> {second}")
    return tuple((value > 0) - (value < 0) for value in delta)  # type: ignore[return-value]


def _shrink_path(path: list[Point]) -> tuple[list[Point], Point, Point]:
    """从端口各缩进一格，保留原折线主点而不逐格展开长线。"""
    if len(path) < 2:
        raise BlueprintCodeError("运输路径至少需要两个端点")
    for first, second in zip(path, path[1:]):
        _unit_step(first, second)
    points = list(path)
    first_step = _unit_step(points[0], points[1])
    last_step = _unit_step(points[-2], points[-1])
    first_distance = max(abs(points[1][index] - points[0][index]) for index in range(3))
    if first_distance == 1:
        points.pop(0)
    else:
        points[0] = _add(points[0], first_step)
    last_distance = max(abs(points[-1][index] - points[-2][index]) for index in range(3))
    if last_distance == 1:
        points.pop()
    else:
        points[-1] = _add(points[-1], tuple(-value for value in last_step))
    if len(points) < 2 or any(left == right for left, right in zip(points, points[1:])):
        raise BlueprintCodeError("运输路径缩进后少于两个输送格")
    return points, tuple(-value for value in first_step), last_step


def _transport_path(blueprint: Blueprint, connection: Connection) -> tuple[list[Point], Point, Point]:
    source = blueprint.entity(connection.source_entity)
    target = blueprint.entity(connection.target_entity)
    if source is None or target is None:
        raise BlueprintCodeError(f"线路 {connection.id} 引用了不存在的设备")
    source_port = source.port(connection.source_port)
    target_port = target.port(connection.target_port)
    if source_port is None or target_port is None:
        raise BlueprintCodeError(f"线路 {connection.id} 引用了不存在的端口")

    points, start_direction, end_direction = _shrink_path(connection.path)
    if points[0] == points[-1]:
        raise BlueprintCodeError(f"线路 {connection.id} 没有可编码路径")
    route = [(int(point[0]), -int(point[1]), int(point[2])) for point in points]
    if len(route) < 2 or any(left == right for left, right in zip(route, route[1:])):
        raise BlueprintCodeError(f"线路 {connection.id} 没有可编码路径")
    return route, (int(start_direction[0]), -int(start_direction[1]), int(start_direction[2])), \
        (int(end_direction[0]), -int(end_direction[1]), int(end_direction[2]))


def _transport_prototype(shape: str, tier: int) -> str | None:
    if shape == "FlatConveyor":
        return f"FlatConveyorT{max(1, min(3, tier))}"
    if shape == "LooseMaterialConveyor":
        return "LooseMaterialConveyor" if tier <= 1 else f"LooseMaterialConveyorT{max(2, min(4, tier))}"
    if shape == "Pipe":
        return f"PipeT{max(1, min(4, tier))}"
    if shape == "MoltenMetalChannel":
        return shape
    return None


def _recipe_id(entity: Entity, request: PlanningRequest) -> str | None:
    if not entity.recipe:
        return None
    for recipe in request.recipes:
        if recipe.id == entity.recipe:
            return recipe.source_recipe_id or recipe.id
    # 供外部手工构造 Blueprint 使用。真实规则包中的配方会在上面命中。
    return entity.recipe.split("@", 1)[0]


@dataclass(frozen=True)
class BlueprintCodeResult:
    code: str
    diagnostics: tuple[str, ...]
    entity_count: int
    transport_count: int


def encode_blueprint(
    blueprint: Blueprint,
    request: PlanningRequest,
    *,
    label: str = "COI 规划蓝图",
    description: str | None = None,
    validation_report: ValidationReport | None = None,
) -> BlueprintCodeResult:
    """把内部蓝图编码成可粘贴到 COI 的蓝图字符串。"""

    if not request.game_version or not request.product_shapes:
        raise BlueprintCodeError("当前规则不是 COI 规则包，无法生成游戏蓝图码")
    if not blueprint.entities:
        raise BlueprintCodeError("蓝图没有设备，无法生成游戏蓝图码")
    if blueprint.height != 1:
        raise BlueprintCodeError("当前编码器只支持单层 z=0 布局，保留预览但拒绝生成蓝图码")
    if request.prototype_snapshot is not None:
        if request.prototype_snapshot.get("library_version") != 7:
            raise BlueprintCodeError("原型快照 library_version 不是已支持的 7，无法生成游戏蓝图码")
        if request.prototype_snapshot.get("save_version") is None:
            raise BlueprintCodeError("原型快照没有已核验的 save_version，无法生成游戏蓝图码")
        if blueprint.metadata.get("layout_mode") != "native_snapshot":
            raise BlueprintCodeError("当前快照布局超出已支持的真实端口切片，保留预览但拒绝生成蓝图码")
        if not native_layout_matches(request, blueprint):
            raise BlueprintCodeError("蓝图几何或端口绑定与当前原型快照不一致，无法生成蓝图码")
    if request.blueprint_save is None:
        raise BlueprintCodeError("缺少已核验的 blueprint_save，无法生成游戏蓝图码")
    # 外部传入的报告不参与安全判定，始终校验当前蓝图对象。
    report = GeometryValidator().validate(blueprint)
    if not report.valid:
        details = "; ".join(issue.message for issue in report.issues[:3])
        raise BlueprintCodeError(f"几何校验未通过，无法生成游戏蓝图码: {details}")
    tier_raw = request.preferences.get("transport_tier", request.preferences.get("belt_tier", 3))
    try:
        tier = int(tier_raw)
    except (TypeError, ValueError):
        tier = 3
    header_version = request.prototype_snapshot.get("game_version", request.game_version) if request.prototype_snapshot else request.game_version
    header_save = request.prototype_snapshot.get("save_version", request.blueprint_save) if request.prototype_snapshot else request.blueprint_save
    if header_save is None:
        raise BlueprintCodeError("缺少蓝图存档版本，无法生成游戏蓝图码")
    diagnostics = [
        f"蓝图码使用库 7 编码，game_version={header_version}，save={header_save}，当前未经本机游戏导入验证",
        "规则包没有当前版本的端口偏移和碰撞数据，设备位置与运输连接需要在游戏中复核",
    ]

    writer = BlobWriter()
    writer.u(7)
    writer.u(header_save)
    writer.string(header_version)
    writer.u(header_save)
    writer.string(label[:92])
    writer.string(description or "COI 规划器生成。外部物料边界需要在游戏内连接到进料或出料设施。")
    writer.u(len(blueprint.entities) + len(blueprint.connections))

    transport_count = 0
    for entity in blueprint.entities:
        ints: dict[str, int] = {}
        bools: dict[str, bool] = {}
        strings: dict[str, str] = {"Prototype": entity.prototype}
        lists: dict[str, list[str]] = {}
        blobs: dict[str, bytes] = {"Transform": _transform_blob(entity)}
        # JS's chained assignment `Input = Output = 2` inserts Output first.
        # Keep that order so payloads match bpforge samples byte-for-byte.
        ints["LogisticsOutputMode"] = 2
        ints["LogisticsInputMode"] = 2
        ints["GeneralPriority"] = 9
        recipe = _recipe_id(entity, request)
        if recipe:
            lists["Recipes"] = [recipe]
        writer.map(ints, writer.i)
        writer.map(bools, lambda value: writer.u(1 if value else 0))
        writer.map(strings, writer.string)
        writer.map(lists, lambda values: (writer.u(len(values)), [writer.string(value) for value in values]))
        writer.map(blobs, writer.raw)

    for connection in blueprint.connections:
        material = connection.material or ""
        shape = request.product_shapes.get(material)
        snapshot = request.prototype_snapshot or {"transports": {
            "FlatConveyorT1": 1, "FlatConveyorT2": 1, "FlatConveyorT3": 1,
            "LooseMaterialConveyor": 1, "LooseMaterialConveyorT2": 1,
            "LooseMaterialConveyorT3": 1, "LooseMaterialConveyorT4": 1,
            "PipeT1": 1, "PipeT2": 1, "PipeT3": 1, "PipeT4": 1,
            "MoltenMetalChannel": 1,
        }}
        selected = choose_transport(snapshot, shape or "", tier)
        prototype = selected[0] if selected else None
        if prototype is None:
            diagnostics.append(f"线路 {connection.id} 的物料 {material} 没有可用的 COI 运输原型，已跳过")
            continue
        try:
            path, start_direction, target_direction = _transport_path(blueprint, connection)
        except BlueprintCodeError as exc:
            diagnostics.append(str(exc))
            continue
        trajectory = BlobWriter()
        for value in start_direction + target_direction:
            trajectory.i(value)
        trajectory.u(len(path))
        for point in path:
            for value in point:
                trajectory.i(value)
        ints = {"TransportColor": -2139062017, "TransportAccentColor": 858993663}
        writer.map(ints, writer.i)
        writer.map({}, lambda value: None)
        writer.map({"Prototype": prototype}, writer.string)
        writer.map({}, lambda value: None)
        writer.map({"Trajectory": bytes(trajectory.data_bytes)}, writer.raw)
        transport_count += 1

    # The entity count is part of the payload and must include only encoded
    # entities. We write the count before knowing which unsupported routes are
    # skipped, so only unsupported route omissions are allowed after the count.
    # COI tolerates an empty route list only if the count is exact, therefore
    # reject that case instead of emitting a malformed payload.
    if transport_count != len(blueprint.connections):
        raise BlueprintCodeError("有线路无法编码为 COI 运输实体")

    for _ in range(8):
        writer.u(0)
    payload = bytes(writer.data_bytes)
    # .NET GZipStream/浏览器 CompressionStream 使用的 gzip 头与 zlib
    # level 6 一致，mtime 保持为零，避免同一蓝图每次生成不同文本。
    compressor = zlib.compressobj(level=6, method=zlib.DEFLATED, wbits=31)
    compressed = compressor.compress(payload) + compressor.flush()
    encoded = base64.b64encode(compressed).decode("ascii")
    return BlueprintCodeResult(
        code=f"B{len(encoded)}:{encoded}",
        diagnostics=tuple(diagnostics),
        entity_count=len(blueprint.entities) + len(blueprint.connections),
        transport_count=transport_count,
    )
