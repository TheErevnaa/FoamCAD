# SPDX-License-Identifier: LGPL-2.1-or-later
"""First place of new sketch dimension labels: outside the profile, clear of each other (BUG-3590).

The Sketcher calls :func:`place_new_labels` (``Sketcher/Gui/Utils.cpp`` placeNewDimensionLabels) when a draw tool
commits typed values or a dimension command adds dimensions. It returns a label place for each new dimension and
for each earlier label it placed itself and nobody moved since, laid out again around the new ones; a label dragged
by the user (or placed by anything else) is an obstacle and keeps its place.

Layout rules (the drafting convention SpaceClaim / SolidWorks follow):

* a linear dimension (Distance, DistanceX, DistanceY) goes outside the profile, on the side of the profile edge
  nearest to what it measures: horizontal ones above or below, vertical ones left or right;
* the first lane sits a little beyond the profile, further lanes step outwards; a dimension takes the first lane
  where its text box crosses no profile edge, no other label's text, dimension line or extension line, and its own
  lines cross no other text. A chain whose texts fit stays on one lane; baseline dimensions stack outwards;
* two dimension lines never share one line over a common span;
* a radius / diameter label goes outside its circle, turned to the first angle where its text is clear;
* a dimension that measures exactly what an earlier one measures (same kind, same two points, or the same span
  of the same kind) is reported as a duplicate, so the caller can drop it.

Label boxes follow ``Gui/SoDatumLabel.cpp``: a linear label's text is centred on its dimension line at
``mid + normal * LabelDistance + dir * LabelPosition`` and runs along ``dir``; a radius / diameter text is centred at
``rim + dir * LabelDistance`` along ``dir``. Text sizes are estimated from Helvetica advance widths and the label
font's pixel size, at the view scale of the moment zoomed out by :data:`ZOOM_OUT`; constraint icons beside the
elements are obstacles too.

No FreeCAD import: the core works on plain tuples (plain-CPython testable); :func:`place_new_labels` reads any
object with the Sketcher's Python API.
"""

from __future__ import annotations

import math
import struct

LINEAR = ("Distance", "DistanceX", "DistanceY")
ROUND = ("Radius", "Diameter")
GEO_UNDEF = -2000

#: Helvetica advance widths in em; other characters count as 0.6 em.
_EM = {**{c: 0.556 for c in "0123456789"}, " ": 0.278, ".": 0.278, ",": 0.278, "-": 0.333, "m": 0.833,
       "(": 0.333, ")": 0.333, "R": 0.722, "⌀": 0.584, "°": 0.4}
LANES = 14
#: Labels are laid out for texts this much larger than at the zoom of the moment, so they stay clear when the
#: view is zoomed out that far (texts keep their pixel size; the drawing shrinks).
ZOOM_OUT = 1.6
#: Constraint types the Sketcher marks with an icon beside the element.
ICONS = ("Horizontal", "Vertical", "Parallel", "Perpendicular", "Tangent", "Equal", "Symmetric", "Block",
         "PointOnObject")


# ----------------------------------------------------------------------------------------------------------- geometry

def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1])


def _mul(a, s):
    return (a[0] * s, a[1] * s)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


class Box:
    """Oriented rectangle: centre, unit axis ``u`` and half extents along ``u`` and its normal."""

    __slots__ = ("c", "u", "hu", "hv")

    def __init__(self, c, u, hu, hv):
        self.c, self.u, self.hu, self.hv = c, u, hu, hv

    @property
    def v(self):
        return (-self.u[1], self.u[0])

    def corners(self):
        a, b = _mul(self.u, self.hu), _mul(self.v, self.hv)
        return [_add(_add(self.c, a), b), _add(_sub(self.c, a), b), _sub(_sub(self.c, a), b),
                _sub(_add(self.c, a), b)]

    def axes(self):
        return [self.u, self.v]


def _interval(points, axis):
    values = [_dot(p, axis) for p in points]
    return min(values), max(values)


def _separated(pa, pb, axes):
    for axis in axes:
        a0, a1 = _interval(pa, axis)
        b0, b1 = _interval(pb, axis)
        if a1 <= b0 or b1 <= a0:
            return True
    return False


