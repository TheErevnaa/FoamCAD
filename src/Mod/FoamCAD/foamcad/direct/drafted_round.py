# SPDX-License-Identifier: LGPL-2.1-or-later
"""Resize a drafted corner round and rebuild its rim blend (BUG-3630).

A drafted round is a cone face that blends two planar walls: it is tangent to each along a straight edge (a
generator of the cone), and each of its two circular ends either meets a planar face sharply (a floor) or runs
into a rim blend (a constant-radius round, e.g. a torus) that carries on along the walls and ends on a planar cap.
Schenkel's Face318 is one: a cone of r 8 and 1 deg semi-angle between two drafted walls, sharp on the floor, with
an r1.5 rim blend to the top.

The kernel cannot resize it in place (offsetFaces and defeaturing fail on the 409-face body; re-filleting the 94-face
rim chain fails), so the corner is rebuilt locally:

1. K, a small prism round the corner line (the walls' intersection), reaching along each wall just past the old
   and the new tangent lines and into the material by a little more than the rim radius. Only the round, its
   walls, its end faces and its rim blends may lie in K; anything else there is refused by name.
2. Inside K the corner is made sharp from the planes themselves (walls, floor, cap), the new cone is cut into it
   (convex) or added (concave), and the rim edges on the cap are filleted at the rim radius. That piece has a dozen
   faces, so the fillet that fails on the whole rim chain succeeds here.
3. The body outside K and the new piece are fused; coplanar and co-cylindrical faces across K's cut are merged.

The new cone is the old one scaled about the point where the corner line crosses the cone's reference plane, so it
stays tangent to both walls, keeps its axis direction and semi-angle, and has the asked radius at the same
reference plane (`Cone.Radius`). The rim blend outside K is the same surface the fillet makes inside, so the rim
stays one smooth blend: neither sharp nor stepped.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .stack import DirectEditError


@dataclass
class _End:
    """One circular end of the round: sharp on a planar face, or blended (rim) into a planar cap."""

    plane: object               # the planar face that bounds the material at this end (floor or cap)
    blend: object = None        # the rim blend face across the round's end edge, when there is one
    rim: list = field(default_factory=list)  # the rim blend faces along the walls, beside `blend`
    radius: float = 0.0         # the rim radius (0: sharp)


@dataclass
class DraftedRound:
    face: object
    walls: list                 # the two planar walls the round is tangent to
    ends: list                  # _End per circular edge
    convex: bool                # material inside the cone (an outer corner)
    patches: list = field(default_factory=list)  # faces in a wall's plane facing back into a recess the round covers

    @property
    def radius(self) -> float:
        return float(self.face.Surface.Radius)

    @property
    def faces(self) -> list:
        found = [self.face, *self.walls, *self.patches]
        for end in self.ends:
            found.append(end.plane)
            if end.blend is not None:
                found += [end.blend, *end.rim]
        return found


def _kind(face) -> str:
    return type(face.Surface).__name__


def _mid(edge):
    return edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)


def _tangent(one, two, point) -> bool:
    try:
        a = one.normalAt(*one.Surface.parameter(point))
        b = two.normalAt(*two.Surface.parameter(point))
    except Exception:  # noqa: BLE001 - no normal there, no tangency claim
        return False
    return abs(a.dot(b)) > 0.999


def _facing(one, two, point) -> bool:
    """Whether the outward normals of ``one`` and ``two`` agree at ``point`` (they are known to be parallel)."""
    a = one.normalAt(*one.Surface.parameter(point))
    b = two.normalAt(*two.Surface.parameter(point))
    return a.dot(b) > 0.0


def _across(solid, face, edge):
    """The other face of ``solid`` on ``edge``, or None."""
    import Part  # noqa: PLC0415

    return next((f for f in solid.ancestorsOfType(edge, Part.Face) if not f.isSame(face)), None)


def _rim_radius(face) -> float | None:
    kind = _kind(face)
    if kind == "Toroid":
        return float(face.Surface.MinorRadius)
    if kind == "Cylinder":
        return float(face.Surface.Radius)
    return None


def recognise(solid, face) -> DraftedRound | None:
    """The drafted round ``face`` of ``solid`` is, or None when it is not one (pure; no Boolean)."""
    if _kind(face) != "Cone" or len(face.Wires) != 1:
        return None
    walls, ends = [], []
    for edge in face.Edges:
        if getattr(edge, "Degenerated", False):
            return None
        other = _across(solid, face, edge)
        if other is None:
            return None
        curve = type(edge.Curve).__name__
        tangent = _tangent(face, other, _mid(edge))
        straight = curve in ("Line", "LineSegment") or (
            curve not in ("Circle", "ArcOfCircle") and len(edge.Vertexes) == 2
            and abs(edge.Length - edge.Vertexes[0].Point.distanceToPoint(edge.Vertexes[1].Point)) < 1e-6)
        if straight:  # a generator; a wall cut can leave it as a straight B-spline
            if not tangent or _kind(other) != "Plane":
                return None
            walls.append((other, _facing(face, other, _mid(edge))))
        elif curve in ("Circle", "ArcOfCircle"):
            if not tangent:
                if _kind(other) != "Plane":
                    return None
                ends.append(_End(plane=other))
                continue
            radius = _rim_radius(other)
            if radius is None:
                return None
            cap, rim = None, []
            for rim_edge in other.Edges:
                if any(rim_edge.isSame(e) for e in face.Edges):
                    continue
                beside = _across(solid, other, rim_edge)
                if beside is None or not _tangent(other, beside, _mid(rim_edge)):
                    return None
                if _kind(beside) == "Plane":
                    cap = beside if cap is None or cap.isSame(beside) else None
                else:
                    if _rim_radius(beside) is None or abs(_rim_radius(beside) - radius) > 1e-6:
                        return None
                    rim.append(beside)
            if cap is None:
                return None
            ends.append(_End(plane=cap, blend=other, rim=rim, radius=radius))
        else:
            return None
    # a wall the round runs past a recess in is split along the tangent line: the pieces lie in one plane, and a
    # piece facing back into the recess (where a larger round covered its mouth) is a patch, not the wall
    planes, patches = [], []
    for wall, facing in walls:
        point, normal = _plane_of(wall)
        same = next((g for g in planes if abs(abs(g[1].dot(normal)) - 1.0) < 1e-9
                     and abs((point - g[0]).dot(g[1])) < 1e-6), None)
        if same is None:
            planes.append([point, normal, None])
            same = planes[-1]
        if not facing:
            patches.append(wall)
        elif same[2] is None or wall.Area > same[2].Area:
            same[2] = wall
    if len(planes) != 2 or any(g[2] is None for g in planes) or len(ends) != 2:
        return None
    walls = [g[2] for g in planes]
    surface = face.Surface
    u0, u1, v0, v1 = face.ParameterRange
    point = face.valueAt((u0 + u1) / 2, (v0 + v1) / 2)
    normal = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
    axis = surface.Axis
    radial = point - surface.Center
    radial = radial - axis * radial.dot(axis)
    return DraftedRound(face=face, walls=walls, ends=ends, convex=normal.dot(radial) > 0.0, patches=patches)


def drafted_round_radius(shape, index: int) -> float | None:
    """Face ``index`` (1-based) of ``shape``'s single solid as a drafted round: its radius, else None (pure)."""
    if len(shape.Solids) != 1 or not 1 <= index <= len(shape.Faces):
        return None
    solid = shape.Solids[0]
    face = shape.Faces[index - 1]
    face = next((f for f in solid.Faces if f.isSame(face)), face)
    found = recognise(solid, face)
    return found.radius if found is not None else None


