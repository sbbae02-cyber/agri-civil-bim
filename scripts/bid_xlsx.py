"""Parse a local bid/design XLSX using an explicit column map; never evaluates formulas."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable


PROVENANCE_FIELDS = ("source_file", "source_sha256", "source_sheet", "source_row")


def _validate_columns(columns: dict[str, str]) -> None:
    conflicts = sorted(set(PROVENANCE_FIELDS).intersection(columns))
    if conflicts:
        raise ValueError("column output names conflict with reserved provenance fields: " + ", ".join(conflicts))


def parse_xlsx(path: Path, sheet_name: str, header_row: int, columns: dict[str, str], *, max_blank_rows: int = 20) -> list[dict[str, str]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError("openpyxl is required in the local environment") from exc
    if header_row < 1 or max_blank_rows < 1:
        raise ValueError("header_row and max_blank_rows must be positive integers")
    _validate_columns(columns)
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=False)
    try:
        if sheet_name not in workbook.sheetnames:
            raise ValueError(f"sheet not found: {sheet_name}; available={workbook.sheetnames}")
        sheet = workbook[sheet_name]
        header_values = next(sheet.iter_rows(min_row=header_row, max_row=header_row, values_only=True))
        positions = {str(value).strip(): index for index, value in enumerate(header_values) if value is not None and str(value).strip()}
        missing = [header for header in columns.values() if header not in positions]
        if missing:
            raise ValueError(f"missing headers in {sheet_name}: {missing}")
        rows: list[dict[str, str]] = []
        blank_count = 0
        for row_number, cells in enumerate(sheet.iter_rows(min_row=header_row + 1, values_only=True), header_row + 1):
            extracted: dict[str, str] = {}
            for output_name, header in columns.items():
                index = positions[header]
                value: Any = cells[index] if index < len(cells) else None
                extracted[output_name] = "" if value is None else str(value)
            if all(not value for value in extracted.values()):
                blank_count += 1
                if blank_count >= max_blank_rows:
                    break
                continue
            blank_count = 0
            extracted.update({"source_file": path.name, "source_sha256": digest, "source_sheet": sheet_name, "source_row": str(row_number)})
            rows.append(extracted)
        return rows
    finally:
        workbook.close()


def write_csv_new(output: Path, fields: list[str], rows: Iterable[dict[str, str]]) -> None:
    """Publish a complete CSV without overwriting an existing final path."""
    if output.exists():
        raise FileExistsError(f"output already exists: {output}")
    if not output.parent.is_dir():
        raise FileNotFoundError(f"output parent directory does not exist: {output.parent}")
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8-sig", newline="", prefix=f".{output.name}.", suffix=".pending",
            dir=output.parent, delete=False,
        ) as stream:
            temporary = Path(stream.name)
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, output)
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass


def export_xlsx(path: Path, sheet_name: str, header_row: int, columns: dict[str, str], output: Path) -> None:
    if path.resolve() == output.resolve():
        raise ValueError("output must not collide with input XLSX")
    rows = parse_xlsx(path, sheet_name, header_row, columns)
    fields = list(columns) + list(PROVENANCE_FIELDS)
    write_csv_new(output, fields, rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xlsx", type=Path)
    parser.add_argument("--sheet", required=True)
    parser.add_argument("--header-row", type=int, required=True)
    parser.add_argument("--columns", required=True, help='JSON mapping, e.g. {"item_code":"품목코드"}')
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    columns = json.loads(args.columns)
    if not isinstance(columns, dict) or not columns:
        raise ValueError("--columns must be a non-empty JSON object")
    export_xlsx(args.xlsx, args.sheet, args.header_row, columns, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
