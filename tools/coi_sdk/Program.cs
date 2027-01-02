using System.Reflection;
using System.Collections;
using System.Runtime.CompilerServices;
using System.Runtime.Loader;
using System.Text.Json;
using System.Text.RegularExpressions;
using BpForge.Game;
using Mafi;
using Mafi.Base.Prototypes.Machines.PowerGenerators;
using Mafi.Core;
using Mafi.Core.Buildings.Farms;
using Mafi.Core.Buildings.Storages;
using Mafi.Core.Entities;
using Mafi.Core.Entities.Static.Layout;
using Mafi.Core.Entities.Blueprints;
using Mafi.Core.Terrain;
using Mafi.Core.Terrain.Surfaces;
using Mafi.Core.Factory.Machines;
using Mafi.Core.Factory.Lifts;
using Mafi.Core.Factory.Transports;
using Mafi.Core.Factory.Zippers;
using Mafi.Core.Ports.Io;
using Mafi.Core.Products;
using Mafi.Core.Prototypes;
using Mafi.Core.Research;

internal static partial class Program
{
    private sealed record Options(string Managed, string Install, string Manifest, string ValTest, string Output, string? ValidateInput, string? ValidateOutput, bool Catalog, string? IncludeSeries);
    private sealed record LoadedVersions(string? Game, int? Save, int? Library, List<string> Gaps);

    private sealed class ValidationResult(string key)
    {
        public string Key { get; } = key;
        public bool GameParse { get; set; }
        public bool? VersionMatch { get; set; }
        public bool? SummaryExtracted { get; set; }
        public int? LibraryVersion { get; set; }
        public string? GameVersion { get; set; }
        public int? CreatedInSaveVersion { get; set; }
        public int ItemCount { get; set; }
        public List<object> Prototypes { get; } = new();
        public List<object> Surfaces { get; } = new();
        public List<string> Errors { get; } = new();
        public List<string> Warnings { get; } = new();
        public bool Ok => GameParse && VersionMatch == true && SummaryExtracted == true;

        public object ToReport() => new
        {
            key = Key,
            ok = Ok,
            GameParse,
            VersionMatch,
            SummaryExtracted,
            Items = ItemCount,
            libVersion = LibraryVersion,
            gameVersion = GameVersion,
            createdInSaveVersion = CreatedInSaveVersion,
            prototypes = Prototypes,
            surfaces = Surfaces,
            Errors,
            Warnings
        };
    }

