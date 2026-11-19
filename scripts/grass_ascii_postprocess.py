"""Strict, unit-safe post-processing for synthetic GRASS ASCII raster outputs."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable


WATERSHED_DOC = "https://grass.osgeo.org/grass-stable/manuals/r.watershed.html"
FLOW_DOC = "https://grass.osgeo.org/grass-stable/manuals/r.flow.html"


class RasterError(ValueError):
    pass


@dataclass(frozen=True)
class Raster:
    path: Path
    raw_sha256: str
    rows: int
    cols: int
    north: float
    south: float
    east: float
    west: float
    values: tuple[float | None, ...]

    @property
    def nsres(self) -> float:
        return (self.north - self.south) / self.rows

    @property
    def ewres(self) -> float:
        return (self.east - self.west) / self.cols


def _finite(text: str, name: str) -> float:
    try:
        value = float(text)
    except ValueError as exc:
        raise RasterError(f"{name} is not numeric") from exc
    if not math.isfinite(value):
        raise RasterError(f"{name} must be finite")
    return value


def _positive_integer(text: str, name: str) -> int:
    if re.fullmatch(r"[0-9]+", text) is None:
        raise RasterError(f"{name} must be a positive integer")
    value = int(text)
    if value <= 0:
        raise RasterError(f"{name} must be a positive integer")
    return value


def _finite_decimal(text: str, name: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise RasterError(f"{name} is not numeric") from exc
    if not value.is_finite():
        raise RasterError(f"{name} must be finite")
    return value


def read_ascii(path: Path) -> Raster:
    raw = path.read_bytes()
    try:
        lines = raw.decode("ascii").splitlines()
    except UnicodeDecodeError as exc:
        raise RasterError("ASCII raster is not ASCII encoded") from exc
    headers: dict[str, str] = {}
    tokens: list[str] = []
    data_started = False
    esri_keys = {"ncols", "nrows", "xllcorner", "yllcorner", "cellsize", "nodata_value"}
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if not data_started and ":" in stripped:
            key, value = stripped.split(":", 1)
            key = key.strip().lower()
            if key in headers:
                raise RasterError(f"duplicate header: {key}")
            headers[key] = value.strip()
            continue
        parts = stripped.split()
        if not data_started and len(parts) == 2 and parts[0].lower() in esri_keys:
            key = parts[0].lower()
            if key in headers:
                raise RasterError(f"duplicate header: {key}")
            headers[key] = parts[1]
            continue
        data_started = True
        tokens.extend(parts)

    if {"rows", "cols", "north", "south", "east", "west"} <= headers.keys():
        rows = _positive_integer(headers["rows"], "rows")
        cols = _positive_integer(headers["cols"], "cols")
        north, south = _finite(headers["north"], "north"), _finite(headers["south"], "south")
        east, west = _finite(headers["east"], "east"), _finite(headers["west"], "west")
    elif {"nrows", "ncols", "xllcorner", "yllcorner", "cellsize"} <= headers.keys():
        rows = _positive_integer(headers["nrows"], "nrows")
        cols = _positive_integer(headers["ncols"], "ncols")
        cell = _finite(headers["cellsize"], "cellsize")
        west, south = _finite(headers["xllcorner"], "xllcorner"), _finite(headers["yllcorner"], "yllcorner")
        east, north = west + cols * cell, south + rows * cell
    else:
        raise RasterError("required grid headers are incomplete")
    if rows <= 0 or cols <= 0 or not (north > south and east > west):
        raise RasterError("grid dimensions or bounds are invalid")
    if len(tokens) != rows * cols:
        raise RasterError(f"cell token count {len(tokens)} != {rows * cols}")
    nodata = _finite_decimal(headers["nodata_value"], "nodata_value") if "nodata_value" in headers else None
    values: list[float | None] = []
    for token in tokens:
        if token == "*":
            values.append(None)
        else:
            numeric_token = _finite_decimal(token, "cell")
            values.append(None if nodata is not None and numeric_token == nodata else _finite(token, "cell"))
    return Raster(path, hashlib.sha256(raw).hexdigest().upper(), rows, cols, north, south, east, west, tuple(values))


def _same_grid(rasters: Iterable[Raster]) -> None:
    rasters = list(rasters)
    first = rasters[0]
    expected = (first.rows, first.cols, first.north, first.south, first.east, first.west)
    for raster in rasters[1:]:
        actual = (raster.rows, raster.cols, raster.north, raster.south, raster.east, raster.west)
        if actual != expected:
            raise RasterError(f"grid mismatch: {raster.path.name}")


def summarize(dem: Raster, basin: Raster, flow: Raster, accumulation: Raster) -> dict:
    _same_grid((dem, basin, flow, accumulation))
    mask = tuple(value is not None for value in dem.values)
    basin_counts: dict[int, int] = {}
    warnings: list[str] = []
    for valid, value in zip(mask, basin.values):
        if not valid or value is None:
            continue
        if not value.is_integer() or value <= 0 or int(value) % 2:
            raise RasterError("basin IDs must be positive even integers")
        basin_id = int(value)
        basin_counts[basin_id] = basin_counts.get(basin_id, 0) + 1
    negative_accumulation = sum(1 for valid, value in zip(mask, accumulation.values) if valid and value is not None and value < 0)
    if negative_accumulation:
        warnings.append("negative accumulation indicates likely underestimation from runoff outside the current region; do not treat absolute values as verified flow")
    flow_valid_raw = sum(value is not None for value in flow.values)
    flow_values_masked = [value for valid, value in zip(mask, flow.values) if valid and value is not None]
    dem_valid = sum(mask)
    if flow_valid_raw != dem_valid:
        warnings.append("flow raster validity differs from DEM validity; the input DEM valid-cell mask was applied by post-processing policy")
    return {
        "classification": "synthetic",
        "grid": {
            "rows": dem.rows,
            "cols": dem.cols,
            "dem_valid_cells": dem_valid,
            "dem_nodata_cells": len(mask) - dem_valid,
            "ew_resolution_coordinate_units": dem.ewres,
            "ns_resolution_coordinate_units": dem.nsres,
            "crs": None,
            "horizontal_unit": None,
        },
        "mask_policy": {
            "rule": "A cell is eligible only when the input DEM cell is valid; numeric values emitted by downstream outputs at DEM NoData cells are excluded.",
            "flow_valid_cells_before_mask": flow_valid_raw,
            "flow_valid_cells_after_mask": len(flow_values_masked),
        },
        "basins": [
            {
                "basin_id": basin_id,
                "cell_count": count,
                "area": None,
                "area_status": "unverifiable_without_verified_crs_and_horizontal_unit",
                "area_expression": f"{count} cells × ({dem.ewres:g} × {dem.nsres:g}) coordinate-unit²",
            }
            for basin_id, count in sorted(basin_counts.items())
        ],
        "flow_length": {
            "masked_valid_cells": len(flow_values_masked),
            "raw_max_coordinate_units": max(flow_values_masked) if flow_values_masked else None,
            "design_longest_flow_length": None,
            "status": "not_promoted_without_verified_crs_unit_and_method_suitability",
        },
        "accumulation": {
            "negative_cells_after_mask": negative_accumulation,
            "interpretation": "negative values flag likely underestimation; see official r.watershed documentation",
        },
        "warnings": warnings,
        "provenance": {
            "inputs": [
                {"role": role, "source_name": raster.path.name, "path_disclosure": "basename_only", "sha256": raster.raw_sha256}
                for role, raster in (("dem", dem), ("basin", basin), ("flow_length", flow), ("accumulation", accumulation))
            ],
            "official_documents": [WATERSHED_DOC, FLOW_DOC],
            "source_certification": "URLs identify official documentation; this report does not certify engineering suitability.",
        },
    }


def write_new_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dem", type=Path, required=True)
    parser.add_argument("--basin", type=Path, required=True)
    parser.add_argument("--flow-length", type=Path, required=True)
    parser.add_argument("--accumulation", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    inputs = (args.dem, args.basin, args.flow_length, args.accumulation)
    resolved = [path.resolve() for path in inputs]
    if len(set(resolved)) != len(resolved) or args.output.resolve() in set(resolved):
        parser.error("inputs must be distinct and output must not collide with an input")
    payload = summarize(*(read_ascii(path) for path in inputs))
    write_new_json(args.output, payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
