# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-22: loft start/end conditions and guide curves (``CAD.LOFT``).

``Part::Loft`` only joins its sections (G0). Spike SM-22a
(Plan/artifacts/surface-modeling-20261001/sm22a) proved this construction
for the other two conditions:

- every section is fitted to one B-spline with a shared pole count, seam
  and direction (the SM-06 normalisation), so all sections share one knot
  vector;
- each pole column is interpolated across the sections, at chord-length
  parameters of the section centroids, with an imposed end derivative.
  For S(u, v) = sum N_k(u) C_k(v), dS/dv(u, 0) = sum N_k(u) C_k'(0), so:

  - ``normal``: every column gets the same derivative m * n, so the loft
    leaves the section exactly along its plane normal;
  - ``tangent``: the derivatives are the poles of the curve through
    m * d(u_i), d being the direction in the face's tangent plane, normal
    to the section and pointing off the face (into it at the end). It is
    exact at the fitted points; between them the seam angle falls by about
    8x for each doubling of the pole count (spike: 1.5, 0.23, 0.03 degrees
    at 12, 24, 48 poles).

m is ``weight`` times the loft's centroid chord length. The pole count is
the first in ``loft_sections.POLE_STEPS`` at which every section fits
within ``tolerance`` and every tangent seam is within ``tolerance`` and
G1_LIMIT_DEG (plan section 12.1); the achieved values are kept on the
feature and reported.

``guides`` lofts open sections through guide curves with the SM-21 Gordon
engine (``network.gordon_feature``); closed sections are not supported there.

E4 (wave E):

- **exact sections** (BUG-925): when every section has the same number of edges and no
  end or interior condition is tangent to a face, the sections are not fitted. Each edge
  becomes its own B-spline (lines and polynomial curves exactly; a rational arc or conic is
  approximated within EXACT_ARC_TOL), edges in the same slot get one degree and knot vector,
  and the slots are joined C0 at the vertices, so every section is reproduced exactly with
  its corners and its own seam; the fitted ladder is the fallback.
- **interior tangent to a face** (BUG-926): an interior item may name a face the section lies
  on; the loft crosses the section tangent to that face (the start/end tangent construction,
  turned along the travel), and the crossing angle and gap are reported.
