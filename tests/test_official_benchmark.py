import csv
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from coi_blueprint.blueprint import Blueprint
from coi_blueprint.flow_search import materialize
from coi_blueprint.geometry import GeometryValidator
from coi_blueprint.layout import LayoutOptions, _build_entities, generate_from_dict
from coi_blueprint.native import build_network, layout_production
from coi_blueprint.production import PlanningRequest
from tests.test_native_layout import native_request
from tools.fetch_official_blueprints import crawl, revisions
from tools.official_benchmark import (adjacency, assess, build_cases, coverage, extent, interior, job_id,
                                      matches, measurable_sections, score, series_baseline)
from tools.official_report import audit_csv, export_cases


class OfficialBlueprintTests(unittest.TestCase):
    def test_all_revisions_and_mixed_version_folder(self):
        page = """
          <button data-version-id="22"></button>
          <a href="#tab-versions"><span class="badge">2</span></a>
          <div id="tab-versions"><table>
          <tr><td data-utc-date="2026-12-30" data-version-id="22"></td></tr>
          <tr><td data-utc-date="2026-12-29" data-version-id="21"></td></tr>
          </table></div>"""
        self.assertEqual([(r["version"], r["current"]) for r in revisions(page)], [("22", True), ("21", False)])
        with self.assertRaises(ValueError):
            revisions(page.replace('badge">2', 'badge">3'))
        folder = dict(id="21", parsed=True, blueprints=[dict(key=0, gameVersion="0.8.8d"),
                                                        dict(key=1, gameVersion="0.8.9")])
        catalog = dict(game="0.8.9", revisions=[folder])
        self.assertEqual(list(dict(matches(catalog))), ["21.1"])
        catalog["includeSeries"] = "0.8.8"
        for i, version in enumerate(("0.8.8", "0.8.8c", "0.8.80", "0.8.8dev", "0.8.7"), 2):
            folder["blueprints"].append(dict(key=i, gameVersion=version))
        self.assertEqual(list(dict(matches(catalog))), ["21.0", "21.1", "21.2", "21.3"])
        folder["parsed"] = False
        with self.assertRaises(ValueError):
            list(matches(catalog))

    def test_legacy_scenarios_require_their_source_revisions(self):
        baseline = json.loads((Path(__file__).resolve().parents[1]/"tools/official_088.json").read_bytes())
        catalog = dict(includeSeries=baseline["series"], game=baseline["game"], build=baseline["build"])
        sources = {k: {"sha256": v} for k, v in baseline["source"].items()}
        members, budget = series_baseline(catalog, sources)
        self.assertEqual(budget, baseline["full_iterations"])
        self.assertEqual(len(members), sum(len(s["members"]) for s in baseline["scenarios"].values()))
        for key, scenario in baseline["scenarios"].items():
            self.assertIn(key, scenario["members"])
        sources.pop(next(iter(sources)))
        with self.assertRaises(ValueError):
            series_baseline(catalog, sources)

    def test_full_crawl_does_not_discard_an_early_upload(self):
        with TemporaryDirectory() as folder, redirect_stdout(StringIO()):
            root = Path(folder)
            for name in ("source", "pages", "raw"):
                (root/name).mkdir()
            (root/"source/sitemap.xml").write_text(
                "<index><entry><loc>https://coigame.com/sitemap-blueprints-1.xml</loc></entry></index>")
            (root/"source/blueprints.xml").write_text(
                "<urls><entry><loc>https://coigame.com/Blueprint/4</loc></entry></urls>")
            (root/"source/count.html").write_text('id="compat-everything" class="text-body-tertiary">1<')
            (root/"pages/4.html").write_text("""
                <h1>Name</h1> by <a href="/User/1">Test</a>
                <a href="#tab-versions"><span class="badge">1</span></a>
                <div id="tab-versions"><table>
                <tr><td data-utc-date="2026-10-29" data-version-id="9"></td></tr>
                </table></div>""")
            (root/"raw/9.txt").write_text("B4:AAAA")
            crawl(root, offline=True)
            self.assertEqual(json.loads((root/"revisions.json").read_bytes()), {})
            crawl(root, offline=True, since=None)
            self.assertEqual(json.loads((root/"revisions.json").read_bytes()), {"9": "B4:AAAA"})

    def test_revision_coverage_is_separate_from_request_count(self):
        def sample(revision, result, xy):
            return dict(source=dict(id="A", version=revision), version="0.8.8d", human=xy,
                        cases=[dict(mode="section", job="same", status=result, human=xy, counts={"p": 2}, outputs={})])

        a, b = sample(1, "胜", [3, 12]), sample(2, "负", [6, 6])
        stats = coverage([a, b])
        self.assertEqual((stats["works"], stats["revisions"], stats["samples"]), (1, 2, 2))
        self.assertEqual(stats["section"], dict(rows=2, jobs=1, outcomes={"胜": 1, "负": 1}, vs_best={"负": 1}))
        self.assertEqual(stats["full"]["rows"], 0)
        b["cases"][0]["counts"]["p"] += 1
        with self.assertRaises(ValueError):
            coverage([a, b])

    def test_mixed_revision_keeps_one_original_and_exact_child_numbers(self):
        src = dict(id="8", version="42", date="2026-10-29", current=False, url="https://coigame.com/Blueprint/8",
                   author="@player", sha256=sha256(b"F0:").hexdigest())
        children = [dict(key=i, gameVersion=v) for i, v in [(0, "0.8.7"), (1, "0.8.8d"), (10, "0.8.9")]]
        catalog = dict(revisions=[dict(id="42", blueprints=children)])
        samples = {f"42.{b['key']}": dict(version=b["gameVersion"], source=src, label="=example",
                                          cases=[], human=None, note="") for b in children[1:]}
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"raw").mkdir()
            (root/"raw/42.txt").write_text("F0:")
            for name in ("index.html", "cases.json", "results.json"):
                (root/name).write_text("")
            (root/"manifest.json").write_text(json.dumps(dict(revisions=[src])))
            data = dict(game="0.8.9", series="0.8.8", samples=samples)
            export_cases(root, data, {}, audit_csv(root, catalog, samples))
            with ZipFile(root/"official-0.8.8-0.8.9.zip") as archive:
                self.assertEqual(archive.namelist().count("original/42.txt"), 1)
                audit = list(csv.DictReader(StringIO(archive.read("核验清单.csv").decode("utf-8-sig"))))
                self.assertEqual(audit[0]["入选子图序号"], "1 10")
                rows = list(csv.DictReader(StringIO(archive.read("对照.csv").decode("utf-8-sig"))))
                self.assertEqual([r["子图序号"] for r in rows], ["1", "10"])
                self.assertEqual([r["原图版本"] for r in rows], ["0.8.8d", "0.8.9"])
                self.assertEqual((rows[0]["名称"], rows[0]["作者"]), ("'=example", "'@player"))

    def test_internal_connection_requires_shape_and_height(self):
        def port(x, dx, z=0, shape="Pipe"):
            return dict(x=x, y=1, z=z, dx=dx, dy=0, shape=shape, dir="Input" if dx < 0 else "Output")

        items = [dict(kind="MachineProto", ports=[port(0, 1)]),
                 dict(kind="TransportProto", ports=[port(1, -1), port(2, 1)]),
                 dict(kind="MachineProto", ports=[port(3, -1)])]
        for end, expected in ((port(3, -1), [0, 1, 2]), (port(3, -1, z=1), []),
                              (port(3, -1, shape="FlatConveyor"), [])):
            items[2]["ports"] = [end]
            self.assertEqual(interior(items, adjacency(items)["Pipe"], {0}, {2}), expected)
        self.assertEqual(extent([dict(cells=[[-1, 3], [0, 4]]), dict(cells=[[3, 0]])]), [5, 5])

    def test_unknown_production_or_logistics_cannot_be_assumed_absent(self):
        bp = dict(entities=[{}, {}], count=3, mods=["COI-TrainsDlc"], issues=["未解析的原型"])
        self.assertFalse(measurable_sections(bp))
        bp["extensionTypes"] = ["TrainStationMolten"]
        self.assertTrue(measurable_sections(bp))
        bp["extensionTypes"].append("Unknown")
        self.assertFalse(measurable_sections(bp))
        bp.update(mods=[], count=2, issues=["柱脚异常"], uncertainSupports=[1])
        self.assertTrue(measurable_sections(bp))
        bp["issues"].append("轨迹缺失")
        self.assertFalse(measurable_sections(bp))

    def test_smaller_unbalanced_result_is_not_a_win(self):
        req = dict(external_supply={}, preferences=dict(buffer_io=False))
        case = dict(request=req, outputs={"W": 30}, pipes=[], counts={"p": 2}, human=[4, 6], mode="section")
        plan = dict(feasible=True, valid=True, external_inputs={}, net_outputs={"W": 30},
                    recipe_runs=[dict(recipe_id="p", machine_count=2)])
        result = dict(plan=plan, request=req, comparison_pipes=[], blueprint_code="placeholder",
                      report={"valid": True}, footprint=dict(width=3, length=7))
        sdk = dict(issues=[], count=1, entities=[dict(cells=[[0, 0], [2, 6]])])
        self.assertEqual(assess(case, result, None)["status"], "不计分")
        self.assertEqual(assess(case, result, sdk)["status"], "胜")
        plan["recipe_runs"][0]["machine_count"] = 3
        self.assertEqual(assess(case, result, sdk)["error"], "配方台数不一致")
        plan["recipe_runs"][0]["machine_count"] = 2
        plan["net_outputs"]["W"] = 29
        self.assertEqual(assess(case, result, sdk)["status"], "不计分")
        self.assertLess(score([4, 6]), score([3, 8]))
        self.assertNotEqual(job_id(req), job_id(req, ["W"]))

    def test_pipe_comparison_cannot_be_requested_by_json(self):
        raw = native_request()
        raw["comparison_pipes"] = ["Water"]
        raw["preferences"] = {"comparison_pipes": ["Water"]}
        self.assertFalse(PlanningRequest.from_dict(raw).comparison_pipes)

    def test_recessed_external_port_must_have_a_clear_exit(self):
        raw = native_request()
        snap = raw["rules"]["prototype_snapshot"]
        view = snap["machines"]["sink"]["rotations"][0]
        view["ports"][2]["y"] -= 1
        view["cells"].remove([0, 2])
        result = generate_from_dict(raw)
        self.assertTrue(result["blueprint_code"], result["blueprint_code_diagnostics"])
        bp = Blueprint.from_dict(result["blueprint"])
        sink = next(e for e in bp.entities if e.prototype == "sink")
        self.assertEqual(list(sink.metadata["mouth_distances"].values()), [2])
        view["cells"].append([0, 2])
        errors = GeometryValidator().validate(bp, snapshot=snap).issues
        self.assertIn("external_blocked", [e.code for e in errors])

    def test_real_transport_inside_recess_is_included_and_checked(self):
        raw = native_request()
        snap = raw["rules"]["prototype_snapshot"]
        view = snap["machines"]["source"]["rotations"][0]
        view["ports"][0]["x"] -= 1
        view["cells"].remove([0, -2])
        request = PlanningRequest.from_dict(raw)
        plan = layout_production(request)
        items, _ = _build_entities(request, plan, LayoutOptions(16, 12), template_ports=False)
        net = build_network(request, plan, items, request.prototype_snapshot)
        rows = [[0, 0, 0] if v[0].prototype == "source" else [4, 2, 0] for v in net.variants.values()]
        bp = materialize(net, request, 16, 12, rows + [[0, 0, 0, 51]])
        self.assertEqual(bp.connections[0].path, [(x, 3, 0) for x in range(1, 5)])
        view["cells"].append([0, -2])
        errors = GeometryValidator().validate(bp, snapshot=snap).issues
        self.assertIn("path_collision", [e.code for e in errors])

    @unittest.skipUnless(os.environ.get("COI_OFFICIAL_ARCHIVE"), "需要本地官网归档")
    def test_frozen_archive(self):
        root = Path(os.environ["COI_OFFICIAL_ARCHIVE"])
        frozen = json.loads((root/"cases.json").read_bytes())
        self.assertEqual(build_cases(root, 30000), frozen)
        results = json.loads((root/"results.json").read_bytes())
        self.assertEqual(results["samples"].keys(), frozen["samples"].keys())
        baseline = json.loads((Path(__file__).resolve().parents[1]/"tools/official_089.json").read_bytes())
        jobs = {c["job"]: c for s in results["samples"].values() for c in s["cases"]}
        expected = baseline["baseline"].copy()
        unscored = {}
        if frozen.get("series") == "0.8.8":
            legacy = json.loads((Path(__file__).resolve().parents[1]/"tools/official_088.json").read_bytes())
            samples = {k: s for k, s in results["samples"].items()
                       if s["source"]["version"] in legacy["source"] and s["version"] != results["game"]}
            geometry = {k: [s["version"], s["human"], [[c["job"], c["human"]] for c in s["cases"]]]
                        for k, s in samples.items()}
            self.assertEqual(sha256(json.dumps(geometry, sort_keys=True).encode()).hexdigest(), legacy["geometry_sha256"])
            self.assertEqual({c["job"] for s in samples.values() for c in s["cases"]}, set(legacy["baseline"]))
            expected.update(legacy["baseline"])
            unscored = legacy["unscored"]
            self.assertEqual(results["coverage"]["all"]["all"], coverage(results["samples"].values()))
        for key, old_xy in expected.items():
            self.assertIn(key, jobs)
            if old_xy:
                self.assertIsNotNone(jobs[key]["xy"], key)
                self.assertLessEqual(score(jobs[key]["xy"]), score(old_xy), key)
        for uid, sample in results["samples"].items():
            with self.subTest(uid=uid):
                for c in sample["cases"]:
                    if c["status"] == "不计分":
                        self.assertIn(c["job"], unscored, c["error"])
                        self.assertEqual(c["error"], unscored[c["job"]])
