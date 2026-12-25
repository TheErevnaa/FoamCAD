# SPDX-License-Identifier: LGPL-2.1-or-later
"""Minimum sketch edit operations (SK-1) and the sketch status read (SK-3).

Facade operations for the edits the Sketcher only offered as interactive tools:
trim, extend, mirror, offset and a driven chamfer. Each takes sketch geometry
by index, changes the sketch through the Sketcher's own API (or exact closed
form geometry for offset and chamfer), recomputes once, and reports the sketch
status (degrees of freedom, defined state) in its artifact so the caller sees
what the edit did to the constraint count.

``sketch_status`` is the one reading of "how constrained is this sketch": the
ribbon chip, the constraint operation and the checks all use it.
"""

from __future__ import annotations

import math
from typing import Any

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.history import outside_undo
from ..facade.params import input_error
from .handlers import GeometryError, _check_recomputed, _foamcad, _object, _recompute, invalid_names
from .sketch_operations import (_endpoint, _index, _point, _require, _sketch, corner_curves, edit_changes, edit_snapshot,
                                round_corner)
from .units import to_deg, to_mm

#: ``CAD.SKETCH.MIRROR`` axes that are not geometry: the sketch's own X and Y axes.
MIRROR_AXES = ("x", "y")
#: Mirror ties per curve kind: ((point of the original, point of the copy), ...) and whether they fix the copy
#: completely. A mirrored arc runs the other way round, so its end points swap; ellipses and B-splines keep
#: free shape parameters (radii, interior poles), so they are only partly tied.
_MIRROR_TIES = {
    "LineSegment": (((1, 1), (2, 2)), True),
    "Point": (((1, 1),), True),
    "Circle": (((3, 3),), True),
    "ArcOfCircle": (((1, 2), (2, 1)), True),
    "Ellipse": (((3, 3),), False),
    "ArcOfEllipse": (((1, 2), (2, 1)), False),
    "ArcOfHyperbola": (((1, 2), (2, 1)), False),
    "ArcOfParabola": (((1, 2), (2, 1)), False),
    "BSplineCurve": (((1, 2), (2, 1)), False),
}
#: ``CAD.SKETCH.EXTEND`` is by a length added to one end.
_TOL = 1e-6

STATE_EMPTY = "empty"
STATE_UNDER = "under"
STATE_FULLY = "fully"
STATE_OVER = "over"
STATE_FAILED = "failed"


def _ids(sketch, attribute) -> tuple:
    try:
        return tuple(int(i) for i in (getattr(sketch, attribute, ()) or ()))
    except Exception:  # noqa: BLE001 - a sketch mid-teardown answers nothing
        return ()


def sketch_status(sketch) -> dict:
    """Degrees of freedom and defined state of a sketch.

    ``state`` is ``over`` when the solver blames any constraint (conflicting,
    malformed or redundant) or the DoF count is negative, ``failed`` when the
    last solve did not converge (BUG-4200: the DoF is then not an answer),
    ``fully`` when no freedom is left, ``empty`` for a sketch with no geometry,
    otherwise ``under``. Constraint numbers are the 1-based ones the native
    Constraints list shows.
    """
    conflicting = _ids(sketch, "ConflictingConstraints")
    malformed = _ids(sketch, "MalformedConstraints")
    redundant = _ids(sketch, "RedundantConstraints") + _ids(sketch, "PartiallyRedundantConstraints")
    count = int(getattr(sketch, "GeometryCount", 0) or 0)
    dof = getattr(sketch, "DoF", None)
    dof = int(dof) if dof is not None else None
    try:
        solver_status = int(getattr(sketch, "SolverStatus", 0) or 0)
    except Exception:  # noqa: BLE001 - a build without the accessor
        solver_status = 0
    if conflicting or malformed or redundant or (dof is not None and dof < 0):
        state = STATE_OVER
    elif count == 0:
        state = STATE_EMPTY
    elif solver_status != 0:
        state = STATE_FAILED
    elif dof == 0 or (dof is None and getattr(sketch, "FullyConstrained", False)):
        state = STATE_FULLY
    else:
        state = STATE_UNDER
    return {"dof": dof, "state": state, "geometry": count,
            "constraints": int(getattr(sketch, "ConstraintCount", 0) or 0),
            "conflicting": list(conflicting), "malformed": list(malformed),
            "redundant": list(redundant)}


def _finish(ctx: HandlerContext, sketch, kind: str, **payload) -> None:
    ctx.modified.append(EntityRef("object", sketch.Name))
    _recompute(ctx, sketch)
    ctx.artifacts.append(OperationArtifact(
        kind=kind, payload={"sketch": sketch.Name, **payload, "status": sketch_status(sketch)}))


def _signature(sketch) -> list:
    """Every geometry's defining numbers, to tell whether an edit changed anything."""
    out = []
    for geometry in sketch.Geometry:
        values = []
        for name in ("StartPoint", "EndPoint", "Center", "Radius", "FirstParameter", "LastParameter"):
            value = getattr(geometry, name, None)
            if value is None:
                continue
            values.extend((value.x, value.y) if hasattr(value, "x") else (float(value),))
        out.append((type(geometry).__name__, tuple(round(v, 9) for v in values)))
    return out


def _is_line(geometry) -> bool:
    return type(geometry).__name__ == "LineSegment"


#: Constraints that hold a size or a place, named first when an edit could not move a curve (BUG-4857).
_HOLDS = ("Block", "Distance", "DistanceX", "DistanceY", "Radius", "Diameter", "Angle", "Equal", "Symmetric")
#: Gap (mm) between what an edit asked for and what the solver left that still counts as done.
_HELD_TOLERANCE = 1e-5


def blocked(sketch) -> set:
    """The curves a Block constraint locks: the solver keeps them wherever they are put, so an edit must not."""
    return {c.First for c in sketch.Constraints if c.Type == "Block" and c.IsActive}


def held_by(sketch, geometry) -> str:
    """BUG-4857: the driving constraints on curves ``geometry`` in words ("Distance 3 'width'"), sizes and locks first."""
    wanted = set(geometry)
    found = [(c.Type not in _HOLDS, number, c) for number, c in enumerate(sketch.Constraints, 1)
             if c.Driving and wanted & {c.First, c.Second, c.Third}]
    names = [f"{c.Type} {number}" + (f" {c.Name!r}" if c.Name else "") for _rank, number, c in sorted(
        found, key=lambda item: item[:2])]
    return ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "") if names \
        else "the constraints on the curves joined to it"


def _count(ctx: HandlerContext, sketch) -> int:
    return int(getattr(sketch, "GeometryCount", 0))


def _indices(ctx: HandlerContext, sketch, name: str = "geometry") -> list:
    value = _require(ctx, name)
    values = value if isinstance(value, (list, tuple)) else [value]
    if not values:
        raise GeometryError(f"{name} must name at least one geometry index")
    return sorted({_index(v, name=name, count=_count(ctx, sketch)) for v in values})


# ------------------------------------------------------------------- trim


def trim_sketch_geometry(ctx: HandlerContext) -> None:
    """CAD.SKETCH.TRIM: cut a curve back to its nearest intersections around ``point``.

    Sketcher trims the piece of ``geometry`` nearest ``point`` between the
    curves that cross it. A curve nothing crosses is removed whole, as the
    interactive Trim tool does; a call that changes nothing is refused rather
    than reported as a success.
    """
    FoamApp = _foamcad()
    sketch = _sketch(ctx)
    geometry = _index(_require(ctx, "geometry"), name="geometry", count=_count(ctx, sketch))
    point = _point(_require(ctx, "point"), "point", FoamApp)
    _recompute(ctx, sketch)  # the solver must hold the geometry before it can trim
    before, count, held = _signature(sketch), _count(ctx, sketch), edit_snapshot(sketch)
    try:
        sketch.trim(geometry, point)
    except Exception as exc:  # noqa: BLE001 - the Sketcher's reason is the message
        raise GeometryError(f"cannot trim geometry {geometry} at ({point.x:g}, {point.y:g}): {exc}") from exc
    if _count(ctx, sketch) == count and _signature(sketch) == before:
        raise GeometryError(
            f"nothing to trim: geometry {geometry} is not crossed by another curve near "
            f"({point.x:g}, {point.y:g}); draw or extend the cutting curve first")
    _finish(ctx, sketch, "sketch_trim", geometry=geometry, geometry_count=_count(ctx, sketch),
            **edit_changes(sketch, held))


