# SPDX-License-Identifier: LGPL-2.1-or-later
"""B3 / SF-5, SF-6: rework existing surfaces -- untrim, delete-face-and-patch, convert to NURBS,
orientation, rebuild.

- ``CAD.SURFACE.UNTRIM``: restore a face's natural boundary (``all``), remove every hole (``holes``)
  or remove the one hole a picked edge bounds (``loop``).
- ``CAD.SURFACE.DELETE_FACE``: delete faces of a surface body and patch the opening: a G1 boundary patch
  taken from the neighbouring faces when the opening has four edges (``boundary``), or a plate fill
  (``fill``); ``auto`` tries the first and falls back to the second and says so.
- ``CAD.SURFACE.TO_NURBS``: faces converted to B-splines (trims kept), the deviation sampled.
- ``CAD.SURFACE.ORIENT``: flip the normals of faces / a body, or unify the orientation of a connected
  set so every shared edge is traversed in opposite directions.
- ``CAD.SURFACE.REBUILD``: re-fit an untrimmed face to a chosen pole count and degree
  (least squares, boundary rows weighted) with the deviation read back.

Each result is a FeaturePython with links; recompute re-runs the operation.
"""

from __future__ import annotations

import math

from ..facade.params import input_error
from . import surface_fit as fit
from .containers import placed
from .face_links import followed
from .handlers import GeometryError, HandlerContext, _doc, _object
from .surface_create import LEVELS, build_boundary
from .surface_utils import (SurfaceUtilityError, _Feature, _faces_of, _fail, _finish, _foamcad, _hide_used_whole,
                            _length, _links, check_faces, unify_orientation)

OPS = {"untrim": "CAD.SURFACE.UNTRIM", "delete_face": "CAD.SURFACE.DELETE_FACE",
       "nurbs": "CAD.SURFACE.TO_NURBS", "orient": "CAD.SURFACE.ORIENT", "rebuild": "CAD.SURFACE.REBUILD"}
UNTRIM_MODES = ("all", "holes", "loop")
PATCH_MODES = ("auto", "boundary", "fill", "none")
CONTINUITIES = ("G0", "G1")
ORIENT_ACTIONS = ("flip", "unify")
#: A natural boundary beyond this (mm) is infinite (an analytic plane, cylinder, cone).
FINITE_MM = 1.0e7
SEW_TOLERANCE_MM = 0.02
REBUILD_MAX_POLES = 60
REBUILD_MAX_DEGREE = 9
DEVIATION_GRID = 15
REMOVE_ALL_AREA = 1.0e30


# ------------------------------------------------------------------ untrim


def _hole_regions(face):
    """(face without holes, [hole region faces]) for a face with inner wires."""
    _, Part = _foamcad()
    whole = face.copy()
    whole.removeInternalWires(REMOVE_ALL_AREA)
    if len(whole.Wires) != 1:
        raise SurfaceUtilityError("the hole loops could not be removed from the face")
    holes = list(whole.cut(face).Faces)
    return whole, holes


def default_margin(width, height):
    """Margin (mm) given to an unbounded natural surface around the face: a tenth of the face's diagonal."""
    return max(0.1 * math.hypot(width, height), 1e-3)


def natural_range(bounds, face_range, margin):
    """(u0, u1, v0, v1) of the natural surface: its own bounds where finite, otherwise the face's
    parameter range grown by *margin* (BUG-932: a plane, cylinder or cone has no finite natural boundary)."""
    out = []
    for axis in (0, 1):
        lo, hi = bounds[2 * axis], bounds[2 * axis + 1]
        if abs(lo) > FINITE_MM or abs(hi) > FINITE_MM:
            lo, hi = face_range[2 * axis] - margin, face_range[2 * axis + 1] + margin
        out += [lo, hi]
    return tuple(out)


def untrim(face, mode, loop_edge=None, margin=None):
    """(face, report) with the trims of *face* removed.

    ``all`` on an unbounded analytic surface (plane, cylinder, cone) bounds it by the face's own parameter
    range grown by *margin* mm on the unbounded axes (default: a tenth of the face's diagonal)."""
    _, Part = _foamcad()
    inner = [w for w in face.Wires if not w.isSame(face.OuterWire)]
    before = {"holes": len(inner), "area_mm2": face.Area}
    extra = {}
    if mode == "all":
        surface = face.Surface
        bounds = surface.bounds()
        if any(abs(x) > FINITE_MM for x in bounds):
            box = face.BoundBox
            grow = default_margin(box.DiagonalLength, 0.0) if margin is None else margin
            if grow <= 0:
                raise SurfaceUtilityError("margin must be greater than zero")
            rng = natural_range(bounds, face.ParameterRange, grow)
            out = surface.toShape(*rng)
            extra = {"bounded_by_margin_mm": grow, "range": [float(x) for x in rng]}
        else:
            out = surface.toShape()
        if not out.Faces or not out.isValid():
            raise SurfaceUtilityError("the natural-boundary face is invalid")
        if face.Orientation == "Reversed":
            out.reverse()
    elif mode == "holes":
        if not inner:
            raise SurfaceUtilityError("the face has no hole loops to remove")
        out, _ = _hole_regions(face)
        out = out
    elif mode == "loop":
        if loop_edge is None:
            raise SurfaceUtilityError("pick an edge of the hole loop to remove (loop_edge)")
        if not inner:
            raise SurfaceUtilityError("the face has no hole loops")
        whole, holes = _hole_regions(face)
        mid = Part.Vertex(loop_edge.valueAt((loop_edge.FirstParameter + loop_edge.LastParameter) / 2))
        owner = [h for h in holes if h.distToShape(mid)[0] < 1e-5]
        if len(owner) != 1:
            raise SurfaceUtilityError("the picked edge does not bound one hole of the face (is it an outer "
                                      "edge?); pick an edge of the hole you want to remove")
        rest = [h for h in holes if not h.isSame(owner[0])]
        out = whole.cut(Part.Compound(rest)).Faces[0] if rest else whole
    else:
        raise SurfaceUtilityError(f"unknown mode {mode!r}")
    if not out.isValid():
        raise SurfaceUtilityError("the untrimmed face is invalid")
    after = {"holes": len([w for w in out.Wires if not w.isSame(out.OuterWire)]), "area_mm2": out.Area}
    return out, {"mode": mode, "holes_before": before["holes"], "holes_after": after["holes"],
                 "area_before_mm2": before["area_mm2"], "area_after_mm2": after["area_mm2"], **extra}


