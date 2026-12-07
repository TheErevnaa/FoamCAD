# SPDX-License-Identifier: LGPL-2.1-or-later
"""A pure-Python IFC4 / IFC4X3 STEP-physical-file writer (ISO 10303-21) for a declared subset.

No FoamCAD, no ifcopenshell: the plain data classes below go in, text comes out.
``foamcad/publish/ifc_export.py`` fills them from a document; ``ifc_inspect.py``
reads the result back with its own parser (it shares no code with this module).

Declared subset (Q21)
---------------------
* Spatial structure: IfcProject > IfcSite > IfcBuilding > IfcBuildingStorey, joined
  by IfcRelAggregates; elements contained in a storey (IfcRelContainedInSpatialStructure).
* Units: length in millimetres or metres; plane angle in radians.
* Placements: IfcLocalPlacement chain Site > Building > Storey > element, each an
  IfcAxis2Placement3D. A site offset (large coordinates) goes either on the
  IfcSite placement or in an IfcMapConversion on the model context; elements keep
  small coordinates relative to it.
* Geometry: IfcTriangulatedFaceSet (tessellation). Elements with identical local
  geometry and class share one IfcRepresentationMap through an IfcMappedItem
  (typed by an IfcXxxType with IfcRelDefinesByType).
* IfcPropertySet / IfcPropertySingleValue; IfcClassification + IfcClassificationReference.
* Classes: the walls, slabs, columns... in ``CLASSES``, and IfcBuildingElementProxy.
* BUG-743: an element's colour as an IfcSurfaceStyle (shading colour) on its face set through
  IfcStyledItem; its material as IfcMaterial + IfcRelAssociatesMaterial; base quantities
  (volume, area, height) as an IfcElementQuantity "Qto_FoamCADBaseQuantities".

* BUG-743: per-face colours (``Mesh.face_colours``) as an IfcIndexedColourMap on the face set; openings
  (``ElementSpec.openings``) as IfcOpeningElement joined to their element by IfcRelVoidsElement, and to a
  filling element by IfcRelFillsElement.

* BUG-743: IfcSpace (aggregated under its storey) and body-less elements (no representation); the stored
  non-containment relations between exported elements: IfcRelAggregates, IfcRelNests, IfcRelConnectsElements /
  IfcRelConnectsPathElements (with end types), IfcSystem / IfcGroup + IfcRelAssignsToGroup,
  IfcRelCoversBldgElements, IfcRelSpaceBoundary. A relation to an element outside the file is listed in
  ``index["dropped_relations"]``.
* BUG-743: IfcDoor / IfcWindow (overall height and width from the body's local extents); layered
  materials (``ElementSpec.layers`` -> IfcMaterialLayerSet + IfcMaterialLayerSetUsage), a profiled
  material (``ElementSpec.profile`` -> IfcMaterialProfileSet with an IfcRectangleProfileDef), and an image
  texture (``ElementSpec.texture_url`` -> IfcSurfaceStyleWithTextures + IfcIndexedTriangleTextureMap with
  box-projected coordinates).

Not written (declared loss, see ``GLOBAL_LOSSES``): exact B-Rep, owner history, geo-referencing beyond a projected-CRS name.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

#: schema key -> FILE_SCHEMA identifier.
SCHEMAS: dict[str, str] = {"IFC4": "IFC4", "IFC4X3": "IFC4X3_ADD2"}

#: unit key -> (SI prefix or None, millimetres per unit).
UNITS: dict[str, tuple[str | None, float]] = {"mm": ("MILLI", 1.0), "m": (None, 1000.0)}

#: Element class -> its type class (the shared-geometry carrier).
CLASSES: dict[str, str] = {
    "IfcBuildingElementProxy": "IfcBuildingElementProxyType",
    "IfcWall": "IfcWallType",
    "IfcSlab": "IfcSlabType",
    "IfcColumn": "IfcColumnType",
    "IfcBeam": "IfcBeamType",
    "IfcMember": "IfcMemberType",
    "IfcPlate": "IfcPlateType",
    "IfcCovering": "IfcCoveringType",
    "IfcRoof": "IfcRoofType",
    "IfcRailing": "IfcRailingType",
    "IfcFooting": "IfcFootingType",
    "IfcDoor": "IfcDoorType",
    "IfcWindow": "IfcWindowType",
}

#: Classes with extra trailing attributes: element (overall height, width, then N optional) and type
#: (an enum then ParameterTakesPrecedence). Door: OperationType; window: PartitioningType.
FITTINGS = {"IfcDoor", "IfcWindow"}

PROXY = "IfcBuildingElementProxy"

#: IfcSpace is written too (aggregated under its storey, not contained in it); it has no shared type.
SPACE = "IfcSpace"

#: Relation records an element may carry (``ElementSpec.relations``): the keys ``ifc_import`` stores.
#: A record's ``rel`` (the relationship's GlobalId in the file it came from) is written back as that id.
RELATION_KEYS = ("aggregates", "part_of", "nested_by", "nests", "connects", "groups", "covers", "covered_by",
                 "space_boundaries")

#: Group classes written as themselves (a group record's ``class``) -> their optional attributes after
#: ObjectType, written unset. Any other group class is written as IfcSystem.
GROUP_CLASSES: dict[str, int] = {"IfcGroup": 0, "IfcSystem": 0, "IfcZone": 1, "IfcDistributionSystem": 2,
                                 "IfcBuildingSystem": 2, "IfcDistributionCircuit": 2}

#: Stated once, copied into every loss report.
GLOBAL_LOSSES: tuple[str, ...] = (
    "Exact B-Rep geometry is written as a triangulated face set (IfcTriangulatedFaceSet) within the stated deviation",
    "Texture coordinates are a box projection at a stated scale, not the source model's UV mapping",
    "Quantity sets are the FoamCAD base quantities only (gross volume, surface area, height), not the IFC Qto_ sets",
    "Openings are written as plain voids (IfcOpeningElement, IfcRelVoidsElement) with tessellated shape and no parametric "
    "profile; a filling is joined only where the model names one (IfcRelFillsElement)",
    "Owner history is not written (optional in IFC4)",
    "Geo-referencing is a projected-CRS name and a map conversion only; no datum or projection is defined",
)

_GUID_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"

_NAMESPACE = uuid.UUID("5b0e7a4e-1f0c-4d6a-9c1e-f0a3ca0d1f01")


class IfcWriteError(ValueError):
    """The model handed to the writer cannot be written as stated."""


# ----------------------------------------------------------------------------- GUIDs


def compress_guid(value: uuid.UUID) -> str:
    """The 22-character IFC GlobalId form of a 128-bit value."""
    number = value.int
    chars = []
    for _ in range(22):
        chars.append(_GUID_CHARS[number & 63])
        number >>= 6
    return "".join(reversed(chars))


def derive_guid(*parts: str) -> str:
    """A deterministic GlobalId from a key: the same key always gives the same id."""
    return compress_guid(uuid.uuid5(_NAMESPACE, "|".join(parts)))


_GUID_RE = re.compile(r"^[0-9A-Za-z_$]{22}$")


def is_guid(text: Any) -> bool:
    """True for a well-formed GlobalId (22 characters; the first is 0-3 so it fits 128 bits)."""
    return isinstance(text, str) and bool(_GUID_RE.match(text)) and text[0] in "0123"


# ----------------------------------------------------------------------------- STEP text


def step_string(text: str) -> str:
    """A STEP string literal: ' doubled, \\ doubled, non-ASCII as \\X2\\...\\X0\\."""
    out = []
    pending: list[str] = []

    def flush() -> None:
        if pending:
            out.append("\\X2\\" + "".join(f"{unit:04X}" for ch in pending
                                          for unit in _utf16_units(ch)) + "\\X0\\")
            pending.clear()

    for ch in str(text):
        if ord(ch) > 126 or ord(ch) < 32:
            pending.append(ch)
            continue
        flush()
        out.append("''" if ch == "'" else "\\\\" if ch == "\\" else ch)
    flush()
    return "'" + "".join(out) + "'"


