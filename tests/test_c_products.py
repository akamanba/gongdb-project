import unittest
from unittest.mock import patch

import hira_mapping as mapping


class Products(unittest.TestCase):
    def test_products(self):
        def records(path, key, **params):
            if path == mapping.PRICE:
                return [{"gnlNmCd": "G", "mdsCd": "001", "itmNm": "가상제품"}] * 2
            if path == mapping.GN:
                return [{"gnlNmCd": "G", "gnlNm": "example"}]
            if "PrmsnInq" in path:
                return [{"ITEM_SEQ": "123"}]
            if "PrmsnDtl" in path:
                return [{"ITEM_SEQ": "123", "ITEM_INGR_NAME": "Example",
                         "MAIN_ITEM_INGR": "[M01]가상성분"}]
            return [{"ITEM_SEQ": "123"}]

        with patch.object(mapping, "pages", side_effect=records):
            catalog = [{"drug_key": name, "pharmcat_name": name}
                       for name in ("example", "example / other")]
            self.assertEqual(list(mapping.map_catalog(catalog, "h", "m")), [
                ("example", "001", "가상성분", "가상제품", "matched"),
                ("example / other", "", "", "", "no_match")])

    def test_missing_permission_record(self):
        with patch.object(mapping, "pages", return_value=[]):
            self.assertEqual(mapping.verified_name("001", ("example",), "m"), "")
