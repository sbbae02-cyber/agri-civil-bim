import json
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.gis_wrappers import run_command
from scripts.ifc_qto import extract_declared_quantities
from scripts.pdf_extract import extract_pdf


class ExtractAndWrapperTests(unittest.TestCase):
    def test_pdf_output_is_marked_noncertified(self):
        try:
            import pymupdf as fitz
        except ImportError:
            try:
                import fitz
            except ImportError:
                self.skipTest("PyMuPDF is not installed")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.pdf"
            document = fitz.open()
            page = document.new_page()
            page.insert_text((72, 72), "1.2 Candidate clause")
            document.save(path)
            document.close()
            markdown, metadata = extract_pdf(path)
            self.assertIn("비인증 추출본", markdown)
            self.assertFalse(metadata["certified_rules"])
            self.assertEqual(metadata["page_count"], 1)
            self.assertEqual(len(metadata["source_sha256"]), 64)

    def test_command_wrapper_records_hash_and_streams(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "dem.tif"
            source.write_bytes(b"local-dem-placeholder")
            log = root / "run.json"
            code = run_command([sys.executable, "-c", "print('ok')"], log, [source])
            record = json.loads(log.read_text(encoding="utf-8"))
            self.assertEqual(code, 0)
            self.assertEqual(record["stdout"].strip(), "ok")
            self.assertEqual(len(record["inputs"][0]["sha256"]), 64)
            with self.assertRaisesRegex(FileExistsError, "log already exists"):
                run_command([sys.executable, "-c", "print('again')"], log, [source])

    def test_ifc_extracts_only_declared_quantity_with_unit_status(self):
        try:
            import ifcopenshell
            import ifcopenshell.guid
        except ImportError:
            self.skipTest("IfcOpenShell is not installed")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "declared.ifc"
            model = ifcopenshell.file(schema="IFC4")
            wall = model.create_entity("IfcWall", GlobalId=ifcopenshell.guid.new(), Name="W-1")
            quantity = model.create_entity("IfcQuantityLength", Name="Length", LengthValue=12.5)
            quantity_set = model.create_entity("IfcElementQuantity", GlobalId=ifcopenshell.guid.new(), Name="BaseQuantities", Quantities=[quantity])
            model.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(), RelatedObjects=[wall], RelatingPropertyDefinition=quantity_set)
            model.write(str(path))
            rows = extract_declared_quantities(path)
            self.assertEqual(rows[0]["quantity_name"], "Length")
            self.assertEqual(rows[0]["value"], "12.5")
            self.assertEqual(rows[0]["unit_status"], "project length unit")
            self.assertEqual(rows[0]["method"], "declared IfcElementQuantity")


if __name__ == "__main__":
    unittest.main()
