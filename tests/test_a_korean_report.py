import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

import main
import report_ko as ko
from pharmcat_reader import Report


class KoreanReportTests(unittest.TestCase):
    def test_display_terms_keep_gene_results_separate(self):
        self.assertEqual(ko.phenotype("*15:02 positive"), "*15:02 양성")
        self.assertEqual(ko.phenotype("*58:01 negative"), "*58:01 음성")
        self.assertEqual(ko.phenotype("Normal Function"), "정상 기능")
        self.assertEqual(ko.phenotype("New phenotype"), "New phenotype")
        self.assertEqual(main.call_text({"gene": "G", "label": "Unknown",
                                        "phenotypes": ["No Result"]}, korean=True),
                         "G 알 수 없음 · 판정 결과 없음")

    def test_untranslated_conditions_survive_and_strength_is_separate(self):
        extended = "Ivacaftor is not recommended except in a newly specified population."
        annotations = [
            {"drugRecommendation": extended, "classification": "New category",
             "population": "New population"},
            {"drugRecommendation": "Ivacaftor is not recommended", "classification": "Moderate"},
            {"classification": "No recommendation"},
        ]
        entry = {"guidelines": [{"annotations": annotations}, {"annotations": []}]}
        output = "\n".join(main.korean_source_lines("DPWG", entry))
        for expected in (extended, "New population", "New category", "이바카프토르 사용을 권고하지 않음",
                         "중등도 권고", "지침에서 별도 권고를 제시하지 않음", "해당 권고 데이터 없음"):
            self.assertIn(expected, output)
        self.assertNotIn("금기", output)

    def test_case_conditions_and_numbered_details(self):
        first = "If patient is phenytoin-naive, do not use phenytoin/fosphenytoin. Avoid carbamazepine and oxcarbazepine."
        past = next(text for text in ko.recommendations()
                    if text.startswith("If the patient has previously used phenytoin continuously"))
        entry = {"guidelines": [{"annotations": [
            {"population": "PHT naive", "classification": "Strong", "drugRecommendation": first},
            {"population": "PHT use >3mos", "classification": "Optional", "drugRecommendation": past},
        ]}], "citations": [{"title": "Example reference"}]}
        key = "phenytoin"
        product = {"status": "matched", "product_code": "001", "product_name_ko": "예제제품",
                   "ingredient_ko": "페니토인"}
        report = Report("test", "example", {}, {key: {"CPIC Guideline Annotation": entry}})
        index = main.ReportIndex({"D": main.Disease("Demo", {key: {"may_treat"}})},
                                 {key: [product]}, {}, {key: key}, {}, {key: []})
        for selection, expected, hidden in [
            ("1", [first, past, "Example reference"], "예제제품"),
            ("2", ["예제제품", "001"], "Example reference"),
        ]:
            output = StringIO()
            with redirect_stdout(output), patch("builtins.input", side_effect=[selection, "1", "0", "0"]):
                main.browse_group(report, index, "D", {})
            summary, detail = output.getvalue().split("상세 보기", 1)
            for value in ("페니토인 (phenytoin)", "첫 사용", "강한 권고", "선택적 권고", "3개월 넘게 연속",
                          "피부 이상반응이 없었다면", "CPIC 지침"):
                self.assertIn(value, summary)
            for value in expected:
                self.assertNotIn(value, summary)
                self.assertIn(value, detail)
            self.assertNotIn(hidden, detail)
