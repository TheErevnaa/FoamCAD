# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-27: match a B-spline face to a reference face at G0/G1/G2 (``CAD.SURFACE.MATCH``).

Spike SM-27a (Plan/artifacts/surface-modeling-20261001/sm27a/DECISION.md)
measured two routes with the SM-30 kernel. Copying the reference's derivative
rows over-deforms and conflicts with locks, so the match is a geometric
least-squares fit of the target's pole rows next to the seam:

- The target is re-parametrised so the seam is ``v = 0``; rows ``0..order``
  are fitted and the far side's three rows never move. The rows between take
  the last fitted row's move, tapered to nothing before the far rows: moving
  rows ``0..order`` alone bent a target that leaves the reference near its
  normal into a fold one short knot span wide (BUG-188). Rows past ``order``
  do not change the seam derivatives, so the seam conditions are unchanged.
- At stations along the seam (4 per knot span plus the ends):
  - G0: the seam point goes to its projection on the reference;
  - G1: the cross derivative ``B_v`` loses its component along the reference
    normal ``n`` and keeps its length;
  - G2: ``n . B_vv`` becomes the reference's normal curvature along ``B_v``.
  These conditions are linear in the rows through the v-basis derivatives at 0;
  each is solved by least squares over the u-basis and the rows are
  back-solved in order.
- SM-30 judges the whole seam. If it fails, a knot goes into the middle of each
  u span and the fit repeats, at most ``MAX_ROUNDS`` times.
- A locked side keeps its first ``order + 1`` pole columns. The fit is also
  solved unlocked; the largest move a locked column would have needed is the
  lock conflict. A real conflict sits at a corner and refinement cannot remove
  it, so an unmet match is refused rather than returned part-matched.
- A seam inside the reference face (a fairing on a fuselage) is judged against
  a narrow strip cut from the reference on the side the target does not cover.

The feature is parametric: the target and reference are links, the target is
never modified, and moving either source recomputes the match.

The pure helpers at the top have no FoamCAD dependency and are unit-tested.
"""

from __future__ import annotations

import math

from ..facade.envelope import OperationArtifact
from .face_links import followed, remember
from .handlers import GeometryError, HandlerContext, _doc, _object, _recompute, _record
from .units import UnitError, to_mm, to_scalar

OP = "CAD.SURFACE.MATCH"
CONTINUITIES = ("G0", "G1", "G2")
SIDES = ("u0", "u1", "v0", "v1")
#: `side` also takes this word (the side nearest the target).
AUTO_SIDE = ("auto",)
STATIONS_PER_SPAN = 4
MAX_ROUNDS = 6
#: Rows between the fitted rows and the far side's rows that carry the taper (BUG-188).
TAPER_ROWS = 4
#: Share of the seam over which a planar side's targets blend into its plane (BUG-169).
SIDE_BLEND = 0.1
#: SM-30 seam check settings (section 12.1 thresholds); also how far the seam may
#: start from the reference.
SEARCH_MM = 1.0
CHECK_BASE = 33
CHECK_LEVELS = 4
#: Width of the kept-side strip used to judge a seam inside the reference face.
STRIP_MM = 3.0
STRIP_SAMPLES = 41
#: Sampling grid for the deformation and side-shift measures.
SAMPLES = 24
SCALE_MAX = 2.0
CHAIN_SAMPLES = 41
SHARED_VERTEX_MM = 0.05
SCALE_MAX = 2.0
CHAIN_SAMPLES = 41


class MatchError(ValueError):
    """The match cannot be built or does not reach its continuity; the message says why."""


# ------------------------------------------------------------------ pure helpers


def order_of(continuity: str) -> int:
    return CONTINUITIES.index(continuity)


def adjacent(side: str) -> tuple:
    """The two sides that meet the seam `side` (the only ones a lock can name)."""
    return ("v0", "v1") if side[0] == "u" else ("u0", "u1")


def lock_counts(side: str, locks, order: int) -> tuple:
    """(low, high) locked column counts in the seam frame for the named locked sides.

    In the seam frame the columns run along the seam: for a v seam they are the
    u columns (low = u0), for a u seam the v columns (low = v0).
    """
    low_side, high_side = adjacent(side)
    return (order + 1 if low_side in locks else 0, order + 1 if high_side in locks else 0)


def station_params(knots, per_span: int = STATIONS_PER_SPAN) -> list:
    """Fit stations: `per_span` mid-points in every knot span, plus both ends."""
    out = [knots[0]]
    for a, b in zip(knots, knots[1:]):
        out += [a + (b - a) * (s + 0.5) / per_span for s in range(per_span)]
    return out + [knots[-1]]


def back_solve(combo, d, order: int) -> list:
    """Rows P0..P_order from X_k = sum_j d[j][k] P_j (lower triangular in j <= k)."""
    rows = []
    for k in range(order + 1):
        acc = combo[k]
        for j in range(k):
            acc = acc - rows[j] * d[j][k]
        rows.append(acc * (1.0 / d[k][k]))
    return rows


def met(report: dict, order: int) -> bool:
    return all(report[k] == "pass" for k in ("g0", "g1", "g2")[:order + 1])


# ------------------------------------------------------------------ pole grids


def _foamcad():
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    return FoamApp, Part


def _grid(s):
    return [list(r) for r in s.getPoles()]


def _build(poles, s):
    _, Part = _foamcad()
    out = Part.BSplineSurface()
    out.buildFromPolesMultsKnots(poles, s.getUMultiplicities(), s.getVMultiplicities(), s.getUKnots(),
                                 s.getVKnots(), False, False, s.UDegree, s.VDegree)
    return out


def _reverse_v(s):
    _, Part = _foamcad()
    kv = s.getVKnots()
    a, b = kv[0], kv[-1]
    out = Part.BSplineSurface()
    out.buildFromPolesMultsKnots([list(reversed(r)) for r in _grid(s)], s.getUMultiplicities(),
                                 list(reversed(s.getVMultiplicities())), s.getUKnots(),
                                 [a + b - k for k in reversed(kv)], False, False, s.UDegree, s.VDegree)
    return out


def oriented(s, side):
    """A copy of s re-parametrised so the seam `side` is v = 0."""
    c = s.copy()
    if side in ("u0", "u1"):
        c.exchangeUV()
    if side in ("v1", "u1"):
        c = _reverse_v(c)
    return c


def restore(c, side):
    c = c.copy()
    if side in ("v1", "u1"):
        c = _reverse_v(c)
    if side in ("u0", "u1"):
        c.exchangeUV()
    return c


def _unit_curve(knots, mults, degree, index):
    FoamApp, Part = _foamcad()
    n = sum(mults) - degree - 1
    c = Part.BSplineCurve()
    c.buildFromPolesMultsKnots([FoamApp.Vector(1 if k == index else 0, 0, 0) for k in range(n)],
                               mults, knots, False, degree)
    return c


def _basis_derivs(knots, mults, degree, count):
    """M_j(0), M_j'(0), M_j''(0) for j < count."""
    t0, out = knots[0], []
    for j in range(count):
        c = _unit_curve(knots, mults, degree, j)
        out.append((c.value(t0).x, c.getD1(t0)[1].x, c.getD2(t0)[2].x))
    return out


