# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 4-C (BUG-2765): typed operations for the Sketcher tools that had no MCP route.

Each one makes what the stock tool of the Sketch tab makes, from typed inputs instead of picks and dialogs:

- ``CAD.SKETCH.ATTACH``             Attach (Sketcher_MapSketch): support references and an attachment mode
- ``CAD.SKETCH.REORIENT``           Reorient (Sketcher_ReorientSketch): onto XY / XZ / YZ, reversed, offset
- ``CAD.SKETCH.MERGE``              Merge (Sketcher_MergeSketches): a new sketch with the geometry and constraints
                                    of two or more sketches, at the first one's placement
- ``CAD.SKETCH.MIRROR_SKETCH``      Mirror Sketch (Sketcher_MirrorSketch): a new sketch mirrored about the sketch
                                    X axis, Y axis or origin
- ``CAD.SKETCH.SLOT``               Slot (Sketcher_CreateSlot): two end arcs and two tangent lines
- ``CAD.SKETCH.ARC_SLOT``           Arc Slot (Sketcher_CreateArcSlot): a slot bent round a centre, round or flat ends
- ``CAD.SKETCH.POLYGON``            Polygon (Sketcher_CreateRegularPolygon): a regular polygon on a construction
                                    circle
- ``CAD.SKETCH.POLYLINE``           Polyline (Sketcher_CreatePolyline, line segments): connected, Coincident lines
- ``CAD.SKETCH.SPLIT``              Split (Sketcher_Split): a curve cut in two at a point
- ``CAD.SKETCH.JOIN``               Join Curves (Sketcher_JoinCurves): two curves joined end to end into one
- ``CAD.SKETCH.CARBON_COPY``        Carbon Copy (Sketcher_CarbonCopy): another sketch's geometry and constraints
- ``CAD.SKETCH.CONSTRUCTION``       Construction (Sketcher_ToggleConstruction): geometry to or from construction
- ``CAD.SKETCH.CONSTRAINT.DRIVING`` Driving/Reference (Sketcher_ToggleDrivingConstraint)

