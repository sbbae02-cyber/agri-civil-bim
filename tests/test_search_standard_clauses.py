"""Synthetic metadata tests for standard discovery and certified-current separation."""
from __future__ import annotations

import json
import hashlib
import os
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path

from scripts import search_standard_clauses as clauses


def preserved_fixture_dir() -> Path:
    base = Path(os.environ.get("AGRI_TEST_ARTIFACT_ROOT", tempfile.gettempdir())) / "standard-clause-search"
    path = base / uuid.uuid4().hex
    path.mkdir(parents=True, exist_ok=False)
    return path


def write_sqlite(path: Path, columns: str, values: tuple) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute(f"CREATE TABLE candidates({columns})")
        placeholders = ",".join("?" for _ in values)
        connection.execute(f"INSERT INTO candidates VALUES({placeholders})", values)
        connection.commit()
    finally:
        connection.close()


def records() -> list[dict]:
    return [
        {
            "code": "KDS-TEST-01", "version": "synthetic", "title": "Channel clause", "clause_id": "1.1",
            "abolished": False, "current": True, "verified": True, "certified": True,
            "source": "https://example.invalid/source", "provenance": "synthetic-audit-001",
        },
        {
            "code": "KDS-TEST-02", "title": "Channel candidate", "abolished": False,
            "current": True, "verified": True, "certified": True, "source": "", "provenance": "",
        },
        {
            "code": "KDS674550", "title": "Channel abolished code", "abolished": True,
            "current": True, "verified": True, "certified": True, "source": "synthetic", "provenance": "synthetic",
        },
        {"code": "KDS-TEST-03", "title": "Channel unknown metadata", "abolished": False},
    ]