def _basis_values(knots, mults, degree, params):
    n = sum(mults) - degree - 1
    rows = [[0.0] * n for _ in params]
    for i in range(n):
        c = _unit_curve(knots, mults, degree, i)
        for s, p in enumerate(params):
            rows[s][i] = c.value(p).x
    return rows


def _lsq(nmat, values, current, free):
    """Least squares over the `free` columns, the others fixed at `current`."""
    import numpy as np  # noqa: PLC0415

    FoamApp, _ = _foamcad()
    a = np.array([[row[i] for i in free] for row in nmat])
    fixed = [i for i in range(len(current)) if i not in free]
    out = list(current)
    rhs = np.array([[v[axis] - sum(row[i] * current[i][axis] for i in fixed) for axis in range(3)]
                    for v, row in zip(values, nmat)])
    sol = np.linalg.lstsq(a, rhs, rcond=None)[0]
    for idx, i in enumerate(free):
        out[i] = FoamApp.Vector(*(float(x) for x in sol[idx]))
    return out


# ------------------------------------------------------------------ judging


class Strip:
    """The reference's kept side of an interior seam, plus the seam edge SM-30 pairs."""

    def __init__(self, face, seam):
        self.face, self.seam = face, seam


def kept_strip(reference, target, side, span=None):
    """A narrow face of the reference bounded by the seam, on the side the target leaves.

    SM-30 orients a seam from both faces' co-normals; inside an untrimmed
    reference both sides are reference, so the orientation is undecidable. The
    kept side is opposite the target's cross derivative, projected into the
    reference's tangent plane.
    """
    FoamApp, Part = _foamcad()
    surf = reference.Surface
    c = oriented(target, side)
    u0, u1, v0, _ = c.bounds()
    if span is not None:  # BUG-941: one reference's share of an interior chain seam
        u0, u1 = span
    uv, off = [], []
    for k in range(STRIP_SAMPLES):
        u = u0 + (u1 - u0) * k / (STRIP_SAMPLES - 1)
        p = c.value(u, v0)
        a, b = surf.parameter(p)
        n = surf.normal(a, b)
        bv = c.getDN(u, v0, 0, 1)
        away = (bv - n * bv.dot(n)) * -1
        if away.Length < 1e-12:
            raise MatchError("the target leaves the reference along its normal; no side to keep")
        away.normalize()
        uv.append(FoamApp.Base.Vector2d(a, b))
        off.append(FoamApp.Base.Vector2d(*surf.parameter(p + away * STRIP_MM)))
    seam2d = Part.Geom2d.BSplineCurve2d()
    seam2d.interpolate(uv)
    far2d = Part.Geom2d.BSplineCurve2d()
    far2d.interpolate(list(reversed(off)))
    edges = [seam2d.toShape(surf), Part.Geom2d.Line2dSegment(uv[-1], off[-1]).toShape(surf),
             far2d.toShape(surf), Part.Geom2d.Line2dSegment(off[0], uv[0]).toShape(surf)]
    face = Part.Face(surf, Part.Wire(edges))
    face.fix(1e-7, 1e-7, 1e-4)
    mid = c.value(0.5 * (u0 + u1), v0)
    return Strip(face, min(face.Edges, key=lambda e: e.distToShape(Part.Vertex(mid))[0]))


def _point(v):
    return [round(float(x), 6) for x in v]


def judge(face, reference, strip=None, edges=None):
    """SM-30 on the seam: against the reference's edges, or the strip's seam edge."""
    _, Part = _foamcad()
    from . import surface_analysis as sa  # noqa: PLC0415

    ref, ref_edges = (strip.face, [strip.seam]) if strip is not None else (reference, reference.Edges)
    r = sa.continuity(face, ref, edges or face.Edges, Part.Compound(ref_edges), ref_edges, Part.Compound(face.Edges),
                      thresholds=(sa.DEFAULT_G0_MM, sa.DEFAULT_G1_DEG, sa.DEFAULT_G2_ABSOLUTE,
                                  sa.DEFAULT_G2_RELATIVE),
                      search=SEARCH_MM, base=CHECK_BASE, levels=CHECK_LEVELS, worst=1)

    def worst(key):
        w = r[key].get("worst") or []
        return {"value": w[0]["value"], "point": _point(w[0]["point"])} if w else None

    return {"achieved": r["achieved"], "g0": r["g0"]["status"], "max_gap_mm": r["g0"]["max_gap_mm"],
            "g1": r["g1"]["status"], "max_angle_deg": r["g1"]["max_angle_deg"],
            "g2": r["g2"]["status"], "g2_ratio_to_allowed": r["g2"]["max_ratio_to_allowed"],
            "worst": {"g0": worst("g0"), "g1": worst("g1"), "g2": worst("g2")},
            "stations": r["coverage"]["stations"], "inconclusive_reasons": r["inconclusive_reasons"]}


# ------------------------------------------------------------------ geometry


def surface_of(face, label):
    """The face's untrimmed, non-rational, non-periodic B-spline surface, or MatchError."""
    s = face.Surface
    if s.TypeId != "Part::GeomBSplineSurface":
        try:
            s = face.toNurbs().Faces[0].Surface
        except Exception as exc:  # noqa: BLE001 - reported
            raise MatchError(f"{label} cannot be converted to a B-spline surface ({exc})") from None
    s = s.copy()
    if s.isURational() or s.isVRational():
        raise MatchError(f"{label} is a rational surface (weights); only non-rational B-splines "
                         f"can be matched (Surface > Rebuild makes one)")  # M7 D-B043-7
    if s.isUPeriodic() or s.isVPeriodic():
        raise MatchError(f"{label} is periodic; split it so the seam is an open boundary")
    if abs(s.toShape().Area - face.Area) > 1e-6 * max(face.Area, 1.0):
        raise MatchError(f"{label} is trimmed; the seam must be an iso boundary of an untrimmed face")
    return s


