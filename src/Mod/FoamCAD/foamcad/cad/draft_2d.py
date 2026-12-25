# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-6: the stock Draft workbench as facade operations (headless parity for the Drafting ribbon tab).

The Drafting tab's interactive buttons are Draft's own commands; these are the typed operations an agent or a
script uses for the same edits, plus the Draft <-> Sketch bridge the tab's two converter buttons call:

- ``DRAFT.DRAW``          one 2D object: line, wire, rectangle, circle, arc, polygon, ellipse, bspline, point,
                          text or linear dimension (``Draft.make_*``)
- ``DRAFT.MODIFY``        move, rotate, scale, offset, mirror, clone, orthogonal, polar, path or point array of
                          Draft objects; fillet two lines, join wires, upgrade or downgrade objects;
                          trim/extend a wire end to a boundary or by a length, stretch the points inside a box,
                          split a wire (open or closed) at a point (BUG-990/991; every action: BUG-2842)
- ``DRAFT.SKETCH.BRIDGE`` Draft objects -> one Sketcher sketch, or a sketch -> Draft objects (``Draft.make_sketch``
                          and ``Draft.draftify``, the converters the stock Draft to Sketch command uses)
- ``DRAFT.LAYER``         create a Draft layer or put objects on one
- ``DRAFT.HATCH``         hatch a closed Draft object with a pattern of the stock FCPAT file

DRAFT.DRAW's ``plane`` is the Select Plane button's working plane (PLAN-024 4-D, BUG-2765): XY / XZ / YZ (Draft's
Top / Front / Side) or a planar face, offset along its normal; the points are then (u, v) on that plane and the
object takes the plane's rotation, as the stock tools give it when the working plane is set.

All of them sit on the facade: one undo step, journaled, refusals say what to change.
"""

from __future__ import annotations

import os

from ..facade.dispatch import HandlerContext
from .handlers import GeometryError, _doc, _foamcad, _object, _recompute, _record
from .units import to_deg, to_mm, to_scalar

DRAW_KINDS = ("line", "wire", "rectangle", "circle", "arc", "polygon", "ellipse", "bspline", "point", "text",
              "dimension", "bezier", "label", "shapestring")
MODIFY_ACTIONS = ("move", "rotate", "scale", "offset", "mirror", "clone", "array_ortho", "array_polar", "fillet", "join",
                  "upgrade", "downgrade", "trim_extend", "stretch", "split", "array_path", "array_point")
#: Which end of a wire trim_extend moves.
WIRE_ENDS = ("start", "end")
#: M7 OD-7 (D-B080-1): how array_path copies turn along the path: "off" keeps the base's orientation, the
#: others are Draft's PathArray AlignMode (Original, Frenet, Tangent).
PATH_ALIGN_MODES = ("off", "original", "frenet", "tangent")
BRIDGE_DIRECTIONS = ("to_sketch", "to_draft")
#: Draft's label types (draftobjects.label.get_label_types), the fallback list when it cannot be imported.
LABEL_TYPES = ("Custom", "Name", "Label", "Position", "Length", "Area", "Volume", "Tag", "Material",
               "Label + Position", "Label + Length", "Label + Area", "Label + Volume", "Label + Material")
LAYER_ACTIONS = ("create", "add", "lock", "unlock", "set")
#: The Layer Manager's draw-style column (Draft's DRAW_STYLES).
LAYER_DRAW_STYLES = ("Solid", "Dashed", "Dotted", "Dashdot")
#: Layer keys that are view properties (a GUI session only, BUG-2913).
LAYER_STYLE_KEYS = ("line_color", "shape_color", "line_width", "draw_style", "transparency",
                    "line_print_color")
#: Select Plane's named working planes (Draft's set_to_top / set_to_front / set_to_side); a planar face also works.
PLANES = ("XY", "XZ", "YZ")
#: The stock FCPAT patterns, the same table DRAWING.HATCH reads (pattern key -> pattern name in the file).
from ..drawing.model_ext import HATCH_PATTERNS  # noqa: E402


def _require(ctx: HandlerContext, name: str):
    value = ctx.command.params.get(name)
    if value is None:
        raise GeometryError(f"{ctx.command.command_id} requires parameter {name!r}")
    return value


def _draft():
    _foamcad()
    try:
        import Draft  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - only without the Draft module
        raise GeometryError("the Draft module is missing from this installation") from exc
    return Draft


def _vec(value, name, FoamApp):
    if not isinstance(value, (list, tuple)) or len(value) not in (2, 3):
        raise GeometryError(f"{name} must be a point [x, y] or [x, y, z] with units")
    coords = [to_mm(item) for item in value]
    return FoamApp.Vector(coords[0], coords[1], coords[2] if len(coords) == 3 else 0.0)


def _plain_points(ctx, FoamApp, minimum, maximum=None):
    raw = _require(ctx, "points")
    if not isinstance(raw, (list, tuple)) or not raw or not isinstance(raw[0], (list, tuple)):
        raise GeometryError(f"{ctx.command.command_id}: points must be a list of [x, y] points")
    if len(raw) < minimum or (maximum is not None and len(raw) > maximum):
        wanted = f"{minimum}" if maximum == minimum else f"at least {minimum}"
        raise GeometryError(f"{ctx.command.command_id}: this kind needs {wanted} points, got {len(raw)}")
    return [_vec(item, "points", FoamApp) for item in raw]


_points = _plain_points


def _length(ctx, name, FoamApp=None):
    value = to_mm(_require(ctx, name))
    if not value > 0:
        raise GeometryError(f"{ctx.command.command_id}: {name} must be greater than zero")
    return value


def draft_preference(name, fallback):
    """The Draft preference the stock Draft tool reads (``Draft_array_Link``...), so the op's default is the
    GUI's (BUG-3359); ``fallback`` when the Draft parameters cannot be read."""
    try:
        from draftutils import params as draft_params  # noqa: PLC0415

        value = draft_params.get_param(name)
    except Exception:  # noqa: BLE001 - no Draft parameters: the shipped default
        return fallback
    return fallback if value is None else value


def path_array_outlines(doc, base, path, count, align="off", samples=24, edges=()):
    """M7 OD-7 (D-B080-1): the Path Array card's ghost: each copy's edges as point lists, placed as Draft's
    PathArray places them (its own placements_on_path), along the *edges* of the path given. Read-only."""
    import Part  # noqa: PLC0415
    from draftobjects.patharray import placements_on_path  # noqa: PLC0415

    FoamApp = _foamcad()
    shape = doc.getObject(base).Shape
    along = doc.getObject(path).Shape
    along = [along.getElement(name) for name in edges] if edges else list(along.Edges)
    wire = Part.Wire(Part.__sortEdges__(along))
    lines = []
    for placement in placements_on_path(shape.Placement.Rotation, wire, int(count), FoamApp.Vector(), align != "off",
                                        align.capitalize() if align != "off" else "Original"):
        copy = shape.copy()
        copy.Placement = placement
        lines.extend([tuple(p) for p in edge.discretize(samples)] for edge in copy.Edges)
    return lines


