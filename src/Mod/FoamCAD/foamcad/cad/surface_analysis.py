# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-30 / SM-33: read-only surface continuity and deviation analysis.

``CAD.SURFACE.CONTINUITY`` compares two faces along their shared (sewn) or
corresponding (unsewn) boundary, following the numerical contract of the
surface-modelling plan, section 12.1:

- stations: at least 33 arc-length stations per boundary span, endpoints
  included, then the density doubled (the comparison between the two is
  reported as the stability check), then intervals whose error varies by more
  than a quarter of a threshold are bisected up to ``refine_levels`` times;
- G0: distance from each station on the first face's boundary to the nearest
  point of the second face's boundary (mm);
- G1: angle between the face normals (deg) after the orientation of the pair
  is decided from the boundary traversal (inward co-normals), never from an
  absolute dot product; the co-normal angle is included so a fold back over
  the first face cannot pass as smooth;
- G2: the two shape operators, restricted to a common tangent frame (edge
  tangent, normal x tangent), compared by the spectral norm of their
  difference against ``g2_absolute + g2_relative * max(|S1|, |S2|)``;
- a criterion fails when any station exceeds its threshold, and is
  inconclusive when a station is singular, the boundaries do not fully
  correspond, or refinement was exhausted while the error still varied.

``CAD.SURFACE.DEVIATION`` measures the distance between a target and a
reference (a point list, another object or face, or a mesh object): target
to reference and, for surfaces and meshes, reference to target, with max,
mean, RMS and percentiles, located worst cases, coverage and colour bands.

