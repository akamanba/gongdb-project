"""C 역할 시험 — 인터넷 없이 결과 줄 만들기를 확인한다."""

import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hira_mapping


def product(name, ingredient, edi, item_seq="1"):
    """시험용 품목 하나를 만든다."""
    return {"ITEM_SEQ": item_seq, "ITEM_NAME": name,
            "ITEM_INGR_NAME": ingredient, "EDI_CODE": edi,
            "CANCEL_NAME": "정상", "CANCEL_DATE": None}


class TestName(unittest.TestCase):
    def test_search_name(self):
        """검색어는 낱말마다 첫 글자가 대문자가 되어야 한다."""
        self.assertEqual(hira_mapping.search_name("clopidogrel"), "Clopidogrel")
        self.assertEqual(hira_mapping.search_name("methylene blue"), "Methylene Blue")

    def test_search_name_cuts_extra(self):
        """괄호, 쉼표, 빗금 뒤는 검색어에서 뺀다."""
        self.assertEqual(
            hira_mapping.search_name("ascorbic acid (vitamin c), plain"), "Ascorbic Acid")
        self.assertEqual(hira_mapping.search_name("fluoxetine / olanzapine"), "Fluoxetine")

    def test_clean_ingredient_ko(self):
        """한글 성분명 앞의 코드를 떼어낸다."""
        self.assertEqual(
            hira_mapping.clean_ingredient_ko("[M250541]클로피도그렐황산염"), "클로피도그렐황산염")

    def test_clean_ingredient_ko_combination(self):
        """성분이 여러 개면 모두 남기고 코드만 떼어낸다."""
        self.assertEqual(
            hira_mapping.clean_ingredient_ko("주석산에피네프린|[M098432]아티카인염산염"),
            "주석산에피네프린 + 아티카인염산염")

    def test_edi_codes(self):
        self.assertEqual(hira_mapping.edi_codes("644902212, 644902220;644902212"),
                         ["644902212", "644902220"])
        self.assertEqual(hira_mapping.edi_codes(""), [])

    @patch("hira_mapping.rxnorm_request")
    def test_ambiguous_rxnorm_result_supplies_no_alternates(self, request):
        request.return_value = {"idGroup": {"rxnormId": ["10154", "10155"]}}
        self.assertEqual(hira_mapping.find_ingredient_names("succinylcholine", ""), [])
        request.assert_called_once_with("rxcui.json", name="succinylcholine", search=0)


class TestComposition(unittest.TestCase):
    def test_single_ingredient(self):
        """단일 성분 약은 성분이 하나인 제품과 연결된다."""
        self.assertTrue(
            hira_mapping.same_composition("clopidogrel", "Clopidogrel Bisulfate"))

    def test_same_name_twice(self):
        """같은 성분이 두 번 적힌 제품도 단일 성분으로 본다."""
        self.assertTrue(
            hira_mapping.same_composition("warfarin", "Warfarin Sodium/Warfarin Sodium"))

    def test_unspecified_combination(self):
        """성분이 적혀 있지 않은 combinations 항목은 연결하지 않는다."""
        self.assertFalse(hira_mapping.same_composition(
            "ascorbic acid (vitamin c), combinations", "Ascorbic Acid"))

    def test_combination_is_excluded(self):
        """단일 성분 약에 복합제를 연결하지 않는다."""
        self.assertFalse(
            hira_mapping.same_composition("clopidogrel", "Aspirin/Clopidogrel Bisulfate"))