"""

from __future__ import annotations

import json

from ..facade.envelope import OperationArtifact
from .handlers import GeometryError, HandlerContext, _doc, _object, _recompute, _record
from .safe_solid import solid_from_shell
from .units import to_mm, to_scalar

OP = "CAD.LOFT"
CONDITIONS = {"g0": "G0", "normal": "Normal", "tangent": "Tangent"}
DEFAULT_TOLERANCE_MM = 0.01
#: Section 12.1 G1 bound for a tangent seam.
G1_LIMIT_DEG = 0.5
#: Seam stations per end (section 12.1 asks for at least 33 per span).
SEAM_STATIONS = 97
#: Largest distance (mm) a rational edge (arc, conic) may move when it is made polynomial.
EXACT_ARC_TOL = 1e-6


# ------------------------------------------------------------------ pure


def parse_condition(raw, key):
    """``start``/``end`` -> (kind, face ref or None, weight). Raises ValueError."""
    if isinstance(raw, str):
        raw = {"condition": raw}
    if not isinstance(raw, dict) or "condition" not in raw:
        raise ValueError(f"{key} must be 'g0', 'normal' or {{\"condition\": 'tangent', \"face\": "
                         f"'Obj.FaceN'}} (optional \"weight\"); got {raw!r}")
    stray = sorted(set(raw) - {"condition", "face", "weight"})
    if stray:
        raise ValueError(f"{key}: unknown keys {', '.join(stray)}")
    kind = str(raw["condition"]).lower()
    if kind not in CONDITIONS:
        raise ValueError(f"{key}: condition {kind!r} is not one of {', '.join(CONDITIONS)}")
    face = raw.get("face")
    if (kind == "tangent") != (face is not None):
        raise ValueError(f"{key}: a face is required for tangent and applies to tangent only")
    weight = raw.get("weight", 1.0)
    if kind == "g0" and "weight" in raw:
        raise ValueError(f"{key}: weight does not apply to g0")
    return kind, face, weight


def chord_params(centres):
    """Chord-length parameters in [0, 1] through *centres*, and the total length."""
    lengths = [sum((a - b) ** 2 for a, b in zip(p, q)) ** 0.5 for p, q in zip(centres, centres[1:])]
    total = sum(lengths)
    if not total > 0.0 or min(lengths) <= 1e-9 * total:
        raise ValueError("two consecutive sections share a centroid; the loft has no direction there")
    params, acc = [0.0], 0.0
    for d in lengths[:-1]:
        acc += d
        params.append(acc / total)
    params.append(1.0)
    return params, total



def full_knots(knots, mults):
    """The knot vector with each knot repeated by its multiplicity."""
    return [k for k, m in zip(knots, mults) for _ in range(m)]


def greville(knots, mults, degree):
    """Greville abscissae of a non-periodic B-spline: one per pole, the mean of `degree` consecutive knots."""
    t = full_knots(knots, mults)
    n = len(t) - degree - 1
    if n < degree + 1:
        raise ValueError("too few poles for the degree")
    return [sum(t[j + 1:j + degree + 1]) / degree for j in range(n)]


def basis_row(t, degree, u):
    """{pole index: N_j,degree(u)} of the non-zero basis functions at `u` on the full knot vector `t`."""
    n = len(t) - degree - 1
    span = degree
    while span < n - 1 and u >= t[span + 1]:
        span += 1
    left, right, nn = [0.0] * (degree + 1), [0.0] * (degree + 1), [1.0]
    for j in range(1, degree + 1):
        left[j], right[j] = u - t[span + 1 - j], t[span + j] - u
        saved, row = 0.0, []
        for r in range(j):
            den = right[r + 1] + left[j - r]
            tmp = nn[r] / den if den else 0.0
            row.append(saved + right[r + 1] * tmp)
            saved = left[j - r] * tmp
        row.append(saved)
        nn = row
    return {span - degree + k: v for k, v in enumerate(nn)}


def collocate(knots, mults, degree, values):
    """Poles of the B-spline on this knot vector whose value at the j-th Greville abscissa is `values[j]`.

    `values` are 3-vectors. The result shares the basis of any curve with these knots, so it is a field of
    pole-column derivatives for that curve: exact for anything the basis can represent, and exact at the
    abscissae otherwise (BUG-926: a tangent field on a curve with a pole per C0 span, not a pole per knot)."""
    import numpy as np  # noqa: PLC0415

    t = full_knots(knots, mults)
    g = greville(knots, mults, degree)
    if len(values) != len(g):
        raise ValueError(f"{len(values)} values for {len(g)} poles")
    a = np.zeros((len(g), len(g)))
    for i, u in enumerate(g):
        for j, v in basis_row(t, degree, u).items():
            a[i, j] = v
    return [tuple(float(x) for x in row) for row in np.linalg.solve(a, np.array([list(v) for v in values], float))]


# ------------------------------------------------------------------ kernel


def _fit(shapes, poles, keep_start=False):
    from . import loft_sections as ls  # noqa: PLC0415

    closed, axes, reference = ls.plan(shapes)
    out = [ls.normalize(s, poles, tuple(a), tuple(reference), keep_start) for s, a in zip(shapes, axes)]
    return closed, [e.Curve for e, _, _ in out], max(d for _, d, _ in out)


def _edge_bspline(edge, start):
    """(polynomial B-spline of `edge` running from the point `start`, deviation mm)."""
    import Part  # noqa: PLC0415

    curve = edge.Curve.toBSpline(edge.FirstParameter, edge.LastParameter)
    if (curve.value(curve.FirstParameter) - start).Length > (curve.value(curve.LastParameter) - start).Length:
        curve.reverse()
    worst = 0.0
    if curve.isRational():
        points = [curve.value(curve.FirstParameter + (curve.LastParameter - curve.FirstParameter) * i / 64.0)
                  for i in range(65)]
        approx = Part.BSplineCurve()
        approx.approximate(Points=points, DegMin=3, DegMax=8, Tolerance=EXACT_ARC_TOL * 0.1)
        worst = max(edge.distToShape(Part.Vertex(approx.value(
            approx.FirstParameter + (approx.LastParameter - approx.FirstParameter) * i / 256.0)))[0]
            for i in range(257))
        curve = approx
    return curve, worst


def _chain(edges, closed):
    """(edges, start point of each) running head to tail along the wire's edge order."""
    n = len(edges)
    if n == 1:
        e = edges[0]
        return edges, [e.valueAt(e.FirstParameter)]
    starts = []
    for k, e in enumerate(edges):
        a, b = e.Vertexes[0].Point, e.Vertexes[-1].Point
        other = edges[(k + 1) % n] if (closed or k < n - 1) else edges[k - 1]
        touches_b = any((b - v.Point).Length < 1e-7 for v in other.Vertexes)
        if closed or k < n - 1:
            starts.append(a if touches_b else b)
        else:  # the last edge of an open chain starts where the previous one ends
            starts.append(b if touches_b else a)
    return edges, starts