Both are analysis: they add no object and change no shape; the result is one
artifact. The top half of this module is pure arithmetic on tuples
(``Test/test_surface_analysis.py``); the kernel half is checked by
``Test/surface_analysis_native_check.py`` under FoamCADCmd.
"""

from __future__ import annotations

import bisect
import math

from ..facade.dispatch import HandlerContext
from ..facade.envelope import OperationArtifact
from .handlers import GeometryError, _object, _require
from .units import UnitError, to_deg, to_mm, to_scalar

#: Section 12.1 initial acceptance values.
DEFAULT_G0_MM = 0.01
DEFAULT_G1_DEG = 0.5
DEFAULT_G2_ABSOLUTE = 1e-5  # 1/mm
DEFAULT_G2_RELATIVE = 0.01
MIN_STATIONS = 33
DEFAULT_REFINE_LEVELS = 4
#: Boundaries further apart than this are not treated as corresponding.
DEFAULT_SEARCH_MM = 1.0
#: A nearest boundary point closer than this to a boundary vertex is that corner (BUG-185).
CORNER_MM = 1e-6
#: Relative step to a probe's neighbours when its nearest boundary point is a corner.
CORNER_NUDGE = 0.01
#: An interval is bisected when its error changes by this fraction of a threshold.
REFINE_FRACTION = 0.25
DEFAULT_DEVIATION_SAMPLES = 12
DEFAULT_WORST = 5
COLOUR_BANDS = 8
MAX_MESH_REFERENCE_POINTS = 2000
#: A4-07: most target samples the colour map carries (every k-th past it; the report says k).
MAP_SAMPLE_LIMIT = 4000

# ------------------------------------------------------------ pure vector math


def dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def norm(a) -> float:
    return math.sqrt(dot(a, a))


def unit(a):
    length = norm(a)
    if length < 1e-15:
        return None
    return scale(a, 1.0 / length)


def angle_deg(a, b) -> float:
    """Angle between two vectors in degrees, 0..180 (no absolute value taken)."""
    ua, ub = unit(a), unit(b)
    if ua is None or ub is None:
        raise ValueError("angle of a zero vector")
    return math.degrees(math.atan2(norm(cross(ua, ub)), dot(ua, ub)))


def shape_operator(su, sv, suu, suv, svv, n):
    """3x3 symmetric shape operator J I^-1 II I^-1 J^T, or None if degenerate.

    *n* is the (oriented) unit normal the second fundamental form is taken
    against, so the sign follows the face orientation rather than the
    underlying surface's.
    """
    e, f, g = dot(su, su), dot(su, sv), dot(sv, sv)
    det = e * g - f * f
    if det <= 1e-24 * max(1.0, e * g):
        return None
    big_l, big_m, big_n = dot(suu, n), dot(suv, n), dot(svv, n)
    inv = ((g / det, -f / det), (-f / det, e / det))
    second = ((big_l, big_m), (big_m, big_n))
    # W = I^-1 II I^-1 (2x2, symmetric)
    tmp = [[sum(inv[i][k] * second[k][j] for k in range(2)) for j in range(2)] for i in range(2)]
    w = [[sum(tmp[i][k] * inv[k][j] for k in range(2)) for j in range(2)] for i in range(2)]
    jac = (su, sv)
    return tuple(
        tuple(sum(jac[a][r] * w[a][b] * jac[b][c] for a in range(2) for b in range(2)) for c in range(3))
        for r in range(3)
    )


def tangent_frame(t, n):
    """(e1, e2): *t* projected into the plane normal to *n*, and n x e1."""
    e1 = unit(sub(t, scale(n, dot(t, n))))
    if e1 is None:
        return None
    return e1, cross(n, e1)


def restrict(s3, e1, e2):
    """The 2x2 matrix of a 3x3 operator in the tangent frame (e1, e2)."""
    def form(a, b):
        return sum(a[r] * s3[r][c] * b[c] for r in range(3) for c in range(3))
    off = 0.5 * (form(e1, e2) + form(e2, e1))
    return ((form(e1, e1), off), (off, form(e2, e2)))


def sym2_eigen(m):
    """Eigenvalues (largest |value| first) and unit eigenvectors of a symmetric 2x2."""
    a, b, d = m[0][0], m[0][1], m[1][1]
    mean = 0.5 * (a + d)
    radius = math.hypot(0.5 * (a - d), b)
    values = [mean + radius, mean - radius]
    vectors = []
    for lam in values:
        if abs(b) > 1e-15:
            v = (b, lam - a)
        elif abs(a - lam) <= abs(d - lam):
            v = (1.0, 0.0)
        else:
            v = (0.0, 1.0)
        length = math.hypot(*v)
        vectors.append((v[0] / length, v[1] / length))
    if vectors[0] == vectors[1]:
        vectors[1] = (-vectors[0][1], vectors[0][0])
    order = sorted(range(2), key=lambda i: -abs(values[i]))
    return [values[i] for i in order], [vectors[i] for i in order]


def spectral_norm2(m) -> float:
    return abs(sym2_eigen(m)[0][0])


def g2_allowed(norm_a: float, norm_b: float, absolute: float, relative: float) -> float:
    """Section 12.1: 1e-5 mm^-1 + 0.01 * max(norm(S1), norm(S2)) by default."""
    return absolute + relative * max(norm_a, norm_b)


def g2_compare(s3_a, s3_b, t, n_a, n_b, absolute, relative):
    """Shape-operator difference of two faces at a seam point, in a common frame.

    *n_b* must already be aligned with *n_a* (orientation decided) and *s3_b*
    taken against that aligned normal. Returns None if the frame degenerates.
    """
    frame_a, frame_b = tangent_frame(t, n_a), tangent_frame(t, n_b)
    if frame_a is None or frame_b is None:
        return None
    sa = restrict(s3_a, *frame_a)
    sb = restrict(s3_b, *frame_b)
    diff = tuple(tuple(sa[i][j] - sb[i][j] for j in range(2)) for i in range(2))
    values, vectors = sym2_eigen(diff)
    na, nb = spectral_norm2(sa), spectral_norm2(sb)
    allowed = g2_allowed(na, nb, absolute, relative)
    e1, e2 = frame_a
    v = vectors[0]
    direction = tuple(v[0] * e1[k] + v[1] * e2[k] for k in range(3))
    biggest = max(na, nb)
    return {
        "difference_per_mm": abs(values[0]),
        "relative": abs(values[0]) / biggest if biggest > 1e-12 else None,
        "allowed_per_mm": allowed,
        "ratio": abs(values[0]) / allowed,
        "norm_a_per_mm": na,
        "norm_b_per_mm": nb,
        "direction": direction,
    }


def orientation_consistent(sign_a: int, sign_b: int) -> bool:
    """Consistent when the two faces traverse the seam in opposite directions.

    ``sign_x`` is +1 when the inward co-normal of face x equals n_x cross t for
    one shared seam tangent t (so its boundary runs along +t), else -1.
    """
    return sign_a != sign_b


# ------------------------------------------------------------- pure statistics


def percentile(sorted_values, q: float) -> float:
    """Linear-interpolated percentile (q in 0..100) of an ascending list."""
    if not sorted_values:
        raise ValueError("percentile of no values")
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (len(sorted_values) - 1) * q / 100.0
    low = int(math.floor(rank))
    high = min(low + 1, len(sorted_values) - 1)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (rank - low)


def summary(values) -> dict:
    """count, min, max, mean, RMS and p50/p95/p99 of a list of numbers."""
    ordered = sorted(values)
    if not ordered:
        return {"count": 0}
    n = len(ordered)
    return {
        "count": n,
        "min": ordered[0],
        "max": ordered[-1],
        "mean": sum(ordered) / n,
        "rms": math.sqrt(sum(v * v for v in ordered) / n),
        "p50": percentile(ordered, 50),
        "p95": percentile(ordered, 95),
        "p99": percentile(ordered, 99),
    }


def verdict(values, threshold: float, unresolved: int) -> str:
    """fail if any value exceeds the threshold; inconclusive if anything is unresolved."""
    if any(v > threshold for v in values):
        return "fail"
    if unresolved or not values:
        return "inconclusive"
    return "pass"


def bands(values, top: float, count: int = COLOUR_BANDS) -> list:
    """Equal-width colour bands from 0 to *top* (the last one open-ended)."""
    top = top if top > 0 else 1.0
    width = top / count
    edges = [width * i for i in range(count)] + [math.inf]
    rows = []
    for i in range(count):
        low, high = edges[i], edges[i + 1]
        inside = sum(1 for v in values if low <= v < high or (i == count - 1 and v >= low))
        rows.append({"from_mm": round(low, 9), "to_mm": None if high == math.inf else round(high, 9),
                     "count": inside})
    return rows


def refine_fractions(fractions, values, threshold: float) -> list:
    """Midpoints of intervals whose value changes by more than REFINE_FRACTION of the threshold."""
    out = []
    for (f0, v0), (f1, v1) in zip(zip(fractions, values), zip(fractions[1:], values[1:])):
        if v0 is None or v1 is None:
            continue
        if abs(v1 - v0) > REFINE_FRACTION * threshold:
            out.append(0.5 * (f0 + f1))
    return out


def stations(count: int) -> list:
    """*count* evenly spaced arc-length fractions, endpoints included."""
    return [i / (count - 1) for i in range(count)]


def point_triangle_nearest(point, a, b, c):
    """(distance, nearest point) from *point* to the closest of the triangles (a[i], b[i], c[i]).

    a, b, c are (N, 3) arrays; Ericson's closest-point regions, vectorised over the triangles.
    """
    import numpy as np  # noqa: PLC0415

    p = np.asarray(point, dtype=float)
    ab, ac = b - a, c - a
    ap, bp, cp = p - a, p - b, p - c
    d1, d2 = (ab * ap).sum(1), (ac * ap).sum(1)
    d3, d4 = (ab * bp).sum(1), (ac * bp).sum(1)
    d5, d6 = (ab * cp).sum(1), (ac * cp).sum(1)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2

    def ratio(num, den):
        return num / np.where(den == 0.0, 1.0, den)

    total = va + vb + vc
    v, w = ratio(vb, total), ratio(vc, total)
    q = a + ab * v[:, None] + ac * w[:, None]
    regions = (  # lowest priority first; later regions overwrite earlier ones
        ((va <= 0) & (d4 - d3 >= 0) & (d5 - d6 >= 0),
         b + (c - b) * ratio(d4 - d3, (d4 - d3) + (d5 - d6))[:, None]),
        ((vb <= 0) & (d2 >= 0) & (d6 <= 0), a + ac * ratio(d2, d2 - d6)[:, None]),
        ((d6 >= 0) & (d5 <= d6), c),
        ((vc <= 0) & (d1 >= 0) & (d3 <= 0), a + ab * ratio(d1, d1 - d3)[:, None]),
        ((d3 >= 0) & (d4 <= d3), b),
        ((d1 <= 0) & (d2 <= 0), a),
    )
    for mask, value in regions:
        q = np.where(mask[:, None], value, q)
    dist = np.sqrt(((q - p) ** 2).sum(1))
    i = int(dist.argmin())
    return float(dist[i]), tuple(float(x) for x in q[i])


def _r(value, places=9):
    return None if value is None else round(float(value), places)


def _rv(vector, places=6):
    return None if vector is None else [round(float(c), places) for c in vector]


# ------------------------------------------------------------- kernel helpers


def _t(v):
    return (float(v.x), float(v.y), float(v.z))


def _scalar(value, default, name, op):
    if value is None:
        return default
    try:
        return to_scalar(value, bare_ok=True)
    except UnitError as exc:
        raise GeometryError(f"{op}: {name}: {exc}") from exc


def _length(value, default, name, op):
    if value is None:
        return default
    try:
        return to_mm(value)
    except UnitError as exc:
        raise GeometryError(f"{op}: {name}: {exc}") from exc


def _angle(value, default, name, op):
    if value is None:
        return default
    try:
        return to_deg(value)
    except UnitError as exc:
        raise GeometryError(f"{op}: {name}: {exc}") from exc


def _element(ctx: HandlerContext, ref, kind: str):
    """(object, element, label) for "Obj.FaceN" or {"object": ..., "face"/"edge": N}."""
    op = ctx.command.command_id
    if isinstance(ref, dict):
        name, index = ref.get("object"), ref.get(kind.lower())
        sub_name = f"{kind}{int(index)}" if index is not None else ""
    else:
        name, _, sub_name = str(ref).partition(".")
    obj = _object(ctx, str(name))
    if not sub_name.startswith(kind):
        raise GeometryError(f"{op}: {ref!r} is not a {kind.lower()} reference (Object.{kind}N)")
    try:
        element = obj.Shape.getElement(sub_name)
    except Exception as exc:  # noqa: BLE001 - OCCT raises plain exceptions for a bad index
        raise GeometryError(f"{op}: {obj.Name}.{sub_name} does not exist") from exc
    return obj, element, f"{obj.Name}.{sub_name}"


def _derivatives(face, u, v):
    s = face.Surface
    return [_t(s.getDN(u, v, a, b)) for a, b in ((1, 0), (0, 1), (2, 0), (1, 1), (0, 2))]


def _face_state(face, point):
    """Oriented normal and shape operator of *face* at the surface point nearest *point*."""
    u, v = face.Surface.parameter(point)
    try:
        n = unit(_t(face.normalAt(u, v)))
        su, sv, suu, suv, svv = _derivatives(face, u, v)
    except Exception:  # noqa: BLE001 - singular parameter (a pole): no derivatives
        return None
    if n is None:
        return None
    s3 = shape_operator(su, sv, suu, suv, svv, n)
    if s3 is None:
        return None
    return {"n": n, "s3": s3, "uv": (u, v)}


def _inward_sign(face, point, tangent, normal, step):
    """+1 if n x t points into *face* at *point*, else -1 (the side with the smaller distance)."""
    import Part  # noqa: PLC0415
    import FoamApp  # noqa: PLC0415

    c = unit(cross(normal, tangent))
    if c is None:
        return None
    d = []
    for s in (1.0, -1.0):
        q = tuple(point[k] + s * step * c[k] for k in range(3))
        d.append(face.distToShape(Part.Vertex(FoamApp.Vector(*q)))[0])
    if abs(d[0] - d[1]) < 0.1 * step:
        return None
    return 1 if d[0] < d[1] else -1


class _Seam:
    """One boundary span of face A and the boundary of face B it meets."""

    def __init__(self, edge, face_a, face_b, boundary_b, search, thresholds):
        self.edge, self.face_a, self.face_b = edge, face_a, face_b
        self.boundary_b, self.search = boundary_b, search
        self.g0_tol, self.g1_tol, self.g2_abs, self.g2_rel = thresholds
        self.length = edge.Length
        self.sign = None  # +1 consistent orientation, -1 reversed, None unknown

    def point(self, fraction):
        p = self.edge.getParameterByLength(min(max(fraction, 0.0), 1.0) * self.length)
        return _t(self.edge.valueAt(p)), _t(self.edge.tangentAt(p))

    def orient(self):
        """Decide the pair orientation once per span, at its middle station."""
        import FoamApp  # noqa: PLC0415
        import Part  # noqa: PLC0415

        pa, t = self.point(0.5)
        _, pairs, _ = self.boundary_b.distToShape(Part.Vertex(FoamApp.Vector(*pa)))[:3]
        pb = _t(pairs[0][0])  # (point on B, the probe itself)
        a, b = _face_state(self.face_a, FoamApp.Vector(*pa)), _face_state(self.face_b, FoamApp.Vector(*pb))
        if a is None or b is None:
            return None
        step = max(1e-4, 1e-3 * self.length)
        sa = _inward_sign(self.face_a, pa, t, a["n"], step)
        sb = _inward_sign(self.face_b, pb, t, b["n"], step)
        if sa is None or sb is None:
            return None
        self.sign = 1 if orientation_consistent(sa, sb) else -1
        self.co_a = sa
        self.co_b = sb
        return self.sign

    def measure(self, fraction):
        """Everything known at one station."""
        import FoamApp  # noqa: PLC0415
        import Part  # noqa: PLC0415

        pa, t = self.point(fraction)
        row = {"fraction": fraction, "point": pa}
        dist, pairs = self.boundary_b.distToShape(Part.Vertex(FoamApp.Vector(*pa)))[:2]
        row["g0"] = dist
        row["point_b"] = _t(pairs[0][0])  # (point on B, the probe itself)
        if dist > self.search:
            row["status"] = "uncovered"
            return row
        a = _face_state(self.face_a, FoamApp.Vector(*pa))
        b = _face_state(self.face_b, FoamApp.Vector(*row["point_b"]))
        return self._compare(row, a, b, t)

    def _compare(self, row, a, b, t):
        """G1 and G2 at one station from the two faces' states (shared with the CR-09 sewn-edge seam)."""
        if a is None or b is None or self.sign is None:
            row["status"] = "singular" if self.sign is not None else "orientation_unknown"
            return row
        nb = scale(b["n"], self.sign)
        s3b = tuple(tuple(self.sign * x for x in r) for r in b["s3"])
        normal_angle = angle_deg(a["n"], nb)
        # Inward co-normals of a smooth seam point opposite ways; this catches a fold.
        ca = scale(unit(cross(a["n"], t)) or (0.0, 0.0, 0.0), self.co_a)
        cb = scale(unit(cross(b["n"], t)) or (0.0, 0.0, 0.0), self.co_b)
        co_angle = angle_deg(ca, scale(cb, -1.0)) if norm(ca) and norm(cb) else normal_angle
        row["g1"] = max(normal_angle, co_angle)
        row["normal_a"], row["normal_b"] = a["n"], nb
        g2 = g2_compare(a["s3"], s3b, t, a["n"], nb, self.g2_abs, self.g2_rel)
        if g2 is None:
            row["status"] = "singular"
            return row
        row["g2"] = g2
        row["status"] = "ok"
        return row