def boxes_overlap(a, b):
    """True when two oriented boxes share area (separating axis test)."""
    return not _separated(a.corners(), b.corners(), a.axes() + b.axes())


def box_hits_segment(box, p, q):
    """True when segment ``p``-``q`` enters the box."""
    d = _sub(q, p)
    length = math.hypot(*d)
    axes = box.axes()
    if length > 1e-12:
        axes = axes + [(-d[1] / length, d[0] / length)]
    return not _separated(box.corners(), [p, q], axes)


def direction(kind, p1, p2):
    """``(dir, normal)`` of a linear dimension, as SoDatumLabel computes them."""
    if kind == "DistanceX":
        d = (1.0 if p2[0] - p1[0] >= 1.2e-7 else -1.0, 0.0)
    elif kind == "DistanceY":
        d = (0.0, 1.0 if p2[1] - p1[1] >= 1.2e-7 else -1.0)
    else:
        v = _sub(p2, p1)
        length = math.hypot(*v)
        if length < 1e-9:
            return None
        d = (v[0] / length, v[1] / length)
    return d, (-d[1], d[0])


class Label:
    """A drawn label: its text box, its lines, and (linear only) its line for the shared-line test."""

    __slots__ = ("text", "lines", "axis", "level", "span")

    def __init__(self, text, lines, axis=None, level=0.0, span=(0.0, 0.0)):
        self.text, self.lines, self.axis, self.level, self.span = text, lines, axis, level, span


def linear_label(kind, p1, p2, dist, pos, w, h):
    """The drawn label of a linear dimension (SoDatumLabel.calculateDistanceGeometry), or None."""
    dn = direction(kind, p1, p2)
    if dn is None:
        return None
    d, n = dn
    p1_ = _add(p1, _mul(n, _dot(_sub(p2, p1), n)))
    mid = _mul(_add(p1_, p2), 0.5)
    margin = h / 3.0
    centre = _add(_add(mid, _mul(n, dist)), _mul(d, pos))
    text = Box(centre, d, w / 2.0 + margin, h / 2.0)
    end1, end2 = _add(p1_, _mul(n, dist)), _add(p2, _mul(n, dist))
    over = _mul(n, math.copysign(margin, dist) if dist else margin)
    lines = [(end1, end2), (p1, _add(end1, over)), (p2, _add(end2, over))]
    along = sorted((_dot(end1, d), _dot(end2, d)))
    # a text wider than its span pushes the dimension line out to the text's ends
    along = (min(along[0], _dot(centre, d) - text.hu), max(along[1], _dot(centre, d) + text.hu))
    canon = d if (d[0] > 1e-9 or (abs(d[0]) <= 1e-9 and d[1] > 0)) else (-d[0], -d[1])
    if canon != d:
        along = (-along[1], -along[0])
    axis = (round(canon[0], 6), round(canon[1], 6))
    return Label(text, lines, axis=axis, level=_dot(end2, (-canon[1], canon[0])), span=along)


def round_label(kind, centre, radius, angle, dist, w, h):
    """The drawn label of a radius / diameter dimension (SoDatumLabel.calculateDiameterGeometry)."""
    d = (math.cos(angle), math.sin(angle))
    rim = _add(centre, _mul(d, radius))
    start = centre if kind == "Radius" else _sub(centre, _mul(d, radius))
    text_centre = _add(rim, _mul(d, dist))
    text = Box(text_centre, d, w / 2.0 + h / 3.0, h / 2.0)
    return Label(text, [(start, rim), (rim, _sub(text_centre, _mul(d, text.hu)))])


def text_size(text, em_px, mm_per_px):
    """``(width, height)`` in sketch units of a label text at ``em_px`` pixels per em."""
    width = sum(_EM.get(c, 0.6) for c in text) * em_px
    return width * mm_per_px, 1.25 * em_px * mm_per_px


# ------------------------------------------------------------------------------------------------------------- layout

class Dimension:
    """A dimension to lay out: linear (``p1``, ``p2``) or round (``centre``, ``radius``, ``angle``, ``arc``)."""

    def __init__(self, kind, text_wh, p1=None, p2=None, centre=None, radius=0.0, angle=0.0, arc=None, key=None):
        self.kind, self.wh = kind, text_wh
        self.p1, self.p2 = p1, p2
        self.centre, self.radius, self.angle, self.arc = centre, radius, angle, arc
        self.key = key


