# SPDX-License-Identifier: LGPL-2.1-or-later
"""SF-1: the style-spline editor's kernel (``CAD.CURVE.STYLE``).

A style spline is a pole spline (made by ``CAD.CURVE.CREATE`` with ``poles``,
or an interpolated one that this converts) whose ends are shaped through
handles rather than raw poles:

- ``move_poles``: the canvas drags (the same pole mover as ``CAD.CURVE.EDIT``,
  ``preserve`` keeps an end's continuity);
- ``end_tangent``: direction and length of the end tangent handle (pole 2);
- ``end_curvature``: the end curvature, set through pole 3 along the
  osculating normal;
- ``degree``: raise exactly, or lower by a least-squares fit that must stay
  within ``tolerance`` or the edit is refused;
- ``match``: a G0/G1/G2 match of an end to an adjacent edge, with the
  achieved continuity measured on the edited curve and reported; with ``linked``
  (BUG-951) the match is stored and made again on every recompute, so the end
  follows the edge when it changes; ``unlink`` stops that.

Every call returns a ``style_spline`` artifact: the end states, the achieved
continuity of a match and the curvature comb (teeth point away from the centre
of curvature, scaled by ``comb_scale`` or automatically).

End algebra, for a clamped spline of degree p with end pole P0 and
dP_i = P_(i+1) - P_i: the end curvature is
``k = (p-1)/p * |dP0 x dP1| / |dP0|^3 = (p-1)/p * h / a^2`` with a = |dP0| and
h the offset of P2 from the tangent line through P1. The helpers above the
handler are pure (no FoamCAD) so they are unit-testable.
"""

from __future__ import annotations

import math

from ..facade.envelope import OperationArtifact
from ..facade.params import input_error
from .curves import (
    ANGLE_TOLERANCE_DEG,
    CONTINUITY_ORDER,
    CurveFeature,
    GAP_TOLERANCE_MM,
    _deviation,
    _element,
    _end_state,
    _move_poles,
    _needed,
    _resolve,
    _t,
    angle_deg,
    classify_join,
    cross,
    curvature_jump,
    curvature_vector,
    dot,
    feature_tangents,
    norm,
    scale,
    spline_curve,
    sub,
)
from .handlers import GeometryError, _foamcad, _object, _recompute, _record, _require
from .units import UnitError, to_mm, to_scalar

STYLE_ACTIONS = ("move_poles", "end_tangent", "end_curvature", "degree", "match", "unlink")
MATCH_LEVELS = ("G0", "G1", "G2")
#: BUG-951: what a degree lowering keeps exactly at both ends (G0 the points, G1 + tangent vectors, G2 + curvature).
HOLD_LEVELS = ("G0", "G1", "G2")
STYLE_ENDS = ("start", "end")
#: Which keys each action reads (the rest are refused with it).
STYLE_PARAMS = {
    "move_poles": ("poles", "delta", "moves", "preserve"),
    "end_tangent": ("end", "direction", "length"),
    "end_curvature": ("end", "curvature", "normal"),
    "degree": ("degree", "tolerance", "hold"),
    "match": ("end", "edge", "edge_end", "continuity", "length", "linked"),
    "unlink": ("end",),
}
#: BUG-951: the property holding linked matches ({end: {edge, edge_end, level, length}}) and the one linking
#: their edges, so a change of the edge recomputes the spline and the match is made again.
LINKS_PROPERTY, LINK_SOURCES = "MatchLinks", "MatchSources"
COMB_KEYS = ("comb_samples", "comb_scale")
DEFAULT_COMB_SAMPLES = 40
DEFAULT_DEGREE_TOLERANCE_MM = 0.01
#: Samples the degree-lowering fit is made from.
FIT_SAMPLES = 400
_TINY = 1e-9


def _add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def _unit(v, what):
    n = norm(v)
    if n < _TINY:
        raise GeometryError(f"{what} must not be the zero vector")
    return scale(v, 1.0 / n)


def _order(poles, end):
    """The poles with the end pole first."""
    seq = [tuple(float(c) for c in p) for p in poles]
    return seq if end == "start" else seq[::-1]


def _restore(seq, end):
    return list(seq) if end == "start" else list(seq)[::-1]


def end_ratio(knots, mults, degree, end):
    """The knot ratio k1/k2 that scales the end curvature of a clamped B-spline (1.0 for a Bezier).

    With ``u`` the flat knot vector, the start curvature is ``(p-1)/p * (u[p+1]-u[0])/(u[p+2]-u[0]) * h/a^2``
    (h: offset of pole 3 from the tangent line through pole 2, a: |P2-P1|); the end mirrors it. Poles alone
    give the wrong curvature on a spline with interior knots, so the knots enter here.
    """
    flat = [float(k) for k, m in zip(knots, mults) for _ in range(int(m))]
    p = int(degree)
    if end == "end":
        flat = [-k for k in reversed(flat)]
    if len(flat) < p + 3:
        return 1.0
    top, below = flat[p + 1] - flat[0], flat[p + 2] - flat[0]
    return 1.0 if below <= _TINY or top <= _TINY else top / below


