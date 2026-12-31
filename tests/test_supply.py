from dataclasses import replace
from math import inf
import unittest

from coi_blueprint import supply
from coi_blueprint.compact import _route
from coi_blueprint.layout import LayoutOptions, _build_entities
from coi_blueprint.native import build_network, layout_production
from coi_blueprint.production import PlanningRequest
from tests.test_junctions import request_with_junctions


def factory():
    payload = request_with_junctions()
    rules = payload["rules"]
    rules["machines"] = [dict(id="m", width=6, length=1)]
    rules["product_shapes"] = {k: "Pipe" for k in "ABCD"}
    rules["recipes"] = [dict(id="work", machine="m", inputs=dict(A=5, B=40, C=10), outputs=dict(D=1))]
    snapshot = rules["prototype_snapshot"]
    rotations = []
    for rot in (0, 2):
        sign = 1 if not rot else -1
        ports = [dict(name=name, x=i if not rot else 5-i, y=0, z=0, dx=0, dy=-sign if i else sign,
                      shape="Pipe", dir="Input" if i else "Output", transport_only=False)
                 for i, name in enumerate("dabc")]
        rotations.append(dict(rot=rot, l=0, r=5, b=0, t=0, cells=[[x, 0] for x in range(6)], ports=ports))
    recipe = dict(inputs={k: list("abc") for k in "ABC"}, outputs={"D": ["d"]})
    snapshot["machines"] = {"m": dict(rotations=rotations, recipes={"work": recipe})}
    payload.update(targets={"D": 2}, external_supply={"A": 10, "B": 80, "C": 20}, preferences={"transport_tier": 1})
    request = PlanningRequest.from_dict(payload)
    plan = layout_production(request, shared=True)
    options = LayoutOptions.from_request(request.preferences, 1)

    def rebuild(feeds):
        entities = _build_entities(request, plan, options, template_ports=False)[0]
        return build_network(request, plan, entities, snapshot, shared=True, feeds=feeds)

    return rebuild, snapshot


class SupplyTests(unittest.TestCase):
    def test_opposing_banks_use_actual_feeds_and_keep_large_load_separate(self):
        rebuild, snapshot = factory()
        network = rebuild([])
        self.assertFalse(network.diagnostics)
        a, b = network.variants
        first = network.variants[a][0]
        second = replace(network.variants[b][-1], y=4)
        start = _route({a: first, b: second}, network.links, inf, inf)
        self.assertIsNotNone(start)
        self.assertIsNone(_route({a: first, b: replace(second, y=3)}, [], inf, inf))
        best, updated, feeds = supply.tighten(start, network, rebuild, snapshot, inf, inf)
        self.assertEqual(feeds, [[a, b, "A"], [a, b, "C"]])
        self.assertEqual(best.score[0], 24)
        self.assertEqual(len(updated.links), 4)
        self.assertEqual(len(best.machines), 4)
        self.assertEqual(sorted(map(len, best.paths.values())), [0, 0, 1, 1])
        self.assertEqual(sum(k.rate for k in updated.links), 30)
        self.assertTrue(rebuild([[a, b, "B"]]).diagnostics)
        self.assertTrue(rebuild(feeds * 2).diagnostics)
        self.assertTrue(rebuild([[a, a, "C"]]).diagnostics)
        self.assertTrue(rebuild([[a, b, "missing"]]).diagnostics)
        self.assertTrue(rebuild([1]).diagnostics)
