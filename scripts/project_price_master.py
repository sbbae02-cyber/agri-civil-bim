"""Project an unverified public price source-detail CSV into a controlled candidate/master.

This workcopy never treats a publication date as an effective date.  An approved
master requires an explicit edition selection, effective date, row selection and
human approval metadata.  The source-detail bytes are snapshotted once.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlparse

SOURCE_FIELDS = (
    "최신발표일자", "세부공종코드", "품명", "규격", "단위", "재료비", "노무비",
    "경비", "합계", "적용조건", "source_row_number", "dataset_type", "source_url",
    "source_version", "source_sha256", "retrieved_date", "source_encoding", "verified",
    "eligibility", "quarantine_reasons",
)
MASTER_FIELDS = (
    "item_code", "item_name", "unit", "unit_price", "currency", "source_url",
    "source_sha256", "version", "effective_date", "retrieved_date", "verified",
)
SIDE_FIELDS = SOURCE_FIELDS + (
    "projection_selected", "projection_mode", "selected_edition_id",
    "selected_effective_date", "approval_record_sha256",
)
HEX64 = re.compile(r"^[0-9A-Fa-f]{64}$")
PRICE_TEXT = re.compile(r"^(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?$")
CONFIRMATION = "APPROVE_SELECTED_PRICE_ROWS"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def _load_source(path: Path) -> tuple[bytes, list[dict[str, str]]]:
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if tuple(reader.fieldnames or ()) != SOURCE_FIELDS:
        raise ValueError("source-detail columns/order do not match the verified adapter contract")
    rows = list(reader)
    if not rows:
        raise ValueError("source-detail has no data rows")
    for number, row in enumerate(rows, 2):
        if None in row or any(row[field] is None for field in SOURCE_FIELDS):
            raise ValueError(f"source-detail row {number} has extra or missing columns")
    return raw, rows


def _load_approval(path: Path) -> tuple[bytes, dict[str, object]]:
    raw = path.read_bytes()
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("approval must be UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("approval must be a JSON object")
    return raw, value


def _text(obj: dict[str, object], key: str, *, required: bool = True) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or (required and not value.strip()):
        raise ValueError(f"approval.{key} must be a nonblank string")
    return value.strip()


def _iso_date(value: str, field: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise ValueError(f"{field} must be YYYY-MM-DD") from exc


def _finite_decimal(value: str, field: str) -> str:
    original = value.strip()
    if not PRICE_TEXT.fullmatch(original):
        raise ValueError(f"{field} must use plain digits or three-digit comma grouping")
    cleaned = original.replace(",", "")
    try:
        number = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"{field} must be numeric") from exc
    if not number.is_finite() or number < 0:
        raise ValueError(f"{field} must be finite and nonnegative")
    return format(number, "f")


def _validate_common(approval: dict[str, object], source_sha: str) -> tuple[str, str]:
    mode = _text(approval, "mode")
    if mode not in {"candidate", "approved"}:
        raise ValueError("approval.mode must be candidate or approved")
    expected = _text(approval, "expected_source_detail_sha256")
    if not HEX64.fullmatch(expected) or expected.upper() != source_sha:
        raise ValueError("approval expected source-detail SHA-256 does not match snapshot")
    edition = _text(approval, "selected_edition_id")
    # edition is a human-selected identifier; it is never derived from source_date.
    return mode, edition


def _selected_rows(
    rows: list[dict[str, str]], approval: dict[str, object], mode: str
) -> tuple[list[dict[str, str]], set[str], str]:
    if mode == "candidate":
        if approval.get("effective_date") not in (None, ""):
            raise ValueError("candidate must not claim an effective_date")
        return [], set(), ""

    if _text(approval, "confirmation_token") != CONFIRMATION:
        raise ValueError("approved projection requires the exact confirmation token")
    currency = _text(approval, "currency")
    if currency != "KRW":
        raise ValueError("approval.currency must explicitly be KRW")
    _text(approval, "approved_by")
    approved_at = _text(approval, "approved_at")
    try:
        parsed = datetime.fromisoformat(approved_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("approval.approved_at must be ISO-8601") from exc
    if parsed.tzinfo is None:
        raise ValueError("approval.approved_at must include a timezone")
    effective = _iso_date(_text(approval, "effective_date"), "approval.effective_date")
    ids = approval.get("approved_source_rows")
    if not isinstance(ids, list) or not ids or any(not isinstance(x, str) or not x.strip() for x in ids):
        raise ValueError("approval.approved_source_rows must be a nonempty string list")
    wanted = [x.strip() for x in ids]
    if len(set(wanted)) != len(wanted):
        raise ValueError("approval.approved_source_rows contains duplicates")
    by_id = {row["source_row_number"].strip(): row for row in rows}
    if len(by_id) != len(rows):
        raise ValueError("source-detail source_row_number is not unique")
    missing = set(wanted) - set(by_id)
    if missing:
        raise ValueError("approval selects source rows absent from the snapshot")
    selected = [by_id[x] for x in wanted]
    seen: set[tuple[str, str]] = set()
    source_identities: set[tuple[str, str, str, str]] = set()
    for row in selected:
        if row["eligibility"].strip() != "unverified_source_detail" or row["quarantine_reasons"].strip():
            raise ValueError("approved selection contains a quarantined/ineligible source row")
        if row["verified"].strip().lower() != "false":
            raise ValueError("source-detail verification state must remain false before projection approval")
        code, unit = row["세부공종코드"].strip(), row["단위"].strip()
        if not code or not unit or not row["품명"].strip():
            raise ValueError("approved selection has a blank item code, name, or unit")
        key = (code, unit)
        if key in seen:
            raise ValueError("approved selection has duplicate item_code/unit; choose one edition row")
        seen.add(key)
        components = [_finite_decimal(row[field], f"source-detail {field}")
                      for field in ("재료비", "노무비", "경비")]
        total = _finite_decimal(row["합계"], "source-detail 합계")
        if sum(Decimal(value) for value in components) != Decimal(total):
            raise ValueError("approved selection component costs do not equal 합계")
        source_hash = row["source_sha256"].strip()
        if not HEX64.fullmatch(source_hash):
            raise ValueError("approved selection has an invalid source_sha256")
        parsed_url = urlparse(row["source_url"].strip())
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise ValueError("approved selection has an invalid source_url")
        _iso_date(row["retrieved_date"].strip(), "source-detail retrieved_date")
        if row["dataset_type"].strip() != "standard_market_price":
            raise ValueError("approved selection dataset_type must be standard_market_price")
        if not row["source_version"].strip():
            raise ValueError("approved selection has a blank source_version")
        source_identities.add((row["dataset_type"].strip(), row["source_url"].strip(),
                               source_hash.upper(), row["source_version"].strip()))
    if len(source_identities) != 1:
        raise ValueError("approved selection mixes source URL/hash/version identities")
    return selected, set(wanted), effective


def _csv_bytes(fieldnames: tuple[str, ...], rows: list[dict[str, str]]) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return ("\ufeff" + stream.getvalue()).encode("utf-8")


def _exclusive(path: Path, data: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(data)


def project(source_detail: Path, approval_path: Path, output_dir: Path) -> dict[str, object]:
    if output_dir.exists():
        raise FileExistsError(f"output directory already exists: {output_dir}")
    source_raw, rows = _load_source(source_detail)
    approval_raw, approval = _load_approval(approval_path)
    source_sha, approval_sha = _sha(source_raw), _sha(approval_raw)
    mode, edition = _validate_common(approval, source_sha)
    selected, selected_ids, effective = _selected_rows(rows, approval, mode)

    side_rows = []
    for row in rows:
        is_selected = row["source_row_number"].strip() in selected_ids
        item = dict(row)
        item.update({
            "projection_selected": str(is_selected).lower(),
            "projection_mode": mode,
            "selected_edition_id": edition if mode == "candidate" or is_selected else "",
            "selected_effective_date": effective if is_selected else "",
            "approval_record_sha256": approval_sha,
        })
        side_rows.append(item)
    side_bytes = _csv_bytes(SIDE_FIELDS, side_rows)

    if mode == "candidate":
        candidate_rows = [{
            "item_code": r["세부공종코드"].strip(), "item_name": r["품명"].strip(),
            "unit": r["단위"].strip(), "unit_price": r["합계"].strip(), "currency": "",
            "source_url": r["source_url"].strip(), "source_sha256": r["source_sha256"].strip(),
            "version": edition, "effective_date": "", "retrieved_date": r["retrieved_date"].strip(),
            "verified": "false",
        } for r in rows]
        projected_name = "candidate-projection.csv"
        projected_bytes = _csv_bytes(MASTER_FIELDS, candidate_rows)
    else:
        master_rows = [{
            "item_code": r["세부공종코드"].strip(), "item_name": r["품명"].strip(),
            "unit": r["단위"].strip(), "unit_price": _finite_decimal(r["합계"], "source-detail 합계"),
            "currency": _text(approval, "currency"), "source_url": r["source_url"].strip(),
            "source_sha256": r["source_sha256"].strip(), "version": edition,
            "effective_date": effective, "retrieved_date": r["retrieved_date"].strip(),
            "verified": "true",
        } for r in selected]
        projected_name = "price-master.csv"
        projected_bytes = _csv_bytes(MASTER_FIELDS, master_rows)

    output_dir.mkdir(parents=True)
    projected_path = output_dir / projected_name
    side_path = output_dir / "source-detail-sidecar.csv"
    approval_snapshot_path = output_dir / "approval-snapshot.json"
    _exclusive(projected_path, projected_bytes)
    _exclusive(side_path, side_bytes)
    _exclusive(approval_snapshot_path, approval_raw)
    manifest = {
        "mode": mode, "selected_edition_id": edition,
        "effective_date": effective or None, "source_detail_sha256": source_sha,
        "approval_record_sha256": approval_sha, "source_row_count": len(rows),
        "selected_row_count": len(selected), "calculation_consumable": mode == "approved",
        "publication_date_is_effective_date": False,
        "approval_scope": "local_calculation_selection_not_official_source_certification",
        "outputs": {
            projected_name: {"sha256": _sha(projected_bytes), "bytes": len(projected_bytes)},
            side_path.name: {"sha256": _sha(side_bytes), "bytes": len(side_bytes)},
            approval_snapshot_path.name: {"sha256": approval_sha, "bytes": len(approval_raw)},
        },
    }
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    _exclusive(output_dir / "projection-manifest.json", manifest_bytes)
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-detail", required=True, type=Path)
    parser.add_argument("--approval", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    result = project(args.source_detail, args.approval, args.output_dir)
    print(json.dumps({"mode": result["mode"], "source_row_count": result["source_row_count"],
                      "selected_row_count": result["selected_row_count"],
                      "calculation_consumable": result["calculation_consumable"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