# ----------------------------------------------------------------- extend


def record_geometry(sketch, curves=None) -> None:
    """Record ``sketch``'s geometry for Undo as it is now: the Sketcher's addMove, and its extend on an arc, change
    the curves in place before the undo step takes its copy, so an Undo or a refusal kept the changed curves.
    ``curves``: what to put there instead."""
    sketch.Geometry = sketch.Geometry if curves is None else curves


def _curve_length(geometry) -> float:
    return float(geometry.length())


def extend_sketch_geometry(ctx: HandlerContext) -> None:
    """CAD.SKETCH.EXTEND: lengthen one end of a line or arc by ``length`` (negative shortens), measured along
    the curve. Refused when a constraint keeps the end from going there."""
    sketch = _sketch(ctx)
    geometry = _index(_require(ctx, "geometry"), name="geometry", count=_count(ctx, sketch))
    end = _endpoint(_require(ctx, "end"), "end")
    length = to_mm(_require(ctx, "length"))
    if abs(length) < _TOL:
        raise GeometryError("extend length must not be zero")
    _recompute(ctx, sketch)
    before = _signature(sketch)
    curve = sketch.Geometry[geometry]
    increment, target, was, curves = length, None, None, sketch.Geometry
    if type(curve).__name__ in ("LineSegment", "ArcOfCircle"):
        was = _curve_length(curve)
        if was + length <= _HELD_TOLERANCE:
            raise GeometryError(f"cannot shorten geometry {geometry} by {-length:g} mm: it is {was:g} mm long")
    if type(curve).__name__ == "ArcOfCircle":  # BUG-4827: the Sketcher adds an angle to an arc's end
        increment = length / curve.Radius
        if was / curve.Radius + increment > 2.0 * math.pi - 1e-9:
            raise GeometryError(f"cannot extend geometry {geometry} by {length:g} mm: the arc would make a full turn "
                                f"(at most {2.0 * math.pi * curve.Radius - was:g} mm are left)")
        moved = sketch.getPoint(geometry, end) - curve.Center
        turn = increment if end == 2 else -increment
        target = curve.Center + _foamcad().Vector(moved.x * math.cos(turn) - moved.y * math.sin(turn),
                                                  moved.x * math.sin(turn) + moved.y * math.cos(turn), 0)
        locked = blocked(sketch)
        if geometry in locked:
            raise GeometryError(f"geometry {geometry} is held by its constraints and cannot be extended by {length:g} "
                                f"mm: {held_by(sketch, [geometry])}; change or remove what holds it first")
        for c in sketch.Constraints:  # a line joined to that end goes with it, or the solver would meet half way
            for one, pos, other, other_pos in ((c.First, c.FirstPos, c.Second, c.SecondPos),
                                               (c.Second, c.SecondPos, c.First, c.FirstPos)):
                if c.Type == "Coincident" and (one, pos) == (geometry, end) and other >= 0 \
                        and other not in locked and _is_line(curves[other]):
                    setattr(curves[other], "StartPoint" if other_pos == 1 else "EndPoint", target)
    elif was is not None:
        away = sketch.getPoint(geometry, end) - sketch.getPoint(geometry, 3 - end)
        target = sketch.getPoint(geometry, 3 - end) + away * ((was + length) / was)
    record_geometry(sketch, curves)
    try:
        sketch.extend(geometry, increment, end)
    except Exception as exc:  # noqa: BLE001
        raise GeometryError(f"cannot extend geometry {geometry} by {length:g} mm: {exc}. "
                            "Extend applies to lines and circular arcs.") from exc
    if _signature(sketch) == before:
        raise GeometryError(f"extending geometry {geometry} changed nothing")
    # BUG-4857: the solver may have put the end back, or slid the whole curve instead of lengthening it
    sketch.solve()
    grown = _curve_length(sketch.Geometry[geometry]) - was
    gap = (sketch.getPoint(geometry, end) - target).Length
    if gap > _HELD_TOLERANCE or abs(grown) < _HELD_TOLERANCE:
        raise GeometryError(f"geometry {geometry} is held by its constraints and cannot be extended by {length:g} mm: "
                            f"{held_by(sketch, [geometry])}; change or remove what holds it first")
    if abs(grown - length) > _HELD_TOLERANCE:
        ctx.warnings.append(f"geometry {geometry} changed by {grown:g} mm, not {length:g} mm: its constraints moved the "
                            f"other end as well ({held_by(sketch, [geometry])})")
    _finish(ctx, sketch, "sketch_extend", geometry=geometry, end=end, length_mm=length)


# ----------------------------------------------------------------- mirror


def mirror_sketch_geometry(ctx: HandlerContext) -> None:
    """CAD.SKETCH.MIRROR: copy geometry across an axis, a line or a point, keeping it symmetric.

    ``about`` is ``"x"`` / ``"y"`` (the sketch axes), a line's geometry index, or
    ``[geometry, point]`` for a point. The copies are tied to the originals with
    symmetric constraints, so editing one side moves the other. Lines, points,
    circles and circular arcs are tied completely (the mirrored half adds no
    degrees of freedom: ``tied``); ellipses, elliptic arcs and B-splines are
    tied by their centre or end points and keep free shape parameters
    (``partly_tied``); anything the solver rejects is copied free (``untied``).
    """
    sketch = _sketch(ctx)
    sources = _indices(ctx, sketch)
    about = _require(ctx, "about")
    if isinstance(about, str):
        if about.lower() not in MIRROR_AXES:
            raise GeometryError(f"about must be 'x', 'y', a line index or [geometry, point], not {about!r}")
        reference, position = (-1 if about.lower() == "x" else -2), 0
    elif isinstance(about, (list, tuple)):
        if len(about) != 2:
            raise GeometryError("about as a point must be [geometry, point]")
        reference = _index(about[0], name="about geometry", count=_count(ctx, sketch))
        position = _endpoint(about[1], "about point", centre=True)
    else:
        reference = _index(about, name="about", count=_count(ctx, sketch))
        if not _is_line(sketch.Geometry[reference]):
            raise GeometryError(f"about geometry {reference} is not a line; give a line, an axis, "
                                "or [geometry, point] to mirror about a point")
        position = 0
    if reference in sources:
        raise GeometryError("the mirror line cannot be one of the geometries being mirrored")
    Sketcher = __import__("Sketcher")
    before, constraints = _count(ctx, sketch), sketch.ConstraintCount
    was_over = sketch_status(sketch)["state"] == STATE_OVER
    try:
        sketch.addSymmetric(sources, reference, position, True)
    except Exception as exc:  # noqa: BLE001
        raise GeometryError(f"cannot mirror {sources}: {exc}") from exc
    created = list(range(before, _count(ctx, sketch)))
    if len(created) != len(sources):
        raise GeometryError("mirror added no geometry")
    # BUG-4856: the Sketcher ties the copies itself and then leaves out the constraints of the originals, which
    # together with the ties over-constrained every dimensioned curve. It ties no B-spline: that is done here by
    # its end points. If its ties are rejected they are taken out and each curve is tied, or left free, on its own.
    sketch.solve()
    rejected = not was_over and sketch_status(sketch)["state"] == STATE_OVER
    if rejected:
        for number in range(sketch.ConstraintCount - 1, constraints - 1, -1):
            if sketch.Constraints[number].Type != "InternalAlignment":
                sketch.delConstraint(number)
    # A mirrored arc runs the other way round, so its end points swap. Kinds that carry no point the solver can
    # pin completely (ellipses, B-splines) are tied by the points they do have and reported as partly tied; the
    # rest are reported untied.
    tied, partly, untied = [], [], []
    for source, copy in zip(sources, created):
        kind = type(sketch.Geometry[source]).__name__
        pairs, whole = _MIRROR_TIES.get(kind, ((), False))
        if not pairs:
            untied.append(copy)
            continue
        if not rejected and kind != "BSplineCurve":
            (tied if whole else partly).append(copy)
            continue
        numbers = []
        for a, b in pairs:
            if position:
                constraint = Sketcher.Constraint("Symmetric", source, a, copy, b, reference, position)
            else:
                constraint = Sketcher.Constraint("Symmetric", source, a, copy, b, reference)
            numbers.append(sketch.addConstraint(constraint))
        if kind in ("Circle", "ArcOfCircle"):  # end points fix an arc up to its radius; equal radius closes it
            numbers.append(sketch.addConstraint(Sketcher.Constraint("Equal", source, copy)))
        if sketch_status(sketch)["state"] == "over":
            # A tie the solver rejects (a curve already pinned on the axis) is left out, not forced.
            for number in sorted(numbers, reverse=True):
                sketch.delConstraint(number)
            untied.append(copy)
            continue
        (tied if whole else partly).append(copy)
    _finish(ctx, sketch, "sketch_mirror", source=sources, created=created, tied=tied, partly_tied=partly,
            untied=untied)


