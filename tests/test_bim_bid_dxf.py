import csv
import json
import os
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch

from scripts.bid_api import fetch_json
from scripts.bim_validate import INPUT_FIELDS, validate_csv
from scripts.dxf_inventory import inventory


class BimValidatorTests(unittest.TestCase):
    def _write_csv(self, path, fields, rows):
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    def test_unverified_accuracy_makes_row_unverifiable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            schema = root / "schema.csv"
            self._write_csv(schema, ["property_set", "property_name", "data_type", "unit", "required_for_record"],
                            [{"property_set": "Survey", "property_name": "Elevation", "data_type": "number", "unit": "m", "required_for_record": "yes"}])
            data = root / "data.csv"
            values = {field: "" for field in INPUT_FIELDS}
            values.update({"record_id": "P-1", "property_set": "Survey", "property_name": "Elevation", "value": "12.50", "unit": "m", "value_context": "design", "crs": "EPSG:5186", "provenance_source": "local survey report", "provenance_hash": "a" * 64, "provenance_version": "v1", "retrieved_date": "2026-11-19", "equipment_accuracy_verified": "false"})
            self._write_csv(data, list(INPUT_FIELDS), [values])
            report = validate_csv(data, schema)
            self.assertEqual(report["counts"]["unverifiable"], 1)
            self.assertIn("equipment accuracy is not verified", report["rows"][0]["unverifiable_reasons"])

    def test_design_and_operation_are_separate_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            schema = root / "schema.csv"
            self._write_csv(schema, ["property_set", "property_name", "data_type", "unit", "required_for_record"],
                            [{"property_set": "Pump", "property_name": "Level", "data_type": "number", "unit": "m", "required_for_record": "no"}])
            base = {field: "x" for field in INPUT_FIELDS}
            base.update({"record_id": "P-1", "property_set": "Pump", "property_name": "Level", "value": "1", "unit": "m", "crs": "EPSG:5186", "provenance_hash": "b" * 64, "retrieved_date": "2026-11-19", "equipment_accuracy_verified": "true", "equipment_accuracy": "0.01", "equipment_accuracy_unit": "m"})
            data = root / "data.csv"
            self._write_csv(data, list(INPUT_FIELDS), [dict(base, value_context="design"), dict(base, value_context="operation")])
            report = validate_csv(data, schema)
            self.assertEqual(report["counts"]["error"], 0)


class BidApiTests(unittest.TestCase):
    def test_missing_key_stops_before_network(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True), patch("urllib.request.urlopen") as mocked:
            with self.assertRaisesRegex(RuntimeError, "network request was not attempted"):
                fetch_json("https://apis.data.go.kr/example", Path(directory) / "raw.json", Path(directory) / "meta.json")
            mocked.assert_not_called()

    def test_key_in_url_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "must not contain an API key"):
                fetch_json("https://apis.data.go.kr/example?serviceKey=secret", Path(directory) / "raw.json", Path(directory) / "meta.json")

    def test_existing_output_stops_before_network(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"DATA_GO_KR_SERVICE_KEY": "secret"}, clear=True), patch("urllib.request.urlopen") as mocked:
            root = Path(directory)
            output = root / "raw.json"
            output.write_text("keep", encoding="utf-8")
            with self.assertRaisesRegex(FileExistsError, "output already exists"):
                fetch_json("https://apis.data.go.kr/example", output, root / "meta.json")
            mocked.assert_not_called()

    def test_saved_metadata_does_not_contain_key_or_full_url(self):
        class FakeResponse:
            status = 200
            headers = Message()

            def __enter__(self):
                self.headers["Content-Type"] = "application/json"
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b'{"ok":true}'

        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"DATA_GO_KR_SERVICE_KEY": "TOP-SECRET"}, clear=True), patch("urllib.request.urlopen", return_value=FakeResponse()):
            root = Path(directory)
            fetch_json("https://apis.data.go.kr/example", root / "raw.json", root / "meta.json", params={"pageNo": "1"})
            logged = (root / "meta.json").read_text(encoding="utf-8")
            self.assertNotIn("TOP-SECRET", logged)
            self.assertNotIn("https://", logged)
            self.assertEqual(json.loads((root / "raw.json").read_text(encoding="utf-8")), {"ok": True})


class DxfInventoryTests(unittest.TestCase):
    def test_inventory_counts_without_length_inference(self):
        try:
            import ezdxf
            from ezdxf import units
        except ImportError:
            self.skipTest("ezdxf is not installed")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.dxf"
            document = ezdxf.new("R2010")
            document.units = units.M
            modelspace = document.modelspace()
            modelspace.add_line((0, 0), (100, 0), dxfattribs={"layer": "ALIGNMENT"})
            modelspace.add_circle((0, 0), 5, dxfattribs={"layer": "STRUCTURE"})
            document.saveas(path)
            result = inventory(path)
            self.assertEqual(result["entity_counts"], {"CIRCLE": 1, "LINE": 1})
            self.assertEqual(result["insunits_name"], "Meters")
            self.assertFalse(result["quantity_inference_performed"])
            self.assertFalse(result["length_calculation_performed"])


if __name__ == "__main__":
    unittest.main()