def end_info(poles, degree, end, ratio=1.0):
    """State of an open clamped spline's *end* from its poles.

    ``tangent`` points from the end pole into the curve; ``kappa`` is the end
    curvature (1/mm); ``normal`` the unit direction of P2's offset (None on a
    straight start); ``height`` is that offset h; ``length`` is |dP0|.
    """
    q = _order(poles, end)
    if len(q) < 2:
        raise GeometryError("a spline end needs at least 2 poles")
    d0 = sub(q[1], q[0])
    a = norm(d0)
    if a < _TINY:
        raise GeometryError(f"poles 1 and 2 at the {end} coincide: the end has no tangent; move pole 2 "
                            f"off pole 1 first")
    t = scale(d0, 1.0 / a)
    h, normal, kappa = 0.0, None, 0.0
    if len(q) >= 3 and degree >= 2:
        d1 = sub(q[2], q[1])
        perp = sub(d1, scale(t, dot(d1, t)))
        h = norm(perp)
        if h > 1e-12:
            normal = scale(perp, 1.0 / h)
        kappa = (degree - 1) / degree * ratio * h / (a * a)
    return {"point": q[0], "tangent": t, "length": a, "kappa": kappa, "normal": normal, "height": h}


def with_tangent(poles, degree, end, direction=None, length=None):
    """The poles with the end tangent handle (pole 2) turned to *direction* and/or set to *length*."""
    if direction is None and length is None:
        raise GeometryError("end_tangent needs a direction, a length, or both")
    q = _order(poles, end)
    info = end_info(poles, degree, end)
    t = info["tangent"] if direction is None else _unit(tuple(float(c) for c in direction), "direction")
    a = info["length"] if length is None else float(length)
    if not a > _TINY or not math.isfinite(a):
        raise GeometryError(f"the tangent length must be greater than zero; got {length!r}")
    q[1] = _add(q[0], scale(t, a))
    return _restore(q, end)


def with_curvature(poles, degree, end, kappa, normal=None, ratio=1.0):
    """The poles with the end curvature set to *kappa* by moving pole 3 along the osculating normal."""
    if degree < 2 or len(poles) < 3:
        raise GeometryError("an end curvature needs a spline of degree 2 or more with at least 3 poles")
    kappa = float(kappa)
    if not math.isfinite(kappa) or kappa < 0.0:
        raise GeometryError(f"curvature must be zero or more (1/mm); got {kappa!r}")
    q = _order(poles, end)
    info = end_info(poles, degree, end, ratio)
    t, a = info["tangent"], info["length"]
    if normal is not None:
        n = tuple(float(c) for c in normal)
        n = sub(n, scale(t, dot(n, t)))
        n = _unit(n, "normal (after removing its part along the tangent)")
    elif info["normal"] is not None:
        n = info["normal"]
    elif kappa > 0.0:
        raise GeometryError(f"the {end} is straight: it has no side to curve towards; give normal "
                            f"(the direction pole 3 moves off the tangent)")
    else:
        n = (0.0, 0.0, 0.0)
    d1 = sub(q[2], q[1])
    along = dot(d1, t)
    h = kappa * degree / ((degree - 1) * ratio) * a * a
    q[2] = _add(q[1], _add(scale(t, along), scale(n, h)))
    return _restore(q, end)


def matched(poles, degree, end, point, w, kvec, level, length=None, ratio=1.0):
    """The poles with *end* matched to a neighbour at G0, G1 or G2.

    *point*: the neighbour's end point; *w*: its tangent pointing away from it
    (the way this curve leaves the joint); *kvec*: its curvature vector
    (towards the centre); *length*: the handle length |dP0| (default: keep).
    """
    if level not in (0, 1, 2):
        raise GeometryError(f"continuity must be G0, G1 or G2; got {level!r}")
    q = _order(poles, end)
    if len(q) < 2 or (level == 2 and (len(q) < 3 or degree < 2)):
        raise GeometryError(f"G{level} needs {'a spline of degree 2 or more with 3 poles' if level == 2 else '2 poles'} "
                            f"at the end; raise the degree or add poles first")
    old0, old1 = q[0], q[1]
    old2 = q[2] if len(q) > 2 else None
    q[0] = tuple(float(c) for c in point)
    if level >= 1:
        t = _unit(tuple(float(c) for c in w), "the neighbour's tangent")
        a = float(length) if length is not None else norm(sub(old1, old0))
        if not a > _TINY:
            a = norm(sub(old1, q[0]))
        if not a > _TINY:
            raise GeometryError("the tangent length must be greater than zero")
        q[1] = _add(q[0], scale(t, a))
    if level == 2:
        kn = norm(kvec)
        b = dot(sub(old2, old1), t)
        if b <= _TINY:
            b = a
        h = 0.0 if kn < 1e-12 else kn * degree / ((degree - 1) * ratio) * a * a
        n = (0.0, 0.0, 0.0) if kn < 1e-12 else scale(kvec, 1.0 / kn)
        q[2] = _add(q[1], _add(scale(t, b), scale(n, h)))
    return _restore(q, end)


def comb_tips(points, kvecs, scale_by):
    """Tooth tips: each curve point pushed away from its centre of curvature by scale*|k|."""
    return [tuple(p[i] - scale_by * k[i] for i in range(3)) for p, k in zip(points, kvecs)]


def auto_comb_scale(kappas, length):
    """Scale (mm per 1/mm) that makes the longest tooth a tenth of *length*; 1 for a straight curve."""
    biggest = max(kappas) if kappas else 0.0
    return 1.0 if biggest < 1e-12 else 0.1 * float(length) / biggest




