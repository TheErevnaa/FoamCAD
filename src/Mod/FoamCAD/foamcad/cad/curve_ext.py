# SPDX-License-Identifier: LGPL-2.1-or-later
"""D5 (SF-2): curve tools the Surface tab was missing.

- ``CAD.CURVE.OFFSET`` (R2-m15): an offset of a curve in its own plane (``planar``) or along a face
  (``surface``); a signed distance, positive to the left of the curve's direction seen from the plane or
  face normal. The offset is a spline through points offset one by one, so it is as smooth as the
  source; the measured distance error and a self-intersection check are reported and refuse a bad one. A planar
  chain of several edges is offset edge by edge with sharp corner joins (``offset_chain``).
- ``CAD.CURVE.TRIM`` (R2-B3): cut a curve at a boundary curve or face and keep one piece.
- ``CAD.CURVE.ON_SURFACE`` (R2-m8): a spline drawn in a face's (u, v) space, mapped onto the face; the
  typed points are fractions of the face's parameter range, or 3D points projected onto the face.
- ``CAD.CURVE.MESH_SECTION`` (R2-m17): polylines (or smoothed splines) where planes at stations along an
  axis cut a mesh; a shape source is tessellated first.

Every result is a FeaturePython that keeps its sources as links, so editing a source recomputes it and
it survives save and reopen. The parameters live in one JSON property.
"""

from __future__ import annotations

import json
import math

from ..facade.envelope import OperationArtifact
from .curves import (
    _Proxy,
    _element,
    _needed,
    _proxy_view,
    _resolve,
    _t,
)
from .face_links import followed
from .handlers import GeometryError, _doc, _foamcad, _object, _recompute, _record, _require
from .units import UnitError, to_mm, to_scalar

OFFSET_MODES = ("planar", "surface")
TRIM_KEEPS = ("start", "end", "between", "inside", "outside", "point")
KINDS = ("offset", "trim", "on_surface", "mesh_section", "project_curves")
#: Samples along a curve for an offset (per curve, at least).
OFFSET_SAMPLES = 160
#: Samples along the UV spline of a curve on a surface.
SURFACE_SAMPLES = 96
#: A curve lies on its face (surface mode) or in its plane (planar mode) within this fraction of its size.
ON_FACE_FRACTION = 1e-4
#: The measured offset distance may differ from the typed one by this fraction before the offset is refused.
OFFSET_FRACTION = 0.02
MESH_TOLERANCE = 1e-6
MAX_STATIONS = 400


# ------------------------------------------------------------------ pure helpers


def stations_from(value) -> list:
    """Stations (mm) from a list; distinct and in increasing order."""
    if not isinstance(value, (list, tuple)) or not value:
        raise GeometryError("stations must be a non-empty list of positions along the axis")
    if len(value) > MAX_STATIONS:
        raise GeometryError(f"stations lists {len(value)} positions; at most {MAX_STATIONS}")
    try:
        out = [to_mm(v) for v in value]
    except UnitError as exc:
        raise GeometryError(f"stations: {exc}") from None
    if len(set(round(s, 9) for s in out)) != len(out):
        raise GeometryError("stations must be distinct")
    return sorted(out)


def uv_points(value) -> list:
    """[(u, v)] fractions 0..1 from a list of pairs."""
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        raise GeometryError("uv needs at least two [u, v] points (fractions 0..1 of the face's parameter range)")
    out = []
    for pair in value:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise GeometryError(f"every uv entry is [u, v]; got {pair!r}")
        try:
            u, v = (float(to_scalar(c, bare_ok=True)) for c in pair)
        except UnitError as exc:
            raise GeometryError(f"uv: {exc}") from None
        if not (0.0 <= u <= 1.0 and 0.0 <= v <= 1.0):
            raise GeometryError(f"uv {[u, v]} is outside 0..1; the points are fractions of the face's range")
        out.append((u, v))
    for a, b in zip(out, out[1:]):
        if abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) < 1e-9:
            raise GeometryError(f"uv points {a} repeat")
    return out


def pieces(parameters, first, last, keep):
    """The (a, b) parameter span a curve keeps when cut at *parameters* (sorted, interior)."""
    if not parameters:
        raise ValueError("the boundary does not cut the curve")
    if keep == "start":
        return first, parameters[0]
    if keep == "end":
        return parameters[-1], last
    if keep == "between":
        if len(parameters) < 2:
            raise ValueError("between needs the boundary to cut the curve twice")
        return parameters[0], parameters[-1]
    raise ValueError(f"keep {keep!r} is not a curve cut")


# ------------------------------------------------------------------ kernel side


def _sample_params(edge, count):
    u0, u1 = edge.FirstParameter, edge.LastParameter
    return [u0 + (u1 - u0) * i / (count - 1) for i in range(count)]


