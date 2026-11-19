import unittest
from decimal import Decimal

from scripts.quantities import (
    average_end_area,
    catch_basin_quantity,
    formwork_area,
    rebar_mass,
    rectangular_concrete,
)
from scripts.template_adapter import calculate_template_row


class QuantityTests(unittest.TestCase):
    def test_average_end_area_uses_decimal_exactly(self):
        result = average_end_area("10.0", "2.25", "3.75")
        self.assertEqual(result.value, Decimal("30.000"))
        self.assertEqual(result.unit, "m3")
        self.assertIn("A_start", result.rule)

    def test_float_is_rejected_to_avoid_binary_rounding(self):
        with self.assertRaisesRegex(TypeError, "float is not accepted"):
            average_end_area(0.1, "1", "1")

    def test_negative_dimension_rejected(self):
        with self.assertRaisesRegex(ValueError, "nonnegative"):
            rectangular_concrete("-1", "2", "3")

    def test_nan_and_infinity_are_rejected(self):
        for value in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "finite"):
                average_end_area(value, "1", "1")

    def test_fractional_count_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "integer"):
            rectangular_concrete("1", "2", "3", "1.5")

    def test_formwork_includes_only_explicit_faces(self):
        result = formwork_area(["2.5", "3.5"], "2")
        self.assertEqual(result.value, Decimal("12.0"))
        self.assertIn("Only explicitly listed", result.assumptions[0])

    def test_rebar_requires_explicit_unit_mass(self):
        result = rebar_mass("100", "0.888")
        self.assertEqual(result.value, Decimal("88.800"))
        self.assertIn("verified source", result.assumptions[0])

    def test_catch_basin_count_must_be_integer(self):
        with self.assertRaisesRegex(ValueError, "integer"):
            catch_basin_quantity("1.5")

    def test_template_earthwork_prefers_explicit_end_areas(self):
        result = calculate_template_row({"work_type": "터파기", "length_m": "20", "area_start_m2": "1", "area_end_m2": "3", "count": "1"})
        self.assertEqual(result.value, Decimal("40"))

    def test_template_formwork_requires_factor_source(self):
        with self.assertRaisesRegex(ValueError, "source is required"):
            calculate_template_row({"work_type": "거푸집", "length_m": "10", "depth_height_m": "2", "shape_factor": "2", "count": "1"})

    def test_template_preserves_provided_source_without_certifying_it(self):
        result = calculate_template_row({"work_type": "콘크리트", "length_m": "2", "width_m": "3", "depth_height_m": "4", "source": " 합성 입력 근거 "})
        self.assertEqual(result.value, Decimal("24"))
        self.assertEqual(result.inputs["work_type"], "콘크리트")
        self.assertEqual(result.inputs["source"], " 합성 입력 근거 ")
        self.assertEqual(result.inputs["source_status"], "provided_unverified")

    def test_template_marks_missing_source_unverified(self):
        result = calculate_template_row({"work_type": "집수정", "count": "2"})
        self.assertEqual(result.inputs["work_type"], "집수정")
        self.assertEqual(result.inputs["source"], "[미확인]")
        self.assertEqual(result.inputs["source_status"], "missing_unverified")

    def test_common_earthwork_formula_keeps_each_work_type_distinct(self):
        rows = [
            calculate_template_row({"work_type": name, "length_m": "10", "area_start_m2": "1", "area_end_m2": "3", "source": "합성 단면"})
            for name in ("터파기", "되메우기", "잔토")
        ]
        self.assertEqual([item.value for item in rows], [Decimal("20")] * 3)
        self.assertEqual([item.rule for item in rows], ["V=L*(A_start+A_end)/2"] * 3)
        self.assertEqual([item.inputs["work_type"] for item in rows], ["터파기", "되메우기", "잔토"])


if __name__ == "__main__":
    unittest.main()
