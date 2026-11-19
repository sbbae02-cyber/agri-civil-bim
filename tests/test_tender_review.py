from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from scripts.bid_xlsx import parse_xlsx  # noqa: E402
from scripts.tender_review import load_normalized_csv, run  # noqa: E402


FIELDS = [
    "item_code", "quantity", "quantity_unit", "amount", "currency",
    "source_file", "source_sha256", "source_sheet", "source_row",
]


def write_normalized(path: Path, rows: list[dict[str, str]], unit: str = "m", currency: str = "KRW") -> None:
    normalized = []
    for row in rows:
        normalized.append({"quantity_unit": unit, "currency": currency, **row})
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(normalized)


def direct_row(code: str, quantity: str = "1", unit: str = "m", amount: str = "100", currency: str = "KRW") -> dict[str, str]:
    return {
        "item_code": code, "quantity": quantity, "quantity_unit": unit,
        "amount": amount, "currency": currency, "source_file": "synthetic.xlsx",
        "source_sha256": "a" * 64, "source_sheet": "sheet", "source_row": "2",
    }


class TenderReviewWorkcopyTests(unittest.TestCase):
    def test_explicit_xlsx_mapping_decimal_comparison_and_input_label(self) -> None:
        try:
            from openpyxl import Workbook
        except ImportError:
            self.skipTest("openpyxl is not installed")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sources = []
            for name, rows in (("tender.xlsx", [("A", "2.0", "100.00"), ("B", "1", "50")]), ("design.xlsx", [("A", "2.00", "100"), ("B", "3", "50"), ("C", "1", "5")])):
                book = Workbook(); sheet = book.active; sheet.title = "내역"
                sheet.append(["코드", "수량", "금액"])
                for row in rows: sheet.append(row)
                source = root / name; book.save(source); book.close(); sources.append(source)
            mapping = {"item_code": "코드", "quantity": "수량", "amount": "금액"}
            tender_csv, design_csv = root / "tender.csv", root / "design.csv"
            write_normalized(tender_csv, parse_xlsx(sources[0], "내역", 1, mapping))
            write_normalized(design_csv, parse_xlsx(sources[1], "내역", 1, mapping))
            requirements = root / "requirements.json"
            requirements.write_text(json.dumps({"requirements": [
                {"requirement_id": "R-1", "text": "synthetic stated fact", "status": "confirmed"},
                {"requirement_id": "R-2", "text": "synthetic review item", "status": "review_required"},
            ]}), encoding="utf-8")
            output = root / "out"
            manifest = run(tender_csv, design_csv, requirements, output)
            comparison = json.loads((output / "amount-quantity-code-comparison.json").read_text(encoding="utf-8"))
            checklist = json.loads((output / "requirements-checklist.json").read_text(encoding="utf-8"))
            self.assertEqual([row["status"] for row in comparison["rows"]], ["same", "different", "design_only"])
            self.assertEqual([row["requirement_id"] for row in checklist["input_marked_confirmed"]], ["R-1"])
            self.assertEqual([row["requirement_id"] for row in checklist["review_required"]], ["R-2"])
            self.assertTrue(checklist["user_supplied_not_source_verified"])
            self.assertTrue(manifest["user_supplied_not_source_verified"])
            self.assertIn("tender_csv_snapshot_sha256", manifest)

    def test_unit_currency_mismatch_or_missing_is_unverifiable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tender, design = root / "tender.csv", root / "design.csv"
            write_normalized(tender, [direct_row("A", unit="m"), direct_row("B", currency="KRW")])
            write_normalized(design, [direct_row("A", unit="ea"), direct_row("B", currency="")])
            requirements = root / "requirements.json"; requirements.write_text('{"requirements": []}', encoding="utf-8")
            run(tender, design, requirements, root / "out")
            records = json.loads((root / "out" / "amount-quantity-code-comparison.json").read_text(encoding="utf-8"))["rows"]
            self.assertEqual([(record["status"], record["reason"]) for record in records], [
                ("unverifiable_unit_or_currency", "quantity_unit_mismatch"),
                ("unverifiable_unit_or_currency", "currency_missing"),
            ])

    def test_schema_provenance_duplicate_header_and_existing_output_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            duplicate_header = root / "duplicate-header.csv"
            duplicate_header.write_text("item_code,item_code,quantity,quantity_unit,amount,currency,source_file,source_sha256,source_sheet,source_row\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate header"):
                load_normalized_csv(duplicate_header)
            bad_provenance = root / "bad-provenance.csv"
            write_normalized(bad_provenance, [{**direct_row("A"), "source_sha256": "short"}])
            with self.assertRaisesRegex(ValueError, "source_sha256"):
                load_normalized_csv(bad_provenance)
            good = root / "good.csv"; write_normalized(good, [direct_row("A")])
            requirements = root / "requirements.json"; requirements.write_text('{"requirements": []}', encoding="utf-8")
            existing = root / "existing"; existing.mkdir()
            with self.assertRaisesRegex(FileExistsError, "already exists"):
                run(good, good, requirements, existing)


if __name__ == "__main__":
    unittest.main()
