# SPDX-License-Identifier: LGPL-2.1-or-later
"""P2.1 / IO-1: plain 2D geometry for the DXF importer (pure Python, no FoamCAD).

Three primitive kinds cover every supported DXF entity once it is in the XY plane:

- ``L``  line segment ``a -> b``;
- ``E``  elliptic arc ``c + u cos t + v sin t`` for ``t0 <= t <= t1`` (circles and arcs are the case
  ``|u| = |v|``, ``u . v = 0``; a full loop has ``t1 - t0 = 2 pi``). ``u`` and ``v`` are conjugate
  semi-diameters, which is what lets any affine map (a non-uniform block scale, a mirror) act on the
  parameters directly instead of needing a special case per entity;
- ``S``  clamped B-spline (poles, optional weights, knot vector) or, when the file stored only fit points,
  an interpolating spline through ``fit``.
"""

from __future__ import annotations

import math

TAU = 2.0 * math.pi


class Prim:
    """One 2D primitive. Plain attributes; see the module docstring for the kinds."""

    __slots__ = ("kind", "layer", "a", "b", "c", "u", "v", "t0", "t1", "degree", "knots", "poles", "weights",
                 "fit", "tag")

    def __init__(self, kind, layer="0", **fields):
        self.kind = kind
        self.layer = layer
        for name in self.__slots__[2:]:
            setattr(self, name, fields.get(name))

    def copy(self, **changes):
        clone = Prim(self.kind, self.layer)
        for name in self.__slots__[2:]:
            setattr(clone, name, getattr(self, name))
        for name, value in changes.items():
            setattr(clone, name, value)
        return clone

    def __repr__(self):
        return "Prim(%s, %s)" % (self.kind, ", ".join("%s=%r" % (n, getattr(self, n)) for n in self.__slots__[2:]
                                                      if getattr(self, n) is not None))


# ------------------------------------------------------------------ 3D affine matrices (rows of 4)

IDENTITY = ((1.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0))


def mat_mul(m, n):
    rows = []
    for r in range(3):
        row = [sum(m[r][k] * n[k][c] for k in range(3)) for c in range(3)]
        row.append(sum(m[r][k] * n[k][3] for k in range(3)) + m[r][3])
        rows.append(tuple(row))
    return tuple(rows)


def apply_point(m, p):
    return tuple(m[r][0] * p[0] + m[r][1] * p[1] + m[r][2] * p[2] + m[r][3] for r in range(3))


def apply_vector(m, p):
    return tuple(m[r][0] * p[0] + m[r][1] * p[1] + m[r][2] * p[2] for r in range(3))


def translation(x, y, z=0.0):
    return ((1.0, 0.0, 0.0, x), (0.0, 1.0, 0.0, y), (0.0, 0.0, 1.0, z))


def scaling(sx, sy, sz):
    return ((sx, 0.0, 0.0, 0.0), (0.0, sy, 0.0, 0.0), (0.0, 0.0, sz, 0.0))


