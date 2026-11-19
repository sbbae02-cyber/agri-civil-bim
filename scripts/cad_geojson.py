"""Deterministic synthetic DXF to RFC 7946 GeoJSON interoperability check.

No CRS is inferred. Conversion requires an explicit metadata sidecar.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections import Counter
from pathlib import Path

import ezdxf
from ezdxf import units
from pyproj import CRS, Transformer

APPID = "KRC_SYNTH"
SUPPORTED_TYPES = {"POINT", "LWPOLYLINE"}


class MissingCRSError(ValueError):
    """Raised when an input CRS was not explicitly supplied."""


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def inventory(path: Path) -> dict:
    """Return the small DXF inventory required for this synthetic roundtrip only."""
    document = ezdxf.readfile(path)
    units_code = int(document.header.get("$INSUNITS", 0) or 0)
    by_type: Counter[str] = Counter()
    by_layer: Counter[str] = Counter()
    for entity in document.modelspace():
        by_type[entity.dxftype()] += 1
        by_layer[str(entity.dxf.get("layer", "0"))] += 1
    return {
        "source_sha256": sha256(path),
        "insunits_code": units_code,
        "entity_counts": dict(sorted(by_type.items())),
        "layer_counts": dict(sorted(by_layer.items())),
    }


def _refuse_existing(*paths: Path) -> None:
    existing = [str(path) for path in paths if path.exists()]
    if existing:
        raise FileExistsError("output already exists: " + ", ".join(existing))


def _refuse_same_output(*paths: Path) -> None:
    normalized = [os.path.normcase(str(path.resolve(strict=False))) for path in paths]
    if len(normalized) != len(set(normalized)):
        raise ValueError("output paths must be distinct")


def create_fixture(dxf_path: Path, metadata_path: Path) -> dict:
    """Create a clearly synthetic metre-grid fixture and explicit CRS sidecar."""
    _refuse_same_output(dxf_path, metadata_path)
    _refuse_existing(dxf_path, metadata_path)
    dxf_path.parent.mkdir(parents=True, exist_ok=True)
    metadata_path.parent.mkdir(parents=True, exist_ok=True)

    doc = ezdxf.new("R2013")
    doc.units = units.M
    doc.appids.add(APPID)
    for name in ("SURVEY_POINTS", "CHANNEL_AXIS", "BOUNDARY"):
        doc.layers.add(name)
    model = doc.modelspace()

    point = model.add_point((100.0, 100.0), dxfattribs={"layer": "SURVEY_POINTS"})
    point.set_xdata(APPID, [(1000, "P-001")])
    axis = model.add_lwpolyline(
        [(0.0, 0.0), (500.0, 100.0), (1000.0, 100.0)],
        dxfattribs={"layer": "CHANNEL_AXIS"},
    )
    axis.set_xdata(APPID, [(1000, "L-001")])
    boundary = model.add_lwpolyline(
        [(0.0, 0.0), (1000.0, 0.0), (1000.0, 500.0), (0.0, 500.0)],
        close=True,
        dxfattribs={"layer": "BOUNDARY"},
    )
    boundary.set_xdata(APPID, [(1000, "A-001")])
    doc.saveas(dxf_path)

    metadata = {
        "synthetic": True,
        "source_crs": "EPSG:3857",
        "horizontal_unit": "metre",
        "crs_status": "explicit-test-fixture",
        "dxf_sha256": sha256(dxf_path),
        "coordinate_notice": "Synthetic coordinates only; no surveyed or project location.",
    }
    metadata_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return metadata


def _source_id(entity) -> str:
    try:
        tags = entity.get_xdata(APPID)
    except ezdxf.DXFValueError as exc:
        raise ValueError(f"entity {entity.dxf.handle} has no {APPID} ID") from exc
    values = [str(tag.value) for tag in tags if tag.code == 1000]
    if len(values) != 1 or not values[0]:
        raise ValueError(f"entity {entity.dxf.handle} must have exactly one source ID")
    return values[0]


def _xy(transformer: Transformer, point) -> list[float]:
    lon, lat = transformer.transform(float(point[0]), float(point[1]))
    if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
        raise ValueError("transformed coordinate is outside RFC 7946 longitude/latitude bounds")
    return [round(lon, 12), round(lat, 12)]


def convert(dxf_path: Path, metadata_path: Path, geojson_path: Path) -> dict:
    """Convert supported geometry using explicit source CRS; never infer CRS."""
    _refuse_existing(geojson_path)
    metadata = json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path.exists() else {}
    source_crs_text = metadata.get("source_crs")
    if not source_crs_text:
        raise MissingCRSError("source_crs is required in the metadata sidecar; conversion deferred")
    if metadata.get("dxf_sha256") != sha256(dxf_path):
        raise ValueError("DXF hash does not match metadata sidecar")

    source_crs = CRS.from_user_input(source_crs_text)
    transformer = Transformer.from_crs(source_crs, CRS.from_epsg(4326), always_xy=True)
    doc = ezdxf.readfile(dxf_path)
    if int(doc.header.get("$INSUNITS", 0) or 0) != units.M:
        raise ValueError("fixture conversion requires declared DXF metre units")

    features = []
    seen_ids: set[str] = set()
    for entity in doc.modelspace():
        entity_type = entity.dxftype()
        if entity_type not in SUPPORTED_TYPES:
            raise ValueError(f"unsupported entity type: {entity_type}")
        source_id = _source_id(entity)
        if source_id in seen_ids:
            raise ValueError(f"duplicate source ID: {source_id}")
        seen_ids.add(source_id)
        if entity_type == "POINT":
            geometry = {"type": "Point", "coordinates": _xy(transformer, entity.dxf.location)}
        else:
            vertices = [_xy(transformer, vertex) for vertex in entity.get_points("xy")]
            if entity.closed:
                if len(vertices) < 3:
                    raise ValueError(f"closed polyline {source_id} has fewer than three vertices")
                vertices.append(vertices[0])
                geometry = {"type": "Polygon", "coordinates": [vertices]}
            else:
                if len(vertices) < 2:
                    raise ValueError(f"polyline {source_id} has fewer than two vertices")
                geometry = {"type": "LineString", "coordinates": vertices}
        features.append(
            {
                "type": "Feature",
                "id": source_id,
                "properties": {
                    "source_id": source_id,
                    "dxf_handle": str(entity.dxf.handle),
                    "dxf_layer": str(entity.dxf.layer),
                    "dxf_entity_type": entity_type,
                    "source_units": "metre",
                },
                "geometry": geometry,
            }
        )

    result = {
        "type": "FeatureCollection",
        "features": features,
        "provenance": {
            "synthetic": bool(metadata.get("synthetic")),
            "source_sha256": sha256(dxf_path),
            "source_crs": source_crs.to_string(),
            "output_crs": "OGC:CRS84 (RFC 7946 longitude, latitude)",
            "transformer": transformer.description,
        },
    }
    geojson_path.parent.mkdir(parents=True, exist_ok=True)
    geojson_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def verify(dxf_path: Path, geojson_path: Path) -> dict:
    dxf_info = inventory(dxf_path)
    data = json.loads(geojson_path.read_text(encoding="utf-8"))
    features = data.get("features", [])
    ids = [item.get("id") for item in features]
    geometry_types = [item.get("geometry", {}).get("type") for item in features]
    layers = [item.get("properties", {}).get("dxf_layer") for item in features]
    checks = {
        "entity_count_preserved": sum(dxf_info["entity_counts"].values()) == len(features) == 3,
        "ids_preserved": sorted(ids) == ["A-001", "L-001", "P-001"] and len(ids) == len(set(ids)),
        "geometry_preserved": sorted(geometry_types) == ["LineString", "Point", "Polygon"],
        "layers_preserved": sorted(layers) == ["BOUNDARY", "CHANNEL_AXIS", "SURVEY_POINTS"],
        "units_preserved_as_provenance": dxf_info["insunits_code"] == 6
        and all(item["properties"].get("source_units") == "metre" for item in features),
        "rfc7946_has_no_crs_member": "crs" not in data,
    }
    return {"status": "pass" if all(checks.values()) else "fail", "checks": checks, "inventory": dxf_info}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    create.add_argument("--dxf", type=Path, required=True)
    create.add_argument("--metadata", type=Path, required=True)
    conversion = sub.add_parser("convert")
    conversion.add_argument("--dxf", type=Path, required=True)
    conversion.add_argument("--metadata", type=Path, required=True)
    conversion.add_argument("--geojson", type=Path, required=True)
    validation = sub.add_parser("verify")
    validation.add_argument("--dxf", type=Path, required=True)
    validation.add_argument("--geojson", type=Path, required=True)
    validation.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "create":
        create_fixture(args.dxf, args.metadata)
    elif args.command == "convert":
        convert(args.dxf, args.metadata, args.geojson)
    else:
        _refuse_existing(args.output)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(verify(args.dxf, args.geojson), indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
