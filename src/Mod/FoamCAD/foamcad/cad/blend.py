# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-24: a G1/G2 blend surface between two face edges (``CAD.SURFACE.BLEND``).

Spike SM-24a (Plan/artifacts/surface-modeling-20261001/sm24a/DECISION.md)
measured both candidates with the SM-30 kernel. Stations + ``Surface::Filling``
failed G2 and was unstable, so the blend is a Hermite pole-row skin built here:

- At N stations, at the same normalized arc length on both edges (the second
  reversed when that pairs the ends better), the cross-boundary poles come from
  the support faces. ``d`` is the unit direction in the face's tangent plane,
  normal to the edge, pointing off the face; ``n`` the face normal; ``k`` the
  face's normal curvature along ``d``; ``a = tension * gap``.
  - G1, degree 3 across: ``P0, P0 + a/3 d, ...``
  - G2, degree 5 across: also ``P2 = 2 P1 - P0 + a^2 k n / 20``
- Each pole row is interpolated along the edges through the stations, giving
  one B-spline face. Stations double until SM-30 passes on both seams at the
  section 12.1 thresholds; a blend that never passes is refused.

The feature is parametric: edges and faces are links, so moving a source
recomputes the blend and re-measures both seams.

The pure helpers at the top have no FoamCAD dependency and are unit-tested.
"""

from __future__ import annotations

from ..facade.envelope import OperationArtifact
from .face_links import followed, remember
from .handlers import GeometryError, HandlerContext, _doc, _object, _recompute, _record
from .units import UnitError, to_mm, to_scalar

OP = "CAD.SURFACE.BLEND"
CONTINUITIES = ("G1", "G2")
#: `reverse` takes true, false, or this word (pick the sense automatically).
REVERSE_AUTO = ("auto",)
#: SF-7: cross-section of the Hermite mode, blend modes and the side a rolling ball rides on.
SECTIONS = ("cubic", "conic")
MODES = ("hermite", "rolling_ball")
BALL_SIDES = ("normal", "reverse")
START_STATIONS = 9
MAX_STATIONS = 257
#: Seam check: SM-30 kernel settings (section 12.1 thresholds).
SEARCH_MM = 1.0
CHECK_BASE = 33
CHECK_LEVELS = 4
#: A rolling ball touches a face tangentially when its ray to the contact is this close to the face
#: normal (cosine of 0.2 degrees); a contact clamped to the face boundary is not tangent.
BALL_TANGENT_COS = 0.99999391
#: A station whose edges are closer than this has no cross direction to blend.
MIN_GAP_MM = 1e-6


class BlendError(ValueError):
    """The blend cannot be built or does not meet its continuity; the message says why."""


# ------------------------------------------------------------------ pure math


def _add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def _mul(a, s):
    return tuple(x * s for x in a)


def hermite_rows(p0, d0, n0, k0, p1, d1, n1, k1, a0, a1, continuity):
    """Cross-boundary poles from edge point p0 (side 0) to p1 (side 1).

    d: unit direction off the face; n: unit face normal; k: normal curvature
    along d (signed against n); a: cross length (tension x gap). G1 returns 4
    poles (degree 3), G2 returns 6 (degree 5).
    """
    if continuity == "G1":
        return [tuple(p0), _add(p0, _mul(d0, a0 / 3)), _add(p1, _mul(d1, a1 / 3)), tuple(p1)]
    q1 = _add(p0, _mul(d0, a0 / 5))
    q2 = _add(_add(_mul(q1, 2), _mul(p0, -1)), _mul(n0, a0 * a0 * k0 / 20))
    r1 = _add(p1, _mul(d1, a1 / 5))
    r2 = _add(_add(_mul(r1, 2), _mul(p1, -1)), _mul(n1, a1 * a1 * k1 / 20))
    return [tuple(p0), q1, q2, r2, r1, tuple(p1)]


def fractions(count: int) -> list:
    """`count` evenly spaced station fractions from 0 to 1."""
    return [i / (count - 1) for i in range(count)]


def pair_reversed(a_start, a_end, b_start, b_end) -> bool:
    """True if the second edge must run backwards to pair its ends with the first's."""
    def dist(p, q):
        return sum((x - y) ** 2 for x, y in zip(p, q)) ** 0.5

    return dist(b_end, a_start) + dist(b_start, a_end) < dist(b_start, a_start) + dist(b_end, a_end)


def schedule(start: int, limit: int = MAX_STATIONS) -> list:
    """Station counts tried in turn: start, then doubled spans, up to limit."""
    counts, n = [], start
    while n <= limit:
        counts.append(n)
        n = 2 * n - 1
    return counts


# ------------------------------------------------------------------ geometry


def _t(v):
    return (v.x, v.y, v.z)


