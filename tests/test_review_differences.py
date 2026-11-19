from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts.review_differences import build_review, run


def source() -> dict[str, object]:
    return {
        "title": "합성 기준",
        "url": "urn:local:synthetic-rule",
        "version": "synthetic-v1",
        "clause": "S-1",
        "verified": True,
    }


def comparison(status: str, rule: str = "SYN-RULE-01") -> dict[str, object]:
    return {
        "rule_identifier": rule,
        "status": status,
        "reason": "exact Decimal comparison in identical units",
        "design_value": "12.5" if status != "확인 불가" else None,
        "criterion_value": ("12.5" if status == "같음" else "10.0") if status != "확인 불가" else None,
        "unit": "m" if status != "확인 불가" else None,
        "source": source() if status != "확인 불가" else None,
    }


class ReviewDifferencesTests(unittest.TestCase):
    def test_only_different_gets_draft_and_evidence_is_preserved(self) -> None:
        different = comparison("다름")
        same = comparison("같음", "SYN-RULE-02")
        unavailable = comparison("확인 불가", "SYN-RULE-03")
        result = build_review({"comparisons": [different, same, unavailable]})
        self.assertEqual({"같음": 1, "다름": 1, "확인 불가": 1}, result["status_counts"])
        self.assertEqual({"초안 생성": 1, "대상 제외": 2, "확인 불가": 0}, result["review_counts"])
        self.assertIsNotNone(result["results"][0]["draft"])
        self.assertIsNone(result["results"][1]["draft"])
        self.assertIsNone(result["results"][2]["draft"])
        self.assertEqual(different["design_value"], result["results"][0]["evidence"]["design_value"])
        self.assertEqual(different["source"], result["results"][0]["evidence"]["source"])
        self.assertIn("SYN-RULE-01", result["results"][0]["draft"])

    def test_missing_source_or_rule_is_explicitly_unverifiable(self) -> None:
        missing_source = comparison("다름")
        missing_source["source"] = None
        missing_rule = comparison("다름", "")
        result = build_review({"comparisons": [missing_source, missing_rule]})
        self.assertEqual(2, result["review_counts"]["확인 불가"])
        self.assertTrue(all(item["draft"] is None for item in result["results"]))
        self.assertIn("출처", result["results"][0]["review_reason"])
        self.assertIn("규칙 식별자", result["results"][1]["review_reason"])
        same_without_source = comparison("같음")
        same_without_source["source"] = None
        same_result = build_review(same_without_source)
        self.assertEqual("확인 불가", same_result["results"][0]["review_status"])

    def test_single_compare_result_accepts_explicit_rule_fallback(self) -> None:
        item = comparison("다름")
        item.pop("rule_identifier")
        result = build_review(item, "KDS-SYNTHETIC")
        self.assertEqual("초안 생성", result["results"][0]["review_status"])
        self.assertEqual("KDS-SYNTHETIC", result["results"][0]["evidence"]["rule_identifier"])

    def test_rejects_nonobject_nonfinite_bool_and_invalid_status(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, content in (("array.json", "[]"), ("nan.json", '{"status":"다름","value":NaN}')):
                path = root / name
                path.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError):
                    run(path, root / f"{name}.out.json", "RULE")
        boolean_value = comparison("다름")
        boolean_value["design_value"] = True
        with self.assertRaisesRegex(ValueError, "decimal string"):
            build_review(boolean_value)
        invalid_status = comparison("다름")
        invalid_status["status"] = "틀림"
        with self.assertRaisesRegex(ValueError, "status"):
            build_review(invalid_status)
        inconsistent = comparison("같음")
        inconsistent["criterion_value"] = "10.0"
        with self.assertRaisesRegex(ValueError, "conflicts"):
            build_review(inconsistent)

    def test_run_refuses_existing_output_and_path_collision(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = root / "comparison.json"
            input_path.write_text(json.dumps(comparison("다름"), ensure_ascii=False), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "must differ"):
                run(input_path, input_path)
            output = root / "review.json"
            output.write_text("keep", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                run(input_path, output)
            self.assertEqual("keep", output.read_text(encoding="utf-8"))

    def test_run_writes_new_output_with_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = root / "comparison.json"
            output = root / "review.json"
            input_path.write_text(json.dumps(comparison("다름"), ensure_ascii=False), encoding="utf-8")
            run(input_path, output)
            result = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(64, len(result["input_sha256"]))
        self.assertFalse(result["network_used"])
        self.assertEqual("초안 생성", result["results"][0]["review_status"])


if __name__ == "__main__":
    unittest.main()