# ------------------------------------------------------------------ delete face and patch


def delete_faces(shape, indices, patch="auto", continuity="G1", poles=12, tolerance=0.01):
    """(shape, report): *shape* without its faces *indices* (1-based) and the openings patched."""
    _, Part = _foamcad()
    faces = list(shape.Faces)
    if shape.Solids:
        raise SurfaceUtilityError("the body is a solid; delete faces of a solid with Design > Fill (Variant "
                                  "Face set), which heals the solid. This tool edits surface bodies")  # BUG-3734
    dead = [faces[i - 1] for i in indices]
    keep = [f for i, f in enumerate(faces, 1) if i not in set(indices)]
    if not keep:
        raise SurfaceUtilityError("every face would be deleted")
    free_before = _free_edges_of(faces)
    free_after = _free_edges_of(keep)
    fresh = [e for e in free_after if not any(e.isSame(x) for x in free_before)]
    report = {"deleted": list(indices), "patch": patch, "openings": 0, "patches": []}
    if not fresh:
        raise SurfaceUtilityError("the deleted faces were not bounded by the rest of the body (nothing "
                                  "is left to patch against); they may be isolated pieces")
    loops = [[_original(fresh, e) for e in g] for g in Part.sortEdges(fresh)]  # sortEdges returns copies
    report["openings"] = len(loops)
    built = []
    for edges in loops:
        made, how = None, patch
        if patch in ("auto", "boundary"):
            owners = [_owner(keep, e) for e in edges]
            if len(edges) == 4 and all(o is not None for o in owners):
                try:
                    made, rep = build_boundary(edges, [LEVELS.index(continuity)] * 4, owners, [1.0] * 4,
                                               poles, tolerance, 0.5)
                    how = f"boundary_{continuity.lower()}"
                    report["patches"].append({"how": how, "edges": 4, "poles": rep["poles"],
                                              "boundary_gap_mm": rep["boundary_gap_mm"],
                                              "continuity": rep["continuity"]})
                except SurfaceUtilityError as exc:
                    if patch == "boundary":
                        raise SurfaceUtilityError(f"the boundary patch for an opening failed: {exc}") from None
                    report.setdefault("fallbacks", []).append(str(exc))
            elif patch == "boundary":
                raise SurfaceUtilityError(
                    f"an opening has {len(edges)} edges; a tangent boundary patch needs exactly 4 "
                    f"(use patch='fill' for a plate fill)")
        if made is None and patch != "none":
            wire = Part.Wire(edges)
            if not wire.isClosed():
                raise SurfaceUtilityError(_open_opening(edges, fresh, free_after))
            fill = "plane"
            try:  # M7 D-B041-6: a planar opening is closed by its plane, exactly; the plate fill's surface ran
                made = Part.Face(wire) if wire.findPlane(tolerance) is not None else None  # 10 % past it
            except Exception:  # noqa: BLE001 - no plane face: the plate fill below
                made = None
            if made is None:
                fill = "fill_g0"
                try:
                    made = Part.makeFilledFace(edges)
                except Exception as exc:  # noqa: BLE001
                    raise SurfaceUtilityError(f"the plate fill of an opening failed ({exc})") from None
            report["patches"].append({"how": fill, "edges": len(edges)})
        if made is not None:
            built.append(made)
    result = Part.Compound(keep + built)
    if built:
        result = result.copy()
        try:
            sewn = result.copy()
            sewn.sewShape(max(SEW_TOLERANCE_MM, 2 * tolerance))
            result = sewn
        except Exception as exc:  # noqa: BLE001
            report["sew"] = f"not sewn ({exc})"
    shells = len(result.Shells)
    report.update(faces=len(result.Faces), shells=shells, area_mm2=result.Area)
    if built and shells != 1:
        report["notice"] = f"the patched body is {shells} shells (the patch did not join within the sew tolerance)"
    return result, report


def _free_edges_of(faces):
    _, Part = _foamcad()
    owners = {}
    for f in faces:
        for e in f.Edges:
            if e.isClosed() and e.Length < 1e-9:
                continue
            owners.setdefault(e.hashCode(), []).append(e)
    return [items[0] for items in owners.values() if len(items) == 1]


