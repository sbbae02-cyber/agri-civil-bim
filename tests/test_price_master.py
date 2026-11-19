import csv
import tempfile
import unittest
from pathlib import Path

from scripts.price_master import FIELDS, merge_price_files


def row(**overrides):
    value = {
        "item_code": "A-1", "item_name": "example", "unit": "m", "unit_price": "1234.50",
        "currency": "KRW", "source_url": "https://example.invalid/official", "source_sha256": "a" * 64,
        "version": "2026", "effective_date": "2026-01-01", "retrieved_date": "2026-11-19", "verified": "true",
    }
    value.update(overrides)
    return value


class PriceMasterTests(unittest.TestCase):
    def write_csv(self, path, rows):
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)

    def test_merge_preserves_source_and_input_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "prices.csv"
            self.write_csv(path, [row()])
            result = merge_price_files([path])
            self.assertEqual(result[0]["unit_price"], "1234.50")
            self.assertEqual(len(result[0]["input_file_sha256"]), 64)

    def test_duplicate_key_is_rejected_even_if_price_differs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "prices.csv"
            self.write_csv(path, [row(), row(unit_price="9999")])
            with self.assertRaisesRegex(ValueError, "duplicate key"):
                merge_price_files([path])

    def test_duplicate_key_across_files_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "first.csv"
            second = Path(directory) / "second.csv"
            self.write_csv(first, [row()])
            self.write_csv(second, [row(unit_price="9999")])
            with self.assertRaisesRegex(ValueError, "duplicate key"):
                merge_price_files([first, second])

    def test_missing_required_value_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "prices.csv"
            self.write_csv(path, [row(unit="")])
            with self.assertRaisesRegex(ValueError, "missing unit"):
                merge_price_files([path])

    def test_non_krw_requires_explicit_upstream_conversion(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "prices.csv"
            self.write_csv(path, [row(currency="USD")])
            with self.assertRaisesRegex(ValueError, "currency must be KRW"):
                merge_price_files([path])


if __name__ == "__main__":
    unittest.main()
