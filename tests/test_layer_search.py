from copy import deepcopy
from dataclasses import replace
from math import inf
import os
import unittest

from coi_blueprint.blueprint import Blueprint, Connection, Entity, Port
from coi_blueprint.compact import _route
from coi_blueprint.elevation import belt_profile, escape, max_level, pillars, ramp, transport_rule
from coi_blueprint.layer_search import improve, route
from coi_blueprint.geometry import GeometryValidator
from coi_blueprint.native import Link, Network
from coi_blueprint.production import PlanningRequest
from tests.test_native_layout import native_request


def rules():
    return {"transport_geometry": {"PipeT2": {
        "can_go_up_down": True, "z_step_length": 0, "needs_pillars": True,
        "needs_pillars_at_ground": True, "max_pillar_height": 6, "max_pillar_support_radius": 4,
    }}}


def crossing(extra=False):
    # 两条没有共用设备或接头的链，端口四向朝内。
    pieces = {}
    for name, x, y, d in [("a", 0, 2, 1), ("b", 4, 2, 3), ("c", 2, 0, 2), ("d", 2, 4, 0)]:
        pieces[name] = Entity(name, "unit", x=x, y=y, recipe="convert",
                              ports=[Port("mouth", direction=d)], metadata={"native_bounds": [0]*4})
    if extra:
        pieces["e"] = Entity("e", "aux", x=5, y=0, recipe="service")
    links = [Link("a", "b", 0, 0, "alpha", 1, "FlatConveyor", 60),
             Link("c", "d", 0, 0, "beta", 1, "PipeT2", 60)]
    return pieces, Network({k: [v] for k, v in pieces.items()}, links, [])


