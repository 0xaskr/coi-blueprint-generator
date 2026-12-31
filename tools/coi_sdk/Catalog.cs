using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Mafi;
using Mafi.Core;
using Mafi.Core.Entities;
using Mafi.Core.Entities.Blueprints;
using Mafi.Core.Entities.Static.Layout;
using Mafi.Core.Factory.Machines;
using Mafi.Core.Trains;

internal static partial class Program
{
    // 官网修订可能是多级文件夹。先记录每张子图的原始版本，同版本和选定的历史版本都在本机构建下测量。
    private static int Catalog(ConfigSerializationContext context, LoadedVersions versions, string build,
                               string input, string output, string? includeSeries)
    {
        if (versions.Game is null || versions.Gaps.Count != 0)
            throw new InvalidDataException("无法确认本地游戏版本");
        var revisions = new List<object>();
        using var document = JsonDocument.Parse(File.ReadAllText(input));
        var failed = 0;
        foreach (var entry in document.RootElement.EnumerateObject())
        {
            var code = entry.Value.GetString()!.Trim();
            var blueprints = new List<object>();
            var parsed = BlueprintsLibrary.TryParseFromString(code, context, out var error, out var item, out var library);
            if (parsed && item != null)
                Visit(item, "", blueprints, versions.Game, includeSeries);
            else
                failed++;
            var digest = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(code))).ToLowerInvariant();
            revisions.Add(new { id = entry.Name, sha256 = digest, parsed, error, library, blueprints });
        }
        WriteNewJson(output, new { game = versions.Game, build, includeSeries, revisions }, indent: false);
        Console.WriteLine($"解析 {revisions.Count - failed}/{revisions.Count} 个修订，报告写入 {output}");
        return failed == 0 ? 0 : 1;
    }

    private static void Visit(IBlueprintItem item, string parent, List<object> rows, string version, string? includeSeries)
    {
        if (item is IBlueprintsFolder folder)
        {
            var path = parent + folder.Name + "/";
            foreach (var bp in folder.Blueprints) Visit(bp, path, rows, version, includeSeries);
            foreach (var child in folder.Folders) Visit(child, path, rows, version, includeSeries);
            return;
        }
        if (item is not IBlueprint blueprint) throw new InvalidDataException("未知蓝图条目");
        var entities = new List<object>();
        var issues = new List<string>();
        var uncertainSupports = new List<int>();
        var extensionTypes = new Mafi.Collections.Lyst<string>();
        string game = blueprint.GameVersion;
        if (game == version || game == includeSeries || (includeSeries != null
            && game.Length == includeSeries.Length + 1 && char.IsAsciiLetterLower(game[^1])
            && game.StartsWith(includeSeries, StringComparison.Ordinal)))
        {
            foreach (var mod in blueprint.ReferencedModIds)
                blueprint.CollectProtoNamesFromMod(mod, extensionTypes);
            var pillars = new List<TrainTrackPillarProto>();
            foreach (var config in blueprint.Items)
            {
                if (config.Prototype.HasValue && config.Prototype.Value is TrainTrackPillarProto pillar
                    && pillar.IsAutoBuiltByParent && !config.Transform.HasValue && !config.Trajectory.HasValue)
                {
                    pillars.Add(pillar);
                    continue;
                }
                try
                {
                    var entity = MeasureEntity(config, out var supportIssue);
                    if (supportIssue != null)
                    {
                        uncertainSupports.Add(entities.Count);
                        issues.Add(supportIssue);
                    }
                    entities.Add(entity);
                }
                catch (Exception ex) { issues.Add(ex.Message); }
            }
            if (pillars.Count > 0)
            {
                try { entities.AddRange(MeasurePillars(blueprint, pillars)); }
                catch (Exception ex) { issues.Add(ex.Message); }
            }
        }
        rows.Add(new
        {
            key = rows.Count, parent, name = blueprint.Name, gameVersion = blueprint.GameVersion,
            save = blueprint.CreatedInSaveVersion, mods = blueprint.ReferencedModIds.ToArray(),
            surfaces = blueprint.Surfaces.Length, decals = blueprint.Decals.Length,
            count = blueprint.Items.Length, entities, issues, uncertainSupports,
            extensionTypes = extensionTypes.ToArray().Distinct().Order().ToArray()
        });
    }

    // 轨道自动建造的桥墩没有独立变换。只在父轨道位图、原型支撑位与子实体一一对应时计入。
    private static List<object> MeasurePillars(IBlueprint blueprint, List<TrainTrackPillarProto> pillars)
    {
        var result = new List<object>();
        var id = pillars[0].Id.Value;
        if (pillars.Any(p => p.Id.Value != id)) throw new InvalidDataException("轨道桥墩原型不唯一");
        foreach (var item in blueprint.Items)
        {
            if (item.TrackPillarBlocksBitmap is not uint mask || mask == 0 || !item.Prototype.HasValue ||
                item.Prototype.Value is not IEntityWithTrainTrackBaseProto track || !item.Transform.HasValue) continue;
            var tr = item.Transform.Value;
            foreach (var slot in track.GetTransformedPillarsData(tr.Transform90RotFlip))
            {
                if (slot.BlockIndex is < 0 or >= 32 || (mask & (1u << slot.BlockIndex)) == 0) continue;
                mask &= ~(1u << slot.BlockIndex);
                // Tile2i 用无符号坐标。平移到正坐标调用 SDK，再移回局部坐标，避免蓝图边缘下溢。
                const ushort origin = 1 << 15;
                var info = new TrainTrackPillarInfo(new Tile3f(origin, origin, (short)0), slot.RelHeight, slot);
                var center = info.Position2f.Tile2i;
                var radius = TrainTrackPillarProto.OCCUPANCY_MASK_SIZE.Value / 2 + 1;
                var cells = new List<int[]>();
                for (int y = center.Y - radius; y <= center.Y + radius; ++y)
                    for (int x = center.X - radius; x <= center.X + radius; ++x)
                        if (info.IntersectsTile(new Tile2i(checked((ushort)x), checked((ushort)y))))
                            cells.Add([tr.Position.X + x - origin, tr.Position.Y + y - origin]);
                if (cells.Count == 0 || cells.Count != System.Numerics.BitOperations.PopCount(slot.OccupancyMask))
                    throw new InvalidDataException("轨道桥墩占格与掩码不符");
                result.Add(new { id, kind = nameof(TrainTrackPillarProto), transport = false, machine = false,
                    ports = Array.Empty<object>(), stored = (string?)null, recipes = (string[]?)null, cells });
            }
            if (mask != 0) throw new InvalidDataException("轨道桥墩未找到对应支撑位");
        }
        if (result.Count != pillars.Count) throw new InvalidDataException("轨道桥墩与父轨道支撑数量不符");
        return result;
    }

    private static object MeasureEntity(EntityConfigData item, out string? supportIssue)
    {
        supportIssue = null;
        if (!item.Prototype.HasValue) throw new InvalidDataException("未解析的原型");
        var proto = item.Prototype.Value;
        // 高架也计入 XY。实占格以外的端口、装饰地坪和贴花不参与设备比较。
        var cells = new HashSet<(int x, int y)>();
        var ports = new List<object>();
        if (item.Trajectory.HasValue)
        {
            var path = item.Trajectory.Value;
            foreach (var tile in path.OccupiedTiles)
                if (tile.VerticalSizeRaw > 0) cells.Add((tile.Position.X, tile.Position.Y));
            var shape = path.TransportProto.PortsShape.Id.Value;
            var first = path.Pivots[0];
            var last = path.Pivots[path.Pivots.Length - 1];
            ports.Add(new { x = first.X, y = first.Y, z = first.Z, dx = path.StartDirection.X, dy = path.StartDirection.Y, shape, dir = "Input" });
            ports.Add(new { x = last.X, y = last.Y, z = last.Z, dx = path.EndDirection.X, dy = path.EndDirection.Y, shape, dir = "Output" });
        }
        else if (proto is ILayoutEntityProto entity && item.Transform.HasValue)
        {
            var tr = item.Transform.Value;
            foreach (var tile in entity.Layout.GetOccupiedTilesRelative(tr))
                if (tile.VerticalSizeRaw > 0)
                    cells.Add((tr.Position.X + tile.RelativeX, tr.Position.Y + tile.RelativeY));
            foreach (var port in entity.Layout.Ports)
            {
                var p = port.GetPosition(entity.Layout, tr);
                var d = port.GetDirection(tr).DirectionVector;
                ports.Add(new { x = p.X, y = p.Y, z = p.Z, dx = d.X, dy = d.Y,
                                shape = port.Shape.Id.Value, dir = port.Spec.Type.ToString() });
            }
        }
        // 一些升降机和平衡器保留的是原地图柱脚坐标，不能与蓝图局部坐标混用。
        // 固定设备用布局占格，运输柱脚应落在自身的轨迹投影内。
        if (item.Trajectory.HasValue && item.Pillars is { } supports &&
            supports.ToArray().Any(p => !cells.Contains((p.X, p.Y))))
            supportIssue = $"{proto.Id.Value} 柱脚超出轨迹投影";
        if (cells.Count == 0) throw new InvalidDataException($"{proto.Id.Value} 缺少占格");
        var stored = item.GetString("StorageStoredProduct");
        return new
        {
            id = proto.Id.Value, transport = item.Trajectory.HasValue, machine = proto is MachineProto,
            kind = proto.GetType().Name, ports,
            stored = stored.HasValue ? stored.Value : null,
            recipes = item.GetRecipesIncludingLocked()?.ToArray().Select(r => r.Id.Value).ToArray(),
            cells = cells.OrderBy(t => t.y).ThenBy(t => t.x).Select(t => new[] { t.x, t.y }).ToArray()
        };
    }
}
