# SPDX-License-Identifier: LGPL-2.1-or-later
"""Dome (``CAD.DOME``): raise a planar face into a dome of a given height, or press it in (``reverse``).

* A circular face gets an exact revolved cap: a spherical cap through the outline (the default) or half an
  ellipsoid (``elliptical``, whose edge is tangent to the side wall). Both are analytic faces.
* A convex face with four straight edges (a rectangle, a trapezoid) gets one Bezier patch: a single smooth bulge with
  no creases, its apex at the height (BUG-5204), never outside the outline (BUG-5196).
* Any other planar outline (polygon, slot, rounded rectangle) is lofted through copies of the outline (24, doubled until the volume settles to 1e-7)
  scaled about the face centroid and ends in the apex vertex. ``continuous`` (or ``elliptical``) makes the
  scale follow an ellipse, so the dome leaves the outline tangent to the side faces; otherwise it follows the
  spherical cap of the equal-area circle, up to that circle's radius; a taller one follows the ellipse too, as the
  cap would bulge out past the outline (BUG-5196). The lofted dome is a B-spline surface; its volume matches the closed
  form to 1e-4 relative.

The dome grows along the face's outward normal; ``reverse`` builds it inward and cuts it. On a face with holes
the dome is built over the outer outline and each hole is carried up through it along the normal, so the hole
stays open (BUG-913); a dent removes the material under the holes as well.
"""

from __future__ import annotations

import math

from ..facade.envelope import OperationArtifact
from .feature_common import check_solid, cut_refined, face_of, fuse_refined, publish, refuse
from .handlers import GeometryError, HandlerContext, _foamcad, _require
from .safe_solid import solid_from_shell
from .units import to_mm

OP = "CAD.DOME"
SECTIONS = 24


def _circle_of(face):
    wire = face.OuterWire
    if len(wire.Edges) != 1 or type(wire.Edges[0].Curve).__name__ != "Circle":
        return None
    curve = wire.Edges[0].Curve
    return curve.Center, curve.Radius


def _cap_solid(radius: float, height: float, elliptical: bool):
    """The revolved dome over a base circle of ``radius`` in the XY plane, rising along +Z."""
    import Part  # noqa: PLC0415

    FoamApp = _foamcad()
    V = FoamApp.Vector
    if elliptical:
        a, h = radius, height
        major, minor = ((V(a, 0, 0), V(0, 0, h)) if a >= h else (V(0, 0, h), V(a, 0, 0)))
        ellipse = Part.Ellipse(major, minor, V(0, 0, 0))
        arc = Part.ArcOfEllipse(ellipse, 0.0, math.pi / 2).toShape()
    else:
        big = (radius ** 2 + height ** 2) / (2.0 * height)
        cz = height - big
        start = math.atan2(-cz, radius)
        mid = 0.5 * (start + math.pi / 2)
        arc = Part.Arc(V(radius, 0, 0), V(big * math.cos(mid), 0, cz + big * math.sin(mid)), V(0, 0, height)).toShape()
    edges = [Part.makeLine(V(0, 0, 0), V(radius, 0, 0)), arc, Part.makeLine(V(0, 0, height), V(0, 0, 0))]
    profile = Part.Face(Part.Wire(Part.sortEdges(edges)[0]))
    return profile.revolve(V(0, 0, 0), V(0, 0, 1), 360.0)


def _quad_of(face):
    """The four corners, in order, of a convex face with four straight edges; else None."""
    wire = face.OuterWire
    if len(wire.Edges) != 4 or any(e.Curve.TypeId != "Part::GeomLine" for e in wire.Edges):
        return None
    corners = [v.Point for v in wire.OrderedVertexes]
    if len(corners) != 4:
        return None
    turns = [(corners[i - 1] - corners[i - 2]).cross(corners[i] - corners[i - 1]) for i in range(4)]
    return corners if all(t.Length > 1e-9 and t.dot(turns[0]) > 0 for t in turns) else None


def _patch_solid(face, corners, normal, height: float):
    """One biquadratic Bezier patch over a four-cornered face: flat along the outline, ``height`` high in the middle."""
    import Part  # noqa: PLC0415

    p0, p1, p2, p3 = corners
    surface = Part.BezierSurface()
    surface.increase(2, 2)
    for i in range(3):
        a = p0 + (p1 - p0) * (i / 2.0)
        b = p3 + (p2 - p3) * (i / 2.0)
        for j in range(3):
            pole = a + (b - a) * (j / 2.0)
            if i == 1 and j == 1:
                pole = pole + normal * (4.0 * height)  # the middle pole weighs 1/4 at the middle of the patch
            surface.setPole(i + 1, j + 1, pole)
    shell = Part.makeShell([surface.toShape(), face.copy()])
    shell.sewShape()
    solid = solid_from_shell(shell)
    if solid.Volume < 0:
        solid.reverse()
    return solid


def _loft_solid(face, normal, height: float, tangent: bool, sections: int = SECTIONS):
    """A dome over any planar outline: scaled copies of the outer wire, ending in the apex vertex."""
    import Part  # noqa: PLC0415

    FoamApp = _foamcad()
    centre = face.CenterOfMass
    area = face.Area
    a_eq = math.sqrt(area / math.pi)
    big = (a_eq ** 2 + height ** 2) / (2.0 * height)
    tangent = tangent or height > a_eq * (1.0 + 1e-9)
    wires = []
    for k in range(sections):
        if tangent:
            theta = (math.pi / 2.0) * k / sections
            z, s = height * math.sin(theta), math.cos(theta)
        else:
            z = height * k / sections
            s = math.sqrt(max(big ** 2 - (z - (height - big)) ** 2, 0.0)) / a_eq
        wire = face.OuterWire.copy()
        if s != 1.0:
            wire.scale(s, centre)
        wire.translate(normal * z)
        wires.append(wire)
    apex = Part.Vertex(centre + normal * height)
    return Part.makeLoft(wires + [apex], True, False, False)


