# SPDX-License-Identifier: LGPL-2.1-or-later
"""FT-13 Rib (``CAD.RIB``): an open profile grown into a web that joins the part.

The profile is an open curve (a line, arcs, a spline) that touches the part at its ends. The rib is the
material between the profile and the part, ``thickness`` wide:

* ``direction="parallel"``: the web lies in the sketch plane's direction. The profile is thickened along the
  sketch normal (both sides, one side or the other) and grown in the sketch plane, perpendicular to the
  profile's chord, until it meets the part.
* ``direction="normal"``: the profile is thickened in its own plane and grown along the sketch normal until it
  meets the part.

The growth direction is found from the part: the sign that meets material first from the profile is taken,
``flip`` reverses it. The profile ends are extended along their tangents (``extend``) so the rib reaches the
part when an end only touches it. ``draft`` makes the web thicker towards the part by that angle per wall, on
straight and curved (arc, spline) profiles alike.

Construction: grow the thickened profile far past the part, remove the part, and keep the pieces still joined
to the profile; that is exactly the gap between the profile and the part. The result is the part fused with
those pieces (one solid, a refusal otherwise). Tolerance: TOL_MM (1e-4 mm) for "touches the profile".
"""

from __future__ import annotations

import math

from ..facade.envelope import OperationArtifact
from .feature_common import (TOL_MM, base_object, check_solid, diagonal_mm, fuse_refined, plane_normal, profile_edges,
                             publish, refuse, sorted_wires)
from .handlers import GeometryError, HandlerContext, _foamcad, _require
from .safe_solid import solid_from_shell
from .units import to_deg, to_mm

OP = "CAD.RIB"
DIRECTIONS = ("parallel", "normal")
SIDES = ("both", "one", "reverse")
MAX_DRAFT_DEG = 30.0
#: A profile end this close to the part counts as touching it (and is extended into it).
TOUCH_MM = 1e-3


def _tangent_at(edge, end: bool):
    parameter = edge.LastParameter if end else edge.FirstParameter
    t = edge.tangentAt(parameter)
    return t if end else t * -1.0


def _chain(wire):
    """Edges of ``wire`` in order, each oriented along the chain."""
    return list(wire.OrderedEdges)


def _end_points(edges):
    first, last = edges[0], edges[-1]
    start = first.valueAt(first.FirstParameter) if first.Orientation != "Reversed" else first.valueAt(first.LastParameter)
    end = last.valueAt(last.LastParameter) if last.Orientation != "Reversed" else last.valueAt(last.FirstParameter)
    return start, end


def _extended_edges(edges, length: float, base_shape):
    """``edges`` with a tangent line added at each end that touches the part, so the web reaches into it."""
    import Part  # noqa: PLC0415

    out = list(edges)
    first, last = edges[0], edges[-1]
    start_point, end_point = _end_points(edges)
    if base_shape.distToShape(Part.Vertex(start_point))[0] <= TOUCH_MM:
        out.insert(0, Part.makeLine(start_point + _tangent_at(first, False) * length, start_point))
    if base_shape.distToShape(Part.Vertex(end_point))[0] <= TOUCH_MM:
        out.append(Part.makeLine(end_point, end_point + _tangent_at(last, True) * length))
    return out


def _chord(wire):
    pts = [wire.Vertexes[0].Point, wire.Vertexes[-1].Point]
    return pts[1] - pts[0]


