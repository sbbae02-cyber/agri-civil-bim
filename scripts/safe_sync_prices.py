"""Safely delegate price sync into an exclusively created XLSX output directory.

This wrapper refuses workbook packages with parts that openpyxl may not preserve.
It does not establish that a price source is official or current.
"""
from __future__ import annotations

import argparse
import hashlib
import zipfile
from pathlib import Path

try:
    from . import sync_prices
except ImportError:
    import sync_prices


RISKY_PREFIXES = (
    "xl/drawings/",
    "xl/media/",
    "xl/embeddings/",
    "xl/ctrlprops/",
    "xl/activex/",
    "xl/externallinks/",
    "xl/pivotcache/",
    "xl/querytables/",
    "xl/slicercaches/",
)
RISKY_EXACT = {"xl/connections.xml"}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def inspect_template(template: Path) -> None:
    if template.suffix.lower() != ".xlsx":
        raise ValueError("template must be an .xlsx workbook")
    if not template.is_file():
        raise FileNotFoundError(template)
    try:
        with zipfile.ZipFile(template) as package:
            names = package.namelist()
            bad = [
                name
                for name in names
                if name.lower().endswith(".vml")
                or name.lower() in RISKY_EXACT
                or any(name.lower().startswith(prefix) for prefix in RISKY_PREFIXES)
            ]
    except zipfile.BadZipFile as exc:
        raise ValueError("template is not a valid XLSX ZIP package") from exc
    if bad:
        raise ValueError("template contains preservation-risk workbook parts: " + ", ".join(sorted(bad)))


def safe_sync(
    template: Path,
    source: Path,
    output_dir: Path,
    output_name: str = "synced_prices.xlsx",
) -> Path:
    template = Path(template)
    source = Path(source)
    output_dir = Path(output_dir)
    name = Path(output_name)
    if name.name != output_name or name.suffix.lower() != ".xlsx":
        raise ValueError("output_name must be a plain .xlsx filename")

    inspect_template(template)
    if not source.is_file():
        raise FileNotFoundError(source)
    rows = sync_prices.read_verified_rows(source)
    if not rows:
        raise ValueError("price master must contain at least one verified row")

    template_hash = sha256(template)
    source_hash = sha256(source)
    output_dir.mkdir(parents=True, exist_ok=False)
    output = output_dir / output_name
    count = sync_prices.sync(template, source, output)
    if count != len(rows):
        raise RuntimeError(f"sync row count changed: expected {len(rows)}, got {count}")
    if sha256(template) != template_hash or sha256(source) != source_hash:
        raise RuntimeError("input template or price master changed during sync")
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--template", required=True, type=Path)
    parser.add_argument("--csv", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--output-name", default="synced_prices.xlsx")
    args = parser.parse_args()
    output = safe_sync(args.template, args.csv, args.output_dir, args.output_name)
    print(f"output={output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
