from __future__ import annotations

import csv
import tempfile
import unittest
import zipfile
from pathlib import Path

from openpyxl import Workbook, load_workbook

from scripts.price_master import FIELDS
from scripts.safe_sync_prices import safe_sync, sha256
from scripts.sync_prices import HEADERS, SHEET_NAME


SYNTHETIC_ROW = {
    "item_code": "SYN-001",
    "item_name": "Synthetic item",
    "unit": "m",
    "unit_price": "1000",
    "currency": "KRW",
    "source_url": "https://example.test/synthetic-price",
    "source_sha256": "a" * 64,
    "version": "synthetic-v1",
    "effective_date": "2026-01-01",
    "retrieved_date": "2026-11-19",
    "verified": "true",
}


def make_template(path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = SHEET_NAME
    sheet.append(list(HEADERS.values()))
    sheet.append(["SYNTHETIC-PLACEHOLDER"] + [None] * (len(HEADERS) - 1))
    sheet.protection.sheet = True
    workbook.save(path)


def make_master(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


class SafeSyncPricesTests(unittest.TestCase):
    def test_normal_synthetic_sync_preserves_inputs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            template = root / "template.xlsx"
            source = root / "synthetic.csv"
            output_dir = root / "new-output"
            make_template(template)
            make_master(source, [SYNTHETIC_ROW])
            before = (sha256(template), sha256(source))

            output = safe_sync(template, source, output_dir)

            self.assertEqual(before, (sha256(template), sha256(source)))
            self.assertEqual(output, output_dir / "synced_prices.xlsx")
            workbook = load_workbook(output, data_only=False)
            sheet = workbook[SHEET_NAME]
            columns = {cell.value: cell.column for cell in sheet[1]}
            self.assertEqual(sheet.cell(2, columns["단가코드"]).value, "SYN-001")
            self.assertEqual(sheet.cell(2, columns["단가(원/단위)"]).value, "1000")
            self.assertEqual(sheet.cell(2, columns["공식 출처 URL"]).value, "https://example.test/synthetic-price")
            self.assertTrue(sheet.protection.sheet)

    def test_existing_output_directory_and_file_are_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            template = root / "template.xlsx"
            source = root / "synthetic.csv"
            output_dir = root / "existing-output"
            output_dir.mkdir()
            sentinel = output_dir / "synced_prices.xlsx"
            sentinel.write_bytes(b"do-not-overwrite")
            make_template(template)
            make_master(source, [SYNTHETIC_ROW])
            before = (sha256(template), sha256(source))

            with self.assertRaises(FileExistsError):
                safe_sync(template, source, output_dir)

            self.assertEqual(sentinel.read_bytes(), b"do-not-overwrite")
            self.assertEqual(before, (sha256(template), sha256(source)))

    def test_empty_master_is_rejected_before_output_directory_creation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            template = root / "template.xlsx"
            source = root / "empty.csv"
            output_dir = root / "must-not-exist"
            make_template(template)
            make_master(source, [])

            with self.assertRaisesRegex(ValueError, "at least one verified row"):
                safe_sync(template, source, output_dir)

            self.assertFalse(output_dir.exists())

    def test_drawing_or_media_parts_are_rejected_before_output_creation(self):
        for risky_name in ("xl/drawings/drawing1.xml", "xl/media/image1.png", "xl/drawings/vmlDrawing1.vml"):
            with self.subTest(risky_name=risky_name), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                template = root / "risky.xlsx"
                source = root / "synthetic.csv"
                output_dir = root / "must-not-exist"
                make_template(template)
                with zipfile.ZipFile(template, "a") as package:
                    package.writestr(risky_name, b"synthetic-risk-marker")
                make_master(source, [SYNTHETIC_ROW])

                with self.assertRaisesRegex(ValueError, "preservation-risk"):
                    safe_sync(template, source, output_dir)

                self.assertFalse(output_dir.exists())

    def test_only_xlsx_template_and_plain_xlsx_output_name_are_supported(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "synthetic.csv"
            make_master(source, [SYNTHETIC_ROW])
            bad_template = root / "template.xlsm"
            bad_template.write_bytes(b"not-used")
            with self.assertRaisesRegex(ValueError, "must be an .xlsx"):
                safe_sync(bad_template, source, root / "output")

            template = root / "template.xlsx"
            make_template(template)
            with self.assertRaisesRegex(ValueError, "plain .xlsx filename"):
                safe_sync(template, source, root / "other-output", "../escape.xlsx")


if __name__ == "__main__":
    unittest.main()
