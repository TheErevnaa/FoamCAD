# SPDX-License-Identifier: LGPL-2.1-or-later
"""PUB.IFC_IMPORT (DR-7): read an IFC file into the document as editable solids.

The reader is ifcopenshell, the engine behind FoamCAD's own BIM / NativeIFC importer (this build's
legacy ``importIFC`` does not run against ifcopenshell 0.8, and the NativeIFC importer only
expands its objects in the tree, so neither gives a plain model a CAD edit can act on). Every
``IfcElement`` with a body becomes one ``Part::Feature`` solid:

* geometry is the element's triangulated body in millimetres, sewn into a solid with coplanar
  triangles merged (a box comes back as six faces), placed by the element's global placement
  (a map conversion's shift is added), so identical elements stay identical;
* the object stores ``IfcGlobalId``, ``IfcClass`` (when the class is inside the export's declared
  subset), ``IfcStorey`` and ``IfcAttributes`` (name, user property sets, classifications), the
  properties ``PUB.IFC_EXPORT`` reads, and the document keeps the project / site / building /
  storey ids, names and elevations (``IfcSpatialIds``): re-exporting writes the same ids;
* storeys become document groups (``group_by_storey``);
* BUG-1000: the element's surface colour (its body's IfcStyledItem shading colour) becomes the solid's
  colour (``FileColours``, and the view colour in the GUI), its material name and its quantity sets
  are kept in ``IfcAttributes`` (``colour`` / ``material`` / ``quantities``), so a re-export writes them;
* BUG-1000: each IfcOpeningElement (IfcRelVoidsElement) is read as a distinct opening record (guid, name,
  fills, size, corner) kept in the host's ``IfcAttributes["openings"]`` and in the report; the hole is
  already in the host's triangulated body, the opening is not a separate solid.

What the file carried and the import drops is stated in the report: textures, per-face styles and
layered material sets, and classes outside the declared subset (they export as
IfcBuildingElementProxy, and the report names the original class).

Also read (BUG-1000, all in ``IfcAttributes`` / the report):

* curved bodies come back as exact B-Rep (cylinders, cones, spheres, B-splines) whenever the file holds
  analytic geometry: ifcopenshell's serialised B-Rep is read into the solid. Bodies the file itself stores
  as triangle / polygon meshes come back faceted, which is what the file contains;
* each IfcOpeningElement (IfcRelVoidsElement) is imported as an editable void solid (``IfcOpeningOf`` names
  its host object, ``IfcFills`` its filling) and as a record in the host's ``IfcAttributes["openings"]``;
  the hole is already in the host body. PUB.IFC_EXPORT writes the void solids back as IfcOpeningElements;
* IfcSpace is imported as a solid (original class in ``IfcAttributes["ifc_class"]``); an element without a
  body (or an empty one) becomes an empty placeholder object that keeps its ids, properties and relationships;
* the IfcMapConversion's translation, rotation (XAxisAbscissa / XAxisOrdinate) and scale are all applied;
* relationships other than containment are read into ``IfcAttributes["relations"]``: aggregation, nesting,
  connections (with the connection types of path connections), group / system membership, coverings and
  space boundaries, each with the relationship's own GlobalId; PUB.IFC_EXPORT writes them back with those ids.
"""

from __future__ import annotations

import json
import math
import os

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.params import input_error

#: Never imported as an element: an opening is imported as the void solid of its host (BUG-1000).
SKIPPED_CLASSES = ("IfcOpeningElement",)

#: Document properties of an imported void solid: the host object's name and the filling object's name.
PROP_OPENING_OF = "IfcOpeningOf"
PROP_FILLS = "IfcFills"

#: Representation items that are already triangle / polygon meshes: the file holds no analytic surface to keep.
MESH_ITEMS = ("IfcTriangulatedFaceSet", "IfcPolygonalFaceSet", "IfcFacetedBrep", "IfcFacetedBrepWithVoids",
              "IfcFaceBasedSurfaceModel", "IfcShellBasedSurfaceModel", "IfcConnectedFaceSet", "IfcOpenShell",
              "IfcClosedShell")

