# SPDX-License-Identifier: LGPL-2.1-or-later
"""B-Rep repairs that the first Repair tab did not have (CF-1, CF-2, CF-3; wave D1).

Kernel functions (pure Part geometry, no document) and the two operations built from them:

* ``PREP.FILL_HOLES``    close every loop of free edges -- a plane where the loop is flat, a
                         fitted surface where it is not -- optionally only loops up to a size.
                         Unlike PREP.CAP_OPENING the result is repaired geometry, not a CFD cap.
* ``PREP.FIX_TOPOLOGY``  ``mode`` = ``non_manifold`` (split a shell that shares an edge between
                         more than two faces into manifold pieces), ``self_intersection`` (a shell
                         that is really several lumps crossing each other: solidify each lump and
                         fuse them), ``overlap`` (solids sharing volume: trim the later ones
                         against the earlier) or ``gap`` (solids a small distance apart: snap the
                         later ones to touch, up to ``close_gaps``).

Every result goes through the same governed path as the other repairs (`handlers._governed`): a
declared budget, a measured deviation, a protected-face check, one undo step, a review.
"""

from __future__ import annotations

from collections import Counter

from ..cad.handlers import GeometryError, _doc, _object, _require
from ..cad.safe_solid import result_problem, solid_from_shell
from ..cad.units import to_mm
from ..facade.dispatch import Facade, HandlerContext
from ..facade.envelope import OperationArtifact
from ..facade.params import input_error
from . import diagnose
from .policy import RepairPolicy, Tolerance, tolerance_from_params

MODES = ("non_manifold", "self_intersection", "overlap", "gap")


def _seam_aware_edges(face):
    """The edges of `face` as its wires traverse them (a seam is listed twice), degenerate ones skipped."""
    for wire in face.Wires:
        for edge in wire.OrderedEdges:
            if not getattr(edge, "Degenerated", False):
                yield edge


# ------------------------------------------------------------------ non-manifold


def _units(shape) -> list[list]:
    """The face groups that must each be manifold: every solid, every loose shell, all loose faces."""
    from .handlers import _leaves  # noqa: PLC0415

    groups, loose = [], []
    for leaf in _leaves(shape):
        if leaf.ShapeType in ("Solid", "Shell"):
            groups.append(list(leaf.Faces))
        elif leaf.ShapeType == "Face":
            loose.append(leaf)
    if loose:
        groups.append(loose)
    return groups


def non_manifold_edges(shape) -> list[int]:
    """1-based indices (in ``shape.Edges``) of edges that more than two faces of one shell share."""
    index = {e.hashCode(): i for i, e in enumerate(shape.Edges, start=1)}
    bad: set[int] = set()
    for faces in _units(shape):
        counts: Counter = Counter()
        for face in faces:
            for edge in _seam_aware_edges(face):
                counts[edge.hashCode()] += 1
        bad |= {h for h, n in counts.items() if n > 2}
    return sorted(index[h] for h in bad if h in index)


