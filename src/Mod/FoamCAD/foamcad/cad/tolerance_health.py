# SPDX-License-Identifier: LGPL-2.1-or-later
"""Edge/vertex tolerances that come from the geometry (BUG-2474, BUG-2473).

OCCT tolerances only grow. Refine (``removeSplitter``) merges faces and keeps their edges' old pcurves, so an
edge whose curve lies on both faces within 1e-11 mm can be stamped 40.7 km wide (the pavilion), and every
Boolean, ``isInside`` and STEP write near it then goes wrong. Here:

* `retolerance` rebuilds the pcurves of over-wide edges and recomputes every tolerance from the geometry,
  reporting before/after and how many edges/vertices changed, and naming any vertex the geometry itself
  needs wider than the bound (edges that end far from their shared vertex: a topology fault, not a tolerance);
* `tolerance_fault` is the commit rule: a result may not carry a tolerance more than `GROWTH` times what its
  geometry needs, past `DIAGONAL` of its size and `GROWTH` times what it inherited;
* `refined` is refine that keeps that rule, and `tight_copy` / `loosened` hold an un-repaired body tight for
  one Boolean (the direct edit's guard).
"""

from __future__ import annotations

#: A result's largest tolerance may be at most GROWTH times what its geometry needs and what it inherited;
#: below DIAGONAL of its bounding-box diagonal it is never questioned. The same numbers as BUG-2164's refine
#: guard (`cad.handlers.refine_inflated`).
GROWTH = 100.0
DIAGONAL = 1.0e-4
#: The tolerance an edge is reset to before the geometry decides what it needs.
FLOOR = 1.0e-7
#: BUG-2497: what a tolerance grown back from the geometry gets on top of the deviation it was measured at. BRepCheck
#: measures again wherever the body stands; on the pavilion vents50 (coordinates to 47 m) edges stamped at exactly
#: their deviation (1.4e-7 mm) came out 1e-11 mm over it under a 0.001 mm translation: "Unorientable shape" on 9
#: faces. 1e-8 mm is a few ulps of a coordinate of 10 km, and a tenth of FLOOR.
ROUNDOFF = 1.0e-8
_EDGE, _VERTEX = 6, 7  # TopAbs_EDGE, TopAbs_VERTEX for ShapeFix.ShapeTolerance.setTolerance


def valid_in_own_frame(shape, trusted=None, frame=None) -> bool:
    """``shape.isValid(trusted)`` judged in the body's own frame: the one validity rule of every FoamCAD gate
    (BUG-2497). BRepCheck is not frame-independent: the pavilion vents50 body, valid at the identity, fails it as
    Unorientable on 9 B-spline faces under Placement (1000,-2000,300) yaw 30 (2A r12). ``frame`` is the Placement the
    body was built under -- its own (the default), or for a result the Placement of the body it was computed from;
    the shape is checked with that frame taken off. At the identity nothing is copied and ``trusted`` applies; a
    moved copy shares no sub-shape with the operands, so it is checked whole.

    The frame is taken off exactly: BRepCheck fails vents50 even under the round-off of frame^-1 x frame read back
    from a shape (1e-16), so a remainder within 1e-9 of the identity is the identity. A Boolean of a placed body is
    computed in its own frame for the same reason (`fuzzy_boolean.compute`): its world-frame result cannot be
    brought back exactly."""
    own = getattr(shape, "Placement", None)
    if own is None or (own.isIdentity() if frame is None else frame.isIdentity()):
        if trusted:
            try:
                return bool(shape.isValid(list(trusted)))
            except TypeError:  # isValid takes no operands in this core
                pass
        return bool(shape.isValid())
    import FreeCAD  # noqa: PLC0415

    local = FreeCAD.Placement() if frame is None else frame.inverse().multiply(own)
    if local.isIdentity(1e-9):
        local = FreeCAD.Placement()
    moved = shape.copy(False)
    moved.Placement = local
    return bool(moved.isValid())


def max_tolerance(shape) -> float:
    """The largest edge or vertex tolerance of ``shape`` (0.0 for a shape with neither): the one tolerance measure of
    the commit rule, the Boolean guard and the worker's attest. Faces are not counted: a valid shape has
    face <= edge <= vertex tolerance, and a refine-inflated body carries its excess on edges and vertices. Two C++
    scans (``getTolerance``), 0.03 s on the pavilion instead of 0.3 s for a Python loop."""
    if not hasattr(shape, "getTolerance"):  # a test double with Edges/Vertexes only
        return max([e.Tolerance for e in shape.Edges] + [v.Tolerance for v in shape.Vertexes] + [0.0])
    import Part  # noqa: PLC0415 - Contract 7: no Part at import
    return max(shape.getTolerance(1, Part.Edge), shape.getTolerance(1, Part.Vertex), 0.0)


#: (shape, bounding-box diagonal) of the last few shapes `bound` measured: a BoundBox is 36 ms on the pavilion and
#: one routed commit asked it five times (the heal test of each operand, then the commit rule).
_DIAGONALS = []
_DIAGONALS_KEEP = 8