IMPORT_LOSSES = (
    "one colour (the body's first surface style) and one material name per element are read; textures, "
    "per-face styles and layer/profile material sets are not",
    "quantity sets are kept as values in IfcAttributes, not as editable quantities",
    "bodies the file stores as triangle / polygon meshes come back faceted (that is the file's own geometry)",
    "relationships other than containment, openings and fills are kept as records in IfcAttributes, not as "
    "live links; PUB.IFC_EXPORT writes them back with their ids while both ends are exported",
    "spaces and elements without a body are imported as solids and empty placeholders; PUB.IFC_EXPORT writes "
    "them back as IfcSpace and as elements without a representation, with their ids",
    "elements the geometry kernel refuses to build are skipped and listed",
)


def shape_from_triangles(vertices_mm, triangles):
    """A refined solid from a triangulated body, or a shell when it does not close. Returns (shape, closed)."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    points = [FoamApp.Vector(*v) for v in vertices_mm]
    faces = []
    for a, b, c in triangles:
        pa, pb, pc = points[a], points[b], points[c]
        if (pb - pa).cross(pc - pa).Length < 1e-9:
            continue
        faces.append(Part.Face(Part.makePolygon([pa, pb, pc, pa])))
    if not faces:
        raise ValueError("the body has no non-degenerate triangles")
    shell = Part.makeShell(faces)
    try:
        shell.sewShape(1e-6)
    except Exception:  # noqa: BLE001 - sewing is best effort; the closed test below decides
        pass
    if not shell.isClosed():
        return shell, False
    solid = Part.makeSolid(shell)
    if solid.Volume < 0:
        solid = Part.makeSolid(shell.reversed())
    try:
        solid = solid.removeSplitter()
    except Exception:  # noqa: BLE001 - keep the unrefined solid
        pass
    return solid, True


def map_conversion(model):
    """``(4x4 matrix in mm, warnings)`` of the file's IfcMapConversion: translation, rotation, scale (BUG-1000).

    IFC4: ``E = Eastings + Scale * (a*x - b*y)``, ``N = Northings + Scale * (b*x + a*y)``, ``H = OrthogonalHeight +
    Scale * z`` with ``(a, b)`` = (XAxisAbscissa, XAxisOrdinate). Identity when the file has no conversion.
    """
    import numpy  # noqa: PLC0415

    matrix = numpy.eye(4)
    conversions = model.by_type("IfcMapConversion") if model.schema.startswith("IFC4") else []
    if not conversions:
        return matrix, []
    c = conversions[0]
    a = float(c.XAxisAbscissa if c.XAxisAbscissa is not None else 1.0)
    b = float(c.XAxisOrdinate if c.XAxisOrdinate is not None else 0.0)
    norm = (a * a + b * b) ** 0.5 or 1.0
    a, b = a / norm, b / norm
    scale = float(c.Scale if c.Scale not in (None, 0) else 1.0)
    matrix[:2, :2] = scale * numpy.array([[a, -b], [b, a]])
    matrix[2, 2] = scale
    matrix[:3, 3] = [float(c.Eastings or 0.0) * 1000.0, float(c.Northings or 0.0) * 1000.0,
                     float(c.OrthogonalHeight or 0.0) * 1000.0]
    return matrix, []


def _world_matrix(element, unit_to_mm, map_matrix):
    """The element's placement in millimetres with the map conversion composed on (scale stays in the matrix)."""
    import ifcopenshell.util.placement as placement  # noqa: PLC0415
    import numpy  # noqa: PLC0415

    if element.ObjectPlacement is None:
        m = numpy.eye(4)
    else:
        m = numpy.array(placement.get_local_placement(element.ObjectPlacement), dtype=float)
    m[:3, 3] = m[:3, 3] * unit_to_mm
    return map_matrix @ m


def _placement_matrix(element, unit_to_mm, map_matrix):
    """The FoamApp placement of *element*; a map scale is not a placement part, the body carries it."""
    import FoamApp  # noqa: PLC0415
    import numpy  # noqa: PLC0415

    world = _world_matrix(element, unit_to_mm, map_matrix)
    scale = float(numpy.linalg.norm(map_matrix[:3, 0])) or 1.0
    values = [float(world[r][c] / (scale if c < 3 else 1.0)) for r in range(3) for c in range(4)]
    return FoamApp.Placement(FoamApp.Matrix(*values, 0, 0, 0, 1))


def _map_scale(map_matrix):
    import numpy  # noqa: PLC0415

    return float(numpy.linalg.norm(map_matrix[:3, 0])) or 1.0


def _json_safe(value):
    if isinstance(value, (bool, int, float, str)) or value is None:
        return value
    return str(value)