def _along(edge, start, number=8):
    pts = edge.discretize(Number=number)
    return pts if (pts[0] - start).Length <= (pts[-1] - start).Length else pts[::-1]


def _mults(curve):
    return {round(k, 12): m for k, m in zip(curve.getKnots(), curve.getMultiplicities())}


def edge_target(counts):
    """The edge count every section is brought to (BUG-925): the largest present. 1 when all are single."""
    return max(counts) if counts else 0


def split_to(wire, count):
    """*wire* with its longest edges halved until it has *count* edges (the same curve, more corners-free
    breaks, so a section of fewer edges lines up slot by slot with one of more). Unchanged when it already has
    that many."""
    import Part  # noqa: PLC0415

    edges = list(wire.OrderedEdges)
    while len(edges) < count:
        at = max(range(len(edges)), key=lambda i: edges[i].Length)
        e = edges[at]
        f, l = e.FirstParameter, e.LastParameter
        m = 0.5 * (f + l)
        halves = [Part.Edge(e.Curve, f, m), Part.Edge(e.Curve, m, l)]
        if e.Orientation == "Reversed":
            halves.reverse()
            for h in halves:
                h.reverse()
        edges[at:at + 1] = halves
    return Part.Wire(Part.sortEdges(edges)[0]) if len(edges) != len(wire.OrderedEdges) else wire


def exact_fit(shapes, keep_start=False):
    """(closed, curves, deviation) with every section as one C0-joined B-spline sharing one knot
    vector, or None when the sections have different edge counts (see the module note)."""
    import Part  # noqa: PLC0415
    from FoamApp import Vector  # noqa: PLC0415

    from . import loft_sections as ls  # noqa: PLC0415

    closed, axes, reference = ls.plan(shapes)
    wires = [ls.as_section(s).Wires[0] for s in shapes]
    target = edge_target([len(w.Edges) for w in wires])  # BUG-925: sections of unequal edge counts
    if target > 1 and len({len(w.Edges) for w in wires}) != 1:
        wires = [split_to(w, target) for w in wires]
    if len({len(w.Edges) for w in wires}) != 1 or len(wires[0].Edges) == 1:
        # one smooth edge has no corner to keep: the fitted ladder is exact enough, and a one-edge
        # exact build is a single high-degree span whose closed face OCCT booleans reject
        return None
    slots, worst = [], 0.0
    for wire, axis in zip(wires, axes):
        edges, starts = _chain(list(wire.OrderedEdges), closed)
        pts = [tuple(q) for e, a in zip(edges, starts) for q in _along(e, a)]
        if closed:
            reverse = ls._dot(ls.newell_normal(pts), axis) < 0.0
            if keep_start:  # the section's own start (a picked seam) is where its samples start
                first = Vector(*ls._samples(wire, closed)[0])
                at = min(range(len(starts)), key=lambda i: (starts[i] - first).Length)
            else:
                at = ls.seam_index([tuple(a) for a in starts], reference)
            edges, starts = edges[at:] + edges[:at], starts[at:] + starts[:at]
        else:
            reverse = ls._dot(ls._sub(pts[-1], pts[0]), reference) < 0.0
        curves = []
        for edge, start in zip(edges, starts):
            curve, dev = _edge_bspline(edge, start)
            worst = max(worst, dev)
            curves.append(curve)
        if reverse:
            for curve in curves:
                curve.reverse()
            curves.reverse()
        slots.append(curves)
    degree = max(c.Degree for row in slots for c in row)
    count = len(slots[0])
    for row in slots:
        for j, curve in enumerate(row):
            curve.increaseDegree(degree)
            curve.scaleKnotsToBounds(float(j), float(j + 1))
    for j in range(count):
        target = {}
        for row in slots:
            for k, m in _mults(row[j]).items():
                target[k] = max(target.get(k, 0), m)
        for row in slots:
            have = _mults(row[j])
            for k, m in sorted(target.items()):
                if m > have.get(k, 0):
                    row[j].insertKnot(k, m - have.get(k, 0), 1e-9)
    out = []
    for row in slots:
        poles, knots, mults = [], [], []
        for j, curve in enumerate(row):
            p = list(curve.getPoles())
            poles += p if j == 0 else p[1:]
            ks, ms = list(curve.getKnots()), list(curve.getMultiplicities())
            if j == 0:
                knots, mults = ks, ms
            else:
                mults[-1] = degree  # C0 join at the vertex
                knots += ks[1:]
                mults += ms[1:]
        joined = Part.BSplineCurve()
        joined.buildFromPolesMultsKnots(poles=[Vector(q) for q in poles], mults=mults, knots=knots,
                                        periodic=False, degree=degree)
        out.append(joined)
    if len({c.NbPoles for c in out}) != 1:
        return None
    return closed, out, worst