def _interior_near(edge, boundary, search) -> int:
    """How many of three interior points of *edge* lie within *search* of *boundary*.

    0 when every such point is near only a corner of *boundary* (BUG-185): an
    edge passing within the search radius of the partner's corner (a sharply
    curved edge leaving that corner) does not run along the partner, so it is
    no seam span. A probe whose nearest boundary point is a vertex runs along
    the boundary only if a neighbour a step away finds an edge interior (a
    seam over a partner split exactly at the probe)."""
    import Part  # noqa: PLC0415

    corners = [v.Point for v in boundary.Vertexes]

    def probe(f):
        p = edge.valueAt(edge.getParameterByLength(min(max(f, 0.0), 1.0) * edge.Length))
        dist, pairs = boundary.distToShape(Part.Vertex(p))[:2]
        foot = pairs[0][0]  # (point on boundary, point on the probe vertex)
        return dist <= search, all(foot.distanceToPoint(c) > CORNER_MM for c in corners)

    near = along = 0
    for f in (0.25, 0.5, 0.75):
        hit, interior = probe(f)
        if not hit:
            continue
        near += 1
        along += interior or any(h and i for h, i in (probe(f - CORNER_NUDGE), probe(f + CORNER_NUDGE)))
    return near if along else 0


#: D5 (R2-B17): stations listed with their values for the seam graphic.
MAX_STATION_DETAIL = 400
#: D5 (R2-B17): rigid best fit of the target to the reference (ICP rounds, convergence in mm of RMS).
BEST_FIT_ROUNDS = 25
BEST_FIT_CONVERGED_MM = 1e-9


