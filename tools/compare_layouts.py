"""在本地构建上重跑官网对照。只保留测量值，不分发玩家蓝图或游戏数据。"""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from coi_blueprint.layout import generate_request  # noqa: E402
from coi_blueprint.production import PlanningRequest  # noqa: E402


@dataclass(frozen=True)
class Case:
    # 官网编号.子图序号，测量范围为生产机及其间实线，见 docs/P0.md。
    human: dict[str, tuple[int, int]]
    targets: dict[str, float]
    inputs: dict[str, float]
    outputs: dict[str, float]
    locks: dict[str, str]
    counts: dict[str, int]
    tier: int = 1


IRON = dict(MoltenIron="IronSmeltingT1Coal", Iron="IronCasting@Caster")
BREAD = dict(Flour="WheatMilling", Bread="BreadProduction")
CASES = {
    "wood": Case({"758.0": (12, 5)}, dict(Coal=30), dict(Wood=72),
                 dict(Coal=30, Exhaust=24), dict(Coal="CharcoalBurning"), dict(CharcoalMaker=4)),
    "slab": Case({"636.2": (12, 6)}, dict(ConcreteSlab=24), dict(Limestone=36, Coal=6, Water=12),
                 dict(ConcreteSlab=24, Exhaust=24), dict(ConcreteSlab="SimpleConcreteMaking"), dict(BricksMaker=2)),
    "mash": Case({"1119.7": (20, 17)}, dict(CornMash=72), dict(Corn=96, Water=24),
                 dict(CornMash=72, AnimalFeed=24), dict(CornMash="CornMilling"), dict(FoodMill=8)),
    "oxygen": Case({"1119.8": (24, 19)}, dict(Oxygen=288), {},
                   dict(Oxygen=288, Nitrogen=288), dict(Oxygen="AirSeparation"), dict(AirSeparator=8)),
    "sugar": Case({"1119.9": (15, 28)}, dict(Sugar=96), dict(SugarCane=120, Water=24),
                  dict(Sugar=96, Biomass=48), dict(Sugar="SugarRefiningCane"), dict(FoodProcessor=8)),
    "bread": Case({"775.0": (22, 17)}, dict(Bread=96), dict(Wheat=64, Water=32),
                  dict(Bread=96, AnimalFeed=8), BREAD, dict(FoodMill=4, BakingUnit=4)),
    # 独立混料机满负载产饲料 96，另有磨坊联产 8。与上一行来自同一张图。
    "breadplus": Case({"775.0": (27, 26)}, dict(Bread=96, AnimalFeed=96), dict(Wheat=124, Water=32),
                      dict(Bread=96, AnimalFeed=104), dict(**BREAD, AnimalFeed="AnimalFeedFromWheat@IndustrialMixer"),
                      dict(FoodMill=4, BakingUnit=4, IndustrialMixer=1)),
    "iron1": Case({"2480.7": (25, 6)}, dict(Iron=24), dict(IronOre=30, Coal=12),
                  dict(Iron=24, Slag=12, Exhaust=24), IRON, dict(SmeltingFurnaceT1=1, Caster=2)),
    "iron": Case({"636.3": (26, 13), "758.5": (27, 12)}, dict(Iron=48), dict(IronOre=60, Coal=24),
                 dict(Iron=48, Slag=24, Exhaust=48), IRON, dict(SmeltingFurnaceT1=2, Caster=4)),
    "copper": Case({"636.4": (14, 35)}, dict(Copper=39), dict(CopperOre=60, Coal=24, Water=12),
                   dict(Copper=39, Slag=24, Exhaust=48),
                   dict(MoltenCopper="CopperSmeltingT1", ImpureCopper="CopperCasting@Caster",
                        Copper="CopperElectrolysisWithWater"),
                   dict(SmeltingFurnaceT1=2, Caster=4, CopperElectrolysis=2)),
    "sand": Case({"590.15": (31, 16)}, dict(ManufacturedSand=144), dict(Rock=144),
                 dict(ManufacturedSand=144),
                 dict(Gravel="RockCrushing@CrusherLarge", ManufacturedSand="GravelCrushing@CrusherLarge"),
                 dict(CrusherLarge=4), tier=2),
    "glass": Case({"721.0": (15, 38)}, dict(Glass=24), dict(Sand=48, Limestone=12, Salt=6, Sulfur=2, Water=10, Coal=24),
                  dict(Glass=24, BrokenGlass=24, Exhaust=48, Slag=24),
                  dict(Glass="GlassCastingT1", MoltenGlass="GlassSmelting",
                       GlassMix="GlassMixMixingWithAcid@IndustrialMixer", Acid="AcidMixMixing@IndustrialMixer"),
                  dict(GlassMakerT1=2, IndustrialMixer=2, SmeltingFurnaceT1=2)),
}


