# SPDX-License-Identifier: LGPL-2.1-or-later
"""Measure extensions (FT-16): deltas, min/max distance, projection, section and mass override.

Pure geometry on Part shapes (millimetres): ``CAD.MEASURE`` and ``QUERY.GEOMETRY_PROPERTIES``
call these so both report the same numbers.

* ``pair_report`` -- the closest pair of points and its X/Y/Z deltas, the farthest distance
  between the two entities, and the distance projected onto a plane;
* ``section_properties`` -- area, perimeter, centroid and second moments of the cross-section
  a plane cuts through a solid;
* ``density_for_mass`` -- the density that gives a stated mass, so a measured part can carry a
  known (weighed) mass instead of a material guess.
"""

from __future__ import annotations

import math
import threading

PLANES = {"XY": ((0, 0, 1), (1, 0, 0)), "XZ": ((0, 1, 0), (1, 0, 0)), "YZ": ((1, 0, 0), (0, 1, 0))}


class MeasureExtError(Exception):
    """A measure option that cannot be honoured; the message says what to change."""


def _fc():
    import FoamApp  # noqa: PLC0415

    return FoamApp


def _round(x):
    return round(float(x), 9)


def _vec3(v):
    return [_round(v.x), _round(v.y), _round(v.z)]


def plane_frame(spec, resolve_face=None):
    """(normal, u-axis, a point on the plane) for 'XY'/'XZ'/'YZ' (through the origin), a planar
    'Obj.FaceN' (``resolve_face`` turns the reference into a Part face), or a normal vector."""
    FoamApp = _fc()
    if isinstance(spec, str) and spec.strip().upper() in PLANES:
        n, u = PLANES[spec.strip().upper()]
        return FoamApp.Vector(*n), FoamApp.Vector(*u), FoamApp.Vector()
    if isinstance(spec, str):
        if resolve_face is None:
            raise MeasureExtError(f"plane {spec!r} is not XY, XZ or YZ")
        face = resolve_face(spec)
        if getattr(face, "ShapeType", "") != "Face" or type(face.Surface).__name__ != "Plane":
            raise MeasureExtError(f"{spec} is not a planar face; pick a planar face or XY/XZ/YZ")
        u0, u1, v0, v1 = face.ParameterRange
        n = face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
        return n, _any_perpendicular(n), face.CenterOfMass
    n = FoamApp.Vector(*(float(getattr(c, "Value", c)) for c in spec))
    if n.Length < 1e-9:
        raise MeasureExtError("the plane normal is a zero vector")
    n.normalize()
    return n, _any_perpendicular(n), FoamApp.Vector()


def _any_perpendicular(n):
    FoamApp = _fc()
    helper = FoamApp.Vector(1, 0, 0) if abs(n.x) < 0.9 else FoamApp.Vector(0, 1, 0)
    u = helper - n * helper.dot(n)
    u.normalize()
    return u


class _Carrier:
    """One element whose points can move during refinement: a vertex (no parameters), a curved
    edge (t) or a curved face (u, v), with its parameter box."""

    def __init__(self, kind, element, box=()):
        self.kind, self.element, self.box = kind, element, list(box)
        self.closed = kind == "e" and element.isClosed()

    def point(self, params):
        if self.kind == "v":
            return self.element.Point
        if self.kind == "e":
            return self.element.valueAt(params[0])
        return self.element.valueAt(params[0], params[1])

    def valid(self, params):
        for value, (low, high) in zip(params, self.box):
            if not (self.closed and self.kind == "e") and not low - 1e-12 <= value <= high + 1e-12:
                return False
        if self.kind == "f":
            return bool(self.element.isPartOfDomain(params[0], params[1]))
        return True


def _carriers(shape, per_edge: int = 48, grid: int = 8):
    """(samples, exact): every sample as (point, carrier, params). Straight edges and planar faces
    need no samples of their own (a distance's maximum on them lies on their vertices or edges)."""
    samples = []
    for vertex in shape.Vertexes:
        samples.append((vertex.Point, _Carrier("v", vertex), ()))
    exact = True
    for edge in shape.Edges:
        if edge.Degenerated:  # a sphere's or cone's pole: no curve, its vertex is listed
            continue
        if type(_geometry(edge)).__name__ in ("Line", "LineSegment"):
            continue
        exact = False
        t0, t1 = edge.FirstParameter, edge.LastParameter
        carrier = _Carrier("e", edge, ((t0, t1),))
        for i in range(per_edge + 1):
            t = t0 + (t1 - t0) * i / per_edge
            samples.append((edge.valueAt(t), carrier, (t,)))
    for face in shape.Faces:
        if type(face.Surface).__name__ == "Plane":
            continue
        exact = False
        u0, u1, v0, v1 = face.ParameterRange
        carrier = _Carrier("f", face, ((u0, u1), (v0, v1)))
        for i in range(grid + 1):
            for j in range(grid + 1):
                u, v = u0 + (u1 - u0) * i / grid, v0 + (v1 - v0) * j / grid
                if face.isPartOfDomain(u, v):
                    samples.append((face.valueAt(u, v), carrier, (u, v)))
    if not samples:
        samples.append((shape.BoundBox.Center, _Carrier("v", shape.Vertexes[0]) if shape.Vertexes
                        else None, ()))
    return samples, exact