def _diagonal(shape) -> float:
    from .shape_memo import _equal  # noqa: PLC0415 - same TShape at the same placement

    for known, diagonal in _DIAGONALS:
        if _equal(known, shape):
            return diagonal
    diagonal = float(shape.BoundBox.DiagonalLength)
    _DIAGONALS.insert(0, (shape, diagonal))
    del _DIAGONALS[_DIAGONALS_KEEP:]
    return diagonal


def forget_shapes() -> None:
    """Drop the remembered shapes when a document closes (open-190 L-1: they kept a closed document's shapes)."""
    _DIAGONALS.clear()


def bound(shape, inherited: float = 0.0) -> float:
    """The largest tolerance ``shape`` may carry whatever its geometry: DIAGONAL of its size, or GROWTH times
    what its operands had."""
    return max(DIAGONAL * _diagonal(shape), GROWTH * inherited)


def _edge_ends(shape, vertex) -> list:
    """Where the edges of ``shape`` that use ``vertex`` really end there: the curve point at the end the vertex
    is bound to (both ends for an edge closed on it)."""
    import Part  # noqa: PLC0415

    ends = []
    for edge in shape.ancestorsOfType(vertex, Part.Edge):
        if edge.firstVertex(False).isSame(vertex):
            ends.append(edge.valueAt(edge.FirstParameter))
        if edge.lastVertex(False).isSame(vertex):
            ends.append(edge.valueAt(edge.LastParameter))
    return ends


def vertex_gap(shape, vertex) -> float:
    """How far the farthest edge end bound to ``vertex`` is from it."""
    return max([(p - vertex.Point).Length for p in _edge_ends(shape, vertex)] + [0.0])


def faces_past_surface(shape) -> list[str]:
    """Faces whose parameter range runs past the end of a non-periodic surface: refine united the faces on
    both sides of a closed surface's seam, and the part past the end lies on extrapolated geometry. No
    tolerance repair heals that; the body has to be rebuilt without refine (or split at the seam)."""
    past = []
    for i, face in enumerate(shape.Faces):
        try:
            surface = face.Surface
            u0, u1, v0, v1 = surface.bounds()
            a0, a1, b0, b1 = face.ParameterRange
        except Exception:  # noqa: BLE001 - a face without a readable surface is not this fault
            continue
        slack_u, slack_v = 1e-9 * max(1.0, u1 - u0), 1e-9 * max(1.0, v1 - v0)
        if ((not surface.isUPeriodic() and abs(u1 - u0) < 1e99 and (a0 < u0 - slack_u or a1 > u1 + slack_u))
                or (not surface.isVPeriodic() and abs(v1 - v0) < 1e99 and (b0 < v0 - slack_v or b1 > v1 + slack_v))):
            past.append(f"Face{i + 1}")
    return past