def _plane_normal(points, axis=None):
    """Unit normal of the best-fit plane of *points*, and the largest distance from it (mm)."""
    import numpy  # noqa: PLC0415

    FoamApp = _foamcad()
    array = numpy.array([[p.x, p.y, p.z] for p in points])
    centre = array.mean(axis=0)
    if axis is not None:
        normal = numpy.array([axis.x, axis.y, axis.z], dtype=float)
        normal /= numpy.linalg.norm(normal)
    else:
        _u, s, vt = numpy.linalg.svd(array - centre)
        if s[1] < 1e-9 * max(s[0], 1.0):
            raise GeometryError("a straight curve has no plane; give normal (the offset plane's normal) "
                                "or a face to offset on")
        normal = vt[2]
    gap = float(numpy.abs((array - centre) @ normal).max())
    return FoamApp.Vector(*normal), gap


def _interpolate(points, closed):
    import Part  # noqa: PLC0415

    curve = Part.BSplineCurve()
    pts = list(points[:-1] if closed else points)
    curve.interpolate(Points=pts, PeriodicFlag=bool(closed))
    return curve.toShape()


def offset_curve(edge, distance, face=None, normal=None):
    """(shape, report) of *edge* offset by *distance* mm in its plane, or along *face*."""
    FoamApp = _foamcad()
    if edge.Length < 1e-6:
        raise GeometryError("the curve is too short to offset")
    closed = edge.isClosed()
    params = _sample_params(edge, OFFSET_SAMPLES)
    sources = [edge.valueAt(u) for u in params]
    tangents = [edge.tangentAt(u) for u in params]
    size = max(edge.BoundBox.DiagonalLength, 1e-6)
    report = {"mode": "surface" if face is not None else "planar", "distance_mm": distance}
    out = []
    if face is None:
        plane, gap = _plane_normal(sources, normal)
        if gap > ON_FACE_FRACTION * size * 10 and normal is None:
            raise GeometryError(f"the curve is not planar (it leaves its best-fit plane by {gap:.3g} mm); "
                                f"offset it on a face, or give normal to offset in a chosen plane")
        report["plane_deviation_mm"] = round(gap, 9)
        for p, t in zip(sources, tangents):
            side = plane.cross(t)
            if side.Length < 1e-12:
                raise GeometryError("the curve runs along the offset plane's normal; choose another normal")
            side.normalize()
            out.append(p + side * distance)
    else:
        surface = face.Surface
        worst = 0.0
        for p, t in zip(sources, tangents):
            u, v = surface.parameter(p)
            onface = surface.value(u, v)
            worst = max(worst, (onface - p).Length)
            n = surface.normal(u, v)
            if face.Orientation == "Reversed":
                n = n * -1.0
            side = n.cross(t)
            if side.Length < 1e-12:
                raise GeometryError("the curve is tangent to the face normal; it cannot be offset on the face")
            side.normalize()
            u2, v2 = surface.parameter(p + side * distance)
            q = surface.value(u2, v2)
            out.append(q)
        if worst > max(1e-3, ON_FACE_FRACTION * size * 10):
            raise GeometryError(f"the curve does not lie on the face (it is {worst:.3g} mm off it); project it "
                                f"onto the face first")
        report["on_face_deviation_mm"] = round(worst, 9)
        off = [i for i, q in enumerate(out) if face.distToShape(_vertex(q))[0] > 1e-5
               or not face.isInside(q, 1e-5, True)]
        if off:
            raise GeometryError(f"the offset runs off the face at {100.0 * off[0] / (len(out) - 1):.0f}% of the "
                                f"curve; use a smaller distance or a larger face")
    shape = _interpolate(out, closed)
    # the measured distance: every offset sample against the source curve
    errors = []
    for q in out[:: max(1, len(out) // 40)]:
        errors.append(abs(edge.distToShape(_vertex(q))[0] - abs(distance)))
    measured = max(errors)
    report["distance_error_mm"] = round(measured, 9)
    if measured > max(OFFSET_FRACTION * abs(distance), 1e-4):
        raise GeometryError(f"the offset does not keep the distance {abs(distance):g} mm (it is off by "
                            f"{measured:.3g} mm): the distance exceeds the curve's radius of curvature on "
                            f"that side, or the face bends too sharply. Use a smaller distance or the other side")
    report["length_mm"] = round(shape.Length, 6)
    return shape, report


def _vertex(point):
    import Part  # noqa: PLC0415

    return Part.Vertex(point)


def _counterclockwise(plane, points):
    """*plane* turned so a closed curve through *points* runs counter-clockwise about it: the left of the curve's
    direction is then inside, as for a counter-clockwise circle in its fitted plane (BUG-2748: the sign of a fitted
    normal alone is arbitrary)."""
    area = plane * 0.0
    for a, b in zip(points, points[1:] + points[:1]):
        area += a.cross(b)
    return plane * -1.0 if area.dot(plane) < 0 else plane


def offset_chain(wire, distance, normal=None):
    """(shape, report) of a chain of edges offset by *distance* mm in its plane, with sharp corner joins.

    The stock 2D offset (``makeOffset2D``, intersection joins) does the work: each edge moves by exactly the
    distance and neighbours are extended or cut to meet, so a 20 x 5 rectangle offset outward by 1 gives the
    22 x 7 one (length 58). The sign follows the single-curve rule: positive to the left of the chain's direction
    seen from the plane normal. With no normal a closed chain is seen from the side it runs counter-clockwise, so a
    positive distance goes inside and a negative one outside, as for a circle (BUG-2748). An open chain gives an
    open, one-sided offset."""
    import Part  # noqa: PLC0415

    FoamApp = _foamcad()
    if wire.Length < 1e-6:
        raise GeometryError("the curve is too short to offset")
    closed = wire.isClosed()
    sources = wire.discretize(Number=max(OFFSET_SAMPLES, 8 * len(wire.Edges)))
    if closed:
        sources = sources[:-1]
    size = max(wire.BoundBox.DiagonalLength, 1e-6)
    plane, gap = _plane_normal(sources, normal)
    if gap > ON_FACE_FRACTION * size * 10:
        raise GeometryError(f"the chain is not planar (it leaves its {'best-fit ' if normal is None else ''}plane "
                            f"by {gap:.3g} mm); offset its edges one by one on a face")
    if closed and normal is None:
        plane = _counterclockwise(plane, sources)
    centre = sum(sources, FoamApp.Vector()) * (1.0 / len(sources))
    frame = FoamApp.Placement(centre, FoamApp.Rotation(FoamApp.Vector(0, 0, 1), plane)).toMatrix()
    local = wire.copy()
    local.transformShape(frame.inverse(), True)
    # the side the distance asks for, at the middle of the first edge: left of its direction about +Z
    first = local.OrderedEdges[0]
    mid = first.FirstParameter + 0.5 * (first.LastParameter - first.FirstParameter)
    tangent = first.tangentAt(mid)
    if first.Orientation == "Reversed":
        tangent = tangent * -1.0
    left = FoamApp.Vector(0, 0, 1).cross(tangent)
    left.normalize()
    probe = Part.Vertex(first.valueAt(mid) + left * distance)
    candidates = []
    for signed in (abs(distance), -abs(distance)):
        try:
            shape = local.makeOffset2D(signed, join=2, openResult=not closed)
        except Exception:  # noqa: BLE001 - OCC refuses an offset that collapses the chain
            continue
        if not shape.isNull() and shape.Edges:
            candidates.append((shape.distToShape(probe)[0], shape))
    tol = max(OFFSET_FRACTION * abs(distance), 1e-4)
    if not candidates or min(c[0] for c in candidates) > tol:
        raise GeometryError(f"the chain cannot be offset by {abs(distance):g} mm on that side: the offset "
                            f"collapses; use a smaller distance or the other side")
    shape = min(candidates, key=lambda c: c[0])[1]
    shape.transformShape(frame, True)  # in the geometry: a placed result moved with the feature
    # the measured distance: the middle of every offset edge keeps it, and no point of the offset comes closer
    errors, nearest = [], abs(distance)
    for e in shape.Edges:
        middle = e.valueAt(0.5 * (e.FirstParameter + e.LastParameter))
        errors.append(abs(wire.distToShape(Part.Vertex(middle))[0] - abs(distance)))
        nearest = min([nearest] + [wire.distToShape(Part.Vertex(p))[0] for p in e.discretize(Number=12)])
    measured = max(max(errors), abs(distance) - nearest)
    if measured > tol:
        raise GeometryError(f"the chain offset does not keep the distance {abs(distance):g} mm (it is off by "
                            f"{measured:.3g} mm): the distance exceeds an arc's radius or a short edge on that "
                            f"side. Use a smaller distance or the other side")
    report = {"mode": "planar", "distance_mm": distance, "plane_deviation_mm": round(gap, 9),
              "distance_error_mm": round(measured, 9), "edges": len(wire.Edges), "join": "sharp",
              "closed": closed, "length_mm": round(shape.Length, 6)}
    return shape, report


def _wire_of(shape, src):
    """The one chain the edges of *shape* make, as a wire."""
    import Part  # noqa: PLC0415

    wires = Part.sortEdges(shape.Edges)
    if len(wires) != 1:
        raise GeometryError(f"{src.Name} is {len(wires)} separate curves; pick one edge or a single chain")
    return Part.Wire(wires[0])


def trim_curve(edge, boundary, keep, point=None, tolerance=0.01):
    """(shape, report) of *edge* cut at *boundary* (an edge shape, or a face shape) keeping one piece."""
    import Part  # noqa: PLC0415

    report = {"keep": keep}
    faces = list(getattr(boundary, "Faces", ()))
    if faces:
        if keep not in ("inside", "outside", "point"):
            raise GeometryError(f"a face boundary keeps the inside or the outside of the face; got keep={keep!r}")
        whole = Part.makeCompound(faces)
        inside = edge.common(whole)
        outside = edge.cut(whole)
        report["pieces"] = {"inside": len(inside.Edges), "outside": len(outside.Edges)}
        if keep == "point":
            if point is None:
                raise GeometryError("keep 'point' needs point: a position on the piece to keep")
            candidates = [e for e in inside.Edges + outside.Edges]
            best = min(candidates, key=lambda e: e.distToShape(_vertex(point))[0]) if candidates else None
            kept = [best] if best is not None else []
        else:
            kept = list((inside if keep == "inside" else outside).Edges)
        if not kept:
            raise GeometryError(f"nothing of the curve lies {keep} the face; the curve does not cross it")
        shape = Part.makeCompound(kept) if len(kept) > 1 else kept[0]
        report["length_mm"] = round(shape.Length, 6)
        return shape, report
    if keep not in ("start", "end", "between", "point"):
        raise GeometryError(f"a curve boundary keeps the start, end or between its cuts (or a point); got {keep!r}")
    cuts = []
    for e in boundary.Edges:
        distance, pairs, _info = edge.distToShape(e)
        if distance > tolerance:
            continue
        for a, _b in pairs:
            cuts.append(a)
        for v in edge.section(e).Vertexes:
            cuts.append(v.Point)
    if not cuts:
        raise GeometryError(f"the boundary does not meet the curve within {tolerance:g} mm; nothing to cut at")
    curve = edge.Curve
    u0, u1 = edge.FirstParameter, edge.LastParameter
    params = []
    for c in cuts:
        u = curve.parameter(c)
        if u0 + 1e-9 < u < u1 - 1e-9 and all(abs(u - w) > 1e-7 * (u1 - u0) for w in params):
            params.append(u)
    params.sort()
    report["cuts"] = len(params)
    if not params:
        raise GeometryError("the boundary only touches the curve's end; there is nothing to cut off")
    if keep == "point":
        if point is None:
            raise GeometryError("keep 'point' needs point: a position on the piece to keep")
        bounds = [u0] + params + [u1]
        spans = list(zip(bounds, bounds[1:]))
        span = min(spans, key=lambda s: Part.Edge(curve, s[0], s[1]).distToShape(_vertex(point))[0])
    else:
        try:
            span = pieces(params, u0, u1, keep)
        except ValueError as exc:
            raise GeometryError(str(exc)) from None
    shape = Part.Edge(curve, span[0], span[1])
    report["length_mm"] = round(shape.Length, 6)
    return shape, report


def surface_spline(face, uv, closed=False, points=None):
    """(shape, report) of the spline through *uv* (fractions of the face's range) mapped onto *face*."""
    import Part  # noqa: PLC0415
    from FoamApp import Base  # noqa: PLC0415

    surface = face.Surface
    u0, u1, v0, v1 = face.ParameterRange
    if points is not None:
        pairs = []
        for p in points:
            u, v = surface.parameter(p)
            pairs.append((u, v))
            if (surface.value(u, v) - p).Length > max(1e-3, 1e-3 * face.BoundBox.DiagonalLength):
                raise GeometryError(f"point {_t(p)} is {(surface.value(u, v) - p).Length:.3g} mm off the face's "
                                    f"surface; points are projected on it only when they lie on it")
    else:
        pairs = [(u0 + a * (u1 - u0), v0 + b * (v1 - v0)) for a, b in uv]
    if closed and len(pairs) < 3:
        raise GeometryError("a closed spline on a surface needs at least 3 points")
    curve = Part.Geom2d.BSplineCurve2d()
    curve.interpolate([Base.Vector2d(u, v) for u, v in (pairs + [pairs[0]] if closed else pairs)])
    edge = curve.toShape(surface)
    # every sample must lie on the face: a trimmed face has holes in its (u, v) space
    samples = edge.discretize(Number=SURFACE_SAMPLES)
    worst, off = 0.0, None
    for i, p in enumerate(samples):
        worst = max(worst, face.distToShape(_vertex(p))[0])
        if off is None and not face.isInside(p, 1e-5, True):
            off = i
    if off is not None:
        raise GeometryError(f"the spline leaves the face at {100.0 * off / (len(samples) - 1):.0f}% of its length "
                            f"(the face is trimmed there); move the points inside the face")
    report = {"uv_points": len(pairs), "closed": bool(closed), "surface_deviation_mm": round(worst, 9),
              "length_mm": round(edge.Length, 6)}
    return edge, report


def _chain(polys, tol):
    """Join polylines whose ends coincide (a tessellated seam splits a loop in two)."""
    polys = [list(q) for q in polys]
    joined = True
    while joined:
        joined = False
        for i, a in enumerate(polys):
            for j in range(i + 1, len(polys)):
                b = polys[j]
                for fa, fb in ((a, b), (a, b[::-1]), (a[::-1], b), (a[::-1], b[::-1])):
                    if (fa[-1] - fb[0]).Length < tol:
                        polys[i] = fa + fb[1:]
                        del polys[j]
                        joined = True
                        break
                if joined:
                    break
            if joined:
                break
    return polys


#: M7 D-B039-4: a smooth section is fitted through its polyline cut into pieces no longer than 1/128 of its length; a
#: spline through the corners alone of a box's section bulged 23 % past the mesh (40 mm wide became 49.3 mm)
SMOOTH_PIECES = 128


def _densified(points, pieces=SMOOTH_PIECES):
    """*points* with each segment longer than the run's length / *pieces* split evenly (the ends are kept)."""
    total = sum((b - a).Length for a, b in zip(points, points[1:]))
    if total <= 0:
        return list(points)
    out = list(points[:1])
    for a, b in zip(points, points[1:]):
        k = max(1, int(round((b - a).Length * pieces / total)))
        out.extend(a + (b - a) * (j / k) for j in range(1, k + 1))
    return out


def mesh_sections(mesh, axis, stations, smooth=False):
    """(shape, per-station counts) of the polylines where planes at *stations* along *axis* cut *mesh*."""
    import Part  # noqa: PLC0415

    FoamApp = _foamcad()
    axis = FoamApp.Vector(axis)
    axis.normalize()
    box = mesh.BoundBox
    along = [box.XMin * axis.x + box.YMin * axis.y + box.ZMin * axis.z,
             box.XMax * axis.x + box.YMax * axis.y + box.ZMax * axis.z]
    corners = [FoamApp.Vector(x, y, z) for x in (box.XMin, box.XMax) for y in (box.YMin, box.YMax)
               for z in (box.ZMin, box.ZMax)]
    low, high = min(c.dot(axis) for c in corners), max(c.dot(axis) for c in corners)
    out = [s for s in stations if not low - 1e-9 <= s <= high + 1e-9]
    if out:
        raise GeometryError(f"stations {[round(s, 6) for s in out]} lie outside the mesh "
                            f"({low:.6g} .. {high:.6g} mm along the axis)")
    planes = [((axis.x * s, axis.y * s, axis.z * s), (axis.x, axis.y, axis.z)) for s in stations]
    sections = mesh.crossSections(planes, MESH_TOLERANCE)
    edges, counts = [], []
    for polylines in sections:
        n = 0
        for poly in _chain([list(q) for q in polylines if len(q) >= 2], 1e-6):
            if len(poly) < 2:
                continue
            closed = (poly[0] - poly[-1]).Length < 1e-9
            if smooth and len(poly) >= 4:
                try:
                    edges.append(_interpolate(_densified([FoamApp.Vector(p) for p in poly]), closed))
                    n += 1
                    continue
                except Exception:  # noqa: BLE001 - a degenerate run keeps its polyline
                    pass
            edges.append(Part.makePolygon([FoamApp.Vector(p) for p in poly]))
            n += 1
        counts.append(n)
    if not edges:
        raise GeometryError("no plane cuts the mesh; check the axis and the stations")
    return Part.makeCompound(edges), counts, along


def project_curves(edge_a, dir_a, edge_b, dir_b):
    """(shape, report): where curve A swept along *dir_a* meets curve B swept along *dir_b*.

    This is SolidWorks' "sketch on sketch" projected curve: the intersection of the two extruded sheets.
    """
    import Part  # noqa: PLC0415

    reach = (edge_a.BoundBox.DiagonalLength + edge_b.BoundBox.DiagonalLength) * 2.0 + 1.0
    sheets = []
    for edge, d in ((edge_a, dir_a), (edge_b, dir_b)):
        unit = d * (1.0 / d.Length)
        moved = edge.copy()
        moved.translate(unit * (-reach))
        sheets.append(moved.extrude(unit * (2.0 * reach)))
    cut = sheets[0].section(sheets[1])
    edges = list(cut.Edges)
    if not edges:
        raise GeometryError("the two curves do not cross when projected along these directions; "
                            "change a direction or move a curve")
    return Part.makeCompound(edges), {"edges": len(edges), "length_mm": round(sum(e.Length for e in edges), 6)}


# ------------------------------------------------------------------ the feature


def _mesh_of(obj):
    """The Mesh of a mesh object, or of a shape object tessellated finely."""
    import Mesh  # noqa: PLC0415

    mesh = getattr(obj, "Mesh", None)
    if mesh is not None:
        return mesh
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull() or not shape.Faces:
        raise GeometryError(f"{obj.Name} is neither a mesh nor a shape with faces")
    return Mesh.Mesh(shape.tessellate(max(shape.BoundBox.DiagonalLength * 1e-3, 1e-3)))


def _mesh_print(obj) -> str:
    """What tells one mesh from another, of the mesh a section is cut from ("" when it is not cut from a mesh)."""
    mesh = getattr(obj.Source[0], "Mesh", None) if obj.Kind == "mesh_section" and obj.Source else None
    if mesh is None:
        return ""
    box = mesh.BoundBox
    return " ".join(f"{v:.9g}" for v in (mesh.CountPoints, mesh.CountFacets, mesh.Area, box.XMin, box.YMin, box.ZMin,
                                         box.XMax, box.YMax, box.ZMax))


class CurveToolFeature(_Proxy):
    """FeaturePython of the D5 curve tools: Kind, linked sources and the JSON parameters."""

    def onDocumentRestored(self, obj):
        super().onDocumentRestored(obj)
        if "MeshRead" not in obj.PropertiesList:
            self._note_mesh(obj)

    @staticmethod
    def _note_mesh(obj):
        read = _mesh_print(obj)
        if read and "MeshRead" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "MeshRead", "CurveTool", "The mesh the section was cut from")
            obj.setEditorMode("MeshRead", 2)
        if read and obj.MeshRead != read:
            obj.MeshRead = read

    def mustExecute(self, obj):
        """F-5-7: a mesh put in the place of another does not mark what is made from it (it is an output of its object)."""
        return "MeshRead" in obj.PropertiesList and obj.MeshRead != _mesh_print(obj)

    @staticmethod
    def setup(obj, kind, source, face=None, boundary=None, data=None):
        group = "CurveTool"
        obj.addProperty("App::PropertyString", "Kind", group, "offset, trim, on_surface or mesh_section")
        obj.addProperty("App::PropertyLinkSub", "Source", group, "Curve, mesh or face the tool starts from")
        obj.addProperty("App::PropertyLinkSub", "Face", group, "Face the curve is offset along")
        obj.addProperty("App::PropertyLinkSub", "Boundary", group, "Curve or face the curve is trimmed at")
        obj.addProperty("App::PropertyString", "Data", group, "Parameters (JSON)")
        obj.addProperty("App::PropertyString", "Report", group, "Measured result (JSON, read-only)")
        obj.Kind, obj.Data = kind, json.dumps(data or {}, sort_keys=True)
        if source is not None:
            obj.Source = source
        if face is not None:
            obj.Face = face
        if boundary is not None:
            obj.Boundary = boundary
        obj.setEditorMode("Report", 1)
        CurveToolFeature(obj)

    @staticmethod
    def build(obj):
        """(shape, report) from the object's links and data; raises GeometryError."""
        data = json.loads(obj.Data or "{}")
        kind = obj.Kind
        FoamApp = _foamcad()
        if kind == "mesh_section":
            mesh = _mesh_of(obj.Source[0])
            shape, counts, _along = mesh_sections(mesh, data["axis"], data["stations"], data.get("smooth", False))
            return shape, {"stations": data["stations"], "polylines_per_station": counts}
        if kind == "on_surface":
            src, subs = obj.Source
            face = _element(src, subs[0])
            points = [FoamApp.Vector(*p) for p in data["points"]] if data.get("points") else None
            return surface_spline(face, data.get("uv"), data.get("closed", False), points)
        src, subs = obj.Source
        edge = _element(src, subs[0] if subs and subs[0] else "")
        if not hasattr(edge, "Edges") or not edge.Edges:
            raise GeometryError(f"{src.Name} has no edge")
        # BUG-2748: a planar offset keeps a chain's edges and corners; merging them into one spline lost both
        chain = (kind == "offset" and len(edge.Edges) > 1
                 and not (obj.Face is not None and obj.Face[0] is not None))
        if chain:
            edge = _wire_of(edge, src)
        else:
            edge = edge.Edges[0] if len(edge.Edges) == 1 else _single_edge(edge, src)
        if kind == "project_curves":
            bsrc, bsubs = obj.Boundary
            other = _element(bsrc, bsubs[0] if bsubs and bsubs[0] else "")
            other = other.Edges[0] if len(other.Edges) == 1 else _single_edge(other, bsrc)
            world = data.get("frame") == "world"  # BUG-2491: both curves in the world, the result back in obj's frame
            if world:
                from .partdesign import result_from_world, to_world  # noqa: PLC0415

                edge, other = to_world(src, edge), to_world(bsrc, other)
            shape, report = project_curves(edge, FoamApp.Vector(*data["direction"]), other,
                                           FoamApp.Vector(*data["target_direction"]))
            return (result_from_world(obj, shape) if world else shape), report
        # BUG-2494: frame "world" reads the normal / point in the world: every linked shape goes there, the
        # result comes back into obj's frame. No key (every older feature): the sources' own frame.
        world = data.get("frame") == "world"
        if world:
            from .partdesign import result_from_world, to_world  # noqa: PLC0415

            edge = to_world(src, edge)
        if kind == "offset":
            face = None
            if obj.Face is not None and obj.Face[0] is not None:
                face = _element(obj.Face[0], obj.Face[1][0])
                face = to_world(obj.Face[0], face) if world else face
            normal = FoamApp.Vector(*data["normal"]) if data.get("normal") else None
            if chain:
                shape, report = offset_chain(edge, data["distance"], normal)
                return (result_from_world(obj, shape) if world else shape), report
            shape, report = offset_curve(edge, data["distance"], face, normal)
            return (result_from_world(obj, shape) if world else shape), report
        if kind == "trim":
            bsrc, bsubs = obj.Boundary
            boundary = _element(bsrc, bsubs[0] if bsubs and bsubs[0] else "")
            boundary = to_world(bsrc, boundary) if world else boundary
            point = FoamApp.Vector(*data["point"]) if data.get("point") else None
            shape, report = trim_curve(edge, boundary, data["keep"], point, data.get("tolerance", 0.01))
            return (result_from_world(obj, shape) if world else shape), report
        raise GeometryError(f"unknown curve tool kind {kind!r}")

    @followed("Source", "Face", "Boundary")
    def execute(self, obj):
        if obj.Source is None:
            return
        shape, report = self.build(obj)
        obj.Shape = shape
        obj.Report = json.dumps(report, sort_keys=True)
        self._note_mesh(obj)


def _single_edge(shape, src):
    """One edge from a wire/compound of edges: they must join into a single open or closed chain."""
    import Part  # noqa: PLC0415

    wires = Part.sortEdges(shape.Edges)
    if len(wires) != 1:
        raise GeometryError(f"{src.Name} is {len(wires)} separate curves; pick one edge or a single chain")
    wire = Part.Wire(wires[0])
    try:
        return wire.approximate(Tol2d=1e-7, Tol3d=1e-5, MaxSegments=200, MaxDegree=8).toShape()
    except Exception as exc:  # noqa: BLE001 - OCC refuses a chain it cannot merge
        raise GeometryError(f"{src.Name} has several edges that do not merge into one curve; pick a single "
                            f"edge ({exc})") from None


# ------------------------------------------------------------------ handlers


def _distance(params, key="distance"):
    value = _needed_param(params, key)
    try:
        return to_mm(value)
    except UnitError as exc:
        raise GeometryError(f"{key}: {exc}") from None


def _needed_param(params, key):
    if params.get(key) is None:
        raise GeometryError(f"parameter {key!r} is required")
    return params[key]


def _vector3(value, key):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise GeometryError(f"{key} must be [x, y, z]")
    try:
        return [to_mm(c) for c in value]
    except UnitError as exc:
        raise GeometryError(f"{key}: {exc}") from None


def _finish(ctx, obj, kind, report_extra=None):
    _proxy_view(obj)
    _recompute(ctx, obj)
    _record(ctx, obj)
    report = json.loads(obj.Report or "{}")
    report.update(report_extra or {})
    report["object"] = obj.Name
    ctx.artifacts.append(OperationArtifact(kind=kind, payload=report))


def _frame(params, data, op) -> None:
    """BUG-2494: ``frame="world"`` stored in the feature's data; "target" (the default) stores nothing, so every
    older feature replays unchanged."""
    from .partdesign import frame_option  # noqa: PLC0415

    if frame_option(params, op):
        data["frame"] = "world"


def curve_offset(ctx) -> None:
    """CAD.CURVE.OFFSET (R2-m15)."""
    params = ctx.command.params
    obj_src, sub = _resolve(ctx, _require(ctx, "source"), ("Edge",))
    distance = _distance(params)
    if abs(distance) < 1e-9:
        raise GeometryError("distance must not be zero")
    mode = str(params.get("mode", "planar")).lower()
    if mode not in OFFSET_MODES:
        raise GeometryError(f"mode {mode!r} must be planar or surface")
    face_link, data = None, {"distance": distance}
    if mode == "surface":
        ref = _needed(ctx, params.get("face"), "face", "in surface mode (the face to offset along)")
        fobj, fsub = _resolve(ctx, ref, ("Face",))
        if not fsub:
            raise GeometryError("face must name one face, e.g. 'Body.Face2'")
        face_link = (fobj, [fsub])
    elif params.get("face") is not None:
        raise GeometryError("face applies to the surface mode; planar mode offsets in the curve's own plane")
    if params.get("normal") is not None:
        if mode != "planar":
            raise GeometryError("normal applies to the planar mode")
        from .features import _place_axis  # noqa: PLC0415

        axis = _place_axis(params["normal"])
        data["normal"] = [axis.x, axis.y, axis.z]
    _frame(params, data, "CAD.CURVE.OFFSET")
    shape = _element(obj_src, sub)
    if not shape.Edges:
        raise GeometryError(f"{obj_src.Name} has no edges to offset")
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "OffsetCurve"))
    CurveToolFeature.setup(obj, "offset", (obj_src, [sub] if sub else []), face=face_link, data=data)
    _finish(ctx, obj, "curve_offset")


