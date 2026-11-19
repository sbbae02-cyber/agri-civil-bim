import tempfile
import unittest
from pathlib import Path

from scripts.bid_xlsx import parse_xlsx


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


if __name__ == "__main__":
    unittest.main()
