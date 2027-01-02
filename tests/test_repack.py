import base64
from dataclasses import replace
import gzip
import json
import os
from pathlib import Path
import unittest

from coi_blueprint.blueprint_code import BlobWriter, ConcreteSurface
from coi_blueprint.library import LibraryBlueprint
from coi_blueprint.prototypes import validate_snapshot
from coi_blueprint.repack import Factory, Layout, repack, tighten
from coi_blueprint.seam import _cut, _supports, compact
from coi_blueprint.server import _run_repack
from tests.blueprint_config import configs, translated


def sample():
    def device(direction):
        return dict(runs=[[0, 0, 0, 0, 1]], origins=[[0, 0]]*8,
                    ports=[dict(x=0, y=0, z=0, dx=direction, dy=0, shape="belt",
                                dir="Input" if direction < 0 else "Output")])

    return dict(schema=1, game_version="0.8.9", steam_build="123", save_version=363, library_version=7,
                machines={}, research=[], lifts={}, balancers={}, mini_zips={}, storages={},
                static_layouts={"A": device(1), "B": device(-1)}, transports={"line": 10},
                transport_geometry={"line": dict(shape="belt", can_go_up_down=True, z_step_length=2,
                                                 needs_pillars=True, needs_pillars_at_ground=False,
                                                 max_pillar_support_radius=2, max_pillar_height=6)})


def wrap(payload):
    body = base64.b64encode(gzip.compress(bytes(payload), mtime=0)).decode()
    return f"B{len(body)}:{body}"


def fixture(*, storage=False):
    out = BlobWriter()
    out.u(7)
    out.u(363)
    out.string("0.7.7")
    out.u(234)
    out.string("多配方测试")
    out.string("保留说明")
    out.u(3)
    for key, x in (("A", -2), ("B", 5), ("line", None)):
        if storage and key == "B":
            out.map({"StorageExportPriority": 3, "StorageExportFromPercent": 90000}, out.i)
            out.map({"IsLogisticsInputDisabled": 0, "IsLogisticsOutputDisabled": 0}, out.u)
            out.map({"Prototype": key, "StorageStoredProduct": "part"}, out.string)
        else:
            out.map({"GeneralPriority": 6}, out.i)
            out.map({"IsBlueprint": 1}, out.u)
            out.map({"Prototype": key}, out.string)
        out.map({"Recipes": ["first", "second"]} if key == "A" else {},
                lambda seq: (out.u(len(seq)), [out.string(n) for n in seq]))
        blob = BlobWriter()
        if x is not None:
            for n in (x, 1, 0, 0, 0):
                blob.i(n)
            out.map({"Transform": blob.a, "PrioritizedPorts": b"\x07\x02"}, out.raw)
        else:
            for n in (-1, 0, 0, 1, 0, 0):
                blob.i(n)
            blob.u(2)
            for n in (-1, 1, 0, 4, 1, 0):
                blob.i(n)
            out.map({"Trajectory": blob.a}, out.raw)
    return wrap(out.a + bytes(8))