# ----------------------------------------------------------------- offset


def _arc_about(centre, radius, start, middle, end, Part, FoamApp):
    """The arc of ``radius`` about ``centre`` between the directions of ``start`` and ``end``, through ``middle``'s.

    BUG-4830: the angles come from the points. A curve's own parameters count from its own axis, which turns with
    the curve and may run clockwise, while a new circle counts from the sketch's X axis.
    """
    first, half, last = (math.atan2(p.y - centre.y, p.x - centre.x) for p in (start, middle, end))
    full = 2.0 * math.pi
    if (half - first) % full > (last - first) % full:  # it runs clockwise from start to end
        first, last = last, first
    circle = Part.Circle(FoamApp.Vector(centre.x, centre.y, 0), FoamApp.Vector(0, 0, 1), radius)
    return Part.ArcOfCircle(circle, first, first + (last - first) % full)


def _to_sketch_geometry(edge, Part, FoamApp):
    curve = edge.Curve
    name = type(curve).__name__
    if name == "Line":
        return Part.LineSegment(edge.Vertexes[0].Point, edge.Vertexes[-1].Point)
    if name == "Circle":
        if edge.isClosed():
            return Part.Circle(curve.Center, FoamApp.Vector(0, 0, 1), curve.Radius)
        first, last = edge.FirstParameter, edge.LastParameter
        return _arc_about(curve.Center, curve.Radius, edge.valueAt(first), edge.valueAt((first + last) / 2),
                          edge.valueAt(last), Part, FoamApp)
    raise GeometryError(f"offset produced a {name}; only lines, circles and circular arcs are offset")


_CAPS = ("none", "round")
_CONVERT_MODES = ("project", "intersect")


def _line_slot(geometry, radius, Part, FoamApp):
    """A line closed into a slot: two parallel lines and a half circle round each end."""
    start, end = geometry.StartPoint, geometry.EndPoint
    along = end - start
    theta = math.atan2(along.y, along.x)
    along.normalize()
    left = FoamApp.Vector(-along.y, along.x, 0) * radius
    normal = FoamApp.Vector(0, 0, 1)
    return [Part.LineSegment(start + left, end + left), Part.LineSegment(start - left, end - left),
            Part.ArcOfCircle(Part.Circle(start, normal, radius), theta + math.pi / 2, theta + 3 * math.pi / 2),
            Part.ArcOfCircle(Part.Circle(end, normal, radius), theta - math.pi / 2, theta + math.pi / 2)]


def _offset_single(geometry, index, distance, FoamApp, Part):
    kind = type(geometry).__name__
    if kind == "LineSegment":
        along = geometry.EndPoint - geometry.StartPoint
        along.normalize()
        left = FoamApp.Vector(-along.y, along.x, 0) * distance
        return [Part.LineSegment(geometry.StartPoint + left, geometry.EndPoint + left)]
    radius = geometry.Radius + distance
    if radius <= _TOL:
        raise GeometryError(f"offset {distance:g} mm collapses geometry {index} (radius {geometry.Radius:g} mm)")
    if kind == "Circle":
        return [Part.Circle(geometry.Center, FoamApp.Vector(0, 0, 1), radius)]
    first, last = geometry.FirstParameter, geometry.LastParameter
    return [_arc_about(geometry.Center, radius, geometry.value(first), geometry.value((first + last) / 2),
                       geometry.value(last), Part, FoamApp)]


def _offset_chain(wire, first, distance, FoamApp, Part):
    """Offset of a joined chain; a closed outline moves outward for a positive distance, an open one to
    the left of its first curve's direction (the native Offset tool's open side)."""
    try:
        if wire.isClosed():
            result = wire.makeOffset2D(distance, 2)
        else:
            u = (first.FirstParameter + first.LastParameter) / 2
            mid, tangent = first.value(u), first.tangent(u)[0]
            probe = Part.Vertex(mid + FoamApp.Vector(-tangent.y, tangent.x, 0) * distance)
            result = None
            for sign in (1.0, -1.0):
                candidate = wire.makeOffset2D(sign * abs(distance), 0, False, True)
                if candidate.distToShape(probe)[0] < 1e-6:
                    result = candidate
                    break
            if result is None:
                raise GeometryError("the open side of the chain could not be found")
    except GeometryError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise GeometryError(f"offset {distance:g} mm does not fit this outline: {exc}") from exc
    edges = list(result.Edges)
    if not edges:
        raise GeometryError(f"offset {distance:g} mm collapses the outline")
    return [_to_sketch_geometry(edge, Part, FoamApp) for edge in edges]


def offset_sketch_geometry(ctx: HandlerContext) -> None:
    """CAD.SKETCH.OFFSET: add a copy of lines, circles and arcs moved sideways by ``distance``.

    A single line moves to the left of its start-to-end direction for a positive
    distance. A circle or arc grows by ``distance``. Several curves forming one
    closed outline offset outward for a positive distance, with the corners
    re-joined; an open chain of several curves offsets to the left of its first
    curve. ``both`` adds the opposite-side copy as well; ``cap="round"`` closes an
    open line, arc or chain into a slot with a half circle at each end. The originals
    stay, and a failing side adds nothing. The offset of construction geometry is construction too.
    """
    sketch = _sketch(ctx)
    sources = _indices(ctx, sketch)
    distance = to_mm(_require(ctx, "distance"))
    both = bool(ctx.command.params.get("both", False))
    cap = str(ctx.command.params.get("cap", "none")).lower()
    if cap not in _CAPS:
        raise GeometryError(f"cap must be one of {', '.join(repr(c) for c in _CAPS)}; got {cap!r}")
    results = offset_geometry(sketch, sources, distance, both, cap)
    before = _count(ctx, sketch)
    construction = all(sketch.getConstruction(index) for index in sources)  # BUG-4866
    for geometry in results:
        sketch.addGeometry(geometry, construction)
    created = list(range(before, _count(ctx, sketch)))
    _finish(ctx, sketch, "sketch_offset", source=sources, created=created, distance_mm=distance,
            both=both, cap=cap)


def closed_outline(sketch, sources):
    """The closed wire several curves form, else None (the Offset Entities panel asks which side is out)."""
    if len(sources) < 2:
        return None
    Part = __import__("Part")
    wire = Part.Wire(Part.sortEdges([sketch.Geometry[index].toShape() for index in sources])[0])
    return wire if wire.isClosed() else None


def inside_outline(sketch, sources, point) -> bool:
    """Whether *point* (sketch-local) is inside the closed outline *sources* form; False when they form none."""
    wire = closed_outline(sketch, sources)
    return wire is not None and __import__("Part").Face(wire).isInside(point, 1e-7, True)


