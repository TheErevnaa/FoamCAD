# SPDX-License-Identifier: LGPL-2.1-or-later
"""A point proven inside a volume, clear of its walls (hand-off spec part 1, F4).

FoamMesh seeds a cell zone from this point, so it must lie inside the solid and at least one tolerance
from every wall: a point on or next to a wall can land in the neighbouring cell. The search is pure; the
caller passes the solid's bounds and two tests (inside, distance to the boundary):

  1. the start point (the centre of mass), when it is inside and clear;
  2. else the points of a grid over the bounds, finer each round (3, 5, 9 points a side), and the
     inside point with the most clearance wins, once it is clear.

None when no candidate is inside and clear (a solid thinner than the tolerance everywhere).
"""

from __future__ import annotations

#: Grid points per side, tried in turn.
GRID_STEPS = (3, 5, 9)


def _grid(bounds, n):
    lo, hi = bounds[:3], bounds[3:]
    for i in range(n):
        for j in range(n):
            for k in range(n):
                # cell centres, so no candidate sits on the bounding box (a face of a box-shaped solid)
                yield tuple(lo[a] + (hi[a] - lo[a]) * (idx + 0.5) / n for a, idx in enumerate((i, j, k)))


def find(bounds, contains, clearance, tolerance: float, start=None):
    """(point, clearance) of a point inside and at least `tolerance` from the walls, or None.

    `bounds`: (xmin, ymin, zmin, xmax, ymax, zmax). `contains(p)`: True when p is strictly inside.
    `clearance(p)`: the distance from p to the boundary.
    """
    if start is not None and contains(start):
        gap = clearance(start)
        if gap >= tolerance:
            return tuple(start), gap
    for n in GRID_STEPS:
        best = None
        for point in _grid(bounds, n):
            if not contains(point):
                continue
            gap = clearance(point)
            if gap >= tolerance and (best is None or gap > best[1]):
                best = (point, gap)
        if best is not None:
            return best
    return None
