# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2344: an ellipse section whose two bound sizes cross swaps its axes instead of refusing the design point.

The Sketcher's ellipse always has its major axis line at least as long as its minor one, so a dimension on the
major axis line cannot be driven below the one on the minor line ("an ellipse's major axis cannot become shorter
than its minor"). The shape asked for is still an ellipse: the one whose major axis lies where the minor axis
was. So before the datums are written, an ellipse whose targets cross is turned a quarter turn and every
dimension and orientation constraint on its two axis lines moves to the other line:

1. the constraints that orient the axis lines are taken off and a temporary angle on the major axis line turns
   the ellipse by 90 degrees (in the direction that brings the major line where the minor one was), with the
   major/minor sizes unchanged, so major >= minor holds all the way;
2. each of those constraints is put back on the other axis line, with the value the geometry now has (nothing
   moves), the axis dimensions keeping their names;
3. the caller then writes the datums: the dimension now on the major line goes to the larger target, the one on
   the minor line to the smaller, and on the straight path between them major >= minor holds throughout.

Limits: a full ellipse only (an arc of ellipse is not symmetric under the turn); the constraints on the axis lines
may be the two axis dimensions, Horizontal, Vertical, Angle, Parallel and Perpendicular without point positions.
Anything else (a point of an axis line constrained, an arc) is left alone and the solver's refusal stands.

No FoamCAD import at module level: Sketcher is imported when a swap is actually made.
"""

from __future__ import annotations

import math

_NONE = -2000
_SUPPORTED = ("Distance", "Angle", "Horizontal", "Vertical", "Parallel", "Perpendicular")


def _axis_lines(sketch, ellipse: int):
    """(major line, minor line) of a full ellipse with exposed axis lines, else None."""
    if sketch.Geometry[ellipse].TypeId != "Part::GeomEllipse":
        return None
    lines = [c.First for c in sketch.Constraints
             if c.Type == "InternalAlignment" and c.Second == ellipse
             and sketch.Geometry[c.First].TypeId == "Part::GeomLineSegment"]
    if len(lines) != 2:
        return None
    lines.sort(key=lambda i: -_length(sketch, i))
    return lines[0], lines[1]


def _length(sketch, line: int) -> float:
    g = sketch.Geometry[line]
    return (g.EndPoint - g.StartPoint).Length


def _direction(sketch, line: int) -> float:
    g = sketch.Geometry[line]
    d = g.EndPoint - g.StartPoint
    return math.atan2(d.y, d.x)


def _on_lines(constraint, lines) -> bool:
    return any(getattr(constraint, k, _NONE) in lines for k in ("First", "Second", "Third"))


def _movable(constraint, lines) -> bool:
    """A constraint on the axis lines this module knows how to put on the other line."""
    if constraint.Type not in _SUPPORTED or getattr(constraint, "Third", _NONE) not in (_NONE, None):
        return False
    if constraint.Type in ("Distance", "Angle", "Horizontal", "Vertical"):
        return constraint.Second in (_NONE, None) and constraint.FirstPos == 0
    return constraint.FirstPos == 0 and constraint.SecondPos == 0


def crossing(sketch, targets: dict) -> list[int]:
    """Ellipses whose axis dimensions would cross: {constraint index: radius} targets (others keep theirs)."""
    out = []
    for ellipse, geometry in enumerate(getattr(sketch, "Geometry", ()) or ()):
        if getattr(geometry, "TypeId", "") != "Part::GeomEllipse":
            continue
        lines = _axis_lines(sketch, ellipse)
        if lines is None:
            continue
        sizes = {}
        for index, c in enumerate(sketch.Constraints):
            if c.Type == "Distance" and c.First in lines and c.Second in (_NONE, None):
                sizes[c.First] = targets.get(index, c.Value / 2.0)
        if len(sizes) == 2 and sizes[lines[0]] < sizes[lines[1]]:
            out.append(ellipse)
    return out


def swap(sketch, ellipse: int, walk) -> bool:
    """Turn `ellipse` a quarter turn and move its axis-line constraints to the other line; True when done.

    `walk(sketch, {index: value})` writes datums the way the caller does (`sketch_datum.set_datums`).
    False, with the sketch untouched, when a constraint on the axis lines is one this cannot move.
    """
    import Sketcher  # noqa: PLC0415

    major, minor = _axis_lines(sketch, ellipse)
    lines = (major, minor)
    moved = [(i, c) for i, c in enumerate(sketch.Constraints) if c.Type != "InternalAlignment" and _on_lines(c, lines)]
    if not all(_movable(c, lines) for _i, c in moved):
        return False
    other = {major: minor, minor: major}
    before = {line: _direction(sketch, line) for line in lines}
    rows = [(c.Type, c.First, c.Second, c.Name, c.Driving, c.Value) for _i, c in moved]
    # 1. free the orientation and turn the ellipse a quarter turn, the way that leaves the line receiving an
    # angle constraint (the major line's, if any) pointing exactly as the line it comes from did
    for index, c in sorted(moved, reverse=True):
        if c.Type != "Distance":
            sketch.delConstraint(index)
    held = next((c.First for _i, c in moved if c.Type == "Angle"), major)
    turn = math.remainder(before[held] - before[other[held]], 2 * math.pi)
    temporary = sketch.addConstraint(Sketcher.Constraint("Angle", major, before[major]))
    walk(sketch, {temporary: before[major] + turn})
    sketch.delConstraint(temporary)
    # 2. every constraint that was on one axis line goes to the other, at the value the geometry has now
    for index, c in sorted(((i, c) for i, c in enumerate(sketch.Constraints)
                            if c.Type == "Distance" and c.First in lines and c.Second in (_NONE, None)), reverse=True):
        sketch.delConstraint(index)
    for kind, first, second, name, driving, value in rows:
        source, first = first, other.get(first, first)
        second = other.get(second, second)
        if kind == "Distance":
            made = Sketcher.Constraint("Distance", first, _length(sketch, first))
        elif kind == "Angle":  # its value as stored, plus how far the new line points from the old one (0 or pi)
            made = Sketcher.Constraint("Angle", first, value + math.remainder(
                _direction(sketch, first) - before[source], 2 * math.pi))
        elif second in (_NONE, None):
            made = Sketcher.Constraint(kind, first)
        else:
            made = Sketcher.Constraint(kind, first, second)
        index = sketch.addConstraint(made)
        if name:
            sketch.renameConstraint(index, name)
        if not driving:
            sketch.setDriving(index, False)
    sketch.solve()
    return True