    public static int Main(string[] args)
    {
        try
        {
            var options = ParseOptions(args);
            ValidateInputs(options);
            AssemblyLoadContext.Default.Resolving += (_, name) =>
            {
                var path = Path.Combine(options.Managed, name.Name + ".dll");
                return File.Exists(path) ? AssemblyLoadContext.Default.LoadFromAssemblyPath(path) : null;
            };
            AssemblyLoadContext.Default.LoadFromAssemblyPath(options.ValTest);
            return Run(options);
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"SDK 执行失败: {ex}");
            return 1;
        }
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    private static int Run(Options options)
    {
        var db = GameLoader.LoadProtos();
        var gaps = new List<string>();
        var versions = new LoadedVersions(
            ReadPublicStatic(typeof(GameVersion), "FULL_VERSION", gaps, "Mafi.GameVersion.FULL_VERSION"),
            ReadPublicStaticInt(typeof(SaveVersion), "CURRENT_SAVE_VERSION", gaps, "Mafi.SaveVersion.CURRENT_SAVE_VERSION"),
            ReadPublicStaticInt(typeof(BlueprintsLibrary), "LATEST_VERSION", gaps, "Mafi.Core.Entities.Blueprints.BlueprintsLibrary.LATEST_VERSION"),
            gaps);
        if (options.ValidateInput is not null)
        {
            var surfaces = new TileSurfacesSlimIdManager(db);
            var context = new ConfigSerializationContext(db, new TileSurfaceDecalsSlimIdManager(db), surfaces);
            if (options.Catalog)
                return Catalog(context, versions, ReadSteamBuild(options.Manifest), options.ValidateInput, options.ValidateOutput!, options.IncludeSeries);
            return ValidateGenerated(context, surfaces, versions, options.ValidateInput, options.ValidateOutput!);
        }

        var manifestBuild = ReadSteamBuild(options.Manifest);

        if (File.Exists(options.Output))
        {
            var checkPath = Path.Combine(Path.GetTempPath(), $"coi-sdk-check-{Guid.NewGuid():N}.json");
            using var existingDocument = JsonDocument.Parse(File.ReadAllText(options.Output));
            var existing = existingDocument.RootElement;
            var existingGameVersion = existing.TryGetProperty("game_version", out var game) ? game.GetString() : null;
            var existingBuild = existing.TryGetProperty("steam_build", out var build) ? build.GetString() : null;
            var check = new
            {
                output = options.Output,
                game_version = new { expected = versions.Game, actual = existingGameVersion, matches = versions.Game == existingGameVersion },
                steam_build = new { expected = manifestBuild, actual = existingBuild, matches = manifestBuild == existingBuild },
                valid = versions.Game is not null && versions.Game == existingGameVersion && manifestBuild == existingBuild
            };
            WriteNewJson(checkPath, check);
            Console.WriteLine($"目标已存在，版本核对写入 {checkPath}");
            return check.valid ? 0 : 1;
        }

        var translationFile = Path.Combine(options.Install, "Translations", "zh_Hans.json");
        var chinese = File.Exists(translationFile)
            ? JsonSerializer.Deserialize<string[][]>(File.ReadAllText(translationFile))!
                .Where(row => row.Length == 2).ToLookup(row => row[0], row => row[1], StringComparer.Ordinal)
            : Array.Empty<string>().ToLookup(s => s);
        var machines = db.All<MachineProto>().OrderBy(p => p.Id.Value, StringComparer.Ordinal)
            .ToDictionary(p => p.Id.Value, ExportMachine, StringComparer.Ordinal);
        foreach (var generator in db.All<ElectricityGeneratorFromProductProto>())
            machines.Add(generator.Id.Value, ExportGenerator(generator));
        // 雨养农场没有机器配方绑定。灌溉农场还需指定肥料和肥力目标，不能沿用此配置。
        foreach (var farm in db.All<FarmProto>().Where(f => !f.HasIrrigationAndFertilizerSupport))
            machines.Add(farm.Id.Value, ExportRainfedFarm(farm, db.All<CropProto>().ToArray()));
        var document = new
        {
            schema = 1,
            game_version = versions.Game,
            game_display_version = GameVersion.FULL_DISPLAY_VALUE.ToString(),
            steam_build = manifestBuild,
            exported_at = DateTimeOffset.UtcNow,
            save_version = versions.Save,
            library_version = versions.Library,
            products = db.All<ProductProto>()
                .OrderBy(p => p.Id.Value, StringComparer.Ordinal)
                .ToDictionary(p => p.Id.Value, p => new
                {
                    type = p.Type.ToString(),
                    is_recyclable = p.IsRecyclable
                }, StringComparer.Ordinal),
            machines,
            // 整图压缩也保留没有生产配方的设备。例如研究室与车辆厂。
            static_layouts = db.All<LayoutEntityProto>()
                .Where(p => p.Layout.Ports.Length > 0)
                .OrderBy(p => p.Id.Value, StringComparer.Ordinal)
                .ToDictionary(p => p.Id.Value, CompressionLayout, StringComparer.Ordinal),
            storages = db.All<StorageProto>()
                .OrderBy(p => p.Id.Value, StringComparer.Ordinal)
                .ToDictionary(p => p.Id.Value, p => new
                {
                    rotations = ExportGeometry(p),
                    products = p.StorableProducts.Select(product => product.Id.Value).OrderBy(id => id, StringComparer.Ordinal).ToArray()
                }, StringComparer.Ordinal),
            lifts = db.All<LiftProto>()
                .OrderBy(p => p.Id.Value, StringComparer.Ordinal)
                .ToDictionary(p => p.Id.Value, p => new
                {
                    rotations = ExportGeometry(p),
                    capacity = p.MaxThroughputPerStep.Value.ToDouble() * SimStep.STEPS_PER_SECOND * 60
                }, StringComparer.Ordinal),
            balancers = db.All<ZipperProto>()
                .OrderBy(p => p.Id.Value, StringComparer.Ordinal)
                .ToDictionary(p => p.Id.Value, p => new { rotations = ExportGeometry(p) }, StringComparer.Ordinal),
            mini_zips = db.All<MiniZipperProto>()
                .OrderBy(p => p.Id.Value, StringComparer.Ordinal)
                .ToDictionary(MiniZipShape, p => new
                {
                    id = p.Id.Value,
                    rotations = ExportGeometry(p)
                }, StringComparer.Ordinal),
            max_port_per_60 = checked(IoPort.MAX_TRANSFER_PER_TICK.Value * SimStep.STEPS_PER_SECOND * 60),
            transports = db.All<TransportProto>()
                .OrderBy(p => p.Id.Value, StringComparer.Ordinal)
                .ToDictionary(p => p.Id.Value, p => p.ThroughputPer60.Value, StringComparer.Ordinal),
            transport_geometry = db.All<TransportProto>()
                .OrderBy(p => p.Id.Value, StringComparer.Ordinal)
                .ToDictionary(p => p.Id.Value, p => new
                {
                    shape = p.PortsShape.Id.Value,
                    can_go_up_down = p.CanGoUpDown,
                    z_step_length = p.ZStepLength.Value,
                    needs_pillars = p.NeedsPillars,
                    needs_pillars_at_ground = p.NeedsPillarsAtGround,
                    max_pillar_support_radius = p.MaxPillarSupportRadius.Value,
                    max_pillar_height = TransportPillarProto.MAX_PILLAR_HEIGHT.Value
                }, StringComparer.Ordinal),
            research = db.All<ResearchNodeProto>()
                .OrderBy(p => p.Id.Value, StringComparer.Ordinal)
                .Select(p => ExportResearch(p, gaps, chinese))
                .ToArray(),
            sources = new
            {
                managed = new[] { "Mafi.dll", "Mafi.Core.dll", "Mafi.Base.dll", "Mafi.xml", "Mafi.Core.xml" },
                steam_manifest = Path.GetFileName(options.Manifest),
                loader = "BpForge.Game.GameLoader.LoadProtos()",
                api = new[]
                {
                    "Mafi.GameVersion.FULL_VERSION",
                    "Mafi.SaveVersion.CURRENT_SAVE_VERSION",
                    "Mafi.Core.Entities.Blueprints.BlueprintsLibrary.LATEST_VERSION",
                    "Mafi.Core.Research.ResearchNodeProto",
                    "Mafi.Core.UnlockingTree.IProtoUnlock.UnlockedProtos"
                }
            },
            evidence = new
            {
                version = "Mafi.GameVersion.FULL_VERSION, Mafi.GameVersion.FULL_DISPLAY_VALUE, Mafi.SaveVersion.CURRENT_SAVE_VERSION, and BlueprintsLibrary.LATEST_VERSION read from the loaded public assemblies",
                steam_build = "appmanifest_1594320.acf buildid",
                products = "ProtosDb.All<ProductProto>, ProductProto.Type and IsRecyclable",
                machines = "ProtosDb.All<MachineProto>, MachineRecipeBinding, and LayoutEntityProto public members",
                generators = "ElectricityGeneratorFromProductProto: fixed operation, Duration, user-visible inputs and outputs, Layout.Ports.",
                crops = "FarmProto.Recipes duration, CropProto.GetProductProduced at nominal fertility, Farm.CROP_SLOTS_COUNT. Actual harvest depends on fertility and rainfall.",
                mini_zips = "ProtosDb.All<MiniZipperProto>, Layout.Ports and Layout.GetOccupiedTilesRelative. Shape keys omit IoPortShape_.",
                transport_only = "IoPortTemplate.Spec.CanOnlyConnectToTransports",
                max_port_per_60 = "IoPort.MAX_TRANSFER_PER_TICK.Value * SimStep.STEPS_PER_SECOND * 60. Upper bound per port, independent of transport tier.",
                cycle = "MachineRecipeBinding.Duration.Seconds, RecipeProto.AllInputs/AllOutputs quantities times Multiplier, MachineProto.GetPowerRequired in kW. Zero output means quantity determined at runtime.",
                lifts = "LiftProto.Layout.Ports and MaxThroughputPerStep * SimStep.STEPS_PER_SECOND * 60",
                balancers = "ZipperProto.Layout.Ports and Layout.GetOccupiedTilesRelative",
                transports = "ProtosDb.All<TransportProto>.ThroughputPer60",
                storages = "StorageProto.StorableProducts and LayoutEntityProto port geometry",
                transport_geometry = "TransportProto.CanGoUpDown, ZStepLength, NeedsPillars, NeedsPillarsAtGround, MaxPillarSupportRadius and TransportPillarProto.MAX_PILLAR_HEIGHT",
                static_layouts = "Layout.GetOccupiedTilesRelative at origin. Horizontal runs [left,right,y,from,size], pose bounds indexed by 4*reflection+rotation. Port order is Layout.Ports.",
                top_z_exclusive = "Maximum RelativeFrom + VerticalSizeRaw over nonempty tiles in Layout.GetOccupiedTilesRelative",
                research = "ResearchNodeProto.GridPosition, Strings.Name.Id, Translations/zh_Hans.json, IsObsolete, parents, initial flags and IProtoUnlock.UnlockedProtos"
            },
            gaps = gaps.Distinct(StringComparer.Ordinal).ToArray()
        };

        WriteNewJson(options.Output, document);
        Console.WriteLine($"已导出 {options.Output}");
        Console.WriteLine($"machines={document.machines.Count} mini_zips={document.mini_zips.Count} transports={document.transports.Count} research={document.research.Length} build={manifestBuild}");
        return 0;
    }

