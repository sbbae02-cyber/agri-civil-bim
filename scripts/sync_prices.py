"""Copy verified normalized KRW price rows into a new workbook.

The input is the strict CSV schema produced by ``price_master.py``.  The
template is never changed: callers must provide a distinct output path.
"""
from __future__ import annotations

import argparse
import csv
import shutil
from pathlib import Path
from urllib.parse import urlparse

from openpyxl import load_workbook

try:
    from .price_master import FIELDS, normalize_row
except ImportError:
    from price_master import FIELDS, normalize_row

SHEET_NAME = "Price_Master"
HEADERS = {
    "item_code": "단가코드", "item_name": "품명", "unit": "단위",
    "unit_price": "단가(원/단위)", "currency": "통화", "source_url": "공식 출처 URL",
    "source_sha256": "source_sha256", "version": "버전", "effective_date": "기준일",
    "retrieved_date": "검색일", "verified": "검증 여부(TRUE/FALSE)",
}


def read_verified_rows(source: Path) -> list[dict[str, str]]:
    with source.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        missing = set(FIELDS) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{source}: missing columns {sorted(missing)}")
        rows: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for line, raw in enumerate(reader, 2):
            row = normalize_row(raw, f"{source}:{line}")
            if row["verified"] != "true":
                raise ValueError(f"{source}:{line}: verified must be true before workbook sync")
            parsed_url = urlparse(row["source_url"])
            if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
                raise ValueError(f"{source}:{line}: source_url must be an absolute http(s) URL")
            key = (row["item_code"], row["unit"])
            if key in seen:
                raise ValueError(f"{source}:{line}: ambiguous duplicate item_code/unit {key}")
            seen.add(key)
            rows.append(row)
    return rows


def sync(template: Path, source: Path, output: Path) -> int:
    if template.resolve() == output.resolve():
        raise ValueError("output must be a new file; template overwrite is forbidden")
    rows = read_verified_rows(source)
    shutil.copy2(template, output)
    wb = load_workbook(output)
    if SHEET_NAME not in wb.sheetnames:
        raise ValueError(f"{template}: missing {SHEET_NAME} sheet")
    ws = wb[SHEET_NAME]
    columns = {cell.value: cell.column for cell in ws[1]}
    missing_headers = set(HEADERS.values()) - set(columns)
    if missing_headers:
        raise ValueError(f"{template}: Price_Master missing headers {sorted(missing_headers)}")
    max_rows = ws.max_row - 1
    if len(rows) > max_rows:
        raise ValueError(f"{template}: capacity {max_rows}, received {len(rows)} verified rows")
    was_protected = ws.protection.sheet
    if was_protected:
        ws.protection.sheet = False
    # Clear values only in the target rows; formatting and tables remain intact.
    for row_number in range(2, max_rows + 2):
        for column in HEADERS.values():
            ws.cell(row_number, columns[column]).value = None
    for row_number, row in enumerate(rows, 2):
        for field, header in HEADERS.items():
            ws.cell(row_number, columns[header]).value = row[field]
    ws.protection.sheet = was_protected
    wb.save(output)
    return len(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--template", required=True, type=Path)
    parser.add_argument("--csv", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    count = sync(args.template, args.csv, args.output)
    print(f"synced_verified_rows={count}")
    print(f"output={args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