def _user_psets(element):
    import ifcopenshell.util.element as util  # noqa: PLC0415

    out = {}
    for name, props in (util.get_psets(element, psets_only=True) or {}).items():
        if name.startswith("Pset_FoamCADSource"):
            continue
        values = {k: _json_safe(v) for k, v in props.items() if k != "id" and v is not None}
        if values:
            out[name] = values
    return out


def _classifications(element):
    try:
        import ifcopenshell.util.classification as util  # noqa: PLC0415

        refs = util.get_references(element)
    except Exception:  # noqa: BLE001 - older ifcopenshell without the helper
        return []
    out = []
    for ref in refs:
        source = getattr(ref, "ReferencedSource", None)
        out.append({"system": str(getattr(source, "Name", "") or "Classification"),
                    "reference": str(getattr(ref, "Identification", "") or getattr(ref, "ItemReference", "") or ""),
                    "name": str(getattr(ref, "Name", "") or "")})
    return [c for c in out if c["reference"]]


def _style_of(element, model):
    """``(colour or None, material name, quantities)`` of an element (BUG-1000)."""
    import ifcopenshell.util.element as util  # noqa: PLC0415
    import ifcopenshell.util.unit as unit_util  # noqa: PLC0415

    colours = []

    def items(representation, depth=0):
        for item in getattr(representation, "Items", None) or ():
            if item.is_a("IfcMappedItem") and depth < 4:
                yield from items(item.MappingSource.MappedRepresentation, depth + 1)
            else:
                yield item

    for representation in (element.Representation.Representations if element.Representation else ()):
        for item in items(representation):
            for styled in getattr(item, "StyledByItem", None) or ():
                for style in styled.Styles or ():
                    surfaces = list(style.Styles or ()) if style.is_a("IfcPresentationStyleAssignment") else [style]
                    for surface in surfaces:
                        for sub in (surface.Styles or ()) if surface.is_a("IfcSurfaceStyle") else ():
                            if sub.is_a("IfcSurfaceStyleShading") and sub.SurfaceColour is not None:
                                c = sub.SurfaceColour
                                colours.append((float(c.Red), float(c.Green), float(c.Blue)))
    material = ""
    try:
        found = util.get_material(element)
    except Exception:  # noqa: BLE001 - an exotic material definition is not read
        found = None
    if found is not None:
        material = str(getattr(found, "Name", None) or getattr(found, "LayerSetName", None)
                       or getattr(getattr(found, "ForLayerSet", None), "LayerSetName", None) or "")
    scales = {"IfcQuantityVolume": ("VolumeValue", "VOLUMEUNIT", 1e9), "IfcQuantityArea": ("AreaValue", "AREAUNIT", 1e6),
              "IfcQuantityLength": ("LengthValue", "LENGTHUNIT", 1e3)}
    quantities = {}
    for rel in getattr(element, "IsDefinedBy", None) or ():
        definition = getattr(rel, "RelatingPropertyDefinition", None)
        if definition is None or not definition.is_a("IfcElementQuantity"):
            continue
        for q in definition.Quantities or ():
            kind = next((k for k in scales if q.is_a(k)), None)
            if kind is None:
                continue
            attribute, unit_type, to_mm = scales[kind]
            si = float(unit_util.calculate_unit_scale(model, unit_type))
            quantities.setdefault(definition.Name or "Quantities", {})[q.Name] = float(getattr(q, attribute)) * si * to_mm
    return (colours[0] if colours else None), material, quantities