def retolerance(shape, refit_above: float | None = None) -> tuple:
    """(copy, report): a copy of ``shape`` whose tolerances come from its geometry.

    Every vertex wider than ``refit_above`` (default: `DIAGONAL` of the size, at least 1e-3 mm) is moved to
    where its edges end (refine can leave a vertex metres from the edge ends bound to it: the pavilion's
    Vertex3988, 56 m off); edges that wide get their pcurves rebuilt on every face; then every tolerance is
    reset to `FLOOR` and grown back to what the 3D curve and pcurves need (sameParameter) and what the edge
    ends need at each vertex. ``report`` holds before/after
    maxima, how many edges/vertices changed, the vertices moved, and ``wide_vertices``: vertices the geometry
    still needs wider than `bound` (with the gap to the farthest edge end), which no repair here can heal.
    """
    import Part  # noqa: PLC0415

    before_edges = [e.Tolerance for e in shape.Edges]
    before_vertices = [v.Tolerance for v in shape.Vertexes]
    before = max(before_edges + before_vertices + [0.0])
    size = shape.BoundBox.DiagonalLength
    limit = refit_above if refit_above is not None else max(1e-3, DIAGONAL * size)
    agree = max(1e-4, 1e-8 * size)
    fixed = shape.copy()
    wide_before = [(i, v.Point) for i, v in enumerate(fixed.Vertexes) if v.Tolerance > limit]
    if wide_before:
        # ShapeFix::FixVertexPosition alone: each vertex wider than ``limit`` goes to where its edges end
        moving = Part.ShapeFix.Shape(fixed)
        moving.FixSolidMode = False
        moving.FixSameParameterMode = False
        moving.FixVertexTolMode = False
        moving.FixVertexPositionMode = True
        moving.Precision = limit
        moving.MaxTolerance = limit
        moving.perform()
        fixed = moving.shape()
    moved = []
    if len(fixed.Vertexes) == len(before_vertices):
        for i, point in wide_before:
            gap = (fixed.Vertexes[i].Point - point).Length
            if gap > agree:
                moved.append({"vertex": f"Vertex{i + 1}", "from": tuple(round(c, 3) for c in point),
                              "to": tuple(round(c, 3) for c in fixed.Vertexes[i].Point), "gap_mm": round(gap, 3)})
    edge_fix, limits = Part.ShapeFix.Edge(), Part.ShapeFix.ShapeTolerance()

    def refit_pcurves(edges):
        for edge in edges:
            for face in fixed.ancestorsOfType(edge, Part.Face):
                if edge.isSeam(face):
                    continue  # a seam keeps its two pcurves
                edge_fix.fixRemovePCurve(edge, face)
                edge_fix.fixAddPCurve(edge, face, False, FLOOR)

    def recompute():
        limits.limitTolerance(fixed, FLOOR, FLOOR)
        Part.ShapeFix.sameParameter(fixed, True, FLOOR)
        # BUG-2497: sameParameter stamps each edge at exactly the deviation it measured, so BRepCheck, measuring
        # again under another Placement, decided validity by round-off; every edge, then every vertex, gets ROUNDOFF
        for edge in fixed.Edges:
            limits.setTolerance(edge, edge.Tolerance + ROUNDOFF, _EDGE)
        for edge in fixed.Edges:
            edge_fix.fixVertexTolerance(edge)
        for vertex in fixed.Vertexes:
            limits.setTolerance(vertex, vertex.Tolerance + ROUNDOFF, _VERTEX)

    wide_edges = [e for e in fixed.Edges if e.Tolerance > limit]
    refit = len(wide_edges)
    refit_pcurves(wide_edges)
    recompute()
    # a vertex still wide with its edges meeting in 3D has a pcurve ending elsewhere on a face: refit those too
    seen = set()
    again = []
    for vertex in fixed.Vertexes:
        if vertex.Tolerance > limit:
            for edge in fixed.ancestorsOfType(vertex, Part.Edge):
                if edge.hashCode() not in seen:
                    seen.add(edge.hashCode())
                    again.append(edge)
    if again:
        refit += len(again)
        refit_pcurves(again)
        recompute()
    after_edges = [e.Tolerance for e in fixed.Edges]
    after_vertices = [v.Tolerance for v in fixed.Vertexes]
    edge_cap = bound(fixed)
    wide = [{"vertex": f"Vertex{i + 1}", "at": tuple(round(c, 3) for c in v.Point),
             "gap_mm": round(vertex_gap(fixed, v), 3)}
            for i, v in enumerate(fixed.Vertexes) if v.Tolerance > edge_cap]
    return fixed, {
        "max_tolerance_before_mm": before,
        "max_tolerance_after_mm": max(after_edges + after_vertices + [0.0]),
        "edges_refit": refit,
        "edges_changed": sum(1 for a, b in zip(before_edges, after_edges) if abs(a - b) > 1e-12),
        "vertices_changed": sum(1 for a, b in zip(before_vertices, after_vertices) if abs(a - b) > 1e-12),
        "vertices_moved": moved,
        "wide_vertices": wide,
        "faces_past_surface": faces_past_surface(fixed) if wide else [],
    }


def needed_tolerance(shape) -> float:
    """The largest tolerance the geometry of ``shape`` needs (`retolerance` on a copy)."""
    return retolerance(shape)[1]["max_tolerance_after_mm"]


def tolerance_fault(shape, inherited: float = 0.0, given: float = 0.0) -> str | None:
    """The commit rule (BUG-2474): None when ``shape`` keeps it, else why not.

    A result breaks it when its largest tolerance is past `bound` (DIAGONAL of its size, GROWTH times
    ``inherited`` -- its operands' largest) and either more than GROWTH times what its geometry needs, or its
    geometry itself needs more than the bound because its topology is wrong (an edge ending farther than the bound
    from its vertex, or a face past its surface: BUG-2502) and more than ``given``, the
    tolerance the user gave the operation (BUG-2496: a Sew across a 0.02 mm gap needs 0.02 mm by definition; a
    fuzzy Boolean's gap likewise). A shape carrying no more than ``given`` keeps the rule whatever its geometry
    needs: the operation was asked for, or chose and reported, that tolerance -- it is not inherited inflation
    (round 15: SHARE_TOPOLOGY's auto_tolerance). The cheap test runs first; the geometry is only measured for a
    shape past the bound.
    """
    if shape is None or shape.isNull() or not (shape.Edges or shape.Vertexes):
        return None
    carried, cap = max_tolerance(shape), bound(shape, inherited)
    if carried <= max(cap, given):  # round 15: no more than the operation was given (a Sew or share gap) asks for
        return None
    report = retolerance(shape)[1]
    needed = report["max_tolerance_after_mm"]
    if needed <= given:
        cap = max(cap, given)
    # Needing more than the bound is a fault only where the measurement shows wrong topology: an edge that ends
    # farther than the cap from its vertex, or a face past its surface (BUG-2502). A curve that lies within its
    # construction's tolerance of its surface (a fill or an approximation), or a shape without extent (a lone
    # vertex: bound 0), needs what it carries; then only "carries more than GROWTH x the need" applies.
    report["wide_vertices"] = [w for w in report["wide_vertices"] if w["gap_mm"] > cap]
    if needed > cap and report["faces_past_surface"]:
        return (f"carries a {carried:.4g} mm tolerance and its geometry needs {needed:.4g} mm, over the "
                f"{cap:.4g} mm its size allows: {', '.join(report['faces_past_surface'][:5])} run past the end of "
                f"their surface (refine united faces across a closed surface's seam); rebuild without refine")
    if needed > cap and report["wide_vertices"]:
        gaps = ", ".join(f"{w['vertex']} (edges end {w['gap_mm']:g} mm from it)" for w in report["wide_vertices"][:3])
        return (f"carries a {carried:.4g} mm tolerance and its geometry needs {needed:.4g} mm, over the "
                f"{cap:.4g} mm its size allows: {gaps or 'edges do not meet'}; the topology is wrong there, "
                f"not the tolerance")
    if carried > GROWTH * needed:
        return (f"carries a {carried:.4g} mm tolerance where its geometry needs {needed:.4g} mm "
                f"(more than {GROWTH:g}x; run PREP.FIX_INEXACT_EDGES or rebuild without refine)")
    return None