def _clear(label, segments, placed, h):
    """Number of clashes of ``label`` with the profile and the labels already placed (0 = clear)."""
    hits = 0
    grown = Box(label.text.c, label.text.u, label.text.hu + h * 0.15, label.text.hv + h * 0.15)
    for p, q in segments:
        if box_hits_segment(grown, p, q):
            hits += 1
    if label.axis is not None:
        # a text wider than a short span goes beside the arrows, never across its own extension lines
        for p, q in label.lines[1:]:
            if box_hits_segment(label.text, p, q):
                hits += 1
    for other in placed:
        if boxes_overlap(grown, other.text):
            hits += 1
        for p, q in other.lines:
            if box_hits_segment(label.text, p, q):
                hits += 1
        for p, q in label.lines:
            if box_hits_segment(other.text, p, q):
                hits += 1
        if (label.axis is not None and other.axis == label.axis and abs(label.level - other.level) < 0.75 * h
                and min(label.span[1], other.span[1]) - max(label.span[0], other.span[0]) > 1e-9):
            hits += 1  # two dimension lines on one line over a common span
    return hits


def _extent(segments, points, axis):
    values = [_dot(p, axis) for s in segments for p in s] + [_dot(p, axis) for p in points]
    return min(values), max(values)


def _sides(dim, profile):
    """``(dir, normal, lo, hi, first)``: the profile extent along the normal and the side the dimension goes to
    first (+1 along the normal, -1 against it): the side of the profile edge nearest to what it measures."""
    dn = direction(dim.kind, dim.p1, dim.p2)
    if dn is None:
        return None
    d, n = dn
    lo, hi = _extent(profile, (dim.p1, dim.p2), n)
    near_hi = hi - max(_dot(dim.p1, n), _dot(dim.p2, n))
    near_lo = min(_dot(dim.p1, n), _dot(dim.p2, n)) - lo
    # ties go above (horizontal) / left (vertical), whatever the point order made the normal
    world_up = n[1] > 1e-9 or (abs(n[1]) <= 1e-9 and n[0] < 0)
    if abs(near_hi - near_lo) <= 1e-6 * max(1.0, hi - lo):
        first = 1 if world_up else -1
    else:
        first = 1 if near_hi < near_lo else -1
    return d, n, lo, hi, first


def _rays(dim, profile, reach):
    """The extension lines ``dim`` will need on its first side: from each measured point outwards."""
    got = _sides(dim, profile)
    if got is None:
        return []
    _d, n, _lo, _hi, first = got
    out = _mul(n, first * reach)
    return [(dim.p1, _add(dim.p1, out)), (dim.p2, _add(dim.p2, out))]


def _best(candidates, segments, placed, rays, h):
    """The candidate label with the fewest clashes, then the fewest reserved extension lines crossed, then the
    lowest cost. ``candidates``: ``(cost, dist, pos, label)``."""
    best = None
    for cost, dist, pos, label in sorted(candidates, key=lambda c: c[0]):
        hits = _clear(label, segments, placed, h)
        if best is not None and hits * 1000 > best[0]:
            continue
        crossed = sum(1 for p, q in rays if box_hits_segment(label.text, p, q))
        score = hits * 1000 + crossed * 10 + cost
        if best is None or score < best[0]:
            best = (score, dist, pos, label)
        if score < 10:
            break  # clear, nothing reserved crossed: the cheapest such candidate
    return best[1:]


def _place_linear(dim, segments, profile, placed, rays):
    w, h = dim.wh
    got = _sides(dim, profile)
    if got is None:
        return None
    d, n, lo, hi, first = got
    anchor = _dot(dim.p2, n)
    span = abs(_dot(_sub(dim.p2, dim.p1), d))
    hu = w / 2.0 + h / 3.0
    gap, step = 1.7 * h, 1.7 * h
    outside = span / 2.0 + hu + 0.6 * h  # text beside the arrows, past one end
    candidates = []
    for lane in range(LANES):
        for side in (first, -first):
            level = hi + gap + lane * step if side > 0 else lo - gap - lane * step
            for pos, extra in ((0.0, 0.0), (outside, 0.6), (-outside, 0.6)):
                cost = lane + extra + (0.0 if side == first else 2.5)
                label = linear_label(dim.kind, dim.p1, dim.p2, level - anchor, pos, w, h)
                candidates.append((cost, level - anchor, pos, label))
    return _best(candidates, segments, placed, rays, h)