def seam_samples(s, side, count=9):
    u0, u1, v0, v1 = s.bounds()
    out = []
    for i in range(count):
        f = i / (count - 1)
        if side in ("v0", "v1"):
            out.append(s.value(u0 + (u1 - u0) * f, v0 if side == "v0" else v1))
        else:
            out.append(s.value(u0 if side == "u0" else u1, v0 + (v1 - v0) * f))
    return out


def side_gaps(s, reference):
    """Largest sampled distance from each target side to the reference face."""
    _, Part = _foamcad()
    return {side: max(reference.distToShape(Part.Vertex(p))[0] for p in seam_samples(s, side))
            for side in SIDES}


def pick_side(s, reference, side):
    gaps = side_gaps(s, reference)
    chosen = min(gaps, key=gaps.get) if side == "auto" else side
    if gaps[chosen] > SEARCH_MM:
        listed = ", ".join(f"{k} {v:.4g} mm" for k, v in gaps.items())
        raise MatchError(f"side {chosen} is {gaps[chosen]:.4g} mm from the reference; the seam must "
                         f"start within {SEARCH_MM} mm (sides: {listed})")
    return chosen, gaps


def seam_edge_of(s, side, reference):
    """The reference edge a boundary seam meets: the one nearest all seam samples."""
    _, Part = _foamcad()
    samples = [Part.Vertex(p) for p in seam_samples(s, side)]
    return min(reference.Edges, key=lambda e: max(e.distToShape(v)[0] for v in samples))


def side_plane(column, edge):
    """(origin, unit normal, slide) of a planar side the seam ends on, or None.

    `column` is the pole column of the target's side next to the seam. The side
    is kept in its plane when every pole lies on it and so does the reference
    corner it meets (an end of the seam `edge`), so the two patches end on one
    plane a planar closure face can meet (BUG-169). A straight side spans no
    plane; it keeps the plane through it facing the seam. The fit puts that
    corner's G0/G1/G2 targets in the plane along `slide`, the seam's tangent at
    the corner, which lies in the reference's tangent plane too, and the end
    pole column takes them exactly, so its poles stay in the plane.
    """
    from .surface_analysis import DEFAULT_G0_MM  # noqa: PLC0415

    o = column[0]
    a = max(column, key=lambda p: (p - o).Length)
    size = (a - o).Length
    if size < 1e-9:
        return None
    corner = min((v.Point for v in edge.Vertexes), key=lambda q: (q - o).Length)
    slide = edge.tangentAt(edge.Curve.parameter(corner)).normalize()
    n = max(((a - o).cross(p - o) for p in column), key=lambda c: c.Length)
    if n.Length < 1e-6 * size * size:
        d = (a - o).normalize()
        n = slide - d * slide.dot(d)
        if n.Length < 1e-6:
            return None
    n = n.normalize()
    if any(abs((p - o).dot(n)) > 1e-6 * size for p in column):
        return None
    if abs((corner - o).dot(n)) > DEFAULT_G0_MM or abs(slide.dot(n)) < 0.1:
        return None
    return o, n, slide


def is_interior(s, side, reference):
    """True when the seam lies inside the reference face rather than on its boundary."""
    _, Part = _foamcad()
    edges = Part.Compound(reference.Edges)
    return any(edges.distToShape(Part.Vertex(p))[0] > SEARCH_MM for p in seam_samples(s, side))


def displacement(before, after, side=None, n=SAMPLES):
    """Largest |after(u,v) - before(u,v)| over a grid, or along one side.

    The match keeps the parameter domain (knot insertion and the seam frame do
    not change it), so this is the true movement of each surface point.
    """
    u0, u1, v0, v1 = before.bounds()
    worst = 0.0
    for i in range(n + 1):
        for j in range(n + 1) if side is None else (0,):
            fu, fv = i / n, j / n
            if side in ("u0", "u1"):
                fu, fv = (0.0 if side == "u0" else 1.0), i / n
            elif side in ("v0", "v1"):
                fv = 0.0 if side == "v0" else 1.0
            u, v = u0 + (u1 - u0) * fu, v0 + (v1 - v0) * fv
            worst = max(worst, (after.value(u, v) - before.value(u, v)).Length)
    return worst


def _seam_targets(tb, reference, params, edge=None):
    """G0 targets: each seam station's projection on the reference, kept on the face.

    A seam off the reference's normal projects with a slide along its slope, so
    an end can fall past the face boundary. Clamping each point alone would
    pile the near-end stations onto the corner; instead the end corrections are
    blended linearly along the seam in the reference's parameter space.

    On a boundary seam each target then moves onto the reference's seam `edge`:
    two patches fitted apart can leave their edges apart *along* the reference
    surface, and a projection on the surface keeps that offset while SM-30
    measures G0 to the edge (BUG-168).
    """
    a0, a1, b0, b1 = reference.ParameterRange
    surf, v0 = reference.Surface, tb.getVKnots()[0]

    def steps(p, a, b, count):
        """Tangent-plane steps from (a, b); also returns the last step's length in mm."""
        moved = math.inf
        for _ in range(count):
            su, sv, r = surf.getDN(a, b, 1, 0), surf.getDN(a, b, 0, 1), p - surf.value(a, b)
            g11, g12, g22 = su.dot(su), su.dot(sv), sv.dot(sv)
            det = g11 * g22 - g12 * g12
            if det < 1e-24:
                break
            ru, rv = r.dot(su), r.dot(sv)
            da, db = (g22 * ru - g12 * rv) / det, (g11 * rv - g12 * ru) / det
            a, b = a + da, b + db
            moved = (su * da + sv * db).Length
        return a, b, moved

    def unclamped(p, guess):
        # parameter() stops at the domain; tangent-plane steps continue onto the extension.
        # parameter() costs time linear in the pole count, so each station first
        # tries Newton from the previous station's foot (BUG-166).
        if guess is not None:
            a, b, moved = steps(p, *guess, 6)
            if moved < 1e-7:
                return a, b
        return steps(p, *surf.parameter(p), 3)[:2]

    uv = []
    for u in params:
        uv.append(unclamped(tb.value(u, v0), uv[-1] if uv else None))

    def clamp(a, b):
        return min(max(a, a0), a1), min(max(b, b0), b1)

    d0 = [c - x for c, x in zip(clamp(*uv[0]), uv[0])]
    d1 = [c - x for c, x in zip(clamp(*uv[-1]), uv[-1])]
    span = params[-1] - params[0]
    out = []
    for u, (a, b) in zip(params, uv):
        f = (u - params[0]) / span
        out.append(surf.value(*clamp(a + (1 - f) * d0[0] + f * d1[0], b + (1 - f) * d0[1] + f * d1[1])))
    if edge is not None:
        curve, t0, t1 = edge.Curve, edge.FirstParameter, edge.LastParameter
        out = [curve.value(min(max(curve.parameter(q), t0), t1)) for q in out]
    return out


