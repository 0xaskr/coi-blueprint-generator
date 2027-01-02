from dataclasses import replace
import unittest

from coi_blueprint.blueprint import Blueprint, Entity, Port
from coi_blueprint.blueprint_code import BlueprintCodeError, encode_blueprint
from coi_blueprint.compact import _route
from coi_blueprint.exact import exact_search
from coi_blueprint.junctions import expand
from coi_blueprint.layout import generate_from_dict
from coi_blueprint.native import Link, Network, build_network, check_contacts
from coi_blueprint.production import PlanningRequest, plan_production
from coi_blueprint.prototypes import validate_snapshot
from coi_blueprint.tree_search import assemble, squeeze
from tests.test_native_layout import native_request


def request_with_junctions():
    payload = native_request()
    snapshot = payload["rules"]["prototype_snapshot"]
    snapshot["max_port_per_60"] = 1800
    for machine in snapshot["machines"].values():
        for port in machine["rotations"][0]["ports"]:
            port["transport_only"] = False
    ports = [
        dict(name=name, x=0, y=0, z=0, dx=dx, dy=dy, shape="Pipe", dir="Any", transport_only=False)
        for name, dx, dy in (("a", 0, 1), ("b", 1, 0), ("c", 0, -1), ("d", -1, 0))
    ]
    snapshot["mini_zips"] = {"Pipe": dict(id="zip", rotations=[
        dict(rot=r, l=0, r=0, t=0, b=0, ports=ports, cells=[[0, 0]]) for r in range(4)
    ])}
    return payload


