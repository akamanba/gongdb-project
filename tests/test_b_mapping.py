import unittest
from unittest.mock import Mock

from rxclass_mapping import map_drug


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