def _targets(tb, reference, params, order, edge=None, planes=None, scale=1.0):
    """Per-station G0/G1/G2 targets for the derivative combinations X_0..X_order.

    Next to a side kept in its plane (`planes`, BUG-169) the G1/G2 targets are
    slid along the seam tangent: at the corner by what puts them in the plane,
    and by that amount blended to nothing over SIDE_BLEND of the seam, so the
    targets stay smooth along the seam. The seam tangent lies in the
    reference's tangent plane, so a slide keeps the normal components G1 and
    G2 are built from."""
    FoamApp, _ = _foamcad()
    from .surface_analysis import _face_state  # noqa: PLC0415

    v0 = tb.getVKnots()[0]
    span = params[-1] - params[0]

    def station(u, q, slides=(0.0, 0.0)):
        state = _face_state(reference, q)
        if state is None:
            raise MatchError(f"the reference is singular at {_point(q)}")
        n = FoamApp.Vector(*state["n"])
        t = tb.getDN(u, v0, 1, 0)
        t = t - n * t.dot(n)
        bv = tb.getDN(u, v0, 0, 1)
        speed = bv.Length
        bv = bv - n * bv.dot(n)
        # G1 fixes the direction only; keeping the speed stops a target that
        # leaves the reference near its normal from folding at the seam (BUG-188).
        if bv.Length > 1e-9 * max(speed, 1.0):
            bv = bv * (speed / bv.Length)
        bv = bv - t * slides[0]
        rows = [bv]
        if order == 2:
            bvv = tb.getDN(u, v0, 0, 2)
            c = (bv.x, bv.y, bv.z)
            ii = sum(c[r] * state["s3"][r][k] * c[k] for r in range(3) for k in range(3))
            rows.append(bvv + n * (ii * scale - bvv.dot(n)) - t * slides[1])
        return t, rows

    seam = _seam_targets(tb, reference, params, edge)
    ends = {}
    for end, plane in (planes or {}).items():
        if plane is None or order == 0:
            continue
        o, sn, slide = plane
        seam[end] = seam[end] - slide * ((seam[end] - o).dot(sn) / slide.dot(sn))
        t, rows = station(params[end], seam[end])
        a1 = rows[0].dot(sn) / t.dot(sn)
        a2 = station(params[end], seam[end], (a1, 0.0))[1][1].dot(sn) / t.dot(sn) if order == 2 else 0.0
        ends[end] = (a1, a2)
    out = [[] for _ in range(order + 1)]
    for u, q in zip(params, seam):
        out[0].append(q)
        if order == 0:
            continue
        slides = [0.0, 0.0]
        for end, (a1, a2) in ends.items():
            d = abs(u - params[end]) / (SIDE_BLEND * span)
            if d < 1.0:
                w = 1.0 - _smooth(d)
                slides = [slides[0] + w * a1, slides[1] + w * a2]
        for k, row in enumerate(station(u, q, slides)[1]):
            out[k + 1].append(row)
    return out


def _smooth(x):
    """C2 step from 0 at x = 0 to 1 at x = 1."""
    return x * x * x * (10.0 - 15.0 * x + 6.0 * x * x)


class Chain:
    """Reference faces that follow each other along one seam (SF-8): the faces in seam order,
    the reference edge each runs along, their names and the target parameter where each hands
    over to the next."""

    def __init__(self, faces, labels, edges, junctions, interior=False):
        self.faces, self.labels, self.edges, self.junctions = faces, labels, edges, junctions
        self.interior = interior


def _handover(tb, v0, refs, a, b, ua, ub):
    """BUG-941: the seam parameter between ua (nearest refs[a]) and ub (nearest refs[b]) where the nearest
    reference changes, by bisection."""
    _, Part = _foamcad()
    for _ in range(40):
        mid = 0.5 * (ua + ub)
        p = Part.Vertex(tb.value(mid, v0))
        if refs[a].distToShape(p)[0] <= refs[b].distToShape(p)[0]:
            ua = mid
        else:
            ub = mid
    return 0.5 * (ua + ub)


def chain_plan(s, side, refs, labels, interior=False) -> Chain:
    """Order `refs` along the seam `side` of surface `s` and find where each hands over (or refuse).

    An `interior` seam runs inside the references (BUG-941): each hands over where the seam crosses from one
    face to the next, which must touch there."""
    FoamApp, Part = _foamcad()
    tb = oriented(s, side)
    u0, u1, v0, _ = tb.bounds()
    us = [u0 + (u1 - u0) * k / (CHAIN_SAMPLES - 1) for k in range(CHAIN_SAMPLES)]
    pts = [Part.Vertex(tb.value(u, v0)) for u in us]
    owners = [min(range(len(refs)), key=lambda i: refs[i].distToShape(p)[0]) for p in pts]
    runs = runs_of(owners, len(refs), labels)
    faces = [refs[r[0]] for r in runs]
    names = [labels[r[0]] for r in runs]
    if interior:
        cuts = []
        for k in range(len(runs) - 1):
            (i, _, end), (j, start, _) = runs[k], runs[k + 1]
            cut = _handover(tb, v0, refs, i, j, us[end - 1], us[start])
            gap = refs[i].distToShape(refs[j])[0]
            if gap > SHARED_VERTEX_MM:
                raise MatchError(f"references {names[k]} and {names[k + 1]} do not touch where the seam crosses "
                                 f"from one to the other ({gap:.4g} mm apart); a chain's faces must meet")
            cuts.append(cut)
        return Chain(faces, names, [None] * len(faces), cuts, interior=True)
    edges = [min(refs[i].Edges, key=lambda e: max(e.distToShape(p)[0] for p in pts[a:b])) for i, a, b in runs]
    cuts = []
    for k in range(len(runs) - 1):
        gap, va, _ = min(((x.Point.distanceToPoint(y.Point), x, y)
                          for x in edges[k].Vertexes for y in edges[k + 1].Vertexes), key=lambda g: g[0])
        if gap > SHARED_VERTEX_MM:
            raise MatchError(f"references {names[k]} and {names[k + 1]} do not meet along the seam "
                             f"({gap:.4g} mm between their seam edges); a chain's faces must share a vertex")
        cuts.append(min(max(tb.parameter(va.Point)[0], u0), u1))
    return Chain(faces, names, edges, cuts)


