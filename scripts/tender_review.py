"""Safely compare explicitly mapped tender/design rows from local CSV snapshots.

This work-copy module accepts only normalized CSV created through explicit column
mapping. It performs no source authentication, unit/currency conversion, price
calculation, formula evaluation, HWPX parsing, or network access.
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

REQUIRED_CSV_FIELDS = (
    "item_code", "quantity", "quantity_unit", "amount", "currency",
    "source_file", "source_sha256", "source_sheet", "source_row",
)
REQUIREMENT_STATUSES = {"confirmed", "review_required"}
_SHA256_RE = re.compile(r"^[0-9A-Fa-f]{64}$")


@dataclass(frozen=True)
class CsvSnapshot:
    rows: dict[str, dict[str, Any]]
    sha256: str


def _read_snapshot(path: Path, label: str) -> tuple[bytes, str]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ValueError(f"{label} cannot be read") from exc
    if not raw:
        raise ValueError(f"{label} is empty")
    return raw, hashlib.sha256(raw).hexdigest()


def _decimal(value: str, label: str) -> Decimal:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-blank decimal string")
    try:
        result = Decimal(value.strip())
    except InvalidOperation as exc:
        raise ValueError(f"{label} must be a decimal string") from exc
    if not result.is_finite():
        raise ValueError(f"{label} must be finite")
    return result


def _nonblank(row: dict[str, str | None], field: str, number: int) -> str:
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"row {number}: {field} must be non-blank")
    return value.strip()


def _public_row(row: dict[str, Any]) -> dict[str, str | None]:
    return {field: row[field] for field in REQUIRED_CSV_FIELDS}


def load_normalized_csv(path: Path) -> CsvSnapshot:
    """Read/hash once; validate explicit schema and per-row provenance."""
    raw, digest = _read_snapshot(path, "normalized CSV")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("normalized CSV must be UTF-8") from exc
    reader = csv.DictReader(io.StringIO(text, newline=""))
    headers = reader.fieldnames
    if not headers:
        raise ValueError("normalized CSV must have a header row")
    if len(headers) != len(set(headers)):
        raise ValueError("normalized CSV has duplicate header names")
    missing = [field for field in REQUIRED_CSV_FIELDS if field not in headers]
    if missing:
        raise ValueError("missing normalized CSV fields: " + ", ".join(missing))

    rows: dict[str, dict[str, Any]] = {}
    for number, source in enumerate(reader, 2):
        if None in source:
            raise ValueError(f"row {number}: has more values than headers")
        code = _nonblank(source, "item_code", number)
        if code in rows:
            raise ValueError(f"row {number}: duplicate item_code")
        source_hash = _nonblank(source, "source_sha256", number)
        if not _SHA256_RE.fullmatch(source_hash):
            raise ValueError(f"row {number}: source_sha256 must be 64 hexadecimal characters")
        source_row = _nonblank(source, "source_row", number)
        if not source_row.isdecimal() or int(source_row) < 1:
            raise ValueError(f"row {number}: source_row must be a positive integer")
        rows[code] = {
            "item_code": code,
            "quantity": _nonblank(source, "quantity", number),
            "quantity_unit": (source.get("quantity_unit") or "").strip() or None,
            "amount": _nonblank(source, "amount", number),
            "currency": (source.get("currency") or "").strip() or None,
            "source_file": _nonblank(source, "source_file", number),
            "source_sha256": source_hash.lower(),
            "source_sheet": _nonblank(source, "source_sheet", number),
            "source_row": source_row,
            "_quantity_decimal": _decimal(source["quantity"] or "", f"row {number} quantity"),
            "_amount_decimal": _decimal(source["amount"] or "", f"row {number} amount"),
        }
    if not rows:
        raise ValueError("normalized CSV contains no rows")
    return CsvSnapshot(rows=rows, sha256=digest)


def compare_explicit_rows(tender: dict[str, dict[str, Any]], design: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Compare Decimal values only when supplied units and currencies exactly match."""
    output: list[dict[str, Any]] = []
    for code in sorted(set(tender) | set(design)):
        tender_row = tender.get(code)
        design_row = design.get(code)
        reason: str | None = None
        if tender_row is None:
            status = "design_only"
        elif design_row is None:
            status = "tender_only"
        elif not tender_row["quantity_unit"] or not design_row["quantity_unit"]:
            status, reason = "unverifiable_unit_or_currency", "quantity_unit_missing"
        elif not tender_row["currency"] or not design_row["currency"]:
            status, reason = "unverifiable_unit_or_currency", "currency_missing"
        elif tender_row["quantity_unit"] != design_row["quantity_unit"]:
            status, reason = "unverifiable_unit_or_currency", "quantity_unit_mismatch"
        elif tender_row["currency"] != design_row["currency"]:
            status, reason = "unverifiable_unit_or_currency", "currency_mismatch"
        elif tender_row["_quantity_decimal"] == design_row["_quantity_decimal"] and tender_row["_amount_decimal"] == design_row["_amount_decimal"]:
            status = "same"
        else:
            status = "different"
        record: dict[str, Any] = {
            "item_code": code,
            "status": status,
            "tender": _public_row(tender_row) if tender_row else None,
            "design": _public_row(design_row) if design_row else None,
        }
        if reason:
            record["reason"] = reason
        output.append(record)
    return output