#: BUG-952: the comb is refined where the curvature changes faster than this share of its largest value
#: between two teeth, up to this many teeth in all (never fewer than the count asked for).
COMB_REFINE = 0.08
COMB_MAX_SAMPLES = 600


def adaptive_params(fn, count, cap=None, refine=COMB_REFINE):
    """Sorted parameters in [0, 1]: *count* uniform ones plus midpoints added wherever ``fn`` is not
    linear between two neighbours (its value at the midpoint differs from their mean by more than
    *refine* of the largest value seen), up to *cap* (default COMB_MAX_SAMPLES) in all.

    A curvature spike that falls between two uniform teeth is resolved instead of skipped (BUG-952)."""
    cap = max(int(cap or COMB_MAX_SAMPLES), int(count))
    ts = [i / (count - 1) for i in range(count)]
    values = {t: fn(t) for t in ts}
    scale = max((abs(v) for v in values.values()), default=0.0)
    pending = list(zip(ts[:-1], ts[1:]))
    while pending and len(values) < cap:
        a, b = pending.pop(0)
        mid = 0.5 * (a + b)
        if mid in values or b - a < 1e-9:
            continue
        probe = fn(mid)
        scale = max(scale, abs(probe))
        if abs(probe - 0.5 * (values[a] + values[b])) > refine * max(scale, 1e-12):
            values[mid] = probe  # a tooth is added only where the curvature is not linear
            pending.extend([(a, mid), (mid, b)])
    return sorted(values)


# ------------------------------------------------------------------ degree change (pure, numpy)


def expand_knots(knots, mults):
    """The full knot vector (each knot repeated by its multiplicity)."""
    import numpy as np  # noqa: PLC0415

    return np.repeat(np.asarray(knots, dtype=float), np.asarray(mults, dtype=int))


def basis_matrix(full, degree, ts):
    """Rows = parameters *ts*, columns = the B-spline basis functions of the clamped knot vector *full*."""
    import numpy as np  # noqa: PLC0415

    u = np.asarray(full, dtype=float)
    t = np.asarray(ts, dtype=float)
    n = len(u) - degree - 1
    cols = len(u) - 1
    first = np.minimum(np.searchsorted(u, t, side="right") - 1, n - 1)
    b = np.zeros((len(t), cols))
    b[np.arange(len(t)), first] = 1.0
    for d in range(1, degree + 1):
        out = np.zeros((len(t), cols - d))
        for i in range(cols - d):
            left = u[i + d] - u[i]
            right = u[i + d + 1] - u[i + 1]
            if left > 0:
                out[:, i] += (t - u[i]) / left * b[:, i]
            if right > 0:
                out[:, i] += (u[i + d + 1] - t) / right * b[:, i + 1]
        b = out
    return b


def _end_rows(full, degree, order):
    """([row per derivative order 0..order at the start], [same at the end]): S^(r)(end) = row . poles."""
    import numpy as np  # noqa: PLC0415

    u = np.asarray(full, dtype=float)
    q = np.eye(len(u) - degree - 1)
    p, cur = degree, u
    start, end = [q[0]], [q[-1]]
    for _ in range(order):
        if p < 1 or len(q) < 2:
            break
        denom = cur[p + 1:p + len(q)] - cur[1:len(q)]
        q = p * (q[1:] - q[:-1]) / denom[:, None]
        cur, p = cur[1:-1], p - 1
        start.append(q[0])
        end.append(q[-1])
    return start, end


def end_derivative(poles, knots, mults, degree, end, order):
    """The *order*-th derivative vector of the clamped B-spline at its start or end."""
    import numpy as np  # noqa: PLC0415

    start, last = _end_rows(expand_knots(knots, mults), degree, order)
    rows = start if end == "start" else last
    return rows[order] @ np.asarray(poles, dtype=float)


def _target_knots(knots, mults, degree, target):
    """Distinct knots and multiplicities of the *target*-degree spline with the continuity of the original."""
    out = [target + 1]
    for m in list(mults)[1:-1]:
        out.append(max(1, min(target, m - (degree - target))))
    out.append(target + 1)
    return list(knots), out


def _constrained_fit(full, degree, ts, values, constraints):
    """Poles of the clamped spline minimising the squared distance to *values* at *ts*, subject to the
    linear *constraints* [(row, vector)] (row . poles = vector), by the KKT system."""
    import numpy as np  # noqa: PLC0415

    a = basis_matrix(full, degree, ts)
    n = a.shape[1]
    if constraints:
        c = np.array([row for row, _ in constraints])
        d = np.array([vec for _, vec in constraints])
        kkt = np.zeros((n + len(c), n + len(c)))
        kkt[:n, :n] = 2.0 * a.T @ a + 1e-12 * np.eye(n)
        kkt[:n, n:] = c.T
        kkt[n:, :n] = c
        rhs = np.vstack([2.0 * a.T @ values, d])
        return np.linalg.lstsq(kkt, rhs, rcond=None)[0][:n]
    return np.linalg.lstsq(a, values, rcond=None)[0]


