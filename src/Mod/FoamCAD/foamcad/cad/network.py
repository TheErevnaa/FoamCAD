# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-21: a surface through a network of curves (``CAD.SURFACE.NETWORK``).

Two constructions, chosen by the keys sent (never both):

- ``boundaries``: 2-4 edges -> stock ``Surface::GeomFillSurface`` with
  ``fill_type`` stretch (default, as upstream), coons or curved. OCCT's
  Coons blend needs boundaries with 4 or more poles and otherwise fails as
  "Curves are disjoint" (BUG-136), so for coons a boundary with fewer poles
  is replaced by an exact cubic copy (``CubicCopy``) first.
- ``profiles`` + ``guides``: a Gordon surface through every curve, built
  here (spike SM-21a: no upstream or OCCT Gordon exists, and an in-house one
  needs no licence review). ``S = S_P + S_G - T``: S_P skins the profiles,
  S_G skins the guides, T interpolates their intersection grid. Each curve is
  first rebuilt so that it meets the k-th crossing curve at a common
  parameter, through ``samples`` points per span, so all profiles (and all
  guides) share one knot vector and the three surfaces can be summed.

Profiles and guides may be given in any order and direction: they are sorted
along each other and reversed as needed: the surface's u runs along the first
profile sent and v along the guide that meets its start, and the report lists
the curves in that order, ``reversed`` relative to those two. Every profile must cross every guide
(within ``tolerance``), each crossing curve once, and the outer guides must
pass through the profile ends (and the outer profiles through the guide
ends). Closed curves are refused.

The rebuild is an interpolation, so the surface follows the inputs only as
closely as ``samples`` allows; the report states the sampled distance from
every input curve to the result, and a distance above ``tolerance`` is a
warning.

The pure helpers at the top have no core dependency and are unit-tested.
"""

from __future__ import annotations

from ..facade.envelope import OperationArtifact
from .face_links import followed, remember
from .handlers import GeometryError, HandlerContext, _doc, _object, _recompute, _record
from .units import to_mm

OP = "CAD.SURFACE.NETWORK"
FILL_TYPES = {"stretch": "Stretched", "coons": "Coons", "curved": "Curved"}
#: fill_type values: the GeomFill styles, and "constrained" (BUG-1064): GeomFill_ConstrainedFilling with a G0/G1 condition per edge.
FILL_KINDS = tuple(FILL_TYPES) + ("constrained",)
DEFAULT_SAMPLES = 8
DEFAULT_TOLERANCE_MM = 0.01
#: A tangent guide whose sampled normal is further than this from its face is reported (plan 12.1 G1 bound).
G1_LIMIT_DEG = 0.5
#: Points per curve for the report's distance-to-surface check.
REPORT_SAMPLES = 129  # BUG-1841: 33 missed a 0.05 mm excursion between points
REFINE_SAMPLES = (12, 16, 24, 32, 48, 64)
_KNOT_TOL = 1e-9


class NetworkError(ValueError):
    """The network cannot make a Gordon surface; the message says why."""


# ------------------------------------------------------------------ pure math


def order(row) -> list:
    """Indices of *row* sorted by value."""
    return sorted(range(len(row)), key=lambda k: row[k])


def orient(params, sequence, names):
    """Make each curve's crossing parameters increase along *sequence*.

    params[c][x]: normalized (0..1) parameter on curve c where it meets
    crossing curve x. Returns (reversed flags, params with reversed curves
    mapped to 1 - t). A curve whose crossings are not monotone is refused.
    """
    flags, out = [], []
    for c, row in enumerate(params):
        seq = [row[x] for x in sequence]
        up = all(b > a for a, b in zip(seq, seq[1:]))
        down = all(b < a for a, b in zip(seq, seq[1:]))
        if not (up or down):
            raise NetworkError(
                f"{names[c]} meets the crossing curves out of order; each curve must "
                f"cross every curve of the other family once, in sequence"
            )
        flags.append(down)
        out.append([1.0 - t for t in row] if down else list(row))
    return flags, out


def common(params, sequence) -> list:
    """Mean crossing parameter per crossing curve, pinned to 0 and 1 at the ends."""
    values = [sum(row[x] for row in params) / len(params) for x in sequence]
    values[0], values[-1] = 0.0, 1.0
    for a, b in zip(values, values[1:]):
        if not b > a:
            raise NetworkError("two crossing curves meet the network at the same place")
    return values


def piecewise(target, own, s):
    """Map common parameter *s* to the curve's own parameter: linear per span."""
    for k in range(len(target) - 1):
        if s <= target[k + 1] or k == len(target) - 2:
            a, b = target[k], target[k + 1]
            f = (s - a) / (b - a)
            return own[k] + f * (own[k + 1] - own[k])
    return own[-1]


