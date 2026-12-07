# SPDX-License-Identifier: LGPL-2.1-or-later
"""E4 (BUG-920 / 921 / 922): blends built from an exact cross-section swept along a straight line.

OCCT's ``BRepFilletAPI_MakeFillet`` (``Shape.makeFillet``) only rounds with circular sections,
equal on both faces, and always blends a whole tangent chain. Where the geometry is a prism --
a straight edge between two planar faces, two planar faces meeting along a (possibly absent)
line, or a planar face between two planar sides -- the blend's cross-section is the same at
every station, so it can be built exactly: the section face is drawn in the plane normal to the
line, extruded along it, and cut from (convex corner) or fused to (concave corner) the solid.

- **conic / asymmetric**: the section is a quadratic rational Bezier P1 - E - P2 with the
  corner E as its middle pole (``d1`` along face 1, ``d2`` along face 2). Its weight is
  ``rho / (1 - rho)``; with no rho it is ``sin(a / 2)`` (a = angle between the faces), which is
  the circular arc when ``d1 == d2``. A radius r is ``d = r / tan(a / 2)`` on both faces.
- **partial tangent chain**: a straight edge blended this way stops at its own vertices, so
  ``propagate=False`` can round part of a tangent chain (OCCT would round all of it).
- **face fillet**: two planar faces that do not share an edge are blended across the line
  where their planes meet, over the stretch of the line both faces cover.
- **exact full round**: the ball tangent to the centre face and both planar sides is found
  by solving the three tangency equations; the region between the arc and the centre face's
  corners is removed. No relief, no strip. Parallel side edges give a cylinder; tapered or tilted
  sides (BUG-922) an exact cone patch, clipped to the planar end faces.

Every tool is checked against the solid before it is applied: a convex tool must lie wholly
inside the solid (common volume = tool volume) and a concave one wholly outside, otherwise the
section would run into neighbouring geometry and the blend is refused, never trimmed silently.
Corners where two section blends meet are mitred (each tool runs to its edge's vertex): the
vertex blend / setback corner is OCCT's and is not built here.
"""

from __future__ import annotations

import math

#: Relative volume mismatch above which a tool is said to leave the solid.
VOLUME_TOL = 1e-6
#: Boolean fuzz (mm) for blend tools whose faces coincide with the part's.
FUZZ = 1e-5
#: Parallel / straight tolerance (radians, and relative length).
ANGLE_TOL = 1e-7


def _solve(rows, rhs):
    """Solve the small dense linear system rows * x = rhs (Gauss with partial pivoting)."""
    n = len(rhs)
    a = [list(map(float, r)) + [float(b)] for r, b in zip(rows, rhs)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) < 1e-12:
            raise ValueError("the faces do not meet in one line (singular system)")
        a[col], a[pivot] = a[pivot], a[col]
        for r in range(n):
            if r != col:
                f = a[r][col] / a[col][col]
                a[r] = [x - f * y for x, y in zip(a[r], a[col])]
    return [a[i][n] / a[i][i] for i in range(n)]


def weight_of(rho, angle_rad: float) -> float:
    """Middle-pole weight of the conic: from rho, else the circular value sin(a / 2)."""
    if rho is None:
        return math.sin(angle_rad / 2.0)
    rho = float(rho)
    if not 0.0 < rho < 1.0:
        raise ValueError(f"rho must lie strictly between 0 and 1 (0.5 is a parabola); got {rho:g}")
    return rho / (1.0 - rho)


def rho_of(weight: float) -> float:
    return weight / (1.0 + weight)


def tangent_distance(radius: float, angle_rad: float) -> float:
    """Distance from the corner to the tangent points of a circle of `radius` between faces at `angle`."""
    return radius / math.tan(angle_rad / 2.0)


# ------------------------------------------------------------------ frames


def _plane(face):
    return type(face.Surface).__name__ == "Plane"


def _straight(edge):
    return type(edge.Curve).__name__ in ("Line", "LineSegment") and len(edge.Vertexes) == 2


