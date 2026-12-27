# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5142: Horizontal or Vertical on a slanted line turns the shape instead of crushing it.

The solver starts at the drawn positions and moves as little as it can: a 30 x 20 rectangle turned by 40 degrees is
nearer to a flat line than to the same rectangle lying flat, so Horizontal on one side gave that flat line, and a
single slanted line became as short as its own width. So before the solve, all curves the line is tied to are turned
together until the line lies as asked; the solver then has nothing left to do, and every size is kept.
"""

from __future__ import annotations

import math

import FoamApp

_NONE = -2000
_LINE = "Part::GeomLineSegment"
_WAYS = {"Horizontal": 0.0, "Vertical": math.pi / 2}
#: A smaller slant is the solver's: a line drawn nearly flat gets its constraint while it is drawn.
_LEAST = math.radians(5.0)
#: Constraints that hold a direction or a place in the sketch by themselves, or together with one of its axes.
_FIXED = {"Horizontal", "Vertical", "DistanceX", "DistanceY", "Block"}
_FIXED_BY_AXIS = {"Parallel", "Perpendicular", "Angle", "Tangent", "Symmetric", "Distance"}


def _ends(constraint) -> list:
    return [(geo, pos) for geo, pos in ((constraint.First, constraint.FirstPos),
                                        (constraint.Second, constraint.SecondPos),
                                        (constraint.Third, constraint.ThirdPos)) if geo != _NONE]


def _group(line, constraints):
    """(the curves tied to *line*, whether the sketch holds their direction, the fixed points they hang on)."""
    group, todo, held, anchors = {line}, [line], False, []
    users = {}
    for constraint in constraints:
        for geo, _pos in _ends(constraint):
            users.setdefault(geo, []).append(constraint)
    while todo:
        for constraint in users.get(todo.pop(), ()):
            ends = _ends(constraint)
            outside = [end for end in ends if end[0] < 0]
            if constraint.Type == "PointOnObject" and outside and ends[0][0] >= 0:
                anchors.append(ends[0])  # one point on an axis: the shape turns about it
            elif (constraint.Type in _FIXED or (constraint.Type == "Angle" and len(ends) == 1)
                    or (constraint.Type in _FIXED_BY_AXIS and any(end != (-1, 1) for end in outside))):
                held = True
            elif constraint.Type == "Coincident":
                anchors += outside
            for geo, _pos in ends:
                if geo >= 0 and geo not in group:
                    group.add(geo)
                    todo.append(geo)
    return group, held, anchors


def turn_line(sketch, line: int, kind: str, constraints) -> bool:
    """Turn *line* with what it is tied to (by *constraints*) to be *kind*; whether anything moved."""
    geometry = sketch.Geometry[line]
    if geometry.TypeId != _LINE:
        return False
    start, end = geometry.StartPoint, geometry.EndPoint
    slant = math.atan2(end.y - start.y, end.x - start.x) - _WAYS[kind]
    slant -= math.pi * round(slant / math.pi)  # a line has no head: at most a quarter turn
    if abs(slant) < _LEAST:
        return False
    group, held, anchors = _group(line, constraints)
    centre = (start + end) * 0.5
    if held:  # something else in the shape keeps its direction: only a line with a loose end can still be turned
        tied = {pos for c in constraints for geo, pos in _ends(c)
                if geo == line and (pos or c.Type not in ("Distance", "Equal"))}
        if 0 in tied or len(tied & {1, 2}) == 2:
            return False
        group, centre = {line}, start if 1 in tied else end if 2 in tied else centre
    elif anchors:
        if len(set(anchors)) > 1:
            return False
        centre = sketch.getPoint(*anchors[0])
    turn = FoamApp.Placement(FoamApp.Vector(), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), math.degrees(-slant)),
                             centre).toMatrix()
    curves = sketch.Geometry
    for number in group:
        curves[number].transform(turn)
    sketch.Geometry = curves
    return True


def turn_for_new_constraint(sketch) -> bool:
    """The sketch's newest constraint, not solved yet, is a Horizontal or Vertical on a line: see `turn_line`."""
    constraints = sketch.Constraints
    if not constraints or constraints[-1].Type not in _WAYS or constraints[-1].Second != _NONE:
        return False
    return turn_line(sketch, constraints[-1].First, constraints[-1].Type, constraints[:-1])
