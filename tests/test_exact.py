import unittest
from dataclasses import replace

from coi_blueprint.blueprint import Entity, Port
from coi_blueprint.compact import _copies, _tile, candidate
from coi_blueprint.exact import exact_search
from coi_blueprint.native import Link, Network


def machine(name, direction, size=1, y=0):
    return Entity(name, name, y=y, width=size, length=size,
                  ports=[Port("p", (size-1, 0, 0), direction)])


def pair(source, target):
    link = Link("A", "B", 0, 0, "m", 10, "PipeT1", 60)
    return Network({"A": [source], "B": [target]}, [link], [])


class ExactSearchTests(unittest.TestCase):
    def test_all_port_directions_on_unit_machines(self):
        for a in range(4):
            for b in range(4):
                with self.subTest(a=a, b=b):
                    network = pair(machine("A", a), machine("B", b))
                    best, _, count = exact_search(network, 3, 3, 50, None)
                    self.assertEqual(count, 1)
                    self.assertTrue(best.area_proven)
                    # 三格矩形只能容纳相向直连。其余方向可用 2×2 转弯或并排。
                    self.assertEqual(best.score[0], 3 if (a-b) % 4 == 2 else 4)

    def test_narrow_box_requires_both_rotated_variants(self):
        network = pair(machine("A", 1), machine("B", 3))
        self.assertIsNone(exact_search(network, 1, 3, 10, None)[0])
        for name, direction in (("A", 2), ("B", 0)):
            rotated = machine(name, direction)
            rotated.rotation = 3
            network.variants[name].append(rotated)
        best, _, count = exact_search(network, 1, 3, 10, None)
        self.assertEqual(count, 1)
        self.assertTrue(best.area_proven)
        self.assertEqual(best.paths[network.links[0]], [(0, 1)])
        self.assertTrue(all(m.rotation == 3 for m in best.machines.values()))

    def test_crossed_terminals_cannot_share_a_transport_cell(self):
        network = pair(machine("A", 1), machine("B", 3))
        network.links.append(Link("A", "B", 1, 1, "n", 10, "PipeT1", 60))
        for name, side in (("A", 1), ("B", 3)):
            device = network.variants[name][0]
            device.length = 2
            device.ports.append(Port("q", (0, 1, 0), side))
        best, _, _ = exact_search(network, 3, 2, 100, None)
        self.assertEqual(best.score[0], 6)
        sink = network.variants["B"][0]
        sink.ports.reverse()
        self.assertIsNone(exact_search(network, 3, 2, 100, None)[0])

    def test_external_ports_require_separate_access(self):
        a, b = machine("A", 1), machine("B", 3)
        a.ports.append(Port("q", (0, 0, 0), 3))
        b.ports.append(Port("q", (0, 0, 0), 1))
        # 两台设备之间留一格时两个外接口冲突，留两格时都能通向外围。
        network = Network({"A": [a], "B": [b]}, [], [])
        self.assertIsNone(exact_search(network, 3, 1, 10, None)[0])
        best, _, _ = exact_search(network, 4, 1, 10, None)
        self.assertEqual(best.score[0], 4)

    def test_external_access_cannot_pass_through_another_terminal(self):
        machines = {
            name: [Entity(name, name, length=3, ports=[
                Port(f"{y}-{side}", (0, y, 0), side) for y in range(3) for side in (1, 3)
            ])] for name in ("A", "B")
        }
        network = Network(machines, [], [])
        # 两列首格填满间隙时，中间端口只能穿过首格。再留一列才有通路。
        self.assertIsNone(exact_search(network, 4, 3, 100, None)[0])
        best, _, _ = exact_search(network, 5, 3, 100, None)
        self.assertEqual(best.score[0], 15)
        self.assertTrue(best.area_proven)

    def test_strict_improvement_of_an_incumbent(self):
        a, b = machine("A", 1), machine("B", 3)
        b.x = 3
        network = pair(a, b)
        previous = candidate({"A": a, "B": b}, {network.links[0]: [(1, 0), (2, 0)]})
        better, _, count = exact_search(network, 4, 1, 10, previous)
        self.assertEqual((better.score[0], count), (3, 1))
        self.assertTrue(better.area_proven)
        _, _, count = exact_search(network, 4, 1, 10, better)
        self.assertEqual(count, 0)

    def test_incomplete_enumeration_preserves_incumbent_without_proof(self):
        for size, limit, proven in ((10, 0, False), (10, 1, False), (10, 100, True), (16, 100, False)):
            with self.subTest(size=size, limit=limit):
                a, b = machine("A", 1, size), machine("B", 1, size, y=size)
                network = pair(a, b)
                previous = candidate({"A": a, "B": b}, {network.links[0]: [(size, y) for y in range(size+1)]})
                best, used, count = exact_search(network, 2*size+2, 2*size, limit, previous)
                self.assertLessEqual(used, limit)
                self.assertEqual(count, 0)
                self.assertEqual(best.score, previous.score)
                self.assertIs(best.area_proven, proven)
                self.assertFalse(previous.area_proven)


