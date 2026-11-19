"""Auditable local command wrappers for watershed tools. Inputs are never uploaded."""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

try:
    from .common import file_sha256
except ImportError:
    from common import file_sha256


MISSING_OR_EMPTY_OUTPUT = 70
UNVERIFIED_OUTPUT_CLAIM = 71
INVALID_GRASS_MAP_METADATA = 72

GRASS_INFO_REQUIRED = ("north", "south", "east", "west", "nsres", "ewres", "rows", "cols", "cells")


def parse_grass_info(stdout: str) -> dict[str, str]:
    """Validate the documented ``r.info -g`` shell-style raster metadata."""
    fields: dict[str, str] = {}
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key in fields:
            raise ValueError(f"duplicate r.info field: {key}")
        fields[key] = value
    missing = [key for key in GRASS_INFO_REQUIRED if not fields.get(key)]
    if missing:
        raise ValueError(f"missing r.info fields: {missing}")
    for key in ("rows", "cols", "cells"):
        if not re.fullmatch(r"[1-9][0-9]*", fields[key]):
            raise ValueError(f"r.info {key} must be a positive integer")
    rows, cols, cells = (int(fields[key]) for key in ("rows", "cols", "cells"))
    if cells != rows * cols:
        raise ValueError("r.info cells must equal rows multiplied by cols")
    numeric: dict[str, float] = {}
    for key in ("north", "south", "east", "west", "nsres", "ewres"):
        try:
            numeric[key] = float(fields[key])
        except ValueError as exc:
            raise ValueError(f"r.info {key} must be numeric") from exc
        if not math.isfinite(numeric[key]):
            raise ValueError(f"r.info {key} must be finite")
    if numeric["north"] <= numeric["south"] or numeric["east"] <= numeric["west"]:
        raise ValueError("r.info bounds must have positive extent")
    if numeric["nsres"] <= 0 or numeric["ewres"] <= 0:
        raise ValueError("r.info resolution must be positive")
    return {key: fields[key] for key in GRASS_INFO_REQUIRED}


def validate_grass_maps(checks: list[tuple[str, list[str]]]) -> tuple[bool, list[dict[str, object]]]:
    records: list[dict[str, object]] = []
    all_valid = True
    for map_name, command in checks:
        result = subprocess.run(command, text=True, capture_output=True, shell=False)
        metadata: dict[str, str] | None = None
        error: str | None = None
        try:
            if result.returncode != 0:
                raise ValueError(f"r.info launcher returned {result.returncode}")
            metadata = parse_grass_info(result.stdout)
        except ValueError as exc:
            all_valid = False
            error = str(exc)
        records.append({
            "map": map_name,
            "command": command,
            "returncode": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "valid": error is None,
            "error": error,
            "metadata": metadata,
        })
    return all_valid, records


