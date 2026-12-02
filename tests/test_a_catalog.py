import base64
from contextlib import redirect_stderr
import csv
from io import BytesIO, StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import pharmcat_reader as reader


def upstream_example():
    names = ["Ascorbic acid (vitamin C), plain", "A / B"]
    names.extend(f"Drug {i}" for i in range(195))
    body = "\n".join(f"| {name} | x |" for name in names)
    return (
        "## Genes\n| Gene | CPIC |\n| :-- | :-- |\n| NOT_A_DRUG | x |\n"
        "## Drugs\n\n| Drug | CPIC |\n| :--- | :---: |\n" + body + "\n\n## Next\n"
    )


def api_response(markdown):
    content = base64.encodebytes(markdown.encode()).decode()
    return BytesIO(json.dumps({"encoding": "base64", "content": content}).encode())


class CatalogTests(unittest.TestCase):
    def test_distributed_catalog(self):
        path = Path(__file__).resolve().parents[1] / "data" / "drug_catalog.csv"
        with path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 197)
        names = {row["drug_key"]: row["pharmcat_name"] for row in rows}
        self.assertEqual(len(names), 197)
        self.assertTrue(all(key == " ".join(name.split()).casefold() for key, name in names.items()))
        self.assertEqual(names["ascorbic acid (vitamin c), plain"], "Ascorbic acid (vitamin C), plain")
        self.assertIn("acetaminophen / caffeine / dihydrocodeine", names)
        self.assertIn("clopidogrel", names)

    def test_retry_and_csv_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            limited = HTTPError(reader.CATALOG_URL, 429, "Too many requests", {}, None)
            with patch.object(reader, "urlopen", side_effect=[limited, api_response(upstream_example())]) as fetch:
                with patch.object(reader.time, "sleep") as sleep:
                    output = reader.refresh_catalog(Path(tmp))
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(fetch.call_args.args[0].full_url, reader.CATALOG_URL)
            sleep.assert_called_once()
            with output.open(encoding="utf-8", newline="") as handle:
                records = list(csv.reader(handle))
            self.assertEqual(records[0], ["drug_key", "pharmcat_name"])
            self.assertEqual(records[1], ["ascorbic acid (vitamin c), plain", "Ascorbic acid (vitamin C), plain"])
            self.assertEqual(records[2], ["a / b", "A / B"])
            self.assertEqual(len(records), 198)

    def test_no_partial_catalog_and_verified_offline_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with patch.object(reader, "fetch_catalog_markdown", return_value=upstream_example()):
                output = reader.refresh_catalog(folder)
            previous = output.read_bytes()
            bad = upstream_example().replace("| Drug 1 |", "| DRUG 0 |")
            diagnostics = StringIO()
            with patch.object(reader, "fetch_catalog_markdown", return_value=bad), redirect_stderr(diagnostics):
                self.assertEqual(reader.refresh_catalog(folder), output)
            self.assertEqual(output.read_bytes(), previous)
            self.assertIn(reader.CATALOG_URL, diagnostics.getvalue())
            self.assertIn("이전 성공본", diagnostics.getvalue())

            output.write_bytes(b"corrupted")
            with patch.object(reader, "fetch_catalog_markdown", side_effect=URLError("offline")):
                with self.assertRaisesRegex(ValueError, "이전 API 조회 기록"):
                    reader.refresh_catalog(folder)
            self.assertEqual(output.read_bytes(), b"corrupted")

    def test_failed_first_download_leaves_no_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with patch.object(reader, "urlopen", return_value=BytesIO(b'{"message":"Not Found"}')):
                with self.assertRaisesRegex(ValueError, "GitHub"):
                    reader.refresh_catalog(folder)
            self.assertFalse((folder / "drug_catalog.csv").exists())

    def test_offline_fresh_checkout_accepts_only_the_bundled_catalog(self):
        bundled = Path(__file__).resolve().parents[1] / "data" / "drug_catalog.csv"
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            output = folder / "drug_catalog.csv"
            output.write_bytes(bundled.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
            with patch.object(reader, "fetch_catalog_markdown", side_effect=URLError("offline")):
                diagnostics = StringIO()
                with redirect_stderr(diagnostics):
                    self.assertEqual(reader.refresh_catalog(folder), output)
                self.assertIn(reader.SHIPPED_CATALOG_DATE, diagnostics.getvalue())
                self.assertIn(reader.CATALOG_URL, diagnostics.getvalue())
                output.write_bytes(output.read_bytes() + b"extra,line\n")
                with self.assertRaises(ValueError):
                    reader.refresh_catalog(folder)


if __name__ == "__main__":
    unittest.main()