def offset_geometry(sketch, sources, distance, both=False, cap="none") -> list:
    """The curves CAD.SKETCH.OFFSET adds, as sketch-local Part geometry, without changing the sketch.

    PLAN-021 A3-08: the Offset Entities panel draws these as its preview ghost; the handler adds them.
    Raises GeometryError for what the operation refuses.
    """
    FoamApp = _foamcad()
    Part = __import__("Part")
    cap = str(cap).lower()
    if abs(distance) < _TOL:
        raise GeometryError("offset distance must not be zero")
    shapes = []
    for index in sources:
        geometry = sketch.Geometry[index]
        kind = type(geometry).__name__
        if kind not in {"LineSegment", "Circle", "ArcOfCircle"}:
            raise GeometryError(f"geometry {index} is a {kind}; offset takes lines, circles and circular arcs")
        shapes.append(geometry.toShape())

    signs = (1.0, -1.0) if both else (1.0,)
    results = []
    if len(sources) == 1:
        geometry = sketch.Geometry[sources[0]]
        if cap == "round" and type(geometry).__name__ != "Circle":
            if type(geometry).__name__ == "LineSegment":
                results = _line_slot(geometry, abs(distance), Part, FoamApp)
            else:
                try:
                    outline = Part.Wire(shapes).makeOffset2D(abs(distance), 0, False, False)
                except Exception as exc:  # noqa: BLE001
                    raise GeometryError(f"offset {distance:g} mm does not fit this arc: {exc}") from exc
                results = [_to_sketch_geometry(edge, Part, FoamApp) for edge in outline.Edges]
        else:
            for sign in signs:
                results += _offset_single(geometry, sources[0], sign * distance, FoamApp, Part)
    else:
        wires = Part.sortEdges(shapes)
        if len(wires) != 1:
            raise GeometryError("several curves must join end to end into one outline to offset together; "
                                "offset them one at a time otherwise")
        wire = Part.Wire(wires[0])
        first = sketch.Geometry[sources[0]]
        if cap == "round" and not wire.isClosed():
            try:
                outline = wire.makeOffset2D(abs(distance), 0, False, False)
            except Exception as exc:  # noqa: BLE001
                raise GeometryError(f"offset {distance:g} mm does not fit this chain: {exc}") from exc
            results = [_to_sketch_geometry(edge, Part, FoamApp) for edge in outline.Edges]
        else:
            for sign in signs:
                results += _offset_chain(wire, first, sign * distance, FoamApp, Part)
    return results


# ---------------------------------------------------------------- chamfer


def _corner_point(sketch, geometry: int, other: int):
    """Intersection of two lines' infinite extensions, or None when parallel."""
    first, second = sketch.Geometry[geometry], sketch.Geometry[other]
    p, r = first.StartPoint, first.EndPoint - first.StartPoint
    q, s = second.StartPoint, second.EndPoint - second.StartPoint
    cross = r.x * s.y - r.y * s.x
    if abs(cross) < 1e-12 * max(1.0, r.Length * s.Length):
        return None
    t = ((q.x - p.x) * s.y - (q.y - p.y) * s.x) / cross
    return p + r * t


def _corner_sides(sketch, first: int, second: int, points=None):
    """``(corner, sides)`` of the corner two lines make: where they, or their extensions, cross, and for each line
    ``(end, direction, reach)``, the end to cut, the unit direction from the corner along the part that is kept and
    how far that part reaches. ``points`` (one pick per line) says which part is kept of a line that runs past the
    corner; without a pick it is the longer part."""
    for index in (first, second):
        if not _is_line(sketch.Geometry[index]):
            raise GeometryError(f"curve {index + 1} is not a line; chamfer joins two lines "
                                "(use Sketch Fillet for arcs)")
    corner = _corner_point(sketch, first, second)
    if corner is None:
        raise GeometryError("the two lines are parallel and have no corner to chamfer")
    sides = []
    for number, index in enumerate((first, second)):
        line = sketch.Geometry[index]
        pts = {1: line.StartPoint, 2: line.EndPoint}
        keep = max(pts, key=lambda e: (pts[e] - corner).Length)
        pick = points[number] if points else None
        if pick is not None and (pick - corner).dot(pts[keep] - corner) < 0.0 < (
                (pick - corner).dot(pts[3 - keep] - corner)):
            keep = 3 - keep
        away = pts[keep] - corner
        reach = away.Length
        sides.append((3 - keep, away * (1.0 / reach), reach))
    return corner, sides


def chamfer_geometry(sketch, first: int, second: int, distance: float, second_distance: float, points=None):
    """The cut of CAD.SKETCH.CHAMFER without changing the sketch: ``(end_a, end_b, cut_a, cut_b)``, the corner
    end of each line and the two sketch-local points the chamfer line joins. BUG-4676: the lines may stop short of
    the corner or run past it, as Sketch Fillet takes them; they are carried on or cut back to the chamfer.

    PLAN-021 A3-07: the Sketch Chamfer dock draws ``cut_a``-``cut_b`` as its preview ghost; the handler cuts
    there. Raises GeometryError for what the operation refuses.
    """
    corner, ((end_a, dir_a, reach_a), (end_b, dir_b, reach_b)) = _corner_sides(sketch, first, second, points)
    for index, reach, back in ((first, reach_a, distance), (second, reach_b, second_distance)):
        if reach <= back + _TOL:
            raise GeometryError(f"chamfer distance {back:g} mm does not fit: line {index + 1} reaches only "
                                f"{reach:g} mm from the corner")
    return end_a, end_b, corner + dir_a * distance, corner + dir_b * second_distance


def chamfer_distance2_for_angle(sketch, first: int, second: int, distance: float, angle_deg: float,
                                points=None) -> float:
    """PLAN-024 4-C (BUG-2844): the second distance of a chamfer given as ``distance`` along line ``first`` and
    the angle the cut makes with that line, by the law of sines on the cut-off triangle at the lines' corner
    (the Sketch Chamfer dock's "distance and angle"). Refuses an angle the corner cannot take."""
    corner_deg = _corner_degrees(_corner_sides(sketch, first, second, points)[1])
    if not 0.0 < angle_deg < 180.0 - corner_deg:
        raise GeometryError(f"chamfer angle must be between 0 and {180.0 - corner_deg:g} deg at this "
                            f"{corner_deg:g} deg corner")
    return distance * math.sin(math.radians(angle_deg)) / math.sin(math.radians(corner_deg + angle_deg))


def _corner_degrees(sides) -> float:
    """The angle between the two kept parts of `_corner_sides`."""
    a, b = sides[0][1], sides[1][1]
    return math.degrees(math.acos(max(-1.0, min(1.0, a.x * b.x + a.y * b.y))))


def chamfer_preview_geometry(sketch, first: int, second: int, distance: float, second_distance: float,
                             points=None) -> list:
    """The chamfer line CAD.SKETCH.CHAMFER would add, as sketch-local Part geometry (A3-07 preview ghost)."""
    Part = __import__("Part")
    _end_a, _end_b, cut_a, cut_b = chamfer_geometry(sketch, first, second, distance, second_distance, points)
    return [Part.LineSegment(cut_a, cut_b)]


def fillet_arc_points(corner, toward_a, toward_b, radius: float):
    """The fillet of radius ``radius`` in the corner ``corner`` whose two sides run toward ``toward_a`` and
    ``toward_b`` (2D tuples): ``(tangent_a, middle, tangent_b)``, or None when the sides are parallel or the
    tangent points fall beyond them. Pure: the A3-07 preview ghost of Sketch Fillet."""
    ax, ay = toward_a[0] - corner[0], toward_a[1] - corner[1]
    bx, by = toward_b[0] - corner[0], toward_b[1] - corner[1]
    la, lb = math.hypot(ax, ay), math.hypot(bx, by)
    if la < _TOL or lb < _TOL or radius <= 0.0:
        return None
    ax, ay, bx, by = ax / la, ay / la, bx / lb, by / lb
    half = math.acos(max(-1.0, min(1.0, ax * bx + ay * by))) / 2.0
    if half < 1e-9 or math.pi / 2.0 - half < 1e-9:
        return None
    back = radius / math.tan(half)  # corner -> tangent point, along each side
    if back > la + _TOL or back > lb + _TOL:
        return None
    mx, my = ax + bx, ay + by
    ml = math.hypot(mx, my)
    to_centre = radius / math.sin(half)
    middle = (corner[0] + mx / ml * (to_centre - radius), corner[1] + my / ml * (to_centre - radius))
    return ((corner[0] + ax * back, corner[1] + ay * back), middle, (corner[0] + bx * back, corner[1] + by * back))


def _arc_has(arc, x, y) -> bool:
    """Whether the angle of (x, y) about the arc's centre lies in its CCW span (``arc`` as in
    `fillet_curve_points`)."""
    _kind, (cx, cy), _r, start, span, _sense = arc
    turn = (math.atan2(y - cy, x - cx) - start) % (2.0 * math.pi)
    return turn <= span + 1e-9 or turn >= 2.0 * math.pi - 1e-9


