from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from coi_blueprint.native import layout_production
from coi_blueprint.production import PlanningRequest
from tools.compare_layouts import (
    ALL_CASES, BUILD, CASES, COMPLEX, ITERATIONS, Case, baseline, buffered_regression, compare, describe, main,
    comparison_request, products, recipe_counts, regression, request_for, score,
)

# 第三轮与玩家配平后仍然落后的七个工况，记录第四轮原版读回对应的面积。
V4_AREAS = {
    "1119.3": 1845, "1119.4": 2580, "1119.5": 3936,
    "542.1": 924, "542.13": 1536, "542.15": 806, "542.16": 806,
}
V5_XY = {"542.15": [61, 12], "542.16": [61, 12], "425.1": [97, 12], "glass": [13, 30]}


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.case = Case({"test": (9, 4)}, {"A": 4}, {"B": 2}, {"A": 4, "C": 1},
                         {"A": "R"}, {"M": 1})
        self.result = {
            "request": request_for(self.case, ITERATIONS),
            "blueprint_code": "sample", "report": {"valid": True},
            "footprint": {"width": 6, "length": 6},
            "plan": {
                "valid": True, "feasible": True,
                "external_inputs": {"Product_B": 2},
                "net_outputs": {"Product_A": 4, "Product_C": 1},
                "recipe_runs": [{"recipe_id": "R"}],
                "machines_by_type": {"M": 1},
            },
        }
        self.old = {"xy": [9, 4], "machines": {"M": 1}}

    def test_buffered_factory_baseline_preserves_scope_and_checks_physical_flows(self):
        previous = baseline("buffered")
        self.assertEqual({key: (score(row["xy"])[0], row["warehouses"]) for key, row in previous.items()},
                         {"542.15": (1700, 24), "542.16": (1785, 28), "425.1": (2550, 36)})
        old = previous["542.15"]
        self.assertNotIn("buffer_io", old["request"]["preferences"])
        self.assertTrue(buffered_regression(old, self.result)["errors"])

    def test_compare_area_then_side_difference(self):
        for w, h, status in [(6, 6, "胜"), (4, 9, "平"), (2, 18, "负"), (1, 35, "胜"), (6, 7, "负")]:
            with self.subTest(w=w, h=h):
                self.result["footprint"] = {"width": w, "length": h}
                self.assertEqual(compare(self.case, self.result), [("test", status)])

    def test_changed_counts_missing_coproduct_and_failed_validation_are_not_wins(self):
        self.result["plan"]["machines_by_type"]["M"] += 1
        self.assertEqual(compare(self.case, self.result), [("test", "未配平 设备")])
        del self.result["plan"]["net_outputs"]["Product_C"]
        self.result["report"]["valid"] = False
        self.assertEqual(compare(self.case, self.result), [("test", "未配平 出码、净输出、设备")])

    def test_generated_baseline_includes_all_cases_and_excludes_invalid_previews(self):
        old = baseline("original")
        self.assertEqual((len(CASES), len(COMPLEX)), (12, 17))
        self.assertEqual(old.keys(), ALL_CASES.keys())
        self.assertEqual({k for k, v in old.items() if v["xy"] is None},
                         {"1119.3", "1119.4", "1204.1", "758.27", "1037.0"})
        self.assertEqual(old["1119.5"]["xy"], [16, 648])
        self.assertEqual(sum(old["1119.5"]["machines"].values()), 192)
        self.assertEqual(old["copper"]["machines"]["CopperElectrolysis"], 4)
        self.assertEqual(CASES["copper"].counts["CopperElectrolysis"], 2)
        for key, measurement in old.items():
            with self.subTest(key=key):
                self.assertTrue(all(n > 0 for n in measurement["machines"].values()))
                if xy := measurement["xy"]:
                    self.assertEqual(len(xy), 2)
                    self.assertTrue(all(n > 0 for n in xy))

    def test_v3_preserves_verified_layouts_and_player_machine_assignments(self):
        latest = baseline()
        self.assertEqual(latest, baseline("v3"))
        self.assertEqual(len(latest), 29)
        self.assertEqual({k for k, row in latest.items() if not row["xy"]}, {"1204.1", "758.27", "1037.0"})
        self.assertEqual(latest["1119.5"]["xy"], [66, 112])
        self.assertEqual(sum(latest["1119.5"]["machines"].values()), 68)
        self.assertEqual(latest["sand"]["xy"], [31, 16])
        self.assertEqual(sum(1 for k, row in latest.items() if row["xy"] and row["machines"] == ALL_CASES[k].counts), 22)
        for key, row in latest.items():
            with self.subTest(key=key):
                case = ALL_CASES[key]
                self.assertEqual(set(row["player_recipes"]), set(case.locks.values()))
                machines = {}
                for machine, count in row["player_recipes"].values():
                    machines[machine] = machines.get(machine, 0) + count
                self.assertEqual(machines, case.counts)

    def test_v4_changes_eleven_layouts_and_restores_1119_2_player_counts(self):
        v3, v4 = baseline("v3"), baseline("v4")
        self.assertEqual(v4.keys(), ALL_CASES.keys())
        self.assertEqual({k for k, row in v4.items() if not row["xy"]}, {"1204.1", "758.27", "1037.0"})
        changed = [k for k in v4 if v4[k]["xy"] != v3[k]["xy"]]
        self.assertEqual(len(changed), 11)
        self.assertTrue(all(score(v4[k]["xy"]) < score(v3[k]["xy"]) for k in changed))
        self.assertEqual({k for k in v4 if v4[k]["machines"] != v3[k]["machines"]}, {"1119.2"})
        self.assertEqual(v4["1119.2"]["machines"], COMPLEX["1119.2"].counts)
        self.assertEqual(v4["1119.2"]["xy"], [19, 66])
        self.assertEqual(baseline(), v3)

    def test_v4_rejects_drift_in_inherited_dimensions(self):
        read_text = Path.read_text

        def changed(path, **kwargs):
            text = read_text(path, **kwargs)
            if path.name != "layout_baseline_v3.json":
                return text
            data = json.loads(text)
            data["cases"]["wood"]["xy"] = [13, 5]
            return json.dumps(data)

        with patch.object(Path, "read_text", changed), self.assertRaisesRegex(ValueError, "第四轮基线"):
            baseline("v4")

    def test_v4_areas_keep_same_machines_and_recipes_for_previous_losses(self):
        v3, v4 = baseline("v3"), baseline("v4")
        losses = {k for k, row in v3.items() if row["xy"] and row["machines"] == ALL_CASES[k].counts
                  and any(score(row["xy"]) > score(xy) for xy in ALL_CASES[k].human.values())}
        self.assertEqual(losses, V4_AREAS.keys())
        for key, area in V4_AREAS.items():
            with self.subTest(key=key):
                case, row = COMPLEX[key], v4[key]
                self.assertEqual(score(row["xy"])[0], area)
                self.assertEqual(row["machines"], case.counts)
                self.assertEqual(row["player_recipes"], v3[key]["player_recipes"])
                self.assertEqual(set(row["player_recipes"]), set(case.locks.values()))
                self.assertEqual(score(row["xy"]) < score(case.human[key]), key not in {"542.15", "542.16"})

    def test_v5_preserves_all_cases_and_improves_three_steel_lines_and_glass(self):
        v4, v5 = baseline("v4"), baseline("v5")
        self.assertEqual(v5.keys(), ALL_CASES.keys())
        self.assertEqual({k for k, row in v5.items() if not row["xy"]}, {"1204.1", "758.27", "1037.0"})
        for key, row in v5.items():
            with self.subTest(key=key):
                expected = V5_XY.get(key, [16, 31] if key == "sand" else v4[key]["xy"])
                self.assertEqual(row, dict(v4[key], xy=expected))
                if key in V5_XY:
                    case = ALL_CASES[key]
                    self.assertEqual(row["machines"], case.counts)
                    self.assertLess(score(row["xy"]), score(v4[key]["xy"]))
                    for player in case.human.values():
                        self.assertLess(score(row["xy"]), score(player))
        self.assertEqual(score(v5["sand"]["xy"]), score(v4["sand"]["xy"]))

    def test_v5_rejects_lost_improvement_and_unknown_changes(self):
        read_text = Path.read_text

        def changed(path, **kwargs):
            text = read_text(path, **kwargs)
            if path.name != "layout_baseline_v5.json":
                return text
            data = json.loads(text)
            data["changes_from_v4"].update(change)
            return json.dumps(data)

        for change in ({"542.15": {"xy": [62, 13]}}, {"unknown": {}}, {"glass": {"player_recipes": {}}}):
            with self.subTest(change=change), patch.object(Path, "read_text", changed), \
                    self.assertRaisesRegex(ValueError, "第五轮基线"):
                baseline("v5")

    def test_regression_checks_area_then_shape_and_reports_machine_changes(self):
        self.old["machines"] = {"M": 3}  # 原来就未与玩家台数配平。
        self.result["plan"]["machines_by_type"]["M"] = 2
        for w, h, status in [(1, 35, "改善"), (6, 6, "改善"), (4, 9, "持平"), (2, 18, "退步"), (6, 7, "退步")]:
            with self.subTest(w=w, h=h):
                self.result["footprint"] = {"width": w, "length": h}
                row = regression(self.case, self.old, self.result)
                self.assertEqual(row["status"], status)
                self.assertEqual(bool(row["errors"]), status == "退步")
                self.assertIn("M 3→2", describe("test", row))
                self.assertEqual(row["human"]["test"], "未配平 设备")

    def test_smaller_area_cannot_drop_player_comparability(self):
        self.result["footprint"] = {"width": 4, "length": 4}
        self.result["plan"]["machines_by_type"]["M"] = 2
        self.assertEqual(regression(self.case, self.old, self.result)["status"], "不可比")

    def test_same_machine_total_but_reallocated_recipes_is_not_a_win(self):
        case = Case({"a": (7, 4)}, {"A": 6}, {}, {"A": 6}, {"A": "R", "B": "S"}, {"M": 3})
        old = dict(xy=[7, 4], machines=case.counts, player_recipes={"R": ["M", 1], "S": ["M", 2]})
        self.result["request"] = request_for(case, ITERATIONS)
        self.result["footprint"] = {"width": 3, "length": 4}
        self.result["plan"].update(external_inputs={}, net_outputs=products(case.outputs), machines_by_type=case.counts,
                                   recipe_runs=[dict(machine_id="M", recipe_id="R", machine_count=2),
                                                dict(machine_id="M", recipe_id="S", machine_count=1)])
        self.result["blueprint"] = {"entities": [dict(prototype="M", recipe=r) for r in ("R", "R", "S")]}
        row = regression(case, old, self.result)
        self.assertEqual(row["human"], {"a": "未配平 配方台数"})
        self.assertEqual(row["status"], "不可比")
        self.result["blueprint"]["entities"].pop()
        self.assertIn("蓝图设备与生产计划不符", regression(case, old, self.result)["errors"])

    def test_regression_requires_valid_code_and_recognizes_new_success(self):
        failed = dict(self.old, xy=None)
        self.assertEqual(regression(self.case, failed, self.result)["status"], "新增出码")
        for change in ({"report": None}, {"report": {"valid": False}}, {"blueprint_code": None},
                       {"footprint": None}, {"footprint": {"width": 4, "length": 4, "area": 1}}):
            with self.subTest(change=change):
                row = regression(self.case, self.old, {**self.result, **change})
                self.assertTrue(row["errors"])
                self.assertIsNone(row["after"])
        self.result["blueprint_code"] = None
        self.result["blueprint_code_diagnostics"] = ["缺少端口"]
        row = regression(self.case, failed, self.result)
        self.assertEqual(row["status"], "仍未出码")
        self.assertIn("缺少端口", describe("test", row))
        self.assertFalse(row["errors"])
        self.result["plan"]["feasible"] = False
        self.assertTrue(regression(self.case, failed, self.result)["errors"])

    def test_regression_rejects_input_output_and_recipe_drift_even_when_smaller(self):
        self.result["plan"].update(external_inputs={}, net_outputs={"Product_A": 4},
                                   recipe_runs=[{"recipe_id": "other"}])
        self.result["request"]["locked_recipes"] = {}
        row = regression(self.case, self.old, self.result)
        self.assertEqual(row["status"], "不可比")
        self.assertEqual(row["errors"], ["输入", "净输出", "配方", "求解请求变化"])

    def test_regression_cli_archives_successes_and_errors_without_overwriting(self):
        def fake(key, iterations):
            if key == "slab":
                raise ValueError("测试异常")
            case = CASES[key]
            return dict(request=request_for(case, iterations), report={"valid": True},
                        footprint={"width": 12, "length": 5}, blueprint_code="sample",
                        blueprint={"entities": [dict(prototype="CharcoalMaker", recipe="CharcoalBurning")] * 4},
                        plan=dict(valid=True, feasible=True, external_inputs=products(case.inputs),
                                  net_outputs=products(case.outputs), machines_by_type=case.counts,
                                  recipe_runs=[dict(machine_id="CharcoalMaker", recipe_id="CharcoalBurning",
                                                    machine_count=4)]))

        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()), redirect_stderr(StringIO()), \
                patch("tools.compare_layouts.ProcessPoolExecutor", ThreadPoolExecutor), \
                patch("tools.compare_layouts.evaluate", fake), patch.object(PlanningRequest, "from_dict") as request:
            request.return_value.prototype_snapshot = {"steam_build": BUILD}
            out = Path(tmp) / "new"
            argv = ["--regression", "--output", str(out), "slab", "wood"]
            self.assertEqual(main(argv), 1)
            summary = json.loads((out / "regression.json").read_bytes())
            self.assertEqual(summary["baseline"], "v3")
            self.assertEqual(summary["counts"], {"持平": 1, "不可比": 1})
            self.assertEqual(json.loads((out / "codes.json").read_bytes()), {"wood": "sample"})
            self.assertIn("测试异常", (out / "slab.out.json").read_text("utf-8"))
            with self.assertRaises(SystemExit):
                main(argv)
            with self.assertRaises(SystemExit):
                main(["--regression", "--iterations", "1", "wood"])
            self.assertEqual(main(["--regression", "wood"]), 0)
            v4 = Path(tmp) / "fourth"
            self.assertEqual(main(["--regression", "--baseline", "v4", "--output", str(v4), "wood"]), 0)
            self.assertEqual(json.loads((v4 / "regression.json").read_bytes())["baseline"], "v4")
            self.assertEqual(main(["--regression", "--baseline", "v5", "wood"]), 0)
            self.assertEqual(main(["--regression", "--baseline", "original", "wood"]), 0)

    @unittest.skipUnless(os.environ.get("COI_LAYOUT_REGRESSION") == "1", "显式启用 29 个完整布局回归")
    def test_all_generated_layouts_against_previous_run(self):
        self.assertEqual(main(["--regression", "--baseline", "v5"]), 0)

    @unittest.skipUnless(os.environ.get("COI_LOCAL_INTEGRATION") == "1", "需要本机构建对应的原型快照")
    def test_measured_cases_balance_without_unlisted_materials(self):
        previous = baseline("v5")
        for key, case in (CASES | COMPLEX).items():
            with self.subTest(key=key):
                request = comparison_request(request_for(case, 30_000))
                self.assertEqual(request.prototype_snapshot["steam_build"], "27648622")
                # 历史物料账按规划接口的九位小数保存。内部接线保留完整流量。
                plan = layout_production(request).to_dict()
                self.assertTrue(plan["feasible"])
                self.assertEqual(plan["external_inputs"], products(case.inputs))
                self.assertEqual(plan["net_outputs"], products(case.outputs))
                self.assertEqual({row["recipe_id"] for row in plan["recipe_runs"]}, set(case.locks.values()))
                if key in V4_AREAS or key in V5_XY:
                    shared = layout_production(request, shared=True).to_dict()
                    self.assertEqual(shared["machines_by_type"], previous[key]["machines"])
                    self.assertEqual(recipe_counts(shared), {
                        (recipe, machine): count for recipe, (machine, count) in previous[key]["player_recipes"].items()
                    })