class StandardClauseSearchTests(unittest.TestCase):
    def test_candidate_search_keeps_unverified_and_abolished_candidates_labeled(self) -> None:
        result = clauses.search({"records": records()}, "channel", "candidate")
        self.assertEqual(result["match_count"], 4)
        self.assertEqual(result["status"], "candidate_only_not_current_certification")
        self.assertIn("KDS674550", [row["code"] for row in result["results"]])

    def test_certified_current_requires_all_explicit_metadata_and_excludes_prohibited_code(self) -> None:
        result = clauses.search(records(), "channel", "certified-current")
        self.assertEqual([row["code"] for row in result["results"]], ["KDS-TEST-01"])
        self.assertIn("KDS674550", result["prohibited_certified_codes"])

    def test_prohibited_code_is_normalized_and_empty_provenance_object_is_not_meaningful(self) -> None:
        candidates = records()
        candidates[2]["code"] = "kds 67-45-50"
        candidates[2]["abolished"] = False
        candidates[3].update({
            "current": True, "verified": True, "certified": True,
            "source": {"url": "https://example.invalid/source"}, "provenance": {"x": None},
        })
        result = clauses.search(candidates, "channel", "certified-current")
        self.assertEqual([row["code"] for row in result["results"]], ["KDS-TEST-01"])
        self.assertEqual(result["status"], "claimed_metadata_gate_not_source_certification")

    def test_typed_source_and_provenance_require_meaningful_fields(self) -> None:
        candidate = records()[3]
        candidate.update({
            "current": True, "verified": True, "certified": True,
            "source": {"url": "https://example.invalid/source"},
            "provenance": {"manifest_id": "synthetic-001", "sha256": "a" * 64},
        })
        result = clauses.search([candidate], "channel", "certified-current")
        self.assertEqual(result["match_count"], 1)

    def test_empty_input_and_query_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            clauses.search({"records": []}, "channel", "candidate")
        with self.assertRaises(ValueError):
            clauses.search(records(), "   ", "candidate")

    def test_run_refuses_same_or_existing_output(self) -> None:
        root = preserved_fixture_dir()
        source = root / "records.json"
        source.write_text(json.dumps({"records": records()}), encoding="utf-8")
        with self.assertRaises(ValueError):
            clauses.run(source, "channel", "candidate", source)
        output = root / "existing.json"
        output.write_text("keep", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            clauses.run(source, "channel", "candidate", output)
        self.assertEqual(output.read_text(encoding="utf-8"), "keep")

    def test_run_writes_new_candidate_output_only(self) -> None:
        root = preserved_fixture_dir()
        source = root / "records.json"
        output = root / "new.json"
        source.write_text(json.dumps({"records": records()}), encoding="utf-8")
        result = clauses.run(source, "channel", "candidate", output)
        saved = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(result["match_count"], 4)
        self.assertEqual(saved["mode"], "candidate")

    def test_sqlite_legacy_schema_is_read_only_and_maps_candidate_fields(self) -> None:
        root = preserved_fixture_dir()
        database = root / "legacy.sqlite"
        columns = "code TEXT, version TEXT, clause TEXT, title TEXT, number TEXT, unit TEXT, line INTEGER, source_sha256 TEXT, source_url TEXT, certified INTEGER"
        values = ("KDS TEST 01", "synthetic", "1.2", "Channel candidate", "12", "m", 8, "a" * 64, "https://example.invalid/source", 1)
        write_sqlite(database, columns, values)
        before = hashlib.sha256(database.read_bytes()).hexdigest()
        output = root / "candidate.json"

        result = clauses.run(database, "channel", "candidate", output, "sqlite", 1, "kds-test-01")

        self.assertEqual(result["match_count"], 1)
        self.assertEqual(result["returned_count"], 1)
        self.assertEqual(result["results"][0]["clause_id"], "1.2")
        self.assertEqual(result["results"][0]["number"], "12")
        self.assertEqual(result["results"][0]["unit"], "m")
        self.assertEqual(result["results"][0]["version_status"], "unverified")
        self.assertEqual(result["results"][0]["file_hash_status"], "unverified")
        self.assertEqual(hashlib.sha256(database.read_bytes()).hexdigest(), before)
        self.assertFalse(Path(str(database) + "-wal").exists())
        self.assertFalse(Path(str(database) + "-shm").exists())

    def test_sqlite_missing_currentness_metadata_cannot_be_certified_current(self) -> None:
        root = preserved_fixture_dir()
        database = root / "legacy-certified-flag.sqlite"
        columns = "code TEXT, version TEXT, clause TEXT, title TEXT, number TEXT, unit TEXT, line INTEGER, source_sha256 TEXT, source_url TEXT, certified INTEGER"
        values = ("KDS TEST 01", "synthetic", "1.2", "Channel candidate", "", "", 8, "b" * 64, "https://example.invalid/source", 1)
        write_sqlite(database, columns, values)

        result = clauses.search_sqlite(database, "channel", "certified-current", limit=10)

        self.assertEqual(result["match_count"], 0)
        self.assertEqual(result["returned_count"], 0)

    def test_sqlite_current_eighteen_column_schema_preserves_unverified_statuses(self) -> None:
        root = preserved_fixture_dir()
        database = root / "current.sqlite"
        columns = (
            "code TEXT, version TEXT, version_status TEXT, notice_date TEXT, notice_date_status TEXT, "
            "revision_date_kst TEXT, revision_date_kst_status TEXT, effective_date_kst TEXT, effective_date_kst_status TEXT, "
            "clause TEXT, title TEXT, number TEXT, unit TEXT, line INTEGER, source_sha256 TEXT, source_url TEXT, "
            "file_hash_status TEXT, certified INTEGER"
        )
        values = (
            "KDS TEST 02", "synthetic", "unverified", "", "unverified", "", "unverified", "", "unverified",
            "2.1", "Drainage channel", "20", "년", 11, "c" * 64, "https://example.invalid/source", "verified", 0,
        )
        write_sqlite(database, columns, values)

        result = clauses.search_sqlite(database, "drainage", "candidate", limit=5)

        self.assertEqual(result["match_count"], 1)
        self.assertEqual(result["results"][0]["version_status"], "unverified")
        self.assertEqual(result["results"][0]["file_hash_status"], "verified")
        self.assertNotIn("current", result["results"][0])
        self.assertNotIn("verified", result["results"][0])

    def test_sqlite_rejects_stale_schema_missing_required_provenance_column(self) -> None:
        root = preserved_fixture_dir()
        database = root / "stale.sqlite"
        columns = "code TEXT, version TEXT, clause TEXT, title TEXT, number TEXT, unit TEXT, line INTEGER, source_sha256 TEXT, certified INTEGER"
        values = ("KDS TEST 03", "synthetic", "3.1", "Missing URL", "", "", 1, "d" * 64, 0)
        write_sqlite(database, columns, values)

        with self.assertRaisesRegex(ValueError, "source_url"):
            clauses.search_sqlite(database, "missing", "candidate", limit=5)

    def test_sqlite_ignores_unexpected_columns_and_uses_unicode_casefold(self) -> None:
        root = preserved_fixture_dir()
        database = root / "unexpected-column.sqlite"
        columns = "code TEXT, version TEXT, clause TEXT, title TEXT, number TEXT, unit TEXT, line INTEGER, source_sha256 TEXT, source_url TEXT, certified INTEGER, unexpected TEXT"
        values = ("KDS TEST 04", "synthetic", "4.1", "Straße candidate", "", "", 2, "e" * 64, "https://example.invalid/source", 0, "ignored")
        write_sqlite(database, columns, values)

        result = clauses.search_sqlite(database, "STRASSE", "candidate", limit=5)

        self.assertEqual(result["match_count"], 1)
        self.assertNotIn("unexpected", result["results"][0])


if __name__ == "__main__":
    unittest.main()
