using System.Reflection;
using System.Collections;
using System.Runtime.CompilerServices;
using System.Runtime.Loader;
using System.Text.Json;
using System.Text.RegularExpressions;
using BpForge.Game;
using Mafi;
using Mafi.Core;
using Mafi.Core.Entities;
using Mafi.Core.Entities.Static.Layout;
using Mafi.Core.Entities.Blueprints;
using Mafi.Core.Terrain;
using Mafi.Core.Terrain.Surfaces;
using Mafi.Core.Factory.Machines;
using Mafi.Core.Factory.Transports;
using Mafi.Core.Prototypes;
using Mafi.Core.Research;

internal static class Program
{
    private sealed record Options(string Managed, string Install, string Manifest, string ValTest, string Output, string? ValidateInput, string? ValidateOutput);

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
            Console.Error.WriteLine($"导出失败: {ex}");
            return 1;
        }
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    private static int Run(Options options)
    {
        var db = GameLoader.LoadProtos();
        if (options.ValidateInput is not null)
        {
            var context = new ConfigSerializationContext(
                db,
                new TileSurfaceDecalsSlimIdManager(db),
                new TileSurfacesSlimIdManager(db));
            return ValidateGenerated(context, options.ValidateInput, options.ValidateOutput!);
        }

        var manifestBuild = ReadSteamBuild(options.Manifest);
        var gaps = new List<string>();
        var gameVersion = ReadPublicStatic(typeof(GameVersion), "FULL_VERSION", gaps, "Mafi.GameVersion.FULL_VERSION");
        var saveVersion = ReadPublicStaticInt(typeof(SaveVersion), "CURRENT_SAVE_VERSION", gaps, "Mafi.SaveVersion.CURRENT_SAVE_VERSION");
        var libraryVersion = ReadPublicStaticInt(typeof(BlueprintsLibrary), "LATEST_VERSION", gaps, "Mafi.Core.Entities.Blueprints.BlueprintsLibrary.LATEST_VERSION");

        if (File.Exists(options.Output))
        {
            var checkPath = Path.Combine(Path.GetTempPath(), $"coi-sdk-check-{Environment.ProcessId}.json");
            var existing = JsonDocument.Parse(File.ReadAllText(options.Output)).RootElement;
            var existingGameVersion = existing.TryGetProperty("game_version", out var game) ? game.GetString() : null;
            var existingBuild = existing.TryGetProperty("steam_build", out var build) ? build.GetString() : null;
            var check = new
            {
                output = options.Output,
                game_version = new { expected = gameVersion, actual = existingGameVersion, matches = gameVersion == existingGameVersion },
                steam_build = new { expected = manifestBuild, actual = existingBuild, matches = manifestBuild == existingBuild },
                valid = gameVersion == existingGameVersion && manifestBuild == existingBuild
            };
            File.WriteAllText(checkPath, JsonSerializer.Serialize(check, new JsonSerializerOptions { WriteIndented = true }));
            Console.WriteLine($"目标已存在，版本核对写入 {checkPath}");
            return check.valid ? 0 : 1;
        }

        var document = new
        {
            schema = 1,
            game_version = gameVersion,
            steam_build = manifestBuild,
            save_version = saveVersion,
            library_version = libraryVersion,
            machines = db.All<MachineProto>()
                .OrderBy(p => p.Id.Value, StringComparer.Ordinal)
                .ToDictionary(p => p.Id.Value, ExportMachine, StringComparer.Ordinal),
            transports = db.All<TransportProto>()
                .OrderBy(p => p.Id.Value, StringComparer.Ordinal)
                .ToDictionary(p => p.Id.Value, p => p.ThroughputPer60.Value, StringComparer.Ordinal),
            research = db.All<ResearchNodeProto>()
                .OrderBy(p => p.Id.Value, StringComparer.Ordinal)
                .Select(p => ExportResearch(p, gaps))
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
                version = "Mafi.GameVersion.FULL_VERSION, Mafi.SaveVersion.CURRENT_SAVE_VERSION, and BlueprintsLibrary.LATEST_VERSION read from the loaded public assemblies",
                steam_build = "appmanifest_1594320.acf buildid",
                machines = "ProtosDb.All<MachineProto>, MachineRecipeBinding, and LayoutEntityProto public members",
                transports = "ProtosDb.All<TransportProto>.ThroughputPer60",
                research = "ResearchNodeProto parents, initial flags, and IProtoUnlock.UnlockedProtos"
            },
            gaps = gaps.Distinct(StringComparer.Ordinal).ToArray()
        };

        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(options.Output))!);
        using var output = File.Create(options.Output);
        JsonSerializer.Serialize(output, document, new JsonSerializerOptions { WriteIndented = true });
        Console.WriteLine($"已导出 {options.Output}");
        Console.WriteLine($"machines={document.machines.Count} transports={document.transports.Count} research={document.research.Length} build={manifestBuild}");
        return 0;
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
                outputs = outputs.ToDictionary(p => p.Key, p => (object)p.Value.ToArray(), StringComparer.Ordinal)
            };
        }

        return new
        {
            rotations = ExportGeometry(machine),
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

    private static object[] ExportGeometry(LayoutEntityProto proto)
    {
        var result = new object[4];
        for (var rotation = 0; rotation < 4; rotation++)
        {
            var transform = new TileTransform(new Tile3i(0, 0, 0), new Rotation90(rotation), false);
            var tiles = proto.Layout.GetOccupiedTilesRelative(transform)
                .Where(tile => tile.VerticalSizeRaw > 0)
                .ToArray();
            result[rotation] = new
            {
                rot = rotation,
                l = tiles.Min(tile => tile.RelativeX),
                r = tiles.Max(tile => tile.RelativeX),
                b = tiles.Min(tile => tile.RelativeY),
                t = tiles.Max(tile => tile.RelativeY),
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

    private static object ExportResearch(ResearchNodeProto node, List<string> gaps)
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
            parents = node.Parents.Select(parent => parent.Id.Value).OrderBy(id => id, StringComparer.Ordinal).ToArray(),
            any_parent = node.AnyParentCanUnlock,
            initial = node.IsUnlockedFromStart,
            unlocks = unlocks.ToArray()
        };
    }

    private static int ValidateGenerated(ConfigSerializationContext context, string input, string output)
    {
        if (File.Exists(output))
            throw new IOException($"验证输出已存在，拒绝覆盖: {output}");
        var values = JsonSerializer.Deserialize<Dictionary<string, string>>(File.ReadAllText(input))
            ?? throw new InvalidDataException("验证输入不是 JSON 对象");
        var results = new List<object>();
        var failures = 0;
        foreach (var pair in values)
        {
            try
            {
                if (!BlueprintsLibrary.TryParseFromString(pair.Value, context, out string error, out IBlueprintItem item, out int libraryVersion))
                {
                    failures++;
                    var errors = new[] { string.IsNullOrWhiteSpace(error) ? "蓝图解析失败" : error };
                    Console.WriteLine($"{pair.Key} ok=false GameParse=false Items=0 Errors=1");
                    results.Add(new { key = pair.Key, ok = false, GameParse = false, Items = 0, libVersion = libraryVersion, Errors = errors, Warnings = Array.Empty<string>() });
                    continue;
                }
                if (item is not IBlueprint blueprint)
                    throw new InvalidDataException($"解析结果不是 IBlueprint: {item.GetType().FullName}");

                var summary = ExportBlueprintSummary(blueprint);
                var errorsForVersion = new List<string>();
                var currentGameVersion = ReadPublicStatic(typeof(GameVersion), "FULL_VERSION", errorsForVersion, "Mafi.GameVersion.FULL_VERSION");
                if (!string.Equals(summary.GameVersion, currentGameVersion, StringComparison.Ordinal))
                    errorsForVersion.Add($"游戏版本不匹配: blueprint={summary.GameVersion}, current={currentGameVersion}");
                var currentSaveVersion = ReadPublicStaticInt(typeof(SaveVersion), "CURRENT_SAVE_VERSION", errorsForVersion, "Mafi.SaveVersion.CURRENT_SAVE_VERSION");
                if (currentSaveVersion.HasValue && summary.CreatedInSaveVersion != currentSaveVersion.Value)
                    errorsForVersion.Add($"存档版本不匹配: blueprint={summary.CreatedInSaveVersion}, current={currentSaveVersion.Value}");
                var currentLibraryVersion = ReadPublicStaticInt(typeof(BlueprintsLibrary), "LATEST_VERSION", errorsForVersion, "Mafi.Core.Entities.Blueprints.BlueprintsLibrary.LATEST_VERSION");
                if (currentLibraryVersion.HasValue && libraryVersion != currentLibraryVersion.Value)
                    errorsForVersion.Add($"蓝图库版本不匹配: blueprint={libraryVersion}, current={currentLibraryVersion.Value}");
                var ok = errorsForVersion.Count == 0;
                if (!ok) failures++;
                Console.WriteLine($"{pair.Key} ok={ok} GameParse=true Items={summary.Items.Length} Errors={errorsForVersion.Count}");
                results.Add(new { key = pair.Key, ok, GameParse = true, Items = summary.Items.Length, libVersion = libraryVersion, gameVersion = summary.GameVersion, createdInSaveVersion = summary.CreatedInSaveVersion, prototypes = summary.Items, Errors = errorsForVersion.ToArray(), Warnings = Array.Empty<string>() });
            }
            catch (Exception ex)
            {
                failures++;
                var errors = new[] { $"验证异常: {ex.GetType().Name}: {ex.Message}" };
                Console.WriteLine($"{pair.Key} ok=false GameParse=false Items=0 Errors=1");
                results.Add(new { key = pair.Key, ok = false, GameParse = false, Items = 0, Errors = errors, Warnings = Array.Empty<string>() });
            }
        }
        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(output))!);
        File.WriteAllText(output, JsonSerializer.Serialize(results, new JsonSerializerOptions { WriteIndented = true }));
        Console.WriteLine($"验证 {values.Count - failures}/{values.Count} OK");
        return failures == 0 ? 0 : 1;
    }

    private sealed record BlueprintSummary(string GameVersion, int CreatedInSaveVersion, object[] Items);

    private static BlueprintSummary ExportBlueprintSummary(IBlueprint blueprint)
    {
        var items = blueprint.Items.Select(item =>
        {
            var proto = item.Prototype.Value;
            if (!item.Transform.HasValue)
                throw new InvalidDataException($"原型缺少公开 transform: {proto.Id.Value}");
            var transform = item.Transform.Value;
            var recipeData = item.Recipes ?? item.GetRecipesIncludingLocked();
            var recipes = recipeData.HasValue ? recipeData.Value.ToArray().Select(recipe => recipe.Id.Value).ToArray() : Array.Empty<string>();
            object? transport = null;
            if (item.Trajectory.HasValue)
            {
                var trajectory = item.Trajectory.Value;
                transport = new
                {
                    pivots = trajectory.Pivots.ToArray(),
                    startDirection = trajectory.StartDirection.ToString(),
                    endDirection = trajectory.EndDirection.ToString(),
                    occupiedTiles = trajectory.OccupiedTiles.ToArray().Select(tile => new { x = tile.Position.X, y = tile.Position.Y, from = tile.FromRaw, verticalSize = tile.VerticalSizeRaw }).ToArray()
                };
            }
            return new
            {
                id = proto.Id.Value,
                originalId = item.OriginalEntityId,
                transform = new { x = transform.Position.X, y = transform.Position.Y, z = transform.Position.Z, rotation = transform.Rotation.AngleIndex, reflected = transform.IsReflected },
                recipes,
                transport
            };
        }).Cast<object>().ToArray();
        return new BlueprintSummary(blueprint.GameVersion.ToString(), blueprint.CreatedInSaveVersion, items);
    }

    private static object? ReadReportValue(object report, string property)
        => report.GetType().GetProperty(property)?.GetValue(report);

    private static List<string> ReadReportStrings(object report, string property)
    {
        var value = ReadReportValue(report, property) as IEnumerable;
        return value?.Cast<object>().Select(item => item?.ToString() ?? string.Empty).ToList() ?? new List<string>();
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
    }

    private static Options ParseOptions(string[] args)
    {
        string? managed = null, install = null, manifest = null, valTest = null, output = null, validateInput = null, validateOutput = null;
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
                case "--validate": validateInput = value; break;
                case "--validate-output": validateOutput = value; break;
                default: throw new ArgumentException($"未知参数: {key}");
            }
        }
        if (managed is null || install is null || manifest is null || valTest is null || output is null)
            throw new ArgumentException("必须提供 --managed --install --manifest --valtest --output");
        if (validateInput is not null && validateOutput is null)
            throw new ArgumentException("使用 --validate 时必须提供 --validate-output");
        return new Options(managed, install, manifest, valTest, output, validateInput, validateOutput);
    }

    private static void PrintHelp() => Console.WriteLine("用法: CoI.Sdk --managed DIR --install DIR --manifest FILE --valtest DLL --output FILE [--validate JSON --validate-output JSON]");
}