def elevate_degree(poles, knots, mults, degree, target):
    """(poles, knots, mults) of the same curve at a higher *target* degree (exact: a representable fit)."""
    import numpy as np  # noqa: PLC0415

    full = expand_knots(knots, mults)
    ts = np.linspace(full[0], full[-1], 8 * len(poles) + 1)
    values = basis_matrix(full, degree, ts) @ np.asarray(poles, dtype=float)
    k, m = list(knots), [target + 1] + [mm + (target - degree) for mm in list(mults)[1:-1]] + [target + 1]
    new = _constrained_fit(expand_knots(k, m), target, ts, values, [])
    return [tuple(float(c) for c in row) for row in new], k, m


def lower_degree(poles, knots, mults, degree, target, tolerance, hold=1, max_poles=400, samples=FIT_SAMPLES):
    """Lower the clamped B-spline to *target* degree, holding both end points and, by *hold*, the end
    tangent vectors (1) or curvature vectors (2) exactly (BUG-951).

    A least-squares fit on the original's knots (continuity kept where the lower degree allows) is made
    and its true deviation measured on a grid four times finer; while that exceeds *tolerance* a knot is
    inserted in the span of the worst point and the fit repeated. A curve that is representable at the
    lower degree comes back exact with no new knots. Returns a dict with poles, knots, mults,
    max_error_mm, poles_added; raises GeometryError when the tolerance cannot be met within *max_poles*.
    """
    import numpy as np  # noqa: PLC0415

    hold = max(0, min(int(hold), 2, target - 1))
    full0 = expand_knots(knots, mults)
    a, b = float(full0[0]), float(full0[-1])
    poly = np.asarray(poles, dtype=float)
    ts = np.unique(np.concatenate([np.linspace(a, b, samples + 1), np.asarray(knots, dtype=float)]))
    check = np.linspace(a, b, 4 * samples + 1)
    values = basis_matrix(full0, degree, ts) @ poly
    exact = basis_matrix(full0, degree, check) @ poly
    start0, end0 = _end_rows(full0, degree, hold)
    wanted = [(start0[r] @ poly, end0[r] @ poly) for r in range(hold + 1)]
    new_k, new_m = _target_knots(knots, mults, degree, target)
    added = 0
    best = float("inf")
    while True:
        full = expand_knots(new_k, new_m)
        n = len(full) - target - 1
        if n >= 2 * (hold + 1):
            start, end = _end_rows(full, target, hold)
            cons = []
            for r in range(hold + 1):
                cons.append((start[r], wanted[r][0]))
                cons.append((end[r], wanted[r][1]))
            fit = _constrained_fit(full, target, ts, values, cons)
            err = np.linalg.norm(basis_matrix(full, target, check) @ fit - exact, axis=1)
            worst = int(np.argmax(err))
            if err[worst] <= tolerance:
                return {"poles": [tuple(float(c) for c in row) for row in fit], "knots": list(new_k),
                        "mults": list(new_m), "max_error_mm": float(err[worst]), "poles_added": added,
                        "degree": target}
            reach = float(err[worst])
            at = float(check[worst])
            best = min(best, reach)
        else:
            reach, at = float("inf"), 0.5 * (a + b)
        if n >= max_poles:
            raise GeometryError(f"degree {target} cannot hold the curve within {tolerance:g} mm using up to "
                                f"{max_poles} poles (closest {reach:.3g} mm); raise the tolerance or keep "
                                f"degree {degree}")
        # insert a knot in the span holding the worst point (at its middle)
        span = max(i for i in range(len(new_k) - 1) if new_k[i] <= at) if at < b else len(new_k) - 2
        lo, hi = new_k[span], new_k[span + 1]
        if hi - lo < 2.0 * (b - a) / samples:
            # the fit is sampled; a half span narrower than one sample is under-determined (the fit then
            # collapses and "improves" nothing), so stop with the best deviation actually reached
            raise GeometryError(f"degree {target} cannot hold the curve within {tolerance:g} mm (closest "
                                f"{best:.3g} mm with {n} poles); raise the tolerance or keep degree {degree}")
        new_k = new_k[:span + 1] + [0.5 * (lo + hi)] + new_k[span + 1:]
        new_m = new_m[:span + 1] + [1] + new_m[span + 1:]
        added += 1


# ------------------------------------------------------------------ kernel side


def _target(ctx, name):
    obj = _object(ctx, name)
    if not isinstance(getattr(obj, "Proxy", None), CurveFeature) or obj.Kind != "spline":
        raise input_error(GeometryError(
            f"CAD.CURVE.STYLE edits a spline made by CAD.CURVE.CREATE; {obj.Name} is a "
            f"{getattr(obj, 'Kind', '') or obj.TypeId}"))
    if obj.Vertices:
        raise GeometryError(f"{obj.Name} passes through linked vertices; move those vertices, or recreate "
                            f"it from points or poles to edit it here")
    return obj


def _end(ctx):
    end = str(_require(ctx, "end")).lower()
    if end not in STYLE_ENDS:
        raise GeometryError(f"end {end!r} must be start or end")
    return end


def _poles(curve):
    return [(p.x, p.y, p.z) for p in curve.getPoles()]


def _set_poles(curve, poles):
    V = _foamcad().Vector
    for i, p in enumerate(poles, 1):
        curve.setPole(i, V(*p))


def _ratio(curve, end):
    return end_ratio(curve.getKnots(), curve.getMultiplicities(), curve.Degree, end)


