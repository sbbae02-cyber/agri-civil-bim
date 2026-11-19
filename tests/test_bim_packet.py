"""Synthetic-only tests for the model-neutral BIM packet gate."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPTS = REPOSITORY / "scripts"
sys.path.insert(0, str(SCRIPTS))

import validate_bim_packet  # noqa: E402


def packet() -> dict:
    return {
        "packet_id": "synthetic-packet-001",
        "data_classification": "synthetic",
        "declared_units": ["m", "m2"],
        "inputs": [
            {
                "input_id": "synthetic-length",
                "value": 12.5,
                "unit": "m",
                "crs_id": "EPSG:5179",
                "evidence_id": "synthetic-evidence-001",
            }
        ],
    }


class BimPacketTests(unittest.TestCase):
    def test_valid_synthetic_packet(self) -> None:
        self.assertEqual(validate_bim_packet.validate_packet(packet()), [])

    def test_rejects_non_string_identifiers_and_non_finite_values(self) -> None:
        invalid = packet()
        invalid["packet_id"] = {"raw": "must-not-echo"}
        invalid["data_classification"] = []
        invalid["inputs"][0].update(
            {
                "input_id": ["raw-id"],
                "unit": {"raw": "m"},
                "crs_id": "EPSG:",
                "evidence_id": 7,
                "value": float("nan"),
            }
        )
        errors = validate_bim_packet.validate_packet(invalid)
        self.assertTrue(errors)
        self.assertNotIn("must-not-echo", "\n".join(errors))
        self.assertNotIn("raw-id", "\n".join(errors))

    def test_large_integer_is_checked_without_float_overflow(self) -> None:
        invalid = packet()
        invalid["inputs"][0]["value"] = 10**100000
        self.assertEqual(validate_bim_packet.validate_packet(invalid), [])

    def test_invalid_result_does_not_echo_packet_identifier(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "invalid.json"
            source.write_text(json.dumps({"packet_id": "secret-id", "data_classification": "internal"}), encoding="utf-8")
            result = validate_bim_packet.build_result(source)
        self.assertFalse(result["valid"])
        self.assertIsNone(result["packet_id"])
        self.assertNotIn("secret-id", json.dumps(result))

    def test_malformed_json_is_structured_and_does_not_echo_content(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            directory_path = Path(directory)
            source = directory_path / "input.json"
            output = directory_path / "result.json"
            source.write_text('{"raw":"do-not-echo"', encoding="utf-8")
            process = subprocess.run(
                [sys.executable, "-X", "utf8", str(SCRIPTS / "validate_bim_packet.py"), "--input", str(source), "--output", str(output)],
                capture_output=True,
                text=True,
                check=False,
            )
            result = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(process.returncode, 1)
        self.assertFalse(result["valid"])
        self.assertNotIn("do-not-echo", json.dumps(result))

    def test_common_runner_runs_plan_gate_before_packet_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            directory_path = Path(directory)
            plan = directory_path / "plan.json"
            source = directory_path / "packet.json"
            output = directory_path / "result.json"
            plan.write_text(json.dumps({"data_classification": "internal", "steps": ["gate"], "source_policy_ack": True}), encoding="utf-8")
            source.write_text('{"raw":"do-not-echo"', encoding="utf-8")
            process = subprocess.run(
                [sys.executable, "-X", "utf8", str(SCRIPTS / "check_bim_task.py"), "--root", str(REPOSITORY), "--plan", str(plan), "--packet", str(source), "--output", str(output)],
                capture_output=True,
                text=True,
                check=False,
            )
            result = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(process.returncode, 1)
        self.assertFalse(result["valid"])
        self.assertIsNone(result["packet"])
        self.assertNotIn("do-not-echo", json.dumps(result))

    def test_common_runner_rejects_malformed_plan_before_policy_and_hides_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            directory_path = Path(directory)
            plan = directory_path / "plan.json"
            source = directory_path / "packet.json"
            output = directory_path / "result.json"
            plan.write_text(json.dumps({"reads": [{"path": ["hidden-path"]}], "steps": [], "source_policy_ack": True}), encoding="utf-8")
            source.write_text(json.dumps(packet()), encoding="utf-8")
            process = subprocess.run(
                [sys.executable, "-X", "utf8", str(SCRIPTS / "check_bim_task.py"), "--root", str(REPOSITORY), "--plan", str(plan), "--packet", str(source), "--output", str(output)],
                capture_output=True,
                text=True,
                check=False,
            )
            result = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(process.returncode, 1)
        self.assertFalse(result["valid"])
        self.assertNotIn("hidden-path", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