def curve_trim(ctx) -> None:
    """CAD.CURVE.TRIM (R2-B3)."""
    params = ctx.command.params
    src, sub = _resolve(ctx, _require(ctx, "source"), ("Edge",))
    bsrc, bsub = _resolve(ctx, _require(ctx, "boundary"), ("Edge", "Face"))
    if bsrc is src:
        raise GeometryError("a curve cannot be trimmed by its own object")
    keep = str(params.get("keep", "start")).lower()
    if keep not in TRIM_KEEPS:
        raise GeometryError(f"keep {keep!r} must be one of {', '.join(TRIM_KEEPS)}")
    data = {"keep": keep, "tolerance": to_mm(params["tolerance"]) if params.get("tolerance") is not None else 0.01}
    if params.get("point") is not None:
        data["point"] = _vector3(params["point"], "point")
    _frame(params, data, "CAD.CURVE.TRIM")
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "TrimmedCurve"))
    CurveToolFeature.setup(obj, "trim", (src, [sub] if sub else []),
                           boundary=(bsrc, [bsub] if bsub else []), data=data)
    _finish(ctx, obj, "curve_trim")


def curve_on_surface(ctx) -> None:
    """CAD.CURVE.ON_SURFACE (R2-m8)."""
    params = ctx.command.params
    fobj, fsub = _resolve(ctx, _require(ctx, "face"), ("Face",))
    if not fsub:
        raise GeometryError("face must name one face, e.g. 'Body.Face2'")
    given = [k for k in ("uv", "points") if params.get(k) is not None]
    if len(given) != 1:
        raise GeometryError(f"give exactly one of uv (fractions of the face's range) or points; got {given or 'none'}")
    data = {"closed": bool(params.get("closed", False))}
    if given[0] == "uv":
        data["uv"] = uv_points(params["uv"])
    else:
        pts = params["points"]
        if not isinstance(pts, (list, tuple)) or len(pts) < 2:
            raise GeometryError("points needs at least two [x, y, z] points")
        data["points"] = [_vector3(p, "points") for p in pts]
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "SurfaceSpline"))
    CurveToolFeature.setup(obj, "on_surface", (fobj, [fsub]), data=data)
    _finish(ctx, obj, "curve_on_surface")