def _face_index(shape, face) -> int:
    for i, f in enumerate(shape.Faces, 1):
        if f.isSame(face):
            return i
    raise ValueError("a face does not belong to the shape")


def _normal(face, point):
    return face.normalAt(*face.Surface.parameter(point))


def _into(face, origin, t, n, size):
    """Unit direction in `face`'s plane, normal to `t`, from `origin` into the face."""
    import Part  # noqa: PLC0415

    u = t.cross(n)
    u.normalize()
    for step in (1e-3, 1e-2, 1e-1):
        for sign in (1.0, -1.0):
            p = origin + u * (sign * step * size)
            if face.distToShape(Part.Vertex(p))[0] < 1e-9 * max(size, 1.0) + 1e-9:
                return u * sign
    c = face.CenterOfMass - origin
    return u if c.dot(u) >= 0.0 else u * -1.0


def edge_reason(shape, edge) -> str | None:
    """Why `edge` cannot take a section blend, or None."""
    import Part  # noqa: PLC0415

    if not _straight(edge):
        return "it is not a straight edge"
    faces = shape.ancestorsOfType(edge, Part.Face)
    if len(faces) != 2:
        return "it does not join exactly two faces"
    if not all(_plane(f) for f in faces):
        return "a face beside it is not planar"
    return None


def edge_frame(shape, edge):
    """Corner frame of a straight edge between two planar faces.

    Returns dict(origin, t, length, faces=[(index, u, n)] ordered by face index, angle, convex)."""
    import Part  # noqa: PLC0415

    why = edge_reason(shape, edge)
    if why:
        raise ValueError(why)
    p0, p1 = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
    t = p1 - p0
    length = t.Length
    t.normalize()
    mid = (p0 + p1) * 0.5
    sides = []
    for face in shape.ancestorsOfType(edge, Part.Face):
        n = _normal(face, mid)
        sides.append((_face_index(shape, face), _into(face, mid, t, n, length), n))
    sides.sort(key=lambda s: s[0])
    (_, u1, n1), (_, u2, _n2) = sides
    return {"origin": p0, "t": t, "length": length, "faces": sides,
            "angle": u1.getAngle(u2), "convex": n1.dot(u2) < 0.0}


def face_pair_frame(shape, i1: int, i2: int):
    """Corner frame of two planar faces (adjacent or not), over the stretch of their meeting line both cover."""
    from FoamApp import Vector  # noqa: PLC0415

    count = len(shape.Faces)
    for i in (i1, i2):
        if not 1 <= i <= count:
            raise ValueError(f"face {i} does not exist; {count} faces (1-based)")
    if i1 == i2:
        raise ValueError("a face fillet needs two different faces")
    f1, f2 = shape.Faces[i1 - 1], shape.Faces[i2 - 1]
    if not (_plane(f1) and _plane(f2)):
        raise ValueError("a face fillet needs two planar faces")
    n1 = _normal(f1, f1.CenterOfMass)
    n2 = _normal(f2, f2.CenterOfMass)
    t = n1.cross(n2)
    if t.Length < 1e-6:
        raise ValueError("the faces are parallel, so they never meet; use a full round between them")
    t.normalize()
    c = (f1.CenterOfMass + f2.CenterOfMass) * 0.5
    q1, q2 = f1.Vertexes[0].Point, f2.Vertexes[0].Point
    x = _solve([(n1.x, n1.y, n1.z), (n2.x, n2.y, n2.z), (t.x, t.y, t.z)], [n1.dot(q1), n2.dot(q2), t.dot(c)])
    line = Vector(*x)
    spans = []
    for face in (f1, f2):
        s = [(v.Point - line).dot(t) for v in face.Vertexes]
        spans.append((min(s), max(s)))
    lo, hi = max(spans[0][0], spans[1][0]), min(spans[0][1], spans[1][1])
    if hi - lo < 1e-6:
        raise ValueError("the faces do not overlap along the line where they meet")
    size = max(f1.BoundBox.DiagonalLength, f2.BoundBox.DiagonalLength)
    sides = []
    for index, face, n in ((i1, f1, n1), (i2, f2, n2)):
        u = t.cross(n)
        u.normalize()
        if (face.CenterOfMass - line).dot(u) < 0.0:
            u = u * -1.0
        sides.append((index, u, n))
    sides.sort(key=lambda s: s[0])
    (_, u1, n1s), (_, u2, _n) = sides
    return {"origin": line + t * lo, "t": t, "length": hi - lo, "faces": sides,
            "angle": u1.getAngle(u2), "convex": n1s.dot(u2) < 0.0, "size": size}