def array_link(params, preference=True) -> bool:
    """``link``; else, for the orthogonal and polar arrays (``preference``), the Draft "Link array" preference (on by
    default) their task panel uses (BUG-3359), and for the path and point arrays False, as their stock buttons."""
    link = params.get("link")
    if link is None:
        return bool(draft_preference("Draft_array_Link", True)) if preference else False
    if not isinstance(link, bool):
        raise GeometryError("DRAFT.MODIFY: link must be true or false")
    return link


def make_face(params):
    """``face``, else None: Draft then fills closed shapes per its "Make face" setting, as the GUI tools do
    (BUG-3361)."""
    face = params.get("face")
    if face is not None and not isinstance(face, bool):
        raise GeometryError("DRAFT.DRAW: face must be true or false")
    return face


def label_type(params, custom, target) -> str:
    """``label_type`` when given (one of Draft's label types); else custom text, the target's Label, or the
    position (BUG-3362: the GUI's remembered type, Custom at first, shows the literal word "Label")."""
    chosen = params.get("label_type")
    if chosen is None:
        return "Custom" if custom else ("Label" if target else "Position")
    if chosen not in LABEL_TYPES:
        raise GeometryError(f"DRAFT.DRAW: label_type must be one of {', '.join(LABEL_TYPES)}")
    return str(chosen)


def _objects(ctx, key="objects"):
    raw = _require(ctx, key)
    names = [raw] if isinstance(raw, str) else list(raw)
    if not names:
        raise GeometryError(f"{ctx.command.command_id}: {key} must name at least one object")
    return [_object(ctx, str(name)) for name in names]


def _layer_candidates(document) -> list:
    """The document's objects that can be Draft layers (``App::FeaturePython``, as ``Draft.make_layer`` adds them).

    BUG-1673: ``locked_layer`` runs on every pick (`drop_locked_picks`); reading ``Locked`` on each object of a
    2,000-occurrence assembly went through every App::Link's linked object, about 15 ms of each click. The
    document finds the type in C++; a stand-in document without ``findObjects`` is walked whole."""
    find = getattr(document, "findObjects", None)
    if find is not None:
        try:
            return list(find(Type="App::FeaturePython"))
        except (TypeError, RuntimeError, ReferenceError):
            pass
    return list(getattr(document, "Objects", ()) or ())


def is_locked_layer(obj):
    return getattr(obj, "Locked", False) is True and hasattr(getattr(obj, "Proxy", None), "addObject")


def locked_layer(obj):
    """The locked Draft layer ``obj`` is on, or None (PLAN-021 layer lock: ``DRAFT.LAYER`` lock / unlock).

    BUG-2604: a Draft layer keeps its children in a hidden link list (``App::PropertyLinkListHidden``), which gives
    them no InList entry, so the document's layers are searched too."""
    document = getattr(obj, "Document", None)
    for parent in list(getattr(obj, "InList", ()) or ()) + _layer_candidates(document):
        if is_locked_layer(parent) and obj in (getattr(parent, "Group", ()) or ()):
            return parent
    return None


def _flat(result):
    if result is None:
        return []
    return list(result) if isinstance(result, (list, tuple)) else [result]


def _label(ctx, obj):
    name = ctx.command.params.get("name")
    if name:
        obj.Label = str(name)


def _put_on_layer(ctx, obj):
    layer = ctx.command.params.get("layer")
    if layer and ctx.command.command_id != "DRAFT.LAYER":
        target = _object(ctx, str(layer))
        if getattr(target, "Proxy", None) is None or not hasattr(target.Proxy, "addObject"):
            raise GeometryError(f"{ctx.command.command_id}: {target.Name!r} is not a Draft layer")
        target.Proxy.addObject(target, obj)


def _finish(ctx, created, artifact, modified=(), deleted=(), **payload):
    """Recompute once, record what the operation made, changed and removed, and attach the artifact."""
    from ..facade.envelope import EntityRef, OperationArtifact  # noqa: PLC0415

    created = [o for o in created if o is not None]
    modified = [o for o in modified if o is not None]
    touched = created + modified
    if not touched:
        raise GeometryError(f"{ctx.command.command_id}: nothing was produced")
    if len(created) == 1 and not modified:
        _label(ctx, created[0])
    for obj in created:
        _put_on_layer(ctx, obj)
    _recompute(ctx, touched[-1])
    for obj in created:
        _record(ctx, obj)
    for obj in modified:
        ctx.modified.append(EntityRef("object", obj.Name))
    for name in deleted:
        ctx.deleted.append(EntityRef("object", name))
    ctx.artifacts.append(OperationArtifact(kind=artifact, payload={
        "objects": [o.Name for o in touched], "deleted": list(deleted), **payload}))


# ------------------------------------------------------------------ DRAFT.DRAW


def working_plane(ctx: HandlerContext):
    """The Draft working plane DRAFT.DRAW's ``plane`` names (PLAN-024 4-D: the Select Plane button), or None.

    XY / XZ / YZ are Draft's Top / Front / Side planes; ``Obj.FaceN`` aligns to a planar face as Select Plane does
    on a picked face. ``plane_offset`` moves it along its normal (the dialog's Offset)."""
    params = ctx.command.params
    plane, offset = params.get("plane"), params.get("plane_offset")
    if plane in (None, ""):
        if offset is not None:
            raise GeometryError("DRAFT.DRAW: plane_offset needs a plane")
        return None
    _foamcad()
    try:
        import WorkingPlane  # noqa: PLC0415 - Draft's own working plane class (works headless)
    except ImportError as exc:  # pragma: no cover - only without the Draft module
        raise GeometryError("the Draft module is missing from this installation") from exc
    wp = WorkingPlane.PlaneBase()
    distance = to_mm(offset) if offset is not None else 0.0
    name = str(plane)
    if name.upper() in PLANES:
        {"XY": wp.set_to_top, "XZ": wp.set_to_front, "YZ": wp.set_to_side}[name.upper()](distance)
        return wp
    owner, _, element = name.partition(".")
    if not element.startswith("Face"):
        raise GeometryError(f"DRAFT.DRAW: plane must be one of {', '.join(PLANES)} or a planar face 'Object.FaceN'; "
                            f"got {name!r}")
    shape = getattr(_object(ctx, owner), "Shape", None)
    try:
        face = shape.getElement(element)
    except Exception:  # noqa: BLE001 - a face number the shape does not have
        raise GeometryError(f"DRAFT.DRAW: {owner} has no {element}") from None
    if not wp.align_to_face(face, distance):
        raise GeometryError(f"DRAFT.DRAW: {name} is not planar; a working plane needs a planar face")
    return wp


