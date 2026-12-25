# SPDX-License-Identifier: LGPL-2.1-or-later
"""Datum planes by intent, and moving a datum afterwards.

`partdesign.datum` places and attaches a datum. This module decides *how* a
plane is attached for the mode the user asked for (or the references imply),
and implements CAD.DATUM.EDIT, the incremental move/rotate of an existing datum.

Modes that FoamCAD's Attacher has (offset, three points, normal to curve,
tangent) are attached natively, so they follow their references. The Attacher
has no angle or midplane mode: those attach to their first plane reference and
carry the computed pose in `AttachmentOffset`, so they follow that reference
and not the hinge edge or the second face (DATUM-PLAN decision 3).

App side: no Gui imports.
"""

from __future__ import annotations

import math

from ..facade.envelope import OperationArtifact
from .handlers import GeometryError, HandlerContext, _doc, _foamcad, _object, _recompute, _record
from .support_reference import DATUM_PLANE_TYPES
from .units import to_deg, to_mm, to_scalar

PLANE_MODES = ("auto", "offset", "angle", "three_points", "normal_to_curve", "midplane", "tangent")

#: Datum type ids CAD.DATUM.EDIT can move. A legacy `Part::Plane` datum is
#: recognised by `is_datum`, not listed here.
DATUM_TYPES = (
    "Part::DatumPlane", "Part::DatumLine", "Part::DatumPoint", "Part::LocalCoordinateSystem",
    "PartDesign::Plane", "PartDesign::Line", "PartDesign::Point", "PartDesign::CoordinateSystem",
)

_LINE_TYPES = ("App::Line", "Part::DatumLine", "PartDesign::Line")
_POINT_TYPES = ("App::Point", "Part::DatumPoint", "PartDesign::Point")
_EPS = 1e-9
_LOCAL_AXES = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}


#: Side of the square a Part datum plane is drawn as when it has neither a display size nor geometry to cover
PLANE_DISPLAY_MM = 100.0
#: Free border of a plane fitted to its geometry, as a fraction of the larger side
PLANE_MARGIN = 0.1


def plane_extents(points, size=None):
    """[centre x, centre y, half width, half height] of the rectangle a datum plane is drawn as.

    `points` are (x, y) of the geometry the plane was made on, in the plane's own frame. The rectangle is centred
    on them. With `size` it is a square of that side (the panel's Display size); without, it covers the points with
    a border of `PLANE_MARGIN`. No points: about the plane's origin.
    """
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    cx = (min(xs) + max(xs)) / 2.0 if xs else 0.0
    cy = (min(ys) + max(ys)) / 2.0 if ys else 0.0
    if size is not None:
        return [cx, cy, size / 2.0, size / 2.0]
    width = max(xs) - min(xs) if xs else 0.0
    height = max(ys) - min(ys) if ys else 0.0
    if max(width, height) <= _EPS:
        return [cx, cy, PLANE_DISPLAY_MM / 2.0, PLANE_DISPLAY_MM / 2.0]
    border = PLANE_MARGIN * max(width, height)
    return [cx, cy, width / 2.0 + border, height / 2.0 + border]


def set_plane_display(obj, points, size=None):
    """BUG-4707: store where a `Part::DatumPlane` is drawn. `Gui::ViewProviderPlane` draws a plane that has
    `DisplayExtents` as that rectangle; without it the plane is a small square about its own origin, which for a
    plane on a face is the origin of the face's surface, not the face. `points` are in the frame of `obj.Placement`'s
    parent (the picked geometry); a PartDesign plane sizes itself (Length, Width) and is left alone.
    """
    if obj.TypeId != "Part::DatumPlane":
        return
    inverse = obj.Placement.inverse()
    local = [inverse.multVec(p) for p in points]
    clean = "Touched" not in obj.State
    if "DisplayExtents" not in obj.PropertiesList:
        obj.addProperty("App::PropertyFloatList", "DisplayExtents", "Display",
                        "Centre x, centre y, half width and half height of the drawn plane, in its own frame (mm)")
    obj.DisplayExtents = plane_extents([(p.x, p.y) for p in local], size)
    if clean:
        obj.purgeTouched()  # a display value: nothing to recompute