def smooth_map(target, own, s):
    """Map common parameter *s* to the curve's own parameter: monotone C1 cubic
    Hermite (Fritsch-Butland slopes) through every (target, own) crossing pair.
    The linear map's slope jumps at each crossing re-time the curve there, and
    the re-interpolation turns that into a curvature ripple (BUG-174)."""
    d = [(own[k + 1] - own[k]) / (target[k + 1] - target[k]) for k in range(len(target) - 1)]
    m = [d[0]]
    for k in range(1, len(d)):
        if d[k - 1] * d[k] <= 0:
            m.append(0.0)
        else:
            h0, h1 = target[k] - target[k - 1], target[k + 1] - target[k]
            m.append(3 * (h0 + h1) / ((2 * h1 + h0) / d[k - 1] + (h1 + 2 * h0) / d[k]))
    m.append(d[-1])
    for k in range(len(target) - 1):
        if s <= target[k + 1] or k == len(target) - 2:
            h = target[k + 1] - target[k]
            x = (s - target[k]) / h
            return ((2 * x ** 3 - 3 * x ** 2 + 1) * own[k] + (x ** 3 - 2 * x ** 2 + x) * h * m[k]
                    + (3 * x ** 2 - 2 * x ** 3) * own[k + 1] + (x ** 3 - x ** 2) * h * m[k + 1])
    return own[-1]


def sample_params(target, per_span):
    """*per_span* evenly spaced parameters in every span, ending on 1.0."""
    out = []
    for a, b in zip(target, target[1:]):
        out.extend(a + (b - a) * i / per_span for i in range(per_span))
    out.append(target[-1])
    return out


def union_knots(pairs):
    """Union of several (knots, mults): every distinct knot with its largest multiplicity."""
    merged = []
    for knots, mults in pairs:
        for k, m in zip(knots, mults):
            for item in merged:
                if abs(item[0] - k) <= _KNOT_TOL:
                    item[1] = max(item[1], m)
                    break
            else:
                merged.append([k, m])
    merged.sort()
    return [k for k, _ in merged], [m for _, m in merged]


# ------------------------------------------------------------------ kernel


def _normalized(edge, point):
    """Normalized (0..1) parameter of the point on the bounded *edge* nearest *point* (BUG-213).

    ``Curve.parameter`` projects onto the unbounded curve: a periodic curve answers in its own
    period, not the edge's range, and a point just past an end, where the curve has no foot,
    gets another extremum (the far side of an arc). So the answer is shifted into the edge's
    range and kept only if it is nearer than both edge ends."""
    curve = edge.Curve
    first, last = edge.FirstParameter, edge.LastParameter
    t = curve.parameter(point)
    if curve.isPeriodic():
        t = first + (t - first) % curve.period()
    t = min((min(max(t, first), last), first, last),
            key=lambda c: edge.valueAt(c).distanceToPoint(point))
    return (t - first) / (last - first)


def _at(edge, t_norm, flipped):
    t = 1.0 - t_norm if flipped else t_norm
    return edge.valueAt(edge.FirstParameter + (edge.LastParameter - edge.FirstParameter) * t)


def _crossings(profiles, guides, tolerance):
    """Intersection points X[i][j] and both curves' normalized parameters there."""
    points, tp, tg, gaps = [], [], [[None] * len(profiles) for _ in guides], []
    for i, (pname, p) in enumerate(profiles):
        row, prow = [], []
        for j, (gname, g) in enumerate(guides):
            dist, pairs, _ = p.distToShape(g)
            if dist > tolerance:
                raise NetworkError(
                    f"profile {pname} misses guide {gname} by {dist:.4g} mm (tolerance "
                    f"{tolerance:g} mm); every profile must cross every guide"
                )
            a, b = pairs[0]
            x = (a + b) * 0.5
            gaps.append(dist)
            row.append(x)
            prow.append(_normalized(p, x))
            tg[j][i] = _normalized(g, x)
        points.append(row)
        tp.append(prow)
    return points, tp, tg, max(gaps)


def _rebuild(edge, own, target, per_span, flipped):
    """The curve re-interpolated so its k-th crossing sits at target[k]."""
    import Part  # noqa: PLC0415

    params = sample_params(target, per_span)
    points = [_at(edge, smooth_map(target, own, s), flipped) for s in params]
    curve = Part.BSplineCurve()
    curve.interpolate(Points=points, Parameters=params)
    worst = 0.0
    for a, b in zip(params, params[1:]):
        mid = curve.value((a + b) * 0.5)
        worst = max(worst, edge.distToShape(Part.Vertex(mid))[0])
    return curve, worst


def _check_ends(curves, points_first, points_last, tolerance, family, other):
    for (name, edge, flipped), first, last in zip(curves, points_first, points_last):
        start, end = _at(edge, 0.0, flipped), _at(edge, 1.0, flipped)
        for label, tip, cross in (("start", start, first), ("end", end, last)):
            gap = tip.distanceToPoint(cross)
            if gap > tolerance:
                raise NetworkError(
                    f"{family} {name} runs {gap:.4g} mm past the outer {other} at its {label}; "
                    f"trim the curves to the network (the outer {other}s must pass through "
                    f"the {family} ends)"
                )