def _foot(curve, x, y):
    """Parameter-free: the point of ``curve``'s basis nearest (x, y) and the tangent there (sense included)."""
    if curve[0] == "line":
        (x0, y0), (x1, y1) = curve[1], curve[2]
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy)
        tx, ty = dx / length, dy / length
        along = max(0.0, min(length, (x - x0) * tx + (y - y0) * ty))
        return (x0 + tx * along, y0 + ty * along), (tx, ty)
    (cx, cy), r, sense = curve[1], curve[2], curve[5]
    angle = math.atan2(y - cy, x - cx)
    return (cx + r * math.cos(angle), cy + r * math.sin(angle)), (-sense * math.sin(angle), sense * math.cos(angle))


def _line_circle(p0, p1, centre, r):
    """Points where the infinite line p0 -> p1 meets the circle (centre, r), with the line parameter (0..length)."""
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    length = math.hypot(dx, dy)
    tx, ty = dx / length, dy / length
    along = (centre[0] - p0[0]) * tx + (centre[1] - p0[1]) * ty
    gap2 = r * r - ((p0[0] + tx * along - centre[0]) ** 2 + (p0[1] + ty * along - centre[1]) ** 2)
    if gap2 < -1e-12:
        return []
    half = math.sqrt(max(0.0, gap2))
    return [((p0[0] + tx * t, p0[1] + ty * t), t) for t in {along - half, along + half}]


def _circle_circle(c1, r1, c2, r2):
    d = math.hypot(c2[0] - c1[0], c2[1] - c1[1])
    if d < _TOL or d > r1 + r2 + 1e-12 or d < abs(r1 - r2) - 1e-12:
        return []
    a = (r1 * r1 - r2 * r2 + d * d) / (2.0 * d)
    h = math.sqrt(max(0.0, r1 * r1 - a * a))
    ux, uy = (c2[0] - c1[0]) / d, (c2[1] - c1[1]) / d
    mx, my = c1[0] + ux * a, c1[1] + uy * a
    return list({(mx - uy * h, my + ux * h), (mx + uy * h, my - ux * h)})


def _meet(first, second):
    """Where the two curves' basis curves (infinite line / full circle) cross, each point once."""
    if first[0] == "line" and second[0] == "line":
        return []
    if first[0] == "arc" and second[0] == "line":
        first, second = second, first
    if first[0] == "line":
        return [p for p, _t in _line_circle(first[1], first[2], second[1], second[2])]
    return _circle_circle(first[1], first[2], second[1], second[2])


def _offset(curve, distance):
    """The curve offset by ``distance`` along tangent x Z (OCC's Geom_OffsetCurve with the sketch normal)."""
    if curve[0] == "line":
        (x0, y0), (x1, y1) = curve[1], curve[2]
        length = math.hypot(x1 - x0, y1 - y0)
        nx, ny = (y1 - y0) / length, -(x1 - x0) / length
        return ("line", (x0 + nx * distance, y0 + ny * distance), (x1 + nx * distance, y1 + ny * distance))
    kind, centre, r, start, span, sense = curve
    return (kind, centre, r + sense * distance, start, span, sense)


def _on(curve, point) -> bool:
    """Whether ``point`` (on the basis) lies within the curve's own range."""
    if curve[0] == "line":
        (x0, y0), (x1, y1) = curve[1], curve[2]
        length = math.hypot(x1 - x0, y1 - y0)
        t = ((point[0] - x0) * (x1 - x0) + (point[1] - y0) * (y1 - y0)) / length
        return -1e-9 <= t <= length + 1e-9
    return _arc_has(curve, *point)


def fillet_curve_points(first, second, ref1, ref2, radius: float):
    """The fillet the Sketcher's own curve fillet (``Part::createFilletGeometry``, bounded-curve branch) makes
    between a line and an arc or two arcs, picked at ``ref1`` / ``ref2``: ``(tangent_1, middle, tangent_2,
    centre)``, or None when it makes none. Pure: the A3-07 ghost for corners with arcs.

    A curve is ``("line", start, end)`` or ``("arc", centre, radius, start_angle, ccw_span, sense)`` (sense +1
    for a CCW arc). As the Sketcher does: the basis curves must cross; each curve is offset by the radius toward
    the other pick (sign of tangent x (other pick - pick)); the centre is the crossing of the two offset curves,
    within their ranges, nearest both picks; the tangent points are the feet of the centre on the curves; the arc
    is the short way between them."""
    if radius <= 0.0 or (first[0] == "line" and second[0] == "line") or not _meet(first, second):
        return None
    for curve in (first, second):
        if curve[0] == "line" and math.hypot(curve[2][0] - curve[1][0], curve[2][1] - curve[1][1]) < _TOL:
            return None
    gap = (ref2[0] - ref1[0], ref2[1] - ref1[1])
    _p, t1 = _foot(first, *ref1)
    _p, t2 = _foot(second, *ref2)
    offset1 = _offset(first, radius if t1[0] * gap[1] - t1[1] * gap[0] < 0 else -radius)
    offset2 = _offset(second, radius if t2[0] * -gap[1] - t2[1] * -gap[0] < 0 else -radius)
    for curve in (offset1, offset2):
        if curve[0] == "arc" and curve[2] <= _TOL:
            return None
    crossings = [p for p in _meet(offset1, offset2) if _on(offset1, p) and _on(offset2, p)]
    if not crossings:
        return None
    centre = min(crossings, key=lambda p: math.hypot(p[0] - ref1[0], p[1] - ref1[1])
                 + math.hypot(p[0] - ref2[0], p[1] - ref2[1]))
    tangent1, _t = _foot(first, *centre)
    tangent2, _t = _foot(second, *centre)
    r1 = (tangent1[0] - centre[0], tangent1[1] - centre[1])
    r2 = (tangent2[0] - centre[0], tangent2[1] - centre[1])
    turn = math.atan2(r1[0] * r2[1] - r1[1] * r2[0], r1[0] * r2[0] + r1[1] * r2[1])
    if abs(turn) < 1e-9:
        return None
    angle = math.atan2(r1[1], r1[0]) + turn / 2.0
    size = math.hypot(*r1)
    middle = (centre[0] + size * math.cos(angle), centre[1] + size * math.sin(angle))
    return tangent1, middle, tangent2, centre


def _fillet_curve(geometry):
    """A sketch line or arc of circle as `fillet_curve_points` takes it; None for anything else."""
    if _is_line(geometry):
        return ("line", (geometry.StartPoint.x, geometry.StartPoint.y), (geometry.EndPoint.x, geometry.EndPoint.y))
    if type(geometry).__name__ != "ArcOfCircle":
        return None
    centre, sense = geometry.Center, (1 if geometry.Axis.z >= 0 else -1)
    first, last = (geometry.StartPoint, geometry.EndPoint) if sense > 0 else (geometry.EndPoint, geometry.StartPoint)
    start = math.atan2(first.y - centre.y, first.x - centre.x)
    span = (math.atan2(last.y - centre.y, last.x - centre.x) - start) % (2.0 * math.pi)
    return ("arc", (centre.x, centre.y), float(geometry.Radius), start, span, sense)


def fillet_preview_geometry(sketch, first: int, second: int, radius: float, points=None) -> list:
    """The arc CAD.SKETCH.FILLET would put between lines ``first`` and ``second``, as sketch-local Part
    geometry (A3-07 preview ghost); each side runs toward its pick in ``points`` or, without one, toward the
    line's end farther from the corner. Empty when it is not two lines with a corner that fits the radius."""
    lines = [sketch.Geometry[first], sketch.Geometry[second]]
    if not all(_is_line(g) for g in lines):
        # A corner with an arc: the Sketcher fillets it only from two picked edges (its vertex fillet takes two
        # lines), with the curve fillet `fillet_curve_points` reproduces; no picks or no fillet: no ghost.
        curves = [_fillet_curve(g) for g in lines]
        if None in curves or not points or len(points) < 2 or None in points[:2]:
            return []
        refs = [(float(p[0]), float(p[1])) for p in points[:2]]
        arc = fillet_curve_points(curves[0], curves[1], refs[0], refs[1], float(radius))
        if arc is None:
            return []
        Part, Vector = __import__("Part"), _foamcad().Vector
        return [Part.Arc(*(Vector(x, y, 0.0) for x, y in arc[:3]))]
    corner = _corner_point(sketch, first, second)
    if corner is None:
        return []
    toward = []
    for number, line in enumerate(lines):
        if points and len(points) > number and points[number] is not None:
            toward.append((float(points[number][0]), float(points[number][1])))
        else:
            far = max((line.StartPoint, line.EndPoint), key=lambda p: (p - corner).Length)
            toward.append((far.x, far.y))
    arc = fillet_arc_points((corner.x, corner.y), toward[0], toward[1], float(radius))
    if arc is None:
        return []
    Part, Vector = __import__("Part"), _foamcad().Vector
    return [Part.Arc(*(Vector(x, y, 0.0) for x, y in arc))]