def is_datum(obj) -> bool:
    type_id = getattr(obj, "TypeId", "")
    if type_id in DATUM_TYPES:
        return True
    if type_id == "Part::Plane":  # the pre-fix World datum plane
        return (hasattr(obj, "AttachmentSupport")
                or str(getattr(obj, "Name", "")).startswith("DatumPlane")
                or str(getattr(obj, "Label", "")).startswith("DatumPlane"))
    return False


def datum_frame(obj):
    """World placement of a datum (its parent Body or Part placement included)."""
    getter = getattr(obj, "getGlobalPlacement", None)
    return getter() if callable(getter) else obj.Placement


# ------------------------------------------------------------ classification


def _resolve(doc, ref):
    name, _, sub = str(ref).partition(".")
    obj = doc.getObject(name)
    if obj is None:
        raise GeometryError(f"no object named {name!r} in document {doc.Name!r}")
    return obj, sub


def _element(obj, sub):
    try:
        element = obj.Shape.getElement(sub)
    except Exception:  # noqa: BLE001 - a bad sub-name is reported by the caller
        element = None
    if element is None or element.isNull():
        raise GeometryError(f"{obj.Name} has no {sub}")
    return element


def _classify(obj, sub: str) -> str:
    if not sub:
        type_id = obj.TypeId
        if type_id in DATUM_PLANE_TYPES:
            return "plane"
        if type_id in _LINE_TYPES:
            return "line"
        if type_id in _POINT_TYPES:
            return "point"
        return "other"
    element = _element(obj, sub)
    kind = element.ShapeType
    if kind == "Face":
        return "plane" if element.Surface.TypeId == "Part::GeomPlane" else "curved_face"
    if kind == "Edge":
        return "line" if element.Curve.TypeId == "Part::GeomLine" else "curve"
    if kind == "Vertex":
        return "point"
    return "other"


def classify_reference(doc, ref) -> str:
    """plane | line | curve | point | curved_face | other, for "Obj" or "Obj.SubN"."""
    obj, sub = _resolve(doc, ref)
    return _classify(obj, sub)


def infer_plane_mode(kinds) -> str:
    """The plane mode a set of picked reference kinds implies (DATUM-PLAN decision 2)."""
    kinds = sorted(kinds)
    if kinds == ["plane"]:
        return "offset"
    if kinds == ["line", "plane"]:
        return "angle"
    if kinds == ["point", "point", "point"]:
        return "three_points"
    # A lone straight edge or axis is a curve too: the plane normal to it (SolidWorks/NX).
    if kinds in (["curve"], ["line"], ["curve", "point"], ["line", "point"]):
        return "normal_to_curve"
    if kinds == ["plane", "plane"]:
        return "midplane"
    if kinds in (["curved_face", "point"],):
        return "tangent"
    return "auto"


# ------------------------------------------------------------------ geometry


def _vector(*values):
    return _foamcad().Vector(*values)


def _frame(origin, z, x_hint):
    """A Placement at `origin` with local Z along `z` and local X as close to `x_hint` as possible."""
    FoamApp = _foamcad()
    z = FoamApp.Vector(z)
    z.normalize()
    x = FoamApp.Vector(x_hint)
    x = x - z * x.dot(z)
    if x.Length < _EPS:
        x = z.cross(FoamApp.Vector(0, 0, 1) if abs(z.z) < 0.9 else FoamApp.Vector(1, 0, 0))
    x.normalize()
    y = z.cross(x)
    matrix = FoamApp.Matrix(x.x, y.x, z.x, 0, x.y, y.y, z.y, 0, x.z, y.z, z.z, 0, 0, 0, 0, 1)
    return FoamApp.Placement(origin, FoamApp.Rotation(matrix))