def curve_mesh_section(ctx) -> None:
    """CAD.CURVE.MESH_SECTION (R2-m17)."""
    params = ctx.command.params
    src = _object(ctx, _require(ctx, "source"))
    from .features import _place_axis  # noqa: PLC0415

    axis = _place_axis(params.get("axis", "X"))
    stations = stations_from(_require(ctx, "stations"))
    _mesh_of(src)  # refuses an object with no mesh or shape
    data = {"axis": [axis.x, axis.y, axis.z], "stations": stations, "smooth": bool(params.get("smooth", False))}
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "MeshSections"))
    CurveToolFeature.setup(obj, "mesh_section", (src, []), data=data)
    _finish(ctx, obj, "curve_mesh_section")


def curve_project_curves(ctx) -> None:
    """CAD.CURVE.PROJECT mode=curve (R2-m10, R2-B3): the intersection of two curves' projection sheets."""
    params = ctx.command.params
    src, sub = _resolve(ctx, _require(ctx, "source"), ("Edge",))
    ref = _needed(ctx, params.get("target"), "target", "in curve mode (the curve to project onto)")
    tobj, tsub = _resolve(ctx, ref, ("Edge",))
    if tobj is src:
        raise GeometryError("a curve cannot be projected onto its own object")
    from .features import _place_axis  # noqa: PLC0415

    d = _place_axis(_needed(ctx, params.get("direction"), "direction", "in curve mode (the direction the source is swept)"))
    td = _place_axis(_needed(ctx, params.get("target_direction"), "target_direction",
                             "in curve mode (the direction the target curve is swept)"))
    data = {"direction": [d.x, d.y, d.z], "target_direction": [td.x, td.y, td.z]}
    from .partdesign import frame_option  # noqa: PLC0415

    if frame_option(params, "CAD.CURVE.PROJECT"):  # BUG-2491: only then, so older features replay unchanged
        data["frame"] = "world"
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "ProjectedCurve"))
    CurveToolFeature.setup(obj, "project_curves", (src, [sub] if sub else []),
                           boundary=(tobj, [tsub] if tsub else []), data=data)
    _finish(ctx, obj, "curve_projection", {"mode": "curve"})


CURVE_EXT_HANDLERS = {
    "CAD.CURVE.OFFSET": curve_offset,
    "CAD.CURVE.TRIM": curve_trim,
    "CAD.CURVE.ON_SURFACE": curve_on_surface,
    "CAD.CURVE.MESH_SECTION": curve_mesh_section,
}
