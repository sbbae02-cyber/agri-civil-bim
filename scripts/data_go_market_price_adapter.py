"""Strict adapter for the verified 10-column data.go standard-market-price CSV.

The adapter does not infer that a file is official from its URL or contents.  A
caller must supply the expected file hash and an explicit human confirmation.
It handles standard market prices only; quantity norms are a different source
type and must not pass through this adapter.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlparse


SOURCE_FIELDS = (
    "최신발표일자",
    "세부공종코드",
    "품명",
    "규격",
    "단위",
    "재료비",
    "노무비",
    "경비",
    "합계",
    "적용조건",
)
OUTPUT_FIELDS = (
    "dataset_type",
    "source_row_number",
    "latest_announcement_date",
    "item_code",
    "item_name",
    "specification",
    "unit",
    "material_cost",
    "labor_cost",
    "expense_cost",
    "total_cost",
    "application_condition",
    "currency",
    "source_url",
    "source_version",
    "source_sha256",
    "retrieved_date",
    "source_encoding",
    "verification_status",
    "verification_method",
    "human_verifier",
    "human_verified_at",
)
DETAIL_PROVENANCE_FIELDS = (
    "source_row_number",
    "dataset_type",
    "source_url",
    "source_version",
    "source_sha256",
    "retrieved_date",
    "source_encoding",
    "verified",
    "eligibility",
    "quarantine_reasons",
)
DATASET_TYPE = "standard_market_price"
CONFIRMATION = "CONFIRM_STANDARD_MARKET_PRICE_BY_HUMAN"
HEX64 = re.compile(r"^[0-9a-f]{64}$")
PLAIN_DECIMAL = re.compile(r"^\d+(?:\.\d+)?$")
GROUPED_DECIMAL = re.compile(r"^\d{1,3}(?:,\d{3})+(?:\.\d+)?$")


@dataclass(frozen=True)
class SourceMetadata:
    source_url: str
    source_version: str
    expected_sha256: str
    retrieved_date: str
    dataset_type: str
    human_verifier: str
    human_verified_at: str
    human_confirmation: str


@dataclass(frozen=True)
class InspectionIssue:
    source_row_number: int
    reason: str


@dataclass(frozen=True)
class InspectionResult:
    source_encoding: str
    row_count: int
    valid_row_count: int
    issues: tuple[InspectionIssue, ...]


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _decode(raw: bytes) -> tuple[str, str]:
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            pass
    raise ValueError("input encoding must be UTF-8 (optionally BOM) or CP949")


def _exact(value: str | None, field: str, row_number: int) -> str:
    if value is None or value == "":
        raise ValueError(f"row {row_number}: missing {field}")
    if value != value.strip() or "\x00" in value:
        raise ValueError(f"row {row_number}: {field} must be preserved as an exact non-blank value")
    return value


def _amount_decimal(value: str | None, field: str, row_number: int) -> Decimal:
    exact = _exact(value, field, row_number)
    if exact.lower() in {"nan", "infinity", "+infinity", "-infinity", "inf", "+inf", "-inf"}:
        raise ValueError(f"row {row_number}: {field} must be a finite non-negative amount")
    if not (PLAIN_DECIMAL.fullmatch(exact) or GROUPED_DECIMAL.fullmatch(exact)):
        raise ValueError(f"row {row_number}: {field} has invalid decimal or thousands grouping")
    candidate = exact.replace(",", "")
    try:
        number = Decimal(candidate)
    except InvalidOperation as exc:
        raise ValueError(f"row {row_number}: {field} is not an exact decimal amount") from exc
    if not number.is_finite() or number < 0:
        raise ValueError(f"row {row_number}: {field} must be a finite non-negative amount")
    return number


def _amount(value: str | None, field: str, row_number: int) -> str:
    return format(_amount_decimal(value, field, row_number), "f")


def _validate_source_identity(
    *, source_url: str, source_version: str, expected_sha256: str,
    retrieved_date: str, dataset_type: str, actual_sha256: str,
) -> None:
    if dataset_type != DATASET_TYPE:
        raise ValueError("dataset_type must be standard_market_price; quantity norms use a separate adapter")
    parsed = urlparse(source_url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("source_url must be an absolute HTTPS URL")
    if not source_version.strip():
        raise ValueError("source_version is required")
    expected = expected_sha256.lower()
    if not HEX64.fullmatch(expected) or expected != actual_sha256:
        raise ValueError("expected_sha256 does not match the input bytes")
    try:
        date.fromisoformat(retrieved_date)
    except ValueError as exc:
        raise ValueError("retrieved_date must be YYYY-MM-DD") from exc


def _validate_metadata(metadata: SourceMetadata, actual_sha256: str) -> None:
    _validate_source_identity(
        source_url=metadata.source_url,
        source_version=metadata.source_version,
        expected_sha256=metadata.expected_sha256,
        retrieved_date=metadata.retrieved_date,
        dataset_type=metadata.dataset_type,
        actual_sha256=actual_sha256,
    )
    try:
        verified_at = datetime.fromisoformat(metadata.human_verified_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("human_verified_at has an invalid ISO date/time") from exc
    if verified_at.tzinfo is None:
        raise ValueError("human_verified_at must include a timezone")
    if not metadata.human_verifier.strip():
        raise ValueError("human_verifier is required")
    if metadata.human_confirmation != CONFIRMATION:
        raise ValueError("explicit human confirmation is required; verification is never inferred")


def inspect_source(raw: bytes) -> InspectionResult:
    """Inspect row eligibility without emitting prices or marking anything verified."""
    text, encoding = _decode(raw)
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    if tuple(reader.fieldnames or ()) != SOURCE_FIELDS:
        raise ValueError(f"input header must exactly equal the verified 10-column schema: {SOURCE_FIELDS!r}")
    issues: list[InspectionIssue] = []
    seen_codes: dict[str, int] = {}
    row_count = 0
    try:
        for row_number, source in enumerate(reader, 2):
            row_count += 1
            reasons: list[str] = []
            if None in source:
                reasons.append("malformed row has extra columns")
            code = source.get("세부공종코드")
            for field in ("최신발표일자", "세부공종코드", "품명", "단위"):
                try:
                    _exact(source.get(field), field, row_number)
                except ValueError as exc:
                    reasons.append(str(exc).split(": ", 1)[-1])
            if code:
                if code in seen_codes:
                    reasons.append(f"duplicate 세부공종코드; first seen at row {seen_codes[code]}")
                else:
                    seen_codes[code] = row_number
            for field in ("재료비", "노무비", "경비", "합계"):
                try:
                    _amount(source.get(field), field, row_number)
                except ValueError as exc:
                    reasons.append(str(exc).split(": ", 1)[-1])
            try:
                material = _amount_decimal(source.get("재료비"), "재료비", row_number)
                labor = _amount_decimal(source.get("노무비"), "노무비", row_number)
                expense = _amount_decimal(source.get("경비"), "경비", row_number)
                total = _amount_decimal(source.get("합계"), "합계", row_number)
                if material + labor + expense != total:
                    reasons.append("component sum differs from 합계; no automatic correction")
            except ValueError:
                pass
            for reason in reasons:
                issues.append(InspectionIssue(row_number, reason))
    except csv.Error as exc:
        raise ValueError(f"malformed CSV: {exc}") from exc
    return InspectionResult(
        source_encoding=encoding,
        row_count=row_count,
        valid_row_count=row_count - len({issue.source_row_number for issue in issues}),
        issues=tuple(issues),
    )


def adapt_rows(raw: bytes, metadata: SourceMetadata) -> tuple[list[dict[str, str]], str]:
    """Validate and normalize one source snapshot without writing a file."""
    actual_sha256 = _sha256(raw)
    _validate_metadata(metadata, actual_sha256)
    text, encoding = _decode(raw)
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    if tuple(reader.fieldnames or ()) != SOURCE_FIELDS:
        raise ValueError(f"input header must exactly equal the verified 10-column schema: {SOURCE_FIELDS!r}")

    rows: list[dict[str, str]] = []
    seen_codes: dict[str, int] = {}
    try:
        for row_number, source in enumerate(reader, 2):
            if None in source:
                raise ValueError(f"row {row_number}: malformed row has extra columns")
            code = _exact(source["세부공종코드"], "세부공종코드", row_number)
            if code in seen_codes:
                raise ValueError(
                    f"row {row_number}: duplicate 세부공종코드 {code!r}; first seen at row {seen_codes[code]}"
                )
            seen_codes[code] = row_number
            material = _amount_decimal(source["재료비"], "재료비", row_number)
            labor = _amount_decimal(source["노무비"], "노무비", row_number)
            expense = _amount_decimal(source["경비"], "경비", row_number)
            total = _amount_decimal(source["합계"], "합계", row_number)
            if material + labor + expense != total:
                raise ValueError(f"row {row_number}: component sum differs from 합계; no automatic correction")
            rows.append(
                {
                    "dataset_type": DATASET_TYPE,
                    "source_row_number": str(row_number),
                    "latest_announcement_date": _exact(source["최신발표일자"], "최신발표일자", row_number),
                    "item_code": code,
                    "item_name": _exact(source["품명"], "품명", row_number),
                    "specification": source["규격"] or "",
                    "unit": _exact(source["단위"], "단위", row_number),
                    "material_cost": format(material, "f"),
                    "labor_cost": format(labor, "f"),
                    "expense_cost": format(expense, "f"),
                    "total_cost": format(total, "f"),
                    "application_condition": source["적용조건"] or "",
                    "currency": "KRW",
                    "source_url": metadata.source_url,
                    "source_version": metadata.source_version,
                    "source_sha256": actual_sha256,
                    "retrieved_date": metadata.retrieved_date,
                    "source_encoding": encoding,
                    "verification_status": "human_confirmed",
                    "verification_method": "explicit_human_confirmation",
                    "human_verifier": metadata.human_verifier,
                    "human_verified_at": metadata.human_verified_at,
                }
            )
    except csv.Error as exc:
        raise ValueError(f"malformed CSV: {exc}") from exc
    if not rows:
        raise ValueError("input contains no price rows")
    return rows, encoding


def adapt_file(input_path: Path, output_path: Path, metadata: SourceMetadata) -> int:
    """Write a UTF-8 CSV only when the requested output path is new."""
    if output_path.exists():
        raise FileExistsError(f"output already exists: {output_path}")
    rows, _ = adapt_rows(input_path.read_bytes(), metadata)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=OUTPUT_FIELDS, extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def _write_csv_exclusive(path: Path, rows: list[dict[str, str]], fieldnames: tuple[str, ...]) -> None:
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames, extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)


def export_unverified_source_detail(
    input_path: Path,
    output_dir: Path,
    *,
    source_url: str,
    source_version: str,
    expected_sha256: str,
    retrieved_date: str,
    dataset_type: str = DATASET_TYPE,
) -> dict[str, object]:
    """Export all source rows and quarantine metadata without approval inference.

    This is a deterministic source-detail export.  It never produces an
    approved master and every emitted record is explicitly ``verified=false``.
    """
    raw = input_path.read_bytes()
    actual_sha256 = _sha256(raw)
    _validate_source_identity(
        source_url=source_url,
        source_version=source_version,
        expected_sha256=expected_sha256,
        retrieved_date=retrieved_date,
        dataset_type=dataset_type,
        actual_sha256=actual_sha256,
    )
    inspection = inspect_source(raw)
    text, encoding = _decode(raw)
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    if tuple(reader.fieldnames or ()) != SOURCE_FIELDS:
        raise ValueError(f"input header must exactly equal the verified 10-column schema: {SOURCE_FIELDS!r}")
    reasons_by_row: dict[int, list[str]] = {}
    for issue in inspection.issues:
        reasons_by_row.setdefault(issue.source_row_number, []).append(issue.reason)

    details: list[dict[str, str]] = []
    quarantine: list[dict[str, str]] = []
    try:
        for row_number, source in enumerate(reader, 2):
            if None in source or set(source) != set(SOURCE_FIELDS):
                raise ValueError(f"row {row_number}: structurally malformed rows cannot be losslessly exported")
            reasons = reasons_by_row.get(row_number, [])
            record = {field: source[field] for field in SOURCE_FIELDS}
            record.update(
                {
                    "source_row_number": str(row_number),
                    "dataset_type": DATASET_TYPE,
                    "source_url": source_url,
                    "source_version": source_version,
                    "source_sha256": actual_sha256,
                    "retrieved_date": retrieved_date,
                    "source_encoding": encoding,
                    "verified": "false",
                    "eligibility": "quarantined" if reasons else "unverified_source_detail",
                    "quarantine_reasons": " | ".join(reasons),
                }
            )
            details.append(record)
            if reasons:
                quarantine.append(record.copy())
    except csv.Error as exc:
        raise ValueError(f"malformed CSV: {exc}") from exc

    output_dir.mkdir(parents=True, exist_ok=False)
    fields = SOURCE_FIELDS + DETAIL_PROVENANCE_FIELDS
    detail_path = output_dir / "source-detail.csv"
    quarantine_csv_path = output_dir / "quarantine.csv"
    quarantine_json_path = output_dir / "quarantine.json"
    _write_csv_exclusive(detail_path, details, fields)
    _write_csv_exclusive(quarantine_csv_path, quarantine, fields)
    with quarantine_json_path.open("x", encoding="utf-8") as stream:
        json.dump(quarantine, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    manifest = {
        "dataset_type": DATASET_TYPE,
        "source_url": source_url,
        "source_version": source_version,
        "source_sha256": actual_sha256,
        "retrieved_date": retrieved_date,
        "source_encoding": encoding,
        "row_count": len(details),
        "quarantined_row_count": len(quarantine),
        "verified": False,
        "approved_master_created": False,
        "outputs": {
            "source-detail.csv": _sha256(detail_path.read_bytes()),
            "quarantine.csv": _sha256(quarantine_csv_path.read_bytes()),
            "quarantine.json": _sha256(quarantine_json_path.read_bytes()),
        },
    }
    with (output_dir / "manifest.json").open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--mode", choices=("human-confirmed", "unverified-source-detail"), default="human-confirmed")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--source-version", required=True)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--retrieved-date", required=True)
    parser.add_argument("--dataset-type", required=True)
    parser.add_argument("--human-verifier")
    parser.add_argument("--human-verified-at")
    parser.add_argument("--human-confirmation")
    args = parser.parse_args()
    if args.mode == "unverified-source-detail":
        if args.output_dir is None:
            parser.error("--output-dir is required for unverified-source-detail")
        export_unverified_source_detail(
            args.input,
            args.output_dir,
            source_url=args.source_url,
            source_version=args.source_version,
            expected_sha256=args.expected_sha256,
            retrieved_date=args.retrieved_date,
            dataset_type=args.dataset_type,
        )
        return 0
    if args.output is None:
        parser.error("--output is required for human-confirmed mode")
    metadata = SourceMetadata(
        source_url=args.source_url,
        source_version=args.source_version,
        expected_sha256=args.expected_sha256,
        retrieved_date=args.retrieved_date,
        dataset_type=args.dataset_type,
        human_verifier=args.human_verifier or "",
        human_verified_at=args.human_verified_at or "",
        human_confirmation=args.human_confirmation or "",
    )
    adapt_file(args.input, args.output, metadata)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