def _line_geometry(obj, sub):
    """(point, unit direction) in world coordinates of a straight edge, datum line or origin axis."""
    if sub:
        edge = _element(obj, sub)
        if edge.ShapeType != "Edge" or edge.Curve.TypeId != "Part::GeomLine":
            raise GeometryError(f"{obj.Name}.{sub} is not a straight edge")
        start, end = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
        direction = end - start
        if direction.Length < _EPS:
            raise GeometryError(f"{obj.Name}.{sub} has no length")
        direction.normalize()
        return start, direction
    frame = datum_frame(obj)
    if obj.TypeId in _LINE_TYPES:
        # An origin axis runs along its placement's X; a datum line along Z.
        axis = _vector(1, 0, 0) if obj.TypeId == "App::Line" else _vector(0, 0, 1)
        return frame.Base, frame.Rotation.multVec(axis)
    shape = getattr(obj, "Shape", None)
    if shape is not None and not shape.isNull() and len(shape.Edges) == 1 and not shape.Faces:
        return _line_geometry(obj, "Edge1")
    raise GeometryError(f"{obj.Name} is not a line or straight edge")


def hinge_line(doc, hinge, datum):
    """(point, unit direction) of a rotation hinge, world coordinates.

    `hinge`: "X"/"Y"/"Z" (the datum's own axis through its origin), "World X"/"World Y"/
    "World Z" (through the datum origin), "Obj.EdgeN" (a straight edge) or the name of a
    datum line, origin axis or single-edge object.
    """
    text = str(hinge).strip()
    key = text.upper().replace("_", " ")
    frame = datum_frame(datum)
    if key in _LOCAL_AXES:
        return frame.Base, frame.Rotation.multVec(_vector(*_LOCAL_AXES[key]))
    if key.startswith("WORLD"):
        axis = key.split()[-1] if len(key.split()) > 1 else ""
        if axis not in _LOCAL_AXES:
            raise GeometryError(f"hinge {text!r}: use World X, World Y or World Z")
        return frame.Base, _vector(*_LOCAL_AXES[axis])
    try:
        obj, sub = _resolve(doc, text)
    except GeometryError as exc:
        raise GeometryError(f"hinge {text!r}: {exc}") from exc
    return _line_geometry(obj, sub)


def _plane_geometry(obj, sub):
    """(point, unit normal) of a plane-like reference, world coordinates."""
    if sub:
        face = _element(obj, sub)
        u, v = face.Surface.parameter(face.CenterOfMass)
        return face.CenterOfMass, face.normalAt(u, v)
    frame = datum_frame(obj)
    return frame.Base, frame.Rotation.multVec(_vector(0, 0, 1))


# ------------------------------------------------------------ plane planning


class PlanePlan:
    """How `partdesign.datum` should attach one datum plane."""

    def __init__(self, refs, mode, parameter=None, compute=None):
        self.refs = refs              # [(obj, sub)] for AttachmentSupport
        self.mode = mode              # a FoamCAD MapMode
        self.parameter = parameter    # MapPathParameter, 0..1
        self.compute = compute        # f(base_frame) -> world target Placement, or None


def local_placement(params, *, plane: bool):
    """The legacy local offset: along local Z by `offset`, turned about local `axis` by `rotation`."""
    FoamApp = _foamcad()
    offset = to_mm(params["offset"]) if params.get("offset") is not None else 0.0
    angle = to_deg(params["rotation"]) if params.get("rotation") is not None else 0.0
    if plane:
        axis = str(params.get("axis", "Z")).upper()
        if axis not in _LOCAL_AXES:
            raise GeometryError(f"Rotation axis must be X, Y or Z, got {axis!r}")
    else:
        axis = "Z"
    return FoamApp.Placement(FoamApp.Vector(0, 0, offset),
                             FoamApp.Rotation(FoamApp.Vector(*_LOCAL_AXES[axis]), angle))


def flip_placement():
    """A free or computed datum's flip: a half turn about local X (reverses the normal)."""
    FoamApp = _foamcad()
    return FoamApp.Placement(FoamApp.Vector(), FoamApp.Rotation(FoamApp.Vector(1, 0, 0), 180))


def _attach_plane_ref(ref):
    obj, sub = ref
    return [ref], ("FlatFace" if sub else "ObjectXY")