def damaged(shape) -> bool:
    """Inherited tolerance damage: a largest tolerance above `bound` with nothing inherited (DIAGONAL of the
    body's size; 11 mm on the pavilion). The test is two C++ scans; a clean body costs nothing more."""
    try:
        return not shape.isNull() and max_tolerance(shape) > bound(shape)
    except Exception:  # noqa: BLE001 - a shape without extent (an empty compound) carries no tolerance
        return False


#: The last few heals: (damaged shape, healed copy or None, report). A preview and the commit of one edit, or a
#: second edit before the first commits, heal one body state once (`isPartner`: the same TShape).
_HEALED = []
_HEALED_KEEP = 4


def _fingerprint(shape) -> tuple:
    """The same damaged body in another document or process-local copy (a preview's staged clone, then the
    commit's replica object: different TShapes, one body): element counts, the exact largest tolerance and the
    box. A refine-inflated tolerance is an arbitrary float, so two different bodies do not share it."""
    box = shape.BoundBox
    return (len(shape.Faces), len(shape.Edges), len(shape.Vertexes), max_tolerance(shape),
            round(box.XMin, 6), round(box.YMin, 6), round(box.ZMin, 6),
            round(box.XMax, 6), round(box.YMax, 6), round(box.ZMax, 6))


def _unshared(shape):
    """BUG-2535: a memo hands out its own topology copy (geometry shared), never the entry itself. The entry is
    installed in a document (and, matched by fingerprint, in a preview's clone of it), and a recompute there that
    rewrites tolerances in place (a refine on shared edges: 0.0102 -> 4.07e7 mm) poisoned every later hit."""
    return shape.copy(False)


def healed(shape, alongside=None, made=None):
    """``(copy, report)``: ``shape`` with its tolerances from its geometry (`retolerance`) when that copy is
    within `bound`, else None (edges that do not meet: only a rebuild helps). The report adds the relative
    volume change. Six seconds on the pavilion's vents50, paid once per body state. ``alongside(copy)`` (BUG-3762:
    the caller's validity test) runs while the volumes are measured, when a copy is made here. ``made``: the
    `retolerance` result of this body when the caller has it already (BUG-5098)."""
    key = _fingerprint(shape)
    for source, fixed, report in _HEALED:
        # partners and fingerprints ignore location: the same TShape under another Placement is another body state
        if ((source.isPartner(shape) or report.get("fingerprint") == key)
                and source.Placement.isSame(shape.Placement, 1e-12)):
            return None if fixed is None else (_remembered(_unshared(fixed), report), report)
    fixed, report = made or retolerance(shape)
    report["fingerprint"] = key
    if report["wide_vertices"] or report["max_tolerance_after_mm"] > bound(fixed):
        fixed = None
    else:
        from .shape_memo import recall_volume  # noqa: PLC0415

        from .occt_threads import apart, side_by_side  # noqa: PLC0415

        known = recall_volume(shape)  # BUG-2372: the host measured it already (2.5 s on the pavilion)
        # signed, as measured: a routed edit's host seeds its memo. BUG-3762 (lane D run 7): beside the caller's
        # validity test of ``fixed`` it is measured on a copy of the topology (`apart`), or the two run in turn
        measured = (lambda: apart(fixed)) if alongside is not None else (lambda: fixed)
        calls = [lambda: float(measured().Volume)]
        if known is not None:
            calls.append(lambda: known)
        else:
            calls.append(lambda: float(shape.Volume))
        if alongside is not None:
            calls.append(lambda: alongside(fixed))
        got = side_by_side(*calls)  # BUG-3762: the integrals and isValid release the GIL
        report["volume_mm3"], before = got[0], abs(float(got[1]))
        report["volume_change"] = abs(abs(report["volume_mm3"]) - before) / before if before else 0.0
    _HEALED.insert(0, (shape, fixed, report))
    del _HEALED[_HEALED_KEEP:]
    return None if fixed is None else (_remembered(_unshared(fixed), report), report)


def _remembered(shape, report):
    """``shape`` with its volume (``report["volume_mm3"]``) in the volume memo: the next repair step and the edit
    measure it otherwise (BUG-2372: 2.5 s per measurement on the pavilion)."""
    from .shape_memo import remember_volume  # noqa: PLC0415

    remember_volume(shape, report["volume_mm3"])
    return shape


