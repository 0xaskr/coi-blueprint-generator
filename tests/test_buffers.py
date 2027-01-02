import os
import unittest
from collections import Counter, defaultdict
from copy import deepcopy
from types import SimpleNamespace

from coi_blueprint.blueprint import Blueprint
from coi_blueprint.blueprint_code import BlueprintCodeError, encode_blueprint
from coi_blueprint.buffers import attach, boundary_diagnostic
from coi_blueprint.junctions import expand
from coi_blueprint.layout import generate_from_dict, generate_request
from coi_blueprint.library import LibraryBlueprint
from coi_blueprint.native import Network, layout_production
from coi_blueprint.production import PlanningRequest, plan_from_dict
from tests.blueprint_config import configs
from tests.test_junctions import request_with_junctions
from tests.test_native_layout import buffered_request
from tools.compare_layouts import comparison_request


def boundary(bp):
    used = {(c.source_entity, c.source_port) for c in bp.connections}
    used.update((c.target_entity, c.target_port) for c in bp.connections)
    return [(e, p) for e in bp.entities for p in e.ports if (e.id, p.id) not in used]


def progress_with_prerequisites(*research):
    from coi_blueprint.game_data import load_rule_package

    nodes = {n["id"]: n for n in load_rule_package().prototype_snapshot["research"]}
    tech = list(research)
    for node in tech:
        tech.extend(parent for parent in nodes[node]["parents"] if parent not in tech)
    return {"completed_tech": tech}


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
    @unittest.skipUnless(os.environ.get("COI_LOCAL_INTEGRATION") == "1", "需要本机原版仓储快照")
    def test_all_storable_products_in_both_directions_at_every_tier(self):
        request = PlanningRequest.from_dict({"game_data": True, "targets": {}})
        snapshot = request.prototype_snapshot
        stores = snapshot["storages"]
        for family, kind in (("StorageUnit", "CountableProductProto"), ("StorageLoose", "LooseProductProto"),
                             ("StorageFluid", "FluidProductProto")):
            for suffix in ("", "T2", "T3", "T4"):
                model = family + suffix
                # 隔离当前仓型，否则小流量总会选占地最小的仓库。
                request.locked_prototypes = stores.keys() - {model}
                self.assertTrue(stores[model]["products"])
                for material in stores[model]["products"]:
                    self.assertEqual(snapshot["products"][material]["type"], kind)
                    for side in ("inputs", "outputs"):
                        with self.subTest(model=model, material=material, side=side):
                            links, extra, issues = [], {}, []
                            attach(request, snapshot, {("m", side, material): 1}, {"m": [(side, material)]},
                                   defaultdict(set), links, extra, issues, True)
                            self.assertFalse(issues)
                            (key, poses), = extra.items()
                            link, = links
                            self.assertEqual((link.source, link.target),
                                             (key, "m") if side == "inputs" else ("m", key))
                            self.assertEqual(poses[0].prototype, model)
                            self.assertEqual(poses[0].metadata["stored_product"], material)
                            self.assertEqual(poses[0].metadata["buffer_side"], side)
                            self.assertTrue(poses[0].ports[0].id.startswith("in:" if side == "inputs" else "out:"))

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
    def test_automatic_truck_settings_follow_actual_boundary_roles(self):
        data = dict(buffered_request(), external_supply={"Water": 80}, layout_iterations=300)
        result = generate_from_dict(data)
        # 客户端自带的偏好不能覆盖自动策略。
        supplied = {"inputs": {"priority": 1, "percent": 10}, "outputs": {"priority": 15, "percent": 90}}
        other = generate_from_dict(dict(data, preferences={"storage_logistics": supplied}))
        self.assertEqual(result["blueprint_code"], other["blueprint_code"])
        expected = {"Water": ("inputs", 9, 100), "B": ("outputs", 9, 0), "C": ("byproducts", 8, 0)}
        entities = result["blueprint"]["entities"]
        self.assertEqual(len(result["storage_logistics"]), 3)
        for i, (ints, bools, fields, _, _) in enumerate(configs(LibraryBlueprint(result["blueprint_code"]))):
            if "StorageStoredProduct" not in fields:
                self.assertFalse(any(key.startswith("Storage") for key in ints))
                self.assertFalse(bools)
                continue
            role, priority, percent = expected[fields["StorageStoredProduct"]]
            self.assertEqual(result["storage_logistics"][entities[i]["id"]],
                             dict(role=role, priority=priority, percent=percent))
            incoming = role == "inputs"
            self.assertEqual(ints, dict(StorageImportUntilPercent=percent*1000, StorageExportFromPercent=percent*1000,
                                        StorageTransportFromPercent=0, StorageTransportUntilPercent=100000,
                                        StorageImportPriority=8, StorageExportPriority=priority-1))
            self.assertEqual(bools, dict(IsLogisticsInputDisabled=not incoming,
                                         IsLogisticsOutputDisabled=incoming, AllowNonAssignedOutput=False))
        # 同一种产物改成显式目标时，自动恢复成品仓的外运优先级。
        both = generate_from_dict(dict(data, targets={"B": 1, "C": 2}))
        self.assertTrue(both["blueprint_code"], both["blueprint_code_diagnostics"])
        exported = {fields["StorageStoredProduct"]: ints["StorageExportPriority"]
                    for ints, _, fields, _, _ in configs(LibraryBlueprint(both["blueprint_code"]))
                    if "StorageStoredProduct" in fields}
        self.assertEqual(exported, {"B": 8, "C": 8, "Water": 8})

    def test_legacy_opt_out_cannot_remove_any_storage_class_from_the_export(self):
        data = buffered_request()
        data.update(external_supply={"Water": 80}, layout_iterations=300,
                    preferences={"buffer_io": False}, buffer_io=False)
        rules = data["rules"]
        snapshot = rules["prototype_snapshot"]
        rotations = snapshot["storages"].pop("tank")["rotations"]
        expected = {"Water": "StorageFluid", "B": "StorageUnit", "C": "StorageLoose"}
        for product, port, shape, kind in (("Water", "W", "Pipe", "Fluid"),
                                           ("B", "N", "FlatConveyor", "Countable"),
                                           ("C", "S", "LooseMaterialConveyor", "Loose")):
            rules["product_shapes"][product] = shape
            snapshot["products"][product]["type"] = kind + "ProductProto"
            snapshot["transports"][shape + "T3"] = 450
            ports = snapshot["machines"]["sink"]["rotations"][0]["ports"]
            next(p for p in ports if p["name"] == port)["shape"] = shape
            views = deepcopy(rotations)
            for view in views:
                for p in view["ports"]:
                    p["shape"] = shape
            snapshot["storages"][expected[product]] = dict(products=[product], rotations=views)

        result = generate_from_dict(data)
        self.assertTrue(result["blueprint_code"], result["blueprint_code_diagnostics"])
        self.assertIn("buffer_io=false", str(result["plan"]["diagnostics"]))
        records = LibraryBlueprint(result["blueprint_code"]).records
        self.assertCountEqual([(r.product, r.prototype) for r in records if r.product], expected.items())
        bp = Blueprint.from_dict(result["blueprint"])
        self.assertCountEqual([(p.material, e.prototype) for e, p in boundary(bp)], expected.items())
        self.assertEqual(result["footprint"]["machine_area"], 3*4 + 3*3*3)
        self.assertGreaterEqual(result["footprint"]["area"], result["footprint"]["machine_area"])
        for e, _ in boundary(bp):
            self.assertTrue(0 <= e.x <= bp.width-e.width and 0 <= e.y <= bp.length-e.length)
        request = PlanningRequest.from_dict(data)
        request.preferences["buffer_io"] = False
        self.assertTrue(request.buffer_io)
        section = generate_request(comparison_request(data))
        self.assertEqual(section["footprint"]["area"], 3*4)
        with self.assertRaises(BlueprintCodeError):
            encode_blueprint(Blueprint.from_dict(section["blueprint"]), request)
        bp.width -= 1
        with self.assertRaisesRegex(BlueprintCodeError, "包围盒"):
            encode_blueprint(bp, request)

    def test_only_the_crossing_fraction_of_an_intermediate_is_buffered(self):
        data = buffered_request()
        data.update(targets={"B": 1, "Water": 20}, external_supply={"Water": 10}, layout_iterations=300)
        snapshot = data["rules"]["prototype_snapshot"]
        snapshot["mini_zips"] = request_with_junctions()["rules"]["prototype_snapshot"]["mini_zips"]
        result = generate_from_dict(data)
        self.assertTrue(result["blueprint_code"], result["blueprint_code_diagnostics"])
        self.assertEqual(result["plan"]["internal_flow"]["Water"], 80)
        bp = Blueprint.from_dict(result["blueprint"])
        stores = [e.metadata for e, p in boundary(bp) if p.material == "Water"]
        self.assertCountEqual([(m["buffer_side"], round(m["buffer_rate"], 6)) for m in stores],
                              [("inputs", 10), ("outputs", 20)])
        water = [result["storage_logistics"][e.id] for e in bp.entities if e.metadata.get("stored_product") == "Water"]
        self.assertCountEqual([(s["role"], s["percent"]) for s in water], [("inputs", 100), ("outputs", 0)])
        request = PlanningRequest.from_dict(data)
        plan = layout_production(request, shared=bp.metadata.get("shared_ports", False))
        self.assertIsNone(boundary_diagnostic(bp, request, plan))
        plan.net_outputs["Water"] += 1
        self.assertIn("Water", boundary_diagnostic(bp, request, plan))

    def test_missing_storage_snapshot_fails_closed(self):
        data = buffered_request()
        del data["rules"]["prototype_snapshot"]["storages"]
        result = generate_from_dict(data)
        self.assertFalse(result["blueprint_code"])
        self.assertIn("缓冲仓", str(result["blueprint_code_diagnostics"]))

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
        for key, value in (("stored_product", "Water"), ("buffer_side", "inputs"), ("buffer_rate", 1000),
                           ("external_ports", 1.0)):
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
    def test_ore_selection_reaches_furnace_and_slag_storage(self):
        progress = progress_with_prerequisites("ResearchTradeDock", "ResearchVehicleAndMining",
                                               "ResearchTransportsLifts", "ResearchTransportsBalancing",
                                               "ResearchConveyorBelts")
        result = generate_from_dict({
            "game_data": True, "progress": progress, "layout_iterations": 3000,
            "targets": {"Product_MechanicalParts": 12},
            "external_supply": {"Product_IronOre": 30, "Product_Coal": 12},
        })
        self.assertEqual(result["plan"]["external_inputs"], {"Product_IronOre": 18.75, "Product_Coal": 7.5})
        self.assertTrue(result["blueprint_code"], result["blueprint_code_diagnostics"])
        records = LibraryBlueprint(result["blueprint_code"]).records
        self.assertEqual([r.recipes for r in records if r.prototype == "SmeltingFurnaceT1"],
                         [("IronSmeltingT1Coal",)])
        self.assertCountEqual([r.product for r in records if r.product],
                              ["Product_IronOre", "Product_Coal", "Product_Slag", "Product_MechanicalParts"])

    @unittest.skipUnless(os.environ.get("COI_LOCAL_INTEGRATION") == "1", "需要本机原版科技树")
    def test_generator_tier_is_checked_separately_from_fuel_recipe(self):
        power = "Product_Virtual_Electricity"
        data = dict(game_data=True, targets={power: 800}, external_supply={"Product_Diesel": 3},
                    progress=progress_with_prerequisites("ResearchCrudeOilDistillation"))
        result = plan_from_dict(dict(data, locked_recipes={power: "DieselGenerator"}))
        self.assertTrue(result["feasible"])
        self.assertEqual(result["external_inputs"], data["external_supply"])
        self.assertEqual(result["net_outputs"][power], 800)
        blocked = plan_from_dict(dict(data, locked_recipes={power: "DieselGeneratorT2"}))
        self.assertFalse(blocked["feasible"])
        self.assertTrue(any("尚未解锁" in text and "大型发电机" in text for text in blocked["diagnostics"]))
        self.assertTrue(any("800 kW" in text for text in blocked["diagnostics"]))

    @unittest.skipUnless(os.environ.get("COI_LOCAL_INTEGRATION") == "1", "需要本机构建和仓库快照")
    def test_diesel_108_distillation_routes(self):
        progress = progress_with_prerequisites(
            "ResearchCrudeOilDistillation", "ResearchPipeTransports", "ResearchPipeTransportsT2",
            "ResearchTransportsLifts", "ResearchTransportsBalancing", "ResearchConveyorBelts",
            "ResearchThermalDesalinationBasic", "ResearchUndergroundWater")
        feed = {"Product_CrudeOil": 400, "Product_Coal": 400}
        locked = {"Product_Diesel": "CrudeOilRefiningT2"}
        products = {"Product_Diesel": 108, "Product_HeavyOil": 36, "Product_LightOil": 90, "Product_SourWater": 54}
        stage_i = ("DistillationTowerT1", ("CrudeOilRefiningT1",))
        stage_ii = ("DistillationTowerT2", ("CrudeOilRefiningT2",))
        towers = {stage_i: 3, stage_ii: 3}

        def check(supply, locks, inputs, outputs, distillers, max_area):
            request = {
                "game_data": True, "progress": progress, "layout_iterations": 30_000,
                "targets": {"Product_Diesel": 108}, "external_supply": supply, "locked_recipes": locks,
            }
            result = generate_from_dict(request)
            self.assertTrue(result["blueprint_code"], result["blueprint_code_diagnostics"])
            plan = result["plan"]
            self.assertEqual(plan["recipe_runs"], plan_from_dict(request)["recipe_runs"])
            self.assertEqual(plan["external_inputs"], inputs)
            self.assertEqual({k: v for k, v in plan["net_outputs"].items() if "Virtual" not in k}, outputs)
            records = LibraryBlueprint(result["blueprint_code"]).records
            self.assertEqual(Counter((r.prototype, r.recipes) for r in records if "Distill" in r.prototype),
                             distillers)
            self.assertCountEqual([r.product for r in records if r.product], [*inputs, *outputs])
            self.assertLessEqual(result["footprint"]["area"], max_area)

        with self.subTest(route="automatic"):
            check(feed, {}, {"Product_CrudeOil": 180, "Product_Coal": 16.875}, products, towers, 494)
        with self.subTest(route="partial_medium_oil"):
            check({**feed, "Product_MediumOil": 48}, {},
                  {"Product_CrudeOil": 120, "Product_Coal": 13.125, "Product_MediumOil": 48},
                  {**products, "Product_HeavyOil": 24, "Product_SourWater": 36},
                  {stage_i: 2, stage_ii: 3}, 460)
        with self.subTest(route="full_medium_oil"):
            check({**feed, "Product_MediumOil": 144}, {},
                  {"Product_Coal": 5.625, "Product_MediumOil": 144},
                  {"Product_Diesel": 108, "Product_LightOil": 90}, {stage_ii: 3}, 289)
        with self.subTest(route="locked_basic"):
            check(feed, {"Product_Diesel": "DieselDistillationBasic"}, {"Product_CrudeOil": 240, "Product_Coal": 24},
                  {"Product_Diesel": 108, "Product_WasteWater": 60},
                  {("BasicDieselDistiller", ("DieselDistillationBasic",)): 4}, 323)
        with self.subTest(route="stage_ii_external_water"):
            check({**feed, "Product_Water": 40}, locked,
                  {"Product_CrudeOil": 180, "Product_Coal": 16.875, "Product_Water": 27}, products, towers, 504)
        with self.subTest(route="stage_ii_desalination"):
            # 手动锁定海水淡化的初级塔，柴油仍由阶段 II 生产。
            check(feed, dict(locked, Product_Water="WaterDesalinationBasic"),
                  {"Product_CrudeOil": 180, "Product_Coal": 21.375},
                  {**products, "Product_Brine": 18},
                  {**towers, ("BasicDieselDistiller", ("WaterDesalinationBasic",)): 1}, 644)

    @unittest.skipUnless(os.environ.get("COI_LOCAL_INTEGRATION") == "1", "需要本机构建和仓库快照")
    def test_maintenance_480_without_explicit_supply(self):
        progress = progress_with_prerequisites(
            "ResearchCrudeOilDistillation", "ResearchMaintenanceDepot", "ResearchPipeTransportsT2",
            "ResearchTransportsLifts", "ResearchTransportsBalancing", "ResearchConveyorBelts",
            "ResearchUndergroundWater")
        result = generate_from_dict({
            "game_data": True, "progress": progress, "layout_iterations": 30_000,
            "targets": {"Product_Virtual_MaintenanceT1": 480},
        })
        self.assertTrue(result["blueprint_code"], result["blueprint_code_diagnostics"])
        plan = result["plan"]
        self.assertEqual(plan["net_outputs"]["Product_Virtual_MaintenanceT1"], 480)
        bp = Blueprint.from_dict(result["blueprint"])
        kilns = [e.id for e in bp.entities if e.prototype == "CharcoalMaker"]
        self.assertEqual(len(kilns), 4)
        self.assertCountEqual([c.source_entity for c in bp.connections
                               if c.material == "Product_Coal" and c.source_entity in kilns], kilns)
        exhaust = [c for c in bp.connections if c.material == "Product_Exhaust"
                   and bp.entity(c.target_entity).prototype == "SmokeStack"]
        self.assertEqual(len(exhaust), 8)
        self.assertAlmostEqual(sum(c.flow for c in exhaust), plan["gross_rates"]["Product_Exhaust"], places=8)
        records = LibraryBlueprint(result["blueprint_code"]).records
        self.assertCountEqual([r.product for r in records if r.product],
                              ["Product_CopperOre", "Product_IronOre", "Product_Wood",
                               "Product_Slag", "Product_WasteWater"])

    @unittest.skipUnless(os.environ.get("COI_LOCAL_INTEGRATION") == "1", "需要本机构建和仓库快照")
    def test_steel_internal_molten_and_local_exhaust(self):
        from tools.compare_layouts import ALL_CASES, request_for

        data = request_for(ALL_CASES["542.15"], 3000)
        self.assertFalse(data["preferences"]["buffer_io"])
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