def plan_plane(ctx: HandlerContext, refs, params) -> PlanePlan:
    """Choose the attachment for a datum plane from its references and `mode`."""
    import Part  # noqa: PLC0415

    command_id = ctx.command.command_id
    kinds = [_classify(obj, sub) for obj, sub in refs]
    requested = params.get("mode")
    requested = "auto" if requested in (None, "") else str(requested)
    mode = requested.lower() if requested.lower() in PLANE_MODES else None
    names = ", ".join(f"{o.Name}.{s}" if s else o.Name for o, s in refs)

    if mode is None:  # a raw FoamCAD MapMode
        return PlanePlan(list(refs), requested, _path_parameter(params))
    if mode == "auto":
        mode = infer_plane_mode(kinds)
    if mode == "auto":
        attacher = Part.AttachEngine("Attacher::AttachEnginePlane")
        attacher.References = list(refs)
        best = attacher.suggestModes().get("bestFitMode")
        if not best or best == "Deactivated":
            raise GeometryError(f"{command_id}: cannot attach a datum plane to {names}")
        return PlanePlan(list(refs), str(best), _path_parameter(params))

    def pick(kind, count=1):
        found = [ref for ref, k in zip(refs, kinds) if k == kind]
        if len(found) < count:
            raise GeometryError(f"{command_id}: mode {mode!r} needs {count} {kind} reference(s); "
                                f"got {', '.join(kinds) or 'none'}")
        return found[:count]

    if mode == "offset":
        attach, map_mode = _attach_plane_ref(pick("plane")[0])
        return PlanePlan(attach, map_mode)
    if mode == "three_points":
        return PlanePlan(pick("point", 3), "ThreePointsPlane")
    if mode == "tangent":
        face, point = pick("curved_face")[0], pick("point")[0]
        return PlanePlan([face, point], "TangentPlane")
    if mode == "normal_to_curve":
        edges = [ref for ref, k in zip(refs, kinds) if k in ("curve", "line") and ref[1]]
        if not edges:
            raise GeometryError(f"{command_id}: mode 'normal_to_curve' needs an edge reference")
        edge_ref, parameter = edges[0], _path_parameter(params)
        points = [ref for ref, k in zip(refs, kinds) if k == "point"]
        if points:
            # The Attacher ignores a vertex given with an edge, so the vertex sets the parameter.
            if parameter is not None:
                ctx.warnings.append(f"{command_id}: a vertex was picked, so parameter= was ignored")
            parameter = _curve_fraction(edge_ref, points[0])
        return PlanePlan([edge_ref], "NormalToEdge", parameter)
    plane_ref = pick("plane")[0]
    attach, map_mode = _attach_plane_ref(plane_ref)
    if mode == "angle":
        hinge = pick("line")[0]
        angle = to_deg(params["angle"]) if params.get("angle") is not None else 0.0
        return PlanePlan(attach, map_mode, compute=lambda base: _angled(base, hinge, angle))
    # midplane
    other = pick("plane", 2)[1]
    return PlanePlan(attach, map_mode, compute=lambda base: _midplane(base, other))


def _path_parameter(params):
    value = params.get("parameter")
    if value is None:
        return None
    value = to_scalar(value, bare_ok=True)
    if not 0.0 <= value <= 1.0:
        raise GeometryError(f"parameter must be between 0 and 1, got {value}")
    return value


def _curve_fraction(edge_ref, point_ref):
    edge = _element(*edge_ref)
    point = _element(*point_ref).Point
    first, last = edge.FirstParameter, edge.LastParameter
    fraction = (edge.Curve.parameter(point) - first) / (last - first)
    return min(1.0, max(0.0, fraction))


def _angled(base, hinge_ref, angle_deg):
    """Plane through the hinge line at `angle_deg` to the plane `base` (right hand about the hinge)."""
    FoamApp = _foamcad()
    point, direction = _line_geometry(*hinge_ref)
    normal = base.Rotation.multVec(FoamApp.Vector(0, 0, 1))
    normal = normal - direction * normal.dot(direction)
    if normal.Length < _EPS:
        raise GeometryError("the hinge is perpendicular to the reference plane; the angle is undefined")
    normal = FoamApp.Rotation(direction, angle_deg).multVec(normal)
    origin = point + direction * (base.Base - point).dot(direction)
    return _frame(origin, normal, direction)