def _growth(base_shape, wire, n, mode: str, flip: bool):
    """The unit growth direction: the sign (along the mode's axis) that meets the part first."""
    import Part  # noqa: PLC0415

    if mode == "normal":
        axis = n
    else:
        chord = _chord(wire)
        if chord.Length < TOL_MM:
            raise refuse(OP, "the profile starts and ends at the same point; a rib profile must be an open curve")
        axis = n.cross(chord)
        if axis.Length < 1e-9:
            raise refuse(OP, "the profile's chord is along the sketch normal; sketch the profile in the plane")
        axis.normalize()
    reach = diagonal_mm(base_shape) * 2.0
    samples = wire.discretize(Number=7)
    scores = {}
    for sign in (1.0, -1.0):
        hits, total = 0, 0.0
        for p in samples:
            ray = Part.makeLine(p, p + axis * (sign * reach))
            try:
                common = ray.common(base_shape)
            except Exception:  # noqa: BLE001 - a sample the kernel cannot intersect is simply no evidence
                continue
            if common.Edges:
                hits += 1
                total += min((p.distanceToPoint(v.Point) for e in common.Edges for v in e.Vertexes), default=0.0)
        scores[sign] = (hits, -total)
    if scores[1.0][0] == 0 and scores[-1.0][0] == 0:
        raise refuse(OP, "the profile never meets the part in either direction: move the profile so its ends "
                         "touch the part, or check that rib and part are in the same place")
    sign = 1.0 if scores[1.0] >= scores[-1.0] else -1.0
    if flip:
        sign = -sign
    return axis * sign


def _outline_of_edge(edge, lo: float, hi: float, n, mode: str, in_plane_normal):
    """Closed wire around ``edge`` thickened from ``lo`` to ``hi`` (signed offsets), plus its ribbon face."""
    import Part  # noqa: PLC0415

    if mode == "parallel":
        a = edge.copy()
        a.translate(n * lo)
        b = edge.copy()
        b.translate(n * hi)
    else:
        a = _offset_edge(edge, lo, in_plane_normal)
        b = _offset_edge(edge, hi, in_plane_normal)
    pa0, pa1 = a.valueAt(a.FirstParameter), a.valueAt(a.LastParameter)
    pb0, pb1 = b.valueAt(b.FirstParameter), b.valueAt(b.LastParameter)
    edges = [a, Part.makeLine(pa1, pb1), b, Part.makeLine(pb0, pa0)]
    return Part.Wire(Part.__sortEdges__(edges))


def _offset_edge(edge, distance: float, side_normal):
    """``edge`` offset in its plane by ``distance`` toward ``side_normal`` (a line or an arc)."""
    import Part  # noqa: PLC0415

    curve = edge.Curve
    if abs(distance) < 1e-12:
        return edge.copy()
    if isinstance(curve, Part.Line) or curve.TypeId == "Part::GeomLine":
        moved = edge.copy()
        moved.translate(side_normal * distance)
        return moved
    if isinstance(curve, Part.Circle):
        mid = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)
        toward_centre = (curve.Center - mid)
        toward_centre.normalize()
        # distance is signed along side_normal; toward the centre it shrinks the radius
        radius = curve.Radius + (-distance if toward_centre.dot(side_normal) > 0 else distance)
        if radius <= TOL_MM:
            raise refuse(OP, f"the rib thickness is larger than the profile arc radius ({curve.Radius:.4g} mm); "
                             f"use a thinner rib or a larger radius")
        circle = Part.Circle(curve.Center, curve.Axis, radius)
        return Part.Edge(circle, edge.FirstParameter, edge.LastParameter)
    wire = Part.Wire([edge])
    for sign in (1.0, -1.0):
        off = wire.makeOffset2D(sign * abs(distance), 0, False, True)
        pts = off.Edges[0].valueAt(off.Edges[0].FirstParameter)
        near = edge.valueAt(edge.FirstParameter)
        if (pts - near).dot(side_normal) * distance > 0:
            return off.Edges[0]
    raise GeometryError(f"{OP}: the profile curve cannot be offset in its plane")


