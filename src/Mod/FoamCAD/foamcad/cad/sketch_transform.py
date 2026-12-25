# SPDX-License-Identifier: LGPL-2.1-or-later
"""SK-1 / SK-2: sketch move, rotate, scale, linear and circular pattern, and sketch text (headless parity).

The native Sketcher offers Translate, Rotate, Scale and Rectangular Array as interactive tools; these are
the facade operations for the same edits, so an agent or a script can do them without a viewport:

- ``CAD.SKETCH.MOVE``              move (or copy, with ``copy``) geometry by a vector
- ``CAD.SKETCH.ROTATE``            rotate (or copy) geometry about a point
- ``CAD.SKETCH.SCALE``             scale (or copy) geometry about a point
- ``CAD.SKETCH.PATTERN.LINEAR``    copies along one or two directions (columns and rows)
- ``CAD.SKETCH.PATTERN.CIRCULAR``  copies spaced round a centre
- ``CAD.SKETCH.TEXT``              the outlines of a string as sketch geometry (closed glyphs make regions);
                                   the string is kept on the sketch and ``edit`` rewrites it
- ``CAD.SKETCH.RECTANGLE``         a constrained rectangle by corner, centre, 3 points or centre + 2 points

Moves in place go through the Sketcher's own ``addMove`` and keep every constraint. Rotate and scale in place
rebuild the geometry (the Sketcher has no in-place API for them): constraints among the moved geometry that a
rotation or scale cannot break are carried over (in place with their names and formulas), dimensions are scaled
with the geometry, and the count of
constraints that could not be carried (to geometry outside the selection, or horizontal/vertical after a turn)
is reported. Every operation recomputes once and reports the sketch status (degrees of freedom) like the
other sketch edits.
"""

from __future__ import annotations

import math
import os
from uuid import uuid4

from ..facade.dispatch import HandlerContext
from .handlers import GeometryError, _foamcad, _recompute
from .sketch_edit import _HELD_TOLERANCE, _count, _finish, _indices, blocked, held_by, record_geometry, refuse_parameter
from .sketch_datum import size_problem
from .sketch_operations import _point, _require, _sketch
from .units import to_deg, to_mm, to_scalar

_TOL = 1e-9

#: Constraints a rigid turn or a uniform scale keeps true, so they carry over to the rebuilt geometry.
_CARRY_ALWAYS = ("Coincident", "Tangent", "Parallel", "Perpendicular", "Equal", "PointOnObject", "Symmetric",
                 "Angle", "Block")
#: Dimensions that follow a uniform scale (value x factor) and survive a turn unchanged.
_CARRY_SIZE = ("Distance", "Radius", "Diameter")
#: Constraints tied to the sketch axes: lost when geometry turns.
_AXIS_BOUND = ("Horizontal", "Vertical", "DistanceX", "DistanceY")
#: Every dimension in mm.
_SIZES = _CARRY_SIZE + ("DistanceX", "DistanceY")


def _vector2(ctx, name, default=(0.0, 0.0)):
    FoamApp = _foamcad()
    if name not in ctx.command.params or ctx.command.params[name] is None:
        return FoamApp.Vector(default[0], default[1], 0)
    return _point(ctx.command.params[name], name, FoamApp)


def _refs(constraint):
    """Geometry indices a constraint refers to (-1 and below are the sketch's own axes)."""
    out = []
    for field in ("First", "Second", "Third"):
        value = getattr(constraint, field, -2000)
        if value != -2000:
            out.append(value)
    return out


def _clone(constraint, mapping, value):
    """A new Sketcher.Constraint like ``constraint`` on the mapped geometry (the API has no copy method)."""
    Sketcher = __import__("Sketcher")
    args = [constraint.Type]
    for geo, pos in ((constraint.First, constraint.FirstPos), (constraint.Second, constraint.SecondPos),
                     (constraint.Third, constraint.ThirdPos)):
        if geo == -2000:
            continue
        args.append(mapping.get(geo, geo))
        if pos:
            args.append(pos)
    if constraint.Type in ("Distance", "DistanceX", "DistanceY", "Radius", "Diameter", "Angle"):
        args.append(constraint.Value if value is None else value)
    return Sketcher.Constraint(*args)


def _formulas(sketch) -> dict:
    """{"Constraints.width" or "Constraints[3]": expression} of ``sketch``."""
    return {path.lstrip("."): text for path, text in sketch.ExpressionEngine if "Constraints" in path}


def _restore(sketch, clones, formulas, scale_by) -> None:
    """BUG-4843: give each (number, old number, old constraint) clone of an edit in place its name and formula back."""
    for number, _old, constraint in clones:
        if constraint.Name:
            sketch.renameConstraint(number, constraint.Name)
    for number, old, constraint in clones:
        text = formulas.get(f"Constraints.{constraint.Name}") or formulas.get(f"Constraints[{old}]")
        if not text:
            continue
        if constraint.Type in _SIZES and scale_by != 1.0:
            # "width / 2" follows the scaled width by itself; "10 mm" does not
            value = sketch.evalExpression(text)
            if abs(float(getattr(value, "Value", value)) - constraint.Value * scale_by) > 1e-6:
                text = f"({text}) * {scale_by!r}"
        sketch.setExpression(f"Constraints[{number}]", text)  # a name such as "h" is no path


def _carry(sketch, mapping, *, scale_by=1.0, turned=False, moved=None):
    """Re-add the constraints among ``mapping`` (old geometry index -> new) that the transform keeps true.

    ``moved`` = (constraints, formulas) read before the originals were deleted, for an edit in place: those
    constraints get their names and formulas back; the constraints of a copy have neither.

    Returns (carried, dropped): how many were re-added, how many referred to geometry outside the selection
    or cannot survive the transform. Fails soft: if the carried set over-constrains the sketch it is removed
    again and every one counts as dropped.
    """
    carried, dropped, added = 0, 0, []
    constraints, formulas = moved or (list(sketch.Constraints), {})
    for old, constraint in enumerate(constraints):
        refs = _refs(constraint)
        if not refs or not any(ref in mapping for ref in refs):
            continue
        inside = all(ref in mapping for ref in refs)
        kind = constraint.Type
        keeps = kind in _CARRY_ALWAYS or kind in _CARRY_SIZE or (kind in _AXIS_BOUND and not turned)
        if kind == "Angle" and turned and getattr(constraint, "Second", -2000) == -2000:
            keeps = False  # a line's angle to the sketch X axis changes when it turns
        if not inside or not keeps:
            dropped += 1
            continue
        value = constraint.Value * scale_by if kind in _SIZES else None
        number = sketch.addConstraint(_clone(constraint, mapping, value))
        if kind in _SIZES or kind == "Angle":
            sketch.setLabelDistance(number, constraint.LabelDistance * scale_by)
            sketch.setLabelPosition(number, constraint.LabelPosition * (1.0 if kind == "Angle" else scale_by))
            if not constraint.Driving:
                sketch.setDriving(number, False)
        if not constraint.IsActive:
            sketch.setActive(number, False)
        added.append((number, old, constraint))
        carried += 1
    if added:
        from .sketch_edit import sketch_status  # noqa: PLC0415

        sketch.solve()  # a reference dimension was redundant until it was made a reference
        if sketch_status(sketch)["state"] == "over":
            for number, _old, _constraint in reversed(added):
                sketch.delConstraint(number)
            return 0, carried + dropped
        if moved:
            _restore(sketch, added, formulas, scale_by)
    return carried, dropped