# ------------------------------------------------------------------ tools


def conic_face(corner, u1, u2, d1: float, d2: float, weight: float):
    """Planar face between the corner and the conic from corner + d1 u1 to corner + d2 u2."""
    import Part  # noqa: PLC0415

    p1, p2 = corner + u1 * d1, corner + u2 * d2
    curve = Part.BezierCurve()
    curve.setPoles([p1, corner, p2])
    curve.setWeight(2, weight)
    wire = Part.Wire([Part.LineSegment(p2, corner).toShape(), Part.LineSegment(corner, p1).toShape(),
                      curve.toShape()])
    return Part.Face(wire)


def conic_tool(frame, d1: float, d2: float, rho=None):
    """(prism, report) of a conic blend over `frame` (see edge_frame / face_pair_frame)."""
    for label, d in (("d1", d1), ("d2", d2)):
        if not d > 0.0:
            raise ValueError(f"{label} must be greater than zero, got {d:g} mm")
    (f1, u1, _), (f2, u2, _) = frame["faces"]
    w = weight_of(rho, frame["angle"])
    face = conic_face(frame["origin"], u1, u2, d1, d2, w)
    prism = face.extrude(frame["t"] * frame["length"])
    return prism, {"faces": [f1, f2], "distances_mm": [d1, d2], "rho": round(rho_of(w), 6),
                   "angle_deg": round(math.degrees(frame["angle"]), 6), "convex": frame["convex"],
                   "section_area_mm2": face.Area, "length_mm": frame["length"]}


def check_tool(shape, tool, convex: bool, label: str) -> None:
    """Refuse a tool that leaves the solid (convex) or enters it (concave)."""
    common = shape.common(tool, FUZZ).Volume
    volume = tool.Volume
    expected = volume if convex else 0.0
    if abs(common - expected) > VOLUME_TOL * max(volume, 1.0):
        where = "runs out of the solid" if convex else "runs into the solid"
        raise ValueError(f"{label}: the blend section {where} ({abs(common - expected):.4g} mm^3 of its "
                         f"{volume:.4g} mm^3); a neighbouring face cuts across it, so it cannot stop at "
                         f"this edge exactly. Use a smaller size or the OCCT fillet.")


def apply_tools(shape, cuts, adds):
    """`shape` minus `cuts` plus `adds`, refined; raises ValueError unless one valid solid results."""
    import Part  # noqa: PLC0415

    out = shape
    # A tool's faces lie exactly on the part's own faces (the blend stops tangent to them). With no fuzz the
    # OCCT 8 boolean misses that coincidence and splits the part along the tool instead of cutting it away
    # (4 solids from a full round of a ring); one tool at a time, 1e-5 mm of fuzz.
    for tool in cuts:
        out = out.cut(tool, FUZZ)
    for tool in adds:
        out = out.fuse(tool, FUZZ)
    try:
        out = out.removeSplitter()
    except Exception:  # noqa: BLE001 - refinement is cosmetic
        pass
    if len(out.Solids) != 1 or not out.isValid():
        raise ValueError(f"the blended shape is not one valid solid ({len(out.Solids)} solids)")
    return out.Solids[0] if out.ShapeType != "Solid" else out


