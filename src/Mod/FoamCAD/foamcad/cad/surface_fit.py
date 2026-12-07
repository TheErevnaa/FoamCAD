# SPDX-License-Identifier: LGPL-2.1-or-later
"""B3: pure numeric helpers for surface rebuild and boundary patches (no FoamCAD).

Two jobs:

- *Least-squares B-spline fit* of a sampled surface onto a clamped knot
  vector (``fit_poles``): the engine of Rebuild Surface (pole count and degree
  chosen by the user) and of degree reduction. The fit is a separable tensor
  product, with heavy weights on the boundary rows so the patch keeps its
  boundary to a stated tolerance; the caller measures the deviation.
- *Hermite boundary sum* (``BoundarySum``): a Coons patch whose four boundary
  curves and their cross-boundary first and second derivatives are prescribed
  (G0 / G1 / G2). Boolean-sum construction: ``S = L1 + L2 - P1P2``, which
  reproduces the position and the prescribed cross derivatives on every
  boundary exactly whatever the corner twist data are; the caller fits it with
  ``fit_poles`` and measures the continuity of the result.

numpy is required (FoamCAD ships it).
"""

from __future__ import annotations

import numpy as np

#: Weight of the boundary sample rows/columns in the fit (interior rows weigh 1).
BOUNDARY_WEIGHT = 1.0e4
#: Parameter step of the one-sided differences that give field derivatives.
FIELD_STEP = 0.02


class FitError(ValueError):
    """The requested fit cannot be built; the message says why."""


# ------------------------------------------------------------------ B-spline basis


def uniform_knots(poles: int, degree: int) -> np.ndarray:
    """Clamped uniform knot vector on [0, 1] for *poles* control points."""
    if degree < 1:
        raise FitError(f"degree must be at least 1; got {degree}")
    if poles < degree + 1:
        raise FitError(f"{poles} poles cannot carry degree {degree}; use at least {degree + 1}")
    inner = poles - degree - 1
    return np.array([0.0] * (degree + 1) + [i / (inner + 1) for i in range(1, inner + 1)]
                    + [1.0] * (degree + 1))


def basis_matrix(knots, degree: int, params) -> np.ndarray:
    """N[i, j] = B-spline basis j of *knots* at params[i] (Cox-de Boor; end point closed)."""
    knots = np.asarray(knots, dtype=float)
    n = len(knots) - degree - 1
    out = np.zeros((len(params), n))
    for row, t in enumerate(params):
        t = min(max(float(t), knots[0]), knots[-1])
        span = np.searchsorted(knots, t, side="right") - 1
        span = min(max(span, degree), n - 1)
        values = np.zeros(degree + 1)
        values[0] = 1.0
        left = np.zeros(degree + 1)
        right = np.zeros(degree + 1)
        for j in range(1, degree + 1):
            left[j] = t - knots[span + 1 - j]
            right[j] = knots[span + j] - t
            saved = 0.0
            for r in range(j):
                denominator = right[r + 1] + left[j - r]
                temp = values[r] / denominator if denominator else 0.0
                values[r] = saved + right[r + 1] * temp
                saved = left[j - r] * temp
            values[j] = saved
        out[row, span - degree:span + 1] = values
    return out


def mults_and_knots(knots) -> tuple[list, list]:
    """(distinct knots, multiplicities) of a full knot vector."""
    distinct, mults = [], []
    for k in knots:
        if distinct and abs(k - distinct[-1]) < 1e-12:
            mults[-1] += 1
        else:
            distinct.append(float(k))
            mults.append(1)
    return distinct, mults


def reduced_knots(distinct, mults, degree: int):
    """Knot vector of degree-1 that keeps the continuity of (distinct, mults, degree).

    Ends stay clamped (multiplicity degree); an interior knot of multiplicity m becomes m-1
    (a simple knot disappears).
    """
    new_degree = degree - 1
    out = []
    for index, (k, m) in enumerate(zip(distinct, mults)):
        keep = new_degree + 1 if index in (0, len(distinct) - 1) else m - 1
        out.extend([k] * keep)
    return np.array(out), new_degree


def _weights(count: int) -> np.ndarray:
    w = np.ones(count)
    w[0] = w[-1] = BOUNDARY_WEIGHT
    return w


def fit_poles(samples, ku, du: int, kv, dv: int) -> np.ndarray:
    """Least-squares poles for *samples* (M x N x 3, uniform in [0, 1]^2) on the given knot vectors.

    Boundary rows and columns are weighted so the fit hugs the boundary. Returns (nu, nv, 3).
    """
    q = np.asarray(samples, dtype=float)
    m, n = q.shape[0], q.shape[1]
    tu = np.linspace(0.0, 1.0, m)
    tv = np.linspace(0.0, 1.0, n)
    bu, bv = basis_matrix(ku, du, tu), basis_matrix(kv, dv, tv)
    if bu.shape[1] > m or bv.shape[1] > n:
        raise FitError(f"{bu.shape[1]} x {bv.shape[1]} poles need at least that many samples per direction")
    wu, wv = _weights(m), _weights(n)
    au, av = bu * wu[:, None], bv * wv[:, None]
    poles = np.zeros((bu.shape[1], bv.shape[1], 3))
    for c in range(3):
        rhs = (q[:, :, c] * wu[:, None]) * wv[None, :]
        left = np.linalg.lstsq(au, rhs, rcond=None)[0]            # nu x N
        poles[:, :, c] = np.linalg.lstsq(av, left.T, rcond=None)[0].T
    return poles


