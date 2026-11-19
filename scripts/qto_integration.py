"""Create local synthetic evidence for QTO, price join, workbook, and comparison."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import zipfile
from decimal import Decimal, DecimalException
from pathlib import Path
from xml.etree import ElementTree

from openpyxl import load_workbook

DISPLAY_UNITS = {"m3": "m³"}

try:
    from .build_qto_templates import create_templates, formula_metrics
    from .compare_values import compare
    from .price_master import merge_price_files
    from .quantities import average_end_area
except ImportError:
    from build_qto_templates import create_templates, formula_metrics
    from compare_values import compare
    from price_master import merge_price_files
    from quantities import average_end_area


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_synthetic_price(path: Path) -> None:
    fields = ["item_code", "item_name", "unit", "unit_price", "currency", "source_url",
              "source_sha256", "version", "effective_date", "retrieved_date", "verified"]
    row = {
        "item_code": "SYN-QTO-001", "item_name": "합성 토적 단가", "unit": "m3",
        "unit_price": "1000", "currency": "KRW", "source_url": "urn:local:synthetic-qto",
        "source_sha256": hashlib.sha256(b"synthetic fixture").hexdigest(),
        "version": "synthetic-v1", "effective_date": "2026-11-19",
        "retrieved_date": "2026-11-19", "verified": "true",
    }
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerow(row)


def strict_price_lookup(
    rows: list[dict[str, object]], code: str, expected_unit: str | None = None
) -> tuple[Decimal | None, str]:
    """Apply the same unique/nonblank/declaratively-verified join contract as Excel."""
    matches = [row for row in rows if row.get("item_code") == code]
    if not matches:
        return None, "단가 미등록"
    if len(matches) != 1:
        return None, "단가 중복"
    row = matches[0]
    raw_price = row.get("unit_price")
    if raw_price is None or str(raw_price).strip() == "":
        return None, "단가 공란"
    try:
        numeric_price = Decimal(str(raw_price))
    except (DecimalException, ValueError):
        return None, "단가 숫자 아님"
    if not numeric_price.is_finite():
        return None, "단가 숫자 아님"
    verified = row.get("verified")
    if verified is not True and str(verified).lower() != "true":
        return None, "단가 미검증"
    if expected_unit is not None and str(row.get("unit") or "") != expected_unit:
        return None, "단위 다름"
    return numeric_price, "대조"


def run(output_dir: Path) -> Path:
    paths = create_templates(output_dir)
    workbook_path = paths["quantity"]
    price_csv = output_dir / "synthetic-prices.csv"
    evidence_path = output_dir / "integration-evidence.json"
    _write_synthetic_price(price_csv)
    price = merge_price_files([price_csv])[0]
    lookup_rows: list[dict[str, object]] = [price, {
        "item_code": "SYN-BLANK", "unit_price": "", "verified": True,
    }]
    quantity = average_end_area("10", "2", "4")
    joined_price, joined_status = strict_price_lookup(lookup_rows, "SYN-QTO-001", quantity.unit)
    blank_price, blank_status = strict_price_lookup(lookup_rows, "SYN-BLANK", quantity.unit)
    if joined_price is None:
        raise AssertionError(f"synthetic price failed deterministic join: {joined_status}")
    amount = quantity.value * joined_price

    workbook = load_workbook(workbook_path, data_only=False)
    inputs = workbook["입력"]
    for cell, value in {
        "B2": "평균단면 토적", "C2": "합성 토적", "E2": 10, "H2": 2,
        "I2": 4, "M2": "합성 입력", "B3": "평균단면 토적", "C3": "공란 단가",
        "E3": 1, "H3": 1, "I3": 1, "M3": "합성 입력",
    }.items():
        inputs[cell] = value
    workbook["내역"]["G2"] = price["item_code"]
    workbook["내역"]["G3"] = "SYN-BLANK"
    display_unit = DISPLAY_UNITS[quantity.unit]
    values = [price["item_code"], "합성", price["item_name"], "합성", display_unit,
              Decimal(price["unit_price"]), price["currency"], price["source_url"],
              price["source_sha256"], price["effective_date"], price["version"],
              price["retrieved_date"], True, "로컬 합성 fixture", "", "공식 단가 아님"]
    for column, value in enumerate(values, 1):
        workbook["Price_Master"].cell(2, column, value)
    blank_values = ["SYN-BLANK", "합성", "빈 단가 fixture", "합성", display_unit, "", "KRW",
                    "urn:local:synthetic-blank", "", "2026-11-19", "synthetic-v1",
                    "2026-11-19", True, "로컬 합성 fixture", "", "빈 단가 회귀시험"]
    for column, value in enumerate(blank_values, 1):
        workbook["Price_Master"].cell(3, column, value)
    workbook.save(workbook_path)
    workbook.close()

    checked = load_workbook(workbook_path, data_only=False, read_only=True)
    h_formulas = [checked["계산"].cell(row, 8).value for row in range(2, 102)]
    price_formula = checked["내역"]["H2"].value
    blank_status_formula = checked["내역"]["L3"].value
    checked.close()
    with zipfile.ZipFile(workbook_path) as archive:
        crc_error = archive.testzip()
        xml_count = 0
        for name in archive.namelist():
            if name.endswith((".xml", ".rels")):
                ElementTree.fromstring(archive.read(name))
                xml_count += 1

    comparison = compare(
        {"value": format(quantity.value, "f"), "unit": quantity.unit},
        {"value": "30", "unit": "m3", "source": {
            "title": "합성 기준; 공식 기준 아님", "url": "urn:local:synthetic-criterion",
            "version": "synthetic-v1", "clause": "synthetic", "verified": False,
        }},
    ).to_dict()
    evidence = {
        "scope": "synthetic only; no official or project values",
        "quantity": quantity.to_dict(),
        "price_join": {"unit_price": format(joined_price, "f"), "status": joined_status,
                       "verified": price["verified"], "deterministic_amount": format(amount, "f"),
                       "excel_calculated_amount": None},
        "blank_price": {"code_exists": True, "joined_price": blank_price,
                        "deterministic_status": blank_status, "excel_calculated_status": None},
        "comparison": comparison,
        "verified_flag_notice": "declarative input metadata; not proof of source authenticity or currency",
        "unit_display_mapping": {quantity.unit: display_unit},
        "unit_display_mapping_notice": "explicit fixture display mapping; no unit inference or conversion",
        "sheet_protection_notice": "accidental-edit guard; not encryption or a security boundary",
        "checks": {"h_formulas_balanced": all(formula_metrics(value)["balanced"] for value in h_formulas),
                   "price_formula_requires_unique_nonblank_verified": all(
                       token in price_formula for token in ("COUNTIF", "COUNTIFS", "13,FALSE")
                   ),
                   "blank_status_formula_present": "단가 공란" in blank_status_formula,
                   "zip_crc_error": crc_error, "xml_documents_parsed": xml_count},
        "excel_status": "unverified; no Excel COM/Open/recalculation performed",
        "workbook_sha256": _sha256(workbook_path),
        "outputs": {key: path.name for key, path in paths.items()},
    }
    with evidence_path.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n")
    return evidence_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    print(run(args.output_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
