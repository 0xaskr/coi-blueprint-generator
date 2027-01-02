import base64
import gzip
import unittest

from coi_blueprint.blueprint import Blueprint, Entity
from coi_blueprint.blueprint_code import BlobWriter, BlueprintCodeError, ConcreteSurface, encode_blueprint
from coi_blueprint.layout import generate_from_dict
from coi_blueprint.library import LibraryBlueprint
from coi_blueprint.production import PlanningRequest


class BlueprintCodeTests(unittest.TestCase):
    CONTROLLED = {
        "rectangle": {"width": 12, "length": 8, "height": 1},
        "rules": {
            "game_version": "controlled-snapshot",
            "blueprint_save": 363,
            "product_shapes": {"A": "FlatConveyor"},
            "machines": [{"id": "m", "width": 1, "length": 1}],
            "recipes": [
                {"id": "make_a", "source_recipe_id": "recipe-a", "machine": "m", "outputs": {"A": 1}},
                {"id": "make_b", "source_recipe_id": "recipe-b", "machine": "m", "inputs": {"A": 1}, "outputs": {"B": 1}},
            ],
        },
        "targets": {"B": 1},
    }

    def test_synthetic_rules_do_not_claim_to_be_game_blueprints(self):
        result = generate_from_dict({
            "rules": {
                "machines": [{"id": "m", "width": 1, "length": 1}],
                "recipes": [{"id": "r", "machine": "m", "outputs": {"A": 1}}],
            },
            "targets": {"A": 1},
        })
        self.assertIsNone(result["blueprint_code"])
        self.assertIn("合成规则", result["blueprint_code_diagnostics"][0])

    def test_coi_rules_emit_b_code_with_real_recipe_id(self):
        result = generate_from_dict(self.CONTROLLED)
        code = result["blueprint_code"]
        self.assertIsInstance(code, str)
        self.assertRegex(code, r"^B[0-9]+:[A-Za-z0-9+/=]+$")
        payload = gzip.decompress(base64.b64decode(code.split(":", 1)[1]))
        self.assertEqual(payload[0], 7)
        self.assertIn(b"controlled-snapshot", payload)
        self.assertIn(b"recipe-a", payload)
        self.assertNotIn(b"@make_a", payload)

    def test_controlled_rules_encode_validated_path_and_react_to_path_change(self):
        result = generate_from_dict(self.CONTROLLED)
        self.assertTrue(result["report"]["valid"], result["report"])
        self.assertIsInstance(result["blueprint_code"], str)

        request = PlanningRequest.from_dict(self.CONTROLLED)
        doc = LibraryBlueprint(result["blueprint_code"])
        line = doc.records[-1]
        self.assertEqual(line.prototype, "FlatConveyorT3")
        self.assertEqual(line.directions, ((0, -1, 0), (0, -1, 0)))
        self.assertEqual(line.pivots, ((3, 8, 0), (8, 8, 0), (8, 5, 0)))
        self.assertEqual(doc.surface, ConcreteSurface(1, 3, 9, 7))
        self.assertEqual(result["surface"], doc.surface.to_dict())

        changed = Blueprint.from_dict(result["blueprint"])
        changed.connections[0].path = [(2, 1, 0), (2, 2, 0), (7, 2, 0), (7, 4, 0)]
        changed.entities[0].port("out:A@1").direction = 2
        changed.entities[1].port("in:A@1").direction = 0
        changed_code = encode_blueprint(changed, request).code
        self.assertNotEqual(changed_code, result["blueprint_code"])

        reversed_path = Blueprint.from_dict(result["blueprint"])
        reversed_path.connections[0].path = list(reversed(reversed_path.connections[0].path))
        with self.assertRaises(BlueprintCodeError):
            encode_blueprint(reversed_path, request)

    def test_untrusted_validation_report_cannot_bypass_current_geometry(self):
        result = generate_from_dict(self.CONTROLLED)
        blueprint = Blueprint.from_dict(result["blueprint"])
        blueprint.connections[0].path = [(2, 1, 0), (2, 2, 0)]
        request = PlanningRequest.from_dict(self.CONTROLLED)
        from coi_blueprint.geometry import ValidationReport
        with self.assertRaises(BlueprintCodeError):
            encode_blueprint(blueprint, request, validation_report=ValidationReport(True))

    def test_invalid_empty_and_one_by_one_counterexamples_never_encode(self):
        request = PlanningRequest.from_dict({
            "rules": {"game_version": "controlled", "blueprint_save": 363,
                      "product_shapes": {"Cement": "FlatConveyor"}},
            "targets": {},
        })
        with self.assertRaises(BlueprintCodeError):
            encode_blueprint(Blueprint(4, 4, 1, []), request)

        one_by_one = Blueprint(1, 1, 1, [Entity("kiln", "RotaryKiln", x=1, width=1, length=1)])
        with self.assertRaisesRegex(BlueprintCodeError, "超出指定矩形"):
            encode_blueprint(one_by_one, request)

    def test_single_device_without_connection_is_encodable(self):
        request = PlanningRequest.from_dict({
            "rules": {"game_version": "controlled", "blueprint_save": 363,
                      "product_shapes": {"Cement": "FlatConveyor"}},
        })
        blueprint = Blueprint(4, 4, 1, [Entity("kiln", "RotaryKiln", width=1, length=1)])
        result = encode_blueprint(blueprint, request)
        self.assertEqual(result.transport_count, 0)
        self.assertEqual(result.surface, ConcreteSurface(0, 3, 3, 3))

    def test_concrete_surrounds_occupied_box_on_all_four_sides(self):
        request = PlanningRequest.from_dict(self.CONTROLLED)
        for width, length in ((36, 10), (125, 126), (253, 253), (254, 254), (255, 255), (511, 259)):
            with self.subTest(size=(width, length)):
                bp = Blueprint(width + 7, length + 9, 1, [
                    Entity("a", "m", x=3, y=4), Entity("b", "m", x=width+2, y=length+3)])
                result = encode_blueprint(bp, request, label="DefaultConcrete_TerrainSurface")
                doc = LibraryBlueprint(result.code)
                self.assertEqual(doc.surface, ConcreteSurface(3, 5, width + 2, length + 2))
                self.assertEqual(doc.surface.to_dict()["area"], (width + 2) * (length + 2))
                first, last = (r.transform[:2] for r in doc.records)
                self.assertEqual(first, (doc.surface.x + 1, doc.surface.y + doc.surface.length - 2))
                self.assertEqual(last, (doc.surface.x + doc.surface.width - 2, doc.surface.y + 1))
                self.assertEqual(doc.data.count(b"DefaultConcrete_TerrainSurface"), 1)
                self.assertEqual(LibraryBlueprint(doc.write(doc.records)).data, doc.data)

    def test_game_surface_block_encoding_at_byte_boundary(self):
        writer = BlobWriter(("0.8.9", "unit", ""))
        ConcreteSurface(0, 0, 256, 256).write(writer)
        # 原版 0.8.9 的四块顺序、变长偏移和单字节边长。
        self.assertEqual(writer.a, bytes.fromhex(
            "808004 0000 0000 0104 04 0000ffff ff010001ff 00ff01ff01 ff01ff010101 0000010403 041e"
        ) + b"DefaultConcrete_TerrainSurface" + bytes(4))
        for args in ((-1, 0, 2, 2), (0, 65536, 2, 2), (0, 0, 0, 1), (0, 0, 1, 65536)):
            with self.subTest(rect=args), self.assertRaises(BlueprintCodeError):
                ConcreteSurface(*args)

    def test_surface_continues_original_string_table_with_duplicate_names(self):
        writer = BlobWriter(("A", "A", "A", "B"))
        ConcreteSurface(0, 0, 37, 11).write(writer)
        self.assertEqual(writer.a, bytes.fromhex(
            "9703 0101 0000 0104 01 0000250b 00000104 0500 061e"
        ) + b"DefaultConcrete_TerrainSurface" + bytes(4))

    def test_direct_encoding_requires_version_and_rejects_unspecified_recipe(self):
        blueprint = Blueprint(4, 4, 1, [Entity("machine", "m", recipe="unknown@recipe")])
        request = PlanningRequest.from_dict({"rules": {"blueprint_save": 363}})
        with self.assertRaisesRegex(BlueprintCodeError, "缺少游戏版本"):
            encode_blueprint(blueprint, request)
        request = PlanningRequest.from_dict(self.CONTROLLED)
        with self.assertRaisesRegex(BlueprintCodeError, "未登记的配方 unknown@recipe"):
            encode_blueprint(blueprint, request)


if __name__ == "__main__":
    unittest.main()