Point is ``CAD.SKETCH.GEOMETRY.CREATE`` with ``geometry: point`` (the 3-point circle and arc: ``through``);
Oblong is ``CAD.SKETCH.RECTANGLE`` with
``corner_radius``. Every edit here goes through the Sketcher's own API (addSymmetric, split, join, carbonCopy,
toggleConstruction, setDriving), so the result is the stock tool's; each recomputes once and reports the sketch
status, as the other sketch operations do.
"""

from __future__ import annotations

import math

from ..facade.dispatch import HandlerContext
from ..facade.params import input_error
from .handlers import GeometryError, _doc, _foamcad, _object, _record, _recompute
from .sketch_edit import _count, _finish, _indices
from .sketch_operations import _MEET, _index, _point, _require, _sketch, edit_changes, edit_snapshot
from .units import to_deg, to_mm

_TOL = 1e-9
_UNSET = -2000  # Sketcher GeoEnum::GeoUndef

#: The attachment modes of a sketch (AttachEnginePlane: every 3D mode), as the Attach dialog lists them.
ATTACH_MODES = ("Deactivated", "Translate", "ObjectXY", "ObjectXZ", "ObjectYZ", "FlatFace", "TangentPlane",
                "NormalToEdge", "FrenetNB", "FrenetTN", "FrenetTB", "Concentric", "SectionOfRevolution",
                "ThreePointsPlane", "ThreePointsNormal", "Folding", "InertialCS", "OZX", "OZY", "OXY", "OXZ",
                "OYZ", "OYX")
#: Reorient's planes; the placements are the Reorient dialog's (SketchOrientationDialog::accept).
REORIENT_PLANES = ("XY", "XZ", "YZ")
_REORIENT = {  # (plane, reverse) -> (offset axis, quaternion x, y, z, w)
    ("XY", False): ((0, 0, 1), (0.0, 0.0, 0.0, 1.0)),
    ("XY", True): ((0, 0, 1), (1.0, 0.0, 0.0, 0.0)),
    ("XZ", False): ((0, 1, 0), (1.0, 0.0, 0.0, 1.0)),
    ("XZ", True): ((0, 1, 0), (0.0, 1.0, 1.0, 0.0)),
    ("YZ", False): ((1, 0, 0), (1.0, 1.0, 1.0, 1.0)),
    ("YZ", True): ((1, 0, 0), (-1.0, 1.0, 1.0, -1.0)),
}
#: Mirror Sketch references (SketchMirrorDialog): (GeoId, PointPos) of the sketch X axis, Y axis, origin.
MIRROR_REFERENCES = {"x_axis": (-1, 0), "y_axis": (-2, 0), "origin": (-1, 1)}
ARC_SLOT_ENDS = ("round", "flat")
JOIN_CONTINUITY = ("auto", "g0", "g1")


def _params(ctx: HandlerContext) -> dict:
    return ctx.command.params


def _bool(ctx: HandlerContext, name: str, default: bool = False) -> bool:
    value = _params(ctx).get(name, default)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise input_error(GeometryError(f"{name} must be true or false"))
    return value


def _sketch_named(ctx: HandlerContext, name, key: str):
    obj = _object(ctx, str(name))
    if getattr(obj, "TypeId", "") != "Sketcher::SketchObject":
        raise input_error(GeometryError(f"{ctx.command.command_id}: {key} {obj.Name!r} is not a Sketcher sketch"))
    return obj


def _new_sketch(ctx: HandlerContext, name: str, placement, beside=None):
    sketch = _doc(ctx).addObject("Sketcher::SketchObject", name)
    sketch.Placement = placement
    if beside is not None:
        from .partdesign import stand_beside  # noqa: PLC0415

        stand_beside(ctx, sketch, beside)  # F-21-1: in the part of the sketch it is made from
    return sketch


def _shifted(constraint, by: int):
    """``constraint`` (a copy: the API hands out copies) with every geometry index >= 0 moved up by ``by``."""
    for field in ("First", "Second", "Third"):
        value = getattr(constraint, field)
        if value != _UNSET and value >= 0:
            setattr(constraint, field, value + by)
    return constraint


def _own_constraints(sketch) -> tuple[list, int]:
    """The constraints of ``sketch`` that name only its own geometry and axes (copies), and how many name
    external geometry (index -3 and below): those cannot be carried into another sketch."""
    kept, dropped = [], 0
    for constraint in sketch.Constraints:
        refs = [getattr(constraint, f) for f in ("First", "Second", "Third")]
        if any(r != _UNSET and r <= -3 for r in refs):
            dropped += 1
            continue
        kept.append(constraint)
    return kept, dropped


def _copy_into(target, source, base: int) -> tuple[int, int]:
    """Add the geometry and constraints of ``source`` to ``target`` (geometry indices shifted by ``base``).
    Returns (geometry added, constraints dropped for naming external geometry)."""
    geometry = list(source.Geometry)
    if geometry:
        target.addGeometry(geometry)
        for i in range(len(geometry)):
            if bool(source.getConstruction(i)) != bool(target.getConstruction(base + i)):
                target.setConstruction(base + i, bool(source.getConstruction(i)))
    kept, dropped = _own_constraints(source)
    if kept:
        target.addConstraint([_shifted(c, base) for c in kept])
    return len(geometry), dropped


# ------------------------------------------------------------------ attach / reorient


def _support_refs(ctx: HandlerContext, support) -> list:
    values = support if isinstance(support, (list, tuple)) else [support]
    refs = []
    for value in values:
        if not isinstance(value, str) or not value:
            raise input_error(GeometryError("support entries are 'Object' or 'Object.SubElement' strings"))
        name, _, sub = value.partition(".")
        refs.append((_object(ctx, name), (sub,) if sub else ""))
    return refs


def _as_asked(ctx: HandlerContext, sketch) -> None:
    """F-16-18: nothing to do is said, and leaves no undo step."""
    ctx.no_change = (f"{ctx.command.command_id}: No change: {sketch.Label} is already as asked, so nothing was "
                     f"committed.")


def attach_sketch(ctx: HandlerContext) -> None:
    """CAD.SKETCH.ATTACH: attach a sketch to faces, edges, vertices or objects (Sketcher_MapSketch).

    ``support`` names the references; ``mode`` the attachment mode (default: the mode the attacher suggests for
    those references, as the dialog pre-selects it). No ``support`` (or ``mode: Deactivated``) detaches the sketch,
    the dialog's "Do not attach". A reference that depends on the sketch is refused (a circular dependency).
    """
    Part = __import__("Part")
    sketch = _sketch(ctx)
    params = _params(ctx)
    support = params.get("support")
    mode = params.get("mode")
    if mode is not None and mode not in ATTACH_MODES:
        raise input_error(GeometryError(f"mode must be one of: {', '.join(ATTACH_MODES)}"))
    refs = _support_refs(ctx, support) if support not in (None, [], ()) else []
    if not refs or mode == "Deactivated":
        if refs:
            raise input_error(GeometryError("mode Deactivated detaches the sketch: give no support with it"))
        if mode not in (None, "Deactivated"):  # BUG-3422: a mode with nothing to attach to was dropped silently
            raise input_error(GeometryError(f"mode {mode} attaches to references: give support with it (no "
                                            "support detaches the sketch)"))
        if sketch.MapMode == "Deactivated" and not sketch.AttachmentSupport:
            _as_asked(ctx, sketch)
            return
        sketch.MapMode = "Deactivated"
        sketch.AttachmentSupport = None
        _finish(ctx, sketch, "sketch_attach", mode="Deactivated", support=[])
        return
    for obj, _sub in refs:
        if obj is sketch or sketch in (getattr(obj, "OutListRecursive", ()) or ()):
            raise GeometryError(f"{obj.Name} depends on {sketch.Name}: attaching to it would make a circular "
                                "dependency")
    attacher = Part.AttachEngine("Attacher::AttachEnginePlane")
    attacher.References = refs
    suggestion = attacher.suggestModes()
    names = [f"{o.Name}.{s[0]}" if s else o.Name for o, s in refs]
    if mode is None:
        mode = suggestion.get("bestFitMode")
        if not mode or mode == "Deactivated":
            raise GeometryError(f"cannot attach a sketch to {', '.join(names)}: "
                                f"{suggestion.get('message') or 'no attachment mode fits these references'}")
    elif mode not in (suggestion.get("allApplicableModes") or ()):
        fits = ", ".join(m for m in ATTACH_MODES if m in (suggestion.get("allApplicableModes") or ())) or "none"
        raise GeometryError(f"mode {mode} does not fit {', '.join(names)}; modes that fit: {fits}")
    sketch.MapMode = str(mode)
    sketch.AttachmentSupport = refs
    _finish(ctx, sketch, "sketch_attach", mode=str(mode), support=names)


def reorient_sketch(ctx: HandlerContext) -> None:
    """CAD.SKETCH.REORIENT: put a sketch on the XY, XZ or YZ plane (Sketcher_ReorientSketch).

    ``reverse`` flips the normal and ``offset`` stands the sketch off the plane along it, as the Reorient dialog
    does. A sketch with a support is detached first (the dialog asks; here the reply carries a warning).
    """
    FoamApp = _foamcad()
    sketch = _sketch(ctx)
    params = _params(ctx)
    plane = str(params.get("plane", "XY")).upper()
    if plane not in REORIENT_PLANES:
        raise input_error(GeometryError(f"plane must be one of: {', '.join(REORIENT_PLANES)}"))
    reverse = _bool(ctx, "reverse")
    offset = to_mm(params["offset"]) if params.get("offset") is not None else 0.0
    axis, quaternion = _REORIENT[(plane, reverse)]
    detached = bool(sketch.AttachmentSupport)
    if detached:
        sketch.AttachmentSupport = None
        ctx.warnings.append(f"{sketch.Name} was attached to a support; it is detached so it can be reoriented")
    placement = FoamApp.Placement(FoamApp.Vector(*(a * offset for a in axis)), FoamApp.Rotation(*quaternion))
    if not detached and sketch.Placement.isSame(placement, 1e-9):
        _as_asked(ctx, sketch)
        return
    sketch.Placement = placement
    _finish(ctx, sketch, "sketch_reorient", plane=plane, reverse=reverse, offset_mm=offset, detached=detached)


# ------------------------------------------------------------------ merge / mirror sketch


def _merge_externals(merged, source, linked: dict, body_of) -> dict:
    """BUG-4032: link ``source``'s external geometry into ``merged`` and map its external GeoIds (-3, -4, ...) to
    ``merged``'s. ``linked`` ((object, sub) -> merged GeoIds) reuses a link an earlier source already made. A link to
    another document or Body is not made (the stock rule); it and every later link of ``source`` stay unmapped,
    since how many curves it held cannot be told, and the constraints on them are dropped. The map is also
    dropped when the counts disagree."""
    ext_map, src_id = {}, -3
    for obj, subs in source.ExternalGeometry:
        for sub in subs:
            key = (obj.Name, sub)
            if key not in linked:
                if obj.Document is not merged.Document or body_of(obj) is not body_of(merged):
                    return ext_map
                before = len(merged.ExternalGeo)
                merged.addExternal(obj.Name, sub)
                linked[key] = [-(before + 1 + j) for j in range(len(merged.ExternalGeo) - before)]
            for dst_id in linked[key]:
                ext_map[src_id] = dst_id
                src_id -= 1
    return ext_map if -3 - src_id == len(source.ExternalGeo) - 2 else {}


def _constraint_index(path: str, source) -> int | None:
    """The constraint index an ExpressionEngine path of ``source`` names (``Constraints[3]`` / ``.Constraints.w``)."""
    import re  # noqa: PLC0415

    found = re.fullmatch(r"\.?Constraints\[(\d+)\]", path)
    if found:
        return int(found.group(1))
    found = re.fullmatch(r"\.?Constraints\.(\w+)", path)
    if found:
        return next((i for i, c in enumerate(source.Constraints) if c.Name == found.group(1)), None)
    return None


def _merge_one(merged, source, base: int, ext_map: dict) -> tuple[int, int]:
    """Add ``source``'s geometry, its constraints (geometry shifted by ``base``, external GeoIds through
    ``ext_map``) and the expressions of its driving dimensions to ``merged`` (BUG-4032). Returns (geometry added,
    constraints dropped for naming external geometry that was not linked)."""
    geometry = list(source.Geometry)
    if geometry:
        merged.addGeometry(geometry)
        for i in range(len(geometry)):
            if bool(source.getConstruction(i)) != bool(merged.getConstruction(base + i)):
                merged.setConstruction(base + i, bool(source.getConstruction(i)))
    kept, new_index, dropped = [], {}, 0
    first = len(merged.Constraints)
    for index, constraint in enumerate(source.Constraints):
        refs = [getattr(constraint, f) for f in ("First", "Second", "Third")]
        if any(r != _UNSET and r <= -3 and r not in ext_map for r in refs):
            dropped += 1
            continue
        for field in ("First", "Second", "Third"):
            value = getattr(constraint, field)
            if value != _UNSET and value <= -3:
                setattr(constraint, field, ext_map[value])
        new_index[index] = first + len(kept)
        kept.append(_shifted(constraint, base))
    if kept:
        merged.addConstraint(kept)
    for path, expression in source.ExpressionEngine:
        index = _constraint_index(path, source)
        if index in new_index and source.Constraints[index].Driving:
            merged.setExpression(f"Constraints[{new_index[index]}]", expression)
    return len(geometry), dropped


def merge_sketches(ctx: HandlerContext) -> None:
    """CAD.SKETCH.MERGE: a new sketch holding the geometry and constraints of ``sketches`` in order, at the
    placement of the first (Sketcher_MergeSketches). The sources are kept."""
    params = _params(ctx)
    names = _require(ctx, "sketches")
    if not isinstance(names, (list, tuple)) or len(names) < 2:
        raise input_error(GeometryError("sketches must name at least two sketches"))
    if len(set(map(str, names))) != len(names):
        raise input_error(GeometryError("sketches must name each sketch once"))
    sources = [_sketch_named(ctx, n, "sketches entry") for n in names]
    from .partdesign import _body_of  # noqa: PLC0415

    # BUG-4032: as the stock Merge Sketches (P29 port): in the sources' Body when they share one, with their external
    # geometry, the constraints on it and the expressions of driving dimensions.
    bodies = {getattr(_body_of(s), "Name", None) for s in sources}
    body = _body_of(sources[0]) if len(bodies) == 1 else None
    name = str(params.get("name") or "Sketch")
    if body is not None:
        merged = body.newObject("Sketcher::SketchObject", name)
        merged.Placement = sources[0].Placement
    else:
        merged = _new_sketch(ctx, name, sources[0].Placement, beside=sources[0])
    base, dropped, linked = 0, 0, {}
    for source in sources:
        ext_map = _merge_externals(merged, source, linked, _body_of)
        added, lost = _merge_one(merged, source, base, ext_map)
        base += added
        dropped += lost
    if dropped:
        ctx.warnings.append(f"{dropped} constraint(s) on external geometry outside {merged.Name}'s Body or "
                            f"document were not carried into it")
    _recompute(ctx, merged)
    _record(ctx, merged)
    _finish(ctx, merged, "sketch_merge", sources=[s.Name for s in sources], geometry=base,
            constraints_dropped=dropped)


def _image(point, about: str):
    """``point`` of the sketch plane mirrored about its x_axis, y_axis or origin."""
    return type(point)(point.x if about == "x_axis" else -point.x, point.y if about == "y_axis" else -point.y, 0)


def _turned_ends(source, mirrored, about: str) -> set:
    """The curves whose start became their end: an arc always runs counter-clockwise."""
    turned = set()
    for index, geometry in enumerate(source.Geometry):
        if type(geometry).__name__.startswith("ArcOf"):
            start = _image(source.getPoint(index, 1), about)
            if (mirrored.getPoint(index, 2) - start).Length < (mirrored.getPoint(index, 1) - start).Length:
                turned.add(index)
    return turned


def _mirrored_constraint(c, about: str, turned: set, lines: set):
    """Constraint ``c`` (a copy) as it holds the mirrored curves, with the same value; None when it has no such form.

    ``turned``: the curves whose start became their end; ``lines``: the straight ones. The sketch's axes and origin stay where they are."""
    import Sketcher  # noqa: PLC0415

    refs = (("First", "FirstPos"), ("Second", "SecondPos"), ("Third", "ThirdPos"))
    for geo, pos in refs:
        if getattr(c, geo) in turned and getattr(c, pos) in (1, 2):
            setattr(c, pos, 3 - getattr(c, pos))
    one, two = (c.First, c.FirstPos), (c.Second, c.SecondPos)
    alone, axis = c.Second == _UNSET, about != "origin"

    if c.Type in ("DistanceX", "DistanceY") and about != ("x_axis" if c.Type == "DistanceX" else "y_axis"):
        # the difference changed its sign: measured the other way round it is the same number
        if alone:
            one, two = ((c.First, 1), (c.First, 2)) if c.FirstPos == 0 else ((-1, 1), one)
        (c.First, c.FirstPos), (c.Second, c.SecondPos) = two, one
    elif c.Type == "Angle" and c.Third != _UNSET:
        if len({c.First, c.Second} & turned) == 1:
            return None
        if axis:
            (c.First, c.FirstPos), (c.Second, c.SecondPos) = two, one
    elif c.Type == "Angle" and alone:
        if c.First in lines:
            # a line's own angle is taken from the X axis
            line = (c.First, 1 if about == "x_axis" else 2)
            one, two = ((-1, 1), line) if about == "origin" else (line, (-1, 1))
            (c.First, c.FirstPos), (c.Second, c.SecondPos) = one, two
    elif c.Type == "Angle":
        flips = {"x_axis": (-2,), "y_axis": (-1,), "origin": (-1, -2)}[about]  # axes that would point the other way
        one, two = (one[0], one[1] or 1), (two[0], two[1] or 1)
        if (one[0] in flips) != (two[0] in flips):
            one, two = [(g, p) if g < 0 else (g, 3 - p) for g, p in (one, two)]
        if axis:
            one, two = two, one
        (c.First, c.FirstPos), (c.Second, c.SecondPos) = one, two
    elif c.Type in ("Tangent", "Perpendicular") and not (c.Type == "Perpendicular" and c.SecondPos and c.Third != _UNSET):
        # at a point the Sketcher keeps the side it found: it finds it again
        fresh = None
        if c.Third != _UNSET:
            fresh = Sketcher.Constraint(c.Type + "ViaPoint", c.First, c.Second, c.Third, c.ThirdPos)
        elif c.SecondPos:
            fresh = Sketcher.Constraint(c.Type, c.First, c.FirstPos, c.Second, c.SecondPos)
        elif c.FirstPos:
            fresh = Sketcher.Constraint(c.Type, c.First, c.FirstPos, c.Second)
        if fresh is not None:
            fresh.Name = c.Name
            return fresh
    return c


