"""Attach an unapproved custom inspection record to a synthetic IFC4 pump.

This tool uses a custom property set, not an IFC standard Pset or an employer-
approved information requirement. It never assigns a condition grade.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

import ifcopenshell
import ifcopenshell.guid

CUSTOM_PSET = "CustomInspectionRecord_UNAPPROVED"
TARGET = {
    "ifc_class": "IfcPump",
    "scope": "기계",
    "target": "펌프",
    "items": "작동;누수;부식;도장;진동;소음;마모",
}
SOURCE = {
    "source_key": "MAFRA-MGMT-595-2026-05-28/APPENDIX-2",
    "source_document_sha256": "5293458810037f3d92f823c6ef16b29ba7fbfeff4c28407db2b321b4479ebea7",
    "source_url": "https://www.mafra.go.kr/bbs/home/877/597652/download.do",
    "source_status": "official_document_hash_linked;_not_employer_approved_pset",
}
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _gid() -> str:
    return ifcopenshell.guid.new()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _open_frozen_ifc(path: Path) -> tuple[Any, str]:
    """Parse a private byte snapshot so provenance cannot follow a later path mutation."""
    snapshot = path.read_bytes()
    snapshot_hash = hashlib.sha256(snapshot).hexdigest()
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".ifc", delete=False) as stream:
            temp_name = stream.name
            stream.write(snapshot)
        return ifcopenshell.open(temp_name), snapshot_hash
    finally:
        if temp_name:
            try:
                Path(temp_name).unlink()
            except FileNotFoundError:
                pass


def _validate_date(value: object) -> str:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        raise ValueError("inspection_date must be YYYY-MM-DD")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("inspection_date must be a real calendar date") from exc
    return value


def _validate_grade(value: object) -> None:
    if value not in (None, ""):
        raise ValueError("condition_grade must remain blank; this tool never assigns a grade")


def _ensure_new_output(path: Path, label: str) -> None:
    if path.exists():
        raise FileExistsError(f"refusing to overwrite existing {label}")


def _publish_new_ifc(model: Any, output: Path) -> None:
    _ensure_new_output(output, "IFC output")
    output.parent.mkdir(parents=True, exist_ok=True)
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".pending", delete=False) as stream:
            temp_name = stream.name
        model.write(temp_name)
        os.link(temp_name, output)
    finally:
        if temp_name:
            try:
                Path(temp_name).unlink()
            except FileNotFoundError:
                pass


def _add_text_pset(model: Any, element: Any, values: dict[str, str]) -> None:
    properties = [
        model.create_entity("IfcPropertySingleValue", Name=name, NominalValue=model.create_entity("IfcText", value))
        for name, value in values.items()
    ]
    pset = model.create_entity("IfcPropertySet", GlobalId=_gid(), Name=CUSTOM_PSET, HasProperties=properties)
    model.create_entity("IfcRelDefinesByProperties", GlobalId=_gid(), RelatedObjects=[element], RelatingPropertyDefinition=pset)


def _find_target(model: Any) -> Any:
    matches = [item for item in model.by_type(TARGET["ifc_class"]) if item.Name == "SYNTHETIC_PUMP_001"]
    if len(matches) != 1:
        raise ValueError("synthetic target pump must exist exactly once")
    return matches[0]


def _has_custom_pset(element: Any) -> bool:
    for relation in getattr(element, "IsDefinedBy", ()):
        definition = getattr(relation, "RelatingPropertyDefinition", None)
        if definition and definition.is_a("IfcPropertySet") and definition.Name == CUSTOM_PSET:
            return True
    return False


def create_synthetic_pump_ifc(output: Path) -> None:
    """Create a geometry-free synthetic IFC4 input; it represents no real asset."""
    _ensure_new_output(output, "synthetic IFC input")
    model = ifcopenshell.file(schema="IFC4")
    origin = model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
    context = model.create_entity(
        "IfcGeometricRepresentationContext",
        ContextIdentifier="Model", ContextType="Model", CoordinateSpaceDimension=3,
        Precision=1e-6, WorldCoordinateSystem=model.create_entity("IfcAxis2Placement3D", Location=origin),
    )
    metre = model.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
    model.create_entity(
        "IfcProject", GlobalId=_gid(), Name="SYNTHETIC_MAINTENANCE_FIXTURE",
        RepresentationContexts=[context], UnitsInContext=model.create_entity("IfcUnitAssignment", Units=[metre]),
    )
    model.create_entity(
        "IfcPump", GlobalId=_gid(), Name="SYNTHETIC_PUMP_001",
        Description="Synthetic only; not a facility asset or approved maintenance record",
        ObjectType="SyntheticMaintenancePump",
    )
    _publish_new_ifc(model, output)


def attach_inspection_record(input_ifc: Path, output_ifc: Path, inspection_date: object, condition_grade: object = None) -> dict[str, str]:
    """Attach only the explicit custom record and publish a new IFC file."""
    _validate_grade(condition_grade)
    validated_date = _validate_date(inspection_date)
    if input_ifc.resolve() == output_ifc.resolve():
        raise ValueError("input IFC and output IFC must differ")
    _ensure_new_output(output_ifc, "IFC output")
    model, input_snapshot_hash = _open_frozen_ifc(input_ifc)
    target = _find_target(model)
    if _has_custom_pset(target):
        raise ValueError("custom inspection record already exists; refusing to duplicate it")
    values = {
        "PropertySetStatus": "CUSTOM_UNAPPROVED_NOT_IFC_STANDARD_OR_EMPLOYER_APPROVED",
        "SourceKey": SOURCE["source_key"],
        "SourceDocumentSHA256": SOURCE["source_document_sha256"],
        "SourceURL": SOURCE["source_url"],
        "SourceStatus": SOURCE["source_status"],
        "InspectionScope": TARGET["scope"],
        "InspectionTarget": TARGET["target"],
        "InspectionItems": TARGET["items"],
        "InspectionDate": validated_date,
        "InspectionDateStatus": "synthetic_input_not_field_record",
        "ConditionGrade": "",
        "ConditionGradeStatus": "U_NOT_AUTOMATICALLY_ASSIGNED",
        "Inspector": "",
        "InspectorStatus": "not_collected_in_synthetic_fixture",
        "EvidenceRef": "",
        "EvidenceStatus": "U_NOT_PROVIDED",
    }
    _add_text_pset(model, target, values)
    _publish_new_ifc(model, output_ifc)
    return {
        "input_ifc_sha256": input_snapshot_hash,
        "output_ifc_sha256": _sha256(output_ifc),
        "target_global_id": target.GlobalId,
        "custom_pset": CUSTOM_PSET,
        "source_key": SOURCE["source_key"],
    }


def read_custom_record(path: Path) -> dict[str, str]:
    model = ifcopenshell.open(str(path))
    target = _find_target(model)
    for relation in getattr(target, "IsDefinedBy", ()):
        definition = getattr(relation, "RelatingPropertyDefinition", None)
        if definition and definition.is_a("IfcPropertySet") and definition.Name == CUSTOM_PSET:
            return {prop.Name: str(prop.NominalValue.wrappedValue) for prop in definition.HasProperties}
    raise ValueError("custom inspection record was not found")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--synthetic-input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--inspection-date", required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    if args.manifest.exists():
        raise FileExistsError("refusing to overwrite existing manifest")
    if len({args.synthetic_input.resolve(), args.output.resolve(), args.manifest.resolve()}) != 3:
        raise ValueError("synthetic input, IFC output, and manifest paths must differ")
    create_synthetic_pump_ifc(args.synthetic_input)
    result = attach_inspection_record(args.synthetic_input, args.output, args.inspection_date)
    result["roundtrip_fields"] = read_custom_record(args.output)
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    with args.manifest.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