def refine_curves(curves, rounds):
    """Copies of the exact sections `curves` (one shared knot vector) with each knot span halved `rounds` times.

    Knot insertion leaves every curve unchanged; it adds poles for the tangent field to use (BUG-926)."""
    out = [c.copy() for c in curves]
    for _ in range(rounds):
        knots = out[0].getKnots()
        for a, b in zip(knots, knots[1:]):
            for c in out:
                c.insertKnot(0.5 * (a + b), 1, 1e-9)
    return out


def _centre(curve):
    from . import loft_sections as ls  # noqa: PLC0415

    return ls.centroid([tuple(p) for p in curve.getPoles()])


def _plane_normal(curve, toward, tolerance, label):
    from FoamApp import Vector  # noqa: PLC0415

    from . import loft_sections as ls  # noqa: PLC0415

    points = [tuple(p) for p in curve.discretize(64)]
    n = Vector(*ls.newell_normal(points))
    if n.Length < 1e-9:
        raise ValueError(f"the {label} section has no plane (it is straight)")
    n.normalize()
    origin = Vector(*ls.centroid(points))
    off = max(abs((Vector(*p) - origin).dot(n)) for p in points)
    if off > tolerance:
        raise ValueError(f"the {label} section is not planar ({off:.4g} mm out of plane); "
                         f"normal needs a planar section")
    return n if n.dot(toward) >= 0.0 else -n


def _off_face(face, point, tangent, size):
    """Unit direction in *face*'s tangent plane, normal to *tangent*, pointing off the face."""
    import Part  # noqa: PLC0415

    u, v = face.Surface.parameter(point)
    d = face.Surface.normal(u, v).cross(tangent)
    d.normalize()
    eps = 1e-3 * size
    inside = face.distToShape(Part.Vertex(point + d * eps))[0]
    outside = face.distToShape(Part.Vertex(point - d * eps))[0]
    return -d if inside < outside else d


def _tangent_derivs(curve, face, m, size, sign):
    """Per-pole column derivatives for a tangent seam on *curve* (shared knots)."""
    import Part  # noqa: PLC0415

    periodic = curve.isPeriodic()
    # The fitted section interpolated its points at its knots (loft_sections.normalize).
    params = list(curve.getKnots())
    if not periodic and len(params) != curve.NbPoles:
        # BUG-926: an exact section has a pole per C0 span, not per knot; the field is collocated on its basis
        from FoamApp import Vector  # noqa: PLC0415

        degree = curve.Degree
        g = greville(params, list(curve.getMultiplicities()), degree)
        offsets = [_off_face(face, curve.value(u), curve.tangent(u)[0], size) * (m * sign) for u in g]
        return [Vector(*q) for q in collocate(params, list(curve.getMultiplicities()), degree,
                                              [(o.x, o.y, o.z) for o in offsets])]
    # Offset points, not vectors: interpolation is linear in its data, and equal
    # vectors (a planar face) would be coincident points (spike SM-22a).
    pts = [curve.value(t) + _off_face(face, curve.value(t), curve.tangent(t)[0], size) * (m * sign)
           for t in params]
    d = Part.BSplineCurve()
    d.interpolate(Points=pts[:-1] if periodic else pts, PeriodicFlag=periodic, Parameters=params)
    if d.NbPoles != curve.NbPoles or d.getKnots() != curve.getKnots():
        raise ValueError("internal: the tangent field does not share the section's knots")
    return [a - b for a, b in zip(d.getPoles(), curve.getPoles())]


