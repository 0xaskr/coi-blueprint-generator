import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import unittest

from coi_blueprint.game_data import load_rule_package
from coi_blueprint.layout import generate_from_dict


def _point(value):
    return value["x"], value["y"], value["z"]


if os.environ.get("COI_SDK_INTEGRATION") == "1":
    class OfflineRoundtripTests(unittest.TestCase):
        def test_cement_and_hydrogen_with_installed_blueprint_parser(self):
            snapshot = load_rule_package().prototype_snapshot
            self.assertIsNotNone(snapshot, "离线读回需要匹配本机安装的原型快照")
            manifest = os.environ.get("COI_MANIFEST")
            self.assertTrue(manifest, "请设置 COI_MANIFEST 指向本机 Steam manifest")
            build = re.search(r'"buildid"\s*"([0-9]+)"', Path(manifest).read_text(encoding="utf-8"))
            self.assertIsNotNone(build, "Steam manifest 缺少 buildid")
            self.assertEqual(build[1], snapshot["steam_build"], "原型快照与本机 Steam 构建不一致")

            cases = {
                "cement": {
                    "targets": {"Product_Cement": 3},
                    "external_supply": {"Product_Limestone": 9, "Product_Coal": 1.5},
                },
                "hydrogen": {
                    "targets": {"Product_Hydrogen": 1},
                    "locked_recipes": {"Product_Hydrogen": "WaterElectrolysis@ElectrolyzerT2"},
                },
            }
            codes, blueprints = {}, {}
            for name, options in cases.items():
                result = generate_from_dict({
                    "game_data": True, "rectangle": {"width": 64, "length": 16, "height": 1}, **options,
                })
                self.assertTrue(result["report"] and result["report"]["valid"], (name, result["report"]))
                self.assertIsInstance(result["blueprint_code"], str, (name, result["blueprint_code_diagnostics"]))
                codes[name] = result["blueprint_code"]
                blueprints[name] = result["blueprint"]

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

            self.assertCountEqual([summary["key"] for summary in summaries], cases)
            for summary in summaries:
                name = summary["key"]
                with self.subTest(case=name):
                    for key in ("ok", "GameParse", "VersionMatch", "SummaryExtracted"):
                        self.assertIs(summary[key], True, summary)
                    self.assertEqual(summary["gameVersion"], snapshot["game_version"])
                    self.assertEqual(summary["createdInSaveVersion"], snapshot["save_version"])
                    self.assertEqual(summary["libVersion"], snapshot["library_version"])

                    blueprint = blueprints[name]
                    if name == "cement":
                        self.assertEqual(blueprint["connections"], [])
                        self.assert_machine_summary(blueprint, summary, snapshot, {"RotaryKiln": "CementProduction"})
                    else:
                        self.assert_machine_summary(blueprint, summary, snapshot, {
                            "LandWaterPump": "LandWaterPumping", "ElectrolyzerT2": "WaterElectrolysis",
                        }, pipe_id="PipeT3")
                        self.assert_water_pipe(blueprint, summary, snapshot)

        def assert_machine_summary(self, blueprint, summary, snapshot, recipes, pipe_id=None):
            expected_ids = list(recipes) + ([pipe_id] if pipe_id else [])
            self.assertEqual(summary["Items"], len(expected_ids), summary)
            self.assertCountEqual([item["id"] for item in summary["prototypes"]], expected_ids)
            self.assertCountEqual([machine["prototype"] for machine in blueprint["entities"]], recipes)
            items = {item["id"]: item for item in summary["prototypes"]}
            for machine in blueprint["entities"]:
                name = machine["prototype"]
                item = items[name]
                self.assertEqual(item["recipes"], [recipes[name]], item)
                self.assertIsNone(item["transport"], item)
                rotation = next(r for r in snapshot["machines"][name]["rotations"] if r["rot"] == 0)
                x, y, z = machine["position"]
                self.assertEqual(item["transform"], {
                    "x": x - rotation["l"], "y": blueprint["length"] - 1 - y - rotation["t"],
                    "z": z, "rotation": 0, "reflected": False,
                }, item)

        def assert_water_pipe(self, blueprint, summary, snapshot):
            items = {item["id"]: item for item in summary["prototypes"]}
            line, = blueprint["connections"]
            pipe = items[line["transport"]]
            self.assertEqual(pipe["id"], "PipeT3")
            self.assertEqual(line["material"], "Product_Water")
            self.assertEqual(line["capacity"], snapshot["transports"][pipe["id"]])
            self.assertGreater(line["flow"], 0)
            self.assertLessEqual(line["flow"], line["capacity"])

            source, outward = self.water_port(snapshot, items["LandWaterPump"], "outputs")
            sink, inward = self.water_port(snapshot, items["ElectrolyzerT2"], "inputs")
            self.assertEqual(source[1:], sink[1:], (source, sink))
            self.assertEqual(source[2], 0, source)
            self.assertEqual(outward, (1, 0, 0))
            self.assertEqual(inward, (-1, 0, 0))
            self.assertGreater(sink[0] - source[0], 2, (source, sink))
            self.assertTrue(0 <= source[1] < blueprint["length"], source)
            self.assertTrue(0 <= source[0] < sink[0] < blueprint["width"], (source, sink))

            # 原版运输占格不含设备端口，以读回锚点独立还原中间的输送格。
            expected = [(x, source[1], 0) for x in range(source[0] + 1, sink[0])]
            trajectory = pipe["transport"]
            self.assertEqual(_point(trajectory["startDirection"]), (-1, 0, 0))
            self.assertEqual(_point(trajectory["endDirection"]), (1, 0, 0))
            self.assertEqual([_point(pivot) for pivot in trajectory["pivots"]], [expected[0], expected[-1]])
            self.assertCountEqual(trajectory["occupiedTiles"], [
                {"x": x, "y": y, "from": z, "verticalSize": 1} for x, y, z in expected
            ])

        def water_port(self, snapshot, item, side):
            machine = snapshot["machines"][item["id"]]
            anchor = item["transform"]
            rotation = next(r for r in machine["rotations"] if r["rot"] == anchor["rotation"])
            recipe, = item["recipes"]
            name, = machine["recipes"][recipe][side]["Product_Water"]
            port = next(p for p in rotation["ports"] if p["name"] == name)
            world = tuple(a + b for a, b in zip(_point(anchor), _point(port)))
            return world, (port["dx"], port["dy"], 0)
