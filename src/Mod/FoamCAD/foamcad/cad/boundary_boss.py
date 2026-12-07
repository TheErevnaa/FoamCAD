# SPDX-License-Identifier: LGPL-2.1-or-later
"""Boundary boss / base (``CAD.BOUNDARY.BOSS``): a solid from boundary curves.

``mode="sections"`` (default) lofts a solid through two or more closed, planar section profiles in the order
given (smooth through three or more, ``ruled`` for straight segments); the end sections are closed with planar caps.
``guides`` are curves that should run along the result (a corner edge, a spine): they are not interpolated, they
are measured. The deviation of each guide from the lofted surface is reported and a guide further than
``guide_tolerance`` (default 0.01 mm) refuses the operation, so a guide never silently disagrees with the solid.

``mode="boundaries"`` takes one closed loop per face of the solid (``boundaries``): a planar loop becomes a
planar face, a 3-4 edge loop a Coons patch, any other loop a ``Surface::Filling`` face; the faces are sewn into a shell and closed to
a solid. A set of loops that does not enclose a volume is refused with the number and position of the open edges.
A loop of three or four edges becomes an exact Coons patch (it interpolates every boundary curve, BUG-916); any
other loop is a bounded Surface::Filling surface, not an exact one. The report counts both (``coons``, ``filled``).

``result`` is ``base`` (a new solid), ``boss`` (fused into ``target``) or ``cut`` (removed from ``target``).
"""

from __future__ import annotations

from ..facade.envelope import OperationArtifact
from .feature_common import (TOL_MM, base_object, check_solid, cut_refined, diagonal_mm, fuse_refined,
                             profile_edges, publish, refuse, sorted_wires)
from .handlers import GeometryError, HandlerContext, _doc, _foamcad, _object, _recompute, _require
from .safe_solid import NoShellError, solid_from_shell
from .units import to_mm

OP = "CAD.BOUNDARY.BOSS"
MODES = ("sections", "boundaries")
RESULTS = ("base", "boss", "cut")
GUIDE_TOLERANCE_MM = 0.01
GUIDE_SAMPLES = 17


def _names(ctx, key, minimum, what):
    raw = ctx.command.params.get(key)
    names = [raw] if isinstance(raw, str) else list(raw or [])
    if len(names) < minimum:
        word = {2: "two", 4: "four"}.get(minimum, str(minimum))
        raise refuse(OP, f"pass {key}: at least {word} {what}" + (f" (got {len(names)})" if names else ""))
    return [str(n) for n in names]


def _loop(ctx, name, what):
    """(object, closed wire) of a section / boundary object that holds exactly one closed loop."""
    obj, edges = profile_edges(ctx, OP, name, what)
    wires = sorted_wires(OP, edges, what)
    if len(wires) != 1:
        raise refuse(OP, f"{what} {obj.Name} has {len(wires)} loops; give each {what} exactly one closed loop "
                         f"(sketch the inner loops separately)")
    if not wires[0].isClosed():
        raise refuse(OP, f"{what} {obj.Name} is open; it must be a closed loop")
    return obj, wires[0]


def _is_planar(wire) -> bool:
    pts = wire.discretize(Number=48)
    a = pts[0]
    normal = None
    for b in pts[1:]:
        for c in pts[2:]:
            n = (b - a).cross(c - a)
            if n.Length > 1e-9 * max(1.0, (b - a).Length * (c - a).Length):
                normal = n
                normal.normalize()
                break
        if normal is not None:
            break
    if normal is None:
        return False
    return all(abs((p - a).dot(normal)) <= TOL_MM for p in pts)


def _fill(ctx, obj, wire):
    """A Surface::Filling face bounded by ``wire`` (edges of ``obj``)."""
    doc = _doc(ctx)
    edges = obj.Shape.Edges
    subs = []
    for edge in wire.Edges:
        index = next((i for i, e in enumerate(edges, 1) if e.isSame(edge)), None)
        if index is None:
            raise GeometryError(f"{OP}: a boundary edge of {obj.Name} could not be found for filling")
        subs.append(f"Edge{index}")
    from .replay_feature import active  # noqa: PLC0415

    if active() is not None:
        # A parametric rebuild runs inside a document recompute, where no helper object may be added; the
        # same BRepFill plate (Surface::Filling's defaults) is made directly (BUG-911).
        import Part  # noqa: PLC0415

        try:
            return Part.makeFilledFace(list(wire.Edges)).Faces[0]
        except Exception as exc:  # noqa: BLE001 - the kernel's text is the detail
            raise GeometryError(f"{OP}: the loop of {obj.Name} could not be filled ({exc})") from exc
    fill = doc.addObject("Surface::Filling", "BoundaryFill")
    try:
        fill.BoundaryEdges = [(obj, subs)]
        fill.recompute()
        doc.recompute()
        shape = fill.Shape.copy() if fill.Shape is not None and not fill.Shape.isNull() else None
    finally:
        doc.removeObject(fill.Name)
    if shape is None or not shape.Faces:
        raise GeometryError(f"{OP}: Surface::Filling could not fill the loop {obj.Name}; check that its edges form "
                            f"a closed, non-self-crossing loop")
    return shape.Faces[0]


