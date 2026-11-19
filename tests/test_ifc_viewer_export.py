"""Regression tests for the local static IFC mesh viewer export."""
from __future__ import annotations

import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import ifc_viewer_export as viewer
from scripts import synthetic_ifc_channel as channel


def fixture() -> dict:
    return {"fixture_id":"synthetic-channel-viewer","fixture_status":"SYNTHETIC_TEST_ONLY","source_key":"SYNTHETIC-ONLY","delivery_approval_status":"U_NOT_APPROVED","approved_lod":"","approved_ifc_schema":"","length":2.0,"inner_width":1.0,"inner_depth":0.5,"wall_thickness":0.1,"base_thickness":0.2}


def embedded_data(document: str) -> dict:
    match = re.search(r'<script id="viewer-data" type="application/json">(.*?)</script>', document, re.S)
    if not match:
        raise AssertionError("viewer data element not found")
    return json.loads(match.group(1))


class IfcViewerExportTests(unittest.TestCase):
    def make_ifc(self, root: Path) -> Path:
        source = root / "synthetic.ifc"
        channel.generate(fixture(), source)
        return source

    def test_synthetic_mesh_units_guid_and_source_hash_are_exported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = self.make_ifc(root); output = root / "viewer.html"
            expected_sha = hashlib.sha256(source.read_bytes()).hexdigest()
            result = viewer.export_viewer(source, output)
            content = output.read_text(encoding="utf-8"); data = embedded_data(content)
        self.assertEqual(data["source_sha256"], expected_sha)
        self.assertEqual(result["mesh_count"], 1)
        self.assertEqual(data["meshes"][0]["type"], "IfcBuildingElementProxy")
        self.assertEqual(len(data["meshes"][0]["vertices"]) % 3, 0)
        self.assertGreater(len(data["meshes"][0]["faces"]), 0)
        self.assertTrue(any(row["unit_type"] == "LENGTHUNIT" and row["name"] == "METRE" for row in data["units"]))
        self.assertIn("not independently verified", data["mesh_coordinate_unit_status"])
        self.assertIn('id="element-select"', content)
        self.assertEqual(data["meshes"][0]["placement"]["source_status"], "ObjectPlacement missing")
        self.assertIn("외부 통신을 사용하지 않습니다", content)
        self.assertNotIn("<script src=", content)
        self.assertNotIn("https://", content)

    def test_existing_output_and_size_limit_leave_no_replacement(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = self.make_ifc(root); output = root / "viewer.html"; output.write_text("keep", encoding="utf-8")
            with self.assertRaises(FileExistsError): viewer.export_viewer(source, output)
            self.assertEqual(output.read_text(encoding="utf-8"), "keep")
            limited = root / "limited.html"
            with self.assertRaisesRegex(ValueError, "ifc_mobile_split.py"):
                viewer.export_viewer(source, limited, max_output_bytes=1)
            self.assertFalse(limited.exists())

    def test_geometry_engine_applies_product_profile_and_mapped_placements(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = self.make_ifc(root)
            model = viewer.ifcopenshell.open(str(source))
            first = model.by_type("IfcBuildingElementProxy")[0]
            def placement(x, y, z, rotate=False):
                point = model.create_entity("IfcCartesianPoint", Coordinates=(x, y, z))
                axis = model.create_entity("IfcAxis2Placement3D", Location=point,
                    Axis=model.create_entity("IfcDirection", DirectionRatios=(0.,0.,1.)),
                    RefDirection=model.create_entity("IfcDirection", DirectionRatios=((0.,1.,0.) if rotate else (1.,0.,0.))))
                return model.create_entity("IfcLocalPlacement", RelativePlacement=axis)
            first.ObjectPlacement = placement(10., 0., 0.)
            source_rep = first.Representation.Representations[0]
            # This is deliberately on the SweptArea: the geometry engine must
            # apply the profile-local placement before product/mapped placement.
            for solid in source_rep.Items:
                solid.SweptArea.Position = model.create_entity(
                    "IfcAxis2Placement2D",
                    Location=model.create_entity("IfcCartesianPoint", Coordinates=(0.25, 0.0)),
                )
            rep_map = model.create_entity("IfcRepresentationMap", MappingOrigin=model.create_entity("IfcAxis2Placement3D", Location=model.create_entity("IfcCartesianPoint", Coordinates=(0.,0.,0.))), MappedRepresentation=source_rep)
            mapped_item = model.create_entity("IfcMappedItem", MappingSource=rep_map, MappingTarget=model.create_entity("IfcCartesianTransformationOperator3D", LocalOrigin=model.create_entity("IfcCartesianPoint", Coordinates=(0.,0.,0.))))
            mapped_rep = model.create_entity("IfcShapeRepresentation", ContextOfItems=source_rep.ContextOfItems, RepresentationIdentifier="Body", RepresentationType="MappedRepresentation", Items=[mapped_item])
            second = model.create_entity("IfcBuildingElementProxy", GlobalId=viewer.ifcopenshell.guid.new(), Name="SYNTHETIC_MAPPED_CHANNEL", ObjectPlacement=placement(0., 20., 0., rotate=True), Representation=model.create_entity("IfcProductDefinitionShape", Representations=[mapped_rep]))
            model.write(str(source))
            data = viewer.extract_view_data(source.read_bytes())
        self.assertEqual(len(data["meshes"]), 2)
        by_name = {mesh["name"]: mesh for mesh in data["meshes"]}
        first_vertices = by_name["SYNTHETIC_OPEN_CHANNEL_FIXTURE"]["vertices"]
        self.assertGreater(min(first_vertices[::3]), 9.9)  # product x = 10
        self.assertGreater(min(first_vertices[1::3]), -0.36)  # SweptArea.Position x = 0.25
        self.assertGreater(min(by_name["SYNTHETIC_MAPPED_CHANNEL"]["vertices"][1::3]), 17.9)
        self.assertIn("matrix", by_name["SYNTHETIC_MAPPED_CHANNEL"]["placement"])

    def test_geometry_failure_and_empty_input_are_not_successes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = self.make_ifc(root); output = root / "viewer.html"
            with patch.object(viewer.ifcopenshell.geom, "create_shape", side_effect=RuntimeError("synthetic geometry failure")):
                with self.assertRaisesRegex(ValueError, "geometry extraction failed"):
                    viewer.export_viewer(source, output)
            self.assertFalse(output.exists())
            empty = root / "empty.ifc"; empty.write_bytes(b"")
            with self.assertRaisesRegex(ValueError, "empty"):
                viewer.export_viewer(empty, root / "empty.html")


if __name__ == "__main__":
    unittest.main()
