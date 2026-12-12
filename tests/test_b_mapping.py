import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from rxclass_mapping import build, map_drug


class MappingTests(unittest.TestCase):
    def lookup(self, result):
        get = Mock(side_effect=[{"idGroup": {"rxnormId": ["2670"]}},
                                {"properties": {"tty": "IN"}}, result])
        return map_drug("codeine", "codeine", get)

    def test_match(self):
        item = {"relaSource": "MEDRT", "rela": "may_treat", "rxclassMinConceptItem":
                {"classType": "DISEASE", "classId": "D1", "className": "Example"}}
        self.assertEqual(self.lookup({"rxclassDrugInfoList": {"rxclassDrugInfo": [item, item]}}),
                         [("codeine", "2670", "D1", "Example", "may_treat", "matched")])

    def test_no_relation(self):
        self.assertEqual(self.lookup({})[0][-1], "no_relation")

    def test_reviewed_combination_keeps_ingredient_basis(self):
        def record(source, identifier):
            return {"relaSource": "MEDRT", "rela": "may_treat",
                    "minConcept": {"rxcui": source},
                    "rxclassMinConceptItem": {"classType": "DISEASE",
                                              "classId": identifier, "className": identifier}}

        key = "oxymetazoline and tetracaine"
        get = Mock(side_effect=[{"properties": {"tty": "MIN"}},
                                {"rxclassDrugInfoList": {"rxclassDrugInfo": [
                                    record("7812", "D1"), record("10391", "D1"),
                                    record("7812", "D2"), record("1809049", "D2"),
                                    record("99999", "D3"),
                                ]}}])
        rows = map_drug(key, key, get)
        self.assertEqual(rows, [
            (key, "1809049", "D1", "D1", "ingredient_may_treat", "matched"),
            (key, "1809049", "D2", "D2", "may_treat", "matched"),
        ])

    def test_failure(self):
        self.assertEqual(self.lookup(TimeoutError())[0][-1], "error")

    def test_combination_cannot_resolve_to_single_ingredient(self):
        get = Mock(side_effect=[{"idGroup": {"rxnormId": ["1"]}},
                                {"properties": {"tty": "IN"}}])
        self.assertEqual(map_drug("x / y", "x / y", get)[0][-1], "no_match")

    def test_multiple_exact_ingredients(self):
        get = Mock(side_effect=[{"idGroup": {"rxnormId": ["1", "2"]}},
                                {"properties": {"tty": "IN"}}, {"properties": {"tty": "PIN"}}])
        self.assertEqual(map_drug("x", "x", get)[0][-1], "ambiguous")


class CollectionTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.folder = Path(workspace.name)
        self.catalog = self.folder / "catalog.csv"
        self.output = self.folder / "drug_diseases.csv"
        self.checkpoint = self.folder / "drug_diseases.resume.sqlite3"
        self.catalog.write_text("drug_key,pharmcat_name\na,Drug A\nb,Drug B\n", encoding="utf-8")

    @patch("rxclass_mapping.map_drug")
    def test_stops_and_only_retries_unfinished_drugs(self, lookup):
        complete = [("a", "", "", "", "", "no_match")]
        failed = [("b", "", "", "", "", "error")]
        recovered = [("b", "2", "D1", "Example", "may_treat", "matched")]
        lookup.side_effect = [complete, failed]
        self.assertEqual(build(self.catalog, self.folder), 1)
        self.assertFalse(self.output.exists())
        self.assertTrue(self.checkpoint.is_file())

        self.output.write_text("previous CSV\n", encoding="utf-8")
        lookup.reset_mock()
        lookup.side_effect = [failed]
        self.assertEqual(build(self.catalog, self.folder), 1)
        lookup.assert_called_once_with("b", "Drug B")
        self.assertEqual(self.output.read_text(encoding="utf-8"), "previous CSV\n")

        lookup.reset_mock()
        lookup.side_effect = [recovered]
        self.assertEqual(build(self.catalog, self.folder), 0)
        lookup.assert_called_once_with("b", "Drug B")
        with self.output.open(encoding="utf-8", newline="") as stream:
            self.assertEqual(list(csv.reader(stream))[1:], [list(complete[0]), list(recovered[0])])
        self.assertFalse(self.checkpoint.exists())

    @patch("rxclass_mapping.map_drug")
    def test_changed_catalog_does_not_reuse_saved_rows(self, lookup):
        lookup.side_effect = [[("a", "", "", "", "", "no_match")],
                              [("b", "", "", "", "", "error")]]
        self.assertEqual(build(self.catalog, self.folder), 1)
        self.catalog.write_text("drug_key,pharmcat_name\na,Another A\nb,Drug B\n", encoding="utf-8")
        lookup.reset_mock()
        lookup.side_effect = lambda key, name: [(key, "1", "", "", "", "no_relation")]

        self.assertEqual(build(self.catalog, self.folder), 0)
        self.assertEqual(lookup.call_args_list, [call("a", "Another A"), call("b", "Drug B")])
        self.assertFalse(self.checkpoint.exists())

    @patch("rxclass_mapping.map_drug")
    def test_can_publish_cached_rows_after_output_write_fails(self, lookup):
        self.output.write_text("previous CSV\n", encoding="utf-8")
        lookup.side_effect = lambda key, name: [(key, "", "", "", "", "no_match")]
        with patch("rxclass_mapping.os.replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                build(self.catalog, self.folder)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "previous CSV\n")
        self.assertTrue(self.checkpoint.is_file())

        lookup.reset_mock()
        self.assertEqual(build(self.catalog, self.folder), 0)
        lookup.assert_not_called()
        self.assertFalse(self.checkpoint.exists())
