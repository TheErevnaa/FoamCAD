# SPDX-License-Identifier: LGPL-2.1-or-later
"""Minimum solid edits for Pad and Pocket (plan II.4 FT-1, CR-01 item 7).

What PartDesign's Pad and Pocket cannot express on their own, resolved here so
the options stay facade parameters (`CAD.PAD`, `CAD.POCKET`) and every
resolution is either live in the Body or reported in the result:

- **Up to vertex** -- a datum plane in the Body, parallel to the profile and
  attached to the picked vertex, used as the feature's Up To Face limit. It
  follows the vertex: FoamCAD renames the vertex when its owner regenerates,
  so the plane remembers which vertex it was and `sync_derived` re-attaches
  it after a recompute (BUG-523). A vertex outside the Body cannot be
  referenced by a Body feature; the plane's distance is then fixed at build
  time and a warning says so.
- **Up to body** -- the distance from the profile to the nearest surface of the
  target solid along the feature direction, set as the feature's Length. The
  feature remembers the target and `sync_derived` re-measures it when the
  target or the profile moves or changes (BUG-524). A target that is not
  struck by the profile is refused.
- **Thin feature** and **start from offset** -- a derived sketch in the Body
  attached to the source sketch: the wall of `thin_thickness` built from the
  profile (inside, outside, or centred on it) and/or the profile moved
  `start_offset` along its normal. The derived sketch keeps a signature of the
  source and `sync_derived` rebuilds it when the source changes (BUG-524).
- **Feature scope** -- a pocket cuts the listed bodies (or `all`): the pocket
  is built once in a tool Body and a PartDesign Boolean Cut is added to each
  target Body.

Nothing here silently degrades: an option that cannot be honoured raises a
`GeometryError` that names what to change.
"""

from __future__ import annotations

import math

from ..facade.envelope import EntityRef
from .handlers import GeometryError, HandlerContext, _doc, _object, _record, _recompute, input_error
from .units import to_mm

_THIN_SIDES = ("inside", "outside", "both")
_JOIN = 2  # intersection: a thin wall keeps the profile's sharp corners
_TOL = 1e-6


def _foamcad():
    import FoamApp  # noqa: PLC0415

    return FoamApp


def _tag(obj, name: str, value) -> None:
    """A hidden string property recording how a derived object was made (read by `sync_derived`)."""
    if name not in obj.PropertiesList:
        obj.addProperty("App::PropertyString", name, "FoamCAD", "How FoamCAD derived this object")
        obj.setEditorMode(name, 2)
    setattr(obj, name, str(value))


def _global_placement(obj):
    try:
        return obj.getGlobalPlacement()
    except Exception:  # noqa: BLE001 - objects with no group chain
        return obj.Placement


def travel(profile, kind: str, reversed_: bool):
    """(origin, unit direction) in global space: where the feature starts and which way it runs."""
    FoamApp = _foamcad()
    placement = _global_placement(profile)
    normal = placement.Rotation.multVec(FoamApp.Vector(0, 0, 1))
    direction = -normal if kind == "pocket" else normal  # a pocket cuts into the material
    if reversed_:
        direction = -direction
    return placement.Base, direction


def profile_normal(profile):
    """The unit normal of the profile's plane, in global space (BUG-2306).

    A sketch's plane is its placement's Z axis. A polyline, spline or face-region profile has an identity
    placement and carries its plane in its points (an XZ polyline has normal Y), so its own geometry decides.
    """
    FoamApp = _foamcad()
    try:
        sketch_like = profile.isDerivedFrom("Part::Part2DObject")
    except Exception:  # noqa: BLE001 - not a document object
        sketch_like = False
    if not sketch_like:
        shape = getattr(profile, "Shape", None)
        try:
            if shape is not None and not shape.isNull():
                if shape.Faces:
                    vec = shape.Faces[0].normalAt(0.0, 0.0)
                else:
                    plane = shape.findPlane()
                    vec = plane.Axis if plane is not None else None
                if vec is not None and vec.Length > 1e-9:
                    out = FoamApp.Vector(vec.x, vec.y, vec.z)
                    out.normalize()
                    holder = getattr(profile, "getParentGeoFeatureGroup", lambda: None)()
                    return holder.getGlobalPlacement().Rotation.multVec(out) if holder is not None else out
        except Exception:  # noqa: BLE001 - a non-planar or empty shape: fall back to the placement
            pass
    return travel(profile, "pad", False)[1]


