# SPDX-License-Identifier: LGPL-2.1-or-later
"""B-spline form of THICKEN's offset skins, so `Shape.Volume` of the output is right (BUG-312, BUG-299).

OCCT integrates a face of `Part::GeomOffsetSurface` with a fixed, low order that ignores the knots of
its basis surface: the Porsche roof at 1 mm reads 4,173,077 mm3 against 4,054,536 mm3 by adaptive
integration and by tessellation (+2.9 %). `Face.toNurbs()` is no cure (degree 14x13, 122 mm off).

An offset surface shares the (u, v) parameterisation of its basis surface, so it can be approximated
over the face's own parameter rectangle and the face rebuilt on the new surface with the SAME pcurves
and trim. The fit is a tensor-product least squares on the knots of the basis surface, refined where
the deviation from the exact offset exceeds `tolerance`; it is measured at points that are not
fitted. A face whose fit does not reach the tolerance, or whose rebuilt face is not valid, is kept as
it was: the caller checks the whole result again and keeps the original solid unless it is right.

Pure kernel code (FoamCAD, Part and numpy are imported where they are used).
"""

from __future__ import annotations

#: A span is split in two where the fit is farther than the tolerance; at most this many rounds.
MAX_ROUNDS = 7
#: Fitted samples per span (the degree + 1 would interpolate; a few more average out noise).
PER_SPAN = 4
#: Hard bound on poles per direction: beyond it the fit is refused.
MAX_POLES = 2500


def _foamcad():
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415
    return FoamApp, Part


def _basis(knots, mults, degree, params):
    """Dense B-spline basis matrix (len(params) x poles) of the clamped knot vector (knots, mults)."""
    import numpy as np  # noqa: PLC0415

    t = np.repeat(np.asarray(knots, float), np.asarray(mults, int))
    n = len(t) - degree - 1
    x = np.asarray(params, float)
    span = np.clip(np.searchsorted(t, x, side="right") - 1, degree, n - 1)
    out = np.zeros((len(x), n))
    b = np.zeros((len(x), degree + 1))
    b[:, 0] = 1.0
    rows = np.arange(len(x))
    for p in range(1, degree + 1):
        saved = np.zeros(len(x))
        nb = np.zeros((len(x), degree + 1))
        for r in range(p):
            right = t[span + r + 1]
            left = t[span + 1 - p + r]
            den = right - left
            safe = np.where(den == 0.0, 1.0, den)
            tmp = np.where(den == 0.0, 0.0, b[:, r] / safe)
            nb[:, r] = saved + (right - x) * tmp
            saved = (x - left) * tmp
        nb[:, p] = saved
        b = nb
    for r in range(degree + 1):
        out[rows, span - degree + r] = b[:, r]
    return out


def _solve(a, b):
    """Least squares a x = b by the normal equations, eliminated inside their band. `a` is a B-spline
    collocation matrix, so a'a is banded (bandwidth = degree); LAPACK's SVD (lstsq) took seconds per solve
    and its threads spin on a busy machine. The caller measures the fit against the exact surface, so a poor
    solve is refused there; a matrix that is not positive definite falls back to lstsq."""
    import numpy as np  # noqa: PLC0415

    m, rhs = a.T @ a, np.array(a.T @ b)
    rows, cols = np.nonzero(m)
    band = int(np.abs(rows - cols).max())
    n = len(m)
    for k in range(n):
        hi = min(k + band + 1, n)
        pivot = m[k, k]
        if not pivot > 0.0:
            return np.linalg.lstsq(a, b, rcond=None)[0]
        factor = m[k + 1:hi, k] / pivot
        m[k + 1:hi, k + 1:hi] -= np.outer(factor, m[k, k + 1:hi])
        rhs[k + 1:hi] -= np.outer(factor, rhs[k])
    for k in range(n - 1, -1, -1):
        hi = min(k + band + 1, n)
        rhs[k] = (rhs[k] - m[k, k + 1:hi] @ rhs[k + 1:hi]) / m[k, k]
    return rhs


def _vectors(grid):
    FoamApp, _ = _foamcad()
    return [[FoamApp.Vector(*map(float, q)) for q in row] for row in grid]


def _axis(surface_knots, surface_mults, degree, lo, hi, cells):
    """Knots/multiplicities of a clamped vector over [lo, hi] from the basis surface's own interior
    knots (kept with their multiplicity), or `cells` equal spans when it has none in the range."""
    inner = [(k, m) for k, m in zip(surface_knots, surface_mults) if lo + 1e-9 < k < hi - 1e-9]
    if not inner:
        inner = [(lo + (hi - lo) * i / cells, 1) for i in range(1, cells)]
    knots = [lo] + [k for k, _ in inner] + [hi]
    mults = [degree + 1] + [min(m, degree) for _, m in inner] + [degree + 1]
    return knots, mults


def _split(knots, mults, spans, degree):
    """Insert the midpoint of every span index in `spans`."""
    new_k, new_m = [knots[0]], [mults[0]]
    for i in range(len(knots) - 1):
        if i in spans:
            new_k.append(0.5 * (knots[i] + knots[i + 1]))
            new_m.append(1)
        new_k.append(knots[i + 1])
        new_m.append(mults[i + 1])
    return new_k, new_m