def _end_report(curve, end):
    info = end_info(_poles(curve), curve.Degree, end, _ratio(curve, end))
    k = info["kappa"]
    return {"point": [round(c, 9) for c in info["point"]],
            "tangent": [round(c, 9) for c in info["tangent"]],
            "tangent_length_mm": round(info["length"], 9),
            "curvature": round(k, 12),
            "radius_mm": None if k < 1e-12 else round(1.0 / k, 9)}


def _comb(curve, samples, comb_scale):
    u0, u1 = curve.FirstParameter, curve.LastParameter
    points, kvecs, params = [], [], []

    def kappa_at(t):
        _p, e1, e2 = curve.getD2(u0 + (u1 - u0) * t)
        return norm(curvature_vector(_t(e1), _t(e2)))

    # BUG-952: teeth are added between the uniform ones where the curvature is not linear
    for t in adaptive_params(kappa_at, samples):
        p, d1, d2 = curve.getD2(u0 + (u1 - u0) * t)
        points.append(_t(p))
        kvecs.append(curvature_vector(_t(d1), _t(d2)))
        params.append(t)
    length = curve.length()
    kappas = [norm(k) for k in kvecs]
    used = comb_scale if comb_scale is not None else auto_comb_scale(kappas, length)
    tips = comb_tips(points, kvecs, used)
    # BUG-952: the teeth are samples, so a curvature jump at an interior knot could fall between two; the
    # curvature just before and just after every interior knot is reported exactly.
    knots, span = [], u1 - u0
    if type(curve).__name__ == "BSplineCurve":
        for u in curve.getKnots()[1:-1]:
            sides = []
            for v in (u - 1e-9 * span, u + 1e-9 * span):
                _p, e1, e2 = curve.getD2(v)
                sides.append(norm(curvature_vector(_t(e1), _t(e2))))
            knots.append({"t": round((u - u0) / span, 9), "point": [round(c, 9) for c in _t(curve.value(u))],
                          "curvature_before": round(sides[0], 12), "curvature_after": round(sides[1], 12)})
    return {"scale": used, "auto_scale": comb_scale is None, "max_curvature": max(kappas), "knots": knots,
            "requested_samples": samples, "refined_samples": len(params) - samples,
            "samples": [{"t": round(t, 9), "point": [round(c, 9) for c in p],
                         "tip": [round(c, 9) for c in tip], "curvature": round(k, 12)}
                        for t, p, tip, k in zip(params, points, tips, kappas)]}


def _check_keys(params, action):
    stray = sorted(k for a, keys in STYLE_PARAMS.items() if a != action for k in keys
                   if k not in STYLE_PARAMS[action] and params.get(k) is not None)
    if stray:
        raise GeometryError(f"{', '.join(stray)} {'does' if len(stray) == 1 else 'do'} not apply to {action}")


def _scalar(value, what):
    try:
        return to_scalar(value, bare_ok=True)
    except UnitError as exc:
        raise GeometryError(f"{what}: {exc}") from None


def _vector(value, what):
    """A dimensionless [x, y, z] direction."""
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise GeometryError(f"{what} must be 3 numbers [x, y, z]; got {value!r}")
    return tuple(_scalar(c, what) for c in value)


def _end_tangent(ctx, obj, before, after, payload):
    params = ctx.command.params
    end = _end(ctx)
    direction = None if params.get("direction") is None else _vector(params["direction"], "direction")
    length = None
    if params.get("length") is not None:
        try:
            length = to_mm(params["length"])
        except UnitError as exc:
            raise GeometryError(f"length: {exc}") from None
    _set_poles(after, with_tangent(_poles(before), before.Degree, end, direction, length))
    payload["end"] = end


def _end_curvature(ctx, obj, before, after, payload):
    params = ctx.command.params
    end = _end(ctx)
    kappa = _scalar(_needed(ctx, params.get("curvature"), "curvature", "to set (1/mm)"), "curvature")
    normal = None if params.get("normal") is None else _vector(params["normal"], "normal")
    _set_poles(after, with_curvature(_poles(before), before.Degree, end, kappa, normal, _ratio(before, end)))
    payload["end"] = end