def _profile_face(profile):
    """The profile's closed wires as faces in global space."""
    import Part  # noqa: PLC0415

    shape = profile.Shape.copy()
    shape.Placement = _global_placement(profile)
    wires = [w for w in shape.Wires if w.isClosed()]
    if not wires:
        raise GeometryError(f"{profile.Name} has no closed wire; close the profile first")
    return Part.makeFace(wires, "Part::FaceMakerBullseye")


def _target_shape(ctx: HandlerContext, ref):
    """(object, global shape) for "Obj" or "Obj.SubN"."""
    import Part  # noqa: PLC0415

    name, _, sub = str(ref).partition(".")
    obj = _object(ctx, name)
    try:
        shape = Part.getShape(obj, sub, needSubElement=bool(sub), transform=True)
    except Exception as exc:  # noqa: BLE001
        raise GeometryError(f"{ctx.command.command_id}: {obj.Name} has no {sub!r}") from exc
    if shape.isNull():
        raise GeometryError(f"{ctx.command.command_id}: {ref!r} is not a shape")
    from .partdesign import to_world  # noqa: PLC0415

    return obj, sub, to_world(obj, shape)


def _in_body(body, obj) -> bool:
    from .partdesign import _body_of  # noqa: PLC0415

    return _body_of(obj) is body


def fixed_length_to_vertex(ctx, profile, kind, reversed_, point) -> float:
    origin, direction = travel(profile, kind, reversed_)
    distance = (point - origin).dot(direction)
    if distance <= _TOL:
        raise GeometryError(
            f"{ctx.command.command_id}: the vertex lies {-distance:g} mm behind the profile along the "
            "feature direction. Reverse the direction or pick a vertex ahead of the profile."
        )
    return distance


def vertex_limit(ctx: HandlerContext, body, profile, kind: str, reversed_: bool, ref, label: str):
    """(limit plane or None, fixed length or None) for `up_to_vertex`."""
    if isinstance(ref, (list, tuple)) and len(ref) == 2:
        ref = f"{ref[0]}.{ref[1]}"
    obj, sub, shape = _target_shape(ctx, ref)
    if not sub.startswith("Vertex") or shape.ShapeType != "Vertex":
        raise GeometryError(f"{ctx.command.command_id}: up_to_vertex must be 'Object.VertexN', got {ref!r}")
    point = shape.Point
    distance = fixed_length_to_vertex(ctx, profile, kind, reversed_, point)
    from .partdesign import _body_of  # noqa: PLC0415

    support = obj
    feature_base = next((o for o in body.Group if o.TypeId == "PartDesign::FeatureBase"), None)
    if obj is body.BaseFeature and feature_base is not None:
        support = feature_base
    elif obj is body:
        support = body.Tip
    if support is not None and _body_of(support) is body and support.TypeId != "PartDesign::Body":
        plane = _doc(ctx).addObject("PartDesign::Plane", f"{label}Limit")
        body.addObject(plane)
        plane.AttachmentSupport = [(profile, ""), (support, (sub,))]
        plane.MapMode = "ParallelPlane"
        plane.Visibility = False
        # FoamCAD renames the vertex when its owner regenerates; remember which one it was (BUG-523).
        _tag(plane, "FoamLimitSupport", support.Name)
        _tag(plane, "FoamLimitSub", sub)
        _tag(plane, "FoamLimitCount", len(support.Shape.Vertexes))
        _recompute(ctx, plane)
        ctx.created.append(EntityRef("object", plane.Name))
        return plane, None
    ctx.warnings.append(
        f"{ctx.command.command_id}: {obj.Name} is outside {body.Name}, so the vertex limit is fixed at "
        f"{distance:g} mm from the profile and does not follow {obj.Name}"
    )
    return None, distance


