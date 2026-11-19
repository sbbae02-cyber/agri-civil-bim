from __future__ import annotations

import csv
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))
from scripts import project_price_master as module, safe_sync_prices, sync_prices  # noqa: E402


def csv_bytes(rows: list[dict[str, str]]) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=module.SOURCE_FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return ("\ufeff" + stream.getvalue()).encode("utf-8")


def source_row(number: str = "2", *, code: str = "SYN-01", unit: str = "m3") -> dict[str, str]:
    return {
        "최신발표일자": "2025-08-04", "세부공종코드": code, "품명": "합성 공종",
        "규격": "합성 규격", "단위": unit, "재료비": "1", "노무비": "2", "경비": "3",
        "합계": "6", "적용조건": "합성 조건", "source_row_number": number,
        "dataset_type": "standard_market_price", "source_url": "https://example.test/public.csv",
        "source_version": "unapproved-source-version", "source_sha256": "A" * 64,
        "retrieved_date": "2026-11-19", "source_encoding": "utf-8-sig", "verified": "false",
        "eligibility": "unverified_source_detail", "quarantine_reasons": "",
    }


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def write_source(self, rows: list[dict[str, str]]) -> tuple[Path, str]:
        raw = csv_bytes(rows)
        path = self.root / "source-detail.csv"
        path.write_bytes(raw)
        return path, hashlib.sha256(raw).hexdigest().upper()

    def write_approval(self, value: dict[str, object]) -> Path:
        path = self.root / f"approval-{len(list(self.root.glob('approval-*')))}.json"
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return path

    def candidate(self, sha: str) -> dict[str, object]:
        return {"mode": "candidate", "expected_source_detail_sha256": sha,
                "selected_edition_id": "HUMAN-SELECTED-CANDIDATE"}

    def approved(self, sha: str, rows: list[str] | None = None) -> dict[str, object]:
        return {
            "mode": "approved", "expected_source_detail_sha256": sha,
            "selected_edition_id": "HUMAN-SELECTED-EDITION", "effective_date": "2026-01-01",
            "approved_source_rows": rows or ["2"], "approved_by": "synthetic-reviewer",
            "approved_at": "2026-11-19T09:00:00+09:00",
            "currency": "KRW",
            "confirmation_token": module.CONFIRMATION,
        }

    def test_candidate_preserves_sidecar_and_is_blocked_from_calculation(self):
        source, sha = self.write_source([source_row()])
        out = self.root / "candidate"
        result = module.project(source, self.write_approval(self.candidate(sha)), out)
        self.assertFalse(result["calculation_consumable"])
        with self.assertRaises(ValueError):
            sync_prices.read_verified_rows(out / "candidate-projection.csv")
        with (out / "source-detail-sidecar.csv").open(encoding="utf-8-sig", newline="") as f:
            preserved = next(csv.DictReader(f))
        for field in module.SOURCE_FIELDS:
            self.assertIn(field, preserved)
        self.assertEqual("", preserved["selected_effective_date"])
        manifest = json.loads((out / "projection-manifest.json").read_text(encoding="utf-8"))
        snapshot = (out / "approval-snapshot.json").read_bytes()
        self.assertEqual(hashlib.sha256(snapshot).hexdigest().upper(), manifest["approval_record_sha256"])

    def test_approved_projection_connects_to_safe_sync_contract(self):
        source, sha = self.write_source([source_row()])
        out = self.root / "approved"
        module.project(source, self.write_approval(self.approved(sha)), out)
        master = out / "price-master.csv"
        self.assertEqual(1, len(sync_prices.read_verified_rows(master)))

        template = self.root / "template.xlsx"
        wb = Workbook()
        ws = wb.active
        ws.title = sync_prices.SHEET_NAME
        ws.append(list(sync_prices.HEADERS.values()))
        ws.append(["reserved-capacity"] * len(sync_prices.HEADERS))
        wb.save(template)
        synced = safe_sync_prices.safe_sync(template, master, self.root / "synced")
        check = load_workbook(synced, read_only=True)
        try:
            self.assertEqual("SYN-01", check[sync_prices.SHEET_NAME].cell(2, 1).value)
        finally:
            check.close()

    def test_missing_unit_cannot_be_approved(self):
        source, sha = self.write_source([source_row(unit="")])
        with self.assertRaisesRegex(ValueError, "blank item code, name, or unit"):
            module.project(source, self.write_approval(self.approved(sha)), self.root / "out")

    def test_duplicate_code_unit_cannot_be_selected(self):
        source, sha = self.write_source([source_row("2"), source_row("3")])
        with self.assertRaisesRegex(ValueError, "duplicate item_code/unit"):
            module.project(source, self.write_approval(self.approved(sha, ["2", "3"])), self.root / "out")

    def test_unknown_effective_date_cannot_be_approved(self):
        source, sha = self.write_source([source_row()])
        approval = self.approved(sha)
        approval.pop("effective_date")
        with self.assertRaisesRegex(ValueError, "effective_date"):
            module.project(source, self.write_approval(approval), self.root / "out")

    def test_malformed_comma_price_is_rejected(self):
        row = source_row()
        row.update({"재료비": "1,2", "노무비": "0", "경비": "0", "합계": "12"})
        source, sha = self.write_source([row])
        with self.assertRaisesRegex(ValueError, "three-digit comma grouping"):
            module.project(source, self.write_approval(self.approved(sha)), self.root / "out")

    def test_mixed_source_identity_is_rejected(self):
        first, second = source_row("2"), source_row("3", code="SYN-02")
        second["source_version"] = "different-source-version"
        source, sha = self.write_source([first, second])
        with self.assertRaisesRegex(ValueError, "mixes source"):
            module.project(source, self.write_approval(self.approved(sha, ["2", "3"])), self.root / "out")

    def test_source_publication_date_is_not_used_as_effective_date(self):
        source, sha = self.write_source([source_row()])
        approval = self.candidate(sha)
        approval["effective_date"] = "2025-08-04"
        with self.assertRaisesRegex(ValueError, "must not claim"):
            module.project(source, self.write_approval(approval), self.root / "out")

    def test_unselected_sidecar_row_has_no_effective_date(self):
        source, sha = self.write_source([source_row("2"), source_row("3", code="SYN-02")])
        out = self.root / "out"
        module.project(source, self.write_approval(self.approved(sha, ["2"])), out)
        with (out / "source-detail-sidecar.csv").open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual("2026-01-01", rows[0]["selected_effective_date"])
        self.assertEqual("", rows[1]["selected_effective_date"])

    def test_extra_source_column_is_rejected(self):
        source, sha = self.write_source([source_row()])
        with source.open("a", encoding="utf-8") as stream:
            stream.write(",unexpected")
        changed = hashlib.sha256(source.read_bytes()).hexdigest().upper()
        with self.assertRaisesRegex(ValueError, "extra or missing columns"):
            module.project(source, self.write_approval(self.candidate(changed)), self.root / "out")

    def test_existing_output_is_rejected_before_reading(self):
        source, sha = self.write_source([source_row()])
        out = self.root / "out"
        out.mkdir()
        marker = out / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            module.project(source, self.write_approval(self.candidate(sha)), out)
        self.assertEqual("keep", marker.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
