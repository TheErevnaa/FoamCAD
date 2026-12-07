# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-922: the exact full round when the side faces are curved (a rolling ball in three dimensions).

The planar and tapered cases of ``section_blend`` have a closed form (a cylinder or a cone). Curved
side faces do not: the ball that touches the planar centre face and both sides has no straight line
of centres. It is found station by station instead.

At a station along the side edge A the plane Sigma is normal to the edge. The ball's centre is
``c = p + a e1 - r n`` (p the edge point, e1 the direction in the centre face towards edge B, n the
centre face's outward normal): it touches the centre face by construction, and ``dist_A(c) = r``,
``dist_B(c) = r`` are two equations in the two unknowns (a, r), solved by Newton's method with
exact distances to the side surfaces (``solve_station``). The contact points of that ball are the
nearest points of the two side surfaces and the point ``c + r n`` on the centre face.

The material the round removes next to side A lies between the ball and the corner. Its section is
the planar region bounded by the ball's arc (contact point -> apex), the tangent line to the ball at
the contact point (it lies in the side's tangent plane, so it runs outside a convex side) and the
line in the centre face's plane back to the apex. Those three curves lie in the arc's plane, so the
region is a planar face; lofting the stations gives a tool that reaches past the corner into the air,
and nothing of it is coincident with the side face except the line of tangency. A concave side
(the tangent line would run into the material) is refused, never cut wrongly.

``curved_full_round`` is the kernel part; everything above it is pure arithmetic on tuples
(``Test/test_bug922_rolling_ball.py``).
"""

from __future__ import annotations

import math

#: Stations of a full round along an open edge / round a closed one.
OPEN_STATIONS = 33
CLOSED_STATIONS = 72
#: Open edges are run past their ends by this fraction of their length so the tool can be clipped to the end faces.
GROW = 0.05


class StationError(ValueError):
    """The rolling ball cannot be found at a station (the message says why)."""


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def _mul(a, k):
    return tuple(x * k for x in a)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _norm(a):
    return math.sqrt(_dot(a, a))


def _unit(a):
    n = _norm(a)
    if n < 1e-14:
        raise StationError("a zero-length direction")
    return _mul(a, 1.0 / n)


def centre_of(p, e1, n, a, r):
    """Ball centre for the unknowns (a, r): it touches the centre face by construction."""
    return _sub(_add(p, _mul(e1, a)), _mul(n, r))


def solve_station(dist_a, dist_b, p, e1, n, a0, r0, size, tol=1e-8, max_iter=60):
    """``(a, r, c)``: the ball tangent to the centre face and both sides at one station.

    `dist_a` / `dist_b` map a centre ``(x, y, z)`` to its distance from the side surface. `p`, `e1`, `n`
    are as in the module note; `a0`, `r0` the starting guess; `size` a length scale for the tolerance."""
    a, r = float(a0), float(r0)
    h = 1e-4 * size

    def residual(a_, r_):
        c = centre_of(p, e1, n, a_, r_)
        return dist_a(c) - r_, dist_b(c) - r_

    for _ in range(max_iter):
        f0, f1 = residual(a, r)
        if max(abs(f0), abs(f1)) < tol * size:
            return a, r, centre_of(p, e1, n, a, r)
        ga0, ga1 = residual(a + h, r)
        gr0, gr1 = residual(a, r + h)
        j00, j10 = (ga0 - f0) / h, (ga1 - f1) / h
        j01, j11 = (gr0 - f0) / h, (gr1 - f1) / h
        det = j00 * j11 - j01 * j10
        if abs(det) < 1e-14:
            raise StationError("the rolling ball's equations are singular here (the sides are parallel to "
                               "the edge's normal plane)")
        da = -(j11 * f0 - j01 * f1) / det
        dr = -(-j10 * f0 + j00 * f1) / det
        while r + dr <= 0.05 * r:  # keep the radius positive
            da, dr = 0.5 * da, 0.5 * dr
        a, r = a + da, r + dr
    raise StationError("the rolling ball does not converge (no ball touches the centre face and both sides here)")


def tangent_corner(c, r, touch, n, d):
    """The point where the tangent line to the ball at `touch` (towards the centre face) meets the centre
    face's plane ``n . x = d``; also the arc's apex ``c + r n``. Returns ``(corner, apex)``."""
    apex = _add(c, _mul(n, r))
    u = _unit(_sub(touch, c))
    w = _unit(_sub(apex, c))
    t = _sub(w, _mul(u, _dot(w, u)))
    t = _unit(t)
    nt = _dot(n, t)
    if nt < 1e-9:
        raise StationError("the side face is nearly parallel to the centre face where the ball touches it")
    s = (d - _dot(n, touch)) / nt
    if s <= 0.0:
        raise StationError("the ball's contact lies on or above the centre face")
    return _add(touch, _mul(t, s)), apex


def arc_mid(c, r, touch, apex):
    """The midpoint of the ball's arc from `touch` to `apex`."""
    m = _unit(_add(_sub(touch, c), _sub(apex, c)))
    return _add(c, _mul(m, r))


# ------------------------------------------------------------------ kernel


def _probe(face):
    """A function centre -> (distance to the infinite surface of `face`, nearest point on it)."""
    surf = face.Surface

    def probe(c):
        u, v = surf.parameter(c)
        q = surf.value(u, v)
        return (c - q).Length, q

    return probe


def curved_full_round(shape, face, side_a, side_b, edges_a, edges_b):
    """(shape, info) of the exact full round of a planar `face` between side faces of any shape, or ValueError.

    One edge joins the centre face to each side (both closed - a ring - or both open). Open edges need planar
    end faces to clip the tool to. See the module note for the construction."""
    import Part  # noqa: PLC0415
    from FoamApp import Vector  # noqa: PLC0415

    from . import inside  # noqa: PLC0415
    from . import section_blend as sb  # noqa: PLC0415

    if type(face.Surface).__name__ != "Plane":
        raise ValueError("the centre face must be planar for a full round between curved sides")
    if len(edges_a) != 1 or len(edges_b) != 1:
        raise ValueError("a full round between curved sides needs exactly one edge between the centre face and "
                         "each side")
    ea, eb = edges_a[0], edges_b[0]
    closed = ea.isClosed()
    if closed != eb.isClosed():
        raise ValueError("one side edge is closed and the other open")
    n = sb._normal(face, face.CenterOfMass)
    n.normalize()
    d = n.dot(face.Vertexes[0].Point)
    size = max(face.BoundBox.DiagonalLength, 1.0)
    ends = None
    if not closed:
        ends = sb._end_planes(shape, face, edges_a + edges_b)
        if not ends or len(ends) > 4:
            raise ValueError("a full round between curved sides needs planar end faces to clip to (or closed "
                             "side edges)")
    probes = (_probe(side_a), _probe(side_b))
    curve = ea.Curve
    first, last = ea.FirstParameter, ea.LastParameter
    count = CLOSED_STATIONS if closed else OPEN_STATIONS
    grow = 0.0 if closed else GROW
    fractions = ([i / count for i in range(count)] if closed else
                 [-grow + (1.0 + 2.0 * grow) * i / (count - 1) for i in range(count)])
    nt = (n.x, n.y, n.z)
    stations = []
    guess = None
    for f in fractions:
        u = first + (last - first) * f
        p = curve.value(u)
        t = curve.tangent(u)[0]
        t.normalize()
        # direction in the centre face's plane, normal to the edge, towards edge B
        q = Part.Vertex(p).distToShape(eb)[1][0][1]
        e1 = (q - p) - n * (q - p).dot(n) - t * (q - p).dot(t)
        if e1.Length < 1e-9:
            raise ValueError("the two side edges meet at a station; there is no room for a full round")
        gap = e1.Length
        e1.normalize()
        pt, e1t = (p.x, p.y, p.z), (e1.x, e1.y, e1.z)
        a0, r0 = guess if guess is not None else (0.5 * gap, 0.5 * gap)
        try:
            a, r, c = solve_station(lambda x: probes[0](Vector(*x))[0], lambda x: probes[1](Vector(*x))[0],
                                    pt, e1t, nt, a0, r0, size)
        except StationError as exc:
            raise ValueError(f"full round between curved sides, at {f:.3f} of the edge: {exc}") from None
        guess = (a, r)
        centre = Vector(*c)
        if not inside.contains(shape, centre, 1e-7, True):
            raise ValueError(f"the rolling ball leaves the solid at {f:.3f} of the edge; the sides do not "
                             f"close around the centre face there")
        touch = [tuple(probe(centre)[1]) for probe in probes]
        stations.append((c, r, touch))
    radii = [s[1] for s in stations]
    if min(radii) < 1e-6 * size:
        raise ValueError("the full round's radius shrinks to nothing along the edge")

    def wire(c, r, touch):
        corner, apex = tangent_corner(c, r, touch, nt, d)
        mid = arc_mid(c, r, touch, apex)
        v = lambda x: Vector(*x)  # noqa: E731
        return (Part.Wire([Part.LineSegment(v(touch), v(corner)).toShape(),
                           Part.LineSegment(v(corner), v(apex)).toShape(),
                           Part.Arc(v(apex), v(mid), v(touch)).toShape()]),
                (v(touch), v(corner)))

    tools = []
    for side in (0, 1):
        sections = []
        for k, (c, r, touch) in enumerate(stations):
            try:
                w, (tp, cp) = wire(c, r, touch[side])
            except StationError as exc:
                raise ValueError(f"full round between curved sides, station {k}: {exc}") from None
            if k % 4 == 0 and inside.contains(shape, tp + (cp - tp) * 0.5, 1e-6, False):
                raise ValueError("the side face is concave next to the centre face: the tangent line of the "
                                 "rolling ball would cut into the material")
            sections.append(w)
        try:
            tool = Part.makeLoft(sections, True, False, closed)
        except Part.OCCError as exc:
            raise ValueError(f"the full round's corner tool could not be lofted: {exc}") from None
        if tool.Volume < 0:
            tool.reverse()
        if not tool.isValid() or not tool.Volume > 0.0:
            raise ValueError("the full round's corner tool is not a valid solid")
        if ends:
            for point, outward in ends:
                tool = sb._clip_halfspace(tool, point, outward, size)
            if not tool.Volume > 0.0:
                raise ValueError("the full round's corner tool vanished against the end faces")
        tools.append(tool)
    out = sb.apply_tools(shape, tools, [])
    flat = sum(f.Area for f in out.Faces if type(f.Surface).__name__ == "Plane"
               and abs(sb._normal(f, f.CenterOfMass).dot(n) - 1.0) < 1e-9
               and abs(n.dot(f.CenterOfMass) - d) < 1e-6 * size)
    if flat > 1e-3 * face.Area:
        raise ValueError(f"a flat strip of {flat:.4g} mm^2 is left on the centre face; the blend did not "
                         f"close the face")
    return out, {"method": "exact_rolling", "relief": 0.0, "strip_mm": 0.0, "radius_mm": min(radii),
                 "radius_start_mm": radii[0], "radius_end_mm": radii[-1], "radius_max_mm": max(radii),
                 "stations": count, "closed": closed, "flat_area_mm2": flat}