def _mirror_constraints(source, mirrored, about: str) -> tuple[int, int, int]:
    """Give ``mirrored`` (curves only, one for one those of ``source``) the constraints of ``source``: names,
    reference state and formulas too (F-4-4). Returns how many were left out for naming linked geometry, how many
    because they do not hold the mirrored curves, and how many formulas were left out."""
    turned = _turned_ends(source, mirrored, about)
    lines = {i for i, g in enumerate(source.Geometry) if type(g).__name__ == "LineSegment"}
    placed = list(mirrored.Geometry)
    points = _curve_points(mirrored)
    external, wanted = 0, []
    for index, constraint in enumerate(source.Constraints):
        if any(r != _UNSET and r <= -3 for r in (constraint.First, constraint.Second, constraint.Third)):
            external += 1
            continue
        active, hidden = constraint.IsActive, constraint.InVirtualSpace
        image = _mirrored_constraint(constraint, about, turned, lines)
        if image is not None:
            wanted.append((index, image, active, hidden))

    def add(rows) -> bool:
        first = len(mirrored.Constraints)
        mirrored.addConstraint([image for _index, image, _active, _hidden in rows])
        for at, (_index, _image_, active, hidden) in enumerate(rows, first):
            if mirrored.Constraints[at].IsActive != active:
                mirrored.setActive(at, active)
            if hidden:
                mirrored.setVirtualSpace(at, True)
        return mirrored.solve() == 0 and all((a - b).Length < 1e-4 for a, b in zip(points, _curve_points(mirrored)))

    def take_back(keep: int) -> None:
        mirrored.delConstraints(list(range(keep, len(mirrored.Constraints))))
        mirrored.Geometry = placed

    kept = wanted
    if wanted and not add(wanted):
        take_back(0)
        kept = []
        for row in wanted:
            if add([row]):
                kept.append(row)
            else:
                take_back(len(kept))
    formulas = _mirror_formulas(source, mirrored, {row[0]: at for at, row in enumerate(kept)})
    return external, len(source.Constraints) - external - len(kept), formulas


