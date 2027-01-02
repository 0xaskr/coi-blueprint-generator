"""COI 游戏蓝图码编码。

COI 的蓝图文本不是项目内部 JSON，而是 ``B<base64 长度>:<base64>``。
本模块只实现已有库 7 样本中确认过的字段顺序和 varint 编码，保持编码器
与 ``bpforge`` 的 Writer 一致。真实规则的设备与运输由原型快照布局限定。
"""

from __future__ import annotations

import base64
import zlib
from dataclasses import dataclass
from typing import Any, Mapping

from .blueprint import Blueprint, Connection, Entity, Point
from .compact import footprint
from .geometry import GeometryValidator, ValidationReport
from .layout import is_game_rule_package, native_layout_diagnostic
from .production import PlanningRequest
from .transport import transport_prototype


class BlueprintCodeError(ValueError):
    """蓝图码无法从当前内部蓝图生成。"""


class BlobWriter:
    """与 bpforge ``Writer`` 相同的无符号/有符号 varint 写入器。"""

    def __init__(self, strings: tuple[str, ...] = ()) -> None:
        self.data_bytes = bytearray()
        # 原版可为同名实体保留多个字符串索引，新增条目从原表的实际末尾继续。
        self._strings = {s: i for i, s in enumerate(strings, 1)}
        self._next_string = len(strings) + 1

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
        index = self._next_string
        self._next_string += 1
        self._strings[value] = index
        self.u(index)
        self.raw(value.encode("utf-8"))

    str = string

    def map(self, values: Mapping[str, Any], write_value) -> None:
        self.u(len(values))
        for key, value in values.items():
            self.string(key)
            write_value(value)


@dataclass(frozen=True)
class ConcreteSurface:
    """游戏坐标下的单层平面，原点是左下格。库 7 用一字节记录每块的边长。"""

    x: int
    y: int
    width: int
    length: int

    PROTOTYPE = "DefaultConcrete_TerrainSurface"
    BORDER = 1
    BLOCK = 255
    # 0.8.9 的平面原始值等于地表短 ID，尾部另写短 ID 到原型名的映射。
    SLIM_ID = 4

    def __post_init__(self):
        if not (0 <= self.x <= 65535 and 0 <= self.y <= 65535):
            raise BlueprintCodeError("混凝土表面起点超出库 7 坐标范围")
        if not (0 < self.width <= 65535 and 0 < self.length <= 65535):
            raise BlueprintCodeError("混凝土表面尺寸超出库 7 矩形范围")

    @classmethod
    def cover(cls, x: int, y: int, width: int, length: int) -> ConcreteSurface:
        return cls(x - cls.BORDER, y - cls.BORDER, width + 2 * cls.BORDER, length + 2 * cls.BORDER)

    def matches_box(self, x: int, y: int, width: int, length: int) -> bool:
        # 旧版从生产区左下格起铺，仅在右、上各多一格。只迁移精确匹配的矩形。
        if (self.x, self.y, self.width, self.length) == (x, y, width + 1, length + 1):
            return True
        return x >= self.BORDER and y >= self.BORDER and self == self.cover(x, y, width, length)

    def to_dict(self) -> dict[str, int | str]:
        return dict(prototype=self.PROTOTYPE, x=self.x, y=self.y, width=self.width,
                    length=self.length, area=self.width * self.length)

    def write(self, writer: BlobWriter) -> None:
        columns = range(0, self.width, self.BLOCK)
        rows = range(0, self.length, self.BLOCK)
        writer.u(self.width * self.length)
        writer.u(len(columns) == 1)
        writer.u(len(rows) == 1)
        writer.u(self.x)
        writer.u(self.y)
        writer.u(1)
        writer.u(self.SLIM_ID)
        writer.u(len(rows) * len(columns))
        for dy in rows:
            for dx in columns:
                writer.u(dx)
                writer.u(dy)
                # 宽、长是原始字节。128 至 255 格时不能用 varint。
                writer.a.extend((min(self.BLOCK, self.width - dx), min(self.BLOCK, self.length - dy)))
        writer.u(0)
        writer.u(0)
        writer.u(1)
        writer.u(self.SLIM_ID)
        # 原版地表映射先写空字符串。空说明的样本会复用说明索引。
        writer.string("")
        writer.string(self.PROTOTYPE)
        writer.a.extend(bytes(4))