def _skin(curves, params, start, end, interior=None):
    import Part  # noqa: PLC0415
    from FoamApp import Vector  # noqa: PLC0415

    rows = [c.getPoles() for c in curves]
    columns = []
    for k in range(len(rows[0])):
        points = [row[k] for row in rows]
        col = Part.BSplineCurve()
        if start is None and end is None and not interior:
            col.interpolate(Points=points, Parameters=params)
        else:
            tangents = [Vector()] * len(points)
            flags = [False] * len(points)
            if start is not None:
                tangents[0], flags[0] = start[k], True
            if end is not None:
                tangents[-1], flags[-1] = end[k], True
            for index, derivative in (interior or {}).items():
                tangents[index], flags[index] = derivative[k], True
            col.interpolate(Points=points, Parameters=params, Tangents=tangents,
                            TangentFlags=flags, Scale=False)
        columns.append(col)
    first, c0 = curves[0], columns[0]
    surface = Part.BSplineSurface()
    surface.buildFromPolesMultsKnots(
        poles=[c.getPoles() for c in columns],
        umults=first.getMultiplicities(), vmults=c0.getMultiplicities(),
        uknots=first.getKnots(), vknots=c0.getKnots(),
        uperiodic=first.isPeriodic(), vperiodic=False, udegree=first.Degree, vdegree=c0.Degree)
    return surface


def _seam(surface, v, normal=None, face=None):
    """(max angle deg, max gap mm) along iso-v: dS/dv against *normal*, or normals against *face*."""
    import Part  # noqa: PLC0415

    u0, u1 = surface.bounds()[:2]
    worst_angle = worst_gap = 0.0
    for i in range(SEAM_STATIONS):
        u = u0 + (u1 - u0) * i / (SEAM_STATIONS - 1)
        if normal is not None:
            worst_angle = max(worst_angle, surface.getDN(u, v, 0, 1).getAngle(normal) * 57.29577951308232)
            continue
        p = surface.value(u, v)
        fu, fv = face.Surface.parameter(p)
        a = surface.normal(u, v).getAngle(face.Surface.normal(fu, fv)) * 57.29577951308232
        worst_angle = max(worst_angle, min(a, 180.0 - a))   # unoriented; SM-30 checks orientation
        worst_gap = max(worst_gap, face.distToShape(Part.Vertex(p))[0])
    return worst_angle, worst_gap


def _derivs(spec, curve, neighbour, m, size, at_end, tolerance, label):
    """Column derivatives and the seam reference for one end, or (None, None)."""
    from FoamApp import Vector  # noqa: PLC0415

    kind, face = spec
    if kind == "g0":
        return None, None
    travel = Vector(*_centre(curve)) - Vector(*_centre(neighbour))
    if not at_end:
        travel = -travel
    if kind == "normal":
        n = _plane_normal(curve, travel, tolerance, label)
        return [n * m] * curve.NbPoles, ("normal", n)
    return _tangent_derivs(curve, face, m, size, -1.0 if at_end else 1.0), ("tangent", face)