def refined(shape):
    """``shape.removeSplitter()`` when refining keeps the commit rule, else ``shape`` as it is.

    Refine is the operation that inflates (BUG-2474): its merged faces keep pcurves fitted to the old faces.
    The refined result is retoleranced from its geometry when refine raised its tolerance (`tight_refined`); if its
    geometry still needs more (refine united faces past a surface's end, or left edges that do not meet) the
    unrefined shape is kept -- coplanar faces stay split, the body stays right.
    """
    try:
        merged = shape.removeSplitter()
    except Exception:  # noqa: BLE001 - OCCT cannot merge here: the split faces stay
        return shape
    if merged is shape:
        return shape
    if merged.isNull() or merged.ShapeType != shape.ShapeType:
        return shape
    if _refine_fell_back(merged, shape):
        return shape
    return tight_refined(merged, shape)  # validated by the caller, as the unrefined result would have been


def _refine_fell_back(merged, shape) -> bool:
    """BUG-2526: removeSplitter refines a topology copy, so its result shares no TShape with its input unless refine
    gave up (the refined copy was no longer closed, or OCCT failed) and handed the input back unchanged. That is
    "refine unsound", not "nothing to merge": say so instead of passing it on silently."""
    try:
        same = bool(merged.isSame(shape))
    except Exception:  # noqa: BLE001 - a stand-in without isSame: nothing to judge
        return False
    if same:
        try:
            import FoamApp  # noqa: PLC0415

            FoamApp.Console.PrintWarning("[FoamCAD] Refine skipped: refining made the shape unsound (not closed), "
                                         "so the unrefined shape is kept and coplanar faces stay split.\n")
        except ImportError:  # plain CPython: no console
            pass
    return same


#: BUG-2481 / BUG-2488: how far refine may raise a result's largest tolerance over its unrefined input's before the
#: merged result is retoleranced from its geometry; at or below REFINE_QUIET it is never questioned.
REFINE_GROWTH = 10.0
REFINE_QUIET = 1.0e-4


def tight_refined(merged, raw=None, reference=None):
    """The one refine rule for every path (Pull, Boolean worker, Boolean commit): ``merged`` (refine's output) when
    its largest tolerance is at most REFINE_GROWTH times ``reference`` (default: the unrefined ``raw``'s), or
    REFINE_QUIET; else ``merged`` retoleranced from its geometry when that comes back within the same limit; else
    ``raw``, because the merged geometry itself needs more. A caller with no unrefined shape (``raw`` None: the
    in-process Boolean commit, judged against its operands) has nothing better to fall back to, so it gets the
    retoleranced shape whenever no vertex needs a wide tolerance -- a Boolean's own cut edges may need more than its
    operands carried (0.002052 mm on a Cut of the normalised pavilion) -- and None only when one does.

    Refine is well under the size bound and still wrong: on the pavilion door jamb removeSplitter left 1.678 mm on
    vertices whose geometry needs 0.004979 mm, and the same 1.678 mm on a Cut of the normalised pavilion whose
    unrefined result carries 8.8e-5 mm."""
    if merged is raw:
        return raw
    try:
        base = max(max_tolerance(raw) if reference is None else float(reference), FLOOR)
        limit = max(REFINE_GROWTH * base, REFINE_QUIET)
        if max_tolerance(merged) <= limit:
            return merged
        fixed = tightened(merged, limit if raw is not None else None)
    except Exception:  # noqa: BLE001 - a stand-in without tolerances: refine as before
        return merged
    return raw if fixed is None else fixed


def tightened(shape, limit=None):
    """``shape`` retoleranced from its geometry, or None when a vertex still needs a wide tolerance (edges that do
    not meet) or the result is past ``limit``: the half of `tight_refined` a Fillet result uses too (BUG-2474 --
    the pavilion fillet carried 13.15 mm where its geometry needs 1.096 mm). The caller validates the shape."""
    fixed, report = retolerance(shape)
    if report["wide_vertices"] or (limit is not None and max_tolerance(fixed) > limit):
        return None
    return fixed


def tight_copy(solid):
    """``solid`` with its tolerances from its geometry (`retolerance`), for one Boolean: the guard for a body
    nobody repaired (BUG-2442). A vertex the geometry still needs wider than 1 mm (edges that do not meet) is
    held tight for the Boolean only -- `loosened` gives it back what its edges need afterwards. A body whose
    largest tolerance is 0.1 mm or less is returned as it is."""
    import Part  # noqa: PLC0415

    if max_tolerance(solid) <= 0.1:
        return solid
    tight = retolerance(solid)[0]
    limits = Part.ShapeFix.ShapeTolerance()
    for vertex in tight.Vertexes:
        if vertex.Tolerance > 1.0:
            limits.setTolerance(vertex, 1e-3)
    return tight


def loosened(shape):
    """Every vertex of ``shape`` as wide as its edges need (undoes the hold of `tight_copy`)."""
    import Part  # noqa: PLC0415

    edge_fix = Part.ShapeFix.Edge()
    for edge in shape.Edges:
        edge_fix.fixVertexTolerance(edge)
    return shape


