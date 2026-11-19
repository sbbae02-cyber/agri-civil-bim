"""Run strict comparison into a caller-specified new output directory."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

try:
    from .compare_values import compare
except ImportError:
    from compare_values import compare


def run(input_path: Path, output_dir: Path) -> Path:
    if input_path.resolve() == output_dir.resolve():
        raise ValueError("input path and output directory must differ")
    if output_dir.exists():
        raise FileExistsError(f"output directory already exists: {output_dir}")
    request = json.loads(input_path.read_text(encoding="utf-8"))
    if not isinstance(request, dict):
        raise ValueError("input JSON must be an object")
    design = request.get("design", {})
    criterion = request.get("criterion", {})
    if not isinstance(design, dict) or not isinstance(criterion, dict):
        raise ValueError("design and criterion must be objects")
    output_dir.mkdir(parents=True)
    output = output_dir / "comparison.json"
    result = compare(design, criterion).to_dict()
    with output.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    print(run(args.input, args.output_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