def chamfer_sketch_corner(ctx: HandlerContext) -> None:
    """CAD.SKETCH.CHAMFER: cut the corner of two lines with a straight line.

    ``edges`` names the two lines, ``distance`` is how far back along the first
    line from their common corner the cut starts (``distance2`` for the second
    line, equal by default; or ``angle``, the angle the cut makes with the first
    line, which sets the second distance). The lines are cut back (or carried
    on) to the new line, which is joined to both ends with coincident
    constraints. ``points`` (one per line) picks the corner of lines that cross.
    The new line's length is a driving dimension (with its angle to the first
    line, when the sketch was fully sized); where sizes were measured to
    the corner, the corner is kept as a construction point carrying them, and
    the two distances from it are the driving dimensions instead (BUG-4677).
    Fails atomically when the distance exceeds a line.
    """
    FoamApp = _foamcad()
    Sketcher = __import__("Sketcher")
    Part = __import__("Part")
    sketch = _sketch(ctx)
    edges = _require(ctx, "edges")
    if not isinstance(edges, (list, tuple)) or len(edges) != 2:
        raise GeometryError("edges must name exactly two line indices")
    first = _index(edges[0], name="edges[0]", count=_count(ctx, sketch))
    second = _index(edges[1], name="edges[1]", count=_count(ctx, sketch))
    if first == second:
        raise GeometryError("edges must name two different lines")
    distance = to_mm(_require(ctx, "distance"))
    if distance <= 0:
        raise GeometryError("chamfer distance must be greater than zero")
    points = ctx.command.params.get("points")
    if points is not None:
        if not isinstance(points, (list, tuple)) or len(points) != 2:
            raise GeometryError("points must hold one pick point per line")
        points = [_point(p, f"points[{n}]", FoamApp) for n, p in enumerate(points)]
    second_distance = distance
    angle = ctx.command.params.get("angle")
    if angle is not None:  # PLAN-024 4-C (BUG-2844): distance and angle
        if ctx.command.params.get("distance2") is not None:
            raise input_error(GeometryError("give distance2 or angle, not both"))
        second_distance = chamfer_distance2_for_angle(sketch, first, second, distance, to_deg(angle), points)
    elif ctx.command.params.get("distance2") is not None:
        second_distance = to_mm(ctx.command.params["distance2"])
        if second_distance <= 0:
            raise GeometryError("chamfer distance2 must be greater than zero")
    end_a, end_b, cut_a, cut_b = chamfer_geometry(sketch, first, second, distance, second_distance, points)

    # BUG-4676/4677: the corner is first rounded with the arc whose tangent points are the shorter distance back:
    # that trims or extends both lines and carries their sizes to the old corner exactly as Sketch Fillet does.
    # The arc then gives way to the straight cut.
    sized = sketch.solve() == 0 and sketch.DoF == 0
    corner, sides = _corner_sides(sketch, first, second, points)
    back = min(distance, second_distance)
    radius = back * math.tan(math.radians(_corner_degrees(sides)) / 2.0)
    try:
        arc, kept = round_corner(sketch, first, second, corner + sides[0][1] * back, corner + sides[1][1] * back, radius)
    except ValueError as exc:
        raise GeometryError(f"cannot chamfer lines {first + 1} and {second + 1} by {distance:g} mm") from exc
    sketch.delGeometry(arc)
    sketch.solve()   # else the moves below write back the solver's copy, the deleted arc with it
    if kept is not None:
        kept -= 1
    for index, end, target in ((first, end_a, cut_a), (second, end_b, cut_b)):
        if (sketch.getPoint(index, end) - target).Length > 1e-7:
            sketch.moveGeometry(index, end, target, False)
        got = (sketch.getPoint(index, end) - target).Length
        if got > 1e-6:
            raise GeometryError(f"line {index + 1} is held by its constraints and cannot be shortened "
                                f"(end is {got:g} mm from where the chamfer needs it)")
    new = sketch.addGeometry(Part.LineSegment(cut_a, cut_b), False)
    sketch.addConstraint(Sketcher.Constraint("Coincident", new, 1, first, end_a))
    sketch.addConstraint(Sketcher.Constraint("Coincident", new, 2, second, end_b))
    length = (cut_a - cut_b).Length
    if kept is None:
        sketch.addConstraint(Sketcher.Constraint("Distance", new, length))
        if sized:   # its length alone leaves the cut free to turn: a fully sized sketch stays so
            along, across = sides[0][1], cut_b - cut_a
            turn = math.atan2(along.x * across.y - along.y * across.x, along.x * across.x + along.y * across.y)
            lines = (first, end_a, new, 1) if turn > 0 else (new, 1, first, end_a)
            sketch.addConstraint(Sketcher.Constraint("Angle", *lines, abs(turn)))
    else:
        sketch.addConstraint(Sketcher.Constraint("Distance", first, end_a, kept, 1, distance))
        sketch.addConstraint(Sketcher.Constraint("Distance", second, end_b, kept, 1, second_distance))
    _finish(ctx, sketch, "sketch_chamfer", chamfer=new, distance_mm=distance, distance2_mm=second_distance,
            angle_deg=to_deg(angle) if angle is not None else None, length_mm=length)


# ----------------------------------------------------------------- status


def _constraint_detail(sketch, numbers) -> list:
    constraints = sketch.Constraints
    out = []
    for number in numbers:
        if 1 <= number <= len(constraints):
            c = constraints[number - 1]
            out.append({"constraint": number, "type": str(c.Type), "name": str(getattr(c, "Name", "") or "")})
    return out


#: What `SketchObject::solve` writes: put back after the status read (BUG-4398).
_SOLVE_WRITES = ("Geometry", "FullyConstrained")


def sketch_status_report(ctx: HandlerContext) -> None:
    """CAD.SKETCH.STATUS: read a sketch's degrees of freedom and which constraints the solver blames.

    Read-only (no revision, no undo entry): the same numbers the status-bar chip shows, with each blamed
    constraint's number, type and name, and the geometry that still has free parameters.
    """
    sketch = _sketch(ctx)
    # BUG-3785: DoF is the solver's last answer, and adding geometry inside an open sketch does not solve (a typed
    # profile read "fully / 0 DOF" while the sketch showed 2 DOF, until Leave Sketch recomputed it). Solve first.
    # BUG-4398: the solve writes FullyConstrained (and Geometry when it moves a point). Recorded under the facade's
    # transaction name, that write opened a document transaction, and opening one clears the redo list, although the
    # read was then rolled back. So the solve runs outside the undo history, and the sketch gets back exactly what
    # it held (the properties' own saved content) once the answers are read: a read changes nothing.
    kept = {}
    for name in _SOLVE_WRITES:
        try:
            kept[name] = sketch.dumpPropertyContent(name, Compression=0)
        except Exception:  # noqa: BLE001 - a test double or an older binding: nothing to put back
            pass
    touched = "Touched" in (getattr(sketch, "State", None) or ())
    with outside_undo():
        try:
            sketch.solve()
        except Exception:  # noqa: BLE001 - a sketch the solver refuses still reports what it last knew
            pass
        status = sketch_status(sketch)
        free = []
        try:
            free = [[int(g), int(p)] for g, p in sketch.getGeometryWithDependentParameters()]
        except Exception:  # noqa: BLE001 - older sketches have no such list
            pass
        for name, content in kept.items():
            try:
                if sketch.dumpPropertyContent(name, Compression=0) != content:
                    sketch.restorePropertyContent(name, content)
            except Exception:  # noqa: BLE001 - never fail a read over the restore
                pass
        if not touched and "Touched" in (getattr(sketch, "State", None) or ()):
            try:
                sketch.purgeTouched()
            except Exception:  # noqa: BLE001
                pass
    payload = {"sketch": sketch.Name, **status,
               "conflicting_detail": _constraint_detail(sketch, status["conflicting"]),
               "redundant_detail": _constraint_detail(sketch, status["redundant"]),
               "malformed_detail": _constraint_detail(sketch, status["malformed"]),
               "free_geometry": free,
               "fully_constrained": status["state"] == STATE_FULLY}
    ctx.artifacts.append(OperationArtifact(kind="sketch_status", payload=payload))