def _samples(knots, mults, per):
    """Sample parameters: `per` inside every span, plus both ends."""
    out = []
    for a, b in zip(knots[:-1], knots[1:]):
        out += [a + (b - a) * (i + 0.5) / per for i in range(per)]
    return sorted(set([knots[0]] + out + [knots[-1]]))


def _off_grid(knots, per):
    """Parameters between the fitted samples (spans' ends and quarter points): where the fit is measured."""
    out = [knots[-1]]
    for a, b in zip(knots[:-1], knots[1:]):
        out += [a + (b - a) * i / per for i in range(per)]
    return out


def fit_offset_surface(surface, urange, vrange, tolerance):
    """(Part.BSplineSurface, largest deviation) approximating `surface` over the rectangle, in the same
    (u, v) parameters, or (None, reason) when the tolerance is not reached within the pole budget."""
    import numpy as np  # noqa: PLC0415

    _, Part = _foamcad()
    basis = surface.BasisSurface
    if basis.TypeId == "Part::GeomBSplineSurface":
        bu, bv = basis.UDegree, basis.VDegree
        uk, um = list(basis.getUKnots()), list(basis.getUMultiplicities())
        vk, vm = list(basis.getVKnots()), list(basis.getVMultiplicities())
    else:
        bu = bv = 3
        uk, um, vk, vm = [], [], [], []
    du, dv = min(max(bu, 3), 5), min(max(bv, 3), 5)
    (u0, u1), (v0, v1) = urange, vrange
    cells = 1 if uk else 6
    ku, mu = _axis(uk, um, du, u0, u1, cells)
    kv, mv = _axis(vk, vm, dv, v0, v1, cells)
    worst = float("inf")
    for _ in range(MAX_ROUNDS):
        su, sv = _samples(ku, mu, PER_SPAN), _samples(kv, mv, PER_SPAN)
        pts = np.array([[tuple(surface.value(u, v)) for v in sv] for u in su])
        au, av = _basis(ku, mu, du, su), _basis(kv, mv, dv, sv)
        nu, nv = au.shape[1], av.shape[1]
        if nu > MAX_POLES or nv > MAX_POLES:
            return None, f"more than {MAX_POLES} poles needed"
        # separable least squares: A_u C A_v^T = P, solved per coordinate
        tmp = _solve(au, pts.reshape(len(su), -1)).reshape(nu, len(sv), 3)
        poles = _solve(av, tmp.transpose(1, 0, 2).reshape(len(sv), -1))
        poles = poles.reshape(nv, nu, 3).transpose(1, 0, 2)
        # deviation between the fitted samples, per span
        eu, ev = _off_grid(ku, PER_SPAN), _off_grid(kv, PER_SPAN)
        eu = sorted(set(min(max(x, u0), u1) for x in eu + [u0, u1]))
        ev = sorted(set(min(max(x, v0), v1) for x in ev + [v0, v1]))
        exact = np.array([[tuple(surface.value(u, v)) for v in ev] for u in eu])
        along_u = (_basis(ku, mu, du, eu) @ poles.reshape(nu, -1)).reshape(len(eu), nv, 3)
        fit = np.tensordot(along_u, _basis(kv, mv, dv, ev), axes=([1], [1])).transpose(0, 2, 1)
        err = np.linalg.norm(fit - exact, axis=2)
        worst = float(err.max())
        if worst <= tolerance:
            surf = Part.BSplineSurface()
            surf.buildFromPolesMultsKnots(_vectors(poles), mu, mv, ku, kv, False, False, du, dv)
            return surf, worst
        rows, cols = np.nonzero(err > tolerance)
        bad_u = set((np.searchsorted(ku, np.asarray(eu)[np.unique(rows)], side="right") - 1).tolist())
        bad_v = set((np.searchsorted(kv, np.asarray(ev)[np.unique(cols)], side="right") - 1).tolist())
        bad_u = {min(max(i, 0), len(ku) - 2) for i in bad_u}
        bad_v = {min(max(j, 0), len(kv) - 2) for j in bad_v}
        ku, mu = _split(ku, mu, bad_u, du)
        kv, mv = _split(kv, mv, bad_v, dv)
    return None, f"deviation {worst:.3g} mm after {MAX_ROUNDS} refinements"


def refit_face(face, tolerance):
    """(face rebuilt on a B-spline fitted to its offset surface with the same trim, deviation mm), or
    (None, why). The new face looks the same way as `face`."""
    if face.Surface.TypeId != "Part::GeomOffsetSurface":
        return None, "not an offset surface"
    _, Part = _foamcad()
    u0, u1, v0, v1 = face.ParameterRange
    surf, dev = fit_offset_surface(face.Surface, (u0, u1), (v0, v1), tolerance)
    if surf is None:
        return None, dev
    outer = face.OuterWire
    new = Part.Face(surf, outer)
    for wire in face.Wires:
        if not wire.isSame(outer):
            new.addWire(wire)
    new.fix(1e-6, 1e-7, max(tolerance, 1e-6))
    u, v = 0.5 * (u0 + u1), 0.5 * (v0 + v1)
    try:
        if new.normalAt(u, v).dot(face.normalAt(u, v)) < 0:
            new = new.reversed()
    except Exception:  # noqa: BLE001 - a centre outside the face still has a surface normal; keep the orientation
        pass
    return new, dev