def _open_opening(edges, fresh, free):
    """BUG-2776: why the opening along *edges* (fresh free edges that do not close) cannot be patched."""
    ends = [v for e in edges for v in e.Vertexes]
    if any(any(v.isSame(w) for v in e.Vertexes for w in ends) for e in free if not any(e.isSame(x) for x in fresh)):
        return (f"the opening of the deleted face(s) runs into an opening the body already has, so its {len(edges)} "
                f"new free edge(s) are not a loop of their own; one patch would have to close the existing opening "
                f"too. Delete with Patch: None (leave open) (patch='none') to remove the face and leave one larger opening")
    return f"the opening of the deleted face(s) is not a closed loop ({len(edges)} free edges); it cannot be patched"


def _original(edges, copy):
    """The edge of *edges* that *copy* (same curve, maybe reversed or rebuilt) stands for."""
    mid = copy.valueAt((copy.FirstParameter + copy.LastParameter) / 2)
    return min(edges, key=lambda e: e.distToShape(_vertex(mid))[0])


def _vertex(point):
    _, Part = _foamcad()
    return Part.Vertex(point)


def _owner(faces, edge):
    for f in faces:
        if any(e.isSame(edge) for e in f.Edges):
            return f
    return None


# ------------------------------------------------------------------ to NURBS


def to_nurbs(faces):
    """(faces as B-splines, report)."""
    _, Part = _foamcad()
    kinds_before, out, worst = {}, [], 0.0
    for f in faces:
        name = f.Surface.__class__.__name__
        kinds_before[name] = kinds_before.get(name, 0) + 1
    if all(f.Surface.TypeId == "Part::GeomBSplineSurface" for f in faces):
        raise SurfaceUtilityError("every face is already a B-spline surface; nothing to convert")
    converted = Part.Compound(list(faces)).copy().toNurbs()  # one compound: shared edges stay shared
    out = list(converted.Faces)
    if len(out) != len(faces) or any(g.Surface.TypeId != "Part::GeomBSplineSurface" for g in out):
        raise SurfaceUtilityError("a face could not be converted to a B-spline surface")
    from .surface_utils import _samples  # noqa: PLC0415

    for f, g in zip(faces, out):
        for p in _samples(f, 5):
            worst = max(worst, g.distToShape(Part.Vertex(p))[0])
    area_gap = abs(sum(f.Area for f in faces) - sum(g.Area for g in out))
    return out, {"faces": len(out), "from": kinds_before, "deviation_mm": worst, "area_gap_mm2": area_gap}


# ------------------------------------------------------------------ orientation


def orient(faces, action, flip_indices=None):
    """(faces, report): normals flipped (all, or the faces at flip_indices) or unified."""
    if action == "flip":
        chosen = set(range(len(faces))) if flip_indices is None else set(flip_indices)
        return [f.reversed() if i in chosen else f for i, f in enumerate(faces)], {
            "action": "flip", "flipped": len(chosen)}
    if action == "unify":
        if len(faces) < 2:
            raise SurfaceUtilityError("unify needs a connected set of at least two faces")
        check_faces(faces)
        out, count = unify_orientation(faces)
        return out, {"action": "unify", "flipped": count, "already_consistent": count == 0}
    raise SurfaceUtilityError(f"unknown action {action!r}")


# ------------------------------------------------------------------ rebuild


def _rational(s) -> bool:
    return any(abs(w - 1.0) > 1e-12 for row in s.getWeights() for w in row)


def rebuild_surface(s, nu, nv, du, dv, samples=None, holds=None):
    """A new B-spline surface (same parameter domain) with nu x nv poles of degrees du, dv fitted to *s*;
    the sides in *holds* ({side: k}) keep G0..Gk with *s* along that boundary (BUG-932)."""
    ku, kv = fit.uniform_knots(nu, du), fit.uniform_knots(nv, dv)
    poles = held_poles(s, ku, du, kv, dv, holds or {}, samples)
    return _surface(poles, ku, kv, du, dv, s.bounds())


def _surface(poles, ku, kv, du, dv, bounds):
    FoamApp, Part = _foamcad()
    u0, u1, v0, v1 = bounds
    s = Part.BSplineSurface()
    kd, km = fit.mults_and_knots(ku)
    vd, vm = fit.mults_and_knots(kv)
    grid = [[FoamApp.Vector(*poles[i, j]) for j in range(poles.shape[1])] for i in range(poles.shape[0])]
    s.buildFromPolesMultsKnots(grid, km, vm, [u0 + (u1 - u0) * k for k in kd], [v0 + (v1 - v0) * k for k in vd],
                               False, False, du, dv)
    return s


# ------------------------------------------------------------------ boundary holds (BUG-932)

HOLD_SIDES = ("u0", "u1", "v0", "v1")
HOLD_LEVELS = ("G0", "G1", "G2")
#: Samples per boundary for the measured hold (G0 gap, G1 normal angle, G2 cross normal curvature).
HOLD_SAMPLES = 41
#: Pole-grid size above which a held re-fit (a dense normal-equation solve) is refused.
HOLD_MAX_UNKNOWNS = 3600