def _degree(ctx, obj, before, after, payload):
    params = ctx.command.params
    degree = _needed(ctx, params.get("degree"), "degree", "to change to")
    if not isinstance(degree, int) or isinstance(degree, bool) or not 1 <= degree <= 25:
        raise GeometryError(f"degree must be 1..25; got {degree!r}")
    if degree == before.Degree:
        raise GeometryError(f"{obj.Name} is already degree {degree}")
    if degree > before.Degree:
        after.increaseDegree(degree)
        payload["degree_change"] = "raised exactly"
        return
    try:
        tolerance = to_mm(params["tolerance"]) if params.get("tolerance") is not None \
            else DEFAULT_DEGREE_TOLERANCE_MM
    except UnitError as exc:
        raise GeometryError(f"tolerance: {exc}") from None
    if tolerance <= 0:
        raise GeometryError("tolerance must be greater than zero")
    hold = HOLD_LEVELS.index(str(params.get("hold", "G1")).upper()) if str(params.get("hold", "G1")).upper() in         HOLD_LEVELS else None
    if hold is None:
        raise GeometryError(f"hold must be one of {', '.join(HOLD_LEVELS)}; got {params.get('hold')!r}")
    if not before.isPeriodic() and not before.isRational():
        # BUG-951: knot-refined fit that holds the end points / tangents / curvatures and is exact when the
        # curve is representable at the lower degree
        done = lower_degree([_t(p) for p in before.getPoles()], before.getKnots(), before.getMultiplicities(),
                            before.Degree, degree, tolerance, hold=hold)
        FoamApp, Part = _foamcad(), _foamcad_part()
        lowered = Part.BSplineCurve()
        lowered.buildFromPolesMultsKnots([FoamApp.Vector(*p) for p in done["poles"]], done["mults"],
                                         done["knots"], False, degree)
        payload["degree_change"] = (f"lowered {before.Degree} -> {degree}, held {HOLD_LEVELS[hold]} at both "
                                    f"ends, {done['max_error_mm']:.3g} mm from the original"
                                    + (f" ({done['poles_added']} knot(s) added)" if done["poles_added"] else ""))
        payload["degree_fit"] = {"max_error_mm": round(done["max_error_mm"], 9), "hold": HOLD_LEVELS[hold],
                                 "knots_added": done["poles_added"], "exact": done["max_error_mm"] < 1e-9}
        if lowered.NbPoles > before.NbPoles:
            ctx.warnings.append(f"CAD.CURVE.STYLE: degree {degree} holds {obj.Name} within {tolerance:g} mm with "
                                f"{lowered.NbPoles} poles (it had {before.NbPoles}); a larger tolerance needs fewer")
        payload["_replacement"] = lowered
        return
    u0, u1 = before.FirstParameter, before.LastParameter
    pts = [before.value(u0 + (u1 - u0) * i / FIT_SAMPLES) for i in range(FIT_SAMPLES + 1)]
    fit = _foamcad_part().BSplineCurve()
    try:
        fit.approximate(Points=pts, DegMin=degree, DegMax=degree, Tolerance=tolerance * 0.5, Continuity="C2"
                        if degree >= 3 else "C1")
    except Exception as exc:  # noqa: BLE001 - OCC refuses some fits
        raise GeometryError(f"CAD.CURVE.STYLE: degree {degree} cannot fit {obj.Name} within "
                            f"{tolerance:g} mm ({exc}); raise tolerance or keep degree {before.Degree}; "
                            f"the curve is unchanged") from None
    gap = _deviation(before, fit)
    if gap > tolerance:
        raise GeometryError(f"CAD.CURVE.STYLE: degree {degree} would move {obj.Name} {gap:.3g} mm, more than "
                            f"the tolerance {tolerance:g} mm; raise tolerance or keep degree "
                            f"{before.Degree}; the curve is unchanged")
    payload["degree_change"] = f"lowered by fit within {tolerance:g} mm"
    if fit.NbPoles > before.NbPoles:
        ctx.warnings.append(f"CAD.CURVE.STYLE: degree {degree} holds {obj.Name} within {tolerance:g} mm with "
                            f"{fit.NbPoles} poles (it had {before.NbPoles}); a larger tolerance needs fewer")
    payload["_replacement"] = fit


def comb_from_poles(poles, degree, knots, mults, samples=60, comb_scale=None):
    """(points, tips) of the curvature comb of the open B-spline with these *poles*, for a canvas display.

    The same teeth ``CAD.CURVE.STYLE`` reports, computed from poles that are not (yet) in the document
    (the Style Spline panel redraws the comb on every drag).
    """
    FoamApp, Part = _foamcad(), _foamcad_part()
    curve = Part.BSplineCurve()
    curve.buildFromPolesMultsKnots([FoamApp.Vector(*p) for p in poles], list(mults), list(knots), False,
                                   int(degree))
    comb = _comb(curve, int(samples), comb_scale)
    return ([tuple(s["point"]) for s in comb["samples"]], [tuple(s["tip"]) for s in comb["samples"]])


def _foamcad_part():
    import Part  # noqa: PLC0415

    return Part