def _skin(curves, params, start=None, end=None):
    """B-spline surface whose u-curves at v = params[i] are curves[i] (all compatible).

    *start*/*end* (BUG-1050) give the v-derivative of every pole column at the first/last curve, so the
    surface leaves (arrives at) that curve with the imposed cross derivative."""
    import Part  # noqa: PLC0415

    poles = [c.getPoles() for c in curves]
    columns = []
    for k in range(len(poles[0])):
        col = Part.BSplineCurve()
        points = [row[k] for row in poles]
        if start is None and end is None:
            col.interpolate(Points=points, Parameters=params)
        else:
            from FoamApp import Vector  # noqa: PLC0415

            tangents, flags = [Vector()] * len(points), [False] * len(points)
            if start is not None:
                tangents[0], flags[0] = start[k], True
            if end is not None:
                tangents[-1], flags[-1] = end[k], True
            col.interpolate(Points=points, Parameters=params, Tangents=tangents,
                            TangentFlags=flags, Scale=False)
        columns.append(col)
    first, col = curves[0], columns[0]
    surface = Part.BSplineSurface()
    surface.buildFromPolesMultsKnots(
        poles=[c.getPoles() for c in columns],
        umults=first.getMultiplicities(), vmults=col.getMultiplicities(),
        uknots=first.getKnots(), vknots=col.getKnots(),
        uperiodic=False, vperiodic=False, udegree=first.Degree, vdegree=col.Degree)
    return surface


def _swap(surface):
    out = surface.copy()
    out.exchangeUV()
    return out


def _unify(surfaces):
    """Raise to common degrees and knot vectors so the pole grids line up."""
    ud = max(s.UDegree for s in surfaces)
    vd = max(s.VDegree for s in surfaces)
    for s in surfaces:
        s.increaseDegree(ud, vd)
    uk, um = union_knots([(s.getUKnots(), s.getUMultiplicities()) for s in surfaces])
    vk, vm = union_knots([(s.getVKnots(), s.getVMultiplicities()) for s in surfaces])
    for s in surfaces:
        s.insertUKnots(uk, um, _KNOT_TOL, False)
        s.insertVKnots(vk, vm, _KNOT_TOL, False)
    return uk, um, vk, vm, ud, vd


def worst_fit(report):
    """Largest curve-to-surface distance (mm) in a gordon report."""
    return max([i["max_distance_mm"] for i in report["profiles"] + report["guides"]] or [0.0])


#: Largest tangent-weight (multiple of the guide spacing) accepted for a guide tangency.
MAX_TANGENT_WEIGHT = 10.0


def tangent_ends(specs, guide_names):
    """BUG-1050: map guide tangency requests onto the two outer guides.

    *specs* are dicts ``{"guide": name, "face": ..., "weight": w}``; *guide_names* lists the guides
    in surface order (the first lies at u = 0, the last at u = 1). Returns ``{"start": spec, "end": spec}``
    for the ends asked for. Only an outer guide can be tangent to a face: an interior guide is crossed
    by the surface, and a derivative there would move the neighbouring guides it interpolates."""
    out = {}
    for spec in specs or ():
        name = spec.get("guide")
        if name not in guide_names:
            raise NetworkError(f"guide_tangents: {name!r} is not one of the guides ({', '.join(guide_names)})")
        weight = spec.get("weight", 1.0)
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not 0.0 < weight <= MAX_TANGENT_WEIGHT:
            raise NetworkError(f"guide_tangents: weight for {name} must be in (0, {MAX_TANGENT_WEIGHT:g}]; got {weight!r}")
        if spec.get("face") is None:
            raise NetworkError(f"guide_tangents: {name} needs a face to be tangent to")
        index = guide_names.index(name)
        if index == 0:
            end = "start"
        elif index == len(guide_names) - 1:
            end = "end"
        else:
            raise NetworkError(
                f"guide_tangents: {name} is an interior guide (position {index + 1} of {len(guide_names)}); "
                f"only the two outer guides can be tangent to a face"
            )
        if end in out:
            raise NetworkError(f"guide_tangents: {name} is given twice")
        out[end] = spec
    return out


#: Wall-clock budget (seconds) of the refine ladder; the rung in progress finishes, no further rung starts.
REFINE_BUDGET_S = 120.0
#: A rung that improves the worst distance by less than this fraction ends the ladder (more samples will not help).
REFINE_PLATEAU = 0.05


#: Share of the headroom (tolerance - fit) that knot removal may spend, per attempt (BUG-2110).
REDUCE_SHARE = 0.25


