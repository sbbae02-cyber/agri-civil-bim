"""Unit-explicit quantity calculations. No official coefficients are embedded."""
from __future__ import annotations

import argparse
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

try:
    from .common import Quantity, decimal_value
except ImportError:  # direct script execution
    from common import Quantity, decimal_value


def _inputs(**values: Decimal) -> dict[str, str]:
    return {name: format(value, "f") for name, value in values.items()}


def _count_value(value: Any) -> Decimal:
    count = decimal_value(value, "count")
    if count != count.to_integral_value():
        raise ValueError("count: value must be an integer")
    return count


def average_end_area(length_m: Any, area_start_m2: Any, area_end_m2: Any) -> Quantity:
    length = decimal_value(length_m, "length_m")
    start = decimal_value(area_start_m2, "area_start_m2")
    end = decimal_value(area_end_m2, "area_end_m2")
    value = length * (start + end) / Decimal("2")
    return Quantity(value, "m3", "V=L*(A_start+A_end)/2", _inputs(length_m=length, area_start_m2=start, area_end_m2=end),
                    ("Areas are perpendicular to the stated length.", "Input areas already reflect the intended cut/fill boundary."))


def rectangular_concrete(length_m: Any, width_m: Any, height_m: Any, count: Any = "1") -> Quantity:
    length = decimal_value(length_m, "length_m")
    width = decimal_value(width_m, "width_m")
    height = decimal_value(height_m, "height_m")
    n = _count_value(count)
    return Quantity(length * width * height * n, "m3", "V=L*W*H*N",
                    _inputs(length_m=length, width_m=width, height_m=height, count=n),
                    ("Dimensions are net geometric dimensions; waste and allowances are excluded.",))


def formwork_area(face_areas_m2: list[Any], count: Any = "1") -> Quantity:
    if not face_areas_m2:
        raise ValueError("face_areas_m2: at least one explicit face area is required")
    faces = [decimal_value(v, f"face_areas_m2[{i}]") for i, v in enumerate(face_areas_m2)]
    n = _count_value(count)
    inputs = {f"face_{i}_m2": format(v, "f") for i, v in enumerate(faces)} | {"count": format(n, "f")}
    return Quantity(sum(faces, Decimal("0")) * n, "m2", "A=sum(explicit face areas)*N", inputs,
                    ("Only explicitly listed faces are included.", "Openings, reuse, and contact-face rules are not inferred."))


def rebar_mass(total_length_m: Any, unit_mass_kg_per_m: Any, count: Any = "1") -> Quantity:
    length = decimal_value(total_length_m, "total_length_m")
    unit_mass = decimal_value(unit_mass_kg_per_m, "unit_mass_kg_per_m")
    n = _count_value(count)
    return Quantity(length * unit_mass * n, "kg", "M=L*unit_mass*N",
                    _inputs(total_length_m=length, unit_mass_kg_per_m=unit_mass, count=n),
                    ("Unit mass must come from a separately verified source or project input.", "Laps, hooks, chairs, and waste are excluded unless included in total_length_m."))


def pipe_quantity(length_m: Any, count: Any = "1") -> Quantity:
    length = decimal_value(length_m, "length_m")
    n = _count_value(count)
    return Quantity(length * n, "m", "Q=L*N", _inputs(length_m=length, count=n),
                    ("Fittings, joints, cutting loss, and bedding are separate items.",))


def catch_basin_quantity(count: Any) -> Quantity:
    n = _count_value(count)
    return Quantity(n, "each", "Q=N", _inputs(count=n), ("One count denotes one complete scheduled unit; components are separate unless the schedule says otherwise.",))


OPERATIONS = {
    "average_end_area": average_end_area,
    "concrete": rectangular_concrete,
    "formwork": formwork_area,
    "rebar": rebar_mass,
    "pipe": pipe_quantity,
    "catch_basin": catch_basin_quantity,
}


def calculate_request(request: dict[str, Any]) -> dict[str, Any]:
    operation = request.get("operation")
    if operation not in OPERATIONS:
        raise ValueError(f"operation: expected one of {', '.join(OPERATIONS)}")
    params = request.get("inputs")
    if not isinstance(params, dict):
        raise ValueError("inputs: object required")
    return OPERATIONS[operation](**params).to_dict()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="UTF-8 JSON request file")
    parser.add_argument("--output", type=Path, help="write JSON result here")
    args = parser.parse_args()
    result = calculate_request(json.loads(args.input.read_text(encoding="utf-8")))
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
