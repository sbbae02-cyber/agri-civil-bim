"""Inventory local DXF layers/entities and drawing units; do not infer quantities or lengths."""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

try:
    from .common import file_sha256
except ImportError:
    from common import file_sha256


def inventory(path: Path) -> dict:
    try:
        import ezdxf
        from ezdxf.units import unit_name
    except ImportError as exc:
        raise RuntimeError("ezdxf is required in the local environment") from exc
    document = ezdxf.readfile(path)
    units_code = int(document.header.get("$INSUNITS", 0) or 0)
    by_type: Counter[str] = Counter()
    by_layer: Counter[str] = Counter()
    by_layer_type: Counter[tuple[str, str]] = Counter()
    for entity in document.modelspace():
        entity_type = entity.dxftype()
        layer = str(entity.dxf.get("layer", "0"))
        by_type[entity_type] += 1
        by_layer[layer] += 1
        by_layer_type[(layer, entity_type)] += 1
    return {
        "source_file": path.name,
        "source_sha256": file_sha256(path),
        "dxf_version": document.dxfversion,
        "insunits_code": units_code,
        "insunits_name": unit_name(units_code),
        "unit_status": "declared" if units_code else "unitless/unspecified",
        "entity_counts": dict(sorted(by_type.items())),
        "layer_counts": dict(sorted(by_layer.items())),
        "layer_entity_counts": [{"layer": layer, "entity_type": entity_type, "count": count} for (layer, entity_type), count in sorted(by_layer_type.items())],
        "quantity_inference_performed": False,
        "length_calculation_performed": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dxf", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(f"output already exists; choose a new path: {args.output}")
    args.output.write_text(json.dumps(inventory(args.dxf), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