def chain_targets(tb, chain, params, order, planes, scale):
    """`_targets` run by run: each station takes its targets from the reference face it lies along."""
    groups = [[] for _ in chain.faces]
    for j, u in enumerate(params):
        groups[sum(1 for c in chain.junctions if u > c + 1e-12)].append(j)
    out = [[] for _ in range(order + 1)]
    for k, (face, edge, idx) in enumerate(zip(chain.faces, chain.edges, groups)):
        if len(idx) < 2:
            raise MatchError(f"the part of the seam along reference {chain.labels[k]} carries "
                             f"{len(idx)} fit station(s); it is too short for the pole count")
        sub = {}
        if k == 0 and (planes or {}).get(0) is not None:
            sub[0] = planes[0]
        if k == len(chain.faces) - 1 and (planes or {}).get(-1) is not None:
            sub[-1] = planes[-1]
        part = _targets(tb, face, [params[j] for j in idx], order, edge, sub, scale)
        for c in range(order + 1):
            out[c] += part[c]
    return out


def _worst_status(values):
    return "fail" if "fail" in values else "inconclusive" if "inconclusive" in values else "pass"


def merge_judges(reports) -> dict:
    """One judge() report from the per-run reports: the worst status and value of each class."""
    out = {}
    for key, metric in (("g0", "max_gap_mm"), ("g1", "max_angle_deg"), ("g2", "g2_ratio_to_allowed")):
        out[key] = _worst_status([r[key] for r in reports])
        values = [r[metric] for r in reports if r[metric] is not None]
        out[metric] = max(values) if values else None
    out["achieved"] = ("G2" if out["g2"] == "pass" else "G1" if out["g1"] == "pass" else
                       "G0" if out["g0"] == "pass" else "none")
    if "inconclusive" in (out["g0"], out["g1"], out["g2"]) and out["achieved"] == "none":
        out["achieved"] = "inconclusive"
    out["worst"] = {}
    for key in ("g0", "g1", "g2"):
        found = [r["worst"][key] for r in reports if r["worst"][key]]
        out["worst"][key] = max(found, key=lambda w: w["value"]) if found else None
    out["stations"] = sum(r["stations"] for r in reports)
    out["inconclusive_reasons"] = [x for r in reports for x in r["inconclusive_reasons"]]
    return out


def judge_chain(cand, face, chain, side) -> dict:
    """SM-30 on each reference face's share of the seam; the merged report carries the runs."""
    FoamApp, Part = _foamcad()
    cb = oriented(cand, side)
    u0, u1, v0, _ = cb.bounds()
    cuts = [u0] + list(chain.junctions) + [u1]
    along = Part.Compound(chain.faces)
    seam = min(face.Edges, key=lambda e: max(along.distToShape(Part.Vertex(e.valueAt(
        e.FirstParameter + (e.LastParameter - e.FirstParameter) * f)))[0] for f in (0.25, 0.5, 0.75)))
    curve = seam.Curve
    runs = []
    for k, (ref, name) in enumerate(zip(chain.faces, chain.labels)):
        ta, tz = sorted((curve.parameter(cb.value(cuts[k], v0)), curve.parameter(cb.value(cuts[k + 1], v0))))
        # BUG-941: inside the references each run is judged against a strip of its face on the kept side
        strip = kept_strip(ref, cand, side, (cuts[k], cuts[k + 1])) if getattr(chain, "interior", False) else None
        runs.append({"reference": name, "after": judge(face, ref, strip, [curve.toShape(ta, tz)])})
    merged = merge_judges([r["after"] for r in runs])
    merged["runs"] = runs
    return merged


def curvature_ratio(cand, side, refs, count=21) -> dict:
    """Seam normal curvature of the matched face over the reference's (interior stations)."""
    FoamApp, Part = _foamcad()
    from .surface_analysis import _face_state  # noqa: PLC0415

    cb = oriented(cand, side)
    u0, u1, v0, _ = cb.bounds()
    face = cand.toShape().Faces[0]
    ratios = []
    for k in range(1, count - 1):
        u = u0 + (u1 - u0) * k / (count - 1)
        p = cb.value(u, v0)
        ref = min(refs, key=lambda f: f.distToShape(Part.Vertex(p))[0])
        st, sr = _face_state(face, p), _face_state(ref, p)
        if st is None or sr is None:
            continue
        n = FoamApp.Vector(*sr["n"])
        c = cb.getDN(u, v0, 0, 1)
        c = c - n * c.dot(n)
        if c.Length < 1e-12:
            continue
        c.normalize()
        cc = (c.x, c.y, c.z)

        def form(state):
            return sum(cc[r] * state["s3"][r][q] * cc[q] for r in range(3) for q in range(3))

        sign = 1.0 if sum(a * b for a, b in zip(st["n"], sr["n"])) >= 0 else -1.0
        kr = form(sr)
        if abs(kr) > 1e-6:
            ratios.append(sign * form(st) / kr)
    if not ratios:
        return {"stations": 0, "min": None, "max": None}
    return {"stations": len(ratios), "min": min(ratios), "max": max(ratios)}