# ------------------------------------------------------------ corner trim


def corner_trim_sketch(ctx: HandlerContext) -> None:
    """CAD.SKETCH.CORNER_TRIM: join two lines at the corner where their extensions meet.

    ``points`` are the two picks, one on the side of each line to KEEP. Each line is
    shortened or extended so that it ends exactly on the corner (the far end stays), and a
    Coincident constraint joins them. Parallel lines and anything but straight lines are
    refused before anything changes.
    """
    FoamApp = _foamcad()
    import Sketcher  # noqa: PLC0415

    sketch = _sketch(ctx)
    geometry = _require(ctx, "geometry")
    points = _require(ctx, "points")
    if not isinstance(geometry, (list, tuple)) or len(geometry) != 2:
        raise GeometryError("geometry must name exactly two lines")
    if not isinstance(points, (list, tuple)) or len(points) != 2:
        raise GeometryError("points must hold one [x, y] pick on each line")
    first, second = (_index(v, name="geometry", count=_count(ctx, sketch)) for v in geometry)
    if first == second:
        raise GeometryError("corner trim needs two different lines")
    for index in (first, second):
        if not _is_line(sketch.Geometry[index]):
            kind = type(sketch.Geometry[index]).__name__
            raise GeometryError(f"geometry {index} is a {kind}; corner trim takes straight lines. Use Trim, "
                                "Extend or Fillet for curves")
    corner = _corner_point(sketch, first, second)
    if corner is None:
        raise GeometryError("the two lines are parallel, so they have no corner to meet at")
    picks = [_point(p, "points", FoamApp) for p in points]
    plans = []
    for index, pick in zip((first, second), picks):
        line = sketch.Geometry[index]
        keep = []
        for pos, end in ((1, line.StartPoint), (2, line.EndPoint)):
            if (end - corner).dot(pick - corner) > _TOL:
                keep.append(((end - corner).Length, pos))
        if not keep:
            raise GeometryError(f"the pick on geometry {index} sits on the corner; pick the part of the line to keep")
        keep_pos = max(keep)[1]
        plans.append((index, 3 - keep_pos))  # the end that moves is the other one
    far = {index: sketch.getPoint(index, 3 - move_pos) for index, move_pos in plans}
    old = [i for i, c in enumerate(sketch.Constraints)
           if c.Type == "Coincident" and {c.First, c.Second} == {first, second}]
    for index, move_pos in plans:
        sketch.moveGeometry(index, move_pos, corner)
    for i in reversed(old):
        sketch.delConstraint(i)
    sketch.addConstraint(Sketcher.Constraint("Coincident", plans[0][0], plans[0][1], plans[1][0], plans[1][1]))
    sketch.solve()
    for index, move_pos in plans:  # BUG-4857: a held line slid along, or did not reach the corner
        if (sketch.getPoint(index, move_pos) - corner).Length > _HELD_TOLERANCE or (
                sketch.getPoint(index, 3 - move_pos) - far[index]).Length > _HELD_TOLERANCE:
            raise GeometryError(f"geometry {index} is held by its constraints and cannot end at the corner "
                                f"({corner.x:g}, {corner.y:g}): {held_by(sketch, [index])}; change or remove what holds "
                                "it first")
    _finish(ctx, sketch, "sketch_corner_trim", geometry=[first, second], corner=[corner.x, corner.y])


# ---------------------------------------------------------------- convert


def _flat_edge_geometry(edge, Part, FoamApp):
    """(sketch geometry, approximate) for an edge already in the sketch frame (z is dropped); None when the
    edge is perpendicular to the sketch plane and projects to a point."""
    def flat(p):
        return FoamApp.Vector(p.x, p.y, 0)

    curve = edge.Curve
    name = type(curve).__name__
    if name == "Line":
        a, b = flat(edge.Vertexes[0].Point), flat(edge.Vertexes[-1].Point)
        if (b - a).Length < _TOL:
            return None
        return Part.LineSegment(a, b), False
    if name == "Circle" and abs(abs(curve.Axis.z) - 1.0) < 1e-9:
        if edge.isClosed():
            return Part.Circle(flat(curve.Center), FoamApp.Vector(0, 0, 1), curve.Radius), False
        a, b = flat(edge.Vertexes[0].Point), flat(edge.Vertexes[-1].Point)
        u = (edge.FirstParameter + edge.LastParameter) / 2
        return Part.ArcOfCircle(a, flat(edge.valueAt(u)), b), False
    points = [flat(p) for p in edge.discretize(Deflection=0.005)]
    spline = Part.BSplineCurve()
    spline.interpolate(points)
    return spline, True


def _external_count(sketch) -> int:
    """External edges of a sketch: ExternalGeometry lists (object, [sub-names]) once per object."""
    return sum(len(names) for _, names in sketch.ExternalGeometry)


def convert_shapes(get_object, sources) -> list:
    """``(object, shape)`` for each CAD.SKETCH.CONVERT source reference (``Obj``, ``Obj.FaceN``, ``Obj.EdgeN``);
    ``get_object(name)`` returns the object or raises."""
    from .feature_common import split_ref  # noqa: PLC0415

    shapes = []
    for ref in sources:
        name, kind, index = split_ref("CAD.SKETCH.CONVERT", ref)
        obj = get_object(name)
        whole = getattr(obj, "Shape", None)
        if whole is None or whole.isNull():
            raise GeometryError(f"{name} has no shape to convert")
        if kind is None:
            shapes.append((obj, whole))
            continue
        items = whole.Faces if kind == "Face" else whole.Edges if kind == "Edge" else None
        if items is None:
            raise GeometryError(f"{ref!r}: pick a face or an edge")
        if not 1 <= index <= len(items):
            raise GeometryError(f"{name}.{kind}{index} does not exist; {name} has {len(items)} {kind.lower()}s")
        shapes.append((obj, items[index - 1]))
    return shapes


def _same_curve(a, b, tolerance=1e-6) -> bool:
    """Whether two flat curves lie on each other whole, either way round."""
    if hasattr(a, "Radius") and hasattr(b, "Radius") and hasattr(a, "Center") and not (
            hasattr(a, "StartPoint") or hasattr(b, "StartPoint")):  # full circles: the seam can be anywhere
        return abs(a.Radius - b.Radius) <= tolerance and a.Center.distanceToPoint(b.Center) <= tolerance
    ours, theirs = ([c.value(c.FirstParameter + (c.LastParameter - c.FirstParameter) * k / 4.0) for k in range(5)]
                    for c in (a, b))
    return any(all(p.distanceToPoint(q) <= tolerance for p, q in zip(ours, other))
               for other in (theirs, theirs[::-1]))


def convert_geometry(sketch, shapes, mode) -> tuple:
    """The curves CAD.SKETCH.CONVERT copies in (``mode`` project / intersect), as sketch-local Part geometry,
    without changing the sketch: ``(results, approximate)``, ``approximate`` the indices that are B-splines.

    PLAN-021 A3-08: the Convert Entities panel draws these as its preview ghost; the handler adds them.
    """
    FoamApp = _foamcad()
    Part = __import__("Part")
    from .partdesign import container_frame  # noqa: PLC0415

    inverse = sketch.getGlobalPlacement().inverse()
    results, approximate = [], []
    for obj, shape in shapes:
        local = shape.copy()  # F-21-1: in the frame of the part that holds `obj`
        local.transformShape((inverse if obj is None else inverse.multiply(container_frame(obj))).toMatrix())
        if mode == "intersect":
            edges = [e for wire in local.slice(FoamApp.Vector(0, 0, 1), 0) for e in wire.Edges]
        else:
            edges = list(local.Edges)
        for edge in edges:
            made = _flat_edge_geometry(edge, Part, FoamApp)
            if made is None:
                continue
            geometry, approx = made
            if any(_same_curve(geometry, done) for done in results):
                continue  # BUG-3927: the far side of a body projects onto the near one; twice, the region is not closed
            if approx:
                approximate.append(len(results))
            results.append(geometry)
    if not results:
        raise GeometryError("nothing to convert: the sources have no edges that lie across the sketch plane"
                            if mode == "project" else
                            "the sketch plane does not cut the sources; move the sketch into the part")
    return results, approximate


