# SPDX-License-Identifier: LGPL-2.1-or-later
"""Vertex chamfer and offset-face chamfer for CAD.CHAMFER (FT-8).

* ``vertex``: a corner is cut off by the plane through one point on each edge that
  meets at it, ``distance`` along that edge (``distance2``/``distance3`` give the second
  and third edge, in edge order, for an unequal corner).  The result is a live
  ``VertexChamferFeature`` that finds its corners again by name and position, so it survives
  edits that renumber the base or move the corner.
* ``offset_face``: the adjacent faces are offset inward by ``distance`` and the chamfer
  plane stands square to the bisector through the line where the offset faces meet.
  For two planar faces meeting at the included angle theta the cut is therefore an
  equal chamfer whose legs are 2*distance/sin(theta) (a square edge: twice the offset).
  The per-edge legs are worked out when the feature is made and handed to a stock
  Part::Chamfer.
"""

from __future__ import annotations

import json
import math


class ChamferExtError(Exception):
    """The vertex / offset chamfer cannot be built; the message says why."""


def _unit(v):
    return v * (1.0 / v.Length)


def vertex_edges(shape, vertex):
    """Edges of ``shape`` that end at ``vertex`` (closed / degenerate edges are not corners)."""
    import Part  # noqa: PLC0415

    return [e for e in shape.ancestorsOfType(vertex, Part.Edge) if not e.Degenerated and len(e.Vertexes) == 2
            and not e.Vertexes[0].isSame(e.Vertexes[-1])]


def point_along(edge, vertex, distance):
    """The point ``distance`` (arc length) from ``vertex`` along ``edge``."""
    if distance >= edge.Length - 1e-9:
        raise ChamferExtError(f"a distance of {distance:g} mm reaches or passes the far end of an edge of "
                              f"{edge.Length:.4g} mm; use a smaller distance")
    at_start = (vertex.Point - edge.valueAt(edge.FirstParameter)).Length < 1e-7
    length = distance if at_start else edge.Length - distance
    return edge.valueAt(edge.getParameterByLength(length))


