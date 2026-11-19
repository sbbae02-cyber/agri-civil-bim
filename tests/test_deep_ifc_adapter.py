from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from scripts import deep_ifc_adapter as module

RICH_RECORDS = (
    ("Review.Measurement", "12.5", "synthetic_unit", "synthetic_context", "https://example.test/source", "synthetic_only"),
    ("Review.Unknown", "", "", "synthetic_context", "", "U"),
)


def records_json_bytes(records=RICH_RECORDS):
    payload = {
        "records": [dict(zip(module.RECORD_KEYS, record, strict=True)) for record in records]
    }
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


class DeepIfcAdapterTests(unittest.TestCase):
    def test_synthetic_roundtrip_preserves_recursive_placement_and_u_records(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.ifc"
            output = root / "ifc-output" / "output.ifc"
            manifest = root / "manifest-output" / "manifest.json"
            module.create_synthetic_input(source)
            result = module.attach_and_verify(source, output, manifest)
            self.assertTrue(result["guid_preserved"])
            self.assertTrue(result["placement_preserved"])
            self.assertTrue(result["properties_roundtrip_exact"])
            self.assertTrue(result["blank_u_records_preserved"])
            self.assertTrue(result["input_unchanged"])
            self.assertEqual(("0", "1", "0"), result["input_placement"]["axis"])
            self.assertEqual(("1", "0", "0"), result["input_placement"]["ref_direction"])
            self.assertEqual(("100", "200", "300"), result["input_placement"]["parent"]["location"])
            self.assertFalse(result["official_ifc_standard_pset"])
            self.assertFalse(result["employer_approved"])

    def test_actual_input_contract_uses_explicit_guid_and_rich_records(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output, manifest = root / "input.ifc", root / "output.ifc", root / "manifest.json"
            module.create_synthetic_input(source)
            source_model, _ = module.maintenance_ifc._open_frozen_ifc(source)
            element_id = module.maintenance_ifc._find_target(source_model).GlobalId
            frozen = module.freeze_records_bytes(records_json_bytes(), source_id="synthetic-review-records")
            result = module.attach_and_verify(
                source, output, manifest, records=frozen,
                element_id=element_id, synthetic_only=False,
            )
            self.assertFalse(result["synthetic_only"])
            self.assertTrue(result["properties_roundtrip_exact"])
            self.assertEqual(frozen.snapshot_sha256, result["records_snapshot_sha256"])
            self.assertEqual(len(frozen.raw_bytes), result["records_snapshot_bytes"])
            self.assertEqual("synthetic-review-records", result["records_source_id"])
            output_model, _ = module.maintenance_ifc._open_frozen_ifc(output)
            actual = module._read_pset(output_model.by_guid(element_id))
            self.assertEqual("synthetic_unit", actual["R001.Review.Measurement.unit"])
            self.assertEqual("synthetic_context", actual["R001.Review.Measurement.context"])
            self.assertEqual("https://example.test/source", actual["R001.Review.Measurement.source"])

    def test_record_schema_and_duplicate_identity_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate record identity"):
            module._validate_records((RICH_RECORDS[0], RICH_RECORDS[0]))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "records.json"
            path.write_text(json.dumps({"records": [{"name": "x"}]}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "must contain exactly"):
                module.load_records(path)

    def test_actual_mode_rejects_records_without_frozen_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.ifc"
            module.create_synthetic_input(source)
            model, _ = module.maintenance_ifc._open_frozen_ifc(source)
            element_id = module.maintenance_ifc._find_target(model).GlobalId
            with self.assertRaisesRegex(ValueError, "FrozenRecords snapshot"):
                module.attach_and_verify(
                    source, root / "output.ifc", root / "manifest.json",
                    records=RICH_RECORDS, element_id=element_id, synthetic_only=False,
                )

    def test_records_file_mutation_after_freeze_keeps_original_snapshot_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.ifc"
            records_path = root / "records.json"
            original = records_json_bytes()
            records_path.write_bytes(original)
            frozen = module.load_records(records_path, source_id="frozen-synthetic-input")
            records_path.write_bytes(records_json_bytes((
                ("Changed.Record", "changed", "", "operation", "", "U"),
            )))
            module.create_synthetic_input(source)
            model, _ = module.maintenance_ifc._open_frozen_ifc(source)
            element_id = module.maintenance_ifc._find_target(model).GlobalId
            result = module.attach_and_verify(
                source, root / "output.ifc", root / "manifest.json",
                records=frozen, element_id=element_id, synthetic_only=False,
            )
            self.assertEqual(hashlib.sha256(original).hexdigest().upper(), result["records_snapshot_sha256"])
            self.assertEqual(len(original), result["records_snapshot_bytes"])
            self.assertNotEqual(
                result["records_snapshot_sha256"],
                hashlib.sha256(records_path.read_bytes()).hexdigest().upper(),
            )

    def test_frozen_records_object_cannot_claim_mismatched_hash_or_length(self):
        frozen = module.freeze_records_bytes(records_json_bytes(), source_id="synthetic-records")
        forged = module.FrozenRecords(
            records=frozen.records, raw_bytes=frozen.raw_bytes,
            snapshot_sha256="0" * 64, snapshot_bytes=frozen.snapshot_bytes + 1,
            source_id=frozen.source_id,
        )
        with self.assertRaisesRegex(ValueError, "does not match"):
            module._validate_frozen_records(forged)

    def test_duplicate_property_names_are_rejected(self):
        prop_a = SimpleNamespace(Name="same", NominalValue=SimpleNamespace(wrappedValue="a"))
        prop_b = SimpleNamespace(Name="same", NominalValue=SimpleNamespace(wrappedValue="b"))
        definition = SimpleNamespace(
            Name=module.PSET, HasProperties=[prop_a, prop_b],
            is_a=lambda name: name == "IfcPropertySet",
        )
        element = SimpleNamespace(IsDefinedBy=[SimpleNamespace(RelatingPropertyDefinition=definition)])
        with self.assertRaisesRegex(ValueError, "duplicate property names"):
            module._read_pset(element)

    def test_existing_outputs_are_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output, manifest = root / "input.ifc", root / "output.ifc", root / "manifest.json"
            module.create_synthetic_input(source)
            output.write_text("keep", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                module.attach_and_verify(source, output, manifest)
            self.assertEqual("keep", output.read_text(encoding="utf-8"))
            self.assertFalse(manifest.exists())

    def test_publish_pair_rolls_back_only_new_output_if_second_link_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            staged_ifc, staged_manifest = root / "staged.ifc", root / "staged.json"
            output, manifest = root / "output.ifc", root / "manifest.json"
            staged_ifc.write_bytes(b"synthetic-ifc")
            staged_manifest.write_text("{}", encoding="utf-8")
            real_link = os.link
            calls = 0

            def fail_second(source, destination):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise FileExistsError("synthetic race")
                return real_link(source, destination)

            with mock.patch.object(module.os, "link", side_effect=fail_second):
                with self.assertRaises(FileExistsError):
                    module._publish_pair(staged_ifc, staged_manifest, output, manifest)
            self.assertFalse(output.exists())
            self.assertFalse(manifest.exists())
            self.assertEqual(b"synthetic-ifc", staged_ifc.read_bytes())


if __name__ == "__main__":
    unittest.main()