def _midplane(base, other_ref):
    """Halfway between two parallel planes, or the bisector (equal signed distance) of angled ones."""
    FoamApp = _foamcad()
    n1 = base.Rotation.multVec(FoamApp.Vector(0, 0, 1))
    p2, n2 = _plane_geometry(*other_ref)
    cross = n1.cross(n2)
    if cross.Length < 1e-7:
        gap = (p2 - base.Base).dot(n1)
        return FoamApp.Placement(base.Base + n1 * (gap / 2), base.Rotation)
    # Planes n1.x = c1 and n2.x = c2 meet in a line through q along cross.
    c1, c2, k = n1.dot(base.Base), n2.dot(p2), n1.dot(n2)
    det = 1 - k * k
    q = n1 * ((c1 - c2 * k) / det) + n2 * ((c2 - c1 * k) / det)
    direction = FoamApp.Vector(cross)
    direction.normalize()
    origin = q + direction * (base.Base - q).dot(direction)
    return _frame(origin, n1 - n2, direction)


# ---------------------------------------------------------------- CAD.DATUM.EDIT


def _attached(obj) -> bool:
    return (getattr(obj, "MapMode", "Deactivated") != "Deactivated"
            and bool(getattr(obj, "AttachmentSupport", None)))


def edit_datum(ctx: HandlerContext) -> None:
    """CAD.DATUM.EDIT: move a datum by `distance` along its normal and/or turn it by `angle`.

    Both are measured on the pose before the edit (its hinge, its normal): the turn about
    the hinge comes first, then the move along the old normal. `flip` then turns the
    result a half turn about its own X. The result is written back into `AttachmentOffset`
    (the datum stays attached) or `Placement` (a free datum).
    """
    from .drivers import set_pose  # noqa: PLC0415 - F-12-1

    params = ctx.command.params
    doc = _doc(ctx)
    FoamApp = _foamcad()
    command_id = ctx.command.command_id
    if not params.get("target"):
        raise GeometryError(f"{command_id}: pass target= (the datum to move)")
    obj = _object(ctx, str(params["target"]))
    if not is_datum(obj):
        raise GeometryError(f"{command_id}: {obj.Name} is a {obj.TypeId}, not a datum")
    distance = to_mm(params["distance"]) if params.get("distance") is not None else 0.0
    angle = to_deg(params["angle"]) if params.get("angle") is not None else 0.0
    flip = bool(params.get("flip", False))
    if abs(distance) < _EPS and abs(angle) < _EPS and not flip:
        raise GeometryError(f"{command_id}: nothing to change; pass distance=, angle= or flip=True")

    current = datum_frame(obj)
    new_world = current
    if abs(angle) >= _EPS:
        hinge = params.get("hinge") or ("Z" if obj.TypeId in _LINE_TYPES else "X")
        point, direction = hinge_line(doc, hinge, obj)
        turn = FoamApp.Rotation(direction, angle)
        new_world = FoamApp.Placement(point - turn.multVec(point), turn).multiply(new_world)
    if abs(distance) >= _EPS:
        normal = current.Rotation.multVec(FoamApp.Vector(0, 0, 1))
        new_world = FoamApp.Placement(normal * distance, FoamApp.Rotation()).multiply(new_world)
    if flip:
        new_world = new_world.multiply(flip_placement())

    if _attached(obj):
        base = current.multiply(obj.AttachmentOffset.inverse())
        set_pose(obj, base.inverse().multiply(new_world), "AttachmentOffset")
    else:
        parent = current.multiply(obj.Placement.inverse())
        set_pose(obj, parent.inverse().multiply(new_world))
    _recompute(ctx, obj)
    _record(ctx, obj, created=False)
    result = datum_frame(obj)
    z = result.Rotation.multVec(FoamApp.Vector(0, 0, 1))
    ctx.artifacts.append(OperationArtifact(kind="datum_edit", payload={
        "target": obj.Name,
        "origin": [result.Base.x, result.Base.y, result.Base.z],
        "normal": [z.x, z.y, z.z],
        "message": (f"{obj.Name} now at ({result.Base.x:.6g}, {result.Base.y:.6g}, {result.Base.z:.6g}) "
                    f"mm, normal ({z.x:.6g}, {z.y:.6g}, {z.z:.6g})"),
    }))
