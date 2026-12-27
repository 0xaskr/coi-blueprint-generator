import unittest
from copy import deepcopy

from coi_blueprint.geometry import validate_from_dict


def valid_blueprint():
    return {
        "width": 10,
        "length": 5,
        "height": 1,
        "entities": [
            {
                "id": "source",
                "prototype": "assembler",
                "position": [0, 0, 0],
                "width": 2,
                "length": 2,
                "ports": [{"id": "out", "offset": [2, 0, 0], "direction": 1, "capacity": 10}],
            },
            {
                "id": "sink",
                "prototype": "assembler",
                "position": [5, 0, 0],
                "width": 2,
                "length": 2,
                "ports": [{"id": "in", "offset": [0, 0, 0], "direction": 3, "capacity": 10}],
            },
        ],
        "connections": [{
            "id": "line",
            "source_entity": "source",
            "source_port": "out",
            "target_entity": "sink",
            "target_port": "in",
            "path": [[2, 0, 0], [5, 0, 0]],
            "capacity": 10,
            "flow": 5,
        }],
    }


class GeometryTests(unittest.TestCase):
    def test_valid_blueprint(self):
        result = validate_from_dict(valid_blueprint())
        self.assertTrue(result["valid"])
        self.assertEqual(result["checked_connections"], 1)

    def test_overlap_and_out_of_bounds_are_located(self):
        value = valid_blueprint()
        value["entities"][1]["position"] = [1, 1, 0]
        value["entities"][1]["width"] = 4
        value["entities"][1]["length"] = 6
        result = validate_from_dict(value)
        codes = {issue["code"] for issue in result["issues"]}
        self.assertIn("overlap", codes)
        self.assertIn("out_of_bounds", codes)

    def test_capacity_and_port_direction_fail_independently(self):
        value = valid_blueprint()
        value["connections"][0]["flow"] = 11
        value["entities"][0]["ports"][0]["direction"] = 3
        result = validate_from_dict(value)
        codes = {issue["code"] for issue in result["issues"]}
        self.assertIn("capacity_exceeded", codes)
        self.assertIn("source_direction", codes)

    def test_unknown_port_is_reported(self):
        value = valid_blueprint()
        value["connections"][0]["target_port"] = "missing"
        result = validate_from_dict(value)
        self.assertFalse(result["valid"])
        self.assertIn("unknown_port", {issue["code"] for issue in result["issues"]})

    def test_unequal_diagonal_is_reported_without_walking_it(self):
        value = valid_blueprint()
        value["connections"][0]["path"].insert(1, [4, 1, 0])
        issues = validate_from_dict(value)["issues"]
        self.assertTrue(any(i["code"] == "diagonal_path" and i["connection_id"] == "line" for i in issues))

    def test_shared_capacity_uses_physical_unit_segments(self):
        value = valid_blueprint()
        value["entities"][0]["ports"][0]["capacity"] = 20
        value["entities"][1]["ports"][0]["capacity"] = 20
        second = deepcopy(value["connections"][0])
        second["id"] = "line-2"
        second["flow"] = 6
        second["path"] = [[2, 0, 0], [3, 0, 0], [5, 0, 0]]
        value["connections"][0]["flow"] = 6
        value["connections"].append(second)
        issues = validate_from_dict(value)["issues"]
        self.assertIn("shared_capacity_exceeded", {issue["code"] for issue in issues})

    def test_path_y_boundary_and_z_boundary_fail_without_expansion(self):
        value = valid_blueprint()
        value["connections"][0]["path"] = [[2, 0, 0], [2, -1, 0], [5, 0, 0]]
        issues = validate_from_dict(value)["issues"]
        self.assertIn("path_out_of_bounds", {issue["code"] for issue in issues})

        value = valid_blueprint()
        value["connections"][0]["path"] = [[2, 0, 0], [2, 0, 2], [5, 0, 0]]
        issues = validate_from_dict(value)["issues"]
        self.assertIn("path_out_of_bounds", {issue["code"] for issue in issues})

    def test_material_and_duplicate_connection_are_rejected(self):
        value = valid_blueprint()
        value["connections"][0]["material"] = "iron"
        value["entities"][0]["ports"][0]["material"] = "iron"
        value["entities"][1]["ports"][0]["material"] = "copper"
        duplicate = deepcopy(value["connections"][0])
        value["connections"].append(duplicate)
        codes = {issue["code"] for issue in validate_from_dict(value)["issues"]}
        self.assertIn("material_mismatch", codes)
        self.assertIn("duplicate_connection", codes)

    def test_extremely_long_out_of_bounds_path_reports_one_evidence(self):
        value = valid_blueprint()
        value["connections"][0]["path"] = [[2, 0, 0], [10**12, 0, 0], [5, 0, 0]]
        issues = validate_from_dict(value)["issues"]
        out_of_bounds = [issue for issue in issues if issue["code"] == "path_out_of_bounds"]
        self.assertEqual(len(out_of_bounds), 1)

    def test_port_capacity_is_shared_across_connections(self):
        value = valid_blueprint()
        value["entities"][0]["ports"][0]["capacity"] = 10
        value["entities"][1]["ports"][0]["capacity"] = 20
        second = deepcopy(value["connections"][0])
        second["id"] = "line-2"
        second["flow"] = 6
        second["capacity"] = 20
        value["connections"][0]["flow"] = 6
        value["connections"].append(second)
        self.assertIn("port_capacity_exceeded", {issue["code"] for issue in validate_from_dict(value)["issues"]})

    def test_many_overlapping_entities_keep_one_issue_per_entity(self):
        value = {"width": 2001, "length": 2, "height": 1, "entities": [], "connections": []}
        for index in range(2000):
            value["entities"].append({
                "id": f"machine-{index}", "prototype": "assembler",
                "position": [index, 0, 0], "width": 2, "length": 1,
            })
        result = validate_from_dict(value)
        overlaps = [issue for issue in result["issues"] if issue["code"] == "overlap"]
        self.assertEqual(len(overlaps), 1999)
        self.assertEqual({issue["entity_id"] for issue in overlaps}, {f"machine-{i}" for i in range(1, 2000)})

    def test_extremely_long_valid_path_does_not_expand_each_cell(self):
        value = valid_blueprint()
        value["width"] = 10**9 + 2
        value["entities"][1]["position"] = [10**9, 0, 0]
        value["connections"][0]["path"] = [[2, 0, 0], [10**9, 0, 0]]
        self.assertTrue(validate_from_dict(value)["valid"])

    def test_reverse_turn_reports_collision_at_low_endpoint(self):
        value = valid_blueprint()
        value["entities"].append({
            "id": "blocker", "prototype": "assembler", "position": [2, 0, 0],
            "width": 1, "length": 1,
        })
        value["connections"][0]["path"] = [[2, 0, 0], [5, 0, 0], [2, 0, 0], [5, 0, 0]]
        collisions = [issue for issue in validate_from_dict(value)["issues"] if issue["code"] == "path_collision"]
        self.assertTrue(any(issue["entity_id"] == "blocker" and issue["location"] == [2, 0, 0] for issue in collisions))


if __name__ == "__main__":
    unittest.main()
