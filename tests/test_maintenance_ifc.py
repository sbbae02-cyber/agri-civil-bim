from __future__ import annotations

import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import ifcopenshell

from scripts.maintenance_ifc import (
    CUSTOM_PSET,
    SOURCE,
    attach_inspection_record,
    create_synthetic_pump_ifc,
    read_custom_record,
)


class MaintenanceIfcTests(unittest.TestCase):
    def test_synthetic_pump_custom_record_roundtrip_preserves_fields(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output = root / "input.ifc", root / "linked.ifc"
            create_synthetic_pump_ifc(source)
            summary = attach_inspection_record(source, output, "2026-01-02")
            record = read_custom_record(output)
            model = ifcopenshell.open(str(output))
            pump = model.by_type("IfcPump")[0]
            self.assertEqual(summary["custom_pset"], CUSTOM_PSET)
            self.assertEqual(record["PropertySetStatus"], "CUSTOM_UNAPPROVED_NOT_IFC_STANDARD_OR_EMPLOYER_APPROVED")
            self.assertEqual(record["SourceKey"], SOURCE["source_key"])
            self.assertEqual(record["SourceDocumentSHA256"], SOURCE["source_document_sha256"])
            self.assertEqual(record["InspectionDate"], "2026-01-02")
            self.assertEqual(record["ConditionGrade"], "")
            self.assertEqual(record["ConditionGradeStatus"], "U_NOT_AUTOMATICALLY_ASSIGNED")
            self.assertEqual(pump.Name, "SYNTHETIC_PUMP_001")
            self.assertNotEqual(summary["input_ifc_sha256"], summary["output_ifc_sha256"])

    def test_wrong_object_invalid_date_and_grade_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.ifc"
            create_synthetic_pump_ifc(source)
            with self.assertRaisesRegex(ValueError, "calendar date"):
                attach_inspection_record(source, root / "date.ifc", "2026-02-30")
            with self.assertRaisesRegex(ValueError, "must remain blank"):
                attach_inspection_record(source, root / "grade.ifc", "2026-01-02", "A")
            wrong = root / "wrong.ifc"
            model = ifcopenshell.file(schema="IFC4")
            model.create_entity("IfcValve", GlobalId="0" * 22, Name="SYNTHETIC_PUMP_001")
            model.write(str(wrong))
            with self.assertRaisesRegex(ValueError, "target pump"):
                attach_inspection_record(wrong, root / "wrong-out.ifc", "2026-01-02")

    def test_existing_output_and_input_collision_are_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.ifc"
            create_synthetic_pump_ifc(source)
            existing = root / "existing.ifc"
            existing.write_bytes(b"keep")
            with self.assertRaises(FileExistsError):
                attach_inspection_record(source, existing, "2026-01-02")
            self.assertEqual(existing.read_bytes(), b"keep")
            with self.assertRaisesRegex(ValueError, "must differ"):
                attach_inspection_record(source, source, "2026-01-02")

    def test_input_provenance_uses_the_parsed_byte_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output = root / "input.ifc", root / "linked.ifc"
            create_synthetic_pump_ifc(source)
            original_bytes = source.read_bytes()
            original_open = ifcopenshell.open

            def mutate_original_after_snapshot(path: str):
                if Path(path).resolve() != source.resolve():
                    source.write_bytes(original_bytes + b"\n/* source path mutated after snapshot */\n")
                return original_open(path)

            with patch("scripts.maintenance_ifc.ifcopenshell.open", side_effect=mutate_original_after_snapshot):
                summary = attach_inspection_record(source, output, "2026-01-02")
            self.assertEqual(summary["input_ifc_sha256"], sha256(original_bytes).hexdigest())
            self.assertNotEqual(summary["input_ifc_sha256"], sha256(source.read_bytes()).hexdigest())
            self.assertEqual(read_custom_record(output)["InspectionDate"], "2026-01-02")


if __name__ == "__main__":
    unittest.main()
