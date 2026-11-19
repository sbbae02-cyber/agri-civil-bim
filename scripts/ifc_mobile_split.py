"""Local IFC subset splitter for explicitly selected local IFC data.

The tool never simplifies geometry to meet the 50,000,000-byte user limit.  It
publishes only after a temporary output passes an explicit preservation contract.
Unsupported relations are rejected instead of silently removed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path

import ifcopenshell
import ifcopenshell.guid

MAX_OUTPUT_BYTES = 50_000_000  # 50 MB in the user's stated decimal-byte sense.
CRS_PSET = "CustomCRS_DECLARED"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def gid() -> str:
    return ifcopenshell.guid.new()


def _new(path: Path, label: str) -> None:
    if path.exists():
        raise FileExistsError(f"refusing to overwrite existing {label}")


def _frozen_model(path: Path):
    data = path.read_bytes()
    with tempfile.NamedTemporaryFile(suffix=".ifc", delete=False) as handle:
        frozen = Path(handle.name)
        handle.write(data)
    try:
        return ifcopenshell.open(str(frozen)), sha256_bytes(data), data
    finally:
        frozen.unlink(missing_ok=True)


def _ids(values: list[str], label: str) -> list[str]:
    if not values or any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError(f"{label} must contain nonblank GlobalId values")
    if len(set(values)) != len(values):
        raise ValueError(f"duplicate {label} GlobalId")
    return values


def _json_scalar(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _entity_value(value, seen: set[int] | None = None):
    """Deterministic, value-bearing snapshot of a local entity graph."""
    if seen is None:
        seen = set()
    if isinstance(value, (tuple, list)):
        return [_entity_value(item, seen.copy()) for item in value]
    if not hasattr(value, "is_a"):
        return _json_scalar(value)
    marker = value.id()
    if marker in seen:
        return {"ref": getattr(value, "GlobalId", None) or f"{value.is_a()}#{marker}"}
    nested = seen | {marker}
    data = {"type": value.is_a()}
    global_id = getattr(value, "GlobalId", None)
    if global_id:
        data["global_id"] = global_id
    for key, item in value.get_info(include_identifier=False, recursive=False).items():
        if key in {"type", "id", "GlobalId", "OwnerHistory"}:
            continue
        data[key] = _entity_value(item, nested)
    return data


def _defined_property_contract(item) -> list[dict]:
    rows = []
    for relation in getattr(item, "IsDefinedBy", ()):
        definition = getattr(relation, "RelatingPropertyDefinition", None)
        if definition is None or definition.is_a() not in {"IfcPropertySet", "IfcElementQuantity"}:
            raise ValueError("property definition is outside preservable subset")
        rows.append(_entity_value(definition))
    return sorted(rows, key=lambda row: (row.get("global_id", ""), row.get("Name", "")))

def _unit_contract(project):
    return _entity_value(project.UnitsInContext)


def _standard_crs_contract(project):
    contexts = getattr(project, "RepresentationContexts", ()) or ()
    operations = []
    for context in contexts:
        for operation in getattr(context, "HasCoordinateOperation", ()) or ():
            operations.append(_entity_value(operation))
    return sorted(operations, key=lambda row: json.dumps(row, ensure_ascii=False, sort_keys=True))


def _custom_crs_contract(project):
    for relation in getattr(project, "IsDefinedBy", ()):
        pset = getattr(relation, "RelatingPropertyDefinition", None)
        if pset and pset.is_a("IfcPropertySet") and pset.Name == CRS_PSET:
            return _entity_value(pset)
    return None


def _crs_contract(project):
    standard = _standard_crs_contract(project)
    custom = _custom_crs_contract(project)
    if not standard and custom is None:
        raise ValueError("source must declare standard IFC CRS or CustomCRS_DECLARED; no CRS is inferred")
    return {"standard": standard, "custom": custom}


def _placement_contract(item):
    placement = getattr(item, "ObjectPlacement", None)
    if placement is None:
        raise ValueError("selected entity has no placement")
    return _entity_value(placement)


def _representation_contract(item):
    representation = getattr(item, "Representation", None)
    if representation is None:
        raise ValueError("selected element has no representation; geometry/representation preservation cannot be verified")
    return _entity_value(representation)


def _spatial_ancestors(space):
    """Return project/site/building/storey ancestors required for a selected space."""
    result = []
    current = space
    visited = {space.id()}
    while True:
        decomposes = list(getattr(current, "Decomposes", ()) or ())
        if len(decomposes) > 1:
            raise ValueError("selected spatial entity has ambiguous aggregate parents")
        if not decomposes:
            break
        relation = decomposes[0]
        parent = relation.RelatingObject
        if parent.id() in visited:
            raise ValueError("spatial aggregate hierarchy contains a cycle")
        if parent.is_a() not in {"IfcProject", "IfcSite", "IfcBuilding", "IfcBuildingStorey"}:
            raise ValueError("selected spatial ancestor is outside supported aggregate hierarchy")
        result.append((relation, parent, current))
        visited.add(parent.id())
        current = parent
    return result


def _reject_unpreservable_relationships(model, selected, supported_relations: set[str]) -> None:
    for item in selected:
        for inverse in model.get_inverse(item):
            if inverse.is_a("IfcRelationship") and inverse.is_a() not in supported_relations:
                raise ValueError("selected entity has relationship outside preservable subset; split is blocked")


def _write_temp(model, directory: Path, max_output_bytes: int) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=directory, suffix=".pending", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        model.write(str(temporary))
        size = temporary.stat().st_size
        if size > max_output_bytes:
            raise ValueError(f"output exceeds configured byte limit: {size} bytes")
        return temporary
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _stage_json(directory: Path, result: dict) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=directory, suffix=".json.pending", delete=False, mode="w", encoding="utf-8", newline="\n") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")
        return Path(handle.name)


def _publish_pair(temporary_ifc: Path, temporary_manifest: Path, output: Path, manifest: Path) -> None:
    _new(output, "IFC output"); _new(manifest, "manifest")
    published_output = False
    try:
        os.link(temporary_ifc, output); published_output = True
        os.link(temporary_manifest, manifest)
    except Exception:
        if published_output and output.exists() and os.path.samefile(temporary_ifc, output):
            output.unlink()  # only unlink the exact hard link this call created
        raise

def _copy_coordinate_operations(source_project, output_project, output) -> None:
    """Copy IFC4 coordinate operations onto the output project contexts."""
    source_contexts = list(getattr(source_project, "RepresentationContexts", ()) or ())
    output_contexts = list(getattr(output_project, "RepresentationContexts", ()) or ())
    if len(source_contexts) != len(output_contexts):
        raise ValueError("project representation contexts changed before CRS copy")
    for source_context, output_context in zip(source_contexts, output_contexts):
        for operation in getattr(source_context, "HasCoordinateOperation", ()) or ():
            if operation.is_a() != "IfcMapConversion":
                raise ValueError("coordinate operation type is outside preservable subset")
            values = operation.get_info(include_identifier=False, recursive=False)
            attributes = {key: value for key, value in values.items() if key not in {"type", "id", "SourceCRS", "TargetCRS"}}
            attributes["SourceCRS"] = output_context
            attributes["TargetCRS"] = output.add(operation.TargetCRS)
            output.create_entity("IfcMapConversion", **attributes)

def _selection_contract(project, spaces, elements, containment, aggregate_pairs, ancestors):
    contract_items = [project, *ancestors, *spaces, *elements]
    return {
        "project_units": _unit_contract(project),
        "crs": _crs_contract(project),
        "spaces": {space.GlobalId: _placement_contract(space) for space in spaces},
        "elements": {
            element.GlobalId: {
                "placement": _placement_contract(element),
                "representation": _representation_contract(element),
            }
            for element in elements
        },
        "defined_properties": {item.GlobalId: _defined_property_contract(item) for item in contract_items},
        "containment": sorted((space.GlobalId, element.GlobalId) for _, space, element in containment),
        "aggregates": sorted(aggregate_pairs),
    }


def split_subset(input_ifc: Path, output_ifc: Path, manifest: Path, space_ids: list[str], element_ids: list[str], *, max_output_bytes: int = MAX_OUTPUT_BYTES) -> dict:
    if not isinstance(max_output_bytes, int) or isinstance(max_output_bytes, bool) or max_output_bytes < 1:
        raise ValueError("max_output_bytes must be a positive integer")
    if len({input_ifc.resolve(), output_ifc.resolve(), manifest.resolve()}) != 3:
        raise ValueError("input, output, manifest paths must differ")
    _new(output_ifc, "IFC output")
    _new(manifest, "manifest")
    space_ids = _ids(space_ids, "space")
    element_ids = _ids(element_ids, "element")
    source, input_hash, input_bytes = _frozen_model(input_ifc)
    projects = source.by_type("IfcProject")
    if len(projects) != 1 or not getattr(projects[0], "UnitsInContext", None):
        raise ValueError("source must have exactly one project with units")
    project = projects[0]
    spaces, elements = [], []
    for value in space_ids:
        item = source.by_guid(value)
        if not item or not item.is_a("IfcSpace"):
            raise ValueError("selected space GlobalId is missing or not IfcSpace")
        spaces.append(item)
    for value in element_ids:
        item = source.by_guid(value)
        if not item or not item.is_a("IfcElement"):
            raise ValueError("selected element GlobalId is missing or not IfcElement")
        elements.append(item)
    ancestors = [entry for space in spaces for entry in _spatial_ancestors(space)]
    ancestor_entities = {parent.GlobalId: parent for _, parent, _ in ancestors}
    supported = {"IfcRelContainedInSpatialStructure", "IfcRelDefinesByProperties", "IfcRelAggregates"}
    _reject_unpreservable_relationships(source, [project, *spaces, *elements, *ancestor_entities.values()], supported)
    requested_elements = set(element_ids)
    containment = []
    for relation in source.by_type("IfcRelContainedInSpatialStructure"):
        if relation.RelatingStructure.GlobalId in set(space_ids):
            for element in relation.RelatedElements:
                if element.GlobalId in requested_elements:
                    containment.append((relation, relation.RelatingStructure, element))
    if {element.GlobalId for _, _, element in containment} != requested_elements:
        raise ValueError("each selected element must have containment in a selected space; cross-segment relation is not silently dropped")
    aggregate_pairs = {(parent.GlobalId, child.GlobalId) for _, parent, child in ancestors}
    expected = _selection_contract(project, spaces, elements, containment, aggregate_pairs, list(ancestor_entities.values()))

    output = ifcopenshell.file(schema=source.schema_identifier)
    cloned = {}
    for entity in [project, *ancestor_entities.values(), *spaces, *elements]:
        cloned[entity.GlobalId] = output.add(entity)
    _copy_coordinate_operations(project, cloned[project.GlobalId], output)
    property_relations = {}
    for item in [project, *ancestor_entities.values(), *spaces, *elements]:
        for relation in getattr(item, "IsDefinedBy", ()):
            definition = getattr(relation, "RelatingPropertyDefinition", None)
            if definition and definition.is_a() in {"IfcPropertySet", "IfcElementQuantity"}:
                property_relations[relation.GlobalId] = relation
    for relation in property_relations.values():
        related = [cloned[item.GlobalId] for item in relation.RelatedObjects if item.GlobalId in cloned]
        if related:
            output.create_entity("IfcRelDefinesByProperties", GlobalId=relation.GlobalId, Name=relation.Name, Description=relation.Description, RelatedObjects=related, RelatingPropertyDefinition=output.add(relation.RelatingPropertyDefinition))
    aggregate_groups = {}
    for relation, parent, child in ancestors:
        aggregate_groups.setdefault(relation.GlobalId, [relation, parent, []])[2].append(child)
    for relation, parent, children in aggregate_groups.values():
        output.create_entity("IfcRelAggregates", GlobalId=relation.GlobalId, Name=relation.Name, Description=relation.Description, RelatingObject=cloned[parent.GlobalId], RelatedObjects=[cloned[child.GlobalId] for child in {item.GlobalId: item for item in children}.values()])
    containment_groups = {}
    for relation, space, element in containment:
        containment_groups.setdefault(relation.GlobalId, [relation, space, []])[2].append(element)
    for relation, space, children in containment_groups.values():
        output.create_entity("IfcRelContainedInSpatialStructure", GlobalId=relation.GlobalId, Name=relation.Name, Description=relation.Description, RelatedElements=[cloned[element.GlobalId] for element in {item.GlobalId: item for item in children}.values()], RelatingStructure=cloned[space.GlobalId])

    temporary = _write_temp(output, output_ifc.parent, max_output_bytes)
    try:
        verification = verify_subset(temporary, space_ids, element_ids, expected, max_output_bytes=max_output_bytes)
        result = {
        "input_name": input_ifc.name,
        "input_sha256": input_hash,
        "input_bytes": len(input_bytes),
        "output_name": output_ifc.name,
        "output_sha256": sha256_file(temporary),
        "output_bytes": temporary.stat().st_size,
        "limit_bytes": max_output_bytes,
        "limit_interpretation": "50 MB = 50,000,000 bytes (user requirement)",
        "selected_space_ids": space_ids,
        "selected_element_ids": element_ids,
        "verification": verification,
        }
        staged_manifest = _stage_json(manifest.parent, result)
        try:
            _publish_pair(temporary, staged_manifest, output_ifc, manifest)
        finally:
            staged_manifest.unlink(missing_ok=True)
        return result
    finally:
        temporary.unlink(missing_ok=True)


def verify_subset(path: Path, space_ids: list[str], element_ids: list[str], expected: dict, *, max_output_bytes: int = MAX_OUTPUT_BYTES) -> dict:
    model = ifcopenshell.open(str(path))
    projects = model.by_type("IfcProject")
    if len(projects) != 1 or not getattr(projects[0], "UnitsInContext", None):
        raise ValueError("roundtrip project units missing")
    project = projects[0]
    if _unit_contract(project) != expected["project_units"]:
        raise ValueError("roundtrip project units mismatch")
    if _crs_contract(project) != expected["crs"]:
        raise ValueError("roundtrip CRS mismatch")
    actual_spaces = {item.GlobalId for item in model.by_type("IfcSpace")}
    actual_elements = {item.GlobalId for item in model.by_type("IfcElement")}
    if actual_spaces != set(space_ids) or actual_elements != set(element_ids):
        raise ValueError("roundtrip selected space/element GlobalId set mismatch")
    for value in space_ids:
        item = model.by_guid(value)
        if not item or _placement_contract(item) != expected["spaces"][value]:
            raise ValueError("roundtrip selected space placement mismatch")
    for value in element_ids:
        item = model.by_guid(value)
        if not item or _placement_contract(item) != expected["elements"][value]["placement"]:
            raise ValueError("roundtrip selected element placement mismatch")
        if _representation_contract(item) != expected["elements"][value]["representation"]:
            raise ValueError("roundtrip selected element representation mismatch")
    contract_items = []
    for value in expected["defined_properties"]:
        item = model.by_guid(value)
        if item is None:
            raise ValueError("roundtrip property-contract entity missing")
        contract_items.append(item)
    for item in contract_items:
        if _defined_property_contract(item) != expected["defined_properties"][item.GlobalId]:
            raise ValueError("roundtrip property-set or quantity mismatch")
    aggregate_pairs = sorted((rel.RelatingObject.GlobalId, child.GlobalId) for rel in model.by_type("IfcRelAggregates") for child in rel.RelatedObjects)
    if aggregate_pairs != expected["aggregates"]:
        raise ValueError("roundtrip aggregate hierarchy mismatch")
    pairs = sorted((relation.RelatingStructure.GlobalId, item.GlobalId) for relation in model.by_type("IfcRelContainedInSpatialStructure") for item in relation.RelatedElements)
    if pairs != expected["containment"]:
        raise ValueError("roundtrip containment mismatch")
    if path.stat().st_size > max_output_bytes:
        raise ValueError("roundtrip output exceeds configured byte limit")
    return {"global_ids_preserved": True, "selected_placements_preserved": True, "project_units_preserved": True, "crs_preserved": True, "selected_property_sets_preserved": True, "selected_representation_preserved": True, "selected_containment_preserved": True, "output_within_byte_limit": True}


def create_synthetic_fixture(path: Path) -> dict:
    _new(path, "synthetic IFC input")
    model = ifcopenshell.file(schema="IFC4")
    origin = model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
    context = model.create_entity("IfcGeometricRepresentationContext", ContextIdentifier="Model", ContextType="Model", CoordinateSpaceDimension=3, Precision=1e-6, WorldCoordinateSystem=model.create_entity("IfcAxis2Placement3D", Location=origin))
    metre = model.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
    project = model.create_entity("IfcProject", GlobalId=gid(), Name="SYNTHETIC_SPLIT_FIXTURE", RepresentationContexts=[context], UnitsInContext=model.create_entity("IfcUnitAssignment", Units=[metre]))
    projected = model.create_entity("IfcProjectedCRS", Name="EPSG:5186")
    model.create_entity("IfcMapConversion", SourceCRS=context, TargetCRS=projected, Eastings=100.0, Northings=200.0, OrthogonalHeight=0.0, XAxisAbscissa=1.0, XAxisOrdinate=0.0, Scale=1.0)
    crs_prop = model.create_entity("IfcPropertySingleValue", Name="CRS", NominalValue=model.create_entity("IfcText", "EPSG:5186"))
    crs_pset = model.create_entity("IfcPropertySet", GlobalId=gid(), Name=CRS_PSET, HasProperties=[crs_prop])
    model.create_entity("IfcRelDefinesByProperties", GlobalId=gid(), RelatedObjects=[project], RelatingPropertyDefinition=crs_pset)
    site = model.create_entity("IfcSite", GlobalId=gid(), Name="SYN_SITE")
    building = model.create_entity("IfcBuilding", GlobalId=gid(), Name="SYN_BUILDING")
    storey = model.create_entity("IfcBuildingStorey", GlobalId=gid(), Name="SYN_STOREY")
    model.create_entity("IfcRelAggregates", GlobalId=gid(), RelatingObject=project, RelatedObjects=[site])
    model.create_entity("IfcRelAggregates", GlobalId=gid(), RelatingObject=site, RelatedObjects=[building])
    model.create_entity("IfcRelAggregates", GlobalId=gid(), RelatingObject=building, RelatedObjects=[storey])
    spaces, elements = [], []
    for index, name in enumerate(("A", "B")):
        placement = model.create_entity("IfcLocalPlacement", RelativePlacement=model.create_entity("IfcAxis2Placement3D", Location=model.create_entity("IfcCartesianPoint", Coordinates=(float(index * 10), 0.0, 0.0))))
        space = model.create_entity("IfcSpace", GlobalId=gid(), Name="SYN_SPACE_" + name, ObjectPlacement=placement)
        model.create_entity("IfcRelAggregates", GlobalId=gid(), RelatingObject=storey, RelatedObjects=[space])
        polyline = model.create_entity("IfcPolyline", Points=[model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0)), model.create_entity("IfcCartesianPoint", Coordinates=(1.0, 0.0, 0.0))])
        shape = model.create_entity("IfcShapeRepresentation", ContextOfItems=context, RepresentationIdentifier="Body", RepresentationType="Curve3D", Items=[polyline])
        element = model.create_entity("IfcBuildingElementProxy", GlobalId=gid(), Name="SYN_ELEMENT_" + name, ObjectPlacement=placement, Representation=model.create_entity("IfcProductDefinitionShape", Representations=[shape]))
        model.create_entity("IfcRelContainedInSpatialStructure", GlobalId=gid(), RelatedElements=[element], RelatingStructure=space)
        prop = model.create_entity("IfcPropertySingleValue", Name="SyntheticTag", NominalValue=model.create_entity("IfcText", "SEGMENT_" + name))
        pset = model.create_entity("IfcPropertySet", GlobalId=gid(), Name="CustomSyntheticTag", HasProperties=[prop])
        model.create_entity("IfcRelDefinesByProperties", GlobalId=gid(), RelatedObjects=[element], RelatingPropertyDefinition=pset)
        spaces.append(space)
        elements.append(element)
    temporary = _write_temp(model, path.parent, MAX_OUTPUT_BYTES)
    try:
        _new(path, "synthetic IFC input")
        os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return {"spaces": [item.GlobalId for item in spaces], "elements": [item.GlobalId for item in elements]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    fixture = commands.add_parser("synthetic-fixture")
    fixture.add_argument("--output", type=Path, required=True)
    split = commands.add_parser("split")
    split.add_argument("--input", type=Path, required=True)
    split.add_argument("--output", type=Path, required=True)
    split.add_argument("--manifest", type=Path, required=True)
    split.add_argument("--space-id", action="append", required=True)
    split.add_argument("--element-id", action="append", required=True)
    args = parser.parse_args()
    result = create_synthetic_fixture(args.output) if args.command == "synthetic-fixture" else split_subset(args.input, args.output, args.manifest, args.space_id, args.element_id)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
