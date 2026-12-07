# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-06: opt-in loft section normalisation (``CAD.LOFT normalize``).

OCC lofts sections with different edge layouts slowly and pairs their edges
by position, so a two-edge B-spline next to a 33-arc polygon gives a slow,
twisted loft (BUG-083). A NormalizedSection turns one source section into a
single B-spline edge with an agreed direction, seam and pole count, and
records the achieved deviation from the source:

- direction: a closed section's normal follows the loft axis; an open
  section runs the same way as the first section's chord;
- seam: a closed section of several edges starts at its point furthest
  along one shared reference direction; a one-edge section keeps its own
  start;
- parameterization: the curve interpolates points equally spaced by arc
  length from the seam (several edges) or by the edge's own parameter (one
  edge), with one pole count for every section and uniform parameters, so
  every section has the same knot vector and the loft needs no knot merging
  (SM-02: per-section chord-length knots multiplied the loft's poles). A
  one-edge section keeps its own start and spacing because they are what the
  unnormalized loft paired across sections; re-picking them slid features
  along the profile and waved the loft by 21 mm between sections (BUG-131).

A section that is already a single B-spline edge is kept exact when every
section is (Poles = 0): it is only reversed and, if periodic, re-seamed at a
pole. The source sketches are untouched; the normalized sections recompute
from them, and a source edit that pushes the deviation over the tolerance
fails the section rather than lofting a silently different shape.
"""

from __future__ import annotations

#: Pole counts tried in order; the first every section meets is shared by all.
POLE_STEPS = (12, 16, 24, 32, 48, 64, 96, 128)
#: Arc-length samples per section for seam choice, fitting and deviation.
SAMPLES = 512


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def centroid(points):
    n = float(len(points))
    return tuple(sum(p[i] for p in points) / n for i in range(3))


def newell_normal(points):
    """Area-weighted normal of a closed polygon (Newell's method), unnormalised."""
    nx = ny = nz = 0.0
    for (x0, y0, z0), (x1, y1, z1) in zip(points, points[1:] + points[:1]):
        nx += (y0 - y1) * (z0 + z1)
        ny += (z0 - z1) * (x0 + x1)
        nz += (x0 - x1) * (y0 + y1)
    return nx, ny, nz


def seam_index(points, reference) -> int:
    """Index of the point furthest along *reference* from the centroid."""
    centre = centroid(points)
    return max(range(len(points)), key=lambda i: _dot(_sub(points[i], centre), reference))


def orient_closed(points, axis, reference, keep_start=False):
    """*points* (closed, no repeated end) run so the normal follows *axis*, starting at the seam.

    `keep_start` (a picked seam vertex, B2): the seam is the first point, whichever way it runs."""
    points = list(points)
    reversed_ = _dot(newell_normal(points), axis) < 0.0
    if reversed_:
        points.reverse()
    if keep_start:
        return ([points[-1]] + points[:-1] if reversed_ else points), reversed_
    start = seam_index(points, reference)
    return points[start:] + points[:start], reversed_


def orient_open(points, reference):
    """*points* run so the chord follows *reference*."""
    points = list(points)
    reversed_ = _dot(_sub(points[-1], points[0]), reference) < 0.0
    if reversed_:
        points.reverse()
    return points, reversed_


def pick(points, count: int, closed: bool):
    """*count* points equally spaced through *points* (closed: the end wraps to the start)."""
    n = len(points)
    if closed:
        return [points[round(i * n / count) % n] for i in range(count)]
    return [points[round(i * (n - 1) / (count - 1))] for i in range(count)]


# ------------------------------------------------------------------ kernel side


def _samples(wire, closed: bool, number: int = SAMPLES):
    points = [(v.x, v.y, v.z) for v in wire.discretize(Number=number + (1 if closed else 0))]
    return points[:-1] if closed else points


def _single_bspline(shape):
    edges = shape.Edges
    if len(edges) == 1 and type(edges[0].Curve).__name__ == "BSplineCurve":
        return edges[0]
    return None


def deviation(wire, edge, closed: bool) -> float:
    """Two-way sampled distance (mm) between the source wire and the fitted edge."""
    import Part  # noqa: PLC0415
    from FoamApp import Vector  # noqa: PLC0415

    worst = 0.0
    curve = edge.Curve
    for p in _samples(wire, closed)[:: max(1, SAMPLES // 256)]:
        v = Vector(*p)
        worst = max(worst, (curve.value(curve.parameter(v)) - v).Length)
    for v in edge.discretize(Number=256):
        worst = max(worst, wire.distToShape(Part.Vertex(v))[0])
    return worst


def as_section(shape):
    """*shape*, with a bare edge (a curve object's shape has no wire) as its one-edge wire (BUG-147)."""
    if not shape.Wires and len(shape.Edges) == 1:
        import Part  # noqa: PLC0415
        return Part.Wire(shape.Edges)
    return shape


def normalize(shape, poles: int, axis, reference, keep_start=False):
    """(edge, max deviation mm, reversed) for the one wire of *shape*; `keep_start` keeps its own start."""
    import Part  # noqa: PLC0415
    from FoamApp import Vector  # noqa: PLC0415

    shape = as_section(shape)
    if len(shape.Wires) != 1:
        raise ValueError(f"a loft section must be one wire; this one has {len(shape.Wires)}")
    wire = shape.Wires[0]
    closed = wire.isClosed()
    if poles == 0:
        edge = _single_bspline(wire)
        if edge is None:
            raise ValueError("exact normalisation needs a single B-spline edge")
        curve = edge.Curve.copy()
        points = [(p.x, p.y, p.z) for p in curve.getPoles()]
        if closed:
            reversed_ = _dot(newell_normal(_samples(wire, True)), axis) < 0.0
        else:
            reversed_ = _dot(_sub(points[-1], points[0]), reference) < 0.0
        if reversed_:
            curve.reverse()
        if closed and curve.isPeriodic() and not keep_start:
            # setOrigin takes a (1-based) knot index: start at the knot nearest the seam.
            at = [curve.value(k) for k in curve.getKnots()[:-1]]
            curve.setOrigin(seam_index([(v.x, v.y, v.z) for v in at], reference) + 1)
        return curve.toShape(), 0.0, reversed_
    spans = poles if closed else poles - 1
    if len(wire.Edges) == 1:
        # BUG-131: the edge's own start and parameter spacing, only reversed.
        edge = wire.Edges[0]
        first, last = edge.FirstParameter, edge.LastParameter
        picked = [tuple(edge.valueAt(first + (last - first) * i / spans)) for i in range(poles)]
        if closed:
            reversed_ = _dot(newell_normal(picked), axis) < 0.0
            picked = picked[:1] + picked[:0:-1] if reversed_ else picked
        else:
            reversed_ = _dot(_sub(picked[-1], picked[0]), reference) < 0.0
            picked = picked[::-1] if reversed_ else picked
    else:
        # A whole number of samples per pick, so the picks are exactly equally spaced.
        step = -(-SAMPLES // poles)
        dense = _samples(wire, closed, poles * step if closed else (poles - 1) * step + 1)
        if closed:
            dense, reversed_ = orient_closed(dense, axis, reference, keep_start)
        else:
            dense, reversed_ = orient_open(dense, reference)
        picked = pick(dense, poles, closed)
    curve = Part.BSplineCurve()
    curve.interpolate(Points=[Vector(*p) for p in picked], PeriodicFlag=closed,
                      Parameters=[i / spans for i in range(spans + 1)])
    edge = curve.toShape()
    return edge, deviation(wire, edge, closed), reversed_


class NormalizedSectionFeature:
    """FeaturePython proxy: Source normalized to one B-spline edge (SM-06)."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, source, poles: int, tolerance_mm: float, axis, reference):
        obj.addProperty("App::PropertyLink", "Source", "Section")
        obj.addProperty("App::PropertyInteger", "Poles", "Section",
                        "Interpolated points per section; 0 keeps a single B-spline edge exact")
        obj.addProperty("App::PropertyLength", "Tolerance", "Section",
                        "Largest deviation from the source section allowed")
        obj.addProperty("App::PropertyVector", "Axis", "Section",
                        "A closed section's normal is turned to follow this")
        obj.addProperty("App::PropertyVector", "Reference", "Section",
                        "Closed: the seam is the point furthest along this; open: the chord follows it")
        obj.addProperty("App::PropertyLength", "MaxDeviation", "Result", "", 1)
        obj.addProperty("App::PropertyBool", "Reversed", "Result", "", 1)
        obj.Source = source
        obj.Poles = int(poles)
        obj.Tolerance = tolerance_mm
        obj.Axis = axis
        obj.Reference = reference
        NormalizedSectionFeature(obj)

    def execute(self, obj):
        source = getattr(obj, "Source", None)
        if source is None:
            return
        edge, worst, reversed_ = normalize(source.Shape, int(obj.Poles), tuple(obj.Axis),
                                           tuple(obj.Reference))
        obj.MaxDeviation = worst
        obj.Reversed = reversed_
        if worst > float(obj.Tolerance.Value) + 1e-9:
            raise ValueError(f"{source.Name} deviates {worst:.4g} mm from its normalized "
                             f"section; the tolerance is {float(obj.Tolerance.Value):.4g} mm")
        import Part  # noqa: PLC0415

        obj.Shape = Part.Wire([edge])

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def plan(shapes):
    """Per-section (axis, closed) plus the shared reference vector, from the source shapes."""
    from FoamApp import Vector  # noqa: PLC0415

    shapes = [as_section(s) for s in shapes]
    closed = {s.Wires[0].isClosed() for s in shapes if len(s.Wires) == 1}
    if len(closed) != 1:
        raise ValueError("every loft section must be one wire, all closed or all open")
    closed = closed.pop()
    samples = [_samples(s.Wires[0], closed) for s in shapes]
    centres = [centroid(p) for p in samples]
    axes = []
    for i in range(len(shapes)):
        a, b = (i, i + 1) if i + 1 < len(shapes) else (i - 1, i)
        axes.append(_sub(centres[b], centres[a]))
    first = samples[0]
    if closed:
        # The first section's own start, made perpendicular to the loft axis.
        r = _sub(first[0], centres[0])
        a = axes[0]
        k = _dot(r, a) / (_dot(a, a) or 1.0)
        reference = tuple(x - k * y for x, y in zip(r, a))
    else:
        reference = _sub(first[-1], first[0])
    return closed, [Vector(*a) for a in axes], Vector(*reference)
