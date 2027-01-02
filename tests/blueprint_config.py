"""读取生成器的库 7 记录，用于核对仓储字段与旧版出码。"""

from dataclasses import replace

from coi_blueprint.blueprint_code import BlobWriter
from coi_blueprint.library import Reader


def translated(doc, dx, dy):
    """归档对照只移动位置，保留方向、高度和所有原始设置。"""
    def move(point):
        return (point[0] + dx, point[1] + dy, *point[2:]) if point else ()

    return [replace(r, transform=move(r.transform), pivots=tuple(map(move, r.pivots)),
                    pillars=tuple(map(move, r.pillars))) for r in doc.records]


def configs(doc):
    reader = Reader(doc.data)
    reader.unsigned()
    reader.unsigned()
    reader.string()
    reader.unsigned()
    reader.string()
    reader.string()
    for _ in range(reader.unsigned()):
        yield (reader.group(reader.signed), reader.group(reader.unsigned), reader.group(reader.string),
               reader.group(lambda: [reader.string() for _ in range(reader.unsigned())]), reader.group(reader.raw))


def legacy_storage_payload(doc):
    """移除旧归档所缺的九个仓储字段，重排字符串索引，其他配置和几何字节原样保留。"""
    writer = BlobWriter()
    writer.u(7)
    writer.u(doc.writer_save)
    writer.string(doc.version)
    writer.u(doc.save)
    writer.string(doc.name)
    writer.string(doc.description)
    writer.u(len(doc.records))

    def strings(values):
        writer.u(len(values))
        for value in values:
            writer.string(value)

    for ints, bools, fields, lists, blobs in configs(doc):
        if "StorageStoredProduct" in fields:
            for key in ("StorageImportUntilPercent", "StorageExportFromPercent", "StorageTransportFromPercent",
                        "StorageTransportUntilPercent", "StorageImportPriority", "StorageExportPriority"):
                del ints[key]
            for key in ("IsLogisticsInputDisabled", "IsLogisticsOutputDisabled", "AllowNonAssignedOutput"):
                del bools[key]
        writer.map(ints, writer.i)
        writer.map(bools, writer.u)
        writer.map(fields, writer.string)
        writer.map(lists, strings)
        writer.map(blobs, writer.raw)
    if doc.surface:
        doc.surface.write(writer)
    else:
        writer.a.extend(bytes(8))
    return bytes(writer.a)