def complex_cases():
    measurements = json.loads(Path(__file__).with_name("complex_layouts.json").read_text(encoding="utf-8"))
    result = {}
    for source, row in measurements.items():
        xy = tuple(row.pop("xy"))
        result[source] = Case(human={source: xy}, **row)
    return result


COMPLEX = complex_cases()
ALL_CASES = CASES | COMPLEX
BUILD = "27648622"
ITERATIONS = 30_000
DEFAULT_BASELINE = "v3"  # 已有对照脚本省略 --baseline 时仍以第三轮计分。
DELTA_BASES = {"v4": ("v3", "第四轮"), "v5": ("v4", "第五轮")}
BASELINES = {"buffered": "layout_baseline_buffered.json", "original": "layout_baseline.json", "v3": "layout_baseline_v3.json"}
BASELINES.update({version: f"layout_baseline_{version}.json" for version in DELTA_BASES})


def products(values):
    return {"Product_" + key: value for key, value in values.items()}


def measured_xy(result):
    size = result.get("footprint") or {}
    w, h = size.get("width"), size.get("length")
    if not result.get("blueprint_code") or not (result.get("report") or {}).get("valid"):
        return None
    if not all(type(v) is int and v > 0 for v in (w, h)) or size.get("area", w*h) != w*h:
        return None
    return [w, h]


def score(xy):
    w, h = xy
    return w*h, abs(w-h)


def balance_errors(case, plan):
    checks = {
        "输入": plan.get("external_inputs") == products(case.inputs),
        "净输出": plan.get("net_outputs") == products(case.outputs),
        "配方": {row["recipe_id"] for row in plan.get("recipe_runs", [])} == set(case.locks.values()),
    }
    return [k for k, ok in checks.items() if not ok]


def recipe_counts(plan):
    counts = Counter()
    for row in plan.get("recipe_runs", []):
        counts[row.get("recipe_id"), row.get("machine_id")] += row.get("machine_count", 0)
    return counts


def compare(case, result, player_recipes=None):
    plan = result.get("plan") or {}
    xy = measured_xy(result)
    failed = balance_errors(case, plan)
    if not xy:
        failed.insert(0, "出码")
    if plan.get("machines_by_type") != case.counts:
        failed.append("设备")
    elif player_recipes and recipe_counts(plan) != {
        (recipe, machine): count for recipe, (machine, count) in player_recipes.items()
    }:
        failed.append("配方台数")
    if failed:
        return [(key, "未配平 " + "、".join(failed)) for key in case.human]
    rows = []
    for key, human in case.human.items():
        a, b = score(xy), score(human)
        rows.append((key, "胜" if a < b else "负" if a > b else "平"))
    return rows


def _historical_request(case, iterations):
    return dict(game_data=True, layout_iterations=iterations,
                targets=products(case.targets), external_supply=products(case.inputs),
                locked_recipes=products(case.locks), preferences={"transport_tier": case.tier})


def request_for(case, iterations):
    # 历史对照的边界在设备端口，未计入仓库和末端处理设备。
    request = _historical_request(case, iterations)
    request["preferences"]["buffer_io"] = False
    return request


def comparison_request(data):
    """只在离线复测时还原历史工序的裸端口边界，不改动存档请求或摘要。"""
    preferences = dict(data.get("preferences", {}))
    if preferences.get("buffer_io") is not False:
        return PlanningRequest.from_dict(data)
    del preferences["buffer_io"]
    request = PlanningRequest.from_dict(dict(data, preferences=preferences))
    request.buffer_io = False
    return request


def evaluate(key, iterations):
    return generate(request_for(ALL_CASES[key], iterations))


def generate(request):
    result = generate_request(comparison_request(request))
    return dict(request=request, **result)


def _digest(rows):
    return sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def conditions_digest():
    # 排除玩家机器数量和坐标。独立回归只绑定求解请求及含副产物的净输出。
    rows = {k: [_historical_request(c, ITERATIONS), products(c.outputs)] for k, c in ALL_CASES.items()}
    return _digest(rows)


