import unittest

from coi_blueprint.production import plan_from_dict


def shared_request(completed=None):
    return {
        "rules": {
            "machines": [
                {"id": "assembler", "tech": "base"},
                {"id": "advanced_assembler", "tech": "advanced"},
            ],
            "recipes": [
                {"id": "make_a", "machine": "assembler", "tech": "base", "cycle_seconds": 60,
                 "inputs": {}, "outputs": {"A": 30}},
                {"id": "make_b", "machine": "assembler", "tech": "base", "cycle_seconds": 60,
                 "inputs": {"A": 20}, "outputs": {"B": 10}},
                {"id": "make_a_advanced", "machine": "advanced_assembler", "tech": "advanced", "cycle_seconds": 60,
                 "inputs": {}, "outputs": {"A": 60}},
            ],
        },
        "progress": {"completed_tech": ["base"] if completed is None else completed},
        "targets": {"A": 60, "B": 20},
    }


class ProductionTests(unittest.TestCase):
    def test_generator_power_is_continuous_and_fuel_is_per_cycle(self):
        power = "Product_Virtual_Electricity"
        request = {
            "rules": {"machines": [{"id": "generator"}],
                      "recipes": [{"id": "generate", "machine": "generator", "cycle_seconds": 20,
                                   "inputs": {"fuel": 1}, "outputs": {power: 800, "exhaust": 2}}]},
            "targets": {power: 801}, "external_supply": {"fuel": 6},
        }
        result = plan_from_dict(request)
        self.assertTrue(result["feasible"])
        self.assertEqual(result["recipe_runs"][0]["machine_count"], 2)
        self.assertAlmostEqual(result["external_inputs"]["fuel"], 3 * 801/800)
        self.assertAlmostEqual(result["net_outputs"]["exhaust"], 6 * 801/800)

    def test_diesel_108_automatic_and_locked_distillation(self):
        # 同一组外供上限下，只有分段蒸馏需要锅炉供汽。数量均按每分钟计。
        request = {
            "rules": {
                "machines": [{"id": "basic"}, {"id": "boiler"},
                             {"id": "tower1", "tech": "advanced"}, {"id": "tower2", "tech": "advanced"}],
                "recipes": [
                    {"id": "basic", "machine": "basic", "inputs": {"crude": 60, "coal": 6},
                     "outputs": {"diesel": 27, "wastewater": 15}},
                    {"id": "steam", "machine": "boiler", "inputs": {"water": 48, "coal": 30},
                     "outputs": {"steam": 48}},
                    {"id": "stage1", "machine": "tower1", "inputs": {"crude": 60, "steam": 6},
                     "outputs": {"medium": 48, "heavy": 12, "sour_water": 18}},
                    {"id": "stage2", "machine": "tower2", "inputs": {"medium": 48, "steam": 3},
                     "outputs": {"diesel": 36, "light": 30}},
                ],
            },
            "targets": {"diesel": 108},
            "external_supply": {"crude": 400, "coal": 400, "water": 40},
            "progress": {"completed_tech": ["advanced"]},
        }
        locked = dict(request, locked_recipes={"diesel": "stage2"})
        staged = plan_from_dict(request)
        self.assertTrue(staged["feasible"])
        self.assertEqual(staged["machines_by_type"], {"tower1": 3, "tower2": 3, "boiler": 1})
        self.assertEqual(staged["external_inputs"], {"crude": 180, "coal": 16.875, "water": 27})
        self.assertEqual(staged["net_outputs"], {"diesel": 108, "heavy": 36, "light": 90, "sour_water": 54})
        self.assertEqual(plan_from_dict(locked)["recipe_runs"], staged["recipe_runs"])
        for change in ({"progress": {"completed_tech": []}}, {"locked_recipes": {"diesel": "basic"}},
                       {"external_supply": {"crude": 400, "coal": 400}}):
            with self.subTest(change=change):
                basic = plan_from_dict(dict(request, **change))
                self.assertTrue(basic["feasible"])
                self.assertEqual(basic["machines_by_type"], {"basic": 4})
                self.assertEqual(basic["external_inputs"], {"crude": 240, "coal": 24})
                self.assertEqual(basic["net_outputs"], {"diesel": 108, "wastewater": 60})
        unavailable = plan_from_dict(dict(locked, progress={"completed_tech": []}))
        self.assertFalse(unavailable["feasible"])
        self.assertEqual(unavailable["shortfalls"], {"diesel": 108})

    def test_external_supply_offsets_demand_without_promoting_a_recipe(self):
        request = {
            "rules": {
                "machines": [{"id": "unit"}],
                "recipes": [
                    {"id": "cheap", "machine": "unit", "inputs": {"other": 1, "fuel": 1},
                     "outputs": {"liquid": 4}},
                    {"id": "primary", "machine": "unit", "inputs": {"ore": 3, "fuel": 1},
                     "outputs": {"liquid": 2, "residue": 1}},
                    {"id": "cast", "machine": "unit", "inputs": {"liquid": 2}, "outputs": {"part": 1}},
                ],
            },
            "auto_external_materials": ["ore", "other", "fuel"],
            "targets": {"part": 1},
            "external_supply": {"ore": 3, "fuel": 1},
        }
        for supply in ({}, {"ore": 3, "fuel": 1}, {"ore": 2}, {"ore": 0}):
            with self.subTest(supply=supply):
                automatic = plan_from_dict(dict(request, external_supply=supply))
                self.assertTrue(automatic["feasible"])
                self.assertEqual(automatic["external_inputs"], {"other": .5, "fuel": .5})
                self.assertEqual(automatic["net_outputs"], {"part": 1})
        for amount in (1, 2, 5):
            with self.subTest(amount=amount):
                partial = plan_from_dict(dict(request, external_supply={"ore": 3, "liquid": amount}))
                expected = {"liquid": min(2, amount)}
                if amount < 2:
                    expected.update(other=.25, fuel=.25)
                self.assertEqual(partial["external_inputs"], expected)
                self.assertEqual(partial["machines_by_type"], {"unit": 2 if amount < 2 else 1})
                self.assertEqual(partial["net_outputs"], {"part": 1})
        request["locked_recipes"] = {"liquid": "primary"}
        result = plan_from_dict(request)
        self.assertEqual(result["external_inputs"], {"ore": 3, "fuel": 1})
        self.assertEqual(result["net_outputs"], {"part": 1, "residue": 1})
        limited = plan_from_dict(dict(request, external_supply={"ore": 2}))
        self.assertFalse(limited["feasible"])
        self.assertEqual(limited["shortfalls"], {"ore": 1})
        self.assertNotIn("other", limited["external_inputs"])
        disabled = plan_from_dict(dict(request, locked_recipes={}, disabled_recipes=["cheap"]))
        self.assertEqual(disabled["external_inputs"], result["external_inputs"])

    def test_fallback_does_not_treat_supplied_intermediate_as_a_shorter_recipe(self):
        request = {
            "rules": {
                "machines": [{"id": "unit"}],
                "recipes": [
                    {"id": "unavailable", "machine": "unit", "inputs": {"missing": 1}, "outputs": {"part": 8}},
                    {"id": "normal", "machine": "unit", "inputs": {"A": 1}, "outputs": {"part": 4}},
                    {"id": "alternative", "machine": "unit", "inputs": {"B": 1}, "outputs": {"part": 2}},
                    {"id": "make_a", "machine": "unit", "inputs": {"raw": 1}, "outputs": {"A": 1}},
                    {"id": "make_b", "machine": "unit", "inputs": {"A": 1}, "outputs": {"B": 1}},
                ],
            },
            "auto_external_materials": ["raw"],
            "targets": {"part": 4},
        }
        for supply in ({}, {"B": 2}):
            with self.subTest(supply=supply):
                plan = plan_from_dict(dict(request, external_supply=supply))
                self.assertTrue(plan["feasible"])
                self.assertEqual(plan["external_inputs"], {"raw": 1})
                self.assertEqual({row["recipe_id"] for row in plan["recipe_runs"]}, {"make_a", "normal"})

    def test_shared_intermediate_matches_hand_calculation(self):
        result = plan_from_dict(shared_request())
        self.assertTrue(result["feasible"])
        self.assertEqual(result["machine_count"], 6)
        self.assertEqual(result["gross_rates"], {"A": 100.0, "B": 20.0})
        self.assertEqual(result["internal_flow"], {"A": 40.0})
        self.assertEqual(result["net_outputs"], {"A": 60.0, "B": 20.0})

    def test_advanced_technology_reduces_machine_count(self):
        result = plan_from_dict(shared_request(["base", "advanced"]))
        self.assertTrue(result["feasible"])
        self.assertEqual(result["machine_count"], 4)
        rows = {row["recipe_id"]: row for row in result["recipe_runs"]}
        self.assertIn("make_a_advanced", rows)
        self.assertNotIn("make_a", rows)

    def test_external_supply_stops_upstream_expansion(self):
        request = shared_request()
        request["targets"] = {"B": 20}
        request["external_supply"] = {"A": 40}
        result = plan_from_dict(request)
        self.assertTrue(result["feasible"])
        self.assertEqual(result["machine_count"], 2)
        self.assertEqual(result["external_inputs"], {"A": 40.0})
        self.assertNotIn("make_a", {row["recipe_id"] for row in result["recipe_runs"]})

    def test_external_supply_only_covers_internal_use_for_target(self):
        request = shared_request()
        request["external_supply"] = {"A": 60}
        result = plan_from_dict(request)
        self.assertTrue(result["feasible"])
        self.assertEqual(result["gross_rates"]["A"], 60.0)
        self.assertEqual(result["internal_flow"], {"A": 40.0})
        self.assertEqual(result["external_inputs"], {"A": 40.0})
        self.assertEqual(result["net_outputs"], {"A": 60.0, "B": 20.0})

    def test_external_supply_cannot_satisfy_net_target_without_recipe(self):
        request = {
            "rules": {"machines": [], "recipes": []},
            "progress": {"completed_tech": ["base"]},
            "targets": {"wood": 10},
            "external_supply": {"wood": 100},
        }
        result = plan_from_dict(request)
        self.assertFalse(result["feasible"])
        self.assertEqual(result["machine_count"], 0)
        self.assertEqual(result["external_inputs"], {})
        self.assertEqual(result["shortfalls"], {"wood": 10.0})

    def test_auto_external_material_cannot_satisfy_net_target(self):
        request = {
            "rules": {"machines": [], "recipes": []},
            "progress": {"completed_tech": ["base"]},
            "targets": {"wood": 10},
            "auto_external_materials": ["wood"],
        }
        result = plan_from_dict(request)
        self.assertFalse(result["feasible"])
        self.assertEqual(result["machine_count"], 0)
        self.assertEqual(result["external_inputs"], {})
        self.assertEqual(result["shortfalls"], {"wood": 10.0})

    def test_zero_explicit_external_supply_overrides_auto_external(self):
        request = {
            "rules": {
                "machines": [{"id": "machine", "tech": "base"}],
                "recipes": [{
                    "id": "make_b", "machine": "machine", "tech": "base",
                    "cycle_seconds": 60, "inputs": {"A": 10}, "outputs": {"B": 10},
                }],
            },
            "progress": {"completed_tech": ["base"]},
            "targets": {"B": 10},
            "external_supply": {"A": 0},
            "auto_external_materials": ["A"],
        }
        result = plan_from_dict(request)
        self.assertFalse(result["feasible"])
        self.assertEqual(result["external_inputs"], {})
        self.assertEqual(result["shortfalls"], {"A": 10.0})

    def test_missing_recipe_reports_shortfall(self):
        request = shared_request()
        request["rules"]["recipes"] = [request["rules"]["recipes"][0]]
        request["targets"] = {"B": 1}
        result = plan_from_dict(request)
        self.assertFalse(result["feasible"])
        self.assertIn("B", result["shortfalls"])
        self.assertEqual(sum("物料 B 缺少可用配方" in item for item in result["diagnostics"]), 1)

    def test_strict_budget_rejects_over_budget_plan(self):
        request = shared_request()
        request["budget"] = {"power": 50}
        request["budget_mode"] = "strict"
        request["rules"]["machines"][0]["power"] = 10
        result = plan_from_dict(request)
        self.assertFalse(result["feasible"])
        self.assertEqual(result["budget_shortfalls"], {"power": 10.0})

    def test_strict_zero_budget_is_enforced(self):
        request = shared_request()
        request["budget"] = {"power": 0}
        request["budget_mode"] = "strict"
        request["rules"]["machines"][0]["power"] = 10
        result = plan_from_dict(request)
        self.assertFalse(result["feasible"])
        self.assertEqual(result["budget_shortfalls"], {"power": 60.0})

    def test_planning_budget_reports_gap_without_hiding_candidate(self):
        request = shared_request()
        request["budget"] = {"power": 50}
        request["rules"]["machines"][0]["power"] = 10
        result = plan_from_dict(request)
        self.assertTrue(result["feasible"])
        self.assertEqual(result["budget_shortfalls"], {"power": 10.0})
        self.assertIn("资源 power 超出预算", " ".join(result["diagnostics"]))

    def test_cycle_returns_diagnostic_instead_of_running_forever(self):
        request = {
            "rules": {
                "machines": [{"id": "machine", "tech": "base"}],
                "recipes": [{
                    "id": "cycle", "machine": "machine", "tech": "base",
                    "cycle_seconds": 60, "inputs": {"A": 1}, "outputs": {"A": 1},
                }],
            },
            "progress": {"completed_tech": ["base"]},
            "targets": {"A": 1},
        }
        result = plan_from_dict(request)
        self.assertFalse(result["feasible"])
        self.assertTrue(any("循环" in item for item in result["diagnostics"]))

    def test_deep_acyclic_shared_material_is_expanded_to_final_demand(self):
        request = {
            "rules": {
                "machines": [{"id": "machine", "tech": "base"}],
                "recipes": [
                    {"id": "make_a", "machine": "machine", "tech": "base",
                     "cycle_seconds": 60, "inputs": {"X": 1, "B": 1}, "outputs": {"A": 1}},
                    {"id": "make_b", "machine": "machine", "tech": "base",
                     "cycle_seconds": 60, "inputs": {"X": 1, "C": 1}, "outputs": {"B": 1}},
                    {"id": "make_c", "machine": "machine", "tech": "base",
                     "cycle_seconds": 60, "inputs": {"X": 1, "D": 1}, "outputs": {"C": 1}},
                    {"id": "make_d", "machine": "machine", "tech": "base",
                     "cycle_seconds": 60, "inputs": {"X": 1, "E": 1}, "outputs": {"D": 1}},
                    {"id": "make_e", "machine": "machine", "tech": "base",
                     "cycle_seconds": 60, "inputs": {"X": 1}, "outputs": {"E": 1}},
                    {"id": "make_x", "machine": "machine", "tech": "base",
                     "cycle_seconds": 60, "inputs": {}, "outputs": {"X": 1}},
                ],
            },
            "progress": {"completed_tech": ["base"]},
            "targets": {"A": 1},
        }
        result = plan_from_dict(request)
        self.assertTrue(result["feasible"])
        self.assertEqual(result["gross_rates"]["X"], 5.0)
        self.assertEqual(result["internal_flow"]["X"], 5.0)
        self.assertEqual(result["net_outputs"], {"A": 1.0})
        rows = {row["recipe_id"]: row for row in result["recipe_runs"]}
        self.assertEqual(rows["make_x"]["machine_equivalents"], 5.0)

    def test_auto_external_material_stops_cycle_expansion(self):
        request = {
            "rules": {
                "machines": [{"id": "machine", "tech": "base"}],
                "recipes": [
                    {"id": "make_a", "machine": "machine", "tech": "base",
                     "cycle_seconds": 60, "inputs": {"scrap": 1}, "outputs": {"A": 1}},
                    {"id": "press", "machine": "machine", "tech": "base",
                     "cycle_seconds": 60, "inputs": {"scrap": 1}, "outputs": {"pressed": 1}},
                    {"id": "shred", "machine": "machine", "tech": "base",
                     "cycle_seconds": 60, "inputs": {"pressed": 1}, "outputs": {"scrap": 1}},
                ],
            },
            "progress": {"completed_tech": ["base"]},
            "targets": {"A": 1},
            "auto_external_materials": ["scrap"],
        }
        result = plan_from_dict(request)
        self.assertTrue(result["feasible"])
        self.assertEqual(result["external_inputs"], {"scrap": 1.0})
        self.assertNotIn("press", {row["recipe_id"] for row in result["recipe_runs"]})
        self.assertNotIn("shred", {row["recipe_id"] for row in result["recipe_runs"]})

    def test_duplicate_recipe_cannot_overwrite_another_machine(self):
        request = shared_request(["base"])
        request["rules"]["recipes"][1]["id"] = "make_a"
        with self.assertRaisesRegex(ValueError, "配方 ID 重复"):
            plan_from_dict(request)

    def test_co_product_does_not_hide_a_locked_target_or_an_unavailable_recipe(self):
        request = {
            "targets": {"A": 1, "B": 2},
            "rules": {
                "machines": [{"id": "m"}],
                "recipes": [
                    {"id": "together", "machine": "m", "outputs": {"A": 1, "B": 2}},
                    {"id": "separate", "machine": "m", "outputs": {"B": 4}},
                ],
            },
            "locked_recipes": {"B": "separate"},
        }
        plan = plan_from_dict(request)
        self.assertTrue(plan["feasible"])
        self.assertEqual({row["recipe_id"] for row in plan["recipe_runs"]}, {"separate", "together"})
        self.assertEqual(plan["net_outputs"], {"A": 1, "B": 4})
        request["disabled_recipes"] = ["separate"]
        plan = plan_from_dict(request)
        self.assertFalse(plan["feasible"])
        self.assertEqual(plan["shortfalls"], {"B": 2})

    def test_locked_recipe_and_machine_tier_change_plan(self):
        request = shared_request(["base", "advanced"])
        request["rules"]["machines"][0]["tier"] = 1
        request["rules"]["machines"][1]["tier"] = 2
        request["rules"]["recipes"][0]["tier"] = 1
        request["rules"]["recipes"][1]["tier"] = 1
        request["rules"]["recipes"][2]["tier"] = 2
        request["max_machine_tier"] = 1
        request["locked_recipes"] = {"A": "make_a"}
        result = plan_from_dict(request)
        self.assertTrue(result["feasible"])
        rows = {row["recipe_id"] for row in result["recipe_runs"]}
        self.assertIn("make_a", rows)
        self.assertNotIn("make_a_advanced", rows)

    def test_acyclic_alternative_is_selected_when_preferred_recipe_cycles(self):
        request = {
            "rules": {
                "machines": [{"id": "machine", "tech": None}],
                "recipes": [
                    {"id": "make_a", "machine": "machine", "cycle_seconds": 60,
                     "inputs": {"B": 1}, "outputs": {"A": 1}},
                    {"id": "make_b_from_a", "machine": "machine", "cycle_seconds": 60,
                     "inputs": {"A": 1}, "outputs": {"B": 2}},
                    {"id": "make_b_from_c", "machine": "machine", "cycle_seconds": 60,
                     "inputs": {"C": 1}, "outputs": {"B": 1}},
                    {"id": "make_c", "machine": "machine", "cycle_seconds": 60,
                     "inputs": {}, "outputs": {"C": 1}},
                ],
            },
            "progress": {"completed_tech": []},
            "targets": {"A": 1},
        }
        result = plan_from_dict(request)
        self.assertTrue(result["feasible"], result["diagnostics"])
        rows = {row["recipe_id"] for row in result["recipe_runs"]}
        self.assertEqual(rows, {"make_a", "make_b_from_c", "make_c"})

        request["locked_recipes"] = {"B": "make_b_from_a"}
        result = plan_from_dict(request)
        self.assertFalse(result["feasible"])
        self.assertTrue(any("循环" in item for item in result["diagnostics"]))

    def test_depth_fallback_replaces_late_cycle_with_short_route(self):
        request = {
            "rules": {
                "machines": [{"id": "machine"}],
                "recipes": [
                    {"id": "make_a", "machine": "machine", "inputs": {"B": 1}, "outputs": {"A": 1}},
                    {"id": "make_b_bad", "machine": "machine", "inputs": {"C": 1}, "outputs": {"B": 1}},
                    {"id": "make_b_good", "machine": "machine", "inputs": {"D": 1}, "outputs": {"B": 1}},
                    {"id": "make_c", "machine": "machine", "inputs": {"B": 1}, "outputs": {"C": 1}},
                    {"id": "make_d", "machine": "machine", "inputs": {}, "outputs": {"D": 1}},
                ],
            },
            "progress": {"completed_tech": []},
            "targets": {"A": 1},
        }
        result = plan_from_dict(request)
        self.assertTrue(result["feasible"], result["diagnostics"])
        self.assertEqual(
            {row["recipe_id"] for row in result["recipe_runs"]},
            {"make_a", "make_b_good", "make_d"},
        )

    def test_self_cycle_is_unavailable_even_with_an_alternate_output(self):
        request = {
            "rules": {
                "machines": [{"id": "machine"}],
                "recipes": [
                    {"id": "self_cycle", "machine": "machine", "inputs": {"A": 1}, "outputs": {"A": 2}},
                ],
            },
            "progress": {"completed_tech": []},
            "targets": {"A": 1},
        }
        result = plan_from_dict(request)
        self.assertFalse(result["feasible"])
        self.assertEqual(result["shortfalls"], {"A": 1.0})
        self.assertTrue(any("循环" in item for item in result["diagnostics"]))

    def test_finite_external_supply_leaves_remaining_input_shortfall(self):
        request = {
            "rules": {
                "machines": [{"id": "machine"}],
                "recipes": [
                    {"id": "make_a", "machine": "machine", "inputs": {"X": 1}, "outputs": {"A": 1}},
                ],
            },
            "progress": {"completed_tech": []},
            "targets": {"A": 2},
            "external_supply": {"X": 1},
        }
        result = plan_from_dict(request)
        self.assertFalse(result["feasible"])
        self.assertEqual(result["external_inputs"], {"X": 1.0})
        self.assertEqual(result["shortfalls"], {"X": 1.0})

    def test_byproduct_covers_required_material_without_zero_gap(self):
        request = {
            "rules": {
                "machines": [{"id": "machine"}],
                "recipes": [
                    {"id": "make_a_and_b", "machine": "machine", "inputs": {},
                     "outputs": {"A": 1, "B": 1}},
                ],
            },
            "progress": {"completed_tech": []},
            "targets": {"A": 1, "B": 1},
        }
        result = plan_from_dict(request)
        self.assertTrue(result["feasible"], result["diagnostics"])
        self.assertEqual(result["shortfalls"], {})
        self.assertEqual(result["net_outputs"], {"A": 1.0, "B": 1.0})


if __name__ == "__main__":
    unittest.main()