def _piece(edge, lo, hi, n, g, length, mode, draft_deg, in_plane_normal):
    import Part  # noqa: PLC0415

    outline = _outline_of_edge(edge, lo, hi, n, mode, in_plane_normal)
    if draft_deg == 0.0:
        face = Part.Face(outline) if outline.isClosed() and _planar(outline) else None
        if face is None:
            ribbon = edge.copy()
            ribbon.translate(n * lo)
            face = ribbon.extrude(n * (hi - lo))
        return face.extrude(g * length)
    spread = length * math.tan(math.radians(draft_deg))
    far = _outline_of_edge(edge, lo - spread, hi + spread, n, mode, in_plane_normal)
    far.translate(g * length)
    if _planar(outline):
        return Part.makeLoft([outline, far], True, True)
    # BUG-910: a curved section (an arc or spline strip) has no planar cap, so the loft gives the ruled walls
    # only; the two ribbons along the profile close them and the sewn shell is the drafted web.
    caps = []
    for a, b, shift in ((lo, hi, n * 0.0), (lo - spread, hi + spread, g * length)):
        ribbon = edge.copy()
        ribbon.translate(n * a + shift)
        caps.append(ribbon.extrude(n * (b - a)).Faces[0])
    shell = Part.Shell(Part.makeLoft([outline, far], False, True).Faces + caps)
    shell.sewShape()
    shells = shell.Shells if shell.ShapeType != "Shell" else [shell]
    if len(shells) != 1 or not shells[0].isClosed():
        raise refuse(OP, "the drafted curved rib walls do not close into a solid; try draft = 0")
    solid = solid_from_shell(shells[0])
    if solid.Volume < 0:
        solid.reverse()
    return solid


def _profile_normal(owner, wire, base_shape):
    """The profile plane's normal. BUG-2743: a straight curve (a one-segment polyline or line) has no plane of its
    own, so it takes the plane through it and the nearest point of the part, the one the web grows toward."""
    import Part  # noqa: PLC0415

    points = list(wire.discretize(Number=9))
    chord = points[-1] - points[0]
    straight = chord.Length > TOL_MM and all(
        (p - points[0]).cross(chord).Length <= TOL_MM * chord.Length for p in points)
    if not straight or getattr(owner, "TypeId", "").startswith("Sketcher::"):
        return plane_normal(owner, [wire])
    mid = (points[0] + points[-1]) * 0.5
    toward = base_shape.distToShape(Part.Vertex(mid))[1][0][0] - mid
    toward = toward - chord * (toward.dot(chord) / chord.Length ** 2)
    if toward.Length <= TOL_MM:
        raise refuse(OP, "the straight profile touches the part along its length, so it gives no plane for the web; "
                         "draw the profile away from the part, or sketch it on a plane")
    n = chord.cross(toward)
    n.normalize()
    return n


def _planar(wire) -> bool:
    import Part  # noqa: PLC0415

    try:
        return Part.Face(wire).isValid() and abs(Part.Face(wire).Surface.Axis.Length - 1.0) < 1e-9
    except Exception:  # noqa: BLE001 - a non-planar wire has no plane face
        return False


