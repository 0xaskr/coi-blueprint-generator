import base64
from dataclasses import replace
import gzip
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import unittest

from coi_blueprint import dense
from coi_blueprint.blueprint import Blueprint
from coi_blueprint.blueprint_code import ConcreteSurface, encode_blueprint
from coi_blueprint.elevation import belt_profile, ramp
from coi_blueprint.game_data import load_rule_package
from coi_blueprint.native import build_network, layout_production
from coi_blueprint.production import PlanningRequest
from coi_blueprint.layout import _best_layout, generate_from_dict, generate_request
from coi_blueprint.library import LibraryBlueprint
from tests.blueprint_config import legacy_storage_payload, translated
from tools.compare_layouts import comparison_request


def _point(value):
    return value["x"], value["y"], value["z"]


if os.environ.get("COI_SDK_INTEGRATION") == "1":
    class OfflineRoundtripTests(unittest.TestCase):
        def setUp(self):
            snapshot = load_rule_package().prototype_snapshot
            self.assertIsNotNone(snapshot, "离线读回需要匹配本机安装的原型快照")
            manifest = os.environ.get("COI_MANIFEST")
            self.assertTrue(manifest, "请设置 COI_MANIFEST 指向本机 Steam manifest")
            build = re.search(r'"buildid"\s*"([0-9]+)"', Path(manifest).read_text(encoding="utf-8"))
            self.assertIsNotNone(build, "Steam manifest 缺少 buildid")
            self.assertEqual(build[1], snapshot["steam_build"], "原型快照与本机 Steam 构建不一致")
            self.assertTrue(snapshot.get("mini_zips"), "需重新导出含 MiniZip 及端口属性的原型快照")
            self.layouts = snapshot["machines"] | {p["id"]: p for p in snapshot["mini_zips"].values()}

            self.layouts.update(snapshot.get("storages", {}))
            self.layouts.update(snapshot.get("lifts", {}))
            self.layouts.update(snapshot.get("balancers", {}))
            self.snapshot = snapshot

        def read_codes(self, codes):
            snapshot = self.snapshot
            root = Path(__file__).resolve().parents[1]
            with TemporaryDirectory(prefix="coi-roundtrip-") as directory:
                codes_path = Path(directory) / "codes.json"
                report_path = Path(directory) / "report.json"
                codes_path.write_text(json.dumps(codes), encoding="utf-8")
                process = subprocess.run(
                    ["bash", "tools/run_coi_sdk.sh", "--validate", str(codes_path),
                     "--validate-output", str(report_path)],
                    cwd=root, capture_output=True, text=True,
                )
                report = report_path.read_text(encoding="utf-8") if report_path.is_file() else ""
                diagnostics = "\n".join((process.stdout, process.stderr, report))
                self.assertEqual(process.returncode, 0, diagnostics)
                self.assertTrue(report, diagnostics)
                summaries = json.loads(report)

            self.assertCountEqual([summary["key"] for summary in summaries], codes)
            for summary in summaries:
                name = summary["key"]
                with self.subTest(case=name):
                    for key in ("ok", "GameParse", "VersionMatch", "SummaryExtracted"):
                        self.assertIs(summary[key], True, summary)
                    self.assertEqual(summary["gameVersion"], snapshot["game_version"])
                    self.assertEqual(summary["createdInSaveVersion"], snapshot["save_version"])
                    self.assertEqual(summary["libVersion"], snapshot["library_version"])
                    items = [p for p in summary["prototypes"] if not p["transport"]]
                    lines = [p for p in summary["prototypes"] if p["transport"]]
                    x, y, w, h = self.read_bounds(items, lines)
                    self.assertCountEqual(summary["surfaces"], [
                        dict(id="DefaultConcrete_TerrainSurface", x=x-1+dx, y=y-1+dy, raw=4,
                             width=min(255, w+2-dx), length=min(255, h+2-dy), ramp=False, automatic=False)
                        for dy in range(0, h+2, 255) for dx in range(0, w+2, 255)
                    ])

            return summaries

        @unittest.skipUnless(dense.BINARY.is_file(), "需要本机共仓搜索器")
        def test_fixed_generators_and_rainfed_crop_schedule(self):
            from tests.test_buffers import progress_with_prerequisites

            base = ("ResearchCrudeOilDistillation", "ResearchUndergroundWater", "ResearchPipeTransportsT2",
                    "ResearchTransportsLifts", "ResearchTransportsBalancing", "ResearchConveyorBelts")
            agri = ("ResearchConcreteAdvanced", "ResearchOrganicFertilizer", "ResearchBiofuel", "ResearchWheatCrop")
            codes, blueprints, goals = {}, {}, {}
            for name, targets, supply, extra in (
                ("power", {"Product_Virtual_Electricity": 10, "Product_Diesel": 10}, {}, ()),
                ("large", {"Product_Virtual_Electricity": 5000}, {"Product_Diesel": 18},
                 ("ResearchDieselGeneratorLarge",)),
                ("dirt", {"Product_Dirt": 10}, {}, agri),
            ):
                result = generate_from_dict(dict(game_data=True, targets=targets, external_supply=supply,
                                                 progress=progress_with_prerequisites(*base, *extra),
                                                 layout_iterations=30_000))
                self.assertTrue(result["blueprint_code"], result["blueprint_code_diagnostics"])
                codes[name], blueprints[name], goals[name] = result["blueprint_code"], result["blueprint"], targets
                rows = {r["recipe_id"]: r for r in result["plan"]["recipe_runs"]}
                for product, target in targets.items():
                    self.assertAlmostEqual(result["plan"]["net_outputs"][product], target)
                if name == "power":
                    self.assertTrue({"CrudeOilRefiningT1", "CrudeOilRefiningT2", "SteamGenerationCoal"} <= rows.keys())
                    self.assertAlmostEqual(rows["DieselGenerator"]["input_rates"]["Product_Diesel"], 3*10/800)
                elif name == "large":
                    self.assertEqual(rows["DieselGeneratorT2"]["machine_count"], 1)
                    self.assertEqual(result["plan"]["external_inputs"], supply)
                    self.assertEqual(rows["DieselGeneratorT2"]["output_rates"]["Product_Exhaust"], 24)
                else:
                    self.assertEqual(rows["Crop_Wheat"]["machine_count"], 7)
                    self.assertEqual(rows["WheatDigestion"]["machine_count"], 5)
                    self.assertTrue(any("降雨" in d for d in result["plan"]["diagnostics"]))
                    self.assertEqual({e["metadata"]["stored_product"] for e in blueprints[name]["entities"]
                                      if "stored_product" in e["metadata"]},
                                     {"Product_Dirt", "Product_Rock", "Product_FuelGas"})
                    line, = [c for c in blueprints[name]["connections"] if c["target_entity"] == "RockCrushing@Crusher"]
                    self.assertEqual([p[2] for p in line["path"]], [2, 2])
            self.check_layouts(codes, blueprints, goals)

        def test_layouts_with_installed_blueprint_parser(self):
            snapshot = self.snapshot
            kiln = ("RotaryKiln", "CementProduction")
            pump = ("LandWaterPump", "LandWaterPumping")
            cell = ("ElectrolyzerT2", "WaterElectrolysis")
            water = ("Product_Water", "PipeT3")
            gravel = ("Product_Gravel", "LooseMaterialConveyorT2")
            splitter = (snapshot["mini_zips"]["LooseMaterialConveyor"]["id"],)
            # 参数、设备、逻辑连接、包围盒面积、实际运输实体数。相邻直连不写运输实体。
            cases = {
                "cement": ({
                    "targets": {"Product_Cement": 3},
                    "external_supply": {"Product_Limestone": 9, "Product_Coal": 1.5},
                }, [kiln], [], 56, 0),
                "hydrogen": ({
                    "targets": {"Product_Hydrogen": 1},
                    "locked_recipes": {"Product_Hydrogen": "WaterElectrolysis@ElectrolyzerT2"},
                }, [pump, cell], [water], 72, 0),
                "rotated_kilns": ({
                    # 地块比未旋转的窑窄，三台均需旋转。
                    "rectangle": {"width": 12, "length": 16, "height": 1},
                    "targets": {"Product_Cement": 9},
                    "external_supply": {"Product_Limestone": 27, "Product_Coal": 4.5},
                }, [kiln] * 3, [], 168, 0),
                "hydrogen_kiln": ({
                    "targets": {"Product_Cement": 6},
                    "external_supply": {"Product_Limestone": 18},
                    "locked_recipes": {
                        "Product_Cement": "CementProductionHydrogen",
                        "Product_Hydrogen": "WaterElectrolysis@ElectrolyzerT2",
                    },
                }, [pump, cell, ("RotaryKilnGas", "CementProductionHydrogen")],
                    [water, ("Product_Hydrogen", "PipeT3")], 144, 2),
                "bread": ({
                    "targets": {"Product_Bread": 24},
                    "external_supply": {"Product_Wheat": 16},
                }, [pump, ("FoodMill", "WheatMilling"), ("BakingUnit", "BreadProduction")],
                    [water, ("Product_Flour", "FlatConveyorT3")], 126, 2),
                "wood_steam": ({
                    "targets": {"Product_SteamHi": 24},
                    "external_supply": {"Product_Wood": 24},
                    "locked_recipes": {"Product_SteamHi": "SteamGenerationWood"},
                }, [pump, ("Shredder", "ShreddingWood"), ("BoilerCoal", "SteamGenerationWood")],
                    [water, ("Product_Woodchips", "LooseMaterialConveyorT3")], 78, 2),
                "sand": ({
                    "layout_iterations": 2500,
                    "targets": {"Product_ManufacturedSand": 144},
                    "external_supply": {"Product_Rock": 144},
                    "locked_recipes": {
                        "Product_Gravel": "RockCrushing@CrusherLarge",
                        "Product_ManufacturedSand": "GravelCrushing@CrusherLarge",
                    },
                    "preferences": {"transport_tier": 2},
                }, [("CrusherLarge", "RockCrushing"), splitter, splitter] + [("CrusherLarge", "GravelCrushing")] * 3,
                    [gravel] * 5, 496, 2),
            }
            cases["mirrored_kiln"] = cases["cement"]
            if dense.BINARY.is_file():
                # 并行换根多找到一处直连。两种路径都要用原版读回，校验独立实体数。
                options, machines, transports, area, _ = cases["sand"]
                cases["sand_accelerated"] = (dict(options, layout_iterations=10_000), machines, transports, area, 1)
            codes, blueprints = {}, {}
            for name, (options, _, _, area, _) in cases.items():
                data = {"game_data": True, **options, "preferences": {**options.get("preferences", {}), "buffer_io": False}}
                request = comparison_request(data)
                result = generate_request(request)
                self.assertTrue(result["report"] and result["report"]["valid"], (name, result["report"]))
                self.assertIsInstance(result["blueprint_code"], str, (name, result["blueprint_code_diagnostics"]))
                self.assertEqual(result["footprint"]["area"], area, name)
                if "rectangle" not in options:
                    self.assertEqual(result["blueprint"]["width"] * result["blueprint"]["length"], area, name)
                self.assertEqual(result["blueprint"]["metadata"]["search"]["area_proven"],
                                 name not in ("sand", "sand_accelerated"), name)
                if name == "mirrored_kiln":
                    # 主动选中快照里真实的镜像，以免搜索平分时总选中非镜像。
                    bp = Blueprint.from_dict(result["blueprint"])
                    plan = layout_production(request, shared=False)
                    network = build_network(request, plan, bp.entities, snapshot, shared=False)
                    original, = bp.entities
                    bp.entities = [next(m for m in network.reflections[original.id] if m.rotation == original.rotation)]
                    result["blueprint_code"] = encode_blueprint(bp, request).code
                    result["blueprint"] = bp.to_dict()
                codes[name] = result["blueprint_code"]
                blueprints[name] = result["blueprint"]

            for summary in self.read_codes(codes):
                name = summary["key"]
                with self.subTest(case=name):
                    blueprint = blueprints[name]
                    _, machines, transports, area, n_lines = cases[name]
                    self.assertEqual(summary["Items"], len(machines) + n_lines)
                    items = [item for item in summary["prototypes"] if item["transport"] is None]
                    lines = [item for item in summary["prototypes"] if item["transport"] is not None]
                    self.assertEqual(len(lines), n_lines)
                    self.assertCountEqual([(item["id"], *(item["recipes"] or ())) for item in items], machines)
                    self.assertCountEqual([(line["material"], line["transport"])
                                           for line in blueprint["connections"]], transports)
                    if name == "rotated_kilns":
                        for item in items:
                            self.assertIn(item["transform"]["rotation"], (1, 3))
                    devices = self.match_devices(blueprint, items, snapshot)
                    if name in ("sand", "sand_accelerated"):
                        junctions = [k for k, item in devices.items() if item["id"] == splitter[0]]
                        self.assertEqual(len(junctions), 2)
                        throughputs = []
                        for junction in junctions:
                            incoming = [c for c in blueprint["connections"] if c["target_entity"] == junction]
                            outgoing = [c for c in blueprint["connections"] if c["source_entity"] == junction]
                            self.assertEqual((len(incoming), len(outgoing)), (1, 2))
                            self.assertEqual(incoming[0]["flow"], sum(c["flow"] for c in outgoing))
                            throughputs.append(incoming[0]["flow"])
                            self.assertEqual(len({c["target_port"] for c in incoming} |
                                                {c["source_port"] for c in outgoing}), 3)
                        self.assertCountEqual(throughputs, [144, 96])
                    self.assert_routes(blueprint, lines, snapshot, devices)
                    self.assertEqual(self.read_area(items, lines), area)

        def test_concrete_edges_with_installed_blueprint_parser(self):
            # 两座无内部连接的归档对照窑分放两角，独立改变 XY 跨度，覆盖原版分块边界。
            request = comparison_request(dict(
                game_data=True, layout_iterations=300, targets={"Product_Cement": 6},
                external_supply={"Product_Limestone": 18, "Product_Coal": 3},
                preferences={"buffer_io": False}))
            bp = Blueprint.from_dict(generate_request(request)["blueprint"])
            first, last = bp.entities
            first.x = first.y = 0
            codes, blueprints = {}, {}
            for width, length in ((36, 10), (125, 126), (253, 253), (254, 254), (255, 255), (511, 259)):
                bp.width, bp.length = width, length
                last.x, last.y = width - last.rotated_size[0], length - last.rotated_size[1]
                name = f"{width}x{length}"
                codes[name] = encode_blueprint(bp, request).code
                blueprints[name] = bp.to_dict()
            self.check_layouts(codes, blueprints)

        @unittest.skipUnless(dense.BINARY.is_file(), "需要本机共仓搜索器")
        def test_balancer_requires_real_transport_when_mini_zip_locked(self):
            data = dict(game_data=True, layout_iterations=300, targets={"Product_Cement": 9},
                        external_supply={"Product_Limestone": 27, "Product_Coal": 4.5})
            mini = self.snapshot["mini_zips"]["LooseMaterialConveyor"]["id"]
            request = replace(PlanningRequest.from_dict(data), locked_prototypes=frozenset({mini}))
            _, bp = _best_layout(request)
            self.assertEqual(sum("stored_product" in e.metadata for e in bp.entities), 3)
            self.assertFalse(any(e.prototype == mini for e in bp.entities))
            balancers = {e.id for e in bp.entities if e.prototype in self.snapshot["balancers"]}
            self.assertTrue(balancers)
            self.assertTrue(all(len(c.path) > 2 for c in bp.connections
                                if c.source_entity in balancers or c.target_entity in balancers))
            self.check_layouts({"balancer": encode_blueprint(bp, request).code}, {"balancer": bp.to_dict()},
                               {"balancer": request.targets})

        def test_buffered_factories_and_belt_ramps(self):
            codes, blueprints, goals = {}, {}, {}
            for name, targets, supply in (
                ("bakery", {"Product_Bread": 24}, {"Product_Wheat": 16}),
                ("kiln", {"Product_Cement": 3}, {"Product_Limestone": 9, "Product_Coal": 1.5}),
            ):
                result = generate_from_dict(dict(game_data=True, targets=targets, external_supply=supply,
                                                 layout_iterations=3000))
                self.assertTrue(result["blueprint_code"], result["blueprint_code_diagnostics"])
                self.assertTrue(any(e["metadata"].get("stored_product") for e in result["blueprint"]["entities"]))
                codes[name], blueprints[name] = result["blueprint_code"], result["blueprint"]
                goals[name] = targets

            for name, target, supply, locks in (
                ("flat", "Product_Bread", {"Product_Water": 1, "Product_Wheat": 1}, {}),
                ("loose", "Product_ManufacturedSand", {"Product_Rock": 1},
                 {"Product_Gravel": "RockCrushing@CrusherLarge",
                  "Product_ManufacturedSand": "GravelCrushing@CrusherLarge"}),
            ):
                data = dict(game_data=True, targets={target: 1}, external_supply=supply,
                            locked_recipes=locks, layout_iterations=300, preferences={"buffer_io": False})
                request = comparison_request(data)
                original = generate_request(request)["blueprint"]
                for height in (2, 5):
                    bp = Blueprint.from_dict(original)
                    line, = bp.connections
                    x, y, _ = line.path[0]
                    end = x+1+4*height+3
                    right = bp.entity(line.target_entity)
                    right.x = end+1
                    right.y = y-right.port(line.target_port).offset[1]
                    shift = max(0, -right.y)
                    for e in bp.entities:
                        e.y += shift
                    y = right.y+right.port(line.target_port).offset[1]
                    bp.width, bp.length = end+1+right.width, max(e.y+e.length for e in bp.entities)
                    bp.height = height+1
                    line.path = [(x, y, 0), *ramp((x+1, y), (1, 0), height),
                                 (x+2+2*height, y, height), (x+3+2*height, y, height),
                                 *reversed(ramp((end, y), (-1, 0), height)), (end+1, y, 0)]
                    key = f"{name}-{height}"
                    codes[key] = encode_blueprint(bp, request).code
                    blueprints[key] = bp.to_dict()
            self.check_layouts(codes, blueprints, goals)

        @unittest.skipUnless(os.environ.get("COI_LAYOUT_ARCHIVE"), "可指定已生成的布局目录，逐项校验并读回")
        def test_archived_blueprints(self):
            # Windows 与 WSL 的 gzip 头和压缩结果可能不同，库内容须逐字节相同。
            def payload(code):
                header, encoded = code.split(":", 1)
                self.assertEqual(header, f"B{len(encoded)}")
                return gzip.decompress(base64.b64decode(encoded, validate=True))

            folder = Path(os.environ["COI_LAYOUT_ARCHIVE"])
            codes = json.loads((folder/"codes.json").read_bytes())
            self.assertTrue(codes)
            blueprints = {}
            paved = {}
            goals = {}
            for name, code in codes.items():
                result = json.loads((folder/f"{name}.out.json").read_bytes())
                self.assertEqual(result["blueprint_code"], code)
                request = comparison_request(result["request"])
                goals[name] = request.targets
                request.comparison_pipes = frozenset(result.get("comparison_pipes", ()))
                bp = Blueprint.from_dict(result["blueprint"])
                paved[name] = encode_blueprint(bp, request).code
                # 旧版原点少一格。仅还原平移、旧铺面与旧仓储格式，另将实际新码交给原版读回。
                doc = LibraryBlueprint(paved[name])
                self.assertIsNotNone(doc.surface)
                old = payload(code)
                previous = LibraryBlueprint(code).surface
                restored = paved[name]
                if previous != doc.surface:
                    if previous:
                        self.assertEqual(previous, ConcreteSurface(doc.surface.x, doc.surface.y, bp.width+1, bp.length+1))
                    restored = doc.write(translated(doc, -1, -1), surface=previous)
                restored_data = payload(restored)
                if restored_data != old and any(record.product for record in doc.records):
                    restored_data = legacy_storage_payload(LibraryBlueprint(restored))
                self.assertEqual(restored_data, old, name)
                self.assertEqual([bp.width, bp.length], [result["footprint"]["width"], result["footprint"]["length"]])
                blueprints[name] = result["blueprint"]
            self.check_layouts(paved, blueprints, goals)

        def check_layouts(self, codes, blueprints, goals=None):
            for summary in self.read_codes(codes):
                name = summary["key"]
                with self.subTest(case=name):
                    bp = blueprints[name]
                    items = [item for item in summary["prototypes"] if not item["transport"]]
                    lines = [item for item in summary["prototypes"] if item["transport"]]
                    devices = self.match_devices(bp, items, self.snapshot, (goals or {}).get(name))
                    self.assert_routes(bp, lines, self.snapshot, devices, elevated=True)
                    self.assertEqual(self.read_size(items, lines), (bp["width"], bp["length"]))

        def read_area(self, items, lines):
            width, length = self.read_size(items, lines)
            return width*length

        def read_size(self, items, lines):
            return self.read_bounds(items, lines)[2:]

        def read_bounds(self, items, lines):
            cells = [(tile["x"], tile["y"]) for item in lines for tile in item["transport"]["occupiedTiles"]]
            for item in items:
                anchor = item["transform"]
                rotations = self.layouts[item["id"]]["reflections" if anchor["reflected"] else "rotations"]
                shape = next(r for r in rotations if r["rot"] == anchor["rotation"])
                cells.append((anchor["x"] + shape["l"], anchor["y"] + shape["b"]))
                cells.append((anchor["x"] + shape["r"], anchor["y"] + shape["t"]))
            xs, ys = zip(*cells)
            return min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1

        def match_devices(self, blueprint, items, snapshot, targets=None):
            # 多台同型号设备须按读回锚点区分，不能按原型 ID 覆盖。
            remaining = {(item["id"], _point(item["transform"])): item for item in items}
            self.assertEqual(len(remaining), len(items))
            devices = {}
            for machine in blueprint["entities"]:
                name = machine["prototype"]
                rotation = next(r for r in self.layouts[name]["reflections" if machine["mirror"] else "rotations"]
                                if r["rot"] == machine["rotation"])
                self.assertEqual((machine["width"], machine["length"]),
                                 (rotation["r"] - rotation["l"] + 1, rotation["t"] - rotation["b"] + 1))
                x, y, z = machine["position"]
                self.assertTrue(0 <= x <= blueprint["width"] - machine["width"], machine)
                self.assertTrue(0 <= y <= blueprint["length"] - machine["length"], machine)
                key = (name, (x + 1 - rotation["l"], blueprint["length"] - y - rotation["t"], z))
                self.assertIn(key, remaining)
                item = remaining.pop(key)
                self.assertEqual(item["transform"]["rotation"], machine["rotation"])
                self.assertIs(item["transform"]["reflected"], machine["mirror"])
                if name in snapshot.get("storages", {}):
                    self.assertEqual(item["storedProduct"], machine["metadata"]["stored_product"])
                    self.assertIn(item["storedProduct"], self.layouts[name]["products"])
                    settings = item["storageSettings"]
                    incoming = machine["metadata"]["buffer_side"] == "inputs"
                    self.assertIs(settings["inputDisabled"], not incoming)
                    self.assertIs(settings["outputDisabled"], incoming)
                    self.assertEqual((settings["transportFrom"], settings["transportUntil"]), (0, 100000))
                    self.assertEqual(settings["importPriority"], 8)
                    self.assertIsNotNone(targets)
                    expected = 8 if incoming or item["storedProduct"] in targets else 7
                    self.assertEqual(settings["exportPriority"], expected)
                    self.assertIs(settings["allowNonAssignedOutput"], False)
                    limit = 100000 if incoming else 0
                    self.assertEqual((settings["importUntil"], settings["exportFrom"]), (limit, limit))
                elif self.layouts[name].get("fixed_recipe"):
                    self.assertFalse(item["recipes"])
                    self.assertEqual(name, machine["recipe"])
                elif "crop_slots" in self.layouts[name]:
                    self.assertFalse(item["recipes"])
                    self.assertEqual(item["cropSchedule"], [machine["recipe"]] * self.layouts[name]["crop_slots"])
                elif name not in snapshot["machines"]:
                    self.assertFalse(item["recipes"])
                    if name in snapshot.get("lifts", {}):
                        self.assertEqual(machine["width"]*machine["length"], 2)
                    elif name not in snapshot.get("balancers", {}):
                        self.assertEqual((machine["width"], machine["length"]), (1, 1))
                devices[machine["id"]] = item
            self.assertFalse(remaining)
            return devices

        def assert_routes(self, blueprint, lines, snapshot, devices, elevated=False):
            remaining = {_point(item["transport"]["pivots"][0]): item for item in lines}
            self.assertEqual(len(remaining), len(lines))
            for line in blueprint["connections"]:
                path = [(x+1, blueprint["length"]-y, z) for x, y, z in line["path"]]
                self.assertGreaterEqual(len(path), 2)
                for x, y, z in path:
                    self.assertTrue(1 <= x <= blueprint["width"] and 1 <= y <= blueprint["length"] and 0 <= z < (blueprint["height"] if elevated else 1), line)
                self.assertEqual(line["capacity"], snapshot["transports"][line["transport"]])
                self.assertGreater(line["flow"], 0)
                self.assertLessEqual(line["flow"], line["capacity"])
                self.assertLessEqual(line["flow"], snapshot["max_port_per_60"])
                trajectory = None
                if len(path) > 2:
                    self.assertIn(path[1], remaining)
                    item = remaining.pop(path[1])
                    self.assertEqual(item["id"], line["transport"])
                    trajectory = item["transport"]
                kinds = []
                for end, side, index, adjacent, field in (
                    ("source", "outputs", 0, 1, "startDirection"),
                    ("target", "inputs", -1, -2, "endDirection"),
                ):
                    device = devices[line[end + "_entity"]]
                    port_name = line[end + "_port"].rsplit("@", 1)[-1]
                    world, port = self.native_port(device, side, line["material"], port_name)
                    direction = (port["dx"], port["dy"], 0)
                    kinds.append(port["dir"])
                    self.assertEqual(port["shape"], "IoPortShape_" + re.sub(r"T\d+$", "", line["transport"]))
                    self.assertEqual(path[index], world)
                    self.assertEqual(path[adjacent], tuple(a + b for a, b in zip(world, direction)))
                    if trajectory is None:
                        self.assertFalse(port["transport_only"])
                    else:
                        self.assertEqual(_point(trajectory[field]), tuple(-d for d in direction))
                if trajectory is None:
                    self.assertNotEqual(kinds, ["Any", "Any"])
                    continue

                # 端口格只属于机器。轨迹主点保留两个端点和折线拐角，逐格占用由原版 API 给出。
                tiles = path[1:-1]
                self.assertTrue(trajectory["pivotsAccepted"])
                if any(z for _, _, z in tiles) and not line["transport"].startswith("Pipe"):
                    deck = all(z == path[0][2] for _, _, z in path)
                    if deck:
                        cells = set(tiles)
                        corners = [b for a, b, c in zip(tiles, tiles[1:], tiles[2:])
                                   if any(b[i]-a[i] != c[i]-b[i] for i in range(3))]
                        pivots = tiles if len(tiles) == 1 else [tiles[0], *corners, tiles[-1]]
                    else:
                        pivots, cells, _ = belt_profile(tiles)
                    self.assertEqual([_point(p) for p in trajectory["pivots"]], pivots)
                    self.assertEqual({(t["x"], t["y"], z) for t in trajectory["occupiedTiles"]
                                      for z in range(t["from"], t["from"]+t["verticalSize"])}, cells)
                    posts = {(p["x"], p["y"]) for p in item["pillars"]}
                    support = trajectory["supportTiles"]
                    indices = [i for i, t in enumerate(support) if (t["x"], t["y"]) in posts]
                    self.assertEqual(len(posts), len(indices))
                    radius = snapshot["transport_geometry"][line["transport"]]["max_pillar_support_radius"]
                    check = range(len(support)) if deck else range(1, len(support)-1)
                    self.assertTrue(all(any(abs(i-j) <= radius for j in indices) for i in check))
                    continue
                corners = [b for a, b, c in zip(tiles, tiles[1:], tiles[2:])
                           if any(b[i]-a[i] != c[i]-b[i] for i in range(3))]
                expected = tiles if len(tiles) == 1 else [tiles[0], *corners, tiles[-1]]
                self.assertEqual([_point(pivot) for pivot in trajectory["pivots"]], expected)
                self.assertCountEqual(trajectory["occupiedTiles"], [
                    {"x": x, "y": y, "from": z, "verticalSize": 1} for x, y, z in tiles
                ])
            self.assertFalse(remaining)

        def native_port(self, item, side, material, name):
            machine = self.layouts[item["id"]]
            anchor = item["transform"]
            rotation = next(r for r in machine["reflections" if anchor["reflected"] else "rotations"] if r["rot"] == anchor["rotation"])
            port = next(p for p in rotation["ports"] if p["name"] == name)
            if "recipes" in machine:
                if machine.get("fixed_recipe"):
                    recipe = item["id"]
                elif "crop_slots" in machine:
                    recipe, = set(item["cropSchedule"])
                else:
                    recipe, = item["recipes"]
                self.assertIn(name, machine["recipes"][recipe][side][material])
                self.assertEqual(port["dir"], "Output" if side == "outputs" else "Input")
            elif item["id"] in self.snapshot.get("lifts", {}):
                self.assertEqual(port["dir"], "Output" if side == "outputs" else "Input")
            elif "products" in machine:
                self.assertEqual(item["storedProduct"], material)
                self.assertEqual(port["dir"], "Output" if side == "outputs" else "Input")
            else:
                self.assertEqual(port["dir"], "Any")
            world = tuple(a + b for a, b in zip(_point(anchor), _point(port)))
            return world, port