def repair(shape):
    """What an edit does to a body it names before computing on it, once per body state: ``(shape', heal, reclose)``.

    ``heal`` is the `healed` report when the body carried inherited tolerance damage (BUG-2473) and could be
    healed, ``reclose`` the `closure_health.reclosed` report when the body's sub-shapes carried long location
    chains (a long feature history) and were rebuilt with them baked in (BUG-2488: Booleans and classifiers on such
    a body are several times slower; the geometry is unchanged). ``shape'`` is ``shape`` when neither applied. The
    scan for the second is 0.3 s on the pavilion; the repairs are seconds, memoised per body."""
    from .closure_health import unclosed  # noqa: PLC0415

    fixed, heal, again = shape, None, None
    hurt = damaged(shape)
    if not hurt and not unclosed(shape):
        return fixed, heal, again
    key = _cache_key(shape)  # BUG-2372: a preview child, a worker and the GUI process each repaired the same body
    cached = _cache_get(key)
    if cached is not None:
        return cached
    with _repairing(key) as lock:  # BUG-3762: a repair of this body running in another process (the warm-up) is waited for
        cached = _cache_get(key)
        if cached is not None:
            return _noted_wait(cached, lock.waited)
        return _repaired(shape, key, hurt)


#: BUG-3762: a wait for a warm-up's repair at least this long is named in the edit's warnings
WAIT_NOTE_S = 1.0


def _noted_wait(got, seconds):
    """``got`` (a cache entry, its reports fresh dicts) with ``repair_wait_s`` on its first report when the edit
    waited `WAIT_NOTE_S` or more for the rest of a repair started ahead of it (`warm`)."""
    report = got[2] or got[1]
    if report is not None and seconds >= WAIT_NOTE_S:
        report["repair_wait_s"] = round(seconds, 1)
    return got


def _repaired(shape, key, hurt):
    """`repair`'s work on a body the cache does not hold."""
    from .closure_health import reclosed, unclosed  # noqa: PLC0415

    fixed, heal, again = shape, None, None
    got = _baked_then_healed(shape) if hurt else None
    if got is not None:
        _cache_put(key, *got, valid=True)  # `_baked_then_healed` judged its healed copy valid
        return got
    if hurt:
        got = healed(shape)
        if got is not None:
            fixed, heal = got
    if unclosed(fixed):
        got = reclosed(fixed)
        if got is not None:
            fixed, again = got
    if heal is not None or again is not None:
        _cache_put(key, fixed, heal, again, valid=again is not None)  # `reclosed` judged its copy valid
    return fixed, heal, again


#: BUG-2372: repairs shared between processes (the GUI, its preview children and offload workers each repaired one
#: body: 27 s apiece on the pavilion). Keyed on the body's content, not on a TShape: element counts, largest
#: tolerance, Placement and a digest of every vertex point (exact through a binary or text BREP round trip).
CACHE_KEEP = 4


#: BUG-3762: the cache folder a host hands its supervised workers (`Host/supervisor`), whose own environment has no
#: LOCALAPPDATA and a private TEMP per worker: without it every worker kept its own cache and lock, so the warm-up a
#: tool starts on one worker never reached the commit on another, and both repaired the body cold side by side.
CACHE_ENV = "FOAMCAD_REPAIR_CACHE"


def cache_dir(environ=None):
    """The repair cache folder for ``environ`` (default: this process's environment): `CACHE_ENV` when set, else
    ``%LOCALAPPDATA%/FoamCAD/repair-cache``, else the same under the temp folder."""
    import os  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    environ = os.environ if environ is None else environ
    if environ.get(CACHE_ENV):
        return environ[CACHE_ENV]
    return os.path.join(environ.get("LOCALAPPDATA") or tempfile.gettempdir(), "FoamCAD", "repair-cache")


def _cache_dir():
    return cache_dir()


def _cache_key(shape):
    """The content key of ``shape``, or None for a shape it cannot read (a stand-in: no cache)."""
    try:
        import hashlib  # noqa: PLC0415

        digest = hashlib.sha256()
        digest.update(repr((len(shape.Faces), len(shape.Edges), len(shape.Vertexes),
                            "%.12g" % max_tolerance(shape),
                            tuple("%.12g" % v for v in shape.Placement.toMatrix().A))).encode())
        for vertex in shape.Vertexes:
            point = vertex.Point
            digest.update(repr((point.x, point.y, point.z)).encode())
        return digest.hexdigest()
    except Exception:  # noqa: BLE001
        return None


#: BUG-3762: how long a repair waits for another process's repair of the same body (the warm-up a direct tool
#: starts when it opens, `warm`) before it repairs on its own. The cold repair of VentSmall is 25-35 s.
REPAIR_WAIT_S = 180.0