def reduce_poles(surface, report, profiles, guides, tolerance, worst):
    """Remove the knots a refined fit (BUG-1841) does not need, so downstream features (Thicken, Trim, Sew) see a
    light surface instead of 50 x 100 poles. Knot removal is bounded by REDUCE_SHARE of the headroom between the
    fit and *tolerance*, and the result is re-measured against every curve; it is kept only if the worst
    distance is still within *tolerance*. Returns (surface, worst) and updates the report's distances and poles."""
    import Part  # noqa: PLC0415

    headroom = tolerance - worst
    if headroom <= 0:
        return surface, worst
    before = (surface.NbUPoles, surface.NbVPoles)
    for share in (REDUCE_SHARE, REDUCE_SHARE / 4):
        tol = headroom * share
        reduced = surface.copy()
        for removal, count, mults in (("removeUKnot", "NbUKnots", "getUMultiplicities"),
                                      ("removeVKnot", "NbVKnots", "getVMultiplicities")):
            progress = True
            while progress:
                progress = False
                for index in range(getattr(reduced, count) - 1, 1, -1):
                    if getattr(reduced, removal)(index, 0, tol):
                        progress = True
                        break
        face = reduced.toShape()
        measured = {}
        for name, edge in profiles + guides:
            first, last = edge.FirstParameter, edge.LastParameter
            measured[name] = max(face.distToShape(Part.Vertex(edge.valueAt(
                first + (last - first) * k / (REPORT_SAMPLES - 1))))[0] for k in range(REPORT_SAMPLES))
        new_worst = max(measured.values() or [0.0])
        if new_worst <= tolerance:
            for item in report["profiles"] + report["guides"]:
                item["max_distance_mm"] = measured[item["curve"]]
            report["u_poles"], report["v_poles"] = reduced.NbUPoles, reduced.NbVPoles
            report["poles_before_reduction"] = list(before)
            return reduced, new_worst
    return surface, worst


def gordon_refined(profiles, guides, per_span, tolerance, allowed=None, budget_s=None, tangents=None):
    """`gordon` that raises the samples per span (BUG-1841) until every curve lies within *tolerance* of
    the surface. The ladder is bounded three ways: it ends at 64 samples, after *budget_s* seconds
    (default REFINE_BUDGET_S), and when the rungs so far show the tolerance cannot be reached (an improvement under
    REFINE_PLATEAU, or an error trend that stays above the tolerance at 64 samples). If the tolerance is still missed the result is
    kept when its worst distance is within *allowed* (the fit the feature was created with), otherwise
    NetworkError names the best fit and every samples value tried. The report carries `samples_tried`."""
    import math  # noqa: PLC0415
    import time  # noqa: PLC0415

    budget = REFINE_BUDGET_S if budget_s is None else float(budget_s)
    started = time.monotonic()
    ladder = [per_span] + [n for n in REFINE_SAMPLES if n > per_span]
    best, tried, stop = None, [], ""
    for n in ladder:
        surface, report = gordon(profiles, guides, n, tolerance, tangents)
        worst = worst_fit(report)
        tried.append((n, worst))
        if best is None or worst < best[0]:
            best = (worst, surface, report)
        if worst <= tolerance:
            break
        if len(tried) > 1:
            (n0, w0), (n1, w1) = tried[-2], tried[-1]
            if w0 - w1 < REFINE_PLATEAU * w0:
                stop = "no further improvement"
                break
            # the error falls like samples**-p; if the trend cannot reach the tolerance by the last rung, stop now
            p = math.log(w0 / w1) / math.log(n1 / n0) if w1 > 0 else 99.0
            if w1 * (n1 / REFINE_SAMPLES[-1]) ** p > tolerance:
                stop = f"the fit trend (error falls as samples^-{p:.2g}) cannot reach the tolerance by {REFINE_SAMPLES[-1]} samples"
                break
        if time.monotonic() - started > budget:
            stop = f"the {budget:g} s budget ran out"
            break
    worst, surface, report = best
    if worst <= tolerance and report["samples_per_span"] > per_span and not tangents:  # knot removal would loosen the tangency
        surface, worst = reduce_poles(surface, report, profiles, guides, tolerance, worst)
    report["samples_requested"] = per_span
    report["samples_tried"] = [{"samples": n, "worst_mm": w} for n, w in tried]
    if worst > max(tolerance, allowed if allowed is not None else 0.0):
        trail = ", ".join(f"{n}: {w:.4g} mm" for n, w in tried)
        raise NetworkError(
            f"after the edit a curve is {worst:.4g} mm off the surface at best "
            f"({report['samples_per_span']} samples per span; tried {trail}"
            f"{'; stopped: ' + stop if stop else ''}; tolerance {tolerance:g} mm); "
            f"loosen the tolerance or move the curves less")
    return surface, report


def _cross_vector(curve, face, t, m, size, sign):
    """Cross derivative m * (direction in *face*'s tangent plane, normal to *curve*, off the face)."""
    from .loft_conditions import _off_face  # noqa: PLC0415

    return _off_face(face, curve.value(t), curve.tangent(t)[0], size) * (m * sign)


