import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from main import render_report
from pharmcat_reader import read_report


def write_csv(folder, filename, header, rows):
    with (folder / filename).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header.split(","))
        writer.writerows(rows)


def sample_report():
    first = {"gene": "G1", "label": "*1/*2", "phenotypes": ["PH1", "PH2"]}
    second = {"gene": "G2", "label": "Unknown", "phenotypes": ["No Result"]}
    alternative = {"gene": "G1", "label": "*3/*4", "phenotypes": ["PH3"]}
    note = {"message": 'See the <a href="https://example.org/figure">flow chart</a>.'}
    return {
        "pharmcatVersion": "example", "dataVersion": "test-data",
        "genes": {
            "G1": {"sourceDiplotypes": [first, alternative], "relatedDrugs": [{"name": "Drug X"}]},
            "G2": {"sourceDiplotypes": [second], "relatedDrugs": [{"name": "Drug X"}]},
        },
        "unannotatedGeneCalls": [{"geneSymbol": "G3", "sourceDiplotypes": []}],
        "drugs": {
            "S1": {
                "Drug X": {"citations": [{"title": "Original reference", "_sameAs": "https://example.org/paper"}],
                           "guidelines": [{"url": "https://example.org/guideline", "annotations": [
                    {"drugRecommendation": "R1", "population": "T1", "classification": "Strong",
                     "alternateDrugAvailable": True, "dosingInformation": False,
                     "implications": ["I1", "test marker −"], "genotypes": [
                         {"diplotypes": [first, second]}, {"diplotypes": [alternative]}
                     ]},
                    {"drugRecommendation": "R2", "population": "T2", "classification": "Optional",
                     "alternateDrugAvailable": False, "dosingInformation": None},
                ]}]},
                "warfarin": {"messages": [note], "guidelines": [{"annotations": [
                    {"lookupKey": [], "drugRecommendation": None, "alternateDrugAvailable": None}
                ]}]},
            },
            "S2": {"drug x": {"guidelines": [{"annotations": []}]}},
            "S3": {"drug x": {"guidelines": [{"annotations": [
                {"classification": "No recommendation", "population": "T3"}
            ]}]}},
        },
    }


class ReportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.file = self.folder / "sample.report.json"
        self.save_report(sample_report())
        self.diseases([
            ("drug x", "001", "D1", "Disease 1", "may_treat", "matched"),
            ("drug x", "001", "D1", "Disease 1", "may_treat", "matched"),
            ("drug x", "001", "D2", "Disease 2", "may_prevent", "matched"),
            ("warfarin", "002", "", "", "", "no_relation"),
        ])
        self.products([("drug x", code, "성분 X", f"제품 {code}", "matched")
                       for code in ("001", "002", "003", "003")])

    def save_report(self, data):
        self.file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def diseases(self, rows):
        write_csv(self.folder, "drug_diseases.csv", "drug_key,rxcui,disease_id,disease_name,relation,status", rows)

    def products(self, rows):
        write_csv(self.folder, "drug_products_kr.csv", "drug_key,product_code,ingredient_ko,product_name_ko,status", rows)

    def render(self, disease=None):
        return render_report(read_report(self.file), self.folder, disease)

    def test_group_products_and_guidance_independently(self):
        output = self.render()
        self.assertIn("PharmCAT example | 데이터 test-data", output)
        self.assertEqual(output.count("Drug X [치료]"), 1)
        self.assertEqual(output.count("Drug X [예방]"), 1)
        for code in ("001", "002", "003"):
            self.assertEqual(output.count(f"제품 {code} ({code})"), 2)
        for value in ("R1", "R2"):
            self.assertEqual(output.count("[권고 원문] " + value), 2)
        one = self.render("d1")
        self.assertEqual(one, self.render("Disease 1"))
        self.assertNotIn("Disease 2", one)
        self.assertIn("적용 상황 T1 | 강도 Strong | 대체약 표시 있음 | 용량 정보 표시 없음", one)
        self.assertIn("적용 상황 T2 | 강도 Optional | 대체약 표시 없음 | 용량 정보 미상", one)
        self.assertIn("의미  I1", one)
        self.assertIn("https://example.org/guideline", one)
        self.assertIn("Original reference (https://example.org/paper)", one)
        self.assertIn("출처  S2\n      [해당 권고 데이터 없음]", one)
        self.assertIn("출처  S3\n      [지침이 별도 권고를 제시하지 않음]", one)

    def test_combined_relations_one_drug_and_missing_product(self):
        self.diseases([("drug x", "001", "D1", "Test", rel, "matched") for rel in ("may_treat", "may_prevent")])
        self.products([("drug x", "", "", "", "no_match")])
        report = self.render("D1")
        self.assertEqual(report.count("Drug X [치료, 예방]"), 1)
        self.assertIn("국내 제품 매핑 없음 · 원자료에서 일치 항목을 찾지 못함", report)
        self.assertEqual(report.count("[권고 원문]"), 2)

    def test_retains_patient_and_annotation_genotypes_and_notes(self):
        output = self.render()
        self.assertIn("개인 결과  G1 *1/*2 · PH1, PH2", output)
        self.assertIn("개인 결과  G1 *3/*4 · PH3", output)
        self.assertIn("개인 결과  G2 Unknown · No Result", output)
        self.assertIn("G3 · 원본 유전형 정보 없음", output)
        self.assertIn("권고에 연결된 유전형  G1 *1/*2 · PH1, PH2 + G2 Unknown · No Result", output)
        self.assertIn("권고에 연결된 유전형  G1 *3/*4 · PH3", output)
        self.assertIn("와르파린나트륨 (warfarin) · 확인된 성분에 치료·예방 관계 없음", output)
        self.assertIn("국내 제품 매핑 없음 · 매핑 표에 이 약물 행이 없음", output)
        self.assertIn("[지침·추가 안내 참조]", output)
        self.assertIn("대체약 미상", output)
        self.assertIn("See the flow chart (https://example.org/figure).", output)

    def test_missing_input_and_unmatched_reasons(self):
        self.products([("drug x", "", "", "", "ambiguous")])
        self.diseases([("warfarin", "", "", "", "", "error")])
        output = self.render()
        self.assertIn("Drug X · 매핑 표에 이 약물 행이 없음", output)
        self.assertIn("와르파린나트륨 (warfarin) · 조회 또는 자료 처리 실패", output)
        self.assertIn("국내 제품 매핑 없음 · 후보가 모호함", output)
        (self.folder / "drug_products_kr.csv").unlink()
        with self.assertRaisesRegex(ValueError, "drug_products_kr.csv"):
            self.render()
        (self.folder / "drug_diseases.csv").unlink()
        with self.assertRaisesRegex(ValueError, "drug_diseases.csv"):
            self.render()

    def test_bad_relation_header_or_report_fails_clearly(self):
        self.diseases([("drug x", "001", "D1", "Disease 1", "ci_with", "matched")])
        with self.assertRaisesRegex(ValueError, "치료·예방 관계"):
            self.render()
        (self.folder / "drug_diseases.csv").write_text("bad,header\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "헤더"):
            self.render()
        self.save_report({"genes": {}, "relatedDrugs": []})
        with self.assertRaisesRegex(ValueError, "report.json"):
            read_report(self.file)

    def test_cli_outputs_utf8_in_a_legacy_windows_pipe(self):
        main = Path(__file__).resolve().parents[1] / "main.py"
        result = subprocess.run(
            [sys.executable, str(main), "--report", str(self.file), "--data-dir", str(self.folder), "--disease", "D1"],
            capture_output=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "cp949"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Disease 1 (D1)", result.stdout)
        self.assertIn("test marker −", result.stdout)
        self.assertNotIn("Disease 2", result.stdout)


if __name__ == "__main__":
    unittest.main()