def _at(edge, fraction, flipped=False):
    f = 1.0 - fraction if flipped else fraction
    return edge.valueAt(edge.getParameterByLength(min(max(f, 0.0), 1.0) * edge.Length))


def _frame(face, edge, point, toward=None):
    """(d off the face, oriented normal n, normal curvature along d) at an edge point.

    `toward` (SF-7 hold line): a point on the far side; d points to it. A hold
    line lies inside the face, where "off the face" has no meaning.
    """
    import Part  # noqa: PLC0415

    from .surface_analysis import _face_state  # noqa: PLC0415

    state = _face_state(face, point)
    if state is None:
        raise BlendError(f"the face is singular at ({point.x:.4g}, {point.y:.4g}, {point.z:.4g})")
    n = type(point)(*state["n"])
    d = n.cross(edge.tangentAt(edge.Curve.parameter(point)))
    if d.Length < 1e-12:
        raise BlendError("the edge is tangent to the face normal")
    d.normalize()
    step = max(1e-4, 1e-3 * edge.Length)
    if toward is not None:
        if d.dot(toward - point) < 0.0:
            d = -d
    elif face.distToShape(Part.Vertex(point + d * step))[0] < face.distToShape(Part.Vertex(point - d * step))[0]:
        d = -d
    s3, dd = state["s3"], _t(d)
    k = sum(dd[r] * s3[r][c] * dd[c] for r in range(3) for c in range(3))
    return _t(d), state["n"], k


def skin(sides, count, flipped, continuity, tensions, spec=None):
    """The blend face through `count` stations; sides = ((face, edge), (face, edge)).

    `spec` (SF-7): ``section`` "cubic" (default) or "conic", ``rho`` / ``rho_end``
    (conic fullness at the start and end of the first edge), ``tensions_end`` (variable
    section: the tension at the end of each edge) and ``held`` (which sides start
    from a hold line inside their face).
    """
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    from . import blend_rational as br  # noqa: PLC0415

    spec = spec or {}
    conic = spec.get("section", "cubic") == "conic"
    ends = spec.get("tensions_end") or tensions
    held = spec.get("held") or (False, False)
    rho0 = spec.get("rho", 0.5)
    rho1 = spec.get("rho_end", rho0)
    (fa, ea), (fb, eb) = sides
    fr = fractions(count)
    rows, weights = [], []
    for f in fr:
        p0, p1 = _at(ea, f), _at(eb, f, flipped)
        gap = p0.distanceToPoint(p1)
        if gap < MIN_GAP_MM:
            raise BlendError(f"the edges touch at ({p0.x:.4g}, {p0.y:.4g}, {p0.z:.4g}); a blend "
                             f"needs a gap along the whole edge")
        d0, n0, k0 = _frame(fa, ea, p0, p1 if held[0] else None)
        d1, n1, k1 = _frame(fb, eb, p1, p0 if held[1] else None)
        if conic:
            row, w, _ = br.conic_row(_t(p0), d0, _t(p1), d1, br.lerp(rho0, rho1, f))
            rows.append(row)
            weights.append(w)
            continue
        a0 = br.lerp(tensions[0], ends[0], f) * gap
        a1 = br.lerp(tensions[1], ends[1], 1.0 - f if flipped else f) * gap
        rows.append(hermite_rows(_t(p0), d0, n0, k0, _t(p1), d1, n1, k1, a0, a1, continuity))
    if conic:
        try:
            return br.rational_skin(rows, weights, fr)
        except ValueError as exc:
            raise BlendError(str(exc)) from None
    columns = []
    for k in range(len(rows[0])):
        curve = Part.BSplineCurve()
        curve.interpolate(Points=[FoamApp.Vector(*r[k]) for r in rows], Parameters=fr)
        columns.append(curve)
    first, across = columns[0], len(rows[0]) - 1
    poles = [list(r) for r in zip(*[c.getPoles() for c in columns])]
    surface = Part.BSplineSurface()
    surface.buildFromPolesMultsKnots(poles, first.getMultiplicities(), [across + 1] * 2,
                                     first.getKnots(), [0.0, 1.0], False, False,
                                     first.Degree, across)
    return surface.toShape()


def ball_centre_guess(p0, p1, n0, n1, radius, sign):
    """First ball centre: over the middle of the gap, `radius` from both faces to first order.

    n0, n1: the faces' normals (tuples); sign +1 puts the ball on the side the
    first face's normal points to, -1 on the other side. Two faces that share
    their guide edge (gap 0) use the bisector: r / cos(half the normals' angle).
    """
    import math  # noqa: PLC0415

    a, b = tuple(n0), tuple(n1)
    sum_n = tuple(x + y for x, y in zip(a, b))
    length = math.sqrt(sum(x * x for x in sum_n))
    unit = tuple(x / length for x in sum_n) if length > 0.2 else a
    gap = math.dist(p0, p1)
    if gap < MIN_GAP_MM:
        height = radius / max(length / 2.0, 0.05)
    else:
        height = math.sqrt(max(radius * radius - gap * gap / 4.0, (0.1 * radius) ** 2))
    mid = tuple((x + y) / 2.0 for x, y in zip(p0, p1))
    return tuple(m + sign * height * u for m, u in zip(mid, unit))