def _cross_poles(curve, params, face, m, size, sign):
    """Per-pole cross derivatives of the guide *curve* (rebuilt by interpolating at *params*)."""
    import Part  # noqa: PLC0415

    pts = [curve.value(t) + _cross_vector(curve, face, t, m, size, sign) for t in params]
    field = Part.BSplineCurve()
    field.interpolate(Points=pts, Parameters=params)
    if field.NbPoles != curve.NbPoles or field.getKnots() != curve.getKnots():
        raise NetworkError("internal: the tangent field does not share the guide's knots")
    return [a - b for a, b in zip(field.getPoles(), curve.getPoles())]


def _tangent_report(surface, face, name, u_end, stations=65):
    """Sampled G1 quality of the surface along the iso-u curve at *u_end* against *face*."""
    import Part  # noqa: PLC0415

    v0, v1 = surface.bounds()[2:]
    worst_angle = worst_gap = 0.0
    for i in range(stations):
        v = v0 + (v1 - v0) * i / (stations - 1)
        p = surface.value(u_end, v)
        fu, fv = face.Surface.parameter(p)
        a = surface.normal(u_end, v).getAngle(face.Surface.normal(fu, fv)) * 57.29577951308232
        worst_angle = max(worst_angle, min(a, 180.0 - a))
        worst_gap = max(worst_gap, face.distToShape(Part.Vertex(p))[0])
    return {"guide": name, "max_normal_angle_deg": worst_angle, "max_gap_mm": worst_gap}


def gordon(profiles, guides, per_span=DEFAULT_SAMPLES, tolerance=DEFAULT_TOLERANCE_MM, tangents=None):
    """Gordon surface through (name, edge) profiles and guides -> (surface, report).

    *tangents* (BUG-1050): dicts ``{"guide": name, "face": Part face, "weight": w}`` that make the surface
    leave an outer guide tangent to the face. The guide skin gets that cross derivative as a Hermite end
    condition and the intersection grid T the same value at each crossing, so S = S_P + S_G - T keeps every
    profile and guide, and the cross derivative along the guide is the imposed one wherever the profiles
    themselves lie in the face's tangent plane; the report lists the sampled normal angle."""
    import Part  # noqa: PLC0415

    if len(profiles) < 2 or len(guides) < 2:
        raise NetworkError("a curve network needs at least 2 profiles and 2 guides")
    for name, edge in profiles + guides:
        if edge.isClosed():
            raise NetworkError(f"{name} is closed; closed curves are not supported")
    X, tp, tg, worst_gap = _crossings(profiles, guides, tolerance)

    # Guides sorted along the first profile, profiles along the first guide.
    g_seq = order(tp[0])
    p_seq = order(tg[g_seq[0]])
    pflip, tp = orient(tp, g_seq, [n for n, _ in profiles])
    gflip, tg = orient(tg, p_seq, [n for n, _ in guides])
    u = common(tp, g_seq)
    v = common(tg, p_seq)

    P = [(profiles[i][0], profiles[i][1], pflip[i]) for i in p_seq]
    G = [(guides[j][0], guides[j][1], gflip[j]) for j in g_seq]
    _check_ends(P, [X[i][g_seq[0]] for i in p_seq], [X[i][g_seq[-1]] for i in p_seq],
                tolerance, "profile", "guide")
    _check_ends(G, [X[p_seq[0]][j] for j in g_seq], [X[p_seq[-1]][j] for j in g_seq],
                tolerance, "guide", "profile")

    rebuilt_p, dev_p = zip(*[_rebuild(e, [tp[i][j] for j in g_seq], u, per_span, f)
                             for i, (_, e, f) in zip(p_seq, P)])
    rebuilt_g, dev_g = zip(*[_rebuild(e, [tg[j][i] for i in p_seq], v, per_span, f)
                             for j, (_, e, f) in zip(g_seq, G)])

    ends = tangent_ends(tangents, [n for n, _, _ in G])
    cross = {}
    if ends:
        mids = [c.value(0.5 * (c.FirstParameter + c.LastParameter)) for c in rebuilt_g]
        size = sum(a.distanceToPoint(b) for a, b in zip(mids, mids[1:]))
        gparams = sample_params(v, per_span)
        for end, spec in ends.items():
            curve = rebuilt_g[0 if end == "start" else -1]
            m = float(spec.get("weight", 1.0)) * size
            sign = 1.0 if end == "start" else -1.0
            cross[end] = {
                "spec": spec, "m": m, "sign": sign, "size": size, "curve": curve,
                "poles": _cross_poles(curve, gparams, spec["face"], m, size, sign),
            }
    s_p = _skin(list(rebuilt_p), v)                  # u: profiles, v: across profiles
    s_g = _swap(_skin(list(rebuilt_g), u,           # skinned with v first, then swapped
                      start=cross["start"]["poles"] if "start" in cross else None,
                      end=cross["end"]["poles"] if "end" in cross else None))
    rows = []
    for k, i in enumerate(p_seq):
        row = Part.BSplineCurve()
        points = [X[i][j] for j in g_seq]
        if cross:
            from FoamApp import Vector  # noqa: PLC0415

            tans, flags = [Vector()] * len(points), [False] * len(points)
            for end, slot in (("start", 0), ("end", -1)):
                if end in cross:
                    c = cross[end]
                    tans[slot] = _cross_vector(c["curve"], c["spec"]["face"], v[k], c["m"], c["size"], c["sign"])
                    flags[slot] = True
            row.interpolate(Points=points, Parameters=u, Tangents=tans, TangentFlags=flags, Scale=False)
        else:
            row.interpolate(Points=points, Parameters=u)
        rows.append(row)
    t = _skin(rows, v)
    uk, um, vk, vm, ud, vd = _unify([s_p, s_g, t])
    a, b, c = s_p.getPoles(), s_g.getPoles(), t.getPoles()
    if not (len(a) == len(b) == len(c) and len(a[0]) == len(b[0]) == len(c[0])):
        raise NetworkError("internal: the three Gordon surfaces did not unify")
    poles = [[a[r][k] + b[r][k] - c[r][k] for k in range(len(a[0]))] for r in range(len(a))]
    surface = Part.BSplineSurface()
    surface.buildFromPolesMultsKnots(poles=poles, umults=um, vmults=vm, uknots=uk, vknots=vk,
                                     uperiodic=False, vperiodic=False, udegree=ud, vdegree=vd)
    face = surface.toShape()

    def distance(edge):
        first, last = edge.FirstParameter, edge.LastParameter
        return max(face.distToShape(Part.Vertex(edge.valueAt(
            first + (last - first) * k / (REPORT_SAMPLES - 1))))[0] for k in range(REPORT_SAMPLES))

    report = {
        "method": "gordon", "samples_per_span": per_span, "tolerance_mm": tolerance,
        "u_degree": ud, "v_degree": vd, "u_poles": len(poles), "v_poles": len(poles[0]),
        "max_crossing_gap_mm": worst_gap,
        "profiles": [{"curve": n, "reversed": f, "v": v[k], "rebuild_deviation_mm": dev_p[k],
                      "max_distance_mm": distance(e)} for k, (n, e, f) in enumerate(P)],
        "guides": [{"curve": n, "reversed": f, "u": u[k], "rebuild_deviation_mm": dev_g[k],
                    "max_distance_mm": distance(e)} for k, (n, e, f) in enumerate(G)],
    }
    if cross:
        u0, u1 = surface.bounds()[:2]
        report["guide_tangents"] = []
        for end, c in cross.items():
            item = _tangent_report(surface, c["spec"]["face"], c["spec"]["guide"], u0 if end == "start" else u1)
            item.update(end=end, weight=float(c["spec"].get("weight", 1.0)), cross_derivative_mm=c["m"])
            report["guide_tangents"].append(item)
    return surface, report