class TestRows(unittest.TestCase):
    def test_keeps_domestically_approved_product_with_export_alias(self):
        domestic = product("대웅이부펜시럽(이부프로펜)(수출명:SOTSTOPsyrup)",
                           "Ibuprofen", "641600851", "199900511")
        export_only = product("이부프로펜시럽(수출용)(수출명:Example)",
                              "Ibuprofen", "002", "2")
        rows = hira_mapping.build_rows("ibuprofen", "ibuprofen", [domestic, export_only], "이부프로펜")
        self.assertEqual([(row["product_code"], row["status"]) for row in rows],
                         [("641600851", "matched")])

    @patch("hira_mapping.find_ingredient_ko", return_value="염화석사메토늄")
    @patch("hira_mapping.find_hira_product", return_value={"itmNm": "석시콜린주"})
    @patch("hira_mapping.read_json_items")
    @patch("hira_mapping.rxnorm_request")
    def test_searches_verified_alternate_and_excludes_export_only(
            self, request, read_items, find_price, _find_ingredient):
        request.side_effect = [
            {"idGroup": {"rxnormId": ["10154"]}},
            {"properties": {"tty": "IN", "name": "succinylcholine", "synonym": "suxamethonium"}},
        ]
        candidate = product("석시콜린주", "Suxamethonium Chloride", "001", "200710930")
        export = product("석시콜린주(수출용)", "Suxamethonium Chloride", "002", "199304542")
        unrelated = product("다른제품", "Suxamethonium Analogue", "003", "3")
        read_items.side_effect = [([], 0), ([candidate, export, unrelated], 3)]
        rows = hira_mapping.map_one_drug("succinylcholine", "succinylcholine", "", "")
        self.assertEqual([(row["drug_key"], row["product_code"]) for row in rows],
                         [("succinylcholine", "001")])
        self.assertEqual([call.args[1]["item_ingr_name"] for call in read_items.call_args_list],
                         ["Succinylcholine", "Suxamethonium"])
        find_price.assert_called_once_with("001", "")

    def test_checks_each_code_of_one_product(self):
        candidate = product("중외5-에프유주", "Fluorouracil", "001,002,003")
        prices = {
            "001": {"itmNm": "중외5-에프유주_(0.25g/5mL)"},
            "002": {"itmNm": "중외5-에프유주_(0.5g/10mL)"},
            "003": {},
        }
        checked = []

        def query(fetch, value, key):
            if fetch is hira_mapping.find_ingredient_names:
                return []
            if fetch is hira_mapping.find_products:
                return [candidate]
            if fetch is hira_mapping.find_ingredient_ko:
                return "플루오로우라실"
            self.assertIs(fetch, hira_mapping.find_hira_product)
            checked.append(value)
            return prices[value]

        rows = hira_mapping.map_one_drug("fluorouracil", "fluorouracil", "", "", cached=query)
        self.assertEqual(checked, ["001", "002", "003"])
        self.assertEqual([(row["product_code"], row["product_name_ko"]) for row in rows],
                         [("001", "중외5-에프유주_(0.25g/5mL)"), ("002", "중외5-에프유주_(0.5g/10mL)")])

    def test_excludes_ended_approvals_before_deduplication(self):
        withdrawn = product("취하제품", "Clopidogrel", "001")
        withdrawn.update(CANCEL_NAME="취하", CANCEL_DATE="20260629")
        expired = product("만료제품", "Clopidogrel", "002")
        expired.update(CANCEL_NAME="유효기간만료", CANCEL_DATE="20260701")
        active = product("정상제품", "Clopidogrel", "001")
        rows = hira_mapping.build_rows("clopidogrel", "clopidogrel", [withdrawn, expired, active], "")
        self.assertEqual([(row["product_code"], row["product_name_ko"]) for row in rows],
                         [("001", "정상제품")])
        ended = hira_mapping.build_rows("clopidogrel", "clopidogrel", [withdrawn, expired], "")[0]
        self.assertEqual((ended["status"], ended["reason"]), ("no_match", hira_mapping.NO_ACTIVE_APPROVAL))

    def test_missing_approval_needs_review(self):
        unknown = product("검토품목", "Clopidogrel", "001")
        del unknown["CANCEL_NAME"]
        row = hira_mapping.build_rows("clopidogrel", "clopidogrel", [unknown], "")[0]
        self.assertEqual((row["status"], row["reason"]), ("ambiguous", hira_mapping.UNKNOWN_APPROVAL))

    def test_duplicate_product_code(self):
        """포장만 다른 같은 제품코드는 한 줄만 남는다."""
        products = [product("가나정", "Clopidogrel Bisulfate", "001"),
                    product("가나정 30포", "Clopidogrel Bisulfate", "001"),
                    product("다라정", "Clopidogrel Bisulfate", "002")]
        rows = hira_mapping.build_rows("clopidogrel", "clopidogrel", products, "클로피도그렐")
        codes = []
        for row in rows:
            codes.append(row["product_code"])
        self.assertEqual(codes, ["001", "002"])
        self.assertEqual(rows[0]["ingredient_ko"], "클로피도그렐")
        self.assertEqual(rows[0]["status"], "matched")

    def test_no_match(self):
        """품목을 못 찾으면 상태 한 줄만 남긴다."""
        rows = hira_mapping.build_rows("example", "example", [], "")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "no_match")
        self.assertEqual(rows[0]["product_code"], "")

    def test_ambiguous(self):
        """품목은 있는데 성분 구성이 맞지 않으면 ambiguous 로 둔다."""
        products = [product("복합정", "Aspirin/Clopidogrel Bisulfate", "003")]
        rows = hira_mapping.build_rows("clopidogrel", "clopidogrel", products, "")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "ambiguous")

    def test_missing_edi_code(self):
        """보험코드가 없는 품목(수출용 등)은 연결하지 못한 것으로 둔다."""
        products = [product("수출용정", "Clopidogrel Bisulfate", "")]
        rows = hira_mapping.build_rows("clopidogrel", "clopidogrel", products, "")
        self.assertEqual(rows[0]["status"], "no_match")


