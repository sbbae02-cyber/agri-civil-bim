"""Synthetic-only regression tests for the IFC open-channel fixture CLI."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ifcopenshell

from scripts import synthetic_ifc_channel as channel


def fixture() -> dict:
    return {
        "fixture_id": "synthetic-channel-001",
        "fixture_status": "SYNTHETIC_TEST_ONLY",
        "source_key": "SYNTHETIC-ONLY",
        "delivery_approval_status": "U_NOT_APPROVED",
        "approved_lod": "",
        "approved_ifc_schema": "",
        "length": 2.0,
        "inner_width": 1.0,
        "inner_depth": 0.5,
        "wall_thickness": 0.1,
        "base_thickness": 0.2,
    }


class SyntheticIfcChannelTests(unittest.TestCase):
    def test_geometry_and_qto_are_preserved_in_synthetic_ifc(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "channel.ifc"
            expected = channel.generate(fixture(), output)
            model = ifcopenshell.open(str(output))
            proxy = model.by_type("IfcBuildingElementProxy")[0]
            solids = proxy.Representation.Representations[0].Items
            quantities = model.by_type("IfcElementQuantity")[0].Quantities
        values = {item.Name: getattr(item, "LengthValue", getattr(item, "VolumeValue", getattr(item, "AreaValue", None))) for item in quantities}
        self.assertEqual(model.schema, "IFC4")
        self.assertEqual(len(solids), 3)
        self.assertEqual(expected["Length"], 2.0)
        self.assertEqual(values["ConcreteVolume"], 0.68)
        self.assertEqual(values["InnerBaseArea"], 2.0)

    def test_existing_ifc_output_is_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "existing.ifc"
            output.write_bytes(b"keep")
            with self.assertRaises(FileExistsError):
                channel.generate(fixture(), output)
            self.assertEqual(output.read_bytes(), b"keep")

    def test_invalid_or_overflow_dimensions_are_rejected_before_generation(self) -> None:
        invalid = fixture()
        invalid["length"] = 10**100000
        with self.assertRaises(ValueError):
            channel.validate_fixture(invalid)
        invalid = fixture()
        invalid["inner_width"] = True
        with self.assertRaises(ValueError):
            channel.validate_fixture(invalid)

    def test_cli_rejects_existing_expected_and_same_output_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "fixture.json"
            output = root / "channel.ifc"
            expected = root / "expected.json"
            source.write_text(json.dumps(fixture()), encoding="utf-8")
            expected.write_text("keep", encoding="utf-8")
            with patch.object(sys, "argv", ["synthetic_ifc_channel.py", "--fixture", str(source), "--output", str(output), "--expected", str(expected)]):
                with self.assertRaises(FileExistsError):
                    channel.main()
            self.assertEqual(expected.read_text(encoding="utf-8"), "keep")
            same = root / "same.ifc"
            with patch.object(sys, "argv", ["synthetic_ifc_channel.py", "--fixture", str(source), "--output", str(same), "--expected", str(same)]):
                with self.assertRaises(ValueError):
                    channel.main()


if __name__ == "__main__":
    unittest.main()