def _angles(dim):
    start = dim.angle
    steps = [start + k * math.pi / 12.0 * sign for k in range(13) for sign in ((1,) if k in (0, 12) else (1, -1))]
    if dim.arc is not None:
        a0, a1 = dim.arc
        inside = [a for a in steps if _in_arc(a, a0, a1)]
        return inside + [a for a in steps if a not in inside]
    return steps


def _in_arc(a, a0, a1):
    span = (a1 - a0) % (2 * math.pi)
    return (a - a0) % (2 * math.pi) <= span + 1e-9


def _place_round(dim, segments, placed, rays):
    w, h = dim.wh
    candidates = []
    for ring in range(6):
        dist = w / 2.0 + h + ring * 1.5 * h
        for k, angle in enumerate(_angles(dim)):
            label = round_label(dim.kind, dim.centre, dim.radius, angle, dist, w, h)
            candidates.append((ring + k * 0.01, dist, math.remainder(angle, 2 * math.pi), label))
    return _best(candidates, segments, placed, rays, h)


def _order(dim):
    """Inner first: shorter linear dimensions take the lanes nearest the profile, so the layout of a set of
    dimensions does not depend on the order they were drawn in."""
    if dim.kind in LINEAR:
        dn = direction(dim.kind, dim.p1, dim.p2)
        span = abs(_dot(_sub(dim.p2, dim.p1), dn[0])) if dn else 0.0
        ends = sorted((dim.p1, dim.p2))
        return (0, round(span, 9), dim.kind, ends)
    return (1, 0.0, dim.kind, [])


def layout(segments, fixed, new, profile=None):
    """Label places ``[(LabelDistance, LabelPosition) or None]`` for ``new`` dimensions, in their order.

    ``segments`` are the drawn edges (text must stay off them), ``profile`` the edges whose extent the dimensions
    go outside of (default: ``segments``), ``fixed`` the labels already drawn. Dimensions are placed inner first
    (see :func:`_order`); each placed label is an obstacle for the next one, and a text keeps off the extension
    lines the dimensions still to be placed will need.
    """
    profile = segments if profile is None else profile
    points = [p for e in profile for p in e] or [p for dim in new for p in (dim.p1 or dim.centre,)]
    size = max(max(p[0] for p in points) - min(p[0] for p in points),
               max(p[1] for p in points) - min(p[1] for p in points)) if points else 0.0
    reach = size + 2.0 * LANES * max((dim.wh[1] for dim in new), default=0.0)
    placed = list(fixed)
    out = [None] * len(new)
    order = sorted(range(len(new)), key=lambda i: _order(new[i]))
    for at, index in enumerate(order):
        dim = new[index]
        rays = [r for later in order[at + 1:] if new[later].kind in LINEAR
                for r in _rays(new[later], profile or [(new[later].p1, new[later].p2)], reach)]
        if dim.kind in LINEAR:
            got = _place_linear(dim, segments, profile or [(dim.p1, dim.p2)], placed, rays)
        elif dim.kind in ROUND:
            got = _place_round(dim, segments, placed, rays)
        else:
            got = None
        if got is not None:
            placed.append(got[2])
            out[index] = (got[0], got[1])
    return out


def duplicate_of(keys, key):
    """Index in ``keys`` of an earlier dimension that measures what ``key`` measures, or None."""
    if key is None:
        return None
    for index, other in enumerate(keys):
        if other is not None and other == key:
            return index
    return None


def measure_key(kind, p1, p2, value, tol=1e-6):
    """What a linear dimension measures: kind, value and its span (the same span twice is a duplicate)."""
    if kind == "DistanceX":
        span = tuple(sorted((round(p1[0] / tol), round(p2[0] / tol))))
    elif kind == "DistanceY":
        span = tuple(sorted((round(p1[1] / tol), round(p2[1] / tol))))
    else:
        a, b = sorted(((round(p1[0] / tol), round(p1[1] / tol)), (round(p2[0] / tol), round(p2[1] / tol))))
        span = a + b
    return (kind, round(abs(value) / tol)) + span


