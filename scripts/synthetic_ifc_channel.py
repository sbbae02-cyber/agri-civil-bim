"""Generate a synthetic open-channel IFC fixture; never use its dimensions as design values."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import ifcopenshell
import ifcopenshell.guid


def gid() -> str:
    return ifcopenshell.guid.new()


def validate_fixture(data: object) -> dict:
    if not isinstance(data, dict):
        raise ValueError("fixture root must be a JSON object")
    required = ("length", "inner_width", "inner_depth", "wall_thickness", "base_thickness")
    for key in required:
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key} must be a finite positive number")
        try:
            numeric = float(value)
        except OverflowError as exc:
            raise ValueError(f"{key} is outside the supported numeric range") from exc
        if not math.isfinite(numeric) or numeric <= 0:
            raise ValueError(f"{key} must be a finite positive number")
    if data.get("fixture_status") != "SYNTHETIC_TEST_ONLY":
        raise ValueError("Only an explicitly synthetic fixture may be generated")
    if data.get("approved_lod") or data.get("approved_ifc_schema"):
        raise ValueError("Synthetic fixture approval fields must remain blank")
    if data.get("delivery_approval_status") != "U_NOT_APPROVED":
        raise ValueError("Synthetic fixture must remain U_NOT_APPROVED")
    return data


def load_fixture(path: Path) -> dict:
    return validate_fixture(json.loads(path.read_text(encoding="utf-8")))


def make_axis(file, location):
    # Local z is global x (channel length); local x/y are global y/z.
    return file.create_entity(
        "IfcAxis2Placement3D",
        Location=file.create_entity("IfcCartesianPoint", Coordinates=tuple(float(x) for x in location)),
        Axis=file.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0)),
        RefDirection=file.create_entity("IfcDirection", DirectionRatios=(0.0, 1.0, 0.0)),
    )


def box_solid(file, width: float, height: float, length: float, location):
    profile = file.create_entity(
        "IfcRectangleProfileDef", ProfileType="AREA", XDim=float(width), YDim=float(height)
    )
    return file.create_entity(
        "IfcExtrudedAreaSolid",
        SweptArea=profile,
        Position=make_axis(file, location),
        ExtrudedDirection=file.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
        Depth=float(length),
    )


def add_pset(file, element, name: str, values: dict[str, object]):
    props = []
    for key, value in values.items():
        if isinstance(value, bool):
            nominal = file.create_entity("IfcBoolean", value)
        else:
            nominal = file.create_entity("IfcText", str(value))
        props.append(file.create_entity("IfcPropertySingleValue", Name=key, NominalValue=nominal))
    pset = file.create_entity("IfcPropertySet", GlobalId=gid(), Name=name, HasProperties=props)
    file.create_entity(
        "IfcRelDefinesByProperties", GlobalId=gid(), RelatedObjects=[element], RelatingPropertyDefinition=pset
    )


def generate(data: dict, output: Path) -> dict[str, float]:
    if output.exists():
        raise FileExistsError(f"refusing to overwrite existing output: {output}")
    data = validate_fixture(data)
    length = float(data["length"])
    inner_width = float(data["inner_width"])
    inner_depth = float(data["inner_depth"])
    wall = float(data["wall_thickness"])
    base = float(data["base_thickness"])
    outer_width = inner_width + 2.0 * wall
    base_volume = outer_width * base * length
    wall_volume = 2.0 * wall * inner_depth * length
    concrete_volume = round(base_volume + wall_volume, 12)
    inner_base_area = round(inner_width * length, 12)

    file = ifcopenshell.file(schema="IFC4")
    metre = file.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
    square_metre = file.create_entity("IfcSIUnit", UnitType="AREAUNIT", Name="SQUARE_METRE")
    cubic_metre = file.create_entity("IfcSIUnit", UnitType="VOLUMEUNIT", Name="CUBIC_METRE")
    units = file.create_entity("IfcUnitAssignment", Units=[metre, square_metre, cubic_metre])
    origin = file.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
    context = file.create_entity(
        "IfcGeometricRepresentationContext",
        ContextIdentifier="Model",
        ContextType="Model",
        CoordinateSpaceDimension=3,
        Precision=1e-6,
        WorldCoordinateSystem=file.create_entity("IfcAxis2Placement3D", Location=origin),
    )
    project = file.create_entity(
        "IfcProject", GlobalId=gid(), Name="Synthetic Open Channel Fixture", RepresentationContexts=[context], UnitsInContext=units
    )
    site = file.create_entity("IfcSite", GlobalId=gid(), Name="Synthetic Local Origin Site", CompositionType="ELEMENT")
    building = file.create_entity("IfcBuilding", GlobalId=gid(), Name="Synthetic Channel Facility", CompositionType="ELEMENT")
    storey = file.create_entity("IfcBuildingStorey", GlobalId=gid(), Name="Synthetic Fixture Level", CompositionType="ELEMENT")
    file.create_entity("IfcRelAggregates", GlobalId=gid(), RelatingObject=project, RelatedObjects=[site])
    file.create_entity("IfcRelAggregates", GlobalId=gid(), RelatingObject=site, RelatedObjects=[building])
    file.create_entity("IfcRelAggregates", GlobalId=gid(), RelatingObject=building, RelatedObjects=[storey])

    solids = [
        box_solid(file, outer_width, base, length, (0.0, 0.0, base / 2.0)),
        box_solid(file, wall, inner_depth, length, (0.0, -(inner_width + wall) / 2.0, base + inner_depth / 2.0)),
        box_solid(file, wall, inner_depth, length, (0.0, (inner_width + wall) / 2.0, base + inner_depth / 2.0)),
    ]
    shape = file.create_entity("IfcShapeRepresentation", ContextOfItems=context, RepresentationIdentifier="Body", RepresentationType="SweptSolid", Items=solids)
    product_shape = file.create_entity("IfcProductDefinitionShape", Representations=[shape])
    element = file.create_entity(
        "IfcBuildingElementProxy",
        GlobalId=gid(),
        Name="SYNTHETIC_OPEN_CHANNEL_FIXTURE",
        Description="Synthetic geometry only; dimensions are not design criteria",
        ObjectType="SyntheticOpenChannel",
        Representation=product_shape,
    )
    file.create_entity("IfcRelContainedInSpatialStructure", GlobalId=gid(), RelatedElements=[element], RelatingStructure=storey)

    quantities = [
        file.create_entity("IfcQuantityLength", Name="Length", LengthValue=length),
        file.create_entity("IfcQuantityVolume", Name="ConcreteVolume", VolumeValue=concrete_volume),
        file.create_entity("IfcQuantityArea", Name="InnerBaseArea", AreaValue=inner_base_area),
    ]
    qto = file.create_entity("IfcElementQuantity", GlobalId=gid(), Name="Qto_SyntheticOpenChannel", Quantities=quantities)
    file.create_entity("IfcRelDefinesByProperties", GlobalId=gid(), RelatedObjects=[element], RelatingPropertyDefinition=qto)
    add_pset(file, element, "Pset_SyntheticFixture", {
        "FixtureId": data["fixture_id"],
        "FixtureStatus": data["fixture_status"],
        "SourceKey": data["source_key"],
        "RealWorldCoordinatesUsed": False,
        "ReinforcementSpecified": False,
    })
    add_pset(file, element, "Pset_DeliveryApprovalGate", {
        "ApprovedLOD": "",
        "ApprovedIFCSchema": "",
        "ApprovalStatus": data["delivery_approval_status"],
        "GatePassed": False,
        "SourceKey": "U-CLIENT-APPROVAL-REQUIRED",
    })
    add_pset(file, element, "Pset_OperationsPlaceholder", {
        "SensorId": "",
        "SensorIdStatus": "U",
        "InspectionPart": "",
        "InspectionPartStatus": "U",
        "OperatingWaterLevel": "",
        "OperatingWaterLevelStatus": "U",
        "COBieFields": "",
        "COBieStatus": "U",
        "SourceKey": "U-NOT-PROVIDED",
    })
    output.parent.mkdir(parents=True, exist_ok=True)
    file.write(str(output))
    return {"Length": length, "ConcreteVolume": concrete_volume, "InnerBaseArea": inner_base_area}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--expected", required=True, type=Path)
    args = parser.parse_args()
    if args.expected.exists():
        raise FileExistsError(f"refusing to overwrite existing expected output: {args.expected}")
    if args.output.resolve() == args.expected.resolve():
        raise ValueError("IFC output and expected JSON output must use different paths")
    expected = generate(load_fixture(args.fixture), args.output)
    args.expected.parent.mkdir(parents=True, exist_ok=True)
    with args.expected.open("x", encoding="utf-8") as stream:
        json.dump(expected, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
