"""按官网公开修订构建本地测试集。求解器只接收产量与规则，不接收玩家的几何。"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from itertools import permutations
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from coi_blueprint.buffers import pipe_boundary  # noqa: E402
from coi_blueprint.layout import generate_request  # noqa: E402
from coi_blueprint.production import PlanningRequest  # noqa: E402
from coi_blueprint.transport import normalize_shape  # noqa: E402
from tools.compare_layouts import comparison_request, measured_xy, score  # noqa: E402
from tools.fetch_official_blueprints import ARCHIVE  # noqa: E402


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load(path):
    return json.loads(path.read_bytes())


def matches(catalog):
    series = catalog.get("includeSeries")
    pattern = re.compile(re.escape(series) + "[a-z]?") if series else None
    for revision in catalog["revisions"]:
        if not revision["parsed"]:
            raise ValueError(f"无法读取修订 {revision['id']}")
        for bp in revision["blueprints"]:
            if bp["gameVersion"] == catalog["game"] or (pattern and pattern.fullmatch(bp["gameVersion"])):
                yield f"{revision['id']}.{bp['key']}", bp


def extent(items):
    cells = {tuple(cell) for e in items for cell in e["cells"]}
    xs, ys = zip(*cells)
    return [max(xs)-min(xs)+1, max(ys)-min(ys)+1]


def adjacency(items):
    """按真实三维端口方向、层高和形状匹配。不能用 XY 邻近代替连接。"""
    ports = defaultdict(list)
    for i, entity in enumerate(items):
        for p in entity["ports"]:
            ports[p["x"], p["y"], p["z"], p["dx"], p["dy"], p["shape"]].append((i, p["dir"]))
    edges = defaultdict(set)
    for (x, y, z, dx, dy, shape), a in ports.items():
        b = ports.get((x+dx, y+dy, z, -dx, -dy, shape), ())
        for i, src in a:
            for j, dest in b:
                if src != "Input" and dest != "Output" and i != j:
                    edges[normalize_shape(shape)].add((i, j))
    return edges


def interior(items, edges, sources, sinks):
    """所有上、下游机器都须在实线路径上。仓库与第三种工序均截断路径。"""
    via = {i for i, e in enumerate(items) if e["kind"] in
           {"TransportProto", "MiniZipperProto", "ZipperProto", "SorterProto", "LiftProto"}}

    def walk(graph, start, end):
        found = set(start)
        queue = list(start)
        while queue:
            for j in graph[queue.pop()]:
                if j in found:
                    continue
                if j in via:
                    queue.append(j)
                elif j not in end:
                    continue
                found.add(j)
        return found

    forward, backward = defaultdict(set), defaultdict(set)
    for i, j in edges:
        forward[i].add(j)
        backward[j].add(i)
    ids = walk(forward, sources, sinks) & walk(backward, sinks, sources)
    return sorted(ids) if (sources | sinks) <= ids else []


def nominal(recipes, counts):
    net = Counter()
    for key, count in counts.items():
        for sign, rates in ((-1, recipes[key].inputs), (1, recipes[key].outputs)):
            for m, rate in rates.items():
                net[m] += sign*rate*count
    return ({k: -v for k, v in net.items() if v < -1e-7},
            {k: v for k, v in net.items() if v > 1e-7})


def sections(items, request, iterations):
    """枚举所有单配方、两阶段、唯一中间物且满负荷匹配的工序，不按得分挑样本。"""
    by_source = {(r.machine, r.source_recipe_id): r.id for r in request.recipes}
    recipes = {r.id: r for r in request.recipes}
    groups = defaultdict(set)
    for i, e in enumerate(items):
        if len(e["recipes"] or []) == 1:
            key = by_source.get((e["id"], e["recipes"][0]))
            if key:
                groups[key].add(i)
    edges = adjacency(items)
    for first, second in permutations(sorted(groups), 2):
        a, b = recipes[first], recipes[second]
        common = a.outputs.keys() & b.inputs.keys()
        targets = b.outputs.keys() - a.outputs.keys()
        if len(common) != 1 or not targets or a.inputs.keys() & b.outputs.keys():
            continue
        mid, = common
        counts = {k: len(groups[k]) for k in (first, second)}
        if not math.isclose(a.outputs[mid]*counts[first], b.inputs[mid]*counts[second]):
            continue
        shape = normalize_shape(request.product_shapes.get(mid))
        ids = interior(items, edges.get(shape, ()), groups[first], groups[second]) if shape else []
        if not ids:
            continue
        inputs, outputs = nominal(recipes, counts)
        choices = [m for m in targets if m in outputs and not m.startswith("Product_Virtual_")]
        if not choices:
            continue
        product = max(choices, key=lambda m: (outputs[m], m))
        tier = max([1] + [int(match[1]) for i in ids if items[i]["transport"]
                          and (match := re.search(r"T(\d+)$", items[i]["id"]))])
        req = dict(game_data=True, layout_iterations=iterations, targets={product: outputs[product]},
                   external_supply=inputs, locked_recipes={mid: first, product: second},
                   preferences=dict(buffer_io=False, transport_tier=tier))
        yield dict(request=req, outputs=outputs, counts=counts, ids=ids, mid=mid,
                   human=extent(items[i] for i in ids))


def run_job(job):
    path, req, pipes = job
    request = comparison_request(req)
    request.comparison_pipes = frozenset(pipes)
    result = dict(request=req, comparison_pipes=sorted(pipes), **generate_request(request))
    dump(path, result)
    print(path.stem, measured_xy(result), str(result["blueprint_code_diagnostics"][:1])[:130], flush=True)


def job_id(request, pipes=()):
    key = json.dumps([request, sorted(pipes)], sort_keys=True)
    return sha256(key.encode()).hexdigest()[:16]


def series_baseline(catalog, sources):
    """整厂边界按人工核对的修订和子图绑定，不按文件夹标题或相似名字推测。"""
    if catalog.get("includeSeries") != "0.8.8":
        return {}, None
    data = load(Path(__file__).with_name("official_088.json"))
    if (data["game"], data["build"], data["series"]) != (catalog["game"], catalog["build"], catalog["includeSeries"]):
        raise ValueError("历史测试集与本机参考构建不一致")
    for version, digest in data["source"].items():
        if sources.get(version, {}).get("sha256") != digest:
            raise ValueError(f"历史修订缺失或变更 {version}")
    members = {}
    for scenario in data["scenarios"].values():
        for uid in scenario["members"]:
            if uid in members or uid.split(".")[0] not in data["source"]:
                raise ValueError(f"历史样本重复或没有原文摘要 {uid}")
            members[uid] = scenario
    return members, data["full_iterations"]


def sample_note(bp):
    if bp["mods"] == ["COI-TrainsDlc"]:
        missing = "、".join(bp.get("extensionTypes", ())[:6])
        return ("官方火车扩展的实体未被离线原型库完整解析，整图面积留空。"
                + (f"涉及 {missing}。" if missing else ""))
    if bp["mods"]:
        return "含模组引用，本机原版未能完整解析。保留原始修订，不计入原版面积对照。"
    if bp["issues"]:
        return "整图占地无法完整核实。" + "、".join(dict.fromkeys(bp["issues"][:3]))
    items = bp["entities"]
    if not any(e["recipes"] for e in items):
        return "没有可独立重建的生产配方，保留原图与设备投影。"
    if any(e["id"].startswith(("NuclearReactor", "FastBreederReactor", "PowerGenerator")) for e in items):
        return "涉及反应堆或发电机，缺少完整的负荷和电力目标模型。"
    if any(e["id"].startswith(("Housing", "Farm", "Settlement")) for e in items):
        return "涉及农场或居民区，未建立轮作、消费或人口需求模型。"
    if any(len(e["recipes"] or []) > 1 for e in items):
        return "含可切换配方，未核实各支路的负荷或原料比例。"
    return "已测量原图，尚未核实完整的进出厂边界。"


def measurable_sections(bp):
    """只在生产机和内部路径可核实时提取工序。火车站是外部边界，路径不能穿过它。"""
    missing = bp["count"] - len(bp["entities"])
    if not bp["entities"]:
        return False
    if not bp["mods"]:
        uncertain = set(bp.get("uncertainSupports", ()))
        return missing == 0 and len(bp["issues"]) == len(uncertain) and all(0 <= i < bp["count"] for i in uncertain)
    types = bp.get("extensionTypes")
    return (bp["mods"] == ["COI-TrainsDlc"] and bool(types)
            and all(t.startswith("TrainStation") for t in types)
            and missing == len(bp["issues"]) and set(bp["issues"]) == {"未解析的原型"})


def build_cases(root, iterations, full_iterations=None):
    manifest, catalog = load(root/"manifest.json"), load(root/"catalog.json")
    baseline = load(Path(__file__).with_name("official_089.json"))
    request = PlanningRequest.from_dict(dict(game_data=True, targets={}))
    snapshot = request.prototype_snapshot or {}
    if (catalog["game"] != baseline["game"] or catalog["build"] != baseline["build"]
            or snapshot.get("steam_build") != catalog["build"]):
        raise ValueError("目录与本地规则构建不一致")
    sources = {r["version"]: r for r in manifest["revisions"] if "sha256" in r}
    if (len(sources) != manifest["downloaded"] or len(catalog["revisions"]) != len(sources)
            or {r["id"]: r["sha256"] for r in catalog["revisions"]} !=
               {v: r["sha256"] for v, r in sources.items()}):
        raise ValueError("下载与 SDK 清单不符")
    for key, r in sources.items():
        if sha256((root/"raw"/f"{key}.txt").read_bytes().strip()).hexdigest() != r["sha256"]:
            raise ValueError(f"原文校验失败 {key}")
    historical, default_budget = series_baseline(catalog, sources)
    samples = {}
    for uid, bp in matches(catalog):
        version = uid.split(".")[0]
        source = sources[version]
        if version in baseline["source"] and baseline["source"][version] != source["sha256"]:
            raise ValueError(f"已归档的原文发生变化 {uid}")
        info = baseline["samples"].get(uid, {})
        items = bp["entities"]
        complete = bool(items and len(items) == bp["count"] and not bp["issues"] and not bp["mods"])
        human = extent(items) if complete else None
        if "human" in info and info["human"] != human:
            raise ValueError(f"{uid} 实占尺寸与冻结结果不符")
        cases = []
        scenario = historical.get(uid) or baseline["scenarios"].get(info.get("scenario"))
        if uid in historical and (not complete or bp["gameVersion"] == catalog["game"]):
            raise ValueError(f"历史整厂工况无法核对 {uid}")
        if complete and scenario:
            budget = iterations
            if uid in historical:
                budget = full_iterations or min(iterations, default_budget)
            for tier in scenario["tiers"]:
                req = dict(game_data=True, layout_iterations=budget, targets=scenario["targets"],
                           external_supply=scenario["external_supply"], locked_recipes=scenario["locked_recipes"],
                           preferences=dict(transport_tier=tier, buffer_io=True))
                for pipes in ([[], scenario["pipes"]] if scenario["pipes"] else [[]]):
                    mode = "pipe" if pipes else "full" if tier == scenario["tiers"][0] else "extra"
                    cases.append(dict(mode=mode, request=req, pipes=pipes,
                                      human=human, outputs=scenario["outputs"]))
        # 保留运输拓扑，排除碰到坐标不明柱脚的工序。
        uncertain = set(bp.get("uncertainSupports", ()))
        measurable = measurable_sections(bp)
        if measurable:
            cases.extend(dict(mode="section", pipes=[], **s) for s in sections(items, request, iterations)
                         if uncertain.isdisjoint(s["ids"]))
        for case in cases:
            case["job"] = job_id(case["request"], case["pipes"])
        name = bp["name"]
        label = source["title"] if name in ("蓝图", "Blueprint", "Схема", "") else name
        samples[uid] = dict(source=source, name=name, label=info.get("label", label),
                            parent=bp["parent"], human=human,
                            note=info.get("note") or (scenario and scenario["note"]) or sample_note(bp),
                            count=bp["count"], issues=bp["issues"], mods=bp["mods"],
                            surfaces=bp["surfaces"], decals=bp["decals"], cases=cases)
        if catalog.get("includeSeries"):
            samples[uid]["version"] = bp["gameVersion"]
        if measurable and not complete:
            samples[uid]["projection"] = extent(items)
            if uncertain:
                samples[uid]["note"] += "。仅展示设备与轨迹，整图不计分。生产段已排除涉及这些柱脚的路线。"
            else:
                samples[uid]["note"] += "投影只含已识别实体，生产段的内部路径不经过站台。"
    missing = (baseline["samples"].keys() | historical.keys()) - samples.keys()
    if missing:
        raise ValueError(f"原有测试样本缺失 {sorted(missing)}")
    data = dict(game=catalog["game"], build=catalog["build"], works=manifest["works"],
                revisions=len(manifest["revisions"]), downloaded=len(sources),
                checked=sum(len(v["blueprints"]) for v in catalog["revisions"]), samples=samples)
    if catalog.get("includeSeries"):
        data.update(series=catalog["includeSeries"], since=manifest["since"])
    return data


def tasks(root, data):
    folder = root/"results"
    folder.mkdir(exist_ok=True)
    return {c["job"]: (folder/f"{c['job']}.out.json", c["request"], c["pipes"])
            for sample in data["samples"].values() for c in sample["cases"]}


def equal_rates(left, right):
    return left.keys() == right.keys() and all(math.isclose(left[m], right[m], abs_tol=1e-6) for m in left)


def assess(case, result, readback):
    req = case["request"]
    if result["request"] != req or sorted(result["comparison_pipes"]) != sorted(case["pipes"]):
        raise ValueError("归档请求与本次工况不符")
    plan = result["plan"]
    xy = measured_xy(result)
    if not xy:
        failures = result.get("blueprint_code_diagnostics") or plan.get("diagnostics") or ["未出码"]
        return dict(status="未出码", error="，".join(failures[:2]), xy=None)
    errors = []
    if not plan["valid"] or not plan["feasible"]:
        errors.append("无可行生产计划")
    if not equal_rates(plan["external_inputs"], req["external_supply"]) or not equal_rates(plan["net_outputs"], case["outputs"]):
        errors.append("进出厂流量不一致")
    counts = Counter()
    for run in plan["recipe_runs"]:
        counts[run["recipe_id"]] += run["machine_count"]
    if "counts" in case and counts != case["counts"]:
        errors.append("配方台数不一致")
    if req["preferences"]["buffer_io"]:
        rates = {"inputs": Counter(), "outputs": Counter()}
        headers = set()
        for entity in result["blueprint"]["entities"]:
            meta = entity["metadata"]
            if "stored_product" in meta:
                rates[meta["buffer_side"]][meta["stored_product"]] += meta["buffer_rate"]
            elif entity["id"].startswith("header-") and meta.get("external_ports") == 1:
                headers.add(entity["id"])
        for line in result["blueprint"]["connections"]:
            for side, key in (("inputs", "source_entity"), ("outputs", "target_entity")):
                if line[key] in headers:
                    material = line["material"]
                    if not pipe_boundary(side, material) or not line["transport"].startswith("Pipe"):
                        errors.append("直管物料或方向不符")
                    rates[side][material] += line["flow"]
        for side, target in (("inputs", req["external_supply"]), ("outputs", case["outputs"])):
            physical = {m: v for m, v in target.items() if not m.startswith("Product_Virtual_")}
            if not equal_rates(rates[side], physical):
                errors.append("仓储与厂界直管流量不匹配")
    if readback is None:
        errors.append("待 SDK 读回")
    elif (readback["issues"] or readback["count"] != len(readback["entities"]) or not readback["entities"]
          or extent(readback["entities"]) != xy):
        errors.append("SDK 读回尺寸不符")
    if errors:
        return dict(status="不计分", error="，".join(errors), xy=xy)
    actual, expected = score(xy), score(case["human"])
    outcome = "胜" if actual < expected else "负" if actual > expected else "平"
    # 参考组允许不同的缓冲策略、仓库型号与外接口位置，不能混入同工序胜率。
    return dict(status=outcome if case["mode"] == "section" else "参考", xy=xy,
                change=round(100*(actual[0]/expected[0]-1), 2))


def coverage(samples):
    """修订级对照与独立请求分开统计。同一请求在不同原图上的胜负可能不同。"""
    samples = list(samples)
    cases = [c for s in samples for c in s["cases"]]
    modes = {}
    for mode in ("full", "extra", "pipe", "section"):
        rows = [c for c in cases if c["mode"] == mode]
        modes[mode] = dict(rows=len(rows), jobs=len({c["job"] for c in rows}),
                           outcomes=Counter(c["status"] for c in rows))
        if mode == "section":
            best = {}
            for row in rows:
                key = row["job"]
                if key in best:
                    prior = best[key]
                    if prior["counts"] != row["counts"] or not equal_rates(prior["outputs"], row["outputs"]):
                        raise ValueError(f"同一请求对应不同的台数或净产量 {key}")
                    if score(prior["human"]) <= score(row["human"]):
                        continue
                best[key] = row
            modes[mode]["vs_best"] = Counter(c["status"] for c in best.values())
    return dict(samples=len(samples), works=len({s["source"]["id"] for s in samples}),
                revisions=len({s["source"]["version"] for s in samples}),
                versions=Counter(s["version"] for s in samples), measured=sum(bool(s["human"]) for s in samples),
                tested=sum(bool(s["cases"]) for s in samples), jobs=len({c["job"] for c in cases}), **modes)


def report(root, data, jobs):
    folder = root/"results"
    results = {key: load(path) for key, (path, _, _) in jobs.items()}
    codes = {k: r["blueprint_code"] for k, r in results.items() if r["blueprint_code"]}
    dump(folder/"codes.json", codes)
    readbacks = {}
    path = folder/"readback.json"
    if path.exists():
        sdk = load(path)
        if (sdk["build"], sdk["game"]) != (data["build"], data["game"]):
            raise ValueError("生成码读回构建不符")
        if {r["id"]: r["sha256"] for r in sdk["revisions"]} != {k: sha256(v.encode()).hexdigest() for k, v in codes.items()}:
            raise ValueError("生成码已变更，请在新目录重新读回")
        readbacks = {key: b for key, b in matches(sdk)}
    totals = defaultdict(Counter)
    for uid, sample in data["samples"].items():
        if not any(c["mode"] == "full" for c in sample["cases"]):
            totals["full"]["无独立工况"] += 1
        for case in sample["cases"]:
            key = case["job"]
            case.update(assess(case, results[key], readbacks.get(key+".0")))
            totals[case["mode"]][case["status"]] += 1
            print(uid, case["mode"], case["human"], case["xy"], case["status"], case.get("error", ""))
    if data.get("series"):
        data["coverage"] = {}
        for name in (data["series"], data["game"], "all"):
            samples = [s for s in data["samples"].values() if name == "all" or s["version"] == name
                       or (name == data["series"] and s["version"] != data["game"])]
            data["coverage"][name] = {
                "all": coverage(samples),
                "current": coverage(s for s in samples if s["source"]["current"]),
                "history": coverage(s for s in samples if not s["source"]["current"]),
            }
    dump(root/"results.json", dict(**data, totals=totals, jobs=len(jobs), codes=len(codes)))
    print(f"{len(jobs)} 个独立请求，{len(codes)} 份游戏码", dict(totals))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    parser.add_argument("--iterations", type=int, default=30000)
    parser.add_argument("--full-iterations", type=int, help="单独调整 0.8.8 整厂搜索预算")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--prepare", action="store_true", help="只冻结工况")
    parser.add_argument("--report", action="store_true", help="只重算报告，不重新求解")
    args = parser.parse_args()
    data = build_cases(args.archive, args.iterations, args.full_iterations)
    dump(args.archive/"cases.json", data)
    jobs = tasks(args.archive, data)
    if args.prepare:
        return
    if not args.report:
        pending = [job for job in jobs.values() if not job[0].exists()]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            list(pool.map(run_job, pending))
    report(args.archive, data, jobs)


if __name__ == "__main__":
    main()
