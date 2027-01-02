"""库 7 单图的受限读写。只改几何与已知铺面，保留实体配置及原字符串索引。"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import zlib

from .blueprint_code import BlobWriter, ConcreteSurface


class Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0
        self.strings = [None]

    def unsigned(self):
        value = 0
        for shift in range(0, 35, 7):
            if self.pos >= len(self.data):
                break
            b = self.data[self.pos]
            self.pos += 1
            value |= (b & 127) << shift
            if b < 128 and value < 1 << 32:
                return value
        raise ValueError("蓝图整数截断或越界")

    def signed(self):
        n = self.unsigned()
        return (n >> 1) ^ -(n & 1)

    def raw(self):
        length = self.unsigned()
        end = self.pos+length
        if end > len(self.data):
            raise ValueError("蓝图字段截断")
        data = self.data[self.pos:end]
        self.pos = end
        return data

    def string(self):
        key = self.unsigned()
        if key == len(self.strings):
            self.strings.append(self.raw().decode("utf-8"))
        if key >= len(self.strings):
            raise ValueError("蓝图字符串索引不连续")
        return self.strings[key]

    def group(self, read):
        result = {}
        for _ in range(self.unsigned()):
            key = self.string()
            if not key or key in result:
                raise ValueError("蓝图配置键为空或重复")
            result[key] = read()
        return result

    def coordinates(self, count=1, dimensions=3):
        if count > 65536:
            raise ValueError("单段运输坐标过多")
        return tuple(tuple(self.signed() for _ in range(dimensions)) for _ in range(count))

    def finish(self):
        if self.pos != len(self.data):
            raise ValueError("蓝图存在未识别的尾部")


@dataclass(frozen=True)
class Record:
    prototype: str
    recipes: tuple
    product: str | None
    transform: tuple
    directions: tuple
    pivots: tuple
    pillars: tuple
    offsets: dict


def _record(reader):
    reader.group(reader.unsigned)
    reader.group(reader.unsigned)
    strings = reader.group(reader.string)
    lists = reader.group(lambda: tuple(reader.string() for _ in range(reader.unsigned())))

    def raw():
        start = reader.pos
        value = Reader(reader.raw())
        return value, (start, reader.pos)

    blobs = reader.group(raw)
    if blobs.keys() - {"Transform", "Trajectory", "Pillars", "PrioritizedPorts"}:
        raise ValueError("不支持含额外位置或关联数据的蓝图")
    if ("Transform" in blobs) == ("Trajectory" in blobs):
        raise ValueError("每个实体必须有且仅有一种位置字段")
    transform = directions = pivots = pillars = ()
    if "Transform" in blobs:
        field = blobs["Transform"][0]
        transform = (*field.coordinates(dimensions=4)[0], field.unsigned())
        if transform[3] not in range(4) or transform[4] not in (0, 1):
            raise ValueError("设备方向无效")
    else:
        field = blobs["Trajectory"][0]
        directions = field.coordinates(2)
        pivots = field.coordinates(field.unsigned())
        if not pivots:
            raise ValueError("缺少运输主点")
    field.finish()
    if "Pillars" in blobs:
        field = blobs["Pillars"][0]
        pillars = field.coordinates(field.unsigned(), 2)
        field.finish()
    if not strings.get("Prototype"):
        raise ValueError("蓝图实体未指定原型")
    return Record(strings["Prototype"], lists.get("Recipes", ()), strings.get("StorageStoredProduct"),
                  transform, directions, pivots, pillars, {k: v for k, (_, v) in blobs.items()})


def _geometry(record):
    w = BlobWriter()
    if record.transform:
        for n in record.transform[:4]:
            w.i(n)
        w.u(record.transform[4])
        yield "Transform", w.a
    else:
        for direction in record.directions:
            for n in direction:
                w.i(n)
        w.u(len(record.pivots))
        for p in record.pivots:
            for n in p:
                w.i(n)
        yield "Trajectory", w.a
    if "Pillars" in record.offsets:
        w = BlobWriter()
        w.u(len(record.pillars))
        for p in record.pillars:
            for n in p:
                w.i(n)
        yield "Pillars", w.a


def _read_surface(reader, strings):
    start = reader.pos
    if reader.data[start:] == bytes(8):
        return None
    # 只提取范围，再用原字符串表重建整个尾部。拒绝缺块、叠铺和未知附加字段。
    area = reader.unsigned()
    reader.unsigned()
    reader.unsigned()
    x, y = (reader.unsigned() for _ in range(2))
    if reader.unsigned() != 1 or reader.unsigned() != ConcreteSurface.SLIM_ID:
        raise ValueError("仅支持本生成器的普通混凝土表面")
    count = reader.unsigned()
    if not 0 < count <= (65535 // ConcreteSurface.BLOCK) ** 2:
        raise ValueError("混凝土分块数量异常")
    width = length = 0
    for _ in range(count):
        dx, dy = reader.unsigned(), reader.unsigned()
        if reader.pos + 2 > len(reader.data):
            raise ValueError("混凝土分块数据截断")
        width = max(width, dx + reader.data[reader.pos])
        length = max(length, dy + reader.data[reader.pos + 1])
        reader.pos += 2
    surface = ConcreteSurface(x, y, width, length)
    if area != width * length:
        raise ValueError("混凝土覆盖面积与矩形不一致")
    check = BlobWriter(strings)
    surface.write(check)
    if check.a != reader.data[start:]:
        raise ValueError("暂不移动带自定义地表、贴花、模组或附加数据的蓝图")
    return surface


class LibraryBlueprint:
    """不重写旧版创建标记，不将没有核实的旧配置伪装成当前版本。"""

    def __init__(self, text: str):
        head, sep, body = text.strip().partition(":")
        if not sep or head != f"B{len(body)}":
            raise ValueError("需要一张完整的 B 开头的游戏蓝图码")
        try:
            inflater = zlib.decompressobj(31)
            self.data = inflater.decompress(base64.b64decode(body, validate=True), 16 << 20)
        except (ValueError, zlib.error) as exc:
            raise ValueError("蓝图压缩数据无效") from exc
        if not inflater.eof or inflater.unused_data:
            raise ValueError("蓝图损坏或超过解压限制")
        reader = Reader(self.data)
        if reader.unsigned() != 7:
            raise ValueError("整图压缩只支持库 7 单张蓝图")
        self.writer_save = reader.unsigned()
        self.version = reader.string()
        self.save = reader.unsigned()
        self.name = reader.string()
        self.description = reader.string()
        count = reader.unsigned()
        if not 0 < count <= 20000:
            raise ValueError("蓝图为空或实体过多")
        self.records = [_record(reader) for _ in range(count)]
        self._tail = reader.pos
        self._strings = tuple(reader.strings[1:])
        self.surface = _read_surface(reader, self._strings)

    def write(self, records, *, surface=...):
        """默认保留原地表。显式传 None 时还原无地表尾部。"""
        writer = BlobWriter(self._strings)
        previous = 0
        for source, displaced in zip(self.records, records, strict=True):
            if displaced.pillars and "Pillars" not in source.offsets:
                raise ValueError("无法在原配置中增加柱脚字段")
            for key, value in sorted(_geometry(displaced), key=lambda pair: source.offsets[pair[0]]):
                start, end = source.offsets[key]
                writer.a.extend(self.data[previous:start])
                writer.raw(value)
                previous = end
        writer.a.extend(self.data[previous:self._tail])
        if surface is ...:
            writer.a.extend(self.data[self._tail:])
        elif surface is None:
            writer.a.extend(bytes(8))
        else:
            surface.write(writer)
        compressor = zlib.compressobj(wbits=31)
        encoded = base64.b64encode(compressor.compress(writer.a) + compressor.flush()).decode("ascii")
        return f"B{len(encoded)}:{encoded}"
