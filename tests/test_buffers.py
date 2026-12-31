import os
import unittest
from collections import Counter, defaultdict
from copy import deepcopy
from types import SimpleNamespace

from coi_blueprint.blueprint import Blueprint
from coi_blueprint.buffers import attach
from coi_blueprint.junctions import expand
from coi_blueprint.native import Network
from tests.test_junctions import request_with_junctions
from coi_blueprint.blueprint_code import BlueprintCodeError, encode_blueprint
from coi_blueprint.layout import generate_from_dict
from coi_blueprint.production import PlanningRequest
from tests.test_native_layout import native_request


def buffered_request():
    request = native_request()
    request.pop("rectangle")
    request["layout_iterations"] = 3000
    snapshot = request["rules"]["prototype_snapshot"]
    snapshot["products"] = {k: {"type": "FluidProductProto", "is_recyclable": False} for k in ("B", "C", "Water")}
    rotations = []
    for d, (dx, dy) in enumerate(((1, 0), (0, 1), (-1, 0), (0, -1))):
        ports = [{"name": name, "dir": role, "shape": "IoPortShape_Pipe", "x": sign*dx, "y": sign*dy,
                  "z": 0, "dx": sign*dx, "dy": sign*dy, "transport_only": False}
                 for name, role, sign in (("A", "Input", -1), ("X", "Output", 1))]
        rotations.append(dict(rot=d, l=-1, r=1, b=-1, t=1, ports=ports,
                              cells=[[x, y] for x in range(-1, 2) for y in range(-1, 2)]))
    snapshot["storages"] = {"tank": {"products": ["B", "C", "Water"], "rotations": rotations}}
    return request


def boundary(bp):
    used = {(c.source_entity, c.source_port) for c in bp.connections}
    used.update((c.target_entity, c.target_port) for c in bp.connections)
    return [(e, p) for e in bp.entities for p in e.ports if (e.id, p.id) not in used]


def collect(rates, side="inputs", locked=(), balance=False):
    snapshot = request_with_junctions()["rules"]["prototype_snapshot"]
    snapshot["storages"] = {}
    for name, count in (("small", 2), ("large", 4)):
        ports = [dict(name=f"{role}{i}", x=x, y=i, dx=dx, dy=0, z=0, shape="Pipe", dir=role)
                 for x, dx, role in ((0, -1, "Input"), (count, 1, "Output")) for i in range(count)]
        view = dict(rot=0, l=0, r=count, b=0, t=count, ports=ports)
        snapshot["storages"][name] = dict(products=["Water"], rotations=[view])
    if balance:
        ports = [dict(name=f"{i}-{j}", x=i, y=j, z=0, dx=2*i-1, dy=0, shape="Pipe", dir="Any",
                      transport_only=True) for i in range(2) for j in range(2)]
        snapshot["balancers"] = {"Zipper_IoPortShape_Pipe": dict(rotations=[
            dict(rot=0, l=0, r=1, b=0, t=1, ports=ports)])}
    request = SimpleNamespace(preferences={"transport_tier": 1}, product_shapes={"Water": "Pipe"},
                              locked_prototypes=locked)
    remaining = {(str(i), side, "Water"): rate for i, rate in enumerate(rates)}
    slots = {k: [(side, "Water")] for k, _, _ in remaining}
    net = Network({}, [], [])
    attach(request, snapshot, remaining, slots, defaultdict(set), net.links, net.variants, net.diagnostics, True)
    expand(net, request, snapshot)
    return net, [poses[0] for poses in net.variants.values() if "stored_product" in poses[0].metadata]


class SharedStorageTests(unittest.TestCase):
    def test_multiple_machines_share_a_single_store_in_both_directions(self):
        for side in ("inputs", "outputs"):
            net, stores = collect([10]*6, side)
            self.assertFalse(net.diagnostics)
            self.assertEqual([e.prototype for e in stores], ["small"])
            self.assertEqual(stores[0].metadata["external_ports"], 1)
            self.assertEqual(stores[0].metadata["buffer_rate"], 60)
            for key in net.variants:
                if key.startswith("junction-"):
                    self.assertEqual(sum(l.rate for l in net.links if l.source == key),
                                     sum(l.rate for l in net.links if l.target == key))
            self.assertEqual(sum(l.source.isdigit() or l.target.isdigit() for l in net.links), 6)
            self.assertTrue(any(key.startswith("junction-") for key in net.variants))
            self.assertTrue(all(l.rate <= l.capacity for l in net.links))

    def test_exact_capacity_split_and_second_store_only_above_maximum(self):
        # 3×40 无法整分成两条 60。允许拆一条支路并在对端合流。
        for side in ("inputs", "outputs"):
            net, stores = collect([40]*3, side)
            self.assertFalse(net.diagnostics)
            self.assertEqual(len(stores), 1)
            self.assertEqual(stores[0].metadata["external_ports"], 2)
            self.assertEqual(sorted(l.rate for l in net.links if stores[0].id in (l.source, l.target)), [60, 60])
            for i in range(3):
                self.assertEqual(sum(l.rate for l in net.links if str(i) in (l.source, l.target)), 40)
        for rates, expected in (([30]*4, ["small"]), ([60]*4, ["large"]), ([60]*4+[1], ["large", "small"])):
            net, stores = collect(rates)
            self.assertFalse(net.diagnostics)
            self.assertCountEqual([s.prototype for s in stores], expected)
            self.assertEqual(sum(s.metadata["buffer_rate"] for s in stores), sum(rates))
        self.assertEqual(len(collect([60]*4, locked={"large"})[1]), 2)
        net, stores = collect([100])
        self.assertEqual(len(stores), 1)
        self.assertEqual({l.input: l.rate for l in net.links}, {0: 60, 1: 40})

    def test_locked_junctions_use_balancer_or_independent_ports(self):
        net, stores = collect([12]*4, locked={"zip"}, balance=True)
        self.assertEqual(len(stores), 1)
        self.assertTrue(any(p[0].prototype == "Zipper_IoPortShape_Pipe" for p in net.variants.values()))
        net, stores = collect([12]*4, locked={"zip", "large", "Zipper_IoPortShape_Pipe"}, balance=True)
        self.assertEqual(len(stores), 2)
        self.assertEqual(len(net.variants), 2)
        self.assertFalse(net.diagnostics)


