# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-920: vertex setback for a fillet where three filleted edges meet.

A plain fillet of the three edges of a corner makes the three rolling balls collide at the vertex. With a setback
``s`` the fillets stop ``s`` mm short of the vertex: the corner is first cut by the plane through the three points
``V + s t_i`` (``t_i`` the unit direction of edge i away from V) and the edges, now ending on that facet, are then
filleted. The corner ends in a flat triangular facet whose edges the three fillets run into, which is the
setback-blend topology of SolidWorks / SpaceClaim with a planar centre (no smooth N-sided patch is made; see
KNOWN_ISSUES). Only vertices where exactly three picked edges meet in a convex corner are set back.

``facet_plane`` and ``apex_of`` are pure (``Test/test_bug920_setback.py``).
"""

from __future__ import annotations

import math

#: The pyramid cutting the corner reaches this many times its height past the vertex so it contains the corner.
REACH = 1.0


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def _mul(a, k):
    return tuple(x * k for x in a)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a):
    n = math.sqrt(_dot(a, a))
    if n < 1e-14:
        raise ValueError("zero-length edge direction at the vertex")
    return _mul(a, 1.0 / n)


def facet_plane(vertex, dirs, setback):
    """``(points, normal, apex)``: the facet points ``V + s t_i``, the facet's unit normal (pointing from the vertex
    towards the material), and the pyramid apex past the vertex."""
    if len(dirs) != 3:
        raise ValueError("a setback corner needs exactly three edges")
    if not setback > 0.0:
        raise ValueError(f"setback must be greater than zero, got {setback:g} mm")
    ts = [_unit(d) for d in dirs]
    pts = [_add(vertex, _mul(t, setback)) for t in ts]
    n = _unit(_cross(_sub(pts[1], pts[0]), _sub(pts[2], pts[0])))
    if _dot(_sub(vertex, pts[0]), n) > 0.0:
        n = _mul(n, -1.0)
    if abs(_dot(_sub(vertex, pts[0]), n)) < 1e-9 * setback:
        raise ValueError("the three edges are coplanar at the vertex; there is no corner to set back")
    centre = _mul(_add(_add(pts[0], pts[1]), pts[2]), 1.0 / 3.0)
    apex = _add(vertex, _mul(_sub(vertex, centre), REACH))
    return pts, n, apex


def _vertex_groups(shape, edges):
    """{vertex index (0-based in shape.Vertexes): [edge, ...]} for the picked `edges`."""
    groups: dict = {}
    for edge in edges:
        for v in {tuple(round(c, 7) for c in (x.Point.x, x.Point.y, x.Point.z)) for x in edge.Vertexes}:
            groups.setdefault(v, []).append(edge)
    return groups


def _pyramid(pts, apex):
    import Part  # noqa: PLC0415
    from FoamApp import Vector  # noqa: PLC0415

    p = [Vector(*q) for q in pts]
    a = Vector(*apex)
    faces = [Part.Face(Part.makePolygon([x, y, z, x])) for x, y, z in
             ((p[0], p[1], p[2]), (a, p[0], p[1]), (a, p[1], p[2]), (a, p[2], p[0]))]
    solid = Part.makeSolid(Part.makeShell(faces))
    if solid.Volume < 0:
        solid.reverse()
    return solid


def build(shape, edge_indices, radius, setback):
    """(shape, report): the edges (1-based) of `shape` filleted with `radius`, stopping `setback` mm short of every
    convex vertex where exactly three of them meet. ValueError when no vertex qualifies or OCCT refuses."""
    import Part  # noqa: PLC0415
    from FoamApp import Vector  # noqa: PLC0415

    from . import section_blend as sb  # noqa: PLC0415

    originals = [shape.Edges[i - 1] for i in edge_indices]
    out, done = shape, []
    for key, group in _vertex_groups(shape, originals).items():
        if len(group) != 3:
            continue
        vertex = Vector(*key)
        dirs = []
        for edge in group:
            far = max(edge.Vertexes, key=lambda x: (x.Point - vertex).Length).Point
            dirs.append(tuple(far - vertex))
        try:
            pts, _n, apex = facet_plane(tuple(vertex), dirs, setback)
        except ValueError as exc:
            raise ValueError(f"vertex ({key[0]:g}, {key[1]:g}, {key[2]:g}): {exc}") from None
        for edge, p in zip(group, pts):
            if (Vector(*p) - vertex).Length >= edge.Length - 1e-9:
                raise ValueError(f"setback {setback:g} mm is not shorter than the {edge.Length:g} mm edge")
        tool = _pyramid(pts, apex)
        out = sb.apply_tools(out, [tool], [])
        done.append(key)
    if not done:
        raise ValueError("a setback needs a convex vertex where exactly three of the picked edges meet")
    pick = []
    for edge in originals:
        found = [e for e in out.Edges if e.Curve.__class__.__name__ == "Line" and edge.distToShape(
            Part.Vertex(e.valueAt(0.5 * (e.FirstParameter + e.LastParameter))))[0] < 1e-6]
        if not found:
            raise ValueError("an edge disappeared when its corner was cut")
        pick.extend(found)
    try:
        result = out.makeFillet(float(radius), pick)
    except Exception as exc:  # noqa: BLE001 - OCCT reports a refusal by raising
        # The three rounds meet the facet together; at some radii (4 mm against an 8 mm setback on a box corner)
        # OCCT refuses the set but takes the same edges one after another, each ending on the facet.
        try:
            result = out
            for edge in pick:
                mid = edge.valueAt(0.5 * (edge.FirstParameter + edge.LastParameter))
                here = [e for e in result.Edges if e.Curve.__class__.__name__ == "Line"
                        and e.distToShape(Part.Vertex(mid))[0] < 1e-6 and abs(e.Length - edge.Length) < 1e-6]
                result = result.makeFillet(float(radius), here)
        except Exception:  # noqa: BLE001
            raise ValueError(f"OCCT could not round the edges after the corner cut: {exc}") from exc
    if len(result.Solids) != 1 or not result.isValid() or not result.Volume > 0.0:
        raise ValueError("the setback fillet is not one valid solid")
    return result, {"method": "setback_facet", "setback_mm": float(setback), "vertices": len(done),
                    "radius_mm": float(radius)}
