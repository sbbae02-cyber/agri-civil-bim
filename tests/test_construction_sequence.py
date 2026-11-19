"""Synthetic-only tests for schedule sidecars and local IFC viewer filtering."""
from __future__ import annotations

import hashlib
import json
import re
import uuid
import unittest
from pathlib import Path

from scripts import construction_sequence as sequence
from scripts import ifc_viewer_export as viewer
from scripts import synthetic_ifc_channel as channel


def fixture() -> dict:
    return {
        "fixture_id": "synthetic-sequence",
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


def embedded_data(path: Path) -> dict:
    match = re.search(r'<script id="viewer-data" type="application/json">(.*?)</script>', path.read_text(encoding="utf-8"), re.S)
    if not match:
        raise AssertionError("viewer data element not found")
    return json.loads(match.group(1))


class ConstructionSequenceTests(unittest.TestCase):
    def preserved_run_root(self) -> Path:
        """Keep synthetic test artifacts under the shared _work tree; never auto-delete."""
        root = Path(__file__).resolve().parents[3] / "_work" / "T28" / "test-fixtures" / self._testMethodName / uuid.uuid4().hex
        root.mkdir(parents=True, exist_ok=False)
        (root / "fixture-status.txt").write_text("SYNTHETIC_TEST_ONLY; retained by design\n", encoding="utf-8")
        return root

    def synthetic_ifc_with_two_elements(self, root: Path) -> tuple[Path, list[str]]:
        source = root / "synthetic.ifc"
        channel.generate(fixture(), source)
        model = viewer.ifcopenshell.open(str(source))
        first = model.by_type("IfcBuildingElementProxy")[0]
        second = model.create_entity(
            "IfcBuildingElementProxy",
            GlobalId=viewer.ifcopenshell.guid.new(),
            Name="SYNTHETIC_SEQUENCE_SECOND",
            Representation=first.Representation,
        )
        model.write(str(source))
        return source, [first.GlobalId, second.GlobalId]

    def sidecar(self, guids: list[str]) -> dict:
        return {
            "schema": sequence.SCHEMA,
            "data_classification": "synthetic",
            "coordinate_reference": {"status": "verified", "reference_id": "SYNTHETIC-LOCAL-REFERENCE"},
            "sequences": [
                {
                    "sequence_id": "SYNTH-STA-000",
                    "station_start": 0.0,
                    "station_end": 10.0,
                    "start_date": "2026-01-01",
                    "end_date": "2026-01-31",
                    "element_guids": [guids[0]],
                    "issues": [{"issue_id": "SYNTH-ISSUE-1", "kind": "safety", "status": "unverified", "evidence_id": "SYNTHETIC-EVIDENCE-1"}],
                },
                {
                    "sequence_id": "SYNTH-STA-010",
                    "station_start": 10.0,
                    "station_end": 20.0,
                    "start_date": "2026-02-01",
                    "end_date": "2026-02-28",
                    "element_guids": [guids[1]],
                },
            ],
        }

    def test_dates_change_the_exported_visible_guid_set(self) -> None:
        root = self.preserved_run_root()
        source, guids = self.synthetic_ifc_with_two_elements(root)
        sidecar = root / "sequence.json"
        sidecar.write_text(json.dumps(self.sidecar(guids)), encoding="utf-8")
        january = root / "january.html"
        february = root / "february.html"
        jan_result = viewer.export_viewer(source, january, schedule_path=sidecar, as_of="2026-01-15")
        feb_result = viewer.export_viewer(source, february, schedule_path=sidecar, as_of="2026-02-15")
        jan_data = embedded_data(january)
        feb_data = embedded_data(february)
        self.assertEqual([row["guid"] for row in jan_data["meshes"]], [guids[0]])
        self.assertEqual([row["guid"] for row in feb_data["meshes"]], [guids[1]])
        self.assertNotEqual(jan_data["initial_active_guids"], feb_data["initial_active_guids"])
        self.assertEqual(jan_result["initial_active_guid_count"], 1)
        self.assertEqual(feb_result["schedule_source_sha256"], hashlib.sha256(json.dumps(self.sidecar(guids)).encode()).hexdigest())

    def test_rejects_unknown_guid_reversed_dates_and_unverified_coordinate_reference(self) -> None:
        base = self.sidecar(["known-guid-1", "known-guid-2"])
        with self.assertRaisesRegex(ValueError, "absent"):
            sequence.validate_sidecar(base, available_guids={"different-guid"})
        reversed_dates = self.sidecar(["known-guid-1", "known-guid-2"])
        reversed_dates["sequences"][0]["start_date"] = "2026-02-02"
        with self.assertRaisesRegex(ValueError, "start_date"):
            sequence.validate_sidecar(reversed_dates)
        no_crs = self.sidecar(["known-guid-1", "known-guid-2"])
        no_crs["coordinate_reference"]["status"] = "unverified"
        with self.assertRaisesRegex(ValueError, "coordinate_reference"):
            sequence.validate_sidecar(no_crs)

    def test_rejects_duplicate_ifc_global_ids_and_global_issue_ids(self) -> None:
        sidecar = self.sidecar(["known-guid-1", "known-guid-2"])
        with self.assertRaisesRegex(ValueError, "duplicate GlobalId"):
            sequence.validate_sidecar(sidecar, available_guids=["known-guid-1", "known-guid-1", "known-guid-2"])
        duplicated_issue = self.sidecar(["known-guid-1", "known-guid-2"])
        duplicated_issue["sequences"][1]["issues"] = [{
            "issue_id": "SYNTH-ISSUE-1",
            "kind": "interference",
            "status": "open",
            "evidence_id": "SYNTHETIC-EVIDENCE-2",
        }]
        with self.assertRaisesRegex(ValueError, "issue_id"):
            sequence.validate_sidecar(duplicated_issue)

    def test_no_active_date_and_existing_output_do_not_publish(self) -> None:
        root = self.preserved_run_root()
        source, guids = self.synthetic_ifc_with_two_elements(root)
        sidecar = root / "sequence.json"
        sidecar.write_text(json.dumps(self.sidecar(guids)), encoding="utf-8")
        output = root / "none.html"
        with self.assertRaisesRegex(ValueError, "no active"):
            viewer.export_viewer(source, output, schedule_path=sidecar, as_of="2026-03-01")
        self.assertFalse(output.exists())
        output.write_text("preserve", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            viewer.export_viewer(source, output, schedule_path=sidecar, as_of="2026-01-15")
        self.assertEqual(output.read_text(encoding="utf-8"), "preserve")


if __name__ == "__main__":
    unittest.main()
