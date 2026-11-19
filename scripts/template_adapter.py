"""Map the workbook's four-layer input rows to deterministic quantities."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

try:
    from .common import Quantity, decimal_value
    from .quantities import _count_value, average_end_area, catch_basin_quantity, pipe_quantity, rectangular_concrete
except ImportError:
    from common import Quantity, decimal_value
    from quantities import _count_value, average_end_area, catch_basin_quantity, pipe_quantity, rectangular_concrete

EARTHWORK = {"평균단면 토적", "터파기", "되메우기", "잔토"}
WORK_TYPES = EARTHWORK | {"콘크리트", "거푸집", "철근", "흄관", "집수정"}


def _present(value: Any) -> bool:
    return value not in (None, "")


def _source(row: dict[str, Any], reason: str) -> str:
    source = str(row.get("source") or "").strip()
    if not source:
        raise ValueError(f"source is required for {reason}")
    return source


def _multiply(base: Quantity, factor: Decimal, factor_name: str, source: str) -> Quantity:
    return Quantity(base.value * factor, base.unit, f"({base.rule})*{factor_name}",
                    base.inputs | {factor_name: format(factor, "f"), "factor_source": source},
                    base.assumptions + (f"{factor_name} is an explicit project input, not an embedded official coefficient.",))


def _with_row_provenance(quantity: Quantity, work_type: str, row: dict[str, Any]) -> Quantity:
    source = "" if row.get("source") is None else str(row.get("source"))
    has_source = bool(source.strip())
    return Quantity(
        quantity.value,
        quantity.unit,
        quantity.rule,
        quantity.inputs | {
            "work_type": work_type,
            "source": source if has_source else "[미확인]",
            "source_status": "provided_unverified" if has_source else "missing_unverified",
        },
        quantity.assumptions,
    )


def calculate_template_row(row: dict[str, Any]) -> Quantity:
    work_type = str(row.get("work_type") or "").strip()
    if work_type not in WORK_TYPES:
        raise ValueError(f"work_type: unsupported value {work_type!r}")
    count = row.get("count") if _present(row.get("count")) else "1"

    if work_type in EARTHWORK:
        has_areas = _present(row.get("area_start_m2")) or _present(row.get("area_end_m2"))
        if has_areas:
            if not (_present(row.get("area_start_m2")) and _present(row.get("area_end_m2"))):
                raise ValueError("both area_start_m2 and area_end_m2 are required for average-end-area earthwork")
            base = average_end_area(row.get("length_m"), row.get("area_start_m2"), row.get("area_end_m2"))
            n = _count_value(count)
            result = _multiply(base, n, "count", "explicit template count") if n != 1 else base
            return _with_row_provenance(result, work_type, row)
        return _with_row_provenance(
            rectangular_concrete(row.get("length_m"), row.get("width_m"), row.get("depth_height_m"), count),
            work_type,
            row,
        )

    if work_type == "콘크리트":
        base = rectangular_concrete(row.get("length_m"), row.get("width_m"), row.get("depth_height_m"), count)
        if _present(row.get("shape_factor")):
            factor = decimal_value(row.get("shape_factor"), "shape_factor")
            return _with_row_provenance(
                _multiply(base, factor, "shape_factor", _source(row, "shape_factor")), work_type, row
            )
        return _with_row_provenance(base, work_type, row)

    if work_type == "거푸집":
        faces = decimal_value(row.get("shape_factor"), "shape_factor")
        source = _source(row, "formwork face multiplier")
        length = decimal_value(row.get("length_m"), "length_m")
        height = decimal_value(row.get("depth_height_m"), "depth_height_m")
        n = _count_value(count)
        return _with_row_provenance(
            Quantity(length * height * faces * n, "m2", "A=L*H*explicit_face_multiplier*N",
                     {"length_m": format(length, "f"), "depth_height_m": format(height, "f"), "shape_factor": format(faces, "f"), "count": format(n, "f"), "factor_source": source},
                     ("shape_factor is the explicitly scheduled number/equivalent factor of contact faces.", "Openings and reuse are not inferred.")),
            work_type,
            row,
        )

    if work_type == "철근":
        density = decimal_value(row.get("unit_weight_kg_m3"), "unit_weight_kg_m3")
        factor = decimal_value(row.get("shape_factor"), "shape_factor")
        source = _source(row, "reinforcement unit weight and shape factor")
        volume = rectangular_concrete(row.get("length_m"), row.get("width_m"), row.get("depth_height_m"), count)
        return _with_row_provenance(
            Quantity(volume.value * density * factor, "kg", "M=(L*W*H*N)*unit_weight_kg_m3*shape_factor",
                     volume.inputs | {"unit_weight_kg_m3": format(density, "f"), "shape_factor": format(factor, "f"), "coefficient_source": source},
                     ("Both unit_weight_kg_m3 and shape_factor are explicit project inputs.", "No reinforcing ratio, lap, or waste coefficient is embedded.")),
            work_type,
            row,
        )

    if work_type == "흄관":
        return _with_row_provenance(pipe_quantity(row.get("length_m"), count), work_type, row)
    return _with_row_provenance(catch_basin_quantity(count), work_type, row)
