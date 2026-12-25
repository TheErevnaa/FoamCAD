# SPDX-License-Identifier: LGPL-2.1-or-later
"""A point-in-solid test that holds on freeform solids (BUG-300, BUG-301).

OCCT's `Solid.isInside` is unreliable on freeform solids: it answers False for a point 0.05 mm inside a thin
B-spline solid, and not the same answer twice. A decision made from that False -- "this operand was dropped",
"the offset goes outward", "the opening left no wall behind" -- is a coin flip.

`contains` keeps OCCT's answer where it is dependable and checks the one that is not:

- True from OCCT is kept (no false positive has been seen);
- False on a solid whose faces are all analytic is kept (the classifier is exact there);
- False on a freeform solid made of closed solids is checked at the nearest boundary point (BUG-4472): a
  point is inside a closed solid exactly when it lies behind the outward normal of the solid's boundary at
  the boundary point nearest to it (on an edge, behind the sum of the normals of the faces that meet there).
  That needs no mesh, only one distToShape per solid whose box holds the point. Each solid is asked on its
  own, so a compound of overlapping solids is still their union;
- otherwise (an open shell, the nearest point on a vertex, a normal almost square to the way to the point)
  False is confirmed by the generalized winding number of a watertight tessellation of the solid (1 inside,
  0 outside; the sum of the signed solid angles of its triangles / 4 pi). The tessellation is made once per
  solid and cached.

The tessellation is as coarse as the point allows: a point at distance D from the boundary needs a mesh within
D / COARSEN of it, not the 0.01 mm floor. On a roof-sized skin the 0.01 mm mesh is 755 thousand triangles and
81 s, on the Porsche body millions and minutes, for a wall probe 1 mm from the surface that a 0.125 mm mesh
decides in a few seconds (fix round 3, r3-perf).

Each mesh is built from per-face arrays, not one Python tuple per triangle (BUG-4305: a probe 0.15 mm from the
Porsche arch skin needs a mesh of millions of triangles). Since BUG-4472 such a probe is decided at its
nearest boundary point and builds no mesh.

A point within `tol` of the boundary counts as inside when `on_surface` is True and as outside when it is False,
as with `isInside`.
"""

from __future__ import annotations

ANALYTIC = {"Plane", "Cylinder", "Cone", "Sphere", "Toroid"}
#: Chord deflection (mm) of the tessellation, and its floor as a fraction of the solid's bounding-box diagonal.
#: A point nearer the boundary than the deflection has a winding number near 1/2 and is decided by its distance.
DEFLECTION = 0.01
DEFLECTION_FLOOR = 1e-6
#: The mesh is built within the point's distance to the boundary divided by this (never below DEFLECTION), and
#: never coarser than this fraction of the bounding-box diagonal.
COARSEN = 8.0
DEFLECTION_CEIL = 1e-2
#: Winding number above which a point is inside.
INSIDE_ABOVE = 0.5
#: Winding numbers beyond these are clear of the boundary; between them the distance to the boundary is asked.
CLEAR_INSIDE, CLEAR_OUTSIDE = 0.95, 0.05
#: The nearest boundary point decides only when the way from it to the point is at least this far (cosine)
#: from square to its normal; at a true nearest point inside a face the two are parallel (cosine 1).
SIDE_COS = 0.1
#: Solids whose tessellations are kept (most recent last).
CACHE_SIZE = 6
_cache: list = []


def is_analytic(solid) -> bool:
    return all(type(f.Surface).__name__ in ANALYTIC for f in solid.Faces)


def _floor(solid) -> float:
    return max(DEFLECTION, DEFLECTION_FLOOR * solid.BoundBox.DiagonalLength)


def triangles(solid, deflection=None):
    """(n, 3, 3) array of the oriented triangles of `solid`'s boundary within `deflection` (default: the
    finest, DEFLECTION), cached per solid; a cached mesh at least as fine as asked is reused."""
    import numpy as np  # noqa: PLC0415

    key = (solid.hashCode(), solid.Orientation, len(solid.Faces))
    defl = deflection or _floor(solid)
    for k, d, value in _cache:
        if k == key and d <= defl * (1.0 + 1e-9):
            return value
    tris = []
    for face in solid.Faces:
        points, facets = face.tessellate(defl)
        if facets:
            corners = np.array([(p.x, p.y, p.z) for p in points], dtype=float)
            tris.append(corners[np.asarray(facets, dtype=np.intp)])
    array = np.concatenate(tris) if tris else np.zeros((0, 3, 3))
    _cache[:] = [e for e in _cache if not (e[0] == key and e[1] > defl)]  # the finer mesh supersedes
    _cache.append((key, defl, array))
    del _cache[:-CACHE_SIZE]
    return array