def best_fit(rows, redistance):
    """Rigid transform that best aligns the sampled target points to the reference, as a report only.

    *rows* are ``[(distance, point, nearest)]`` of the target samples; *redistance(points)* returns the same
    list for moved points. Iterated closest-point with a Kabsch step; the geometry is not changed.
    """
    import numpy as np  # noqa: PLC0415

    moved = np.array([r[1] for r in rows], dtype=float)
    total_r, total_t = np.eye(3), np.zeros(3)
    rms_before = float(np.sqrt(np.mean([r[0] ** 2 for r in rows])))
    rms, rounds = rms_before, 0
    for rounds in range(1, BEST_FIT_ROUNDS + 1):
        nearest = np.array([r[2] for r in rows], dtype=float)
        cp, cq = moved.mean(axis=0), nearest.mean(axis=0)
        u, _s, vt = np.linalg.svd((moved - cp).T @ (nearest - cq))
        d = 1.0 if np.linalg.det(vt.T @ u.T) >= 0 else -1.0
        rot = vt.T @ np.diag([1.0, 1.0, d]) @ u.T
        shift = cq - rot @ cp
        moved = moved @ rot.T + shift
        total_r, total_t = rot @ total_r, rot @ total_t + shift
        rows = redistance([tuple(float(c) for c in p) for p in moved])
        new = float(np.sqrt(np.mean([r[0] ** 2 for r in rows])))
        done = rms - new < BEST_FIT_CONVERGED_MM
        rms = min(rms, new)
        if done:
            break
    angle = math.degrees(math.acos(max(-1.0, min(1.0, (np.trace(total_r) - 1.0) / 2.0))))
    axis = [total_r[2, 1] - total_r[1, 2], total_r[0, 2] - total_r[2, 0], total_r[1, 0] - total_r[0, 1]]
    norm = math.sqrt(sum(a * a for a in axis))
    return {"rounds": rounds, "rms_before_mm": _r(rms_before), "rms_after_mm": _r(rms),
            "max_after_mm": _r(max(r[0] for r in rows)),
            "translation_mm": [_r(float(c)) for c in total_t],
            "rotation_deg": _r(angle), "rotation_axis": [_r(a / norm) for a in axis] if norm > 1e-12 else None,
            "applied": False,
            "note": "a report only: neither surface is moved; the deviations above are before the fit"}


def _metric(row, key):
    if row.get("status") != "ok" and key != "g0":
        return None
    if key == "g0":
        return row["g0"] if row.get("status") != "uncovered" else None
    if key == "g1":
        return row["g1"]
    return row["g2"]["ratio"]


def _sample_span(seam, base, levels):
    """Stations at base density, doubled density, then adaptive bisection."""
    rows = {f: seam.measure(f) for f in stations(base)}
    base_rows = dict(rows)
    for f in stations(2 * base - 1):
        if f not in rows:
            rows[f] = seam.measure(f)
    thresholds = {"g0": seam.g0_tol, "g1": seam.g1_tol, "g2": 1.0}
    unresolved = []
    for level in range(levels + 1):
        fractions = sorted(rows)
        new = {}
        for key, tol in thresholds.items():
            values = [_metric(rows[f], key) for f in fractions]
            for mid in refine_fractions(fractions, values, tol):
                if mid not in rows:
                    new.setdefault(mid, set()).add(key)
        if not new:
            break
        if level == levels:
            # An unresolved interval whose ends already fail is a located failure, not a doubt.
            for mid, keys in sorted(new.items()):
                i = bisect.bisect(fractions, mid)
                for key in sorted(keys):
                    ends = [_metric(rows[f], key) for f in fractions[i - 1:i + 1]]
                    if not all(v is not None and v > thresholds[key] for v in ends):
                        unresolved.append((mid, key))
            break
        for f in new:
            rows[f] = seam.measure(f)
    return base_rows, rows, unresolved


def _criterion(rows, key, tol, blockers, worst):
    values = []
    for row in rows:
        value = _metric(row, key)
        if value is not None:
            values.append((value, row))
    status = verdict([v for v, _ in values], tol, blockers)
    ranked = sorted(values, key=lambda item: -item[0])[:worst]
    return status, values, ranked