def parse_holds(value, op) -> dict:
    """{side: k} from {side: "G0" | "G1" | "G2" | "none"}: k + 1 pole rows at that side follow the source."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise GeometryError(f"{op}: locks must be a mapping of side to continuity, e.g. {{\"u0\": \"G1\"}}; "
                            f"got {value!r}")
    out = {}
    for side, level in value.items():
        if side not in HOLD_SIDES:
            raise GeometryError(f"{op}: locks side {side!r} is not one of {', '.join(HOLD_SIDES)}")
        level = str(level).upper()
        if level == "NONE":
            continue
        if level not in HOLD_LEVELS:
            raise GeometryError(f"{op}: locks {side} must be G0, G1, G2 or none; got {value[side]!r}")
        out[side] = HOLD_LEVELS.index(level)
    return out


def _end_derivatives(knots, degree, lo, hi, at_end, k):
    """D[r][j]: r-th derivative (real parameter) of the j-th basis function counted from that end, r, j <= k."""
    FoamApp, Part = _foamcad()
    distinct, mults = fit.mults_and_knots(knots)
    real = [lo + (hi - lo) * t for t in distinct]
    n = sum(mults) - degree - 1
    t = real[-1] if at_end else real[0]
    out = [[0.0] * (k + 1) for _ in range(k + 1)]
    for j in range(k + 1):
        index = n - 1 - j if at_end else j
        c = Part.BSplineCurve()
        c.buildFromPolesMultsKnots([FoamApp.Vector(1.0 if i == index else 0.0, 0, 0) for i in range(n)],
                                   mults, real, False, degree)
        for r in range(k + 1):
            out[r][j] = c.value(t).x if r == 0 else c.getDN(t, r).x
    return out


def held_poles(s, ku, du, kv, dv, holds, samples=None):
    """Poles (nu, nv, 3) on the normalised clamped knots ku / kv fitted to *s* over its domain.

    BUG-932: the pole rows at each held side are solved first so the new surface repeats *s*'s position (G0),
    cross-boundary first derivative (G1) and second derivative (G2) along that side, which is what a neighbour
    sharing the edge was continuous with; the rest is the weighted least-squares fit with those rows fixed.
    Exact when the new knots in the along direction carry the source boundary; otherwise the best fit, and
    `hold_report` measures what was kept.
    """
    import numpy as np  # noqa: PLC0415

    u0, u1, v0, v1 = s.bounds()
    nu, nv = len(ku) - du - 1, len(kv) - dv - 1
    m = samples or max(33, 3 * nu)
    n = samples or max(33, 3 * nv)
    grid = np.array([[[c for c in s.value(u0 + (u1 - u0) * i / (m - 1), v0 + (v1 - v0) * j / (n - 1))]
                      for j in range(n)] for i in range(m)])
    if not holds:
        return fit.fit_poles(grid, ku, du, kv, dv)
    if nu * nv > HOLD_MAX_UNKNOWNS:
        raise fit.FitError(f"{nu} x {nv} poles are too many for a held re-fit (at most {HOLD_MAX_UNKNOWNS}); "
                           f"lower the pole counts or clear the locks")
    for axis, count, degree in (("u", nu, du), ("v", nv, dv)):
        ends = [holds[side] + 1 for side in (axis + "0", axis + "1") if side in holds]
        top = max([holds[side] for side in (axis + "0", axis + "1") if side in holds], default=0)
        if ends and (top > degree or sum(ends) > count):
            raise fit.FitError(f"locks on {axis} need degree {top} or more and at least {sum(ends)} {axis} poles "
                               f"({count} of degree {degree})")
    fixed = {}
    for side in sorted(holds):  # u sides first; a v side then fits only the poles still free
        k, along_u, at_end = holds[side], side[0] == "v", side[1] == "1"
        across = (kv, dv, nv, v0, v1) if along_u else (ku, du, nu, u0, u1)
        along_knots, along_deg, along_n, alo, ahi = (ku, du, nu, u0, u1) if along_u else (kv, dv, nv, v0, v1)
        d = np.array(_end_derivatives(across[0], across[1], across[3], across[4], at_end, k))
        at = across[4] if at_end else across[3]
        ts = np.linspace(0.0, 1.0, max(4 * along_n + 1, 4 * (s.NbUPoles if along_u else s.NbVPoles) + 1))
        targets = []
        for t in ts:
            p = alo + (ahi - alo) * t
            u, v = (p, at) if along_u else (at, p)
            targets.append([list(s.value(u, v)) if r == 0 else
                            list(s.getDN(u, v, 0, r) if along_u else s.getDN(u, v, r, 0)) for r in range(k + 1)])
        rows = np.linalg.solve(d, np.array(targets).transpose(1, 0, 2).reshape(k + 1, -1)).reshape(k + 1, len(ts), 3)
        basis = fit.basis_matrix(along_knots, along_deg, ts)
        for j in range(k + 1):
            line = (across[2] - 1 - j) if at_end else j
            keys = [(b, line) if along_u else (line, b) for b in range(along_n)]
            free = [b for b, key in enumerate(keys) if key not in fixed]
            rhs = rows[j] - sum((basis[:, [b]] * np.array(fixed[keys[b]])[None, :]
                                 for b in range(along_n) if keys[b] in fixed), np.zeros((len(ts), 3)))
            if free:
                sol = np.linalg.lstsq(basis[:, free], rhs, rcond=None)[0]
                for b, xyz in zip(free, sol):
                    fixed[keys[b]] = [float(c) for c in xyz]
    tu, tv = np.linspace(0.0, 1.0, m), np.linspace(0.0, 1.0, n)
    wu, wv = fit._weights(m), fit._weights(n)
    au, av = fit.basis_matrix(ku, du, tu) * wu[:, None], fit.basis_matrix(kv, dv, tv) * wv[:, None]
    gram = np.kron(au.T @ au, av.T @ av)
    rhs = np.stack([(au.T @ (grid[:, :, c] * wu[:, None] * wv[None, :]) @ av).reshape(-1) for c in range(3)], 1)
    index = {(a, b): a * nv + b for a in range(nu) for b in range(nv)}
    known = sorted(index[key] for key in fixed)
    unknown = [i for i in range(nu * nv) if i not in set(known)]
    values = np.zeros((nu * nv, 3))
    for key, xyz in fixed.items():
        values[index[key]] = xyz
    if unknown:
        g = gram[np.ix_(unknown, unknown)]
        r = rhs[unknown] - gram[np.ix_(unknown, known)] @ values[known]
        try:
            values[unknown] = np.linalg.solve(g, r)
        except np.linalg.LinAlgError:
            values[unknown] = np.linalg.lstsq(g, r, rcond=None)[0]
    return values.reshape(nu, nv, 3)


def _cross_curvature(s, u, v, side):
    """Normal curvature of *s* at (u, v) across the boundary *side* (perpendicular to it in the tangent plane)."""
    su, sv = s.getDN(u, v, 1, 0), s.getDN(u, v, 0, 1)
    normal = su.cross(sv)
    normal.normalize()
    along = su if side[0] == "v" else sv
    w = normal.cross(along)
    e, f, g = su.dot(su), su.dot(sv), sv.dot(sv)
    det = e * g - f * f
    a = (w.dot(su) * g - w.dot(sv) * f) / det
    b = (w.dot(sv) * e - w.dot(su) * f) / det
    second = [s.getDN(u, v, 2, 0).dot(normal), s.getDN(u, v, 1, 1).dot(normal), s.getDN(u, v, 0, 2).dot(normal)]
    num = second[0] * a * a + 2 * second[1] * a * b + second[2] * b * b
    den = e * a * a + 2 * f * a * b + g * b * b
    return num / den


def hold_report(before, after, holds, g0_mm=0.01, g1_deg=0.5, g2_relative=0.01, g2_absolute=1e-5):
    """Per held side: the measured G0 gap, G1 normal angle and G2 cross-curvature difference of *after* against
    *before* along that boundary (a neighbour continuous with *before* keeps that class), and `held`."""
    import math  # noqa: PLC0415

    out = {}
    u0, u1, v0, v1 = before.bounds()
    for side, k in sorted(holds.items()):
        gap = angle = curv = 0.0
        allowed = 0.0
        for i in range(HOLD_SAMPLES):
            t = i / (HOLD_SAMPLES - 1)
            u, v = ((u0 + (u1 - u0) * t, v0 if side == "v0" else v1) if side[0] == "v"
                    else (u0 if side == "u0" else u1, v0 + (v1 - v0) * t))
            gap = max(gap, (after.value(u, v) - before.value(u, v)).Length)
            na, nb = after.normal(u, v), before.normal(u, v)
            angle = max(angle, math.degrees(math.acos(max(-1.0, min(1.0, na.dot(nb))))))
            if k >= 2:
                ka, kb = _cross_curvature(after, u, v, side), _cross_curvature(before, u, v, side)
                curv = max(curv, abs(ka - kb))
                allowed = max(allowed, g2_absolute + g2_relative * abs(kb))
        levels = [gap <= g0_mm, angle <= g1_deg, k < 2 or curv <= allowed]
        out[side] = {"requested": HOLD_LEVELS[k], "g0_mm": gap, "g1_deg": angle,
                     **({"g2_curvature_diff": curv, "g2_allowed": allowed} if k >= 2 else {}),
                     "held": all(levels[:k + 1])}
    return out


def _check_holds(report, op_text):
    bad = [f"{side} {r['requested']} (gap {r['g0_mm']:.3g} mm, angle {r['g1_deg']:.3g} deg"
           + (f", curvature diff {r['g2_curvature_diff']:.3g}/mm" if "g2_curvature_diff" in r else "") + ")"
           for side, r in report.items() if not r["held"]]
    if bad:
        raise SurfaceUtilityError(f"{op_text} cannot keep the locked boundary continuity: {'; '.join(bad)}; "
                                  f"raise the pole counts or degree, or relax the locks")


def deviation_between(before, after, n=DEVIATION_GRID):
    """(max, mean) distance from *after*'s samples to *before* (face distance, not parameter match)."""
    _, Part = _foamcad()
    face = before.toShape()
    u0, u1, v0, v1 = after.bounds()
    dists = []
    for i in range(n):
        for j in range(n):
            p = after.value(u0 + (u1 - u0) * (i + 0.5) / n, v0 + (v1 - v0) * (j + 0.5) / n)
            dists.append(face.distToShape(Part.Vertex(p))[0])
    return max(dists), sum(dists) / len(dists)