def winding_number(solid, point, deflection=None) -> float:
    """Generalized winding number of the tessellated boundary of `solid` around `point`."""
    import numpy as np  # noqa: PLC0415

    t = triangles(solid, deflection)
    if not len(t):
        return 0.0
    p = np.array([point.x, point.y, point.z]) if hasattr(point, "x") else np.asarray(point, float)
    a, b, c = t[:, 0] - p, t[:, 1] - p, t[:, 2] - p
    la, lb, lc = (np.linalg.norm(x, axis=1) for x in (a, b, c))
    num = np.einsum("ij,ij->i", a, np.cross(b, c))
    den = (la * lb * lc + np.einsum("ij,ij->i", a, b) * lc + np.einsum("ij,ij->i", b, c) * la
           + np.einsum("ij,ij->i", c, a) * lb)
    return float(np.arctan2(num, den).sum() / (2.0 * np.pi))


def contains(solid, point, tol=1e-6, on_surface=True, analytic=None) -> bool:
    """True when `point` is inside `solid` (on its surface counts when `on_surface`). A caller with many points for
    one solid gives `is_analytic(solid)` as `analytic`, so it is not asked for each."""
    if solid.isInside(point, tol, on_surface):
        return True
    try:
        if is_analytic(solid) if analytic is None else analytic:
            return False
        _, Part = _foamcad()
        floor = _floor(solid)
        box = solid.BoundBox
        margin = max(tol, 1e-9)
        if not (box.XMin - margin <= point.x <= box.XMax + margin and box.YMin - margin <= point.y <= box.YMax + margin
                and box.ZMin - margin <= point.z <= box.ZMax + margin):
            return False  # outside the bounding box: outside the solid
        # to the boundary, not to the solid: distToShape answers 0 for a point inside a solid
        boundary, vertex = Part.Compound(solid.Faces), Part.Vertex(point)
        nearest = boundary.distToShape(vertex)
        distance = nearest[0]
        if distance <= margin:
            return bool(on_surface)
        side = _nearest_side(solid, boundary, nearest, point, vertex, Part)
        if side is not None:
            return side
        defl = min(max(floor, distance / COARSEN), max(floor, DEFLECTION_CEIL * box.DiagonalLength))
        w = winding_number(solid, point, defl)
        if w < CLEAR_OUTSIDE:
            return False
        if w > CLEAR_INSIDE and on_surface:
            return True
        # Near the boundary the winding number is neither 0 nor 1, and the mesh itself lies up to its
        # deflection off the true surface: a point that must be strictly inside, or that is not clear
        # of the mesh, is decided by its distance to the boundary, and OCCT's False stands within the band.
        return w > INSIDE_ABOVE and distance > 2.0 * defl
    except Exception:  # noqa: BLE001 - not a solid that can be tessellated: OCCT's answer stands
        return False


def _in_box(box, point, margin=0.0) -> bool:
    return (box.XMin - margin <= point.x <= box.XMax + margin and box.YMin - margin <= point.y <= box.YMax + margin
            and box.ZMin - margin <= point.z <= box.ZMax + margin)


def _nearest_side(shape, boundary, nearest, point, vertex, Part):
    """True / False when the nearest boundary points of the closed solids of `shape` decide whether `point`
    is inside one of them, None when they do not (BUG-4472). `nearest` is `boundary.distToShape(vertex)`,
    `boundary` the compound of all the faces of `shape`."""
    solids = shape.Solids
    if not solids or sum(len(s.Faces) for s in solids) != len(shape.Faces) or not all(s.isClosed() for s in solids):
        return None  # loose faces, shared faces or an open shell: no outward side to read
    if len(solids) == 1:
        return _behind(boundary, nearest, point)
    undecided = False
    for solid in solids:
        if not _in_box(solid.BoundBox, point):
            continue
        faces = Part.Compound(solid.Faces)
        side = _behind(faces, faces.distToShape(vertex), point)
        if side:
            return True
        undecided |= side is None
    return None if undecided else False


def _behind(faces, nearest, point):
    """True when `point` lies behind the outward normal at each nearest point of `faces` (the oriented faces
    of one closed solid), False when in front of it at each, None when a nearest point is on a vertex, the
    normal is almost square to the way to the point, or the nearest points disagree."""
    try:
        _, pairs, supports = nearest
        verdicts = set()
        for (q, _), (kind, index, param, *_rest) in zip(pairs, supports):
            if index < 0:
                return None
            if kind == "Face":
                normal = faces.Faces[index].normalAt(*param)
            elif kind == "Edge":  # behind the sum of the normals of the faces meeting there
                edge, normal = faces.Edges[index], None
                for face in faces.Faces:
                    if any(e.isSame(edge) for e in face.Edges):
                        n = face.normalAt(*face.Surface.parameter(q))
                        normal = n if normal is None else normal + n
                if normal is None:
                    return None
            else:
                return None
            way = point - q
            if way.Length == 0.0 or normal.Length == 0.0:
                return None
            cos = way.dot(normal) / (way.Length * normal.Length)
            if abs(cos) < SIDE_COS:
                return None
            verdicts.add(cos < 0.0)
        return verdicts.pop() if len(verdicts) == 1 else None
    except Exception:  # noqa: BLE001 - a normal OCCT cannot give: the winding number decides
        return None


def _foamcad():
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415
    return FoamApp, Part
