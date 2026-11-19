"""Synthetic-only DXF to GeoJSON regression tests."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts import cad_geojson


class CadGeojsonTests(unittest.TestCase):
    def test_same_new_create_paths_are_rejected_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "same.new"
            with self.assertRaises(ValueError):
                cad_geojson.create_fixture(path, path)
            self.assertFalse(path.exists())

    def test_existing_create_or_geojson_outputs_are_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dxf = root / "fixture.dxf"
            metadata = root / "fixture.json"
            dxf.write_bytes(b"keep")
            with self.assertRaises(FileExistsError):
                cad_geojson.create_fixture(dxf, metadata)
            self.assertEqual(dxf.read_bytes(), b"keep")
            dxf.unlink()
            cad_geojson.create_fixture(dxf, metadata)
            output = root / "existing.geojson"
            output.write_text("keep", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                cad_geojson.convert(dxf, metadata, output)
            self.assertEqual(output.read_text(encoding="utf-8"), "keep")

    def test_synthetic_dxf_roundtrip_preserves_supported_geometry_and_qto_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dxf = root / "fixture.dxf"
            metadata = root / "fixture.json"
            geojson = root / "fixture.geojson"
            cad_geojson.create_fixture(dxf, metadata)
            converted = cad_geojson.convert(dxf, metadata, geojson)
            verified = cad_geojson.verify(dxf, geojson)
        self.assertEqual(verified["status"], "pass")
        self.assertEqual(sorted(feature["id"] for feature in converted["features"]), ["A-001", "L-001", "P-001"])
        self.assertEqual(sorted(feature["geometry"]["type"] for feature in converted["features"]), ["LineString", "Point", "Polygon"])
        self.assertEqual(converted["provenance"]["output_crs"], "OGC:CRS84 (RFC 7946 longitude, latitude)")

    def test_missing_or_changed_metadata_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dxf = root / "fixture.dxf"
            metadata = root / "fixture.json"
            cad_geojson.create_fixture(dxf, metadata)
            metadata.write_text(json.dumps({"synthetic": True}), encoding="utf-8")
            with self.assertRaises(cad_geojson.MissingCRSError):
                cad_geojson.convert(dxf, metadata, root / "missing.geojson")


if __name__ == "__main__":
    unittest.main()
