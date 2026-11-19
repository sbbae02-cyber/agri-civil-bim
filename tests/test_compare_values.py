import unittest

from scripts.compare_values import compare


SOURCE = {"title": "verified source", "url": "https://example.invalid/source", "version": "v1", "clause": "1.2", "verified": True}


class CompareTests(unittest.TestCase):
    def test_equal_decimal_strings(self):
        result = compare({"value": "1.00", "unit": "m"}, {"value": "1", "unit": "m", "source": SOURCE})
        self.assertEqual(result.status, "같음")

    def test_different_is_not_called_wrong(self):
        result = compare({"value": "1", "unit": "m"}, {"value": "2", "unit": "m", "source": SOURCE})
        self.assertEqual(result.status, "다름")

    def test_unverified_source_is_unverifiable(self):
        source = dict(SOURCE, verified=False)
        result = compare({"value": "1", "unit": "m"}, {"value": "1", "unit": "m", "source": source})
        self.assertEqual(result.status, "확인 불가")

    def test_unit_conversion_is_not_guessed(self):
        result = compare({"value": "1", "unit": "m"}, {"value": "1000", "unit": "mm", "source": SOURCE})
        self.assertEqual(result.status, "확인 불가")
        self.assertIn("unit mismatch", result.reason)


if __name__ == "__main__":
    unittest.main()