def ball_skin(sides, count, flipped, spec):
    """The rolling-ball blend: the arcs of a ball touching both faces, skinned. (face, contact edges)."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    from . import blend_rational as br  # noqa: PLC0415
    from .rolling_fillet import RollingBallError, _newton  # noqa: PLC0415
    from .surface_analysis import _face_state  # noqa: PLC0415

    V3 = FoamApp.Vector
    (fa, ea), (fb, eb) = sides
    radius = float(spec["radius"])
    sign = -1.0 if spec.get("ball_side") == "reverse" else 1.0
    fr = fractions(count)
    rows, weights, touch_a, touch_b = [], [], [], []
    centre = previous = None
    for f in fr:
        p0, p1 = _at(ea, f), _at(eb, f, flipped)
        if centre is not None:
            centre = centre + (p0 - previous)  # slide the last ball along the guide, then settle it
        previous = p0
        if centre is None:
            sa, sb = _face_state(fa, p0), _face_state(fb, p1)
            if sa is None or sb is None:
                raise BlendError(f"a face is singular at ({p0.x:.4g}, {p0.y:.4g}, {p0.z:.4g})")
            centre = FoamApp.Vector(*ball_centre_guess(_t(p0), _t(p1), sa["n"], sb["n"], radius, sign))
        try:
            centre, pa, pb, _, _ = _newton(fa, fb, centre, radius)
            row, w = br.arc_row(_t(centre), _t(pa), _t(pb))
        except (RollingBallError, ValueError) as exc:
            raise BlendError(f"the rolling ball of radius {radius:g} mm fails near ({p0.x:.4g}, "
                             f"{p0.y:.4g}, {p0.z:.4g}): {exc}") from None
        for contact, support, which in ((pa, fa, "first"), (pb, fb, "second")):
            state = _face_state(support, contact)
            ray = centre - contact
            if state is None or abs(V3(*state["n"]).dot(ray)) < ray.Length * BALL_TANGENT_COS:
                raise BlendError(
                    f"the rolling ball of radius {radius:g} mm touches the {which} face only at its boundary "
                    f"near ({contact.x:.4g}, {contact.y:.4g}, {contact.z:.4g}): the face is too small for "
                    f"this radius, or the ball is on the wrong side (try ball_side reverse)")
        rows.append(row)
        weights.append(w)
        touch_a.append(pa)
        touch_b.append(pb)
    contacts = []
    for points in (touch_a, touch_b):
        curve = Part.BSplineCurve()
        curve.interpolate(Points=points, Parameters=fr)
        contacts.append(curve.toShape())
    try:
        return br.rational_skin(rows, weights, fr), contacts
    except ValueError as exc:
        raise BlendError(str(exc)) from None


#: Width and sampling of the strip cut from a support face to judge an interior seam.
STRIP_MM = 3.0
STRIP_SAMPLES = 41


def kept_strip(support, blend_face, at_start):
    """(strip face, its seam edge): a narrow piece of `support` bounded by the blend's seam.

    A rolling-ball contact line and a hold line run inside their support face,
    where SM-30 cannot tell which side is the face's and which the blend's.
    The strip lies on the side the blend leaves, so both faces' co-normals
    meet at the seam (the technique of ``match.kept_strip``).
    """
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    surf = support.Surface
    bs = blend_face.Surface
    u0, u1, w0, w1 = bs.bounds()
    vs = w0 if at_start else w1
    vin = w0 + (w1 - w0) * 1e-3 if at_start else w1 - (w1 - w0) * 1e-3
    uv, off = [], []
    for k in range(STRIP_SAMPLES):
        u = u0 + (u1 - u0) * k / (STRIP_SAMPLES - 1)
        p = bs.value(u, vs)
        a, b = surf.parameter(p)
        n = surf.normal(a, b)
        inward = bs.value(u, vin) - p
        away = (inward - n * inward.dot(n)) * -1
        if away.Length < 1e-12:
            raise BlendError("the blend leaves its support face along the face normal; no tangent side "
                             "to judge")
        away.normalize()
        uv.append(FoamApp.Base.Vector2d(a, b))
        off.append(FoamApp.Base.Vector2d(*surf.parameter(p + away * STRIP_MM)))
    seam2d = Part.Geom2d.BSplineCurve2d()
    seam2d.interpolate(uv)
    far2d = Part.Geom2d.BSplineCurve2d()
    far2d.interpolate(list(reversed(off)))
    edges = [seam2d.toShape(surf), Part.Geom2d.Line2dSegment(uv[-1], off[-1]).toShape(surf),
             far2d.toShape(surf), Part.Geom2d.Line2dSegment(off[0], uv[0]).toShape(surf)]
    strip = Part.Face(surf, Part.Wire(edges))
    strip.fix(1e-7, 1e-7, 1e-4)
    mid = bs.value(0.5 * (u0 + u1), vs)
    return strip, min(strip.Edges, key=lambda e: e.distToShape(Part.Vertex(mid))[0])


def seam(blend, face, edge, at_start=None):
    """SM-30 on one seam: the blend's boundary against the support face's edge.

    `at_start` (True: the blend's v = 0 boundary, False: v = 1) is given when `edge`
    runs inside `face` (a hold line, a rolling-ball contact line): the seam is then
    judged against a strip of the face on the side the blend leaves.
    """
    import Part  # noqa: PLC0415

    from . import surface_analysis as sa  # noqa: PLC0415

    ref_face, ref_edge = face, edge
    if at_start is not None:
        ref_face, ref_edge = kept_strip(face, blend, at_start)
    r = sa.continuity(blend, ref_face, blend.Edges, Part.Compound([ref_edge]), [ref_edge],
                      Part.Compound(blend.Edges),
                      thresholds=(sa.DEFAULT_G0_MM, sa.DEFAULT_G1_DEG, sa.DEFAULT_G2_ABSOLUTE,
                                  sa.DEFAULT_G2_RELATIVE),
                      search=SEARCH_MM, base=CHECK_BASE, levels=CHECK_LEVELS, worst=3)
    return {"achieved": r["achieved"], "g0": r["g0"]["status"], "max_gap_mm": r["g0"]["max_gap_mm"],
            "g1": r["g1"]["status"], "max_angle_deg": r["g1"]["max_angle_deg"],
            "g2": r["g2"]["status"], "g2_ratio_to_allowed": r["g2"]["max_ratio_to_allowed"],
            "stations": r["coverage"]["stations"], "inconclusive_reasons": r["inconclusive_reasons"]}


def _met(report, continuity) -> bool:
    keys = ("g0", "g1") if continuity == "G1" else ("g0", "g1", "g2")
    return all(report[k] == "pass" for k in keys)


def blend(sides, continuity, tensions, flipped, start=START_STATIONS, spec=None):
    """Build the blend, doubling stations until both seams pass. Returns (face, report).

    `sides` are the (face, guide edge) pairs; the guide of a held side is a hold line
    inside its face (SF-7). ``spec["mode"] == "rolling_ball"`` builds the ball's arcs.
    """
    spec = spec or {}
    rolling = spec.get("mode", "hermite") == "rolling_ball"
    for edge_face in sides:
        face, edge = edge_face
        if edge.isClosed():
            raise BlendError("closed edges are not supported; split the edge first")
    last = None
    for count in schedule(start):
        if rolling:
            shape, refs = ball_skin(sides, count, flipped, spec)
        else:
            shape, refs = skin(sides, count, flipped, continuity, tensions, spec), [e for _, e in sides]
        face = shape.Faces[0]
        if not face.isValid():
            raise BlendError(f"the blend face is invalid at {count} stations")
        seams = []
        for index, ((support, guide), ref) in enumerate(zip(sides, refs)):
            inside = rolling or not any(guide.isSame(e) for e in support.Edges)
            seams.append(seam(face, support, ref, index == 0 if inside else None))
        last = (count, seams)
        if all(_met(s, continuity) for s in seams):
            report = {"method": "rolling_ball" if rolling else "hermite_pole_rows", "continuity": continuity,
                      "stations": count, "reversed": flipped,
                      "tensions": list(tensions), "seams": seams, "area_mm2": face.Area,
                      "evidence": "SM-30 sampled seam check; not a formal proof"}
            if spec.get("section", "cubic") == "conic":
                report.update(section="conic", rho=spec.get("rho", 0.5),
                              rho_end=spec.get("rho_end", spec.get("rho", 0.5)))
            if spec.get("tensions_end"):
                report["tensions_end"] = list(spec["tensions_end"])
            if rolling:
                report.update(radius=float(spec["radius"]), ball_side=spec.get("ball_side", "normal"))
            if any(spec.get("held") or ()):
                report["hold_lines"] = list(spec["held"])
            return face, report
    count, seams = last
    worst = [f"{name}: {s['achieved']} (G1 {s['max_angle_deg']} deg, G2 ratio "
             f"{s['g2_ratio_to_allowed']})" for name, s in zip(("first", "second"), seams)]
    raise BlendError(f"{continuity} not reached at {count} stations ({'; '.join(worst)})")


#: BUG-940: the support is cut along its hold line with this fuzzy tolerance (mm); a hold line is on its face
#: within HOLD_TOLERANCE_MM.
TRIM_FUZZY_MM = 0.01


def trim_supports(sides, face, held):
    """BUG-940: each held side's support face cut along its hold line, keeping the part the blend does not
    replace (the side the blend leaves away from). Returns [(side index, kept face, removed area)]."""
    import Part  # noqa: PLC0415

    out = []
    bs = face.Surface
    u0, u1, w0, w1 = bs.bounds()
    for index, ((support, hold), is_held) in enumerate(zip(sides, held)):
        if not is_held:
            continue
        pieces = support.generalFuse([hold], TRIM_FUZZY_MM)[0].Faces
        if len(pieces) < 2:
            raise BlendError(f"the {('first', 'second')[index]} hold line does not cut its support face in two "
                             f"(it must run from boundary to boundary of the face to trim it)")
        at = w0 if index == 0 else w1
        inside = w0 + (w1 - w0) * 1e-3 if index == 0 else w1 - (w1 - w0) * 1e-3
        votes = {}
        for k in range(5):
            u = u0 + (u1 - u0) * (k + 0.5) / 5
            p = bs.value(u, at)
            n = support.normalAt(*support.Surface.parameter(p))
            into = bs.value(u, inside) - p
            into = into - n * into.dot(n)
            if into.Length < 1e-12:
                continue
            into.normalize()
            step = min(1.0, 0.1 * support.BoundBox.DiagonalLength)
            keep = min(range(len(pieces)), key=lambda i: pieces[i].distToShape(Part.Vertex(p - into * step))[0])
            votes[keep] = votes.get(keep, 0) + 1
        if not votes:
            raise BlendError(f"the blend leaves the {('first', 'second')[index]} support along its normal; "
                             f"no side of the hold line to keep")
        keep = max(votes, key=votes.get)
        kept = pieces[keep]
        out.append((index, kept, support.Area - kept.Area))
    return out


def trimmed_shape(sides, face, held):
    """The blend sewn to its supports cut back to their hold lines (BUG-940), and the trim report."""
    import Part  # noqa: PLC0415

    trims = trim_supports(sides, face, held)
    shape = Part.Compound([kept for _, kept, _ in trims] + [face])
    shape.sewShape(TRIM_FUZZY_MM)
    shells = shape.Shells
    result = shells[0] if len(shells) == 1 and len(shells[0].Faces) == len(trims) + 1 else shape
    report = [{"side": ("first", "second")[i], "kept_area_mm2": kept.Area, "removed_area_mm2": removed}
              for i, kept, removed in trims]
    return result, report


class BlendSurfaceFeature:
    """FeaturePython: the blend between two linked face edges (Hermite, conic or rolling ball)."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, sides, continuity, tensions, flipped, spec=None, holds=(None, None)):
        group = "Blend"
        spec = spec or {}
        for prefix in ("First", "Second"):
            obj.addProperty("App::PropertyLinkSub", prefix + "Edge", group, "Edge the blend starts from")
            obj.addProperty("App::PropertyLinkSub", prefix + "Face", group, "Support face of that edge")
            obj.addProperty("App::PropertyFloat", prefix + "Tension", group,
                            "Cross length as a multiple of the gap")
            obj.addProperty("App::PropertyFloat", prefix + "TensionEnd", group,
                            "Tension at the end of the edge (variable section)")
            obj.addProperty("App::PropertyLinkSub", prefix + "Hold", group,
                            "Hold line on the face the blend starts from instead of the edge")
        obj.addProperty("App::PropertyEnumeration", "Continuity", group, "G1 or G2 on both seams")
        obj.addProperty("App::PropertyEnumeration", "Section", group, "Cubic (Hermite) or conic cross-section")
        obj.addProperty("App::PropertyFloat", "Rho", group, "Conic fullness at the start of the first edge")
        obj.addProperty("App::PropertyFloat", "RhoEnd", group, "Conic fullness at the end of the first edge")
        obj.addProperty("App::PropertyEnumeration", "Mode", group, "Hermite or rolling ball")
        obj.addProperty("App::PropertyLength", "Radius", group, "Rolling-ball radius")
        obj.addProperty("App::PropertyEnumeration", "BallSide", group, "Side of the first face the ball rolls on")
        obj.addProperty("App::PropertyBool", "Reversed", group, "Second edge runs backwards")
        obj.addProperty("App::PropertyBool", "TrimSupport", group,
                        "Cut each support with a hold line back to it and sew it to the blend (BUG-940)")
        obj.TrimSupport = bool(spec.get("trim_support"))
        obj.addProperty("App::PropertyInteger", "Stations", group, "Stations used (read-only)")
        obj.addProperty("App::PropertyString", "Achieved", group, "Measured seam classes (read-only)")
        obj.Continuity = list(CONTINUITIES)
        obj.Section, obj.Mode, obj.BallSide = list(SECTIONS), list(MODES), list(BALL_SIDES)
        (obj.FirstEdge, obj.FirstFace), (obj.SecondEdge, obj.SecondFace) = sides
        obj.FirstTension, obj.SecondTension = tensions
        ends = spec.get("tensions_end") or tensions
        obj.FirstTensionEnd, obj.SecondTensionEnd = ends
        for prefix, hold in zip(("First", "Second"), holds):
            if hold is not None:
                setattr(obj, prefix + "Hold", hold)
        obj.Continuity, obj.Reversed = continuity, bool(flipped)
        obj.Section, obj.Mode = spec.get("section", "cubic"), spec.get("mode", "hermite")
        obj.Rho, obj.RhoEnd = spec.get("rho", 0.5), spec.get("rho_end", spec.get("rho", 0.5))
        obj.Radius = float(spec.get("radius") or 0.0)
        obj.BallSide = spec.get("ball_side", "normal")
        for prop in ("Stations", "Achieved"):
            obj.setEditorMode(prop, 1)
        BlendSurfaceFeature(obj)

    @staticmethod
    def sides(obj):
        """((face, guide edge), ...): a side with a hold line starts from it, not its edge."""
        out = []
        for prefix in ("First", "Second"):
            (eo, (es,)), (fo, (fs,)) = getattr(obj, prefix + "Edge"), getattr(obj, prefix + "Face")
            hold = getattr(obj, prefix + "Hold", None)
            if hold:
                ho, (hs,) = hold
                out.append((fo.Shape.getElement(fs), ho.Shape.getElement(hs)))
            else:
                out.append((fo.Shape.getElement(fs), eo.Shape.getElement(es)))
        return out

    @staticmethod
    def spec(obj):
        """The blend's SF-7 settings; an object saved before them reads as a plain Hermite blend."""
        if not hasattr(obj, "Mode"):
            return {}
        return {"section": obj.Section, "rho": obj.Rho, "rho_end": obj.RhoEnd,
                "tensions_end": (obj.FirstTensionEnd, obj.SecondTensionEnd), "mode": obj.Mode,
                "radius": float(obj.Radius.Value), "ball_side": obj.BallSide,
                "held": tuple(bool(getattr(obj, p + "Hold", None)) for p in ("First", "Second"))}

    @followed("FirstEdge", "FirstFace", "FirstHold", "SecondEdge", "SecondFace", "SecondHold")
    def execute(self, obj):
        sides, spec = self.sides(obj), self.spec(obj)
        face, report = blend(sides, obj.Continuity, (obj.FirstTension, obj.SecondTension), obj.Reversed,
                             spec=spec)
        if getattr(obj, "TrimSupport", False) and any(spec.get("held") or ()):
            face, _ = trimmed_shape(sides, face, spec["held"])
        obj.Shape = face
        obj.Stations = report["stations"]
        obj.Achieved = " / ".join(s["achieved"] for s in report["seams"])

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        remember(obj)

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


# ------------------------------------------------------------------ handler


def _element(ctx, ref, kind, key):
    name, _, sub = str(ref).partition(".")
    obj = _object(ctx, name)
    items = getattr(obj.Shape, kind + "s")
    if not sub.startswith(kind) or not sub[len(kind):].isdigit() or not 1 <= int(sub[len(kind):]) <= len(items):
        raise GeometryError(f"{OP}: {key} {ref} is not {'an' if kind == 'Edge' else 'a'} {kind.lower()} of {name} "
                            f"({len(items)} {kind.lower()}s); give 'Obj.{kind}N'")
    return obj, sub, items[int(sub[len(kind):]) - 1]


def _side(ctx, which):
    params = ctx.command.params
    ekey, fkey = f"{which}_edge", f"{which}_face"
    if ekey not in params:
        raise GeometryError(f"{OP}: {ekey} is required ('Obj.EdgeN')")
    eobj, esub, edge = _element(ctx, params[ekey], "Edge", ekey)
    if fkey in params:
        fobj, fsub, face = _element(ctx, params[fkey], "Face", fkey)
        if fobj is not eobj or not any(edge.isSame(e) for e in face.Edges):
            raise GeometryError(f"{OP}: {fkey} {params[fkey]} does not own {params[ekey]}; "
                                f"give the face the edge bounds")
    else:
        owners = [i for i, f in enumerate(eobj.Shape.Faces, 1) if any(edge.isSame(e) for e in f.Edges)]
        if len(owners) != 1:
            raise GeometryError(f"{OP}: {params[ekey]} bounds {len(owners)} faces; name the support "
                                f"face in {fkey}")
        fobj, fsub, face = eobj, f"Face{owners[0]}", eobj.Shape.Faces[owners[0] - 1]
    if edge.isClosed():
        raise GeometryError(f"{OP}: {params[ekey]} is a closed edge; split it first")
    return ((eobj, esub), (fobj, fsub)), (face, edge)


#: How far a hold line may stray from its support face (mm).
HOLD_TOLERANCE_MM = 0.01


def _hold(ctx, which, face, face_link):
    """((object, 'EdgeN'), edge) of the hold line `{which}_hold`, or (None, None)."""
    import Part  # noqa: PLC0415

    key = f"{which}_hold"
    params = ctx.command.params
    if key not in params:
        return None, None
    hobj, hsub, edge = _element(ctx, params[key], "Edge", key)
    if hobj is not face_link[0]:
        raise GeometryError(f"{OP}: {key} {params[key]} is on {hobj.Name}, not on the support face's "
                            f"object {face_link[0].Name}")
    if edge.isClosed():
        raise GeometryError(f"{OP}: {key} {params[key]} is a closed edge; split it first")
    worst = max(face.distToShape(Part.Vertex(edge.valueAt(
        edge.FirstParameter + (edge.LastParameter - edge.FirstParameter) * k / 8.0)))[0] for k in range(9))
    if worst > HOLD_TOLERANCE_MM:
        raise GeometryError(f"{OP}: {key} {params[key]} lies {worst:.4g} mm off the support face "
                            f"{face_link[0].Name}.{face_link[1]} (limit {HOLD_TOLERANCE_MM} mm); a hold "
                            f"line must run on the face")
    return (hobj, hsub), edge


def options(params) -> dict:
    """Validate continuity, tensions and stations (no FoamCAD needed)."""
    continuity = str(params.get("continuity", "G2")).upper()
    if continuity not in CONTINUITIES:
        raise GeometryError(f"{OP}: continuity must be G1 or G2; got {params.get('continuity')!r}")
    tensions = []
    for key in ("first_tension", "second_tension"):
        try:
            value = to_scalar(params.get(key, 1.0), bare_ok=True)
        except Exception as exc:  # noqa: BLE001 - reported with the key
            raise GeometryError(f"{OP}: {key} must be a number; {exc}") from None
        if not 0.05 <= value <= 10.0:
            raise GeometryError(f"{OP}: {key} must be from 0.05 to 10; got {value}")
        tensions.append(value)
    reverse = params.get("reverse", "auto")
    if reverse not in (*REVERSE_AUTO, True, False):
        raise GeometryError(f"{OP}: reverse must be true, false or \"auto\"; got {reverse!r}")
    return {"continuity": continuity, "tensions": tuple(tensions), "reverse": reverse}


def _number(params, key, low, high, default):
    if key not in params:
        return default
    try:
        value = to_scalar(params[key], bare_ok=True)
    except Exception as exc:  # noqa: BLE001 - reported with the key
        raise GeometryError(f"{OP}: {key} must be a number; {exc}") from None
    if not low <= value <= high:
        raise GeometryError(f"{OP}: {key} must be from {low:g} to {high:g}; got {value}")
    return value


def extras(params) -> dict:
    """Validate the SF-7 options: section, rho, variable tension, rolling ball, hold lines."""
    from . import blend_rational as br  # noqa: PLC0415

    section = str(params.get("section", "cubic")).lower()
    if section not in SECTIONS:
        raise GeometryError(f"{OP}: section must be cubic or conic; got {params.get('section')!r}")
    rho = _number(params, "rho", br.RHO_MIN, br.RHO_MAX, 0.5)
    rho_end = _number(params, "rho_end", br.RHO_MIN, br.RHO_MAX, rho)
    first = _number(params, "first_tension", 0.05, 10.0, 1.0)
    second = _number(params, "second_tension", 0.05, 10.0, 1.0)
    first_end = _number(params, "first_tension_end", 0.05, 10.0, first)
    second_end = _number(params, "second_tension_end", 0.05, 10.0, second)
    ends = None if (first_end, second_end) == (first, second) else (first_end, second_end)
    mode = str(params.get("mode", "hermite")).lower()
    if mode not in MODES:
        raise GeometryError(f"{OP}: mode must be hermite or rolling_ball; got {params.get('mode')!r}")
    ball_side = str(params.get("ball_side", "normal")).lower()
    if ball_side not in BALL_SIDES:
        raise GeometryError(f"{OP}: ball_side must be normal or reverse; got {params.get('ball_side')!r}")
    radius = None
    if mode == "rolling_ball":
        if "radius" not in params:
            raise GeometryError(f"{OP}: radius is required for a rolling-ball blend")
        try:
            radius = to_mm(params["radius"])
        except UnitError as exc:
            raise GeometryError(f"{OP}: radius: {exc}") from None
        if radius <= 0:
            raise GeometryError(f"{OP}: radius must be positive; got {radius} mm")
        if section != "cubic":
            raise GeometryError(f"{OP}: a rolling_ball blend has its own circular section; leave "
                                f"section at cubic")
        if "first_hold" in params or "second_hold" in params:
            raise GeometryError(f"{OP}: hold lines apply to the hermite mode; a rolling ball finds its "
                                f"own contact lines")
    return {"section": section, "rho": rho, "rho_end": rho_end, "tensions_end": ends, "mode": mode,
            "radius": radius, "ball_side": ball_side}


def resolve_continuity(params, extra) -> str:
    """The blend's continuity: G2 for a Hermite blend unless asked, G1 for conic and rolling ball."""
    g1_only = extra["section"] == "conic" or extra["mode"] == "rolling_ball"
    given = params.get("continuity")
    if not g1_only:
        return str(given if given is not None else "G2").upper()
    if given is not None and str(given).upper() != "G1":
        what = "a rolling-ball blend" if extra["mode"] == "rolling_ball" else "a conic section"
        raise GeometryError(f"{OP}: {what} is G1 (tangent) to both faces; set continuity to G1 "
                            f"(use the cubic section for G2)")
    return "G1"


def surface_blend(ctx: HandlerContext) -> None:
    """CAD.SURFACE.BLEND (SM-24, SF-7): G1/G2 blend face between two face edges."""
    params = ctx.command.params
    opts = options(params)
    extra = extras(params)
    opts["continuity"] = resolve_continuity(params, extra)
    links_a, side_a = _side(ctx, "first")
    links_b, side_b = _side(ctx, "second")
    rolling = extra["mode"] == "rolling_ball"
    if side_a[1].isSame(side_b[1]):
        if not (rolling and not side_a[0].isSame(side_b[0])):
            raise GeometryError(f"{OP}: first_edge and second_edge are the same edge"
                                + ("; a rolling ball on one edge needs the two faces named in first_face "
                                   "and second_face" if rolling else ""))
    hold_a, edge_a = _hold(ctx, "first", side_a[0], links_a[1])
    hold_b, edge_b = _hold(ctx, "second", side_b[0], links_b[1])
    guides = ((side_a[0], edge_a or side_a[1]), (side_b[0], edge_b or side_b[1]))
    if guides[0][1].isSame(guides[1][1]) and not rolling:
        raise GeometryError(f"{OP}: first and second hold lines are the same edge")
    flipped = opts["reverse"]
    if flipped == "auto":
        ea, eb = guides[0][1], guides[1][1]
        flipped = pair_reversed(_t(_at(ea, 0)), _t(_at(ea, 1)), _t(_at(eb, 0)), _t(_at(eb, 1)))
    spec = dict(extra, held=(hold_a is not None, hold_b is not None))
    trim = params.get("trim_support", False)
    if not isinstance(trim, bool):
        raise GeometryError(f"{OP}: trim_support must be true or false; got {trim!r}")
    if trim and not (hold_a or hold_b):
        raise GeometryError(f"{OP}: trim_support cuts a support back to its hold line; give first_hold or "
                            f"second_hold")
    try:
        face, report = blend(guides, opts["continuity"], opts["tensions"], flipped, spec=spec)
        if trim:
            _, report["trimmed_supports"] = trimmed_shape(guides, face, spec["held"])
    except BlendError as exc:
        raise GeometryError(f"{OP}: {exc}") from None
    spec["trim_support"] = trim
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "Blend"))
    BlendSurfaceFeature.setup(obj, (links_a, links_b), opts["continuity"], opts["tensions"], flipped,
                              spec, (hold_a, hold_b))
    if getattr(obj, "ViewObject", None) is not None:
        obj.ViewObject.Proxy = 0
    if trim:  # BUG-940: the trimmed copies replace the held supports on screen
        for held, link in ((hold_a, links_a), (hold_b, links_b)):
            if held:  # BUG-2237: the App property, so a scheduled (headless worker) run hides it too
                link[1][0].Visibility = False
    _recompute(ctx, obj)
    _record(ctx, obj)
    report.update({"feature": obj.Name,
                   "first": {"edge": f"{links_a[0][0].Name}.{links_a[0][1]}",
                             "face": f"{links_a[1][0].Name}.{links_a[1][1]}"},
                   "second": {"edge": f"{links_b[0][0].Name}.{links_b[0][1]}",
                              "face": f"{links_b[1][0].Name}.{links_b[1][1]}"}})
    if hold_a or hold_b:
        report["hold"] = {"first": hold_a and f"{hold_a[0].Name}.{hold_a[1]}",
                          "second": hold_b and f"{hold_b[0].Name}.{hold_b[1]}"}
    ctx.artifacts.append(OperationArtifact(kind="blend_report", payload=report))


BLEND_HANDLERS = {OP: surface_blend}
