from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import review_workflow
from scripts.review_workflow import run


def source(verified: bool = True) -> dict[str, object]:
    return {
        "title": "합성 기준",
        "url": "urn:local:synthetic-rule",
        "version": "synthetic-v1",
        "clause": "SYN-1",
        "verified": verified,
    }


def request(design: str, criterion: str, verified: bool = True) -> dict[str, object]:
    return {
        "design": {"value": design, "unit": "m3"},
        "criterion": {
            "value": criterion,
            "unit": "m3",
            "source": source(verified),
        },
        "search_metadata": {
            "query": "합성 검색",
            "value": "999999",
            "unit": "search-unit-must-not-be-used",
        },
    }


class ReviewWorkflowTests(unittest.TestCase):
    def write_request(self, root: Path, document: object) -> Path:
        path = root / "request.json"
        path.write_text(
            json.dumps(document, ensure_ascii=False, allow_nan=False),
            encoding="utf-8",
        )
        return path

    def load_outputs(self, output: Path) -> tuple[dict, dict, dict]:
        workflow = json.loads((output / "workflow.json").read_text(encoding="utf-8"))
        comparison = json.loads(
            (output / "comparison" / "comparison.json").read_text(encoding="utf-8")
        )
        review = json.loads((output / "review.json").read_text(encoding="utf-8"))
        return workflow, comparison, review

    def test_different_creates_linked_draft_without_search_value_inference(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request_path = self.write_request(root, request("30", "29"))
            output = root / "result"
            run(request_path, output, "SYN-RULE-01")
            workflow, comparison, review = self.load_outputs(output)

            self.assertEqual("다름", comparison["status"])
            self.assertEqual("29", comparison["criterion_value"])
            self.assertNotEqual("999999", comparison["criterion_value"])
            self.assertEqual("초안 생성", review["results"][0]["review_status"])
            comparison_hash = hashlib.sha256(
                (output / "comparison" / "comparison.json").read_bytes()
            ).hexdigest()
            self.assertEqual(comparison_hash, review["input_sha256"])
            self.assertEqual(
                comparison_hash,
                workflow["artifacts"]["review"]["input_sha256"],
            )
            self.assertTrue(workflow["search_metadata"]["present"])

    def test_equal_is_recorded_but_review_draft_is_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = self.write_request(root, request("30.0", "30.00"))
            output = root / "result"
            run(path, output, "SYN-RULE-02")
            _, comparison, review = self.load_outputs(output)
            self.assertEqual("같음", comparison["status"])
            self.assertEqual("대상 제외", review["results"][0]["review_status"])
            self.assertIsNone(review["results"][0]["draft"])

    def test_unverified_source_remains_unverifiable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = self.write_request(root, request("30", "29", verified=False))
            output = root / "result"
            run(path, output, "SYN-RULE-03")
            _, comparison, review = self.load_outputs(output)
            self.assertEqual("확인 불가", comparison["status"])
            self.assertEqual("대상 제외", review["results"][0]["review_status"])
            self.assertIsNone(review["results"][0]["draft"])

    def test_malformed_request_fails_before_output_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = self.write_request(
                root,
                {"design": {"value": "30", "unit": "m3"}, "criterion": {}},
            )
            output = root / "result"
            with self.assertRaisesRegex(ValueError, "explicitly contain"):
                run(path, output, "SYN-RULE-04")
            self.assertFalse(output.exists())

    def test_existing_output_is_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = self.write_request(root, request("30", "29"))
            output = root / "result"
            output.mkdir()
            marker = output / "keep.txt"
            marker.write_text("keep", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                run(path, output, "SYN-RULE-05")
            self.assertEqual("keep", marker.read_text(encoding="utf-8"))
            self.assertEqual([marker], list(output.iterdir()))

    def test_original_mutation_during_compare_cannot_change_frozen_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = request("30", "29")
            changed = request("30", "999")
            path = self.write_request(root, original)
            original_bytes = path.read_bytes()
            output = root / "result"
            real_safe_run = review_workflow.safe_compare.run

            def mutate_then_compare(snapshot: Path, destination: Path) -> Path:
                path.write_text(
                    json.dumps(changed, ensure_ascii=False), encoding="utf-8"
                )
                return real_safe_run(snapshot, destination)

            with patch.object(
                review_workflow.safe_compare, "run", side_effect=mutate_then_compare
            ):
                run(path, output, "SYN-RULE-06")

            workflow, comparison, _ = self.load_outputs(output)
            self.assertEqual("29", comparison["criterion_value"])
            self.assertEqual(
                hashlib.sha256(original_bytes).hexdigest(),
                workflow["input"]["sha256"],
            )
            self.assertNotEqual(original_bytes, path.read_bytes())
            self.assertFalse((output / "request.snapshot.json").exists())


if __name__ == "__main__":
    unittest.main()