def _no_loft(face, normal, height: float, tangent: bool, ref: str):
    """BUG-5199: the refusal of a dome the kernel cannot loft, with a height that does work when one was found."""
    for share in (0.5, 0.25, 0.1):
        try:
            tool = _loft_solid(face, normal, height * share, tangent)
            if tool.isValid() and tool.Volume > 0:
                return GeometryError(f"{OP}: the dome on {ref} could not be built at {height:g} mm; "
                                     f"{height * share:g} mm can be built")
        except Exception:  # noqa: BLE001 - not at this height either
            pass
    return GeometryError(f"{OP}: a dome cannot be built over the outline of {ref}, at this height or a smaller one; "
                         f"pick a face with a simpler outline, such as a rectangle or a circle")


def dome(ctx: HandlerContext) -> None:
    """CAD.DOME: dome (or dent) a planar face."""
    FoamApp = _foamcad()
    p = ctx.command.params
    obj, index, face = face_of(ctx, OP, _require(ctx, "face"))
    ref = f"{obj.Name}.Face{index}"
    if type(face.Surface).__name__ != "Plane":
        raise refuse(OP, f"{ref} is a {type(face.Surface).__name__.lower()} face; a dome needs a planar face "
                         f"(for a curved face, offset or thicken a surface instead)")
    import Part  # noqa: PLC0415

    holes = [w for w in face.Wires if not w.isSame(face.OuterWire)]
    outline = Part.Face(face.OuterWire) if holes else face
    height = to_mm(_require(ctx, "height"))
    if height <= 0:
        raise refuse(OP, "height must be greater than zero")
    reverse = bool(p.get("reverse", False))
    elliptical = bool(p.get("elliptical", False))
    continuous = bool(p.get("continuous", False))
    outward = face.normalAt(0, 0)
    outward.normalize()
    direction = outward * (-1.0 if reverse else 1.0)
    circle = _circle_of(face)
    if circle is not None:
        centre, radius = circle
        tool = _cap_solid(radius, height, elliptical)
        tool.Placement = FoamApp.Placement(centre, FoamApp.Rotation(FoamApp.Vector(0, 0, 1), direction))
        form = "elliptical" if elliptical else "spherical"
        if continuous:
            ctx.warnings.append(f"{OP}: continuous applies to non-circular outlines; the circular face {ref} "
                                f"uses {'the elliptical' if elliptical else 'a spherical'} dome (tick elliptical "
                                f"for a dome tangent to the side wall)")
    elif not (elliptical or continuous) and (corners := _quad_of(outline)) is not None:
        tool = _patch_solid(outline, corners, direction, height)
        form = "spherical"
    else:
        tangent = elliptical or continuous
        try:
            tool = _loft_solid(outline, direction, height, tangent)
        except Exception as exc:  # noqa: BLE001 - OCCT cannot loft over this outline
            raise _no_loft(outline, direction, height, tangent, ref) from exc
        # BUG-913: no analytic surface passes through a general outline, so refine the loft until it stops moving
        # (volume change below 1e-7 between a section count and its double, at most 192 sections).
        for sections in (2 * SECTIONS, 4 * SECTIONS, 8 * SECTIONS):
            finer = _loft_solid(outline, direction, height, tangent, sections)
            if finer.isNull() or not finer.isValid() or finer.Volume <= 0:
                break
            settled = abs(finer.Volume - tool.Volume) <= 1e-7 * finer.Volume
            tool = finer
            if settled:
                break
        form = "continuous" if tangent else "spherical"
    if tool is None or tool.isNull() or not tool.isValid() or tool.Volume <= 0:
        raise GeometryError(f"{OP}: the dome solid could not be built on {ref}; try a smaller height")
    if holes and not reverse:
        tool = tool.cut([Part.Face(w).extrude(direction * (height * 2.0)) for w in holes])
    base_shape = obj.Shape
    result = cut_refined(base_shape, tool) if reverse else fuse_refined(base_shape, tool)
    check_solid(OP, result, f"domed {obj.Name}")
    change = result.Volume - base_shape.Volume
    if (change > 0) == reverse or abs(change) < 1e-9:
        raise GeometryError(f"{OP}: the dome on {ref} {'removed' if not reverse else 'added'} no material"
                            f"{' (the dent is deeper than the part)' if reverse else ''}; check the height")
    reached = max((v.Point - face.CenterOfMass).dot(direction) for v in tool.Vertexes)
    name = str(p["name"]) if p.get("name") else f"{obj.Name}_Dome"
    made = publish(ctx, OP, result, "Dome", consumed=(obj,), name=name)
    ctx.artifacts.append(OperationArtifact(kind="dome_report", payload={
        "face": ref, "form": form, "reverse": reverse,
        "circular": circle is not None, "holes": len(holes), "requested_height_mm": round(height, 9),
        "apex_height_mm": round(reached, 9),
        "volume_change_mm3": round(change, 6), "result": made.Name,
        "tolerance": {"volume_relative": 1e-6 if circle is not None else 1e-4}}))


DOME_HANDLERS = {OP: dome}
