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
import sqlite3
from pathlib import Path
from typing import Any


PROHIBITED_CERTIFIED_CODES = {"KDS674550"}
DISPLAY_FIELDS = (
    "code", "version", "edition", "clause_id", "title", "chapter", "role",
    "snippet", "number", "unit", "line", "abolished", "current", "verified",
    "certified", "source", "provenance", "source_url", "source_sha256",
    "version_status", "notice_date", "notice_date_status", "revision_date_kst",
    "revision_date_kst_status", "effective_date_kst", "effective_date_kst_status",
    "file_hash_status",
)

SQLITE_REQUIRED_COLUMNS = {
    "code", "version", "clause", "title", "number", "unit", "line",
    "source_sha256", "source_url", "certified",
}
SQLITE_OPTIONAL_COLUMNS = {
    "version_status", "notice_date", "notice_date_status", "revision_date_kst",
    "revision_date_kst_status", "effective_date_kst", "effective_date_kst_status",
    "file_hash_status", "abolished", "current", "verified", "source", "provenance",
}
SQLITE_ALLOWED_COLUMNS = SQLITE_REQUIRED_COLUMNS | SQLITE_OPTIONAL_COLUMNS
DEFAULT_SQLITE_LIMIT = 100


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


def search(
    payload: Any,
    query: str,
    mode: str,
    *,
    limit: int | None = None,
    code_filter: str | None = None,
) -> dict[str, Any]:
    records = _records(payload)
    if code_filter:
        wanted = normalized_code(code_filter)
        if not wanted:
            raise ValueError("code filter must contain letters or digits")
        records = [record for record in records if normalized_code(record.get("code")) == wanted]
    if mode == "candidate":
        matches = candidate_search(records, query)
        status = "candidate_only_not_current_certification"
    elif mode == "certified-current":
        matches = certified_current_search(records, query)
        status = "claimed_metadata_gate_not_source_certification"
    else:
        raise ValueError("mode must be candidate or certified-current")
    if limit is not None:
        if isinstance(limit, bool) or limit < 1:
            raise ValueError("limit must be a positive integer")
        returned = matches[:limit]
    else:
        returned = matches
    return {
        "tool": "standard_clause_search",
        "input_format": "json",
        "mode": mode,
        "query": query.strip(),
        "input_record_count": len(records),
        "match_count": len(matches),
        "returned_count": len(returned),
        "limit": limit,
        "code_filter": code_filter,
        "status": status,
        "metadata_claim_rule": "certified-current requires explicit current=true, verified=true, certified=true, meaningful source/provenance, abolished=false",
        "prohibited_certified_codes": sorted(PROHIBITED_CERTIFIED_CODES),
        "results": [display_record(record) for record in returned],
        "limitations": [
            "candidate row counts and claimed metadata are not accuracy, currency, or source certification",
            "this tool does not open or interpret standard originals",
            "certified-current metadata is an input claim that still requires source review before design use",
        ],
    }