class RepackTests(unittest.TestCase):
    def test_compaction_keeps_imported_truck_settings(self):
        code = fixture(storage=True)
        before = LibraryBlueprint(code)
        after = LibraryBlueprint(repack(code, sample())["blueprint_code"])
        self.assertNotEqual(before.records[1].transform, after.records[1].transform)
        self.assertEqual(list(configs(before))[1][:3], list(configs(after))[1][:3])

    def test_rigid_and_soft_arcs(self):
        graph = [{1: 50}, {2: 2}, {3: 50}, {}]
        self.assertEqual(set(_cut(graph, 0, 3, 4)), {0, 1})
        self.assertIsNone(_cut([{1: 5}, {}], 0, 1, 4))

    def test_compacts_wires_without_changing_configuration_or_peers(self):
        code = fixture()
        old = LibraryBlueprint(code)
        result = repack(code, sample())
        self.assertEqual(result["before"]["area"], 8)
        self.assertEqual(result["after"]["area"], 3)
        self.assertEqual(result["after"]["connections"], 2)
        new = LibraryBlueprint(result["blueprint_code"])
        self.assertEqual((new.version, new.save, new.description), ("0.7.7", 234, "保留说明"))
        self.assertEqual(new.records[0].recipes, ("first", "second"))
        self.assertIsNone(old.surface)
        self.assertEqual(new.surface, ConcreteSurface(0, 0, 5, 3))
        self.assertEqual(result["surface"], new.surface.to_dict())
        self.assertEqual(new.records[0].transform[:2], (1, 1))
        self.assertEqual(LibraryBlueprint(new.write(old.records, surface=old.surface)).data, old.data)
        self.assertEqual(repack(result["blueprint_code"], sample())["blueprint_code"], result["blueprint_code"])

    def test_upgrades_old_surface_once_and_preserves_offsets_when_possible(self):
        doc = LibraryBlueprint(repack(fixture(storage=True), sample())["blueprint_code"])
        for x, y in ((0, 0), (0, 6), (7, 0), (5, 4)):
            with self.subTest(origin=(x, y)):
                old = doc.write(translated(doc, x-1, y-1), surface=ConcreteSurface(x, y, 4, 2))
                packed = repack(old, sample())
                new = LibraryBlueprint(packed["blueprint_code"])
                self.assertEqual(new.surface, ConcreteSurface(max(x-1, 0), max(y-1, 0), 5, 3))
                self.assertEqual(new.records[0].transform[:2], (max(x, 1), max(y, 1)))
                self.assertEqual(packed["before"], packed["after"])
                self.assertEqual(list(configs(new))[1][:3], list(configs(doc))[1][:3])
                self.assertEqual(repack(packed["blueprint_code"], sample())["blueprint_code"], packed["blueprint_code"])

    def test_rejects_custom_or_damaged_surface(self):
        doc = LibraryBlueprint(repack(fixture(), sample())["blueprint_code"])
        custom = doc.write(doc.records, surface=ConcreteSurface(0, 1, 5, 3))
        with self.assertRaisesRegex(ValueError, "自定义地表"):
            repack(custom, sample())
        for raw in (doc.data[:-1], doc.data + bytes(1), doc.data.replace(b"DefaultConcrete", b"AnotherConcrete")):
            with self.assertRaises(ValueError):
                repack(wrap(raw), sample())

    def test_long_corridor_and_last_accepted_layout(self):
        source = LibraryBlueprint(fixture())
        a, b, line = source.records
        code = source.write([a, replace(b, transform=(42, *b.transform[1:])),
                             replace(line, pivots=((-1, 1, 0), (41, 1, 0)))])
        layout = Layout(Factory(sample()), LibraryBlueprint(code).records)
        result = compact(layout, accept=lambda option: option.size[0] >= 9, deep=True)
        self.assertEqual(result.size, (9, 1))
        self.assertEqual(repack(code, sample())["after"]["area"], 3)

    def test_rejects_malformed_and_unsupported_inputs(self):
        raw = LibraryBlueprint(fixture()).data
        for text in ("", "F1:a", "B4:b!!!", wrap(raw[:-1]), wrap(bytes([5])+raw[1:]), wrap(raw[:-1]+b"\1")):
            with self.subTest(text=text[:12]), self.assertRaises(ValueError):
                repack(text, sample())
        with self.assertRaises(ValueError):
            _run_repack({"blueprint_code": {}})
        snapshot = sample()
        validate_snapshot(snapshot)
        snapshot["static_layouts"]["A"]["runs"][0][-1] = 0
        with self.assertRaisesRegex(ValueError, "static_layouts"):
            validate_snapshot(snapshot)

    def test_configuration_compatible_requires_actual_ports_and_occupancy(self):
        fac = Factory(sample())
        a, b, wire = LibraryBlueprint(fixture()).records
        base = Layout(fac, [a, b, wire])
        with self.assertRaisesRegex(ValueError, "重叠"):
            Layout(fac, [a, replace(b, transform=a.transform), wire])
        wrong = replace(wire, pivots=((-1, 1, 0), (3, 1, 0)))
        with self.assertRaisesRegex(ValueError, "物理端口"):
            base.compatible(Layout(fac, [a, b, wrong]))
        with self.assertRaisesRegex(ValueError, "步长"):
            fac.part(replace(wire, pivots=((-1, 1, 0), (4, 1, 1))))
        with self.assertRaisesRegex(ValueError, "柱脚"):
            Layout(fac, [a, b, replace(wire, pillars=((2, 5),))])

    def test_ramp_and_pillar_clearance(self):
        fac = Factory(sample())
        wire = LibraryBlueprint(fixture()).records[-1]
        ramp = fac.part(replace(wire, pivots=((1, 1, 0), (5, 1, 2))))
        self.assertEqual({p[2] for p in ramp.cells if p[0] == 3}, {0, 1, 2})
        wire = replace(wire, pivots=((1, 1, 2), (6, 1, 2)), pillars=((2, 1),), offsets={"Pillars": (1, 2)})
        line = fac.part(wire)
        with self.assertRaisesRegex(ValueError, "支承"):
            _supports(line, wire, fac.rules["line"], set(line.path))
        repaired = _supports(line, wire, fac.rules["line"], {(2, 1)})
        self.assertNotIn((2, 1), repaired.pillars)
        self.assertTrue(all(any(abs(x-u) <= 2 for u, _ in repaired.pillars) for x, _ in line.path))

    @unittest.skipUnless(os.environ.get("COI_REPACK_BASELINE"), "需要此前独立生成的 37 个带仓整厂")
    def test_tighten_previous_generated_factories(self):
        from coi_blueprint.blueprint import Blueprint
        from coi_blueprint.blueprint_code import encode_blueprint
        from coi_blueprint.production import PlanningRequest
        from tools.official_benchmark import score

        root = Path(os.environ["COI_REPACK_BASELINE"])
        baseline = Path(__file__).resolve().parents[1]/"tools/layout_baseline_v7.json"
        factories = json.loads(baseline.read_bytes())["factories"]
        improved = {"4838.1": [30, 38], "4838.2": [48, 51], "4874.28": [64, 21],
                    "4874.32": [47, 44], "4874.36": [66, 38], "4874.50": [95, 11],
                    "4877.0": [38, 44]}
        self.assertEqual(len(factories), 37)
        for uid, case in factories.items():
            with self.subTest(uid=uid):
                data = json.loads((root/"results"/(case["job"]+".out.json")).read_bytes())
                request = PlanningRequest.from_dict(data["request"])
                old = Blueprint.from_dict(data["blueprint"])
                self.assertEqual([old.width, old.length], case["xy"])
                new = tighten(request, old)
                self.assertLessEqual(score([new.width, new.length]), score(improved.get(uid, case["xy"])))
                self.assertTrue(encode_blueprint(new, request).code)

    @unittest.skipUnless(os.environ.get("COI_OFFICIAL_ARCHIVE") and os.environ.get("COI_LOCAL_INTEGRATION"),
                         "需要官网下载的 0.8.9 单图和本地原型")
    def test_other_imported_factories(self):
        from coi_blueprint.game_data import load_rule_package

        root = Path(os.environ["COI_OFFICIAL_ARCHIVE"])/"raw"
        snapshot = load_rule_package().prototype_snapshot
        for uid, before, after in ((4873, 6960, 6880), (4876, 1300, 1300), (4877, 1794, 1794),
                                   (4878, 812, 812), (4879, 930, 868)):
            with self.subTest(uid=uid):
                result = repack((root/f"{uid}.txt").read_text("utf-8"), snapshot)
                self.assertEqual(result["before"]["area"], before)
                self.assertLessEqual(result["after"]["area"], after)
                self.assertEqual(result["before"]["connections"], result["after"]["connections"])
        with self.assertRaisesRegex(ValueError, "关联数据"):
            repack((root/"4871.txt").read_text("utf-8"), snapshot)

    @unittest.skipUnless(os.environ.get("COI_REPACK_ARCHIVE"), "需要用户单图与本机原版读回归档")
    def test_archived_factory(self):
        from coi_blueprint.game_data import load_rule_package

        root = Path(os.environ["COI_REPACK_ARCHIVE"])
        snapshot = load_rule_package().prototype_snapshot
        factory = Factory(snapshot)
        code, = json.loads((root/"source.json").read_bytes()).values()
        result = repack(code, snapshot)
        self.assertEqual(result["before"]["area"], 14592)
        self.assertLessEqual(result["after"]["area"], 14288)
        self.assertEqual(result["before"]["outside_ports"], 79)
        self.assertGreaterEqual(result["after"]["outside_ports"], 79)
        self.assertEqual((result["after"]["entities"], result["after"]["connections"],
                          result["routes"], result["warehouses"]), (1481, 1783, 682, 29))
        for name in ("source", "challenge"):
            saved, = json.loads((root/f"{name}.json").read_bytes()).values()
            doc = LibraryBlueprint(saved)
            if name == "challenge":
                paved = LibraryBlueprint(result["blueprint_code"])
                # 旧图的左下角为 (0, -2)，移到 (1, 1) 后留出四边。
                moved = translated(doc, 1, 3)
                self.assertEqual(paved.surface, ConcreteSurface(0, 0, 154, 96))
                self.assertEqual(paved.data, LibraryBlueprint(doc.write(moved, surface=paved.surface)).data)
                self.assertEqual(LibraryBlueprint(paved.write(doc.records, surface=None)).data, doc.data)
            board = Layout(factory, doc.records)
            details, = json.loads((root/f"{name}-readback.json").read_bytes())
            self.assertTrue(details["GameParse"] and details["SummaryExtracted"])
            self.assertEqual(details["gameVersion"], doc.version)
            self.assertEqual(details["Errors"], [
                f"游戏版本不匹配: blueprint={doc.version}, current={snapshot['game_version']}",
                f"存档版本不匹配: blueprint={doc.save}, current={snapshot['save_version']}",
            ])
            catalog = json.loads((root/f"{name}-catalog.json").read_bytes())
            self.assertEqual(catalog["build"], snapshot["steam_build"])
            bp, = catalog["revisions"][0]["blueprints"]
            self.assertFalse(bp["issues"])
            for record, part, entity, read in zip(doc.records, board.parts, bp["entities"],
                                                  details["prototypes"], strict=True):
                self.assertEqual((entity["id"], tuple(entity["recipes"] or ()), entity["stored"]),
                                 (record.prototype, record.recipes, record.product))
                self.assertEqual(set(map(tuple, entity["cells"])), {c[:2] for c in part.cells})
                self.assertEqual(part.ports, tuple(tuple(p[k] for k in ("x", "y", "z", "dx", "dy", "shape", "dir"))
                                                   for p in entity["ports"]))
                if not record.pivots:
                    if record.pillars:
                        self.assertTrue(all(c[:2] not in board.solid for c in part.cells))
                    continue
                route = read["transport"]
                self.assertTrue(route["pivotsAccepted"])
                self.assertEqual(part.cells, {(p["x"], p["y"], z) for p in route["occupiedTiles"]
                                              for z in range(p["from"], p["from"]+p["verticalSize"])})
                self.assertTrue(set(record.pillars) <= set(part.path))
                self.assertTrue(board.solid.isdisjoint(record.pillars))
                support = set(record.pillars) | {c[:2] for c in part.cells if not c[-1]}
                radius = factory.rules[record.prototype]["max_pillar_support_radius"]
                for k in range(len(part.path)):
                    self.assertTrue(support.intersection(part.path[max(0, k-radius):k+radius+1]))
