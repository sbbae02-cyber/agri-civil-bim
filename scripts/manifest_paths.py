"""Fail-closed helpers for consuming local public-source manifest entries."""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

CODE_PATTERN = re.compile(r"^(?:KDS|KCS|KRCCS)(?: [0-9]{2}){3}$")
UNKNOWN_VALUES = {"", "U", "[미확인]"}
PROVENANCE_FIELDS = (
    ("version", "version"),
    ("notice_date", "notice_date"),
    ("revision_date_kst", "revision_date_kst"),
    ("effective_date_kst", "effective_date_kst"),
)


def validate_code(code: object) -> str:
    if not isinstance(code, str) or CODE_PATTERN.fullmatch(code) is None:
        raise ValueError("code must match KDS/KCS/KRCCS followed by three two-digit groups")
    return code


def output_stem(code: object) -> str:
    return validate_code(code).replace(" ", "_")


def _portable_parts(value: object) -> tuple[str, ...]:
    if not isinstance(value, str) or not value or "\\" in value or "//" in value:
        raise ValueError("manifest path must be a non-empty POSIX path")
    raw_parts = value.split("/")
    if any(part in {"", "."} or ":" in part or any(ord(char) < 32 for char in part) for part in raw_parts):
        raise ValueError("manifest path contains a forbidden raw segment")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", "."} or ":" in part for part in path.parts):
        raise ValueError("manifest path must be portable and relative")
    return path.parts


def resolve_manifest_source(
    manifest_anchor: Path,
    public_root: Path,
    manifest_path: object,
    *,
    expected_sha256: object | None = None,
    require_sha256: bool = False,
) -> Path:
    """Resolve a source beneath an explicit public root and reject path/symlink escape."""
    anchor = manifest_anchor.resolve(strict=True)
    approved = public_root.resolve(strict=True)
    relative_anchor = os.path.relpath(approved, anchor).replace("\\", "/")
    approved_prefix = PurePosixPath(relative_anchor).parts
    parts = _portable_parts(manifest_path)
    if len(parts) <= len(approved_prefix) or parts[: len(approved_prefix)] != approved_prefix:
        raise ValueError("manifest path is not beneath the explicit public root")
    remainder = parts[len(approved_prefix) :]
    if any(part in {"", ".", ".."} or ":" in part for part in remainder):
        raise ValueError("manifest path escapes the public root")
    candidate = (anchor / Path(*parts)).resolve(strict=True)
    if not candidate.is_file() or not candidate.is_relative_to(approved):
        raise ValueError("resolved manifest source is outside the public root or is not a file")
    if require_sha256 and expected_sha256 is None:
        raise ValueError("manifest sha256 is required")
    if expected_sha256 is not None:
        if not isinstance(expected_sha256, str) or re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256) is None:
            raise ValueError("manifest sha256 must be 64 hexadecimal characters")
        digest = hashlib.sha256()
        with candidate.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest().lower() != expected_sha256.lower():
            raise ValueError("manifest source sha256 mismatch")
    return candidate


def unverified_standard_metadata(entry: Mapping[str, Any], *, file_hash_verified: bool) -> dict[str, object]:
    """Preserve declared values while explicitly refusing version/date certification."""
    result: dict[str, object] = {}
    for output_name, source_name in PROVENANCE_FIELDS:
        raw = entry.get(source_name)
        value = raw if isinstance(raw, str) and raw.strip() not in UNKNOWN_VALUES else None
        result[output_name] = value
        result[f"{output_name}_status"] = "unverified"
    result["file_hash_status"] = "verified_sha256_at_conversion" if file_hash_verified else "unverified"
    result["certified"] = False
    return result


def ensure_new_directory(path: Path, label: str) -> None:
    if path.exists():
        raise FileExistsError(f"existing {label}: {path}")
    path.mkdir(parents=True, exist_ok=False)