def rebuild(face, nu, nv, du, dv, tolerance=None, holds=None):
    """(face, report) re-fitted to nu x nv poles of degree du x dv; *holds* ({side: k}) keep the boundary
    continuity a neighbour had with the source on those sides (BUG-932)."""
    from .surface_edit import SurfaceEditError, surface_of  # noqa: PLC0415

    try:
        s = surface_of(face)
    except SurfaceEditError as exc:
        raise SurfaceUtilityError(str(exc)) from None
    if _rational(s):
        ctx = "rational (weighted)"
        raise SurfaceUtilityError(f"the surface is {ctx}; rebuild fits polynomial patches, convert it with "
                                  f"To NURBS or keep it")
    try:
        new = rebuild_surface(s, nu, nv, du, dv, holds=holds)
    except fit.FitError as exc:
        raise SurfaceUtilityError(str(exc)) from None
    worst, mean = deviation_between(s, new)
    report = {"poles_before": [s.NbUPoles, s.NbVPoles], "degree_before": [s.UDegree, s.VDegree],
              "poles": [nu, nv], "degree": [du, dv], "deviation_max_mm": worst, "deviation_mean_mm": mean,
              "tolerance_mm": tolerance}
    if holds:
        report["locks"] = hold_report(s, new, holds)
        _check_holds(report["locks"], f"{nu} x {nv} poles of degree {du}/{dv}")
    if tolerance is not None and worst > tolerance:
        raise SurfaceUtilityError(
            f"{nu} x {nv} poles of degree {du}/{dv} deviate {worst:.4g} mm from the surface (tolerance "
            f"{tolerance:g} mm); raise the pole counts, or raise the tolerance")
    out = new.toShape().Faces[0]
    if face.Orientation == "Reversed":
        out.reverse()
    if not out.isValid():
        raise SurfaceUtilityError("the rebuilt face is invalid")
    return out, report