def split_requirements(document: Any) -> dict[str, Any]:
    """Split user-supplied checklist labels; they do not authenticate a source."""
    if not isinstance(document, dict) or not isinstance(document.get("requirements"), list):
        raise ValueError("requirements JSON must be an object with a requirements array")
    input_marked_confirmed: list[dict[str, Any]] = []
    review_required: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, entry in enumerate(document["requirements"]):
        if not isinstance(entry, dict):
            raise ValueError(f"requirements[{index}] must be an object")
        requirement_id, text, status = entry.get("requirement_id"), entry.get("text"), entry.get("status")
        if not isinstance(requirement_id, str) or not requirement_id.strip() or requirement_id in seen:
            raise ValueError(f"requirements[{index}] has an invalid or duplicate requirement_id")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"requirements[{index}] text must be non-blank")
        if status not in REQUIREMENT_STATUSES:
            raise ValueError(f"requirements[{index}] status must be confirmed or review_required")
        seen.add(requirement_id)
        normalized = {"requirement_id": requirement_id, "text": text, "status": status}
        (input_marked_confirmed if status == "confirmed" else review_required).append(normalized)
    return {
        "user_supplied_not_source_verified": True,
        "input_marked_confirmed": input_marked_confirmed,
        "review_required": review_required,
    }


def _write_new_json(path: Path, document: dict[str, Any]) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(document, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def run(tender_csv: Path, design_csv: Path, requirements_json: Path, output_dir: Path) -> dict[str, Any]:
    if output_dir.exists():
        raise FileExistsError("output directory already exists")
    tender = load_normalized_csv(tender_csv)
    design = load_normalized_csv(design_csv)
    raw_requirements, requirements_sha256 = _read_snapshot(requirements_json, "requirements JSON")
    try:
        requirements = json.loads(raw_requirements.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("requirements input must be valid UTF-8 JSON") from exc
    checklist = split_requirements(requirements)
    comparison = {
        "tool": "tender_review_workcopy",
        "network_used": False,
        "calculation_performed": False,
        "rows": compare_explicit_rows(tender.rows, design.rows),
        "limitations": [
            "only explicit normalized item_code, Decimal quantity, Decimal amount, quantity_unit, and currency are compared",
            "a missing or mismatched quantity_unit/currency is unverifiable; no conversion or inference is performed",
            "no formula evaluation, price calculation, or source authentication is performed",
        ],
    }
    output_dir.mkdir(parents=True, exist_ok=False)
    comparison_path = output_dir / "amount-quantity-code-comparison.json"
    checklist_path = output_dir / "requirements-checklist.json"
    _write_new_json(comparison_path, comparison)
    _write_new_json(checklist_path, checklist)
    manifest = {
        "tender_csv_snapshot_sha256": tender.sha256,
        "design_csv_snapshot_sha256": design.sha256,
        "requirements_json_snapshot_sha256": requirements_sha256,
        "outputs": {comparison_path.name: _sha256(comparison_path), checklist_path.name: _sha256(checklist_path)},
        "user_supplied_not_source_verified": True,
    }
    _write_new_json(output_dir / "manifest.json", manifest)
    return manifest


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tender-csv", type=Path, required=True)
    parser.add_argument("--design-csv", type=Path, required=True)
    parser.add_argument("--requirements-json", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    run(args.tender_csv, args.design_csv, args.requirements_json, args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
