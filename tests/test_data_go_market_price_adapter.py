import csv
import hashlib
import io
import tempfile
import unittest
from pathlib import Path

from scripts.data_go_market_price_adapter import (
    CONFIRMATION,
    DATASET_TYPE,
    SOURCE_FIELDS,
    SourceMetadata,
    adapt_file,
    adapt_rows,
    export_unverified_source_detail,
    inspect_source,
)


def source_bytes(rows=None, encoding="utf-8-sig"):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=SOURCE_FIELDS)
    writer.writeheader()
    writer.writerows(
        rows
        or [
            {
                "최신발표일자": "2025-11-05",
                "세부공종코드": "SYN-001",
                "품명": "합성 공종",
                "규격": "합성 규격",
                "단위": "m",
                "재료비": "1,000.00",
                "노무비": "200.00",
                "경비": "30.00",
                "합계": "1,230.00",
                "적용조건": "합성 테스트 전용",
            }
        ]
    )
    return stream.getvalue().encode(encoding)


def metadata(raw, **overrides):
    values = dict(
        source_url="https://example.test/synthetic-market-price.csv",
        source_version="synthetic-v1",
        expected_sha256=hashlib.sha256(raw).hexdigest(),
        retrieved_date="2026-11-19",
        dataset_type=DATASET_TYPE,
        human_verifier="synthetic-test-reviewer",
        human_verified_at="2026-11-19T12:00:00+09:00",
        human_confirmation=CONFIRMATION,
    )
    values.update(overrides)
    return SourceMetadata(**values)