# ------------------------------------------------------------------ features


def _group(links):
    return [(o, list(s)) for o, s in links]


class SurfaceUntrimFeature(_Feature):
    @staticmethod
    def setup(obj, source, mode, loop, margin=0.0):
        obj.addProperty("App::PropertyLinkSubList", "Source", "Untrim", "Face to untrim")
        obj.addProperty("App::PropertyString", "Mode", "Untrim", "all, holes or loop")
        obj.addProperty("App::PropertyLinkSubList", "Loop", "Untrim", "Edge of the hole loop to remove")
        obj.addProperty("App::PropertyFloat", "Margin", "Untrim",
                        "mm of surface kept around the face when the natural surface is unbounded (0 = automatic)")
        obj.Source, obj.Mode, obj.Loop, obj.Margin = source, mode, loop, float(margin or 0.0)
        SurfaceUntrimFeature(obj)

    def __init__(self, obj):
        obj.Proxy = self

    @followed("Source", "Loop")
    def execute(self, obj):
        (face,) = _faces_of(_group(obj.Source))
        edge = None
        if len(obj.Loop):
            o, (s,) = obj.Loop[0]
            edge = o.Shape.getElement(s)
        obj.Shape = untrim(face, obj.Mode, edge, (obj.Margin or None) if hasattr(obj, "Margin") else None)[0]


class SurfaceDeleteFaceFeature(_Feature):
    @staticmethod
    def setup(obj, link, patch, continuity, poles, tolerance):
        obj.addProperty("App::PropertyLinkSub", "Faces", "DeleteFace", "Body and the faces deleted")
        obj.addProperty("App::PropertyString", "Patch", "DeleteFace", "auto, boundary, fill or none")
        obj.addProperty("App::PropertyString", "Continuity", "DeleteFace", "G0 or G1 of a boundary patch")
        obj.addProperty("App::PropertyInteger", "Poles", "DeleteFace", "Poles per direction of a boundary patch")
        obj.addProperty("App::PropertyLength", "Tolerance", "DeleteFace", "Patch gap tolerance")
        obj.Faces, obj.Patch, obj.Continuity, obj.Poles, obj.Tolerance = link, patch, continuity, poles, tolerance
        SurfaceDeleteFaceFeature(obj)

    def __init__(self, obj):
        obj.Proxy = self

    @followed()
    def execute(self, obj):
        body, subs = obj.Faces
        indices = [int(s[4:]) for s in subs]
        obj.Shape = delete_faces(body.Shape, indices, obj.Patch, obj.Continuity, int(obj.Poles),
                                 float(obj.Tolerance))[0]


class SurfaceNurbsFeature(_Feature):
    @staticmethod
    def setup(obj, source):
        obj.addProperty("App::PropertyLinkSubList", "Source", "Nurbs", "Faces converted")
        obj.Source = source
        SurfaceNurbsFeature(obj)

    def __init__(self, obj):
        obj.Proxy = self

    @followed()
    def execute(self, obj):
        _, Part = _foamcad()
        faces, _ = to_nurbs(_faces_of(_group(obj.Source)))
        _assign(obj, faces[0] if len(faces) == 1 else _joined(faces))


def _assign(obj, shape):
    """Set the feature's shape keeping its Location (BUG-946): a recompute replaces the Location of an
    assigned shape with the feature's Placement, so the copy of a face of a moved body would jump to the origin."""
    placement = placed(obj, shape.Placement)
    obj.Shape = shape
    obj.Placement = placement


def _joined(faces):
    _, Part = _foamcad()
    shape = Part.Compound(faces)
    try:
        return Part.Shell(faces) if shape.isValid() and len(Part.Shell(faces).Faces) == len(faces) else shape
    except Exception:  # noqa: BLE001 - disjoint pieces stay a compound
        return shape