def edge_blends(shape, items):
    """(shape, report): `items` are dicts edge (1-based), d1, d2 (mm, d1 on the lower-numbered
    face), rho (or None for circular)."""
    cuts, adds, rows = [], [], []
    for item in items:
        index = int(item["edge"])
        edge = shape.Edges[index - 1]
        if item.get("swept"):  # BUG-920: curved edge or curved faces, built station by station
            from . import conic_sweep  # noqa: PLC0415

            try:
                tool, _convex, report = conic_sweep.edge_tool(shape, edge, item)
            except ValueError as exc:
                raise ValueError(f"Edge{index} cannot take a swept conic blend: {exc}") from None
            cuts.append(tool)
            rows.append({"edge": index, **report})
            continue
        try:
            frame = edge_frame(shape, edge)
        except ValueError as exc:
            raise ValueError(f"Edge{index} cannot take an exact section blend: {exc}") from None
        tool, report = conic_tool(frame, float(item["d1"]), float(item["d2"]), item.get("rho"))
        check_tool(shape, tool, frame["convex"], f"Edge{index}")
        (cuts if frame["convex"] else adds).append(tool)
        rows.append({"edge": index, **report})
    return apply_tools(shape, cuts, adds), {"method": "section", "edges": rows}


def face_blend(shape, i1: int, i2: int, d1: float, d2: float, rho=None):
    """(shape, report) of a face fillet between faces `i1` and `i2` (d1 on the lower-numbered face)."""
    import Part  # noqa: PLC0415

    frame = face_pair_frame(shape, i1, i2)
    tool, report = conic_tool(frame, d1, d2, rho)
    mid = frame["origin"] + frame["t"] * (frame["length"] / 2.0)
    tol = 1e-6 * max(frame["size"], 1.0)
    for (index, u, _), d in zip(frame["faces"], (d1, d2)):
        p = mid + u * d
        if shape.Faces[index - 1].distToShape(Part.Vertex(p))[0] > tol:
            raise ValueError(f"the blend would touch the plane of Face{index} {d:g} mm from the line the "
                             f"faces meet on, which is off that face; change the size")
    out = apply_tools(shape, [tool] if frame["convex"] else [], [] if frame["convex"] else [tool])
    return out, {"method": "face_fillet", **report}


# ------------------------------------------------------------------ exact full round (BUG-922)


def _det3(a, b, c):
    return (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
            + a[2] * (b[0] * c[1] - b[1] * c[0]))


def tangent_ball_line(planes):
    """The balls tangent, from inside, to three planes: ``(x0, w)`` with ``(cx, cy, cz, r) = x0 + k w``.

    `planes` are three ``(inward unit normal, point)`` pairs. A ball of radius r at c touches a plane
    when ``m . c - r = m . q``: three equations in four unknowns, so the centres lie on a line and the
    radius is linear along it. ``w`` is the null vector of the 3 x 4 system (generalised cross
    product) and ``x0`` its minimum-norm solution. ``w[3] == 0`` is the prism (all three planes
    parallel to one direction): a cylinder. Otherwise the balls' envelope is a right circular cone
    whose apex is where the three planes meet. Raises ValueError when the planes do not determine
    the line (two of them parallel)."""
    rows = [(m[0], m[1], m[2], -1.0) for m, _q in planes]
    rhs = [m[0] * q[0] + m[1] * q[1] + m[2] * q[2] for m, q in planes]
    w = []
    for j in range(4):
        keep = [[r[i] for i in range(4) if i != j] for r in rows]
        w.append((-1.0) ** j * _det3(*keep))
    norm = math.sqrt(sum(x * x for x in w))
    if norm < 1e-9:
        raise ValueError("the three faces are not independent planes (two are parallel)")
    w = [x / norm for x in w]
    gram = [[sum(a * b for a, b in zip(r1, r2)) for r2 in rows] for r1 in rows]
    y = _solve(gram, rhs)
    x0 = [sum(y[i] * rows[i][j] for i in range(3)) for j in range(4)]
    return x0, w


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def ball_at_slice(x0, w, axis, m_t, b):
    """``(k, centre, radius)`` of the ball whose contact circle lies in the plane ``axis . x = b``.

    The contact points of one ball lie in a plane normal to the cone's axis; for the ball ``k`` that
    plane is at ``axis . (c - r m_t)`` (the centre face's contact point), linear in k."""
    slope = _dot(w[:3], axis) - w[3] * _dot(m_t, axis)
    if abs(slope) < 1e-12:
        raise ValueError("the balls' contact circles do not move along the axis")
    base = _dot(x0[:3], axis) - x0[3] * _dot(m_t, axis)
    k = (b - base) / slope
    return k, tuple(x0[i] + k * w[i] for i in range(3)), x0[3] + k * w[3]