def _utf16_units(ch: str) -> list[int]:
    data = ch.encode("utf-16-be")
    return [int.from_bytes(data[i:i + 2], "big") for i in range(0, len(data), 2)]


def step_real(value: float) -> str:
    """A STEP REAL: shortest text that round-trips the double, always with a '.'."""
    value = float(value)
    if value != value or value in (float("inf"), float("-inf")):
        raise IfcWriteError(f"cannot write {value!r} as an IFC real")
    if value == 0.0:
        return "0."
    text = repr(value)
    if "e" in text or "E" in text:
        mantissa, _, exponent = text.lower().partition("e")
        if "." not in mantissa:
            mantissa += "."
        return f"{mantissa}E{int(exponent)}"
    if "." not in text:
        text += "."
    return text


class Ref:
    """A reference to an entity instance, written ``#n``."""

    __slots__ = ("number",)

    def __init__(self, number: int):
        self.number = number

    def __repr__(self) -> str:
        return f"#{self.number}"


class Enum:
    """An enumeration literal, written ``.NAME.``."""

    __slots__ = ("name",)

    def __init__(self, name: str):
        self.name = name


class Typed:
    """A typed value such as ``IFCLABEL('x')``."""

    __slots__ = ("kind", "value")

    def __init__(self, kind: str, value: Any):
        self.kind = kind
        self.value = value


UNSET = None  # written $
DERIVED = "*"


def _fmt(value: Any) -> str:
    if value is None:
        return "$"
    if value is DERIVED:
        return "*"
    if isinstance(value, Ref):
        return repr(value)
    if isinstance(value, Enum):
        return f".{value.name}."
    if isinstance(value, Typed):
        return f"{value.kind}({_fmt(value.value)})"
    if isinstance(value, bool):
        return ".T." if value else ".F."
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return step_real(value)
    if isinstance(value, str):
        return step_string(value)
    if isinstance(value, (list, tuple)):
        return "(" + ",".join(_fmt(v) for v in value) + ")"
    raise IfcWriteError(f"cannot write {value!r} as an IFC attribute")


class _Data:
    """The DATA section under construction; instance numbers count from 1."""

    def __init__(self) -> None:
        self.lines: list[str] = []

    def add(self, name: str, *attributes: Any) -> Ref:
        number = len(self.lines) + 1
        self.lines.append(f"#{number}={name.upper()}({','.join(_fmt(a) for a in attributes)});")
        return Ref(number)


# ----------------------------------------------------------------------------- the model


@dataclass(frozen=True)
class Frame:
    """A right-handed frame: origin in millimetres, local Z and X axes as unit vectors."""

    origin: tuple[float, float, float] = (0.0, 0.0, 0.0)
    z_axis: tuple[float, float, float] = (0.0, 0.0, 1.0)
    x_axis: tuple[float, float, float] = (1.0, 0.0, 0.0)


