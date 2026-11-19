from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

from scripts.build_qto_templates import build_quantity, formula_metrics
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
            overhead_formula = cost["내역"]["D2"].value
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
