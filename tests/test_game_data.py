import json
import tempfile
import unittest
from pathlib import Path

from coi_blueprint.game_data import icon_files, load_rule_package, request_with_game_data, resolve_data_dir
from coi_blueprint.production import PlanningRequest, plan_from_dict


class GameDataTests(unittest.TestCase):
    def make_export(self) -> Path:
        temp = tempfile.TemporaryDirectory(prefix="coi-data-test-")
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        (directory / "products.json").write_text(json.dumps({
            "game_version": "test-1",
            "products": [
                {"id": "Product_Ore", "name": "Ore", "icon_path": "Assets/Base/Products/Icons/Ore.svg"},
                {"id": "Product_Iron", "name": "Iron"},
            ],
        }), encoding="utf-8")
        (directory / "machines_and_buildings.json").write_text(json.dumps({
            "game_version": "test-1",
            "machines_and_buildings": [
                {
                    "id": "smelter",
                    "name": "Smelter",
                    "electricity_consumed": 10,
                    "footprint": [2, 3],
                    "recipes": [{
                        "id": "smelt",
                        "duration": 60,
                        "inputs": [{"name": "Ore", "quantity": 2}],
                        "outputs": [{"name": "Iron", "quantity": 1}],
                    }],
                },
                {
                    "id": "smelter_fast",
                    "name": "Smelter fast",
                    "electricity_consumed": 20,
                    "footprint": [3, 4],
                    "recipes": [{
                        "id": "smelt",
                        "duration": 0,
                        "inputs": [{"name": "Ore", "quantity": 2}],
                        "outputs": [{"name": "Iron", "quantity": 2}],
                    }],
                },
            ],
        }), encoding="utf-8")
        return directory

    def snapshot(self):
        def node(key, unlocks, parents=(), *, initial=False, any_parent=False):
            return {"id": key, "unlocks": unlocks, "parents": list(parents),
                    "initial": initial, "any_parent": any_parent}

        return {
            "schema": 1, "game_version": "test-1", "steam_build": "1234",
            "save_version": 42, "library_version": None, "machines": {}, "transports": {},
            "research": [
                node("start", ["smelter"], initial=True),
                node("a", ["smelt"], ["start"]),
                node("b", ["smelter_fast"]),
                node("either", ["smelter_fast"], ["a", "b"], any_parent=True),
                node("both", [], ["a", "b"]),
            ],
        }

    def test_snapshot_round_trip_and_version_checks(self):
        directory = self.make_export()
        raw = directory / "raw"
        raw.mkdir()
        for path in directory.glob("*.json"):
            path.rename(raw / path.name)
        path = directory / "prototypes.json"
        snapshot = self.snapshot()
        path.write_text(json.dumps(snapshot))
        expanded = request_with_game_data({"game_data": str(raw)})
        request = PlanningRequest.from_dict(expanded)
        self.assertEqual(request.prototype_snapshot, snapshot)
        self.assertEqual(request.blueprint_save, 42)
        self.assertTrue(any("1234" in line for line in request.data_diagnostics))
        for change in ({"game_version": "test-1b"}, {"schema": True}, {"schema": 2},
                       {"steam_build": 1234}, {"save_version": False}, {"library_version": "7"},
                       {"machines": {"m": {"recipes": {}, "rotations": [{}]}}},
                       {"research": snapshot["research"] * 2}, {"transports": {"belt": -1}}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                path.write_text(json.dumps(snapshot | change))
                load_rule_package(raw)
        path.write_text(json.dumps(snapshot))
        (directory / "manifest.json").write_text(json.dumps({"steam_build": "5678"}))
        with self.assertRaisesRegex(ValueError, "steam_build"):
            load_rule_package(raw)

    def test_custom_snapshot_preserves_patch_and_unknown_save(self):
        snapshot = self.snapshot() | {"game_version": "1.2.3", "save_version": None}
        rules = {"game_version": "1.2.3.0", "prototype_snapshot": snapshot, "blueprint_save": 99}
        request = PlanningRequest.from_dict({"rules": rules})
        self.assertIsNone(request.blueprint_save)
        self.assertIs(request.prototype_snapshot, snapshot)
        for version in ("1.2.3b", "1.2.3.1", "1.2.2"):
            with self.assertRaisesRegex(ValueError, "版本"):
                PlanningRequest.from_dict({"rules": rules | {"game_version": version}})

    def test_missing_snapshot_and_conflicting_progress(self):
        directory = self.make_export()
        value = {"game_data": str(directory)}
        request = PlanningRequest.from_dict(value)
        self.assertIsNone(request.prototype_snapshot)
        self.assertIsNone(request.blueprint_save)
        with self.assertRaisesRegex(ValueError, "rule_package"):
            request_with_game_data(value | {"progress": {"rule_package": "other"}})
        with self.assertRaisesRegex(ValueError, "科技"):
            PlanningRequest.from_dict(value | {"progress": {"completed": []}})

    def test_static_unlocks_use_original_ids_and_check_parents(self):
        directory = self.make_export()
        (directory / "prototypes.json").write_text(json.dumps(self.snapshot()))
        value = {"game_data": str(directory), "targets": {"Iron": 1}}
        fast = value | {"locked_recipes": {"Iron": "smelt@smelter_fast"}}
        exploration = plan_from_dict(fast)
        self.assertTrue(exploration["feasible"])
        self.assertFalse(exploration["tech_snapshot"]["static_unlocks_checked"])
        self.assertFalse(plan_from_dict(value | {"progress": {"completed_tech": []}})["feasible"])
        self.assertTrue(plan_from_dict(value | {"progress": {"completed": ["a"]}})["feasible"])
        self.assertFalse(plan_from_dict(fast | {"progress": {"completed": ["a"]}})["feasible"])
        for completed in (["a", "either"], ["a", "b", "both"]):
            result = plan_from_dict(fast | {"progress": {"completed_tech": completed}})
            self.assertTrue(result["feasible"])
            self.assertTrue(result["tech_snapshot"]["static_unlocks_checked"])
        for completed in (["unknown"], ["either"], ["a", "both"]):
            with self.assertRaisesRegex(ValueError, "科技"):
                plan_from_dict(value | {"progress": {"completed": completed}})
        with self.assertRaisesRegex(ValueError, "不一致"):
            plan_from_dict(value | {"progress": {"completed": [], "completed_tech": ["a"]}})

    def test_initial_and_unlisted_prototypes(self):
        directory = self.make_export()
        snapshot = self.snapshot()
        snapshot["research"][0]["unlocks"] = ["smelt"]
        (directory / "prototypes.json").write_text(json.dumps(snapshot))
        result = plan_from_dict({"game_data": str(directory), "targets": {"Iron": 1},
                                 "progress": {"completed_tech": []}})
        self.assertTrue(result["feasible"])

    def test_local_icon_directory_is_mapped_by_export_key(self):
        directory = self.make_export()
        (directory / "icons" / "products").mkdir(parents=True)
        (directory / "icons" / "machines").mkdir(parents=True)
        (directory / "icons" / "products" / "Ore.png").write_bytes(b"ore")
        (directory / "icons" / "machines" / "smelter.png").write_bytes(b"machine")
        package = load_rule_package(directory)
        icons = icon_files(package)
        self.assertEqual(icons["products"], {"Product_Ore": "Ore.png"})
        self.assertEqual(icons["machines"], {"smelter": "smelter.png"})

    def test_raw_export_is_converted_and_duplicate_recipe_ids_are_scoped(self):
        directory = self.make_export()
        package = load_rule_package(directory)
        self.assertEqual(package.game_version, "test-1")
        self.assertEqual(resolve_data_dir(directory), directory)
        self.assertEqual({recipe["id"] for recipe in package.recipes}, {"smelt@smelter", "smelt@smelter_fast"})
        self.assertEqual(package.recipes[1]["per_minute"], True)
        self.assertEqual(package.recipes[0]["inputs"], {"Product_Ore": 2.0})
        self.assertEqual(package.product_names["Product_Iron"], "Iron")
        self.assertEqual(package.external_materials, ("Product_Ore",))

    def test_request_accepts_display_names_and_uses_the_loaded_package(self):
        directory = self.make_export()
        request = request_with_game_data({
            "game_data": str(directory),
            "targets": {"Iron": 2},
            "external_supply": {"Ore": 2},
        })
        self.assertEqual(request["targets"], {"Product_Iron": 2})
        self.assertEqual(request["external_supply"], {"Product_Ore": 2})
        self.assertEqual(request["auto_external_materials"], ["Product_Ore"])
        self.assertEqual(request["progress"]["rule_package"], "coi-test-1")

        result = plan_from_dict({
            "data_dir": str(directory),
            "targets": {"Iron": 2},
            "external_supply": {"Ore": 2},
        })
        self.assertTrue(result["feasible"])
        self.assertEqual(result["net_outputs"], {"Product_Iron": 2.0})
        self.assertEqual(result["tech_snapshot"]["rule_package"], "coi-test-1")


if __name__ == "__main__":
    unittest.main()
