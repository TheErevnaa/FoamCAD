# SPDX-License-Identifier: LGPL-2.1-or-later
"""The volume two shapes share, for every tool that says whether bodies overlap (BUG-4909).

The kernel's solid common can come back empty, or far too small, although the bodies overlap (two drilled plates
at 3 degrees to each other). So an empty common is only believed after a second look, in rising order of cost:

1. the box both shapes lie in: when it is thinner than the tolerance they can only touch;
2. points spread over that box: one that is inside both bodies proves an overlap;
3. the faces that touch each other: a point just inside both bodies beside the line two faces cross in;
4. no face touches another: one body is wholly inside the other, or they are apart; one point per solid tells.

A point inside both bodies that the common does not hold also shows that the common is wrong. The common is then
taken again (operands swapped, then with a tolerance); a result that holds the point is used, else the bodies
overlap by an unknown volume.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import inside  # holds on freeform solids too (BUG-300)

#: Why bodies could not be compared (`Overlap.failed`), when it is not the kernel's own words.
REASONS = ("the kernel gave no common shape", "the distance between their faces could not be computed")
#: A common volume up to this is none (the old fixed floor of the interference tools).
NOISE_MM3 = 1.0e-9
#: Faces within this distance touch.
TOUCH_MM = 1.0e-7
#: Points tried in the common box (the first few before the faces are looked at, which costs far more for bodies
#: with many faces), and touching face pairs looked at (spread over all of them).
SAMPLES = 32
FIRST_SAMPLES = 8
CROSSINGS = 40


@dataclass(frozen=True)
class Overlap:
    #: The shared volume in mm3. None: not known; the bodies overlap when `failed` is empty, else nobody knows.
    volume: float | None
    #: The area of the common, or the area the bodies touch with when they share no volume.
    area: float
    common: Any = None
    #: Why the bodies could not be compared, or "".
    failed: str = ""
    #: A point (vector) found inside both bodies, when one was looked for and found.
    point: Any = None

    def exceeds(self, threshold: float) -> bool:
        """They overlap by more than `threshold` mm3; an overlap of unknown volume counts."""
        return not self.failed and (self.volume is None or self.volume > threshold)


def measure(left, right, tolerance: float, *, contact: bool = True) -> Overlap:
    """What `left` and `right` share. `tolerance` (mm): bodies less deep in each other than this only touch.
    Without `contact` the area is not worked out for bodies that share no volume (it takes every face pair)."""
    common, volume, area, why = None, 0.0, 0.0, ""
    try:
        common = left.common(right)
        if common.isNull():
            common, why = None, REASONS[0]
        else:
            volume = sum(abs(float(solid.Volume)) for solid in common.Solids)
            area = float(common.Area)
    except Exception as exc:  # noqa: BLE001 - said in `failed`, unless the second look finds the answer
        common, why = None, str(exc) or type(exc).__name__
    empty = volume <= NOISE_MM3
    try:
        solids = _Solids(left), _Solids(right)
        box = left.BoundBox.intersected(right.BoundBox) if all(solids) else None
        depth = max(tolerance, TOUCH_MM)
        deep = box is not None and box.isValid() and min(box.XLength, box.YLength, box.ZLength) > depth
        point = _sample(*solids, box, depth, range(1, (FIRST_SAMPLES if empty else SAMPLES) + 1)) if deep else None
        if point is None and empty and (contact or deep):
            area, touching, unread = _contacts(left, right)
            if deep and not touching:
                point = _contained(*solids, depth)
            if deep and point is None and (touching or unread):
                point = (_sample(*solids, box, depth, range(FIRST_SAMPLES + 1, SAMPLES + 1))
                         or _crossing(*solids, touching, depth))
            if point is None and unread and not area:
                why = why or REASONS[1]
            elif point is None and not touching:
                why = ""  # no face meets another and neither is inside the other: apart, whatever the common said
        if box is not None and not deep and empty:
            why = ""  # too little room in the common box to overlap
    except Exception as exc:  # noqa: BLE001 - no second look: an empty common is then no answer
        return Overlap(None if empty else volume, 0.0 if empty else area, common,
                       (why or str(exc) or type(exc).__name__) if empty else "")
    if point is None:
        return Overlap(None, 0.0, None, why) if why else Overlap(volume, area, common)
    if common is not None and _holds(common, point):
        return Overlap(volume, area, common, point=point)
    for again in (lambda: right.common(left), lambda: left.common([right], 1.0e-5),
                  lambda: left.common([right], 1.0e-3)):
        try:
            other = again()
            if _holds(other, point):
                return Overlap(sum(abs(float(solid.Volume)) for solid in other.Solids), float(other.Area), other,
                               point=point)
        except Exception:  # noqa: BLE001 - the next way
            continue
    return Overlap(None, 0.0, None, point=point)


class _Solids(list):
    """The solids of one shape. Whether a solid's faces are all analytic is asked once, not for every point."""

    def __init__(self, shape):
        super().__init__(shape.Solids)
        self._analytic = {}

    def hold(self, point, depth) -> bool:
        for index, solid in enumerate(self):
            box = solid.BoundBox
            if box.isInside(point):
                if index not in self._analytic:
                    self._analytic[index] = inside.is_analytic(solid)
                if inside.contains(solid, point, depth, False, analytic=self._analytic[index]):
                    return True
        return False