def _clip_halfspace(tool, point, outward, size):
    """`tool` cut to the side of the plane (point, outward normal) that the normal points away from."""
    import Part  # noqa: PLC0415

    n = outward * (1.0 / outward.Length)
    helper = type(n)(0, 0, 1) if abs(n.z) < 0.9 else type(n)(1, 0, 0)
    u = n.cross(helper)
    u.normalize()
    v = n.cross(u)
    big = 4.0 * size
    corners = [point + u * (sx * big) + v * (sy * big) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    slab = Part.Face(Part.makePolygon(corners + corners[:1])).extrude(n * (-2.0 * big))
    return tool.common(slab)


def _end_planes(shape, face, edges):
    """(point, outward normal) of every planar face across the centre face's non-side edges, or None."""
    import Part  # noqa: PLC0415

    out = []
    for e in face.Edges:
        if any(e.isSame(x) for x in edges):
            continue
        for f in shape.ancestorsOfType(e, Part.Face):
            if f.isSame(face):
                continue
            if not _plane(f):
                return None
            out.append((f.CenterOfMass, _normal(f, f.CenterOfMass)))
    return out


def _cone_tool(planes, x0, w, axis, lo, hi, side, vec):
    """Solid removed beside one side face between axial stations `lo` and `hi` (exact cone patch).

    planes = [(m, q)] for the centre face, side A, side B; `side` is 1 (A) or 2 (B)."""
    import Part  # noqa: PLC0415

    (m_t, q_t), (m_x, q_x) = planes[0], planes[side]
    sections = []
    for b in (lo, hi):
        _k, c, r = ball_at_slice(x0, w, axis, m_t, b)
        touch_x = tuple(c[i] - m_x[i] * r for i in range(3))
        apex = tuple(c[i] - m_t[i] * r for i in range(3))
        centre = tuple(c[i] + axis[i] * (b - _dot(axis, c)) for i in range(3))  # on the axis, in the slice
        corner = _solve([m_t, m_x, axis], [_dot(m_t, q_t), _dot(m_x, q_x), b])
        sections.append((vec(centre), vec(touch_x), vec(apex), vec(corner)))
    faces = []
    for c, tx, ap, co in sections:
        mid = (tx - c) + (ap - c)
        if mid.Length < 1e-12:
            raise ValueError("the full round's arc is a straight line here")
        mid.normalize()
        radius = (ap - c).Length
        if abs((tx - c).Length - radius) > 1e-6 * max(radius, 1.0):
            raise ValueError("the contact points do not lie on one circle (internal)")
        wire = Part.Wire([Part.LineSegment(tx, co).toShape(), Part.LineSegment(co, ap).toShape(),
                          Part.Arc(ap, c + mid * radius, tx).toShape()])
        faces.append(Part.Face(wire))
    (c0, tx0, ap0, co0), (_c1, tx1, ap1, co1) = sections
    quad = lambda *p: Part.Face(Part.makePolygon(list(p) + [p[0]]))  # noqa: E731
    faces.append(quad(ap0, ap1, co1, co0))
    faces.append(quad(tx0, tx1, co1, co0))
    # the cone patch: the generator through the centre face's contact points, turned about the axis
    ax = vec(axis)
    v0, v1 = ap0 - c0, tx0 - c0
    angle = math.degrees(v0.getAngle(v1))
    if v0.cross(v1).dot(ax) < 0.0:
        angle = -angle
    patch = Part.LineSegment(ap0, ap1).toShape().revolve(c0, ax, angle)
    if not patch.Faces:
        raise ValueError("the cone patch could not be built")
    faces.append(patch.Faces[0])
    shell = Part.Shell(faces)
    shell.sewShape()
    from .safe_solid import solid_from_shell  # noqa: PLC0415 -- a shell-less shape must not reach Part.Solid
    tool = solid_from_shell(shell)
    if tool.Volume < 0:
        tool.reverse()
    if not tool.isValid() or not tool.Volume > 0.0:
        raise ValueError("the full round's corner tool is not a valid solid")
    return tool


def full_round_exact(shape, face, side_a, side_b, edges):
    """(shape, info) of an exact full round, or raise ValueError saying why it does not apply.

    Three planar faces (the centre face and both sides) are rounded by a prism of the ball's section
    when the side edges are parallel, and by an exact right circular cone patch when they are not
    (tapered or tilted sides, BUG-922): the balls tangent to three planes have centres on a line and a
    radius linear along it, and their envelope is that cone. Its two contact lines run through the
    apex; the region between them, the corner lines and the cone is cut away in two pieces, each
    clipped by the planar faces at the ends of the centre face. Curved sides go to ``rolling_ball`` (the
    ball found station by station); where that refuses, the relief ladder of ``fillet_suite`` takes them."""
    import Part  # noqa: PLC0415
    from FoamApp import Vector  # noqa: PLC0415

    if not all(_plane(f) for f in (face, side_a, side_b)):
        # BUG-922: curved sides: the rolling ball is found station by station (rolling_ball.py)
        from . import rolling_ball  # noqa: PLC0415

        def between(side):
            return [e for e in edges if any(f.isSame(side) for f in shape.ancestorsOfType(e, Part.Face))]

        return rolling_ball.curved_full_round(shape, face, side_a, side_b, between(side_a), between(side_b))
    if not edges or not all(_straight(e) for e in edges):
        raise ValueError("the edges between the centre face and its sides must be straight")
    t = edges[0].Vertexes[-1].Point - edges[0].Vertexes[0].Point
    t.normalize()
    for e in edges:
        d = e.Vertexes[-1].Point - e.Vertexes[0].Point
        d.normalize()
        if abs(abs(d.dot(t)) - 1.0) > 1e-9:
            return _full_round_cone(shape, face, side_a, side_b, edges)
    s = [(v.Point).dot(t) for v in face.Vertexes]
    lo, hi = min(s), max(s)
    origin = face.Vertexes[0].Point + t * (lo - face.Vertexes[0].Point.dot(t))
    planes = []
    for f in (face, side_a, side_b):
        n = _normal(f, f.CenterOfMass)
        if abs(n.dot(t)) > 1e-9:
            return _full_round_cone(shape, face, side_a, side_b, edges)  # a tilted side
        planes.append((n * -1.0, f.Vertexes[0].Point))  # inward normal, a point
    rows = [(m.x, m.y, m.z, -1.0) for m, _ in planes] + [(t.x, t.y, t.z, 0.0)]
    rhs = [m.dot(q) for m, q in planes] + [t.dot(origin)]
    cx, cy, cz, radius = _solve(rows, rhs)
    if not radius > 0.0:
        raise ValueError("no circle touches the centre face and both sides from inside the solid")
    centre = Vector(cx, cy, cz)
    (m_t, q_t), (m_a, q_a), (m_b, q_b) = planes
    touch_a, touch_b, apex = centre - m_a * radius, centre - m_b * radius, centre - m_t * radius

    def corner(m, q):
        x = _solve([(m_t.x, m_t.y, m_t.z), (m.x, m.y, m.z), (t.x, t.y, t.z)],
                   [m_t.dot(q_t), m.dot(q), t.dot(origin)])
        return Vector(*x)

    c_a, c_b = corner(m_a, q_a), corner(m_b, q_b)
    def arc_mid(a, b):
        m = (a - centre) + (b - centre)
        m.normalize()
        return centre + m * radius

    # The arc touches the centre face at the apex, so the removed section is two corner pieces.
    tools, area = [], 0.0
    for touch, c in ((touch_a, c_a), (touch_b, c_b)):
        wire = Part.Wire([Part.LineSegment(touch, c).toShape(), Part.LineSegment(c, apex).toShape(),
                          Part.Arc(apex, arc_mid(apex, touch), touch).toShape()])
        section = Part.Face(wire)
        area += section.Area
        tools.append(section.extrude(t * (hi - lo)))
    for tool in tools:
        check_tool(shape, tool, True, "full round")
    out = apply_tools(shape, tools, [])
    return out, {"method": "exact", "relief": 0.0, "strip_mm": 0.0, "radius_mm": radius,
                 "section_area_mm2": area, "length_mm": hi - lo}


def _full_round_cone(shape, face, side_a, side_b, edges):
    """The exact full round of three planar faces whose side edges are not parallel (see full_round_exact)."""
    from FoamApp import Vector  # noqa: PLC0415

    vec = lambda p: p if hasattr(p, "x") else Vector(*p)  # noqa: E731
    planes = []
    for f in (face, side_a, side_b):
        n = _normal(f, f.CenterOfMass)
        q = f.Vertexes[0].Point
        planes.append(((-n.x, -n.y, -n.z), (q.x, q.y, q.z)))
    x0, w = tangent_ball_line(planes)
    length = math.sqrt(_dot(w[:3], w[:3]))
    if length < 1e-9:
        raise ValueError("the balls tangent to the three faces do not move: the faces are not a corner")
    axis = tuple(x / length for x in w[:3])
    along = [_dot((p.x, p.y, p.z), axis) for p in (v.Point for v in face.Vertexes)]
    lo, hi = min(along), max(along)
    span = hi - lo
    if not span > 1e-9:
        raise ValueError("the centre face has no extent along the rolling ball's axis")
    size = max(face.BoundBox.DiagonalLength, 1.0)
    for a in (lo, hi):  # the sides must not close to a point inside the face
        if not ball_at_slice(x0, w, axis, planes[0][0], a)[2] > 1e-6 * size:
            raise ValueError("the sides close to a point inside the centre face: the full round has no "
                             "ball at one end")
    ends = _end_planes(shape, face, edges)
    clip = bool(ends) and len(ends) <= 4
    a_lo, a_hi = lo, hi
    if clip:  # run past the ends and cut back to the end faces; the radius stays positive
        grow = 0.1 * span
        while grow > 1e-9 * span and not all(
                ball_at_slice(x0, w, axis, planes[0][0], a)[2] > 1e-6 * size for a in (lo - grow, hi + grow)):
            grow *= 0.5
        a_lo, a_hi = lo - grow, hi + grow
    tools = []
    for side in (1, 2):
        tool = _cone_tool(planes, x0, w, axis, a_lo, a_hi, side, vec)
        if clip:
            for point, outward in ends:
                tool = _clip_halfspace(tool, point, outward, size)
            if not tool.Volume > 0.0:
                raise ValueError("the full round's corner tool vanished against the end faces")
        tools.append(tool)
    for tool in tools:
        check_tool(shape, tool, True, "full round")
    out = apply_tools(shape, tools, [])
    r_lo, r_hi = (ball_at_slice(x0, w, axis, planes[0][0], a)[2] for a in (lo, hi))
    if axis[max(range(3), key=lambda i: abs(axis[i]))] < 0.0:
        # the axis sign is arbitrary: report start/end along the positive-dominant direction, not the solver's
        r_lo, r_hi = r_hi, r_lo
    return out, {"method": "exact_cone", "relief": 0.0, "strip_mm": 0.0, "radius_mm": min(r_lo, r_hi),
                 "radius_start_mm": r_lo, "radius_end_mm": r_hi, "length_mm": span}