def _game_xy(x: int, y: int, length: int) -> tuple[int, int]:
    # 地表起点按无符号数读回。为左侧和下侧留一格，所有游戏坐标共用此变换。
    return x + ConcreteSurface.BORDER, length - 1 - y + ConcreteSurface.BORDER


def _transform_blob(entity: Entity, *, length: int, native: bool) -> bytes:
    writer = BlobWriter()
    if native:
        left, _right, _bottom, top = entity.metadata["native_bounds"]
    else:
        left = top = 0
    x, y = _game_xy(entity.x - left, entity.y + top, length)
    writer.i(x)
    writer.i(y)
    writer.i(entity.z)
    writer.i(entity.rotation)
    writer.u(int(entity.mirror))
    return bytes(writer.data_bytes)


def _add(point: Point, direction: Point, amount: int = 1) -> Point:
    return tuple(point[index] + direction[index] * amount for index in range(3))  # type: ignore[return-value]


def _unit_step(first: Point, second: Point) -> Point:
    delta = tuple(int(b) - int(a) for a, b in zip(first, second))
    if sum(value != 0 for value in delta) != 1:
        raise BlueprintCodeError(f"运输路径不是轴向折线: {first} -> {second}")
    return tuple((value > 0) - (value < 0) for value in delta)  # type: ignore[return-value]


def _transport_path(connection: Connection, *, length: int, native: bool) -> tuple[list[Point], Point, Point]:
    """从端口各缩进一格，保留原折线主点而不逐格展开长线。"""
    path = connection.path
    if len(path) < 2:
        raise BlueprintCodeError(f"线路 {connection.id} 至少需要两个端点")
    first_step = _unit_step(path[0], path[1])
    last_step = _unit_step(path[-2], path[-1])
    first = _add(path[0], first_step)
    last = _add(path[-1], last_step, -1)
    if native:
        # 原版布局已按格校验。Trajectory 只写运输格，单格转弯只需一个主点。
        tiles = path[1:-1]
        if not tiles:
            raise BlueprintCodeError(f"线路 {connection.id} 缺少运输格")
        # 竖直段与水平段的衔接也必须保留，否则会把升降管写成斜线。
        if any(z != tiles[0][2] for _, _, z in tiles) and not connection.transport.startswith("Pipe"):
            from .elevation import belt_profile

            points, _, _ = belt_profile(tiles)
        else:
            points = tiles if len(tiles) == 1 else [
                tiles[0], *(b for a, b, c in zip(tiles, tiles[1:], tiles[2:])
                            if _unit_step(a, b) != _unit_step(b, c)), tiles[-1],
            ]
    else:
        if first == last or (len(path) == 2 and (first == path[-1] or last == path[0])):
            raise BlueprintCodeError(f"线路 {connection.id} 缩进后少于两个输送格")
        points = [first, *path[1:-1], last]
        if points[0] == points[1]:
            points.pop(0)
        if points[-1] == points[-2]:
            points.pop()
    route = [(*_game_xy(x, y, length), z) for x, y, z in points]
    return route, (-first_step[0], first_step[1], -first_step[2]), (last_step[0], -last_step[1], last_step[2])


def _pillar_blob(blueprint: Blueprint, connection: Connection, snapshot: Mapping[str, Any]) -> bytes | None:
    from .elevation import supports, transport_rule

    if any(z for _, _, z in connection.path):
        rule = transport_rule(snapshot, connection.transport)
        if not rule:
            raise BlueprintCodeError(f"线路 {connection.id} 缺少已核验的跨层运输规则")
        try:
            columns = supports(blueprint, connection, rule)
        except ValueError as exc:
            raise BlueprintCodeError(f"线路 {connection.id} 支柱校验失败，{exc}") from exc
    else:
        rule = snapshot.get("transport_geometry", {}).get(connection.transport, {})
        if not connection.transport.startswith("Pipe") or not rule.get("needs_pillars_at_ground"):
            return None
        columns = [(x, y) for x, y, _ in connection.path[1:-1]]
    # Pillars 与 Trajectory 使用同一游戏坐标原点。高度由轨迹确定，支柱只存 XY。
    writer = BlobWriter()
    writer.u(len(columns))
    for column in columns:
        x, y = _game_xy(*column, blueprint.length)
        writer.i(x)
        writer.i(y)
    return bytes(writer.data_bytes)