class JunctionTests(unittest.TestCase):
    def test_fractional_branches_use_unrounded_rates_and_one_physical_outlet(self):
        data = request_with_junctions()
        rules = data["rules"]
        sink = rules["prototype_snapshot"]["machines"]["sink"]
        rules["recipes"].pop()
        data["targets"] = {}
        # 五条支路各需 1/3。先舍入每条支路再相加会比总量少 2e-9。
        for i in range(5):
            product = f"part{i}"
            data["targets"][product] = 1
            rules["product_shapes"][product] = "Pipe"
            rules["recipes"].append({"id": product, "machine": "sink",
                                     "inputs": {"Water": 1}, "outputs": {product: 3}})
            sink["recipes"][product] = {"inputs": {"Water": ["W"]}, "outputs": {product: ["S"]}}
        request = PlanningRequest.from_dict(data)
        plan = plan_production(request)
        self.assertEqual(plan.to_dict()["internal_flow"]["Water"], 1.666666667)
        entities = [Entity(r["recipe_id"], r["machine_id"], recipe=r["recipe_id"]) for r in plan.recipe_runs]
        network = build_network(request, plan, entities, request.prototype_snapshot, shared=True)
        self.assertFalse(network.diagnostics)
        trunk, = [link for link in network.links if link.source == "z_producer@plan"]
        self.assertAlmostEqual(trunk.rate, 5/3, places=14)
        branches = [link for link in network.links if link.target in data["targets"]]
        self.assertEqual(len(branches), 5)
        for link in branches:
            self.assertAlmostEqual(link.rate, 1/3, places=14)

        plan.internal_flow["Water"] += 1e-8
        invalid = build_network(request, plan, entities, request.prototype_snapshot, shared=True)
        self.assertIn("未连接", " ".join(invalid.diagnostics))

    def test_direct_path_needs_permission_and_opposite_directions(self):
        a = Entity("a", "source", ports=[Port("out", direction=1)])
        b = Entity("b", "sink", x=1, ports=[Port("in", direction=3)])
        line = Link("a", "b", 0, 0, "Water", 1, "PipeT1", 60, adjacent=True)
        variants = {"a": [a], "b": [replace(b, x=0)]}
        for direct, side, area in ((False, 3, 3), (True, 3, 2), (True, 0, 4)):
            link = replace(line, adjacent=direct)
            b.ports[0].direction = side
            route = _route({"a": a, "b": b}, [link], 2, 1)
            self.assertEqual(route is not None, area == 2)
            best, _, _ = exact_search(Network(variants, [link], []), 3, 3, 100, None)
            self.assertEqual(best.score[0], area)
            self.assertTrue(best.area_proven)

    def test_split_then_merge_counts_rate_once_on_each_trunk(self):
        request = PlanningRequest.from_dict(request_with_junctions())
        links = [Link(a, b, 0, 0, "Water", flow, "PipeT1", 60)
                 for a, b, flow in (("a", "c", 25), ("a", "d", 15), ("b", "d", 30))]
        graph = Network({}, links.copy(), [])
        expand(graph, request, request.prototype_snapshot)
        self.assertFalse(graph.diagnostics)
        self.assertEqual([k.rate for k in graph.links], [25, 15, 30, 40, 45])
        self.assertEqual(len(graph.variants), 2)
        for key, poses in graph.variants.items():
            self.assertEqual(len(poses), 24)
            self.assertTrue(all(len({p.direction for p in pose.ports}) == 3 for pose in poses))
            self.assertEqual(sum(l.rate for l in graph.links if l.target == key),
                             sum(l.rate for l in graph.links if l.source == key))
        for limit, locked in ((35, set()), (60, {"zip"})):
            denied = Network({}, [replace(k, capacity=limit) for k in links], [])
            request.locked_prototypes = locked
            expand(denied, request, request.prototype_snapshot)
            self.assertTrue(denied.diagnostics)

    def test_shared_ports_enable_strict_power_budget_and_reject_tampering(self):
        request = request_with_junctions()
        request["targets"] = {"B": 2}
        request["rules"]["machines"][0]["power"] = 10
        request["rules"]["recipes"][0]["outputs"]["Water"] = 160
        request.update(budget_mode="strict", budget={"power": 15}, layout_iterations=1200)
        result = generate_from_dict(request)
        self.assertTrue(result["blueprint_code"], result["blueprint_code_diagnostics"])
        self.assertEqual(result["plan"]["machines_by_type"], {"source": 1, "sink": 2})
        bp = Blueprint.from_dict(result["blueprint"])
        self.assertEqual(len(bp.entities), 4)
        self.assertCountEqual([l.flow for l in bp.connections], [80, 80, 160])
        context = PlanningRequest.from_dict(request)
        for change in ("rate", "binding", "topology"):
            bad = Blueprint.from_dict(result["blueprint"])
            if change == "rate":
                bad.connections[-1].flow -= 1
            if change == "binding":
                bad.entities[-1].prototype = "other"
            if change == "topology":
                bad.metadata.pop("shared_ports")
            with self.assertRaises(BlueprintCodeError):
                encode_blueprint(bad, context)

    def test_inactive_ports_cannot_silently_connect(self):
        snapshot = request_with_junctions()["rules"]["prototype_snapshot"]
        source = Entity("a", "source")
        sink = Entity("b", "sink", x=3, y=2)
        bp = Blueprint(8, 8, 1, [source, sink])
        self.assertIsNotNone(check_contacts(bp, snapshot))
        snapshot["machines"]["source"]["rotations"][0]["ports"][0]["transport_only"] = True
        self.assertIsNone(check_contacts(bp, snapshot))
        snapshot["mini_zips"]["Pipe"]["rotations"][0]["ports"][0]["dir"] = "Input"
        with self.assertRaises(ValueError):
            validate_snapshot(snapshot)

    def test_branch_assembly_and_compaction_recheck_all_paths(self):
        variants = {}
        for key in "ab":
            variants[key] = [Entity(key, "source", width=2, length=2, recipe="one",
                                    ports=[Port("out", (1, 0, 0), 1)])]
        variants["c"] = [Entity("c", "sink", length=3, recipe="two", ports=[
            Port("i1", direction=3), Port("i2", (0, 2, 0), 3)])]
        links = [Link(key, "c", 0, i, "Water", 10, "PipeT1", 60) for i, key in enumerate("ab")]
        network = Network(variants, links, [])
        initial, used = assemble(network, 10, 10, 100)
        self.assertIsNotNone(initial)
        self.assertLessEqual(used, 100)
        trial, used = squeeze(network, initial, 50)
        self.assertLessEqual(used, 50)
        self.assertLessEqual(trial.score, initial.score)
        self.assertEqual(set(trial.paths), set(links))
        self.assertTrue(_route(trial.machines, links, 10, 10))
