"""Extract declared IFC quantity sets locally; no geometry or unit is guessed."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

try:
    from .common import file_sha256
except ImportError:
    from common import file_sha256

QUANTITY_ATTRS = {
    "IfcQuantityLength": ("LengthValue", "project length unit"),
    "IfcQuantityArea": ("AreaValue", "project area unit"),
    "IfcQuantityVolume": ("VolumeValue", "project volume unit"),
    "IfcQuantityWeight": ("WeightValue", "project mass unit"),
    "IfcQuantityCount": ("CountValue", "count"),
    "IfcQuantityTime": ("TimeValue", "project time unit"),
}


def extract_declared_quantities(path: Path) -> list[dict[str, str]]:
    try:
        import ifcopenshell
    except ImportError as exc:
        raise RuntimeError("IfcOpenShell is required: install package 'ifcopenshell' in the local environment") from exc
    model = ifcopenshell.open(str(path))
    digest = file_sha256(path)
    rows: list[dict[str, str]] = []
    for relation in model.by_type("IfcRelDefinesByProperties"):
        definition = relation.RelatingPropertyDefinition
        if not definition or not definition.is_a("IfcElementQuantity"):
            continue
        for element in relation.RelatedObjects:
            for quantity in definition.Quantities:
                spec = QUANTITY_ATTRS.get(quantity.is_a())
                if not spec:
                    continue
                attribute, unit_note = spec
                value = getattr(quantity, attribute, None)
                if value is None:
                    continue
                explicit_unit = getattr(quantity, "Unit", None)
                rows.append({
                    "ifc_global_id": str(getattr(element, "GlobalId", "")),
                    "ifc_type": element.is_a(),
                    "element_name": str(getattr(element, "Name", "") or ""),
                    "quantity_set": str(definition.Name or ""),
                    "quantity_name": str(quantity.Name or ""),
                    "value": str(value),
                    "unit": str(explicit_unit) if explicit_unit else "",
                    "unit_status": "explicit" if explicit_unit else unit_note,
                    "source_file": path.name,
                    "source_sha256": digest,
                    "method": "declared IfcElementQuantity",
                })
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ifc", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    rows = extract_declared_quantities(args.ifc)
    fields = ("ifc_global_id", "ifc_type", "element_name", "quantity_set", "quantity_name", "value", "unit", "unit_status", "source_file", "source_sha256", "method")
    with args.output.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