def body_distance(target, profile, kind: str, reversed_: bool, who: str) -> float:
    """Distance from the profile to the nearest surface of `target` along the feature direction."""
    from .partdesign import world_shape  # noqa: PLC0415

    if getattr(target, "Shape", None) is None or not target.Shape.Solids:
        raise GeometryError(f"{who}: up_to_body {target.Name!r} has no solid")
    shape = world_shape(target)
    origin, direction = travel(profile, kind, reversed_)
    face = _profile_face(profile)
    reach = 10.0 * max(shape.BoundBox.DiagonalLength, face.BoundBox.DiagonalLength, 1.0)
    prism = face.extrude(direction * reach)
    hit = prism.common(shape)
    if hit.isNull() or not hit.Solids:
        raise GeometryError(
            f"{who}: nothing of {target.Name} lies along the {kind} direction from the "
            "profile. Reverse the direction, or pick a body the profile faces."
        )
    near = min((v.Point - origin).dot(direction) for v in hit.Vertexes)
    if near <= _TOL:
        raise GeometryError(
            f"{who}: the profile already touches or lies inside {target.Name}; "
            "there is no distance to run up to."
        )
    return near


def body_limit(ctx: HandlerContext, profile, kind: str, reversed_: bool, name: str) -> float:
    """Distance from the profile to the nearest surface of `name` along the feature direction."""
    target = _object(ctx, str(name))
    near = body_distance(target, profile, kind, reversed_, ctx.command.command_id)
    ctx.warnings.append(
        f"{ctx.command.command_id}: up to body {target.Name} runs {near:g} mm (the nearest surface of "
        f"{target.Name}); the length follows {target.Name} when it or the profile changes"
    )
    return near


# --------------------------------------------------------------------- thin


def _arc_to_sketch(edge):
    import math as _m  # noqa: PLC0415

    import Part  # noqa: PLC0415

    FoamApp = _foamcad()
    curve = edge.Curve
    centre = curve.Center
    if edge.isClosed():
        return Part.Circle(centre, FoamApp.Vector(0, 0, 1), curve.Radius)
    p1, p2 = edge.valueAt(edge.FirstParameter), edge.valueAt(edge.LastParameter)
    start, end = (p1, p2) if curve.Axis.z > 0 else (p2, p1)
    a1 = _m.atan2(start.y - centre.y, start.x - centre.x)
    a2 = _m.atan2(end.y - centre.y, end.x - centre.x)
    if a2 <= a1:
        a2 += 2 * _m.pi
    return Part.ArcOfCircle(Part.Circle(centre, FoamApp.Vector(0, 0, 1), curve.Radius), a1, a2)


def _offset(face, distance: float):
    """`face` grown by `distance` (shrunk when negative); None when OCCT leaves nothing."""
    try:
        result = face.makeOffset2D(distance, _JOIN)
    except Exception:  # noqa: BLE001 - an inward offset past the profile's width fails
        return None
    return result if result.Faces and result.Area > _TOL else None


