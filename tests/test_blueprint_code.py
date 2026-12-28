import base64
import gzip
import unittest

from coi_blueprint.blueprint import Blueprint, Entity
from coi_blueprint.blueprint_code import BlueprintCodeError, encode_blueprint
from coi_blueprint.layout import generate_from_dict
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
        payload = gzip.decompress(base64.b64decode(result["blueprint_code"].split(":", 1)[1]))
        self.assertIn(b"FlatConveyorT3", payload)
        # 两端朝南回接端口，运输格为 (2,0,0)、(7,0,0)、(7,-3,0)。
        self.assertIn(bytes([0, 1, 0, 0, 1, 0, 3, 4, 0, 0, 14, 0, 0, 14, 5, 0]), payload)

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