def rotation_z(degrees):
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return ((c, -s, 0.0, 0.0), (s, c, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a):
    n = math.sqrt(sum(x * x for x in a))
    return tuple(x / n for x in a) if n else a


def ocs_matrix(normal):
    """OCS -> WCS by the DXF Arbitrary Axis Algorithm (columns are the OCS x, y and z axes)."""
    n = _unit(tuple(normal))
    if abs(n[0]) < 1.0 / 64.0 and abs(n[1]) < 1.0 / 64.0:
        ax = _unit(_cross((0.0, 1.0, 0.0), n))
    else:
        ax = _unit(_cross((0.0, 0.0, 1.0), n))
    ay = _cross(n, ax)
    return tuple((ax[r], ay[r], n[r], 0.0) for r in range(3))


# ------------------------------------------------------------------ B-spline evaluation


def _span(prim, t):
    p = prim.degree
    knots = prim.knots
    n = len(prim.poles) - 1
    if t >= knots[n + 1]:
        return n
    low, high = p, n + 1
    while high - low > 1:
        mid = (low + high) // 2
        if t < knots[mid]:
            high = mid
        else:
            low = mid
    return low


def spline_domain(prim):
    return prim.knots[prim.degree], prim.knots[len(prim.poles)]


def spline_point(prim, t):
    """Point of a clamped (rational) B-spline at parameter t, by de Boor in homogeneous coordinates."""
    p = prim.degree
    k = _span(prim, t)
    weights = prim.weights or [1.0] * len(prim.poles)
    d = [(prim.poles[j][0] * weights[j], prim.poles[j][1] * weights[j], weights[j])
         for j in range(k - p, k + 1)]
    knots = prim.knots
    for r in range(1, p + 1):
        for j in range(p, r - 1, -1):
            denom = knots[j + 1 + k - r] - knots[j + k - p]
            alpha = 0.0 if denom == 0 else (t - knots[j + k - p]) / denom
            d[j] = tuple((1.0 - alpha) * d[j - 1][i] + alpha * d[j][i] for i in range(3))
    w = d[p][2]
    return (d[p][0] / w, d[p][1] / w)


# ------------------------------------------------------------------ queries


def endpoints(prim):
    """(start, end) of a primitive; equal points for a closed loop."""
    if prim.kind == "L":
        return prim.a, prim.b
    if prim.kind == "E":
        return _ellipse_point(prim, prim.t0), _ellipse_point(prim, prim.t1)
    if prim.fit and not prim.poles:
        return tuple(prim.fit[0]), tuple(prim.fit[-1])
    lo, hi = spline_domain(prim)
    return spline_point(prim, lo), spline_point(prim, hi)


def _ellipse_point(prim, t):
    ct, st = math.cos(t), math.sin(t)
    return (prim.c[0] + prim.u[0] * ct + prim.v[0] * st, prim.c[1] + prim.u[1] * ct + prim.v[1] * st)


def is_full_loop(prim):
    return prim.kind == "E" and abs((prim.t1 - prim.t0) - TAU) < 1e-9


def is_circle_like(prim, rel=1e-9):
    """|u| = |v| and u perpendicular to v."""
    lu, lv = math.hypot(*prim.u), math.hypot(*prim.v)
    if lu == 0 or lv == 0:
        return False
    return abs(lu - lv) <= rel * max(lu, lv) and abs(prim.u[0] * prim.v[0] + prim.u[1] * prim.v[1]) <= rel * lu * lv


def sample(prim, n=24):
    """n + 1 points along the primitive from start to end (a closed loop returns to its start)."""
    n = max(1, int(n))
    if prim.kind == "L":
        return [(prim.a[0] + (prim.b[0] - prim.a[0]) * i / n, prim.a[1] + (prim.b[1] - prim.a[1]) * i / n)
                for i in range(n + 1)]
    if prim.kind == "E":
        return [_ellipse_point(prim, prim.t0 + (prim.t1 - prim.t0) * i / n) for i in range(n + 1)]
    if prim.fit and not prim.poles:
        return [tuple(p) for p in prim.fit]
    lo, hi = spline_domain(prim)
    return [spline_point(prim, lo + (hi - lo) * i / n) for i in range(n + 1)]


def length_estimate(prim):
    pts = sample(prim, 16)
    return sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def reverse(prim):
    """The same curve traversed the other way (only the sampling order matters downstream)."""
    return [tuple(p) for p in reversed(sample(prim, 24))]


# ------------------------------------------------------------------ 2D affine on primitives


def transform2d(prim, a, b, c, d, e, f):
    """New primitive under x' = a x + b y + e, y' = c x + d y + f. Curves stay exact."""

    def pt(p):
        return (a * p[0] + b * p[1] + e, c * p[0] + d * p[1] + f)

    def vec(p):
        return (a * p[0] + b * p[1], c * p[0] + d * p[1])

    if prim.kind == "L":
        return prim.copy(a=pt(prim.a), b=pt(prim.b))
    if prim.kind == "E":
        return prim.copy(c=pt(prim.c), u=vec(prim.u), v=vec(prim.v))
    return prim.copy(poles=[pt(p) for p in prim.poles] if prim.poles else prim.poles,
                     fit=[pt(p) for p in prim.fit] if prim.fit else prim.fit)


def translate2d(prim, dx, dy):
    return transform2d(prim, 1.0, 0.0, 0.0, 1.0, dx, dy)


def scale2d(prim, s):
    return transform2d(prim, s, 0.0, 0.0, s, 0.0, 0.0)


def normalize_ellipse(prim):
    """(center, major_vec, minor_len, t0, t1) with a CCW parametrisation along the principal axes.

    Mirrors flip the orientation of (u, v); the arc is then re-expressed counter-clockwise, which is
    the only direction Sketcher's ellipse arcs have. Then the parameter is shifted so that t = 0 lies on
    the major axis.
    """
    u, v, t0, t1 = prim.u, prim.v, prim.t0, prim.t1
    if u[0] * v[1] - u[1] * v[0] < 0:
        v = (-v[0], -v[1])
        t0, t1 = -t1, -t0
    uu = u[0] * u[0] + u[1] * u[1]
    vv = v[0] * v[0] + v[1] * v[1]
    uv = u[0] * v[0] + u[1] * v[1]
    shift = 0.5 * math.atan2(2.0 * uv, uu - vv)
    cs, sn = math.cos(shift), math.sin(shift)
    major = (u[0] * cs + v[0] * sn, u[1] * cs + v[1] * sn)
    minor = (-u[0] * sn + v[0] * cs, -u[1] * sn + v[1] * cs)
    if math.hypot(*major) < math.hypot(*minor):
        # swap axes: rotate the parameter by a quarter turn
        major, minor = minor, (-major[0], -major[1])
        shift += math.pi / 2.0
    return prim.c, major, math.hypot(*minor), t0 - shift, t1 - shift


def polygon_area(points):
    return 0.5 * sum(points[i][0] * points[(i + 1) % len(points)][1]
                     - points[(i + 1) % len(points)][0] * points[i][1] for i in range(len(points)))


def point_in_polygon(point, polygon):
    x, y = point
    inside = False
    for i in range(len(polygon)):
        x0, y0 = polygon[i]
        x1, y1 = polygon[(i + 1) % len(polygon)]
        if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / (y1 - y0) + x0:
            inside = not inside
    return inside