# ------------------------------------------------------------------ feature


def _edge(obj, sub):
    shape = obj.Shape
    if not sub:
        if len(shape.Edges) != 1:
            raise NetworkError(f"{obj.Name} has {len(shape.Edges)} edges; name one ({obj.Name}.EdgeN)")
        return shape.Edges[0]
    return shape.getElement(sub)


def _named(links):
    return [(f"{o.Name}.{s}" if s else o.Name, _edge(o, s))
            for o, subs in links for s in (subs or [""])]


def _feature_tangents(obj):
    """The tangent-guide requests a NetworkSurfaceFeature stores (BUG-1050), as `gordon` takes them."""
    if "TangentGuides" not in obj.PropertiesList:
        return None
    return [{"guide": g, "face": o.Shape.getElement(subs[0]), "weight": w}
            for g, (o, subs), w in zip(obj.TangentGuides, obj.TangentFaces, obj.TangentWeights)]


class NetworkSurfaceFeature:
    """FeaturePython: the Gordon surface of linked profiles and guides."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, profiles, guides, per_span, tolerance, fit=0.0, tangents=()):
        obj.addProperty("App::PropertyLinkSubList", "Profiles", "Network", "Curves along u")
        obj.addProperty("App::PropertyLinkSubList", "Guides", "Network", "Curves along v")
        obj.addProperty("App::PropertyInteger", "Samples", "Network",
                        "Interpolation points per span between crossings")
        obj.addProperty("App::PropertyLength", "Tolerance", "Network",
                        "Largest gap allowed where a profile crosses a guide")
        obj.addProperty("App::PropertyFloat", "Fit", "Network",
                        "Worst curve-to-surface distance (mm) when created; a recompute may not do worse")
        obj.Fit = float(fit)
        if tangents:  # BUG-1050: (guide name, face link, weight) per tangent guide
            obj.addProperty("App::PropertyStringList", "TangentGuides", "Network",
                            "Outer guides that leave tangent to a face (Profile.EdgeN names)")
            obj.addProperty("App::PropertyLinkSubList", "TangentFaces", "Network",
                            "The face each tangent guide is tangent to")
            obj.addProperty("App::PropertyFloatList", "TangentWeights", "Network",
                            "Cross-derivative length as a multiple of the guide spacing")
            obj.TangentGuides = [g for g, _, _ in tangents]
            obj.TangentFaces = [f for _, f, _ in tangents]
            obj.TangentWeights = [float(w) for _, _, w in tangents]
        obj.Profiles, obj.Guides = list(profiles), list(guides)
        obj.Samples, obj.Tolerance = int(per_span), float(tolerance)
        NetworkSurfaceFeature(obj)

    @followed()
    def execute(self, obj):
        surface, _ = gordon_refined(_named(obj.Profiles), _named(obj.Guides), obj.Samples,
                                    float(obj.Tolerance), getattr(obj, "Fit", None),
                                    tangents=_feature_tangents(obj))
        obj.Shape = surface.toShape()

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        remember(obj)

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


# ------------------------------------------------------------------ handler


def _refs(ctx, key, op=OP):
    return _refs_of(ctx, ctx.command.params.get(key), op, key)


def _refs_of(ctx, raw, op=OP, key="guide"):
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)) or not raw:
        raise GeometryError(f"{op}: {key} must list edges ('Obj.Edge3' or a one-edge object)")
    links = []
    for ref in raw:
        name, _, sub = str(ref).partition(".")
        obj = _object(ctx, name)
        if sub and (not sub.startswith("Edge") or not sub[4:].isdigit()
                    or not 1 <= int(sub[4:]) <= len(obj.Shape.Edges)):
            raise GeometryError(f"{op}: {ref} is not an edge of {name} ({len(obj.Shape.Edges)} edges)")
        if not sub:
            if len(obj.Shape.Edges) != 1:
                raise GeometryError(f"{op}: {name} has {len(obj.Shape.Edges)} edges; name one "
                                    f"({name}.EdgeN)")
            sub = "Edge1"
        links.append((obj, sub))
    return links


def _poles(edge) -> int:
    return len(edge.toNurbs().Edges[0].Curve.getPoles())


class CubicCopy:
    """FeaturePython proxy: a linked edge degree-elevated to a cubic B-spline.
    Stock Coons fails ("Curves are disjoint.") when a boundary has fewer than 4
    poles; the elevation is exact, so the boundary keeps its geometry (BUG-136)."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, source, sub: str):
        obj.addProperty("App::PropertyLinkSub", "Source", "Boundary", "Edge elevated to cubic")
        obj.Source = (source, [sub])
        CubicCopy(obj)

    @followed("Source")
    def execute(self, obj):
        source, subs = obj.Source
        curve = source.Shape.getElement(subs[0]).toNurbs().Edges[0].Curve
        if curve.Degree < 3:
            curve.increaseDegree(3)
        obj.Shape = curve.toShape()

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        remember(obj)

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def _cubic_copy(ctx, name, obj, sub):
    copy = _doc(ctx).addObject("Part::FeaturePython", f"{name}Boundary")
    copy.Label = f"{name} cubic {obj.Label} {sub}"  # M7 D-B040-8: says what it is where it is listed
    CubicCopy.setup(copy, obj, sub)
    if getattr(copy, "ViewObject", None) is not None:
        copy.ViewObject.Proxy = 0
    copy.Visibility = False  # BUG-2237: the App property, so a scheduled (headless worker) run hides it too
    _recompute(ctx, copy)
    return copy, "Edge1"