    private static string MiniZipShape(MiniZipperProto proto)
    {
        const string prefix = "IoPortShape_";
        var shape = proto.Layout.Ports.Select(p => p.Shape.Id.Value).Distinct().Single();
        if (!shape.StartsWith(prefix, StringComparison.Ordinal) || shape.Length == prefix.Length)
            throw new InvalidDataException($"无法规范化 MiniZip 端口形状 {shape}");
        return shape[prefix.Length..];
    }

    private static object ExportGenerator(ElectricityGeneratorFromProductProto generator)
    {
        // 每个实物方向只有一个端口。电力和直接产生的空气污染没有物流口。
        string[] Ports(ProductProto product, string direction) =>
            product is VirtualProductProto ? Array.Empty<string>() :
            [generator.Layout.Ports.Single(p => p.Spec.Type.ToString() == direction).Name.ToString()];

        var inputs = generator.AllUserVisibleInputs.ToArray();
        var outputs = generator.AllUserVisibleOutputs.ToArray();
        var operation = new
        {
            inputs = inputs.ToDictionary(i => i.Product.Id.Value, i => Ports(i.Product, "Input")),
            outputs = outputs.ToDictionary(i => i.Product.Id.Value, i => Ports(i.Product, "Output")),
            cycle = new
            {
                seconds = generator.Duration.Seconds.ToDouble(),
                inputs = inputs.ToDictionary(i => i.Product.Id.Value, i => i.Quantity.Value),
                outputs = outputs.ToDictionary(i => i.Product.Id.Value, i => i.Quantity.Value),
                power_kw = 0
            }
        };
        return new
        {
            rotations = ExportGeometry(generator),
            reflections = generator.CannotBeReflected ? Array.Empty<object>() : ExportGeometry(generator, true),
            fixed_recipe = true,
            recipes = new Dictionary<string, object> { [generator.Id.Value] = operation }
        };
    }

