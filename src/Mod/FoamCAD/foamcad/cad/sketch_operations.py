# SPDX-License-Identifier: LGPL-2.1-or-later
"""Small, explicit native Sketcher editing operations.

This module deliberately covers only line, circular arc, circle, ellipse,
arc of ellipse and B-spline (interpolated or from poles) geometry, plus the common dimensional and geometric
constraints.  More involved Sketcher tools (trim, projection, and solver
conflict repair) remain
available through the native editor and are not represented by these API
operations.
"""

from __future__ import annotations

import math
from typing import Any

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.params import input_error
from .handlers import GeometryError, _object, _recompute, _foamcad
from .sketch_datum import datum_problem, size_problem
from .sketch_poles import expose_internal_geometry
from .units import UnitError, to_deg, to_mm, to_scalar


def _require(ctx: HandlerContext, name: str) -> Any:
    if name not in ctx.command.params:
        raise input_error(GeometryError(f"{ctx.command.command_id} requires parameter {name!r}"))
    return ctx.command.params[name]


def _point(value: Any, name: str, FoamApp) -> Any:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise GeometryError(f"{name} must be a two-element [x, y] point")
    return FoamApp.Vector(to_mm(value[0]), to_mm(value[1]), 0)


def _sketch(ctx: HandlerContext):
    sketch = _object(ctx, str(_require(ctx, "sketch")))
    if getattr(sketch, "TypeId", "") != "Sketcher::SketchObject":
        raise input_error(GeometryError(
            f"{ctx.command.command_id}: object {sketch.Name!r} is not an editable Sketcher sketch"))
    if not callable(getattr(sketch, "addGeometry", None)):
        raise GeometryError(f"{ctx.command.command_id}: sketch {sketch.Name!r} is not editable")
    return sketch


def _spec(spec: dict, name: str) -> Any:
    if name not in spec:
        raise input_error(GeometryError(f"sketch geometry requires parameter {name!r}"))
    return spec[name]


#: The geometry kinds a sketch item takes, and a B-spline's modes (the spec's enums read these).
GEOMETRY_KINDS = ("line", "circle", "arc", "ellipse", "arc_of_ellipse", "bspline", "point")
#: Kinds the Sketcher's own tools add with their internal alignment geometry (BUG-3345).
INTERNAL_GEOMETRY_KINDS = frozenset({"ellipse", "arc_of_ellipse", "bspline"})
BSPLINE_MODES = ("poles", "interpolate")


def circle_through(points) -> tuple[float, float, float]:
    """PLAN-024 4-C: (cx, cy, r) of the circle through three (x, y) points (Sketcher 3-point circle / arc).
    Pure; raises GeometryError when the points are on one line or two coincide."""
    (ax, ay), (bx, by), (cx, cy) = points
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    scale = max(1.0, *(abs(v) for v in (ax, ay, bx, by, cx, cy))) ** 2
    if abs(d) < 1e-12 * scale:
        raise GeometryError("the three points are on one line (or two coincide): no circle passes through them")
    a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
    ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
    uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
    return ux, uy, math.hypot(ax - ux, ay - uy)


def arc_through(points) -> tuple[float, float, float, float, float]:
    """(cx, cy, r, start, end) in radians, counter-clockwise as the Sketcher stores arcs, of the arc from the
    first point through the second to the third (the native 3-point arc: start, a point on it, end)."""
    cx, cy, r = circle_through(points)
    a, m, e = (math.atan2(y - cy, x - cx) for x, y in points)
    turn = lambda t: (t - a) % (2 * math.pi)  # noqa: E731
    return (cx, cy, r, a, a + turn(e)) if turn(m) < turn(e) else (cx, cy, r, e, e + (a - e) % (2 * math.pi))


def _through(spec: dict) -> list:
    raw = spec["through"]
    if not isinstance(raw, (list, tuple)) or len(raw) != 3:
        raise GeometryError("through must be three [x, y] points")
    return [(to_mm(p[0]), to_mm(p[1])) for p in raw]


def _build_geometry(spec: dict, FoamApp, Part) -> tuple[str, Any]:
    """One Part geometry from a CAD.SKETCH.GEOMETRY.CREATE-style parameter dict."""
    kind = str(_spec(spec, "geometry")).lower()
    if kind not in GEOMETRY_KINDS:
        raise GeometryError(f"geometry must be one of: {', '.join(sorted(GEOMETRY_KINDS))}")
    if "through" in spec and kind not in ("circle", "arc"):  # BUG-3422: it was dropped silently
        raise GeometryError(f"through (three points) makes a circle or an arc, not a {kind}; leave it out")
    if kind == "point":  # PLAN-024 4-C: Sketcher_CreatePoint
        geometry = Part.Point(_point(_spec(spec, "center"), "center", FoamApp))
    elif kind == "line":
        geometry = Part.LineSegment(_point(_spec(spec, "start"), "start", FoamApp), _point(_spec(spec, "end"), "end", FoamApp))
    elif kind == "circle" and "through" in spec:  # PLAN-024 4-C: Sketcher_Create3PointCircle
        cx, cy, r = circle_through(_through(spec))
        geometry = Part.Circle(FoamApp.Vector(cx, cy, 0), FoamApp.Vector(0, 0, 1), r)
    elif kind == "arc" and "through" in spec:  # PLAN-024 4-C: Sketcher_Create3PointArc
        cx, cy, r, start, end = arc_through(_through(spec))
        geometry = Part.ArcOfCircle(Part.Circle(FoamApp.Vector(cx, cy, 0), FoamApp.Vector(0, 0, 1), r), start, end)
    elif kind == "circle":
        center = _point(_spec(spec, "center"), "center", FoamApp)
        radius = to_mm(_spec(spec, "radius"))
        if radius <= 0:
            raise GeometryError("circle radius must be greater than zero")
        geometry = Part.Circle(center, FoamApp.Vector(0, 0, 1), radius)
    elif kind == "arc":
        center = _point(_spec(spec, "center"), "center", FoamApp)
        radius = to_mm(_spec(spec, "radius"))
        if radius <= 0:
            raise GeometryError("arc radius must be greater than zero")
        start = to_deg(_spec(spec, "start_angle"))
        end = to_deg(_spec(spec, "end_angle"))
        if start == end:
            raise GeometryError("arc start_angle and end_angle must differ")
        geometry = Part.ArcOfCircle(Part.Circle(center, FoamApp.Vector(0, 0, 1), radius), start * 3.141592653589793 / 180.0, end * 3.141592653589793 / 180.0)
    elif kind in ("ellipse", "arc_of_ellipse"):
        # ISSUE-31: elliptic frames. `angle` turns the major axis from +X.
        center = _point(_spec(spec, "center"), "center", FoamApp)
        major, minor = to_mm(_spec(spec, "major_radius")), to_mm(_spec(spec, "minor_radius"))
        if minor <= 0 or major < minor:
            raise GeometryError("ellipse needs major_radius >= minor_radius > 0")
        turn = to_deg(spec["angle"]) * math.pi / 180.0 if "angle" in spec else 0.0
        axis = FoamApp.Vector(math.cos(turn), math.sin(turn), 0)
        side = FoamApp.Vector(-axis.y, axis.x, 0)
        geometry = Part.Ellipse(center + axis * major, center + side * minor, center)
        if kind == "arc_of_ellipse":
            start = to_deg(_spec(spec, "start_angle"))
            end = to_deg(_spec(spec, "end_angle"))
            if start == end:
                raise GeometryError("arc_of_ellipse start_angle and end_angle must differ")
            geometry = Part.ArcOfEllipse(geometry, start * math.pi / 180.0, end * math.pi / 180.0)
    else:
        geometry = _bspline(spec, FoamApp, Part)
    return kind, geometry


