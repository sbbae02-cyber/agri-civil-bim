"""Attach explicitly unapproved DEEP properties to a local IFC working copy."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Sequence

from scripts import maintenance_ifc

PSET = "CustomDeepProperties_UNAPPROVED"
PSET_STATUS = "CUSTOM_UNAPPROVED_NOT_IFC_STANDARD_OR_EMPLOYER_APPROVED"
FIELDS = ("value", "unit", "context", "source", "verification_status")
RECORD_KEYS = ("name", *FIELDS)
Record = tuple[str, str, str, str, str, str]


@dataclass(frozen=True)
class FrozenRecords:
    """Validated records and provenance derived from one immutable byte snapshot."""

    records: tuple[Record, ...]
    raw_bytes: bytes
    snapshot_sha256: str
    snapshot_bytes: int
    source_id: str

# Default fixture only. Actual-input mode requires an explicit records JSON file.
RECORDS: tuple[Record, ...] = (
    ("Sensor.Sensor_ID", "SYNTHETIC_SENSOR_001", "", "operation", "synthetic_fixture_generator", "synthetic_only"),
    ("Sensor.Location_Description", "", "", "operation", "", "U"),
    ("Sensor.Communication_Method", "", "", "operation", "", "U"),
    ("Survey.Scan_Date", "", "", "operation", "", "U"),
    ("Survey.Equipment", "", "", "operation", "", "U"),
    ("Survey.Accuracy", "", "", "operation", "", "U"),
    ("Survey.CRS", "", "", "operation", "", "U"),
    ("Survey.Vertical_Datum", "", "", "operation", "", "U"),
    ("Asset.Installation_Date", "", "", "design", "", "U"),
    ("Asset.Manufacturer", "", "", "design", "", "U"),
    ("Asset.Warranty_Expiry", "", "", "design", "", "U"),
    ("WaterQuality.Source", "", "", "operation", "", "U"),
    ("PumpOperation.Operation_Start_Water_Level", "", "", "design", "", "U"),
    ("PumpOperation.Operation_Start_Water_Level", "", "", "operation", "", "U"),
    ("PumpOperation.Operation_Stop_Water_Level", "", "", "design", "", "U"),
    ("PumpOperation.Operation_Stop_Water_Level", "", "", "operation", "", "U"),
    ("PumpOperation.Emergency_Sequence", "", "", "design", "", "U"),
    ("PumpOperation.Emergency_Sequence", "", "", "operation", "", "U"),
    ("IrrigationBefore.Benefited_Area", "", "", "design", "", "U"),
    ("IrrigationBefore.Crop", "", "", "design", "", "U"),
    ("IrrigationBefore.Water_Demand", "", "", "design", "", "U"),
    ("IrrigationAfter.Benefited_Area", "", "", "design", "", "U"),
    ("IrrigationAfter.Crop", "", "", "design", "", "U"),
    ("IrrigationAfter.Water_Demand", "", "", "design", "", "U"),
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _numbers(values: object, label: str) -> tuple[str, ...]:
    if values is None:
        raise ValueError(f"{label} is required")
    try:
        result = tuple(format(float(value), ".17g") for value in values)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must contain numbers") from exc
    if any(value in {"nan", "inf", "-inf"} for value in result):
        raise ValueError(f"{label} must contain finite numbers")
    return result


def _optional_direction(relative: Any, attribute: str) -> tuple[str, ...] | None:
    direction = getattr(relative, attribute, None)
    if direction is None:
        return None
    return _numbers(getattr(direction, "DirectionRatios", None), attribute)


def _placement(element: Any) -> dict[str, object]:
    """Capture recursive IfcLocalPlacement translation and orientation state."""
    seen: set[int] = set()

    def visit(placement: Any) -> dict[str, object] | None:
        if placement is None:
            return None
        marker = id(placement)
        if marker in seen:
            raise ValueError("cyclic local placement chain")
        seen.add(marker)
        if not placement.is_a("IfcLocalPlacement"):
            raise ValueError("target placement must be IfcLocalPlacement")
        relative = getattr(placement, "RelativePlacement", None)
        if relative is None or not relative.is_a("IfcAxis2Placement3D"):
            raise ValueError("target must use IfcAxis2Placement3D")
        location = getattr(relative, "Location", None)
        signature: dict[str, object] = {
            "type": "IfcLocalPlacement",
            "relative_type": "IfcAxis2Placement3D",
            "location": _numbers(getattr(location, "Coordinates", None), "Location.Coordinates"),
            "axis": _optional_direction(relative, "Axis"),
            "ref_direction": _optional_direction(relative, "RefDirection"),
            "parent": visit(getattr(placement, "PlacementRelTo", None)),
        }
        seen.remove(marker)
        return signature

    placement = getattr(element, "ObjectPlacement", None)
    if placement is None:
        raise ValueError("target must have an explicit local placement")
    result = visit(placement)
    assert result is not None
    return result


def create_synthetic_input(output: Path) -> None:
    """Create a geometry-free synthetic pump with recursive explicit placement."""
    maintenance_ifc._ensure_new_output(output, "synthetic IFC input")
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory) / "base.ifc"
        maintenance_ifc.create_synthetic_pump_ifc(base)
        model, _ = maintenance_ifc._open_frozen_ifc(base)
        target = maintenance_ifc._find_target(model)
        parent_point = model.create_entity("IfcCartesianPoint", Coordinates=(100.0, 200.0, 300.0))
        parent_axis = model.create_entity(
            "IfcAxis2Placement3D", Location=parent_point,
            Axis=model.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
            RefDirection=model.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0)),
        )
        parent = model.create_entity("IfcLocalPlacement", RelativePlacement=parent_axis)
        point = model.create_entity("IfcCartesianPoint", Coordinates=(10.0, 20.0, 30.0))
        axis = model.create_entity(
            "IfcAxis2Placement3D", Location=point,
            Axis=model.create_entity("IfcDirection", DirectionRatios=(0.0, 1.0, 0.0)),
            RefDirection=model.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0)),
        )
        target.ObjectPlacement = model.create_entity(
            "IfcLocalPlacement", PlacementRelTo=parent, RelativePlacement=axis
        )
        maintenance_ifc._publish_new_ifc(model, output)


def _validate_records(records: Sequence[Sequence[object]]) -> tuple[Record, ...]:
    if isinstance(records, (str, bytes)) or not records:
        raise ValueError("records must be a non-empty sequence")
    checked: list[Record] = []
    identities: set[tuple[str, str]] = set()
    for index, raw in enumerate(records, 1):
        if isinstance(raw, (str, bytes)) or len(raw) != len(RECORD_KEYS):
            raise ValueError(f"record {index} must have exactly {len(RECORD_KEYS)} fields")
        if not all(isinstance(value, str) and "\x00" not in value for value in raw):
            raise ValueError(f"record {index} fields must be NUL-free strings")
        record = tuple(raw)  # type: ignore[assignment]
        name, _, _, context, _, status = record
        if not name or not context or not status:
            raise ValueError(f"record {index} name, context, and verification_status are required")
        identity = (name, context)
        if identity in identities:
            raise ValueError(f"duplicate record identity: {name!r} / {context!r}")
        identities.add(identity)
        checked.append(record)
    return tuple(checked)


def _safe_source_id(value: str) -> str:
    if (
        not isinstance(value, str) or not value.strip() or len(value) > 128
        or value != value.strip() or any(ord(char) < 32 for char in value)
        or "/" in value or "\\" in value
    ):
        raise ValueError("records source ID must be a non-empty path-free string of at most 128 characters")
    return value


def _records_from_bytes(raw_bytes: bytes) -> tuple[Record, ...]:
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("records JSON must be valid UTF-8 JSON") from exc
    if not isinstance(payload, dict) or set(payload) != {"records"} or not isinstance(payload["records"], list):
        raise ValueError("records JSON must be an object containing only a records list")
    rows: list[tuple[object, ...]] = []
    for index, item in enumerate(payload["records"], 1):
        if not isinstance(item, dict) or set(item) != set(RECORD_KEYS):
            raise ValueError(f"records[{index}] must contain exactly: {', '.join(RECORD_KEYS)}")
        rows.append(tuple(item[key] for key in RECORD_KEYS))
    return _validate_records(rows)


def freeze_records_bytes(raw_bytes: bytes, *, source_id: str) -> FrozenRecords:
    if not isinstance(raw_bytes, bytes):
        raise TypeError("records snapshot must be bytes")
    checked_source_id = _safe_source_id(source_id)
    records = _records_from_bytes(raw_bytes)
    return FrozenRecords(
        records=records,
        raw_bytes=raw_bytes,
        snapshot_sha256=hashlib.sha256(raw_bytes).hexdigest().upper(),
        snapshot_bytes=len(raw_bytes),
        source_id=checked_source_id,
    )


def load_records(path: Path, *, source_id: str = "records-json") -> FrozenRecords:
    """Read a records file exactly once and bind parsing to those same bytes."""
    return freeze_records_bytes(path.read_bytes(), source_id=source_id)


def _validate_frozen_records(value: FrozenRecords) -> FrozenRecords:
    if not isinstance(value, FrozenRecords):
        raise ValueError("actual-input mode requires a FrozenRecords snapshot with provenance")
    rebuilt = freeze_records_bytes(value.raw_bytes, source_id=value.source_id)
    if rebuilt != value:
        raise ValueError("records snapshot provenance does not match its frozen bytes")
    return value


def _flatten_records(records: Sequence[Sequence[object]]) -> dict[str, str]:
    checked = _validate_records(records)
    values = {"PropertySetStatus": PSET_STATUS}
    for index, record in enumerate(checked, 1):
        name, *parts = record
        prefix = f"R{index:03d}.{name}"
        for field, value in zip(FIELDS, parts, strict=True):
            key = f"{prefix}.{field}"
            if key in values:
                raise ValueError(f"duplicate flattened property name: {key}")
            values[key] = value
    return values


def _add_pset(model: Any, element: Any, values: dict[str, str]) -> None:
    properties = [
        model.create_entity("IfcPropertySingleValue", Name=name,
                            NominalValue=model.create_entity("IfcText", value))
        for name, value in values.items()
    ]
    pset = model.create_entity("IfcPropertySet", GlobalId=maintenance_ifc._gid(),
                               Name=PSET, HasProperties=properties)
    model.create_entity("IfcRelDefinesByProperties", GlobalId=maintenance_ifc._gid(),
                        RelatedObjects=[element], RelatingPropertyDefinition=pset)


def _read_pset(element: Any) -> dict[str, str]:
    matches = []
    for relation in getattr(element, "IsDefinedBy", ()):
        definition = getattr(relation, "RelatingPropertyDefinition", None)
        if definition and definition.is_a("IfcPropertySet") and definition.Name == PSET:
            matches.append(definition)
    if len(matches) != 1:
        raise ValueError("custom DEEP Pset must exist exactly once")
    properties = list(matches[0].HasProperties)
    names = [prop.Name for prop in properties]
    if len(names) != len(set(names)):
        raise ValueError("custom DEEP Pset contains duplicate property names")
    if any(getattr(prop, "NominalValue", None) is None for prop in properties):
        raise ValueError("custom DEEP Pset property has no value")
    return {prop.Name: str(prop.NominalValue.wrappedValue) for prop in properties}


def _target(model: Any, element_id: str | None, *, synthetic_only: bool) -> Any:
    if element_id is None:
        if not synthetic_only:
            raise ValueError("actual-input mode requires an explicit element GlobalId")
        return maintenance_ifc._find_target(model)
    if not isinstance(element_id, str) or not element_id.strip():
        raise ValueError("element GlobalId must be a non-empty string")
    try:
        target = model.by_guid(element_id)
    except Exception as exc:
        raise ValueError("element GlobalId was not found") from exc
    if target is None:
        raise ValueError("element GlobalId was not found")
    return target


def _publish_pair(staged_ifc: Path, staged_manifest: Path, output_ifc: Path, manifest_path: Path) -> None:
    """Publish a new pair without overwrite; roll back only links created here on failure."""
    output_linked = False
    manifest_linked = False
    try:
        os.link(staged_ifc, output_ifc)
        output_linked = True
        os.link(staged_manifest, manifest_path)
        manifest_linked = True
    except Exception:
        if manifest_linked and manifest_path.exists() and os.path.samefile(staged_manifest, manifest_path):
            manifest_path.unlink()
        if output_linked and output_ifc.exists() and os.path.samefile(staged_ifc, output_ifc):
            output_ifc.unlink()
        raise


def attach_and_verify(
    input_ifc: Path,
    output_ifc: Path,
    manifest_path: Path,
    *,
    records: Sequence[Sequence[object]] | FrozenRecords = RECORDS,
    element_id: str | None = None,
    synthetic_only: bool = True,
) -> dict[str, object]:
    if len({input_ifc.resolve(), output_ifc.resolve(), manifest_path.resolve()}) != 3:
        raise ValueError("input, output, and manifest paths must differ")
    maintenance_ifc._ensure_new_output(output_ifc, "IFC output")
    maintenance_ifc._ensure_new_output(manifest_path, "manifest")
    frozen_records: FrozenRecords | None = None
    if synthetic_only:
        if isinstance(records, FrozenRecords):
            checked_records = records.records
        else:
            checked_records = _validate_records(records)
    else:
        frozen_records = _validate_frozen_records(records)  # type: ignore[arg-type]
        checked_records = frozen_records.records
    model, input_snapshot_hash = maintenance_ifc._open_frozen_ifc(input_ifc)
    target = _target(model, element_id, synthetic_only=synthetic_only)
    input_guid, input_placement = target.GlobalId, _placement(target)
    for relation in getattr(target, "IsDefinedBy", ()):
        definition = getattr(relation, "RelatingPropertyDefinition", None)
        if definition and definition.is_a("IfcPropertySet") and definition.Name == PSET:
            raise ValueError("custom DEEP Pset already exists")
    expected = _flatten_records(checked_records)
    _add_pset(model, target, expected)

    output_ifc.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    with (
        tempfile.TemporaryDirectory(dir=output_ifc.parent) as output_directory,
        tempfile.TemporaryDirectory(dir=manifest_path.parent) as manifest_directory,
    ):
        staged_ifc = Path(output_directory) / "output.pending.ifc"
        model.write(str(staged_ifc))
        output_model, output_snapshot_hash = maintenance_ifc._open_frozen_ifc(staged_ifc)
        output_target = _target(output_model, input_guid, synthetic_only=synthetic_only)
        actual = _read_pset(output_target)
        output_placement = _placement(output_target)
        result: dict[str, object] = {
            "synthetic_only": synthetic_only,
            "custom_pset": PSET,
            "property_set_status": PSET_STATUS,
            "official_ifc_standard_pset": False,
            "employer_approved": False,
            "record_count": len(checked_records),
            "input_snapshot_sha256": input_snapshot_hash.upper(),
            "output_snapshot_sha256": output_snapshot_hash.upper(),
            "input_global_id": input_guid,
            "output_global_id": output_target.GlobalId,
            "guid_preserved": input_guid == output_target.GlobalId,
            "input_placement": input_placement,
            "output_placement": output_placement,
            "placement_preserved": input_placement == output_placement,
            "properties_roundtrip_exact": actual == expected,
            "blank_u_records_preserved": all(
                actual[f"R{index:03d}.{record[0]}.value"] == ""
                and actual[f"R{index:03d}.{record[0]}.verification_status"] == "U"
                for index, record in enumerate(checked_records, 1) if record[-1] == "U"
            ),
            "input_unchanged": _sha(input_ifc) == input_snapshot_hash.upper(),
        }
        if frozen_records is not None:
            result.update({
                "records_snapshot_sha256": frozen_records.snapshot_sha256,
                "records_snapshot_bytes": frozen_records.snapshot_bytes,
                "records_source_id": frozen_records.source_id,
            })
        required = ("guid_preserved", "placement_preserved", "properties_roundtrip_exact",
                    "blank_u_records_preserved", "input_unchanged")
        if not all(result[key] for key in required):
            raise RuntimeError("IFC DEEP property roundtrip verification failed")
        staged_manifest = Path(manifest_directory) / "manifest.pending.json"
        staged_manifest.write_text(
            json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8", newline="\n",
        )
        _publish_pair(staged_ifc, staged_manifest, output_ifc, manifest_path)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--synthetic-input", type=Path)
    inputs.add_argument("--input-ifc", type=Path)
    parser.add_argument("--records-json", type=Path)
    parser.add_argument("--records-source-id", default="records-json")
    parser.add_argument("--element-id")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    args = parser.parse_args()

    synthetic_only = args.synthetic_input is not None
    if synthetic_only:
        if args.records_json is not None or args.element_id is not None or args.records_source_id != "records-json":
            parser.error("synthetic fixture mode uses built-in records and target")
        input_ifc = args.synthetic_input
        create_synthetic_input(input_ifc)
        records = RECORDS
        element_id = None
    else:
        if args.records_json is None or args.element_id is None:
            parser.error("actual-input mode requires --records-json and --element-id")
        input_ifc = args.input_ifc
        records = load_records(args.records_json, source_id=args.records_source_id)
        element_id = args.element_id

    result = attach_and_verify(
        input_ifc, args.output, args.manifest, records=records,
        element_id=element_id, synthetic_only=synthetic_only,
    )
    print(json.dumps({key: result[key] for key in (
        "synthetic_only", "record_count", "guid_preserved", "placement_preserved",
        "properties_roundtrip_exact", "blank_u_records_preserved", "input_unchanged")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