def _holds(common, point) -> bool:
    return any(inside.contains(solid, point, TOUCH_MM, True) for solid in common.Solids)


def _sample(left, right, box, depth, indices):
    """A point of `box` inside a solid of `left` and one of `right`, or None. The points are an even, irregular
    spread (the R3 sequence), so rows of holes do not swallow them; always the same ones."""
    import FoamApp  # noqa: PLC0415

    simple, other = sorted((left, right), key=lambda solids: sum(len(solid.Faces) for solid in solids))
    for index in indices:
        x, y, z = ((0.5 + index * step) % 1.0 for step in (0.8191725134, 0.6710436067, 0.5497004779))
        point = FoamApp.Vector(box.XMin + x * box.XLength, box.YMin + y * box.YLength, box.ZMin + z * box.ZLength)
        if simple.hold(point, depth) and other.hold(point, depth):
            return point
    return None


def _contacts(left, right):
    """(shared area, touching face pairs that share none, face pairs the kernel could not measure)."""
    area, touching, unread = 0.0, [], 0
    others = [(face, face.BoundBox) for face in right.Faces]
    for a in left.Faces:
        box = a.BoundBox
        box.enlarge(TOUCH_MM)
        for b, other in others:
            if not box.intersect(other):
                continue
            try:
                if a.distToShape(b)[0] > TOUCH_MM:
                    continue
            except Exception:  # noqa: BLE001 - counted: it may be where they meet
                unread += 1
                continue
            try:
                shared = float(a.common(b).Area)
            except Exception:  # noqa: BLE001 - a pair the kernel cannot intersect adds no area
                shared = 0.0
            area += shared
            touching.append((a, b))
    return area, touching, unread


def _crossing(left, right, touching, depth):
    """A point just inside both bodies beside the middle of a line two of their faces cross in, or None.

    Beside such a line the room inside both bodies is the wedge between the two faces, and minus the sum of the
    outward normals points along its middle, however thin it is. Faces that lie against each other have opposite
    normals and leave no such direction."""
    for index in range(0, len(touching), max(1, -(-len(touching) // CROSSINGS))):
        a, b = touching[index]
        for edge in a.section(b).Edges[:2]:
            at = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)
            na, nb = (face.normalAt(*face.Surface.parameter(at)) for face in (a, b))
            for way in (na + nb, na - nb):  # the second: one normal the kernel gives the wrong way round
                if way.Length < 1.0e-4:
                    continue
                way = way * (1.0 / way.Length)
                slope = min(abs(way.dot(na)), abs(way.dot(nb)))
                if slope < 1.0e-4:
                    continue
                for reach in (2.0 * depth / slope, 20.0 * depth / slope):
                    for point in (at - way * reach, at + way * reach):
                        if left.hold(point, depth) and right.hold(point, depth):
                            return point
    return None


def _contained(left, right, depth):
    """No face of one body touches the other's: a corner of a solid that lies inside the other, or None."""
    for some, others in ((left, right), (right, left)):
        for solid in some:
            for vertex in solid.Vertexes[:1]:
                if others.hold(vertex.Point, depth):
                    return vertex.Point
    return None


def pair_row(left, right, tolerance: float, min_volume: float | None = None) -> dict:
    """The answer of the interference tools for one pair. `interferes` is None, and `comparison_failed` says why,
    when the bodies could not be compared; `common_volume_mm3` is None when the shared volume is not known."""
    from .handlers import interference_threshold  # noqa: PLC0415

    found = measure(left, right, tolerance)
    volume, area = found.volume, found.area
    threshold = interference_threshold(area, tolerance, min_volume)
    interferes = None if found.failed else found.exceeds(threshold)
    known = volume is not None
    return {
        "interferes": interferes,
        "common_volume_mm3": round(volume, 9) if known else None,
        "common_area_mm2": round(area, 9) if known else None,
        # M7 D-B054-5: a contact is a touch (overlap within the touch tolerance); an overlap a larger
        # Smallest volume lets through is a small overlap (below_threshold), not a contact
        "contact_only": bool(known and not interferes and area > 1.0e-9
                             and volume <= interference_threshold(area, tolerance)),
        "threshold_mm3": round(threshold, 12),
        "penetration_mm": (round(2.0 * volume / area, 9) if area > 1.0e-9 else 0.0) if known else None,
        "below_threshold": bool(known and NOISE_MM3 < volume <= threshold),
        "comparison_failed": found.failed,
    }
