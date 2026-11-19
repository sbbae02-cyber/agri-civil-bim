"""Parse a local bid/design XLSX using an explicit column map; never evaluates formulas."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

try:
    from .common import file_sha256
except ImportError:
    from common import file_sha256


def parse_xlsx(path: Path, sheet_name: str, header_row: int, columns: dict[str, str], *, max_blank_rows: int = 20) -> list[dict[str, str]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError("openpyxl is required in the local environment") from exc
    workbook = load_workbook(path, read_only=True, data_only=False)
    if sheet_name not in workbook.sheetnames:
        workbook.close()
        raise ValueError(f"sheet not found: {sheet_name}; available={workbook.sheetnames}")
    sheet = workbook[sheet_name]
    header_values = next(sheet.iter_rows(min_row=header_row, max_row=header_row, values_only=True))
    positions = {str(value).strip(): index for index, value in enumerate(header_values) if value is not None and str(value).strip()}
    missing = [header for header in columns.values() if header not in positions]
    if missing:
        workbook.close()
        raise ValueError(f"missing headers in {sheet_name}: {missing}")
    digest = file_sha256(path)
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
    workbook.close()
    return rows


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
    rows = parse_xlsx(args.xlsx, args.sheet, args.header_row, columns)
    fields = list(columns) + ["source_file", "source_sha256", "source_sheet", "source_row"]
    with args.output.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