# ------------------------------------------------------------------------------------------------- Sketcher adapter

def _xy(v):
    return (float(v.x), float(v.y))


def _point(sketch, geo, pos):
    if geo == -1 and pos == 1:
        return (0.0, 0.0)  # the sketch origin (root point)
    return _xy(sketch.getPoint(geo, pos))


def _segments(sketch, construction=False):
    """Edges of the drawing as segments; circles and other curves as short chords."""
    out = []
    for index, geo in enumerate(sketch.Geometry):
        try:
            is_construction = bool(sketch.getConstruction(index))
        except Exception:  # noqa: BLE001 - older API: the geometry flag
            is_construction = bool(getattr(geo, "Construction", False))
        if is_construction != construction:
            continue
        kind = getattr(geo, "TypeId", "")
        if kind == "Part::GeomPoint":
            continue
        if kind == "Part::GeomLineSegment":
            out.append((_xy(geo.StartPoint), _xy(geo.EndPoint)))
            continue
        try:
            points = [_xy(p) for p in geo.discretize(48)]
        except Exception:  # noqa: BLE001 - a curve that cannot be sampled is no obstacle
            continue
        out.extend(zip(points, points[1:]))
    return out


def _linear_points(sketch, c):
    """``(p1, p2)`` of a linear dimension as the Sketcher draws it, or None for a case not laid out here."""
    first, first_pos, second, second_pos = c.First, int(c.FirstPos), c.Second, int(c.SecondPos)
    if second_pos != 0:
        return _point(sketch, first, first_pos), _point(sketch, second, second_pos)
    if second != GEO_UNDEF:
        if first_pos == 0:
            return None
        line = sketch.Geometry[second] if second >= 0 else None
        if line is None or getattr(line, "TypeId", "") != "Part::GeomLineSegment":
            return None
        p = _point(sketch, first, first_pos)
        a, b = _xy(line.StartPoint), _xy(line.EndPoint)
        ab = _sub(b, a)
        t = _dot(_sub(p, a), ab) / max(_dot(ab, ab), 1e-24)
        return p, _add(a, _mul(ab, t))
    if first_pos != 0:
        return (0.0, 0.0), _point(sketch, first, first_pos)
    geo = sketch.Geometry[first] if first >= 0 else None
    if geo is not None and getattr(geo, "TypeId", "") == "Part::GeomLineSegment":
        return _xy(geo.StartPoint), _xy(geo.EndPoint)
    return None


def _round_parts(sketch, c):
    geo = sketch.Geometry[c.First] if 0 <= c.First < len(sketch.Geometry) else None
    kind = getattr(geo, "TypeId", "")
    if kind not in ("Part::GeomCircle", "Part::GeomArcOfCircle"):
        return None
    arc = None
    if kind == "Part::GeomArcOfCircle":
        arc = (float(geo.FirstParameter), float(geo.LastParameter))
    angle = float(c.LabelPosition)
    if angle == 10.0:  # the Sketcher's "not placed yet"
        angle = 0.0 if arc is None else (arc[0] + arc[1]) / 2.0
    return _xy(geo.Center), float(geo.Radius), angle, arc


def label_text(c):
    """The label text as the Sketcher shows it, close enough to size it."""
    value = abs(float(c.Value))
    number = ("%.2f" % value).rstrip("0").rstrip(".")
    text = {"Radius": "R", "Diameter": "⌀"}.get(c.Type, "") + number + " mm"
    return text if getattr(c, "Driving", True) else "(%s)" % text


def _dimension(sketch, c, wh, angle=None):
    if c.Type in LINEAR:
        points = _linear_points(sketch, c)
        if points is None:
            return None
        return Dimension(c.Type, wh, p1=points[0], p2=points[1])
    if c.Type in ROUND:
        parts = _round_parts(sketch, c)
        if parts is None:
            return None
        centre, radius, start, arc = parts
        return Dimension(c.Type, wh, centre=centre, radius=radius, angle=start if angle is None else angle, arc=arc)
    return None


