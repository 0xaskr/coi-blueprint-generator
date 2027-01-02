import json
import threading
import unittest
from unittest.mock import patch
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from pathlib import Path

from coi_blueprint.game_data import GameDataError, load_rule_package
from coi_blueprint.server import Handler, _catalog, _research_nodes


class PageAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.assets = []

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "script":
            self.assets.append(("script", fields.get("src")))
        if tag == "link" and not fields["href"].startswith("data:"):
            self.assets.append((fields["rel"], fields["href"]))


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def test_home_page_serves_offline_assets_and_health(self):
        with urlopen(self.base_url + "/") as response:
            self.assertEqual(response.headers.get_content_type(), "text/html")
            page = PageAssets()
            page.feed(response.read().decode())
        types = {"script": "text/javascript", "stylesheet": "text/css", "license": "text/plain"}
        self.assertCountEqual((kind for kind, _ in page.assets), list(types))
        for kind, path in page.assets:
            with self.subTest(path=path):
                self.assertRegex(path, r"^/[^/]+$")
                with urlopen(self.base_url + path + "?v=1") as response:
                    self.assertEqual(response.headers.get_content_type(), types[kind])
                    body = response.read()
                    self.assertTrue(body)
                    self.assertEqual(len(body), int(response.headers["Content-Length"]))
                    if kind == "license":
                        self.assertIn(b"Sextant", body)
                        self.assertIn(b"GNU GENERAL PUBLIC LICENSE", body)
        with urlopen(self.base_url + "/health") as response:
            health = json.load(response)
        self.assertEqual(health["status"], "ok")

    def test_static_routes_do_not_expose_local_files(self):
        for path in ("/ui.html", "/../server.py", "/examples/minimal_request.json"):
            with self.subTest(path=path):
                with self.assertRaises(HTTPError) as error:
                    urlopen(self.base_url + path)
                with error.exception as response:
                    self.assertEqual(response.code, 404)

    def test_progress_is_local_only_and_never_accepts_paths(self):
        url = self.base_url + "/progress"
        local = {"X-COI-Local": "1"}
        for headers in ({}, local | {"Sec-Fetch-Site": "cross-site"}, local | {"Host": "example.org"}):
            with self.subTest(headers=headers), self.assertRaises(HTTPError) as error:
                urlopen(Request(url, b"{}", headers))
            self.assertEqual(error.exception.code, 403)
            error.exception.close()
        for body in (b'{"path":"file.save"}', b'{"save":"../../etc"}', b'{"save":12}', b'{"save":"0123456789abcdef12345678"}'):
            with self.subTest(body=body), self.assertRaises(HTTPError) as error:
                urlopen(Request(url, body, local))
            self.assertEqual(error.exception.code, 400)
            error.exception.close()
        with patch("coi_blueprint.server._run_progress", return_value={"saves": []}) as read:
            with urlopen(Request(url, b"{}", local)) as response:
                self.assertEqual(json.load(response), {"saves": []})
                self.assertEqual(response.headers["Cache-Control"], "no-store")
            read.assert_called_once_with({})

    def test_research_catalog_keeps_needed_parents_and_maps_item_names(self):
        base = dict(parents=[], initial=False, any_parent=False, unlocks=[], grid=[0, 0])
        nodes = [dict(base, id="Old", obsolete=True), dict(base, id="Root"),
                 dict(base, id="Next", parents=["Root"], name="冶炼", grid=[4, -2],
                      unlocks=["Metal", "SmeltMetal"], unlock_names={"Metal": "金属"})]
        result = list(_research_nodes({"research": nodes}, [dict(id="Metal", name="Metal", icon="m.png")], []))
        self.assertEqual([node["id"] for node in result], ["Root", "Next"])
        self.assertEqual(result[1]["items"], ["金属"])
        self.assertEqual(result[1]["unlocks"], ["Metal", "SmeltMetal"])
        self.assertEqual(result[1]["icon"], "m.png")

    def test_local_http_plan_endpoint(self):
        payload = {"rules": {"machines": [], "recipes": []}, "targets": {}}
        request = Request(
            self.base_url + "/plan",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request) as response:
            result = json.load(response)
        self.assertTrue(result["feasible"])
        self.assertEqual(result["machine_count"], 0)

    def test_repack_single_code_and_reject_malformed_data(self):
        from unittest.mock import patch
        from tests.test_repack import fixture, sample

        url = self.base_url + "/repack"
        with patch("coi_blueprint.game_data.load_rule_package") as load:
            load.return_value.prototype_snapshot = sample()
            with urlopen(url, json.dumps({"blueprint_code": fixture()}).encode()) as response:
                result = json.load(response)
            self.assertEqual((result["before"]["area"], result["after"]["area"]), (8, 3))
            self.assertTrue(result["blueprint_code"].startswith("B"))
            with self.assertRaises(HTTPError) as error:
                urlopen(url, b'{"blueprint_code":"B5:xyz"}')
            with error.exception as response:
                self.assertEqual(response.code, 400)
                self.assertFalse(json.load(response)["valid"])

    def test_synthetic_catalog_endpoint_is_available_offline(self):
        with urlopen(self.base_url + "/catalog") as response:
            catalog = json.load(response)
        self.assertEqual(catalog["mode"], "synthetic")
        self.assertEqual(catalog["rule_package"], "synthetic")
        self.assertGreaterEqual(len(catalog["products"]), 2)
        self.assertGreaterEqual(len(catalog["recipes"]), 1)
        self.assertIn("technology", catalog)

    def test_packaged_catalog_sample_matches_repository_example(self):
        packaged = Path(__file__).parents[1] / "coi_blueprint" / "minimal_request.json"
        example = Path(__file__).parents[1] / "examples" / "minimal_request.json"
        self.assertEqual(json.loads(packaged.read_text()), json.loads(example.read_text()))
        self.assertEqual(_catalog(False)["mode"], "synthetic")

    def test_local_icon_route_is_registered_when_the_ignored_asset_cache_exists(self):
        try:
            load_rule_package()
        except GameDataError:
            self.skipTest("本地规则包目录不存在")
        with urlopen(self.base_url + "/catalog?data=coi") as response:
            catalog = json.load(response)
        cement = next((product for product in catalog["products"] if product["id"] == "Product_Cement"), None)
        if not cement or not cement.get("icon"):
            self.skipTest("本地规则包没有图标缓存")
        self.assertEqual(cement["name"], "水泥")
        with urlopen(self.base_url + cement["icon"]) as response:
            self.assertEqual(response.headers.get_content_type(), "image/png")
            self.assertGreater(len(response.read()), 0)
        with self.assertRaises(HTTPError) as error:
            urlopen(self.base_url + "/icons/products/../../server.py")
        with error.exception as response:
            self.assertEqual(response.code, 404)

    def test_generated_blueprint_passes_validation(self):
        payload = {
            "rules": {
                "machines": [{"id": "m", "tech": "base", "width": 1, "length": 1}],
                "recipes": [{"id": "make", "machine": "m", "tech": "base", "outputs": {"A": 1}}],
            },
            "progress": {"completed_tech": ["base"]},
            "targets": {"A": 1},
        }
        request = Request(
            self.base_url + "/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request) as response:
            result = json.load(response)
        self.assertTrue(result["plan"]["valid"])
        with urlopen(self.base_url + "/validate", data=json.dumps(result["blueprint"]).encode()) as response:
            report = json.load(response)
        self.assertTrue(report["valid"])
        self.assertEqual(report["checked_entities"], 1)

    def test_invalid_blueprint_returns_bad_request(self):
        with self.assertRaises(HTTPError) as error:
            urlopen(self.base_url + "/validate", data=b'{"entities": [null]}')
        with error.exception as response:
            self.assertEqual(response.code, 400)
            self.assertFalse(json.load(response)["valid"])


if __name__ == "__main__":
    unittest.main()