def _recipe_id(entity: Entity, request: PlanningRequest) -> str | None:
    if not entity.recipe:
        return None
    for recipe in request.recipes:
        if recipe.id == entity.recipe and recipe.machine == entity.prototype:
            return recipe.source_recipe_id or recipe.id
    raise BlueprintCodeError(f"设备 {entity.id} 引用了未登记的配方 {entity.recipe}")


@dataclass(frozen=True)
class BlueprintCodeResult:
    code: str
    diagnostics: tuple[str, ...]
    entity_count: int
    transport_count: int
    surface: ConcreteSurface
    storage_logistics: dict[str, dict[str, int | str]]


def _storage_config(entity: Entity, request: PlanningRequest):
    role = entity.metadata["buffer_side"]
    if role == "outputs" and entity.metadata["stored_product"] not in request.targets:
        role = "byproducts"
    incoming = role == "inputs"
    # 0.8.9 库 7 的 P9 存为 8。副产物优先外运一档，降低满仓堵塞主线的风险。
    normal = 8
    priority = normal - 1 if role == "byproducts" else normal
    # 进料补满、出料清空。反向滑块停在不触发的位置，管带仍可用全部仓容。
    threshold = 100_000 if incoming else 0
    ints = {
        "StorageImportUntilPercent": threshold,
        "StorageExportFromPercent": threshold,
        "StorageTransportFromPercent": 0,
        "StorageTransportUntilPercent": 100_000,
        "StorageImportPriority": normal,
        "StorageExportPriority": priority,
    }
    bools = {
        "IsLogisticsInputDisabled": not incoming,
        "IsLogisticsOutputDisabled": incoming,
        "AllowNonAssignedOutput": False,
    }
    return ints, bools, {"role": role, "priority": priority + 1, "percent": threshold // 1000}


def encode_blueprint(
    blueprint: Blueprint,
    request: PlanningRequest,
    *,
    label: str = "COI 规划蓝图",
    description: str | None = None,
    validation_report: ValidationReport | None = None,
) -> BlueprintCodeResult:
    """把内部蓝图编码成可粘贴到 COI 的蓝图字符串。"""

    snapshot = request.prototype_snapshot
    if snapshot is None and is_game_rule_package(request):
        raise BlueprintCodeError("当前 COI 规则包缺少原型快照，保留预览")
    if not request.game_version or request.game_version == "unknown":
        raise BlueprintCodeError("缺少游戏版本，无法生成游戏蓝图码")
    if not blueprint.entities:
        raise BlueprintCodeError("蓝图没有设备，无法生成游戏蓝图码")
    top = max((z for line in blueprint.connections for _, _, z in line.path), default=0)
    if snapshot is None and (blueprint.height != 1 or top):
        raise BlueprintCodeError("未使用原型快照时只支持单层 z=0 布局")
    if blueprint.height != top + 1:
        raise BlueprintCodeError("蓝图高度与最高运输格不符")
    mini = {p["id"] for p in (snapshot or {}).get("mini_zips", {}).values()}
    for entity in blueprint.entities:
        if entity.z != 0 and (entity.prototype not in mini or "trunk_trees" not in blueprint.metadata):
            raise BlueprintCodeError(f"设备 {entity.id} 必须放置在地面")
        if entity.mirror and not (snapshot or {}).get("machines", {}).get(entity.prototype, {}).get("reflections"):
            raise BlueprintCodeError(f"设备 {entity.id} 使用了未经验证的镜像")
    if snapshot is not None:
        if snapshot.get("library_version") != 7:
            raise BlueprintCodeError("原型快照 library_version 不是已支持的 7，无法生成游戏蓝图码")
        header_save = snapshot.get("save_version")
        if header_save is None:
            raise BlueprintCodeError("原型快照没有已核验的 save_version，无法生成游戏蓝图码")
        diagnostic = native_layout_diagnostic(request, blueprint)
        if diagnostic:
            raise BlueprintCodeError(diagnostic)
        header_version = snapshot["game_version"]
        evidence = "设备占格、配方端口和运输容量来自同一原型快照，外接进出料仅作示意。实际放置和产量尚未验证"
    else:
        header_save = request.blueprint_save
        if header_save is None:
            raise BlueprintCodeError("缺少已核验的 blueprint_save，无法生成游戏蓝图码")
        header_version = request.game_version
        evidence = "受控模板实验未使用原型快照，设备端口和运输容量未按原版核验"
    # 外部传入的报告不参与安全判定，始终校验当前蓝图对象。
    report = GeometryValidator().validate(blueprint, snapshot=snapshot)
    if not report.valid:
        details = "，".join(issue.message for issue in report.issues[:3])
        raise BlueprintCodeError(f"几何校验未通过，{details}")
    diagnostics = [
        f"蓝图码使用库 7 编码，game_version={header_version}，save={header_save}。游戏内导入尚未验证",
        evidence,
    ]

    writer = BlobWriter()
    writer.u(7)
    writer.u(header_save)
    writer.string(header_version)
    writer.u(header_save)
    writer.string(label[:92])
    writer.string(description or "COI 规划器生成。外部物料边界需要在游戏内连接到进料或出料设施。")
    # 相邻端口在游戏中直接相接，不写空的 Trajectory。
    transports = [c for c in blueprint.connections if snapshot is None or len(c.path) > 2]
    writer.u(len(blueprint.entities) + len(transports))

    applied = {}
    for entity in blueprint.entities:
        ints: dict[str, int] = {}
        bools: dict[str, bool] = {}
        strings: dict[str, str] = {"Prototype": entity.prototype}
        lists: dict[str, list[str]] = {}
        blobs: dict[str, bytes] = {"Transform": _transform_blob(entity, length=blueprint.length, native=snapshot is not None)}
        # JS's chained assignment `Input = Output = 2` inserts Output first.
        # Keep that order so payloads match bpforge samples byte-for-byte.
        if entity.recipe or snapshot is None:
            ints["LogisticsOutputMode"] = 2
            ints["LogisticsInputMode"] = 2
            ints["GeneralPriority"] = 9
        recipe = _recipe_id(entity, request)
        if recipe:
            machine = (snapshot or {}).get("machines", {}).get(entity.prototype, {})
            if "crop_slots" in machine:
                lists["CropSchedule"] = [recipe] * machine["crop_slots"]
            elif not machine.get("fixed_recipe"):
                lists["Recipes"] = [recipe]
        if snapshot and entity.prototype in snapshot.get("storages", {}):
            strings["StorageStoredProduct"] = entity.metadata["stored_product"]
            ints, bools, applied[entity.id] = _storage_config(entity, request)
        writer.map(ints, writer.i)
        writer.map(bools, lambda value: writer.u(1 if value else 0))
        writer.map(strings, writer.string)
        writer.map(lists, lambda values: (writer.u(len(values)), [writer.string(value) for value in values]))
        writer.map(blobs, writer.raw)

    for connection in transports:
        material = connection.material or ""
        prototype = connection.transport if snapshot is not None else transport_prototype(
            request.product_shapes.get(material), request.preferences,
        )
        if prototype is None:
            raise BlueprintCodeError(f"线路 {connection.id} 的物料 {material} 没有可用的 COI 运输原型")
        path, start_direction, target_direction = _transport_path(
            connection, length=blueprint.length, native=snapshot is not None,
        )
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
        blobs = {"Trajectory": bytes(trajectory.data_bytes)}
        if snapshot is not None and (columns := _pillar_blob(blueprint, connection, snapshot)):
            blobs["Pillars"] = columns
        writer.map(blobs, writer.raw)

    box = footprint(blueprint)
    assert box is not None  # 上面已经排除空布局。
    left, bottom = _game_xy(box["x"], box["y"] + box["length"] - 1, blueprint.length)
    surface = ConcreteSurface.cover(left, bottom, box["width"], box["length"])
    surface.write(writer)
    payload = bytes(writer.data_bytes)
    # .NET GZipStream/浏览器 CompressionStream 使用的 gzip 头与 zlib
    # level 6 一致，mtime 保持为零，避免同一蓝图每次生成不同文本。
    compressor = zlib.compressobj(level=6, method=zlib.DEFLATED, wbits=31)
    compressed = compressor.compress(payload) + compressor.flush()
    encoded = base64.b64encode(compressed).decode("ascii")
    return BlueprintCodeResult(
        code=f"B{len(encoded)}:{encoded}",
        diagnostics=tuple(diagnostics),
        entity_count=len(blueprint.entities) + len(transports),
        transport_count=len(transports),
        surface=surface,
        storage_logistics=applied,
    )