_PARAMETERIZATIONS = {"uniform": 0.0, "centripetal": 0.5, "chord_length": 1.0}


def _number(value: Any, name: str) -> float:
    """A dimensionless number (bare or a dimensionless Quantity)."""
    try:
        return to_scalar(value, bare_ok=True)
    except UnitError as exc:
        raise GeometryError(f"{name}: {exc}") from None


def _number_list(spec: dict, key: str) -> list:
    values = spec[key]
    if not isinstance(values, (list, tuple)):
        raise GeometryError(f"bspline {key} must be a list")
    return values


def _bspline_closed(spec: dict) -> bool:
    """`closed` (legacy) and `periodic` name the same thing; both given must agree."""
    closed = bool(spec.get("closed", False))
    if "periodic" not in spec:
        return closed
    periodic = spec["periodic"]
    if not isinstance(periodic, bool):
        raise GeometryError("bspline periodic must be true or false")
    if "closed" in spec and closed != periodic:
        raise GeometryError(
            "bspline closed and periodic disagree: a closed bspline is periodic here; for a "
            "clamped closed curve repeat the first pole or point at the end with periodic false")
    return periodic


def _bspline(spec: dict, FoamApp, Part) -> Any:
    """SM-10: a B-spline from control `poles` (optionally rational, with explicit
    knots) or interpolated through `points` (with parameterization and end
    tangents). Omitting every SM-10 key reproduces the legacy calls exactly."""
    if "points" in spec and "poles" in spec:
        raise GeometryError("bspline takes either points (interpolated) or poles (control points), not both")
    given = "poles" if "poles" in spec else "interpolate" if "points" in spec else None
    if "mode" in spec:
        mode = spec["mode"]
        if mode not in BSPLINE_MODES:
            raise GeometryError("bspline mode must be 'poles' or 'interpolate'")
        if given is None:
            raise GeometryError(f"bspline mode {mode!r} needs {'poles' if mode == 'poles' else 'points'}")
        if mode != given:
            raise GeometryError(
                f"bspline mode {mode!r} contradicts the {'poles' if given == 'poles' else 'points'} given; "
                f"mode 'poles' takes poles, mode 'interpolate' takes points")
    closed = _bspline_closed(spec)
    if given == "poles":
        for key in ("parameterization", "tangents"):
            if key in spec:
                raise GeometryError(f"bspline {key} applies to an interpolated bspline (points), not to poles")
        return _bspline_from_poles(spec, closed, FoamApp, Part)
    for key in ("weights", "knots", "multiplicities"):
        if key in spec:
            raise GeometryError(f"bspline {key} applies to a bspline from poles, not to interpolated points")
    return _bspline_interpolated(spec, closed, FoamApp, Part)


def _bspline_from_poles(spec: dict, closed: bool, FoamApp, Part) -> Any:
    # Control-point B-spline (Sketcher_CreateBSpline): the curve follows `poles`.
    poles = spec["poles"]
    if not isinstance(poles, (list, tuple)) or len(poles) < 2:
        raise GeometryError("bspline poles must be a list of at least two [x, y] points")
    vectors = [_point(pole, f"poles[{i}]", FoamApp) for i, pole in enumerate(poles)]
    count = len(vectors)
    degree = spec.get("degree", 3)
    if isinstance(degree, bool) or not isinstance(degree, int) or not 1 <= degree <= 25:
        raise GeometryError("bspline degree must be an integer from 1 to 25")
    explicit_knots = "knots" in spec or "multiplicities" in spec
    if not closed and (not explicit_knots or "degree" not in spec):
        degree = min(degree, count - 1)  # legacy: an open spline never exceeds its pole count
    if closed and count <= degree:
        raise GeometryError(f"a closed degree-{degree} bspline needs more than {degree} poles")
    if not closed and count <= degree:
        raise GeometryError(f"an open degree-{degree} bspline needs at least {degree + 1} poles")
    weights = None
    if "weights" in spec:
        weights = [_number(w, f"weights[{i}]") for i, w in enumerate(_number_list(spec, "weights"))]
        if len(weights) != count:
            raise GeometryError(f"bspline weights has {len(weights)} entries for {count} poles; give one per pole")
        bad = [i for i, w in enumerate(weights) if w <= 0]
        if bad:
            raise GeometryError(f"bspline weights must be greater than zero (weights[{bad[0]}] = {weights[bad[0]]})")
    if explicit_knots:
        knots, mults = _bspline_knots(spec, count, degree, closed)
    elif weights is None:
        geometry = Part.BSplineCurve()  # legacy call, unchanged
        try:
            geometry.buildFromPoles(vectors, closed, degree)
        except Exception as exc:
            raise GeometryError(f"bspline from poles failed: {exc}") from exc
        return geometry
    else:  # the uniform knots buildFromPoles would choose
        spans = count if closed else count - degree
        knots = [i / spans for i in range(spans + 1)]
        mults = [1] * (spans + 1)
        if not closed:
            mults[0] = mults[-1] = degree + 1
    geometry = Part.BSplineCurve()
    try:
        geometry.buildFromPolesMultsKnots(vectors, mults, knots, closed, degree, weights)
    except Exception as exc:
        raise GeometryError(f"bspline from poles failed: {exc}") from exc
    return geometry