def continuity(face_a, face_b, edges_a, boundary_b, edges_b, boundary_a, *,
               thresholds, search, base, levels, worst, seam_factory=None) -> dict:
    """The CAD.SURFACE.CONTINUITY report for two faces (kernel half).

    *seam_factory* (CR-09) replaces ``_Seam`` for the station measurement: the quality report
    measures a sewn edge through each face's own p-curve, so its positional gap is real."""
    import Part  # noqa: PLC0415

    g0_tol, g1_tol, g2_abs, g2_rel = thresholds
    spans = []
    all_rows, all_base = [], []
    unresolved_total = []
    partial = []
    for index, edge in enumerate(edges_a):
        if getattr(edge, "Degenerated", False) or edge.Length < 1e-9:
            continue
        near = _interior_near(edge, boundary_b, search)
        if near == 0:
            continue
        if near < 3:
            partial.append(index)
        seam = (seam_factory or _Seam)(edge, face_a, face_b, boundary_b, search, thresholds)
        seam.orient()
        base_rows, rows, unresolved = _sample_span(seam, base, levels)
        ordered = [rows[f] for f in sorted(rows)]
        for row in ordered:
            row["span"] = len(spans)
        all_rows += ordered
        all_base += [base_rows[f] for f in sorted(base_rows)]
        unresolved_total += [{"span": len(spans), "fraction": _r(f, 9), "metric": key,
                              "point": _rv(seam.point(f)[0])} for f, key in unresolved]
        fractions = sorted(rows)
        gaps = [(b - a) * seam.length for a, b in zip(fractions, fractions[1:])]
        spans.append({
            "length_mm": _r(seam.length),
            "orientation": {1: "consistent", -1: "reversed", None: "undetermined"}[seam.sign],
            "stations": len(rows),
            "spacing_mm": {"min": _r(min(gaps)), "max": _r(max(gaps))},
        })

    # Reverse coverage: stations on B's corresponding boundary that find A.
    reverse_total = reverse_hit = 0
    for edge in edges_b:
        if getattr(edge, "Degenerated", False) or edge.Length < 1e-9:
            continue
        if _interior_near(edge, boundary_a, search) == 0:
            continue
        for f in stations(base):
            p = edge.valueAt(edge.getParameterByLength(f * edge.Length))
            reverse_total += 1
            reverse_hit += boundary_a.distToShape(Part.Vertex(p))[0] <= search

    counts = {}
    for row in all_rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    forward = counts.get("ok", 0) + counts.get("singular", 0) + counts.get("orientation_unknown", 0)
    coverage_a = forward / len(all_rows) if all_rows else 0.0
    coverage_b = reverse_hit / reverse_total if reverse_total else 0.0
    reasons = []
    if not spans:
        reasons.append(f"no boundary of the first face lies within {search} mm of the second face's boundary")
    if coverage_a < 1.0 and spans:
        reasons.append(f"{counts.get('uncovered', 0)} station(s) of the first face find no corresponding "
                       f"boundary within {search} mm")
    if reverse_total and coverage_b < 1.0:
        reasons.append(f"{reverse_total - reverse_hit} station(s) of the second face's boundary find no "
                       f"corresponding boundary within {search} mm")
    if counts.get("singular"):
        reasons.append(f"{counts['singular']} singular station(s): degenerate derivatives or tangent frame")
    if counts.get("orientation_unknown"):
        reasons.append("the pair orientation could not be decided from the boundary co-normals")
    if unresolved_total:
        metrics = ", ".join(sorted({item["metric"].upper() for item in unresolved_total}))
        reasons.append(f"{len(unresolved_total)} interval(s) still varying after {levels} refinement level(s) "
                       f"({metrics})")
    coverage_blockers = (not spans) + (coverage_a < 1.0) + (reverse_total and coverage_b < 1.0)
    differential_blockers = counts.get("singular", 0) + counts.get("orientation_unknown", 0)
    blockers = int(coverage_blockers) + differential_blockers

    def varying(key):
        return sum(1 for item in unresolved_total if item["metric"] == key)

    def located(ranked, key):
        out = []
        for value, row in ranked:
            item = {"value": _r(value), "span": row["span"], "fraction": _r(row["fraction"]),
                    "point": _rv(row["point"]), "point_b": _rv(row.get("point_b"))}
            if key == "g2":
                g2 = row["g2"]
                item.update({"difference_per_mm": _r(g2["difference_per_mm"], 12),
                             "relative": _r(g2["relative"], 9),
                             "allowed_per_mm": _r(g2["allowed_per_mm"], 12),
                             "direction": _rv(g2["direction"])})
                item["value"] = _r(g2["difference_per_mm"], 12)
            out.append(item)
        return out

    g0_status, g0_values, g0_rank = _criterion(all_rows, "g0", g0_tol, int(coverage_blockers), worst)
    g1_status, g1_values, g1_rank = _criterion(all_rows, "g1", g1_tol, blockers + varying("g1"), worst)
    g2_status, g2_values, g2_rank = _criterion(all_rows, "g2", 1.0, blockers + varying("g2"), worst)
    g2_reason = None
    if g2_status == "pass" and (g0_status != "pass" or g1_status != "pass"):
        g2_status, g2_reason = ("fail" if "fail" in (g0_status, g1_status) else "inconclusive",
                                "G2 requires G0 and G1 to pass")
    elif g2_status != "fail" and "fail" in (g0_status, g1_status):
        g2_status, g2_reason = "fail", "G2 requires G0 and G1 to pass"

    def maximum(values, key):
        if not values:
            return None
        if key == "g2":
            return _r(max(row["g2"]["difference_per_mm"] for _, row in values), 12)
        return _r(max(v for v, _ in values))

    def base_max(key):
        vals = [_metric(r, key) for r in all_base]
        vals = [v for v in vals if v is not None]
        return _r(max(vals)) if vals else None

    def doubled_max(key):
        vals = [_metric(r, key) for r in all_rows]
        vals = [v for v in vals if v is not None]
        return _r(max(vals)) if vals else None

    g2_details = [row["g2"] for _, row in g2_values]
    classes = [("G0", g0_status), ("G1", g1_status), ("G2", g2_status)]
    achieved = "none"
    for name, status in classes:
        if status == "pass":
            achieved = name
        else:
            if status == "inconclusive" and achieved == "none":
                achieved = "inconclusive"
            break
    return {
        "units": {"length": "mm", "angle": "deg", "curvature": "1/mm"},
        "frame": "document global coordinates; G2 frame per station is (seam tangent, normal x tangent)",
        "thresholds": {"g0_mm": g0_tol, "g1_deg": g1_tol,
                       "g2_absolute_per_mm": g2_abs, "g2_relative": g2_rel,
                       "search_mm": search},
        "achieved": achieved,
        "g0": {"status": g0_status, "max_gap_mm": maximum(g0_values, "g0"), "worst": located(g0_rank, "g0")},
        "g1": {"status": g1_status, "max_angle_deg": maximum(g1_values, "g1"), "worst": located(g1_rank, "g1")},
        "g2": {"status": g2_status, "reason": g2_reason,
               "max_difference_per_mm": maximum(g2_values, "g2"),
               "max_relative": _r(max((d["relative"] for d in g2_details if d["relative"] is not None),
                                      default=None)),
               "max_ratio_to_allowed": _r(max((d["ratio"] for d in g2_details), default=None)),
               "norm": "spectral norm of the 2x2 shape-operator difference",
               "worst": located(g2_rank, "g2")},
        "orientation": sorted({s["orientation"] for s in spans}),
        "spans": spans,
        "partial_spans": partial,
        "coverage": {
            "stations": len(all_rows),
            "base_stations_per_span": base,
            "station_status": counts,
            "first_to_second": _r(coverage_a, 6),
            "second_to_first": _r(coverage_b, 6) if reverse_total else None,
            "unresolved_intervals": unresolved_total,
            "singular_points": [_rv(r["point"]) for r in all_rows if r["status"] == "singular"][:worst],
        },
        "stability": {
            "base_max": {"g0_mm": base_max("g0"), "g1_deg": base_max("g1"), "g2_ratio": base_max("g2")},
            "refined_max": {"g0_mm": doubled_max("g0"), "g1_deg": doubled_max("g1"),
                            "g2_ratio": doubled_max("g2")},
        },
        "inconclusive_reasons": reasons,
        "station_detail": [{"point": _rv(r["point"]), "span": r["span"], "fraction": _r(r["fraction"], 6),
                            "g0_mm": _metric(r, "g0"), "g1_deg": _metric(r, "g1"),
                            "g2_ratio": _metric(r, "g2")} for r in all_rows[:MAX_STATION_DETAIL]],
        "evidence": "sampled stations; not a formal global continuity proof",
    }