def _coons(ctx, obj, wire):
    """BUG-916: an exact Coons patch (Surface::GeomFillSurface) through a loop of 3 or 4 edges, or None.

    The patch interpolates every boundary curve, so the face carries the loop exactly instead of the bounded
    variational surface of Surface::Filling. Returns None (the caller fills) for loops of other edge counts, in a
    parametric replay (no helper object may be added there) or when the patch does not hold the loop to 1e-6 mm.
    """
    import Part  # noqa: PLC0415
    import Surface  # noqa: F401, PLC0415  (registers Surface::GeomFillSurface)

    from .replay_feature import active  # noqa: PLC0415

    ordered = list(wire.OrderedEdges)
    if len(ordered) not in (3, 4) or active() is not None:
        return None
    doc = _doc(ctx)
    # The stock Coons builder needs boundary curves of at least 4 poles ("Curves are disjoint." otherwise), so each
    # edge goes in as an exact cubic elevation held by a throw-away Part::Feature.
    helpers, shape = [], None
    try:
        for edge in ordered:
            curve = edge.toNurbs().Edges[0].Curve
            if curve.Degree < 3:
                curve.increaseDegree(3)
            helper = doc.addObject("Part::Feature", "BoundaryCoonsEdge")
            helper.Shape = curve.toShape()
            helpers.append(helper)
        patch = doc.addObject("Surface::GeomFillSurface", "BoundaryCoons")
        helpers.append(patch)
        patch.BoundaryList = [(h, ["Edge1"]) for h in helpers[:-1]]
        patch.FillType = "Coons"
        patch.recompute()
        shape = patch.Shape.copy() if patch.Shape is not None and not patch.Shape.isNull() else None
    except Exception:  # noqa: BLE001 - the loop is then filled instead
        shape = None
    finally:
        for helper in reversed(helpers):
            doc.removeObject(helper.Name)
    if shape is None or not shape.Faces:
        return None
    face = shape.Faces[0]
    worst = max((face.distToShape(Part.Vertex(pt))[0] for e in ordered for pt in e.discretize(Number=GUIDE_SAMPLES)),
                default=1.0)
    return face if worst <= 1e-6 and face.isValid() else None


def _free_edges(shell):
    import Part  # noqa: PLC0415

    return [e for e in shell.Edges if len(shell.ancestorsOfType(e, Part.Face)) < 2]


def _from_boundaries(ctx):
    import Part  # noqa: PLC0415

    names = _names(ctx, "boundaries", 4, "closed loops, one per face of the solid")
    faces, filled, exact = [], 0, 0
    for name in names:
        obj, wire = _loop(ctx, name, "boundary")
        if _is_planar(wire):
            face = Part.Face(wire)
        else:
            face = _coons(ctx, obj, wire)
            if face is not None:
                exact += 1
            else:
                face = _fill(ctx, obj, wire)
                filled += 1
        if face is None or face.isNull() or not face.isValid():
            raise GeometryError(f"{OP}: the loop {obj.Name} gave no valid face")
        faces.append(face)
    shell = Part.Shell(faces)
    if not shell.isClosed():
        free = _free_edges(shell)
        where = free[0].CenterOfMass if free else None
        raise refuse(OP, f"the {len(faces)} loops do not enclose a volume: the shell is not closed, {len(free)} free "
                         f"edge(s)" + (f", the first near [{where.x:.4g}, {where.y:.4g}, {where.z:.4g}]" if where else "")
                         + "; add the missing loop or make shared edges coincide (to 1e-7 mm)")
    try:
        solid = solid_from_shell(shell)
    except NoShellError as exc:
        raise refuse(OP, str(exc)) from exc
    if solid.Volume < 0:
        shell.reverse()
        solid = solid_from_shell(shell)
    if filled:  # BUG-916: a Surface::Filling face meets its loop within a tolerance; say so instead of passing silently
        ctx.warnings.append(f"{OP}: {filled} non-planar loop(s) of more than 4 edges are closed with a fitted "
                            f"(Surface::Filling) face that meets its edges within a tolerance, not exactly; split such "
                            f"a loop into 3- or 4-edge loops for an exact Coons patch")
    return solid, {"faces": len(faces), "filled": filled, "coons": exact, "loops": names}