def draw(ctx: HandlerContext) -> None:
    """DRAFT.DRAW: one 2D Draft object of ``kind`` from ``points`` and sizes (on ``plane`` when given)."""
    FoamApp = _foamcad()
    Draft = _draft()
    _doc(ctx)
    kind = ctx.command.params.get("kind", "line")
    if kind not in DRAW_KINDS:
        raise GeometryError(f"DRAFT.DRAW: kind must be one of {', '.join(DRAW_KINDS)}")
    wp = working_plane(ctx)
    turn = wp.get_placement().Rotation if wp is not None else FoamApp.Rotation()
    rotation = ctx.command.params.get("rotation")
    if rotation is not None:  # OD-4: the Drafting buttons' commit, drawn on the working plane they had
        turn = FoamApp.Rotation(*[float(c) for c in rotation])

    def placed(base, _rotation=None):  # every placed kind takes the working plane's rotation (identity without one)
        return FoamApp.Placement(base, turn)

    def _points(ctx, FoamApp, minimum, maximum=None):  # (u, v) on the working plane -> world when one is set
        found = _plain_points(ctx, FoamApp, minimum, maximum)
        return found if wp is None else [wp.get_global_coords(p) for p in found]

    def on_plane(pts):  # the stock line / wire tools: placement at the first point, the plane's rotation
        return {} if wp is None and rotation is None else {"placement": placed(pts[0])}

    if kind == "line":
        a, b = _points(ctx, FoamApp, 2, 2)
        if (b - a).Length < 1e-9:
            raise GeometryError("DRAFT.DRAW: a line needs two different points")
        obj = Draft.make_line(a, b) if wp is None else Draft.make_wire([a, b], placement=placed(a))
    elif kind == "wire":
        pts = _points(ctx, FoamApp, 2)
        obj = Draft.make_wire(pts, closed=bool(ctx.command.params.get("closed", False)), face=make_face(ctx.command.params),
                              **on_plane(pts))
    elif kind == "rectangle":
        origin = _points(ctx, FoamApp, 1, 1)[0]
        obj = Draft.make_rectangle(_length(ctx, "width"), _length(ctx, "height"), placement=placed(origin, FoamApp.Rotation()),
                                   face=make_face(ctx.command.params))
    elif kind == "circle":
        centre = _points(ctx, FoamApp, 1, 1)[0]
        start, end = ctx.command.params.get("start_angle"), ctx.command.params.get("end_angle")
        if (start is None) != (end is None):
            raise GeometryError("DRAFT.DRAW: an arc of a circle needs both start_angle and end_angle")
        angles = {} if start is None else {"startangle": to_deg(start) % 360, "endangle": to_deg(end) % 360}
        obj = Draft.make_circle(_length(ctx, "radius"), placement=placed(centre, FoamApp.Rotation()),
                                face=make_face(ctx.command.params), **angles)
    elif kind == "arc":
        turned = {} if wp is None and rotation is None else {"placement": placed(FoamApp.Vector())}
        obj = Draft.make_arc_3points(_points(ctx, FoamApp, 3, 3), face=make_face(ctx.command.params), **turned)
    elif kind == "polygon":
        centre = _points(ctx, FoamApp, 1, 1)[0]
        sides = int(_require(ctx, "sides"))
        if sides < 3:
            raise GeometryError("DRAFT.DRAW: a polygon needs at least 3 sides")
        obj = Draft.make_polygon(sides, radius=_length(ctx, "radius"), placement=placed(centre, FoamApp.Rotation()),
                                 face=make_face(ctx.command.params))
    elif kind == "ellipse":
        centre = _points(ctx, FoamApp, 1, 1)[0]
        major, minor = _length(ctx, "radius"), _length(ctx, "radius2")
        quarter = FoamApp.Rotation()
        if minor > major:  # the major axis along v, as the stock Ellipse tool turns it
            major, minor = minor, major
            quarter = FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 90)
        obj = Draft.make_ellipse(major, minor, placement=FoamApp.Placement(centre, turn.multiply(quarter)),
                                 face=make_face(ctx.command.params))
    elif kind == "bspline":
        pts = _points(ctx, FoamApp, 2)
        obj = Draft.make_bspline(pts, closed=bool(ctx.command.params.get("closed", False)),
                                 face=make_face(ctx.command.params), **on_plane(pts))
    elif kind == "point":
        p = _points(ctx, FoamApp, 1, 1)[0]
        obj = Draft.make_point(p.x, p.y, p.z)
    elif kind == "text":
        p = _points(ctx, FoamApp, 1, 1)[0]
        text = str(_require(ctx, "text"))
        if not text.strip():
            raise GeometryError("DRAFT.DRAW: text must not be empty")
        obj = Draft.make_text(text.split("\n"), placement=placed(p, FoamApp.Rotation()))
    elif kind == "bezier":
        pts = _points(ctx, FoamApp, 2)
        obj = Draft.make_bezcurve(pts, closed=bool(ctx.command.params.get("closed", False)),
                                  face=make_face(ctx.command.params), **on_plane(pts))
    elif kind == "label":
        # BUG-991: a leader label pointing at points[0], its text at points[1] (default: 10 mm up and right)
        pts = _points(ctx, FoamApp, 1, 2)
        spot = pts[1] if len(pts) == 2 else pts[0] + FoamApp.Vector(10, 10, 0)
        target = ctx.command.params.get("target")
        custom = ctx.command.params.get("text")
        obj = Draft.make_label(target_point=pts[0], placement=spot,
                               target_object=_object(ctx, str(target)) if target else None,
                               label_type=label_type(ctx.command.params, custom, target),
                               custom_text=str(custom).split("\n") if custom else None)
    elif kind == "shapestring":
        from .sketch_transform import resolve_font  # noqa: PLC0415

        p = _points(ctx, FoamApp, 1, 1)[0]
        text = str(_require(ctx, "text"))
        if not text.strip():
            raise GeometryError("DRAFT.DRAW: a shape string needs text")
        directory, font = resolve_font(ctx.command.params.get("font"))
        obj = Draft.make_shapestring(text, os.path.join(directory, font), _length(ctx, "height"), 0)
        obj.Placement = placed(p, FoamApp.Rotation())
    else:  # dimension
        pts = _points(ctx, FoamApp, 2, 3)
        if (pts[1] - pts[0]).Length < 1e-9:
            raise GeometryError("DRAFT.DRAW: a dimension needs two different points")
        obj = Draft.make_linear_dimension(pts[0], pts[1], pts[2] if len(pts) == 3 else None)
        if wp is not None and hasattr(obj, "Normal"):
            obj.Normal = wp.axis
    extra = {} if wp is None else {"plane": str(ctx.command.params.get("plane")),
                                   "plane_axis": [round(c, 9) for c in wp.axis]}
    _finish(ctx, [obj], "draft_draw", kind=kind, **extra)


# ------------------------------------------------------------------ DRAFT.MODIFY