def rib(ctx: HandlerContext) -> None:
    """CAD.RIB (FT-13): grow an open profile into a web between the profile and the part."""
    import Part  # noqa: PLC0415

    FoamApp = _foamcad()
    p = ctx.command.params
    base = base_object(ctx, OP)
    profile_ref = _require(ctx, "profile")
    thickness = to_mm(_require(ctx, "thickness"))
    if thickness <= TOL_MM:
        raise refuse(OP, "thickness must be greater than zero")
    mode = str(p.get("direction", "parallel")).lower()
    if mode not in DIRECTIONS:
        raise refuse(OP, f"unknown direction {mode!r}; supported: {', '.join(DIRECTIONS)}")
    side = str(p.get("side", "both")).lower()
    if side not in SIDES:
        raise refuse(OP, f"unknown side {side!r}; supported: {', '.join(SIDES)}")
    draft_deg = to_deg(p["draft"]) if p.get("draft") is not None else 0.0
    if not 0.0 <= draft_deg <= MAX_DRAFT_DEG:
        raise refuse(OP, f"draft must be between 0 and {MAX_DRAFT_DEG:g} degrees; got {draft_deg:g}")
    flip = bool(p.get("flip", False))
    extend = bool(p.get("extend", True))

    owner, raw = profile_edges(ctx, OP, profile_ref)
    wires = sorted_wires(OP, raw, "rib profile")
    if len(wires) != 1:
        raise refuse(OP, f"the rib profile is {len(wires)} separate curves; draw one connected open curve")
    wire = wires[0]
    if wire.isClosed():
        raise refuse(OP, ("the rib profile is closed; a rib grows from an open curve. To add a closed outline as a "
                         "block, Pull its sketch region (or Pad it)"))
    n = _profile_normal(owner, wire, base.Shape)
    base_shape = base.Shape
    g = _growth(base_shape, wire, n, mode, flip)
    lo, hi = {"both": (-thickness / 2.0, thickness / 2.0), "one": (0.0, thickness),
              "reverse": (-thickness, 0.0)}[side]
    reach = diagonal_mm(base_shape) * 2.0
    chain = _chain(wire)
    edges = _extended_edges(chain, reach, base_shape) if extend else chain
    pieces = []
    for edge in edges:
        # the in-plane left normal of this edge decides which side "one" lies on (normal direction)
        t = edge.tangentAt((edge.FirstParameter + edge.LastParameter) / 2.0)
        if edge.Orientation == "Reversed":
            t = t * -1.0
        in_plane = n.cross(t)
        in_plane.normalize()
        pieces.append(_piece(edge, lo, hi, n, g, reach, mode, draft_deg, in_plane))
    slab = pieces[0]
    if len(pieces) > 1:
        slab = pieces[0].fuse(pieces[1:])
    free = slab.cut(base_shape)
    marker = Part.makeCompound(chain)
    kept, dropped = [], 0
    for solid in free.Solids:
        if solid.distToShape(marker)[0] <= TOL_MM * 10.0:
            kept.append(solid)
        else:
            dropped += 1
    if not kept:
        raise refuse(OP, "the rib profile encloses no space between itself and the part: its ends must touch "
                         "the part and the growth direction must run toward it (try flip)")
    rib_solid = kept[0] if len(kept) == 1 else kept[0].fuse(kept[1:])
    # BUG-2998: a web the part does not close (a profile end that neither touches the part nor reaches it along
    # its tangent) runs round the part to the end of the growth sweep, many times the gap's volume. Refused.
    start = min(pt.dot(g) for pt in wire.discretize(Number=9))
    far = max(v.Point.dot(g) for v in rib_solid.Vertexes) - start
    if far >= reach - 1e-3:
        ends = ", ".join(f"{base_shape.distToShape(Part.Vertex(pt))[0]:.4g} mm" for pt in _end_points(chain))
        raise refuse(OP, f"the part does not close the rib: the web runs past the part instead of stopping on it "
                         f"(the profile ends are {ends} from the part). Draw the profile so both ends touch the "
                         f"part, or try flip")
    result = fuse_refined(base_shape, rib_solid)
    gain = result.Volume - base_shape.Volume
    if gain <= 1e-6:
        raise refuse(OP, "the rib adds no material: the profile lies inside the part")
    check_solid(OP, result, "ribbed part")
    publish(ctx, OP, result, "Rib", consumed=(owner, base))
    ctx.artifacts.append(OperationArtifact(kind="rib_report", payload={
        "base": base.Name, "profile": str(profile_ref), "direction": mode, "side": side,
        "thickness_mm": thickness, "draft_deg": draft_deg,
        "growth": [round(c, 9) for c in (g.x, g.y, g.z)], "rib_volume_mm3": round(gain, 6),
        "pieces_kept": len(kept), "pieces_dropped": dropped, "tolerance_mm": TOL_MM * 10.0}))


RIB_HANDLERS = {OP: rib}