    private static object ExportRainfedFarm(FarmProto farm, CropProto[] crops)
    {
        var recipes = new Dictionary<string, object>(StringComparer.Ordinal);
        foreach (var recipe in farm.Recipes)
        {
            var product = recipe.AllUserVisibleOutputs.ToArray().Single().Product;
            var crop = crops.Single(c => !c.RequiresGreenhouse && c.ProductProduced.Product == product);
            var harvest = crop.GetProductProduced(farm);
            var shape = product.Type.ToString() switch
            {
                "LooseProductProto" => "IoPortShape_LooseMaterialConveyor",
                "CountableProductProto" => "IoPortShape_FlatConveyor",
                _ => throw new InvalidDataException($"未知农作物运输类型 {product.Type}")
            };
            var port = farm.Layout.Ports.Single(p => p.Shape.Id.Value == shape && p.Spec.Type.ToString() == "Output");
            var inputs = new Dictionary<string, int>();
            recipes.Add(crop.Id.Value, new
            {
                inputs,
                outputs = new Dictionary<string, string[]> { [product.Id.Value] = [port.Name.ToString()] },
                cycle = new
                {
                    seconds = recipe.Duration.Seconds.ToDouble(), inputs,
                    outputs = new Dictionary<string, int> { [product.Id.Value] = harvest.Quantity.Value },
                    power_kw = 0
                }
            });
        }
        return new
        {
            rotations = ExportGeometry(farm),
            reflections = farm.CannotBeReflected ? Array.Empty<object>() : ExportGeometry(farm, true),
            crop_slots = Farm.CROP_SLOTS_COUNT,
            recipes
        };
    }

    private static object ExportMachine(MachineProto machine)
    {
        var recipes = new Dictionary<string, object>(StringComparer.Ordinal);
        foreach (var binding in machine.RecipeBindings)
        {
            var inputs = new Dictionary<string, List<string>>(StringComparer.Ordinal);
            var outputs = new Dictionary<string, List<string>>(StringComparer.Ordinal);
            var allInputs = binding.Recipe.AllInputs.ToArray();
            var allOutputs = binding.Recipe.AllOutputs.ToArray();
            for (var i = 0; i < allInputs.Length; i++)
                AddPorts(inputs, allInputs[i].Product.Id.Value, binding.InputPorts[i].ToArray());
            for (var i = 0; i < allOutputs.Length; i++)
                AddPorts(outputs, allOutputs[i].Product.Id.Value, binding.OutputPorts[i].ToArray());

            recipes[binding.Recipe.Id.Value] = new
            {
                inputs = inputs.ToDictionary(p => p.Key, p => (object)p.Value.ToArray(), StringComparer.Ordinal),
                outputs = outputs.ToDictionary(p => p.Key, p => (object)p.Value.ToArray(), StringComparer.Ordinal),
                cycle = new
                {
                    seconds = binding.Duration.Seconds.ToDouble(),
                    inputs = allInputs.GroupBy(i => i.Product.Id.Value)
                        .ToDictionary(g => g.Key, g => g.Sum(i => i.Quantity.Value) * binding.Multiplier),
                    outputs = allOutputs.GroupBy(i => i.Product.Id.Value)
                        .ToDictionary(g => g.Key, g => g.Sum(i => i.Quantity.Value) * binding.Multiplier),
                    power_kw = (double)machine.GetPowerRequired(binding.Recipe).Value / Electricity.OneKw.Value
                }
            };
        }

        return new
        {
            rotations = ExportGeometry(machine),
            reflections = machine.CannotBeReflected ? Array.Empty<object>() : ExportGeometry(machine, true),
            recipes
        };
    }