class TestFile(unittest.TestCase):
    def test_read_and_write(self):
        """목록을 읽고 결과를 저장하는 과정을 확인한다."""
        folder = tempfile.mkdtemp()
        catalog = os.path.join(folder, "drug_catalog.csv")
        with open(catalog, "w", encoding="utf-8", newline="") as file:
            file.write("drug_key,pharmcat_name\nclopidogrel,clopidogrel\n")
        drugs = hira_mapping.read_catalog(catalog)
        self.assertEqual(drugs, [("clopidogrel", "clopidogrel")])

        out = os.path.join(folder, "drug_products_kr.csv")
        hira_mapping.write_products(out, [
            {"drug_key": "clopidogrel", "product_code": "001", "ingredient_ko": "클로피도그렐",
             "product_name_ko": "가나정", "status": "matched"}])
        with open(out, encoding="utf-8") as file:
            text = file.read()
        self.assertIn("drug_key,product_code,ingredient_ko,product_name_ko,status", text)
        self.assertIn("클로피도그렐", text)


class TestErrorStatus(unittest.TestCase):
    @patch("hira_mapping.rxnorm_request", side_effect=OSError("timed out"))
    def test_query_failure_becomes_error_row(self, _request):
        """조회가 실패하면 no_match 가 아니라 error 줄 하나를 남긴다."""
        rows = hira_mapping.map_one_drug_safely("clopidogrel", "clopidogrel", "", "")
        self.assertEqual([(row["drug_key"], row["status"], row["reason"]) for row in rows],
                         [("clopidogrel", "error", hira_mapping.API_ERROR)])

    @patch("hira_mapping.rxnorm_request", side_effect=OSError("timed out"))
    def test_error_keeps_existing_table(self, _request):
        """조회가 실패해도 지난번에 저장한 표를 빈 표로 덮지 않는다."""
        folder = tempfile.mkdtemp()
        catalog = os.path.join(folder, "drug_catalog.csv")
        with open(catalog, "w", encoding="utf-8", newline="") as file:
            file.write("drug_key,pharmcat_name\nclopidogrel,clopidogrel\n")
        target = os.path.join(folder, "drug_products_kr.csv")
        before = ("drug_key,product_code,ingredient_ko,product_name_ko,status,reason\r\n"
                  "clopidogrel,001,클로피도그렐황산염,가나정,matched,\r\n")
        with open(target, "w", encoding="utf-8-sig", newline="") as file:
            file.write(before)

        self.assertIsNone(hira_mapping.build_products_csv(catalog, folder, "key", "key"))
        with open(target, encoding="utf-8-sig", newline="") as file:
            self.assertEqual(file.read(), before)


if __name__ == "__main__":
    unittest.main()