def modify(ctx: HandlerContext) -> None:
    """DRAFT.MODIFY: one of `MODIFY_ACTIONS` on Draft objects (``copy`` keeps the original)."""
    FoamApp = _foamcad()
    Draft = _draft()
    _doc(ctx)
    params = ctx.command.params
    action = params.get("action", "move")
    if action not in MODIFY_ACTIONS:
        raise GeometryError(f"DRAFT.MODIFY: action must be one of {', '.join(MODIFY_ACTIONS)}")
    objects = _objects(ctx)
    copy = bool(params.get("copy", False))
    locked = [(o.Name, layer.Label) for o in objects for layer in [locked_layer(o)] if layer is not None]
    if locked and not copy:  # PLAN-021 layer lock: a copy leaves the original alone
        raise GeometryError("DRAFT.MODIFY: %s on locked layer %s; unlock the layer first (Layer Manager)"
                            % (locked[0][0], locked[0][1]))
    doc = _doc(ctx)
    before = {o.Name for o in doc.Objects}
    centre = _vec(params["center"], "center", FoamApp) if params.get("center") is not None else FoamApp.Vector()
    if action == "move":
        delta = _vec(_require(ctx, "delta"), "delta", FoamApp)
        if delta.Length < 1e-9:
            raise GeometryError("DRAFT.MODIFY: the move distance must not be zero")
        out = _flat(Draft.move(objects, delta, copy=copy))
    elif action == "rotate":
        angle = to_deg(_require(ctx, "angle"))
        if abs(angle) < 1e-9:
            raise GeometryError("DRAFT.MODIFY: the rotation angle must not be zero")
        out = _flat(Draft.rotate(objects, angle, centre, copy=copy))
    elif action == "scale":
        factor = float(to_scalar(_require(ctx, "factor"), bare_ok=True))
        if not factor > 0:
            raise GeometryError("DRAFT.MODIFY: the scale factor must be greater than zero")
        out = _flat(Draft.scale(objects, FoamApp.Vector(factor, factor, factor), centre, copy=copy))
    elif action == "offset":
        if len(objects) != 1:
            raise GeometryError("DRAFT.MODIFY: offset takes one object at a time")
        distance = to_mm(_require(ctx, "distance"))
        if abs(distance) < 1e-9:
            raise GeometryError("DRAFT.MODIFY: the offset distance must not be zero")
        kind = Draft.get_type(objects[0])
        if kind in ("BSpline", "BezCurve"):  # F-8-6: Draft wants every point of a spline moved, not a distance
            raise GeometryError(f"DRAFT.MODIFY: {objects[0].Name} is a spline; Offset works on lines, wires, circles, "
                                "arcs and ellipses")
        edge = objects[0].Shape.Edges[0] if getattr(objects[0], "Shape", None) and objects[0].Shape.Edges else None
        if edge is None:
            raise GeometryError("DRAFT.MODIFY: offset needs a curve object")
        tangent = edge.tangentAt(edge.FirstParameter)
        left = FoamApp.Vector(0, 0, 1).cross(tangent)
        if left.Length < 1e-9:
            raise GeometryError("DRAFT.MODIFY: offset works on curves drawn in the XY plane")
        left.normalize()
        if kind == "Circle":  # F-8-6: Draft takes the new radius of a circle or arc; a positive distance is outwards
            radius = objects[0].Radius.Value + distance
            if radius < 1e-7:
                _nothing_left(objects[0], distance)
            out = _flat(Draft.offset(objects[0], radius, copy=copy))
        elif kind == "Ellipse" and not copy:  # Draft leaves an ellipse as it is and says nothing
            ellipse = objects[0]
            radii = ellipse.MajorRadius.Value - distance, ellipse.MinorRadius.Value - distance  # left is inwards
            if min(radii) < 1e-7:
                _nothing_left(ellipse, distance)
            ellipse.MajorRadius, ellipse.MinorRadius = radii
            out = [ellipse]
        else:
            out = _flat(Draft.offset(objects[0], left * distance, copy=copy))
    elif action == "mirror":
        line = _require(ctx, "mirror_line")
        if not isinstance(line, (list, tuple)) or len(line) != 2:
            raise GeometryError("DRAFT.MODIFY: mirror_line must be two points [[x, y], [x, y]]")
        p1, p2 = _vec(line[0], "mirror_line", FoamApp), _vec(line[1], "mirror_line", FoamApp)
        if (p2 - p1).Length < 1e-9:
            raise GeometryError("DRAFT.MODIFY: the two mirror_line points must differ")
        out = _flat(Draft.mirror(objects, p1, p2))
    elif action == "clone":
        out = [Draft.make_clone(obj) for obj in objects]
    elif action == "array_ortho":
        if len(objects) != 1:
            raise GeometryError("DRAFT.MODIFY: an array takes one object")
        step = _vec(_require(ctx, "delta"), "delta", FoamApp)
        row = _vec(params["row_delta"], "row_delta", FoamApp) if params.get("row_delta") is not None \
            else FoamApp.Vector(0, step.Length, 0)
        columns, rows = int(params.get("count", 2)), int(params.get("rows", 1))
        levels = int(params.get("z_count", 1))
        if columns < 1 or rows < 1 or levels < 1:
            raise GeometryError("DRAFT.MODIFY: count, rows and z_count must be at least 1")
        rise = _vec(params["z_delta"], "z_delta", FoamApp) if params.get("z_delta") is not None \
            else FoamApp.Vector(0, 0, 10)
        out = [Draft.make_ortho_array(objects[0], step, row, rise, columns, rows, levels,
                                        use_link=array_link(params))]
        if params.get("fuse") is not None:  # OD-4: the Ortho Array panel's Fuse
            out[0].Fuse = bool(params["fuse"])
    elif action == "array_polar":
        if len(objects) != 1:
            raise GeometryError("DRAFT.MODIFY: an array takes one object")
        count = int(_require(ctx, "count"))
        if count < 2:
            raise GeometryError("DRAFT.MODIFY: a polar array needs a count of at least 2")
        sweep = to_deg(params["angle"]) if params.get("angle") is not None else 360.0
        out = [Draft.make_polar_array(objects[0], count, sweep, centre, use_link=array_link(params))]
    elif action == "fillet":
        if len(objects) != 2:
            raise GeometryError("DRAFT.MODIFY: a fillet needs exactly two curve objects that meet at a corner")
        radius, chamfer = _length(ctx, "radius"), bool(params.get("chamfer", False))
        if not fillet_edges(objects, radius, chamfer):
            # BUG-2941: Draft makes nothing (and says nothing) where the arc does not fit: refuse with the reason
            raise GeometryError(f"DRAFT.MODIFY: a {'chamfer' if chamfer else 'fillet'} of {radius:g} mm does not fit "
                                f"between {objects[0].Name} and {objects[1].Name}: the lines must meet at a corner "
                                f"and each be long enough for it; use a smaller radius")
        delete = bool(params.get("delete", False))
        more = [obj.Label for obj in objects if len(obj.Shape.Edges) > 1]
        if delete and more:  # BUG-4682: only the first edge goes into the fillet; the rest would be lost with it
            raise GeometryError(f"DRAFT.MODIFY: {more[0]} has more edges than the one being rounded, and replacing it "
                                "would remove them; explode it into lines first, or keep the originals "
                                "(Delete original objects off)")
        out = _flat(Draft.make_fillet(objects, radius, chamfer, delete))
        if not out:
            raise GeometryError("DRAFT.MODIFY: the fillet could not be built; nothing was changed")
    elif action == "join":
        if len(objects) < 2:
            raise GeometryError("DRAFT.MODIFY: join needs at least two wires or lines that touch end to end")
        joined = Draft.join_wires(list(objects))
        if len(joined or objects) == len(objects):  # F-8-9
            raise GeometryError("DRAFT.MODIFY: the lines do not touch; nothing was joined")
        out = _flat(joined)
    elif action in ("array_path", "array_point"):
        if len(objects) != 1:
            raise GeometryError("DRAFT.MODIFY: an array takes one object")
        if action == "array_path":
            path = _object(ctx, str(_require(ctx, "path")))
            if not getattr(getattr(path, "Shape", None), "Edges", None):
                raise GeometryError(f"DRAFT.MODIFY: path {path.Name} has no edges to follow")
            count = int(params.get("count", 4))  # BUG-3360: 4 copies, as the Path array button
            if count < 2:
                raise GeometryError("DRAFT.MODIFY: a path array needs a count of at least 2")
            align = str(params.get("align") or "off").lower()
            if align not in PATH_ALIGN_MODES:
                raise GeometryError(f"DRAFT.MODIFY: align must be one of {', '.join(PATH_ALIGN_MODES)}")
            edges = [str(name) for name in params.get("path_edges") or ()]
            for name in edges:
                if not (name.startswith("Edge") and name[4:].isdigit()
                        and 1 <= int(name[4:]) <= len(path.Shape.Edges)):
                    raise GeometryError(f"DRAFT.MODIFY: path {path.Name} has no edge {name}")
            out = [Draft.make_path_array(objects[0], path, count, subelements=edges, align=align != "off",
                                         align_mode=align.capitalize() if align != "off" else "Original",
                                         use_link=array_link(params, preference=False))]
        else:
            points = _object(ctx, str(_require(ctx, "point_object")))
            if not getattr(getattr(points, "Shape", None), "Vertexes", None):
                raise GeometryError(f"DRAFT.MODIFY: {points.Name} has no points to place copies on")
            out = [Draft.make_point_array(objects[0], points, use_link=array_link(params, preference=False))]
    elif action == "trim_extend":
        out = [_trim_extend(ctx, objects, FoamApp)]
    elif action == "stretch":
        out = _stretch(ctx, objects, FoamApp)
    elif action == "split":
        out = _split(ctx, objects, FoamApp, Draft)
    else:  # upgrade / downgrade
        result = (Draft.upgrade if action == "upgrade" else Draft.downgrade)(objects, delete=bool(params.get("delete", True)))  # BUG-2939: as the Draft buttons
        out = _flat(result[0] if isinstance(result, tuple) else result)
    if not out:  # an in-place edit returns nothing: the targets are what changed
        out = objects
    names = {o.Name for o in doc.Objects}
    _finish(ctx, [o for o in out if o.Name not in before], "draft_modify",
            modified=[o for o in out if o.Name in before], deleted=sorted(before - names), action=action)