def baseline(version=DEFAULT_BASELINE):
    data = json.loads(Path(__file__).with_name(BASELINES[version]).read_text(encoding="utf-8"))
    if version == "buffered":
        if data["steam_build"] != BUILD or not data["cases"] or any(
                row["request"] != _historical_request(ALL_CASES[k], ITERATIONS)
                for k, row in data["cases"].items()):
            raise ValueError("仓储基线与构建、预算或工况不符")
        return data["cases"]
    if version in DELTA_BASES:
        # 只保存本轮变化。摘要覆盖合并后的全部工况，包括沿用的尺寸和配方台数。
        parent, label = DELTA_BASES[version]
        cases = baseline(parent)
        for key, changes in data[f"changes_from_{parent}"].items():
            if key not in cases or changes.keys() - {"xy", "machines"}:
                raise ValueError(f"{label}基线含未知工况或字段：{key}")
            cases[key].update(changes)
        if _digest(cases) != data["cases_sha256"]:
            raise ValueError(f"{label}基线与核验结果不一致，请核对 {parent} 及本轮差异")
        data["cases"] = cases
    if (data["steam_build"] != BUILD or data["iterations"] != ITERATIONS
            or data["cases"].keys() != ALL_CASES.keys() or data["conditions_sha256"] != conditions_digest()):
        raise ValueError("回归基线与构建、预算或工况不符，请先核对上一轮原始结果")
    if version != "original":
        players = {k: [c.human, c.counts, data["cases"][k]["player_recipes"]] for k, c in ALL_CASES.items()}
        if data["player_sha256"] != _digest(players):
            raise ValueError("玩家布局或各配方对应的机型台数变化，请先核对原始测量")
    return data["cases"]


def regression(case, old, result):
    plan = result.get("plan") or {}
    before, after = old["xy"], measured_xy(result)
    counts = plan.get("machines_by_type") or {}
    errors = balance_errors(case, plan)
    human = dict(compare(case, result, old.get("player_recipes")))
    if result.get("request") != request_for(case, ITERATIONS):
        errors.append("求解请求变化")
    if not plan.get("valid") or not plan.get("feasible"):
        errors.append("生产计划不可行")
    if not counts or any(type(n) is not int or n < 1 for n in counts.values()):
        errors.append("设备数无效")
    if after is None and (before or result.get("blueprint_code")):
        errors.append("未得到有效码或包围盒")
    if after and old.get("player_recipes"):
        # 分合流器无生产配方，不能计入生产机或掩盖缺失的生产机。
        entities = (result.get("blueprint") or {}).get("entities", [])
        devices = Counter((e["recipe"], e["prototype"]) for e in entities if e.get("recipe"))
        if devices != recipe_counts(plan):
            errors.append("蓝图设备与生产计划不符")
    if not errors and before and old["machines"] == case.counts:
        if any(v.startswith("未配平") for v in human.values()):
            errors.append("原先与玩家配平的机型或配方台数变化")
    if errors:
        status = "不可比"
        human = {k: v if v.startswith("未配平") else "未配平 " + "、".join(errors) for k, v in human.items()}
    elif not before:
        status = "新增出码" if after else "仍未出码"
    elif score(after) > score(before):
        status = "退步"
        errors.append("面积增大" if score(after)[0] > score(before)[0] else "同面积边长差增大")
    else:
        status = "改善" if score(after) < score(before) else "持平"
    notes = result.get("blueprint_code_diagnostics") or plan.get("diagnostics") or []
    return dict(status=status, errors=errors, before=before, after=after,
                machines_before=old["machines"], machines_after=counts,
                diagnostic=notes[0] if notes and not after else None,
                human=human)


def buffered_regression(old, result):
    """带仓基线单列，和历史上只比较生产区的玩家成绩分开计分。"""
    before, after = old["xy"], measured_xy(result)
    errors = []
    bp = result.get("blueprint") or {}
    lines = bp.get("connections", [])
    stores = [e for e in bp.get("entities", []) if "stored_product" in e["metadata"]]
    stacks = {e["id"] for e in bp.get("entities", []) if e["prototype"] == "SmokeStack"}
    rates = {"inputs": Counter(), "outputs": Counter()}
    for store in stores:
        info = store["metadata"]
        rates[info["buffer_side"]][info["stored_product"]] += info["buffer_rate"]
    exhaust = [c for c in lines if c["material"] == "Product_Exhaust"]
    if result["request"] != old["request"] or not after:
        errors.append("请求变化或未取得有效码")
    if rates != old["rates"] or len(stores) != sum(map(len, old["rates"].values())):
        errors.append("厂界流量或同料共仓不符")
    if (len(stacks) != old["smokestacks"] or sum(c["flow"] for c in exhaust) != old["exhaust"]
            or any(c["target_entity"] not in stacks for c in exhaust)):
        errors.append("烟囱数量或废气连接不符")
    if errors:
        status = "不可比"
    elif score(after) > score(before):
        status = "退步"
        errors.append("整厂包围盒退步")
    else:
        status = "改善" if score(after) < score(before) else "持平"
    notes = result.get("blueprint_code_diagnostics", [])
    return dict(status=status, errors=errors, before=before, after=after,
                machines_before={"仓库": old["warehouses"], "烟囱": old["smokestacks"]},
                machines_after={"仓库": len(stores), "烟囱": len(stacks)},
                diagnostic=notes[0] if notes and not after else None)


