# SPDX-License-Identifier: LGPL-2.1-or-later
"""SF-7: rational blend sections for ``CAD.SURFACE.BLEND`` -- conic and rolling ball.

The Hermite blend in ``blend.py`` is polynomial: its cross-section is a cubic
or quintic, so its fullness is set only by the tangent lengths. Two further
sections are rational, and both reduce to one pole row per station with a
weight per pole:

- **Conic.** Degree 3, weights ``(1, w, w, 1)``. With the tangent lines
  meeting at ``T`` this is the degree-elevated conic arc ``P0, T, P1`` with
  middle weight ``w0 = rho / (1 - rho)``: ``rho`` 0.5 is a parabola, below it
  a flatter section, above it a fuller one. The two inner poles sit on the two
  tangent lines, so the blend is G1 to both faces even when the lines are
  skew; the section is an exact conic where they meet.
- **Rolling ball.** Degree 2, poles ``(pa, T, pb)``, weights
  ``(1, cos(half), 1)``: the exact circular arc of a ball of the given radius
  touching both faces at ``pa`` and ``pb``. ``T`` is where the two tangents
  to the ball meet.

The surface is built in homogeneous coordinates: the weighted poles and the
weights are interpolated along the edges as two B-spline curves with the same
knots, so a row's weights may change from station to station (variable
section, an arc whose angle changes).

The pure helpers have no FoamCAD dependency and are unit-tested.
"""

from __future__ import annotations

import math

#: ``rho`` bounds: 0 and 1 are the straight line and the two tangent lines.
RHO_MIN, RHO_MAX = 0.05, 0.95
#: A rolling-ball arc this close to a half turn has no tangent intersection.
MIN_HALF_COS = 0.05


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def _mul(a, s):
    return tuple(x * s for x in a)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _norm(a):
    return math.sqrt(_dot(a, a))


def lerp(a: float, b: float, f: float) -> float:
    return a + (b - a) * f


def conic_weight(rho: float) -> float:
    """Middle weight of the conic whose shoulder sits at ``rho`` of the way to the tangent point."""
    return rho / (1.0 - rho)


def tangent_lengths(p0, d0, p1, d1, gap):
    """(s, t, met): how far along d0 from p0 and d1 from p1 the tangent lines meet.

    ``met`` is False when the lines are (nearly) parallel or meet behind either
    point; the lengths are then half the gap, so the section is still defined.
    """
    w = _sub(p0, p1)
    b, d, e = _dot(d0, d1), _dot(d0, w), _dot(d1, w)
    denom = 1.0 - b * b
    if denom > 1e-9:
        s = (b * e - d) / denom
        t = (e - b * d) / denom
        if s > 1e-9 and t > 1e-9:
            return s, t, True
    return gap / 2.0, gap / 2.0, False


def conic_row(p0, d0, p1, d1, rho):
    """(poles, weights) of the degree-3 conic section from p0 to p1."""
    gap = _norm(_sub(p1, p0))
    s, t, met = tangent_lengths(p0, d0, p1, d1, gap)
    w = conic_weight(rho)
    lam = 2.0 * w / (1.0 + 2.0 * w)
    omega = (1.0 + 2.0 * w) / 3.0
    return ([tuple(p0), _add(p0, _mul(d0, s * lam)), _add(p1, _mul(d1, t * lam)), tuple(p1)],
            [1.0, omega, omega, 1.0], met)


def arc_row(centre, pa, pb):
    """(poles, weights) of the circular arc from pa to pb about `centre` (degree 2)."""
    ua, ub = _sub(pa, centre), _sub(pb, centre)
    ra, rb = _norm(ua), _norm(ub)
    ua, ub = _mul(ua, 1.0 / ra), _mul(ub, 1.0 / rb)
    bis = _add(ua, ub)
    if _norm(bis) < 1e-9:
        raise ValueError("the contacts are opposite each other")
    bis = _mul(bis, 1.0 / _norm(bis))
    cos_half = _dot(ua, bis)
    if cos_half < MIN_HALF_COS:
        raise ValueError("the arc between the contacts is nearly a half turn")
    radius = 0.5 * (ra + rb)
    tip = _add(centre, _mul(bis, radius / cos_half))
    return [tuple(pa), tip, tuple(pb)], [1.0, cos_half, 1.0]


def homogeneous(rows, weights):
    """Per station: the weighted poles and the weights (the two interpolated channels)."""
    return ([[_mul(p, w) for p, w in zip(row, ws)] for row, ws in zip(rows, weights)],
            [list(ws) for ws in weights])


def rational_skin(rows, weights, fractions):
    """The NURBS face through pole rows `rows[station][pole]` with `weights[station][pole]`.

    The first and last pole columns are the two boundary curves, interpolated
    through the stations; the rows' weights vary freely along the edge.
    """
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    weighted, plain = homogeneous(rows, weights)
    across = len(rows[0]) - 1
    top, bottom = [], []
    for k in range(across + 1):
        a = Part.BSplineCurve()
        a.interpolate(Points=[FoamApp.Vector(*w[k]) for w in weighted], Parameters=fractions)
        b = Part.BSplineCurve()
        # y = the station fraction keeps the points distinct (equal weights would coincide);
        # only the x of the resulting poles, the weight, is read.
        b.interpolate(Points=[FoamApp.Vector(ws[k], f, 0.0) for ws, f in zip(plain, fractions)],
                      Parameters=fractions)
        top.append(a)
        bottom.append(b)
    first = top[0]
    top_poles, bottom_poles = [c.getPoles() for c in top], [c.getPoles() for c in bottom]
    poles, grid = [], []
    for i in range(first.NbPoles):
        row_w = [bottom_poles[k][i].x for k in range(across + 1)]
        if min(row_w) <= 1e-9:
            raise ValueError("the section weights interpolate to a non-positive weight; use more stations")
        grid.append(row_w)
        poles.append([top_poles[k][i] * (1.0 / row_w[k]) for k in range(across + 1)])
    surface = Part.BSplineSurface()
    surface.buildFromPolesMultsKnots(poles, first.getMultiplicities(), [across + 1] * 2,
                                     first.getKnots(), [0.0, 1.0], False, False,
                                     first.Degree, across, grid)
    return surface.toShape()