@dataclass
class Mesh:
    """A triangulated body in its element's local frame, millimetres, 0-based indices."""

    vertices: list[tuple[float, float, float]]
    triangles: list[tuple[int, int, int]]
    closed: bool = True
    #: Optional colour (r, g, b in 0..1) per triangle, written as an IfcIndexedColourMap.
    face_colours: list[tuple[float, float, float]] | None = None


@dataclass
class OpeningSpec:
    """A void cut in its element: tessellated cutter in its own frame, which is relative to the element's."""

    guid: str
    name: str
    frame: Frame
    mesh: Mesh
    #: GlobalId of an element in the model that fills this void (IfcRelFillsElement); "" for none.
    filling_guid: str = ""
    #: GlobalIds an imported file gave the IfcRelVoidsElement / IfcRelFillsElement; "" derives them.
    rel_guid: str = ""
    fill_rel_guid: str = ""


@dataclass
class Classification:
    system: str
    reference: str
    name: str = ""


@dataclass
class ElementSpec:
    guid: str
    name: str
    ifc_class: str
    frame: Frame
    mesh: Mesh
    storey: str
    predefined: str = "NOTDEFINED"
    #: Elements with the same non-empty (key, ifc_class) share one representation map.
    shape_key: str = ""
    psets: dict[str, dict[str, Any]] = field(default_factory=dict)
    classifications: list[Classification] = field(default_factory=list)
    description: str = ""
    tag: str = ""
    #: Surface colour (r, g, b in 0..1) written as an IfcSurfaceStyle; None writes no style.
    colour: tuple[float, float, float] | None = None
    #: Material name written as IfcMaterial; "" writes none.
    material: str = ""
    #: Base quantities: {"GrossVolume": mm3, "GrossSurfaceArea": mm2, "Height": mm}.
    quantities: dict[str, float] = field(default_factory=dict)
    #: Layered material (name, thickness mm) from the reference face; written instead of ``material``.
    layers: list[tuple[str, float]] = field(default_factory=list)
    #: Profiled material (name, x mm, y mm): a rectangular IfcMaterialProfile; written instead of ``material``.
    profile: tuple[str, float, float] | None = None
    #: Image texture URL/path and its repeat size (mm per texture tile).
    texture_url: str = ""
    texture_scale_mm: float = 1000.0
    #: No body at all (an imported placeholder): written without a representation, keeping ids/properties.
    bodyless: bool = False
    #: Non-containment relations to other elements, as ``ifc_import.read_relations`` records them.
    relations: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    #: Voids in this element (IfcOpeningElement + IfcRelVoidsElement).
    openings: list[OpeningSpec] = field(default_factory=list)


#: Base quantity name -> (IFC quantity entity, value kind) written in Qto_FoamCADBaseQuantities.
QUANTITIES: dict[str, tuple[str, str]] = {
    "GrossVolume": ("IfcQuantityVolume", "volume"),
    "GrossSurfaceArea": ("IfcQuantityArea", "area"),
    "Height": ("IfcQuantityLength", "length"),
}
QUANTITY_SET = "Qto_FoamCADBaseQuantities"


@dataclass
class StoreySpec:
    name: str
    guid: str
    #: Elevation in millimetres in the same coordinates as the element frames.
    elevation_mm: float = 0.0


@dataclass
class ModelSpec:
    schema: str = "IFC4"
    unit: str = "mm"
    project_name: str = "FoamCAD project"
    site_name: str = "Site"
    building_name: str = "Building"
    project_guid: str = ""
    site_guid: str = ""
    building_guid: str = ""
    storeys: list[StoreySpec] = field(default_factory=list)
    elements: list[ElementSpec] = field(default_factory=list)
    #: Large-coordinate shift (mm). Frames in ``elements`` and ``storeys`` are in the
    #: *source* coordinates; the writer subtracts this shift and records it.
    site_offset_mm: tuple[float, float, float] = (0.0, 0.0, 0.0)
    #: "site_placement": the IfcSite local placement carries the offset;
    #: "map_conversion": an IfcMapConversion carries it (Eastings/Northings/OrthogonalHeight).
    offset_mode: str = "site_placement"
    crs_name: str = "FoamCAD:local"
    file_name: str = "model.ifc"
    timestamp: str = "2000-01-01T00:00:00"
    author: str = ""
    organization: str = ""
    application: str = "FoamCAD"
    application_version: str = ""
    tolerance_mm: float = 1e-3


# ----------------------------------------------------------------------------- writing


