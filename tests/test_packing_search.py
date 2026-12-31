import unittest
from dataclasses import replace
from math import inf
from unittest.mock import patch

from coi_blueprint.blueprint import Entity, Port
from coi_blueprint.compact import _route
from coi_blueprint.native import Link, Network
from coi_blueprint.packing_search import improve


def lanes(count=2, *, direct=False):
    variants, links = {}, []
    for i in range(count):
        for role, side in (("source", 1), ("sink", 3)):
            key = f"{role}{i}"
            variants[key] = [Entity(key, role, recipe=role, rotation=angle,
                                    ports=[Port("p", direction=side+angle)]) for angle in (0, 2)]
        links.append(Link(f"source{i}", f"sink{i}", 0, 0, "m", 4+i, "PipeT1", 60, adjacent=direct))
    return Network(variants, links, [])


class PackingSearchTests(unittest.TestCase):
    def check_candidate(self, network, best):
        self.assertFalse(best.area_proven)
        self.assertEqual(set(best.machines), set(network.variants))
        self.assertEqual(set(best.paths), set(network.links))
        occupied = []
        for key, e in best.machines.items():
            self.assertIn(replace(e, x=0, y=0), network.variants[key])
            occupied.extend((x, y) for x in range(e.x, e.x+e.width) for y in range(e.y, e.y+e.length))
        occupied.extend(cell for path in best.paths.values() for cell in path)
        self.assertEqual(len(occupied), len(set(occupied)))
        self.assertEqual(best, _route(best.machines, network.links, inf, inf))

    def test_paired_copies_have_their_own_paths(self):
        for count in (3, 4):
            with self.subTest(count=count):
                network = lanes(count)
                best, used = improve(network, 3, count, None, 100)
                self.assertLessEqual(used, 100)
                self.check_candidate(network, best)
                self.assertEqual(best.score[:3], (3*count, count-3, 2*count))

    def test_branching_lanes_use_tall_box_when_quarter_turn_is_missing(self):
        network = lanes()
        for i in range(2):
            extra = f"extra{i}"
            network.variants[extra] = [
                Entity(extra, "sink", recipe="sink", rotation=angle, ports=[Port("p", direction=3+angle)])
                for angle in (0, 2)
            ]
            for e in network.variants[f"source{i}"]:
                e.length = 2
                e.ports = [Port(str(j), (0, j ^ (e.rotation//2), 0), 1+e.rotation)
                           for j in (0, 1)]
            network.links.append(Link(f"source{i}", extra, 1, 0, "m", 3, "PipeT1", 60))
        best, _ = improve(network, inf, inf, None, 300)
        self.check_candidate(network, best)
        self.assertEqual(best.score[:3], (12, 1, 8))

    def test_direct_incumbent_is_improved_at_equal_area(self):
        network = lanes(direct=True)
        original = {key: replace(options[0], x=i) for i, (key, options) in enumerate(network.variants.items())}
        previous = _route(original, network.links, inf, inf)
        self.assertEqual(previous.score[:2], (4, 3))
        best, _ = improve(network, inf, inf, previous, 100)
        self.check_candidate(network, best)
        self.assertEqual(best.score[:3], (4, 0, 2))
        self.assertFalse(any(best.paths.values()))
        self.assertEqual(previous.score[:2], (4, 3))
        self.assertFalse(previous.area_proven)
        self.assertIs(improve(network, inf, inf, best, 100)[0], best)

    def test_mixed_assembly_preserves_standalone_equipment(self):
        network = lanes()
        network.variants["extra"] = [Entity("extra", "type", length=2)]
        best, _ = improve(network, 4, 2, None, 100)
        self.check_candidate(network, best)
        self.assertEqual(best.score[:2], (8, 2))
        self.assertIsNone(improve(network, 3, 2, None, 100)[0])

    def test_only_back_to_back_gaps_close(self):
        network = Network({}, [], [])
        machines = {}
        for i, y in enumerate((0, 4, 10, 14, 20, 24)):
            key, side = f"station{i}", 2*(i % 2)
            ports = [Port(str(x), (x, side, 0), side) for x in range(3)]
            entity = Entity(key, key, width=3, length=3, ports=ports)
            network.variants[key] = [entity]
            machines[key] = replace(entity, y=y)
        previous = _route(machines, [], 3, 27)
        best, used = improve(network, 3, 27, previous, 100)
        self.assertLessEqual(used, 100)
        self.assertEqual(previous.score[0], 81)
        self.assertEqual(best.bounds, (0, 0, 3, 24))
        self.check_candidate(network, best)

    def test_stagger_middle_band_and_reroute_between_halves(self):
        # 上下两台长设备分别需要左、右端的空格。整行移动会堵口，错开中间两台则可少一行。
        poses = [
            Entity("top", "top", width=5, ports=[Port("p", direction=2), Port("q", direction=0)]),
            Entity("source", "source", y=2, width=2, ports=[Port("p", (1, 0, 0), 1)]),
            Entity("sink", "sink", x=3, y=2, width=2, ports=[Port("p", direction=3)]),
            Entity("bottom", "bottom", y=4, width=5,
                   ports=[Port("p", (4, 0, 0), 0), Port("q", (4, 0, 0), 2)]),
        ]
        network = Network({e.id: [replace(e, x=0, y=0)] for e in poses},
                          [Link("source", "sink", 0, 0, "m", 1, "PipeT1", 60)], [])
        previous = _route({e.id: e for e in poses}, network.links, 5, 5)
        best, used = improve(network, 5, 5, previous, 100)
        self.assertLessEqual(used, 100)
        self.assertEqual(previous.score[:3], (25, 0, 2))
        self.assertEqual(best.score[:3], (20, 1, 3))
        self.check_candidate(network, best)

    def test_face_to_face_contact_requires_permission(self):
        self.assertIsNone(improve(lanes(), 2, 2, None, 100)[0])
        network = lanes(direct=True)
        self.check_candidate(network, improve(network, 2, 2, None, 100)[0])

    def test_subproblem_success_does_not_bypass_global_routing(self):
        network = lanes(4)

        def reject_combined(machines, links, width, length):
            if len(machines) < 8:
                return _route(machines, links, width, length)
            return None

        with patch("coi_blueprint.packing_search._route", side_effect=reject_combined):
            self.assertIsNone(improve(network, inf, inf, None, 100)[0])

    def test_empty_budget_and_repeated_port_preserve_incumbent(self):
        network = lanes()
        best, _ = improve(network, inf, inf, None, 100)
        self.assertEqual(improve(network, inf, inf, best, 0), (best, 0))
        for budget in range(1, 10):
            with patch("coi_blueprint.packing_search._route", wraps=_route) as route:
                found, used = improve(network, inf, inf, best, budget)
                self.assertIs(found, best)
                self.assertLessEqual(used, budget)
                self.assertLessEqual(route.call_count, used)
        network.links.append(network.links[0])
        self.assertEqual(improve(network, inf, inf, best, 100), (best, 0))
