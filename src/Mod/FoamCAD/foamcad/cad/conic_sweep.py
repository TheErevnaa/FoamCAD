# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-920: conic (rho) and two-distance blends on curved edges and curved faces.

``section_blend`` builds a conic blend as a prism: one section extruded along a straight edge between
two planar faces. On a curved edge, or beside a curved face, the section changes from station to station,
so it is built station by station and lofted.

At a station the plane normal to the edge cuts each face in a curve. The contact point P_i of the blend on
face i is the point of that curve ``d_i`` from the edge point E, measured in this plane (``d_i`` is given, or
is ``r / tan(a / 2)`` for a radius r and the section's turning angle a, at the station). The face's tangent
line in the plane at P_i is ``n_i x T`` (T the edge tangent), and the conic is the rational quadratic Bezier
P_1 - pole - P_2 where the pole is where the two tangent lines meet, so the blend is tangent to both faces
(G1) whatever their curvature. Its middle weight is ``rho / (1 - rho)``, or ``sin(b / 2)`` (b the angle at
the pole) for the circular default.

The tool is the planar region between the conic and the two tangent segments, lofted along the edge
(closed edges give a ring). It reaches past a convex corner into the air and touches the faces only along
the contact curves, so no part of it is coincident with a face. A concave edge, or a convex edge whose
tangent segments would run into the material, is refused.

The arithmetic (``pole_of``, ``circular_weight``) is pure (``Test/test_bug920_conic_sweep.py``).
"""

from __future__ import annotations

import math

OPEN_STATIONS = 33
CLOSED_STATIONS = 72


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


def pole_of(p1, v1, p2, v2):
    """``(pole, s, t)``: where the lines ``p1 + s v1`` and ``p2 + t v2`` meet (closest approach midpoint).

    Raises ValueError when the lines are parallel."""
    w = _sub(p1, p2)
    a, b, c = _dot(v1, v1), _dot(v1, v2), _dot(v2, v2)
    d, e = _dot(v1, w), _dot(v2, w)
    det = a * c - b * b
    if abs(det) < 1e-12 * a * c:
        raise ValueError("the tangent lines of the two faces are parallel here (the blend has no corner)")
    s = (b * e - c * d) / det
    t = (a * e - b * d) / det
    q1, q2 = _add(p1, _mul(v1, s)), _add(p2, _mul(v2, t))
    return _mul(_add(q1, q2), 0.5), s, t


def circular_weight(p1, pole, p2):
    """Middle weight of the circular-looking conic: sin(b / 2), b the angle at the pole between the contacts."""
    a, b = _sub(p1, pole), _sub(p2, pole)
    na, nb = _norm(a), _norm(b)
    if na < 1e-12 or nb < 1e-12:
        raise ValueError("a contact point lies on the pole")
    return math.sin(0.5 * math.acos(max(-1.0, min(1.0, _dot(a, b) / (na * nb)))))


def edge_reason(shape, edge):
    """Why `edge` cannot take a swept conic blend, or None."""
    import Part  # noqa: PLC0415

    faces = shape.ancestorsOfType(edge, Part.Face)
    if len(faces) != 2:
        return "it does not join exactly two faces"
    return None


def _contact(face, e_point, tangent, u, d):
    """(point, outward face normal) of the face curve in the plane normal to `tangent` at `e_point`, `d` from it."""
    surf = face.Surface
    p = e_point + u * d
    for _ in range(10):
        uu, vv = surf.parameter(p)
        q = surf.value(uu, vv)
        p = q - tangent * (q - e_point).dot(tangent)
    uu, vv = surf.parameter(p)
    return p, face.normalAt(uu, vv)


def edge_tool(shape, edge, item):
    """``(tool, convex, report)`` of the swept conic blend of `edge`; `item` has ``radius`` or ``d1``/``d2``, ``rho``."""
    import Part  # noqa: PLC0415
    from FoamApp import Vector  # noqa: PLC0415

    from . import section_blend as sb  # noqa: PLC0415

    why = edge_reason(shape, edge)
    if why:
        raise ValueError(why)
    f1, f2 = sorted(shape.ancestorsOfType(edge, Part.Face), key=lambda f: sb._face_index(shape, f))
    closed = edge.isClosed()
    first, last = edge.FirstParameter, edge.LastParameter
    count = CLOSED_STATIONS if closed else OPEN_STATIONS
    fractions = [i / count for i in range(count)] if closed else [i / (count - 1) for i in range(count)]
    size = max(f1.BoundBox.DiagonalLength, f2.BoundBox.DiagonalLength, 1.0)
    convex = None
    sections, checks, weights, turn = [], [], [], []
    for k, f in enumerate(fractions):
        u = first + (last - first) * f
        e = edge.Curve.value(u)
        t = edge.Curve.tangent(u)[0]
        t.normalize()
        n1 = sb._normal(f1, e)
        n2 = sb._normal(f2, e)
        u1, u2 = sb._into(f1, e, t, n1, size), sb._into(f2, e, t, n2, size)
        angle = u1.getAngle(u2)
        if convex is None:
            convex = n1.dot(u2) < 0.0
            if not convex:
                raise ValueError("a swept conic blend needs a convex edge; a concave curved edge keeps the "
                                 "OCCT blend")
        if "radius" in item:
            d1 = d2 = sb.tangent_distance(float(item["radius"]), angle)
        else:
            d1, d2 = float(item["d1"]), float(item["d2"])
        for label, d in (("d1", d1), ("d2", d2)):
            if not d > 0.0:
                raise ValueError(f"{label} must be greater than zero, got {d:g} mm")
        (p1, m1), (p2, m2) = _contact(f1, e, t, u1, d1), _contact(f2, e, t, u2, d2)
        v1, v2 = m1.cross(t), m2.cross(t)
        v1.normalize()
        v2.normalize()
        if v1.dot(e - p1) < 0.0:
            v1 = v1 * -1.0
        if v2.dot(e - p2) < 0.0:
            v2 = v2 * -1.0
        pole, s, s2 = pole_of(tuple(p1), tuple(v1), tuple(p2), tuple(v2))
        if s <= 0.0 or s2 <= 0.0:
            raise ValueError(f"the faces' tangent lines meet behind the contact points at {f:.3f} of the edge")
        pole_v = Vector(*pole)
        rho = item.get("rho")
        w = sb.weight_of(rho, 1.0) if rho is not None else circular_weight(tuple(p1), pole, tuple(p2))
        curve = Part.BezierCurve()
        curve.setPoles([p1, pole_v, p2])
        curve.setWeight(2, w)
        sections.append(Part.Wire([Part.LineSegment(p2, pole_v).toShape(), Part.LineSegment(pole_v, p1).toShape(),
                                   curve.toShape()]))
        if k % 4 == 0:
            checks += [p1 + (pole_v - p1) * 0.5, p2 + (pole_v - p2) * 0.5]
        weights.append(w)
        turn.append(math.degrees(angle))
    from . import inside  # noqa: PLC0415

    for point in checks:
        if inside.contains(shape, point, 1e-6, False):
            raise ValueError("the faces' tangent lines run into the material (a concave face beside the "
                             "edge); a swept conic blend needs faces that fall away from the edge")
    try:
        tool = Part.makeLoft(sections, True, False, closed)
    except Part.OCCError as exc:
        raise ValueError(f"the conic blend's tool could not be lofted: {exc}") from None
    if tool.Volume < 0:
        tool.reverse()
    if not tool.isValid() or not tool.Volume > 0.0:
        raise ValueError("the conic blend's tool is not a valid solid")
    return tool, True, {"swept": True, "stations": count, "closed": closed, "angle_deg_range":
                        [round(min(turn), 6), round(max(turn), 6)],
                        "rho": round(sum(sb.rho_of(w) for w in weights) / len(weights), 6)}