def _nothing_left(obj, distance):
    raise GeometryError(f"DRAFT.MODIFY: an offset of {distance:g} mm leaves nothing of {obj.Name}")


def _wire(obj, action):
    if getattr(getattr(obj, "Proxy", None), "Type", "") != "Wire" or not hasattr(obj, "Points"):
        raise GeometryError(f"DRAFT.MODIFY: {action} works on a Draft line or wire; {obj.Name} is "
                            f"{getattr(getattr(obj, 'Proxy', None), 'Type', obj.TypeId)}")
    if len(obj.Points) < 2:
        raise GeometryError(f"DRAFT.MODIFY: {obj.Name} has fewer than two points")
    return obj


def _trim_extend(ctx, objects, FoamApp):
    """Move one end of a line or open wire along its end segment: to the nearest crossing with ``boundary``
    (extending or trimming), or by ``distance`` (negative shortens)."""
    params = ctx.command.params
    if len(objects) != 1:
        raise GeometryError("DRAFT.MODIFY: trim_extend takes one line or wire")
    obj = _wire(objects[0], "trim_extend")
    if obj.Closed:
        raise GeometryError(f"DRAFT.MODIFY: {obj.Name} is closed; it has no end to trim or extend")
    end = str(params.get("end", "end")).lower()
    if end not in WIRE_ENDS:
        raise GeometryError(f"DRAFT.MODIFY: end must be one of {', '.join(WIRE_ENDS)}")
    if (params.get("boundary") is None) == (params.get("distance") is None):
        raise GeometryError("DRAFT.MODIFY: trim_extend takes a boundary object or a distance (one of them)")
    place = obj.Placement
    pts = [place.multVec(p) for p in obj.Points]
    if end == "start":
        pts.reverse()
    tip, base = pts[-1], pts[-2]
    direction = tip - base
    if direction.Length < 1e-9:
        raise GeometryError(f"DRAFT.MODIFY: the {end} segment of {obj.Name} has no length")
    direction.normalize()
    if params.get("distance") is not None:
        distance = to_mm(params["distance"])
        if abs(distance) < 1e-9:
            raise GeometryError("DRAFT.MODIFY: the trim/extend distance must not be zero")
        if distance < 0 and -distance >= (tip - base).Length - 1e-9:
            raise GeometryError(f"DRAFT.MODIFY: shortening by {-distance:g} mm removes the whole {end} segment")
        new = tip + direction * distance
    else:
        boundary = _object(ctx, str(params["boundary"]))
        if boundary.Name == obj.Name or not getattr(getattr(boundary, "Shape", None), "Edges", None):
            raise GeometryError("DRAFT.MODIFY: boundary must be another object with edges")
        hits = end_crossings(base, tip, boundary.Shape)
        ahead = [h for h in hits if (h - base).dot(direction) > 1e-6]
        if not ahead:
            raise GeometryError(f"DRAFT.MODIFY: the {end} segment of {obj.Name}, carried on, never meets "
                                f"{boundary.Name}")
        new = min(ahead, key=lambda h: (h - tip).Length)
    pts[-1] = new
    if end == "start":
        pts.reverse()
    inverse = place.inverse()
    obj.Points = [inverse.multVec(p) for p in pts]
    return obj


def fillet_edges(objects, radius, chamfer):
    """The edges ``Draft.make_fillet(objects, radius, chamfer)`` builds (the same `DraftGeomUtils.fillet` on each
    object's first edge), for the Fillet card's ghost (PLAN-021 A3-24); [] where it would refuse."""
    import contextlib  # noqa: PLC0415
    import io  # noqa: PLC0415

    import DraftGeomUtils  # noqa: PLC0415

    # BUG-2943: Draft prints "Error: radius value ... is too high" to the console where the arc does not fit; the
    # callers refuse that case with their own reason, so the print is kept off the console.
    with contextlib.redirect_stdout(io.StringIO()):
        edges = DraftGeomUtils.fillet([obj.Shape.Edges[0] for obj in objects], radius, chamfer)
    return list(edges) if len(edges) >= 3 else []


def end_crossings(base, tip, shape):
    """Where the line ``base`` -> ``tip`` (vectors), carried on past ``tip``, meets the edges of ``shape``: the
    points trim_extend chooses from, and what quick Trim/Extend (PLAN-021 A3-23) searches the view with."""
    import Part  # noqa: PLC0415

    direction = tip - base
    direction.normalize()
    reach = max(shape.BoundBox.DiagonalLength, (tip - base).Length) * 4 + 1000.0
    ray = Part.makeLine(base, base + direction * reach)
    if ray.distToShape(shape)[0] > 1e-6:
        return []
    hits = []
    for edge in shape.Edges:
        gap, pairs, _info = ray.distToShape(edge)
        if gap < 1e-6:
            hits += [p for p, _q in pairs]
    return hits


