"""Search public derived standard metadata without treating candidates as certified current clauses.

Candidate mode is discovery only.  Certified-current mode is intentionally narrower:
every result must explicitly declare current, verified, certified, source, provenance,
and abolished=false.  This tool never infers those claims from filenames, dates, row
counts, or a manifest's latest flag.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any


PROHIBITED_CERTIFIED_CODES = {"KDS674550"}
DISPLAY_FIELDS = (
    "code", "version", "edition", "clause_id", "title", "chapter", "role",
    "snippet", "abolished", "current", "verified", "certified", "source", "provenance",
)


def _meaningful_source(value: Any) -> bool:
    """Accept legacy non-blank strings or a typed source object with a URL."""
    if isinstance(value, str):
        return bool(value.strip())
    return isinstance(value, dict) and isinstance(value.get("url"), str) and bool(value["url"].strip())


def _meaningful_provenance(value: Any) -> bool:
    """A provenance object needs an identifier and a SHA-256, not merely any key."""
    if isinstance(value, str):
        return bool(value.strip())
    if not isinstance(value, dict):
        return False
    identifier = value.get("manifest_id", value.get("record_id"))
    digest = value.get("sha256")
    return isinstance(identifier, str) and bool(identifier.strip()) and isinstance(digest, str) and bool(re.fullmatch(r"[0-9a-fA-F]{64}", digest))


def normalized_code(value: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper()) if isinstance(value, str) else ""


def _records(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        records = payload
    elif isinstance(payload, dict):
        records = payload.get("records", payload.get("candidates", payload.get("files")))
    else:
        raise ValueError("input must be an object or array")
    if not isinstance(records, list) or not records:
        raise ValueError("input must contain a non-empty records, candidates, or files array")
    if not all(isinstance(record, dict) for record in records):
        raise ValueError("every input record must be an object")
    return records


def _searchable(record: dict[str, Any]) -> str:
    return " ".join(str(record.get(field, "")) for field in ("code", "title", "chapter", "clause_id", "snippet")).casefold()


def candidate_search(records: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    phrase = query.strip().casefold()
    if not phrase:
        raise ValueError("query must be non-blank")
    return [record for record in records if phrase in _searchable(record)]


def is_certified_current(record: dict[str, Any]) -> bool:
    code = record.get("code")
    return (
        isinstance(code, str)
        and normalized_code(code) not in PROHIBITED_CERTIFIED_CODES
        and record.get("abolished") is False
        and record.get("current") is True
        and record.get("verified") is True
        and record.get("certified") is True
        and _meaningful_source(record.get("source"))
        and _meaningful_provenance(record.get("provenance"))
    )


def certified_current_search(records: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    return [record for record in candidate_search(records, query) if is_certified_current(record)]


def display_record(record: dict[str, Any]) -> dict[str, Any]:
    return {field: record[field] for field in DISPLAY_FIELDS if field in record}


def search(payload: Any, query: str, mode: str) -> dict[str, Any]:
    records = _records(payload)
    if mode == "candidate":
        matches = candidate_search(records, query)
        status = "candidate_only_not_current_certification"
    elif mode == "certified-current":
        matches = certified_current_search(records, query)
        status = "claimed_metadata_gate_not_source_certification"
    else:
        raise ValueError("mode must be candidate or certified-current")
    return {
        "tool": "standard_clause_search",
        "mode": mode,
        "query": query.strip(),
        "input_record_count": len(records),
        "match_count": len(matches),
        "status": status,
        "metadata_claim_rule": "certified-current requires explicit current=true, verified=true, certified=true, meaningful source/provenance, abolished=false",
        "prohibited_certified_codes": sorted(PROHIBITED_CERTIFIED_CODES),
        "results": [display_record(record) for record in matches],
        "limitations": [
            "candidate row counts and claimed metadata are not accuracy, currency, or source certification",
            "this tool does not open or interpret standard originals",
            "certified-current metadata is an input claim that still requires source review before design use",
        ],
    }


def _same_path(left: Path, right: Path) -> bool:
    return os.path.normcase(str(left.resolve(strict=False))) == os.path.normcase(str(right.resolve(strict=False)))


def run(input_path: Path, query: str, mode: str, output_path: Path) -> dict[str, Any]:
    if not query.strip():
        raise ValueError("query must be non-blank")
    if _same_path(input_path, output_path):
        raise ValueError("input and output paths must be distinct")
    if output_path.exists():
        raise FileExistsError("refusing to overwrite existing output")
    try:
        payload = json.loads(input_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("input is not valid UTF-8 JSON") from exc
    result = search(payload, query, mode)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--query", required=True)
    parser.add_argument("--mode", choices=("candidate", "certified-current"), required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = run(args.input, args.query, args.mode, args.output)
    print(json.dumps({"mode": result["mode"], "match_count": result["match_count"], "status": result["status"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
