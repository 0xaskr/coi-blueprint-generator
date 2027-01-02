import base64
import gzip
import unittest

from coi_blueprint.blueprint import Blueprint
from coi_blueprint.blueprint_code import BlueprintCodeError, encode_blueprint
from coi_blueprint.layout import generate_from_dict
from coi_blueprint.production import PlanningRequest


def native_request():
    def port(name, role, x, y, dx, dy):
        return {"name": name, "dir": role, "shape": "IoPortShape_Pipe",
                "x": x, "y": y, "z": 0, "dx": dx, "dy": dy}

    def machine(bounds, ports, recipe_id, inputs, outputs):
        left, right, bottom, top = bounds
        return {
            "rotations": [{"rot": 0, "l": left, "r": right, "b": bottom, "t": top,
                           "cells": [[x, y] for x in range(left, right + 1) for y in range(bottom, top + 1)],
                           "ports": ports}],
            "recipes": {recipe_id: {"inputs": inputs, "outputs": outputs}},
        }

    snapshot = {
        "schema": 1, "game_version": "controlled-native", "steam_build": "1",
        "save_version": 363, "library_version": 7,
        "transports": {"PipeT1": 60, "PipeT2": 200, "PipeT3": 450},
        "machines": {
            "source": machine((-2, 0, -3, 1), [port("E", "Output", 0, -2, 1, 0)],
                              "native@source", {}, {"Water": ["E"]}),
            "sink": machine((-1, 1, -1, 2), [
                port("S", "Output", 1, -1, 0, -1),
                port("W", "Input", -1, 1, -1, 0),
                port("N", "Output", 0, 2, 0, 1),
            ], "native@sink", {"Water": ["W"]}, {"B": ["N"], "C": ["S"]}),
        },
        "research": [],
    }
    return {
        "rectangle": [16, 12, 1],
        "rules": {
            "product_shapes": {"Water": "IoPortShape_Pipe", "B": "Pipe", "C": "Pipe"},
            "prototype_snapshot": snapshot,
            "machines": [{"id": "source", "width": 3, "length": 5},
                         {"id": "sink", "width": 3, "length": 4}],
            "recipes": [
                {"id": "z_producer@plan", "source_recipe_id": "native@source",
                 "machine": "source", "outputs": {"Water": 80}},
                {"id": "a_consumer@plan", "source_recipe_id": "native@sink",
                 "machine": "sink", "inputs": {"Water": 80}, "outputs": {"B": 1, "C": 2}},
            ],
        },
        "targets": {"B": 1},
    }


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


