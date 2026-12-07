# SPDX-License-Identifier: LGPL-2.1-or-later
"""Axis-aligned bounding-box broad phase (IB-04, RG6).

Every pairwise geometric question in `cfd` -- "how far apart are these two
solids", "do these two touch" -- is expensive in the kernel and cheap to rule
out on bounding boxes. Two solids whose boxes are more than `within` apart on
any axis are more than `within` apart, full stop: the Euclidean distance
between two sets is never less than their separation along one axis. So the
filter is conservative -- it can only drop pairs the narrow phase would have
dropped too -- and it turns 1000 parts from half a million `distToShape` calls
into roughly the number of actual neighbours.

Sort-and-sweep on X, overlap test on Y and Z. Pure Python on plain tuples, so
it is testable without a kernel.
"""

from __future__ import annotations


def box_of(shape) -> tuple:
    """(xmin, ymin, zmin, xmax, ymax, zmax) of a shape's BoundBox."""
    bb = shape.BoundBox
    return (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)


def candidate_pairs(boxes, within: float = 0.0) -> list:
    """Index pairs (i < j) whose boxes are no more than `within` apart per axis.

    `boxes` are (xmin, ymin, zmin, xmax, ymax, zmax) tuples. Touching boxes
    (separation exactly `within`) are kept. Returned sorted, so callers that
    report pairs keep a deterministic order.
    """
    order = sorted(range(len(boxes)), key=lambda k: boxes[k][0])
    active: list = []
    pairs = []
    for k in order:
        box = boxes[k]
        active = [a for a in active if boxes[a][3] + within >= box[0]]
        for a in active:
            other = boxes[a]
            if (
                other[1] <= box[4] + within
                and box[1] <= other[4] + within
                and other[2] <= box[5] + within
                and box[2] <= other[5] + within
            ):
                pairs.append((a, k) if a < k else (k, a))
        active.append(k)
    pairs.sort()
    return pairs