# ---------------------------------------------------------------------------------------------------- geometry


def _plane_of(face):
    """(point, outward unit normal) of a planar face (the normal points out of the material)."""
    u0, u1, v0, v1 = face.ParameterRange
    normal = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
    normal.normalize()
    return face.Surface.Position, normal


def _meet(planes, Vector):
    """The point on three planes [(point, normal)] (Cramer's rule), or None when they do not meet in one."""
    (p1, n1), (p2, n2), (p3, n3) = planes
    det = n1.dot(n2.cross(n3))
    if abs(det) < 1e-12:
        return None
    d1, d2, d3 = n1.dot(p1), n2.dot(p2), n3.dot(p3)
    return (n2.cross(n3) * d1 + n3.cross(n1) * d2 + n1.cross(n2) * d3) * (1.0 / det)


def _half_space(point, normal, centre, size):
    """A box of edge ``2*size`` on the side of the plane (point, normal) that ``normal`` points away from, centred
    on ``centre``'s foot on the plane."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    foot = centre - normal * (centre - point).dot(normal)
    box = Part.makeBox(2 * size, 2 * size, size, FoamApp.Vector(-size, -size, -size))
    box.Placement = FoamApp.Placement(foot, FoamApp.Rotation(FoamApp.Vector(0, 0, 1), normal))
    return box


def _hull(points):
    """The 2D convex hull (counter-clockwise) of [(x, y)] (monotone chain)."""
    points = sorted(set(points))

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in points:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(points):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _one_solid(shape, what):
    if shape is None or shape.isNull() or len(shape.Solids) != 1:
        count = 0 if shape is None or shape.isNull() else len(shape.Solids)
        raise DirectEditError(f"{what} leaves {count} solids, not one")
    return shape.Solids[0]


def resize(solid, face, radius_mm: float, name: str = "the round"):
    """``solid`` with the drafted round ``face`` at ``radius_mm`` (at the cone's reference plane) and its rim blend
    rebuilt; DirectEditError with the reason when this route cannot do it."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    Vector = FoamApp.Vector
    found = recognise(solid, face)
    if found is None:
        raise DirectEditError(f"{name} is not a drafted round between two planar walls")
    if radius_mm <= 1e-6:
        raise DirectEditError(f"a drafted round needs a positive radius, not {radius_mm:.6g} mm")
    surface = face.Surface
    old = float(surface.Radius)
    if abs(radius_mm - old) < 1e-7:
        raise DirectEditError(f"{name} already has radius {old:.6g} mm")
    axis = Vector(surface.Axis)
    axis.normalize()
    centre = Vector(surface.Center)
    walls = [_plane_of(w) for w in found.walls]
    corner = _meet([walls[0], walls[1], (centre, axis)], Vector)
    if corner is None:
        raise DirectEditError(f"the walls of {name} are parallel: there is no corner to round")
    scale = radius_mm / old
    # in the reference plane: each wall's direction away from the corner, towards its tangent line
    directions, inward = [], []
    for point, normal in walls:
        along = axis.cross(normal)
        along.normalize()
        foot = centre - normal * (centre - point).dot(normal)  # the old tangent point on this wall
        if along.dot(foot - corner) < 0:
            along = along * -1.0
        directions.append(along)
        flat = normal - axis * normal.dot(axis)
        flat.normalize()
        inward.append(flat * -1.0)
    reach = [max(old, radius_mm) / old * (centre - corner).dot(d) for d in directions]
    if min(reach) <= 1e-6:
        raise DirectEditError(f"{name} does not lie between its walls' corner and their faces")
    box = solid.BoundBox
    size = box.DiagonalLength
    tolerance = max(1e-6, 1e-9 * size)
    span = size * 2.0
    # the axial span of the body, so K cuts it through; K then stops on the end planes (floor, cap), so material
    # standing on the cap behind the corner (a boss) is not in it
    corners = [Vector(x, y, z) for x in (box.XMin, box.XMax) for y in (box.YMin, box.YMax)
               for z in (box.ZMin, box.ZMax)]
    low = min((p - corner).dot(axis) for p in corners) - 1.0
    high = max((p - corner).dot(axis) for p in corners) + 1.0
    end_planes = [_plane_of(end.plane) for end in found.ends]
    heights = []
    for point, normal in end_planes:
        if abs(normal.dot(axis)) < 1e-6:
            raise DirectEditError(f"an end face of {name} runs along its axis: the round has no cap to stop on")
        heights.append(normal.dot(point - corner) / normal.dot(axis))
    # the walls are drafted: between the end planes they drift from their line in the reference plane
    drift = max(abs(math.tan(math.asin(min(1.0, abs(n.dot(axis)))))) for _p, n in walls) * max(map(abs, heights))
    rim = max(end.radius for end in found.ends)
    allowed = found.faces
    last = None
    for margin in (1.0, 0.5, 0.25):
        depth = rim + margin + drift
        u = directions[0]
        v = axis.cross(u)
        flat = []
        for i in (0, 1):
            tip = corner + directions[i] * (reach[i] + margin)
            flat += [tip + inward[i] * depth, tip - inward[i] * depth]
        flat += [corner + (inward[0] + inward[1]) * depth, corner - (inward[0] + inward[1]) * depth]
        ring = _hull([((p - corner).dot(u), (p - corner).dot(v)) for p in flat])
        base = [corner + u * x + v * y + axis * low for x, y in ring]
        region = Part.Face(Part.makePolygon(base + base[:1])).extrude(axis * (high - low))
        middle = region.CenterOfMass
        for point, normal in end_planes:
            region = region.common(_half_space(point, normal, middle, span))
        region = _one_solid(region, f"the region round {name}")
        # the rim zones: the layer under each blended cap that the rim blend is rebuilt in
        zones = [region.common(_half_space(point - normal * (end.radius * 1.05 + margin * 0.1), normal * -1.0,
                                           middle, span))
                 for end, (point, normal) in zip(found.ends, end_planes) if end.blend is not None]
        strangers = sorted({n for zone in zones for n in _strangers(solid, zone, allowed, end_planes, tolerance)})
        if not strangers:
            break
        last = strangers
    else:
        names = ", ".join(f"Face{i}" for i in last[:6])
        raise DirectEditError(
            f"{name} cannot be resized here: {names} lie in its rim blend's way (within the region the blend is "
            f"rebuilt in). Remove or move them first.")
    middle = region.CenterOfMass
    material = [_half_space(p, n, middle, span) for p, n in walls]  # behind each wall
    void = [_half_space(p, n * -1.0, middle, span) for p, n in walls]  # in front of each wall
    semi = float(surface.SemiAngle)

    def corner_tip(r):
        """(the tip between the walls and the tangent lines of the round of radius r, that round's cone)."""
        c = corner + (centre - corner) * (r / old)
        below, above = min(heights) - 1.0, max(heights) + 1.0  # the cone only has to span K, between the ends
        if min(r + below * math.tan(semi), r + above * math.tan(semi)) <= tolerance:
            raise DirectEditError(f"a {r:.6g} mm drafted round reaches its cone's apex inside the body")
        cone = _cone_solid(surface, corner, r / old, below, above)
        feet = [c - n * (c - p).dot(n) for p, n in walls]
        # the plane through both tangent generators: they meet at the apex, so it tilts with the draft
        towards = (c - axis * (r / math.tan(semi))) - feet[0] if abs(semi) > 1e-12 else axis
        chord = (feet[1] - feet[0]).cross(towards)
        chord.normalize()
        if chord.dot(corner - feet[0]) < 0:
            chord = chord * -1.0
        sides = material if found.convex else void
        tip = region.common(_half_space(feet[0], chord * -1.0, middle, span)).common(sides[0]).common(sides[1])
        return _one_solid(tip, f"the corner of {name}"), cone

    try:
        piece = _one_solid(solid.common(region), f"the corner of {name}")
        # the rim made sharp again: the layer under each cap, filled out to the walls
        if found.convex:
            body = material[0].common(material[1])
        else:
            body = material[0].fuse(material[1])
        for zone in zones:
            piece = piece.fuse(zone.common(body))
        old_tip, _old_cone = corner_tip(old)
        new_tip, new_cone = corner_tip(radius_mm)
        web = new_tip.cut(new_cone)
        if found.convex:
            # merge the sharp corner in before cutting the new round, so no seam of the old round splits its edges
            shaped = piece.fuse(old_tip).removeSplitter().cut(web)
        else:
            shaped = piece.cut(old_tip).removeSplitter().fuse(web)
        shaped = _one_solid(shaped.removeSplitter(), f"the {radius_mm:.6g} mm round of {name}")
    except DirectEditError:
        raise
    except Exception as exc:  # noqa: BLE001 - OCCT's own failure, in words
        raise DirectEditError(f"the kernel cannot shape a {radius_mm:.6g} mm round into {name}: {exc}") from exc
    new_centre = corner + (centre - corner) * scale
    # the rim blend: fillet the edges on each blended end's cap that meet the walls or the new cone
    for end in found.ends:
        if end.blend is None:
            continue
        point, normal = _plane_of(end.plane)
        edges = []
        for cap in shaped.Faces:
            if _kind(cap) != "Plane" or abs(abs(_plane_of(cap)[1].dot(normal)) - 1.0) > 1e-9 \
                    or abs((cap.Surface.Position - point).dot(normal)) > 1e-6:
                continue
            for edge in cap.Edges:
                other = _across(shaped, cap, edge)
                if other is not None and _on_walls_or_cone(other, walls, new_centre, axis, radius_mm, semi):
                    edges.append(edge)
        if not edges:
            raise DirectEditError(f"no rim edge was left on the cap of {name} to blend")
        try:
            shaped = _one_solid(shaped.makeFillet(end.radius, edges), f"the rim blend of {name}")
        except DirectEditError:
            raise
        except Exception as exc:  # noqa: BLE001 - the kernel's reason is terse
            raise DirectEditError(
                f"the r{end.radius:.6g} rim blend does not fit round a {radius_mm:.6g} mm round of {name} ({exc})"
            ) from exc
    try:
        made = solid.cut(region).fuse(shaped)
    except Exception as exc:  # noqa: BLE001 - OCCT's own failure, in words
        raise DirectEditError(f"the kernel cannot splice the resized round of {name} back in: {exc}") from exc
    from ..cad.tolerance_health import refined  # noqa: PLC0415

    made = _one_solid(refined(_one_solid(made, f"resizing {name}")), f"resizing {name}")
    if not made.isValid():
        raise DirectEditError(f"resizing {name} to {radius_mm:.6g} mm makes an invalid body")
    return made


def _cone_solid(surface, corner, factor, low, high):
    """The solid of ``surface`` (a cone) scaled by ``factor`` about ``corner``, between the axial heights ``low`` and
    ``high`` from ``corner``. The cone keeps its reference plane, so the new face reads the asked radius."""
    import Part  # noqa: PLC0415

    cone = surface.copy()
    cone.scale(corner, factor)
    lift = (cone.Center - corner).dot(cone.Axis)  # 0: the corner lies in the reference plane
    slant = math.cos(cone.SemiAngle)
    lateral = cone.toShape(0.0, 2.0 * math.pi, (low - lift) / slant, (high - lift) / slant)
    caps = [Part.Face(Part.Wire([edge])) for edge in lateral.Edges if type(edge.Curve).__name__ == "Circle"]
    solid = Part.Solid(Part.Shell([lateral, *caps]))
    if solid.Volume < 0:
        solid.reverse()
    return solid


def _on_walls_or_cone(face, walls, centre, axis, radius, semi) -> bool:
    """Whether ``face`` lies on one of the wall planes or on the new cone."""
    kind = _kind(face)
    if kind == "Plane":
        point, normal = face.Surface.Position, face.Surface.Axis
        return any(abs(abs(normal.dot(n)) - 1.0) < 1e-9 and abs((point - p).dot(n)) < 1e-6 for p, n in walls)
    if kind == "Cone":
        s = face.Surface
        offset = s.Center - centre
        across = offset - axis * offset.dot(axis)
        expected = radius + offset.dot(axis) * math.tan(semi)
        return abs(abs(s.Axis.dot(axis)) - 1.0) < 1e-9 and across.Length < 1e-6 and abs(s.Radius - expected) < 1e-6
    return False


def _strangers(solid, region, allowed, planes, tolerance) -> list:
    """1-based numbers of the faces of ``solid`` other than ``allowed`` (or lying in one of ``planes``, the end
    planes K stops on) that reach into ``region``."""
    box = region.BoundBox
    box.enlarge(tolerance * 10)
    found = []
    for number, face in enumerate(solid.Faces, start=1):
        if not face.BoundBox.intersect(box) or any(face.isSame(a) for a in allowed):
            continue
        if _kind(face) == "Plane" and any(abs(abs(face.Surface.Axis.dot(n)) - 1.0) < 1e-9
                                          and abs((face.Surface.Position - p).dot(n)) < 1e-6 for p, n in planes):
            continue
        try:
            inside = face.common(region)
        except Exception:  # noqa: BLE001 - cannot tell: treat it as in the way
            found.append(number)
            continue
        if inside.Faces and inside.Area > tolerance:
            found.append(number)
    return found