def _from_sections(ctx):
    import Part  # noqa: PLC0415

    names = _names(ctx, "sections", 2, "closed section profiles")
    wires = [_loop(ctx, name, "section")[1] for name in names]
    from types import SimpleNamespace  # noqa: PLC0415
    from . import loft_precheck  # noqa: PLC0415 - BUG-2722: the same sections OCC lofts wrong for CAD.LOFT

    loft_precheck.guard([SimpleNamespace(Name=n, Shape=w) for n, w in zip(names, wires)], operation=OP)
    ruled = bool(ctx.command.params.get("ruled", False))
    try:
        solid = Part.makeLoft(wires, True, ruled)
    except Exception as exc:  # noqa: BLE001 - the kernel's text is the located detail
        raise GeometryError(f"{OP}: the sections could not be lofted into a solid ({exc}); the end sections must "
                            f"be planar, and every section needs the same kind of loop") from exc
    if solid.isNull() or not solid.Solids:
        raise GeometryError(f"{OP}: lofting {', '.join(names)} gave no solid")
    solid = solid.Solids[0]
    if solid.Volume < 0:
        solid.reverse()
    guides = []
    tol = to_mm(ctx.command.params["guide_tolerance"]) if ctx.command.params.get("guide_tolerance") is not None else GUIDE_TOLERANCE_MM
    skin = solid.Shells[0]
    for name in ([ctx.command.params["guides"]] if isinstance(ctx.command.params.get("guides"), str)
                 else list(ctx.command.params.get("guides") or [])):
        obj, edges = profile_edges(ctx, OP, name, "guide")
        worst = 0.0
        for edge in edges:
            for point in edge.discretize(Number=GUIDE_SAMPLES):
                worst = max(worst, skin.distToShape(Part.Vertex(point))[0])
        if worst > tol:
            raise refuse(OP, f"guide {obj.Name} deviates {worst:.4g} mm from the lofted solid (limit {tol:g} mm); "
                             f"a guide must run along the sections' corners or edges, or raise guide_tolerance")
        guides.append({"guide": obj.Name, "deviation_mm": worst})
    return solid, {"sections": len(names), "ruled": ruled, "guides": guides,
                   "guide_tolerance_mm": tol, "section_names": names}


def boundary_boss(ctx: HandlerContext) -> None:
    """CAD.BOUNDARY.BOSS: a solid from sections (with verified guides) or from boundary loops."""
    p = ctx.command.params
    mode = str(p.get("mode", "sections")).lower()
    if mode not in MODES:
        raise refuse(OP, f"mode {mode!r} must be one of: {', '.join(MODES)}")
    result_kind = str(p.get("result", "base")).lower()
    if result_kind not in RESULTS:
        raise refuse(OP, f"result {result_kind!r} must be one of: {', '.join(RESULTS)}")
    target = base_object(ctx, OP, "target") if result_kind != "base" else None
    if result_kind != "base" and target is None:
        raise refuse(OP, f"result={result_kind} needs target: the solid to {'fuse into' if result_kind == 'boss' else 'cut'}")
    solid, details = _from_sections(ctx) if mode == "sections" else _from_boundaries(ctx)
    check_solid(OP, solid, "boundary solid")
    if result_kind == "base":
        final, consumed = solid, ()
    else:
        final = (fuse_refined if result_kind == "boss" else cut_refined)(target.Shape, solid)
        check_solid(OP, final, f"{result_kind} of the boundary solid")
        change = final.Volume - target.Shape.Volume
        if (result_kind == "boss" and change <= 1e-9) or (result_kind == "cut" and change >= -1e-9):
            raise GeometryError(f"{OP}: the {result_kind} changed no material in {target.Name}; the boundary solid "
                                f"does not overlap or touch it")
        consumed = (target,)
    made = publish(ctx, OP, final, "BoundaryBoss", consumed=consumed, name=p.get("name") or None)
    payload = {"mode": mode, "result": result_kind, "volume_mm3": round(final.Volume, 9),
               "solid_volume_mm3": round(solid.Volume, 9), "feature": made.Name}
    payload.update(details)
    ctx.artifacts.append(OperationArtifact(kind="boundary_report", payload=payload))


BOUNDARY_HANDLERS = {OP: boundary_boss}