class LibraryReader:
    def __init__(self, data):
        self.data = iter(data)
        self.strings = {}

    def unsigned(self):
        value, shift = 0, 0
        while True:
            byte = next(self.data)
            value += (byte & 127) << shift
            if byte < 128:
                return value
            shift += 7

    def signed(self):
        value = self.unsigned()
        return (value // 2) ^ -(value % 2)

    def raw(self):
        return bytes(next(self.data) for _ in range(self.unsigned()))

    def string(self):
        key = self.unsigned()
        if key not in self.strings:
            self.strings[key] = self.raw().decode()
        return self.strings[key]

    def read_map(self, read_item):
        return {self.string(): read_item() for _ in range(self.unsigned())}

    def point(self):
        return tuple(self.signed() for _ in range(3))


class NativeLayoutTests(unittest.TestCase):
    def test_recycled_feed_is_optional_even_when_its_recipe_has_a_smaller_layout(self):
        request = buffered_request()
        rules = request["rules"]
        snapshot = rules["prototype_snapshot"]
        snapshot["products"]["recovered"] = {"type": "FluidProductProto", "is_recyclable": True}
        snapshot["storages"]["tank"]["products"].append("recovered")
        snapshot["machines"]["sink"]["recipes"]["recycle"] = {
            "inputs": {"recovered": ["W"]}, "outputs": {"B": ["N"], "C": ["S"]},
        }
        rules["recipes"].append({"id": "recycle", "machine": "sink", "inputs": {"recovered": 1},
                                 "outputs": {"B": 1, "C": 2}})
        rules["product_shapes"]["recovered"] = "Pipe"
        request["auto_external_materials"] = ["recovered"]
        original = generate_from_dict(request)
        self.assertTrue(original["blueprint_code"], original["blueprint_code_diagnostics"])
        self.assertEqual(original["plan"]["external_inputs"], {})
        self.assertEqual(original["plan"]["machines_by_type"], {"source": 1, "sink": 1})
        supplied = generate_from_dict(dict(request, external_supply={"recovered": 1}))
        self.assertEqual(supplied["plan"]["recipe_runs"], original["plan"]["recipe_runs"])
        self.assertEqual(supplied["plan"]["external_inputs"], {})
        for change in ({"locked_recipes": {"B": "recycle"}}, {"disabled_recipes": ["z_producer@plan"]}):
            with self.subTest(change=change):
                result = generate_from_dict(dict(request, **change))
                self.assertEqual(result["plan"]["external_inputs"], {"recovered": 1})
                self.assertEqual(result["plan"]["machines_by_type"], {"sink": 1})

    def test_native_ports_and_encoded_trajectory_match_raw_geometry(self):
        result = generate_from_dict(native_request())
        self.assertTrue(result["report"]["valid"], result["report"])
        code = result["blueprint_code"]
        self.assertIsInstance(code, str, result["blueprint_code_diagnostics"])
        blueprint = result["blueprint"]
        sink, source = blueprint["entities"]
        self.assertEqual((sink["prototype"], source["prototype"]), ("sink", "source"))
        self.assertEqual(result["footprint"], {
            "x": 0, "y": 0, "width": 7, "length": 5, "area": 35, "machine_area": 27, "route_length": 4,
        })
        self.assertTrue(blueprint["metadata"]["search"]["area_proven"])
        self.assertEqual(source["position"], [0, 0, 0])
        self.assertEqual(sink["position"], [4, 0, 0])
        self.assertEqual(
            [(p["id"], p["offset"], p["direction"]) for p in sink["ports"] + source["ports"]],
            [("in:Water@W", [0, 1, 0], 3), ("out:B@N", [1, 0, 0], 0),
             ("out:C@S", [2, 3, 0], 2), ("out:Water@E", [2, 3, 0], 1)],
        )
        line = blueprint["connections"][0]
        self.assertEqual((line["source_entity"], line["target_entity"]), (source["id"], sink["id"]))
        self.assertEqual((line["transport"], line["capacity"], line["flow"]), ("PipeT3", 450, 80))
        self.assertEqual(line["path"], [[2, 3, 0], [3, 3, 0], [3, 2, 0], [3, 1, 0], [4, 1, 0]])
        prefix, encoded = code.split(":", 1)
        self.assertEqual(int(prefix[1:]), len(encoded))
        reader = LibraryReader(gzip.decompress(base64.b64decode(encoded)))
        self.assertEqual((reader.unsigned(), reader.unsigned(), reader.string(), reader.unsigned()),
                         (7, 363, "controlled-native", 363))
        reader.string()
        reader.string()
        self.assertEqual(reader.unsigned(), 3)
        entities = {}
        for _ in range(3):
            reader.read_map(reader.signed)
            reader.read_map(reader.unsigned)
            prototype = reader.read_map(reader.string)["Prototype"]
            recipes = reader.read_map(lambda: [reader.string() for _ in range(reader.unsigned())])
            entities[prototype] = (recipes, reader.read_map(reader.raw))
        source_recipes, source_blobs = entities["source"]
        sink_recipes, sink_blobs = entities["sink"]
        self.assertEqual(source_recipes, {"Recipes": ["native@source"]})
        self.assertEqual(sink_recipes, {"Recipes": ["native@sink"]})
        source_anchor = LibraryReader(source_blobs["Transform"]).point()
        sink_anchor = LibraryReader(sink_blobs["Transform"]).point()
        self.assertEqual(source_anchor, (3, 11, 0))
        self.assertEqual(sink_anchor, (6, 10, 0))
        # 原版端口相对锚点为 (0,-2,0) 和 (-1,1,0)，运输朝端点方向为西和东。
        source_port = (source_anchor[0], source_anchor[1] - 2, source_anchor[2])
        sink_port = (sink_anchor[0] - 1, sink_anchor[1] + 1, sink_anchor[2])
        trajectory = LibraryReader(entities["PipeT3"][1]["Trajectory"])
        self.assertEqual((trajectory.point(), trajectory.point()), ((-1, 0, 0), (1, 0, 0)))
        cells = [trajectory.point() for _ in range(trajectory.unsigned())]
        self.assertEqual(cells, [(4, 9, 0), (4, 11, 0)])
        self.assertEqual(source_port, (cells[0][0] - 1, cells[0][1], cells[0][2]))
        self.assertEqual(sink_port, (cells[-1][0] + 1, cells[-1][1], cells[-1][2]))
        self.assertNotIn(source_port, cells)
        self.assertNotIn(sink_port, cells)

    def test_auto_size_removes_both_default_limits_and_crops_the_export(self):
        request = native_request()
        del request["rectangle"]
        request["targets"] = {"Water": 17*80}
        result = generate_from_dict(request)
        self.assertIsNotNone(result["blueprint_code"], result["blueprint_code_diagnostics"])
        blueprint = result["blueprint"]
        self.assertEqual((blueprint["width"], blueprint["length"]), (3, 85))
        self.assertEqual(result["footprint"]["area"], 255)
        self.assertTrue(blueprint["metadata"]["search"]["area_proven"])
        bloated = Blueprint.from_dict(blueprint)
        bloated.width += 1
        with self.assertRaisesRegex(BlueprintCodeError, "包围盒"):
            encode_blueprint(bloated, PlanningRequest.from_dict(request))

    def test_equal_area_prefers_the_square_layout_for_two_and_four_devices(self):
        request = native_request()
        del request["rectangle"]
        source = request["rules"]["prototype_snapshot"]["machines"]["source"]
        rotation, = source["rotations"]
        rotation.update(l=0, r=0, b=0, t=1, cells=[[0, 0], [0, 1]])
        rotation["ports"][0].update(x=0, y=0)
        opposite = dict(rotation, rot=2, ports=[dict(rotation["ports"][0], dx=-1)])
        source["rotations"].append(opposite)
        for count, expected in ((2, (2, 2)), (4, (2, 4))):
            request["targets"] = {"Water": count*80}
            result = generate_from_dict(request)
            self.assertIsNotNone(result["blueprint_code"], result["blueprint_code_diagnostics"])
            self.assertEqual((result["footprint"]["width"], result["footprint"]["length"]), expected)

    def test_parallel_machines_match_per_lane_flow_and_recheck_power(self):
        request = native_request()
        request["targets"] = {"B": 2}
        request["rules"]["machines"][0]["power"] = 10
        request["rules"]["recipes"][0]["outputs"]["Water"] = 160
        request["rectangle"] = [16, 16, 1]
        result = generate_from_dict(request)
        self.assertIsNotNone(result["blueprint_code"], result)
        self.assertEqual(result["plan"]["machines_by_type"], {"source": 2, "sink": 2})
        self.assertEqual(result["plan"]["resource_usage"]["power"], 20)
        self.assertEqual(result["plan"]["net_outputs"], {"B": 2, "C": 4})
        self.assertEqual([line["flow"] for line in result["blueprint"]["connections"]], [80, 80])
        request.update(budget_mode="strict", budget={"power": 15})
        limited = generate_from_dict(request)
        self.assertIsNone(limited["blueprint_code"])
        self.assertIn("独立端口", limited["blueprint_code_diagnostics"][0])
        self.assertNotIn("duplicate_port", {issue["code"] for issue in limited["report"]["issues"]})

    def test_exclusive_binding_and_single_cell_trajectory(self):
        request = native_request()
        sink = request["rules"]["prototype_snapshot"]["machines"]["sink"]
        ports = sink["rotations"][0]["ports"]
        ports[1]["y"] = -1
        ports.append(dict(ports[1], name="W2", y=2))
        sink["recipes"]["native@sink"]["inputs"] = {"Water": ["W", "W2"], "D": ["W2"]}
        request["rules"]["product_shapes"]["D"] = "Pipe"
        request["rules"]["recipes"][1]["inputs"]["D"] = 1
        request["external_supply"] = {"D": 1}
        request["rectangle"] = [7, 5, 1]
        result = generate_from_dict(request)
        self.assertIsNotNone(result["blueprint_code"], result)
        line, = result["blueprint"]["connections"]
        self.assertEqual(line["target_port"], "in:Water@W")
        self.assertEqual(len(line["path"]), 3)
        self.assertEqual(result["footprint"]["route_length"], 2)
        sink["recipes"]["native@sink"]["inputs"]["D"] = ["W"]
        sink["recipes"]["native@sink"]["inputs"]["Water"] = ["W"]
        blocked = generate_from_dict(request)
        self.assertIsNone(blocked["blueprint_code"])
        self.assertIn("独立端口", blocked["blueprint_code_diagnostics"][0])

    def test_tampered_native_missing_flow_crossing_and_route_are_rejected(self):
        from coi_blueprint.geometry import GeometryValidator
        from copy import deepcopy

        request = native_request()
        result = generate_from_dict(request)
        blueprint = Blueprint.from_dict(result["blueprint"])
        line, = blueprint.connections
        duplicate = deepcopy(line)
        duplicate.id = "line-2"
        blueprint.connections.append(duplicate)
        codes = {problem.code for problem in GeometryValidator().validate(blueprint).issues}
        self.assertTrue({"route_overlap", "port_reused"} <= codes)
        parsed = PlanningRequest.from_dict(request)
        blueprint.connections.clear()
        with self.assertRaisesRegex(BlueprintCodeError, "线路数量"):
            encode_blueprint(blueprint, parsed)
        blueprint.connections.append(line)
        line.flow = 1
        with self.assertRaisesRegex(BlueprintCodeError, "流量"):
            encode_blueprint(blueprint, parsed)
        line.flow = 80
        line.path.pop(2)
        with self.assertRaisesRegex(BlueprintCodeError, "逐格"):
            encode_blueprint(blueprint, parsed)

    def test_budget_must_be_positive_and_does_not_fake_a_solution(self):
        for invalid in (0, -1, 1.2, True, "100"):
            with self.assertRaisesRegex(ValueError, "layout_iterations"):
                generate_from_dict(dict(native_request(), layout_iterations=invalid))
        result = generate_from_dict(dict(native_request(), layout_iterations=1))
        self.assertIsNone(result["blueprint_code"])
        self.assertFalse(result["report"]["valid"])
        self.assertIsNone(result["footprint"])
        self.assertIn("搜索预算", result["blueprint_code_diagnostics"][0])

    def test_explicit_tier_and_alias_control_the_same_prototype_and_capacity(self):
        request = native_request()
        request["preferences"] = {"belt_tier": 2}
        result = generate_from_dict(request)
        self.assertIsNotNone(result["blueprint_code"], result["blueprint_code_diagnostics"])
        connection, = result["blueprint"]["connections"]
        self.assertEqual((connection["transport"], connection["capacity"]), ("PipeT2", 200))
        payload = gzip.decompress(base64.b64decode(result["blueprint_code"].split(":", 1)[1]))
        self.assertIn(b"PipeT2", payload)
        request["preferences"]["transport_tier"] = 1
        result = generate_from_dict(request)
        self.assertIsNotNone(result["blueprint"])
        self.assertIsNone(result["blueprint_code"])
        self.assertIn("超过 PipeT1 的容量 60/min", result["blueprint_code_diagnostics"][0])

    def test_auto_transport_respects_research_and_never_downgrades_explicit_tier(self):
        request = native_request()
        request["rules"]["prototype_snapshot"]["research"] = [
            dict(id="pipe"+str(tier), initial=False, any_parent=False, parents=[], unlocks=[f"PipeT{tier}"])
            for tier in (1, 2, 3)]
        request["progress"] = {"completed_tech": ["pipe1", "pipe2"]}
        request["preferences"] = {}
        result = generate_from_dict(request)
        self.assertIsNotNone(result["blueprint_code"], result["blueprint_code_diagnostics"])
        connection, = result["blueprint"]["connections"]
        self.assertEqual((connection["transport"], connection["capacity"]), ("PipeT2", 200))
        request["preferences"]["transport_tier"] = 3
        result = generate_from_dict(request)
        self.assertIsNone(result["blueprint_code"])
        self.assertIn("PipeT3 尚未解锁", result["blueprint_code_diagnostics"][0])
        request["preferences"]["transport_tier"] = "auto"
        request["progress"]["completed_tech"] = []
        result = generate_from_dict(request)
        self.assertIsNone(result["blueprint_code"])
        self.assertIn("缺少已解锁", result["blueprint_code_diagnostics"][0])

    def test_missing_transport_capacity_keeps_preview_and_rejects_code(self):
        request = native_request()
        request["rules"]["prototype_snapshot"]["transports"].pop("PipeT3")
        result = generate_from_dict(request)
        self.assertIsNotNone(result["blueprint"])
        self.assertIsNone(result["blueprint_code"])
        self.assertIn("PipeT3 缺少有效快照容量", result["blueprint_code_diagnostics"][0])

    def test_missing_or_invalid_required_bindings_never_create_code(self):
        for change, diagnostic in [
            ({"name": "missing"}, "缺失或名称重复"),
            ({"dir": "Input"}, "方向类型为 Input"),
            ({"shape": "LooseMaterialConveyor"}, "与物料不匹配"),
            ({"dx": 1}, "朝向无效"),
        ]:
            with self.subTest(change=change):
                request = native_request()
                machine = request["rules"]["prototype_snapshot"]["machines"]["sink"]
                machine["rotations"][0]["ports"][2].update(change)
                result = generate_from_dict(request)
                self.assertIsNotNone(result["blueprint"])
                self.assertIsNone(result["blueprint_code"])
                self.assertIn(diagnostic, result["blueprint_code_diagnostics"][0])

        request = native_request()
        request["targets"] = {"Water": 80}
        machine = request["rules"]["prototype_snapshot"]["machines"]["source"]
        machine["recipes"]["native@source"]["outputs"].clear()
        result = generate_from_dict(request)
        self.assertIsNotNone(result["blueprint"])
        self.assertIsNone(result["blueprint_code"])
        self.assertIn("Output Water 缺少原版端口关联", result["blueprint_code_diagnostics"][0])
        self.assertEqual(result["blueprint"]["entities"][0]["ports"], [])

    def test_special_production_configs_are_distinct_from_machine_recipes(self):
        from coi_blueprint.library import LibraryBlueprint
        from tests.blueprint_config import configs

        data = native_request()
        data["targets"] = {"Water": 80}
        source = data["rules"]["prototype_snapshot"]["machines"]["source"]
        recipe = source["recipes"].pop("native@source")
        recipe["cycle"] = dict(seconds=60, inputs={}, outputs={"Water": 80}, power_kw=0)
        source["recipes"]["source"] = recipe
        data["rules"]["recipes"][0].update(source_recipe_id="source", power=0)
        source["fixed_recipe"] = True
        result = generate_from_dict(data)
        config, = configs(LibraryBlueprint(result["blueprint_code"]))
        self.assertEqual(config[3], {})
        source["crop_slots"] = 4
        with self.assertRaisesRegex(ValueError, "fixed_recipe"):
            PlanningRequest.from_dict(data)
        del source["fixed_recipe"]
        result = generate_from_dict(data)
        config, = configs(LibraryBlueprint(result["blueprint_code"]))
        self.assertEqual(config[3], {"CropSchedule": ["source"]*4})
        source["crop_slots"] = -1
        with self.assertRaisesRegex(ValueError, "crop_slots"):
            PlanningRequest.from_dict(data)

    def test_elevated_input_is_preserved_without_a_fabricated_route(self):
        request = native_request()
        request["rules"]["prototype_snapshot"]["machines"]["sink"]["rotations"][0]["ports"][1]["z"] = 2
        result = generate_from_dict(request)
        sink = result["blueprint"]["entities"][0]
        self.assertEqual(sink["ports"][0]["offset"], [0, 1, 2])
        self.assertEqual(result["blueprint"]["connections"], [])
        self.assertIsNone(result["blueprint_code"])
        self.assertIn("in:Water@W 位于 z=2", result["blueprint_code_diagnostics"][0])

    def test_native_single_device_encodes_and_one_by_one_is_out_of_bounds(self):
        request = native_request()
        request["targets"] = {"Water": 80}
        result = generate_from_dict(request)
        self.assertIsNotNone(result["blueprint_code"], result["blueprint_code_diagnostics"])
        self.assertEqual(len(result["blueprint"]["entities"]), 1)
        self.assertEqual(result["blueprint"]["connections"], [])
        request["rectangle"] = [1, 1, 1]
        result = generate_from_dict(request)
        self.assertIsNone(result["blueprint_code"])
        self.assertIn("out_of_bounds", {issue["code"] for issue in result["report"]["issues"]})

    def test_height_and_unverified_header_are_preview_only(self):
        request = native_request()
        request["rectangle"][2] = 2
        result = generate_from_dict(request)
        self.assertIsNone(result["blueprint_code"])
        self.assertIn("只支持单层", result["blueprint_code_diagnostics"][0])
        for field in ("save_version", "library_version"):
            with self.subTest(field=field):
                request = native_request()
                request["rules"]["prototype_snapshot"][field] = None
                result = generate_from_dict(request)
                self.assertIsNotNone(result["blueprint"])
                self.assertIsNone(result["blueprint_code"])
                self.assertIn(field, result["blueprint_code_diagnostics"][0])

    def test_direct_encoding_rejects_tampered_native_geometry_and_transport(self):
        request = native_request()
        result = generate_from_dict(request)
        parsed_request = PlanningRequest.from_dict(request)
        for section, changes, diagnostic in (
            ("blueprint", {"metadata": {"layout_mode": "template"}}, "布局标记"),
            ("entity", {"metadata": {"native_bounds": [-10, 0, -1, 2]}}, "设备变换"),
            ("entity", {"rotation": 2}, "设备变换"),
            ("entity", {"mirror": True}, "镜像"),
            ("connection", {"transport": "PipeT1"}, "运输原型"),
            ("connection", {"capacity": 60}, "容量"),
        ):
            with self.subTest(section=section, changes=changes):
                blueprint = Blueprint.from_dict(result["blueprint"])
                target = {"blueprint": blueprint, "entity": blueprint.entities[0],
                          "connection": blueprint.connections[0]}[section]
                for field, value in changes.items():
                    setattr(target, field, value)
                with self.assertRaisesRegex(BlueprintCodeError, diagnostic):
                    encode_blueprint(blueprint, parsed_request)


if __name__ == "__main__":
    unittest.main()