def fit(target, side, reference, order, locks=(), strip_judge=False, scale=1.0):
    """The FIT route. Returns (surface, rounds, final judge report, strip or None).

    `reference` is a face or a `Chain`; `scale` multiplies the G2 curvature target (SF-8), so
    only G0 and G1 are required of the seam when it is not 1."""
    FoamApp, _ = _foamcad()
    chain = reference if isinstance(reference, Chain) else None
    required = order if scale == 1.0 else min(order, 1)
    tb = oriented(target, side)
    if tb.VDegree < 3:
        # A ruled (degree-1) target has no curvature row across the seam (BUG-180),
        # and below cubic the tapered rows meet at curvature jumps (BUG-188).
        # Degree elevation is exact, so the target's shape is unchanged.
        tb.increaseDegree(tb.UDegree, 3)
    # Rows 0..order move; the far side keeps its three rows so a seam matched
    # there earlier keeps its G2 (BUG-181). Knot insertion is exact.
    while tb.NbVPoles < order + 4:
        k = tb.getVKnots()
        tb.insertVKnot(0.5 * (k[0] + k[1]), 1, 1e-9)
    # Taper rows: split the longest v span until they exist (BUG-188).
    while tb.NbVPoles < order + 4 + TAPER_ROWS:
        k = tb.getVKnots()
        a, b = max(zip(k, k[1:]), key=lambda ab: ab[1] - ab[0])
        tb.insertVKnot(0.5 * (a + b), 1, 1e-9)
    lo, hi = lock_counts(side, locks, order)
    edge = None if strip_judge or chain else seam_edge_of(target, side, reference)
    grid = _grid(tb)
    planes = {} if edge is None else {i: side_plane(grid[i], edge) for i in (0, -1)}
    if chain and not chain.interior:
        planes = {0: side_plane(grid[0], chain.edges[0]), -1: side_plane(grid[-1], chain.edges[-1])}
    rounds = []
    for _ in range(MAX_ROUNDS):
        uk, um = tb.getUKnots(), tb.getUMultiplicities()
        ncol = tb.NbUPoles
        if lo + hi >= ncol:
            raise MatchError(f"the locks fix all {ncol} pole columns along the seam; nothing is free")
        params = station_params(uk)
        nmat = _basis_values(uk, um, tb.UDegree, params)
        dv = _basis_derivs(tb.getVKnots(), tb.getVMultiplicities(), tb.VDegree, order + 1)
        targets = (chain_targets(tb, chain, params, order, planes, scale) if chain
                   else _targets(tb, reference, params, order, edge, planes, scale))
        pt = _grid(tb)
        free = list(range(lo, ncol - hi))
        # A side kept in its plane takes its corner targets exactly: the
        # clamped end column is the surface at that end (BUG-169).
        ends = {i % ncol: (0 if i == 0 else -1) for i, plane in planes.items()
                if plane is not None and i % ncol in free}
        free = [i for i in free if i not in ends]
        combos, unlocked = [], []
        for k in range(order + 1):
            current = [sum((pt[i][j] * dv[j][k] for j in range(order + 1)), FoamApp.Vector()) for i in range(ncol)]
            for i, s in ends.items():
                current[i] = targets[k][s]
            combos.append(_lsq(nmat, targets[k], current, free))
            if len(free) + len(ends) < ncol:
                unlocked.append(_lsq(nmat, targets[k], current, list(range(ncol))))
        conflict = 0.0
        for i in sorted(set(range(ncol)) - set(free) - set(ends)):
            new = back_solve([unlocked[k][i] for k in range(order + 1)], dv, order)
            conflict = max([conflict] + [(new[j] - pt[i][j]).Length for j in range(order + 1)])
        # The taper carries the seam row's move (the G0 translation) over
        # TAPER_ROWS rows. Carrying the last fitted row's move, which holds the
        # tangent/curvature correction too, across the whole patch dragged the
        # interior along with it (BUG-199: the SM-70 underbody, rotated 7.5 deg
        # at the sill, sank 1.6 mm below its source).
        last = min(len(pt[0]) - 3, order + 1 + TAPER_ROWS)
        for i in free + list(ends):
            move = None
            for j, p in enumerate(back_solve([combos[k][i] for k in range(order + 1)], dv, order)):
                if j == 0:
                    move = p - pt[i][j]
                pt[i][j] = p
            for j in range(order + 1, last):
                pt[i][j] = pt[i][j] + move * (1.0 - _smooth((j - order) / (last - order)))
        cand = restore(_build(pt, tb), side)
        face = cand.toShape().Faces[0]
        if not face.isValid():
            raise MatchError(f"the matched face is invalid with {ncol} poles along the seam")
        strip = kept_strip(reference, cand, side) if strip_judge and not chain else None
        report = judge_chain(cand, face, chain, side) if chain else judge(face, reference, strip)
        rounds.append({"poles_along_seam": ncol, "lock_conflict_mm": conflict,
                       "max_gap_mm": report["max_gap_mm"], "max_angle_deg": report["max_angle_deg"],
                       "g2_ratio_to_allowed": report["g2_ratio_to_allowed"]})
        if met(report, required):
            break
        for a, b in list(zip(uk, uk[1:])):
            tb.insertUKnot(0.5 * (a + b), 1, 1e-9)
    return cand, rounds, report, strip