def surface_continuity(ctx: HandlerContext) -> None:
    """CAD.SURFACE.CONTINUITY (SM-30): G0/G1/G2 report for two faces or one shared edge."""
    import Part  # noqa: PLC0415

    op = ctx.command.command_id
    params = ctx.command.params
    thresholds = (
        _length(params.get("g0_tolerance"), DEFAULT_G0_MM, "g0_tolerance", op),
        _angle(params.get("g1_tolerance"), DEFAULT_G1_DEG, "g1_tolerance", op),
        _scalar(params.get("g2_absolute_per_mm"), DEFAULT_G2_ABSOLUTE, "g2_absolute_per_mm", op),
        _scalar(params.get("g2_relative"), DEFAULT_G2_RELATIVE, "g2_relative", op),
    )
    if min(thresholds) < 0 or thresholds[0] <= 0 or thresholds[1] <= 0:
        raise GeometryError(f"{op}: tolerances must be positive")
    search = _length(params.get("search_tolerance"), DEFAULT_SEARCH_MM, "search_tolerance", op)
    base = int(_scalar(params.get("stations"), MIN_STATIONS, "stations", op))
    if base < MIN_STATIONS:
        raise GeometryError(f"{op}: stations must be at least {MIN_STATIONS} per span (section 12.1)")
    levels = int(_scalar(params.get("refine_levels"), DEFAULT_REFINE_LEVELS, "refine_levels", op))
    worst = int(_scalar(params.get("worst"), DEFAULT_WORST, "worst", op))

    if params.get("edge") is not None:
        obj, edge, label = _element(ctx, params["edge"], "Edge")
        faces = obj.Shape.ancestorsOfType(edge, Part.Face)
        if len(faces) != 2:
            raise GeometryError(f"{op}: {label} borders {len(faces)} face(s); a seam edge borders exactly two")
        face_a, face_b = faces
        labels = [label + " (face 1)", label + " (face 2)"]
        edges_a, edges_b = [edge], [edge]
        boundary_a = boundary_b = edge
    else:
        if params.get("first") is None or params.get("second") is None:
            raise GeometryError(f"{op} needs either edge, or first and second face references")
        _, face_a, label_a = _element(ctx, params["first"], "Face")
        _, face_b, label_b = _element(ctx, params["second"], "Face")
        if face_a.isSame(face_b):
            raise GeometryError(f"{op}: first and second are the same face")
        labels = [label_a, label_b]
        edges_a, edges_b = face_a.Edges, face_b.Edges
        boundary_a, boundary_b = Part.Compound(edges_a), Part.Compound(edges_b)
    report = continuity(face_a, face_b, edges_a, boundary_b, edges_b, boundary_a,
                        thresholds=thresholds, search=search, base=base, levels=levels, worst=worst)
    report["faces"] = labels
    if params.get("edge") is not None:
        report["edge"] = labels[0].split(" ")[0]
    ctx.artifacts.append(OperationArtifact(kind="surface_continuity_report", payload=report))


# ------------------------------------------------------------------ deviation