def _band_faces(local_shape, thickness: float, side: str):
    """Faces of the wall of `thickness` around/inside/outside the profile, in the sketch plane."""
    import Part  # noqa: PLC0415

    too_thick = GeometryError(
        f"the {thickness:g} mm wall is thicker than the profile allows; use a thinner wall "
        "or thin_side='outside'"
    )
    faces = []
    closed = [w for w in local_shape.Wires if w.isClosed()]
    open_wires = [w for w in local_shape.Wires if not w.isClosed()]
    if closed:
        base = Part.makeFace(closed, "Part::FaceMakerBullseye")
        for face in base.Faces:
            if side == "inside":
                outer, inner = face, _offset(face, -thickness)
            elif side == "outside":
                outer, inner = _offset(face, thickness), face
            else:
                outer, inner = _offset(face, thickness / 2.0), _offset(face, -thickness / 2.0)
            if outer is None or inner is None:
                raise too_thick
            faces.extend(outer.cut(inner).Faces)
    for wire in open_wires:
        if side != "both":
            raise GeometryError(
                "an open profile has no inside or outside; use thin_side='both' for a centred wall"
            )
        band = wire.makeOffset2D(thickness / 2.0, _JOIN, False, False)
        if not band.isClosed():
            raise GeometryError("the open profile's wall did not close; check the profile")
        faces.extend(Part.Face(band).Faces)
    return faces


def _edge_to_sketch(edge, who: str, what: str):
    import Part  # noqa: PLC0415

    kind = type(edge.Curve).__name__
    if kind == "Line":
        return Part.LineSegment(edge.valueAt(edge.FirstParameter), edge.valueAt(edge.LastParameter))
    if kind == "Circle":
        return _arc_to_sketch(edge)
    raise GeometryError(f"{who}: the {what} has a {kind} edge; derived profiles support lines and arcs only")


def _derived_faces(profile, thin: bool, thickness: float, side: str):
    """Faces or wires (in the sketch plane) a derived profile is drawn from."""
    import Part  # noqa: PLC0415

    local = profile.Shape.copy()
    local.Placement = _foamcad().Placement()
    if thin:
        return _band_faces(local, thickness, side)
    return [Part.Face(w) if w.isClosed() else w for w in local.Wires]


def source_signature(profile) -> str:
    """What a derived profile depends on: the source's shape and where it sits."""
    box = profile.Shape.BoundBox
    place = _global_placement(profile)
    nums = (len(profile.Shape.Edges), profile.Shape.Length, box.XMin, box.XMax, box.YMin, box.YMax,
            box.ZMin, box.ZMax, place.Base.x, place.Base.y, place.Base.z, *place.Rotation.Q)
    return "|".join("%.5f" % n for n in nums)


def _fill_sketch(sketch, shapes, who: str, what: str) -> None:
    for shape in shapes:
        for wire in shape.Wires:
            for edge in wire.OrderedEdges:
                sketch.addGeometry(_edge_to_sketch(edge, who, what), False)