def _curve_points(sketch) -> list:
    """Points that tell where each curve of ``sketch`` is."""
    points = []
    for index, geometry in enumerate(sketch.Geometry):
        points += [sketch.getPoint(index, 1)] if type(geometry).__name__ == "Point" else [
            geometry.value(geometry.FirstParameter + part * (geometry.LastParameter - geometry.FirstParameter))
            for part in (0.0, 0.3, 0.6, 1.0)]
    return points


def _mirror_formulas(source, mirrored, new_index: dict) -> int:
    """Copy the formulas of the driving dimensions; ``new_index`` maps the constraint numbers. A formula that reads a
    constraint that was left out is not copied (its value stays); returns how many."""
    import re  # noqa: PLC0415

    left = 0
    names = {c.Name for c in mirrored.Constraints if c.Name}
    for path, expression in source.ExpressionEngine:
        index = _constraint_index(path, source)
        if index not in new_index or not source.Constraints[index].Driving:
            continue
        own = r"(?<![\w.>])(\.?Constraints)"
        numbers = {int(n) for _p, n in re.findall(own + r"\[(\d+)\]", expression)}
        named = {n for _p, n in re.findall(own + r"\.(\w+)", expression)}
        if not numbers <= set(new_index) or not named <= names:
            left += 1
            continue
        expression = re.sub(own + r"\[(\d+)\]", lambda m: f"{m[1]}[{new_index[int(m[2])]}]", expression)
        mirrored.setExpression(f"Constraints[{new_index[index]}]", expression)
    return left


def mirror_sketch(ctx: HandlerContext) -> None:
    """CAD.SKETCH.MIRROR_SKETCH: a new sketch, the mirror image of ``sketch`` about its X axis, Y axis or origin
    (Sketcher_MirrorSketch), at the source's placement, with its constraints, names and formulas. The source is kept."""
    params = _params(ctx)
    source = _sketch(ctx)
    about = str(_require(ctx, "about")).lower()
    if about not in MIRROR_REFERENCES:
        raise input_error(GeometryError(f"about must be one of: {', '.join(MIRROR_REFERENCES)}"))
    if not source.Geometry:
        raise GeometryError(f"{source.Name} has no geometry to mirror")
    mirrored = _new_sketch(ctx, str(params.get("name") or "MirroredSketch"), source.Placement, beside=source)
    count, _external = _copy_into(mirrored, source, 0)
    ref_geo, ref_pos = MIRROR_REFERENCES[about]
    mirrored.addSymmetric(list(range(count)), ref_geo, ref_pos)
    # F-4-4: the Sketcher carries only some of the constraints along; the curves are its, the constraints are ours
    mirrored.deleteAllConstraints()
    mirrored.delGeometries(list(range(count)))
    if mirrored.GeometryCount != count:
        raise GeometryError(f"{source.Name} has curves that cannot be mirrored")
    external, dropped, formulas = _mirror_constraints(source, mirrored, about)
    if external:
        ctx.warnings.append(f"{external} constraint(s) on external geometry were not mirrored")
    if dropped:
        ctx.warnings.append(f"{dropped} constraint(s) could not be mirrored and were left out")
    if formulas:
        ctx.warnings.append(f"{formulas} formula(s) name a constraint that was left out; the dimensions keep their value")
    _recompute(ctx, mirrored)
    _record(ctx, mirrored)
    _finish(ctx, mirrored, "sketch_mirror_sketch", source=source.Name, about=about,
            geometry=_count(ctx, mirrored), constraints_dropped=external + dropped)


# ------------------------------------------------------------------ slot, arc slot, polygon


def _arc(Part, FoamApp, centre, radius, start, end):
    return Part.ArcOfCircle(Part.Circle(centre, FoamApp.Vector(0, 0, 1), radius), start, end)


def _end(geometry, point, tol=1e-6) -> int:
    """1 or 2: which end of ``geometry`` lies at ``point``."""
    for pos, at in ((1, geometry.StartPoint), (2, geometry.EndPoint)):
        if (at - point).Length < tol:
            return pos
    raise GeometryError("internal: the shape's curves do not meet")


