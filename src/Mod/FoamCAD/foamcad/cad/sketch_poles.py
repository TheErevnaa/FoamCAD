# SPDX-License-Identifier: LGPL-2.1-or-later
"""Constraining the poles of a sketch B-spline (BUG-2302).

The Sketcher dimensions a B-spline's control points through *pole circles*: internal geometry that
``exposeInternalGeometry`` adds, one circle per pole, tied to the spline by InternalAlignment constraints. Their
centres (point 3) are ordinary sketch points, so every point constraint (distance_x, distance_y, coincident, lock,
point_on_object, symmetric) works on a pole once it is addressed through its circle. No FreeCAD import: plain
CPython testable with any object that has the Sketcher API.
"""

from __future__ import annotations

_BSPLINE = ("Part::GeomBSplineCurve",)
CENTRE = 3
#: BUG-2731: a knot is exposed as a sketch point (Part::GeomPoint); its one point is the start point.
START = 1


class PoleError(ValueError):
    """The pole cannot be addressed."""


def _poles(curve) -> list:
    getter = getattr(curve, "getPoles", None)
    return list(getter()) if callable(getter) else []


def _aligned_circles(sketch, geometry: int) -> list[int]:
    return [c.First for c in sketch.Constraints
            if getattr(c, "Type", "") == "InternalAlignment" and c.Second == geometry
            and sketch.Geometry[c.First].TypeId == "Part::GeomCircle"]


def expose_internal_geometry(sketch, geometry: int) -> list[int]:
    """``sketch.exposeInternalGeometry(geometry)`` that leaves the curve where it is; the indices it added.

    The solver ties each pole's weight to its circle's radius (planegcs: weight == radius), but the Sketcher gives
    every new pole circle a radius of a sixth of the first pole span, whatever the weight. The next solve then
    pulled weights and radii together: the weights of a rational spline changed (1, 2, 1, 2 became 1, 2.357, 1,
    2.359) and the poles of any spline drifted (an interpolated spline missed its points by 1.4e-3 mm). Each new
    circle is given its pole's weight as radius before that solve, so the sketch starts solved and nothing moves.
    """
    curve = sketch.Geometry[geometry]
    before = len(sketch.Geometry)
    sketch.exposeInternalGeometry(geometry)
    added = list(range(before, len(sketch.Geometry)))
    if curve.TypeId not in _BSPLINE or not added:
        return added
    poles, weights = _poles(curve), list(curve.getWeights())
    geometries, taken = sketch.Geometry, set()
    for index in added:
        circle = geometries[index]
        if circle.TypeId != "Part::GeomCircle":
            continue
        centre = circle.Center
        # new circles come in pole order, centred on their poles; coincident poles keep that order
        pole = next((k for k, p in enumerate(poles) if k not in taken
                     and (p.x - centre.x) ** 2 + (p.y - centre.y) ** 2 <= 1e-18), None)
        if pole is None:
            continue
        taken.add(pole)
        circle.Radius = weights[pole]
        geometries[index] = circle
    sketch.Geometry = geometries
    return added


def pole_circle(sketch, geometry: int, pole: int) -> int:
    """Index of the circle whose centre is pole *pole* (0-based) of the B-spline *geometry*.

    The pole circles are exposed when they are not yet there. The circle is matched by position, not by creation
    order, so it does not depend on how the Sketcher numbers its internal geometry.
    """
    curve = sketch.Geometry[geometry]
    if curve.TypeId not in _BSPLINE:
        raise PoleError(f"geometry {geometry} is a {curve.TypeId}, not a B-spline: it has no poles")
    poles = _poles(curve)
    if isinstance(pole, bool) or not isinstance(pole, int) or not 0 <= pole < len(poles):
        raise PoleError(f"pole {pole!r} does not exist; geometry {geometry} has {len(poles)} poles (0-based)")
    circles = _aligned_circles(sketch, geometry)
    if len(circles) < len(poles):
        expose_internal_geometry(sketch, geometry)
        circles = _aligned_circles(sketch, geometry)
    if len(circles) < len(poles):
        raise PoleError(f"the sketch did not expose the {len(poles)} pole circles of geometry {geometry}")
    target = poles[pole]

    def gap(index: int, at=target) -> float:
        centre = sketch.Geometry[index].Center
        return (centre.x - at.x) ** 2 + (centre.y - at.y) ** 2

    # BUG-2732: coincident poles (a closed clamped spline repeats its first pole) cannot be told apart by position.
    # When the circles are in pole order, which is how the Sketcher exposes them, the order decides.
    if all(gap(circles[i], at) <= 1e-6 for i, at in enumerate(poles)):
        return circles[pole]
    best = min(circles, key=gap)
    if gap(best) > 1e-6:
        raise PoleError(f"no pole circle of geometry {geometry} sits at pole {pole}")
    return best


def _aligned_points(sketch, geometry: int) -> list[int]:
    return [c.First for c in sketch.Constraints
            if getattr(c, "Type", "") == "InternalAlignment" and c.Second == geometry
            and sketch.Geometry[c.First].TypeId == "Part::GeomPoint"]


def _xy(point) -> tuple:
    return (float(getattr(point, "x", getattr(point, "X", 0.0))), float(getattr(point, "y", getattr(point, "Y", 0.0))))


def knot_point(sketch, geometry: int, knot: int) -> int:
    """Index of the sketch point that is knot *knot* (0-based) of the B-spline *geometry* (BUG-2731).

    For a spline interpolated through points, knot k is through point k (the interpolation puts a knot at each
    point's parameter), so a constraint on it holds a station of the profile. The knot points are exposed when they
    are not yet there and matched by position; coincident knots (a closed spline) fall back to exposure order.
    """
    curve = sketch.Geometry[geometry]
    if curve.TypeId not in _BSPLINE:
        raise PoleError(f"geometry {geometry} is a {curve.TypeId}, not a B-spline: it has no knots")
    knots = list(curve.getKnots())
    if isinstance(knot, bool) or not isinstance(knot, int) or not 0 <= knot < len(knots):
        raise PoleError(f"knot {knot!r} does not exist; geometry {geometry} has {len(knots)} knots (0-based; for an "
                        f"interpolated spline knot k is through point k)")
    points = _aligned_points(sketch, geometry)
    if len(points) < len(knots):
        expose_internal_geometry(sketch, geometry)
        points = _aligned_points(sketch, geometry)
    if len(points) < len(knots):
        raise PoleError(f"the sketch did not expose the {len(knots)} knot points of geometry {geometry}")
    places = [_xy(curve.value(k)) for k in knots]

    def gap(index: int, at) -> float:
        x, y = _xy(sketch.Geometry[index])
        return (x - at[0]) ** 2 + (y - at[1]) ** 2

    if all(gap(points[i], at) <= 1e-6 for i, at in enumerate(places)):
        return points[knot]
    best = min(points, key=lambda index: gap(index, places[knot]))
    if gap(best, places[knot]) > 1e-6:
        raise PoleError(f"no knot point of geometry {geometry} sits at knot {knot}")
    return best
