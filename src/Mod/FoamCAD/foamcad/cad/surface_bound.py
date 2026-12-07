# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-28 / RG7: a certified upper bound on the distance between two faces.

The SM-33 deviation and the RG7 prototype both *sample*: every sampled distance
is realised on the surface, so their maximum is a lower bound on the Hausdorff
distance and never an upper one. This module produces the upper bound.

**The argument.** Bring both faces to B-splines on the unit square, with the
same degrees, knot vectors and weights. Then for every parameter q

    S(q) - Y(q) = sum_ij w_ij (P_ij - Q_ij) N_i(u) N_j(v) / sum_ij w_ij N_i N_j

is a convex combination of the pole differences (positive weights, a partition
of unity), so ``|S(q) - Y(q)| <= max_ij |P_ij - Q_ij|``. Because both faces are
the images of the whole unit square, q -> q pairs every point of one face with a
point of the other, so that maximum bounds the two-sided Hausdorff distance.
Inserting knots into both (they stay compatible) does not change either surface
and drives the pole maximum down to ``max_q |S(q) - Y(q)|`` at second order.

**What it costs to be certified.** The bound holds only where its premises do,
so the classes are explicit and everything else is refused with the reason
(``BoundUnavailable``):

- each face covers its whole parameter rectangle: one wire, and every edge's
  parameter-space curve runs along the rectangle's border (trimmed faces are
  not certified). Areas are not compared: GProp's area of a rational face is
  off by ~6e-5 relative, which would refuse a cylinder (BUG-133's cause);
- its surface converts to a B-spline exactly: B-spline, Bezier, extrusion,
  revolution, or analytic (offset and other approximated surfaces are not);
- after compatibilisation the weights agree (non-rational faces always do;
  rational faces of different weighting are not certified).

The bound is a property of the chosen pairing q -> q. Of the eight ways to lay
one unit square on the other, the one whose corners match best is used; any of
them is valid. Two faces with very different parametrisations get a valid but
loose bound, and the report says so through ``correspondence_max_mm`` -- the
sampled maximum of ``|S(q) - Y(q)|``, which the bound can never get below.

The top half is pure arithmetic on lists (``Test/test_surface_bound.py``); the
kernel half is checked by ``Test/rg7_nurbs_check.py`` under FoamCADCmd.
"""

from __future__ import annotations

import math

#: Surface types whose B-spline conversion is exact.
CERTIFIED_SURFACES = frozenset({
    "BSplineSurface", "BezierSurface", "SurfaceOfExtrusion", "SurfaceOfRevolution",
    "Plane", "Cylinder", "Cone", "Sphere", "Toroid",
})
#: A pcurve point is on the rectangle's border within this fraction of its size.
BORDER_FRACTION = 1e-7
#: Floating-point allowance added to the pole maximum: the elevated and refined
#: nets are recomputed in double precision, so the bound is certified up to it.
ROUNDING_MM = 1e-9
#: Knot-refinement rounds, and the pole count at which refinement stops.
MAX_ROUNDS = 6
MAX_POLES = 40000
#: Sampling grid for the correspondence maximum (the bound's floor).
GRID = 17


class BoundUnavailable(ValueError):
    """The faces are outside the certified classes; the message says which premise failed."""


# ------------------------------------------------------------------ pure part


def reflect_knots(knots, mults):
    """Knots and multiplicities of the same basis run backwards (u -> lo + hi - u)."""
    lo, hi = knots[0], knots[-1]
    return [lo + hi - k for k in reversed(knots)], list(reversed(mults))


def transform_net(net: dict, transpose: bool, rev_u: bool, rev_v: bool) -> dict:
    """The net of the same surface with u/v exchanged and/or reversed.

    ``net`` holds poles and weights (rows along u), u/v knots, multiplicities and
    degrees. Exchange happens first, then reversal, so (True, True, False)
    reverses the new u, which was the old v.
    """
    poles = [list(row) for row in net["poles"]]
    weights = [list(row) for row in net["weights"]]
    out = dict(net)
    if transpose:
        poles = [list(col) for col in zip(*poles)]
        weights = [list(col) for col in zip(*weights)]
        out.update(uknots=net["vknots"], umults=net["vmults"], udeg=net["vdeg"],
                   vknots=net["uknots"], vmults=net["umults"], vdeg=net["udeg"])
    if rev_u:
        poles.reverse()
        weights.reverse()
        out["uknots"], out["umults"] = reflect_knots(out["uknots"], out["umults"])
    if rev_v:
        poles = [row[::-1] for row in poles]
        weights = [row[::-1] for row in weights]
        out["vknots"], out["vmults"] = reflect_knots(out["vknots"], out["vmults"])
    out["poles"], out["weights"] = poles, weights
    return out


#: The eight ways to lay one unit square on another: (exchange, reverse u, reverse v).
ORIENTATIONS = [(t, ru, rv) for t in (False, True) for ru in (False, True) for rv in (False, True)]


def corners_of(transpose: bool, rev_u: bool, rev_v: bool):
    """Where each unit-square corner (u, v) of the transformed surface came from."""
    out = []
    for u, v in ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0)):
        a = 1.0 - u if rev_u else u
        b = 1.0 - v if rev_v else v
        out.append((b, a) if transpose else (a, b))
    return out


def knot_insertions(knots_a, mults_a, knots_b, mults_b, tol=1e-12):
    """Knots to add to each net so both end with the same knot vector.

    Returns ``(to_a, to_b)``, each a list of (knot, extra multiplicity). The
    target multiplicity at a knot is the larger of the two.
    """
    merged: list[list] = []  # [knot, mult_a, mult_b]
    for knots, mults, slot in ((knots_a, mults_a, 1), (knots_b, mults_b, 2)):
        for k, m in zip(knots, mults):
            for entry in merged:
                if abs(entry[0] - k) <= tol:
                    entry[slot] = max(entry[slot], m)
                    break
            else:
                entry = [k, 0, 0]
                entry[slot] = m
                merged.append(entry)
    to_a = [(k, mb - ma) for k, ma, mb in merged if mb > ma]
    to_b = [(k, ma - mb) for k, ma, mb in merged if ma > mb]
    return to_a, to_b


def midpoints(knots):
    """The midpoint of every non-empty knot span."""
    return [(a + b) / 2.0 for a, b in zip(knots, knots[1:]) if b - a > 1e-12]


def pole_bound(poles_a, poles_b) -> float:
    """``max_ij |P_ij - Q_ij|`` over two nets of the same shape."""
    worst = 0.0
    for row_a, row_b in zip(poles_a, poles_b, strict=True):
        for p, q in zip(row_a, row_b, strict=True):
            worst = max(worst, math.dist(p, q))
    return worst


def weights_agree(weights_a, weights_b, rel=1e-12) -> bool:
    """Whether two weight nets are equal, up to one common scale factor."""
    scale = weights_b[0][0] / weights_a[0][0]
    return all(abs(wa * scale - wb) <= rel * abs(wb)
               for ra, rb in zip(weights_a, weights_b, strict=True)
               for wa, wb in zip(ra, rb, strict=True))


# ---------------------------------------------------------------- kernel part


def _net(surface) -> dict:
    return {
        "poles": [[(p.x, p.y, p.z) for p in row] for row in surface.getPoles()],
        "weights": [list(row) for row in surface.getWeights()],
        "uknots": list(surface.getUKnots()), "umults": list(surface.getUMultiplicities()),
        "vknots": list(surface.getVKnots()), "vmults": list(surface.getVMultiplicities()),
        "udeg": surface.UDegree, "vdeg": surface.VDegree,
    }


def _build(net: dict):
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    surface = Part.BSplineSurface()
    surface.buildFromPolesMultsKnots(
        [[FoamApp.Vector(*p) for p in row] for row in net["poles"]],
        net["umults"], net["vmults"], net["uknots"], net["vknots"],
        False, False, net["udeg"], net["vdeg"], net["weights"])
    return surface


def _covers_rectangle(face) -> bool:
    """Whether every edge of ``face`` runs along the border of its parameter box."""
    u0, u1, v0, v1 = face.ParameterRange
    tol = BORDER_FRACTION * max(u1 - u0, v1 - v0)
    for edge in face.Edges:
        pcurve = face.curveOnSurface(edge)
        if pcurve is None:
            return False
        curve, first, last = pcurve
        for k in range(9):
            p = curve.value(first + (last - first) * k / 8)
            if (min(abs(p.x - u0), abs(p.x - u1)) > tol
                    and min(abs(p.y - v0), abs(p.y - v1)) > tol):
                return False
    return True


def _clamped(surface) -> bool:
    """End knots of both directions carry multiplicity degree + 1."""
    return all(m[0] == deg + 1 and m[-1] == deg + 1
               for m, deg in ((surface.getUMultiplicities(), surface.UDegree),
                              (surface.getVMultiplicities(), surface.VDegree)))


def unit_square(face, role: str):
    """The face as a non-periodic B-spline on [0, 1]^2, or BoundUnavailable."""
    kind = type(face.Surface).__name__
    if kind not in CERTIFIED_SURFACES:
        raise BoundUnavailable(
            f"the {role} face is a {kind}, whose B-spline conversion is not exact; "
            f"certified classes are {', '.join(sorted(CERTIFIED_SURFACES))}")
    if len(face.Wires) != 1:
        raise BoundUnavailable(f"the {role} face has {len(face.Wires) - 1} hole(s); "
                               f"only faces covering their whole parameter rectangle are certified")
    converted = face if kind == "BSplineSurface" else face.toNurbs().Faces[0]
    surface = converted.Surface.copy()
    if type(surface).__name__ != "BSplineSurface":
        raise BoundUnavailable(f"the {role} face did not convert to a B-spline")
    if surface.isUPeriodic():
        surface.setUNotPeriodic()
    if surface.isVPeriodic():
        surface.setVNotPeriodic()
    u0, u1, v0, v1 = converted.ParameterRange
    b = surface.bounds()
    u0, u1, v0, v1 = max(u0, b[0]), min(u1, b[1]), max(v0, b[2]), min(v1, b[3])
    if (u0, u1, v0, v1) != tuple(b) or not _clamped(surface):
        # P24-W7X8-003: a periodic net made non-periodic keeps unclamped ends; segmenting clamps them, else the
        # common-basis knot insertion at 0 and 1 is refused by the kernel
        surface.segment(u0, u1, v0, v1)
    if not _clamped(surface):
        raise BoundUnavailable(f"the {role} face's B-spline net could not be clamped at its borders")
    if not _covers_rectangle(converted):
        raise BoundUnavailable(
            f"the {role} face is trimmed (its boundary leaves the border of its "
            f"parameter rectangle); only untrimmed faces are certified")
    surface.scaleKnotsToBounds(0.0, 1.0, 0.0, 1.0)
    return surface


def _orient(a, b):
    """``b`` re-laid on ``a``'s unit square, choosing the best-matching corners."""
    a_corners = [a.value(u, v) for u, v in ((0, 0), (1, 0), (0, 1), (1, 1))]
    best = None
    for orientation in ORIENTATIONS:
        gap = max((a_corners[i] - b.value(*src)).Length
                  for i, src in enumerate(corners_of(*orientation)))
        if best is None or gap < best[0]:
            best = (gap, orientation)
    orientation = best[1]
    if orientation == (False, False, False):
        return b, orientation
    return _build(transform_net(_net(b), *orientation)), orientation


def _insert(surface, direction: str, items) -> None:
    for knot, extra in items:
        getattr(surface, f"insert{direction}Knot")(knot, extra, 1e-12)


def _compatible(a, b) -> None:
    udeg, vdeg = max(a.UDegree, b.UDegree), max(a.VDegree, b.VDegree)
    a.increaseDegree(udeg, vdeg)
    b.increaseDegree(udeg, vdeg)
    for d in ("U", "V"):
        to_a, to_b = knot_insertions(
            getattr(a, f"get{d}Knots")(), getattr(a, f"get{d}Multiplicities")(),
            getattr(b, f"get{d}Knots")(), getattr(b, f"get{d}Multiplicities")())
        _insert(a, d, to_a)
        _insert(b, d, to_b)


def _correspondence_max(a, b) -> float:
    n = GRID - 1
    return max((a.value(i / n, j / n) - b.value(i / n, j / n)).Length
               for i in range(GRID) for j in range(GRID))


def certified_bound(face_a, face_b, *, goal_mm: float | None = None) -> dict:
    """An upper bound on the Hausdorff distance between two faces.

    Refines until the bound is within ``goal_mm`` (when given), within 2 % of
    the correspondence maximum, or the round/pole limits are reached; the bound
    is valid at every stage. Raises ``BoundUnavailable`` outside the classes.
    """
    a = unit_square(face_a, "original")
    b = unit_square(face_b, "replacement")
    b, orientation = _orient(a, b)
    try:
        _compatible(a, b)
    except Exception as exc:  # noqa: BLE001 - P24-W7X8-003: a kernel refusal is no bound, never a raw error
        raise BoundUnavailable(f"the two nets could not be made compatible ({exc})") from None
    if (a.NbUPoles, a.NbVPoles) != (b.NbUPoles, b.NbVPoles):
        raise BoundUnavailable("the two nets could not be made compatible")
    if not weights_agree(a.getWeights(), b.getWeights()):
        raise BoundUnavailable(
            "the faces are rational with different weights; only faces whose weights "
            "agree after compatibilisation (non-rational faces always do) are certified")
    floor = _correspondence_max(a, b)
    rounds = 0
    while True:
        bound = pole_bound(_net(a)["poles"], _net(b)["poles"]) + ROUNDING_MM
        if goal_mm is not None and (bound <= goal_mm or floor > goal_mm):
            break
        if bound <= floor * 1.02 + ROUNDING_MM:
            break
        if rounds >= MAX_ROUNDS or a.NbUPoles * a.NbVPoles * 4 > MAX_POLES:
            break
        for d in ("U", "V"):
            items = [(k, 1) for k in midpoints(getattr(a, f"get{d}Knots")())]
            _insert(a, d, items)
            _insert(b, d, items)
        rounds += 1
    return {
        "method": ("control-net difference of the two faces on a common B-spline basis "
                   "(convex-hull property); valid for the two-sided Hausdorff distance"),
        "certified": True,
        "bound_mm": bound,
        "correspondence_max_mm": floor,
        "orientation": {"exchange_uv": orientation[0], "reverse_u": orientation[1],
                        "reverse_v": orientation[2]},
        "degrees": [a.UDegree, a.VDegree],
        "poles": [a.NbUPoles, a.NbVPoles],
        "refinement_rounds": rounds,
        "rounding_mm": ROUNDING_MM,
    }