def build(shapes, start, end, tolerance, solid, interior=(), keep_start=False):
    """(shape, report) for sections *shapes*; start/end are (kind, face or None, weight).

    `interior` is [(index, weight)]: interior sections the loft crosses normal to their plane (B2);
    `keep_start` keeps each section's own start as the seam (picked seam vertices, B2)."""
    import Part  # noqa: PLC0415

    from . import loft_sections as ls  # noqa: PLC0415

    from FoamApp import Vector  # noqa: PLC0415

    shapes = [ls.as_section(s) for s in shapes]
    interior = [tuple(i) + (None,) * (3 - len(i)) for i in interior]
    for index, _weight, face in interior:
        if face is not None:
            gap = max(face.distToShape(Part.Vertex(p))[0] for p in shapes[index].Wires[0].discretize(SEAM_STATIONS))
            if gap > tolerance:
                raise ValueError(f"interior section {index + 1} lies up to {gap:.4g} mm off its face "
                                 f"(tolerance {tolerance:g} mm); it must lie on the face")
    for spec, label in ((start, "start"), (end, "end")):
        if spec[0] == "tangent":
            index = 0 if label == "start" else -1
            gap = max(spec[1].distToShape(Part.Vertex(p))[0]
                      for p in shapes[index].Wires[0].discretize(SEAM_STATIONS))
            if gap > tolerance:
                raise ValueError(f"the {label} section lies up to {gap:.4g} mm off its face "
                                 f"(tolerance {tolerance:g} mm); it must lie on the face")
    size = max(s.BoundBox.DiagonalLength for s in shapes)
    attempts = []
    exact = None
    if keep_start or interior:
        exact = exact_fit(shapes, keep_start)
    # BUG-926: a face-tangent condition on an exact section is collocated on the section's own basis and, where
    # that leaves the seam too far from the face, on the section refined by knot insertion (steps 0, -1, -2, -3)
    tangent_on_exact = exact is not None and ("tangent" in (start[0], end[0]) or any(
        face is not None for _, _, face in interior))
    steps = (([0] + ([-1, -2, -3] if tangent_on_exact else [])) if exact is not None else []) + list(ls.POLE_STEPS)
    for poles in steps:
        if poles <= 0:
            closed, curves, fit = exact
            if poles < 0:
                curves = refine_curves(curves, -poles)
        else:
            closed, curves, fit = _fit(shapes, poles, keep_start)
        centres = [_centre(c) for c in curves]
        params, length = chord_params(centres)
        d0, ref0 = _derivs(start[:2], curves[0], curves[1], start[2] * length, size, False,
                           tolerance, "start")
        d1, ref1 = _derivs(end[:2], curves[-1], curves[-2], end[2] * length, size, True,
                           tolerance, "end")
        inner, inner_refs = {}, []
        for index, weight, face in interior:
            travel = Vector(*centres[index + 1]) - Vector(*centres[index - 1])
            if face is not None:
                derivs = _tangent_derivs(curves[index], face, weight * length, size, 1.0)
                if sum((d.dot(travel) for d in derivs), 0.0) < 0.0:
                    derivs = [d * -1.0 for d in derivs]
                inner[index] = derivs
                inner_refs.append((index, face))
                continue
            n = _plane_normal(curves[index], travel, tolerance, f"interior section {index + 1}")
            inner[index] = [n * (weight * length)] * curves[index].NbPoles
            inner_refs.append((index, n))
        surface = _skin(curves, params, d0, d1, inner)
        seams = {}
        for label, ref, v in (("start", ref0, 0.0), ("end", ref1, 1.0)):
            if ref is None:
                continue
            angle, gap = _seam(surface, v, **({"normal": ref[1]} if ref[0] == "normal"
                                               else {"face": ref[1]}))
            seams[label] = {"condition": ref[0], "max_angle_deg": angle, "max_gap_mm": gap}
        crossings = []
        for index, ref in inner_refs:
            if isinstance(ref, Vector):
                crossings.append({"section": index + 1, "max_angle_deg": _seam(surface, params[index], normal=ref)[0]})
            else:
                angle, gap = _seam(surface, params[index], face=ref)
                crossings.append({"section": index + 1, "condition": "tangent", "max_angle_deg": angle,
                                  "max_gap_mm": gap})
        attempts.append({"poles": ("exact" if poles == 0 else f"exact+{-poles}") if poles <= 0 else poles,
                         "section_fit_mm": fit,
                         **{f"{k}_angle_deg": s["max_angle_deg"] for k, s in seams.items()}})
        ok = fit <= tolerance and all(
            s["max_angle_deg"] <= G1_LIMIT_DEG and s["max_gap_mm"] <= tolerance
            for s in seams.values() if s["condition"] == "tangent") and all(
            c["max_angle_deg"] <= G1_LIMIT_DEG for c in crossings)
        if ok:
            break
    else:
        raise ValueError(f"no pole count up to {ls.POLE_STEPS[-1]} meets the section fit "
                         f"({tolerance:g} mm) and tangent seam ({G1_LIMIT_DEG:g} deg) bounds; "
                         f"last attempt {attempts[-1]}")
    exact_sections = str(attempts[-1]["poles"]).startswith("exact")
    # exact sections join C0 at the slot ends and inside rational arcs (knots of full multiplicity)
    knots = surface.getUKnots()
    cuts = [knots[0]] + [k for k, m in zip(knots[1:-1], surface.getUMultiplicities()[1:-1])
                         if m >= surface.UDegree] + [knots[-1]] if exact_sections else []
    if len(cuts) > 2:
        # one face per C0 span, like Part::Loft (OCCT extrema and booleans want C1 faces)
        spans = list(zip(cuts, cuts[1:]))
        faces = []
        for a, b in spans:
            patch = surface.copy()
            patch.segment(a, b, 0.0, 1.0)
            faces.append(patch.toShape())
        face = Part.Shell(faces)
        face.sewShape()

        def _loop(curve):
            parts = []
            for a, b in spans:
                piece = curve.copy()
                piece.segment(a, b)
                parts.append(piece.toShape())
            return Part.Wire(parts)
    else:
        face = surface.toShape()

        def _loop(curve):
            return Part.Wire([curve.toShape()])
    shape = face
    if solid:
        if not closed:
            raise ValueError("solid needs closed sections; set solid to false for a surface")
        try:
            caps = [Part.Face(_loop(c)) for c in (curves[0], curves[-1])]
        except Part.OCCError as exc:
            raise ValueError(f"the end sections must be planar to cap a solid ({exc}); "
                             f"set solid to false for a surface") from None
        shell = Part.Shell(list(face.Faces) + caps)
        shell.sewShape()
        shape = solid_from_shell(shell)
        if shape.Volume < 0:
            shape.reverse()
        if not shape.isValid():
            raise ValueError("the capped loft is not a valid solid")
    report = {"method": "conditioned", "poles": len(curves[0].getPoles()), "closed": closed,
              "exact_sections": exact_sections,
              "section_fit_mm": fit, "tolerance_mm": tolerance, "g1_limit_deg": G1_LIMIT_DEG,
              "u_poles": surface.NbUPoles, "v_poles": surface.NbVPoles, "seams": seams,
              "interior": crossings, "attempts": attempts}
    return shape, report