def _bspline_knots(spec: dict, count: int, degree: int, closed: bool) -> tuple[list, list]:
    """Validate distinct `knots` and their `multiplicities` against degree and pole count."""
    if "knots" not in spec or "multiplicities" not in spec:
        raise GeometryError("bspline knots and multiplicities must be given together")
    knots = [_number(k, f"knots[{i}]") for i, k in enumerate(_number_list(spec, "knots"))]
    mults = _number_list(spec, "multiplicities")
    if len(knots) < 2 or len(knots) != len(mults):
        raise GeometryError(
            f"bspline knots ({len(knots)}) and multiplicities ({len(mults)}) must be lists of the same "
            "length, at least two")
    if any(b <= a for a, b in zip(knots, knots[1:])):
        raise GeometryError("bspline knots must be strictly increasing; repeat a knot with its multiplicity")
    if not all(isinstance(m, int) and not isinstance(m, bool) and m >= 1 for m in mults):
        raise GeometryError("bspline multiplicities must be integers of at least 1")
    if closed:
        if mults[0] != mults[-1]:
            raise GeometryError("a periodic bspline needs equal first and last multiplicities")
        if max(mults) > degree:
            raise GeometryError(f"a periodic degree-{degree} bspline allows multiplicities up to {degree}")
        total = sum(mults[:-1])
        if total != count:
            raise GeometryError(
                f"a periodic bspline needs the multiplicities except the last to sum to the pole count "
                f"({count}); they sum to {total}")
    else:
        if max(mults[1:-1], default=0) > degree:
            raise GeometryError(f"a degree-{degree} bspline allows interior multiplicities up to {degree}")
        if max(mults[0], mults[-1]) > degree + 1:
            raise GeometryError(f"a degree-{degree} bspline allows end multiplicities up to {degree + 1}")
        total = sum(mults)
        if total != count + degree + 1:
            raise GeometryError(
                f"an open degree-{degree} bspline with {count} poles needs multiplicities summing to "
                f"{count + degree + 1} (poles + degree + 1); they sum to {total}")
    return knots, list(mults)


def _bspline_interpolated(spec: dict, closed: bool, FoamApp, Part) -> Any:
    # Interpolates `points` (Part.BSplineCurve.interpolate); `closed` makes it periodic.
    if "degree" in spec:
        raise GeometryError("degree applies to a bspline from poles; an interpolated one is cubic")
    points = _spec(spec, "points")
    if not isinstance(points, (list, tuple)) or len(points) < 2:
        raise GeometryError("bspline points must be a list of at least two [x, y] points")
    vectors = [_point(point, f"points[{i}]", FoamApp) for i, point in enumerate(points)]
    if closed and len(vectors) < 3:
        raise GeometryError("a closed bspline needs at least three points")
    options = {}
    if "parameterization" in spec:
        exponent = _PARAMETERIZATIONS.get(spec["parameterization"])
        if exponent is None:
            raise GeometryError(f"bspline parameterization must be one of: {', '.join(sorted(_PARAMETERIZATIONS))}")
        ring = vectors + vectors[:1] if closed else vectors  # a periodic fit also spans the closing gap
        parameters = [0.0]
        for a, b in zip(ring, ring[1:]):
            gap = math.hypot(b.x - a.x, b.y - a.y)
            if gap <= 0:
                raise GeometryError("bspline points must not repeat consecutively")
            parameters.append(parameters[-1] + gap ** exponent)
        options["Parameters"] = parameters
    if "tangents" in spec:
        if closed:
            raise GeometryError("bspline tangents apply to an open interpolated bspline; a periodic one has no ends")
        tangents = spec["tangents"]
        if not isinstance(tangents, dict) or not tangents or set(tangents) - {"start", "end"}:
            raise GeometryError("bspline tangents must be an object with 'start' and/or 'end' [dx, dy] directions")
        directions, flags = [FoamApp.Vector(0, 0, 0)] * len(vectors), [False] * len(vectors)
        for end, index in (("start", 0), ("end", len(vectors) - 1)):
            if end not in tangents:
                continue
            value = tangents[end]
            if not isinstance(value, (list, tuple)) or len(value) != 2:
                raise GeometryError(f"bspline tangents.{end} must be a two-element [dx, dy] direction")
            dx, dy = (_number(v, f"tangents.{end}[{i}]") for i, v in enumerate(value))
            length = math.hypot(dx, dy)
            if length <= 0:
                raise GeometryError(f"bspline tangents.{end} must not be a zero vector")
            directions[index], flags[index] = FoamApp.Vector(dx / length, dy / length, 0), True
        options.update(Tangents=directions, TangentFlags=flags)
    geometry = Part.BSplineCurve()
    try:
        geometry.interpolate(Points=vectors, PeriodicFlag=closed, **options)
    except Exception as exc:  # coincident points and similar are refused by OCCT
        raise GeometryError(f"bspline interpolation failed: {exc}") from exc
    return geometry


def create_sketch_geometry(ctx: HandlerContext) -> None:
    """CAD.SKETCH.GEOMETRY.CREATE: add one line, arc, circle, ellipse, elliptic arc, B-spline or point (a circle
    or arc may be given by three points ``through``)."""
    sketch = _sketch(ctx)
    kind, geometry = _build_geometry(ctx.command.params, _foamcad(), __import__("Part"))
    internal = ctx.command.params.get("internal_geometry", True)
    if not isinstance(internal, bool):
        raise input_error(GeometryError("CAD.SKETCH.GEOMETRY.CREATE: internal_geometry must be true or false"))
    index = sketch.addGeometry(geometry, False)
    count = None
    if internal and kind in INTERNAL_GEOMETRY_KINDS:
        count = len(sketch.Geometry)
        # BUG-3345: the Sketcher's own ellipse and spline tools expose the axes, foci, poles and knots as
        # construction geometry (handles to edit the curve by); the same op over MCP now leaves the same sketch.
        # Exposed so that the curve does not move (pole circles at the weights).
        expose_internal_geometry(sketch, index)
    ctx.modified.append(EntityRef("object", sketch.Name))
    _recompute(ctx, sketch)
    ctx.artifacts.append(
        OperationArtifact(
            kind="sketch_geometry",
            payload={"geometry_index": int(index), "geometry": kind, "sketch": sketch.Name,
                     **({} if count is None else {"internal_geometry": list(range(count, len(sketch.Geometry)))})},
        )
    )