def read_openings(model, unit_to_mm, map_matrix):
    """BUG-1000: ``{host GlobalId: [opening record, ...]}`` from the IfcRelVoidsElement relationships.

    One record per IfcOpeningElement: guid, name, predefined type, the elements that fill it
    (IfcRelFillsElement), and the opening body's world size and minimum corner in millimetres
    (``map_matrix`` is the map conversion, see ``map_conversion``). The holes themselves are already in the host's
    triangulated body; the records make the opening elements visible and reportable.
    """
    import ifcopenshell.geom as geom  # noqa: PLC0415
    import numpy  # noqa: PLC0415

    settings = geom.settings()
    try:
        settings.set("use-world-coords", False)
    except Exception:  # noqa: BLE001 - legacy constant name
        settings.set(settings.USE_WORLD_COORDS, False)
    out: dict[str, list] = {}
    for rel in model.by_type("IfcRelVoidsElement"):
        host, opening = rel.RelatingBuildingElement, rel.RelatedOpeningElement
        record = {"guid": opening.GlobalId, "name": str(opening.Name or "Opening"), "rel": str(rel.GlobalId),
                  "predefined_type": str(getattr(opening, "PredefinedType", None) or ""),
                  "fills": [{"guid": f.RelatedBuildingElement.GlobalId, "class": f.RelatedBuildingElement.is_a(),
                             "name": str(f.RelatedBuildingElement.Name or ""), "rel": str(f.GlobalId)}
                            for f in getattr(opening, "HasFillings", None) or ()],
                  "size_mm": None, "origin_mm": None}
        if opening.Representation is not None:
            try:
                # the representation, not the product: the kernel returns no body for an IfcOpeningElement itself
                body = next(r for r in opening.Representation.Representations if r.RepresentationIdentifier == "Body")
                verts = numpy.array(geom.create_shape(settings, body).verts).reshape(-1, 3) * 1000.0
                m = _world_matrix(opening, unit_to_mm, numpy.array(map_matrix, dtype=float))
                world = verts @ m[:3, :3].T + m[:3, 3]
                record["size_mm"] = [float(v) for v in world.max(axis=0) - world.min(axis=0)]
                record["origin_mm"] = [float(v) for v in world.min(axis=0)]
            except Exception:  # noqa: BLE001 - an opening without a usable body is still recorded
                pass
        out.setdefault(host.GlobalId, []).append(record)
    for records in out.values():
        records.sort(key=lambda r: (r["name"], r["guid"]))
    return out


def _ref(entity, rel=None):
    """A relation record: the other end's id, class and name, and the relationship's own GlobalId (``rel``)."""
    record = {"guid": str(getattr(entity, "GlobalId", "") or ""), "class": entity.is_a(),
              "name": str(getattr(entity, "Name", "") or "")}
    if rel is not None and getattr(rel, "GlobalId", None):
        record["rel"] = str(rel.GlobalId)
    return record


def read_relations(element):
    """Relationships of *element* other than containment, openings and fills (BUG-1000), as plain records.

    ``aggregates`` (parts), ``part_of`` (the aggregate), ``nests`` / ``nested_by``, ``connects`` (IfcRelConnects*,
    with the connection types of an IfcRelConnectsPathElements), ``groups`` (IfcSystem / IfcGroup membership),
    ``covers`` / ``covered_by`` (IfcRelCoversBldgElements), ``space_boundaries`` (IfcRelSpaceBoundary).
    Each record keeps the relationship's own GlobalId as ``rel``, so PUB.IFC_EXPORT writes it back with that id.
    Empty keys are left out.
    """
    out: dict[str, list] = {}

    def add(key, record):
        out.setdefault(key, []).append(record)

    def inverse(name):
        return getattr(element, name, None) or ()

    for rel in inverse("IsDecomposedBy"):
        for part in rel.RelatedObjects or ():
            add("aggregates", _ref(part, rel))
    for rel in inverse("Decomposes"):
        add("part_of", _ref(rel.RelatingObject, rel))
    for rel in inverse("IsNestedBy"):
        for part in rel.RelatedObjects or ():
            add("nested_by", _ref(part, rel))
    for rel in inverse("Nests"):
        add("nests", _ref(rel.RelatingObject, rel))
    for direction, name, end in (("to", "ConnectedTo", "RelatedElement"), ("from", "ConnectedFrom", "RelatingElement")):
        for rel in inverse(name):
            record = {"relation": rel.is_a(), "direction": direction, **_ref(getattr(rel, end), rel)}
            if rel.is_a("IfcRelConnectsPathElements"):
                own, other = ((rel.RelatingConnectionType, rel.RelatedConnectionType) if direction == "to"
                              else (rel.RelatedConnectionType, rel.RelatingConnectionType))
                record["own_end"], record["other_end"] = str(own), str(other)
            add("connects", record)
    for rel in inverse("HasAssignments"):
        if rel.is_a("IfcRelAssignsToGroup"):
            add("groups", _ref(rel.RelatingGroup, rel))
    for rel in inverse("HasCoverings"):
        for covering in rel.RelatedCoverings or ():
            add("covers", _ref(covering, rel))
    for rel in inverse("CoversElements"):  # IfcRelCoversBldgElements: one relating element, many coverings
        if rel.RelatingBuildingElement is not None:
            add("covered_by", _ref(rel.RelatingBuildingElement, rel))
    for rel in inverse("ProvidesBoundaries"):
        if rel.RelatingSpace is not None:
            add("space_boundaries", {**_ref(rel.RelatingSpace, rel), "physical": str(rel.PhysicalOrVirtualBoundary),
                                     "internal": str(rel.InternalOrExternalBoundary)})
    for rel in inverse("BoundedBy"):
        if rel.RelatedBuildingElement is not None:
            add("space_boundaries", {**_ref(rel.RelatedBuildingElement, rel), "physical": str(rel.PhysicalOrVirtualBoundary),
                                     "internal": str(rel.InternalOrExternalBoundary)})
    for records in out.values():
        records.sort(key=lambda r: json.dumps(r, sort_keys=True))
    return out