def match(target_face, reference, side="auto", continuity="G2", locks=(), max_deformation=None,
          curvature_scale=1.0, labels=None):
    """Match the target face to the reference. Returns (face, report) or raises MatchError.

    `reference` is a face, or a list of faces that follow each other along the seam (a chain,
    SF-8; `labels` name them in messages). `curvature_scale` (G2 only) sets the seam curvature
    to that multiple of the reference's; the seam is then required to be G1, and the report
    measures the curvature ratio actually reached.
    """
    order = order_of(continuity)
    refs = list(reference) if isinstance(reference, (list, tuple)) else [reference]
    labels = list(labels) if labels else [f"reference {i + 1}" for i in range(len(refs))]
    if any(target_face.isSame(r) for r in refs):
        raise MatchError("the target and the reference are the same face")
    required = order if curvature_scale == 1.0 else min(order, 1)
    s = surface_of(target_face, "the target")
    chained = len(refs) > 1
    if chained:
        _, Part = _foamcad()
        reference = Part.Compound(refs)
    else:
        reference = refs[0]
    side, gaps = pick_side(s, reference, side)
    bad = [k for k in locks if k not in adjacent(side)]
    if bad:
        raise MatchError(f"locks {bad} do not meet the seam side {side}; lock {' or '.join(adjacent(side))} "
                         f"(the far side never moves)")
    interior = is_interior(s, side, reference)
    plan = chain_plan(s, side, refs, labels, interior) if chained else None
    if chained:
        before = judge_chain(s, s.toShape().Faces[0], plan, side)
    else:
        before = judge(s.toShape().Faces[0], reference,
                       kept_strip(reference, s, side) if interior else None)
    cand, rounds, after, _ = fit(s, side, plan or reference, order, locks, interior, curvature_scale)
    conflict = rounds[-1]["lock_conflict_mm"]
    if not met(after, required):
        key = next(k for k in ("g0", "g1", "g2")[:required + 1] if after[k] != "pass")
        worst = after["worst"][key]
        where = f" worst {worst['value']:.4g} at {worst['point']}" if worst else ""
        lock = (f"; the locked sides would have to move {conflict:.4g} mm, so the locks conflict with "
                f"{continuity} there" if conflict > 0.01 else "")
        why = f" ({'; '.join(after['inconclusive_reasons'])})" if after["inconclusive_reasons"] else ""
        raise MatchError(f"{continuity} not reached after {len(rounds)} round(s) "
                         f"({rounds[-1]['poles_along_seam']} poles along the seam): {key} "
                         f"{after[key]},{where}{lock}{why}")
    moved = displacement(s, cand)
    if max_deformation is not None and moved > max_deformation:
        raise MatchError(f"the match moves the surface {moved:.4g} mm, above max_deformation "
                         f"{max_deformation:.4g} mm")
    far = {"u0": "u1", "u1": "u0", "v0": "v1", "v1": "v0"}[side]
    face = cand.toShape().Faces[0]
    extra = {}
    if chained:
        extra["chain"] = [{"reference": r["reference"], "after": r["after"]} for r in after.pop("runs")]
        before.pop("runs", None)
    if order == 2:
        extra["curvature_scale"] = curvature_scale
        extra["curvature_ratio"] = curvature_ratio(cand, side, plan.faces if plan else refs)
    return face, {
        **extra,
        "method": "geometric_pole_row_fit", "continuity": continuity, "side": side,
        "interior_seam": interior, "locks": list(locks), "side_gaps_mm": gaps,
        "before": before, "after": after, "rounds": rounds,
        "lock_conflict_mm": conflict, "max_deformation_mm": moved,
        "side_shift_mm": {k: displacement(s, cand, k) for k in adjacent(side)},
        "far_side_shift_mm": displacement(s, cand, far),
        "evidence": "SM-30 sampled seam check; not a formal proof"}


class SurfaceMatchFeature:
    """FeaturePython: the target face matched to the reference; the target is untouched."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, target, reference, side, continuity, locks, max_deformation, chain=(), curvature_scale=1.0):
        group = "Match"
        obj.addProperty("App::PropertyLinkSub", "Target", group, "Face whose pole rows are re-fitted")
        obj.addProperty("App::PropertyLinkSub", "Reference", group, "Face the seam must match")
        obj.addProperty("App::PropertyEnumeration", "Side", group, "Target boundary on the seam")
        obj.addProperty("App::PropertyEnumeration", "Continuity", group, "G0, G1 or G2 on the seam")
        obj.addProperty("App::PropertyStringList", "Locks", group, "Target sides kept (pole columns fixed)")
        obj.addProperty("App::PropertyLength", "MaxDeformation", group, "Largest allowed movement (0: no limit)")
        obj.addProperty("App::PropertyLinkSubList", "ChainMore", group, "Further reference faces of a chain (SF-8)")
        obj.addProperty("App::PropertyFloat", "CurvatureScale", group, "Seam curvature as a multiple of the reference's (G2)")
        obj.addProperty("App::PropertyString", "Achieved", group, "Measured seam class (read-only)")
        obj.addProperty("App::PropertyFloat", "Deformation", group, "Largest movement in mm (read-only)")
        obj.addProperty("App::PropertyFloat", "LockConflict", group, "Lock conflict in mm (read-only)")
        obj.Side, obj.Continuity = list(SIDES), list(CONTINUITIES)
        obj.Target, obj.Reference = target, reference
        obj.Side, obj.Continuity, obj.Locks = side, continuity, list(locks)
        obj.MaxDeformation = max_deformation or 0.0
        obj.ChainMore = list(chain)
        obj.CurvatureScale = curvature_scale
        for prop in ("Achieved", "Deformation", "LockConflict"):
            obj.setEditorMode(prop, 1)
        SurfaceMatchFeature(obj)

    @staticmethod
    def faces(obj):
        (to, (ts,)), (ro, (rs,)) = obj.Target, obj.Reference
        return to.Shape.getElement(ts), ro.Shape.getElement(rs)

    @staticmethod
    def references(obj):
        """The reference faces and their names: the first, then the chain's further faces."""
        pairs = [obj.Reference] + (list(obj.ChainMore) if "ChainMore" in obj.PropertiesList else [])
        faces = [o.Shape.getElement(subs[0]) for o, subs in pairs]
        return faces, [f"{o.Name}.{subs[0]}" for o, subs in pairs]

    @followed("Target", "Reference", "ChainMore")
    def execute(self, obj):
        target = self.faces(obj)[0]
        reference, labels = self.references(obj)
        limit = float(obj.MaxDeformation) or None
        scale = float(obj.CurvatureScale) if "CurvatureScale" in obj.PropertiesList else 1.0
        face, report = match(target, reference if len(reference) > 1 else reference[0], obj.Side,
                             obj.Continuity, tuple(obj.Locks), limit, scale, labels)
        obj.Shape = face
        obj.Achieved = report["after"]["achieved"]
        obj.Deformation = report["max_deformation_mm"]
        obj.LockConflict = report["lock_conflict_mm"]

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        remember(obj)

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


# ------------------------------------------------------------------ handler


def _face_ref(ctx, key, ref=None):
    params = ctx.command.params
    if ref is None and key not in params:
        raise GeometryError(f"{OP}: {key} is required ('Obj.FaceN')")
    ref = str(params[key] if ref is None else ref)
    name, _, sub = ref.partition(".")
    obj = _object(ctx, name)
    faces = obj.Shape.Faces
    if not sub:
        if len(faces) != 1:
            raise GeometryError(f"{OP}: {key} {ref} has {len(faces)} faces; give 'Obj.FaceN'")
        sub = "Face1"
    if not sub.startswith("Face") or not sub[4:].isdigit() or not 1 <= int(sub[4:]) <= len(faces):
        raise GeometryError(f"{OP}: {key} {ref} is not a face of {name} ({len(faces)} faces); "
                            f"give 'Obj.FaceN'")
    return (obj, sub), faces[int(sub[4:]) - 1]


