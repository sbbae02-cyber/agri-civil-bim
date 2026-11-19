"""Strict three-state comparison with unit and verified-source gates."""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, asdict
from decimal import Decimal
from pathlib import Path
from typing import Any

try:
    from .common import decimal_value
except ImportError:
    from common import decimal_value


@dataclass(frozen=True)
class Comparison:
    status: str
    reason: str
    design_value: str | None
    criterion_value: str | None
    unit: str | None
    source: dict[str, Any] | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _valid_source(source: Any) -> tuple[bool, str]:
    if not isinstance(source, dict):
        return False, "criterion source metadata is missing"
    required = ("title", "url", "version", "clause", "verified")
    missing = [field for field in required if source.get(field) in (None, "")]
    if missing:
        return False, f"criterion source metadata missing: {', '.join(missing)}"
    if source.get("verified") is not True:
        return False, "criterion source is not marked verified"
    return True, ""


def compare(design: dict[str, Any], criterion: dict[str, Any]) -> Comparison:
    source = criterion.get("source")
    valid, reason = _valid_source(source)
    if not valid:
        return Comparison("확인 불가", reason, None, None, None, source if isinstance(source, dict) else None)
    design_unit = design.get("unit")
    criterion_unit = criterion.get("unit")
    if not design_unit or not criterion_unit:
        return Comparison("확인 불가", "unit is missing", None, None, None, source)
    if design_unit != criterion_unit:
        return Comparison("확인 불가", f"unit mismatch: {design_unit} != {criterion_unit}; conversion is not inferred", None, None, None, source)
    try:
        left = decimal_value(design.get("value"), "design.value", nonnegative=False)
        right = decimal_value(criterion.get("value"), "criterion.value", nonnegative=False)
    except (TypeError, ValueError) as exc:
        return Comparison("확인 불가", str(exc), None, None, design_unit, source)
    status = "같음" if left == right else "다름"
    return Comparison(status, "exact Decimal comparison in identical units", format(left, "f"), format(right, "f"), design_unit, source)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="JSON with design and criterion objects")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    request = json.loads(args.input.read_text(encoding="utf-8"))
    result = compare(request.get("design", {}), request.get("criterion", {})).to_dict()
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
