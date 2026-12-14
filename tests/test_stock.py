import csv
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from ulysse.stock import StockFormatError, summarize


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples" / "stock-fictif.csv"
OPTIONS = ("-m", "ulysse", "summarize-stock", str(DEMO))


class StockSummaryTests(unittest.TestCase):
    def cli(self, *args):
        return subprocess.run(
            [sys.executable, *args], cwd=ROOT, capture_output=True, text=True, check=False,
        )

    def test_commune_counts_only_fully_disseminated_records(self):
        fields, rows = summarize(DEMO, {"74281"}, set(), False)
        self.assertEqual(fields, ("commune_insee", "actifs", "fermes"))
        self.assertEqual(rows, [{"commune_insee": "74281", "actifs": 1, "fermes": 1}])

    def test_nomenclatures_are_counted_separately_and_missing_codes_are_blank(self):
        _, rows = summarize(DEMO, set(), {"74"}, True)
        evian = [row for row in rows if row["commune_insee"] == "74119"]
        self.assertEqual([row["nomenclature"] for row in evian], ["NAF2025", "NAFRev2"])
        self.assertTrue(all(row["code_activite"] == "56.10A" for row in evian))
        annecy = next(row for row in rows if row["commune_insee"] == "74010")
        self.assertEqual((annecy["nomenclature"], annecy["code_activite"]), ("", ""))

    def test_corsican_and_overseas_departments(self):
        _, rows = summarize(DEMO, set(), {"2A", "971"}, False)
        self.assertEqual([row["commune_insee"] for row in rows], ["2A004", "97105"])
        self.assertEqual([row["actifs"] for row in rows], [0, 1])

    def test_zip_reader_accepts_utf8_bom_and_semicolon(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "stock.zip"
            with zipfile.ZipFile(archive, "w") as data:
                contents = DEMO.read_text(encoding="utf-8").replace(",", ";")
                data.writestr("nested/StockEtablissement.csv", contents.encode("utf-8-sig"))
            self.assertEqual(summarize(archive, set(), {"74"}, True),
                             summarize(DEMO, set(), {"74"}, True))

    def test_zip_with_two_csv_files_fails_explicitly(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "stock.zip"
            with zipfile.ZipFile(archive, "w") as data:
                data.writestr("a.csv", "")
                data.writestr("b.csv", "")
            with self.assertRaisesRegex(StockFormatError, "exactly one"):
                summarize(archive, set(), {"74"}, True)

    def test_required_column_and_row_width_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            stock = Path(directory) / "stock.csv"
            stock.write_text("codeCommuneEtablissement,statutDiffusionEtablissement\n", encoding="utf-8")
            with self.assertRaisesRegex(StockFormatError, "expected StockEtablissement"):
                summarize(stock, {"74281"}, set(), False)
            stock.write_text(
                "codeCommuneEtablissement,statutDiffusionEtablissement,"
                "etatAdministratifEtablissement\n74281,O\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(StockFormatError, "line 2"):
                summarize(stock, {"74281"}, set(), False)

    def test_json_is_stable_and_does_not_export_record_identifiers(self):
        args = (*OPTIONS, "--commune", "74281", "--format", "json")
        first = self.cli(*args)
        second = self.cli(*args)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual(json.loads(first.stdout), [
            {"commune_insee": "74281", "actifs": 1, "fermes": 1},
        ])
        self.assertNotIn("00000000000001", first.stdout)

    def test_csv_for_an_empty_scope_still_has_header(self):
        result = self.cli(*OPTIONS, "--commune", "01001")
        self.assertEqual(result.returncode, 0, result.stderr)
        csv_rows = list(csv.reader(io.StringIO(result.stdout)))
        self.assertEqual(csv_rows, [["commune_insee", "actifs", "fermes"]])

    def test_help_requires_no_legacy_dependencies_and_rejects_mixed_scope(self):
        help_result = self.cli("-m", "ulysse", "--help")
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("load_updates", help_result.stdout)
        self.assertIn("summarize-stock", help_result.stdout)
        invalid = self.cli(*OPTIONS, "--commune", "74281", "--department", "74")
        self.assertEqual(invalid.returncode, 2)
        self.assertIn("not allowed with argument", invalid.stderr)
        self.assertEqual(self.cli(*OPTIONS, "--department", "bad").returncode, 2)


if __name__ == "__main__":
    unittest.main()