def _stretch(ctx, objects, FoamApp):
    """Move by ``delta`` the points of each wire that lie inside ``region`` (a box [[x, y], [x, y]] in the XY
    plane) and, where ``picked`` gives points, at one of those; an object wholly inside moves whole. A shape without
    points only partly inside is refused."""
    params = ctx.command.params
    region = _require(ctx, "region")
    if not isinstance(region, (list, tuple)) or len(region) != 2:
        raise GeometryError("DRAFT.MODIFY: region must be two corners [[x, y], [x, y]]")
    a, b = _vec(region[0], "region", FoamApp), _vec(region[1], "region", FoamApp)
    lo_x, hi_x, lo_y, hi_y = min(a.x, b.x), max(a.x, b.x), min(a.y, b.y), max(a.y, b.y)
    if hi_x - lo_x < 1e-9 or hi_y - lo_y < 1e-9:
        raise GeometryError("DRAFT.MODIFY: the stretch region has no area")
    delta = _vec(_require(ctx, "delta"), "delta", FoamApp)
    if delta.Length < 1e-9:
        raise GeometryError("DRAFT.MODIFY: the stretch distance must not be zero")

    picked = [_vec(p, "picked", FoamApp) for p in params.get("picked") or ()]

    def inside(p):
        return (lo_x - 1e-9 <= p.x <= hi_x + 1e-9 and lo_y - 1e-9 <= p.y <= hi_y + 1e-9
                and (not picked or any((p - q).Length < 1e-6 for q in picked)))  # BUG-4746: the box ignores height

    changed = []
    for obj in objects:
        shape = getattr(obj, "Shape", None)
        corners = [v.Point for v in shape.Vertexes] if shape is not None else []
        some = corners and any(inside(p) for p in corners)
        if corners and all(inside(p) for p in corners):
            placement = obj.Placement
            placement.Base = placement.Base + delta
            obj.Placement = placement
            changed.append(obj)
            continue
        if not some:
            continue
        if not hasattr(obj, "Points"):
            raise GeometryError(f"DRAFT.MODIFY: {obj.Name} is only partly inside the region and has no points "
                                "to stretch; downgrade it to a wire first")
        place = obj.Placement
        inverse = place.inverse()
        obj.Points = [inverse.multVec(place.multVec(p) + delta) if inside(place.multVec(p)) else p
                      for p in obj.Points]
        changed.append(obj)
    if not changed:
        raise GeometryError("DRAFT.MODIFY: no point of those objects is inside the stretch region")
    return changed


def _split(ctx, objects, FoamApp, Draft):
    """Split a line or wire at the point of it nearest ``at``: an open one becomes two wires there. A closed one
    opens there: as the stock Draft split does, the piece from the previous corner to the point becomes its own
    wire (a Draft wire whose ends meet closes itself). The stock Draft.split refuses open wires (BUG-991)."""
    if len(objects) != 1:
        raise GeometryError("DRAFT.MODIFY: split takes one line or wire")
    obj = _wire(objects[0], "split")
    at = _vec(_require(ctx, "at"), "at", FoamApp)
    place = obj.Placement
    pts = [place.multVec(p) for p in obj.Points]
    segments = list(zip(pts, pts[1:] + ([pts[0]] if obj.Closed else [])))
    best = None
    for index, (p, q) in enumerate(segments):
        span = q - p
        s = 0.0 if span.Length < 1e-12 else max(0.0, min(1.0, (at - p).dot(span) / span.dot(span)))
        foot = p + span * s
        if best is None or (foot - at).Length < best[0]:
            best = ((foot - at).Length, index, foot)
    _gap, index, foot = best
    on_vertex = [i for i, p in enumerate(pts) if (p - foot).Length < 1e-7]
    inverse = place.inverse()
    if obj.Closed:
        if on_vertex:
            start = on_vertex[0]
            ring, piece = pts[start:] + pts[:start], [pts[start - 1], pts[start]]
        else:
            ring, piece = [foot] + pts[index + 1:] + pts[:index + 1], [pts[index], foot]
        obj.Closed = False
        if hasattr(obj, "MakeFace"):
            obj.MakeFace = False
        obj.Points = [inverse.multVec(p) for p in ring]
        return [obj, Draft.make_wire(piece, closed=False, face=False)]
    if on_vertex and on_vertex[0] in (0, len(pts) - 1):
        raise GeometryError(f"DRAFT.MODIFY: that point is an end of {obj.Name}; nothing to split")
    if on_vertex:
        first, second = pts[:on_vertex[0] + 1], pts[on_vertex[0]:]
    else:
        first, second = pts[:index + 1] + [foot], [foot] + pts[index + 1:]
    obj.Points = [inverse.multVec(p) for p in first]
    other = Draft.make_wire(second, closed=False, face=False)
    return [obj, other]


# ------------------------------------------------------------------ DRAFT.SKETCH.BRIDGE