class SurfaceOrientFeature(_Feature):
    @staticmethod
    def setup(obj, source, action):
        obj.addProperty("App::PropertyLinkSubList", "Source", "Orient", "Faces whose orientation changes")
        obj.addProperty("App::PropertyString", "Action", "Orient", "flip or unify")
        obj.Source, obj.Action = source, action
        SurfaceOrientFeature(obj)

    def __init__(self, obj):
        obj.Proxy = self

    @followed()
    def execute(self, obj):
        faces, _ = orient(_copies_of(_faces_of(_group(obj.Source))), obj.Action)
        _assign(obj, faces[0] if len(faces) == 1 else _joined(faces))


def _copies_of(faces):
    _, Part = _foamcad()
    return list(Part.Compound(list(faces)).copy().Faces)


class SurfaceRebuildFeature(_Feature):
    @staticmethod
    def setup(obj, source, nu, nv, du, dv, tolerance, holds=None):
        obj.addProperty("App::PropertyLinkSub", "Source", "Rebuild", "Face rebuilt")
        obj.addProperty("App::PropertyStringList", "Locks", "Rebuild",
                        "Sides that keep their continuity with the source, as side:G0|G1|G2 (BUG-932)")
        obj.Locks = [f"{side}:{HOLD_LEVELS[k]}" for side, k in sorted((holds or {}).items())]
        obj.addProperty("App::PropertyIntegerList", "Poles", "Rebuild", "U poles, V poles")
        obj.addProperty("App::PropertyIntegerList", "Degrees", "Rebuild", "U degree, V degree")
        obj.addProperty("App::PropertyLength", "Tolerance", "Rebuild", "Largest allowed deviation (0 = report only)")
        obj.addProperty("App::PropertyFloat", "Deviation", "Rebuild", "Largest measured deviation, mm (read-only)")
        obj.Source, obj.Poles, obj.Degrees, obj.Tolerance = source, [nu, nv], [du, dv], tolerance or 0.0
        obj.setEditorMode("Deviation", 1)
        SurfaceRebuildFeature(obj)

    def __init__(self, obj):
        obj.Proxy = self

    @followed("Source")
    def execute(self, obj):
        src, (sub,) = obj.Source
        holds = {side: HOLD_LEVELS.index(level) for side, _, level in
                 (str(t).partition(":") for t in getattr(obj, "Locks", []) or [])}
        out, report = rebuild(src.Shape.getElement(sub), obj.Poles[0], obj.Poles[1], obj.Degrees[0],
                              obj.Degrees[1], float(obj.Tolerance) or None, holds)
        obj.Shape = out
        obj.Deviation = report["deviation_max_mm"]


# ------------------------------------------------------------------ handlers


def _one_face(ctx, key, op):
    """((object, [FaceN]), face shape) of a single face reference."""
    links = _links(ctx, key, op)
    faces = _faces_of(links)
    if len(links) != 1 or len(faces) != 1:
        raise input_error(GeometryError(f"{op}: {key} must name exactly one face ('Obj.FaceN' or a one-face "
                                        f"object); got {len(faces)} faces"))
    obj, subs = links[0]
    sub = subs[0] or "Face1"
    return (obj, [sub]), faces[0]


def _count(params, key, op, low, high, default=None):
    value = params.get(key, default)
    from .units import to_scalar  # noqa: PLC0415

    try:
        value = int(to_scalar(value, bare_ok=True)) if not isinstance(value, int) else value
    except Exception:  # noqa: BLE001
        value = None
    if isinstance(value, bool) or value is None or not low <= value <= high:
        raise input_error(GeometryError(f"{op}: {key} must be a whole number {low}..{high}; got {params.get(key)!r}"))
    return value


def surface_untrim(ctx: HandlerContext) -> None:
    """CAD.SURFACE.UNTRIM: remove trims from a face."""
    op, params = OPS["untrim"], ctx.command.params
    mode = str(params.get("mode", "all")).lower()
    if mode not in UNTRIM_MODES:
        raise input_error(GeometryError(f"{op}: mode must be one of {', '.join(UNTRIM_MODES)}; got {params.get('mode')!r}"))
    if mode != "loop" and params.get("loop") is not None:
        raise input_error(GeometryError(f"{op}: loop only applies to mode='loop'"))
    margin = _length(params, "margin", op) if params.get("margin") is not None else None
    if margin is not None and mode != "all":
        raise input_error(GeometryError(f"{op}: margin only applies to mode='all'"))
    link, face = _one_face(ctx, "source", op)
    loop_link, edge = [], None
    if mode == "loop":
        if params.get("loop") is None:
            raise input_error(GeometryError(f"{op}: mode='loop' needs loop ('Obj.EdgeN' of the hole to remove)"))
        name, _, sub = str(params["loop"]).partition(".")
        lobj = _object(ctx, name)
        if lobj is not link[0] or not (sub.startswith("Edge") and sub[4:].isdigit()
                                       and 1 <= int(sub[4:]) <= len(lobj.Shape.Edges)):
            raise input_error(GeometryError(f"{op}: loop {params['loop']} must be an edge of the same object as source"))
        edge, loop_link = lobj.Shape.getElement(sub), [(lobj, [sub])]
    try:
        _, report = untrim(face, mode, edge, margin)
    except SurfaceUtilityError as exc:
        _fail(op, exc)
    if margin is not None and "bounded_by_margin_mm" not in report:  # M7 D-B043-6: say the value went unused
        report["note"] = ("Reach beyond face was not used: this surface has its own natural bounds "
                          "(the reach is for planes, cylinders and cones)")
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "Untrim"))
    SurfaceUntrimFeature.setup(obj, [link], mode, loop_link, margin or 0.0)
    _hide_used_whole([link])  # M7 D-B043-6: the untrimmed face replaces its source, as Rebuild and Orient do
    _finish(ctx, obj, op, "untrim_report", report)


