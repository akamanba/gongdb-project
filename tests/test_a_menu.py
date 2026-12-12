import csv
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import main
import report_ko as ko
import report_menu as menu
from pharmcat_reader import Report


class MenuTests(unittest.TestCase):
    def test_product_count_distinguishes_confirmed_specifications(self):
        rows = [
            {"product_code": "001", "status": "matched", "product_name_ko": "제품A_(5mL)"},
            {"product_code": "002", "status": "matched", "product_name_ko": "제품B"},
        ]
        summary, products = main.product_summary([*rows, rows[0]])
        self.assertEqual(summary, "연결된 국내 제품 2건 · 규격 확인 1건")
        self.assertEqual(len(products), 2)

    def test_bilingual_labels_cover_the_shipped_catalog(self):
        path = Path(__file__).resolve().parents[1] / "data" / "drug_catalog.csv"
        with path.open(encoding="utf-8-sig", newline="") as handle:
            keys = {row["drug_key"] for row in csv.DictReader(handle)}
        names = ko.drug_names()
        self.assertEqual(keys, names.keys())
        for key, label in names.items():
            self.assertRegex(label, r"[가-힣]")
            self.assertEqual(main.drug_label(key, key), f"{label} ({key})")

    def test_bilingual_drug_label_is_shared_by_menu_and_details(self):
        entry = {"name": "brexpiprazole"}
        drugs = {"brexpiprazole": {"CPIC": entry}, "quetiapine": {"DPWG": {"name": "quetiapine"}}}
        group = main.Disease("Schizophrenia", {key: {"may_treat"} for key in drugs})
        index = main.ReportIndex({"D1": group}, {}, {},
                                 {key: key for key in drugs}, {}, {key: [] for key in drugs})
        output = StringIO()
        with patch("builtins.input", side_effect=["2", "1", "0", "0"]), redirect_stdout(output):
            main.browse_group(Report("3.4.0", "test", {}, drugs), index, "D1", {})
        screen = output.getvalue()
        self.assertIn("1. 브렉스피프라졸 (brexpiprazole)", screen)
        self.assertIn("브렉스피프라졸 (brexpiprazole) · 국내 제품 연결 미확정", screen)
        self.assertIn("2. 쿠에티아핀푸마르산염 (quetiapine)", screen)

    def test_korean_dictionary_covers_the_shipped_disease_table(self):
        path = Path(__file__).resolve().parents[1] / "data" / "drug_diseases.csv"
        with path.open(encoding="utf-8", newline="") as handle:
            ids = {r["disease_id"] for r in csv.DictReader(handle) if r["status"] == "matched"}
        self.assertLessEqual(ids, menu.disease_names().keys())
        names = menu.disease_names()
        for term in ("고콜레스테롤혈증", "고콜레스테롤 혈증", "hypercholesterolemia", "D006937"):
            self.assertTrue(menu.matches(term, "D006937", "Hypercholesterolemia", names))
        self.assertTrue(menu.matches("우울증", "D003866", "Depressive Disorder", names))
        self.assertTrue(menu.matches("콜레스테롤", "D006937", "Hypercholesterolemia", names, partial=True))

    def test_browse_or_search_disease(self):
        groups = {"D006937": main.Disease("Hypercholesterolemia")}
        for answers in (["2", "1"], ["1", "콜레스테롤", "1"], ["1", "absent", "2", "1"]):
            with patch("builtins.input", side_effect=answers), redirect_stdout(StringIO()):
                self.assertEqual(menu.select_disease(groups, menu.disease_names()), "D006937")

    def test_numbers_only_paging_with_invalid_input(self):
        with patch("builtins.input", side_effect=["oops", "3", "2", "3", "1"]), redirect_stdout(StringIO()):
            self.assertEqual(menu.choose("목록", ["a", "b", "c"], page_size=2), 2)

    def test_vcf_with_spaces_and_multiple_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vcf = root / "my sample.vcf.gz"
            vcf.write_bytes(b"test fixture")
            def run(cmd, check):
                self.assertTrue(check)
                self.assertEqual(cmd[-1], "data/my sample.vcf.gz")
                output = Path(cmd[cmd.index("-v") + 1].removesuffix(":/pharmcat/data"))
                self.assertEqual((output / vcf.name).read_bytes(), vcf.read_bytes())
                for sample in ("a", "b"):
                    (output / f"{sample}.report.json").write_text("{}")
                return subprocess.CompletedProcess(cmd, 0)
            with patch("shutil.which", return_value="docker"), patch("subprocess.run", side_effect=run):
                with patch("builtins.input", side_effect=["2", "2", "2"]), redirect_stdout(StringIO()):
                    report = menu.select_input(root)
            self.assertEqual(report.name, "b.report.json")
            self.assertTrue(vcf.exists())

    def test_comparison_then_optional_details(self):
        entry = {"name": "Drug A", "citations": [{"title": "Paper", "_sameAs": "https://example.org/paper"}],
                 "guidelines": [{"annotations": [{"drugRecommendation": "Compare me"}]}]}
        drugs = {"a": {"CPIC": entry}, "b": {"DPWG": {"name": "Drug B"}}}
        product = {"product_name_ko": "시험제품", "ingredient_ko": "성분", "product_code": "001", "status": "matched"}
        index = main.ReportIndex({"D1": main.Disease("Demo", {"a": {"may_treat"}, "b": {"may_prevent"}})},
                                 {"a": [product, product], "b": [{"status": "ambiguous"}]},
                                 {}, {"a": "Drug A", "b": "Drug B"}, {}, {"a": [], "b": []})
        output = StringIO()
        with patch("builtins.input", side_effect=["1", "1", "0", "2", "1", "0", "0"]), redirect_stdout(output):
            main.browse_group(Report("3.4.0", "test", {}, drugs), index, "D1", {})
        comparison, details = output.getvalue().split("상세 보기", 1)
        for label in ("Drug A", "Drug B", "연결된 국내 제품 1건 · 규격 확인 0건", "국내 제품 연결 미확정", "Compare me"):
            self.assertIn(label, comparison)
        for label in ("시험제품", "https://example.org/paper"):
            self.assertNotIn(label, comparison)
            self.assertIn(label, details)
