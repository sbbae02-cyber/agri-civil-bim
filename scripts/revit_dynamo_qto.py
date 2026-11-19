"""Read material quantities from explicitly supplied Revit/Dynamo elements.

This module never starts a transaction and never enumerates the active document.
The Dynamo node must pass selected elements through ``IN[0]``.  Revit host material
and painted-surface material rows are kept separate to prevent double counting.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Callable, Iterable

SCHEMA_VERSION = "revit-selected-material-qto/v1"


def _identifier(value: Any) -> str:
    if value is None:
        return ""
    for name in ("Value", "IntegerValue"):
        candidate = getattr(value, name, None)
        if candidate is not None:
            return str(candidate)
    return str(value)


def _finite_number(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError("boolean is not a quantity")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("quantity must be finite")
    return result


def _measure(
    getter: Callable[[], Any],
    converter: Callable[[float], Any],
    unit: str,
) -> dict[str, str]:
    try:
        raw = getter()
    except Exception as exc:  # Revit raises for elements/materials without this calculation.
        return {"value": "", "unit": unit, "status": "unsupported", "detail": type(exc).__name__}
    if raw is None:
        return {"value": "", "unit": unit, "status": "missing", "detail": "API returned None"}
    try:
        raw_number = _finite_number(raw)
        converted = _finite_number(converter(raw_number))
    except (TypeError, ValueError, OverflowError) as exc:
        return {"value": "", "unit": unit, "status": "invalid", "detail": str(exc)}
    return {
        "value": format(converted, ".17g"),
        "unit": unit,
        "status": "zero" if converted == 0 else "measured",
        "detail": "",
    }


def _document_provenance(document: Any) -> dict[str, str]:
    title = str(getattr(document, "Title", "") or "")
    pathname = str(getattr(document, "PathName", "") or "")
    return {
        "document_title": title,
        "document_path_identity_sha256": hashlib.sha256(pathname.encode("utf-8")).hexdigest() if pathname else "",
        "document_path_identity_status": "path-string-hash; not file-content hash" if pathname else "unsaved-or-unavailable",
    }


def collect_selected_material_qto(
    selected_elements: Iterable[Any],
    *,
    unwrap: Callable[[Any], Any],
    unit_utils: Any,
    unit_type_id: Any,
    host_version: str = "",
) -> dict[str, Any]:
    """Collect QTO only for ``selected_elements``; no document-wide fallback exists."""
    if selected_elements is None or isinstance(selected_elements, (str, bytes)):
        raise TypeError("selected_elements must be an explicit iterable of Revit elements")
    elements = [unwrap(item) for item in selected_elements]
    if any(element is None for element in elements):
        raise ValueError("selected element is null or could not be unwrapped")

    unique_ids = [str(getattr(element, "UniqueId", "") or "") for element in elements]
    if any(not value for value in unique_ids):
        raise ValueError("every selected element must have a nonblank Revit UniqueId")
    if len(set(unique_ids)) != len(unique_ids):
        raise ValueError("duplicate Revit UniqueId in explicit selection")

    documents = {id(getattr(element, "Document", None)): getattr(element, "Document", None) for element in elements}
    if None in documents.values() or len(documents) != 1:
        raise ValueError("all selected elements must belong to one available document")
    document = next(iter(documents.values()))
    rows: list[dict[str, Any]] = []

    def convert_volume(value: float) -> Any:
        return unit_utils.ConvertFromInternalUnits(value, unit_type_id.CubicMeters)

    def convert_area(value: float) -> Any:
        return unit_utils.ConvertFromInternalUnits(value, unit_type_id.SquareMeters)

    for element in sorted(elements, key=lambda item: str(item.UniqueId)):
        base = {
            "element_unique_id": str(element.UniqueId),
            "element_id": _identifier(getattr(element, "Id", None)),
            "category_id": _identifier(getattr(getattr(element, "Category", None), "Id", None)),
            "category_name": str(getattr(getattr(element, "Category", None), "Name", "") or ""),
            "category_has_material_quantities": getattr(
                getattr(element, "Category", None), "HasMaterialQuantities", None
            ),
        }
        try:
            host_ids = list(element.GetMaterialIds(False))
            paint_ids_all = list(element.GetMaterialIds(True))
        except Exception as exc:
            rows.append({
                **base,
                "material_id": "",
                "material_name": "",
                "material_role": "unavailable",
                "volume": {"value": "", "unit": "m3", "status": "unsupported", "detail": type(exc).__name__},
                "area": {"value": "", "unit": "m2", "status": "unsupported", "detail": type(exc).__name__},
            })
            continue

        host_by_id = {_identifier(value): value for value in host_ids}
        paint_by_id = {_identifier(value): value for value in paint_ids_all}
        # The API exposes host and painted-face materials as separate roles.  The
        # same material ID may validly occur in both sets and must remain two rows.

        if not host_by_id and not paint_by_id:
            category_support = base["category_has_material_quantities"]
            if category_support is False:
                empty_status = "unsupported_category"
                empty_detail = "Category.HasMaterialQuantities is false"
            elif category_support is True:
                empty_status = "missing"
                empty_detail = "supported category returned no material ids"
            else:
                empty_status = "unverifiable"
                empty_detail = "no material ids; category support unavailable"
            rows.append({
                **base,
                "material_id": "",
                "material_name": "",
                "material_role": "none",
                "volume": {"value": "", "unit": "m3", "status": empty_status, "detail": empty_detail},
                "area": {"value": "", "unit": "m2", "status": empty_status, "detail": empty_detail},
            })
            continue

        for material_id_text, material_id in sorted(host_by_id.items()):
            material = document.GetElement(material_id)
            rows.append({
                **base,
                "material_id": material_id_text,
                "material_name": str(getattr(material, "Name", "") or ""),
                "material_role": "host",
                "volume": _measure(lambda: element.GetMaterialVolume(material_id), convert_volume, "m3"),
                "area": _measure(lambda: element.GetMaterialArea(material_id, False), convert_area, "m2"),
            })
        for material_id_text, material_id in sorted(paint_by_id.items()):
            material = document.GetElement(material_id)
            rows.append({
                **base,
                "material_id": material_id_text,
                "material_name": str(getattr(material, "Name", "") or ""),
                "material_role": "paint",
                "volume": {"value": "", "unit": "m3", "status": "not_applicable", "detail": "paint is area-only"},
                "area": _measure(lambda: element.GetMaterialArea(material_id, True), convert_area, "m2"),
            })

    selection_digest = hashlib.sha256("\n".join(sorted(unique_ids)).encode("utf-8")).hexdigest()
    return {
        "schema_version": SCHEMA_VERSION,
        "audit": {
            **_document_provenance(document),
            "selection_scope": "explicit Dynamo IN[0] only",
            "selected_element_count": len(elements),
            "selected_unique_ids_sha256": selection_digest,
            "host_version": str(host_version or ""),
            "transaction_used": False,
            "model_modified": False,
            "volume_unit": "m3",
            "area_unit": "m2",
        },
        "rows": rows,
    }


def write_audit_json(result: dict[str, Any], output: Path) -> None:
    """Write a new audit artifact without replacing an existing file."""
    output = Path(output)
    if output.exists():
        raise FileExistsError(output)
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write("\n")


def _run_dynamo_node() -> Any:
    """Entry point used by a Dynamo Python node; returns data through OUT."""
    import clr  # type: ignore

    clr.AddReference("RevitAPI")
    from Autodesk.Revit.DB import UnitTypeId, UnitUtils  # type: ignore

    try:
        clr.AddReference("RevitServices")
        from RevitServices.Persistence import DocumentManager  # type: ignore

        application = DocumentManager.Instance.CurrentUIApplication.Application
        version = str(application.VersionNumber or "")
    except Exception:
        version = ""
    return collect_selected_material_qto(
        IN[0],  # type: ignore[name-defined]
        unwrap=UnwrapElement,  # type: ignore[name-defined]
        unit_utils=UnitUtils,
        unit_type_id=UnitTypeId,
        host_version=version,
    )


if "IN" in globals():
    OUT = _run_dynamo_node()  # type: ignore[name-defined]
