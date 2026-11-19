"""Compare two user-normalized local hydrology result mappings without inference.

This is not a parser for K-HAS, HEC-HMS, or any vendor-native format.  Each
CSV row is an explicit user mapping backed by hashes of the local model input
and result files.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any


FIELDS = (
    "comparison_id",
    "tool_name",
    "tool_version",
    "input_basis_id",
    "input_file",
    "input_sha256",
    "result_file",
    "result_sha256",
    "result_locator",
    "scenario_id",
    "watershed_id",
    "duration_value",
    "duration_unit",
    "metric_id",
    "value",
    "unit",
)
SHA256_RE = re.compile(r"[0-9a-fA-F]{64}")


class IntegrityError(ValueError):
    """A referenced local file no longer matches the declared snapshot hash."""


@dataclass(frozen=True)
class MappingFile:
    path: Path
    sha256: str
    rows: dict[str, dict[str, str]]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_snapshot(path: Path) -> tuple[bytes, str]:
    data = path.read_bytes()
    return data, _sha256_bytes(data)


def load_mapping(path: Path) -> MappingFile:
    data, digest = _read_snapshot(path)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"mapping CSV must be UTF-8: {path}") from exc
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if reader.fieldnames is None:
        raise ValueError("mapping CSV header is missing")
    if len(reader.fieldnames) != len(set(reader.fieldnames)):
        raise ValueError("mapping CSV contains duplicate header names")
    missing = [field for field in FIELDS if field not in reader.fieldnames]
    unexpected = [field for field in reader.fieldnames if field not in FIELDS]
    if missing or unexpected:
        raise ValueError(f"mapping CSV schema mismatch; missing={missing}, unexpected={unexpected}")
    rows: dict[str, dict[str, str]] = {}
    for line_number, raw in enumerate(reader, start=2):
        if None in raw:
            raise ValueError(f"line {line_number}: extra unnamed columns are not allowed")
        row = {field: (raw.get(field) or "").strip() for field in FIELDS}
        comparison_id = row["comparison_id"]
        if not comparison_id:
            raise ValueError(f"line {line_number}: comparison_id is required")
        if comparison_id in rows:
            raise ValueError(f"duplicate comparison_id: {comparison_id}")
        rows[comparison_id] = row
    if not rows:
        raise ValueError("mapping CSV must contain at least one data row")
    return MappingFile(path=path.resolve(), sha256=digest, rows=rows)


def _decimal(value: str, label: str) -> Decimal:
    try:
        parsed = Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{label} is not a decimal") from exc
    if not parsed.is_finite():
        raise ValueError(f"{label} must be finite")
    return parsed


def _resolve_evidence_path(mapping_path: Path, raw: str) -> Path:
    path = Path(raw)
    if not path.is_absolute():
        path = mapping_path.parent / path
    return path.resolve()


def _validate_evidence(
    mapping: MappingFile,
    row: dict[str, str],
    cache: dict[Path, tuple[str, int]],
) -> tuple[list[str], dict[str, Any]]:
    reasons: list[str] = []
    evidence: dict[str, Any] = {}
    for kind in ("input", "result"):
        raw_path = row[f"{kind}_file"]
        declared_hash = row[f"{kind}_sha256"]
        if not raw_path or not declared_hash:
            reasons.append(f"{kind} file path or SHA-256 is blank")
            evidence[kind] = None
            continue
        if SHA256_RE.fullmatch(declared_hash) is None:
            reasons.append(f"{kind}_sha256 is not 64 hexadecimal characters")
            evidence[kind] = None
            continue
        path = _resolve_evidence_path(mapping.path, raw_path)
        if not path.is_file():
            reasons.append(f"{kind} file does not exist: {raw_path}")
            evidence[kind] = {"path": str(path), "exists": False}
            continue
        if path not in cache:
            snapshot, actual_hash = _read_snapshot(path)
            cache[path] = (actual_hash, len(snapshot))
        actual_hash, size = cache[path]
        if actual_hash.lower() != declared_hash.lower():
            raise IntegrityError(
                f"{kind} file SHA-256 mismatch for comparison_id={row['comparison_id']}: {raw_path}"
            )
        if size == 0:
            reasons.append(f"{kind} file is empty")
        evidence[kind] = {
            "path": str(path),
            "sha256": actual_hash,
            "bytes": size,
            "hash_verified": True,
            "empty": size == 0,
        }
    return reasons, evidence


def _compare_pair(
    comparison_id: str,
    left: dict[str, str] | None,
    right: dict[str, str] | None,
    left_mapping: MappingFile,
    right_mapping: MappingFile,
    evidence_cache: dict[Path, tuple[str, int]],
) -> dict[str, Any]:
    if left is None or right is None:
        missing_side = "left" if left is None else "right"
        return {
            "comparison_id": comparison_id,
            "status": "확인 불가",
            "reasons": [f"{missing_side} mapping row is missing"],
            "left": left,
            "right": right,
        }

    reasons: list[str] = []
    left_reasons, left_evidence = _validate_evidence(left_mapping, left, evidence_cache)
    right_reasons, right_evidence = _validate_evidence(right_mapping, right, evidence_cache)
    reasons.extend(f"left: {reason}" for reason in left_reasons)
    reasons.extend(f"right: {reason}" for reason in right_reasons)

    required_text = (
        "tool_name",
        "tool_version",
        "input_basis_id",
        "result_locator",
        "scenario_id",
        "watershed_id",
        "duration_value",
        "duration_unit",
        "metric_id",
        "value",
        "unit",
    )
    for side, row in (("left", left), ("right", right)):
        for field in required_text:
            if not row[field]:
                reasons.append(f"{side}: {field} is blank")

    if left["tool_name"] and left["tool_name"] == right["tool_name"]:
        reasons.append("tool_name is identical; this is not a cross-tool comparison")
    for field in ("input_basis_id", "scenario_id", "watershed_id", "duration_unit", "metric_id", "unit"):
        if left[field] and right[field] and left[field] != right[field]:
            reasons.append(f"{field} mismatch: {left[field]} != {right[field]}")

    left_duration: Decimal | None = None
    right_duration: Decimal | None = None
    left_value: Decimal | None = None
    right_value: Decimal | None = None
    for side, row in (("left", left), ("right", right)):
        if row["duration_value"]:
            try:
                parsed = _decimal(row["duration_value"], f"{side}.duration_value")
                if parsed < 0:
                    raise ValueError(f"{side}.duration_value must be nonnegative")
                if side == "left":
                    left_duration = parsed
                else:
                    right_duration = parsed
            except ValueError as exc:
                reasons.append(str(exc))
        if row["value"]:
            try:
                parsed = _decimal(row["value"], f"{side}.value")
                if side == "left":
                    left_value = parsed
                else:
                    right_value = parsed
            except ValueError as exc:
                reasons.append(str(exc))
    if left_duration is not None and right_duration is not None and left_duration != right_duration:
        reasons.append(
            f"duration_value mismatch: {format(left_duration, 'f')} != {format(right_duration, 'f')}"
        )

    if reasons:
        status = "확인 불가"
        reason = "comparison prerequisites are not satisfied"
    else:
        assert left_value is not None and right_value is not None
        status = "같음" if left_value == right_value else "다름"
        reason = "exact Decimal comparison; no tolerance or unit conversion was inferred"
    return {
        "comparison_id": comparison_id,
        "status": status,
        "reason": reason,
        "reasons": reasons,
        "context": {
            "input_basis_id": left["input_basis_id"] if not reasons else None,
            "scenario_id": left["scenario_id"] if not reasons else None,
            "watershed_id": left["watershed_id"] if not reasons else None,
            "duration_value": format(left_duration, "f") if not reasons and left_duration is not None else None,
            "duration_unit": left["duration_unit"] if not reasons else None,
            "metric_id": left["metric_id"] if not reasons else None,
            "unit": left["unit"] if not reasons else None,
        },
        "left": {
            "tool_name": left["tool_name"],
            "tool_version": left["tool_version"],
            "value": format(left_value, "f") if left_value is not None else None,
            "result_locator": left["result_locator"],
            "evidence": left_evidence,
        },
        "right": {
            "tool_name": right["tool_name"],
            "tool_version": right["tool_version"],
            "value": format(right_value, "f") if right_value is not None else None,
            "result_locator": right["result_locator"],
            "evidence": right_evidence,
        },
    }


def compare_mappings(left_path: Path, right_path: Path, output_dir: Path) -> Path:
    if left_path.resolve() == right_path.resolve():
        raise ValueError("left and right mapping CSVs must be different files")
    if output_dir.exists():
        raise FileExistsError(f"output directory already exists: {output_dir}")
    left = load_mapping(left_path)
    right = load_mapping(right_path)
    cache: dict[Path, tuple[str, int]] = {}
    comparisons = [
        _compare_pair(key, left.rows.get(key), right.rows.get(key), left, right, cache)
        for key in sorted(set(left.rows) | set(right.rows))
    ]
    counts = {status: sum(item["status"] == status for item in comparisons) for status in ("같음", "다름", "확인 불가")}
    result = {
        "schema_version": "1.0",
        "contract": "user-normalized CSV mapping; not a native K-HAS or HEC-HMS parser",
        "comparison_rule": "exact Decimal only; no inferred rainfall, tolerance, unit conversion, or design value",
        "mapping_snapshots": {
            "left": {"path": str(left.path), "sha256": left.sha256},
            "right": {"path": str(right.path), "sha256": right.sha256},
        },
        "counts": counts,
        "comparisons": comparisons,
    }
    output_dir.mkdir(parents=True, exist_ok=False)
    output = output_dir / "hydrology-comparison.json"
    with output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("left_csv", type=Path)
    parser.add_argument("right_csv", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    print(compare_mappings(args.left_csv, args.right_csv, args.output_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