def _carry_draft_intent(sketch, polygons, dimensions, circles=(), rectangles=()):
    """BUG-992: what Draft.make_sketch drops. A regular polygon's sides are held Equal, and each Draft linear
    dimension whose two ends land on sketch points becomes a driving sketch dimension (Distance, or DistanceX /
    DistanceY when it measures along an axis). A Draft Circle keeps its Radius and a Draft Rectangle its two side
    lengths as driving dimensions, after the Draft dimensions (a size a dimension already fixes is not repeated).
    One that would over-constrain the sketch is left out (skipped)."""
    import Sketcher  # noqa: PLC0415

    from .sketch_edit import sketch_status  # noqa: PLC0415

    sketch.recompute()
    place = sketch.getGlobalPlacement()
    ends = []
    for index, geometry in enumerate(sketch.Geometry):
        kind = type(geometry).__name__
        for pos in ((1, 2) if kind in ("LineSegment", "ArcOfCircle", "ArcOfEllipse", "BSplineCurve") else ()):
            ends.append((index, pos, place.multVec(sketch.getPoint(index, pos))))

    def point_at(p):
        best = min(ends, key=lambda e: (e[2] - p).Length) if ends else None
        return best if best is not None and (best[2] - p).Length < 1e-6 else None

    def attempt(constraint):
        number = sketch.addConstraint(constraint)
        sketch.recompute()
        if sketch_status(sketch)["state"] == "over":
            sketch.delConstraint(number)
            sketch.recompute()
            return False
        return True

    equal = 0
    for polygon in polygons:
        corners = [v.Point for v in polygon.Shape.Vertexes]
        sides = [i for i, g in enumerate(sketch.Geometry) if type(g).__name__ == "LineSegment"
                 and all(any((place.multVec(sketch.getPoint(i, pos)) - c).Length < 1e-6 for c in corners)
                         for pos in (1, 2))]
        for side in sides[1:]:
            equal += attempt(Sketcher.Constraint("Equal", sides[0], side))
    made = skipped = 0
    for dimension in dimensions:
        a, b = point_at(dimension.Start), point_at(dimension.End)
        value = float(getattr(dimension, "Distance", 0.0) or 0.0)
        if a is None or b is None or a[:2] == b[:2] or value <= 1e-9:
            skipped += 1
            continue
        local_a, local_b = sketch.getPoint(a[0], a[1]), sketch.getPoint(b[0], b[1])
        gap = local_b - local_a
        if abs(value - gap.Length) < 1e-6:
            constraint = Sketcher.Constraint("Distance", a[0], a[1], b[0], b[1], gap.Length)
        elif abs(value - abs(gap.x)) < 1e-6:
            constraint = Sketcher.Constraint("DistanceX", a[0], a[1], b[0], b[1], gap.x)
        elif abs(value - abs(gap.y)) < 1e-6:
            constraint = Sketcher.Constraint("DistanceY", a[0], a[1], b[0], b[1], gap.y)
        else:
            skipped += 1
            continue
        if attempt(constraint):
            made += 1
        else:
            skipped += 1
    radii = 0
    for circle in circles:
        curve = circle.Shape.Edges[0].Curve
        for index, geometry in enumerate(sketch.Geometry):
            if (type(geometry).__name__ in ("Circle", "ArcOfCircle")
                    and abs(geometry.Radius - curve.Radius) < 1e-6
                    and (place.multVec(geometry.Center) - curve.Center).Length < 1e-6):
                radii += attempt(Sketcher.Constraint("Radius", index, geometry.Radius))
                break
    sizes = 0
    for rectangle in rectangles:
        corners = [v.Point for v in rectangle.Shape.Vertexes]
        sides = [i for i, g in enumerate(sketch.Geometry) if type(g).__name__ == "LineSegment"
                 and all(any((place.multVec(sketch.getPoint(i, pos)) - c).Length < 1e-6 for c in corners)
                         for pos in (1, 2))]
        done = set()
        for i in sides:  # one horizontal and one vertical side fix the size; a tilted rectangle gets its lengths
            gap = sketch.getPoint(i, 2) - sketch.getPoint(i, 1)
            if abs(gap.y) < 1e-9:
                kind, value = "DistanceX", gap.x
            elif abs(gap.x) < 1e-9:
                kind, value = "DistanceY", gap.y
            else:
                kind, value = "Distance", gap.Length
            if kind in done:
                continue
            done.add(kind)
            sizes += attempt(Sketcher.Constraint(kind, i, 1, i, 2, value))
    return {"equal": equal, "dimensions": made, "skipped": skipped, "radii": radii, "sizes": sizes}


def bridge(ctx: HandlerContext) -> None:
    """DRAFT.SKETCH.BRIDGE: Draft objects -> one sketch (``to_sketch``), or a sketch -> Draft objects (``to_draft``)."""
    _foamcad()
    Draft = _draft()
    doc = _doc(ctx)
    params = ctx.command.params
    direction = params.get("direction", "to_sketch")
    if direction not in BRIDGE_DIRECTIONS:
        raise GeometryError(f"DRAFT.SKETCH.BRIDGE: direction must be one of {', '.join(BRIDGE_DIRECTIONS)}")
    objects = _objects(ctx)
    from ..facade.envelope import EntityRef  # noqa: PLC0415

    if direction == "to_sketch":
        dimensions = [o for o in objects if getattr(getattr(o, "Proxy", None), "Type", "") == "LinearDimension"]
        objects = [o for o in objects if o not in dimensions]
        bad = [o.Name for o in objects if o.isDerivedFrom("Sketcher::SketchObject") or not hasattr(o, "Shape")]
        if bad:
            raise GeometryError("DRAFT.SKETCH.BRIDGE: to_sketch takes Draft/Part curve objects, not " + ", ".join(bad)
                                + "; use direction 'to_draft' for a sketch")
        if not objects:
            raise GeometryError("DRAFT.SKETCH.BRIDGE: select the curves too, not only their dimensions")
        doc.recompute()
        auto = bool(params.get("autoconstraints", True))
        polygons = [o for o in objects if getattr(getattr(o, "Proxy", None), "Type", "") == "Polygon"]
        circles = [o for o in objects if getattr(getattr(o, "Proxy", None), "Type", "") == "Circle"]
        rectangles = [o for o in objects if getattr(getattr(o, "Proxy", None), "Type", "") == "Rectangle"]
        sketch = Draft.make_sketch(objects, autoconstraints=auto,
                                   delete=bool(params.get("delete", False)), name=str(params.get("name") or "Sketch"))
        if sketch is None or not sketch.GeometryCount:
            raise GeometryError("DRAFT.SKETCH.BRIDGE: those objects hold no 2D curves to put in a sketch")
        carried = _carry_draft_intent(sketch, polygons, dimensions, circles, rectangles) if auto else {
            "equal": 0, "dimensions": 0, "skipped": len(dimensions), "radii": 0, "sizes": 0}
        _finish(ctx, [sketch], "draft_bridge", direction=direction, geometry=sketch.GeometryCount,
                constraints=sketch.ConstraintCount, **carried)
        return
    sketches = [o for o in objects if o.isDerivedFrom("Sketcher::SketchObject")]
    if len(sketches) != len(objects):
        raise GeometryError("DRAFT.SKETCH.BRIDGE: to_draft takes sketches only; select the sketch, not its features")
    doc.recompute()
    made = []
    for sketch in sketches:
        if not sketch.GeometryCount:
            raise GeometryError(f"DRAFT.SKETCH.BRIDGE: sketch {sketch.Name!r} is empty")
        made += _flat(Draft.draftify(sketch, delete=bool(params.get("delete", False))))
    if not made:
        raise GeometryError("DRAFT.SKETCH.BRIDGE: the sketch produced no Draft objects")
    _recompute(ctx, made[-1])
    for obj in made:
        _record(ctx, obj)
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415

    ctx.artifacts.append(OperationArtifact(kind="draft_bridge", payload={
        "direction": direction, "objects": [o.Name for o in made]}))


# ------------------------------------------------------------------ DRAFT.LAYER


def _layer_styles(params) -> dict:
    """The Layer Manager row's style values given in *params*, checked: {view property: value}."""
    def colour(key):
        value = params[key]
        if len(value) != 3 or any(not 0 <= float(c) <= 1 for c in value):
            raise GeometryError(f"DRAFT.LAYER: {key} must be [r, g, b] with each between 0 and 1")
        return tuple(float(c) for c in value)

    out = {}
    for key, prop in (("line_color", "LineColor"), ("shape_color", "ShapeColor"),
                      ("line_print_color", "LinePrintColor")):
        if params.get(key) is not None:
            out[prop] = colour(key)
    if params.get("line_width") is not None:
        width = float(to_scalar(params["line_width"], bare_ok=True))
        if not width > 0:
            raise GeometryError("DRAFT.LAYER: line_width must be greater than zero")
        out["LineWidth"] = width
    if params.get("draw_style") is not None:
        style = str(params["draw_style"])
        match = next((s for s in LAYER_DRAW_STYLES if s.lower() == style.lower()), None)
        if match is None:
            raise GeometryError(f"DRAFT.LAYER: draw_style must be one of {', '.join(LAYER_DRAW_STYLES)}")
        out["DrawStyle"] = match
    if params.get("transparency") is not None:
        value = params["transparency"]
        if isinstance(value, bool) or not float(value).is_integer() or not 0 <= int(value) <= 100:
            raise GeometryError("DRAFT.LAYER: transparency must be a whole percent from 0 to 100")
        out["Transparency"] = int(value)
    styled = [key for key in LAYER_STYLE_KEYS if params.get(key) is not None]
    if styled and not getattr(_foamcad(), "GuiUp", False):
        # BUG-2913: Draft keeps a layer's colours and width on its view provider only, which exists only in
        # a GUI session; headless they were accepted and lost without a word (CAD.DISPLAY.SET refuses too).
        raise GeometryError(
            f"DRAFT.LAYER: {', '.join(styled)} {'is a display property' if len(styled) == 1 else 'are display properties'}"
            " of the layer and exist only in a FoamCAD GUI session (session_attach); create the layer "
            "without them here, or style it in the GUI")
    return out