def derived_profile(ctx: HandlerContext, body, profile, label: str, kind: str = "pad", reversed_: bool = False):
    """A derived sketch in `body`: the thin wall of `profile` and/or the profile moved `start_offset`.

    Attached to the source sketch, so it keeps the source's plane; the Pad or
    Pocket is made from it. `start_offset` is measured along the direction the
    feature runs (into the material for a pocket). `sync_derived` rebuilds the
    sketch when the source changes.
    """
    params = ctx.command.params
    thin = bool(params.get("thin"))
    thickness = side = None
    if thin:
        if params.get("thin_thickness") is None:
            raise GeometryError(f"{ctx.command.command_id}: thin needs thin_thickness=")
        thickness = to_mm(params["thin_thickness"])
        if thickness <= 0:
            raise GeometryError(f"{ctx.command.command_id}: thin_thickness must be positive")
        side = str(params.get("thin_side") or "inside").strip().lower()
        if side not in _THIN_SIDES:
            raise GeometryError(f"{ctx.command.command_id}: thin_side must be one of {', '.join(_THIN_SIDES)}")
    start = to_mm(params["start_offset"]) if params.get("start_offset") is not None else 0.0
    if getattr(profile, "TypeId", "") != "Sketcher::SketchObject":
        raise GeometryError(f"{ctx.command.command_id}: a thin feature or a start offset needs a sketch profile")
    what = "the thin wall" if thin else "the profile"
    try:
        shapes = _derived_faces(profile, thin, thickness or 0.0, side or "inside")
    except GeometryError as exc:
        raise GeometryError(f"{ctx.command.command_id}: {exc}") from exc
    except Exception as exc:  # noqa: BLE001 - OCCT offset failure
        raise GeometryError(
            f"{ctx.command.command_id}: the {thickness:g} mm wall could not be built from {profile.Name} "
            f"({exc}); try a thinner wall or another thin_side"
        ) from exc
    if not shapes:
        raise GeometryError(f"{ctx.command.command_id}: the thin wall of {profile.Name} is empty")

    sketch = _doc(ctx).addObject("Sketcher::SketchObject", f"{label}ThinProfile" if thin else f"{label}OffsetProfile")
    body.addObject(sketch)
    sketch.AttachmentSupport = [(profile, "")]
    sketch.MapMode = "ObjectXY"
    along = travel(profile, kind, reversed_)[1].dot(travel(profile, "pad", False)[1])  # +1 or -1
    sketch.AttachmentOffset = _foamcad().Placement(_foamcad().Vector(0, 0, start * along), _foamcad().Rotation())
    _fill_sketch(sketch, shapes, ctx.command.command_id, what)
    _tag(sketch, "FoamDerivedSource", profile.Name)
    _tag(sketch, "FoamThin", "1" if thin else "0")
    _tag(sketch, "FoamThinThickness", repr(thickness or 0.0))
    _tag(sketch, "FoamThinSide", side or "inside")
    _tag(sketch, "FoamSourceSig", source_signature(profile))
    profile.Visibility = False
    sketch.Visibility = False
    _recompute(ctx, sketch)
    ctx.created.append(EntityRef("object", sketch.Name))
    return sketch


# -------------------------------------------------------------------- scope


def _is_free_part_solid(obj) -> bool:
    """A visible top-level Part solid that no other feature is built from (a Pocket `scope='all'` target)."""
    kind = getattr(obj, "TypeId", "")
    if kind.startswith(("PartDesign::", "Sketcher::", "App::")) or not kind.startswith(("Part::", "Part.")):
        return False
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull() or not shape.Solids or not getattr(obj, "Visibility", True):
        return False
    if obj.getParentGeoFeatureGroup() is not None:
        return False
    # Sketches and groups merely refer to it; anything else (a Body, a Boolean, a Fillet) consumes it.
    return not [user for user in obj.InList
                if user.TypeId != "Sketcher::SketchObject" and not user.TypeId.startswith("App::")]


def scope_targets(ctx: HandlerContext, scope):
    """Resolve `scope` ('all', a name or a list of names) to PartDesign Bodies, adopting Part solids."""
    from . import partdesign  # noqa: PLC0415

    doc = _doc(ctx)
    if isinstance(scope, str) and scope.strip().lower() == "all":
        bodies = [o for o in doc.Objects if o.TypeId == "PartDesign::Body" and o.Shape.Solids]
        # BUG-525: a plain Part solid that nothing else is built from counts too; it is adopted into a Body.
        for obj in doc.Objects:
            if _is_free_part_solid(obj):
                body = partdesign.body_for(ctx, profile=None, base=obj)
                if body not in bodies and body.Shape.Solids:
                    bodies.append(body)
        if not bodies:
            raise GeometryError(f"{ctx.command.command_id}: scope='all' found no Body or Part solid to cut")
        return bodies
    names = [scope] if isinstance(scope, str) else list(scope)
    if not names:
        raise GeometryError(f"{ctx.command.command_id}: scope is empty")
    bodies = []
    for name in names:
        obj = _object(ctx, str(name))
        body = partdesign.body_for(ctx, profile=None, base=obj)
        if not body.Shape.Solids:
            raise GeometryError(f"{ctx.command.command_id}: scope body {body.Name} has no solid to cut")
        if body not in bodies:
            bodies.append(body)
    return bodies