def _vec_sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _check(spec: ModelSpec) -> None:
    if spec.schema not in SCHEMAS:
        raise IfcWriteError(f"schema must be one of {', '.join(SCHEMAS)}; got {spec.schema!r}")
    if spec.unit not in UNITS:
        raise IfcWriteError(f"units must be one of {', '.join(UNITS)}; got {spec.unit!r}")
    if spec.offset_mode not in ("site_placement", "map_conversion"):
        raise IfcWriteError(f"offset_mode must be site_placement or map_conversion; got {spec.offset_mode!r}")
    names = {s.name for s in spec.storeys}
    if len(names) != len(spec.storeys):
        raise IfcWriteError("two storeys share a name")
    seen: dict[str, str] = {}
    guids = [("project", spec.project_guid), ("site", spec.site_guid), ("building", spec.building_guid)]
    guids += [(f"storey {s.name}", s.guid) for s in spec.storeys]
    guids += [(f"element {e.name}", e.guid) for e in spec.elements]
    guids += [(f"opening {o.name} of {e.name}", o.guid) for e in spec.elements for o in e.openings]
    for owner, guid in guids:
        if not is_guid(guid):
            raise IfcWriteError(f"{owner} has no valid GlobalId ({guid!r})")
        if guid in seen:
            raise IfcWriteError(f"GlobalId {guid} is used by both {seen[guid]} and {owner}")
        seen[guid] = owner
    for element in spec.elements:
        if element.ifc_class not in CLASSES and element.ifc_class != SPACE:
            raise IfcWriteError(f"{element.name}: {element.ifc_class} is outside the declared subset "
                                f"({', '.join(CLASSES)})")
        if element.storey not in names:
            raise IfcWriteError(f"{element.name}: storey {element.storey!r} is not defined")
        if not element.mesh.triangles and not element.bodyless:
            raise IfcWriteError(f"{element.name}: no triangles to write")
        if element.bodyless and (element.mesh.triangles or element.openings):
            raise IfcWriteError(f"{element.name}: a body-less element has no triangles or openings")
        unknown_relations = sorted(set(element.relations) - set(RELATION_KEYS))
        if unknown_relations:
            raise IfcWriteError(f"{element.name}: relations {unknown_relations} are not written "
                                f"({', '.join(RELATION_KEYS)})")
        if element.colour is not None and (len(element.colour) != 3
                                           or not all(0.0 <= float(c) <= 1.0 for c in element.colour)):
            raise IfcWriteError(f"{element.name}: colour must be three values in 0..1; got {element.colour!r}")
        for opening in element.openings:
            if opening.filling_guid and opening.filling_guid not in {e.guid for e in spec.elements}:
                raise IfcWriteError(f"{element.name}: opening {opening.name} is filled by unknown element "
                                    f"{opening.filling_guid!r}")
            if not opening.mesh.triangles:
                raise IfcWriteError(f"{element.name}: opening {opening.name} has no triangles to write")
        for mesh in [element.mesh] + [o.mesh for o in element.openings]:
            faces = mesh.face_colours
            if faces is not None and (len(faces) != len(mesh.triangles) or not all(
                    len(c) == 3 and all(0.0 <= float(v) <= 1.0 for v in c) for c in faces)):
                raise IfcWriteError(f"{element.name}: face_colours needs one (r, g, b in 0..1) per triangle")
        if element.layers and (element.profile is not None or element.ifc_class not in
                               ("IfcWall", "IfcSlab", "IfcRoof", "IfcCovering", "IfcPlate")):
            raise IfcWriteError(f"{element.name}: layered materials suit walls, slabs, roofs, coverings and "
                                f"plates, and cannot combine with a profile")
        if any(not name or float(t) <= 0 for name, t in element.layers):
            raise IfcWriteError(f"{element.name}: every layer needs a material name and a positive thickness")
        if element.profile is not None and (not element.profile[0] or min(element.profile[1:]) <= 0):
            raise IfcWriteError(f"{element.name}: a profile needs a material name and positive x/y sizes")
        if element.texture_url and element.texture_scale_mm <= 0:
            raise IfcWriteError(f"{element.name}: texture_scale_mm must be positive")
        unknown = sorted(set(element.quantities) - set(QUANTITIES))
        if unknown:
            raise IfcWriteError(f"{element.name}: quantities {unknown} are not base quantities ({', '.join(QUANTITIES)})")