def _rotated(geometry, centre, degrees):
    FoamApp = _foamcad()
    zero = FoamApp.Vector(0, 0, 0)
    geometry.translate(FoamApp.Vector(-centre.x, -centre.y, 0))
    geometry.rotate(FoamApp.Placement(zero, FoamApp.Rotation(FoamApp.Vector(0, 0, 1), degrees), zero))
    geometry.translate(FoamApp.Vector(centre.x, centre.y, 0))


def _rebuild(ctx, sketch, sources, transform, *, copy, kind, scale_by=1.0, turned=False, **payload):
    """Add transformed copies of ``sources`` and carry constraints; unless ``copy``, they replace the originals."""
    geometries, flags = [], []
    for index in sources:
        geometry = sketch.Geometry[index].copy()
        try:
            transform(geometry)
        except Exception as exc:  # noqa: BLE001 - OCC's reason is the message
            raise GeometryError(f"cannot {kind} geometry {index} ({type(geometry).__name__}): {exc}") from exc
        geometries.append(geometry)
        flags.append(bool(sketch.getConstruction(index)))
    moved = None
    if not copy:  # the originals go first, so their names, formulas and ids are free for what replaces them
        moved = (list(sketch.Constraints), _formulas(sketch))
        ids = [sketch.getGeometryId(index) for index in sources]
        sketch.delGeometries(sources)
    created = [int(sketch.addGeometry(geometry, flag)) for geometry, flag in zip(geometries, flags)]
    if not copy:
        for index, number in zip(created, ids):
            sketch.setGeometryId(index, number)
    mapping = dict(zip(sources, created))
    # Constraints among the moved geometry follow it; the originals of a copy keep theirs.
    carried, dropped = _carry(sketch, mapping, scale_by=scale_by, turned=turned, moved=moved)
    _finish(ctx, sketch, f"sketch_{kind}", source=sources, created=created, copy=bool(copy),
            constraints_carried=carried, constraints_dropped=dropped, **payload)


def _copy_flag(ctx) -> bool:
    return bool(ctx.command.params.get("copy", False))


# ------------------------------------------------------------------- move


def _defining_points(sketch, indices) -> dict:
    """{index: {position: point}}: the start, end and centre of each curve, those it has (a point: itself)."""
    curves = sketch.Geometry
    return {index: {pos: getattr(curves[index], name) for pos, name in enumerate(("StartPoint", "EndPoint", "Center"), 1)
                    if hasattr(curves[index], name)} or {1: sketch.getPoint(index, 1)} for index in indices}


def move_sketch_geometry(ctx: HandlerContext) -> None:
    """CAD.SKETCH.MOVE: move geometry by ``delta`` [dx, dy] (a copy, ``copies`` times, with ``copy``).

    A move in place that constraints do not allow is refused."""
    sketch = _sketch(ctx)
    sources = _indices(ctx, sketch)
    FoamApp = _foamcad()
    delta = _point(_require(ctx, "delta"), "delta", FoamApp)
    if delta.Length < _TOL:
        raise GeometryError("move distance must not be zero")
    copies = int(ctx.command.params.get("copies", 1) or 1)
    if copies < 1:
        raise GeometryError("copies must be at least 1")
    _recompute(ctx, sketch)
    if not _copy_flag(ctx):
        before, start = _defining_points(sketch, sources), sketch.Geometry

        def held_back():
            after = _defining_points(sketch, sources)
            return [index for index in sources if any((new - old - delta).Length > _HELD_TOLERANCE
                                                      for old, new in zip(before[index].values(), after[index].values()))]

        held = sorted(blocked(sketch) & set(sources))
        if not held:
            record_geometry(sketch)
            sketch.addMove(sources, delta)
            sketch.solve()
            if held_back():  # BUG-4857: put back or bent by what is joined to it. Drag its points instead, as the
                sketch.Geometry = start                                  # mouse does, so that the rest follows
                sketch.solve()
                try:
                    sketch.moveGeometries([(index, pos) for index in sources for pos in before[index]], delta, True)
                except ValueError:
                    pass  # the solver found no such place; held as it stands
            held = held_back()
        if held:
            raise GeometryError(f"geometry {', '.join(map(str, held))} is held by its constraints and cannot move by "
                                f"({delta.x:g}, {delta.y:g}): {held_by(sketch, held)}; change or remove what holds it "
                                "first")
        _finish(ctx, sketch, "sketch_move", source=sources, created=[], copy=False,
                delta_mm=[delta.x, delta.y])
        return
    created = []
    for step in range(1, copies + 1):
        result = sketch.addCopy(sources, FoamApp.Vector(delta.x * step, delta.y * step, 0), False)
        created.extend(int(i) for i in (result if isinstance(result, (list, tuple)) else [result]))
    created = list(range(_count(ctx, sketch) - len(created), _count(ctx, sketch)))
    _finish(ctx, sketch, "sketch_move", source=sources, created=created, copy=True, copies=copies,
            delta_mm=[delta.x, delta.y])


# ----------------------------------------------------------------- rotate


def rotate_sketch_geometry(ctx: HandlerContext) -> None:
    """CAD.SKETCH.ROTATE: turn geometry by ``angle`` about ``centre`` (origin by default); ``copy`` keeps the original."""
    sketch = _sketch(ctx)
    sources = _indices(ctx, sketch)
    angle = to_deg(_require(ctx, "angle"))
    if abs(angle) < _TOL:
        raise GeometryError("rotation angle must not be zero")
    centre = _vector2(ctx, "centre")
    _recompute(ctx, sketch)
    _rebuild(ctx, sketch, sources, lambda g: _rotated(g, centre, angle), copy=_copy_flag(ctx), kind="rotate",
             turned=abs(math.sin(math.radians(angle) / 2)) > 1e-9, angle_deg=angle, centre_mm=[centre.x, centre.y])


# ------------------------------------------------------------------ scale