def _fill(ctx, name) -> None:
    import Surface  # noqa: F401, PLC0415  (registers Surface::GeomFillSurface)

    params = ctx.command.params
    links = _refs(ctx, "boundaries")
    if not 2 <= len(links) <= 4:
        raise GeometryError(f"{OP}: boundaries takes 2 to 4 edges; got {len(links)}")
    kind = str(params.get("fill_type", "stretch")).lower()
    if kind not in FILL_TYPES:
        raise GeometryError(f"{OP}: fill_type {kind!r} is not one of {', '.join(FILL_KINDS)}")
    if kind == "coons":
        links = [_cubic_copy(ctx, name, o, s) if _poles(o.Shape.getElement(s)) < 4 else (o, s)
                 for o, s in links]
    obj = _doc(ctx).addObject("Surface::GeomFillSurface", name)
    obj.BoundaryList = [(o, s) for o, s in links]
    obj.FillType = FILL_TYPES[kind]
    _recompute(ctx, obj)
    _record(ctx, obj)
    for o, _s in links:
        if isinstance(getattr(o, "Proxy", None), CubicCopy):
            _record(ctx, o)  # after the fill, so created[0] stays the fill
    ctx.artifacts.append(OperationArtifact(kind="network_report", payload={
        "method": "geomfill", "feature": obj.Name, "fill_type": kind,
        "boundaries": [f"{o.Name}.{s}" for o, s in links],
        # M7 D-B040-8: the cubic copies Coons needs stay as hidden objects; the panel names them
        "hidden_helpers": [o.Label for o, _s in links if isinstance(getattr(o, "Proxy", None), CubicCopy)]}))