def _mesh_only(element):
    """True when every body item of *element* is already a mesh (nothing analytic to keep)."""
    seen = []

    def walk(representation, depth=0):
        for item in getattr(representation, "Items", None) or ():
            if item.is_a("IfcMappedItem") and depth < 4:
                walk(item.MappingSource.MappedRepresentation, depth + 1)
            else:
                seen.append(item)

    for representation in (element.Representation.Representations if element.Representation else ()):
        walk(representation)
    return bool(seen) and all(any(i.is_a(c) for c in MESH_ITEMS) for i in seen)


def shape_from_brep(brep_data, scale_mm):
    """``(shape, closed)`` from ifcopenshell's serialised B-Rep (metres scaled by *scale_mm*); exact surfaces kept."""
    import Part  # noqa: PLC0415

    shape = Part.Shape()
    shape.importBrepFromString(brep_data)
    shape.scale(scale_mm)
    solids = list(shape.Solids)
    if not solids:
        if not shape.Faces:
            raise ValueError("the B-Rep has no faces")
        return shape, False
    fixed = []
    for solid in solids:
        if solid.Volume < 0:
            solid = solid.reversed()
        try:
            solid = solid.removeSplitter()
        except Exception:  # noqa: BLE001 - keep the unrefined solid
            pass
        fixed.append(solid)
    body = fixed[0] if len(fixed) == 1 else Part.makeCompound(fixed)
    if not body.isValid() or abs(body.Volume) < 1e-9:
        raise ValueError("the B-Rep solid is not valid")
    return body, True


def _brep_settings(geom):
    settings = geom.settings()
    for name, value in (("use-world-coords", False), ("iterator-output", 2)):
        settings.set(name, value)
    return settings


def _body_from_file(geom, settings, brep_settings, product_or_representation, mesh_only, scale):
    """``(shape, closed, "exact" | "faceted")``. Exact B-Rep unless the file holds meshes or the kernel cannot give it."""
    if not mesh_only:
        try:
            result = geom.create_shape(brep_settings, product_or_representation)
            data = getattr(getattr(result, "geometry", result), "brep_data", None)
            if data:
                body, closed = shape_from_brep(data, 1000.0 * scale)
                return body, closed, "exact"
        except Exception:  # noqa: BLE001 - fall back to the triangulated body
            pass
    shape = geom.create_shape(settings, product_or_representation)
    geometry = getattr(shape, "geometry", shape)
    verts, faces = geometry.verts, geometry.faces
    if not len(faces):
        raise ValueError("empty body")
    vertices_mm = [(verts[i] * 1000.0 * scale, verts[i + 1] * 1000.0 * scale, verts[i + 2] * 1000.0 * scale)
                   for i in range(0, len(verts), 3)]
    triangles = [(faces[i], faces[i + 1], faces[i + 2]) for i in range(0, len(faces), 3)]
    body, closed = shape_from_triangles(vertices_mm, triangles)
    return body, closed, "faceted"


def _storey_of(element):
    """The building storey holding *element*, directly or through a space or part; None when none does."""
    import ifcopenshell.util.element as util  # noqa: PLC0415

    node = util.get_container(element) or (util.get_aggregate(element) if element.is_a("IfcSpace") else None)
    for _ in range(8):
        if node is None or node.is_a("IfcBuildingStorey"):
            break
        node = util.get_aggregate(node)
    return node.Name if node is not None and node.is_a("IfcBuildingStorey") else None