def slot_sketch(ctx: HandlerContext) -> None:
    """CAD.SKETCH.SLOT: a straight slot round the segment between two centres (Sketcher_CreateSlot).

    The stock tool's geometry and constraints: two half-circle arcs (radius ``radius``) round the centres, two
    lines tangent to both, the four joints Tangent and the arcs Equal.
    """
    FoamApp, Part, Sketcher = _foamcad(), __import__("Part"), __import__("Sketcher")
    sketch = _sketch(ctx)
    points = _require(ctx, "points")
    if not isinstance(points, (list, tuple)) or len(points) != 2:
        raise input_error(GeometryError("points must be the two centres [[x, y], [x, y]]"))
    first, second = (_point(p, "points", FoamApp) for p in points)
    radius = to_mm(_require(ctx, "radius"))
    if radius <= 0:
        raise GeometryError("slot radius must be greater than zero")
    length = (second - first).Length
    if length < 1e-7:
        raise GeometryError("the two centres coincide: the slot has no length")
    angle = math.atan2(second.y - first.y, second.x - first.x)
    construction = _bool(ctx, "construction")
    arc1 = _arc(Part, FoamApp, first, radius, math.pi / 2 + angle, 1.5 * math.pi + angle)
    arc2 = _arc(Part, FoamApp, second, radius, 1.5 * math.pi + angle, 2.5 * math.pi + angle)
    line1 = Part.LineSegment(arc1.StartPoint, arc2.EndPoint)
    line2 = Part.LineSegment(arc1.EndPoint, arc2.StartPoint)
    at = _count(ctx, sketch)
    sketch.addGeometry([arc1, arc2, line1, line2], construction)
    cons = [Sketcher.Constraint("Tangent", at, 1, at + 2, 1), Sketcher.Constraint("Tangent", at, 2, at + 3, 1),
            Sketcher.Constraint("Tangent", at + 1, 2, at + 2, 2), Sketcher.Constraint("Tangent", at + 1, 1, at + 3, 2),
            Sketcher.Constraint("Equal", at, at + 1)]
    sketch.addConstraint(cons)
    _finish(ctx, sketch, "sketch_slot", created=list(range(at, at + 4)), arcs=[at, at + 1], lines=[at + 2, at + 3],
            radius_mm=radius, length_mm=length, construction=construction)


def arc_slot_sketch(ctx: HandlerContext) -> None:
    """CAD.SKETCH.ARC_SLOT: a slot bent round ``center`` (Sketcher_CreateArcSlot).

    The slot's centre line is the arc of ``radius`` from ``start_angle`` counter-clockwise to ``end_angle``;
    ``width`` is the slot's width. ``ends: round`` (the stock default) closes it with half circles, ``flat`` with
    radial lines. Geometry and constraints are the stock tool's for each method.
    """
    FoamApp, Part, Sketcher = _foamcad(), __import__("Part"), __import__("Sketcher")
    sketch = _sketch(ctx)
    params = _params(ctx)
    centre = _point(_require(ctx, "center"), "center", FoamApp)
    radius = to_mm(_require(ctx, "radius"))
    width = to_mm(_require(ctx, "width"))
    start = math.radians(to_deg(_require(ctx, "start_angle")))
    end = math.radians(to_deg(_require(ctx, "end_angle")))
    ends = str(params.get("ends", "round")).lower()
    if ends not in ARC_SLOT_ENDS:
        raise input_error(GeometryError(f"ends must be one of: {', '.join(ARC_SLOT_ENDS)}"))
    while end <= start:
        end += 2 * math.pi
    if end - start >= 2 * math.pi - 1e-9 or end - start < 1e-9:
        raise GeometryError("the slot's arc must sweep more than 0 and less than 360 deg")
    half = width / 2
    if radius <= 0 or half <= 0:
        raise GeometryError("radius and width must be greater than zero")
    if half > radius + 1e-9:
        raise GeometryError(f"width {width:g} mm is more than twice the radius {radius:g} mm: the slot would "
                            "cross its centre")
    construction = _bool(ctx, "construction")
    at = _count(ctx, sketch)
    V = FoamApp.Vector
    if ends == "round":
        on = lambda a: centre + V(math.cos(a), math.sin(a), 0) * radius  # noqa: E731
        geometry = [_arc(Part, FoamApp, centre, radius + half, start, end),
                    _arc(Part, FoamApp, on(start), half, start + math.pi, start + 2 * math.pi),
                    _arc(Part, FoamApp, on(end), half, end, end + math.pi)]
        inner = radius - half > 1e-7
        if inner:
            geometry.append(_arc(Part, FoamApp, centre, radius - half, start, end))
        sketch.addGeometry(geometry, construction)
        # the stock ArcSlot method, angle not reversed: pos1 = end, pos2 = start
        cons = ([Sketcher.Constraint("Coincident", at, 3, at + 3, 3),
                 Sketcher.Constraint("Tangent", at + 3, 2, at + 2, 2),
                 Sketcher.Constraint("Tangent", at + 3, 1, at + 1, 1)] if inner else
                [Sketcher.Constraint("Coincident", at, 3, at + 1, 1),
                 Sketcher.Constraint("Coincident", at, 3, at + 2, 2)])
        cons += [Sketcher.Constraint("Tangent", at, 2, at + 2, 1), Sketcher.Constraint("Tangent", at, 1, at + 1, 2)]
    else:
        outer, inner_r = radius + half, radius - half
        arc1 = _arc(Part, FoamApp, centre, outer, start, end)
        if inner_r > 1e-7:
            arc2 = _arc(Part, FoamApp, centre, inner_r, start, end)
            geometry = [arc1, Part.LineSegment(arc1.StartPoint, arc2.StartPoint),
                        Part.LineSegment(arc1.EndPoint, arc2.EndPoint), arc2]
        else:
            geometry = [arc1, Part.LineSegment(arc1.StartPoint, centre), Part.LineSegment(arc1.EndPoint, centre)]
        sketch.addGeometry(geometry, construction)
        cons = [Sketcher.Constraint("Perpendicular", at, at + 1), Sketcher.Constraint("Perpendicular", at, at + 2),
                Sketcher.Constraint("Coincident", at, 1, at + 1, 1), Sketcher.Constraint("Coincident", at, 2, at + 2, 1)]
        if inner_r > 1e-7:
            cons += [Sketcher.Constraint("Coincident", at, 3, at + 3, 3),
                     Sketcher.Constraint("Coincident", at + 3, 1, at + 1, 2),
                     Sketcher.Constraint("Coincident", at + 3, 2, at + 2, 2)]
        else:
            cons += [Sketcher.Constraint("Coincident", at, 3, at + 1, 2),
                     Sketcher.Constraint("Coincident", at, 3, at + 2, 2)]
    sketch.addConstraint(cons)
    _finish(ctx, sketch, "sketch_arc_slot", created=list(range(at, _count(ctx, sketch))), ends=ends,
            radius_mm=radius, width_mm=width, sweep_deg=math.degrees(end - start), construction=construction)


