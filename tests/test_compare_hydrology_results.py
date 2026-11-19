import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.compare_hydrology_results import FIELDS, IntegrityError, compare_mappings


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class HydrologyComparisonTests(unittest.TestCase):
    def setUp(self):
        retained_root = Path(__file__).resolve().parents[1] / "_work" / "T28"
        retained_root.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="hydrology-test-", dir=retained_root))
        self.left_input = self._file("left-input.txt", b"synthetic input left\n")
        self.right_input = self._file("right-input.txt", b"synthetic input right\n")
        self.left_result = self._file("left-result.txt", b"synthetic result left\n")
        self.right_result = self._file("right-result.txt", b"synthetic result right\n")

    def _file(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def _row(self, *, side, value="12.30", unit="m3/s", **changes):
        input_path = self.left_input if side == "left" else self.right_input
        result_path = self.left_result if side == "left" else self.right_result
        row = {
            "comparison_id": "peak-flow-1",
            "tool_name": "K-HAS" if side == "left" else "HEC-HMS",
            "tool_version": "synthetic-v1",
            "input_basis_id": "basis-A",
            "input_file": input_path.name,
            "input_sha256": digest(input_path),
            "result_file": result_path.name,
            "result_sha256": digest(result_path),
            "result_locator": "synthetic table / metric row",
            "scenario_id": "scenario-A",
            "watershed_id": "watershed-A",
            "duration_value": "48",
            "duration_unit": "h",
            "metric_id": "peak_flow",
            "value": value,
            "unit": unit,
        }
        row.update(changes)
        return row

    def _csv(self, name, rows):
        path = self.root / name
        with path.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        return path

    def test_exact_synthetic_values_compare_equal_with_verified_file_hashes(self):
        left = self._csv("left.csv", [self._row(side="left", value="12.300")])
        right = self._csv("right.csv", [self._row(side="right", value="12.3")])
        output = compare_mappings(left, right, self.root / "out")
        result = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(result["counts"], {"같음": 1, "다름": 0, "확인 불가": 0})
        self.assertTrue(result["comparisons"][0]["left"]["evidence"]["result"]["hash_verified"])

    def test_different_value_is_reported_without_invented_tolerance(self):
        left = self._csv("left.csv", [self._row(side="left", value="12.30")])
        right = self._csv("right.csv", [self._row(side="right", value="12.31")])
        output = compare_mappings(left, right, self.root / "out")
        result = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(result["comparisons"][0]["status"], "다름")
        self.assertIn("no tolerance", result["comparisons"][0]["reason"])

    def test_unit_or_blank_provenance_makes_comparison_unverifiable(self):
        left = self._csv("left.csv", [self._row(side="left")])
        right = self._csv("right.csv", [self._row(side="right", unit="L/s", tool_version="")])
        output = compare_mappings(left, right, self.root / "out")
        item = json.loads(output.read_text(encoding="utf-8"))["comparisons"][0]
        self.assertEqual(item["status"], "확인 불가")
        self.assertTrue(any("unit mismatch" in reason for reason in item["reasons"]))
        self.assertTrue(any("tool_version is blank" in reason for reason in item["reasons"]))

    def test_context_mismatch_is_unverifiable(self):
        left = self._csv("left.csv", [self._row(side="left")])
        right = self._csv("right.csv", [self._row(side="right", watershed_id="watershed-B")])
        output = compare_mappings(left, right, self.root / "out")
        item = json.loads(output.read_text(encoding="utf-8"))["comparisons"][0]
        self.assertEqual(item["status"], "확인 불가")
        self.assertTrue(any("watershed_id mismatch" in reason for reason in item["reasons"]))

    def test_blank_result_locator_is_unverifiable(self):
        left = self._csv("left.csv", [self._row(side="left")])
        right = self._csv("right.csv", [self._row(side="right", result_locator="")])
        output = compare_mappings(left, right, self.root / "out")
        item = json.loads(output.read_text(encoding="utf-8"))["comparisons"][0]
        self.assertEqual(item["status"], "확인 불가")
        self.assertTrue(any("result_locator is blank" in reason for reason in item["reasons"]))

    def test_zero_byte_input_and_result_are_unverifiable_even_with_matching_hashes(self):
        empty_input = self._file("empty-input.txt", b"")
        empty_result = self._file("empty-result.txt", b"")
        left_row = self._row(
            side="left",
            input_file=empty_input.name,
            input_sha256=digest(empty_input),
            result_file=empty_result.name,
            result_sha256=digest(empty_result),
        )
        left = self._csv("left.csv", [left_row])
        right = self._csv("right.csv", [self._row(side="right")])
        output = compare_mappings(left, right, self.root / "out")
        item = json.loads(output.read_text(encoding="utf-8"))["comparisons"][0]
        self.assertEqual(item["status"], "확인 불가")
        self.assertIn("left: input file is empty", item["reasons"])
        self.assertIn("left: result file is empty", item["reasons"])
        self.assertTrue(item["left"]["evidence"]["input"]["hash_verified"])
        self.assertTrue(item["left"]["evidence"]["input"]["empty"])

    def test_referenced_result_mutation_aborts_before_output_publication(self):
        left = self._csv("left.csv", [self._row(side="left")])
        right = self._csv("right.csv", [self._row(side="right")])
        self.right_result.write_bytes(b"mutated after mapping\n")
        output_dir = self.root / "out"
        with self.assertRaises(IntegrityError):
            compare_mappings(left, right, output_dir)
        self.assertFalse(output_dir.exists())

    def test_duplicate_comparison_id_and_existing_output_are_rejected(self):
        duplicate = [self._row(side="left"), self._row(side="left")]
        left = self._csv("left.csv", duplicate)
        right = self._csv("right.csv", [self._row(side="right")])
        with self.assertRaisesRegex(ValueError, "duplicate comparison_id"):
            compare_mappings(left, right, self.root / "out-a")
        output_dir = self.root / "existing"
        output_dir.mkdir()
        with self.assertRaises(FileExistsError):
            compare_mappings(right, self._csv("other.csv", [self._row(side="left")]), output_dir)


if __name__ == "__main__":
    unittest.main()