def write_ifc(spec: ModelSpec) -> tuple[str, dict[str, Any]]:
    """Return (file text, index). ``index`` maps GlobalIds to instance numbers and lists the types."""
    _check(spec)
    prefix, mm_per_unit = UNITS[spec.unit]
    k = 1.0 / mm_per_unit  # millimetres -> file unit
    d = _Data()
    index: dict[str, Any] = {"guids": {}, "types": [], "representation_maps": 0, "mapped_items": 0,
                             "kept_relation_ids": 0}

    def point(xyz) -> Ref:
        return d.add("IfcCartesianPoint", [float(c) * k for c in xyz])

    def direction(xyz) -> Ref:
        return d.add("IfcDirection", [float(c) for c in xyz])

    def axis_placement(frame: Frame, shift=(0.0, 0.0, 0.0)) -> Ref:
        origin = _vec_sub(frame.origin, shift)
        return d.add("IfcAxis2Placement3D", point(origin), direction(frame.z_axis), direction(frame.x_axis))

    def local_placement(parent: Ref | None, frame: Frame, shift=(0.0, 0.0, 0.0)) -> Ref:
        return d.add("IfcLocalPlacement", parent, axis_placement(frame, shift))

    # --- units and contexts
    length = d.add("IfcSIUnit", DERIVED, Enum("LENGTHUNIT"), Enum(prefix) if prefix else None, Enum("METRE"))
    angle = d.add("IfcSIUnit", DERIVED, Enum("PLANEANGLEUNIT"), None, Enum("RADIAN"))
    area = d.add("IfcSIUnit", DERIVED, Enum("AREAUNIT"), None, Enum("SQUARE_METRE"))
    volume = d.add("IfcSIUnit", DERIVED, Enum("VOLUMEUNIT"), None, Enum("CUBIC_METRE"))
    units = d.add("IfcUnitAssignment", [length, area, volume, angle])
    world = d.add("IfcAxis2Placement3D", point((0.0, 0.0, 0.0)), direction((0, 0, 1)), direction((1, 0, 0)))
    north = direction((0.0, 1.0, 0.0))
    context = d.add("IfcGeometricRepresentationContext", None, "Model", 3, spec.tolerance_mm * k, world, north)
    body = d.add("IfcGeometricRepresentationSubContext", "Body", "Model", DERIVED, DERIVED, DERIVED, DERIVED,
                 context, None, Enum("MODEL_VIEW"), None)

    # --- spatial structure
    shift = tuple(spec.site_offset_mm) if spec.offset_mode == "map_conversion" or any(spec.site_offset_mm) \
        else (0.0, 0.0, 0.0)
    if spec.offset_mode == "site_placement":
        site_frame = Frame(origin=shift)
        site_placement = local_placement(None, site_frame)
    else:
        site_placement = local_placement(None, Frame())
    building_placement = local_placement(site_placement, Frame())
    project = d.add("IfcProject", spec.project_guid, None, spec.project_name, None, None, None, None,
                    [context], units)
    site = d.add("IfcSite", spec.site_guid, None, spec.site_name, None, None, site_placement, None, None,
                 Enum("ELEMENT"), None, None, None, None, None)
    building = d.add("IfcBuilding", spec.building_guid, None, spec.building_name, None, None,
                     building_placement, None, None, Enum("ELEMENT"), None, None, None)
    index["guids"][spec.project_guid] = repr(project)
    index["guids"][spec.site_guid] = repr(site)
    index["guids"][spec.building_guid] = repr(building)

    storey_refs: dict[str, Ref] = {}
    storey_placements: dict[str, Ref] = {}
    storey_origin_z: dict[str, float] = {}
    storey_guids = {s.name: s.guid for s in spec.storeys}
    for storey in spec.storeys:
        # relative to the building, which sits at the site origin: elevation above the shift
        rel_z = storey.elevation_mm - shift[2]
        placement = local_placement(building_placement, Frame(origin=(0.0, 0.0, rel_z)))
        ref = d.add("IfcBuildingStorey", storey.guid, None, storey.name, None, None, placement, None, None,
                    Enum("ELEMENT"), rel_z * k)
        storey_refs[storey.name] = ref
        storey_placements[storey.name] = placement
        storey_origin_z[storey.name] = storey.elevation_mm
        index["guids"][storey.guid] = repr(ref)

    taken = {spec.project_guid, spec.site_guid, spec.building_guid} | {s.guid for s in spec.storeys}         | {e.guid for e in spec.elements} | {o.guid for e in spec.elements for o in e.openings}
    kept_ids: set[str] = set()

    def relation(label: str, key: str, *attributes: Any, guid: str = "") -> Ref:
        # An imported relationship keeps its own GlobalId (BUG-1000) unless another entity already has it;
        # otherwise the id is built from GlobalIds, never instance numbers, so it survives a re-export.
        if is_guid(guid) and guid not in taken and guid not in kept_ids:
            kept_ids.add(guid)
            index["kept_relation_ids"] += 1
        else:
            guid = derive_guid("rel", label, key)
        return d.add(label, guid, None, None, None, *attributes)

    relation("IfcRelAggregates", spec.project_guid, project, [site])
    relation("IfcRelAggregates", spec.site_guid, site, [building])
    if storey_refs:
        relation("IfcRelAggregates", spec.building_guid, building, list(storey_refs.values()))

    # --- repeated geometry: one representation map per (shape_key, class) with >= 2 members
    groups: dict[tuple[str, str], list[ElementSpec]] = {}
    for element in spec.elements:
        if element.shape_key and not element.bodyless and element.ifc_class != SPACE:
            groups.setdefault((element.shape_key, element.ifc_class), []).append(element)
    shared = {key: members for key, members in groups.items() if len(members) >= 2}

    styles: dict[tuple, Ref] = {}

    def face_set(mesh: Mesh, colour=None, texture=None) -> Ref:
        coords = d.add("IfcCartesianPointList3D", [[float(c) * k for c in v] for v in mesh.vertices])
        ref = d.add("IfcTriangulatedFaceSet", coords, None, bool(mesh.closed),
                    [[a + 1, b + 1, c + 1] for a, b, c in mesh.triangles], None)
        if texture is not None:
            url, scale = texture
            if ("tex", url) not in styles:
                image = d.add("IfcImageTexture", True, True, None, None, None, url)
                subs = [d.add("IfcSurfaceStyleWithTextures", [image])]
                if colour is not None:
                    subs.insert(0, d.add("IfcSurfaceStyleShading", d.add("IfcColourRgb", None, *colour), 0.0))
                styles[("tex", url)] = (image, d.add("IfcSurfaceStyle", f"Texture {url}", Enum("BOTH"), subs))
            image, style = styles[("tex", url)]
            d.add("IfcStyledItem", ref, [style], None)
            corners: list[list[float]] = []
            for a, b, c in mesh.triangles:
                p = [mesh.vertices[a], mesh.vertices[b], mesh.vertices[c]]
                u = tuple(p[1][i] - p[0][i] for i in range(3))
                w = tuple(p[2][i] - p[0][i] for i in range(3))
                n = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
                axis = max(range(3), key=lambda i: abs(n[i]))
                ax, ay = [i for i in range(3) if i != axis]
                corners += [[v[ax] / scale, v[ay] / scale] for v in p]
            lst = d.add("IfcTextureVertexList", corners)
            d.add("IfcIndexedTriangleTextureMap", [image], ref, lst,
                  [[3 * t + 1, 3 * t + 2, 3 * t + 3] for t in range(len(mesh.triangles))])
        elif colour is not None:
            rgb = tuple(round(float(c), 6) for c in colour)
            if rgb not in styles:
                colour_ref = d.add("IfcColourRgb", None, *rgb)
                shading = d.add("IfcSurfaceStyleShading", colour_ref, 0.0)
                styles[rgb] = d.add("IfcSurfaceStyle", "Colour %g %g %g" % rgb, Enum("BOTH"), [shading])
            d.add("IfcStyledItem", ref, [styles[rgb]], None)
        if mesh.face_colours is not None:
            palette: dict[tuple, int] = {}
            for c in mesh.face_colours:
                palette.setdefault(tuple(round(float(v), 6) for v in c), len(palette) + 1)
            colour_list = d.add("IfcColourRgbList", [list(c) for c in palette])
            d.add("IfcIndexedColourMap", ref, None, colour_list,
                  [palette[tuple(round(float(v), 6) for v in c)] for c in mesh.face_colours])
        return ref

    type_of: dict[tuple[str, str], tuple[Ref, Ref]] = {}
    for key, members in shared.items():
        first = members[0]
        face = face_set(first.mesh, first.colour, (first.texture_url, first.texture_scale_mm) if first.texture_url else None)
        shape = d.add("IfcShapeRepresentation", body, "Body", "Tessellation", [face])
        origin = d.add("IfcAxis2Placement3D", point((0.0, 0.0, 0.0)), direction((0, 0, 1)), direction((1, 0, 0)))
        rep_map = d.add("IfcRepresentationMap", origin, shape)
        type_guid = derive_guid("type", first.guid)
        type_extra = ((Enum("NOTDEFINED"), False, None) if first.ifc_class in FITTINGS else ())
        type_ref = d.add(CLASSES[first.ifc_class].upper(), type_guid, None, f"{first.name} type", None, None,
                         None, [rep_map], None, None, Enum("NOTDEFINED"), *type_extra)
        type_of[key] = (type_ref, rep_map)
        index["guids"][type_guid] = repr(type_ref)
        index["types"].append({"guid": type_guid, "class": CLASSES[first.ifc_class],
                               "members": [m.guid for m in members]})
        index["representation_maps"] += 1

    # --- elements
    contained: dict[str, list[Ref]] = {s.name: [] for s in spec.storeys}
    spaces: dict[str, list[Ref]] = {s.name: [] for s in spec.storeys}
    refs_by_guid: dict[str, Ref] = {}
    by_type: dict[tuple[str, str], list[Ref]] = {key: [] for key in shared}
    classifications: dict[tuple[str, str], tuple[Classification, list[Ref]]] = {}
    systems: dict[str, Ref] = {}
    materials: dict[str, list[Ref]] = {}
    fills: list[tuple[Ref, str, str]] = []
    for element in spec.elements:
        key = (element.shape_key, element.ifc_class)
        if element.bodyless or element.ifc_class == SPACE:
            key = ("", element.ifc_class)
        base_z = storey_origin_z[element.storey]
        # element frame relative to its storey: the storey sits at (shift x, shift y) = site origin
        frame = element.frame
        rel = Frame(origin=(frame.origin[0] - shift[0], frame.origin[1] - shift[1], frame.origin[2] - base_z),
                    z_axis=frame.z_axis, x_axis=frame.x_axis)
        placement = local_placement(storey_placements[element.storey], rel)
        if element.bodyless:
            shape = None
        elif key in type_of:
            _type_ref, rep_map = type_of[key]
            operator = d.add("IfcCartesianTransformationOperator3D", None, None, point((0.0, 0.0, 0.0)), 1.0, None)
            item = d.add("IfcMappedItem", rep_map, operator)
            shape = d.add("IfcShapeRepresentation", body, "Body", "MappedRepresentation", [item])
            index["mapped_items"] += 1
        else:
            shape = d.add("IfcShapeRepresentation", body, "Body", "Tessellation",
                          [face_set(element.mesh, element.colour, (element.texture_url, element.texture_scale_mm) if element.texture_url else None)])
        product = None if shape is None else d.add("IfcProductDefinitionShape", None, None, [shape])
        if element.ifc_class == SPACE:
            ref = d.add("IFCSPACE", element.guid, None, element.name, element.description or None, None, placement,
                        product, None, Enum("ELEMENT"), Enum(element.predefined), None)
        elif element.ifc_class in FITTINGS:
            vs = element.mesh.vertices
            spans = [max(v[i] for v in vs) - min(v[i] for v in vs) for i in range(3)] if vs else None
            size = (spans[2] * k, max(spans[0], spans[1]) * k) if spans else (None, None)
            extra = (*size, Enum(element.predefined), Enum("NOTDEFINED"), None)  # same order in IFC4 and IFC4X3
            ref = d.add(element.ifc_class.upper(), element.guid, None, element.name, element.description or None,
                        None, placement, product, element.tag or None, *extra)
        else:
            ref = d.add(element.ifc_class.upper(), element.guid, None, element.name, element.description or None,
                        None, placement, product, element.tag or None, Enum(element.predefined))
        index["guids"][element.guid] = repr(ref)
        refs_by_guid[element.guid] = ref
        for opening in element.openings:
            cutter = d.add("IfcShapeRepresentation", body, "Body", "Tessellation", [face_set(opening.mesh)])
            void = d.add("IfcOpeningElement", opening.guid, None, opening.name, None, None,
                         local_placement(placement, opening.frame),
                         d.add("IfcProductDefinitionShape", None, None, [cutter]), None, Enum("OPENING"))
            index["guids"][opening.guid] = repr(void)
            relation("IfcRelVoidsElement", f"{element.guid}|{opening.guid}", ref, void, guid=opening.rel_guid)
            if opening.filling_guid:
                fills.append((void, opening.filling_guid, opening.fill_rel_guid))
        (spaces if element.ifc_class == SPACE else contained)[element.storey].append(ref)
        if key in by_type:
            by_type[key].append(ref)
        for pset_name, props in element.psets.items():
            properties = [d.add("IfcPropertySingleValue", name, None, _nominal(value, k), None)
                          for name, value in props.items()]
            pset = d.add("IfcPropertySet", derive_guid("pset", element.guid, pset_name), None, pset_name, None,
                         properties)
            relation("IfcRelDefinesByProperties", f"{element.guid}|{pset_name}", [ref], pset)
        if element.layers:
            layer_items = [d.add("IfcMaterialLayer", d.add("IfcMaterial", name, None, None), float(t) * k,
                                 None, None, None, None, None) for name, t in element.layers]
            layer_set = d.add("IfcMaterialLayerSet", layer_items, f"{element.name} layers", None)
            usage = d.add("IfcMaterialLayerSetUsage", layer_set, Enum("AXIS2"), Enum("POSITIVE"), 0.0, None)
            relation("IfcRelAssociatesMaterial", f"layers|{element.guid}", [ref], usage)
        elif element.profile is not None:
            pname, px, py = element.profile
            rect = d.add("IfcRectangleProfileDef", Enum("AREA"), f"{pname} profile",
                         d.add("IfcAxis2Placement2D", d.add("IfcCartesianPoint", [0.0, 0.0]), None),
                         float(px) * k, float(py) * k)
            mat = d.add("IfcMaterial", pname, None, None)
            mp = d.add("IfcMaterialProfile", pname, None, mat, rect, None, None)
            ps = d.add("IfcMaterialProfileSet", f"{element.name} profile", None, [mp], None)
            relation("IfcRelAssociatesMaterial", f"profile|{element.guid}", [ref], ps)
        elif element.material:
            materials.setdefault(element.material, []).append(ref)
        if element.quantities:
            scale = {"volume": 1e-9, "area": 1e-6, "length": k}
            items = [d.add(QUANTITIES[name][0], name, None, None, float(value) * scale[QUANTITIES[name][1]], None)
                     for name, value in sorted(element.quantities.items())]
            qto = d.add("IfcElementQuantity", derive_guid("qto", element.guid), None, QUANTITY_SET, None, None, items)
            relation("IfcRelDefinesByProperties", f"{element.guid}|{QUANTITY_SET}", [ref], qto)
        for cls in element.classifications:
            if cls.system not in systems:
                systems[cls.system] = d.add("IfcClassification", cls.system, None, None, cls.system, None, None, None)
            entry = classifications.setdefault((cls.system, cls.reference), (cls, []))
            entry[1].append(ref)
    for void, filling, fill_rel in fills:
        relation("IfcRelFillsElement", f"{index['guids'][filling]}|{repr(void)}", void,
                 Ref(int(index["guids"][filling][1:])), guid=fill_rel)
    for (system, reference), (cls, members) in classifications.items():
        reference_ref = d.add("IfcClassificationReference", None, reference, cls.name or None, systems[system],
                              None, None)
        relation("IfcRelAssociatesClassification", f"{system}|{reference}", members, reference_ref)
    for name, members in materials.items():
        material = d.add("IfcMaterial", name, None, None)
        relation("IfcRelAssociatesMaterial", f"material|{name}", members, material)
    for storey_name, refs in spaces.items():
        if refs:
            # the id the file gave the storey's space aggregation, when every space names the same one
            storey_guid = storey_guids[storey_name]
            kept = {r.get("rel") for e in spec.elements if e.ifc_class == SPACE and e.storey == storey_name
                    for r in e.relations.get("part_of", ()) if r.get("guid") == storey_guid}
            relation("IfcRelAggregates", f"spaces|{storey_guid}", storey_refs[storey_name], refs,
                     guid=kept.pop() if len(kept) == 1 else "")
    _write_relations(spec, relation, d, refs_by_guid, index)
    for storey_name, refs in contained.items():
        if refs:
            relation("IfcRelContainedInSpatialStructure", storey_guids[storey_name], refs, storey_refs[storey_name])
    for key, refs in by_type.items():
        relation("IfcRelDefinesByType", derive_guid("type", shared[key][0].guid), refs, type_of[key][0])

    # --- map conversion (large coordinates carried by the CRS)
    if spec.offset_mode == "map_conversion":
        map_unit = d.add("IfcSIUnit", DERIVED, Enum("LENGTHUNIT"), None, Enum("METRE"))
        crs = d.add("IfcProjectedCRS", spec.crs_name, None, None, None, None, None, map_unit)
        d.add("IfcMapConversion", context, crs, shift[0] / 1000.0, shift[1] / 1000.0, shift[2] / 1000.0,
              1.0, 0.0, 1.0)

    header = "\n".join((
        "ISO-10303-21;",
        "HEADER;",
        "FILE_DESCRIPTION(('ViewDefinition [ReferenceView_V1.2]'),'2;1');",
        f"FILE_NAME({step_string(spec.file_name)},{step_string(spec.timestamp)},({step_string(spec.author)}),"
        f"({step_string(spec.organization)}),{step_string('FoamCAD IFC writer')},"
        f"{step_string((spec.application + ' ' + spec.application_version).strip())},{step_string('')});",
        f"FILE_SCHEMA(('{SCHEMAS[spec.schema]}'));",
        "ENDSEC;",
        "DATA;",
    ))
    text = header + "\n" + "\n".join(d.lines) + "\nENDSEC;\nEND-ISO-10303-21;\n"
    return text, index