    private static void AddPorts(Dictionary<string, List<string>> target, string product, IEnumerable ports)
    {
        if (!target.TryGetValue(product, out var names))
            target[product] = names = new List<string>();
        foreach (var port in ports)
        {
            var name = port.GetType().GetProperty("Name")?.GetValue(port)?.ToString();
            if (string.IsNullOrEmpty(name))
                throw new InvalidDataException("端口缺少公开 Name");
            names.Add(name);
        }
    }

    private static object CompressionLayout(LayoutEntityProto proto)
    {
        // 高架下的空洞不能由柱高恢复。只存一次原始区间和八种姿态的锚点。
        var poses = Enumerable.Range(0, 8).Select(i =>
            new TileTransform(new Tile3i(0, 0, 0), new Rotation90(i % 4), i >= 4)).ToArray();
        var tiles = poses.Select(tr => proto.Layout.GetOccupiedTilesRelative(tr)
            .Where(t => t.VerticalSizeRaw > 0).ToArray()).ToArray();
        var runs = new List<int[]>();
        foreach (var group in tiles[0].GroupBy(t => (t.RelativeY, t.RelativeFrom, t.VerticalSizeRaw)))
        {
            int[]? last = null;
            foreach (var t in group.OrderBy(t => t.RelativeX))
            {
                if (last != null && last[1] + 1 == t.RelativeX)
                    last[1]++;
                else
                    runs.Add(last = [t.RelativeX, t.RelativeX, t.RelativeY, t.RelativeFrom, t.VerticalSizeRaw]);
            }
        }
        return new
        {
            runs,
            origins = tiles.Select(ts => new int[] { ts.Min(t => t.RelativeX), ts.Min(t => t.RelativeY) }).ToArray(),
            ports = proto.Layout.Ports.Select(port =>
            {
                var p = port.GetPosition(proto.Layout, poses[0]);
                var d = port.GetDirection(poses[0]).DirectionVector;
                return new { x = p.X, y = p.Y, z = p.Z, dx = d.X, dy = d.Y,
                             shape = port.Shape.Id.Value, dir = port.Spec.Type.ToString() };
            }).ToArray()
        };
    }

    private static object[] ExportGeometry(LayoutEntityProto proto, bool reflected = false)
    {
        var result = new object[4];
        for (var rotation = 0; rotation < 4; rotation++)
        {
            var transform = new TileTransform(new Tile3i(0, 0, 0), new Rotation90(rotation), reflected);
            var tiles = proto.Layout.GetOccupiedTilesRelative(transform)
                .Where(tile => tile.VerticalSizeRaw > 0)
                .ToArray();
            int left = tiles.Min(tile => tile.RelativeX), top = tiles.Max(tile => tile.RelativeY);
            int width = tiles.Max(tile => tile.RelativeX) - left + 1;
            var heights = new int[width * (top - tiles.Min(tile => tile.RelativeY) + 1)];
            foreach (var tile in tiles)
            {
                int index = (top - tile.RelativeY) * width + tile.RelativeX - left;
                heights[index] = Math.Max(heights[index], tile.RelativeFrom + tile.VerticalSizeRaw);
            }
            result[rotation] = new
            {
                rot = rotation,
                l = tiles.Min(tile => tile.RelativeX),
                r = tiles.Max(tile => tile.RelativeX),
                b = tiles.Min(tile => tile.RelativeY),
                t = tiles.Max(tile => tile.RelativeY),
                top_z_exclusive = tiles.Max(tile => tile.RelativeFrom + tile.VerticalSizeRaw),
                column_heights = heights,
                cells = tiles.Where(tile => tile.RelativeFrom == 0)
                    .Select(tile => new[] { tile.RelativeX, tile.RelativeY })
                    .ToArray(),
                ports = proto.Layout.Ports.Select(port =>
                {
                    var position = port.GetPosition(proto.Layout, transform);
                    var direction = port.GetDirection(transform).DirectionVector;
                    return new
                    {
                        name = port.Name.ToString(),
                        dir = port.Spec.Type.ToString(),
                        shape = port.Shape.Id.Value,
                        transport_only = port.Spec.CanOnlyConnectToTransports,
                        x = position.X,
                        y = position.Y,
                        z = position.Z,
                        dx = direction.X,
                        dy = direction.Y
                    };
                }).ToArray()
            };
        }
        return result;
    }

    private static object ExportResearch(ResearchNodeProto node, List<string> gaps, ILookup<string, string> chinese)
    {
        IEnumerable<string> unlocks;
        try
        {
            var ids = new HashSet<string>(StringComparer.Ordinal);
            foreach (var unit in node.Units)
                if (unit is Mafi.Core.UnlockingTree.IProtoUnlock unlock)
                    foreach (var proto in unlock.UnlockedProtos)
                        ids.Add(proto.Id.Value);
            unlocks = ids.OrderBy(id => id, StringComparer.Ordinal).ToArray();
        }
        catch (Exception ex)
        {
            gaps.Add($"research unlocks unavailable for {node.Id.Value}: {ex.GetType().Name}");
            unlocks = Array.Empty<string>();
        }

