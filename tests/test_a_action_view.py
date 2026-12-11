from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import main
from pharmcat_reader import Report
from report_ko import recommendation_records


FIRST = ("If patient is phenytoin-naive, do not use phenytoin/fosphenytoin. "
         "Avoid carbamazepine and oxcarbazepine.")


def entry(*texts):
    return {"guidelines": [{"annotations": [
        {"drugRecommendation": text, "classification": "Strong", "alternateDrugAvailable": True}
        for text in texts]}]}


class ActionViewTests(unittest.TestCase):
    def test_full_wording_not_phenotype_strength_or_flags(self):
        reports = {"a": {"CPIC": entry("No reason to avoid based on G6PD status")},
                   "b": {"CPIC": entry("Use standard starting dose")},
                   "c": {"CPIC": entry(FIRST), "DPWG": entry("Consider an alternative")},
                   "d": {"CPIC": entry(FIRST + " New condition.")}}
        genes = {"CYP2C9": {"sourceDiplotypes": [{"label": "*1/*1", "phenotypes": ["Normal Metabolizer"]}],
                            "relatedDrugs": [{"name": "c"}]}}
        reviews = main.review_drugs(Report("example", "", genes, reports))
        self.assertEqual([key for key, row in reviews.items() if row.actions], ["c"])
        self.assertEqual(len(reviews["c"].actions), 2)
        for label in ("사용 회피", "첫 사용", "CPIC", "대체약 고려", "DPWG"):
            self.assertIn(label, " ".join(reviews["c"].actions))
        self.assertIn("CPIC · 조치 유형 미분류", reviews["d"].pending)
        self.assertFalse(reviews["a"].pending)

    def test_missing_data_and_drug_specific_conditions(self):
        genes = {"CYP2D6": {"sourceDiplotypes": [{"label": "Unknown/Unknown"}],
                            "relatedDrugs": [{"name": "other"}]}}
        records = recommendation_records()
        combo = next(text for text, row in records.items() if row["actions"] == ["병용 금기"])
        reports = {"combo": {"FDA": entry(combo)}, "other": {"CPIC": entry()},
                   "no_rec": {"CPIC": {"guidelines": [{"annotations": [{"classification": "No recommendation"}]}]}}}
        reviews = main.review_drugs(Report("", "", genes, reports))
        self.assertIn("CYP3A 억제제 병용", reviews["combo"].actions[0])
        self.assertFalse(reviews["other"].actions)
        self.assertIn("CYP2D6 개인 판정 불완전", reviews["other"].pending)
        self.assertFalse(reviews["no_rec"].pending)
        for row in records.values():
            if row["actions"]:
                self.assertTrue(row["condition"].strip())

    def test_navigation_without_disease_or_product_mapping(self):
        other_case = "Previously tolerated drug; consult the original guideline."
        e = entry(FIRST, other_case)
        e["citations"] = [{"title": "Original paper"}]
        report = Report("example", "", {}, {"phenytoin": {"CPIC": e}, "z": {"FDA": entry("New wording")}})
        index = main.ReportIndex({}, {}, {}, {"phenytoin": "phenytoin", "z": "Drug Z"}, {},
                                 {"phenytoin": [], "z": []})
        output = StringIO()
        # Open a flagged drug, its original and products, then a review-only drug.
        choices = ["1", "1", "1", "0", "2", "0", "0", "2", "1", "0", "0", "0", "0"]
        with (patch("main.menu.select_input", side_effect=[Path("example"), None]),
              patch("main.read_report", return_value=report), patch("main.index_report", return_value=index),
              patch("builtins.input", side_effect=choices), redirect_stdout(output)):
            main.interactive(Path("data"))
        screen = output.getvalue()
        for content in ("주의·조정 권고가 있는 약물 1개", "추가 확인만 필요한 약물 1개", "[사용 회피]",
                        other_case, "Original paper", "국내 제품 연결 미확정", "Drug Z", "New wording"):
            self.assertIn(content, screen)

    def test_action_view_reads_product_names_and_reasons_from_both_csv_formats(self):
        report = Report("example", "", {}, {
            key: {"CPIC": entry("Consider an alternative")} for key in ("a", "b")
        })
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "drug_diseases.csv").write_text(",".join(main.DISEASE_HEADER) + "\n", encoding="utf-8")
            for extended in (False, True):
                with self.subTest(extended=extended):
                    header = ",".join(main.PRODUCT_HEADER) + (",reason" if extended else "")
                    matched = "a,001,확인된 한글 주성분,예제정,matched" + ("," if extended else "")
                    missing = "b,,,,no_match" + (",이 품목에는 보험코드가 없음" if extended else "")
                    (folder / "drug_products_kr.csv").write_text(
                        "\n".join([header, matched, missing]) + "\n", encoding="utf-8-sig")
                    index = main.index_report(report, folder, korean=True)
                    output = StringIO()
                    with redirect_stdout(output), patch("builtins.input", side_effect=["1", "2", "0", "0",
                                                                                       "2", "0", "0"]):
                        main.browse_reviews(report, index)
                    screen = output.getvalue()
                    self.assertIn("확인된 한글 주성분 (a)", screen)
                    self.assertIn("예제정 · 규격 미확인 · 001", screen)
                    reason = "이 품목에는 보험코드가 없음" if extended else "조회 자료에서 연결 가능한 국내 제품코드를 찾지 못함"
                    self.assertIn("국내 제품 연결 미확정 · " + reason, screen)