class BufferTests(unittest.TestCase):
    def test_only_actual_boundary_flows_get_stores_and_count_in_xy(self):
        data = buffered_request()
        # Water 由内部产生，只有 B 和副产物 C 要出厂。
        result = generate_from_dict(data)
        self.assertTrue(result["blueprint_code"], result["blueprint_code_diagnostics"])
        bp = Blueprint.from_dict(result["blueprint"])
        self.assertEqual(Counter(p.material for _, p in boundary(bp)), {"B": 1, "C": 1})
        for e, port in boundary(bp):
            self.assertEqual(e.prototype, "tank")
            self.assertEqual(e.metadata["stored_product"], port.material)
            self.assertEqual(e.metadata["buffer_side"], "outputs")
            self.assertEqual(e.metadata["buffer_rate"], result["plan"]["net_outputs"][port.material])
        self.assertEqual(result["footprint"]["machine_area"], 3*5 + 3*4 + 2*3*3)
        cells = [(x, y) for e in bp.entities for x in range(e.x, e.x+e.width) for y in range(e.y, e.y+e.length)]
        cells.extend((x, y) for c in bp.connections for x, y, z in c.path)
        self.assertEqual((max(x for x, y in cells)+1, max(y for x, y in cells)+1), (bp.width, bp.length))
        self.assertEqual(bp.width * bp.length, result["footprint"]["area"])
        request = PlanningRequest.from_dict(data)
        for key, value in (("stored_product", "Water"), ("buffer_side", "inputs"), ("buffer_rate", 1000)):
            bad = deepcopy(bp)
            boundary(bad)[0][0].metadata[key] = value
            with self.subTest(key=key), self.assertRaises(BlueprintCodeError):
                encode_blueprint(bad, request)
        bp.entities.remove(boundary(bp)[0][0])
        with self.assertRaises(BlueprintCodeError):
            encode_blueprint(bp, request)

    def test_actual_external_supply_replaces_source_with_input_buffer(self):
        data = buffered_request()
        data["external_supply"] = {"Water": 80}
        result = generate_from_dict(data)
        self.assertTrue(result["blueprint_code"], result["blueprint_code_diagnostics"])
        bp = Blueprint.from_dict(result["blueprint"])
        self.assertEqual({p.material: e.metadata["buffer_side"] for e, p in boundary(bp)},
                         {"B": "outputs", "C": "outputs", "Water": "inputs"})
        self.assertFalse(any(e.prototype == "source" for e in bp.entities))

    def test_unstorable_or_unlocked_wrong_product_cannot_silently_bypass_buffer(self):
        data = buffered_request()
        data["rules"]["prototype_snapshot"]["storages"]["tank"]["products"].remove("C")
        result = generate_from_dict(data)
        self.assertFalse(result["blueprint_code"])
        self.assertIn("C 没有可用", str(result["blueprint_code_diagnostics"]))

    @unittest.skipUnless(os.environ.get("COI_LOCAL_INTEGRATION") == "1", "需要本机构建和仓库快照")
    def test_steel_internal_molten_and_local_exhaust(self):
        from tools.compare_layouts import ALL_CASES, request_for

        data = request_for(ALL_CASES["542.15"], 3000)
        del data["preferences"]["buffer_io"]
        result = generate_from_dict(data)
        self.assertTrue(result["blueprint_code"], result["blueprint_code_diagnostics"])
        bp = Blueprint.from_dict(result["blueprint"])
        plan = result["plan"]
        self.assertEqual(plan["gross_rates"]["Product_Exhaust"], 192)
        self.assertEqual(plan["net_outputs"]["Product_Virtual_PollutedAir"], 96)
        self.assertNotIn("Product_Exhaust", plan["net_outputs"])
        self.assertTrue(any("Molten" in c.material for c in bp.connections))
        self.assertTrue(all(bp.entity(c.target_entity).prototype == "SmokeStack"
                            for c in bp.connections if c.material == "Product_Exhaust"))
        self.assertEqual(sum(c.flow for c in bp.connections if c.material == "Product_Exhaust"), 192)
        totals = {"inputs": Counter(), "outputs": Counter()}
        self.assertEqual(sum("stored_product" in e.metadata for e in bp.entities), 6)
        junctions = [e for e in bp.entities if e.prototype.startswith("MiniZip_")]
        self.assertTrue(junctions)
        for node in junctions:
            incoming = [c.flow for c in bp.connections if c.target_entity == node.id]
            outgoing = [c.flow for c in bp.connections if c.source_entity == node.id]
            self.assertGreaterEqual(len(incoming)+len(outgoing), 3)
            self.assertAlmostEqual(sum(incoming), sum(outgoing))
        for e, p in boundary(bp):
            self.assertEqual(e.metadata["stored_product"], p.material)
            totals[e.metadata["buffer_side"]][p.material] += e.metadata["buffer_rate"]/e.metadata["external_ports"]
        self.assertEqual(totals["inputs"], plan["external_inputs"])
        self.assertEqual(totals["outputs"], {k: v for k, v in plan["net_outputs"].items() if "Virtual" not in k})
        self.assertLessEqual(result["footprint"]["area"], 1700)