        return new
        {
            id = node.Id.Value,
            name = chinese[node.Strings.Name.Id].FirstOrDefault() ?? node.Strings.Name.TranslatedString,
            grid = new[] { node.GridPosition.X, node.GridPosition.Y },
            obsolete = node.IsObsolete,
            parents = node.Parents.Select(parent => parent.Id.Value).OrderBy(id => id, StringComparer.Ordinal).ToArray(),
            any_parent = node.AnyParentCanUnlock,
            initial = node.IsUnlockedFromStart,
            unlock_names = unlocks.Where(id => chinese.Contains(id + "__name"))
                .ToDictionary(id => id, id => chinese[id + "__name"].First(), StringComparer.Ordinal),
            unlocks = unlocks.ToArray()
        };
    }

    private static int ValidateGenerated(ConfigSerializationContext context, TileSurfacesSlimIdManager surfaces,
        LoadedVersions versions, string input, string output)
    {
        using var document = JsonDocument.Parse(File.ReadAllText(input));
        if (document.RootElement.ValueKind != JsonValueKind.Object)
            throw new InvalidDataException($"验证输入必须是 JSON 对象: {input}");

        var results = new List<object>();
        var failures = 0;
        foreach (var pair in document.RootElement.EnumerateObject())
        {
            var code = pair.Value.ValueKind == JsonValueKind.String ? pair.Value.GetString() : null;
            var result = ValidateBlueprint(context, surfaces, versions, pair.Name, code);
            if (!result.Ok)
                failures++;
            Console.WriteLine($"{result.Key} ok={result.Ok} GameParse={result.GameParse} VersionMatch={result.VersionMatch} SummaryExtracted={result.SummaryExtracted} Items={result.ItemCount} Errors={result.Errors.Count}");
            results.Add(result.ToReport());
        }

        WriteNewJson(output, results);
        Console.WriteLine($"验证 {results.Count - failures}/{results.Count} OK，报告写入 {output}");
        return failures == 0 ? 0 : 1;
    }

    private static ValidationResult ValidateBlueprint(ConfigSerializationContext context, TileSurfacesSlimIdManager surfaces,
        LoadedVersions versions, string key, string? code)
    {
        var result = new ValidationResult(key);
        if (string.IsNullOrWhiteSpace(code))
        {
            result.Errors.Add("验证输入必须是非空蓝图码字符串");
            return result;
        }

        IBlueprintItem item;
        try
        {
            result.GameParse = BlueprintsLibrary.TryParseFromString(code, context, out var error, out item, out var libraryVersion);
            result.LibraryVersion = libraryVersion;
            if (!result.GameParse)
            {
                result.Errors.Add(string.IsNullOrWhiteSpace(error) ? "蓝图解析失败" : error);
                return result;
            }
        }
        catch (Exception ex)
        {
            result.Errors.Add($"蓝图解析异常: {ex.GetType().Name}: {ex.Message}");
            return result;
        }

        if (item is not IBlueprint blueprint)
        {
            result.SummaryExtracted = false;
            result.Errors.Add($"无法提取单张蓝图摘要: {item?.GetType().FullName}");
            return result;
        }

        result.GameVersion = blueprint.GameVersion;
        result.CreatedInSaveVersion = blueprint.CreatedInSaveVersion;
        if (versions.Game is not null && !string.Equals(result.GameVersion, versions.Game, StringComparison.Ordinal))
            result.Errors.Add($"游戏版本不匹配: blueprint={result.GameVersion}, current={versions.Game}");
        if (versions.Save.HasValue && result.CreatedInSaveVersion != versions.Save)
            result.Errors.Add($"存档版本不匹配: blueprint={result.CreatedInSaveVersion}, current={versions.Save}");
        if (versions.Library.HasValue && result.LibraryVersion != versions.Library)
            result.Errors.Add($"蓝图库版本不匹配: blueprint={result.LibraryVersion}, current={versions.Library}");
        if (result.Errors.Count > 0)
            result.VersionMatch = false;
        else if (versions.Gaps.Count == 0)
            result.VersionMatch = true;
        result.Errors.AddRange(versions.Gaps);

        var versionErrorCount = result.Errors.Count;
        foreach (var rect in blueprint.Surfaces)
        {
            var data = rect.SurfaceData;
            if (!surfaces.TryResolve(data.SurfaceSlimId, out var proto))
            {
                result.Errors.Add($"地表原型未解析: {data.SurfaceSlimId.Value}");
                continue;
            }
            result.Surfaces.Add(new
            {
                id = proto.Id.Value, x = rect.Position.X, y = rect.Position.Y,
                width = rect.Width, length = rect.Height, ramp = data.IsRamp,
                automatic = data.IsAutoPlaced, raw = data.RawValue
            });
        }
        var items = blueprint.Items;
        result.ItemCount = items.Length;
        for (var i = 0; i < items.Length; i++)
        {
            var config = items[i];
            var label = $"实体[{i}]";
            try
            {
                if (!config.Prototype.HasValue)
                    throw new InvalidDataException("公开 API 未解析出原型");
                var proto = config.Prototype.Value;
                label += $" {proto.Id.Value}";
                result.Prototypes.Add(ExportBlueprintEntity(config, proto, label, result.Warnings));
            }
            catch (Exception ex)
            {
                result.Errors.Add($"{label} 摘要提取失败: {ex.GetType().Name}: {ex.Message}");
            }
        }
        result.SummaryExtracted = result.Errors.Count == versionErrorCount;
        return result;
    }