def convert_sketch_geometry(ctx: HandlerContext) -> None:
    """CAD.SKETCH.CONVERT: bring edges of the model into the sketch (Convert Entities / Intersection Curve).

    ``mode="project"`` drops each edge of the sources onto the sketch plane (lines stay lines,
    circles and arcs parallel to the plane stay exact, other curves become an approximating
    B-spline, listed under ``approximate``). ``mode="intersect"`` cuts the source solids or faces
    with the sketch plane and brings the section edges in. With ``link`` the projected edges are
    attached as external geometry (they follow the model) instead of copied.
    """
    sketch = _sketch(ctx)
    mode = str(ctx.command.params.get("mode", "project")).lower()
    if mode not in _CONVERT_MODES:
        raise GeometryError(f"mode must be one of {', '.join(repr(m) for m in _CONVERT_MODES)}; got {mode!r}")
    link = bool(ctx.command.params.get("link", False))
    if link and mode != "project":
        raise GeometryError("link keeps projected edges associative; an intersection is copied, turn link off")
    sources = _require(ctx, "source")
    sources = list(sources) if isinstance(sources, (list, tuple)) else [sources]
    if not sources:
        raise GeometryError("source must name at least one face, edge or object")
    shapes = convert_shapes(lambda name: _object(ctx, name), sources)

    if link:
        before = _external_count(sketch)
        held = len(sketch.ExternalGeo)
        seen = set()
        for obj, shape in shapes:
            whole = obj.Shape
            for edge in shape.Edges:
                found = next((i for i, e in enumerate(whole.Edges, 1) if e.isSame(edge)), None)
                if found is None or (obj.Name, found) in seen:
                    continue
                seen.add((obj.Name, found))
                sketch.addExternal(obj.Name, f"Edge{found}")
        if _external_count(sketch) == before:
            raise GeometryError("no edge could be linked from these sources")
        _finish(ctx, sketch, "sketch_convert", source=[str(s) for s in sources], mode=mode, link=True,
                created=[], linked=_external_count(sketch) - before,
                external_geometry=[-1 - i for i in range(held, len(sketch.ExternalGeo))])
        return

    results, approximate = convert_geometry(sketch, shapes, mode)
    before = _count(ctx, sketch)
    for geometry in results:
        sketch.addGeometry(geometry, False)
    created = list(range(before, _count(ctx, sketch)))
    _finish(ctx, sketch, "sketch_convert", source=[str(s) for s in sources], mode=mode, link=False,
            created=created, approximate=[created[i] for i in approximate])


# -------------------------------------------------------- set a dimension

_DATUM_KINDS = {"Distance", "DistanceX", "DistanceY", "Radius", "Diameter", "Angle"}


def refuse_other_driver(regions, sketch, index: int) -> None:
    """PLAN-038 (F-4-1, F-4-6): an expression or a parameter puts its own value back at the next rebuild."""
    from .drivers import refuse_driven  # noqa: PLC0415

    name = sketch.Constraints[index].Name
    refuse_driven(sketch, f"Constraints.{name}" if name else f"Constraints[{index}]", name or f"Constraint{index + 1}")
    refuse_parameter(regions, sketch, name)


def refuse_parameter(regions, sketch, name: str) -> None:
    """Refuse to change the dimension *name* by hand while a parameter drives it."""
    from ..param.registry import BindingKind, registry_of  # noqa: PLC0415 - lazy: param imports cad
    from ..param.targets import same_object  # noqa: PLC0415

    registry = registry_of(regions)
    for parameter in registry.parameters.values() if name and registry is not None else ():
        if any(b.kind is BindingKind.SKETCH and b.object_name == sketch.Name and b.target == name
               and same_object(registry, sketch.Document, b) for b in parameter.all_bindings):
            raise GeometryError(f"{name} is driven by the parameter {parameter.display_name}. "
                                f"Change the parameter instead.")


def constraint_set_value(ctx: HandlerContext) -> None:
    """CAD.SKETCH.CONSTRAINT.SET: change the value of a dimensional constraint (by 0-based index or name)."""
    sketch = _sketch(ctx)
    ref = _require(ctx, "constraint")
    constraints = list(sketch.Constraints)
    if isinstance(ref, bool) or not isinstance(ref, (int, str)):
        raise GeometryError("constraint must be a 0-based index or a constraint name")
    if isinstance(ref, int):
        index = ref
        if not 0 <= index < len(constraints):
            raise GeometryError(f"constraint {ref} does not exist; the sketch has {len(constraints)} "
                                f"(0..{len(constraints) - 1})")
    else:
        matches = [i for i, c in enumerate(constraints) if c.Name == ref]
        if not matches:
            raise GeometryError(f"no constraint is named {ref!r}")
        index = matches[0]
    constraint = constraints[index]
    if constraint.Type not in _DATUM_KINDS:
        raise GeometryError(f"constraint {index} is a {constraint.Type} constraint, not a dimension: it has no value")
    if not constraint.Driving:
        raise GeometryError(f"constraint {index} is a reference dimension (it measures); make it driving first")
    refuse_other_driver(ctx.regions, sketch, index)
    value = _require(ctx, "value")
    number = math.radians(to_deg(value)) if constraint.Type == "Angle" else to_mm(value)
    old = constraint.Value
    # R3-B (BUG-1802/N9-22 B7): a resize can drop the element names a PartDesign fillet stored; follow them by
    # topology/geometry exactly as PARAM.REGENERATE does, instead of rolling the whole edit back.
    from ..param import handlers as _param  # noqa: PLC0415 - lazy: param imports cad

    doc = ctx.document
    snapshot = _param._dressup_snapshot(doc) if doc is not None else {}
    # BUG-3637/3845: the recompute below runs before _finish's, which would then count what this edit broke (an
    # open revolve profile, a fillet whose edges were not found again) as broken before it, and commit.
    already = invalid_names(doc, ctx) if snapshot else set()
    from .sketch_datum import DatumError, datum_scale, set_datum  # noqa: PLC0415 - BUG-2280/2292/2293

    old = old / datum_scale(sketch, index)  # an ellipse axis holds 2 x its radius; the value here is the radius
    try:
        number = set_datum(sketch, index, number) / datum_scale(sketch, index)
    except DatumError as exc:
        raise GeometryError(f"CAD.SKETCH.CONSTRAINT.SET: {exc}") from None
    if snapshot:
        doc.recompute()
        for followed in _param._follow_dressup_edges(doc, snapshot):
            ctx.modified.append(EntityRef("object", followed))
            ctx.warnings.append(f"{followed}: its edges were re-attached by geometry after the edit (the same "
                                f"edges, found again on the rebuilt shape)")
        _check_recomputed(ctx, doc, sketch, already)
    _finish(ctx, sketch, "sketch_constraint_set", constraint=index, name=constraint.Name, old=old, value=number)


SKETCH_EDIT_HANDLERS = {
    "CAD.SKETCH.STATUS": sketch_status_report,
    "CAD.SKETCH.TRIM": trim_sketch_geometry,
    "CAD.SKETCH.EXTEND": extend_sketch_geometry,
    "CAD.SKETCH.MIRROR": mirror_sketch_geometry,
    "CAD.SKETCH.OFFSET": offset_sketch_geometry,
    "CAD.SKETCH.CHAMFER": chamfer_sketch_corner,
    "CAD.SKETCH.CORNER_TRIM": corner_trim_sketch,
    "CAD.SKETCH.CONVERT": convert_sketch_geometry,
    "CAD.SKETCH.CONSTRAINT.SET": constraint_set_value,
}