class DataGoMarketPriceAdapterTests(unittest.TestCase):
    def test_preserves_components_hash_row_and_explicit_review(self):
        raw = source_bytes()
        rows, encoding = adapt_rows(raw, metadata(raw))
        self.assertEqual(encoding, "utf-8-sig")
        self.assertEqual(rows[0]["dataset_type"], "standard_market_price")
        self.assertEqual(rows[0]["source_row_number"], "2")
        self.assertEqual(rows[0]["material_cost"], "1000.00")
        self.assertEqual(rows[0]["total_cost"], "1230.00")
        self.assertEqual(rows[0]["source_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(rows[0]["verification_method"], "explicit_human_confirmation")

    def test_missing_or_wrong_header_is_rejected(self):
        raw = "최신발표일자,세부공종코드\n2025-11-05,SYN-001\n".encode("utf-8")
        with self.assertRaisesRegex(ValueError, "10-column schema"):
            adapt_rows(raw, metadata(raw))

    def test_malformed_row_with_extra_column_is_rejected(self):
        raw = source_bytes().replace(
            "합성 테스트 전용\r\n".encode("utf-8"),
            "합성 테스트 전용,unexpected\r\n".encode("utf-8"),
        )
        with self.assertRaisesRegex(ValueError, "extra columns"):
            adapt_rows(raw, metadata(raw))

    def test_duplicate_code_is_rejected(self):
        base = {
            "최신발표일자": "2025-11-05", "세부공종코드": "SYN-001", "품명": "합성",
            "규격": "", "단위": "m", "재료비": "1", "노무비": "2", "경비": "3",
            "합계": "6", "적용조건": "",
        }
        raw = source_bytes([base, dict(base, 품명="다른 합성")])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            adapt_rows(raw, metadata(raw))

    def test_missing_exact_unit_and_nonfinite_amount_are_rejected(self):
        raw = source_bytes([{
            "최신발표일자": "2025-11-05", "세부공종코드": "SYN-001", "품명": "합성",
            "규격": "", "단위": "", "재료비": "1", "노무비": "2", "경비": "3",
            "합계": "6", "적용조건": "",
        }])
        with self.assertRaisesRegex(ValueError, "missing 단위"):
            adapt_rows(raw, metadata(raw))
        raw = raw.replace(b",,1,", b",m,NaN,")
        with self.assertRaisesRegex(ValueError, "finite"):
            adapt_rows(raw, metadata(raw))

    def test_malformed_grouping_and_inconsistent_total_are_rejected(self):
        raw = source_bytes().replace(b"1,000.00", b"1,2")
        with self.assertRaisesRegex(ValueError, "grouping"):
            adapt_rows(raw, metadata(raw))
        raw = source_bytes().replace(b"1,230.00", b"9,999.00")
        with self.assertRaisesRegex(ValueError, "component sum differs"):
            adapt_rows(raw, metadata(raw))

    def test_inspection_quarantines_without_emitting_values_or_verification(self):
        raw = source_bytes([{
            "최신발표일자": "2025-11-05", "세부공종코드": "SYN-001", "품명": "합성",
            "규격": "", "단위": "", "재료비": "1", "노무비": "2", "경비": "3",
            "합계": "6", "적용조건": "",
        }])
        result = inspect_source(raw)
        self.assertEqual(result.row_count, 1)
        self.assertEqual(result.valid_row_count, 0)
        self.assertEqual(result.issues[0].source_row_number, 2)
        self.assertIn("missing 단위", result.issues[0].reason)
        self.assertNotIn("verification", result.issues[0].reason)

    def test_inspection_quarantines_inconsistent_total_without_values(self):
        raw = source_bytes().replace(b"1,230.00", b"9,999.00")
        result = inspect_source(raw)
        self.assertEqual(result.valid_row_count, 0)
        self.assertIn("component sum differs", result.issues[0].reason)
        self.assertNotIn("9999", result.issues[0].reason)

    def test_cp949_is_accepted_but_unknown_encoding_is_rejected(self):
        raw = source_bytes(encoding="cp949")
        rows, encoding = adapt_rows(raw, metadata(raw))
        self.assertEqual(encoding, "cp949")
        self.assertEqual(rows[0]["item_name"], "합성 공종")
        invalid = b"\xff\xfe\x00\x81"
        with self.assertRaisesRegex(ValueError, "encoding"):
            adapt_rows(invalid, metadata(invalid))

    def test_hash_human_confirmation_and_quantity_norm_guard(self):
        raw = source_bytes()
        with self.assertRaisesRegex(ValueError, "does not match"):
            adapt_rows(raw, metadata(raw, expected_sha256="0" * 64))
        with self.assertRaisesRegex(ValueError, "explicit human"):
            adapt_rows(raw, metadata(raw, human_confirmation=""))
        with self.assertRaisesRegex(ValueError, "quantity norms"):
            adapt_rows(raw, metadata(raw, dataset_type="quantity_norm"))

    def test_existing_output_is_never_overwritten(self):
        raw = source_bytes()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.csv"
            output = root / "normalized.csv"
            source.write_bytes(raw)
            output.write_text("keep", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                adapt_file(source, output, metadata(raw))
            self.assertEqual(output.read_text(encoding="utf-8"), "keep")

    def test_new_output_roundtrip_has_exact_schema(self):
        raw = source_bytes()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.csv"
            output = root / "new" / "normalized.csv"
            source.write_bytes(raw)
            self.assertEqual(adapt_file(source, output, metadata(raw)), 1)
            with output.open("r", encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["item_code"], "SYN-001")
            self.assertEqual(rows[0]["source_version"], "synthetic-v1")

    def test_unverified_detail_preserves_raw_fields_and_quarantines(self):
        source_rows = [{
            "최신발표일자": "2025-11-05", "세부공종코드": "SYN-001", "품명": " 합성",
            "규격": "원문, 규격", "단위": "m ", "재료비": "1,000.00", "노무비": "200.00",
            "경비": "30.00", "합계": "1,230.00", "적용조건": "원문 그대로",
        }]
        raw = source_bytes(source_rows, encoding="cp949")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.csv"
            output_dir = root / "new-export"
            source.write_bytes(raw)
            manifest = export_unverified_source_detail(
                source, output_dir,
                source_url="https://example.test/synthetic-market-price.csv",
                source_version="synthetic-v1-not-current",
                expected_sha256=hashlib.sha256(raw).hexdigest(),
                retrieved_date="2026-11-19",
            )
            self.assertFalse(manifest["verified"])
            self.assertFalse(manifest["approved_master_created"])
            self.assertEqual(manifest["row_count"], 1)
            self.assertEqual(manifest["quarantined_row_count"], 1)
            with (output_dir / "source-detail.csv").open("r", encoding="utf-8-sig", newline="") as stream:
                detail = next(csv.DictReader(stream))
            self.assertEqual(detail["품명"], " 합성")
            self.assertEqual(detail["규격"], "원문, 규격")
            self.assertEqual(detail["단위"], "m ")
            self.assertEqual(detail["verified"], "false")
            self.assertEqual(detail["eligibility"], "quarantined")
            self.assertTrue((output_dir / "quarantine.csv").exists())
            self.assertTrue((output_dir / "quarantine.json").exists())
            with self.assertRaises(FileExistsError):
                export_unverified_source_detail(
                    source, output_dir,
                    source_url="https://example.test/synthetic-market-price.csv",
                    source_version="synthetic-v1-not-current",
                    expected_sha256=hashlib.sha256(raw).hexdigest(),
                    retrieved_date="2026-11-19",
                )


if __name__ == "__main__":
    unittest.main()