def polygon_sketch(ctx: HandlerContext) -> None:
    """CAD.SKETCH.POLYGON: a regular polygon of ``sides`` sides round ``center`` with a corner at ``corner``
    (Sketcher_CreateRegularPolygon, which runs ProfileLib's makeRegularPolygon): the sides, a construction
    circle through the corners, Coincident corners, Equal sides and every corner on the circle."""
    FoamApp, Part, Sketcher = _foamcad(), __import__("Part"), __import__("Sketcher")
    sketch = _sketch(ctx)
    sides = _require(ctx, "sides")
    if isinstance(sides, bool) or not isinstance(sides, int) or sides < 3:
        raise input_error(GeometryError("sides must be a whole number of at least 3"))
    centre = _point(_require(ctx, "center"), "center", FoamApp)
    corner = _point(_require(ctx, "corner"), "corner", FoamApp)
    offset = corner - centre
    if offset.Length < 1e-7:
        raise GeometryError("corner coincides with center: the polygon has no size")
    construction = _bool(ctx, "construction")
    step = 2 * math.pi / sides
    corners = [centre + FoamApp.Vector(math.cos(step * i) * offset.x - math.sin(step * i) * offset.y,
                                       math.cos(step * i) * offset.y + math.sin(step * i) * offset.x, 0)
               for i in range(sides)]
    geometry = [Part.LineSegment(corners[i], corners[(i + 1) % sides]) for i in range(sides)]
    geometry.append(Part.Circle(centre, FoamApp.Vector(0, 0, 1), offset.Length))
    at = _count(ctx, sketch)
    sketch.addGeometry(geometry, construction)
    circle = at + sides
    sketch.setConstruction(circle, True)
    cons = [Sketcher.Constraint("Coincident", at + i, 2, at + (i + 1) % sides, 1) for i in range(sides)]
    cons += [Sketcher.Constraint("Equal", at, at + i) for i in range(1, sides)]
    cons += [Sketcher.Constraint("PointOnObject", at + i, 2, circle) for i in range(sides)]
    sketch.addConstraint(cons)
    _finish(ctx, sketch, "sketch_polygon", created=list(range(at, circle + 1)), sides=sides, circle=circle,
            radius_mm=offset.Length, construction=construction)


#: CAD.SKETCH.POLYLINE segment kinds given by name; a three-point arc is given as ``{"through": [x, y]}`` (BUG-3144).
POLYLINE_SEGMENTS = ("line", "tangent_arc")


def _segment_kinds(ctx: HandlerContext, count: int, points, FoamApp) -> list:
    """Each segment's kind: "line", "tangent_arc" or the through point (a FoamApp.Vector) of a three-point arc."""
    raw = _params(ctx).get("segments")
    if raw is None:
        return ["line"] * count
    if not isinstance(raw, (list, tuple)) or len(raw) != count:
        raise input_error(GeometryError(f"segments must give one entry per segment: {count} for these points"))
    kinds = []
    for i, item in enumerate(raw):
        if isinstance(item, str) and item.lower() in POLYLINE_SEGMENTS:
            kind = item.lower()
            if kind == "tangent_arc" and i == 0:
                raise input_error(GeometryError("segment 0 cannot be a tangent_arc: it has no segment before it"))
            kinds.append(kind)
        elif isinstance(item, dict) and set(item) == {"through"}:
            kinds.append(_point(item["through"], "segments.through", FoamApp))
        else:
            raise input_error(GeometryError(
                f"segments[{i}] must be 'line', 'tangent_arc' or {{\"through\": [x, y]}} (a three-point arc)"))
    return kinds


def _left(v, FoamApp):
    return FoamApp.Vector(-v.y, v.x, 0)


def _arc_through_centre(a, b, centre, ccw: bool, Part, FoamApp):
    """The sketch arc (always counter-clockwise in the sketch) from ``a`` to ``b`` about ``centre``, travelled
    counter-clockwise (``ccw``) or clockwise; returns (arc, start_pos, end_pos) with the vertex ids of a and b."""
    radius = (a - centre).Length
    ua = math.atan2(a.y - centre.y, a.x - centre.x)
    ub = math.atan2(b.y - centre.y, b.x - centre.x)
    first, last = (ua, ub) if ccw else (ub, ua)
    while last <= first + 1e-12:
        last += 2 * math.pi
    circle = Part.Circle(centre, FoamApp.Vector(0, 0, 1), radius)
    return Part.ArcOfCircle(circle, first, last), (1, 2) if ccw else (2, 1)


def polyline_sketch(ctx: HandlerContext) -> None:
    """CAD.SKETCH.POLYLINE: connected segments through ``points`` (Sketcher_CreatePolyline), each joint Coincident;
    ``closed`` adds the segment back to the first point and closes that joint, as the stock tool does when the last
    click lands on the first point. BUG-3144: ``segments`` gives each segment's kind as the stock tool's arc mode
    does: a line, an arc tangent to the segment before it (joined by a Tangent constraint), or a three-point arc
    through a given point."""
    FoamApp, Part, Sketcher = _foamcad(), __import__("Part"), __import__("Sketcher")
    sketch = _sketch(ctx)
    raw = _require(ctx, "points")
    if not isinstance(raw, (list, tuple)) or len(raw) < 2:
        raise input_error(GeometryError("points must be at least two [x, y] points"))
    points = [_point(p, "points", FoamApp) for p in raw]
    closed = _bool(ctx, "closed")
    if closed and (points[-1] - points[0]).Length < 1e-7:
        points = points[:-1]  # the first point given again closes it
    if closed and len(points) < 3:
        raise input_error(GeometryError("a closed polyline needs at least three corners"))
    ring = points + [points[0]] if closed else points
    for a, b in zip(ring, ring[1:]):
        if (b - a).Length < 1e-7:
            raise GeometryError(f"two consecutive points coincide at ({a.x:g}, {a.y:g}): a line has no length")
    construction = _bool(ctx, "construction")
    count = len(ring) - 1
    kinds = _segment_kinds(ctx, count, ring, FoamApp)
    geometry, ends, tangent = [], [], None  # ends: (vertex id at the segment's start, at its end)
    for i, (a, b) in enumerate(zip(ring, ring[1:])):
        kind = kinds[i]
        d = b - a
        if kind == "line":
            geometry.append(Part.LineSegment(a, b))
            ends.append((1, 2))
            tangent = FoamApp.Vector(d).normalize()
            continue
        if kind == "tangent_arc":
            n = _left(tangent, FoamApp)
            side = d.dot(n)
            if abs(side) < 1e-9 * max(1.0, d.Length):
                raise GeometryError(f"segment {i} cannot be a tangent arc: its end lies straight ahead of the "
                                    "segment before it (that is a line)")
            centre = a + n * (d.Length ** 2 / (2 * side))
            ccw = side > 0
        else:
            m = kind
            turn = (m - a).cross(b - m).z
            if abs(turn) < 1e-9 * max(1.0, d.Length ** 2):
                raise GeometryError(f"segment {i}: the through point ({m.x:g}, {m.y:g}) is in line with the ends, "
                                    "so no arc passes through the three points")
            centre = Part.Circle(a, m, b).Center
            ccw = turn > 0
        arc, pos = _arc_through_centre(a, b, centre, ccw, Part, FoamApp)
        geometry.append(arc)
        ends.append(pos)
        radial = b - centre
        tangent = (_left(radial, FoamApp) if ccw else _left(radial, FoamApp) * -1).normalize()
    at = _count(ctx, sketch)
    sketch.addGeometry(geometry, construction)

    def joint(i, j):  # the end of segment i meets the start of segment j
        kind = "Tangent" if kinds[j] == "tangent_arc" else "Coincident"
        return Sketcher.Constraint(kind, at + i, ends[i][1], at + j, ends[j][0])

    cons = [joint(i, i + 1) for i in range(count - 1)]
    if closed:
        cons.append(joint(count - 1, 0))
    sketch.addConstraint(cons)
    arcs = [i for i, kind in enumerate(kinds) if kind != "line"]
    _finish(ctx, sketch, "sketch_polyline", created=list(range(at, at + count)), closed=closed,
            construction=construction, arcs=arcs)