def evaluate(poles, ku, du, kv, dv, tu, tv) -> np.ndarray:
    """The fitted surface at the parameter grid tu x tv (arrays in [0, 1])."""
    bu, bv = basis_matrix(ku, du, tu), basis_matrix(kv, dv, tv)
    return np.einsum("ia,abc,jb->ijc", bu, poles, bv)


# ------------------------------------------------------------------ Hermite boundary sum


def hermite(order: int, t: float) -> list:
    """Hermite basis of the given order on [0, 1]: [value0, d0, dd0, value1, d1, dd1] for order 2,
    [value0, d0, value1, d1] for order 1, [value0, value1] for order 0."""
    t2, t3, t4, t5 = t * t, t ** 3, t ** 4, t ** 5
    if order == 0:
        return [1.0 - t, t]
    if order == 1:
        return [2 * t3 - 3 * t2 + 1, t3 - 2 * t2 + t, -2 * t3 + 3 * t2, t3 - t2]
    return [1 - 10 * t3 + 15 * t4 - 6 * t5, t - 6 * t3 + 8 * t4 - 3 * t5,
            0.5 * t2 - 1.5 * t3 + 1.5 * t4 - 0.5 * t5, 10 * t3 - 15 * t4 + 6 * t5,
            -4 * t3 + 7 * t4 - 3 * t5, 0.5 * t3 - t4 + 0.5 * t5]


def _slots(order: int) -> list:
    """(end, derivative order) of every Hermite basis slot, in `hermite` order."""
    if order == 0:
        return [(0, 0), (1, 0)]
    if order == 1:
        return [(0, 0), (0, 1), (1, 0), (1, 1)]
    return [(0, 0), (0, 1), (0, 2), (1, 0), (1, 1), (1, 2)]


def field_derivative(fn, t: float, order: int, h: float = FIELD_STEP):
    """d^order fn / dt^order at t = 0 or 1 by one-sided differences (fn: t -> ndarray)."""
    if order == 0:
        return fn(t)
    s = 1.0 if t < 0.5 else -1.0
    f = [fn(t + s * h * k) for k in range(4)]
    if order == 1:
        return s * (-11 * f[0] + 18 * f[1] - 9 * f[2] + 2 * f[3]) / (6 * h)
    return (2 * f[0] - 5 * f[1] + 4 * f[2] - f[3]) / (h * h)


class BoundarySum:
    """Boundary-sum patch S(u, v) of four boundary curves with cross-boundary Hermite data.

    *v_fields*: callables ``fn(order, u)`` -> 3-vector for the two curves that run along u
    (``(low, high)`` = at v = 0 and v = 1): ``fn(0, u)`` the curve point, ``fn(1, u)`` the
    cross derivative dS/dv, ``fn(2, u)`` d2S/dv2. *u_fields* the same for the curves that run
    along v (at u = 0 and u = 1). *orders* = (u_order, v_order): the highest Hermite order used in
    each direction (0 linear blend, 1 tangent, 2 curvature).
    """

    def __init__(self, v_fields, u_fields, orders):
        self.v_fields, self.u_fields = v_fields, u_fields
        self.order_u, self.order_v = orders

    def _data(self, fields, order, t):
        """[X_slot(t)] for the slots of *order*: end 0/1 field, derivative k."""
        return [np.asarray(fields[end](k, t), dtype=float) for end, k in _slots(order)]

    def grid(self, m: int, n: int) -> np.ndarray:
        """S on a uniform m x n grid of [0, 1]^2 -> (m, n, 3)."""
        tu, tv = np.linspace(0, 1, m), np.linspace(0, 1, n)
        ov, ou = self.order_v, self.order_u
        sv, su = _slots(ov), _slots(ou)
        hv = np.array([hermite(ov, t) for t in tv])          # n x slots_v
        hu = np.array([hermite(ou, t) for t in tu])          # m x slots_u
        xa = np.array([self._data(self.v_fields, ov, t) for t in tu])  # m x slots_v x 3 (fields along u)
        yb = np.array([self._data(self.u_fields, ou, t) for t in tv])  # n x slots_u x 3 (fields along v)
        l1 = np.einsum("ja,iac->ijc", hv, xa)
        l2 = np.einsum("ib,jbc->ijc", hu, yb)
        # P1P2: apply the v-projector to L2, whose v-derivatives at the ends come from the u fields.
        corner = np.zeros((len(sv), len(su), 3))
        for a, (end_v, k) in enumerate(sv):
            for b, (end_u, kk) in enumerate(su):
                fn = self.u_fields[end_u]
                exact = getattr(fn, "exact", None)
                if exact is not None and kk == 0:
                    corner[a, b] = exact(k, float(end_v))   # the side curve's own derivatives
                else:
                    corner[a, b] = field_derivative(lambda t, fn=fn, kk=kk: np.asarray(fn(kk, t), dtype=float),
                                                    float(end_v), k)
        both = np.einsum("ja,ib,abc->ijc", hv, hu, corner)
        return l1 + l2 - both