def replace_sketch_geometry(ctx: HandlerContext) -> None:
    """CAD.SKETCH.GEOMETRY.REPLACE: delete geometry by index and add ``items`` in one step.

    A loft or pad reading the sketch only ever sees the finished profile, as it
    does after a native Sketcher edit; deleting first and adding after would
    leave the dependent broken in between, and the facade refuses that.

    ``replacements`` (a list of ``{sketch, geometry, items}``) edits several
    sketches -- the sections of one loft, say -- as one command: one
    recompute, one revision, one undo step (BUG-083). Per section, a loft
    downstream of eight sections cost eight full rebuilds, and the ones in
    between lofted mixed section topology, which OCC does slowly.
    """
    FoamApp, Part = _foamcad(), __import__("Part")
    params = ctx.command.params
    single = {key: params[key] for key in ("sketch", "geometry", "items") if key in params}
    if "replacements" in params:
        if single:
            raise GeometryError("give either replacements or sketch/geometry/items, not both")
        entries = params["replacements"]
        if not isinstance(entries, (list, tuple)) or not entries or not all(isinstance(e, dict) for e in entries):
            raise GeometryError("replacements must be a non-empty list of {sketch, geometry, items} objects")
    else:
        entries = [single]
    plan, seen = [], set()
    for number, entry in enumerate(entries):  # all validated before any edit
        where = f"replacements[{number}]: " if "replacements" in params else ""
        unknown = sorted(set(entry) - {"sketch", "geometry", "items"})
        if unknown:
            raise GeometryError(f"{where}unknown key(s) {', '.join(unknown)}")
        for key in ("sketch", "geometry", "items"):
            if key not in entry:
                raise input_error(GeometryError(
                    f"{where}{ctx.command.command_id} requires parameter {key!r}"))
        sketch = _named_sketch(ctx, str(entry["sketch"]))
        if sketch.Name in seen:
            raise GeometryError(f"{where}sketch {sketch.Name!r} is listed twice; merge its edits into one entry")
        seen.add(sketch.Name)
        value = entry["geometry"]
        values = value if isinstance(value, (list, tuple)) else [value]
        count = int(getattr(sketch, "GeometryCount", 0))
        try:
            indices = sorted({_index(item, name="geometry", count=count) for item in values})
            items = entry["items"]
            if not isinstance(items, (list, tuple)) or not items or not all(isinstance(i, dict) for i in items):
                raise GeometryError("items must be a non-empty list of geometry parameter objects")
            built = [_build_geometry(item, FoamApp, Part) for item in items]
        except GeometryError as exc:
            raise GeometryError(f"{where}{exc}") from exc
        plan.append((sketch, indices, built))
    payloads = []
    for sketch, indices, built in plan:
        before = edit_snapshot(sketch)
        if indices:
            sketch.delGeometries(indices)
        changes = edit_changes(sketch, before)
        first = sketch.addGeometry([geometry for _, geometry in built], False)
        first = first[0] if isinstance(first, (list, tuple)) else first
        ctx.modified.append(EntityRef("object", sketch.Name))
        payloads.append({"sketch": sketch.Name, "deleted": indices, "geometry": [kind for kind, _ in built],
                         "geometry_indices": list(range(int(first), int(first) + len(built))), **changes})
    try:
        _recompute(ctx, plan[0][0])
    except GeometryError as exc:
        if "replacements" in params:  # SM-04: which entries the broken objects depend on
            for finding in exc.diagnostics:
                finding["batch_children"] = [
                    number for number, (sketch, _, _) in enumerate(plan)
                    if finding["object"] in {sketch.Name, *(o.Name for o in getattr(sketch, "InListRecursive", ()))}]
        raise
    for payload in payloads:
        ctx.artifacts.append(OperationArtifact(kind="sketch_geometry_replaced", payload=payload))
    if getattr(ctx, "deferred", None) is None:  # a batch warns once, after its barrier rebuild
        ctx.warnings.extend(mixed_loft_warnings([sketch for sketch, _, _ in plan]))


def _named_sketch(ctx: HandlerContext, name: str):
    sketch = _object(ctx, name)
    if getattr(sketch, "TypeId", "") != "Sketcher::SketchObject" or not callable(getattr(sketch, "addGeometry", None)):
        raise input_error(GeometryError(
            f"{ctx.command.command_id}: object {sketch.Name!r} is not an editable Sketcher sketch"))
    return sketch


def _edge_count(obj) -> int | None:
    try:
        return len(obj.Shape.Edges)
    except Exception:  # noqa: BLE001 - no shape to count
        return None


def mixed_loft_warnings(sketches) -> list[str]:
    """One warning per loft using these sketches whose sections differ in edge count.

    OCC lofts sections with matching edge layouts fast; mixed ones (a two-edge
    B-spline next to 33 arcs) took 15-23 s on the quadcopter propeller, plus the
    downstream booleans on the larger result (BUG-083).
    """
    lofts = {}
    for sketch in sketches:
        for user in getattr(sketch, "InList", ()) or ():
            if "Loft" in getattr(user, "TypeId", "") and user.Name not in lofts:
                lofts[user.Name] = user
    warnings = []
    for loft in lofts.values():
        sections = list(getattr(loft, "Sections", None) or ())
        profile = getattr(loft, "Profile", None)  # PartDesign: the first section
        profile = profile[0] if isinstance(profile, (list, tuple)) and profile else profile
        if profile is not None and not isinstance(profile, (list, tuple)):
            sections.insert(0, profile)
        sections = [s[0] if isinstance(s, (list, tuple)) else s for s in sections]
        counts = [(getattr(s, "Name", "?"), _edge_count(s)) for s in sections]
        if len({count for _, count in counts if count is not None}) > 1:
            listed = ", ".join(f"{name}: {count}" for name, count in counts)
            warnings.append(
                f"{loft.Name} lofts sections with different edge counts ({listed}); OCC lofts "
                f"mixed section topology slowly. Give every section the same edge layout, and "
                f"change several sections in one CAD.SKETCH.GEOMETRY.REPLACE with replacements.")
    return warnings


_GEOMETRIC = {
    "coincident": "Coincident",
    "horizontal": "Horizontal",
    "vertical": "Vertical",
    "parallel": "Parallel",
    "perpendicular": "Perpendicular",
    "tangent": "Tangent",
    "equal": "Equal",
    # SK-1: the relations the Sketcher offers beyond the first seven.
    "collinear": "Tangent",        # two lines: Sketcher's line-line tangent is collinear
    "concentric": "Coincident",    # the two centres (point 3) coincide
    "point_on_object": "PointOnObject",
    "midpoint": "Symmetric",       # a point at the middle of a line: symmetric about it
    "symmetric": "Symmetric",      # two points mirrored about a line or a point
    "block": "Block",              # fix a curve where it is
    "lock": "Lock",                # fix a point where it is (two distances from the origin)
}
_DIMENSIONAL = {"distance", "distance_x", "distance_y", "radius", "diameter", "angle",
                "major_radius", "minor_radius"}
_ELLIPTIC = {"Part::GeomEllipse", "Part::GeomArcOfEllipse"}


