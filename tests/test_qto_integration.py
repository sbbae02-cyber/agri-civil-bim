from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.formula import Tokenizer

from scripts.build_qto_templates import build_cost, build_quantity, formula_metrics
from scripts.qto_integration import run, strict_price_lookup
from scripts.safe_compare import run as safe_compare


class QTOIntegrationTests(unittest.TestCase):
    def test_synthetic_pipeline(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "new-output"
            evidence_path = run(output)
            evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
            workbook = load_workbook(output / "수량산출서_템플릿.xlsx", data_only=False)
            input_unlocked = not workbook["입력"]["B2"].protection.locked
            quantity_formula_locked = workbook["계산"]["E2"].protection.locked
            trace_formula_locked = workbook["계산"]["H2"].protection.locked
            protection_notice = " ".join(
                str(cell.value) for row in workbook["산출근거"].iter_rows() for cell in row if cell.value
            )
            price_formula = workbook["내역"]["H2"].value
            status_formula = workbook["내역"]["L2"].value
            workbook_price_unit = workbook["Price_Master"]["E2"].value
            summary_formula = workbook["집계"]["C2"].value
            sheets = set(workbook.sheetnames)
            workbook.close()
            cost = load_workbook(output / "공사원가계산서_템플릿.xlsx", data_only=False)
            cost_summary_formula = cost["집계"]["B2"].value
            overhead_formula = cost["내역"]["S2"].value
            cost_sheets = set(cost.sheetnames)
            cost.close()
            detail_template_exists = (output / "내역서_템플릿.xlsx").is_file()
        self.assertEqual("30", evidence["quantity"]["value"])
        self.assertEqual("30000", evidence["price_join"]["deterministic_amount"])
        self.assertEqual("true", evidence["price_join"]["verified"])
        self.assertIsNone(evidence["blank_price"]["joined_price"])
        self.assertTrue(evidence["blank_price"]["code_exists"])
        self.assertEqual("단가 공란", evidence["blank_price"]["deterministic_status"])
        self.assertEqual({"m3": "m³"}, evidence["unit_display_mapping"])
        self.assertEqual("m³", workbook_price_unit)
        self.assertEqual("확인 불가", evidence["comparison"]["status"])
        self.assertTrue(evidence["checks"]["h_formulas_balanced"])
        self.assertIsNone(evidence["checks"]["zip_crc_error"])
        self.assertIn("unverified", evidence["excel_status"])
        self.assertTrue(input_unlocked)
        self.assertTrue(quantity_formula_locked)
        self.assertTrue(trace_formula_locked)
        self.assertIn("암호화", protection_notice)
        self.assertTrue({"입력", "계산", "집계", "내역", "산출근거", "Price_Master"}.issubset(sheets))
        self.assertTrue({"입력", "계산", "집계", "내역", "제비율", "Price_Master", "모델한계"}.issubset(cost_sheets))
        for token in ("COUNTIF", "COUNTIFS", "ISNUMBER", "13,FALSE", "<>F2"):
            self.assertIn(token, price_formula)
        self.assertIn("단위 다름", status_formula)
        self.assertIn("확인 필요", summary_formula)
        self.assertIn("<>대조", cost_summary_formula)
        self.assertIn("ISNUMBER", overhead_formula)
        self.assertTrue(detail_template_exists)

    def test_cost_overhead_uses_explicit_basis_conditions_and_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "cost.xlsx"
            build_cost(target)
            workbook = load_workbook(target, data_only=False)
            detail = workbook["내역"]
            rates = workbook["제비율"]
            bases = ("직접노무비", "재료비+노무비", "재료비+노무비+경비", "노무비+경비+일반관리비")
            for row, basis in enumerate(bases, 2):
                detail.cell(row, 1, f"SYN-{row}")
                detail.cell(row, 2, f"RATE-{row}")
                detail.cell(row, 3, basis)
                # Zero is an explicit numeric basis; None remains missing.
                detail.cell(row, 2 * row, 0)
                detail.cell(row, 2 * row + 1, "synthetic-source")
            detail.cell(6, 1, "UNSUPPORTED")
            detail.cell(6, 3, "직접공사비")
            detail.cell(7, 1, "BOUNDARY")
            detail.cell(7, 16, 100)
            detail.cell(8, 1, "MISMATCH")
            detail.cell(8, 14, "다른공종")
            detail.cell(9, 1, "MISSING")
            workbook.save(target)
            basis_formula = detail["T2"].value
            amount_formula = detail["U2"].value
            status_formula = detail["X2"].value
            summary_formula = workbook["집계"]["B3"].value
            self.assertEqual(0, detail["D2"].value)
            self.assertIsNone(detail["F2"].value)
            self.assertTrue(all(basis in basis_formula for basis in bases))
            self.assertEqual('=IF(X2="대조",T2*S2,"")', amount_formula)
            for token in ("제비율 중복", "산정기초 미지원", "산정기초 출처 필요", "제비율 출처 누락",
                          "기준일/공종 조건 다름", "금액 조건 다름/누락", "기간 조건 다름/누락",
                          "P2>=", "Q2>", "R2<>TRUE"):
                self.assertIn(token, status_formula)
            self.assertIn("X2:X101", summary_formula)
            self.assertIn("SUM(내역!U2:U101)", summary_formula)
            self.assertFalse(detail["A2"].protection.locked)
            self.assertTrue(detail["S2"].protection.locked)
            self.assertTrue(detail["X2"].protection.locked)
            self.assertEqual("source_sha256", rates["E1"].value)
            workbook.close()

    def test_blank_rate_cells_are_checked_at_the_source_row_before_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "cost.xlsx"
            build_cost(target)
            workbook = load_workbook(target, data_only=False)
            rates = workbook["제비율"]
            rates["A2"] = "BLANK-RATE"
            rates["C2"] = None
            rates["A3"] = "ZERO-RATE"
            rates["C3"] = 0
            rate_formula = workbook["내역"]["S2"].value
            status_formula = workbook["내역"]["X2"].value
            rate_ranges = {token.value for token in Tokenizer(rate_formula).items if token.subtype == "RANGE"}
            status_ranges = {token.value for token in Tokenizer(status_formula).items if token.subtype == "RANGE"}
            self.assertIsNone(rates["C2"].value)
            self.assertEqual(0, rates["C3"].value)
            self.assertIn("제비율!C$2:C$101", rate_ranges)
            for column in "BDEFGHIJKLMNO":
                self.assertIn(f"제비율!{column}$2:{column}$101", status_ranges)
            self.assertIn('="상한없음"', status_formula)
            workbook.close()

    def test_existing_output_directory_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "existing"
            output.mkdir()
            marker = output / "keep.txt"
            marker.write_text("keep", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                run(output)
            self.assertEqual("keep", marker.read_text(encoding="utf-8"))

    def test_direct_generator_refuses_existing_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "existing.xlsx"
            target.write_bytes(b"keep")
            with self.assertRaises(FileExistsError):
                build_quantity(target)
            self.assertEqual(b"keep", target.read_bytes())

    def test_strict_lookup_rejects_blank_duplicate_unverified_and_unit_mismatch(self) -> None:
        blank, blank_status = strict_price_lookup(
            [{"item_code": "A", "unit_price": "", "verified": True}], "A"
        )
        duplicate, duplicate_status = strict_price_lookup([
            {"item_code": "B", "unit_price": "1", "verified": True},
            {"item_code": "B", "unit_price": "2", "verified": True},
        ], "B")
        unverified, unverified_status = strict_price_lookup(
            [{"item_code": "C", "unit_price": "1", "verified": False}], "C"
        )
        wrong_unit, wrong_unit_status = strict_price_lookup(
            [{"item_code": "D", "unit_price": "1", "verified": True, "unit": "kg"}], "D", "m3"
        )
        for invalid in ("NaN", "Infinity", "-Infinity", "not-a-number"):
            value, status = strict_price_lookup(
                [{"item_code": "E", "unit_price": invalid, "verified": True}], "E"
            )
            self.assertIsNone(value)
            self.assertEqual("단가 숫자 아님", status)
        self.assertIsNone(blank)
        self.assertEqual("단가 공란", blank_status)
        self.assertIsNone(duplicate)
        self.assertEqual("단가 중복", duplicate_status)
        self.assertIsNone(unverified)
        self.assertEqual("단가 미검증", unverified_status)
        self.assertIsNone(wrong_unit)
        self.assertEqual("단위 다름", wrong_unit_status)

    def test_safe_compare_rejects_nonobject_and_existing_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request = root / "request.json"
            request.write_text("[]", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "must be an object"):
                safe_compare(request, root / "nonobject-output")
            request.write_text(json.dumps({"design": [], "criterion": {}}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "design and criterion must be objects"):
                safe_compare(request, root / "nested-nonobject-output")
            request.write_text(json.dumps({"design": {}, "criterion": {}}), encoding="utf-8")
            existing = root / "existing-output"
            existing.mkdir()
            marker = existing / "keep.txt"
            marker.write_text("keep", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                safe_compare(request, existing)
            self.assertEqual("keep", marker.read_text(encoding="utf-8"))

    def test_trace_formula_regression(self) -> None:
        self.assertFalse(formula_metrics('IF(B2="","","입력 "&G2")')["balanced"])
        self.assertTrue(formula_metrics('IF(B2="","","입력 "&G2)')["balanced"])


if __name__ == "__main__":
    unittest.main()
