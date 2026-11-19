from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf

from scripts import build_standard_db, compact_public_pdf, kordoc_probe
from scripts.manifest_paths import (
    ensure_new_directory,
    output_stem,
    resolve_manifest_source,
    unverified_standard_metadata,
)


class ManifestConsumerSafetyTests(unittest.TestCase):
    def _layout(self, root: Path) -> tuple[Path, Path, Path]:
        repository = root / "workspace" / "repositories" / "repo"
        public = root / "workspace" / "data" / "public"
        source = public / "KDS" / "synthetic.hwp"
        repository.mkdir(parents=True)
        source.parent.mkdir(parents=True)
        source.write_bytes(b"synthetic-public-source")
        return repository, public, source

    def test_approved_parent_prefix_and_sha_are_resolved(self):
        with tempfile.TemporaryDirectory() as directory:
            repository, public, source = self._layout(Path(directory))
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            actual = resolve_manifest_source(
                repository, public, "../../data/public/KDS/synthetic.hwp",
                expected_sha256=digest,
            )
            self.assertEqual(source.resolve(), actual)

    def test_required_sha_cannot_be_omitted(self):
        with tempfile.TemporaryDirectory() as directory:
            repository, public, _ = self._layout(Path(directory))
            with self.assertRaisesRegex(ValueError, "sha256 is required"):
                resolve_manifest_source(
                    repository, public, "../../data/public/KDS/synthetic.hwp",
                    require_sha256=True,
                )

    def test_absolute_parent_escape_dot_and_sha_mismatch_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            repository, public, _ = self._layout(Path(directory))
            cases = (
                "C:/outside.hwp",
                "../../data/public/KDS/../synthetic.hwp",
                "../../data/public/./KDS/synthetic.hwp",
                "../../../outside.hwp",
            )
            for value in cases:
                with self.subTest(value=value), self.assertRaises(ValueError):
                    resolve_manifest_source(repository, public, value)
            with self.assertRaisesRegex(ValueError, "sha256 mismatch"):
                resolve_manifest_source(
                    repository, public, "../../data/public/KDS/synthetic.hwp",
                    expected_sha256="0" * 64,
                )

    def test_symlink_escape_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            repository, public, _ = self._layout(Path(directory))
            outside = Path(directory) / "outside"
            outside.mkdir()
            (outside / "secret.hwp").write_bytes(b"outside")
            link = public / "linked"
            try:
                link.symlink_to(outside, target_is_directory=True)
            except OSError as exc:
                self.skipTest(f"symlink creation unavailable: {exc}")
            with self.assertRaisesRegex(ValueError, "outside the public root"):
                resolve_manifest_source(repository, public, "../../data/public/linked/secret.hwp")

    def test_code_cannot_create_output_path_segments(self):
        self.assertEqual("KDS_67_45_20", output_stem("KDS 67 45 20"))
        for value in ("../../outside", "KDS 67/45 20", "KDS 67 45", "KDS 67 45 200"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                output_stem(value)

    def test_version_and_dates_remain_explicitly_unverified(self):
        metadata = unverified_standard_metadata(
            {
                "version": "[미확인]",
                "notice_date": "2026-01-02",
                "revision_date_kst": None,
                "effective_date_kst": "U",
            },
            file_hash_verified=True,
        )
        self.assertIsNone(metadata["version"])
        self.assertEqual("2026-01-02", metadata["notice_date"])
        for name in ("version", "notice_date", "revision_date_kst", "effective_date_kst"):
            self.assertEqual("unverified", metadata[f"{name}_status"])
        self.assertEqual("verified_sha256_at_conversion", metadata["file_hash_status"])
        self.assertIs(metadata["certified"], False)

    def test_existing_output_directory_is_rejected_before_build_discovery(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "manifest.json"
            public = root / "public"
            output = root / "existing-output"
            manifest.write_text(json.dumps({"files": []}), encoding="utf-8")
            public.mkdir()
            output.mkdir()
            marker = output / "keep.txt"
            marker.write_text("keep", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                build_standard_db.main([
                    "--manifest", str(manifest), "--public-root", str(public),
                    "--output-dir", str(output),
                ])
            self.assertEqual("keep", marker.read_text(encoding="utf-8"))

    def test_compact_consumer_writes_provenance_relative_to_external_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository, public, _ = self._layout(root)
            source = public / "synthetic.pdf"
            with pymupdf.open() as document:
                document.new_page()
                document.save(source)
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            manifest = repository / "manifest.json"
            manifest.write_text(json.dumps({"files": [{
                "status": "downloaded", "format": "pdf", "bytes": 10_000_001,
                "path": "../../data/public/synthetic.pdf", "sha256": digest,
            }]}), encoding="utf-8")
            output = root / "external-output"
            compact_public_pdf.main([
                "--manifest", str(manifest), "--public-root", str(public),
                "--output-dir", str(output),
            ])
            record = json.loads((output / "manifest.json").read_text(encoding="utf-8"))[0]
            self.assertEqual("synthetic_lossless.pdf", record["derived"])
            self.assertEqual(digest, record["source_sha256"])

    def test_probe_rejects_bad_source_before_output_or_cli_side_effects(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository, public, _ = self._layout(root)
            manifest = repository / "manifest.json"
            manifest.write_text(json.dumps({"files": [{
                "code": "KDS 67 45 20", "role": "전문",
                "path": "../../data/public/KDS/synthetic.hwp", "sha256": "0" * 64,
            }]}), encoding="utf-8")
            output = root / "must-not-exist"
            with patch.object(kordoc_probe, "cli") as cli_mock:
                with self.assertRaisesRegex(ValueError, "sha256 mismatch"):
                    kordoc_probe.main([
                        "--manifest", str(manifest), "--public-root", str(public),
                        "--output-dir", str(output),
                    ])
            cli_mock.assert_not_called()
            self.assertFalse(output.exists())

    def test_new_directory_helper_never_reuses_existing_path(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "new"
            ensure_new_directory(target, "synthetic output")
            with self.assertRaises(FileExistsError):
                ensure_new_directory(target, "synthetic output")


if __name__ == "__main__":
    unittest.main()
