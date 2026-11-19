import csv
import hashlib
import tempfile
import unittest
from pathlib import Path

from scripts.bid_xlsx import export_xlsx, parse_xlsx, write_csv_new


class BidXlsxTests(unittest.TestCase):
    def test_explicit_header_map_and_provenance(self):
        try:
            from openpyxl import Workbook
        except ImportError:
            self.skipTest("openpyxl is not installed")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bid.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "내역"
            sheet.append(["품목코드", "금액"])
            sheet.append(["A-1", "1000"])
            workbook.save(path)
            workbook.close()
            rows = parse_xlsx(path, "내역", 1, {"item_code": "품목코드", "amount": "금액"})
            self.assertEqual(rows[0]["item_code"], "A-1")
            self.assertEqual(rows[0]["source_row"], "2")
            self.assertEqual(len(rows[0]["source_sha256"]), 64)
            self.assertEqual(rows[0]["source_sha256"], hashlib.sha256(path.read_bytes()).hexdigest())

    def test_export_refuses_existing_output_and_input_collision(self):
        try:
            from openpyxl import Workbook
        except ImportError:
            self.skipTest("openpyxl is not installed")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "bid.xlsx"
            workbook = Workbook(); sheet = workbook.active; sheet.title = "내역"
            sheet.append(["품목코드"]); sheet.append(["A-1"])
            workbook.save(source); workbook.close()
            existing = root / "existing.csv"; existing.write_text("keep", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                export_xlsx(source, "내역", 1, {"item_code": "품목코드"}, existing)
            self.assertEqual(existing.read_text(encoding="utf-8"), "keep")
            with self.assertRaisesRegex(ValueError, "collide"):
                export_xlsx(source, "내역", 1, {"item_code": "품목코드"}, source)

    def test_failed_write_never_publishes_final_csv(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "result.csv"

            def failing_rows():
                yield {"item_code": "A"}
                raise RuntimeError("synthetic write failure")

            with self.assertRaisesRegex(RuntimeError, "synthetic write failure"):
                write_csv_new(output, ["item_code"], failing_rows())
            self.assertFalse(output.exists())
            self.assertEqual(list(output.parent.glob("*.pending")), [])

    def test_successful_export_has_expected_rows(self):
        try:
            from openpyxl import Workbook
        except ImportError:
            self.skipTest("openpyxl is not installed")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / "bid.xlsx"; output = root / "bid.csv"
            workbook = Workbook(); sheet = workbook.active; sheet.title = "내역"
            sheet.append(["품목코드", "금액"]); sheet.append(["A-1", "1000"])
            workbook.save(source); workbook.close()
            export_xlsx(source, "내역", 1, {"item_code": "품목코드", "amount": "금액"}, output)
            with output.open("r", encoding="utf-8-sig", newline="") as stream:
                reader = csv.DictReader(stream)
                rows = list(reader)
            self.assertEqual(reader.fieldnames, ["item_code", "amount", "source_file", "source_sha256", "source_sheet", "source_row"])
            self.assertEqual(rows[0]["item_code"], "A-1")
            self.assertEqual(rows[0]["source_sha256"], hashlib.sha256(source.read_bytes()).hexdigest())

    def test_reserved_provenance_output_name_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "synthetic.xlsx"
            with self.assertRaisesRegex(ValueError, "reserved provenance"):
                parse_xlsx(source, "내역", 1, {"source_sha256": "품목코드"})


if __name__ == "__main__":
    unittest.main()
