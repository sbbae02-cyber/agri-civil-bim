from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import gis_wrappers


def completed(returncode: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["synthetic-engine"], returncode, stdout, stderr)


def valid_info(*, rows: int = 2, cols: int = 3) -> str:
    return "\n".join([
        "north=2", "south=0", "east=3", "west=0",
        "nsres=1", "ewres=1", f"rows={rows}", f"cols={cols}", f"cells={rows * cols}",
    ]) + "\n"


class OutputValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "source.asc"
        self.source.write_text("synthetic\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_launcher_zero_missing_output_fails_and_retains_inner_error(self) -> None:
        log = self.root / "run.json"
        result = completed(0, "if errorlevel 1 exit /b 24\n", "ERROR: Raster map not found\n")
        with patch.object(gis_wrappers.subprocess, "run", return_value=result):
            code = gis_wrappers.run_command(
                ["launcher"], log, [self.source], promised_outputs=[self.root / "missing.asc"]
            )
        record = json.loads(log.read_text(encoding="utf-8"))
        self.assertEqual(code, gis_wrappers.MISSING_OR_EMPTY_OUTPUT)
        self.assertEqual(record["launcher_returncode"], 0)
        self.assertIn("exit /b 24", record["stdout"])
        self.assertIn("Raster map not found", record["stderr"])

    def test_launcher_zero_empty_output_fails(self) -> None:
        output = self.root / "empty.asc"

        def create_empty(*_args, **_kwargs):
            output.write_bytes(b"")
            return completed()

        with patch.object(gis_wrappers.subprocess, "run", side_effect=create_empty):
            code = gis_wrappers.run_command(
                ["launcher"], self.root / "run.json", [self.source], promised_outputs=[output]
            )
        self.assertEqual(code, gis_wrappers.MISSING_OR_EMPTY_OUTPUT)

    def test_nonzero_launcher_code_is_preserved_without_post_checks(self) -> None:
        runner = patch.object(gis_wrappers.subprocess, "run", return_value=completed(24, stderr="inner failure"))
        with runner as mocked:
            code = gis_wrappers.run_command(
                ["launcher"],
                self.root / "run.json",
                [self.source],
                grass_map_checks=[("a", ["r.info", "map=a"])],
            )
        self.assertEqual(code, 24)
        self.assertEqual(mocked.call_count, 1)

    def test_valid_grass_map_metadata_allows_success(self) -> None:
        results = [completed(), completed(stdout=valid_info()), completed(stdout=valid_info(rows=4, cols=5))]
        with patch.object(gis_wrappers.subprocess, "run", side_effect=results) as runner:
            code = gis_wrappers.run_command(
                ["grass", "--exec", "r.watershed"],
                self.root / "run.json",
                [self.source],
                grass_map_checks=[
                    ("acc", ["grass", "--exec", "r.info", "-g", "map=acc"]),
                    ("drain", ["grass", "--exec", "r.info", "-g", "map=drain"]),
                ],
            )
        self.assertEqual(code, 0)
        self.assertEqual(runner.call_count, 3)
        record = json.loads((self.root / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(record["output_validation"]["grass_maps"]["status"], "verified_r_info_g_metadata")
        self.assertTrue(all(item["valid"] for item in record["output_validation"]["grass_maps"]["checks"]))

    def test_missing_or_malformed_grass_metadata_fails_even_when_launchers_return_zero(self) -> None:
        malformed = valid_info().replace("cells=6", "cells=5")
        results = [completed(), completed(stdout="", stderr="ERROR: Raster map not found"), completed(stdout=malformed)]
        with patch.object(gis_wrappers.subprocess, "run", side_effect=results):
            code = gis_wrappers.run_command(
                ["grass", "--exec", "r.watershed"],
                self.root / "run.json",
                [self.source],
                grass_map_checks=[
                    ("acc", ["grass", "--exec", "r.info", "-g", "map=acc"]),
                    ("drain", ["grass", "--exec", "r.info", "-g", "map=drain"]),
                ],
            )
        self.assertEqual(code, gis_wrappers.INVALID_GRASS_MAP_METADATA)
        checks = json.loads((self.root / "run.json").read_text(encoding="utf-8"))["output_validation"]["grass_maps"]["checks"]
        self.assertEqual(checks[0]["stderr"], "ERROR: Raster map not found")
        self.assertFalse(checks[0]["valid"])
        self.assertFalse(checks[1]["valid"])

    def test_whitebox_cli_wires_nonempty_promised_output_validation(self) -> None:
        output = self.root / "whitebox.tif"
        log = self.root / "whitebox.json"

        def create_output(*_args, **_kwargs):
            output.write_bytes(b"synthetic raster")
            return completed()

        argv = [
            "gis_wrappers", "whitebox", "--exe", "whitebox.exe", "--dem", str(self.source),
            "--output", str(output), "--tool", "Slope", "--log", str(log),
        ]
        with patch.object(sys, "argv", argv), patch.object(gis_wrappers.subprocess, "run", side_effect=create_output):
            code = gis_wrappers.main()
        self.assertEqual(code, 0)
        record = json.loads(log.read_text(encoding="utf-8"))
        self.assertEqual(record["output_validation"]["status"], "verified_outputs")
        self.assertGreater(record["output_validation"]["promised_files"][0]["bytes"], 0)

    def test_grass_cli_invokes_r_info_for_both_declared_maps(self) -> None:
        project = self.root / "grass-project"
        project.mkdir()
        log = self.root / "grass.json"
        argv = [
            "gis_wrappers", "grass-watershed", "--exe", "grass.exe", "--project", str(project),
            "--source-dem", str(self.source), "--elevation-map", "dem", "--accumulation", "acc",
            "--drainage", "drain", "--threshold", "2", "--log", str(log),
        ]
        results = [completed(), completed(stdout=valid_info()), completed(stdout=valid_info())]
        with patch.object(sys, "argv", argv), patch.object(gis_wrappers.subprocess, "run", side_effect=results) as runner:
            code = gis_wrappers.main()
        self.assertEqual(code, 0)
        commands = [call.args[0] for call in runner.call_args_list]
        self.assertEqual(commands[1][-3:], ["r.info", "-g", "map=acc"])
        self.assertEqual(commands[2][-3:], ["r.info", "-g", "map=drain"])
        record = json.loads(log.read_text(encoding="utf-8"))
        self.assertIn("not source/elevation identity", " ".join(record["notes"]))


if __name__ == "__main__":
    unittest.main()