def scale_sketch_geometry(ctx: HandlerContext) -> None:
    """CAD.SKETCH.SCALE: scale geometry uniformly by ``factor`` about ``centre``; ``copy`` keeps the original."""
    sketch = _sketch(ctx)
    sources = _indices(ctx, sketch)
    FoamApp = _foamcad()
    factor = to_scalar(_require(ctx, "factor"), bare_ok=True)
    if not factor > 0:
        raise GeometryError("scale factor must be greater than zero")
    if abs(factor - 1.0) < _TOL:
        raise GeometryError("scale factor 1 changes nothing")
    centre = _vector2(ctx, "centre")
    if factor < 1:
        for index in sources:
            curve = sketch.Geometry[index]
            size = min([curve.length()] + [getattr(curve, name) for name in ("Radius", "MinorRadius")
                                           if hasattr(curve, name)]) if hasattr(curve, "length") else None
            problem = size_problem(f"geometry {index}:", size * factor) if size is not None else ""
            if problem:
                raise GeometryError(problem)
    if not _copy_flag(ctx):  # F-4-6: a parameter would put its own value back at the next rebuild
        for constraint in sketch.Constraints:
            refs = _refs(constraint)
            if constraint.Type in _SIZES and refs and all(ref in sources for ref in refs):
                refuse_parameter(ctx.regions, sketch, constraint.Name)
    _recompute(ctx, sketch)
    _rebuild(ctx, sketch, sources, lambda g: g.scale(FoamApp.Vector(centre.x, centre.y, 0), factor),
             copy=_copy_flag(ctx), kind="scale", scale_by=factor, factor=factor, centre_mm=[centre.x, centre.y])


# --------------------------------------------------------------- patterns