class _repairing:
    """BUG-3762: one repair of a body at a time across processes. Holds an OS lock on ``<key>.lock`` in the cache
    folder while the body is repaired; a second process waits for it (then finds the cache entry) instead of
    repairing the same body cold beside it. The OS drops the lock with a process that dies (a killed worker), so a
    waiter never waits on a dead holder. No cache key, a folder it cannot write, or `REPAIR_WAIT_S` passed: no lock."""

    def __init__(self, key):
        self.key, self.handle, self.waited = key, None, 0.0

    def __enter__(self):
        if self.key is None:
            return self
        import os  # noqa: PLC0415
        import time  # noqa: PLC0415

        try:
            folder = _cache_dir()
            os.makedirs(folder, exist_ok=True)
            self.handle = open(os.path.join(folder, self.key + ".lock"), "a+b")  # noqa: SIM115 - held across the repair
        except OSError:
            return self
        started = time.monotonic()
        deadline = started + REPAIR_WAIT_S
        while not _try_lock(self.handle):
            if time.monotonic() >= deadline:
                self.handle.close()
                self.handle = None
                break
            time.sleep(0.2)
        self.waited = time.monotonic() - started  # BUG-3762: named in the edit's warnings (`_noted_wait`)
        return self

    def __exit__(self, *exc):
        if self.handle is not None:
            _unlock(self.handle)
            self.handle.close()
            self.handle = None
        return False


def _try_lock(handle) -> bool:
    try:
        if _windows():
            import msvcrt  # noqa: PLC0415

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl  # noqa: PLC0415

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(handle) -> None:
    try:
        if _windows():
            import msvcrt  # noqa: PLC0415

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl  # noqa: PLC0415

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def _windows() -> bool:
    import os  # noqa: PLC0415

    return os.name == "nt"


def warm(shape) -> bool:
    """BUG-3762: `repair` ``shape`` ahead of the edit that will need it, so its commit finds the repair in the shared
    cache (or waits for the rest of this one) instead of paying it cold. True when the body needed a repair."""
    fixed, heal, again = repair(shape)
    return heal is not None or again is not None


def _cache_get(key):
    """``(fixed, heal, reclose)`` stored under ``key`` by any process, else None."""
    if key is None:
        return None
    import json  # noqa: PLC0415
    import os  # noqa: PLC0415

    folder = _cache_dir()
    try:
        with open(os.path.join(folder, key + ".json"), encoding="utf-8") as handle:
            entry = json.load(handle)
        import Part  # noqa: PLC0415

        fixed = Part.Shape()
        fixed.importBinary(os.path.join(folder, key + ".bin"))
    except Exception:  # noqa: BLE001 - absent or unreadable: repair here
        return None
    if entry.get("volume_mm3") is not None:
        from .shape_memo import remember_volume  # noqa: PLC0415

        remember_volume(fixed, float(entry["volume_mm3"]))
    if entry.get("valid"):
        # BUG-3762: the repair that stored it judged it valid; the edit trusts its faces (`stack._checked_offset`)
        # instead of checking the whole 2172-face body again (2.1 s of every VentSmall commit after a cache hit)
        _proven(fixed)
    return fixed, entry.get("heal"), entry.get("reclose")


def _cache_put(key, fixed, heal, again, valid=False) -> None:
    """Store a repair for every process; the oldest entries beyond CACHE_KEEP go. Never fails the edit. ``valid``:
    the repair judged ``fixed`` valid (in its own frame), so a process that reads the entry need not again."""
    if key is None:
        return
    import json  # noqa: PLC0415
    import os  # noqa: PLC0415

    try:
        from .shape_memo import recall_volume  # noqa: PLC0415

        folder = _cache_dir()
        os.makedirs(folder, exist_ok=True)
        part = os.path.join(folder, f"{key}.{os.getpid()}.part")
        fixed.exportBinary(part)
        os.replace(part, os.path.join(folder, key + ".bin"))
        with open(part, "w", encoding="utf-8") as handle:
            json.dump({"heal": heal, "reclose": again, "volume_mm3": recall_volume(fixed), "valid": bool(valid)},
                      handle, default=list)
        os.replace(part, os.path.join(folder, key + ".json"))  # written last: a .json means a complete entry
        entries = sorted((os.path.join(folder, n) for n in os.listdir(folder) if n.endswith(".json")),
                         key=os.path.getmtime, reverse=True)
        for stale in entries[CACHE_KEEP:]:
            for path in (stale, stale[:-5] + ".bin", stale[:-5] + ".lock"):  # a held .lock stays (BUG-3762)
                try:
                    os.remove(path)
                except OSError:
                    pass
    except Exception:  # noqa: BLE001 - a cache only
        pass


#: BUG-3762: `removeLocations` refits every pcurve of a non-planar face when asked (11.5 s of the 2172-face
#: VentSmall's 34 s repair). The refit bought nothing measurable: without it the VentSmall repair heals to the same
#: largest tolerance (0.01875 mm), valid, and its vent Offset computes in 8.4 s against 9.1 s; on the vents50 body
#: three fuses take 3.39 s against 3.24 s (24.6 s with the chains). Baking the chains is what makes Booleans fast.
REFIT_PCURVES = False

#: BUG-2372: the last few damaged bodies with location chains repaired by `_baked_then_healed`:
#: (source, fingerprint, (fixed, heal, reclose) or None)
_BAKED = []
_BAKED_KEEP = 4