def corner_tool(shape, vertex, distances):
    """The solid removed at ``vertex``: the pyramid from the corner to the points cut on its edges."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    edges = vertex_edges(shape, vertex)
    if len(edges) < 3:
        raise ChamferExtError(f"a vertex chamfer needs a corner of three or more edges; this vertex has "
                              f"{len(edges)}. Use an edge chamfer for it")
    edges.sort(key=lambda e: next(i for i, x in enumerate(shape.Edges) if x.isSame(e)))
    points = [point_along(e, vertex, distances[min(i, len(distances) - 1)]) for i, e in enumerate(edges)]
    apex = vertex.Point
    centre = FoamApp.Vector()
    for p in points:
        centre += p
    centre *= 1.0 / len(points)
    axis = _unit(centre - apex)
    ref = _unit(points[0] - apex - axis * (points[0] - apex).dot(axis))
    side = axis.cross(ref)
    points.sort(key=lambda p: math.atan2((p - apex).dot(side), (p - apex).dot(ref)))
    faces = []
    for i, p in enumerate(points):
        q = points[(i + 1) % len(points)]
        faces.append(Part.Face(Part.makePolygon([apex, p, q, apex])))
    if len(points) == 3:
        faces.append(Part.Face(Part.makePolygon([*points, points[0]])))
    else:
        for i, p in enumerate(points):
            q = points[(i + 1) % len(points)]
            faces.append(Part.Face(Part.makePolygon([centre, p, q, centre])))
    solid = Part.Solid(Part.Shell(faces))
    if solid.Volume < 0:
        solid.reverse()
    return solid


def vertex_chamfer(shape, vertices, distances):
    """``shape`` with each of ``vertices`` (Part.Vertex of it) chamfered; returns (result, removed volume)."""
    result = shape
    for vertex in vertices:
        tool = corner_tool(shape, vertex, distances)
        result = result.cut(tool)
    result = result.removeSplitter()
    if not result.Solids or not result.isValid():
        raise ChamferExtError("the chamfered corner left no valid solid; use a smaller distance")
    return result, abs(shape.Volume) - abs(result.Volume)


def _corner_names(obj):
    if "CornerNames" not in obj.PropertiesList:  # Hidden + Output: a record, writing it asks for no recompute
        obj.addProperty("App::PropertyStringList", "CornerNames", "Chamfer", "Element names of the corners", 4 | 8)


def _corner(shape, here, name):
    """The 1-based number of the corner that was at `here` (world) and was called `name`; 0 when it is gone."""
    import Part  # noqa: PLC0415

    from .face_follow import find  # noqa: PLC0415

    found = find(name, Part.Vertex(here), shape) if name else []
    if len(found) == 1:
        return found[0]
    number = min(range(1, len(shape.Vertexes) + 1), key=lambda n: (shape.Vertexes[n - 1].Point - here).Length)
    return number if (shape.Vertexes[number - 1].Point - here).Length <= 1e-4 else 0


class VertexChamferFeature:
    """FeaturePython proxy: Base with the corners at ``Corners`` (base-local points) cut at ``Distances``."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, base, corners, distances):
        obj.addProperty("App::PropertyLink", "Base", "Chamfer")
        obj.addProperty("App::PropertyVectorList", "Corners", "Chamfer", "Corner points of Base, in its frame")
        obj.addProperty("App::PropertyString", "Distances", "Chamfer",
                        "Chamfer distance along each corner edge, as JSON [d1, d2, d3] (last repeats)")
        obj.addProperty("App::PropertyLength", "Distance", "Chamfer", "First (or only) corner distance")
        _corner_names(obj)
        obj.Base = base
        obj.Corners = list(corners)
        obj.Distances = json.dumps(list(distances))
        obj.Distance = distances[0]
        VertexChamferFeature(obj)

    def execute(self, obj):
        base = getattr(obj, "Base", None)
        if base is None or not obj.Corners:
            return
        shape = base.Shape
        distances = json.loads(obj.Distances)
        distances[0] = float(obj.Distance.Value)
        picked = []
        stored = list(getattr(obj, "CornerNames", None) or ())
        for index, corner in enumerate(obj.Corners):
            number = _corner(shape, base.Placement.multVec(corner),
                             stored[index] if len(stored) == len(obj.Corners) else "")
            if not number or number in picked:
                raise ChamferExtError(f"corner {corner} of {base.Name} is gone; re-pick the vertex")
            picked.append(number)
        obj.Shape = vertex_chamfer(shape, [shape.Vertexes[n - 1] for n in picked], distances)[0]
        self.keep(obj, base, picked)

    @staticmethod
    def keep(obj, base, picked):
        """Store what the corners are called and where they are now, for the next edit."""
        from .face_follow import name_of  # noqa: PLC0415

        _corner_names(obj)
        inverse, shape = base.Placement.inverse(), base.Shape
        names = [name_of(shape, f"Vertex{n}") for n in picked]
        corners = [inverse.multVec(shape.Vertexes[n - 1].Point) for n in picked]
        if names != list(obj.CornerNames):
            obj.CornerNames = names
        if any((a - b).Length > 1e-9 for a, b in zip(corners, obj.Corners)):
            obj.Corners = corners

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def offset_face_legs(shape, edge_indices, offset):
    """Equal chamfer leg for each 1-based edge so the cut passes through the offset-face intersection line."""
    import Part  # noqa: PLC0415

    legs = []
    for index in edge_indices:
        edge = shape.Edges[index - 1]
        faces = shape.ancestorsOfType(edge, Part.Face)
        if len(faces) != 2:
            raise ChamferExtError(f"Edge{index} is not shared by two faces; an offset-face chamfer needs a "
                                  "corner between two faces")
        mid = (edge.FirstParameter + edge.LastParameter) / 2.0
        p = edge.valueAt(mid)
        n1 = faces[0].normalAt(*faces[0].Surface.parameter(p))
        n2 = faces[1].normalAt(*faces[1].Surface.parameter(p))
        theta = math.pi - n1.getAngle(n2)  # included angle between the faces
        sine = abs(math.sin(theta))
        if sine < 1e-3:
            raise ChamferExtError(f"Edge{index} joins two faces that are (almost) tangent or folded flat; "
                                  "there is no corner to offset")
        legs.append(2.0 * offset / sine)
    return legs
