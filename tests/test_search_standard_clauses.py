"""Synthetic metadata tests for standard discovery and certified-current separation."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts import search_standard_clauses as clauses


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
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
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
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "records.json"
            output = root / "new.json"
            source.write_text(json.dumps({"records": records()}), encoding="utf-8")
            result = clauses.run(source, "channel", "candidate", output)
            saved = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(result["match_count"], 4)
        self.assertEqual(saved["mode"], "candidate")


if __name__ == "__main__":
    unittest.main()
