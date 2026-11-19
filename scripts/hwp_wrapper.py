"""Run kordoc locally for HWPX generation/lint with a machine-readable log."""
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


def run_kordoc(npx: str, markdown: Path, output: Path, log: Path, preset: str) -> int:
    if not markdown.exists():
        raise FileNotFoundError(markdown)
    commands = [
        [npx, "-y", "kordoc", "generate", str(markdown), "--preset", preset, "--total-row", "keep", "--output", str(output)],
        [npx, "-y", "kordoc", "lint", str(output)],
    ]
    records = []
    final_code = 0
    for command in commands:
        result = subprocess.run(command, capture_output=True, text=True, shell=False)
        records.append({"command": command, "returncode": result.returncode, "stdout": result.stdout, "stderr": result.stderr})
        if result.returncode != 0:
            final_code = result.returncode
            break
    record = {"started_utc": datetime.now(timezone.utc).isoformat(), "input": str(markdown.resolve()), "input_sha256": file_sha256(markdown), "output": str(output.resolve()), "commands": records}
    if output.exists():
        record["output_sha256"] = file_sha256(output)
    log.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return final_code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("markdown", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--preset", default="보고서")
    parser.add_argument("--npx", default="npx.cmd", help="Windows default avoids PowerShell npx.ps1 policy issues")
    args = parser.parse_args()
    return run_kordoc(args.npx, args.markdown, args.output, args.log, args.preset)


if __name__ == "__main__":
    raise SystemExit(main())