def _components(faces) -> list[list]:
    """Faces grouped by connection through edges that exactly two faces share."""
    counts: Counter = Counter()
    users: dict[int, list[int]] = {}
    for i, face in enumerate(faces):
        for edge in _seam_aware_edges(face):
            counts[edge.hashCode()] += 1
            users.setdefault(edge.hashCode(), []).append(i)
    parent = list(range(len(faces)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for h, owners in users.items():
        if counts[h] > 2:
            continue
        for other in owners[1:]:
            parent[find(other)] = find(owners[0])
    groups: dict[int, list] = {}
    for i, face in enumerate(faces):
        groups.setdefault(find(i), []).append(face)
    return list(groups.values())


def _piece(faces):
    """One independent manifold piece: a solid when the faces close, else a shell (or the face)."""
    import Part  # noqa: PLC0415

    if len(faces) == 1:
        return faces[0].copy()
    shell = Part.Shell(faces).copy()
    if shell.isClosed():
        solid = solid_from_shell(shell)
        if solid.Volume < 0:
            solid.reverse()
        return solid
    return shell


def split_non_manifold(shape):
    """(result, pieces): every face group re-cut into manifold pieces along its non-manifold edges."""
    import Part  # noqa: PLC0415
    from .handlers import _leaves  # noqa: PLC0415

    kept, pieces = [], 0
    loose = []
    for leaf in _leaves(shape):
        if leaf.ShapeType == "Face":
            loose.append(leaf)
            continue
        faces = list(leaf.Faces)
        counts: Counter = Counter(e.hashCode() for f in faces for e in _seam_aware_edges(f))
        if not any(n > 2 for n in counts.values()):
            kept.append(leaf)
            continue
        for comp in _components(faces):
            kept.append(_piece(comp))
            pieces += 1
    if loose:
        counts = Counter(e.hashCode() for f in loose for e in _seam_aware_edges(f))
        if any(n > 2 for n in counts.values()):
            for comp in _components(loose):
                kept.append(_piece(comp))
                pieces += 1
        else:
            kept.extend(loose)
    return Part.makeCompound(kept), pieces


# ------------------------------------------------------------------ self-intersection


def resolve_self_intersection(solid):
    """A valid solid from a solid whose shell is several lumps that cross each other, or None.

    The faces are grouped into lumps by edge connectivity; each closed lump becomes a solid and
    the lumps are fused.  A single lump that folds through itself is rebuilt by `resolve_folded_lump`
    (BUG-1020); None when that cannot build a valid solid (the caller refuses with the reason).
    """
    lumps = _components(list(solid.Faces))
    if len(lumps) < 2:
        return resolve_folded_lump(solid)
    solids = []
    for lump in lumps:
        piece = _piece(lump)
        if piece.ShapeType != "Solid":
            return None
        solids.append(piece)
    fused = solids[0].fuse(solids[1:]) if len(solids) > 1 else solids[0]
    fused = fused.removeSplitter()
    if fused.isNull() or not fused.isValid() or not fused.Solids:
        return None
    try:
        fused.check(True)
    except Exception:  # noqa: BLE001 - a remaining self-intersection means the fuse did not help
        return None
    return fused


#: Winding numbers within this of 1/2 are on a face, not beside it; the fragment is not decided.
FOLD_AMBIGUOUS = 0.15
#: Probe distance beside a fragment, as a fraction of the solid's box diagonal (floor 1e-4 mm).
FOLD_PROBE = 2e-4


def fragment_decision(w_plus: float, w_minus: float):
    """(keep, flip) for a face fragment from the winding numbers on its +normal and -normal sides, or None.

    Material is where the winding number exceeds 1/2: a doubly covered fold (2) is material, the loop that
    folds inside out (-1) and the outside (0) are not.  A fragment is boundary when exactly one side is
    material; `flip` says its normal points into the material and must be reversed.
    """
    if abs(w_plus - 0.5) < FOLD_AMBIGUOUS or abs(w_minus - 0.5) < FOLD_AMBIGUOUS:
        return None
    plus, minus = w_plus > 0.5, w_minus > 0.5
    if plus == minus:
        return (False, False)
    return (True, plus)


def _fragment_probe(face):
    """(point on the face, unit normal there): the centroid of its largest facet, normal from the surface."""
    points, facets = face.tessellate(max(face.BoundBox.DiagonalLength * 1e-2, 1e-4))
    best = max(facets, key=lambda t: ((points[t[1]] - points[t[0]]).cross(points[t[2]] - points[t[0]])).Length)
    p = (points[best[0]] + points[best[1]] + points[best[2]]) * (1.0 / 3.0)
    u, v = face.Surface.parameter(p)
    n = face.normalAt(u, v)
    n.normalize()
    return p, n


def resolve_folded_lump(solid):
    """A valid solid from ONE lump whose faces cross each other, or None (BUG-1020).

    1. every face is cut along its intersections with the others (`generalFuse`);
    2. each fragment is classified by the generalized winding number of the ORIGINAL skin on both sides of it
       (`cad.inside.winding_number`): it bounds the solid when exactly one side is material (`fragment_decision`);
    3. the kept fragments, oriented outward, are sewn into a shell and made a solid; it must be valid, free of
       self-intersection and of positive volume, or the repair is refused (None).
    The winding rule is the union of the lobes the skin encloses, so a fold that doubles a region over itself
    is merged and one that turns inside out is removed.
    """
    import Part  # noqa: PLC0415
    from ..cad.inside import winding_number  # noqa: PLC0415

    faces = list(solid.Faces)
    if len(faces) < 2:
        return None
    try:
        fused, _map = faces[0].generalFuse(faces[1:])
    except Exception:  # noqa: BLE001 - the Boolean refusing is "cannot rebuild"
        return None
    fragments = list(fused.Faces)
    if len(fragments) <= len(faces):
        return None  # no face was cut: the fold is not between faces, there is nothing to rebuild from
    eps = max(solid.BoundBox.DiagonalLength * FOLD_PROBE, 1e-4)
    kept = []
    for frag in fragments:
        if frag.Area < eps * eps:
            continue
        p, n = _fragment_probe(frag)
        decision = fragment_decision(winding_number(solid, p + n * eps), winding_number(solid, p - n * eps))
        if decision is None:
            return None  # the skin is not watertight near this fragment: a guess would be a wrong solid
        keep, flip = decision
        if keep:
            kept.append(frag.reversed() if flip else frag)
    if len(kept) < 4:
        return None
    try:
        shell = Part.Shell(kept)
        shell.sewShape(eps)
        shell = shell.Shells[0] if shell.Shells else shell
        if not shell.isClosed():
            return None
        built = solid_from_shell(shell)
        if built.Volume < 0:
            built.reverse()
        built.fix(eps, eps, 10 * eps)
        if built.isNull() or not built.isValid() or built.Volume <= 0:
            return None
        built.check(True)
    except Exception:  # noqa: BLE001 - any kernel refusal leaves the original untouched
        return None
    return built


# ------------------------------------------------------------------ overlap and gap


def trim_overlaps(solids):
    """(result solids, trimmed names): each solid cut by the ones before it, in order."""
    from ..cad.overlap import measure  # noqa: PLC0415
    from .policy import DEFAULT_TOLERANCE_MM  # noqa: PLC0415

    kept, trimmed = [], []
    for index, solid in enumerate(solids):
        piece = solid
        for earlier in kept:
            found = measure(piece, earlier, DEFAULT_TOLERANCE_MM, contact=False)
            if found.failed:  # BUG-4909: not known to be clear of each other
                raise GeometryError(f"two of the solids could not be compared for an overlap: {found.failed}")
            if found.exceeds(diagnose.OVERLAP_VOLUME_MM3):
                piece = piece.cut(earlier)
                if index not in trimmed:
                    trimmed.append(index)
        kept.append(piece)
    return kept, trimmed


def snap_gaps(solids, max_gap_mm: float, anchor: int | None = None):
    """(result solids, moves): later solids translated onto the nearest earlier one, up to `max_gap_mm`.

    Only a gap (a positive distance, no shared volume) is closed; a pair further apart than the
    limit is left alone and listed, so a stray body is never dragged across the model.

    `anchor` (1-based, BUG-1022) names the solid that stays put instead of the first: the others
    are then snapped nearest-first onto the bodies already placed, growing outward from it.
    """
    if anchor is not None:
        return _snap_from(solids, max_gap_mm, anchor - 1)
    moved, skipped = [], []
    out = [solids[0]]
    for index in range(1, len(solids)):
        solid = solids[index]
        best = None
        for earlier in out:
            distance, pairs, _info = solid.distToShape(earlier)
            if distance > 1e-7 and (best is None or distance < best[0]):
                best = (distance, pairs[0])
        if best is None:
            out.append(solid)
            continue
        distance, (mine, theirs) = best
        if distance > max_gap_mm + 1e-12:
            skipped.append({"solid": index + 1, "distance_mm": round(distance, 9)})
            out.append(solid)
            continue
        shifted = solid.copy()
        shifted.translate(theirs - mine)
        moved.append({"solid": index + 1, "distance_mm": round(distance, 9)})
        out.append(shifted)
    return out, moved, skipped


def widest_gap(solids, anchor: int | None = None):
    """The widest gap `snap_gaps` must close to join every solid, or None (BUG-1023).

    `(distance_mm, point_on_the_moved_solid, point_on_its_neighbour)`: a Close-gaps limit of at least
    the distance closes every gap; the points give the GUI a handle that spans the gap.
    """
    if len(solids) < 2:
        return None
    out, moved, _skipped = snap_gaps(solids, float("inf"), anchor)
    if not moved:
        return None
    widest = max(moved, key=lambda m: m["distance_mm"])
    k = widest["solid"] - 1
    best = None  # the placed neighbour it was snapped onto: the one at exactly the moved distance
    for j, other in enumerate(out):
        if j == k:
            continue
        distance, pairs, _info = solids[k].distToShape(other)
        miss = abs(distance - widest["distance_mm"])
        if best is None or miss < best[0]:
            best = (miss, pairs[0][0], pairs[0][1])
    return (widest["distance_mm"], best[1], best[2])


def _snap_from(solids, max_gap_mm: float, start: int):
    """`snap_gaps` grown from solid `start`: each step snaps the unplaced solid nearest the placed ones."""
    placed = {start: solids[start]}
    moved, skipped = [], []
    todo = [i for i in range(len(solids)) if i != start]
    while todo:
        best = None
        for index in todo:
            for other in placed.values():
                distance, pairs, _info = solids[index].distToShape(other)
                if best is None or distance < best[0]:
                    best = (distance, index, pairs[0])
        distance, index, (mine, theirs) = best
        todo.remove(index)
        if distance <= 1e-7:
            placed[index] = solids[index]  # already touching (or overlapping): nothing to close
        elif distance > max_gap_mm + 1e-12:
            skipped.append({"solid": index + 1, "distance_mm": round(distance, 9)})
            placed[index] = solids[index]
        else:
            shifted = solids[index].copy()
            shifted.translate(theirs - mine)
            moved.append({"solid": index + 1, "distance_mm": round(distance, 9)})
            placed[index] = shifted
    return [placed[i] for i in range(len(solids))], moved, skipped


# ------------------------------------------------------------------ fill holes, short edges

#: Up to this many faces the whole result is searched for self-intersection, above it the caps and what they can meet.
WHOLE_CHECK_FACES = 400


def _open_edges(shape) -> list:
    """The free edges of every shell of `shape` and of its faces that belong to no shell."""
    import Part  # noqa: PLC0415

    shells = [shape] if shape.ShapeType == "Shell" else list(shape.Shells)
    free = [edge for shell in shells for edge in shell.getFreeEdges().Edges]
    held = {face.hashCode() for shell in shells for face in shell.Faces}
    loose = [face for face in shape.Faces if face.hashCode() not in held]
    if loose:
        rest = Part.makeCompound(loose)
        edges = rest.Edges
        free += [edges[i - 1] for i in diagnose._free_edges(rest)]
    return free


def _flat_caps(wires) -> list:
    """Plane faces that fill closed flat loops: loops of one plane that lie inside each other share a face with holes."""
    import Part  # noqa: PLC0415

    groups: list = []
    for wire in wires:
        for group in groups:
            if Part.makeCompound([group[0], wire]).findPlane() is not None:
                group.append(wire)
                break
        else:
            groups.append([wire])
    caps = []
    for group in groups:
        nested = Part.makeFace(group, "Part::FaceMakerBullseye").Faces if len(group) > 1 else []
        caps += [Part.Face(wire) for wire in group] if not nested or len(nested) == len(group) else nested
    return caps


def close_loops(shape, tolerance: Tolerance, max_size_mm: float | None = None):
    """(caps, how, report): the faces that close every loop of free edges of `shape`, "planar" or "filled" for each."""
    import Part  # noqa: PLC0415
    from .handlers import _filled_cap  # noqa: PLC0415

    report = {"loops": 0, "filled": 0, "planar": 0, "fitted": 0, "too_large": 0, "open": 0, "unfittable": 0}
    flat, fitted = [], []
    for cluster in Part.sortEdges(_open_edges(shape)):
        report["loops"] += 1
        try:
            wire = Part.Wire(cluster)
        except Exception:  # noqa: BLE001
            report["open"] += 1
            continue
        if not wire.isClosed():
            report["open"] += 1
            continue
        if max_size_mm is not None and wire.BoundBox.DiagonalLength > max_size_mm + 1e-12:
            report["too_large"] += 1
            continue
        try:
            if wire.findPlane() is None:  # Part.Face may fit a non-planar loop
                raise ValueError("not planar")
            Part.Face(wire)
            flat.append(wire)
            report["planar"] += 1
        except Exception:  # noqa: BLE001 - IB-07: a non-planar loop gets a filled surface
            cap = _filled_cap(cluster, wire, tolerance)
            if cap is None:
                report["unfittable"] += 1
                continue
            fitted.append(cap)
            report["fitted"] += 1
        report["filled"] += 1
    caps = _flat_caps(flat)
    return caps + fitted, ["planar"] * len(caps) + ["filled"] * len(fitted), report


def _cuts_itself(faces) -> bool:
    import Part  # noqa: PLC0415

    try:
        Part.makeCompound(faces).check(True)
    except Exception as exc:  # noqa: BLE001 - the kernel reports by raising
        return "SelfIntersect" in str(exc)
    return False


def caps_clash(result, caps, tolerance_mm: float) -> bool:
    """Whether the `caps` sewn into `result` cut each other or its other faces, which ``isValid`` does not see (F-5-6).

    A cap can only cut a face whose box meets its own, so on a large body the others are left out. The check of the
    whole also reports a fitted cap that only touches its neighbour along the opening, and a body that cut through
    itself before, so each cap is then looked at: a cut leaves its rim, or the cap lies on another face.
    """
    slack = max(tolerance_mm, 1e-6 * result.BoundBox.DiagonalLength)
    boxes = []
    for cap in caps:
        box = cap.BoundBox
        box.enlarge(slack)
        boxes.append(box)
    faces = list(result.Faces)
    near = [face for face in faces if any(box.intersect(face.BoundBox) for box in boxes)]
    if not _cuts_itself(faces if len(faces) <= WHOLE_CHECK_FACES else near):
        return False
    known = [(cap.CenterOfMass, cap.Area, slack * (cap.Length + slack)) for cap in caps]
    others = [face for face in near
              if not any(face.CenterOfMass.distanceToPoint(centre) <= slack and abs(face.Area - area) <= room
                         for centre, area, room in known)]
    return any(_crosses(cap, face, slack) for i, cap in enumerate(caps) for face in others + caps[i + 1:]
               if boxes[i].intersect(face.BoundBox))


def _crosses(cap, face, slack: float) -> bool:
    """Whether `face` cuts `cap` away from the rim of `cap`, or lies on it."""
    import Part  # noqa: PLC0415

    rim, room = Part.makeCompound(cap.Edges), max(slack, 2.0 * cap.getTolerance(1))
    for edge in cap.section(face).Edges:
        first, last = edge.ParameterRange
        if any(rim.distToShape(Part.Vertex(edge.valueAt(first + (last - first) * k / 8)))[0] > room for k in range(9)):
            return True
    return cap.common(face).Area > room * cap.Length


def fill_free_loops(shape, tolerance_mm: float, max_size_mm: float | None = None):
    """(shape, report): every closed loop of free edges closed with a plane or a fitted surface.

    `max_size_mm` limits loops by the diagonal of their box.  Open loops, loops over the limit and
    loops no surface fits are listed, never faked.
    """
    import Part  # noqa: PLC0415

    work = shape.copy()
    if work.ShapeType == "Face":
        work = Part.Shell([work])
    work.sewShape(tolerance_mm)
    added, _how, report = close_loops(
        work, Tolerance(policy=RepairPolicy.DECLARED_TOLERANCE, working_mm=tolerance_mm), max_size_mm)
    if not added:
        return None, report
    shell = Part.Shell(list(work.Faces) + added)
    shell.sewShape(tolerance_mm)
    result = solid_from_shell(shell) if shell.isClosed() else shell
    if caps_clash(result, added, tolerance_mm):
        raise GeometryError("PREP.FILL_HOLES: the result would cut through itself, so nothing was changed. "
                            "Fill the openings one by one.")
    report["closed"] = bool(result.Solids)
    return result, report


def collapse_short_edges(shape, min_length_mm: float):
    """`shape` with every edge shorter than `min_length_mm` collapsed to a vertex (ShapeFix wireframe)."""
    import Part  # noqa: PLC0415

    wireframe = Part.ShapeFix.Wireframe(shape.copy())
    wireframe.Precision = min_length_mm
    wireframe.MaxTolerance = min_length_mm
    wireframe.ModeDropSmallEdges = True
    wireframe.fixSmallEdges()
    return wireframe.shape()


def unify_same_domain(shape, angular_rad: float, linear_mm: float):
    """OCCT UnifySameDomain with explicit tolerances: faces and edges on one geometry become one."""
    import Part  # noqa: PLC0415

    unifier = Part.ShapeUpgrade.UnifySameDomain(shape.copy(), True, True, False)
    unifier.setLinearTolerance(linear_mm)
    unifier.setAngularTolerance(angular_rad)
    unifier.build()
    return unifier.shape()


# ------------------------------------------------------------------ prepare after import


def prepare_bodies(bodies, tolerance_mm: float = 0.01, ceiling_mm: float = 0.1) -> list[dict]:
    """Repair imported bodies in place; one row per body saying what was done or why not.

    The same shape healing PREP.HEAL runs (`handlers._heal_shape`), taken only when the result is
    valid, no worse than the import and within `ceiling_mm` of it; a body that fails any of
    those keeps its imported shape.
    """
    from .handlers import _boundary_deviation, _heal_shape, too_coarse  # noqa: PLC0415

    rows = []
    tolerance = Tolerance(policy=RepairPolicy.DECLARED_TOLERANCE, working_mm=tolerance_mm,
                          maximum_mm=ceiling_mm)
    for obj in bodies:
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull() or not shape.Faces:
            continue
        before = diagnose.analyze(shape, obj.Name)
        row = {"object": obj.Name, "status": "unchanged", "before": before.classification(),
               "free_edges_before": before.free_edges, "findings_before": len(before.findings)}
        if before.clean:
            row["status"] = "clean"
            rows.append(row)
            continue
        try:
            if too_coarse(shape, tolerance_mm):
                raise GeometryError(f"thinner than the repair tolerance ({tolerance_mm:g} mm)")
            healed = _heal_shape(shape, tolerance)
            after = diagnose.analyze(healed, obj.Name)
            deviation = _boundary_deviation(shape, healed)
        except Exception as exc:  # noqa: BLE001 - one body failing must not lose the import
            row.update(status="failed", reason=str(exc)[:200])
            rows.append(row)
            continue
        worse = len(after.blocking) > len(before.blocking) or len(after.findings) > len(before.findings)
        if not healed.isValid() or worse or result_problem(shape, healed, same_solids=True):
            row.update(status="kept_import", reason="the repaired shape was not better than the import")
        elif deviation > ceiling_mm + 1e-12:
            row.update(status="kept_import", reason=f"repair would move geometry {deviation:.3g} mm (limit {ceiling_mm:g} mm)")
        elif len(after.findings) == len(before.findings) and after.free_edges == before.free_edges \
                and len(healed.Faces) == len(shape.Faces):
            row.update(status="unchanged")
        else:
            obj.Shape = healed
            row.update(status="repaired", deviation_mm=deviation)
        row.update(after=after.classification(), free_edges_after=after.free_edges,
                   findings_after=len(after.findings))
        rows.append(row)
    return rows


# ------------------------------------------------------------------ handlers


def _plain_result(ctx: HandlerContext, base, shape, tolerance, operation: str, name: str, **extra):
    from .handlers import _governed  # noqa: PLC0415

    return _governed(ctx, base, shape, tolerance, operation, name=name, **extra)


def fill_holes(ctx: HandlerContext) -> None:
    """PREP.FILL_HOLES: close every loop of free edges, optionally only those up to `max_hole_size`."""
    params = ctx.command.params
    base = _object(ctx, str(_require(ctx, "target")))
    tolerance = tolerance_from_params(params)
    if not diagnose._free_edges(base.Shape):
        raise GeometryError(f"PREP.FILL_HOLES: {base.Label} has no free edges, so it has no holes to fill")
    limit = to_mm(params["max_hole_size"]) if params.get("max_hole_size") is not None else None
    result, report = fill_free_loops(base.Shape, tolerance.working_mm, limit)
    if result is None:
        why = ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in report.items()
                        if k not in ("loops", "filled", "planar", "fitted") and n)
        raise GeometryError(
            f"PREP.FILL_HOLES: no hole could be filled in {base.Label} ({report['loops']} loop(s): "
            f"{why or 'none closed'}). Raise max_hole_size, or close open loops with Stitch first.")
    ctx.artifacts.append(OperationArtifact(kind="fill_holes_report", payload=dict(
        report, target=base.Name, max_hole_size_mm=limit,
        free_edges_before=len(diagnose._free_edges(base.Shape)),
        free_edges_after=len(diagnose._free_edges(result)))))
    if report["too_large"] or report["open"] or report["unfittable"]:
        ctx.warnings.append(
            f"PREP.FILL_HOLES: {report['filled']} of {report['loops']} hole(s) filled; "
            f"{report['too_large']} over the size limit, {report['open']} open, {report['unfittable']} not fittable.")
    _plain_result(ctx, base, result, tolerance, "PREP.FILL_HOLES", "Filled")


def fix_topology(ctx: HandlerContext) -> None:
    """PREP.FIX_TOPOLOGY: see the module docstring for the four modes."""
    params = ctx.command.params
    base = _object(ctx, str(_require(ctx, "target")))
    mode = str(params.get("mode") or "non_manifold")
    if mode not in MODES:
        raise input_error(GeometryError(f"PREP.FIX_TOPOLOGY: mode must be one of {MODES}, got {mode!r}"))
    shape = base.Shape
    tolerance = tolerance_from_params(params)
    report: dict = {"target": base.Name, "mode": mode}
    from .handlers import NothingToDo  # noqa: PLC0415

    if mode == "non_manifold":
        bad = non_manifold_edges(shape)
        if not bad:
            raise NothingToDo(f"PREP.FIX_TOPOLOGY: {base.Label} has no edge shared by more than two faces")
        result, pieces = split_non_manifold(shape)
        report.update(non_manifold_edges=len(bad), pieces=pieces,
                      non_manifold_edges_after=len(non_manifold_edges(result)))
        name = "Manifold"
    elif mode == "self_intersection":
        bodies = list(shape.Solids) or ([shape] if shape.Shells else [])
        found = [s for s in bodies if _self_intersects(s)]
        if not found:
            raise NothingToDo(f"PREP.FIX_TOPOLOGY: {base.Label} has no self-intersecting solid or shell")
        fixed, left = [], []
        for solid in bodies:
            if any(solid.isSame(f) for f in found):
                repaired = resolve_self_intersection(solid)
                if repaired is None:
                    left.append(solid)
                    fixed.append(solid)
                else:
                    fixed.append(repaired)
            else:
                fixed.append(solid)
        if left:
            raise GeometryError(
                f"PREP.FIX_TOPOLOGY: {len(left)} solid(s) fold through a single lump of faces and the "
                f"split-and-reclassify rebuild could not close a valid solid from the pieces (the skin is open "
                f"near the fold, or the pieces do not sew). Rebuild the crossing region "
                f"(Surface > Trim / Fill) or re-export the part from its CAD system.")
        import Part  # noqa: PLC0415

        result = fixed[0] if len(fixed) == 1 else Part.makeCompound(fixed)
        report.update(self_intersecting=len(found))
        name = "Resolved"
    else:
        solids = list(shape.Solids)
        if len(solids) < 2:
            raise GeometryError(f"PREP.FIX_TOPOLOGY: mode {mode} needs a body with two or more solids; "
                                f"{base.Label} has {len(solids)}")
        import Part  # noqa: PLC0415

        if mode == "overlap":
            out, trimmed = trim_overlaps(solids)
            if not trimmed:
                raise NothingToDo(f"PREP.FIX_TOPOLOGY: no solids of {base.Label} share volume")
            report.update(trimmed=[i + 1 for i in trimmed],
                          note="each later solid was cut by the earlier ones; the first keeps the shared volume")
            name = "OverlapTrimmed"
        else:
            if params.get("close_gaps") is None:
                raise input_error(GeometryError(
                    "PREP.FIX_TOPOLOGY: mode gap needs close_gaps, the largest gap to close (a length)"))
            limit = to_mm(params["close_gaps"])
            anchor = params.get("anchor")
            if anchor is not None:
                anchor = int(anchor)
                if not 1 <= anchor <= len(solids):
                    raise input_error(GeometryError(
                        f"PREP.FIX_TOPOLOGY: anchor {anchor} is not a solid of {base.Label}; it has "
                        f"solids 1 to {len(solids)}"))
                report["anchor"] = anchor
            out, moved, skipped = snap_gaps(solids, limit, anchor)
            if not moved:
                raise NothingToDo(
                    f"PREP.FIX_TOPOLOGY: no gap of {base.Label} is closed by {limit:g} mm"
                    + (f" ({len(skipped)} larger gap(s) left alone)" if skipped else ""))
            report.update(moved=moved, skipped=skipped, close_gaps_mm=limit)
            if skipped:
                ctx.warnings.append(f"PREP.FIX_TOPOLOGY: {len(skipped)} gap(s) wider than {limit:g} mm were left alone")
            # Moving a body is the repair: the budget is the gap it closes, declared by the caller.
            tolerance = Tolerance(
                policy=RepairPolicy.DECLARED_TOLERANCE, working_mm=tolerance.working_mm,
                maximum_mm=max(limit, tolerance.maximum_mm or 0.0, tolerance.working_mm))
            name = "GapsClosed"
        result = Part.makeCompound(out)
    ctx.artifacts.append(OperationArtifact(kind="topology_fix_report", payload=report))
    # Splitting, fusing lumps and trimming an overlap re-cut the same material (the union is what
    # it was), so no wall moves; only a gap snap moves a body, and that is measured.
    _plain_result(ctx, base, result, tolerance, "PREP.FIX_TOPOLOGY", name,
                  deviation=None if mode == "gap" else 0.0)


def _self_intersects(solid) -> bool:
    try:
        solid.check(True)
        return False
    except Exception as exc:  # noqa: BLE001 - the kernel reports by raising
        return "SelfIntersect" in str(exc)


HANDLERS = {"PREP.FILL_HOLES": fill_holes, "PREP.FIX_TOPOLOGY": fix_topology}


def register_all(facade: Facade) -> list[str]:
    for operation_id, handler in HANDLERS.items():
        facade.register(operation_id, handler)
    return sorted(HANDLERS)
