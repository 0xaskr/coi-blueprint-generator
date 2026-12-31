"""把完整对照和双边 SDK 投影写入可在 Windows 离线打开的单文件报告。"""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
from itertools import groupby
import json
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from coi_blueprint.buffers import pipe_boundary  # noqa: E402
from coi_blueprint.localization import machine_name, product_name  # noqa: E402
from tools.official_benchmark import ARCHIVE, extent, load, matches  # noqa: E402


def drawing(items):
    x0 = min(x for e in items for x, y in e["cells"])
    y1 = max(y for e in items for x, y in e["cells"])
    rows = []
    for entity in items:
        name, kind = entity["id"], entity["kind"]
        if entity["transport"]:
            color = 2 if name.startswith("Pipe") else 3
        elif name.startswith("Storage") or entity["stored"]:
            color = 1
        elif kind in ("LiftProto", "ZipperProto", "MiniZipperProto", "SorterProto"):
            color = 4
        else:
            color = 0
        strips = []
        for y, cells in groupby(entity["cells"], key=lambda c: c[1]):
            for _, run in groupby(enumerate(cells), key=lambda pair: pair[1][0]-pair[0]):
                points = list(run)
                strips.extend([points[0][1][0]-x0, y1-y, len(points)])
        label = machine_name(name, name)
        if entity["stored"]:
            label += " · " + product_name(entity["stored"], entity["stored"])
        rows.append([color, label, strips])
    return dict(size=extent(items), rows=sorted(rows, key=lambda row: row[0]))


def audit_csv(root, catalog, samples):
    """每个官网公开修订单列一行，便于查证混合合集、未下载和零命中的修订。"""
    rows = StringIO()
    sheet = csv.writer(rows)
    sheet.writerow(["作品编号", "修订编号", "上传时间 UTC", "当前修订", "官网", "原文 SHA256", "SDK 识别版本及数量", "入选子图序号"])
    parsed = {r["id"]: r["blueprints"] for r in catalog["revisions"]}
    for src in load(root/"manifest.json")["revisions"]:
        key = src["version"]
        children = parsed.get(key, [])
        counts = Counter(b["gameVersion"] for b in children)
        selected = [str(b["key"]) for b in children if f"{key}.{b['key']}" in samples]
        sheet.writerow([src["id"], key, src["date"], src["current"], src["url"], src.get("sha256", ""),
                        json.dumps(counts, sort_keys=True) if key in parsed else "未下载", " ".join(selected)])
    return rows.getvalue().encode("utf-8-sig")


def export_cases(root, data, codes, audit):
    """本地便携副本。混合合集保持原样，CSV 标明实际纳入测试的子图。"""
    def safe(text):
        return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text

    rows = StringIO()
    sheet = csv.writer(rows)
    sheet.writerow(["修订编号", "子图序号", "原图版本", "名称", "作者", "当前修订", "官网", "口径", "运输等级", "中间物料",
                    "原图X", "原图Y", "原图面积", "算法X", "算法Y", "算法面积", "面积变化%", "结果", "生成码编号", "说明",
                    "上一版X", "上一版Y", "上一版面积", "厂界直管"])
    modes = dict(full="整厂共仓", extra="共仓补测", pipe="直管复核", section="两段生产")
    versions = "-".join(filter(None, [data.get("series"), data["game"]]))
    with ZipFile(root/f"official-{versions}.zip", "w", compression=ZIP_DEFLATED) as archive:
        seen = set()
        for uid, s in data["samples"].items():
            src = s["source"]
            version = src["version"]
            if version not in seen:
                archive.write(root/"raw"/f"{version}.txt", f"original/{version}.txt")
                seen.add(version)
            for c in s["cases"] if any(c["mode"] == "full" for c in s["cases"]) else [{}, *s["cases"]]:
                xy = c.get("human", s["human"]) or ["", ""]
                out = c.get("xy") or ["", ""]
                old = c.get("previous") or ["", ""]
                job = c.get("job")
                tier = c["request"]["preferences"]["transport_tier"] if c else ""
                sheet.writerow([version, uid.split(".")[1], s.get("version", data["game"]), safe(s["label"]), safe(src["author"]),
                                src["current"], src["url"], modes.get(c.get("mode"), "整图"),
                                tier, c.get("mid", ""), *xy, xy[0]*xy[1] if xy[0] else "", *out,
                                out[0]*out[1] if out[0] else "", c.get("change", ""), c.get("status", "未建模"),
                                job if job in codes else "", c.get("error") or s["note"], *old,
                                old[0]*old[1] if old[0] else "", " ".join(c.get("direct", ()))])
        for key, code in codes.items():
            archive.writestr(f"generated/{key}.txt", code)
        archive.writestr("对照.csv", rows.getvalue().encode("utf-8-sig"))
        archive.writestr("核验清单.csv", audit)
        for name in ("index.html", "cases.json", "results.json"):
            archive.write(root/name, name)


def render(root):
    data = load(root/"results.json")
    codes = load(root/"results"/"codes.json")
    catalog = load(root/"catalog.json")
    originals = dict(matches(catalog))
    audit = audit_csv(root, catalog, data["samples"])
    del catalog
    generated = {key.split(".")[0]: drawing(bp["entities"])
                 for key, bp in matches(load(root/"results"/"readback.json")) if bp["entities"]}
    labels, images = {}, {}
    previous = {}
    for filename in ("official_088.json", "official_089.json"):
        previous.update(load(Path(__file__).with_name(filename))["baseline"])

    def remember(items):
        # 同一合集的不同修订常保留大量相同子图。仅共享相同的投影，不合并样本或分数。
        image = drawing(items)
        digest = sha256(json.dumps(image, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        images.setdefault(digest, image)
        return digest

    for uid, sample in data["samples"].items():
        items = originals[uid]["entities"]
        sample["note"] = sample["note"].replace("无可用蒸汽仓，另列直管实验。", "蒸汽经厂界直管。")
        if sample["human"] or sample.get("projection"):
            sample["drawing"] = remember(items)
        for c in sample["cases"]:
            if c["mode"] == "section":
                c["drawing"] = remember([items[i] for i in c.pop("ids")])
            else:
                if c["job"] in previous:
                    c["previous"] = previous[c["job"]]
                c["direct"] = [m for side, rates in (("inputs", c["request"]["external_supply"]), ("outputs", c["outputs"]))
                               for m in rates if pipe_boundary(side, m)]
            for p in c["outputs"].keys() | c["request"]["external_supply"].keys() | {c.get("mid", "")}:
                labels[p] = product_name(p, p.removeprefix("Product_"))
    data.update(algorithms=generated, codes=codes, labels=labels, images=images)
    # 玩家可控的标题等只进入 JSON 数据块，禁止结束 script 标签。
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    (root/"index.html").write_text(template.replace("<!-- DATA -->", payload), encoding="utf-8")
    export_cases(root, data, codes, audit)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    render(parser.parse_args().archive)