def cut_scope(ctx: HandlerContext, tool_body, targets, label: str) -> None:
    """A PartDesign Boolean Cut of `tool_body` in each target Body; refuses a scope nothing is cut from."""
    doc = _doc(ctx)
    cut = 0
    for body in targets:
        before = body.Shape.Volume
        feature = doc.addObject("PartDesign::Boolean", f"{label}Cut" if len(targets) == 1 else f"{label}Cut{body.Name}")
        body.addObject(feature)
        feature.Type = "Cut"
        link = doc.addObject("App::Link", f"{tool_body.Name}Link")
        link.LinkedObject = tool_body
        link.LinkTransform = True
        link.LinkPlacement = body.Placement.inverse()
        link.Visibility = False
        ctx.created.append(EntityRef("object", link.Name))
        feature.addObjects([link])
        _recompute(ctx, feature)
        removed = before - body.Shape.Volume if body.Shape.Solids else before
        if removed <= max(1e-7, before * 1e-9):
            ctx.warnings.append(
                f"{ctx.command.command_id}: the pocket does not reach {body.Name}; nothing was cut from it"
            )
            dropped = (feature.Name, link.Name)
            body.removeObject(feature)
            doc.removeObject(dropped[0])
            doc.removeObject(dropped[1])
            ctx.created[:] = [r for r in ctx.created if r.identifier not in dropped]
            _recompute(ctx, body)
            continue
        cut += 1
        _record(ctx, feature)
        ctx.modified.append(EntityRef("object", body.Name))
    if not cut:
        raise GeometryError(
            f"{ctx.command.command_id}: the pocket cuts none of {', '.join(b.Name for b in targets)}. "
            "Check the depth, direction (reversed) and that the profile overlaps them."
        )
    tool_body.Visibility = False
    _record(ctx, tool_body)


def through_length(targets, profile) -> float:
    """A cut length that clears every target from the profile plane (2 x the largest span)."""
    span = max([b.Shape.BoundBox.DiagonalLength for b in targets] + [profile.Shape.BoundBox.DiagonalLength, 1.0])
    box = [b.Shape.BoundBox for b in targets]
    reach = max((math.dist((c.XMin, c.YMin, c.ZMin), (c.XMax, c.YMax, c.ZMax)) for c in box), default=span)
    return 2.0 * max(span, reach)


# ------------------------------------------------------- follow later edits
#
# A derived object (a thin or offset profile, an up-to-vertex plane, an
# up-to-body length) is made once from something else. `sync_derived` is the
# single place that keeps it following that something: it runs after every
# facade recompute (`handlers._recompute`) and returns what it changed.

_DERIVED_TYPES = ("Sketcher::SketchObject", "PartDesign::Plane", "PartDesign::Pad", "PartDesign::Pocket")
#: The markers `sync_derived` acts on (`_tag`): an object of a derived type carrying none of them is passed over.
_DERIVED_TAGS = ("FoamDerivedSource", "FoamLimitSub", "FoamUpToBody")


def _invalid(obj) -> bool:
    return "Invalid" in (getattr(obj, "State", None) or ())


def _refresh_profile(doc, sketch, problems: list) -> bool:
    source = doc.getObject(sketch.FoamDerivedSource)
    if source is None or source.Shape.isNull():
        return False
    signature = source_signature(source)
    if signature == sketch.FoamSourceSig:
        return False
    thin = sketch.FoamThin == "1"
    try:
        shapes = _derived_faces(source, thin, float(sketch.FoamThinThickness), sketch.FoamThinSide)
        if not shapes:
            raise GeometryError("the derived profile is empty")
        sketch.deleteAllGeometry()
        _fill_sketch(sketch, shapes, sketch.Name, "profile")
    except Exception as exc:  # noqa: BLE001 - reported, the old geometry is kept when nothing was cleared
        problems.append(f"{sketch.Name} could not follow {source.Name}: {exc}")
        sketch.FoamSourceSig = signature  # one report per change, not one per recompute
        return False
    sketch.FoamSourceSig = signature
    sketch.touch()
    return True