def describe(key, row):
    old, new = row["machines_before"], row["machines_after"]
    changes = [f"{m} {old.get(m, 0)}→{new.get(m, 0)}" for m in sorted(old.keys() | new.keys())
               if old.get(m) != new.get(m)]

    def dims(xy):
        return f"{xy[0]}×{xy[1]}={xy[0]*xy[1]}" if xy else "无有效码"

    detail = [*row["errors"], *changes]
    if row["diagnostic"]:
        detail.append(row["diagnostic"])
    label = "仓储和烟囱" if "仓库" in old else "设备"
    return " ".join([key, dims(row["before"]), "→", dims(row["after"]), row["status"],
                     f"{label} {sum(old.values())}→{sum(new.values())}", *detail])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="*", help="默认跑全部工况，可指定 " + " ".join(CASES))
    parser.add_argument("--complex", action="store_true", help="改跑复杂样本，可用官网编号.子图序号选择子集")
    parser.add_argument("--regression", action="store_true", help="与上轮独立生成结果比较，默认跑 12 个简单和 17 个复杂工况")
    parser.add_argument("--baseline", choices=BASELINES, help="回归基线，默认 v3，buffered 复核带仓整厂，v5 复核跨层优化，original 复核初版")
    parser.add_argument("--iterations", type=int, default=ITERATIONS)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--output", type=Path, help="新建本地目录，保存请求、结果与生成码")
    args = parser.parse_args(argv)
    cases = COMPLEX if args.complex else ALL_CASES if args.regression else CASES
    buffered = args.baseline == "buffered"
    if buffered:
        cases = baseline("buffered")
    keys = args.cases or list(cases)
    if set(keys) - cases.keys() or len(keys) != len(set(keys)) or args.jobs < 1 or args.iterations < 1:
        parser.error("请检查工况名称、并行度和搜索预算")
    if args.regression and args.iterations != ITERATIONS:
        parser.error(f"回归固定使用上轮搜索预算 {ITERATIONS}")
    if args.baseline and not args.regression:
        parser.error("--baseline 仅用于 --regression")
    version = args.baseline or DEFAULT_BASELINE
    previous = cases if buffered else baseline(version)
    snapshot = PlanningRequest.from_dict({"game_data": True}).prototype_snapshot
    if not snapshot or snapshot.get("steam_build") != BUILD:
        parser.error("对照组绑定 Steam Build 27648622，切换构建须先重测玩家蓝图")
    if args.output:
        if args.output.exists():
            parser.error("输出目录已存在，请指定新目录以保留旧结果")
        args.output.mkdir(parents=True)
    codes = {}
    rows = {}
    counts = Counter()
    auxiliary = Counter()
    with ProcessPoolExecutor(args.jobs) as pool:
        futures = {key: pool.submit(generate, previous[key]["request"]) if buffered
                   else pool.submit(evaluate, key, args.iterations) for key in keys}
        pending = {future: k for k, future in futures.items()}
        for future in as_completed(pending):
            key = pending[future]
            try:
                result = future.result()
            except Exception as exc:
                if not args.regression:
                    raise
                # 保留单个工况的失败，其他已运行的工况仍需归档。
                result = dict(request=previous[key]["request"] if buffered else request_for(cases[key], args.iterations), plan={},
                              report=None, footprint=None, blueprint_code=None,
                              blueprint_code_diagnostics=[f"{type(exc).__name__}: {exc}"])
            if measured_xy(result):
                codes[key] = result["blueprint_code"]
            if args.output:
                (args.output / f"{key}.out.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), "utf-8")
            if args.regression:
                row = (buffered_regression(previous[key], result) if buffered else
                       regression(cases[key], previous[key], result))
                rows[key] = row
                counts[row["status"]] += 1
                print(describe(key, row), flush=True)
                continue
            size = result["footprint"]
            dims = f"{size['width']}×{size['length']}" if size else "—"
            for source, status in compare(cases[key], result, previous[key].get("player_recipes")):
                x, y = cases[key].human[source]
                label = source if key == source else f"{key} {source}"
                print(label, f"{x}×{y}", "→", dims, status, flush=True)
                bucket = auxiliary if key == "bread" else counts
                bucket[status] += 1
    if args.output:
        (args.output / "codes.json").write_text(json.dumps({key: codes[key] for key in keys if key in codes}), "utf-8")
        if args.regression:
            summary = dict(steam_build=BUILD, iterations=ITERATIONS, baseline=version,
                           counts=dict(counts), cases={key: rows[key] for key in keys})
            (args.output / "regression.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), "utf-8")
    if args.regression:
        print("独立生成回归", dict(counts))
        return int(any(row["errors"] for row in rows.values()))
    if counts:
        print("独立生产区", dict(counts))
    if auxiliary:
        print("面包主线单独计量", dict(auxiliary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
