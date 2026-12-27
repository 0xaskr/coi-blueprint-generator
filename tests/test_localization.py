import json
import unittest
from pathlib import Path

from coi_blueprint.localization import PRODUCT_NAMES_ZH, product_name


class LocalizationTests(unittest.TestCase):
    def test_current_rule_products_have_chinese_labels(self):
        path = Path(__file__).parents[1] / "local-data" / "coi" / "0.8.9.0" / "raw" / "products.json"
        if not path.is_file():
            self.skipTest("本地规则包未下载")
        products = json.loads(path.read_text(encoding="utf-8"))["products"]
        missing = [row["id"] for row in products if row["id"] not in PRODUCT_NAMES_ZH]
        self.assertEqual(missing, [])
        self.assertEqual(product_name("Product_Cement", "Cement"), "水泥")


if __name__ == "__main__":
    unittest.main()