# ------------------------------------------------------------------ split / join


def split_sketch_geometry(ctx: HandlerContext) -> None:
    """CAD.SKETCH.SPLIT: cut curve ``geometry`` in two at ``point`` (Sketcher_Split; a closed circle or
    ellipse becomes an arc split there). Constraints follow the pieces as the stock tool keeps them."""
    FoamApp = _foamcad()
    sketch = _sketch(ctx)
    index = _index(_require(ctx, "geometry"), name="geometry", count=_count(ctx, sketch))
    point = _point(_require(ctx, "point"), "point", FoamApp)
    before, held = _count(ctx, sketch), edit_snapshot(sketch)
    try:
        sketch.split(index, point)
    except Exception as exc:  # noqa: BLE001 - the Sketcher's reason is the message
        raise GeometryError(f"cannot split geometry {index} at ({point.x:g}, {point.y:g}): "
                            f"{_split_reason(sketch, index, point) or exc}") from None
    _finish(ctx, sketch, "sketch_split", geometry=index, point_mm=[point.x, point.y],
            added=_count(ctx, sketch) - before, **edit_changes(sketch, held))


def _split_reason(sketch, index: int, point) -> str:
    """BUG-3422: why the Sketcher refused a split, in words, when the point falls on (or beyond) an end of an open
    curve (the kernel only says ``Geom_TrimmedCurve::U1 == U2``); '' when that is not the reason."""
    try:
        curve = sketch.Geometry[index]
        u = curve.parameter(point)
        if curve.isPeriodic():
            return ""
        low, high = sorted((curve.FirstParameter, curve.LastParameter))
        eps = 1e-9 * max(high - low, 1.0)
        on_end = u <= low + eps or u >= high - eps
        nearest = curve.value(min(max(u, low), high))
    except Exception:  # noqa: BLE001 - no better reason than the Sketcher's
        return ""
    if not on_end:
        return ""
    return (f"the point is at or past an end of geometry {index} (nearest point on it ({nearest.x:g}, "
            f"{nearest.y:g})); give a point between its ends")


def _join_ends(sketch, first: int, second: int) -> tuple[int, int]:
    """The end of each curve (1 start, 2 end) of the closest pair of end points, as the GUI joins two curves."""
    best = None
    for a in (1, 2):
        for b in (1, 2):
            gap = (sketch.getPoint(first, a) - sketch.getPoint(second, b)).Length
            if best is None or gap < best[0]:
                best = (gap, a, b)
    return best[1], best[2]


def ends_apart(sketch, first: int, pos1: int, second: int, pos2: int) -> str:
    """Why Join cannot take these two ends, or ''. Also asked by the ribbon's Join Curves. The Sketcher joins ends that
    do not meet by leaving one of them out, which gives a curve of another shape."""
    gap = (sketch.getPoint(first, pos1) - sketch.getPoint(second, pos2)).Length
    if gap <= _MEET:
        return ""
    return f"the ends of geometry {first} and {second} are {gap:g} mm apart: Join needs two ends that meet"


def join_sketch_curves(ctx: HandlerContext) -> None:
    """CAD.SKETCH.JOIN: join two curves end to end into one B-spline (Sketcher_JoinCurves).

    ``points`` names the end of each curve to join (1 start, 2 end; default the closest pair, as the GUI does
    for two picked curves); ends that do not meet are refused. ``continuity`` auto (the default) joins smoothly (g1) when a Tangent constraint
    already holds those ends, else with a corner (g0), as the stock command decides; g0 or g1 forces it.
    """
    sketch = _sketch(ctx)
    params = _params(ctx)
    geometry = _require(ctx, "geometry")
    if not isinstance(geometry, (list, tuple)) or len(geometry) != 2:
        raise input_error(GeometryError("geometry must name exactly two curves"))
    count = _count(ctx, sketch)
    first = _index(geometry[0], name="geometry[0]", count=count)
    second = _index(geometry[1], name="geometry[1]", count=count)
    if first == second:
        raise input_error(GeometryError("geometry must name two different curves"))
    ends = params.get("points")
    if ends is None:
        pos1, pos2 = _join_ends(sketch, first, second)
    else:
        if (not isinstance(ends, (list, tuple)) or len(ends) != 2
                or any(isinstance(e, bool) or e not in (1, 2) for e in ends)):
            raise input_error(GeometryError("points must be two end numbers (1 start, 2 end), one per curve"))
        pos1, pos2 = int(ends[0]), int(ends[1])
    continuity = str(params.get("continuity", "auto")).lower()
    if continuity not in JOIN_CONTINUITY:
        raise input_error(GeometryError(f"continuity must be one of: {', '.join(JOIN_CONTINUITY)}"))
    apart = ends_apart(sketch, first, pos1, second, pos2)
    if apart:
        raise GeometryError(apart)
    tangent = any(c.Type == "Tangent" and {(c.First, c.FirstPos), (c.Second, c.SecondPos)}
                  == {(first, pos1), (second, pos2)} for c in sketch.Constraints)
    if continuity == "auto":
        continuity = "g1" if tangent else "g0"
    try:
        sketch.join(first, pos1, second, pos2, 1 if continuity == "g1" else 0)
    except Exception as exc:  # noqa: BLE001 - the Sketcher's reason is the message
        why = str(exc)
        if continuity == "g1" and not tangent:  # BUG-3422: the kernel says "# Poles and degree mismatch"
            why = ("g1 joins smoothly and needs these ends tangent: no Tangent constraint holds them; add one "
                   f"there first, or join with continuity g0 (Sketcher: {exc})")
        raise GeometryError(f"cannot join geometry {first} (end {pos1}) and {second} (end {pos2}): {why}") from None
    _finish(ctx, sketch, "sketch_join", geometry=[first, second], points=[pos1, pos2], continuity=continuity)


# ------------------------------------------------------------------ carbon copy, construction, driving