def _checked_and_healed(shape, baked, count):
    """``(again, got, verdict)``: `_same_body`'s report for the ``baked`` copy, and its heal with the healed copy's
    validity. BUG-5098: one after the other they were 11 of the 12.7 s of VentSmall's repair, most of it calls that
    release the GIL. So the two volumes the guard needs are measured while the tolerances are made (3.5 s on one
    core), then the guard compares the faces while the healed copy is measured and tested. The faces stay out of
    the first step: 4344 short calls beside a Python loop wait for the GIL each time (8.3 s instead of 4)."""
    from .closure_health import _same_body  # noqa: PLC0415
    from .occt_threads import apart, side_by_side  # noqa: PLC0415
    from .shape_memo import recall_volume, remember_volume  # noqa: PLC0415

    def ahead(call):    # the body may still be refused: a failure here is met again, and raised, below
        try:
            return call()
        except Exception:  # noqa: BLE001
            return None

    beside, verdict = apart(baked), []
    bodies = [body for body in (shape, baked) if recall_volume(body) is None]
    made, *volumes = side_by_side(lambda: ahead(lambda: retolerance(beside)),
                                  *(lambda body=body: ahead(lambda: float(body.Volume)) for body in bodies))
    for body, volume in zip(bodies, volumes):
        if volume is not None:
            remember_volume(body, volume)
    heal = lambda: healed(baked, alongside=lambda fixed: verdict.append(valid_in_own_frame(fixed)), made=made)  # noqa: E731
    if made is None:
        again = _same_body(shape, baked, count, valid=False)
        return again, heal() if again else None, verdict
    again, got = side_by_side(lambda: _same_body(shape, baked, count, valid=False), heal)
    return again, got if again else None, verdict


def _baked_then_healed(shape):
    """`repair` of a damaged body that also carries location chains, chains first: ``(fixed, heal, reclose)`` or None
    (the heal-then-reclose order applies). BUG-2372: healing the baked body is 7.9 s on the pavilion against 16.6 s
    with the chains (every curve and surface read through them); the result has the same counts and largest
    tolerance, volume within 2e-13. The reclose guards (`closure_health._same_body`) compare the baked copy with the
    body as given; validity is judged once, on the healed copy, as the reclose of a healed body judged it."""
    from .closure_health import unclosed  # noqa: PLC0415

    key = _fingerprint(shape)
    for source, known, result in _BAKED:
        if (source.isPartner(shape) or known == key) and source.Placement.isSame(shape.Placement, 1e-12):
            return None if result is None else (_remembered(_unshared(result[0]), result[1]), *result[1:])
    result = None
    count = unclosed(shape)
    if count and hasattr(shape, "removeLocations") and len(shape.Solids) == 1:
        try:
            solids = shape.removeLocations(REFIT_PCURVES).Solids
        except Exception:  # noqa: BLE001 - OCCT refused: the other order decides
            solids = []
        # BUG-3762: the healed copy's validity is tested while its volume is measured
        again, got, verdict = _checked_and_healed(shape, solids[0], count) if len(solids) == 1 else (None, None, [])
        if (got is not None and not unclosed(got[0])
                and (verdict[0] if verdict else valid_in_own_frame(got[0]))):
            fixed, heal = got
            tight = max_tolerance(fixed)
            again.update(route="in-memory", max_tolerance_before_mm=tight, max_tolerance_after_mm=tight)
            result = (fixed, heal, again)
    _BAKED.insert(0, (shape, key, result))
    del _BAKED[_BAKED_KEEP:]
    return None if result is None else (_proven(_remembered(_unshared(result[0]), result[1])), *result[1:])


def _proven(shape):
    """``shape``, recorded as valid (`stack.mark_valid`): `_baked_then_healed` judged its healed copy valid in its own
    frame. BUG-3762: the edit that installs it trusts its faces (`stack._checked_offset`) instead of checking a
    2172-face B-spline result whole again (2.0 s on VentSmall)."""
    from ..direct import stack  # noqa: PLC0415

    stack.mark_valid(shape)
    return shape


def repair_warnings(command_id: str, label: str, heal, again) -> list:
    """The edit's warnings for `repair`'s reports (plain text; the GUI wraps them for translation)."""
    lines = []
    if heal:
        lines.append(
            f"{command_id}: {label}'s tolerances were repaired: max {heal['max_tolerance_before_mm']:.4g} mm -> "
            f"{heal['max_tolerance_after_mm']:.4g} mm, volume change {heal['volume_change']:.2g} (relative), "
            f"{len(heal['vertices_moved'])} vertex(es) moved onto their edges")
    if again:
        lines.append(
            f"{command_id}: {label}'s internal form was rebuilt so edits on it run faster: its shape is unchanged "
            f"(volume change {again['volume_change']:.2g} relative; {again['faces_reclosed']} part(s) simplified)")
    waited = max(float((report or {}).get("repair_wait_s", 0.0)) for report in (heal, again))
    if waited:  # BUG-3762: the commit came before the repair started ahead of it had finished
        lines.append(
            f"{command_id}: waited {waited:.0f} s for the rest of {label}'s one-time repair, started when the "
            f"document was opened or the body was picked")
    return lines