def _write_relations(spec: ModelSpec, relation, d: "_Data", refs: dict[str, Ref], index: dict) -> None:
    """The stored non-containment relations whose both ends are in the model; the rest go to ``index``.

    Members that one relationship of the source file joined (same relating end, same ``rel`` id) are written
    as one relationship with that id again (BUG-1000).
    """
    classes = {e.guid: e.ifc_class for e in spec.elements}
    seen: set[tuple] = set()
    dropped: list[dict[str, Any]] = []
    systems: dict[str, Ref] = {}
    grouped: dict[tuple[str, str], list[Ref]] = {}
    covers: dict[tuple[str, str], list[Ref]] = {}
    aggregates: dict[tuple[str, str], list[Ref]] = {}
    nests: dict[tuple[str, str], list[Ref]] = {}

    def other(element, label, record):
        guid = record.get("guid")
        if guid in refs and guid != element.guid:
            return refs[guid]
        dropped.append({"element": element.guid, "relation": label, "target": guid or record.get("name", "")})
        return None

    for element in spec.elements:
        own = refs[element.guid]
        for label, record in ((k, r) for k, rs in element.relations.items() for r in rs):
            rel = str(record.get("rel") or "")
            if label in ("part_of", "nests", "covered_by"):
                continue  # the other end writes it; a stored record whose other end is missing is lost there
            if label == "groups":
                guid = record.get("guid") or ""
                guid = guid if is_guid(guid) else derive_guid("group", guid or record.get("name", ""))
                if guid not in systems:
                    kind = str(record.get("class") or "")
                    kind = kind if kind in GROUP_CLASSES else "IfcSystem"
                    systems[guid] = d.add(kind.upper(), guid, None, record.get("name") or None, None, None,
                                          *([None] * GROUP_CLASSES[kind]))
                    index["guids"][guid] = repr(systems[guid])
                grouped.setdefault((guid, rel), []).append(own)
                continue
            if label == "space_boundaries":
                if classes[element.guid] == SPACE:
                    continue
                target = other(element, label, record)
                if target is None or classes.get(record["guid"]) != SPACE:
                    continue
                key = (label, record["guid"], element.guid, rel)
                if key not in seen:
                    seen.add(key)
                    relation("IfcRelSpaceBoundary", f"{record['guid']}|{element.guid}", target, own, None,
                             Enum(str(record.get("physical") or "NOTDEFINED").upper()),
                             Enum(str(record.get("internal") or "NOTDEFINED").upper()), guid=rel)
                continue
            target = other(element, label, record)
            if target is None:
                continue
            if label == "aggregates":
                aggregates.setdefault((element.guid, rel), []).append(target)
            elif label == "nested_by":
                nests.setdefault((element.guid, rel), []).append(target)
            elif label == "covers":
                covers.setdefault((element.guid, rel), []).append(target)
            elif label == "connects" and record.get("direction") == "to":
                key = ("connects", element.guid, record["guid"], record.get("relation"))
                if key in seen:
                    continue
                seen.add(key)
                if record.get("relation") == "IfcRelConnectsPathElements":
                    relation("IfcRelConnectsPathElements", f"{element.guid}|{record['guid']}", None, own, target,
                             [], [], Enum(str(record.get("other_end") or "NOTDEFINED").upper()),
                             Enum(str(record.get("own_end") or "NOTDEFINED").upper()), guid=rel)
                else:
                    relation("IfcRelConnectsElements", f"{element.guid}|{record['guid']}", None, own, target,
                             guid=rel)
    for (guid, rel), members in aggregates.items():
        relation("IfcRelAggregates", f"parts|{guid}" + (f"|{rel}" if rel else ""), refs[guid], members, guid=rel)
    for (guid, rel), members in nests.items():
        relation("IfcRelNests", f"nests|{guid}" + (f"|{rel}" if rel else ""), refs[guid], members, guid=rel)
    for (guid, rel), members in covers.items():
        relation("IfcRelCoversBldgElements", f"covers|{guid}" + (f"|{rel}" if rel else ""), refs[guid], members,
                 guid=rel)
    for (guid, rel), members in grouped.items():
        relation("IfcRelAssignsToGroup", f"group|{guid}" + (f"|{rel}" if rel else ""), members, None, systems[guid],
                 guid=rel)
    index["dropped_relations"] = dropped


def _nominal(value: Any, k: float) -> Typed:
    """A property's nominal value as a typed IFC measure."""
    if isinstance(value, dict):
        kind = str(value.get("type", "IfcLabel"))
        raw = value.get("value")
        if kind == "IfcLengthMeasure":
            return Typed("IFCLENGTHMEASURE", float(raw) * k)
        return _nominal(raw, k) if kind == "IfcLabel" else Typed(kind.upper(), raw)
    if isinstance(value, bool):
        return Typed("IFCBOOLEAN", value)
    if isinstance(value, int):
        return Typed("IFCINTEGER", value)
    if isinstance(value, float):
        return Typed("IFCREAL", value)
    return Typed("IFCLABEL", str(value))


__all__ = [
    "CLASSES", "PROXY", "SCHEMAS", "UNITS", "GLOBAL_LOSSES", "IfcWriteError", "Frame", "Mesh",
    "FITTINGS", "SPACE", "RELATION_KEYS", "GROUP_CLASSES", "Classification", "OpeningSpec", "ElementSpec", "StoreySpec", "ModelSpec", "QUANTITIES", "QUANTITY_SET", "compress_guid", "derive_guid",
    "is_guid", "step_string", "step_real", "write_ifc",
]