# ------------------------------------------------------------------ feature


class ConditionedLoftFeature:
    """FeaturePython: a loft whose start/end leave normal to the section or tangent to a face."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, sections, start, end, tolerance, solid, interior=(), keep_start=False):
        obj.addProperty("App::PropertyString", "Interior", "Loft",
                        "JSON [[section index (0-based), weight(, object, FaceN)]]: interior sections crossed "
                        "normal to their plane, or tangent to the named face")
        obj.addProperty("App::PropertyBool", "KeepStart", "Loft",
                        "Each section's own start is its seam (picked seam vertices)")
        obj.Interior, obj.KeepStart = json.dumps([list(i) for i in interior]), bool(keep_start)
        for side in ("Start", "End"):
            obj.addProperty("App::PropertyEnumeration", side, "Loft", f"{side} condition")
            obj.addProperty("App::PropertyLinkSub", f"{side}Face", "Loft",
                            f"Face the {side.lower()} is tangent to")
            obj.addProperty("App::PropertyFloat", f"{side}Weight", "Loft",
                            "End derivative as a multiple of the loft's chord length")
            obj.addProperty("App::PropertyAngle", f"{side}Angle", "Result", "", 1)
            obj.addProperty("App::PropertyLength", f"{side}Gap", "Result", "", 1)
            setattr(obj, side, list(CONDITIONS.values()))
        obj.addProperty("App::PropertyLinkList", "Sections", "Loft", "Sections in order")
        obj.addProperty("App::PropertyBool", "Solid", "Loft", "Cap the ends into a solid")
        obj.addProperty("App::PropertyLength", "Tolerance", "Loft",
                        "Largest section fit and tangent-seam gap allowed")
        obj.addProperty("App::PropertyInteger", "Poles", "Result", "Poles per section", 1)
        obj.addProperty("App::PropertyLength", "MaxDeviation", "Result", "Section fit", 1)
        obj.Sections = list(sections)
        for side, (kind, face, weight) in (("Start", start), ("End", end)):
            setattr(obj, side, CONDITIONS[kind])
            setattr(obj, f"{side}Face", face)
            setattr(obj, f"{side}Weight", float(weight))
        obj.Tolerance = float(tolerance)
        obj.Solid = bool(solid)
        ConditionedLoftFeature(obj)

    @staticmethod
    def spec(obj, side):
        kind = {v: k for k, v in CONDITIONS.items()}[getattr(obj, side)]
        link = getattr(obj, f"{side}Face")
        face = link[0].Shape.getElement(link[1][0]) if kind == "tangent" and link else None
        if kind == "tangent" and face is None:
            raise ValueError(f"{obj.Name}: {side} is Tangent but {side}Face is empty")
        return kind, face, float(getattr(obj, f"{side}Weight"))

    def execute(self, obj):
        interior = []
        for item in json.loads(getattr(obj, "Interior", "") or "[]"):
            face = None
            if len(item) > 2:
                owner = obj.Document.getObject(item[2])
                if owner is None:
                    raise ValueError(f"{obj.Name}: interior face object {item[2]} is gone")
                face = owner.Shape.getElement(item[3])
            interior.append((int(item[0]), float(item[1]), face))
        shape, report = build([s.Shape for s in obj.Sections], self.spec(obj, "Start"),
                              self.spec(obj, "End"), float(obj.Tolerance), bool(obj.Solid),
                              interior, bool(getattr(obj, "KeepStart", False)))
        obj.Poles = report["poles"]
        obj.MaxDeviation = report["section_fit_mm"]
        for side in ("Start", "End"):
            seam = report["seams"].get(side.lower(), {})
            setattr(obj, f"{side}Angle", seam.get("max_angle_deg", 0.0))
            setattr(obj, f"{side}Gap", seam.get("max_gap_mm", 0.0))
        obj.Shape = shape
        self.report = report

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


# ------------------------------------------------------------------ handler


def _face_ref(ctx, ref, key):
    name, _, sub = str(ref).partition(".")
    obj = _object(ctx, name)
    count = len(obj.Shape.Faces)
    if not (sub.startswith("Face") and sub[4:].isdigit() and 1 <= int(sub[4:]) <= count):
        raise GeometryError(f"{OP}: {key} face {ref!r} is not a face of {name} ({count} faces); "
                            f"use 'Obj.FaceN'")
    return obj, sub


def _tolerance(params):
    tolerance = to_mm(params["tolerance"]) if "tolerance" in params else DEFAULT_TOLERANCE_MM
    if not tolerance > 0.0:
        raise GeometryError(f"{OP}: tolerance must be positive; got {tolerance}")
    return tolerance


def conditions_of(params):
    """(start, end) parsed specs, or None when the loft is plain G0 at both ends."""
    specs = []
    for key in ("start", "end"):
        try:
            kind, face, weight = parse_condition(params.get(key, "g0"), key)
            weight = to_scalar(weight, bare_ok=True)
        except ValueError as exc:
            raise GeometryError(f"{OP}: {exc}") from None
        if not weight > 0.0:
            raise GeometryError(f"{OP}: {key} weight must be positive; got {weight}")
        specs.append((kind, face, weight))
    if all(kind == "g0" for kind, _, _ in specs):
        return None
    return specs


def conditioned_loft(ctx: HandlerContext, sections, specs, interior=(), keep_start=False, solid=None, name=None):
    """CAD.LOFT with a normal or tangent end, interior normal sections or picked seams (SM-22, B2)."""
    params = ctx.command.params
    stray = sorted(k for k in ("ruled", "closed", "max_degree", "normalize", "samples")
                   if params.get(k) is not None)
    if stray:
        raise GeometryError(f"{OP}: {', '.join(stray)} do not apply with start/end conditions; the "
                            f"conditioned loft fits its sections itself within tolerance")
    tolerance = _tolerance(params)
    links = []
    for key, (kind, face, weight) in zip(("start", "end"), specs):
        links.append((kind, _face_ref(ctx, face, key) if face is not None else None, weight))
    obj = _doc(ctx).addObject("Part::FeaturePython", name or params.get("name", "Loft"))
    ConditionedLoftFeature.setup(obj, sections, links[0], links[1], tolerance,
                                 params.get("solid", True) if solid is None else solid, interior, keep_start)
    if getattr(obj, "ViewObject", None) is not None:
        obj.ViewObject.Proxy = 0
    _recompute(ctx, obj)
    _record(ctx, obj)
    report = dict(getattr(obj.Proxy, "report", {}) or {})
    report.update({"feature": obj.Name, "sections": [s.Name for s in sections],
                   "start": specs[0][0], "end": specs[1][0]})
    ctx.artifacts.append(OperationArtifact(kind="loft_conditions", payload=report))
    return obj


def guided_loft(ctx: HandlerContext):
    """CAD.LOFT ``guides``: open sections through guide curves, a Gordon surface (SM-22)."""
    from .network import gordon_feature  # noqa: PLC0415

    params = ctx.command.params
    stray = sorted(k for k in ("ruled", "closed", "max_degree", "normalize", "start", "end")
                   if params.get(k) is not None)
    if params.get("solid"):
        stray.append("solid")
    if stray:
        raise GeometryError(f"{OP}: {', '.join(sorted(stray))} do not apply with guides; a guided "
                            f"loft is a surface through open sections and guides")
    names = params.get("sections")
    if not isinstance(names, (list, tuple)) or len(names) < 2:
        raise GeometryError(f"{OP} requires at least two sections; got {names!r}")
    return gordon_feature(ctx, params.get("name", "Loft"), "sections", "guides", OP)
