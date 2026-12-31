import unittest
from copy import deepcopy
from dataclasses import replace
from itertools import permutations
from math import inf
from unittest.mock import patch

from coi_blueprint.blueprint import Entity, Port
from coi_blueprint.branch_packing import improve, pair_repeats
from coi_blueprint.compact import _route
from coi_blueprint.native import Link, Network


def branches(count=1, *, merge=False):
    variants, reflections, links = {}, {}, []
    for i in range(count):
        trunk = f"trunk-{i}"
        hub = f"hub-{i}"
        variants[trunk] = [Entity(trunk, "trunk", recipe="base", ports=[Port("link", direction=3)])]
        variants[hub] = [Entity(hub, "crossing", ports=[Port(str(d), direction=d) for d in order])
                         for order in permutations(range(4), 3)]
        links.append(Link(trunk, hub, 0, 0, "gas", 6, "pipe", 10, True))
        for j in range(2):
            head, end = f"stage-{i}-{j}", f"out-{i}-{j}"
            variants[head] = [Entity(head, "stage", recipe="prepare", width=2, ports=[Port("p", (1, 0, 0), 1)])]
            variants[end] = [Entity(end, "stage2", recipe="combine", width=2,
                                    ports=[Port("p", direction=3), Port("s", (1, 0, 0), 2)])]
            reflections[end] = [replace(variants[end][0], mirror=True,
                                        ports=[Port("p", direction=3), Port("s", (1, 0, 0), 0)])]
            links.append(Link(head, end, 0, 0, "ore", 2, "belt", 10))
            links.append(Link(hub, end, j + 1, 1, "gas", 3, "pipe", 10, True))
    if merge:
        links = [replace(m, source=m.target, output=m.input, target=m.source, input=m.output)
                 if m.material == "gas" else m for m in links]
    return Network(variants, links, [], reflections)


class BranchPackingTests(unittest.TestCase):
    def test_fan_and_merge_use_real_mirrored_poses(self):
        for merge in (True, False):
            with self.subTest(merge=merge):
                network = branches(merge=merge)
                untouched = deepcopy(network)
                result, used = improve(network, inf, inf, None, 300)
                self.assertLessEqual(used, 300)
                self.assertIsNotNone(result)
                self.assertEqual(network, untouched)
                self.assertEqual(set(result.paths), set(network.links))
                self.assertEqual(set(result.machines), set(network.variants))
                self.assertEqual(result, _route(result.machines, network.links, inf, inf))
                self.assertTrue(any(e.mirror for e in result.machines.values()))
                network.reflections.clear()
                self.assertIsNone(improve(network, inf, inf, None, 300)[0])

    def test_pair_blocks_with_and_without_an_unpaired_component(self):
        for n in (3, 4, 5):
            with self.subTest(n=n):
                network = branches(n, merge=n % 2 == 0)
                result, used = pair_repeats(network, inf, inf, 500)
                self.assertLessEqual(used, 500)
                self.assertEqual(set(result.machines), set(network.variants))
                self.assertEqual(result, _route(result.machines, network.links, inf, inf))
                self.assertIsNone(pair_repeats(network, 1, 1, 500)[0])
        self.assertEqual(pair_repeats(branches(2), inf, inf, 500), (None, 0))

    def test_combined_layout_enforces_limits_and_preserves_incumbent(self):
        network = branches(2)
        result, used = improve(network, inf, inf, None, 500)
        self.assertIsNotNone(result)
        self.assertEqual(set(result.paths), set(network.links))
        self.assertEqual(result, _route(result.machines, network.links, inf, inf))
        self.assertIsNone(improve(network, 2, 2, None, 500)[0])
        self.assertEqual(improve(network, inf, inf, result, 0), (result, 0))
        with patch("coi_blueprint.branch_packing._route", wraps=_route) as router:
            new, used = improve(network, inf, inf, result, 15)
            self.assertLessEqual(router.call_count, used)
            self.assertLessEqual(used, 15)
            self.assertIs(result, new)

    def test_reject_nonmatching_or_duplicate_edges(self):
        network = branches()
        network.links.append(network.links[0])
        self.assertEqual(improve(network, inf, inf, None, 500), (None, 0))
        network = branches()
        network.variants["out-0-0"][0].prototype = "different"
        self.assertEqual(improve(network, inf, inf, None, 500), (None, 0))

    def test_interleaved_trunks_rotate_to_fit_a_tall_plot(self):
        network = branches(2)
        for poses in (network.variants, network.reflections):
            for options in poses.values():
                if not options[0].recipe:
                    continue
                for rotation in range(1, 4):
                    last = options[-1]
                    ports = [
                        replace(p, offset=(last.length-p.offset[1]-1, p.offset[0], 0),
                                direction=(p.direction+1) % 4) for p in last.ports
                    ]
                    options.append(replace(last, width=last.length, length=last.width,
                                           rotation=rotation, ports=ports))

        with patch("coi_blueprint.branch_packing._combine", return_value=[]):
            result, used = improve(network, 3, 12, None, 500)
            self.assertLessEqual(used, 500)
            self.assertIsNotNone(result)
            self.assertEqual(result.bounds, (0, 0, 3, 12))
            self.assertEqual(result, _route(result.machines, network.links, 3, 12))
            self.assertEqual(set(result.paths), set(network.links))
            self.assertIsNone(improve(network, 3, 11, None, 500)[0])

    def test_full_routing_failure_never_exposes_partial_solution(self):
        network = branches(2)

        def local_only(machines, links, width, length, **kwargs):
            if len(machines) == len(network.variants):
                return None
            return _route(machines, links, width, length, **kwargs)

        with patch("coi_blueprint.branch_packing._route", side_effect=local_only):
            result, used = improve(network, inf, inf, None, 100)
            self.assertIsNone(result)
            self.assertLessEqual(used, 100)