def drawn_label(dim, dist, pos):
    """The label ``dim`` draws with a given LabelDistance / LabelPosition."""
    w, h = dim.wh
    if dim.kind in LINEAR:
        return linear_label(dim.kind, dim.p1, dim.p2, dist, pos, w, h)
    angle = dim.angle if pos == 10.0 else pos  # 10: the Sketcher's "not placed yet"
    return round_label(dim.kind, dim.centre, dim.radius, angle, dist, w, h)


#: Label places this module gave, per sketch: ``{key: {index: (LabelDistance, LabelPosition)}}``.
_GIVEN = {}


def _sketch_key(sketch):
    return getattr(sketch, "FullName", None) or id(sketch)


def auto_placed(c, given=None):
    """True for a linear label the layout may move again: one still where the layout put it (``given``, this
    session), or one never moved along its line (LabelPosition exactly 0: a first place). A label the user dragged
    has the drag's own values, never exactly what was given, and keeps its place."""
    if c.Type not in LINEAR:
        return False
    if given is not None and given == (float(c.LabelDistance), float(c.LabelPosition)):
        return True
    return float(c.LabelPosition) == 0.0


def _icon_boxes(sketch, constraints, size):
    """Places the Sketcher draws constraint icons at (a line's middle, a point), as square obstacles of half size
    ``size``: the icon sits a little beside that place, on either side."""
    out = []
    for c in constraints:
        if c.Type not in ICONS:
            continue
        try:
            if int(c.FirstPos) != 0:
                at = _point(sketch, c.First, int(c.FirstPos))
            else:
                geo = sketch.Geometry[c.First] if c.First >= 0 else None
                if geo is None or getattr(geo, "TypeId", "") != "Part::GeomLineSegment":
                    continue
                at = _mul(_add(_xy(geo.StartPoint), _xy(geo.EndPoint)), 0.5)
        except Exception:  # noqa: BLE001 - geometry being rebuilt: no obstacle
            continue
        out.append(Label(Box(at, (1.0, 0.0), size, size), []))
    return out


def place_new_labels(sketch, first, last, mm_per_px, em_px):
    """Label places after constraints ``first``..``last`` were added: ``[(index, LabelDistance, LabelPosition)]``.

    The new dimensions and the earlier linear ones the layout placed itself (:func:`auto_placed`) are laid out
    together, inner first, around the labels the user placed. Constraints the layout does not handle (angles,
    curve-to-curve distances...) are left out; the caller keeps its own first place for them.
    """
    constraints = list(sketch.Constraints)
    first, last = max(0, int(first)), min(int(last), len(constraints) - 1)
    if last < first or mm_per_px <= 0 or em_px <= 0:
        return []
    segments = _segments(sketch) + _segments(sketch, construction=True)
    profile = _segments(sketch) or segments
    given = _GIVEN.get(_sketch_key(sketch), {})
    mm_per_px = mm_per_px * ZOOM_OUT
    fixed, new, indices = _icon_boxes(sketch, constraints, 1.5 * em_px * mm_per_px), [], []
    for index, c in enumerate(constraints[:last + 1]):
        if c.Type not in LINEAR + ROUND or not getattr(c, "IsActive", True):
            continue
        movable = index >= first or auto_placed(c, given.get(index))
        try:
            wh = text_size(label_text(c), em_px, mm_per_px)
            if movable:
                dim = _dimension(sketch, c, wh)
            else:
                keep = c.Type in ROUND and float(c.LabelPosition) != 10.0
                dim = _dimension(sketch, c, wh, angle=float(c.LabelPosition) if keep else None)
        except Exception:  # noqa: BLE001 - a constraint on geometry being rebuilt is simply skipped
            dim = None
        if dim is None:
            continue
        if movable:
            new.append(dim)
            indices.append(index)
        else:
            fixed.append(drawn_label(dim, float(c.LabelDistance), float(c.LabelPosition)))
    places = layout(segments, fixed, new, profile=profile)
    # the Sketcher stores floats: remember what it will read back
    out = [(i, _f32(p[0]), _f32(p[1])) for i, p in zip(indices, places) if p is not None]
    _GIVEN[_sketch_key(sketch)] = {i: (d, p) for i, d, p in out}
    return out


def _f32(value):
    return struct.unpack("f", struct.pack("f", float(value)))[0]