    private static object ExportBlueprintEntity(EntityConfigData item, Proto proto, string label, List<string> warnings)
    {
        var transform = item.Transform;
        var trajectory = item.Trajectory;
        if (proto is TransportProto && !trajectory.HasValue)
            throw new InvalidDataException("运输原型缺少公开 Trajectory");
        if (!transform.HasValue && !trajectory.HasValue)
            throw new InvalidDataException("实体缺少公开 Transform 和 Trajectory");

        // Recipes 会过滤锁定项。离线摘要需要读取蓝图记录中可解析的配方。
        var recipeData = item.GetRecipesIncludingLocked();
        var recipes = recipeData?.ToArray().Select(recipe => recipe.Id.Value).ToArray();
        if (proto is MachineProto && recipes is not { Length: > 0 })
        {
            recipes = null;
            warnings.Add($"{label} 未取得配方 ID");
        }

        var stored = item.GetString("StorageStoredProduct");
        // GetCropSchedule 会过滤当前未解锁的作物。离线读回按记录验证，进度约束由规划端核对。
        var crops = proto is FarmProto
            ? item.GetOptionProtoArray<CropProto>("CropSchedule", unlockedOnly: false)?.ToArray()
                .Select(c => c.HasValue ? c.Value.Id.Value : null).ToArray()
            : null;
        return new
        {
            id = proto.Id.Value,
            storedProduct = stored.HasValue ? stored.Value : null,
            storageSettings = stored.HasValue ? new
            {
                importPriority = item.GetInt("StorageImportPriority"),
                exportPriority = item.GetInt("StorageExportPriority"),
                importUntil = item.GetPercent("StorageImportUntilPercent")?.RawValue,
                exportFrom = item.GetPercent("StorageExportFromPercent")?.RawValue,
                transportFrom = item.GetPercent("StorageTransportFromPercent")?.RawValue,
                transportUntil = item.GetPercent("StorageTransportUntilPercent")?.RawValue,
                inputDisabled = item.IsLogisticsInputDisabled,
                outputDisabled = item.IsLogisticsOutputDisabled,
                allowNonAssignedOutput = item.AllowNonAssignedOutput,
            } : null,
            originalId = item.OriginalEntityId?.Value,
            transform = transform.HasValue ? ExportTransform(transform.Value) : null,
            recipes,
            cropSchedule = crops,
            pillars = item.Pillars?.ToArray().Select(pt => new { x = pt.X, y = pt.Y }).ToArray(),
            transport = trajectory.HasValue ? ExportTrajectory(trajectory.Value) : null
        };
    }

    private static object ExportTransform(TileTransform transform) => new
    {
        x = transform.Position.X,
        y = transform.Position.Y,
        z = transform.Position.Z,
        rotation = transform.Rotation.AngleIndex,
        reflected = transform.IsReflected
    };

    private static object ExportTrajectory(TransportTrajectory trajectory) => new
    {
        // 按原版默认参数重建曲线。支承、相交和原型是否允许升降还需分别核对。
        pivotsAccepted = TransportTrajectory.TryCreateFromPivots(trajectory.TransportProto, trajectory.Pivots,
            trajectory.StartDirection, trajectory.EndDirection, out _, out _),
        supportTiles = trajectory.TilesSupportInfo.ToArray().Select(tile => new
        {
            x = tile.Position.X,
            y = tile.Position.Y,
            z = tile.Position.Z,
            occupiedTileIndex = tile.OccupiedTileIndex,
            attachment = tile.PillarAttachmentType.ToString()
        }).ToArray(),
        pivots = trajectory.Pivots.ToArray().Select(pivot => new { x = pivot.X, y = pivot.Y, z = pivot.Z }).ToArray(),
        startDirection = new { x = trajectory.StartDirection.X, y = trajectory.StartDirection.Y, z = trajectory.StartDirection.Z },
        endDirection = new { x = trajectory.EndDirection.X, y = trajectory.EndDirection.Y, z = trajectory.EndDirection.Z },
        occupiedTiles = trajectory.OccupiedTiles.ToArray().Select(tile => new
        {
            x = tile.Position.X,
            y = tile.Position.Y,
            from = tile.FromRaw,
            verticalSize = tile.VerticalSizeRaw
        }).ToArray()
    };

