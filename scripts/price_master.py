"""Merge normalized price CSV files while preserving provenance and rejecting ambiguity."""
from __future__ import annotations

import argparse
import csv
import json
import re
from datetime import date
from pathlib import Path

try:
    from .common import decimal_value, file_sha256
except ImportError:
    from common import decimal_value, file_sha256

FIELDS = ("item_code", "item_name", "unit", "unit_price", "currency", "source_url", "source_sha256", "version", "effective_date", "retrieved_date", "verified")
HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")


def _required(row: dict[str, str], field: str, location: str) -> str:
    value = (row.get(field) or "").strip()
    if not value:
        raise ValueError(f"{location}: missing {field}")
    return value


def normalize_row(row: dict[str, str], location: str) -> dict[str, str]:
    result = {field: _required(row, field, location) for field in FIELDS}
    result["unit_price"] = format(decimal_value(result["unit_price"], f"{location}.unit_price"), "f")
    if result["currency"] != "KRW":
        raise ValueError(f"{location}: currency must be KRW; conversion is not inferred")
    if not HEX64.fullmatch(result["source_sha256"]):
        raise ValueError(f"{location}: source_sha256 must be 64 hexadecimal characters")
    for field in ("effective_date", "retrieved_date"):
        try:
            date.fromisoformat(result[field])
        except ValueError as exc:
            raise ValueError(f"{location}: {field} must be YYYY-MM-DD") from exc
    normalized_verified = result["verified"].lower()
    if normalized_verified not in {"true", "false"}:
        raise ValueError(f"{location}: verified must be true or false")
    result["verified"] = normalized_verified
    return result


def merge_price_files(paths: list[Path]) -> list[dict[str, str]]:
    merged: list[dict[str, str]] = []
    seen: dict[tuple[str, str, str], str] = {}
    for path in paths:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            missing = set(FIELDS) - set(reader.fieldnames or [])
            if missing:
                raise ValueError(f"{path}: missing columns {sorted(missing)}")
            for line, row in enumerate(reader, 2):
                location = f"{path}:{line}"
                normalized = normalize_row(row, location)
                key = (normalized["item_code"], normalized["unit"], normalized["effective_date"])
                if key in seen:
                    raise ValueError(f"{location}: duplicate key {key}; first seen at {seen[key]}")
                seen[key] = location
                normalized["input_file"] = path.name
                normalized["input_file_sha256"] = file_sha256(path)
                merged.append(normalized)
    return sorted(merged, key=lambda row: (row["item_code"], row["unit"], row["effective_date"]))


def write_csv(rows: list[dict[str, str]], output: Path) -> None:
    fieldnames = list(FIELDS) + ["input_file", "input_file_sha256"]
    with output.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    rows = merge_price_files(args.inputs)
    write_csv(rows, args.output)
    if args.manifest:
        args.manifest.write_text(json.dumps({"row_count": len(rows), "output_sha256": file_sha256(args.output), "inputs": [{"path": str(p), "sha256": file_sha256(p)} for p in args.inputs]}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
