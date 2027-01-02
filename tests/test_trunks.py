import json
import os
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import unittest

from coi_blueprint import buffers, trunks
from coi_blueprint.blueprint import Blueprint, Entity
from coi_blueprint.blueprint_code import BlueprintCodeError, encode_blueprint
from coi_blueprint.geometry import validate_from_dict
from coi_blueprint.layout import generate_from_dict
from coi_blueprint.native import Link, Network
from coi_blueprint.production import PlanningRequest
from tests.test_junctions import request_with_junctions
from tools.official_benchmark import assess, score


class TrunkTests(unittest.TestCase):
    def setUp(self):
        snapshot = request_with_junctions()["rules"]["prototype_snapshot"]
        snapshot["storages"] = {}
        snapshot["transport_geometry"] = {"PipeT1": dict(can_go_up_down=True, needs_pillars=True,
            max_pillar_height=6, max_pillar_support_radius=4, z_step_length=0)}
        self.request = SimpleNamespace(preferences={"transport_tier": 1}, buffer_io=True,
                                       product_shapes={"Water": "Pipe"}, locked_prototypes=(),
                                       prototype_snapshot=snapshot)

    def boundary(self, material, side):
        request = self.request
        request.product_shapes[material] = "Pipe"
        links, extra, errors = [], {}, []
        keys = ("a", "b", "c")
        buffers.attach(request, request.prototype_snapshot, {(k, side, material): 40 for k in keys},
                       {k: [(side, material)] for k in keys}, defaultdict(set), links, extra, errors, True, single=True)
        return links, extra, errors

    def test_pipe_exception_direction_and_throughput(self):
        for material in buffers.STEAM | {"Product_Exhaust"}:
            for side in ("inputs", "outputs"):
                links, extra, errors = self.boundary(material, side)
                if material == "Product_Exhaust" and side == "outputs":
                    self.assertTrue(errors)
                    continue
                self.assertFalse(errors)
                self.assertEqual(len(extra), 2)
                for k, poses in extra.items():
                    self.assertTrue(k.startswith("header-"))
                    self.assertTrue(all(e.metadata["external_ports"] == 1 for e in poses))
                    self.assertEqual(sum(e.rate for e in links
                                         if (e.source if side == "inputs" else e.target) == k), 60)
        self.assertTrue(self.boundary("Water", "inputs")[2])
        self.request.prototype_snapshot["storages"]["locked"] = {"products": ["Product_SteamLP"]}
        self.request.locked_prototypes = {"locked"}
        self.assertTrue(self.boundary("Product_SteamLP", "outputs")[2])
        del self.request.prototype_snapshot["storages"]
        self.assertTrue(self.boundary("Product_SteamLP", "outputs")[2])

    def graph(self):
        variants = {k: [Entity(k, "device")] for k in ("a", "b", "c", "junction-1")}
        links = [Link("a", "junction-1", 0, 0, "Water", 60, "PipeT1", 60, True),
                 Link("junction-1", "b", 1, 0, "Water", 36, "PipeT1", 60, True),
                 Link("junction-1", "c", 2, 0, "Water", 24, "PipeT1", 60, True)]
        return Network(variants, links, [])

    def test_rebuild_raised_fork_derives_flow_without_trusting_edge_order(self):
        graph = self.graph()
        edges = [[1, 3], [3, 0], [2, 3]]
        rebuilt = trunks.expand(graph, self.request, [[[5], edges]])
        self.assertEqual({e.z for e in rebuilt.variants["branch-0-3"]}, {5})
        self.assertEqual({line.source: line.rate for line in rebuilt.links if line.source == "a"}, {"a": 60})
        self.assertEqual({line.target: line.rate for line in rebuilt.links if line.source != "a"}, {"b": 36, "c": 24})
        for kind in (6, -2, True):
            with self.assertRaises(ValueError):
                trunks.expand(graph, self.request, [[[kind], edges]])
        for bad in ([[0, 1], [1, 3], [2, 3]], [[0, 3], [0, 3], [1, 2]], [[-1, 3], [1, 3], [2, 3]]):
            with self.assertRaises(ValueError):
                trunks.expand(graph, self.request, [[[1], bad]])
        graph.links = [replace(e, capacity=59) for e in graph.links]
        with self.assertRaises(ValueError):
            trunks.expand(graph, self.request, [[[1], edges]])

    def test_assessment_requires_the_actual_pipe_flow(self):
        material = "Product_Exhaust"
        request = dict(preferences=dict(buffer_io=True), external_supply={material: 60})
        case = dict(mode="full", request=request, outputs={}, human=[5, 5], pipes=[])
        line = dict(material=material, transport="PipeT1", source_entity="header-1", target_entity="sink", flow=60)
        bp = dict(entities=[dict(id="header-1", metadata={"external_ports": 1})], connections=[line])
        plan = dict(valid=True, feasible=True, external_inputs={material: 60}, net_outputs={}, recipe_runs=[])
        result = dict(request=request, comparison_pipes=[], plan=plan, blueprint=bp, blueprint_code="code",
                      footprint=dict(width=2, length=2), report={"valid": True})
        sdk = dict(issues=[], count=1, entities=[dict(cells=[[0, 0], [1, 1]])])
        self.assertEqual(assess(case, result, sdk)["status"], "参考")
        line["flow"] -= 1
        self.assertEqual(assess(case, result, sdk)["status"], "不计分")

    @unittest.skipUnless(os.environ.get("COI_FACTORY_ARCHIVE"), "需要新版整厂复测归档")
    def test_current_factory_regression(self):
        root = Path(os.environ["COI_FACTORY_ARCHIVE"])
        baseline = json.loads((Path(__file__).resolve().parents[1]/"tools/layout_baseline_v7.json").read_bytes())
        data = json.loads((root/"results.json").read_bytes())
        self.assertEqual(data["build"], baseline["build"])
        actual = {uid: c for uid, s in data["samples"].items() if s["source"]["current"]
                  for c in s["cases"] if c["mode"] == "full"}
        self.assertEqual(actual.keys(), baseline["factories"].keys())
        for uid, case in actual.items():
            expected = baseline["factories"][uid]
            with self.subTest(uid=uid):
                self.assertEqual(case["status"], "参考")
                self.assertEqual((case["job"], case["human"]), (expected["job"], expected["human"]))
                self.assertLessEqual(score(case["xy"]), score(expected["xy"]))

    @unittest.skipUnless(os.environ.get("COI_FACTORY_ARCHIVE") and os.environ.get("COI_LOCAL_INTEGRATION"),
                         "需要本地快照和架高分合流样本")
    def test_reimport_uses_local_geometry_and_encoder_rechecks_raised_forks(self):
        root = Path(os.environ["COI_FACTORY_ARCHIVE"])
        baseline = json.loads((Path(__file__).resolve().parents[1]/"tools/layout_baseline_v7.json").read_bytes())
        job = baseline["factories"]["4874.31"]["job"]
        result = json.loads((root/"results"/f"{job}.out.json").read_bytes())
        bp = Blueprint.from_dict(result["blueprint"])
        self.assertTrue(validate_from_dict(bp.to_dict())["valid"])
        fork = next(e for e in bp.entities if e.z)
        fork.z = 0
        self.assertFalse(validate_from_dict(bp.to_dict())["valid"])
        with self.assertRaises(BlueprintCodeError):
            encode_blueprint(bp, PlanningRequest.from_dict(result["request"]))

    @unittest.skipUnless(os.environ.get("COI_FACTORY_ARCHIVE") and os.environ.get("COI_LOCAL_INTEGRATION"),
                         "需要本地快照和两档搜索回归工况")
    def test_deeper_search_keeps_the_smaller_compacted_layout(self):
        root = Path(os.environ["COI_FACTORY_ARCHIVE"])
        sample = json.loads((root/"cases.json").read_bytes())["samples"]["4874.32"]
        case = next(c for c in sample["cases"] if c["mode"] == "full")
        scores = []
        for budget in (3000, 30000):
            result = generate_from_dict(dict(case["request"], layout_iterations=budget))
            self.assertTrue(result["blueprint_code"], result["blueprint_code_diagnostics"])
            box = result["footprint"]
            scores.append((*score([box["width"], box["length"]]), box["route_length"]))
        self.assertLessEqual(scores[1], scores[0])
        self.assertLess(scores[1][0], case["human"][0]*case["human"][1])
