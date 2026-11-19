import tempfile
import unittest
from pathlib import Path

from scripts import ifc_mobile_split as mod



class SplitTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.p = Path(self.d.name)
        self.src = self.p / "source.ifc"
        self.ids = mod.create_synthetic_fixture(self.src)

    def tearDown(self):
        self.d.cleanup()

    def split_a(self, name="a"):
        return mod.split_subset(self.src, self.p / f"{name}.ifc", self.p / f"{name}.json", [self.ids["spaces"][0]], [self.ids["elements"][0]])

    def expected_a(self):
        source, _, _ = mod._frozen_model(self.src)
        project = source.by_type("IfcProject")[0]
        space = source.by_guid(self.ids["spaces"][0])
        element = source.by_guid(self.ids["elements"][0])
        containment = [(relation, relation.RelatingStructure, element) for relation in source.by_type("IfcRelContainedInSpatialStructure") if relation.RelatingStructure.GlobalId == space.GlobalId for element in relation.RelatedElements if element.GlobalId == self.ids["elements"][0]]
        ancestors = mod._spatial_ancestors(space)
        pairs = {(parent.GlobalId, child.GlobalId) for _, parent, child in ancestors}
        return mod._selection_contract(project, [space], [element], containment, pairs, [parent for _, parent, _ in ancestors])

    def test_two_segments_preserve_full_contract_and_aggregate_hierarchy(self):
        a = self.split_a("a")
        b = mod.split_subset(self.src, self.p / "b.ifc", self.p / "b.json", [self.ids["spaces"][1]], [self.ids["elements"][1]])
        self.assertTrue(a["verification"]["selected_representation_preserved"])
        self.assertTrue(b["verification"]["crs_preserved"])
        output = mod.ifcopenshell.open(str(self.p / "a.ifc"))
        types = {(rel.RelatingObject.is_a(), rel.RelatedObjects[0].is_a()) for rel in output.by_type("IfcRelAggregates")}
        self.assertTrue({("IfcProject", "IfcSite"), ("IfcSite", "IfcBuilding"), ("IfcBuilding", "IfcBuildingStorey"), ("IfcBuildingStorey", "IfcSpace")}.issubset(types))
        self.assertLessEqual(a["output_bytes"], mod.MAX_OUTPUT_BYTES)

    def test_verifier_rejects_mutated_placement_units_pset_and_extra_element(self):
        self.split_a()
        output_path = self.p / "a.ifc"
        expected = self.expected_a()
        model = mod.ifcopenshell.open(str(output_path))
        element = model.by_guid(self.ids["elements"][0])
        element.ObjectPlacement.RelativePlacement.Location.Coordinates = (999.0, 0.0, 0.0)
        model.by_type("IfcSIUnit")[0].Prefix = "MILLI"  # length-unit scale mutation
        pset = [rel.RelatingPropertyDefinition for rel in element.IsDefinedBy if rel.RelatingPropertyDefinition.Name == "CustomSyntheticTag"][0]
        pset.HasProperties[0].NominalValue.wrappedValue = "MUTATED"
        model.create_entity("IfcSpace", GlobalId=mod.gid(), Name="UNSELECTED")
        model.write(str(output_path))
        with self.assertRaisesRegex(ValueError, "units mismatch"):
            mod.verify_subset(output_path, [self.ids["spaces"][0]], [self.ids["elements"][0]], expected)
        model = mod.ifcopenshell.open(str(output_path))
        model.by_type("IfcSIUnit")[0].Prefix = None
        model.write(str(output_path))
        with self.assertRaisesRegex(ValueError, "GlobalId set mismatch"):
            mod.verify_subset(output_path, [self.ids["spaces"][0]], [self.ids["elements"][0]], expected)
        model = mod.ifcopenshell.open(str(output_path))
        for item in [item for item in model.by_type("IfcSpace") if item.GlobalId not in self.ids["spaces"]]:
            model.remove(item)
        model.write(str(output_path))
        with self.assertRaisesRegex(ValueError, "placement mismatch|property-set mismatch"):
            mod.verify_subset(output_path, [self.ids["spaces"][0]], [self.ids["elements"][0]], expected)
    def test_verifier_rejects_ancestor_property_mutation(self):
        model = mod.ifcopenshell.open(str(self.src))
        site = model.by_type("IfcSite")[0]
        prop = model.create_entity("IfcPropertySingleValue", Name="AncestorTag", NominalValue=model.create_entity("IfcText", "SOURCE"))
        pset = model.create_entity("IfcPropertySet", GlobalId=mod.gid(), Name="CustomAncestorTag", HasProperties=[prop])
        model.create_entity("IfcRelDefinesByProperties", GlobalId=mod.gid(), RelatedObjects=[site], RelatingPropertyDefinition=pset)
        model.write(str(self.src))
        self.split_a()
        expected = self.expected_a()
        output = self.p / "a.ifc"
        model = mod.ifcopenshell.open(str(output))
        output_site = model.by_type("IfcSite")[0]
        changed = [rel.RelatingPropertyDefinition for rel in output_site.IsDefinedBy if rel.RelatingPropertyDefinition.Name == "CustomAncestorTag"][0]
        changed.HasProperties[0].NominalValue.wrappedValue = "MUTATED"
        model.write(str(output))
        with self.assertRaisesRegex(ValueError, "property-set or quantity mismatch"):
            mod.verify_subset(output, [self.ids["spaces"][0]], [self.ids["elements"][0]], expected)

    def test_standard_crs_without_custom_pset_is_supported(self):
        model = mod.ifcopenshell.open(str(self.src))
        for relation in list(model.by_type("IfcRelDefinesByProperties")):
            if relation.RelatingPropertyDefinition.Name == mod.CRS_PSET:
                model.remove(relation)
        model.write(str(self.src))
        result = self.split_a("standard")
        self.assertTrue(result["verification"]["crs_preserved"])

    def test_injected_output_byte_boundary_and_plus_one_rejection(self):
        baseline = self.split_a("baseline")
        exact = baseline["output_bytes"]
        ok = mod.split_subset(self.src, self.p / "exact.ifc", self.p / "exact.json", [self.ids["spaces"][0]], [self.ids["elements"][0]], max_output_bytes=exact)
        self.assertEqual(ok["output_bytes"], exact)
        rejected = self.p / "rejected.ifc"
        with self.assertRaisesRegex(ValueError, "byte limit"):
            mod.split_subset(self.src, rejected, self.p / "rejected.json", [self.ids["spaces"][0]], [self.ids["elements"][0]], max_output_bytes=exact - 1)
        self.assertFalse(rejected.exists())

    def test_shared_aggregate_relation_and_space_quantity_are_preserved(self):
        model = mod.ifcopenshell.open(str(self.src))
        spaces = [model.by_guid(value) for value in self.ids["spaces"]]
        for relation in list(model.by_type("IfcRelAggregates")):
            if relation.RelatingObject.is_a("IfcBuildingStorey"):
                model.remove(relation)
        storey = model.by_type("IfcBuildingStorey")[0]
        model.create_entity("IfcRelAggregates", GlobalId=mod.gid(), RelatingObject=storey, RelatedObjects=spaces)
        quantity = model.create_entity("IfcQuantityLength", Name="SyntheticLength", LengthValue=12.5)
        quantities = model.create_entity("IfcElementQuantity", GlobalId=mod.gid(), Name="SyntheticQto", Quantities=[quantity])
        model.create_entity("IfcRelDefinesByProperties", GlobalId=mod.gid(), RelatedObjects=[spaces[0]], RelatingPropertyDefinition=quantities)
        model.write(str(self.src))
        result = mod.split_subset(self.src, self.p / "both.ifc", self.p / "both.json", self.ids["spaces"], self.ids["elements"])
        self.assertTrue(result["verification"]["selected_property_sets_preserved"])
        output = mod.ifcopenshell.open(str(self.p / "both.ifc"))
        storey_relations = [relation for relation in output.by_type("IfcRelAggregates") if relation.RelatingObject.is_a("IfcBuildingStorey")]
        self.assertEqual(len(storey_relations), 1)
        self.assertEqual({item.GlobalId for item in storey_relations[0].RelatedObjects}, set(self.ids["spaces"]))
        self.assertEqual(output.by_guid(self.ids["spaces"][0]).IsDefinedBy[0].RelatingPropertyDefinition.is_a(), "IfcElementQuantity")


    def test_manifest_can_publish_to_a_distinct_new_parent(self):
        output = self.p / "ifc-output" / "a.ifc"
        manifest = self.p / "manifests" / "a.json"
        result = mod.split_subset(self.src, output, manifest, [self.ids["spaces"][0]], [self.ids["elements"][0]])
        self.assertTrue(output.is_file())
        self.assertTrue(manifest.is_file())
        self.assertEqual(result["output_name"], "a.ifc")
        self.assertEqual(manifest.parent.name, "manifests")

    def test_manifest_publication_failure_removes_its_output_link(self):
        original_link = mod.os.link
        calls = []
        def fail_second(source, target):
            calls.append(Path(target))
            if len(calls) == 2:
                raise FileExistsError("simulated manifest race")
            return original_link(source, target)
        mod.os.link = fail_second
        try:
            with self.assertRaisesRegex(FileExistsError, "manifest race"):
                self.split_a("race")
        finally:
            mod.os.link = original_link
        self.assertFalse((self.p / "race.ifc").exists())
        self.assertFalse((self.p / "race.json").exists())
    def test_manifest_race_preserves_concurrent_replacement(self):
        source_ifc = self.p / "staged.ifc"; source_manifest = self.p / "staged.json"
        source_ifc.write_bytes(b"staged-ifc"); source_manifest.write_bytes(b"staged-manifest")
        output = self.p / "output.ifc"; manifest = self.p / "output.json"
        original_link = mod.os.link; calls = []
        def replace_then_fail(source, target):
            calls.append(Path(target))
            if len(calls) == 2:
                output.unlink(); output.write_bytes(b"concurrent-user-file")
                raise FileExistsError("simulated manifest race")
            return original_link(source, target)
        mod.os.link = replace_then_fail
        try:
            with self.assertRaisesRegex(FileExistsError, "manifest race"):
                mod._publish_pair(source_ifc, source_manifest, output, manifest)
        finally:
            mod.os.link = original_link
        self.assertEqual(output.read_bytes(), b"concurrent-user-file")
        self.assertFalse(manifest.exists())

    def test_rejects_cross_space_element(self):
        with self.assertRaisesRegex(ValueError, "containment"):
            mod.split_subset(self.src, self.p / "x.ifc", self.p / "x.json", [self.ids["spaces"][0]], [self.ids["elements"][1]])

    def test_rejects_unpreservable_relationship(self):
        model = mod.ifcopenshell.open(str(self.src))
        group = model.create_entity("IfcGroup", GlobalId=mod.gid(), Name="SYN_GROUP")
        model.create_entity("IfcRelAssignsToGroup", GlobalId=mod.gid(), RelatedObjects=[model.by_guid(self.ids["elements"][0])], RelatingGroup=group)
        model.write(str(self.src))
        with self.assertRaisesRegex(ValueError, "outside preservable subset"):
            self.split_a("relationship")

    def test_rejects_existing_output_without_mutation(self):
        output = self.p / "same.ifc"
        output.write_bytes(b"sentinel")
        with self.assertRaises(FileExistsError):
            mod.split_subset(self.src, output, self.p / "m.json", [self.ids["spaces"][0]], [self.ids["elements"][0]])
        self.assertEqual(output.read_bytes(), b"sentinel")

    def test_rejects_same_path(self):
        with self.assertRaises(ValueError):
            mod.split_subset(self.src, self.src, self.p / "m.json", [self.ids["spaces"][0]], [self.ids["elements"][0]])


if __name__ == "__main__":
    unittest.main()