def _ellipse_axis(sketch, geometry: int, major: bool) -> int:
    """Index of the ellipse's major or minor axis construction line (SM-11).

    Sketcher dimensions an ellipse through its internal alignment geometry;
    the axis lines are exposed on first use.
    """
    def axes():
        return [c.First for c in sketch.Constraints
                if c.Type == "InternalAlignment" and c.Second == geometry
                and sketch.Geometry[c.First].TypeId == "Part::GeomLineSegment"]

    if not axes():
        sketch.exposeInternalGeometry(geometry)
    curve = sketch.Geometry[geometry]
    direction = curve.XAxis
    for index in axes():
        line = sketch.Geometry[index]
        along = abs((line.EndPoint - line.StartPoint).normalize().dot(direction))
        if (along > 0.5) == major:
            return index
    raise GeometryError(f"geometry {geometry} has no {'major' if major else 'minor'} axis line")


def _index(value: Any, *, name: str, count: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise GeometryError(f"{name} must be an integer geometry index")
    if not 0 <= value < count:
        raise GeometryError(f"{name} {value} is outside sketch geometry range 0..{count - 1}")
    return value


#: M7 D-B023-4: the sketch's own references a constraint may name as other_geometry.
H_AXIS, V_AXIS = -1, -2


def _other(sketch, value: Any, *, count: int, axes: tuple = (), name: str = "other_geometry") -> int:
    """A second geometry: a geometry index, one of *axes* (H_AXIS, V_AXIS), or a linked curve of the model (-3, -4,
    ... in the order they were linked)."""
    if value in axes and not isinstance(value, bool):
        return value
    if isinstance(value, int) and value <= -3:
        linked = len(sketch.ExternalGeo) - 2
        if -value - 2 > linked:
            raise GeometryError(f"{name} {value} names no external geometry of the sketch: it has {linked} linked "
                                "curve(s), numbered -3 and down")
        return value
    return _index(value, name=name, count=count)


def _curve(sketch, number: int):
    """The curve *number* names: the sketch's own, or a linked one (-3 and down)."""
    return sketch.Geometry[number] if number >= 0 else sketch.ExternalGeo[-number - 1]


def _endpoint(value: Any, name: str, *, centre: bool = False) -> int:
    allowed = (1, 2, 3) if centre else (1, 2)
    if isinstance(value, bool) or not isinstance(value, int) or value not in allowed:
        raise GeometryError(f"{name} must be endpoint index 1 or 2" + (" or centre 3" if centre else ""))
    return value


def _status(sketch) -> dict:
    from .sketch_edit import sketch_status  # noqa: PLC0415 - sketch_edit imports this module

    return sketch_status(sketch)


def add_sketch_constraint(ctx: HandlerContext) -> None:
    """CAD.SKETCH.CONSTRAINT.ADD: add one checked Sketcher constraint.

    BUG-2302: `pole` (and `other_pole`) address a sketch B-spline's control point by its 0-based number: the
    constraint is made on the pole circle's centre, so distance_x / distance_y / coincident / lock / ... bind a
    pole like any point (and PARAM.BIND.SKETCH can then drive the named dimension).
    """
    params = ctx.command.params
    if not any(key in params for key in ("pole", "other_pole", "knot", "other_knot")):
        return _add_sketch_constraint(ctx)
    from .sketch_poles import CENTRE, START, PoleError, knot_point, pole_circle  # noqa: PLC0415

    sketch = _sketch(ctx)
    count = int(getattr(sketch, "GeometryCount", 0))
    resolved = dict(params)
    try:
        for pole_key, knot_key, geometry_key, point_key in (("pole", "knot", "geometry", "point"),
                                                            ("other_pole", "other_knot", "other_geometry",
                                                             "other_point")):
            given = [key for key in (pole_key, knot_key, point_key) if key in params]
            if len(given) > 1:
                raise GeometryError(f"give one of {pole_key}, {knot_key} or {point_key}, not "
                                    f"{' and '.join(given)}")
            if pole_key in params:
                spline = _index(_require(ctx, geometry_key), name=geometry_key, count=count)
                resolved[geometry_key] = pole_circle(sketch, spline, params[pole_key])
                resolved[point_key] = CENTRE
                del resolved[pole_key]
            elif knot_key in params:  # BUG-2731: a knot (a through point of an interpolated spline)
                spline = _index(_require(ctx, geometry_key), name=geometry_key, count=count)
                resolved[geometry_key] = knot_point(sketch, spline, params[knot_key])
                resolved[point_key] = START
                del resolved[knot_key]
    except PoleError as exc:
        raise GeometryError(f"{ctx.command.command_id}: {exc}") from None
    original = ctx.command.params
    object.__setattr__(ctx.command, "params", resolved)  # the Command is frozen; the journal keeps the request
    try:
        return _add_sketch_constraint(ctx)
    finally:
        object.__setattr__(ctx.command, "params", original)


def edit_snapshot(sketch) -> tuple:
    """What `edit_changes` compares: {geometry id: index} and the constraints with their curves named by id."""
    numbers = {int(sketch.getGeometryId(index)): index for index in range(int(sketch.GeometryCount))}
    ids = {index: number for number, index in numbers.items()}
    held = []
    for index, c in enumerate(sketch.Constraints):
        refs = [(geo, pos) for geo, pos in ((c.First, c.FirstPos), (c.Second, c.SecondPos), (c.Third, c.ThirdPos))
                if geo != -2000]
        key = (c.Type, tuple((ids.get(geo, geo) if geo >= 0 else geo, geo >= 0, pos) for geo, pos in refs))
        held.append((key, {"index": index, "type": c.Type, "name": c.Name, "geometry": [geo for geo, _pos in refs]}))
    return numbers, held


def edit_changes(sketch, before) -> dict:
    """BUG-4866: what an edit that deletes or splits curves did beside its own result, since `edit_snapshot`:
    ``removed_constraints`` (as they were) and ``geometry_map`` {old index: new index, None when gone}, only the
    indices that changed."""
    numbers, held = edit_snapshot(sketch)
    left = [key for key, _said in held]
    removed = []
    for key, said in before[1]:
        if key in left:
            left.remove(key)
        else:
            removed.append(said)
    return {"removed_constraints": removed,
            "geometry_map": {str(index): numbers.get(number) for number, index in before[0].items()
                             if numbers.get(number) != index}}


def _add_sketch_constraint(ctx: HandlerContext) -> None:
    Sketcher = __import__("Sketcher")
    sketch = _sketch(ctx)
    params = ctx.command.params
    kind = str(_require(ctx, "constraint")).lower()
    count = int(getattr(sketch, "GeometryCount", 0))
    geometry = _index(_require(ctx, "geometry"), name="geometry", count=count)
    axis = first = None
    if kind in _GEOMETRIC:
        if kind == "coincident":
            other = _other(sketch, _require(ctx, "other_geometry"), count=count, axes=(H_AXIS,))
            # BUG-2911: a centre (3) is a point too -- a circle's centre, or a B-spline pole (`pole`)
            point = _endpoint(_require(ctx, "point"), "point", centre=True)
            other_point = _endpoint(_require(ctx, "other_point"), "other_point", centre=True)
            if other == H_AXIS and other_point != 1:
                raise GeometryError("coincident with other_geometry -1 is the sketch origin: other_point must be 1")
            constraint = Sketcher.Constraint("Coincident", geometry, point, other, other_point)
        elif kind in {"horizontal", "vertical", "block"}:
            constraint = Sketcher.Constraint(_GEOMETRIC[kind], geometry)
        elif kind == "concentric":
            other = _other(sketch, _require(ctx, "other_geometry"), count=count)
            constraint = Sketcher.Constraint("Coincident", geometry, 3, other, 3)
        elif kind == "collinear":
            other = _other(sketch, _require(ctx, "other_geometry"), count=count)
            for number in (geometry, other):
                if _curve(sketch, number).TypeId != "Part::GeomLineSegment":
                    raise GeometryError(f"collinear applies to two lines; geometry {number} is not a line")
            constraint = Sketcher.Constraint("Tangent", geometry, other)
        elif kind == "point_on_object":
            other = _other(sketch, _require(ctx, "other_geometry"), count=count, axes=(H_AXIS, V_AXIS))
            point = _endpoint(_require(ctx, "point"), "point", centre=True)
            constraint = Sketcher.Constraint("PointOnObject", geometry, point, other)
        elif kind == "midpoint":
            other = _other(sketch, _require(ctx, "other_geometry"), count=count)
            if _curve(sketch, other).TypeId != "Part::GeomLineSegment":
                raise GeometryError("midpoint puts a point at the middle of a line; other_geometry "
                                    f"{other} is not a line")
            point = _endpoint(_require(ctx, "point"), "point", centre=True)
            constraint = Sketcher.Constraint("Symmetric", other, 1, other, 2, geometry, point)
        elif kind == "symmetric":
            other = _other(sketch, _require(ctx, "other_geometry"), count=count)
            point = _endpoint(_require(ctx, "point"), "point", centre=True)
            other_point = _endpoint(_require(ctx, "other_point"), "other_point", centre=True)
            about = _other(sketch, _require(ctx, "about_geometry"), count=count, name="about_geometry")
            if "about_point" in params:
                about_point = _endpoint(params["about_point"], "about_point", centre=True)
                constraint = Sketcher.Constraint("Symmetric", geometry, point, other, other_point,
                                                 about, about_point)
            else:
                constraint = Sketcher.Constraint("Symmetric", geometry, point, other, other_point, about)
        elif kind == "lock":
            point = _endpoint(_require(ctx, "point"), "point", centre=True)
            where = sketch.getPoint(geometry, point)
            first = sketch.addConstraint(Sketcher.Constraint("DistanceX", -1, 1, geometry, point, where.x))
            constraint = Sketcher.Constraint("DistanceY", -1, 1, geometry, point, where.y)
        elif kind == "tangent" and "point" in params:
            other = _other(sketch, _require(ctx, "other_geometry"), count=count)
            if 3 in (params.get("point"), params.get("other_point")):
                # BUG-2911: a centre or a B-spline pole is not on its curve; tangency joins curve ends
                raise GeometryError("tangent at a point joins two curve ends (1 or 2); a centre or a B-spline "
                                    "pole is not on its curve. Use coincident to put a point on a pole")
            point = _endpoint(_require(ctx, "point"), "point")
            other_point = _endpoint(_require(ctx, "other_point"), "other_point")
            constraint = Sketcher.Constraint("Tangent", geometry, point, other, other_point)
        else:
            other = _other(sketch, _require(ctx, "other_geometry"), count=count)
            constraint = Sketcher.Constraint(_GEOMETRIC[kind], geometry, other)
    elif kind in _DIMENSIONAL:
        if kind == "distance":
            value = to_mm(_require(ctx, "value"))
            constraint = Sketcher.Constraint("Distance", geometry, value)
        elif kind in {"radius", "diameter"}:
            if sketch.Geometry[geometry].TypeId in _ELLIPTIC:
                raise GeometryError(f"{kind} applies to circles and arcs; dimension an ellipse "
                                    "with major_radius or minor_radius")
            value = to_mm(_require(ctx, "value"))
            constraint = Sketcher.Constraint(kind.title(), geometry, value)
        elif kind in {"major_radius", "minor_radius"}:
            if sketch.Geometry[geometry].TypeId not in _ELLIPTIC:
                raise GeometryError(f"{kind} applies to an ellipse or arc of ellipse")
            value = to_mm(_require(ctx, "value"))
            problem = size_problem(kind, value)
            if problem:
                raise GeometryError(problem)
            axis = _ellipse_axis(sketch, geometry, major=kind == "major_radius")
            constraint = Sketcher.Constraint("Distance", axis, 2 * value)
        elif kind == "angle":
            # Sketcher stores angular constraints in radians, while the public
            # API accepts explicit angle quantities and the rest of FoamCAD
            # exposes degrees after conversion.
            angle = math.radians(to_deg(_require(ctx, "value")))
            if "other_geometry" in params:
                # P24-W1A2 (BUG-3105 T196): the angle between two lines, as the GUI's Angle tool makes it for
                # two selected edges; without other_geometry it stays the line's angle to the sketch X axis.
                other = _other(sketch, params["other_geometry"], count=count)
                constraint = Sketcher.Constraint("Angle", geometry, other, angle)
            else:
                constraint = Sketcher.Constraint("Angle", geometry, angle)
        else:
            native = "DistanceX" if kind == "distance_x" else "DistanceY"
            point = _endpoint(_require(ctx, "point"), "point", centre=True)
            value = to_mm(_require(ctx, "value"))
            if "other_geometry" in params:
                other = _other(sketch, params["other_geometry"], count=count)
                other_point = _endpoint(_require(ctx, "other_point"), "other_point", centre=True)
                constraint = Sketcher.Constraint(native, geometry, point, other, other_point, value)
            else:
                # Without a second point the distance is from the sketch origin.
                constraint = Sketcher.Constraint(native, geometry, point, value)
        problem = "" if axis is not None or kind == "angle" else datum_problem(sketch, constraint, kind, value)
        if problem:
            raise GeometryError(problem)
    else:
        raise GeometryError("constraint must be a supported geometric or dimensional type")

    if "name" in params:
        name = str(params["name"])
        if not name:
            raise GeometryError("constraint name must not be empty")

    if kind in {"horizontal", "vertical"}:
        from .sketch_turn import turn_line  # noqa: PLC0415 - BUG-5142

        turn_line(sketch, geometry, constraint.Type, sketch.Constraints)
    constraint_index = sketch.addConstraint(constraint)
    if "name" in params:
        name = str(params["name"])
        sketch.renameConstraint(constraint_index, name)
    ctx.modified.append(EntityRef("object", sketch.Name))
    _recompute(ctx, sketch)
    ctx.artifacts.append(
        OperationArtifact(
            kind="sketch_constraint",
            payload={"constraint_index": int(constraint_index), "constraint": kind, "sketch": sketch.Name,
                     # The ellipse's turn stays free; an angle on this line holds it.
                     **({"axis_line": axis} if axis is not None else {}),
                     # BUG-4866: a lock is two dimensions, constraint_index the second
                     **({"constraint_indices": [int(first), int(constraint_index)]} if first is not None else {}),
                     "status": _status(sketch)},
        )
    )


def delete_sketch_geometry(ctx: HandlerContext) -> None:
    """CAD.SKETCH.GEOMETRY.DELETE: delete geometry by index, with its constraints."""
    sketch = _sketch(ctx)
    value = _require(ctx, "geometry")
    values = value if isinstance(value, (list, tuple)) else [value]
    if not values:
        raise GeometryError("geometry must name at least one geometry index")
    count = int(getattr(sketch, "GeometryCount", 0))
    indices = sorted({_index(item, name="geometry", count=count) for item in values})
    before = edit_snapshot(sketch)
    sketch.delGeometries(indices)
    ctx.modified.append(EntityRef("object", sketch.Name))
    _recompute(ctx, sketch)
    ctx.artifacts.append(
        OperationArtifact(
            kind="sketch_geometry_deleted",
            payload={"geometry_indices": indices, "sketch": sketch.Name, **edit_changes(sketch, before),
                     "status": _status(sketch)},
        )
    )


def remove_sketch_constraint(ctx: HandlerContext) -> None:
    """CAD.SKETCH.CONSTRAINT.REMOVE: remove one existing constraint."""
    sketch = _sketch(ctx)
    value = _require(ctx, "constraint_index")
    count = int(getattr(sketch, "ConstraintCount", 0))
    index = _index(value, name="constraint_index", count=count)
    sketch.delConstraint(index)
    ctx.modified.append(EntityRef("object", sketch.Name))
    _recompute(ctx, sketch)
    ctx.artifacts.append(
        OperationArtifact(
            kind="sketch_constraint_removed",
            payload={"constraint_index": index, "sketch": sketch.Name, "status": _status(sketch)},
        )
    )


def _is_line(geometry) -> bool:
    return type(geometry).__name__ == "LineSegment"


#: Two ends this close (mm) meet: the corner is one corner even when no constraint joins them (BUG-4678).
_MEET = 1e-4


def corner_curves(sketch, geometry: int, position: int):
    """``(first, second, ref1, ref2)`` for the corner at end ``position`` (1 start, 2 end) of curve ``geometry``:
    the two curves whose ends meet there and a reference point on each, or None unless exactly two meet.

    BUG-4678: the Sketcher's own corner fillet takes only two lines joined by a constraint. Ends are matched by
    place here, so lines drawn end to end and a line meeting an arc are corners too. The Fillet dock's ghost and
    CAD.SKETCH.FILLET both read this.
    """
    at = sketch.getPoint(geometry, position)
    meeting = [index for index, curve in enumerate(sketch.Geometry)
               if hasattr(curve, "StartPoint") and min((curve.StartPoint - at).Length,
                                                       (curve.EndPoint - at).Length) < _MEET]
    if len(meeting) > 2:
        meeting = [index for index in meeting if not sketch.getConstruction(index)]
    if len(meeting) != 2:
        return None
    refs = []
    for index in meeting:
        curve = sketch.Geometry[index]
        if _is_line(curve):
            refs.append((curve.StartPoint + curve.EndPoint) * 0.5)
        else:   # a tenth of the way from the corner: the side of the arc the corner is on
            first, last = curve.FirstParameter, curve.LastParameter
            near_start = (curve.value(first) - at).Length < (curve.value(last) - at).Length
            refs.append(curve.value(first + (last - first) * (0.1 if near_start else 0.9)))
    return meeting[0], meeting[1], refs[0], refs[1]


def _joined(sketch, start, goal) -> bool:
    """Whether Coincident constraints already join two ends ((curve, end)), directly or through other points."""
    reached, pending = {start}, [start]
    while pending:
        here = pending.pop()
        for c in sketch.Constraints:
            pair = {(c.First, int(c.FirstPos)), (c.Second, int(c.SecondPos))}
            if c.Type == "Coincident" and here in pair:
                pending += pair - reached
                reached |= pair
    return goal in reached


def _corner_in_use(sketch, sides) -> bool:
    """Whether a constraint besides the joint itself holds the corner ``sides`` ([(line, end), (line, end)]), or the
    length of either line: a size, the origin, another curve, an equality."""
    lines = {line for line, _end in sides}
    for c in sketch.Constraints:
        at = {(c.First, int(c.FirstPos)), (c.Second, int(c.SecondPos)), (c.Third, int(c.ThirdPos))}
        if c.Type == "Coincident" and at >= set(sides):
            continue
        if at & set(sides):
            return True
        if c.Type in ("Distance", "DistanceX", "DistanceY", "Equal") and at & {(line, 0) for line in lines}:
            return True
    return False


def round_corner(sketch, first: int, second: int, ref1, ref2, radius: float):
    """Trim curves ``first`` and ``second`` to an arc of ``radius`` between them: ``(arc, corner)``, the arc's index
    and that of the construction point kept at the old corner (None when nothing was measured to it).

    BUG-4679: the sizes measured to the corner, and the lines' lengths, were deleted with it. They are carried to a
    construction point on both lines' extensions instead, so a 50 x 30 outline stays 50 x 30. BUG-4680: a locked
    (Block) curve was left untrimmed with a loose arc beside it; that is refused here. Raises ValueError where the
    Sketcher makes no arc.
    """
    Sketcher = __import__("Sketcher")
    keep = False
    curves = [sketch.Geometry[first], sketch.Geometry[second]]
    if all(_is_line(c) for c in curves):
        keep = True   # lines that cross or stop short: their lengths go, there is no old corner to keep
        ends = [(a, b) for a in (1, 2) for b in (1, 2)
                if (sketch.getPoint(first, a) - sketch.getPoint(second, b)).Length < _MEET]
        if ends:
            (end_a, end_b), = ends[:1]
            if not _joined(sketch, (first, end_a), (second, end_b)):
                sketch.addConstraint(Sketcher.Constraint("Coincident", first, end_a, second, end_b))
            keep = _corner_in_use(sketch, ((first, end_a), (second, end_b)))
    arc = int(sketch.GeometryCount)
    try:
        sketch.fillet(first, second, ref1, ref2, radius, True, keep)
    except Exception as exc:  # noqa: BLE001 - whatever the Sketcher raised, its text names curves by id
        raise ValueError("the Sketcher made no arc") from exc
    if int(sketch.GeometryCount) <= arc:
        raise GeometryError(f"fillet of curves {first + 1} and {second + 1} added no arc")  # BUG-4193: 1-based
    for index in (first, second):
        if min((sketch.getPoint(index, end) - sketch.getPoint(arc, side)).Length
               for end in (1, 2) for side in (1, 2)) > _MEET:
            raise GeometryError(f"curve {index + 1} is held by its constraints and cannot be trimmed; "
                                "remove its Block constraint first")
    return arc, (arc + 1 if int(sketch.GeometryCount) > arc + 1 else None)


#: The smallest sketch fillet: 1 um.
MIN_FILLET_RADIUS = 0.001


def sketch_fillet(ctx: HandlerContext) -> None:
    """CAD.SKETCH.FILLET: round sketch corners with an exact, driving radius.

    The native Sketcher fillet guesses its radius from the pick (TI-C-014).
    This takes the radius the user typed, rounds each named corner (a vertex
    given as ``[geometry, point]``) or the pair of ``edges`` picked near
    ``points``, and adds a Radius constraint to every new arc so the value is
    a real dimension.  All corners belong to the one command: one undo step.
    Both curves are trimmed (or carried on) to the arc; see `round_corner`.
    """
    FoamApp = _foamcad()
    Sketcher = __import__("Sketcher")
    sketch = _sketch(ctx)
    params = ctx.command.params
    radius = to_mm(_require(ctx, "radius"))
    if radius <= 0:
        raise GeometryError("fillet radius must be greater than zero")
    if radius < MIN_FILLET_RADIUS:  # BUG-5206: an arc of a few nm was made and reported done
        raise GeometryError(f"fillet radius {radius:g} mm is too small to make a fillet at this corner; "
                            f"give at least {MIN_FILLET_RADIUS:g} mm")
    count = int(getattr(sketch, "GeometryCount", 0))
    corners = params.get("corners") or ()
    edges = params.get("edges") or ()
    if bool(corners) == bool(edges):
        raise GeometryError("give either corners=[[geometry, point], ...] or edges=[g1, g2], not both or neither")

    jobs = []
    if corners:
        for number, corner in enumerate(corners):
            if not isinstance(corner, (list, tuple)) or len(corner) != 2:
                raise GeometryError(f"corner {number} must be [geometry, point]")
            jobs.append((_index(corner[0], name="corner geometry", count=count),
                         _endpoint(corner[1], "corner point")))
    else:
        if not isinstance(edges, (list, tuple)) or len(edges) != 2:
            raise GeometryError("edges must name exactly two geometry indices")
        first = _index(edges[0], name="edges[0]", count=count)
        second = _index(edges[1], name="edges[1]", count=count)
        if first == second:
            raise GeometryError("edges must name two different curves")
        points = _require(ctx, "points")
        if not isinstance(points, (list, tuple)) or len(points) != 2:
            raise GeometryError("points must hold one pick point per edge")
        jobs.append((first, second, _point(points[0], "points[0]", FoamApp),
                     _point(points[1], "points[1]", FoamApp)))

    def lines():
        return {index: geometry.EndPoint - geometry.StartPoint
                for index, geometry in enumerate(getattr(sketch, "Geometry", ()) or ())
                if type(geometry).__name__ == "LineSegment"}

    def arc_lengths():
        return {index: geometry.length() for index, geometry in enumerate(sketch.Geometry)
                if type(geometry).__name__ == "ArcOfCircle"}

    arcs, before = [], edit_snapshot(sketch)
    for job in jobs:
        directions, lengths = lines(), arc_lengths()
        pair = corner_curves(sketch, *job) if corners else job
        if pair is None:
            raise GeometryError(f"cannot fillet the corner at line {job[0] + 1}: exactly two curves must end there; "
                                f"to round two lines that cross, pick the lines")
        try:
            arc, _corner = round_corner(sketch, *pair, radius)
        except ValueError as exc:
            if corners:
                raise GeometryError(f"cannot fillet the corner at line {job[0] + 1} with radius {radius:g} mm: exactly two "
                                    f"curves must meet there at a shared point, and the radius must fit "
                                    f"both") from exc
            raise GeometryError(f"cannot fillet curves {job[0] + 1} and {job[1] + 1} with radius {radius:g} mm: the two lines "
                                f"must share a point (add a Coincident constraint between their ends) or cross, and "
                                f"the radius must fit both") from exc  # BUG-3604: the solver's own text was shown; BUG-4193: 1-based
        # Sketcher trims to the tangent points even when they fall beyond a
        # line's far end, which flips that line.  Such a radius does not fit.
        after = lines()
        for index, direction in directions.items():
            trimmed = after.get(index)
            if trimmed is None or trimmed.Length < 1e-7 or trimmed.dot(direction) <= 0:
                raise GeometryError(
                    f"radius {radius:g} mm does not fit at curves {pair[0] + 1} and {pair[1] + 1}: it would consume line "
                    f"{index + 1}")
        now = arc_lengths()
        for index in pair[:2]:  # BUG-4681: the same for an arc, which went past its far end and came out reversed
            if index in lengths and not 1e-4 < now.get(index, 0.0) < lengths[index] + math.pi * sketch.Geometry[index].Radius:
                raise GeometryError(f"radius {radius:g} mm does not fit at curves {pair[0] + 1} and {pair[1] + 1}: it "
                                    f"would consume arc {index + 1}")
        sketch.addConstraint(Sketcher.Constraint("Radius", arc, radius))
        arcs.append(arc)

    ctx.modified.append(EntityRef("object", sketch.Name))
    _recompute(ctx, sketch)
    ctx.artifacts.append(
        OperationArtifact(
            kind="sketch_fillet",
            payload={"arcs": arcs, "radius_mm": radius, "sketch": sketch.Name, **edit_changes(sketch, before)},
        )
    )
