from copy import deepcopy
import unittest

from coi_blueprint.blueprint import Blueprint
from coi_blueprint.blueprint_code import BlueprintCodeError, encode_blueprint
from coi_blueprint.flow_search import materialize
from coi_blueprint.layout import LayoutOptions, _build_entities, generate_request
from coi_blueprint.native import build_network, layout_production
from coi_blueprint.production import PlanningRequest
from coi_blueprint.prototypes import validate_snapshot
from tests.test_native_layout import native_request


def lift_request():
    data = native_request()
    del data["rectangle"]
    data["rules"]["product_shapes"]["Water"] = "FlatConveyor"
    snapshot = data["rules"]["prototype_snapshot"]
    snapshot["max_port_per_60"] = 200
    snapshot["transports"] = {"FlatConveyorT3": 200}
    snapshot["transport_geometry"] = {
        "FlatConveyorT3": dict(can_go_up_down=True, z_step_length=2, needs_pillars=True,
                               needs_pillars_at_ground=False, max_pillar_support_radius=4, max_pillar_height=6)
    }
    for machine in snapshot["machines"].values():
        for p in machine["rotations"][0]["ports"]:
            if p["name"] in ("E", "W"):
                p.update(shape="FlatConveyor", transport_only=False)
    lifts = snapshot["lifts"] = {}
    for up in (True, False):
        rotations = []
        for rot, (dx, dy) in enumerate(((1, 0), (0, 1), (-1, 0), (0, -1))):
            ports = [dict(name="A" if i == 0 else "X", dir="Input" if up == (i == 0) else "Output",
                          shape="FlatConveyor", transport_only=False, x=i*dx, y=i*dy, z=i*2,
                          dx=dx*(2*i-1), dy=dy*(2*i-1)) for i in (0, 1)]
            rotations.append(dict(rot=rot, l=min(0, dx), r=max(0, dx), b=min(0, dy), t=max(0, dy),
                                  cells=[[0, 0], [dx, dy]], ports=ports))
        lifts["LiftIoPortShape_FlatConveyor"+("_2" if up else "__2")] = dict(capacity=100, rotations=rotations)
    return PlanningRequest.from_dict(data)


class LiftTests(unittest.TestCase):
    def test_high_inlet_has_a_real_lift_and_fails_closed_if_locked_or_overloaded(self):
        request = lift_request()
        request.buffer_io = True
        snapshot = request.prototype_snapshot
        snapshot["products"] = {k: dict(type="VirtualProductProto", is_recyclable=False) for k in ("B", "C")}
        snapshot["products"]["Water"] = dict(type="CountableProductProto", is_recyclable=False)
        snapshot["storages"] = {}
        snapshot["machines"]["sink"]["rotations"][0]["ports"][1]["z"] = 2
        validate_snapshot(snapshot)
        before = deepcopy(snapshot)
        proto = "LiftIoPortShape_FlatConveyor_2"
        result = generate_request(request)
        self.assertTrue(result["blueprint_code"], result["blueprint_code_diagnostics"])
        self.assertEqual(snapshot, before)
        bp = Blueprint.from_dict(result["blueprint"])
        lift, = [e for e in bp.entities if e.prototype == proto]
        low, high = bp.connections
        self.assertEqual((low.target_entity, high.source_entity), (lift.id, lift.id))
        self.assertEqual([z for _, _, z in high.path], [2, 2])
        self.assertEqual((low.flow, high.flow), (80, 80))
        self.assertEqual(bp.height, 3)
        bad = deepcopy(bp)
        bad.connections[-1].path[-1] = (*high.path[-1][:2], 0)
        with self.assertRaises(BlueprintCodeError):
            encode_blueprint(bad, request)
        bad = deepcopy(bp)
        bad.entities.remove(bad.entity(lift.id))
        with self.assertRaises(BlueprintCodeError):
            encode_blueprint(bad, request)
        for locked, capacity in ((True, 100), (False, 79)):
            with self.subTest(locked=locked):
                request.locked_prototypes = {proto} if locked else set()
                snapshot["lifts"][proto]["capacity"] = capacity
                with self.assertRaises(BlueprintCodeError):
                    encode_blueprint(bp, request)
                failed = generate_request(request)
                self.assertIsNone(failed["blueprint_code"])
                self.assertIn("升降机", failed["blueprint_code_diagnostics"][0])
                if locked:
                    self.assertIn("尚未解锁", failed["blueprint_code_diagnostics"][0])
                self.assertEqual([issue["code"] for issue in failed["report"]["issues"]], ["native_preview"])

    def test_elevated_deck_keeps_flow_and_requires_both_verified_lifts(self):
        request = lift_request()
        plan = layout_production(request)
        entities, _ = _build_entities(request, plan, LayoutOptions(13, 6), template_ports=False)
        net = build_network(request, plan, entities, request.prototype_snapshot)
        link, = net.links
        rows = [[0, 0, 0] if k == link.source else [10, 2, 0] for k in net.variants]
        # 两端直连低口。中间三格 Z=2，下降端的坐标也按从低到高排列。
        rows.append([2, 2, 2, *(3*13+x for x in (3, 4, 9, 8, 5, 6, 7))])
        bp = materialize(net, request, 13, 6, rows)
        self.assertEqual([c.flow for c in bp.connections], [80]*3)
        self.assertEqual([z for _, _, z in bp.connections[1].path], [2]*5)
        self.assertEqual(encode_blueprint(bp, request).transport_count, 1)
        for spans in ([], [[0, 1]], [[0, 6]], [[0, 2], [0, 2]], [[-1, 2]], "invalid"):
            bad = deepcopy(bp)
            bad.metadata["lift_spans"] = spans
            with self.subTest(spans=spans), self.assertRaises(BlueprintCodeError):
                encode_blueprint(bad, request)
        bad = deepcopy(bp)
        bad.connections[1].flow -= 1
        with self.assertRaises(BlueprintCodeError):
            encode_blueprint(bad, request)
        request.prototype_snapshot["lifts"]["LiftIoPortShape_FlatConveyor_2"]["capacity"] = 79
        with self.assertRaises(BlueprintCodeError):
            encode_blueprint(bp, request)

    def test_invalid_ports_and_capacity_rejected_at_snapshot_boundary(self):
        for field in ("dir", "capacity", "z"):
            snapshot = lift_request().prototype_snapshot
            lift = next(iter(snapshot["lifts"].values()))
            if field == "capacity":
                lift[field] = 0
            else:
                lift["rotations"][0]["ports"][0][field] = "Output" if field == "dir" else 3
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "lifts"):
                validate_snapshot(snapshot)