def _best_pairs(sa, sb, keep: int = 8):
    """Indices of the ``keep`` farthest sample pairs, at most one per carrier pair."""
    try:
        import numpy as np  # noqa: PLC0415

        a = np.array([[p.x, p.y, p.z] for p, _c, _t in sa])
        b = np.array([[p.x, p.y, p.z] for p, _c, _t in sb])
        d2 = ((a[:, None, :] - b[None, :, :]) ** 2).sum(axis=2)
        order = np.argsort(d2, axis=None)[::-1]
        flat = ((int(k) // len(sb), int(k) % len(sb)) for k in order)
    except ImportError:  # pragma: no cover - numpy ships with FoamCAD
        flat = iter(sorted(((i, j) for i in range(len(sa)) for j in range(len(sb))),
                           key=lambda ij: -(sa[ij[0]][0] - sb[ij[1]][0]).Length))
    out, seen = [], set()
    for i, j in flat:
        key = (id(sa[i][1]), id(sb[j][1]))
        if key in seen:
            continue
        seen.add(key)
        out.append((i, j))
        if len(out) >= keep:
            break
    return out


def _refine(ca, ta, cb, tb):
    """Compass search over both carriers' parameters for a local maximum of the distance."""
    params = list(ta) + list(tb)
    split = len(ta)
    boxes = ca.box + cb.box
    steps = [(high - low) / 16.0 or 1e-3 for low, high in boxes]
    floors = [max(abs(high - low), 1.0) * 1e-12 for low, high in boxes]

    def value(x):
        return (cb.point(x[split:]) - ca.point(x[:split])).Length

    best = value(params)
    for _ in range(4000):
        moved = False
        for k in range(len(params)):
            for sign in (1.0, -1.0):
                trial = list(params)
                trial[k] += sign * steps[k]
                side, local = (ca, trial[:split]) if k < split else (cb, trial[split:])
                if not side.valid(local):
                    continue
                d = value(trial)
                if d > best + 1e-15:
                    params, best, moved = trial, d, True
                    break
        if not moved:
            steps = [s * 0.5 for s in steps]
            if all(s < f for s, f in zip(steps, floors)):
                break
    return best, ca.point(params[:split]), cb.point(params[split:])


def farthest_distance(a, b):
    """(distance, point on a, point on b, kind): the largest separation of any two points of the entities.

    ``kind`` is ``exact`` for straight-edged entities (the maximum is between two vertices) and
    ``refined`` otherwise: the farthest sample pairs over vertices, curved edges and curved faces
    are polished by a local search over the curve/surface parameters until the step is below
    1e-12 of the parameter range (BUG-873), so the value no longer depends on the sampling.
    """
    sa, exact_a = _carriers(a)
    sb, exact_b = _carriers(b)
    best = (-1.0, None, None)
    for i, j in _best_pairs(sa, sb):
        (pa, ca, ta), (pb, cb, tb) = sa[i], sb[j]
        d = (pb - pa).Length
        if d > best[0]:
            best = (d, pa, pb)
        if ca is None or cb is None or (not ta and not tb):
            continue
        refined = _refine(ca, ta, cb, tb)
        if refined[0] > best[0]:
            best = refined
    exact = exact_a and exact_b
    return best[0], best[1], best[2], "exact" if exact else "refined"


def pair_report(a, b, project_on=None, resolve_face=None) -> dict:
    """The FT-16 numbers for two entities; keys are mm."""
    distance, pairs, _info = a.distToShape(b)
    p, q = pairs[0]
    delta = q - p
    report = {
        "min_distance_mm": _round(distance),
        "closest_points_mm": {"first": _vec3(p), "second": _vec3(q)},
        "closest_delta_mm": _vec3(delta),
        "closest_delta_abs_mm": [_round(abs(delta.x)), _round(abs(delta.y)), _round(abs(delta.z))],
    }
    far, fp, fq, kind = farthest_distance(a, b)
    report["max_distance_mm"] = _round(far)
    report["max_distance_points_mm"] = {"first": _vec3(fp), "second": _vec3(fq)}
    report["max_distance_kind"] = kind
    if project_on is not None:
        normal, u, _origin = plane_frame(project_on, resolve_face)
        flat = delta - normal * delta.dot(normal)
        v = normal.cross(u)
        report["projected"] = {
            "plane_normal": _vec3(normal),
            "distance_mm": _round(flat.Length),
            "in_plane_mm": [_round(flat.dot(u)), _round(flat.dot(v))],
            "normal_offset_mm": _round(delta.dot(normal)),
            "note": "between the closest points of the two entities, projected onto the plane",
        }
    report.update(axis_extras(a, b))
    return report


def axis_extras(a, b) -> dict:
    """P29-199, for CAD.MEASURE (MCP) as for the Measure panel: the angle of two picks where one is a cylinder's or
    cone's axis, and a body's volume inertia about a straight edge or round face's axis (mm^5; times a density in
    kg/mm^3 for kg mm^2)."""
    extras: dict = {}
    if axis_direction(a) is not None or axis_direction(b) is not None:
        da = _direction(a) or axis_direction(a)
        db = _direction(b) or axis_direction(b)
        angle = undirected_angle(da, db) if da is not None and db is not None else None
        if angle is not None:
            extras["axis_angle_deg"] = _round(angle)
    for index, (body, line) in enumerate(((a, _line_of(b)), (b, _line_of(a)))):
        if line is not None and _solids(body):
            extras["inertia_about_line_mm5"] = _round(inertia_about_line(body, *line))
            extras["inertia_body"] = ("first", "second")[index]
            extras["inertia_line_mm"] = {"point": list(line[0]), "direction": list(line[1])}
            break
    return extras


def section_properties(shape, spec, offset_mm: float = 0.0, resolve_face=None) -> dict:
    """Area, perimeter, centroid and second moments of the section the plane cuts through ``shape``.

    Moments are about the section centroid, along the plane's in-plane axes u and v:
    ``i_u`` = integral of v^2 dA (resists bending about u), ``i_v`` likewise, ``i_uv`` the product of
    inertia, ``j`` the polar moment, and the principal values/angle of the (i_u, i_v, i_uv) tensor.
    """
    import Part  # noqa: PLC0415

    FoamApp = _fc()
    normal, u, origin = plane_frame(spec, resolve_face)
    d = origin.dot(normal) + float(offset_mm)
    if not shape.Solids:
        raise MeasureExtError("a section needs a solid; this object has none")
    wires = shape.slice(normal, d)
    if not wires:
        box = shape.BoundBox
        low = min(FoamApp.Vector(x, y, z).dot(normal) for x in (box.XMin, box.XMax)
                  for y in (box.YMin, box.YMax) for z in (box.ZMin, box.ZMax))
        high = max(FoamApp.Vector(x, y, z).dot(normal) for x in (box.XMin, box.XMax)
                   for y in (box.YMin, box.YMax) for z in (box.ZMin, box.ZMax))
        raise MeasureExtError(f"the plane (offset {offset_mm:g} mm) misses the part: it spans {low:.4g} to {high:.4g} "
                              "mm along the plane normal")
    faces = Part.makeFace(wires, "Part::FaceMakerBullseye")
    sections = faces.Faces
    if not sections:
        raise MeasureExtError("the cut did not close into a section (open or non-manifold shape)")
    area = sum(f.Area for f in sections)
    centre = sections[0].CenterOfMass * (sections[0].Area / area)
    for f in sections[1:]:
        centre = centre + f.CenterOfMass * (f.Area / area)
    # Each region's inertia is about its own centroid; move it to the common one (parallel axis theorem).
    tensor = [[0.0] * 3 for _ in range(3)]
    for f in sections:
        m = f.MatrixOfInertia
        own = ((m.A11, m.A12, m.A13), (m.A21, m.A22, m.A23), (m.A31, m.A32, m.A33))
        d = f.CenterOfMass - centre
        dd = (d.x, d.y, d.z)
        square = dd[0] ** 2 + dd[1] ** 2 + dd[2] ** 2
        for r in range(3):
            for c in range(3):
                tensor[r][c] += own[r][c] + f.Area * ((square if r == c else 0.0) - dd[r] * dd[c])
    v = normal.cross(u)

    def quad(a, b):
        ax = (a.x, a.y, a.z)
        bx = (b.x, b.y, b.z)
        return sum(ax[i] * tensor[i][j] * bx[j] for i in range(3) for j in range(3))

    i_u, i_v, j = quad(u, u), quad(v, v), quad(normal, normal)
    i_uv = -quad(u, v)  # the tensor's off-diagonal is minus the product of inertia
    mean = (i_u + i_v) / 2.0
    radius = math.hypot((i_u - i_v) / 2.0, i_uv)
    return {
        "plane": {"normal": _vec3(normal), "u": _vec3(u), "offset_mm": _round(float(offset_mm)),
                  "origin_mm": _vec3(origin + normal * float(offset_mm))},
        "regions": len(sections),
        "area_mm2": _round(area),
        "perimeter_mm": _round(sum(w.Length for f in sections for w in f.Wires)),
        "centroid_mm": _vec3(centre),
        "i_u_mm4": _round(i_u),
        "i_v_mm4": _round(i_v),
        "i_uv_mm4": _round(i_uv),
        "polar_j_mm4": _round(j),
        "principal_mm4": [_round(mean - radius), _round(mean + radius)],
        "principal_angle_deg": _round(math.degrees(0.5 * math.atan2(-2.0 * i_uv, i_u - i_v))),
    }


#: PLAN-021 A4-04/A4-05: the largest pick (in `pick_cost` units: poles plus boundary edge poles) whose exact minimum
#: distance `quick_reading` computes at once. Above it the reading marks the minimum as pending, so a selection
#: change on a large freeform face never stalls the GUI thread; the Measure tool then asks CAD.MEASURE for the
#: exact value in a worker. BUG-2599: the centre distance is left out when the picks' boundary edges alone are over
#: it (the centre of mass integrates over the trimmed face: 410 ms on the pavilion's 991-edge Face2, beside 576 ms
#: of distToShape); a large untrimmed surface keeps it, and two circular picks keep their axis centres.
QUICK_BUDGET = 4000
#: BUG-2598: three or more picks are totalled only up to this many. Each face's area is a surface integral: the
#: 2172 faces Select by Colour picked on the pavilion took 1.4 s on the GUI thread at every selection change. Over it
#: the reading carries the count and ``total_pending`` (the same bound as measure_zone.BODY_INLINE_FACES).
QUICK_MANY = 200

_CIRCULAR = ("Circle", "ArcOfCircle", "Cylinder", "Sphere")


def _xyz(v):
    return (float(v.x), float(v.y), float(v.z))


def _geometry(shape):
    """An edge's curve or a face's surface, else None. BUG-3768: `Edge.Curve` raises TypeError ("undefined curve
    type") for a curve FoamCAD has no Python type for (the Pusher_Drone propeller's edges, and a boundary edge of
    the airframe's revolved face), and getattr's default does not catch it: the edge+face reading failed whole and
    the status read "delta -" with no value."""
    kind = getattr(shape, "ShapeType", "")
    try:
        return shape.Curve if kind == "Edge" else (shape.Surface if kind == "Face" else None)
    except Exception:  # noqa: BLE001 - an unsupported curve or surface type has no analytic reading
        return None


def _costs(shape) -> tuple:
    """(surface, boundary) parts of `pick_cost`: the surface poles of a face, and its boundary edges' poles (an
    edge or a vertex is all boundary). BUG-2599: the centre of mass follows the boundary, not the surface: 3.6 ms
    for an untrimmed 82x82-pole face, 345-406 ms for the pavilion's 2x98-pole faces bounded by ~991 B-splines."""
    kind = str(getattr(shape, "ShapeType", ""))
    if kind == "Vertex":
        return 0, 1
    if kind == "Edge":
        return 0, max(1, int(getattr(_geometry(shape), "NbPoles", 0) or 0))
    if kind == "Face":
        surface = _geometry(shape)
        poles = int(getattr(surface, "NbUPoles", 0) or 0) * int(getattr(surface, "NbVPoles", 0) or 0)
        return max(1, poles), sum(_costs(edge)[1] for edge in getattr(shape, "Edges", ()) or ())
    faces = list(getattr(shape, "Faces", ()) or ())
    if faces:
        parts = [_costs(face) for face in faces]
        return sum(p[0] for p in parts), sum(p[1] for p in parts)
    return 0, sum(_costs(edge)[1] for edge in getattr(shape, "Edges", ()) or ()) or 1


def pick_cost(shape) -> int:
    """A size estimate of one pick for the minimum-distance budget: 1 for a vertex or an analytic curve or
    surface, the pole count for a B-spline, plus each boundary edge's own cost for a face (BUG-2599: 991 boundary
    B-splines counted 991, not their 6770 poles); a body is the sum of its faces."""
    return sum(_costs(shape))


def _centre(shape):
    for attribute in ("Point", "CenterOfMass"):
        point = getattr(shape, attribute, None)
        if point is not None:
            return _xyz(point)
    box = getattr(shape, "BoundBox", None)
    return _xyz(box.Center) if box is not None else None


def _radius(shape):
    """A circular edge's or a cylinder/sphere face's radius, else None (as CAD.MEASURE reads it)."""
    geometry = _geometry(shape)
    if geometry is None or type(geometry).__name__ not in _CIRCULAR:
        return None
    radius = float(geometry.Radius)
    return radius if radius > 0.0 else None


def _axis_centre(shape):
    """The centre a circular pick is measured from: a circle's centre, a cylinder's or sphere's axis point."""
    geometry = _geometry(shape)
    for attribute in ("Center", "Location"):
        point = getattr(geometry, attribute, None)
        if point is not None:
            return _xyz(point)
    return _centre(shape)


def _axis_line(shape):
    """BUG-3739: a cylinder face's axis as (point, direction), else None. Its Center is only one point on
    the axis, so two coaxial cylinders read their offset along the axis as a centre distance."""
    surface = getattr(shape, "Surface", None) if shape.ShapeType == "Face" else None
    axis = getattr(surface, "Axis", None)
    if type(surface).__name__ != "Cylinder" or axis is None:
        return None
    return _axis_centre(shape), _xyz(axis)


def _closest_on_lines(line_a, line_b):
    """The closest points of two lines (the foot of the perpendicular for parallel lines)."""
    (p, d), (q, e) = line_a, line_b
    dot = lambda u, v: sum(x * y for x, y in zip(u, v))  # noqa: E731
    w = tuple(x - y for x, y in zip(p, q))
    a, b, c, f, g = dot(d, d), dot(d, e), dot(e, e), dot(d, w), dot(e, w)
    den = a * c - b * b
    if den <= 1e-12 * a * c:  # parallel: drop q onto line a
        s, t = -f / a, 0.0
    else:
        s, t = (b * g - c * f) / den, (a * g - b * f) / den
    return tuple(x + s * y for x, y in zip(p, d)), tuple(x + t * y for x, y in zip(q, e))


def _direction(shape):
    """A plane normal or a straight edge's direction, else None (no defined angle)."""
    if shape.ShapeType == "Face" and type(_geometry(shape)).__name__ == "Plane":
        u0, u1, v0, v1 = shape.ParameterRange
        return _xyz(shape.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0))
    if shape.ShapeType == "Edge" and type(_geometry(shape)).__name__ in ("Line", "LineSegment"):
        a, b = _xyz(shape.Vertexes[0].Point), _xyz(shape.Vertexes[-1].Point)
        return tuple(q - p for p, q in zip(a, b))
    return None


def undirected_angle(a, b):
    """Degrees, 0..90, between two lines or planes given by direction vectors; None for a zero vector."""
    la, lb = math.sqrt(sum(c * c for c in a)), math.sqrt(sum(c * c for c in b))
    if la == 0.0 or lb == 0.0:
        return None
    cosine = max(-1.0, min(1.0, sum(p * q for p, q in zip(a, b)) / (la * lb)))
    angle = math.degrees(math.acos(cosine))
    return min(angle, 180.0 - angle)


def _pick_axis(shape):
    """A circular edge's or a cylinder face's axis direction, else None."""
    geometry = getattr(shape, "Curve", None) if shape.ShapeType == "Edge" else (
        getattr(shape, "Surface", None) if shape.ShapeType == "Face" else None)
    if type(geometry).__name__ not in ("Circle", "ArcOfCircle", "Cylinder"):
        return None
    axis = getattr(geometry, "Axis", None)
    return _xyz(axis) if axis is not None else None


def angle_about(shapes):
    """BUG-3651: the angle between the first two picks about the third (two bolt holes about the pattern centre).

    Each pick is a vertex, a circular edge or a cylinder or sphere face; a round pick stands for its centre (or axis).
    When a pick has an axis, the centres are projected on the plane normal to it, so holes picked at different
    depths still read their angle about the axis. Degrees 0..180, or None for other picks or a coincident centre.
    """
    if len(shapes) != 3:
        return None
    points, axis = [], None
    for shape in shapes:
        kind = str(shape.ShapeType)
        if kind == "Vertex":
            points.append(_xyz(shape.Point))
        elif kind in ("Edge", "Face") and _radius(shape) is not None:
            points.append(_axis_centre(shape))
            if axis is None:
                axis = _pick_axis(shape)
        else:
            return None
    centre = points[2]
    vectors = [tuple(p - c for p, c in zip(point, centre)) for point in points[:2]]
    if axis is not None:
        size = math.sqrt(sum(c * c for c in axis))
        if size > 0.0:
            n = tuple(c / size for c in axis)
            vectors = [tuple(c - sum(x * y for x, y in zip(v, n)) * k for c, k in zip(v, n)) for v in vectors]
    lengths = [math.sqrt(sum(c * c for c in v)) for v in vectors]
    if min(lengths) <= 1e-9:
        return None
    cosine = max(-1.0, min(1.0, sum(p * q for p, q in zip(*vectors)) / (lengths[0] * lengths[1])))
    return math.degrees(math.acos(cosine))


def many_totals(shapes) -> dict:
    """The total length of edges or the total area of faces of three or more picks (or {} for mixed kinds).

    Shared by `quick_reading` and CAD.MEASURE (BUG-2598), which reads it in a worker over `QUICK_MANY` picks.
    """
    kinds = {str(s.ShapeType) for s in shapes}
    if kinds == {"Edge"}:
        return {"total_length_mm": sum(float(s.Length) for s in shapes)}
    if kinds == {"Face"}:
        return {"total_area_mm2": sum(face_area(s) for s in shapes)}
    return {}


class FaceTable:
    """BUG-4518: values read once per face. Found by `hashCode`, confirmed by `isSame` (the same TShape at the same
    place): a face of a changed shape is a new TShape and reads again. Held faces keep their TShapes alive, so the
    table is bounded, least recently used out first. CAD.MEASURE and the status bar's area thread read it besides
    the GUI thread, hence the lock; the reading itself runs outside it."""

    def __init__(self, size: int = 256):
        self._size = size
        self._rows: dict = {}
        self._lock = threading.Lock()

    def find(self, face) -> tuple:
        """(True, value) for a face read before, else (False, None)."""
        try:
            key = face.hashCode()
        except Exception:  # noqa: BLE001 - not a Part shape: nothing to key it by
            return False, None
        with self._lock:
            for held, value in self._rows.get(key, ()):
                if held.isSame(face):
                    self._rows[key] = self._rows.pop(key)  # most recently used last
                    return True, value
        return False, None

    def read(self, face, compute):
        known, value = self.find(face)
        if known:
            return value
        value = compute(face)
        try:
            key = face.hashCode()
        except Exception:  # noqa: BLE001 - not a Part shape: not kept
            return value
        with self._lock:
            self._rows[key] = [row for row in self._rows.pop(key, ()) if not row[0].isSame(face)] + [(face, value)]
            while len(self._rows) > self._size:
                del self._rows[next(iter(self._rows))]
        return value

    def clear(self):
        with self._lock:
            self._rows.clear()


#: BUG-4518: a face's area is an OCCT integral over its boundary: 420-430 ms for a pavilion face bounded by 991
#: B-splines, 7 ms for one with 3 edges. The status bar read the total again for every pick added, so picking five
#: faces one by one integrated 1+3+4+5 of them.
AREAS = FaceTable()
#: BUG-4518: a picked face's `_costs`; a pair reading walked all 991 boundary edges' poles each time (34-51 ms).
COSTS = FaceTable()


def face_area(face) -> float:
    """*face*'s ``Area``, integrated once per face (BUG-4518)."""
    return AREAS.read(face, lambda f: float(f.Area))


def area_known(face) -> bool:
    """Whether *face*'s area was read before, so `face_area` costs nothing (BUG-4518)."""
    return AREAS.find(face)[0]


def _pick_costs(shape) -> tuple:
    """`_costs` of a pick, read once per face (BUG-4518)."""
    return COSTS.read(shape, _costs) if str(getattr(shape, "ShapeType", "")) == "Face" else _costs(shape)


#: Two planar faces closer to parallel than this have one distance between their planes.
PARALLEL_DEG = 1e-4


def plane_gap(a, b, normal):
    """BUG-3582: the distance between the planes of two parallel planar faces, else None. It is the wall or the gap a
    user means; the minimum distance between faces offset sideways is longer."""
    if any(str(s.ShapeType) != "Face" or not getattr(s, "Vertexes", None) for s in (a, b)):
        return None
    p, q = _xyz(a.Vertexes[0].Point), _xyz(b.Vertexes[0].Point)
    size = math.sqrt(sum(c * c for c in normal))
    return abs(sum((y - x) * c for x, y, c in zip(p, q, normal))) / size


def disc_radius(shape):
    """PLAN-029 P29-199: the outer radius of a planar face bounded only by circles (a disc or a ring), else None.

    Upstream Measure reads a diameter for a circular face; ours read only an area there."""
    if str(getattr(shape, "ShapeType", "")) != "Face" or type(_geometry(shape)).__name__ != "Plane":
        return None
    edges = list(getattr(shape, "Edges", ()) or ())
    radii = []
    for edge in edges:
        curve = _geometry(edge)
        if type(curve).__name__ not in ("Circle", "ArcOfCircle"):
            return None
        radii.append(float(curve.Radius))
    return max(radii) if radii and max(radii) > 0.0 else None


def torus_radii(shape):
    """P29-199: (major, minor) radius of a toroidal face, else None."""
    surface = _geometry(shape) if str(getattr(shape, "ShapeType", "")) == "Face" else None
    if type(surface).__name__ != "Toroid":
        return None
    major, minor = float(surface.MajorRadius), float(surface.MinorRadius)
    return (major, minor) if major > 0.0 and minor > 0.0 else None


def axis_direction(shape):
    """P29-199: a cylinder's or cone's axis direction, else None: the pair angle of two round faces (or of one with
    a line) is the angle of their axes, as upstream's axis angles read it."""
    surface = _geometry(shape) if str(getattr(shape, "ShapeType", "")) == "Face" else None
    if type(surface).__name__ not in ("Cylinder", "Cone"):
        return None
    axis = getattr(surface, "Axis", None)
    return _xyz(axis) if axis is not None else None


def cone_plane_angle(a, b, at=None):
    """BUG-4272: a planar face and a cone face (either order) read the angle between the plane and the cone's
    surface, degrees 0..90 (45 for a 45 deg chamfer against its end face), not the angle of the cone's axis with
    the plane normal (0 there). The surface is read at `at`, the cone's point closest to the plane when known,
    else at the middle of the cone face. None for other pairs."""
    plane, cone = (a, b) if axis_direction(b) is not None else (b, a)
    if _direction(plane) is None or str(getattr(plane, "ShapeType", "")) != "Face":
        return None
    if type(_geometry(cone)).__name__ != "Cone":
        return None
    if at is not None:
        u, v = cone.Surface.parameter(_fc().Vector(*at))
    else:
        u0, u1, v0, v1 = cone.ParameterRange
        u, v = (u0 + u1) / 2.0, (v0 + v1) / 2.0
    return undirected_angle(_direction(plane), _xyz(cone.normalAt(u, v)))


def _line_of(shape):
    """A straight edge's line, or a cylinder's or cone's axis line, as (point, unit direction), else None."""
    kind = str(getattr(shape, "ShapeType", ""))
    geometry = _geometry(shape)
    if kind == "Edge" and type(geometry).__name__ in ("Line", "LineSegment"):
        a, b = _xyz(shape.Vertexes[0].Point), _xyz(shape.Vertexes[-1].Point)
        direction = tuple(q - p for p, q in zip(a, b))
    elif kind == "Face" and type(geometry).__name__ in ("Cylinder", "Cone"):
        point = getattr(geometry, "Center", None)
        point = getattr(geometry, "Apex", None) if point is None else point
        if point is None or getattr(geometry, "Axis", None) is None:
            return None
        a, direction = _xyz(point), _xyz(geometry.Axis)
    else:
        return None
    size = math.sqrt(sum(c * c for c in direction))
    return (a, tuple(c / size for c in direction)) if size > 0.0 else None


def _solids(shape):
    if str(getattr(shape, "ShapeType", "")) not in ("Solid", "CompSolid", "Compound"):
        return []
    return [s for s in (getattr(shape, "Solids", ()) or ()) if float(getattr(s, "Volume", 0.0) or 0.0) > 0.0]


def inertia_about_line(shape, point, direction):
    """P29-199: the volume second moment (mm^5, the integral of r^2 dV) of the solids of `shape` about the line
    through `point` along the unit `direction`, or None when `shape` has no solid. Each solid's tensor about its
    centre of mass (OCCT MatrixOfInertia, density 1) is turned onto the line with the parallel-axis theorem;
    multiply by a density in kg/mm^3 for kg mm^2."""
    solids = _solids(shape)
    if not solids:
        return None
    d = direction
    total = 0.0
    for solid in solids:
        m = solid.MatrixOfInertia
        tensor = ((m.A11, m.A12, m.A13), (m.A21, m.A22, m.A23), (m.A31, m.A32, m.A33))
        own = sum(d[i] * tensor[i][j] * d[j] for i in range(3) for j in range(3))
        c = _xyz(solid.CenterOfMass)
        w = tuple(x - y for x, y in zip(c, point))
        along = sum(x * y for x, y in zip(w, d))
        offset2 = sum(x * x for x in w) - along * along
        total += float(own) + float(solid.Volume) * max(0.0, offset2)
    return total


def quick_reading(shapes, budget: int = QUICK_BUDGET, many: int = QUICK_MANY) -> dict:
    """What a selection measures, read at once and bounded (A4-04, A4-05): mm, mm², mm³ and degrees.

    One pick: its length, area, radius, point or volume. Two picks: the exact minimum distance (OCCT
    ``distToShape``, the number CAD.MEASURE reports as ``distance_mm``) with the closest points and their X/Y/Z
    delta, the centre distance (axis to axis when both picks are circular, where it is the useful one), and the
    undirected angle when both are planar faces or straight edges. Over `budget` the minimum is left out and
    ``min_pending`` is set. Three or more: the total length of edges or the total area of faces; over `many` picks
    the total is left out and ``total_pending`` is set, with ``type`` (Edge or Face) when the picks are all one kind.
    """
    shapes = [s for s in shapes or () if s is not None]
    if not shapes:
        return {"kind": "none"}
    if len(shapes) == 1:
        shape = shapes[0]
        kind = str(shape.ShapeType)
        reading: dict = {"kind": "one", "type": kind}
        if kind == "Vertex":
            reading["point_mm"] = _xyz(shape.Point)
        elif kind in ("Edge", "Wire"):
            reading["length_mm"] = float(shape.Length)
        elif kind == "Face":
            reading["area_mm2"] = face_area(shape)  # BUG-4518: the first pick of a growing selection, read once
        elif kind == "Shell":
            reading["area_mm2"] = float(shape.Area)
        else:
            volume = float(getattr(shape, "Volume", 0.0) or 0.0)
            if volume > 0.0:
                reading["volume_mm3"] = volume
                if len(shape.Faces) <= many:   # BUG-3655: the surface area too, where it is cheap to integrate
                    reading["area_mm2"] = float(shape.Area)
            else:
                reading["area_mm2"] = float(getattr(shape, "Area", 0.0) or 0.0)
        radius = _radius(shape) if kind in ("Edge", "Face") else None
        if radius is None and kind == "Face":  # P29-199: a disc or ring reads its outer diameter, a torus its tube
            radius = disc_radius(shape)
            ring = torus_radii(shape)
            if ring is not None:
                reading["major_radius_mm"], radius = ring
        if radius is not None:
            reading["radius_mm"] = radius
        if kind != "Vertex":  # BUG-3837: where Measure writes the value in the view (the box centre is cheap)
            box = getattr(shape, "BoundBox", None)
            at = _axis_centre(shape) if radius is not None else (_xyz(box.Center) if box is not None else None)
            if at is not None:
                reading["at_mm"] = at
        return reading
    if len(shapes) > 2:
        kinds = {str(s.ShapeType) for s in shapes}
        reading = {"kind": "many", "count": len(shapes)}
        if len(shapes) > many:
            reading["total_pending"] = True
            reading["limit"] = many
            if len(kinds) == 1 and kinds <= {"Edge", "Face"}:
                reading["type"] = next(iter(kinds))
            return reading
        reading.update(many_totals(shapes))
        about = angle_about(shapes)
        if about is not None:
            reading["angle_about_deg"] = about
            reading["about_points_mm"] = tuple(
                _xyz(s.Point) if str(s.ShapeType) == "Vertex" else _axis_centre(s) for s in shapes)
        return reading
    a, b = shapes
    reading = {"kind": "pair"}
    circular = _radius(a) is not None and _radius(b) is not None
    (sa, ba), (sb, bb) = _pick_costs(a), _pick_costs(b)
    cheap = sa + ba + sb + bb <= budget
    ca, cb = ((_axis_centre(a), _axis_centre(b)) if circular else (_centre(a), _centre(b)) if ba + bb <= budget
              else (None, None))
    lines = (_axis_line(a), _axis_line(b)) if circular else (None, None)
    if lines[0] is not None and lines[1] is not None:
        ca, cb = _closest_on_lines(*lines)  # axis to axis: 0 for coaxial cylinders (BUG-3739)
    if ca is not None and cb is not None:
        reading["centre_distance_mm"] = math.dist(ca, cb)
        reading["centre_delta_mm"] = tuple(q - p for p, q in zip(ca, cb))
        reading["centre_points_mm"] = (ca, cb)
    reading["centres"] = circular
    if cheap:
        distance, pairs, _info = a.distToShape(b)
        p, q = _xyz(pairs[0][0]), _xyz(pairs[0][1])
        reading["min_distance_mm"] = float(distance)
        reading["closest_points_mm"] = (p, q)
        reading["delta_mm"] = tuple(y - x for x, y in zip(p, q))
    else:
        reading["min_pending"] = True
    pa, pb = _direction(a), _direction(b)
    planar = pa is not None and pb is not None  # planes or lines; not a round face's axis (P29-199)
    da = pa if pa is not None else axis_direction(a)
    db = pb if pb is not None else axis_direction(b)
    if da is not None and db is not None:
        angle = undirected_angle(da, db)
        surface = None
        if not planar and (pa is not None or pb is not None):  # BUG-4272: a plane and a cone read the surface angle
            at = reading.get("closest_points_mm")
            surface = cone_plane_angle(a, b, at[1] if pa is not None else at[0]) if at else cone_plane_angle(a, b)
        if surface is not None and angle is not None:
            reading["angle_deg"], reading["axis_angle_deg"] = surface, angle
        elif angle is not None:
            reading["angle_deg"] = angle
            gap = plane_gap(a, b, da) if planar and angle <= PARALLEL_DEG else None
            if gap is not None:
                reading["plane_distance_mm"] = gap
    if cheap:  # P29-199: a body and a straight edge or round face read the body's inertia about that line
        for index, (body, line) in enumerate(((a, _line_of(b)), (b, _line_of(a)))):
            if line is not None and _solids(body):
                reading["inertia_about_mm5"] = inertia_about_line(body, *line)
                reading["inertia_line"], reading["inertia_body"] = line, index
                break
    return reading


def density_for_mass(mass_kg: float, volume_mm3: float) -> float:
    """kg/m3 that makes ``volume_mm3`` weigh ``mass_kg`` (a weighed part overriding the material)."""
    if mass_kg <= 0 or not math.isfinite(mass_kg):
        raise MeasureExtError(f"mass must be a positive number of kilograms, got {mass_kg}")
    if volume_mm3 <= 0:
        raise MeasureExtError("a mass override needs a solid with positive volume")
    return mass_kg / (volume_mm3 * 1e-9)