    private static void WriteNewJson<T>(string path, T value, bool indent = true)
    {
        var outputPath = Path.GetFullPath(path);
        var parent = Directory.CreateDirectory(Path.GetDirectoryName(outputPath)!);
        var temporaryPath = Path.Combine(parent.FullName, $".coi-sdk-{Guid.NewGuid():N}.tmp");
        var temporary = new FileStream(temporaryPath, FileMode.CreateNew, FileAccess.Write);
        try
        {
            using (temporary)
                JsonSerializer.Serialize(temporary, value, new JsonSerializerOptions { WriteIndented = indent });
            File.Move(temporaryPath, outputPath, overwrite: false);
        }
        catch
        {
            File.Delete(temporaryPath);
            throw;
        }
    }

    private static string? ReadPublicStatic(Type type, string field, List<string> gaps, string label)
    {
        var value = type.GetField(field, BindingFlags.Public | BindingFlags.Static)?.GetValue(null)?.ToString();
        if (string.IsNullOrEmpty(value)) gaps.Add($"{label} unavailable");
        return value;
    }

    private static int? ReadPublicStaticInt(Type type, string field, List<string> gaps, string label)
    {
        var value = type.GetField(field, BindingFlags.Public | BindingFlags.Static)?.GetValue(null);
        if (value is null)
        {
            gaps.Add($"{label} unavailable");
            return null;
        }
        try { return Convert.ToInt32(value); }
        catch
        {
            gaps.Add($"{label} is not an integer");
            return null;
        }
    }

    private static string ReadSteamBuild(string manifest)
    {
        var text = File.ReadAllText(manifest);
        var match = Regex.Match(text, "\\\"buildid\\\"\\s+\\\"(?<id>[^\\\"]+)\\\"", RegexOptions.CultureInvariant);
        return match.Success ? match.Groups["id"].Value : throw new InvalidDataException("Steam manifest 缺少 buildid");
    }

    private static void ValidateInputs(Options options)
    {
        foreach (var file in new[] { "Mafi.dll", "Mafi.Core.dll", "Mafi.Base.dll", "Mafi.xml", "Mafi.Core.xml" })
            if (!File.Exists(Path.Combine(options.Managed, file))) throw new FileNotFoundException($"Managed 目录缺少 {file}");
        if (!File.Exists(options.Manifest)) throw new FileNotFoundException("Steam manifest 不存在", options.Manifest);
        if (!File.Exists(options.ValTest)) throw new FileNotFoundException("ValTest.dll 不存在", options.ValTest);
        if (options.ValidateInput is not null && !File.Exists(options.ValidateInput)) throw new FileNotFoundException("验证输入不存在", options.ValidateInput);
        var output = options.ValidateOutput ?? options.Output;
        if (Directory.Exists(output))
            throw new IOException($"输出路径为目录: {output}");
        if (options.ValidateOutput is not null && File.Exists(output))
            throw new IOException($"验证输出已存在: {output}");
    }

    private static Options ParseOptions(string[] args)
    {
        string? managed = null, install = null, manifest = null, valTest = null, output = null, validateInput = null, validateOutput = null;
        var catalog = false;
        string? includeSeries = null;
        for (var i = 0; i < args.Length; i++)
        {
            var key = args[i];
            if (key is "--help" or "-h") { PrintHelp(); Environment.Exit(0); }
            if (i + 1 >= args.Length) throw new ArgumentException($"缺少参数值: {key}");
            var value = args[++i];
            switch (key)
            {
                case "--managed": managed = value; break;
                case "--install": install = value; break;
                case "--manifest": manifest = value; break;
                case "--valtest": valTest = value; break;
                case "--output": output = value; break;
                case "--include-series": includeSeries = value; break;
                case "--catalog":
                case "--validate":
                    if (validateInput is not null) throw new ArgumentException("只能指定一种蓝图输入");
                    catalog = key == "--catalog";
                    validateInput = value;
                    break;
                case "--validate-output": validateOutput = value; break;
                default: throw new ArgumentException($"未知参数: {key}");
            }
        }
        if (managed is null || install is null || manifest is null || valTest is null || output is null)
            throw new ArgumentException("必须提供 --managed --install --manifest --valtest --output");
        if ((validateInput is null) != (validateOutput is null))
            throw new ArgumentException("--validate 或 --catalog 需要配合 --validate-output");
        if (includeSeries is not null && (!catalog || !Regex.IsMatch(includeSeries, @"^[0-9]+\.[0-9]+\.[0-9]+$")))
            throw new ArgumentException("--include-series 仅用于 --catalog，需指定三段版本号");
        return new Options(managed, install, manifest, valTest, output, validateInput, validateOutput, catalog, includeSeries);
    }

    private static void PrintHelp() => Console.WriteLine("用法: CoI.Sdk --managed DIR --install DIR --manifest FILE --valtest DLL --output FILE [(--validate|--catalog) JSON --validate-output JSON] [--include-series 0.8.8]");
}