def _apply_layer(layer_obj, styles, params) -> None:
    """Write the Layer Manager row values (styles, visibility) to *layer_obj*, as its OK does."""
    vobj = getattr(layer_obj, "ViewObject", None)
    for prop, value in styles.items():
        if vobj is not None and hasattr(vobj, prop):
            setattr(vobj, prop, value)
    if params.get("visible") is not None:
        layer_obj.Visibility = bool(params["visible"])
        if vobj is not None:
            vobj.Visibility = bool(params["visible"])


def layer(ctx: HandlerContext) -> None:
    """DRAFT.LAYER: create a layer, add ``objects`` to the layer ``layer``, lock / unlock it, or ``set`` its Layer
    Manager row (name, visibility, colours, line width, draw style, transparency, print colour)."""
    Draft = _draft()
    _doc(ctx)
    params = ctx.command.params
    action = params.get("action", "create")
    if action not in LAYER_ACTIONS:
        raise GeometryError(f"DRAFT.LAYER: action must be one of {', '.join(LAYER_ACTIONS)}")
    if action == "create":
        styles = _layer_styles(params)
        made = Draft.make_layer(str(params.get("name") or "Layer"),
                                line_color=styles.get("LineColor", (0.0, 0.0, 0.0)),
                                shape_color=styles.get("ShapeColor", (0.8, 0.8, 0.8)),
                                line_width=styles.get("LineWidth", 2.0),
                                draw_style=styles.get("DrawStyle", "Solid"),
                                transparency=styles.get("Transparency", 0))
        _apply_layer(made, {k: v for k, v in styles.items() if k == "LinePrintColor"}, params)
        _finish(ctx, [made], "draft_layer", action=action)
        return
    target = _object(ctx, str(_require(ctx, "layer")))
    if getattr(target, "Proxy", None) is None or not hasattr(target.Proxy, "addObject"):
        raise GeometryError(f"DRAFT.LAYER: {target.Name!r} is not a Draft layer")
    if action == "set":
        styles = _layer_styles(params)
        name = params.get("name")
        if name is None and not styles and params.get("visible") is None:
            raise GeometryError("DRAFT.LAYER: set changes nothing; give name, visible or a style key")
        if name is not None:
            if not str(name).strip():
                raise GeometryError("DRAFT.LAYER: name must not be empty")
            target.Label = str(name)
        _apply_layer(target, styles, params)
        _finish(ctx, [], "draft_layer", modified=[target], action=action)
        return
    if action in ("lock", "unlock"):  # PLAN-021: a locked layer's objects cannot be picked or modified
        if "Locked" not in target.PropertiesList:
            target.addProperty("App::PropertyBool", "Locked", "Layer",
                               "Objects on a locked layer cannot be picked or modified")
        target.Locked = action == "lock"
        _finish(ctx, [], "draft_layer", modified=[target], action=action)
        return
    objects = _objects(ctx)
    for obj in objects:
        target.Proxy.addObject(target, obj)
    _finish(ctx, [], "draft_layer", modified=[target], action=action, added=[o.Name for o in objects])


# ------------------------------------------------------------------ DRAFT.HATCH


def _pattern_file():
    FoamApp = _foamcad()
    for root in (os.path.join(FoamApp.getResourceDir(), "Mod", "TechDraw", "PAT"),
                 os.path.join(FoamApp.getHomePath(), "src", "Mod", "TechDraw", "PAT")):
        path = os.path.join(root, "FCPAT.pat")
        if os.path.isfile(path):
            return path
    raise GeometryError("DRAFT.HATCH: the stock pattern file FCPAT.pat is missing from this installation")


def hatch(ctx: HandlerContext) -> None:
    """DRAFT.HATCH: hatch a closed Draft object (or a face-bearing shape) with a stock pattern."""
    FoamApp = _foamcad()
    Draft = _draft()
    _doc(ctx)
    params = ctx.command.params
    pattern = params.get("pattern", "diagonal")
    if pattern not in HATCH_PATTERNS:
        raise GeometryError(f"DRAFT.HATCH: pattern must be one of {', '.join(HATCH_PATTERNS)}")
    base = _object(ctx, str(_require(ctx, "object")))
    if not getattr(getattr(base, "Shape", None), "Faces", None):
        raise GeometryError(f"DRAFT.HATCH: {base.Name!r} has no face to hatch; hatch a closed shape "
                            "(a rectangle, circle, polygon or closed wire made with Make Face on)")
    scale = float(to_scalar(params["scale"], bare_ok=True)) if params.get("scale") is not None else 1.0
    if not scale > 0:
        raise GeometryError("DRAFT.HATCH: scale must be greater than zero")
    rotation = to_deg(params["rotation"]) if params.get("rotation") is not None else 0.0
    made = Draft.make_hatch(base, _pattern_file(), HATCH_PATTERNS[pattern], scale, rotation)
    if made is None:
        raise GeometryError("DRAFT.HATCH: Draft could not apply that pattern")
    _finish(ctx, [made], "draft_hatch", pattern=pattern)


def _on_own_document(handler):
    """*handler* run with the command's document active. Draft's make_* functions write to the active document:
    with another one active a DRAW landed there (reported committed) and a fillet failed on the active document
    the dispatcher parks as None (W1-B2, probe draft_inactive_doc_probe). The previous active document is given
    back; a parked one the dispatcher gives back itself."""

    def run(ctx):
        app = _foamcad()
        doc, before = ctx.document, getattr(app, "ActiveDocument", None)
        if doc is None or before is doc:
            return handler(ctx)
        app.setActiveDocument(doc.Name)
        try:
            return handler(ctx)
        finally:
            if before is not None:
                try:
                    app.setActiveDocument(before.Name)
                except Exception:  # noqa: BLE001 - closed meanwhile: nothing to give back
                    pass

    run.__name__, run.__doc__ = handler.__name__, handler.__doc__
    return run


DRAFT_HANDLERS = {
    "DRAFT.DRAW": _on_own_document(draw),
    "DRAFT.MODIFY": _on_own_document(modify),
    "DRAFT.SKETCH.BRIDGE": _on_own_document(bridge),
    "DRAFT.LAYER": _on_own_document(layer),
    "DRAFT.HATCH": _on_own_document(hatch),
}