def _open_sqlite_read_only(input_path: Path) -> sqlite3.Connection:
    if not input_path.is_file():
        raise ValueError("SQLite input must be an existing file")
    connection = sqlite3.connect(f"{input_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        connection.enable_load_extension(False)
        connection.execute("PRAGMA query_only=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.create_function("normalized_code", 1, normalized_code, deterministic=True)
        connection.create_function(
            "unicode_casefold", 1,
            lambda value: "" if value is None else str(value).casefold(),
            deterministic=True,
        )
    except Exception:
        connection.close()
        raise
    return connection


def _sqlite_columns(connection: sqlite3.Connection) -> list[str]:
    table = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = ? AND name = ?", ("table", "candidates")
    ).fetchone()
    if table is None:
        raise ValueError("SQLite input must contain a candidates table")
    columns = [str(row[1]) for row in connection.execute('PRAGMA table_info("candidates")')]
    missing = sorted(SQLITE_REQUIRED_COLUMNS.difference(columns))
    if missing:
        raise ValueError(f"candidates table is missing required columns: {', '.join(missing)}")
    return columns


def _sqlite_record(row: sqlite3.Row, available: set[str]) -> dict[str, Any]:
    record: dict[str, Any] = {
        "code": row["code"],
        "version": row["version"],
        "clause_id": row["clause"],
        "title": row["title"],
        "number": row["number"],
        "unit": row["unit"],
        "line": row["line"],
        "certified": bool(row["certified"]) if row["certified"] in (0, 1) else False,
        "source_url": row["source_url"],
        "source_sha256": row["source_sha256"],
        "source": {"url": row["source_url"], "verification_status": "unverified"},
        "provenance": {
            "record_id": f"sqlite-candidates-rowid:{row['_rowid_']}",
            "sha256": row["source_sha256"],
            "verification_status": "unverified",
        },
        "version_status": "unverified",
        "notice_date_status": "unverified",
        "revision_date_kst_status": "unverified",
        "effective_date_kst_status": "unverified",
        "file_hash_status": "unverified",
    }
    for name in sorted(SQLITE_OPTIONAL_COLUMNS.intersection(available)):
        value = row[name]
        if name in {"abolished", "current", "verified"}:
            if value in (0, 1):
                record[name] = bool(value)
        elif name in {"source", "provenance"}:
            if isinstance(value, str):
                try:
                    record[name] = json.loads(value)
                except json.JSONDecodeError:
                    record[name] = value
            else:
                record[name] = value
        elif name.endswith("_status"):
            record[name] = value if isinstance(value, str) and value.strip() else "unverified"
        else:
            record[name] = value
    return record


def search_sqlite(
    input_path: Path,
    query: str,
    mode: str,
    *,
    limit: int = DEFAULT_SQLITE_LIMIT,
    code_filter: str | None = None,
) -> dict[str, Any]:
    phrase = query.strip().casefold()
    if not phrase:
        raise ValueError("query must be non-blank")
    if isinstance(limit, bool) or limit < 1:
        raise ValueError("limit must be a positive integer")
    if mode not in {"candidate", "certified-current"}:
        raise ValueError("mode must be candidate or certified-current")
    wanted_code = None
    if code_filter is not None:
        wanted_code = normalized_code(code_filter)
        if not wanted_code:
            raise ValueError("code filter must contain letters or digits")

    connection = _open_sqlite_read_only(input_path)
    try:
        connection.row_factory = sqlite3.Row
        columns = _sqlite_columns(connection)
        available = set(columns)
        selected_columns = [name for name in columns if name in SQLITE_ALLOWED_COLUMNS]
        selected = ["rowid AS _rowid_"] + [f'"{name}"' for name in selected_columns]
        text_predicate = "instr(unicode_casefold(coalesce(code,'') || ' ' || coalesce(title,'') || ' ' || coalesce(clause,'') || ' ' || coalesce(number,'') || ' ' || coalesce(unit,'')), ?) > 0"
        predicates = [text_predicate]
        parameters: list[Any] = [phrase]
        if wanted_code is not None:
            predicates.append("normalized_code(code) = ?")
            parameters.append(wanted_code)
        where = " AND ".join(predicates)
        input_count = int(connection.execute("SELECT count(*) FROM candidates").fetchone()[0])

        explicit_certification_columns = {"abolished", "current", "verified", "source", "provenance"}
        if mode == "certified-current" and not explicit_certification_columns.issubset(available):
            matches: list[dict[str, Any]] = []
            total_matches = 0
        else:
            cursor = connection.execute(
                f"SELECT {', '.join(selected)} FROM candidates WHERE {where} ORDER BY rowid",
                parameters,
            )
            mapped = (_sqlite_record(row, available) for row in cursor)
            if mode == "certified-current":
                all_matches = [record for record in mapped if is_certified_current(record)]
                total_matches = len(all_matches)
                matches = all_matches[:limit]
            else:
                total_matches = int(connection.execute(
                    f"SELECT count(*) FROM candidates WHERE {where}", parameters
                ).fetchone()[0])
                matches = []
                for record in mapped:
                    matches.append(record)
                    if len(matches) >= limit:
                        break
    finally:
        connection.close()

    return {
        "tool": "standard_clause_search",
        "input_format": "sqlite",
        "mode": mode,
        "query": query.strip(),
        "input_record_count": input_count,
        "match_count": total_matches,
        "returned_count": len(matches),
        "limit": limit,
        "truncated": total_matches > len(matches),
        "code_filter": code_filter,
        "status": "candidate_only_not_current_certification" if mode == "candidate" else "claimed_metadata_gate_not_source_certification",
        "metadata_claim_rule": "certified-current requires explicit current=true, verified=true, certified=true, meaningful source/provenance, abolished=false",
        "prohibited_certified_codes": sorted(PROHIBITED_CERTIFIED_CODES),
        "results": [display_record(record) for record in matches],
        "limitations": [
            "SQLite rows are stored extraction candidates, not certified current clauses",
            "missing currentness, verification, abolition, source, or provenance metadata is never inferred",
            "this tool does not open or interpret standard originals",
        ],
    }


def _same_path(left: Path, right: Path) -> bool:
    return os.path.normcase(str(left.resolve(strict=False))) == os.path.normcase(str(right.resolve(strict=False)))


def run(
    input_path: Path,
    query: str,
    mode: str,
    output_path: Path,
    input_format: str = "json",
    limit: int | None = None,
    code_filter: str | None = None,
) -> dict[str, Any]:
    if not query.strip():
        raise ValueError("query must be non-blank")
    if _same_path(input_path, output_path):
        raise ValueError("input and output paths must be distinct")
    if output_path.exists():
        raise FileExistsError("refusing to overwrite existing output")
    if input_format == "json":
        try:
            payload = json.loads(input_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("input is not valid UTF-8 JSON") from exc
        result = search(payload, query, mode, limit=limit, code_filter=code_filter)
    elif input_format == "sqlite":
        result = search_sqlite(
            input_path, query, mode,
            limit=DEFAULT_SQLITE_LIMIT if limit is None else limit,
            code_filter=code_filter,
        )
    else:
        raise ValueError("input_format must be json or sqlite")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--input-format", choices=("json", "sqlite"), default="json")
    parser.add_argument("--query", required=True)
    parser.add_argument("--mode", choices=("candidate", "certified-current"), required=True)
    parser.add_argument("--code", dest="code_filter")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = run(
        args.input, args.query, args.mode, args.output,
        input_format=args.input_format, limit=args.limit, code_filter=args.code_filter,
    )
    print(json.dumps({
        "mode": result["mode"], "match_count": result["match_count"],
        "returned_count": result["returned_count"], "status": result["status"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