def _distances(points, skin):
    """[(distance, point, nearest)] from each point to *skin*."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    out = []
    for p in points:
        dist, pairs = skin.distToShape(Part.Vertex(FoamApp.Vector(*p)))[:2]
        out.append((dist, p, _t(pairs[0][0])))
    return out


def _distances_near(points, shape):
    """As `_distances` to the faces of *shape*, each point measured only against the faces that can hold its
    nearest point (BUG-2403/2423: a whole 2300-face skin costs about 90 ms per point).

    Exact: the distance to the nearest vertex bounds the answer from above, and a face whose bounds lie
    further away than that bound cannot hold the nearest point.
    """
    import FoamApp  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    import Part  # noqa: PLC0415

    faces = shape.Faces
    if not shape.Vertexes:  # no vertex to bound the distance with
        return _distances(points, Part.Compound(faces))
    lo = np.array([(f.BoundBox.XMin, f.BoundBox.YMin, f.BoundBox.ZMin) for f in faces])
    hi = np.array([(f.BoundBox.XMax, f.BoundBox.YMax, f.BoundBox.ZMax) for f in faces])
    corners = np.array([_t(v.Point) for v in shape.Vertexes])
    margin = 1e-6 * float(np.linalg.norm(hi.max(axis=0) - lo.min(axis=0))) + 1e-6
    # BUG-2558: branch and bound over the near faces, nearest box first (fewer edges first among equal boxes);
    # a face whose box is no nearer than the best distance found cannot hold a nearer point, so it is skipped
    edge_count = np.array([len(f.Edges) for f in faces])
    out = []
    for p in points:
        q = np.array(p)
        bound = float(np.sqrt(((corners - q) ** 2).sum(axis=1).min())) + margin
        gap = np.sqrt((np.maximum(0.0, np.maximum(lo - q, q - hi)) ** 2).sum(axis=1))
        near = np.nonzero(gap <= bound)[0]
        vertex = Part.Vertex(FoamApp.Vector(*p))
        best = None
        for i in sorted(near, key=lambda i: (gap[i], edge_count[i])):
            if best is not None and gap[i] >= best[0]:
                break
            dist, pairs = faces[i].distToShape(vertex)[:2]
            if best is None or dist < best[0]:
                best = (dist, _t(pairs[0][0]))
        out.append((best[0], p, best[1]))
    return out


def _triangles(mesh):
    """(N, 3, 3) array of the mesh facet corners."""
    import numpy as np  # noqa: PLC0415

    vertices, facets = mesh.Topology
    return np.array([tuple(v) for v in vertices], dtype=float)[np.array(facets, dtype=int)]


def _mesh_distances(points, mesh):
    """[(distance, point, nearest)] from each point to the mesh facets (exact point-to-triangle)."""
    tri = _triangles(mesh)
    a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]
    out = []
    for p in points:
        dist, nearest = point_triangle_nearest(p, a, b, c)
        out.append((dist, p, nearest))
    return out


def _surface_samples(shape, samples, faces=None):
    """(points, [(1-based face index, count)], cells attempted) on a samples x samples grid per face.

    *faces* limits the sampling to those 0-based face indices (default: every face).
    """
    from ..prep.surface_quality import _grid  # noqa: PLC0415

    all_faces = shape.Faces
    chosen = range(len(all_faces)) if faces is None else faces
    points, per_face = [], []
    for index in chosen:
        mine = [_t(p) for _, _, p in _grid(all_faces[index], samples)]
        per_face.append((index + 1, len(mine)))
        points += mine
    return points, per_face, samples * samples * len(chosen)


def _sampling_plan(shape, samples, faces, max_points):
    """(face indices or None, samples per side, cap note or None) for one side of a deviation (BUG-2403).

    Over *max_points* grid cells the side is sampled sparser (down to 2 x 2 per face), then on every
    k-th face, so no body size makes the reading unbounded; the note states the coverage kept.
    """
    chosen = list(range(len(shape.Faces))) if faces is None else sorted(faces)
    if max_points is None or len(chosen) * samples * samples <= max_points:
        return (None if faces is None else chosen), samples, None
    side = max(2, min(samples, int(math.sqrt(max_points / max(1, len(chosen))))))
    stride = max(1, -(-len(chosen) * side * side // max_points))
    kept = chosen[::stride]
    return kept, side, {"faces_selected": len(chosen), "faces_sampled": len(kept),
                        "samples_per_side": side, "face_stride": stride}


def _direction(rows, worst, tolerance):
    values = [d for d, _, _ in rows]
    stats = summary(values)
    out = {k: (_r(v) if k != "count" else v) for k, v in stats.items()}
    ranked = sorted(rows, key=lambda r: -r[0])[:worst]
    out["worst"] = [{"distance_mm": _r(d), "point": _rv(p), "nearest": _rv(q)} for d, p, q in ranked]
    if tolerance is not None:
        out["exceeding"] = sum(1 for v in values if v > tolerance)
    return out


def deviation(target_shape, reference, *, samples, worst, tolerance, fit=False, max_points=None,
              target_faces=None, reference_faces=None) -> dict:
    """The CAD.SURFACE.DEVIATION report (kernel half).

    *reference* is ("points", [xyz...]), ("shape", shape) or ("mesh", mesh).

    BUG-2403 (all optional, default: every face, no cap): *target_faces* / *reference_faces* sample only
    those 0-based face indices (distances still go to the whole other skin); *max_points* caps the grid
    cells sampled per side, and a capped reading says so in ``coverage``.
    """
    import Part  # noqa: PLC0415

    if not target_shape.Faces:
        raise ValueError("the target has no faces to sample")
    kind, data = reference
    target_skin = Part.Compound(target_shape.Faces)
    chosen, side, target_cap = _sampling_plan(target_shape, samples, target_faces, max_points)
    target_points, per_face, attempted = _surface_samples(target_shape, side, chosen)
    if not target_points and target_faces is None:  # a face selection may sample nothing (BUG-2423)
        raise ValueError("no surface points could be sampled on the target")
    directions = {}
    coverage = {
        "target_faces": len(target_shape.Faces),
        "target_faces_sampled": sum(1 for _i, c in per_face if c),
        "target_unsampled_faces": [f"Face{i}" for i, c in per_face if not c],
        "target_samples": len(target_points),
        "target_grid_cells": attempted,
        "samples_per_side": samples,
    }
    if target_faces is not None:
        coverage["target_faces_selected"] = len(target_faces)
    caps = {"target": target_cap} if target_cap else {}
    forward = backward = None
    if kind == "points":
        backward = _distances(data, target_skin)
        evidence = "point_to_surface_only"
        coverage["reference_points"] = len(data)
    else:
        if kind == "mesh":
            mesh = data
            ref_points = [_t(p) for p in mesh.Topology[0]]
            ref_points += [tuple(float(x) for x in row) for row in _triangles(mesh).mean(axis=1)]
            coverage["reference_sampling"] = "mesh vertices and facet centroids"
            coverage["reference_points_available"] = len(ref_points)
            stride = -(-len(ref_points) // MAX_MESH_REFERENCE_POINTS)
            ref_points = ref_points[::stride]
            coverage["reference_stride"] = stride
        else:
            skin = Part.Compound(data.Faces) if data.Faces else data
            ref_points, ref_faces, ref_attempted = [], [], 0
            if data.Faces:
                chosen, side, reference_cap = _sampling_plan(data, samples, reference_faces, max_points)
                ref_points, ref_faces, ref_attempted = _surface_samples(data, side, chosen)
                if reference_cap:
                    caps["reference"] = reference_cap
                if reference_faces is not None:
                    coverage["reference_faces_selected"] = len(reference_faces)
            coverage["reference_grid_cells"] = ref_attempted
            coverage["reference_unsampled_faces"] = [f"Face{i}" for i, c in ref_faces if not c]
        coverage["reference_samples"] = len(ref_points)
        # with a cap (the preview path) each point is measured against the faces near it: same minimum
        near = max_points is not None
        if target_points:
            forward = _mesh_distances(target_points, data) if kind == "mesh" else                 _distances_near(target_points, data) if near and data.Faces else _distances(target_points, skin)
        backward = (_distances_near(ref_points, target_shape) if near else _distances(ref_points, target_skin))             if ref_points else None
        evidence = ("bidirectional" if forward is not None else "reference_to_target_only") if backward \
            else "target_to_reference_only"
    if max_points is not None:
        coverage["max_points"] = max_points
        coverage["capped"] = bool(caps)
        if caps:
            coverage["cap"] = caps
    if forward is not None:
        directions["target_to_reference"] = _direction(forward, worst, tolerance)
    if backward:
        directions["reference_to_target"] = _direction(backward, worst, tolerance)
    per_target_face = []
    if forward is not None:
        start = 0
        for index, count in per_face:
            mine = [d for d, _, _ in forward[start:start + count]]
            start += count
            per_target_face.append({"face": f"Face{index}", "samples": count,
                                    "max_mm": _r(max(mine)) if mine else None,
                                    "mean_mm": _r(sum(mine) / len(mine)) if mine else None})
    if not directions:  # only with a face selection: no point sampled on the selected faces (BUG-2423)
        return {"units": {"length": "mm"}, "frame": "document global coordinates", "reference_kind": kind,
                "evidence": "not_measured", "signed": False, "directions": {}, "max_mm": None,
                "coverage": coverage, "target_faces": []}
    overall = max(d["max"] for d in directions.values())
    top = 2.0 * tolerance if tolerance else overall
    report = {
        "units": {"length": "mm"},
        "frame": "document global coordinates",
        "reference_kind": kind,
        "evidence": evidence,
        "signed": False,
        "directions": directions,
        "max_mm": overall,
        "coverage": coverage,
        "target_faces": per_target_face,
    }
    if evidence == "bidirectional":
        report["symmetric_max_mm"] = overall
    if tolerance is not None:
        report["tolerance_mm"] = tolerance
        report["status"] = "pass" if overall <= tolerance else "fail"
    colour = {}
    if forward is not None:
        colour["target_to_reference"] = bands([d for d, _, _ in forward], top)
    if backward:
        colour["reference_to_target"] = bands([d for d, _, _ in backward], top)
    report["colour_map"] = {"scale_top_mm": _r(top), "bands": colour}
    if forward is not None:  # A4-07: [face (1-based, of the target), x, y, z, distance] for the map
        rows, start = [], 0
        for index, count in per_face:
            rows += [[index, *_rv(p), _r(d)] for d, p, _q in forward[start:start + count]]
            start += count
        stride = -(-len(rows) // MAP_SAMPLE_LIMIT) if rows else 1
        report["colour_map"].update(samples=rows[::stride], sample_stride=stride)
    if fit:
        if forward is None:
            raise ValueError("best_fit needs a surface or mesh reference; a point list has no target samples "
                             "to move")
        redistance = (lambda pts: _mesh_distances(pts, data)) if kind == "mesh" else (lambda pts: _distances(pts, skin))
        report["best_fit"] = best_fit(forward, redistance)
    return report


def _shape_of(ctx: HandlerContext, ref, owner=None):
    """("shape", shape) for "Obj" or "Obj.FaceN"; ("mesh", mesh) for a mesh object. With `owner` (the target
    object), in owner's Shape frame (BUG-2493 class: a reference in another container is compared where it is
    seen, not in its own container's coordinates)."""
    op = ctx.command.command_id
    name, _, sub_name = str(ref).partition(".")
    obj = _object(ctx, name)
    move = _between(obj, owner)
    mesh = getattr(obj, "Mesh", None)
    if mesh is not None and str(getattr(obj, "TypeId", "")).startswith("Mesh::"):
        if not mesh.CountFacets:
            raise GeometryError(f"{op}: mesh {obj.Name} has no facets")
        if move is not None:
            mesh = mesh.copy()
            mesh.transform(move.toMatrix())
        return "mesh", mesh, obj.Name
    if not hasattr(obj, "Shape"):
        raise GeometryError(f"{op}: {obj.Name} has no shape")
    if sub_name:
        try:
            shape = obj.Shape.getElement(sub_name)
        except Exception as exc:  # noqa: BLE001
            raise GeometryError(f"{op}: {obj.Name}.{sub_name} does not exist") from exc
        return "shape", _moved_by(move, shape), f"{obj.Name}.{sub_name}"
    return "shape", _moved_by(move, obj.Shape), obj.Name