def _refresh_vertex_plane(doc, plane, problems: list) -> bool:
    if not _invalid(plane):
        return False
    support = doc.getObject(plane.FoamLimitSupport)
    sub = plane.FoamLimitSub
    count = int(plane.FoamLimitCount)
    index = int(sub[len("Vertex"):])
    if support is None or len(support.Shape.Vertexes) != count or index > count:
        problems.append(
            f"{plane.Name}: the vertex it ran to is gone (the owner changed from {count} vertices); "
            "pick the vertex again"
        )
        return False
    first = plane.AttachmentSupport[0]
    plane.AttachmentSupport = [(first[0], first[1]), (support, (sub,))]
    plane.touch()
    return True


def _body_target_state(target, profile) -> str:
    box = target.Shape.BoundBox
    place = _global_placement(target)
    return "|".join("%.5f" % n for n in (target.Shape.Volume, box.XMin, box.XMax, box.YMin, box.YMax,
                                          box.ZMin, box.ZMax, place.Base.x, place.Base.y, place.Base.z,
                                          *place.Rotation.Q)) + "#" + source_signature(profile)


def _refresh_body_length(doc, feature, problems: list) -> bool:
    target = doc.getObject(feature.FoamUpToBody)
    profile = feature.Profile[0] if feature.Profile else None
    if target is None:
        lock_length(feature)
    if target is None or profile is None or target.Shape.isNull():
        return False
    state = _body_target_state(target, profile)
    if state == feature.FoamUpToState:
        return False
    feature.FoamUpToState = state
    kind = "pocket" if feature.TypeId == "PartDesign::Pocket" else "pad"
    try:
        near = body_distance(target, profile, kind, feature.FoamUpToReversed == "1", feature.Name)
    except GeometryError as exc:
        problems.append(f"{feature.Name} could not follow {target.Name}: {exc}")
        return False
    length = near + float(feature.FoamUpToOffset)
    if length <= 0:
        problems.append(f"{feature.Name}: up_to_offset leaves no length to {target.Name}")
        return False
    if abs(feature.Length.Value - length) <= 1e-9:
        return False
    feature.Length = length
    return True


def tag_body_limit(feature, profile, target, offset_mm: float, kind: str, reversed_: bool) -> None:
    """Record an up-to-body length's target so `sync_derived` can re-measure it (BUG-524)."""
    _tag(feature, "FoamUpToBody", target.Name)
    _tag(feature, "FoamUpToOffset", repr(float(offset_mm)))
    _tag(feature, "FoamUpToReversed", "1" if reversed_ else "0")
    _tag(feature, "FoamUpToState", _body_target_state(target, profile))


def limit_body(obj):
    """The body a pad or pocket ends at (`tag_body_limit`), or None."""
    name = getattr(obj, "FoamUpToBody", "")
    return obj.Document.getObject(name) if name else None


def lock_length(obj) -> bool:
    """Make the Length of a pad or pocket read-only in the property editor while it ends at a body, and editable again
    after; True when that changed. The window calls it (Gui/body_limit_lock.py)."""
    mode = 1 if limit_body(obj) is not None else 0
    if (1 if "ReadOnly" in obj.getEditorMode("Length") else 0) == mode:
        return False
    obj.setEditorMode("Length", mode)
    return True


def length_follows(obj) -> str:
    """Why the Length of `obj` cannot be typed, or ""."""
    target = limit_body(obj)
    if target is None:
        return ""
    reason = (f"{obj.Label} ends at {target.Label}, so its length follows from that body. Change its UpToOffset, or "
              f"set FollowBody to false (a blind end) first and then type a length.")
    return reason