def _match(ctx, obj, before, after, payload):
    params = ctx.command.params
    end = _end(ctx)
    level = str(params.get("continuity", "G1")).upper()
    if level not in MATCH_LEVELS:
        raise GeometryError(f"continuity {level!r} must be one of {', '.join(MATCH_LEVELS)}")
    ref = _needed(ctx, params.get("edge"), "edge", "to match to ('Object.EdgeN')")
    edge_obj, sub_name = _resolve(ctx, ref, ("Edge",))
    if not sub_name:
        raise GeometryError(f"edge must name one edge, e.g. 'Object.Edge1'; got {ref!r}")
    if edge_obj.Name == obj.Name:
        raise GeometryError(f"{obj.Name} cannot be matched to its own edge")
    edge = _element(edge_obj, sub_name)
    mine = _t(before.value(before.FirstParameter if end == "start" else before.LastParameter))
    if params.get("edge_end") is not None:
        edge_end = str(params["edge_end"]).lower()
        if edge_end not in STYLE_ENDS:
            raise GeometryError(f"edge_end {edge_end!r} must be start or end")
    else:
        near = {e: norm(sub(_t(edge.valueAt(edge.FirstParameter if e == "start" else edge.LastParameter)), mine))
                for e in STYLE_ENDS}
        edge_end = min(near, key=near.get)
    point, d1, kvec = _end_state(edge, edge_end)
    if level != "G0" and norm(d1) < 1e-9:
        raise GeometryError(f"G{level[1]} is impossible at {ref}: the edge has no tangent at that end "
                            f"(zero first derivative); use G0")
    leave = _unit(d1, "the edge tangent") if edge_end == "end" else scale(_unit(d1, "the edge tangent"), -1.0)
    length = None
    if params.get("length") is not None:
        try:
            length = to_mm(params["length"])
        except UnitError as exc:
            raise GeometryError(f"length: {exc}") from None
    poles = _poles(before)
    if level == "G2" and len(poles) < 6:
        ctx.warnings.append(f"CAD.CURVE.STYLE: {obj.Name} has {len(poles)} poles; the poles that carry G2 at "
                            f"one end are shared with the other end, so that end may change too (see ends in "
                            f"the report); add poles by raising the degree to keep them independent")
    _set_poles(after, matched(poles, before.Degree, end, point, leave, kvec, int(level[1]), length, _ratio(before, end)))
    moved = norm(sub(point, mine))
    if moved > 0.1 * max(before.length(), 1e-9):
        ctx.warnings.append(f"CAD.CURVE.STYLE: the {end} of {obj.Name} moved {moved:.3g} mm to meet the edge; "
                            f"that is over a tenth of the curve")
    payload.update(end=end, edge=ref, edge_end=edge_end, requested=level, end_moved_mm=round(moved, 9),
                   linked=bool(params.get("linked", False)))
    payload["_join"] = (end, edge, edge_end)
    payload["_link"] = (end, {"edge": ref, "edge_end": edge_end, "level": int(level[1]), "length": length}
                        if params.get("linked") else None)


def match_links(obj) -> dict:
    """{end: link} of the linked matches stored on a style spline ({} when there are none)."""
    import json  # noqa: PLC0415

    raw = getattr(obj, LINKS_PROPERTY, "") or ""
    try:
        value = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _store_links(obj, links) -> None:
    import json  # noqa: PLC0415

    if not hasattr(obj, LINKS_PROPERTY):
        obj.addProperty("App::PropertyString", LINKS_PROPERTY, "Curve",
                        "Linked G0/G1/G2 matches of the ends, made again on every recompute (JSON)")
        obj.addProperty("App::PropertyLinkSubList", LINK_SOURCES, "Curve", "Edges the linked ends match")
    setattr(obj, LINKS_PROPERTY, json.dumps(links))
    doc = obj.Document
    sources = []
    for link in links.values():
        name, sub = link["edge"].split(".", 1)
        sources.append((doc.getObject(name), [sub]))
    setattr(obj, LINK_SOURCES, sources)


def relinked_poles(obj, poles, degree, knots, mults):
    """*poles* (tuples) with every linked end matched again to its edge as the edge is now (CurveFeature.execute).

    A missing edge raises ValueError naming it, so the recompute fails rather than silently unlinking.
    """
    links = match_links(obj)
    if not links:
        return poles
    for end in STYLE_ENDS:
        link = links.get(end)
        if not link:
            continue
        name, sub = link["edge"].split(".", 1)
        source = obj.Document.getObject(name)
        if source is None:
            raise ValueError(f"the {end} is matched to {link['edge']}, which is gone; unlink it (action unlink)")
        try:
            edge = source.Shape.getElement(sub)
        except Exception:  # noqa: BLE001 - OCC raises several types
            raise ValueError(f"the {end} is matched to {link['edge']}, which no longer exists") from None
        point, d1, kvec = _end_state(edge, link["edge_end"])
        if norm(d1) < 1e-12 and link["level"] > 0:
            raise ValueError(f"{link['edge']} has no tangent at its {link['edge_end']}")
        unit = _unit(d1, "the edge tangent") if link["level"] > 0 else (1.0, 0.0, 0.0)
        leave = unit if link["edge_end"] == "end" else scale(unit, -1.0)
        poles = matched(poles, degree, end, point, leave, kvec, link["level"], link.get("length"),
                        end_ratio(knots, mults, degree, end))
    return poles


def _achieved(curve_shape, end, edge, edge_end):
    pa, da, ka = _end_state(curve_shape, end)
    pb, db, kb = _end_state(edge, edge_end)
    # both tangents oriented away from the joint: the curve leaves along +d (start) or -d (end), the
    # edge leaves it the other way, so a smooth join has them opposite
    ta = da if end == "start" else scale(da, -1.0)
    tb = db if edge_end == "start" else scale(db, -1.0)
    gap, angle, jump = norm(sub(pa, pb)), angle_deg(ta, scale(tb, -1.0)), curvature_jump(ka, kb)
    return {"gap_mm": round(gap, 9), "angle_deg": round(angle, 6), "curvature_jump": round(jump, 6),
            "class": classify_join(gap, angle, jump),
            "tolerances": {"gap_mm": GAP_TOLERANCE_MM, "angle_deg": ANGLE_TOLERANCE_DEG, "curvature_jump": 0.01}}


def _unlink(ctx, obj, before, after, payload):
    """BUG-951: stop re-matching an end on recompute; the curve keeps its current shape."""
    end = _end(ctx)
    payload.update(end=end)


