from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts import revit_dynamo_qto as MODULE


class Id:
    def __init__(self, value):
        self.Value = value


class Category:
    Id = Id(20)
    Name = "SyntheticCategory"
    HasMaterialQuantities = True


class Material:
    def __init__(self, name):
        self.Name = name


class Document:
    Title = "SyntheticModel"
    PathName = "C:/synthetic/model.rvt"

    def GetElement(self, material_id):
        return Material("M" + str(material_id.Value))


DOCUMENT = Document()


class Element:
    Category = Category()

    def __init__(self, unique_id="U-1", host=(1,), paint=(1,), volume=8.0, area=4.0):
        self.UniqueId = unique_id
        self.Id = Id(10)
        self.Document = DOCUMENT
        self._host = [Id(value) for value in host]
        self._paint = [Id(value) for value in paint]
        self._volume = volume
        self._area = area

    def GetMaterialIds(self, painted):
        return self._paint if painted else self._host

    def GetMaterialVolume(self, material_id):
        if isinstance(self._volume, Exception):
            raise self._volume
        return self._volume

    def GetMaterialArea(self, material_id, painted):
        if isinstance(self._area, Exception):
            raise self._area
        return self._area + (1 if painted else 0)


class UnitTypeId:
    CubicMeters = "cubic-meters"
    SquareMeters = "square-meters"


class UnitUtils:
    calls = []

    @classmethod
    def ConvertFromInternalUnits(cls, value, unit):
        cls.calls.append((value, unit))
        return value / (8 if unit == UnitTypeId.CubicMeters else 4)


def collect(elements):
    UnitUtils.calls = []
    return MODULE.collect_selected_material_qto(
        elements, unwrap=lambda value: value, unit_utils=UnitUtils,
        unit_type_id=UnitTypeId, host_version="synthetic",
    )


class RevitDynamoQtoTests(unittest.TestCase):
    def test_host_and_paint_are_separate_and_api_units_are_used(self):
        result = collect([Element()])
        self.assertEqual([row["material_role"] for row in result["rows"]], ["host", "paint"])
        host, paint = result["rows"]
        self.assertEqual(host["volume"], {"value": "1", "unit": "m3", "status": "measured", "detail": ""})
        self.assertEqual(host["area"]["value"], "1")
        self.assertEqual(paint["volume"]["status"], "not_applicable")
        self.assertEqual(paint["area"]["value"], "1.25")
        self.assertIn((8.0, "cubic-meters"), UnitUtils.calls)
        self.assertIn((4.0, "square-meters"), UnitUtils.calls)
        self.assertIn((5.0, "square-meters"), UnitUtils.calls)

    def test_zero_missing_and_unsupported_are_not_conflated(self):
        zero = collect([Element(volume=0.0, area=0.0, paint=())])["rows"][0]
        self.assertEqual(zero["volume"]["status"], "zero")
        self.assertEqual(zero["volume"]["value"], "0")
        missing = collect([Element(host=(), paint=())])["rows"][0]
        self.assertEqual(missing["volume"]["status"], "missing")
        unsupported = collect([Element(volume=RuntimeError("unsupported"), paint=())])["rows"][0]
        self.assertEqual(unsupported["volume"]["status"], "unsupported")
        self.assertEqual(unsupported["volume"]["value"], "")

    def test_empty_ids_distinguish_unsupported_category(self):
        element = Element(host=(), paint=())
        element.Category = type(
            "UnsupportedCategory", (),
            {"Id": Id(21), "Name": "Unsupported", "HasMaterialQuantities": False},
        )()
        row = collect([element])["rows"][0]
        self.assertEqual(row["volume"]["status"], "unsupported_category")
        self.assertEqual(row["area"]["value"], "")

    def test_duplicate_or_blank_unique_id_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            collect([Element("same"), Element("same")])
        with self.assertRaisesRegex(ValueError, "nonblank"):
            collect([Element("")])

    def test_provenance_and_selection_digest_are_deterministic(self):
        first = collect([Element("B"), Element("A")])
        second = collect([Element("A"), Element("B")])
        self.assertEqual(first["audit"]["selected_unique_ids_sha256"], second["audit"]["selected_unique_ids_sha256"])
        self.assertEqual(first["audit"]["selection_scope"], "explicit Dynamo IN[0] only")
        self.assertFalse(first["audit"]["transaction_used"])
        self.assertFalse(first["audit"]["model_modified"])

    def test_export_is_exclusive_and_preserves_audit(self):
        result = collect([Element()])
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "audit.json"
            MODULE.write_audit_json(result, output)
            parsed = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(parsed["schema_version"], MODULE.SCHEMA_VERSION)
            with self.assertRaises(FileExistsError):
                MODULE.write_audit_json(result, output)


if __name__ == "__main__":
    unittest.main()