def surface_network(ctx: HandlerContext) -> None:
    """CAD.SURFACE.NETWORK (SM-21): boundary fill or Gordon surface."""
    params = ctx.command.params
    name = params.get("name", "Network")
    has_fill = "boundaries" in params
    has_net = "profiles" in params or "guides" in params
    if has_fill == has_net:
        raise GeometryError(f"{OP}: send boundaries (2-4 edges) or profiles + guides, not "
                            f"{'both' if has_fill else 'neither'}")
    if has_fill and str(params.get("fill_type", "")).lower() == "constrained":
        from . import filling  # noqa: PLC0415

        filling.build_constrained(ctx)
        return
    if has_fill:
        for key in ("samples", "tolerance", "guide_tangents"):
            if key in params:
                raise GeometryError(f"{OP}: {key} applies to profiles + guides only")
        _fill(ctx, name)
        return
    if "fill_type" in params:
        raise GeometryError(f"{OP}: fill_type applies to boundaries only")
    gordon_feature(ctx, name, "profiles", "guides", OP)


def _tangent_requests(ctx, op):
    """`guide_tangents` -> [(guide name, (face object, face sub), weight)] (BUG-1050)."""
    raw = ctx.command.params.get("guide_tangents")
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)) or not raw:
        raise GeometryError(f"{op}: guide_tangents must be a list of {{guide, face, weight}}")
    out = []
    for item in raw:
        if not isinstance(item, dict) or set(item) - {"guide", "face", "weight"} or "guide" not in item or "face" not in item:
            raise GeometryError(f"{op}: each guide_tangents entry is {{\"guide\": 'Obj.EdgeN', "
                                f"\"face\": 'Obj.FaceN', \"weight\": number}}; got {item!r}")
        (gobj, gsub), = _refs_of(ctx, [item["guide"]], op)
        fname, _, fsub = str(item["face"]).partition(".")
        fobj = _object(ctx, fname)
        if not fsub.startswith("Face") or not fsub[4:].isdigit() or not 1 <= int(fsub[4:]) <= len(fobj.Shape.Faces):
            raise GeometryError(f"{op}: {item['face']} is not a face of {fname}")
        out.append((f"{gobj.Name}.{gsub}", (fobj, [fsub]), item.get("weight", 1.0)))
    return out


def gordon_feature(ctx, name, profile_key, guide_key, op):
    """Validate samples/tolerance, build a NetworkSurfaceFeature and report it (also SM-22 guides)."""
    params = ctx.command.params
    per_span = params.get("samples", DEFAULT_SAMPLES)
    if isinstance(per_span, bool) or not isinstance(per_span, int) or not 2 <= per_span <= 64:
        raise GeometryError(f"{op}: samples must be an integer from 2 to 64; got {per_span!r}")
    tolerance = to_mm(params["tolerance"]) if "tolerance" in params else DEFAULT_TOLERANCE_MM
    if not tolerance > 0.0:
        raise GeometryError(f"{op}: tolerance must be positive; got {tolerance}")
    profiles, guides = _refs(ctx, profile_key, op), _refs(ctx, guide_key, op)
    requests = _tangent_requests(ctx, op)
    named = [[(f"{o.Name}.{s}", o.Shape.getElement(s)) for o, s in family] for family in (profiles, guides)]
    from . import loft_precheck  # noqa: PLC0415 - BUG-2726: curves the Gordon builder makes a wrong surface from

    loft_precheck.guard_guided(*named, op)
    try:
        _, report = gordon(
            *named, per_span, tolerance,
            tangents=[{"guide": g, "face": f[0].Shape.getElement(f[1][0]), "weight": w}
                      for g, f, w in requests] or None)
    except NetworkError as exc:
        raise GeometryError(f"{op}: {exc}") from None
    obj = _doc(ctx).addObject("Part::FeaturePython", name)
    NetworkSurfaceFeature.setup(obj, profiles, guides, per_span, tolerance, worst_fit(report),
                                tangents=[(g, (f[0], f[1]), w) for g, f, w in requests])
    if getattr(obj, "ViewObject", None) is not None:
        obj.ViewObject.Proxy = 0
    _recompute(ctx, obj)
    _record(ctx, obj)
    report["feature"] = obj.Name
    ctx.artifacts.append(OperationArtifact(kind="network_report", payload=report))
    for item in report["profiles"] + report["guides"]:
        if item["max_distance_mm"] > tolerance:
            ctx.warnings.append(f"{obj.Name}: {item['curve']} is up to {item['max_distance_mm']:.4g} "
                                f"mm off the surface; raise samples")
    for item in report.get("guide_tangents", ()):
        if item["max_normal_angle_deg"] > G1_LIMIT_DEG:
            ctx.warnings.append(
                f"{obj.Name}: along {item['guide']} the surface is {item['max_normal_angle_deg']:.3g} deg from "
                f"the face's normal, above {G1_LIMIT_DEG} deg: a profile crossing that guide does not lie in the "
                f"face's tangent plane there, which no surface through the profile can satisfy; adjust the profile")
    return obj


NETWORK_HANDLERS = {OP: surface_network}