def options(params) -> dict:
    """Validate side, continuity, locks and max_deformation (no FoamCAD needed)."""
    continuity = str(params.get("continuity", "G2")).upper()
    if continuity not in CONTINUITIES:
        raise GeometryError(f"{OP}: continuity must be G0, G1 or G2; got {params.get('continuity')!r}")
    side = str(params.get("side", "auto"))
    if side not in SIDES + AUTO_SIDE:
        raise GeometryError(f"{OP}: side must be u0, u1, v0, v1 or \"auto\"; got {params.get('side')!r}")
    locks = params.get("locks", [])
    if isinstance(locks, str) or not isinstance(locks, (list, tuple)) or not all(k in SIDES for k in locks):
        raise GeometryError(f"{OP}: locks must be a list of sides (u0, u1, v0, v1); got {locks!r}")
    if len(set(locks)) != len(locks):
        raise GeometryError(f"{OP}: locks lists a side twice: {list(locks)}")
    limit = None
    if "max_deformation" in params:
        try:
            limit = to_mm(params["max_deformation"])
        except UnitError as exc:
            raise GeometryError(f"{OP}: max_deformation: {exc}") from None
        if limit <= 0:
            raise GeometryError(f"{OP}: max_deformation must be positive; got {limit} mm")
    scale = curvature_scale_of(params, continuity)
    return {"continuity": continuity, "side": side, "locks": tuple(locks), "max_deformation": limit,
            "curvature_scale": scale}


def curvature_scale_of(params, continuity) -> float:
    """The seam curvature as a multiple of the reference's (SF-8): 0 to 2, G2 only unless it is 1."""
    if "curvature_scale" not in params:
        return 1.0
    raw = params["curvature_scale"]
    try:
        value = float(raw) if isinstance(raw, (int, float, str)) and not isinstance(raw, bool)             else to_scalar(raw, bare_ok=True)
    except (ValueError, TypeError, UnitError):
        raise GeometryError(f"{OP}: curvature_scale must be a number; got {raw!r}") from None
    if not 0.0 <= value <= SCALE_MAX:
        raise GeometryError(f"{OP}: curvature_scale must be from 0 to {SCALE_MAX:g}; got {value:g}")
    if value != 1.0 and continuity != "G2":
        raise GeometryError(f"{OP}: curvature_scale {value:g} needs continuity G2 (the seam curvature is "
                            f"only fitted at G2); got {continuity}")
    return value


def reference_keys(params) -> list:
    """The reference face names, one or a chain ('Obj.FaceN' each); a chain names no face twice."""
    raw = params.get("reference")
    keys = [raw] if isinstance(raw, str) else list(raw) if isinstance(raw, (list, tuple)) else None
    if keys is None:
        raise GeometryError(f"{OP}: reference is required ('Obj.FaceN' or a list of them)")
    if not keys:
        raise GeometryError(f"{OP}: reference needs at least one face")
    if not all(isinstance(k, str) for k in keys):
        raise GeometryError(f"{OP}: every reference must be a face name 'Obj.FaceN'; got {keys!r}")
    if len(set(keys)) != len(keys):
        raise GeometryError(f"{OP}: the reference chain names a face twice: {keys}")
    return keys


def runs_of(owners, count=None, labels=None) -> list:
    """Contiguous runs (reference index, first sample, end sample) of per-sample reference owners.

    A reference that owns no sample, or one met in two places along the seam, is not a chain
    along that seam."""
    runs = []
    for i, owner in enumerate(owners):
        if runs and runs[-1][0] == owner:
            runs[-1] = (owner, runs[-1][1], i + 1)
        else:
            runs.append((owner, i, i + 1))
    seen = [r[0] for r in runs]
    if len(set(seen)) != len(seen):
        twice = next(k for k in seen if seen.count(k) > 1)
        twice = labels[twice] if labels else twice
        raise MatchError(f"reference {twice} meets the seam twice; the chain's faces must follow each "
                         f"other along it")
    for k in range(count if count is not None else 0):
        if k not in seen:
            raise MatchError(f"reference {labels[k] if labels else k} does not run along the seam")
    return runs


def surface_match(ctx: HandlerContext) -> None:
    """CAD.SURFACE.MATCH (SM-27): re-fit a face's seam rows to meet a reference at G0/G1/G2."""
    params = ctx.command.params
    opts = options(params)
    target_link, target = _face_ref(ctx, "target")
    keys = reference_keys(params)
    found = [_face_ref(ctx, "reference", k) for k in keys]
    reference_link = found[0][0]
    if any(target_link[0] is link[0] and target_link[1] == link[1] for link, _ in found):
        raise GeometryError(f"{OP}: target and reference are the same face")
    faces = [face for _, face in found]
    labels = [f"{link[0].Name}.{link[1]}" for link, _ in found]
    try:
        matched, report = match(target, faces if len(faces) > 1 else faces[0], opts["side"], opts["continuity"],
                          opts["locks"], opts["max_deformation"], opts["curvature_scale"], labels)
    except MatchError as exc:
        raise GeometryError(f"{OP}: {exc}") from None
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "Match"))
    SurfaceMatchFeature.setup(obj, target_link, reference_link, report["side"], opts["continuity"],
                              opts["locks"], opts["max_deformation"], [(l[0], [l[1]]) for l, _ in found[1:]],
                              opts["curvature_scale"])
    if getattr(obj, "ViewObject", None) is not None:
        obj.ViewObject.Proxy = 0
    if len(target_link[0].Shape.Faces) == 1:  # BUG-2237: the App property, so a scheduled (headless worker) run hides it too
        target_link[0].Visibility = False
    _recompute(ctx, obj)
    _record(ctx, obj)
    report.update({"feature": obj.Name, "target": f"{target_link[0].Name}.{target_link[1]}",
                   "reference": ", ".join(labels)})
    try:  # D5 (R2-C2): the seam's curvature comb for the live readout; a display, never a reason to refuse
        from .seam_graphic import seam_comb  # noqa: PLC0415

        report["seam_comb"] = seam_comb(matched, faces)
    except Exception as exc:  # noqa: BLE001
        report["seam_comb"] = None
        report["seam_comb_note"] = f"{type(exc).__name__}: {exc}"
    ctx.artifacts.append(OperationArtifact(kind="match_report", payload=report))


MATCH_HANDLERS = {OP: surface_match}