def run_command(
    command: list[str],
    log_path: Path,
    input_paths: list[Path],
    *,
    notes: list[str] | None = None,
    promised_outputs: list[Path] | None = None,
    unverified_output_claims: list[str] | None = None,
    grass_map_checks: list[tuple[str, list[str]]] | None = None,
) -> int:
    if log_path.exists():
        raise FileExistsError(f"log already exists; choose a new path: {log_path}")
    missing = [str(path) for path in input_paths if not path.exists()]
    if missing:
        raise FileNotFoundError(f"missing local inputs: {missing}")
    promised = promised_outputs or []
    existing = [str(path) for path in promised if path.exists()]
    if existing:
        raise FileExistsError(f"promised output already exists; refusing overwrite: {existing}")
    started = datetime.now(timezone.utc).isoformat()
    result = subprocess.run(command, text=True, capture_output=True, shell=False)
    map_checks = grass_map_checks or []
    if result.returncode == 0 and map_checks:
        grass_maps_valid, grass_map_records = validate_grass_maps(map_checks)
        grass_map_status = "verified_r_info_g_metadata" if grass_maps_valid else "failed_r_info_g_metadata"
    elif map_checks:
        grass_maps_valid = False
        grass_map_records = []
        grass_map_status = "not_run_launcher_failed"
    else:
        grass_maps_valid = True
        grass_map_records = []
        grass_map_status = "not_requested"
    output_files = [
        {
            "path": str(path.resolve(strict=False)),
            "exists": path.is_file(),
            "bytes": path.stat().st_size if path.is_file() else None,
        }
        for path in promised
    ]
    invalid_files = [item for item in output_files if not item["exists"] or item["bytes"] == 0]
    claims = unverified_output_claims or []
    if invalid_files:
        validation_status = "failed_missing_or_empty_promised_output"
    elif map_checks and not grass_maps_valid:
        validation_status = "failed_grass_map_metadata"
    elif claims:
        validation_status = "unverified_non_filesystem_output_claims"
    elif promised or map_checks:
        validation_status = "verified_outputs"
    else:
        validation_status = "not_requested"

    if result.returncode != 0:
        effective_returncode = result.returncode
    elif invalid_files:
        effective_returncode = MISSING_OR_EMPTY_OUTPUT
    elif map_checks and not grass_maps_valid:
        effective_returncode = INVALID_GRASS_MAP_METADATA
    elif claims:
        effective_returncode = UNVERIFIED_OUTPUT_CLAIM
    else:
        effective_returncode = 0
    record = {
        "started_utc": started,
        "command": command,
        "returncode": effective_returncode,
        "launcher_returncode": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "captured_output_retained": True,
        "output_validation": {
            "status": validation_status,
            "promised_files": output_files,
            "unverified_claims": claims,
            "grass_maps": {
                "status": grass_map_status,
                "checks": grass_map_records,
            },
        },
        "inputs": [{"path": str(path.resolve()), "sha256": file_sha256(path)} for path in input_paths],
        "notes": notes or [],
    }
    log_path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return effective_returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="engine", required=True)
    whitebox = sub.add_parser("whitebox")
    whitebox.add_argument("--exe", required=True, type=Path)
    whitebox.add_argument("--dem", required=True, type=Path)
    whitebox.add_argument("--output", required=True, type=Path)
    whitebox.add_argument("--tool", dest="whitebox_tool", required=True, help="explicit WhiteboxTools tool name")
    whitebox.add_argument("--extra", action="append", default=[], help="one explicit extra argument per use")
    grass = sub.add_parser("grass-watershed")
    grass.add_argument("--exe", required=True, type=Path)
    grass.add_argument("--project", required=True, type=Path, help="existing GRASS project/mapset path")
    grass.add_argument("--source-dem", required=True, type=Path, help="source DEM for provenance hash only; this wrapper does not import it")
    grass.add_argument("--elevation-map", required=True, help="raster map name already imported into the GRASS project")
    grass.add_argument("--accumulation", required=True)
    grass.add_argument("--drainage", required=True)
    grass.add_argument("--threshold", required=True, type=int)
    for item in (whitebox, grass):
        item.add_argument("--log", required=True, type=Path)
    args = parser.parse_args()
    if args.engine == "whitebox":
        if args.output.exists():
            raise FileExistsError(f"output already exists; choose a new path: {args.output}")
        command = [str(args.exe), f"--run={args.whitebox_tool}", f"--dem={args.dem}", f"--output={args.output}", *args.extra]
        return run_command(command, args.log, [args.dem], promised_outputs=[args.output])
    else:
        if not args.project.exists() or not args.project.is_dir():
            raise FileNotFoundError(f"GRASS project/mapset directory not found: {args.project}")
        command = [str(args.exe), str(args.project), "--exec", "r.watershed", f"elevation={args.elevation_map}", f"accumulation={args.accumulation}", f"drainage={args.drainage}", f"threshold={args.threshold}"]
        return run_command(
            command,
            args.log,
            [args.source_dem],
            notes=[
                "source-dem is hashed for provenance only",
                "the caller must verify that elevation-map was imported from the stated source DEM",
                "existing output raster maps are not overwritten by this wrapper",
                "r.info -g verifies map existence and raster metadata, not source/elevation identity or engineering validity",
                "post-run r.info does not prove map freshness; callers must use output map names absent before this run",
            ],
            grass_map_checks=[
                (
                    args.accumulation,
                    [str(args.exe), str(args.project), "--exec", "r.info", "-g", f"map={args.accumulation}"],
                ),
                (
                    args.drainage,
                    [str(args.exe), str(args.project), "--exec", "r.info", "-g", f"map={args.drainage}"],
                ),
            ],
        )


if __name__ == "__main__":
    raise SystemExit(main())
