"""Validate a general BIM property CSV against a local schema without certifying values."""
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

INPUT_FIELDS = (
    "record_id", "property_set", "property_name", "value", "unit", "value_context",
    "crs", "provenance_source", "provenance_hash", "provenance_version", "retrieved_date",
    "equipment_accuracy", "equipment_accuracy_unit", "equipment_accuracy_source", "equipment_accuracy_verified",
)
HASH64 = re.compile(r"^[0-9a-fA-F]{64}$")


def load_schema(path: Path) -> dict[tuple[str, str], dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"property_set", "property_name", "data_type", "unit", "required_for_record"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"schema missing columns: {sorted(missing)}")
        result: dict[tuple[str, str], dict[str, str]] = {}
        for line, row in enumerate(reader, 2):
            key = ((row.get("property_set") or "").strip(), (row.get("property_name") or "").strip())
            if not all(key):
                raise ValueError(f"{path}:{line}: blank property_set/property_name")
            if key in result:
                raise ValueError(f"{path}:{line}: duplicate schema property {key}")
            result[key] = {k: (v or "").strip() for k, v in row.items()}
        return result


def validate_csv(data_path: Path, schema_path: Path) -> dict:
    schema = load_schema(schema_path)
    results: list[dict] = []
    seen: set[tuple[str, str, str, str]] = set()
    present: dict[str, set[tuple[str, str]]] = {}
    with data_path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        missing = set(INPUT_FIELDS) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"data CSV missing columns: {sorted(missing)}")
        for line, row in enumerate(reader, 2):
            item = {field: (row.get(field) or "").strip() for field in INPUT_FIELDS}
            errors: list[str] = []
            unverifiable: list[str] = []
            key = (item["property_set"], item["property_name"])
            definition = schema.get(key)
            if definition is None:
                errors.append("property is absent from local schema")
            if not item["record_id"]:
                errors.append("record_id is required")
            if not item["value"]:
                errors.append("value is required")
            compound = (item["record_id"], *key, item["value_context"])
            if compound in seen:
                errors.append("duplicate record/property/context")
            seen.add(compound)
            if item["value_context"] not in {"design", "operation"}:
                errors.append("value_context must be design or operation")
            if not item["crs"]:
                unverifiable.append("CRS is missing")
            if not item["provenance_source"] or not item["provenance_version"]:
                unverifiable.append("provenance source/version is missing")
            if not HASH64.fullmatch(item["provenance_hash"]):
                unverifiable.append("provenance_hash is not a 64-character SHA-256")
            try:
                date.fromisoformat(item["retrieved_date"])
            except ValueError:
                unverifiable.append("retrieved_date is not YYYY-MM-DD")
            if definition:
                if definition["data_type"] == "number":
                    try:
                        decimal_value(item["value"], "value", nonnegative=False)
                    except (TypeError, ValueError) as exc:
                        errors.append(str(exc))
                    if not item["unit"]:
                        errors.append("numeric value requires an explicit unit")
                    elif definition["unit"] and item["unit"] != definition["unit"]:
                        errors.append(f"unit differs from schema: {item['unit']} != {definition['unit']}")
                elif definition["data_type"] == "date" and item["value"]:
                    try:
                        date.fromisoformat(item["value"])
                    except ValueError:
                        errors.append("date value is not YYYY-MM-DD")
            if item["equipment_accuracy_verified"].lower() != "true":
                unverifiable.append("equipment accuracy is not verified")
            elif not all(item[field] for field in ("equipment_accuracy", "equipment_accuracy_unit", "equipment_accuracy_source")):
                unverifiable.append("verified equipment accuracy metadata is incomplete")
            present.setdefault(item["record_id"], set()).add(key)
            status = "error" if errors else ("unverifiable" if unverifiable else "valid")
            results.append({"line": line, "record_id": item["record_id"], "property_set": key[0], "property_name": key[1], "value_context": item["value_context"], "status": status, "errors": errors, "unverifiable_reasons": unverifiable})

    required_properties = {key for key, value in schema.items() if value["required_for_record"].lower() == "yes"}
    missing_required = {record_id: [f"{key[0]}.{key[1]}" for key in sorted(required_properties - keys)] for record_id, keys in present.items() if required_properties - keys}
    counts = {state: sum(row["status"] == state for row in results) for state in ("valid", "unverifiable", "error")}
    return {"data_file": data_path.name, "data_sha256": file_sha256(data_path), "schema_file": schema_path.name, "schema_sha256": file_sha256(schema_path), "counts": counts, "missing_required": missing_required, "rows": results, "certifies_design_values": False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--schema", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(f"output already exists; choose a new path: {args.output}")
    report = validate_csv(args.csv, args.schema)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 2 if report["counts"]["error"] else (1 if report["counts"]["unverifiable"] or report["missing_required"] else 0)


if __name__ == "__main__":
    raise SystemExit(main())
