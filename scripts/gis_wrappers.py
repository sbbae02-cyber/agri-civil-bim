"""Auditable local command wrappers for watershed tools. Inputs are never uploaded."""
from __future__ import annotations

import argparse
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

try:
    from .common import file_sha256
except ImportError:
    from common import file_sha256


def run_command(command: list[str], log_path: Path, input_paths: list[Path], *, notes: list[str] | None = None) -> int:
    if log_path.exists():
        raise FileExistsError(f"log already exists; choose a new path: {log_path}")
    missing = [str(path) for path in input_paths if not path.exists()]
    if missing:
        raise FileNotFoundError(f"missing local inputs: {missing}")
    started = datetime.now(timezone.utc).isoformat()
    result = subprocess.run(command, text=True, capture_output=True, shell=False)
    record = {
        "started_utc": started,
        "command": command,
        "returncode": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "inputs": [{"path": str(path.resolve()), "sha256": file_sha256(path)} for path in input_paths],
        "notes": notes or [],
    }
    log_path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result.returncode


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
        return run_command(command, args.log, [args.dem])
    else:
        if not args.project.exists() or not args.project.is_dir():
            raise FileNotFoundError(f"GRASS project/mapset directory not found: {args.project}")
        command = [str(args.exe), str(args.project), "--exec", "r.watershed", f"elevation={args.elevation_map}", f"accumulation={args.accumulation}", f"drainage={args.drainage}", f"threshold={args.threshold}"]
        return run_command(command, args.log, [args.source_dem], notes=["source-dem is hashed for provenance only", "the caller must verify that elevation-map was imported from the stated source DEM", "existing output raster maps are not overwritten by this wrapper"])


if __name__ == "__main__":
    raise SystemExit(main())