class LayerSearchTests(unittest.TestCase):
    def test_pipes_and_both_belt_shapes_cross_above_other_layers(self):
        from collections import defaultdict
        from coi_blueprint.layer_search import _bridge

        for name, step in (("PipeT2", 0), ("FlatConveyorT1", 2), ("LooseMaterialConveyor", 2)):
            rule = dict(rules()["transport_geometry"]["PipeT2"], z_step_length=step)
            snapshot = {"transport_geometry": {name: rule}}
            self.assertEqual(max_level(transport_rule(snapshot, name)), 5)
            directions = ((1, 0), (-1, 0)) if step else None
            for height in (1, 2, 5, 6):
                with self.subTest(transport=name, height=height):
                    # 单格宽走廊，中间已有连续多层的横向运输。
                    layers = defaultdict(set, {z: {(12, 0)} for z in range(height)})
                    path = _bridge((0, 0), (24, 0), directions, rule, set(), layers, (0, 0, 25, 1))
                    if height > 5:
                        self.assertIsNone(path)
                    else:
                        self.assertIn((12, 0, height), path)
                        self.assertEqual(max(z for x, y, z in path), height)
                        self.assertIn((12, 0), layers[height])
        self.assertIsNone(transport_rule(snapshot, "MoltenMetalChannel"))

    def test_belt_ramp_clearance_includes_both_edges_and_the_middle_three_layers(self):
        path = [*ramp((0, 0), (1, 0), 2), (5, 0, 2), *reversed(ramp((10, 0), (-1, 0), 2))]
        pivots, cells, columns = belt_profile(path)
        self.assertEqual(pivots, [(0, 0, 0), (4, 0, 2), (6, 0, 2), (10, 0, 0)])
        self.assertEqual(len(columns), 11)
        self.assertEqual([{z for x, _, z in cells if x == i} for i in range(6)],
                         [{0, 1}, {0, 1}, {0, 1, 2}, {1, 2}, {1, 2}, {2}])
        with self.assertRaises(ValueError):
            belt_profile([path[0], *path[2:]])

    def test_only_verified_pipe_can_cross(self):
        machines, network = crossing()
        flat, pipe = network.links
        self.assertIsNone(_route(machines, network.links, 5, 5))
        self.assertIsNone(route(machines, network.links, inf, inf, {}, {}))
        trial = route(machines, [pipe, flat], 5, 5, rules(), {})
        self.assertEqual(trial.score[:2], (25, 0))
        self.assertEqual(trial.heights, {pipe: [0, 1, 1, 1, 0]})
        self.assertIn((2, 2), trial.paths[flat])
        self.assertIn((2, 2), trial.paths[pipe])
        self.assertIsNone(route(machines, network.links, 4, 5, rules(), {}))
        fake = replace(pipe, transport="MovableBelt")
        snapshot = rules()
        snapshot["transport_geometry"][fake.transport] = snapshot["transport_geometry"]["PipeT2"]
        self.assertIsNone(route(machines, [fake, flat], inf, inf, snapshot, {}))
        for field, value in (("can_go_up_down", False), ("z_step_length", 2), ("max_pillar_height", 1)):
            snapshot = rules()
            snapshot["transport_geometry"]["PipeT2"][field] = value
            self.assertIsNone(route(machines, network.links, inf, inf, snapshot, {}))

    def test_collision_is_checked_in_three_dimensions(self):
        machines, network = crossing()
        trial = route(machines, network.links, 5, 5, rules(), {})
        bp = Blueprint(5, 5, 2, list(machines.values()), metadata={"layout_mode": "native_snapshot"})
        for link in network.links:
            xy = trial.paths[link]
            path = [machines[link.source].position,
                    *((x, y, z) for (x, y), z in zip(xy, trial.heights.get(link, [0]*len(xy)))),
                    machines[link.target].position]
            bp.connections.append(Connection(link.source, link.source, "mouth", link.target, "mouth",
                                              path, transport=link.transport))
        def issues():
            return {e.code for e in GeometryValidator().validate(bp, snapshot=rules()).issues}
        self.assertFalse(issues())
        pipe = bp.connections[1]
        lifted = pipe.path
        pipe.path = [(2, y, 0) for y in range(5)]
        self.assertIn("route_overlap", issues())
        pipe.path = lifted
        pipe.transport = "FlatConveyor"
        self.assertIn("native_route", issues())
        pipe.transport = "PipeT2"
        bp.entities.append(Entity("machine", "tower", x=2, y=2))
        self.assertIn("path_collision", issues())

    def test_shorten_a_detour_even_without_moving_the_machines(self):
        machines, network = crossing()
        previous = _route(machines, network.links, inf, inf)
        self.assertEqual(previous.score[0], 30)
        trial, used = improve(previous, network, inf, inf, rules(), {}, 1)
        self.assertEqual(used, 1)
        self.assertEqual(trial.score[:2], (25, 0))
        self.assertEqual(trial.machines, previous.machines)

    def test_cut_reroutes_without_changing_the_input(self):
        machines, network = crossing(extra=True)
        previous = _route(machines, network.links, inf, inf)
        self.assertEqual(previous.score[0], 30)
        original = deepcopy(previous)
        trial, used = improve(previous, network, inf, inf, rules(), {}, 100)
        self.assertLessEqual(used, 100)
        self.assertLess(trial.score[0], previous.score[0])
        self.assertEqual(previous, original)
        self.assertEqual(set(trial.paths), set(network.links))
        self.assertEqual(improve(previous, network, inf, inf, {}, {}, 100), (previous, 0))
        self.assertEqual(improve(previous, network, inf, inf, rules(), {}, 0), (previous, 0))

    def test_spans_and_intermediate_support(self):
        path = [(0, 0, 0), *((x, 0, 1) for x in range(11)), (10, 0, 0)]
        self.assertEqual(pillars(path, 4, {(9, 0)}), [(0, 0), (8, 0), (10, 0)])
        with self.assertRaises(ValueError):
            pillars(path, 4, {(x, 0) for x in range(1, 10)})
        bounds = (0, 0, 11, 11)
        self.assertFalse(escape((5, 5), set(), bounds, 5))
        self.assertTrue(escape((5, 5), set(), bounds, 6))
        self.assertFalse(escape((5, 5), {(5, 5)}, bounds, 9))

    def test_real_rules_default_to_deep_search_and_keep_explicit_budget(self):
        request = native_request()
        self.assertEqual(PlanningRequest.from_dict(request).preferences["layout_iterations"], 30_000)
        request["layout_iterations"] = 300
        self.assertEqual(PlanningRequest.from_dict(request).preferences["layout_iterations"], 300)

    @unittest.skipUnless(os.environ.get("COI_LOCAL_INTEGRATION") == "1", "需要原版快照")
    def test_repeated_branches_against_player_cases(self):
        from coi_blueprint.layout import generate_from_dict
        from tools.compare_layouts import ALL_CASES, balance_errors, request_for
        for key, limit in (("542.15", 732), ("542.16", 732), ("425.1", 1164)):
            with self.subTest(key=key):
                case = ALL_CASES[key]
                result = generate_from_dict(request_for(case, 3000))
                self.assertTrue(result["report"]["valid"], result["report"])
                self.assertTrue(result["blueprint_code"], result["blueprint_code_diagnostics"])
                self.assertEqual(balance_errors(case, result["plan"]), [])
                self.assertEqual(result["plan"]["machines_by_type"], case.counts)
                self.assertLessEqual(result["footprint"]["area"], limit)