def _import_openings(ctx, doc, E, geom, settings, brep_settings, model, openings, object_of, unit_to_mm,
                     map_matrix, scale, warnings):
    """One void solid per IfcOpeningElement whose host was imported; returns the report rows."""
    rows = []
    for host_guid, records in sorted(openings.items()):
        host = object_of.get(host_guid)
        if host is None:
            warnings.append(f"opening(s) of {host_guid} were not imported: the host element was skipped")
            continue
        for record in records:
            opening = model.by_guid(record["guid"])
            body_rep = next((r for r in (opening.Representation.Representations if opening.Representation else ())
                             if r.RepresentationIdentifier == "Body"), None)
            if body_rep is None:
                warnings.append(f"{record['name']}: the opening has no body; kept as a record only")
                continue
            try:
                body, closed, kind = _body_from_file(geom, settings, brep_settings, body_rep, _mesh_only(opening), scale)
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"{record['name']}: the opening body could not be built ({str(exc).strip()[:80]}); "
                                "kept as a record only")
                continue
            label = f"{host.Label} - {record['name']}"
            obj = doc.addObject("Part::Feature", "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in label))
            obj.Label = label
            obj.Shape = body
            obj.Placement = _placement_matrix(opening, unit_to_mm, map_matrix)
            ctx.created.append(EntityRef("object", obj.Name))
            fill = next((object_of[f["guid"]] for f in record["fills"] if f["guid"] in object_of), None)
            E._set_prop(obj, E.PROP_GUID, record["guid"], "IFC GlobalId of the opening element", read_only=True)
            E._set_prop(obj, PROP_OPENING_OF, host.Name, "Object this void solid is cut in (IfcRelVoidsElement)")
            if fill is not None:
                E._set_prop(obj, PROP_FILLS, fill.Name, "Object filling this void (IfcRelFillsElement)")
            E._set_prop(obj, E.PROP_ATTRIBUTES, json.dumps({"name": record["name"]}, sort_keys=True),
                        "IFC names, properties and classifications (JSON)")
            view = getattr(obj, "ViewObject", None)
            if view is not None and hasattr(view, "Visibility"):
                view.Visibility = False
            rows.append({"object": obj.Name, "host": host.Name, "guid": record["guid"], "name": record["name"],
                         "fills": fill.Name if fill is not None else "", "geometry": kind,
                         "volume_mm3": abs(getattr(body, "Volume", 0.0))})
    return rows


def ifc_import(ctx: HandlerContext) -> None:
    """PUB.IFC_IMPORT: the building elements of an .ifc file as editable solids, ids and storeys kept."""
    from . import ifc_export as E  # noqa: PLC0415

    params = ctx.command.params
    if "path" not in params:
        raise input_error(E._fail(ctx, f"requires parameter 'path'; given: {sorted(params)}"))
    path = os.path.abspath(str(params["path"]))
    if os.path.splitext(path)[1].lower() != ".ifc":
        raise input_error(E._fail(ctx, f"reads an .ifc file, not {path}"))
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        raise E._fail(ctx, f"{path} does not exist or is empty")
    if ctx.document is None:
        raise E._fail(ctx, "needs an open document to import into: open or create one first")
    group_by_storey = bool(params.get("group_by_storey", True))
    doc = ctx.document
    try:
        import ifcopenshell  # noqa: PLC0415
        import ifcopenshell.geom as geom  # noqa: PLC0415
        import ifcopenshell.util.unit as unit_util  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        raise E._fail(ctx, f"ifcopenshell is not available ({exc}); it ships with FoamCAD's BIM workbench") from None
    try:
        model = ifcopenshell.open(path)
    except Exception as exc:  # noqa: BLE001
        raise E._fail(ctx, f"{os.path.basename(path)} is not a readable IFC file: {exc}") from None

    unit_to_mm = float(unit_util.calculate_unit_scale(model)) * 1000.0
    warnings = []
    map_matrix, map_warnings = map_conversion(model)
    warnings += map_warnings
    scale = _map_scale(map_matrix)
    shift = [float(v) for v in map_matrix[:3, 3]]
    rotation_deg = math.degrees(math.atan2(map_matrix[1, 0], map_matrix[0, 0]))

    settings = geom.settings()
    try:
        settings.set("use-world-coords", False)
    except Exception:  # noqa: BLE001 - legacy constant name
        settings.set(settings.USE_WORLD_COORDS, False)

    project = next(iter(model.by_type("IfcProject")), None)
    site = next(iter(model.by_type("IfcSite")), None)
    building = next(iter(model.by_type("IfcBuilding")), None)
    storeys = list(model.by_type("IfcBuildingStorey"))

    brep_settings = _brep_settings(geom)
    openings = read_openings(model, unit_to_mm, map_matrix)
    elements = [e for e in list(model.by_type("IfcElement")) + list(model.by_type("IfcSpace"))
                if not any(e.is_a(c) for c in SKIPPED_CLASSES)]
    object_of: dict[str, object] = {}
    groups: dict[str, object] = {}
    rows, skipped = [], []
    used_names = {o.Name for o in doc.Objects}

    def storey_group(name):
        if name not in groups:
            group = doc.addObject("App::DocumentObjectGroup", f"Storey_{name}")
            group.Label = name
            ctx.created.append(EntityRef("object", group.Name))
            groups[name] = group
        return groups[name]

    for element in sorted(elements, key=lambda e: (e.Name or "", e.GlobalId)):
        label = element.Name or element.is_a()
        geometry_kind = "none"
        body, closed = None, False
        if element.Representation is not None:
            try:
                body, closed, geometry_kind = _body_from_file(geom, settings, brep_settings, element,
                                                               _mesh_only(element), scale)
            except ValueError as exc:
                if str(exc) != "empty body":
                    skipped.append({"guid": element.GlobalId, "class": element.is_a(), "name": label,
                                    "reason": f"body could not be sewn ({str(exc).strip()[:80]})"})
                    continue
            except Exception as exc:  # noqa: BLE001
                skipped.append({"guid": element.GlobalId, "class": element.is_a(), "name": label,
                                "reason": f"no body ({str(exc).strip()[:80] or 'geometry kernel refused'})"})
                continue
        if body is None:  # no body at all: an empty placeholder keeps the element's ids, properties and relations
            import Part  # noqa: PLC0415

            body = Part.Shape()
        tag = str(getattr(element, "Tag", None) or "") or label
        obj = doc.addObject("Part::Feature", "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in tag) or "Element")
        obj.Label = label
        obj.Shape = body
        obj.Placement = _placement_matrix(element, unit_to_mm, map_matrix)
        object_of[element.GlobalId] = obj
        used_names.add(obj.Name)
        ctx.created.append(EntityRef("object", obj.Name))

        ifc_class = E.infer_class(element.is_a())
        storey = _storey_of(element)
        attrs = {"name": label}
        psets, classes = _user_psets(element), _classifications(element)
        if psets:
            attrs["psets"] = psets
        if classes:
            attrs["classifications"] = classes
        if element.Description:
            attrs["description"] = str(element.Description)
        colour, material, quantities = _style_of(element, model)
        face_count = 0 if body.isNull() else len(body.Faces)
        if colour is not None and face_count:
            attrs["colour"] = [round(c, 6) for c in colour]
            obj.addProperty("App::PropertyColorList", "FileColours", "Import", "Face colours read from the file")
            obj.FileColours = [tuple(colour)] * face_count
            view = getattr(obj, "ViewObject", None)
            if view is not None and hasattr(view, "ShapeColor"):
                view.ShapeColor = tuple(colour)
        if material:
            attrs["material"] = material
        if quantities:
            attrs["quantities"] = quantities
        host_openings = openings.get(element.GlobalId, [])
        if host_openings:
            attrs["openings"] = host_openings
        relations = read_relations(element)
        if relations:
            attrs["relations"] = relations
        if not ifc_class:
            attrs["ifc_class"] = element.is_a()
        E._set_prop(obj, E.PROP_GUID, element.GlobalId, "IFC GlobalId, stable across re-exports", read_only=True)
        if ifc_class and ifc_class != E.PROXY:
            E._set_prop(obj, E.PROP_CLASS, ifc_class, "IFC class written for this object")
        if storey:
            E._set_prop(obj, E.PROP_STOREY, str(storey), "IFC storey this object is placed in")
            if group_by_storey:
                storey_group(storey).addObject(obj)
        E._set_prop(obj, E.PROP_ATTRIBUTES, json.dumps(attrs, sort_keys=True),
                    "IFC names, properties and classifications (JSON)")
        rows.append({"object": obj.Name, "label": label, "guid": element.GlobalId, "ifc_class": element.is_a(),
                     "mapped_class": ifc_class or "IfcBuildingElementProxy", "storey": storey or "",
                     "closed_solid": closed, "faces": face_count, "volume_mm3": 0.0 if body.isNull() else abs(body.Volume),
                     "psets": sorted(psets), "classifications": [f"{c['system']}:{c['reference']}" for c in classes],
                     "colour": attrs.get("colour"), "material": material, "quantity_sets": sorted(quantities),
                     "openings": host_openings, "geometry": geometry_kind,
                     "relations": {k: len(v) for k, v in sorted(relations.items())}})
        if not ifc_class:
            warnings.append(f"{label}: {element.is_a()} is outside the declared export subset and will be written "
                            "as IfcBuildingElementProxy")
        if geometry_kind == "none":
            warnings.append(f"{label}: {element.is_a()} has no body; imported as an empty placeholder with its "
                            "ids, properties and relationships")
        elif not closed:
            warnings.append(f"{label}: the body is not a closed solid; imported as an open shell")

    # the opening elements as editable void solids, each tied to its host (and filling) object
    voids = _import_openings(ctx, doc, E, geom, settings, brep_settings, model, openings, object_of,
                             unit_to_mm, map_matrix, scale, warnings)

    if not rows:
        raise E._fail(ctx, f"{os.path.basename(path)} holds no building element with a body "
                      f"({len(skipped)} skipped); nothing was imported")

    # the spatial structure: ids, names and elevations, so a re-export writes the same ones
    spatial = {}
    if E.DOC_PROP in E._props(doc):
        try:
            spatial = json.loads(getattr(doc, E.DOC_PROP) or "{}")
        except ValueError:
            spatial = {}
    names = {}
    for kind, node in (("project", project), ("site", site), ("building", building)):
        if node is not None:
            spatial[kind] = node.GlobalId
            names[kind] = node.Name or kind.capitalize()
    elevations = {}
    for st in storeys:
        name = st.Name or f"Level {st.id()}"
        spatial[f"storey:{name}"] = st.GlobalId
        if st.Elevation is not None:
            elevations[name] = float(st.Elevation) * unit_to_mm
    spatial["names"] = names
    spatial["elevations"] = elevations
    text = json.dumps(spatial, sort_keys=True)
    if E.DOC_PROP not in E._props(doc):
        doc.addProperty("App::PropertyString", E.DOC_PROP, E.PROP_GROUP,
                        "IFC ids of the project, site, building, storeys")
    setattr(doc, E.DOC_PROP, text)

    report = {
        "schema": "foamcad.ifc_import/1", "file": path, "ifc_schema": model.schema,
        "length_unit_mm": unit_to_mm, "map_shift_mm": shift, "map_rotation_deg": rotation_deg,
        "map_scale": scale,
        "spatial": {"project": names.get("project", ""), "site": names.get("site", ""),
                    "building": names.get("building", ""),
                    "storeys": [{"name": n, "elevation_mm": e} for n, e in sorted(elevations.items(), key=lambda s: s[1])]},
        "counts": {"imported": len(rows), "skipped": len(skipped), "storeys": len(storeys),
                   "openings": sum(len(r["openings"]) for r in rows), "void_solids": len(voids),
                   "bodyless": sum(1 for r in rows if r["geometry"] == "none"),
                   "exact_bodies": sum(1 for r in rows if r["geometry"] == "exact"),
                   "faceted_bodies": sum(1 for r in rows if r["geometry"] == "faceted"),
                   "relations": sum(sum(r["relations"].values()) for r in rows),
                   "outside_subset": sum(1 for r in rows if r["mapped_class"] == "IfcBuildingElementProxy"
                                         and E.infer_class(r["ifc_class"]) is None)},
        "objects": rows, "voids": voids, "skipped": skipped, "losses": list(IMPORT_LOSSES), "warnings": warnings,
    }
    report["summary"] = ("%d element%s imported as solids, %d skipped, %d storey%s"
                         % (len(rows), "" if len(rows) == 1 else "s", len(skipped), len(storeys),
                            "" if len(storeys) == 1 else "s"))
    for w in warnings[:5]:
        ctx.warnings.append(w)
    if len(warnings) > 5:
        ctx.warnings.append(f"{len(warnings) - 5} more import warning(s) are in the report")
    doc.recompute()  # leave nothing touched: a later recompute must not rebuild the imported solids
    ctx.artifacts.append(OperationArtifact(kind="ifc_import", path=path, payload=report))


__all__ = ["SKIPPED_CLASSES", "IMPORT_LOSSES", "PROP_OPENING_OF", "PROP_FILLS", "shape_from_triangles",
           "shape_from_brep", "map_conversion", "read_openings", "read_relations", "ifc_import"]