def pattern_linear_sketch(ctx: HandlerContext) -> None:
    """CAD.SKETCH.PATTERN.LINEAR: ``count`` columns spaced by ``spacing`` [dx, dy], optionally ``rows`` of them.

    Rows step by ``row_spacing`` (default: the column spacing turned a quarter turn left). ``count`` includes
    the original. Copies keep the constraints among the copied geometry. ``parametric`` makes the native
    Sketcher array (construction spacing lines tied by constraints: edit the first one's length and every copy
    follows); ``clone`` also holds each copy Equal to its seed.
    """
    sketch = _sketch(ctx)
    sources = _indices(ctx, sketch)
    FoamApp = _foamcad()
    params = ctx.command.params
    count = _require(ctx, "count")
    rows = params.get("rows", 1)
    for name, value in (("count", count), ("rows", rows)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise GeometryError(f"{name} must be a whole number of at least 1")
    if count * rows < 2:
        raise GeometryError("a pattern needs at least 2 instances: raise count or rows")
    if count * rows > 2000:
        raise GeometryError(f"{count * rows} instances is more than the 2000 a sketch pattern allows")
    spacing = _point(_require(ctx, "spacing"), "spacing", FoamApp)
    if spacing.Length < _TOL:
        raise GeometryError("spacing must not be zero")
    if params.get("row_spacing") is not None:
        row_step = _point(params["row_spacing"], "row_spacing", FoamApp)
        if row_step.Length < _TOL:
            raise GeometryError("row_spacing must not be zero")
    else:
        row_step = FoamApp.Vector(-spacing.y, spacing.x, 0)
    parametric = bool(params.get("parametric", False))
    clone = bool(params.get("clone", False))
    if clone and not parametric:
        raise GeometryError("clone applies to a parametric pattern; pass parametric=true with it")
    _recompute(ctx, sketch)
    first = _count(ctx, sketch)
    if parametric:
        # BUG-803: the native Sketcher array, the same one its Rectangular Array tool makes: construction lines
        # join the instances with Equal / Parallel / Perpendicular constraints, so changing the length of the
        # first one moves every copy; with clone the copies are also held Equal to the seed geometry.
        cross_ = spacing.x * row_step.y - spacing.y * row_step.x
        dot_ = spacing.x * row_step.x + spacing.y * row_step.y
        if rows > 1 and (abs(dot_) > 1e-9 * spacing.Length * row_step.Length or cross_ <= 0):
            raise GeometryError("a parametric pattern steps its rows square to the columns, a quarter turn left: "
                                "leave row_spacing out or give one perpendicular to spacing (to its left)")
        # addRectangularArray steps its rows a quarter turn right for a positive scale: negate for the left
        perpscale = -row_step.Length / spacing.Length if rows > 1 else 1.0
        sketch.addRectangularArray(sources, FoamApp.Vector(spacing.x, spacing.y, 0), clone, count, rows, True,
                                   perpscale)
    else:
        for row in range(rows):
            for column in range(count):
                if row == 0 and column == 0:
                    continue
                offset = FoamApp.Vector(spacing.x * column + row_step.x * row,
                                        spacing.y * column + row_step.y * row, 0)
                sketch.addCopy(sources, offset, False)
    created = list(range(first, _count(ctx, sketch)))
    _finish(ctx, sketch, "sketch_pattern_linear", source=sources, created=created, count=count, rows=rows,
            instances=count * rows, spacing_mm=[spacing.x, spacing.y], row_spacing_mm=[row_step.x, row_step.y],
            parametric=parametric, clone=clone,
            spacing_lines=[i for i in created if sketch.getConstruction(i)] if parametric else [])


def _polar_parametric(sketch, sources, centre, count, step) -> str:
    """BUG-803: a polar array held by constraints, so one named Angle constraint (PolarStep) drives every copy.

    Returns that constraint's name: PolarStep, or PolarStep2, PolarStep3... for a further array in the sketch.

    The Sketcher has no polar-array API, so this builds the equivalent: a construction point at the centre
    and, for each defining point of each source (line ends, circle/arc centre, arc ends), one construction
    radius line per instance. Each radius line is tied to the previous instance's by an Angle constraint whose
    value is the expression ``Constraints.PolarStep``, and by Equal where the distance from the centre must be
    kept. Circles and arcs also stay Equal in radius to their seed. Lines, circles and circular arcs only.
    """
    import Part
    import Sketcher
    FoamApp = _foamcad()
    if abs(step) > 180.0 + 1e-9:
        raise GeometryError(f"a parametric polar array needs a step of at most 180 degrees (this one is "
                            f"{step:g}); use more instances or turn parametric off")
    plan = []
    for index in sources:
        kind = type(sketch.Geometry[index]).__name__
        if kind == "LineSegment":
            plan.append((index, [(1, True), (2, True)], False))
        elif kind == "Circle":
            plan.append((index, [(3, True)], True))
        elif kind == "ArcOfCircle":
            plan.append((index, [(3, True), (1, False), (2, False)], True))
        else:
            raise GeometryError(f"a parametric polar array holds lines, circles and circular arcs; geometry "
                                f"{index} is a {kind} (turn parametric off to copy it)")
    taken = {constraint.Name for constraint in getattr(sketch, "Constraints", ())}  # BUG-4844
    step_name, number = "PolarStep", 2
    while step_name in taken:
        step_name, number = f"PolarStep{number}", number + 1
    first = sketch.GeometryCount
    constraints_before = sketch.ConstraintCount
    hub_pt = FoamApp.Vector(centre.x, centre.y, 0)
    hub = sketch.addGeometry(Part.Point(hub_pt), True)
    if abs(centre.x) < 1e-9 and abs(centre.y) < 1e-9:
        sketch.addConstraint(Sketcher.Constraint("Coincident", hub, 1, -1, 1))
    else:
        sketch.addConstraint(Sketcher.Constraint("DistanceX", -1, 1, hub, 1, centre.x))
        sketch.addConstraint(Sketcher.Constraint("DistanceY", -1, 1, hub, 1, centre.y))

    def radius_line(geo, pos):
        point = sketch.getPoint(geo, pos)
        line = sketch.addGeometry(Part.LineSegment(hub_pt, FoamApp.Vector(point.x, point.y, 0)), True)
        sketch.addConstraint(Sketcher.Constraint("Coincident", line, 1, hub, 1))
        sketch.addConstraint(Sketcher.Constraint("Coincident", line, 2, geo, pos))
        return line

    previous = {}
    for index, points, _round in plan:
        for pos, _full in points:
            if (sketch.getPoint(index, pos) - hub_pt).Length < 1e-9:
                raise GeometryError(f"geometry {index} has a defining point on the centre; move the centre or "
                                    "turn parametric off")
            previous[(index, pos)] = radius_line(index, pos)
    seeds = dict(previous)
    named = False
    for number in range(1, count):
        for index, points, is_round in plan:
            geometry = sketch.Geometry[index].copy()
            _rotated(geometry, hub_pt, step * number)
            copy = sketch.addGeometry(geometry, bool(sketch.getConstruction(index)))
            if is_round:
                sketch.addConstraint(Sketcher.Constraint("Equal", index, copy))
            for pos, full in points:
                line = radius_line(copy, pos)
                before = previous[(index, pos)]
                if full:
                    sketch.addConstraint(Sketcher.Constraint("Equal", before, line))
                angle = sketch.addConstraint(Sketcher.Constraint("Angle", before, 1, line, 1, math.radians(step)))
                if not named:
                    sketch.renameConstraint(angle, step_name)
                    named = True
                else:
                    sketch.setExpression(f"Constraints[{angle}]", f"Constraints.{step_name}")
                previous[(index, pos)] = line
    if sketch.solve() != 0:
        for number in range(sketch.ConstraintCount - 1, constraints_before - 1, -1):
            sketch.delConstraint(number)
        sketch.delGeometries(list(range(first, sketch.GeometryCount)))
        raise GeometryError("the parametric polar array could not be solved against the sketch's existing "
                            "constraints; turn parametric off or free the seed geometry")

    # Editing PolarStep must re-space the copies about the seed, not swing the whole array: pin each seed
    # radius line to its own direction. A seed already fixed by the user's constraints makes the pin
    # redundant or conflicting, so a pin that does not solve cleanly is taken back out.
    for seed_line in seeds.values():
        geo = sketch.Geometry[seed_line]
        direction = math.atan2(geo.EndPoint.y - geo.StartPoint.y, geo.EndPoint.x - geo.StartPoint.x)
        pin = sketch.addConstraint(Sketcher.Constraint("Angle", -1, 1, seed_line, 1, direction))
        if sketch.solve() != 0:
            sketch.delConstraint(pin)
            sketch.solve()
    return step_name


def pattern_circular_sketch(ctx: HandlerContext) -> None:
    """CAD.SKETCH.PATTERN.CIRCULAR: ``count`` instances round ``centre``; 360 deg spreads them evenly.

    ``angle`` is the total sweep: with 360 the copies are ``angle / count`` apart, with less the last copy sits
    at ``angle`` (so ``count - 1`` steps). ``count`` includes the original.
    """
    sketch = _sketch(ctx)
    sources = _indices(ctx, sketch)
    count = _require(ctx, "count")
    if isinstance(count, bool) or not isinstance(count, int) or count < 2:
        raise GeometryError("count must be a whole number of at least 2 (it includes the original)")
    if count > 2000:
        raise GeometryError(f"{count} instances is more than the 2000 a sketch pattern allows")
    angle = 360.0 if ctx.command.params.get("angle") is None else to_deg(ctx.command.params["angle"])
    if abs(angle) < _TOL or abs(angle) > 360.0 + _TOL:
        raise GeometryError("angle must be between 0 and 360 degrees (not zero)")
    centre = _vector2(ctx, "centre")
    full = abs(abs(angle) - 360.0) < 1e-9
    step = angle / count if full else angle / (count - 1)
    _recompute(ctx, sketch)
    first = _count(ctx, sketch)
    if ctx.command.params.get("parametric", False):
        step_name = _polar_parametric(sketch, sources, centre, count, step)
        created = list(range(first, _count(ctx, sketch)))
        _finish(ctx, sketch, "sketch_pattern_circular", source=sources, created=created, count=count,
                angle_deg=angle, step_deg=step, centre_mm=[centre.x, centre.y], parametric=True,
                step_constraint=step_name)
        return
    carried = dropped = 0
    for number in range(1, count):
        degrees = step * number
        added = _count(ctx, sketch)
        for index in sources:
            geometry = sketch.Geometry[index].copy()
            _rotated(geometry, centre, degrees)
            sketch.addGeometry(geometry, bool(sketch.getConstruction(index)))
        mapping = {old: added + k for k, old in enumerate(sources)}
        c, d = _carry(sketch, mapping, turned=abs(math.sin(math.radians(degrees) / 2)) > 1e-9)
        carried += c
        dropped += d
    created = list(range(first, _count(ctx, sketch)))
    _finish(ctx, sketch, "sketch_pattern_circular", source=sources, created=created, count=count,
            angle_deg=angle, step_deg=step, centre_mm=[centre.x, centre.y], constraints_carried=carried,
            constraints_dropped=dropped)


# ------------------------------------------------------------------- text

_BUNDLED_FONT = ("Mod", "TechDraw", "Resources", "fonts", "osifont-lgpl3fe.ttf")


def resolve_font(name):
    """(directory with trailing separator, file name) of ``name``: a path, a file in the system fonts, or the bundled font."""
    FoamApp = _foamcad()
    if not name:
        path = os.path.join(FoamApp.getResourceDir(), *_BUNDLED_FONT)
    elif os.path.isfile(str(name)):
        path = str(name)
    else:
        candidates = [os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts", str(name)),
                      os.path.join(FoamApp.getResourceDir(), "Mod", "TechDraw", "Resources", "fonts", str(name))]
        found = [c for c in candidates if os.path.isfile(c)]
        if not found:
            raise GeometryError(f"font {name!r} was not found; give the full path of a .ttf or .otf file, or "
                                "leave font empty for the bundled osifont")
        path = found[0]
    if not os.path.isfile(path):
        raise GeometryError(f"font file {path} does not exist")
    return os.path.dirname(path) + os.sep, os.path.basename(path)


def _edge_geometry(edge, FoamApp, Part):
    curve = edge.Curve
    if type(curve).__name__ == "Line":
        return Part.LineSegment(edge.Vertexes[0].Point, edge.Vertexes[-1].Point)
    spline = edge.toNurbs().Edges[0].Curve if type(curve).__name__ != "BSplineCurve" else curve.copy()
    spline = spline.copy()
    if abs(spline.FirstParameter - edge.FirstParameter) > 1e-12 or abs(spline.LastParameter - edge.LastParameter) > 1e-12:
        spline.segment(edge.FirstParameter, edge.LastParameter)
    return spline


#: BUG-800: the sketch property that keeps each text's string and settings, so it stays editable.
TEXT_PROPERTY = "FoamCADText"


def text_groups(sketch) -> list:
    """The texts CAD.SKETCH.TEXT put in ``sketch``: [{text, height, font, tracking, position, angle, mark, ids}]."""
    import json  # noqa: PLC0415

    raw = getattr(sketch, TEXT_PROPERTY, "") or ""
    try:
        groups = json.loads(raw) if raw else []
    except ValueError:
        return []
    return groups if isinstance(groups, list) else []


def _store_groups(sketch, groups) -> None:
    import json  # noqa: PLC0415

    if not hasattr(sketch, TEXT_PROPERTY):
        sketch.addProperty("App::PropertyString", TEXT_PROPERTY, "FoamCAD",
                           "Texts made by CAD.SKETCH.TEXT (string, height, font, position, geometry ids); "
                           "CAD.SKETCH.TEXT with edit=N rewrites text N", 0)
        sketch.setEditorMode(TEXT_PROPERTY, 1)
    setattr(sketch, TEXT_PROPERTY, json.dumps(groups))


def _letters(sketch, record) -> dict:
    """{index of a curve: its number in text ``record``} for the letters; refused when they cannot be told (BUG-4828).

    A letter has both the geometry id in the record (saved with the file, unlike a geometry Tag) and the text's
    mark: a copy of a letter shares only the mark, a curve drawn after a letter was deleted may get only its id.
    The window's Move, Rotate and Scale replace the curves by new ones with neither: those are known by their shape.
    """
    if "ids" not in record:
        raise GeometryError(f"the text {record.get('text')!r} was saved by an older version of FoamCAD, which did not "
                            f"record which curves are its letters; delete the old letters from {sketch.Name} and add "
                            "the text as a new one")
    ids, found = {number: n for n, number in enumerate(record["ids"])}, {}
    for index, geometry in enumerate(sketch.Geometry):
        if sketch.getGeometryId(index) in ids and geometry.hasExtensionOfName(TEXT_PROPERTY) \
                and geometry.getExtensionOfName(TEXT_PROPERTY).Value == record["mark"]:
            found[index] = ids[sketch.getGeometryId(index)]
    found = found or _letters_by_shape(sketch, record)
    if not found:
        raise GeometryError(f"the letters of the text {record.get('text')!r} are no longer in {sketch.Name}; add the "
                            "text as a new one")
    return found


def glyph_wires(text, directory, font, height, tracking=0.0):
    """The outline wires of ``text`` at capital height ``height`` mm, at the origin (also the GUI's preview)."""
    Part = __import__("Part")
    try:
        # "height" is the height of a capital letter: size the font by what a capital H measures at size 1.
        probe = [w for g in Part.makeWireString("H", directory, font, 1.0, 0.0) for w in g]
        cap = max(w.BoundBox.YLength for w in probe) if probe else 0.0
        size = float(height) / cap if cap > 1e-6 else float(height)
        glyphs = Part.makeWireString(text, directory, font, size, float(tracking))
    except Exception as exc:  # noqa: BLE001
        raise GeometryError(f"cannot read font {font}: {exc}") from exc
    wires = [wire for glyph in glyphs for wire in glyph]
    if not wires:
        raise GeometryError(f"{text!r} has no outlines in font {font} (spaces only?)")
    return wires


def _letter_curves(wires, position, angle) -> list:
    """The curves of the outlines ``wires``, one list for each, put at ``position`` and turned by ``angle``."""
    FoamApp = _foamcad()
    Part = __import__("Part")
    out = []
    for wire in wires:
        curves = []
        for edge in wire.OrderedEdges:
            geometry = _edge_geometry(edge, FoamApp, Part)
            geometry.translate(position)
            if abs(angle) > _TOL:
                _rotated(geometry, position, angle)
            curves.append(geometry)
        out.append(curves)
    return out


def _recorded_points(record) -> list:
    """Start, middle and end of each curve of text ``record`` where it was written, as complex numbers."""
    directory, font = resolve_font(record.get("font_arg"))
    wires = glyph_wires(record["text"], directory, font, record["height"], record.get("tracking", 0.0))
    position = _foamcad().Vector(record["position"][0], record["position"][1], 0)
    return [_three_points(g) for curves in _letter_curves(wires, position, record.get("angle", 0.0)) for g in curves]


def _three_points(curve) -> list:
    first, last = curve.FirstParameter, curve.LastParameter
    return [complex(p.x, p.y) for p in map(curve.value, (first, (first + last) / 2, last))]


def _fit(before, after):
    """``(a, b, off)``: the shift, turn and size a * z + b that takes the points *before* nearest to *after*, and how
    far the worst point is off. A few points that were pulled away do not bend the answer."""
    a, b = 1 + 0j, 0j
    pairs = list(zip(before, after))
    used = pairs
    for _round in range(8):
        zm, wm = sum(z for z, _w in used) / len(used), sum(w for _z, w in used) / len(used)
        spread = sum(abs(z - zm) ** 2 for z, _w in used)
        if spread < _TOL:
            break
        a = sum((w - wm) * (z - zm).conjugate() for z, w in used) / spread
        b = wm - a * zm
        off = [abs(a * z + b - w) for z, w in pairs]
        limit = max(1e-6, 2 * sorted(off)[len(off) // 2])
        kept = [pair for pair, distance in zip(pairs, off) if distance <= limit]
        if len(kept) == len(used):
            break
        used = kept
    return a, b, max(abs(a * z + b - w) for z, w in pairs)


def _letters_by_shape(sketch, record) -> dict:
    """The letters of ``record`` among the curves without a text's mark: one run of curves of its shape, or {}."""
    try:
        recorded = _recorded_points(record)
    except GeometryError:
        return {}
    plain = [index for index, g in enumerate(sketch.Geometry)
             if type(g).__name__ in ("LineSegment", "BSplineCurve") and not g.hasExtensionOfName(TEXT_PROPERTY)]
    points = {index: _three_points(sketch.Geometry[index]) for index in plain} if len(plain) >= len(recorded) else {}
    near = 1e-3 * record["height"]
    for start in range(len(points) - len(recorded) + 1):
        run = plain[start:start + len(recorded)]
        for some in (2, len(recorded)):  # two curves first: nearly every wrong start ends there
            a, _b, off = _fit([p for three in recorded[:some] for p in three],
                              [p for index in run[:some] for p in points[index]])
            if off > near * max(abs(a), 1e-3):
                break
        else:
            return {index: n for n, index in enumerate(run)}
    return {}


def text_now(sketch, record) -> tuple:
    """``(record, note)``: text ``record`` with the position, angle, height and tracking its letters have now.

    The record keeps the settings the text was written with; moving, turning and scaling change the curves only
    (F-4-3). A text that was not moved keeps its exact numbers. ``note`` says what could not be read, or ''.
    """
    try:
        letters = _letters(sketch, record)
    except GeometryError:
        return record, ""  # write_text refuses, with this reason
    try:
        recorded = _recorded_points(record)
    except GeometryError as exc:
        return record, f"the place of the text {record['text']!r} could not be read from its letters: {exc}"
    pairs = [(recorded[n], _three_points(sketch.Geometry[index])) for index, n in letters.items() if n < len(recorded)]
    if not pairs:
        return record, ""
    a, b, off = _fit([p for old, _new in pairs for p in old], [p for _old, new in pairs for p in new])
    size = abs(a)
    changed = off > 1e-3 * record["height"] * max(size, 1e-3) or len(recorded) != len(record["ids"])
    note = f"the letters of the text {record['text']!r} were changed in shape; they are written new" if changed else ""
    was = complex(*record["position"])
    if size < _TOL or (abs(a - 1) * abs(record["height"]) < 1e-6 and abs(a * was + b - was) < 1e-6):
        return record, note
    place = a * was + b
    angle = record.get("angle", 0.0) + math.degrees(math.atan2(a.imag, a.real))
    if abs(angle) > 360:
        angle = math.remainder(angle, 360)
    return {**record, "position": [round(place.real, 9), round(place.imag, 9)], "angle": round(angle, 9),
            "height": round(record["height"] * size, 9), "tracking": round(record.get("tracking", 0.0) * size, 9)}, note


def write_text(sketch, old, text, height, tracking, position, angle, font_name, recompute=None):
    """Write the outlines of ``text`` into ``sketch`` (replacing the geometry of record ``old`` when given).

    Returns (created indices, wires, joins, constraints dropped, font file, record dict). Shared by
    CAD.SKETCH.TEXT and by the SketchText annotation, whose Text property edits the sketch live (BUG-800).
    """
    Part = __import__("Part")
    Sketcher = __import__("Sketcher")
    directory, font = resolve_font(font_name)
    wires = glyph_wires(text, directory, font, height, tracking)
    if recompute is not None:
        recompute()
    dropped = 0
    mark = uuid4().hex
    if old:
        doomed = list(_letters(sketch, old))
        inside = set(doomed)
        dropped = sum(1 for c in sketch.Constraints if any(r in inside for r in _refs(c))
                      and not all(r in inside for r in _refs(c)))
        sketch.delGeometries(doomed)
    first = sketch.GeometryCount
    counts, outlines = [], []
    for curves in _letter_curves(wires, position, angle):
        counts.append(len(outlines))
        for geometry in curves:
            geometry.setExtension(Part.GeometryStringExtension(mark, TEXT_PROPERTY))
            outlines.append(geometry)
    # F-16-12: in one call; one call per curve copies the whole sketch each time
    ids = [int(i) for i in sketch.addGeometry(outlines, False)] if outlines else []
    wire_ids = [ids[a:b] for a, b in zip(counts, [*counts[1:], len(ids)])]
    joins = []
    for ids in wire_ids:
        for a, b in zip(ids, ids[1:] + ids[:1]):
            if a == b:
                continue
            best = min(((pa, pb) for pa in (1, 2) for pb in (1, 2)),
                       key=lambda pp: (sketch.getPoint(a, pp[0]) - sketch.getPoint(b, pp[1])).Length)
            if (sketch.getPoint(a, best[0]) - sketch.getPoint(b, best[1])).Length < 1e-4 * max(1.0, height):
                joins.append(Sketcher.Constraint("Coincident", a, best[0], b, best[1]))
    if joins:
        sketch.addConstraint(joins)
    created = list(range(first, sketch.GeometryCount))
    record = {"text": text, "height": float(height), "font": font, "font_arg": font_name,
              "tracking": float(tracking), "position": [position.x, position.y], "angle": float(angle),
              "mark": mark, "ids": [int(sketch.getGeometryId(i)) for i in created]}
    return created, wires, joins, dropped, font, record


class SketchTextAnnotation:
    """App::FeaturePython proxy tied to a sketch: editing Text/Height/Tracking/Angle/Font regenerates the glyphs.

    The Sketcher has no text entity, so the string lives here as ordinary properties (the property panel is the
    GUI field) and the glyph outlines in the sketch are the generated result, found again by their geometry ids.
    """

    def __init__(self, obj):
        obj.Proxy = self
        self.busy = False

    @staticmethod
    def setup(obj, sketch, number, record):
        obj.addProperty("App::PropertyLink", "Sketch", "SketchText", "Sketch that holds the glyph outlines")
        obj.addProperty("App::PropertyInteger", "Group", "SketchText", "Number of the text in the sketch's FoamCADText")
        obj.addProperty("App::PropertyString", "Text", "SketchText", "The string; editing it rewrites the outlines")
        obj.addProperty("App::PropertyLength", "Height", "SketchText", "Capital height")
        obj.addProperty("App::PropertyLength", "Tracking", "SketchText", "Extra spacing between letters")
        obj.addProperty("App::PropertyAngle", "Angle", "SketchText", "Turn about the position")
        obj.addProperty("App::PropertyString", "Font", "SketchText", "Font path or name (empty: bundled osifont)")
        obj.Sketch, obj.Group = sketch, int(number)
        proxy = SketchTextAnnotation(obj)
        proxy.busy = True
        obj.Text, obj.Height, obj.Tracking = record["text"], record["height"], record["tracking"]
        obj.Angle, obj.Font = record["angle"], record.get("font_arg") or ""
        proxy.busy = False

    def onChanged(self, obj, prop):
        if getattr(self, "busy", True) or prop not in ("Text", "Height", "Tracking", "Angle", "Font"):
            return
        sketch = getattr(obj, "Sketch", None)
        if sketch is None or not str(obj.Text).strip() or not float(obj.Height.Value) > 0:
            return
        groups = text_groups(sketch)
        if not 1 <= obj.Group <= len(groups):
            return
        old = groups[obj.Group - 1]
        self.busy = True
        try:
            now, note = text_now(sketch, old)  # F-4-3: only the property that changed is asked for
            asked = {"Text": str(obj.Text), "Height": float(obj.Height.Value), "Tracking": float(obj.Tracking.Value),
                     "Angle": float(obj.Angle.Value), "Font": str(obj.Font) or None}
            text, height, tracking, angle, font = (
                asked[name] if name == prop else now.get(key) for name, key in
                (("Text", "text"), ("Height", "height"), ("Tracking", "tracking"), ("Angle", "angle"),
                 ("Font", "font_arg")))
            position = _foamcad().Vector(now["position"][0], now["position"][1], 0)
            record = write_text(sketch, old, text, height, tracking or 0.0, position, angle or 0.0, font)[5]
            if note:
                _foamcad().Console.PrintWarning(f"SketchText {obj.Name}: {note}\n")
            obj.Text, obj.Height, obj.Tracking = record["text"], record["height"], record["tracking"]
            obj.Angle, obj.Font = record["angle"], record["font_arg"] or ""
            groups[obj.Group - 1] = record
            _store_groups(sketch, groups)
            sketch.recompute()
        except GeometryError as exc:
            _foamcad().Console.PrintError(f"SketchText {obj.Name}: {exc}\n")
            obj.Text, obj.Height, obj.Tracking = old["text"], old["height"], old.get("tracking", 0.0)
            obj.Angle, obj.Font = old.get("angle", 0.0), old.get("font_arg") or ""  # what is still drawn
        finally:
            self.busy = False

    def execute(self, obj):
        pass

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        self.busy = False

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        self.busy = True    # properties restore before onDocumentRestored; do not rewrite the sketch then


def _text_annotation(ctx, sketch, number, record):
    """The SketchText object that keeps text ``number`` of ``sketch`` editable as properties."""
    doc = sketch.Document
    obj = doc.addObject("App::FeaturePython", f"{sketch.Name}_Text{number}")
    SketchTextAnnotation.setup(obj, sketch, number, record)
    return obj


def text_sketch_geometry(ctx: HandlerContext) -> None:
    """CAD.SKETCH.TEXT: the outlines of ``text`` (``height`` mm tall, measured on a capital letter) as sketch geometry at ``position``.

    Glyph outlines become lines and B-splines joined end to end with coincident constraints, so a closed letter
    is a closed profile: extrude it or cut it like any sketched outline. ``tracking`` adds spacing between
    letters, ``angle`` turns the whole string about ``position``. The string and its settings are kept on the
    sketch (``FoamCADText``): ``edit`` = N rewrites text N where its letters stand now (moved, turned or scaled
    since), every setting not given keeps its value.
    """
    sketch = _sketch(ctx)
    params = ctx.command.params
    groups = text_groups(sketch)
    editing = params.get("edit")
    old = {}
    if editing is not None:
        if isinstance(editing, bool) or not isinstance(editing, int) or not 1 <= editing <= len(groups):
            raise GeometryError(f"edit must be the 1-based number of a text in {sketch.Name} (1..{len(groups)})"
                                if groups else f"{sketch.Name} holds no text made by CAD.SKETCH.TEXT to edit")
        old = groups[editing - 1]
    now, note = text_now(sketch, old) if old else (old, "")  # F-4-3: what is not given stays as the letters stand
    if note:
        ctx.warnings.append(note)
    text = params["text"] if params.get("text") is not None else old.get("text") if old else _require(ctx, "text")
    if not isinstance(text, str) or not text.strip():
        raise GeometryError("text must be a non-empty string")
    if len(text) > 500:
        raise GeometryError("text is limited to 500 characters")
    height = to_mm(params["height"]) if params.get("height") is not None else now.get("height") if old \
        else to_mm(_require(ctx, "height"))
    if not height > 0:
        raise GeometryError("text height must be greater than zero")
    tracking = to_mm(params["tracking"]) if params.get("tracking") is not None else now.get("tracking", 0.0)
    position = _vector2(ctx, "position", tuple(now.get("position", (0.0, 0.0))))
    angle = to_deg(params["angle"]) if params.get("angle") is not None else now.get("angle", 0.0)
    font_name = params["font"] if "font" in params else old.get("font_arg")
    created, wires, joins, dropped, font, record = write_text(
        sketch, old, text, height, tracking, position, angle, font_name, lambda: _recompute(ctx, sketch))
    if old:
        groups[editing - 1] = record
    else:
        groups.append(record)
    _store_groups(sketch, groups)
    if not old:
        _text_annotation(ctx, sketch, len(groups), record)
    else:
        for note in sketch.Document.Objects:
            proxy = getattr(note, "Proxy", None)
            if isinstance(proxy, SketchTextAnnotation) and note.Sketch is sketch and note.Group == editing:
                proxy.busy = True
                try:
                    note.Text, note.Height, note.Tracking = text, height, tracking
                    note.Angle, note.Font = angle, font_name or ""
                finally:
                    proxy.busy = False
    _finish(ctx, sketch, "sketch_text", text=text, created=created, outlines=len(wires), font=font,
            height_mm=height, joins=len(joins), group=editing or len(groups), edited=bool(old),
            constraints_dropped=dropped)


# -------------------------------------------------------------- rectangle

#: BUG-801: the native rectangle tool's construction methods, as CAD.SKETCH.RECTANGLE modes.
RECTANGLE_MODES = ("corner", "centre", "three_point", "centre_three_point")
_RECTANGLE_POINTS = {"corner": 2, "centre": 2, "three_point": 3, "centre_three_point": 3}


def rectangle_corners(mode, points):
    """The four corners (x, y) of a ``mode`` rectangle from its picked ``points``, in order round it.

    corner: two opposite corners (square to the sketch axes); centre: the centre and a corner (square to the
    axes); three_point: two corners along one side, then a point that sets the width (the rectangle may turn);
    centre_three_point: the centre, a corner, then a point towards the next corner (the rectangle may turn).
    Pure; raises GeometryError for a degenerate pick.
    """
    if mode not in RECTANGLE_MODES:
        raise GeometryError(f"mode must be one of {', '.join(RECTANGLE_MODES)}")
    if len(points) != _RECTANGLE_POINTS[mode]:
        raise GeometryError(f"a {mode} rectangle takes {_RECTANGLE_POINTS[mode]} points; got {len(points)}")
    (ax, ay), (bx, by) = points[0], points[1]
    if mode in ("corner", "centre"):
        if mode == "centre":
            ax, ay, bx, by = 2 * ax - bx, 2 * ay - by, bx, by
        if abs(bx - ax) < 1e-9 or abs(by - ay) < 1e-9:
            raise GeometryError("the rectangle has no area: the two points share an x or a y")
        return [(ax, ay), (bx, ay), (bx, by), (ax, by)]
    cx, cy = points[2]
    if mode == "three_point":
        ux, uy = bx - ax, by - ay
        side = math.hypot(ux, uy)
        if side < 1e-9:
            raise GeometryError("the first two points coincide")
        nx, ny = -uy / side, ux / side
        width = (cx - bx) * nx + (cy - by) * ny
        if abs(width) < 1e-9:
            raise GeometryError("the third point is on the first side's line: the rectangle has no width")
        return [(ax, ay), (bx, by), (bx + nx * width, by + ny * width), (ax + nx * width, ay + ny * width)]
    half = math.hypot(bx - ax, by - ay)
    tx, ty = cx - ax, cy - ay
    reach = math.hypot(tx, ty)
    if half < 1e-9 or reach < 1e-9:
        raise GeometryError("the corner and the third point must differ from the centre")
    qx, qy = ax + tx / reach * half, ay + ty / reach * half
    if abs((bx - ax) * (qy - ay) - (by - ay) * (qx - ax)) < 1e-9 * half * half:
        raise GeometryError("the third point lies on the diagonal: the rectangle has no width")
    return [(bx, by), (qx, qy), (2 * ax - bx, 2 * ay - by), (2 * ax - qx, 2 * ay - qy)]


def rectangle_sketch(ctx: HandlerContext) -> None:
    """CAD.SKETCH.RECTANGLE: four lines, closed by coincident constraints and kept a rectangle by constraints.

    An axis-square rectangle gets Horizontal and Vertical constraints (as the native tool draws it); a turned
    one gets Parallel and Perpendicular constraints, so it stays a rectangle when dragged or dimensioned. A
    centre mode adds a construction centre point held at the middle (Symmetric). ``construction`` draws it as
    construction geometry.
    """
    FoamApp = _foamcad()
    Part = __import__("Part")
    Sketcher = __import__("Sketcher")
    sketch = _sketch(ctx)
    params = ctx.command.params
    mode = str(params.get("mode", "corner")).lower()
    raw = _require(ctx, "points")
    if not isinstance(raw, (list, tuple)):
        raise GeometryError("points must be a list of [x, y] points")
    picked = [_point(p, "points", FoamApp) for p in raw]
    corners = rectangle_corners(mode, [(p.x, p.y) for p in picked])
    construction = bool(params.get("construction", False))
    radius = to_mm(params["corner_radius"]) if params.get("corner_radius") is not None else 0.0
    if radius < 0:
        raise GeometryError("corner_radius must not be negative")
    _recompute(ctx, sketch)
    first = _count(ctx, sketch)
    V = FoamApp.Vector
    if radius > 0:  # PLAN-024 4-C: Oblong, the rectangle with rounded corners
        lines, arcs, cons = _rounded_rectangle(sketch, corners, radius, construction, FoamApp, Part, Sketcher)
    else:
        arcs = []
        lines = [int(sketch.addGeometry(Part.LineSegment(V(*corners[i], 0), V(*corners[(i + 1) % 4], 0)),
                                        construction)) for i in range(4)]
        cons = [Sketcher.Constraint("Coincident", lines[i], 2, lines[(i + 1) % 4], 1) for i in range(4)]
    square = abs(corners[0][1] - corners[1][1]) < 1e-9 or abs(corners[0][0] - corners[1][0]) < 1e-9
    if square:
        flat = abs(corners[0][1] - corners[1][1]) < 1e-9
        for i, line in enumerate(lines):
            cons.append(Sketcher.Constraint("Horizontal" if (i % 2 == 0) == flat else "Vertical", line))
    else:
        cons += [Sketcher.Constraint("Parallel", lines[0], lines[2]), Sketcher.Constraint("Parallel", lines[1], lines[3]),
                 Sketcher.Constraint("Perpendicular", lines[0], lines[1])]
    if arcs:  # the stock Oblong's construction points at the sharp corners, each on the two sides it ends
        for corner in _OBLONG_CORNER_POINTS[mode]:
            point = int(sketch.addGeometry(Part.Point(V(*corners[corner], 0)), True))
            cons += [Sketcher.Constraint("PointOnObject", point, 1, lines[side])
                     for side in ((corner - 1) % 4, corner)]
    centre = None
    if mode in ("centre", "centre_three_point"):
        centre = int(sketch.addGeometry(Part.Point(V(picked[0].x, picked[0].y, 0)), True))
        if arcs:  # the opposite starts of sides 0 and 2, as the stock Oblong holds its centre
            cons.append(Sketcher.Constraint("Symmetric", lines[2], 1, lines[0], 1, centre, 1))
        else:
            cons.append(Sketcher.Constraint("Symmetric", lines[0], 1, lines[1], 2, centre, 1))
    sketch.addConstraint(cons)
    _finish(ctx, sketch, "sketch_rectangle", mode=mode, created=list(range(first, _count(ctx, sketch))),
            lines=lines, arcs=arcs, corner_radius_mm=radius, centre_point=centre,
            corners_mm=[list(c) for c in corners], construction=construction)


#: The corners (index into rectangle_corners) where the stock Oblong adds a construction point, per mode: the
#: picked corners (DrawSketchHandlerRectangle finishOblongDiagonal / CenterAndCorner / ThreePoints /
#: CenterAnd3Points); corner i lies on sides i - 1 and i.
_OBLONG_CORNER_POINTS = {"corner": (0, 2), "centre": (2,), "three_point": (0, 1, 2), "centre_three_point": (0, 1)}


def _rounded_rectangle(sketch, corners, radius, construction, FoamApp, Part, Sketcher):
    """Oblong (Sketcher_CreateOblong): the four sides shortened by ``radius`` at each end, then a quarter arc
    at each corner, tangent to both sides, and the arcs Equal, as the stock tool draws it. Returns
    (line indices, arc indices, constraints so far)."""
    V = FoamApp.Vector
    pts = [V(x, y, 0) for x, y in corners]
    sides = [pts[(i + 1) % 4] - pts[i] for i in range(4)]
    shortest = min(s.Length for s in sides)
    if radius * 2 >= shortest - 1e-9:
        raise GeometryError(f"corner_radius {radius:g} mm must be less than half the shorter side "
                            f"({shortest / 2:g} mm)")
    units = [V(s.x / s.Length, s.y / s.Length, 0) for s in sides]
    segments = [Part.LineSegment(pts[i] + units[i] * radius, pts[(i + 1) % 4] - units[i] * radius)
                for i in range(4)]
    quarter = math.pi / 2
    curves = []
    for i in range(4):  # the arc at corner i + 1, from side i's end to side i + 1's start
        a, b = segments[i].EndPoint, segments[(i + 1) % 4].StartPoint
        centre = a + units[(i + 1) % 4] * radius
        ta, tb = (math.atan2(p.y - centre.y, p.x - centre.x) for p in (a, b))
        start = ta if abs(((tb - ta) % (2 * math.pi)) - quarter) < 1e-6 else tb
        curves.append(Part.ArcOfCircle(Part.Circle(centre, V(0, 0, 1), radius), start, start + quarter))
    at = int(sketch.GeometryCount)
    sketch.addGeometry(segments + curves, construction)
    lines, arcs = list(range(at, at + 4)), list(range(at + 4, at + 8))
    cons = []
    for i in range(4):
        arc = sketch.Geometry[arcs[i]]
        end_at = lambda p: 1 if (arc.StartPoint - p).Length < 1e-6 else 2  # noqa: E731
        cons.append(Sketcher.Constraint("Tangent", lines[i], 2, arcs[i], end_at(segments[i].EndPoint)))
        cons.append(Sketcher.Constraint("Tangent", arcs[i], end_at(segments[(i + 1) % 4].StartPoint),
                                        lines[(i + 1) % 4], 1))
    cons += [Sketcher.Constraint("Equal", arcs[0], arcs[i]) for i in range(1, 4)]
    return lines, arcs, cons


SKETCH_TRANSFORM_HANDLERS = {
    "CAD.SKETCH.RECTANGLE": rectangle_sketch,
    "CAD.SKETCH.MOVE": move_sketch_geometry,
    "CAD.SKETCH.ROTATE": rotate_sketch_geometry,
    "CAD.SKETCH.SCALE": scale_sketch_geometry,
    "CAD.SKETCH.PATTERN.LINEAR": pattern_linear_sketch,
    "CAD.SKETCH.PATTERN.CIRCULAR": pattern_circular_sketch,
    "CAD.SKETCH.TEXT": text_sketch_geometry,
}

from .sketch_native import SKETCH_NATIVE_HANDLERS  # noqa: E402 - PLAN-024 4-C: the stock Sketcher tools' ops

SKETCH_TRANSFORM_HANDLERS.update(SKETCH_NATIVE_HANDLERS)
