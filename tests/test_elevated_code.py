import base64
import gzip
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from coi_blueprint.blueprint import Blueprint
from coi_blueprint.blueprint_code import BlueprintCodeError, encode_blueprint
from coi_blueprint.geometry import GeometryValidator
from coi_blueprint.layout import generate_from_dict, generate_request
from coi_blueprint.production import PlanningRequest
from tests.test_native_layout import LibraryReader, native_request
from tools.compare_layouts import comparison_request


def _fixture():
    data = native_request()
    del data["rectangle"]
    snapshot = data["rules"]["prototype_snapshot"]
    snapshot["transport_geometry"] = {
        name: dict(can_go_up_down=True, z_step_length=0, needs_pillars=True, needs_pillars_at_ground=True,
                   max_pillar_support_radius=4, max_pillar_height=6)
        for name in snapshot["transports"]
    }
    blueprint = Blueprint.from_dict(generate_from_dict(data)["blueprint"])
    return blueprint, PlanningRequest.from_dict(data)


def _raise_pipe(bp, height=2, span=4):
    line, = bp.connections
    x, y, _ = line.path[0]
    # 两个地面口相向。第一格原地升高，经过一处平面转弯，末格原地下降。
    target = bp.entity(line.target_entity)
    offset = target.port(line.target_port).offset[1]
    dy = -1 if y-2 >= offset else 1
    end = x + 1 + span
    target.x = end + 1
    target.y = y + 2*dy - offset
    bp.width = target.x + target.width
    bp.length = max(e.y + e.length for e in bp.entities)
    bp.height = height + 1
    line.path = [
        (x, y, 0), *((x+1, y, z) for z in range(height+1)),
        *((i, y, height) for i in range(x+2, end+1)), (end, y+dy, height),
        *((end, y+2*dy, z) for z in range(height, -1, -1)), (end+1, y+2*dy, 0),
    ]


def _read_transport(code):
    raw = gzip.decompress(base64.b64decode(code.split(":", 1)[1]))
    reader = LibraryReader(raw)
    reader.unsigned()
    reader.unsigned()
    reader.string()
    reader.unsigned()
    reader.string()
    reader.string()
    for _ in range(reader.unsigned()):
        reader.read_map(reader.signed)
        reader.read_map(reader.unsigned)
        reader.read_map(reader.string)
        reader.read_map(lambda: [reader.string() for _ in range(reader.unsigned())])
        blobs = reader.read_map(reader.raw)
        if "Trajectory" in blobs:
            return blobs
    raise AssertionError("蓝图码缺少运输轨迹")