def _normal(obj, FoamApp):
    placement = obj.getGlobalPlacement() if hasattr(obj, "getGlobalPlacement") else obj.Placement
    return placement.Rotation.multVec(FoamApp.Vector(0, 0, 1))


def _misaligned(sketch, source, FoamApp) -> str:
    """Why ``source`` does not line up with ``sketch`` for a carbon copy (the stock tool's three tests), or ''."""
    if abs(abs(_normal(sketch, FoamApp).dot(_normal(source, FoamApp))) - 1) > 1e-7:
        return f"{source.Name} is not on a plane parallel to {sketch.Name}"
    across = FoamApp.Vector(1, 0, 0)
    if abs(abs(sketch.Placement.Rotation.multVec(across).dot(source.Placement.Rotation.multVec(across))) - 1) > 1e-7:
        return f"the axes of {source.Name} are turned against those of {sketch.Name}"
    shift = sketch.Placement.inverse().multVec(source.Placement.Base)
    if math.hypot(shift.x, shift.y) > 1e-5:
        return f"the origin of {source.Name} is {math.hypot(shift.x, shift.y):g} mm beside that of {sketch.Name}"
    return ""


def carbon_copy_sketch(ctx: HandlerContext) -> None:
    """CAD.SKETCH.CARBON_COPY: copy the geometry and constraints of sketch ``source`` into ``sketch``
    (Sketcher_CarbonCopy). A source on a plane that is not parallel, with turned axes or a shifted origin is
    refused, as the stock tool refuses it unless Ctrl+Alt is held; ``unaligned: true`` is that Ctrl+Alt. The
    Sketcher refuses what else it does not allow (another body, a sketch that depends on this one).
    ``construction`` copies it as construction."""
    FoamApp = _foamcad()
    sketch = _sketch(ctx)
    source = _sketch_named(ctx, _require(ctx, "source"), "source")
    if source is sketch:
        raise input_error(GeometryError("source must be another sketch"))
    construction = _bool(ctx, "construction")
    unaligned = _bool(ctx, "unaligned")
    if not unaligned:
        reason = _misaligned(sketch, source, FoamApp)
        if reason:
            raise GeometryError(f"{reason}; unaligned: true copies it anyway (the stock tool's Ctrl+Alt)")
    before = _count(ctx, sketch)
    try:
        # BUG-4845: only an aligned copy turns the curves over for a sketch that looks the other way
        sketch.setAllowUnaligned(unaligned)
        sketch.carbonCopy(source.Name, construction)
    except Exception as exc:  # noqa: BLE001 - the Sketcher's reason is the message
        raise GeometryError(f"cannot carbon-copy {source.Name} into {sketch.Name}: {exc}") from None
    finally:
        sketch.setAllowUnaligned(True)  # the Sketcher's own default
    _finish(ctx, sketch, "sketch_carbon_copy", source=source.Name, construction=construction,
            unaligned=unaligned,
            created=list(range(before, _count(ctx, sketch))))


def construction_sketch_geometry(ctx: HandlerContext) -> None:
    """CAD.SKETCH.CONSTRUCTION: make geometry construction (``construction: true``) or normal (false); without
    ``construction`` each one is toggled, as Sketcher_ToggleConstruction does."""
    sketch = _sketch(ctx)
    indices = _indices(ctx, sketch)
    wanted = _params(ctx).get("construction")
    if wanted is not None and not isinstance(wanted, bool):
        raise input_error(GeometryError("construction must be true or false"))
    states = {}
    for index in indices:
        state = (not sketch.getConstruction(index)) if wanted is None else wanted
        if bool(sketch.getConstruction(index)) != state:
            sketch.setConstruction(index, state)
        states[index] = bool(sketch.getConstruction(index))
    _finish(ctx, sketch, "sketch_construction", geometry=indices, construction={str(k): v for k, v in states.items()})


def _constraint_numbers(ctx: HandlerContext, sketch) -> list:
    value = _require(ctx, "constraint")
    values = value if isinstance(value, (list, tuple)) else [value]
    if not values:
        raise input_error(GeometryError("constraint must name at least one constraint"))
    count = int(sketch.ConstraintCount)
    out = []
    for item in values:
        if isinstance(item, str):
            found = [i for i, c in enumerate(sketch.Constraints) if c.Name == item]
            if not found:
                raise GeometryError(f"no constraint is named {item!r}")
            out.append(found[0])
        elif isinstance(item, int) and not isinstance(item, bool) and 0 <= item < count:
            out.append(item)
        else:
            raise GeometryError(f"constraint {item!r} is not a constraint index 0..{count - 1} or a name")
    return sorted(set(out))


def driving_sketch_constraint(ctx: HandlerContext) -> None:
    """CAD.SKETCH.CONSTRAINT.DRIVING: make dimensions driving (``driving: true``) or reference (false); without
    ``driving`` each one is toggled, as Sketcher_ToggleDrivingConstraint does. Only dimensions (and the other
    constraints the Sketcher lets be reference) can change; a refusal names the constraint."""
    sketch = _sketch(ctx)
    numbers = _constraint_numbers(ctx, sketch)
    wanted = _params(ctx).get("driving")
    if wanted is not None and not isinstance(wanted, bool):
        raise input_error(GeometryError("driving must be true or false"))
    states = {}
    for number in numbers:
        constraint = sketch.Constraints[number]
        state = (not constraint.Driving) if wanted is None else wanted
        if constraint.Driving != state:
            try:
                sketch.setDriving(number, state)
            except Exception as exc:  # noqa: BLE001 - the Sketcher's reason is the message
                raise GeometryError(f"constraint {number} ({constraint.Type}) cannot be made "
                                    f"{'driving' if state else 'reference'}: {exc}") from None
        states[number] = bool(sketch.Constraints[number].Driving)
    _finish(ctx, sketch, "sketch_constraint_driving", constraints=numbers,
            driving={str(k): v for k, v in states.items()})


SKETCH_NATIVE_HANDLERS = {
    "CAD.SKETCH.ATTACH": attach_sketch,
    "CAD.SKETCH.REORIENT": reorient_sketch,
    "CAD.SKETCH.MERGE": merge_sketches,
    "CAD.SKETCH.MIRROR_SKETCH": mirror_sketch,
    "CAD.SKETCH.SLOT": slot_sketch,
    "CAD.SKETCH.ARC_SLOT": arc_slot_sketch,
    "CAD.SKETCH.POLYGON": polygon_sketch,
    "CAD.SKETCH.POLYLINE": polyline_sketch,
    "CAD.SKETCH.SPLIT": split_sketch_geometry,
    "CAD.SKETCH.JOIN": join_sketch_curves,
    "CAD.SKETCH.CARBON_COPY": carbon_copy_sketch,
    "CAD.SKETCH.CONSTRUCTION": construction_sketch_geometry,
    "CAD.SKETCH.CONSTRAINT.DRIVING": driving_sketch_constraint,
}
