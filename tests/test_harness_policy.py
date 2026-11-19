from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts import harness_policy


IGNORE = "\n".join(
    (".env", "*.pem", "id_rsa", "data/downloaded/", "data/cache/", "")
)


def plan(read_path: str) -> dict[str, object]:
    return {
        "reads": [
            {"path": read_path, "mode": "range", "start": 1, "count": 20}
        ],
        "steps": ["check synthetic tracked file"],
        "data_classification": "synthetic",
        "external_upload": False,
        "consecutive_failures": 0,
        "source_policy_ack": True,
    }


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    )


class HarnessRelativeRootTests(unittest.TestCase):
    def test_relative_and_absolute_roots_scan_same_tracked_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            git(root, "init", "-q")
            (root / ".gitignore").write_text(IGNORE, encoding="utf-8")
            (root / "safe.py").write_text("VALUE = 'synthetic'\n", encoding="utf-8")
            git(root, "add", ".gitignore", "safe.py")

            absolute = harness_policy.check(root, plan("safe.py"))
            previous = Path.cwd()
            try:
                os.chdir(root)
                relative = harness_policy.check(Path("."), plan("safe.py"))
            finally:
                os.chdir(previous)

        self.assertTrue(absolute["passed"])
        self.assertEqual(2, absolute["checked_tracked_files"])
        self.assertEqual(absolute, relative)

    def test_relative_root_still_rejects_synthetic_tracked_sensitive_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            git(root, "init", "-q")
            (root / ".gitignore").write_text(IGNORE, encoding="utf-8")
            (root / "safe.py").write_text("VALUE = 'synthetic'\n", encoding="utf-8")
            private = root / "private"
            private.mkdir()
            (private / "blocked.py").write_text("VALUE = 'synthetic'\n", encoding="utf-8")
            git(root, "add", ".gitignore", "safe.py", "private/blocked.py")

            previous = Path.cwd()
            try:
                os.chdir(root)
                result = harness_policy.check(Path("."), plan("safe.py"))
            finally:
                os.chdir(previous)

        self.assertFalse(result["passed"])
        self.assertEqual(3, result["checked_tracked_files"])
        self.assertIn("Prohibited tracked path: private/blocked.py", result["errors"])


if __name__ == "__main__":
    unittest.main()