def _between(obj, owner):
    """The placement taking `obj`'s Shape frame to `owner`'s (container frames), or None when they are one."""
    if owner is None or owner is obj:
        return None
    from .partdesign import container_frame  # noqa: PLC0415

    move = container_frame(owner).inverse().multiply(container_frame(obj))
    return None if move.isIdentity() else move


def _moved_by(move, shape):
    if move is None:
        return shape
    out = shape.copy()
    out.transformShape(move.toMatrix(), True)
    return out


def surface_deviation(ctx: HandlerContext) -> None:
    """CAD.SURFACE.DEVIATION (SM-33): sampled distance between a target and a reference."""
    op = ctx.command.command_id
    params = ctx.command.params
    target_kind, target, target_label = _shape_of(ctx, _require(ctx, "target"))
    from .partdesign import container_frame, frame_option  # noqa: PLC0415

    world = frame_option(params, op)  # BUG-2494: points in the world, taken into the target's frame
    owner = _object(ctx, str(params["target"]).partition(".")[0])
    if target_kind != "shape":
        raise GeometryError(f"{op}: the target must be a surface or solid, not a mesh; use it as the reference")
    samples = int(_scalar(params.get("samples"), DEFAULT_DEVIATION_SAMPLES, "samples", op))
    if samples < 2:
        raise GeometryError(f"{op}: samples must be at least 2 per face side")
    worst = int(_scalar(params.get("worst"), DEFAULT_WORST, "worst", op))
    tolerance = _length(params.get("tolerance"), None, "tolerance", op)
    if params.get("points") is not None and params.get("reference") is not None:
        raise GeometryError(f"{op}: give either reference or points, not both")
    if params.get("points") is not None:
        try:
            points = [tuple(to_mm(c) for c in p) for p in params["points"]]
        except (UnitError, TypeError) as exc:
            raise GeometryError(f"{op}: points must be [x, y, z] lengths with units: {exc}") from exc
        if not points or any(len(p) != 3 for p in points):
            raise GeometryError(f"{op}: points must be a non-empty list of [x, y, z]")
        if world:
            import FoamApp  # noqa: PLC0415

            inverse = container_frame(owner).inverse()
            points = [tuple(inverse.multVec(FoamApp.Vector(*p))) for p in points]
        reference, reference_label = ("points", points), f"{len(points)} point(s)"
    elif params.get("reference") is not None:
        kind, data, reference_label = _shape_of(ctx, params["reference"], owner)
        reference = (kind, data)
    else:
        raise GeometryError(f"{op} needs a reference object/face/mesh or a points list")
    try:
        report = deviation(target, reference, samples=samples, worst=worst, tolerance=tolerance,
                           fit=bool(params.get("best_fit", False)))
    except ValueError as exc:
        raise GeometryError(f"{op}: {exc}") from exc
    report["target"] = target_label
    report["reference"] = reference_label
    if not container_frame(owner).isIdentity():  # every coordinate above is in the target's Shape frame
        report["frame"] = f"the Shape frame of {owner.Name} (the containers above it place it in the world)"
    ctx.artifacts.append(OperationArtifact(kind="surface_deviation_report", payload=report))