def surface_delete_face(ctx: HandlerContext) -> None:
    """CAD.SURFACE.DELETE_FACE: delete faces of a surface body and patch the openings."""
    op, params = OPS["delete_face"], ctx.command.params
    patch = str(params.get("patch", "auto")).lower()
    if patch not in PATCH_MODES:
        raise input_error(GeometryError(f"{op}: patch must be one of {', '.join(PATCH_MODES)}; got {params.get('patch')!r}"))
    continuity = str(params.get("continuity", "G1")).upper()
    if continuity not in ("G0", "G1"):
        raise input_error(GeometryError(f"{op}: continuity must be G0 or G1; got {params.get('continuity')!r}"))
    poles = _count(params, "poles", op, 4, 60, 12)
    tolerance = _length(params, "tolerance", op, 0.01)
    links = _links(ctx, "delete", op)
    if len(links) != 1 or links[0][1] == [""]:
        raise input_error(GeometryError(f"{op}: delete must name faces of one body ('Obj.FaceN')"))
    body, subs = links[0]
    indices = sorted({int(s[4:]) for s in subs})
    try:
        _, report = delete_faces(body.Shape, indices, patch, continuity, poles, tolerance)
    except SurfaceUtilityError as exc:
        _fail(op, exc)
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "DeleteFace"))
    SurfaceDeleteFaceFeature.setup(obj, (body, [f"Face{i}" for i in indices]), patch, continuity, poles, tolerance)
    _finish(ctx, obj, op, "delete_face_report", report)


def surface_to_nurbs(ctx: HandlerContext) -> None:
    """CAD.SURFACE.TO_NURBS: convert faces to B-spline surfaces."""
    op, params = OPS["nurbs"], ctx.command.params
    links = _links(ctx, "source", op)
    try:
        _, report = to_nurbs(_faces_of(links))
    except SurfaceUtilityError as exc:
        _fail(op, exc)
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "ToNurbs"))
    SurfaceNurbsFeature.setup(obj, links)
    _finish(ctx, obj, op, "to_nurbs_report", report)


def surface_orient(ctx: HandlerContext) -> None:
    """CAD.SURFACE.ORIENT: flip or unify surface normals."""
    op, params = OPS["orient"], ctx.command.params
    action = str(params.get("action", "flip")).lower()
    if action not in ORIENT_ACTIONS:
        raise input_error(GeometryError(f"{op}: action must be one of {', '.join(ORIENT_ACTIONS)}; got {params.get('action')!r}"))
    links = _links(ctx, "source", op)
    faces = _copies_of(_faces_of(links))
    try:
        _, report = orient(faces, action)
    except SurfaceUtilityError as exc:
        _fail(op, exc)
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "Orient"))
    SurfaceOrientFeature.setup(obj, links, action)
    _hide_used_whole(links)  # M7 D-B042-3: a result that replaces its source hides it, as Fair and Match do
    _finish(ctx, obj, op, "orient_report", report)


def surface_rebuild(ctx: HandlerContext) -> None:
    """CAD.SURFACE.REBUILD: re-fit an untrimmed face to a pole count and degree."""
    op, params = OPS["rebuild"], ctx.command.params
    nu = _count(params, "u_poles", op, 2, REBUILD_MAX_POLES)
    nv = _count(params, "v_poles", op, 2, REBUILD_MAX_POLES)
    link, face = _one_face(ctx, "source", op)
    # M7 D-B042-7: an unset degree keeps the source's, as the panel opens (3 x 3 only for a non-spline face)
    own = (getattr(face.Surface, "UDegree", 3), getattr(face.Surface, "VDegree", 3))
    du = _count(params, "u_degree", op, 1, REBUILD_MAX_DEGREE, min(own[0], REBUILD_MAX_DEGREE))
    dv = _count(params, "v_degree", op, 1, REBUILD_MAX_DEGREE, min(own[1], REBUILD_MAX_DEGREE))
    tolerance = _length(params, "tolerance", op) if params.get("tolerance") is not None else None
    holds = parse_holds(params.get("locks"), op)
    try:
        _, report = rebuild(face, nu, nv, du, dv, tolerance, holds)
    except SurfaceUtilityError as exc:
        _fail(op, exc)
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "Rebuild"))
    SurfaceRebuildFeature.setup(obj, (link[0], tuple(link[1])), nu, nv, du, dv, tolerance, holds)
    _hide_used_whole([link])  # M7 D-B042-3
    _finish(ctx, obj, op, "rebuild_report", report)


SURFACE_REWORK_HANDLERS = {OPS["untrim"]: surface_untrim, OPS["delete_face"]: surface_delete_face,
                           OPS["nurbs"]: surface_to_nurbs, OPS["orient"]: surface_orient,
                           OPS["rebuild"]: surface_rebuild}