def curve_style(ctx) -> None:
    """CAD.CURVE.STYLE (SF-1): end handles, degree and G0..G2 match of a style spline."""
    params = ctx.command.params
    obj = _target(ctx, _require(ctx, "target"))
    action = str(_require(ctx, "action")).lower()
    if action not in STYLE_ACTIONS:
        raise GeometryError(f"action {action!r} is not supported; use {', '.join(STYLE_ACTIONS)}")
    _check_keys(params, action)
    if obj.Closed and action in ("end_tangent", "end_curvature", "match", "unlink"):
        raise GeometryError(f"{action} shapes an end of an open curve; {obj.Name} is closed")
    comb_samples = params.get("comb_samples", DEFAULT_COMB_SAMPLES)
    if not isinstance(comb_samples, int) or isinstance(comb_samples, bool) or not 2 <= comb_samples <= 2000:
        raise GeometryError(f"comb_samples must be 2..2000; got {comb_samples!r}")
    comb_scale = None
    if params.get("comb_scale") is not None:
        comb_scale = _scalar(params["comb_scale"], "comb_scale")
        if comb_scale <= 0:
            raise GeometryError("comb_scale must be greater than zero (mm of tooth per 1/mm of curvature)")
    if any(abs(w - 1.0) > 1e-12 for w in getattr(obj, "Weights", ())):
        raise GeometryError(f"CAD.CURVE.STYLE: {obj.Name} has pole weights; the style handles shape a "
                            f"non-rational spline. Reset the weights to 1 with CAD.CURVE.EDIT set_weights")
    points = list(obj.Points)
    if obj.Mode == "poles" and match_links(obj):
        # BUG-951: start from the curve as shown, its linked ends already re-matched to their edges
        try:
            points = [type(points[0])(*p) for p in relinked_poles(
                obj, [(p.x, p.y, p.z) for p in points], obj.Degree, list(getattr(obj, "Knots", ())),
                list(getattr(obj, "Mults", ())))]
        except ValueError:
            pass  # a lost edge: unlink still works from the stored poles
    before = spline_curve(obj.Mode, points, obj.Degree, obj.Closed,
                          getattr(obj, "Knots", ()), getattr(obj, "Mults", ()), tangents=feature_tangents(obj))
    after = before.copy()
    payload = {"object": obj.Name, "action": action, "degree_before": before.Degree,
               "poles_before": before.NbPoles}
    {"move_poles": _move_poles, "end_tangent": _end_tangent, "end_curvature": _end_curvature,
     "degree": _degree, "match": _match, "unlink": _unlink}[action](ctx, obj, before, after, payload)
    replacement = payload.pop("_replacement", None)
    if replacement is not None:
        after = replacement
    join = payload.pop("_join", None)
    link = payload.pop("_link", None)
    if after.length() < 1e-6:
        raise GeometryError("CAD.CURVE.STYLE: the edit would collapse the curve; the curve is unchanged")
    if obj.Mode != "poles":
        # M7 D-B041-4: an information line (the panel's commit report), not a warning: the edit converts it
        payload["note"] = (f"{obj.Label} was interpolated through points; it is now defined by its "
                           f"{after.NbPoles} poles")
    for prop, kind, tip in (("Knots", "App::PropertyFloatList", "Knot values of a pole spline"),
                            ("Mults", "App::PropertyIntegerList", "Knot multiplicities of a pole spline")):
        if not hasattr(obj, prop):
            obj.addProperty(kind, prop, "Curve", tip)
    obj.Mode, obj.Degree = "poles", after.Degree
    obj.Points, obj.Knots, obj.Mults = after.getPoles(), after.getKnots(), after.getMultiplicities()
    links = match_links(obj)
    if link is not None or action == "unlink":
        end_key = link[0] if link is not None else payload["end"]
        if action == "unlink" and end_key not in links:
            raise GeometryError(f"CAD.CURVE.STYLE: the {end_key} of {obj.Name} is not linked to an edge")
        links.pop(end_key, None)
        if link is not None and link[1] is not None:
            links[end_key] = link[1]
        _store_links(obj, links)
        payload["links"] = links
    _recompute(ctx, obj)
    _record(ctx, obj, created=False)
    payload.update(degree=after.Degree, poles=after.NbPoles, deviation_mm=round(_deviation(before, after), 9))
    if not obj.Closed:
        payload["ends"] = {e: _end_report(after, e) for e in STYLE_ENDS}
    if join is not None:
        end, edge, edge_end = join
        achieved = _achieved(obj.Shape.Edges[0], end, edge, edge_end)
        payload["achieved"] = achieved
        want = payload["requested"]
        if CONTINUITY_ORDER.index(achieved["class"]) < CONTINUITY_ORDER.index(want):
            ctx.warnings.append(f"CAD.CURVE.STYLE: asked for {want} at the {end}, the measured join is "
                                f"{achieved['class']} (gap {achieved['gap_mm']} mm, angle "
                                f"{achieved['angle_deg']} deg, curvature jump {achieved['curvature_jump']})")
    payload["comb"] = _comb(after, comb_samples, comb_scale)
    # M7 D-B042-5: the result's control polygon, drawn while an action other than Move poles is previewed
    payload["polygon"] = [[round(c, 9) for c in _t(p)] for p in after.getPoles()]
    ctx.artifacts.append(OperationArtifact(kind="style_spline", payload=payload))


STYLE_HANDLERS = {"CAD.CURVE.STYLE": curve_style}
