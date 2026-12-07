import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import Mock, patch

from pharmcat_reader import Report
import variant_menu as variants


def row(call, pos=48045719, ref="C"):
    return {"chromosome": "chr13", "position": pos, "referenceAllele": ref,
            "call": call, "dbSnpId": "rs116855232"}


class VariantMenuTests(unittest.TestCase):
    def test_detect_by_observed_sequence_independent_of_gene_phenotype(self):
        gene = {"variants": [row("C/C"), row("./."), row("C/."), row("T|."), row("T|.", ref=None),
                             row("0/1"), row("AAT", pos=42)],
                "variantsOfInterest": [row("T|.")],
                "sourceDiplotypes": [{"phenotypes": ["Normal Metabolizer"]}]}
        sites = variants.observed_positions(gene)
        self.assertEqual(len(sites), 2)
        self.assertEqual(sites["chr13", 48045719], [("C", "T|.", "rs116855232", True, ("T",))])
        self.assertFalse(sites["chr13", 42][0][3])

    def test_outside_call_alone_is_not_a_variant(self):
        gene = {"sourceDiplotypes": [{"label": "*1/*4"}]}
        self.assertEqual(variants.observed_positions(gene), {})
        reviews = Mock()
        with redirect_stdout(StringIO()), patch("builtins.input", return_value="1"):
            variants.browse_genes(Report(None, None, {"X": gene}, {}), Mock(), reviews)
        reviews.assert_called_once_with()

    def test_band_boundary_and_reference_identity(self):
        bands = {"chr1": [[0, 10, "p1"], [10, 20, "q1"]]}
        self.assertIn("짧은팔", variants.band_label(bands, "chr1", 10))
        self.assertIn("긴팔", variants.band_label(bands, "chr1", 11))
        loc = {"10": [["rs1", "g.10C>T", "p.R139C"]]}
        self.assertEqual(variants.protein_label(loc, 10, "C", ("A",)), variants.MISSING)
        self.assertEqual(variants.protein_label(loc, 10, "G", ("T",)), variants.MISSING)

    def test_cached_data_studies_and_genome_build(self):
        notes, reference = variants.load_reference()
        gene = {"variants": [row("C/T")], "sourceDiplotypes": [
            {"allele1": {"name": "*3"}, "allele2": {"name": "*3"}}]}
        sites = variants.observed_positions(gene)
        def detail(build):
            lines, studies = variants.detail_lines(sites, gene, "NUDT15", build, reference, notes["NUDT15"])
            return "\n".join(lines), "\n".join(studies)
        text, studies = detail("GRCh38.p14")
        self.assertIn("13q14.2", text)
        self.assertIn("p.R139C", text)
        self.assertEqual(text.count("NUDT15 *3 · 한국인"), 1)
        self.assertIn("동아시아", text)
        for build in ("GRCh37", None):
            self.assertNotIn("13q14.2", detail(build)[0])
            self.assertNotIn("p.R139C", detail(build)[0])

    def test_missing_frequency_and_zero_are_distinct(self):
        gene = {"sourceDiplotypes": [{"allele1": {"name": "*3"}}]}
        ref = {"bands": {}, "retrieved": "test", "genes": {"TEST": {"frequencies": {
            "*3": {"east": [0, 42], "studies": [[None, "Korean", 84, None, "11"],
                                                 [0, "Korean", 90, "healthy", "22"]]}}}}}
        lines, studies = variants.detail_lines({}, gene, "TEST", None, ref, None)
        self.assertIn("빈도 제공 1건 / 조회 2건", "\n".join(lines))
        self.assertIn("동아시아 가중평균 0.00%", "\n".join(lines))
        self.assertIn("빈도 미제공", studies[0])
        self.assertIn("0.00%", studies[1])