def set_body_limit(obj, prop: str, value) -> str:
    """PLAN-038 F-3-10: edit the end of a pad or pocket that ends at a body; the text of the change, "" for any other
    property. Its Length follows from the body, so one typed there is refused: the next edit would undo it.

    ``UpToOffset`` is the distance from the body; ``FollowBody`` false releases it, at the length it has."""
    target = limit_body(obj)
    if target is None or prop not in ("Length", "UpToOffset", "FollowBody"):
        return ""
    if prop == "Length":
        raise input_error(GeometryError(length_follows(obj)))
    if prop == "FollowBody":
        if not isinstance(value, bool):
            raise input_error(GeometryError("A Boolean property requires true or false"))
        if not value:
            obj.FoamUpToBody = ""
            lock_length(obj)
        return f"{prop} True -> {value}"
    old, new = float(obj.FoamUpToOffset), to_mm(value)
    obj.FoamUpToOffset, obj.FoamUpToState = repr(new), ""
    problems: list = []
    _refresh_body_length(obj.Document, obj, problems)
    if problems:
        raise input_error(GeometryError(problems[0]))
    return f"{prop} {old:g} -> {new:g} mm"


def _derived_sources(obj, kind: str, props) -> set:
    """Names of the objects a derived object follows (what must change before it needs a refresh)."""
    if kind == "Sketcher::SketchObject":
        return {obj.FoamDerivedSource}
    if kind == "PartDesign::Plane":
        return {obj.FoamLimitSupport} if "FoamLimitSupport" in props else set()
    profile = obj.Profile[0] if getattr(obj, "Profile", None) else None
    return {obj.FoamUpToBody} | ({profile.Name} if profile is not None else set())


def _affected_by(doc, names) -> set:
    """`names` and everything that recomputes after them (their dependents)."""
    affected = set(names)
    for name in names:
        obj = doc.getObject(name)
        if obj is not None:
            affected.update(o.Name for o in obj.InListRecursive)
    return affected


def sync_derived(doc, after=None) -> tuple[list, list]:
    """Re-attach, rebuild or re-measure the derived objects whose source changed.

    Returns (names changed, problems). The caller recomputes when the first
    list is not empty; the second goes to the result as warnings.

    `after` (BUG-833): the names a previous pass changed. Only derived objects
    following one of them, or something recomputed because of them, are
    looked at; the first pass (`None`) checks every derived object.
    """
    changed, problems = [], []
    affected = None if after is None else _affected_by(doc, after)
    from .handlers import objects_tagged  # noqa: PLC0415

    # BUG-2328: each one's marker is looked up by name rather than by building its whole PropertiesList.
    # BUG-4528: only the objects carrying a marker are read (`objects_tagged`, from the document's change journal),
    # not every sketch of the model after every command; ordered as `objects_of_types` orders the derived types.
    derived = [o for o in objects_tagged(doc, _DERIVED_TAGS) if getattr(o, "TypeId", "") in _DERIVED_TYPES]
    if len(derived) > 1 and callable(getattr(doc, "findObjects", None)):
        derived.sort(key=lambda o: o.ID)
    for obj in derived:
        kind = obj.TypeId
        try:
            if kind == "Sketcher::SketchObject" and hasattr(obj, "FoamDerivedSource"):
                refresh = _refresh_profile
            elif kind == "PartDesign::Plane" and hasattr(obj, "FoamLimitSub"):
                refresh = _refresh_vertex_plane
            elif hasattr(obj, "FoamUpToBody"):
                refresh = _refresh_body_length
            else:
                continue
            if affected is not None and not ((_derived_sources(obj, kind, obj.PropertiesList) | {obj.Name}) & affected):
                continue
            done = refresh(doc, obj, problems)
        except Exception as exc:  # noqa: BLE001 - a derived object that cannot refresh is reported, not fatal
            problems.append(f"{obj.Name} could not be refreshed: {exc}")
            continue
        if done:
            changed.append(obj.Name)
    from .edge_select import follow_or_refuse  # noqa: PLC0415 - BUG-2516: blends whose edges are picked by rules

    changed.extend(follow_or_refuse(doc))
    return changed, problems
