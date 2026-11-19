"""Validate an explicit Station/date/IFC-GlobalId construction-sequence sidecar.

This is a traceability and viewer-filter contract.  It neither detects clashes
from geometry nor derives construction safety, work quantities, coordinates, or
schedule dates.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from datetime import date
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "agri-civil-bim/construction-sequence/v1"
ISSUE_KINDS = frozenset({"interference", "safety"})
ISSUE_STATUSES = frozenset({"open", "resolved", "unverified"})


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _nonblank(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a nonblank string")
    return value.strip()


def _number(value: object, field: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a finite number")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{field} must be a finite number") from exc
    if not math.isfinite(result):
        raise ValueError(f"{field} must be a finite number")
    return result


def _date(value: object, field: str) -> str:
    text = _nonblank(value, field)
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO calendar date") from exc


def _guid_list(value: object, field: str) -> list[str]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"{field} must be a non-empty list")
    result = [_nonblank(item, f"{field} item") for item in value]
    if len(result) != len(set(result)):
        raise ValueError(f"{field} must not contain duplicate GlobalId values")
    return result


def _coordinate_reference(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ValueError("coordinate_reference must be an object")
    if value.get("status") != "verified":
        raise ValueError("coordinate_reference.status must be exactly 'verified'")
    return {
        "status": "verified",
        "reference_id": _nonblank(value.get("reference_id"), "coordinate_reference.reference_id"),
    }


def _issues(value: object, sequence_id: str, used_issue_ids: set[str]) -> list[dict[str, str]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"sequences[{sequence_id}].issues must be a list")
    rows: list[dict[str, str]] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise ValueError(f"sequences[{sequence_id}].issues[{index}] must be an object")
        issue_id = _nonblank(item.get("issue_id"), "issue_id")
        if issue_id in used_issue_ids:
            raise ValueError("each issue_id may occur in only one sequence record")
        used_issue_ids.add(issue_id)
        kind = item.get("kind")
        status = item.get("status")
        if kind not in ISSUE_KINDS or status not in ISSUE_STATUSES:
            raise ValueError("issue kind/status is outside the explicit contract")
        rows.append({
            "issue_id": issue_id,
            "kind": kind,
            "status": status,
            "evidence_id": _nonblank(item.get("evidence_id"), "evidence_id"),
        })
    return rows


def validate_sidecar(payload: object, *, available_guids: Iterable[str] | None = None) -> dict[str, Any]:
    """Return a normalized sidecar or reject ambiguous/incomplete records."""
    if not isinstance(payload, dict):
        raise ValueError("sidecar root must be a JSON object")
    if payload.get("schema") != SCHEMA:
        raise ValueError(f"schema must equal {SCHEMA}")
    classification = payload.get("data_classification")
    if classification not in {"synthetic", "approved_public", "internal_local"}:
        raise ValueError("data_classification must be synthetic, approved_public, or internal_local")
    result: dict[str, Any] = {
        "schema": SCHEMA,
        "data_classification": classification,
        "coordinate_reference": _coordinate_reference(payload.get("coordinate_reference")),
        "sequences": [],
    }
    sequences = payload.get("sequences")
    if not isinstance(sequences, list) or not sequences:
        raise ValueError("sequences must be a non-empty list")
    valid: set[str] | None = None
    if available_guids is not None:
        available = list(available_guids)
        valid = set(available)
        if len(valid) != len(available):
            raise ValueError("IFC viewer input contains duplicate GlobalId values")
    used_ids: set[str] = set()
    used_guids: set[str] = set()
    used_issue_ids: set[str] = set()
    for index, item in enumerate(sequences):
        if not isinstance(item, dict):
            raise ValueError(f"sequences[{index}] must be an object")
        sequence_id = _nonblank(item.get("sequence_id"), f"sequences[{index}].sequence_id")
        if sequence_id in used_ids:
            raise ValueError("sequences must not contain duplicate sequence_id values")
        used_ids.add(sequence_id)
        station_start = _number(item.get("station_start"), f"sequences[{index}].station_start")
        station_end = _number(item.get("station_end"), f"sequences[{index}].station_end")
        if station_start > station_end:
            raise ValueError(f"sequences[{index}] station_start must not exceed station_end")
        start_date = _date(item.get("start_date"), f"sequences[{index}].start_date")
        end_date = _date(item.get("end_date"), f"sequences[{index}].end_date")
        if start_date > end_date:
            raise ValueError(f"sequences[{index}] start_date must not be after end_date")
        element_guids = _guid_list(item.get("element_guids"), f"sequences[{index}].element_guids")
        duplicate_guids = set(element_guids) & used_guids
        if duplicate_guids:
            raise ValueError("each GlobalId may occur in only one sequence record")
        used_guids.update(element_guids)
        if valid is not None and not set(element_guids).issubset(valid):
            raise ValueError("sidecar includes GlobalId absent from the IFC viewer input")
        result["sequences"].append({
            "sequence_id": sequence_id,
            "station_start": station_start,
            "station_end": station_end,
            "start_date": start_date,
            "end_date": end_date,
            "element_guids": element_guids,
            "issues": _issues(item.get("issues"), sequence_id, used_issue_ids),
        })
    return result


def active_guids(sidecar: dict[str, Any], as_of: str) -> list[str]:
    """Return only records whose explicit date window contains as_of."""
    checked = _date(as_of, "as_of")
    return sorted(
        guid
        for row in sidecar["sequences"]
        if row["start_date"] <= checked <= row["end_date"]
        for guid in row["element_guids"]
    )


def read_sidecar(path: Path, *, available_guids: Iterable[str] | None = None) -> dict[str, Any]:
    snapshot = path.read_bytes()
    try:
        raw = json.loads(snapshot.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("sidecar must be UTF-8 JSON") from exc
    result = validate_sidecar(raw, available_guids=available_guids)
    result["source_sha256"] = sha256_bytes(snapshot)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="sidecar JSON; read only")
    parser.add_argument("--as-of", required=True, help="ISO date used only for explicit active-window filtering")
    args = parser.parse_args()
    schedule = read_sidecar(args.input)
    print(json.dumps({"source_sha256": schedule["source_sha256"], "active_guids": active_guids(schedule, args.as_of)}, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