class ModuleSearchTests(unittest.TestCase):
    @staticmethod
    def lanes(count=2, source_height=1, sink_height=1, rotate=False, ports=False):
        variants, links = {}, []
        for i in range(count):
            source, sink = f"source-{i}", f"sink-{i}"
            for key, kind, side, height in ((source, "source", 1, source_height), (sink, "sink", 3, sink_height)):
                variants[key] = []
                for turn in ([0, 2] if rotate else [0]):
                    bound = [Port("connected", (0, height-1 if turn else 0, 0), side+turn)]
                    if ports:
                        bound.append(Port("outside", (0, height//2, 0), side+turn+2))
                    variants[key].append(Entity(key, kind, length=height, ports=bound, rotation=turn, recipe=kind))
            links.append(Link(source, sink, 0, 0, "m", 10+i, "PipeT1", 60))
        return Network(variants, links, [])

    def search(self, network, width, length, budget=800):
        stats = dict(iterations=0, feasible=0)
        best = _tile(network, width, length, budget, stats)
        self.assertLessEqual(stats["iterations"], budget)
        self.assertEqual(best is not None, stats["feasible"] > 0)
        if best:
            self.assertEqual(set(best.paths), set(network.links))
            self.assertEqual(set(best.machines), set(network.variants))
            self.assertFalse(best.area_proven)
            occupied = [(x, y) for e in best.machines.values() for x in range(e.x, e.x+e.width)
                        for y in range(e.y, e.y+e.length)]
            occupied.extend(point for path in best.paths.values() for point in path)
            self.assertEqual(len(occupied), len(set(occupied)))
            l, t, r, b = best.bounds
            self.assertLessEqual(r-l, width)
            self.assertLessEqual(b-t, length)
        return best

    def test_branching_lanes_match_by_ports_instead_of_machine_counts(self):
        network = self.lanes(source_height=2)
        for i in range(2):
            key = f"extra-{i}"
            source = f"source-{i}"
            network.variants[source][0].ports.append(Port("second", (0, 1, 0), 1))
            network.variants[key] = [Entity(key, "sink", recipe="sink", ports=[Port("connected", (0, 0, 0), 3)])]
            network.links.insert(0, Link(source, key, 1, 0, "m", 8-i, "PipeT1", 60))
        network.variants["sink-1"] = network.variants.pop("sink-1")
        _, other = _copies(network)
        self.assertEqual(other, {"source-0": "source-1", "sink-0": "sink-1", "extra-0": "extra-1"})
        best = self.search(network, 6, 4)
        self.assertEqual(best.score[:3], (12, 1, 8))
        network.links[0] = replace(network.links[0], material="other")
        self.assertFalse(_copies(network))

    def test_parallel_four_stage_chains_use_a_routed_module(self):
        variants, links = {}, []
        for lane in range(2):
            for stage in range(4):
                key = f"{lane}-{stage}"
                ports = []
                if stage:
                    ports.append(Port("in", (0, 0, 0), 3))
                    links.append(Link(f"{lane}-{stage-1}", key, int(stage > 1), 0, "m", 1, "PipeT1", 60))
                if stage < 3:
                    ports.append(Port("out", (0, 0, 0), 1))
                variants[key] = [Entity(key, str(stage), recipe=str(stage), ports=ports)]
        network = Network(variants, links, [])
        self.assertEqual(self.search(network, 7, 2, budget=2000).score[:2], (14, 5))
        self.assertIsNone(self.search(network, 7, 1, budget=2000))
        self.assertIsNone(self.search(network, 7, 2, budget=1))

    def test_opposite_rotations_interlock_even_with_an_explicit_rectangle(self):
        # 单组为 3×2 的 L 形，两组反向嵌合后只需 4×2。不能按地块均分单组上限。
        network = self.lanes(source_height=2, rotate=True)
        network.variants["source-0"].pop()
        best = self.search(network, 4, 2)
        self.assertEqual(best.score[:3], (8, 2, 4))
        self.assertEqual([best.machines[f"source-{i}"].rotation for i in range(2)], [0, 2])
        self.assertIsNone(self.search(network, 3, 2))
        self.assertIsNone(self.search(network, 4, 2, budget=1))

    def test_staggered_lanes_share_a_seam_but_not_external_mouths(self):
        network = self.lanes(source_height=3, sink_height=3, ports=True)
        best = self.search(network, 7, 4)
        self.assertEqual(best.score[:2], (28, 3))
        self.assertEqual(abs(best.machines["source-0"].y - best.machines["source-1"].y), 1)
        self.assertIsNone(self.search(network, 7, 3))

    def test_same_area_prefers_square_across_row_counts(self):
        network = self.lanes(count=4)
        self.assertEqual(self.search(network, 12, 4).score[:2], (12, 1))