class ElevatedCodeTests(unittest.TestCase):
    def test_vertical_pivots_and_pillars_use_the_same_game_origin(self):
        bp, request = _fixture()
        _raise_pipe(bp)
        result = encode_blueprint(bp, request)
        self.assertEqual((result.entity_count, result.transport_count), (3, 1))
        blobs = _read_transport(result.code)
        route = LibraryReader(blobs["Trajectory"])
        self.assertEqual((route.point(), route.point()), ((-1, 0, 0), (1, 0, 0)))
        self.assertEqual([route.point() for _ in range(route.unsigned())],
                         [(3, 1, 0), (3, 1, 2), (7, 1, 2), (7, 3, 2), (7, 3, 0)])
        self.assertEqual(list(route.data), [])
        columns = LibraryReader(blobs["Pillars"])
        self.assertCountEqual([(columns.signed(), columns.signed()) for _ in range(columns.unsigned())],
                              [(3, 1), (7, 3)])
        self.assertEqual(list(columns.data), [])

    def test_ground_pipe_writes_each_tile_only_when_required_by_snapshot(self):
        bp, request = _fixture()
        blobs = _read_transport(encode_blueprint(bp, request).code)
        columns = LibraryReader(blobs["Pillars"])
        self.assertEqual([(columns.signed(), columns.signed()) for _ in range(columns.unsigned())],
                         [(3, 1), (3, 2), (3, 3)])
        request.prototype_snapshot["transport_geometry"]["PipeT3"]["needs_pillars_at_ground"] = False
        ground = encode_blueprint(bp, request).code
        self.assertEqual(_read_transport(ground), {"Trajectory": blobs["Trajectory"]})
        del request.prototype_snapshot["transport_geometry"]
        self.assertEqual(ground, encode_blueprint(bp, request).code)
        _raise_pipe(bp)
        with self.assertRaises(BlueprintCodeError):
            encode_blueprint(bp, request)

    def test_ground_conveyor_keeps_its_existing_encoding(self):
        data = native_request()
        rules = data["rules"]
        snapshot = rules["prototype_snapshot"]
        rules["product_shapes"]["Water"] = "FlatConveyor"
        for machine in snapshot["machines"].values():
            for port in machine["rotations"][0]["ports"]:
                if port["name"] in ("W", "E"):
                    port["shape"] = "IoPortShape_FlatConveyor"
        snapshot["transports"] = {"FlatConveyorT3": 450}
        old = generate_from_dict(data)["blueprint_code"]
        snapshot["transport_geometry"] = {"FlatConveyorT3": dict(
            can_go_up_down=True, z_step_length=1, needs_pillars=True, needs_pillars_at_ground=True,
            max_pillar_support_radius=4, max_pillar_height=6)}
        self.assertEqual(generate_from_dict(data)["blueprint_code"], old)
        self.assertNotIn("Pillars", _read_transport(old))

    def test_long_span_adds_a_middle_support_at_the_height_limit(self):
        bp, request = _fixture()
        _raise_pipe(bp, height=5, span=12)
        columns = LibraryReader(_read_transport(encode_blueprint(bp, request).code)["Pillars"])
        self.assertEqual(columns.unsigned(), 3)
        start, middle, end = [(columns.signed(), columns.signed()) for _ in range(3)]
        self.assertEqual((start, end), ((3, 1), (15, 3)))
        self.assertEqual(middle[1], 1)
        self.assertLessEqual(middle[0]-start[0], 9)
        self.assertLessEqual(end[0]-middle[0]+2, 9)

    def test_geometry_and_encoder_share_the_snapshot_height_limit(self):
        bp, request = _fixture()
        snapshot = request.prototype_snapshot
        _raise_pipe(bp, height=3)
        rule = snapshot["transport_geometry"]["PipeT3"]
        rule["max_pillar_height"] = 4
        self.assertTrue(GeometryValidator().validate(bp, snapshot=snapshot).valid)
        self.assertTrue(encode_blueprint(bp, request).code)

        rule["max_pillar_height"] = 3
        report = GeometryValidator().validate(bp, snapshot=snapshot)
        self.assertFalse(report.valid)
        self.assertEqual([(issue.code, issue.connection_id) for issue in report.issues],
                         [("pipe_support", bp.connections[0].id)])
        with self.assertRaisesRegex(BlueprintCodeError, "支柱高度上限"):
            encode_blueprint(bp, request)

    def test_reject_invalid_height_and_missing_vertical_support(self):
        bp, request = _fixture()
        _raise_pipe(bp)
        for height in (1, 2, 4):
            with self.subTest(height=height), self.assertRaises(BlueprintCodeError):
                bp.height = height
                encode_blueprint(bp, request)
        _raise_pipe(bp, 6)
        with self.assertRaises(BlueprintCodeError):
            encode_blueprint(bp, request)
        _raise_pipe(bp)
        request.prototype_snapshot["transport_geometry"]["PipeT3"]["can_go_up_down"] = False
        with self.assertRaises(BlueprintCodeError):
            encode_blueprint(bp, request)
        request = PlanningRequest.from_dict({"rules": {"game_version": "synthetic", "blueprint_save": 363}})
        with self.assertRaisesRegex(BlueprintCodeError, "只支持单层"):
            encode_blueprint(bp, request)

    @unittest.skipUnless(os.environ.get("COI_SDK_INTEGRATION") == "1", "需要本机构建和原版蓝图解析器")
    def test_game_reads_risers_and_supports(self):
        data = {"game_data": True, "targets": {"Product_Hydrogen": 1},
                "preferences": {"buffer_io": False},
                "locked_recipes": {"Product_Hydrogen": "WaterElectrolysis@ElectrolyzerT2"}}
        request = comparison_request(data)
        bp = Blueprint.from_dict(generate_request(request)["blueprint"])
        _raise_pipe(bp, height=0)
        ground = encode_blueprint(bp, request).code
        ground_tiles = [{"x": x, "y": bp.length-1-y} for x, y, z in bp.connections[0].path[1:-1]]
        _raise_pipe(bp, height=5, span=12)
        with TemporaryDirectory(prefix="coi-pipe-") as tmp:
            codes, output = Path(tmp) / "codes.json", Path(tmp) / "report.json"
            codes.write_text(json.dumps({"pipe": encode_blueprint(bp, request).code, "ground": ground}), encoding="utf8")
            process = subprocess.run(
                ["bash", "tools/run_coi_sdk.sh", "--validate", str(codes), "--validate-output", str(output)],
                cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True,
            )
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            reports = json.loads(output.read_bytes())
        self.assertCountEqual([report["key"] for report in reports], ["ground", "pipe"])
        pipes = {}
        for report in reports:
            for field in ("ok", "GameParse", "VersionMatch", "SummaryExtracted"):
                self.assertIs(report[field], True, report)
            self.assertEqual(report["Items"], 3)
            self.assertEqual(report["gameVersion"], request.prototype_snapshot["game_version"])
            pipe, = [item for item in report["prototypes"] if item["transport"]]
            self.assertEqual(pipe["id"], "PipeT3")
            self.assertIs(pipe["transport"]["pivotsAccepted"], True)
            pipes[report["key"]] = pipe
        self.assertCountEqual(pipes["ground"]["pillars"], ground_tiles)
        pipe = pipes["pipe"]
        trajectory = pipe["transport"]
        path = [(x, bp.length-1-y, z) for x, y, z in bp.connections[0].path[1:-1]]
        self.assertEqual([(p["x"], p["y"], p["z"]) for p in trajectory["pivots"]],
                         [path[i] for i in (0, 5, 17, -6, -1)])
        self.assertEqual(trajectory["startDirection"], dict(x=-1, y=0, z=0))
        self.assertEqual(trajectory["endDirection"], dict(x=1, y=0, z=0))
        self.assertEqual(trajectory["occupiedTiles"],
                         [{"x": x, "y": y, "from": z, "verticalSize": 1} for x, y, z in path])
        # 由原版返回的支承格独立检查柱位和覆盖范围。竖管多层共用一个支承格。
        tiles = trajectory["supportTiles"]
        self.assertEqual(len(tiles), 15)
        columns = {(p["x"], p["y"]) for p in pipe["pillars"]}
        self.assertEqual(len(columns), 3)
        indices = []
        for index, tile in enumerate(tiles):
            pos = tile["x"], tile["y"]
            self.assertEqual(path[tile["occupiedTileIndex"]], (*pos, tile["z"]))
            if pos in columns:
                self.assertNotEqual(tile["attachment"], "NoAttachment")
                indices.append(index)
        self.assertEqual((len(indices), indices[0], indices[-1]), (3, 0, 14))
        radius = request.prototype_snapshot["transport_geometry"]["PipeT3"]["max_pillar_support_radius"]
        self.assertTrue(all(min(abs(i-j) for j in indices) <= radius for i in range(len(tiles))))
