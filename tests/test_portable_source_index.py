"""Synthetic audit tests for portable source index generation."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import portable_source_index  # noqa: E402


def entry(path: str = "../../data/public/kds/example.pdf") -> dict:
    return {"manifest_path": path, "exists": True, "hash_matches": True}


class PortableSourceIndexTests(unittest.TestCase):
    def test_builds_from_verified_public_audit(self) -> None:
        result = portable_source_index.build_index([entry()], "BIM/data/public")
        self.assertEqual(result["root_anchor"], "BIM/data/public")
        self.assertEqual(result["entries"], [{"relative_path": "kds/example.pdf", "verified": True}])

    def test_rejects_empty_or_unverified_audit(self) -> None:
        with self.assertRaises(ValueError):
            portable_source_index.build_index([], "BIM/data/public")
        with self.assertRaises(ValueError):
            portable_source_index.build_index([{**entry(), "hash_matches": False}], "BIM/data/public")

    def test_rejects_non_portable_and_escaping_paths(self) -> None:
        invalid_paths = [
            "../../data/public/../private/a.pdf",
            "../../data/public/C:/outside/a.pdf",
            "..\\..\\data\\public\\a.pdf",
            "/../../data/public/a.pdf",
            "../../data/public//a.pdf",
        ]
        for path in invalid_paths:
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    portable_source_index.build_index([entry(path)], "BIM/data/public")

    def test_requires_logical_anchor_label(self) -> None:
        with self.assertRaises(ValueError):
            portable_source_index.build_index([entry()], "C:/data/public")


if __name__ == "__main__":
    unittest.main()
