import unittest

from coi_blueprint.geometry import validate_from_dict
from coi_blueprint.layout import generate_from_dict


class LayoutTests(unittest.TestCase):
    def test_generate_connects_shared_line_and_passes_geometry(self):
        request = {
            "rectangle": {"width": 64, "length": 16, "height": 1},
            "rules": {
                "machines": [{"id": "m", "tech": "base", "width": 2, "length": 2}],
                "recipes": [
                    {"id": "make_a", "machine": "m", "tech": "base", "cycle_seconds": 60,
                     "outputs": {"A": 30}},
                    {"id": "make_b", "machine": "m", "tech": "base", "cycle_seconds": 60,
                     "inputs": {"A": 20}, "outputs": {"B": 10}},
                ],
            },
            "progress": {"completed_tech": ["base"]},
            "targets": {"A": 60, "B": 20},
        }
        result = generate_from_dict(request)
        self.assertTrue(result["plan"]["valid"])
        self.assertIsNotNone(result["blueprint"])
        self.assertEqual(len(result["blueprint"]["connections"]), 3)
        validation = validate_from_dict(result["blueprint"])
        self.assertTrue(validation["valid"], validation["issues"])
        self.assertTrue(result["report"]["valid"])

    def test_infeasible_and_empty_requests_have_no_blueprint_or_code(self):
        empty = generate_from_dict({"rules": {"machines": [], "recipes": []}, "targets": {}})
        self.assertIsNotNone(empty["blueprint"])
        self.assertFalse(empty["report"]["valid"])
        self.assertIsNone(empty["blueprint_code"])

        infeasible = generate_from_dict({
            "rules": {"machines": [{"id": "m"}], "recipes": []},
            "targets": {"cement": 1},
        })
        self.assertFalse(infeasible["plan"]["feasible"])
        self.assertIsNone(infeasible["blueprint"])
        self.assertIsNone(infeasible["report"])
        self.assertIsNone(infeasible["blueprint_code"])


if __name__ == "__main__":
    unittest.main()
