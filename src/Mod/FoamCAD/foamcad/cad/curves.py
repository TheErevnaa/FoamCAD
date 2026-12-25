# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-12..16: 3D curve operations (``CAD.CURVE.*``).

- ``CAD.CURVE.CREATE``: a spline through points or from poles, a polyline,
  a helix (stock ``Part::Helix``), or an iso-parameter curve on a face.
- ``CAD.CURVE.PROJECT``: a curve projected onto faces along a direction or
  along the surface normal, with the parts that miss reported.
- ``CAD.CURVE.INTERSECT``: face/face or body/body intersection curves
  (stock ``Part::Section`` for whole objects) and station sections.
- ``CAD.CURVE.BLEND``: a G0..G2 bridge between two chosen edge ends (stock
  ``Surface::FeatureBlendCurve``).
- ``CAD.CURVE.ANALYZE``: minimum radius, inflections and join continuity of
  a wire or a set of edges, reported as a ``curve_analysis`` artifact.
- ``CAD.CURVE.EDIT`` (SM-17): move poles, insert or remove a knot, raise the
  degree of a spline curve, editing its stored definition.

Stock parametric features are used where FoamCAD has one. The others are
FeaturePython objects that keep their sources as links, so they recompute
when a source changes and survive save/reopen (the proxy classes live here,
an importable module).

The math helpers at the top are pure Python so they are unit-testable
without FoamCAD; the kernel side imports FoamCAD lazily.
"""

from __future__ import annotations

import math
import re

from ..facade.envelope import OperationArtifact
from ..facade.params import input_error
from .face_links import followed, remember
from .handlers import (
    GeometryError,
    HandlerContext,
    _doc,
    _foamcad,
    _object,
    _recompute,
    _record,
    _require,
)
from .units import UnitError, to_deg, to_mm, to_scalar

#: Join classes, worst first.
CONTINUITY_ORDER = ("none", "G0", "G1", "G2")
#: The choice tables the spec's enums read (BUG-265), one per choice key.
CONTINUITIES = CONTINUITY_ORDER[1:]
CURVE_KINDS = ("spline", "polyline", "helix", "iso")
ISO_DIRECTIONS = ("u", "v")
PROJECT_MODES = ("direction", "normal", "curve")
INTERSECT_KINDS = ("pair", "stations")
CURVE_ENDS = ("start", "end")
#: Defaults for CAD.CURVE.ANALYZE (and BLEND's achieved-continuity check).
GAP_TOLERANCE_MM = 1e-3
ANGLE_TOLERANCE_DEG = 0.05
CURVATURE_TOLERANCE = 0.01
#: Comb points (edges x samples) CAD.CURVE.ANALYZE returns at most. A whole
#: body's combs (6508 edges x 64 on the pavilion: 3 M payload values) took
#: ~10 s to adopt on the GUI thread (BUG-2577); past this the per-edge combs
#: are left out and the payload says so in ``comb_omitted``.
COMB_POINT_BUDGET = 20000
#: Curvature (1/mm) below this counts as straight.
STRAIGHT = 1e-9
#: Samples along a curve for PROJECT coverage.
COVERAGE_SAMPLES = 64
#: CAD.CURVE.CREATE fit (Gate P1): arc-length samples of the source, pole
#: count range and parameter-correction passes of the least-squares fit.
FIT_SAMPLES = 1024
FIT_POLES = (4, 500)
FIT_PASSES = 4
#: Samples each way for the fit's reported deviation. 256 under-read the
#: maximum by ~0.02 mm on a 4.5 m 911 section (BUG-184).
FIT_MEASURE_SAMPLES = 4096

_REF = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)(?:\.((?:Edge|Face|Vertex)[1-9][0-9]*))?$")

# ------------------------------------------------------------------ pure math


def parse_ref(text, kinds=("Edge", "Face", "Vertex")):
    """``"Obj"`` or ``"Obj.Edge3"`` -> (object name, subelement or "")."""
    match = _REF.match(str(text).strip()) if isinstance(text, str) else None
    if match is None:
        raise GeometryError(f"reference {text!r} must be 'Object' or 'Object.EdgeN/FaceN/VertexN'")
    name, sub = match.group(1), match.group(2) or ""
    if sub and not sub.startswith(tuple(kinds)):
        raise GeometryError(f"reference {text!r}: expected a {'/'.join(kinds)} subelement")
    return name, sub


def sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def norm(a):
    return math.sqrt(dot(a, a))


def scale(a, k):
    return tuple(x * k for x in a)


def curvature_vector(d1, d2):
    """Curvature vector (1/mm, toward the centre) from the first two derivatives.

    ``k = (d1 x d2) x d1 / |d1|^4``; |k| = 1/radius and it does not depend on
    the direction of parameterization. A zero first derivative has no
    curvature defined; it returns the zero vector.
    """
    speed = norm(d1)
    if speed < 1e-12:
        return (0.0, 0.0, 0.0)
    return scale(cross(cross(d1, d2), d1), 1.0 / speed ** 4)


def angle_deg(a, b):
    """Angle between two directions in degrees (0 when parallel)."""
    na, nb = norm(a), norm(b)
    if na < 1e-12 or nb < 1e-12:
        return 180.0
    return math.degrees(math.acos(max(-1.0, min(1.0, dot(a, b) / (na * nb)))))


def curvature_jump(ka, kb):
    """|ka - kb| relative to the larger curvature; 0 when both sides are straight."""
    big = max(norm(ka), norm(kb))
    return 0.0 if big < STRAIGHT else norm(sub(ka, kb)) / big


def classify_join(gap, angle, jump, tolerance=GAP_TOLERANCE_MM, angle_tolerance=ANGLE_TOLERANCE_DEG,
                  curvature_tolerance=CURVATURE_TOLERANCE):
    """'none' (not touching), 'G0' (corner), 'G1' (tangent) or 'G2' (curvature continuous)."""
    if gap > tolerance:
        return "none"
    if angle > angle_tolerance:
        return "G0"
    if jump > curvature_tolerance:
        return "G1"
    return "G2"


def worst(classes):
    """The worst continuity class in *classes* (None when empty)."""
    classes = list(classes)
    return min(classes, key=CONTINUITY_ORDER.index) if classes else None


def golden_max(f, a, b, iterations=60):
    """(x, f(x)) maximising a unimodal *f* on [a, b]."""
    ratio = (math.sqrt(5.0) - 1.0) / 2.0
    c, d = b - ratio * (b - a), a + ratio * (b - a)
    fc, fd = f(c), f(d)
    for _ in range(iterations):
        if fc >= fd:
            b, d, fd = d, c, fc
            c = b - ratio * (b - a)
            fc = f(c)
        else:
            a, c, fc = c, d, fd
            d = a + ratio * (b - a)
            fd = f(d)
    x = (a + b) / 2.0
    return x, f(x)


def bisect_sign(f, a, b, iterations=60):
    """A point in [a, b] where *f* changes sign (f(a) > 0 >= f(b) or the reverse)."""
    fa = f(a)
    for _ in range(iterations):
        m = (a + b) / 2.0
        fm = f(m)
        if (fm > 0) == (fa > 0):
            a, fa = m, fm
        else:
            b = m
    return (a + b) / 2.0


def inflection_brackets(kvecs, threshold):
    """(i, j) sample pairs between which the curvature vector flips side.

    Samples with |k| <= *threshold* are straight and skipped, so the bracket
    runs from the last curved sample on one side to the first on the other.
    """
    brackets, last = [], None
    for j, k in enumerate(kvecs):
        if norm(k) <= threshold:
            continue
        if last is not None and dot(kvecs[last], k) < 0.0:
            brackets.append((last, j))
        last = j
    return brackets


def missed_spans(fractions, hits):
    """[start, end] fractions of the runs of samples that missed."""
    spans, start = [], None
    for fraction, hit in zip(fractions, hits):
        if not hit and start is None:
            start = fraction
        if hit and start is not None:
            spans.append([start, fraction])
            start = None
    if start is not None:
        spans.append([start, fractions[-1]])
    return spans


def blend_sizes(start_end, end_end, tension):
    """Signed StartSize/EndSize for Surface::FeatureBlendCurve.

    The bridge leaves the start edge going *out* of the picked end: forward
    (+) at its end, backward (-) at its start. It arrives at the end edge
    going *into* the picked end: forward (+) at its start, backward (-) at
    its end.
    """
    t0, t1 = tension
    return (t0 if start_end == "end" else -t0), (t1 if end_end == "start" else -t1)


def _pair(value, name, parse):
    if isinstance(value, (list, tuple)):
        if len(value) != 2:
            raise GeometryError(f"{name} must be one value or a [start, end] pair")
        return parse(value[0]), parse(value[1])
    one = parse(value)
    return one, one


def parse_continuity(value):
    """'G0'/'G1'/'G2' (or 0..2), or a [start, end] pair -> (int, int)."""
    def one(v):
        text = str(v).strip().upper()
        level = int(text[1:]) if text[:1] == "G" and text[1:].isdigit() else (
            int(text) if text.isdigit() else None)
        if level is None or level >= len(CONTINUITIES):
            raise GeometryError(f"continuity {v!r} is not supported; use {', '.join(CONTINUITIES)}")
        return level
    return _pair(value, "continuity", one)


def parse_preserve(value):
    """CAD.CURVE.EDIT preserve: like continuity, but an end may be 'none' (free) -> None."""
    def one(v):
        return None if v is None or str(v).strip().lower() == "none" else parse_continuity(v)[0]
    return _pair(value, "preserve", one)


def parse_tension(value):
    """A positive ratio up to 100, or a [start, end] pair."""
    def one(v):
        try:
            t = to_scalar(v, bare_ok=True)
        except UnitError as exc:
            raise GeometryError(f"tension: {exc}") from None
        if not 0.0 < t <= 100.0:
            raise GeometryError(f"tension {t} must be greater than 0 and at most 100")
        return t
    return _pair(value, "tension", one)


# ---------------------------------------------------------------- kernel side


def _t(v):
    return (float(v.x), float(v.y), float(v.z))


def _points(value, name):
    if not isinstance(value, (list, tuple)):
        raise GeometryError(f"{name} must be a list of [x, y, z] points")
    vector = _foamcad().Vector
    out = []
    for p in value:
        if not isinstance(p, (list, tuple)) or len(p) != 3:
            raise GeometryError(f"every entry of {name} must be an [x, y, z] point of lengths")
        try:
            out.append(vector(*(to_mm(c) for c in p)))
        except UnitError as exc:
            raise GeometryError(f"{name}: {exc}") from None
    return out


def _needed(ctx, value, name, why):
    """*value* of a parameter only some kinds/modes need (so not `_require`d)."""
    if value is None:
        raise input_error(GeometryError(
            f"{ctx.command.command_id} requires parameter {name!r} {why}"))
    return value


def _check_points(points, name, minimum):
    if len(points) < minimum:
        raise GeometryError(f"{name} needs at least {minimum} points; got {len(points)}")
    for i in range(1, len(points)):
        if (points[i] - points[i - 1]).Length < 1e-7:
            raise GeometryError(f"{name}: points {i} and {i + 1} coincide")


def _shape(obj):
    """`obj`'s shape in its parents' frame. BUG-3686/3687: an assembly component (an App::Link) has no Shape
    property; its linked part's shape with the link's placement is the same thing."""
    shape = getattr(obj, "Shape", None)
    if shape is None and obj.isDerivedFrom("App::Link"):
        import Part  # noqa: PLC0415

        shape = Part.getShape(obj, "", needSubElement=False, transform=True)
    return shape


def _element(obj, subname):
    shape = _shape(obj)
    if shape is None or shape.isNull():
        raise ValueError(f"{obj.Name} has no shape")
    if not subname:
        return shape
    try:
        return shape.getElement(subname)
    except Exception:  # noqa: BLE001 - OCC/Part raise several types for a bad index
        raise ValueError(f"{obj.Name} has no {subname}") from None


def _resolve(ctx, text, kinds=("Edge", "Face", "Vertex")):
    name, subname = parse_ref(text, kinds)
    obj = _object(ctx, name)
    try:
        _element(obj, subname)
    except ValueError as exc:
        raise GeometryError(f"{ctx.command.command_id}: {exc}") from None
    return obj, subname


def _vertices_points(links):
    points = []
    for obj, subs in links:
        for s in subs:
            points.append(_element(obj, s).Point)
    return points


def _proxy_view(obj):
    if getattr(obj, "ViewObject", None) is not None:
        obj.ViewObject.Proxy = 0


class _Proxy:
    def __init__(self, obj):
        obj.Proxy = self

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        remember(obj)

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


# ------------------------------------------------------------------ CREATE


def feature_tangents(obj):
    """BUG-2499: (start, end) tangent directions stored on an interpolating CurveFeature; None where not given."""
    return getattr(obj, "StartTangent", None), getattr(obj, "EndTangent", None)


def spline_curve(mode, points, degree, closed, knots=(), mults=(), weights=(), tangents=(None, None)):
    """The B-spline of a spline CurveFeature; explicit *knots*/*mults* come from CAD.CURVE.EDIT or CREATE,
    *weights* (one per pole, D5) make it rational; *tangents* (start, end) fix the end directions of an
    interpolation (BUG-2499)."""
    import Part  # noqa: PLC0415

    curve = Part.BSplineCurve()
    if mode == "poles" and knots:
        curve.buildFromPolesMultsKnots(list(points), list(mults), list(knots), bool(closed), int(degree))
    elif mode == "poles":
        curve.buildFromPoles(list(points), bool(closed), int(degree))
    elif any(t is not None for t in tangents):
        zero = type(points[0])(0, 0, 0)
        ends = []
        for end, t in zip(("start", "end"), tangents):
            if t is not None and t.Length < 1e-12:
                raise ValueError(f"the {end} tangent is a zero vector; give it a direction")
            ends.append(zero if t is None else t * (1.0 / t.Length))
        vectors = [ends[0]] + [zero] * (len(points) - 2) + [ends[1]]
        flags = [tangents[0] is not None] + [False] * (len(points) - 2) + [tangents[1] is not None]
        curve.interpolate(Points=list(points), PeriodicFlag=bool(closed), Tangents=vectors, TangentFlags=flags)
    else:
        curve.interpolate(Points=list(points), PeriodicFlag=bool(closed))
    if weights and mode == "poles":
        for index, weight in enumerate(weights, 1):
            curve.setWeight(index, float(weight))
    return curve


#: BUG-2310: a closed curve whose points all lie this close (mm) to one plane is put exactly on it, so a loft
#: or pad cap on it is a valid face (points rounded to 6 decimals lie up to about 1e-6 mm off their plane).
#: BUG-3534: points rounded to 4 decimals lie up to 8.7e-5 mm off (Mavic arm sections in oblique planes, an
#: uncapped invalid loft), to 3 decimals 8.7e-4 mm: up to 1e-3 mm, but never more than 1e-4 of the curve's size.
PLANAR_SNAP_MM = 1e-3
PLANAR_SNAP_FLOOR_MM = 1e-5
PLANAR_SNAP_SHARE = 1e-4


def planar_snap(points, tolerance=None):
    """*points* (Vectors) projected onto their best-fit plane (Newell normal through the centroid) when none
    is further than *tolerance* from it (by default `PLANAR_SNAP_MM`, at most `PLANAR_SNAP_SHARE` of the points'
    extent but never under `PLANAR_SNAP_FLOOR_MM`); otherwise (or when they are already flat) unchanged."""
    points = list(points)
    if len(points) < 3:
        return points
    n = len(points)
    if tolerance is None:
        extent = max(max(p[i] for p in points) - min(p[i] for p in points) for i in range(3))
        tolerance = min(PLANAR_SNAP_MM, max(PLANAR_SNAP_FLOOR_MM, PLANAR_SNAP_SHARE * extent))
    centre = [sum(p[i] for p in points) / n for i in range(3)]
    normal = [0.0, 0.0, 0.0]
    for p, q in zip(points, points[1:] + points[:1]):
        normal[0] += (p[1] - q[1]) * (p[2] + q[2])
        normal[1] += (p[2] - q[2]) * (p[0] + q[0])
        normal[2] += (p[0] - q[0]) * (p[1] + q[1])
    length = sum(x * x for x in normal) ** 0.5
    if length == 0.0:
        return points
    normal = [x / length for x in normal]
    off = [sum((p[i] - centre[i]) * normal[i] for i in range(3)) for p in points]
    if not 1e-9 < max(abs(d) for d in off) <= tolerance:  # already flat (well inside OCCT's 1e-7), or not planar
        return points
    return [type(p)(*(p[i] - d * normal[i] for i in range(3))) for p, d in zip(points, off)]


def build_curve(kind, mode, points, degree, closed, face=None, direction="u", parameter=0.5,
                knots=(), mults=(), weights=(), tangents=(None, None)):
    """The shape of a CurveFeature (spline/polyline from points, or an iso curve)."""
    import Part  # noqa: PLC0415

    if closed and kind != "iso":
        points = planar_snap(points)  # BUG-2310
    if kind == "iso":
        u0, u1, v0, v1 = face.ParameterRange
        surface = face.Surface
        if direction == "u":
            curve, (a, b) = surface.uIso(u0 + parameter * (u1 - u0)), (v0, v1)
        else:
            curve, (a, b) = surface.vIso(v0 + parameter * (v1 - v0)), (u0, u1)
        edge = Part.Edge(curve, a, b)
        clipped = edge.common(face)
        if not clipped.Edges:
            raise ValueError(f"the {direction}={parameter:g} iso curve does not cross the face")
        return Part.makeCompound(clipped.Edges) if len(clipped.Edges) > 1 else clipped.Edges[0]
    if kind == "polyline":
        pts = list(points) + ([points[0]] if closed else [])
        return Part.makePolygon(pts)
    return spline_curve(mode, points, degree, closed, knots, mults, weights, tangents).toShape()


class CurveFeature(_Proxy):
    """FeaturePython: a spline/polyline through linked vertices or stored points, or an iso curve."""

    @staticmethod
    def setup(obj, kind, mode, points=(), vertices=(), degree=3, closed=False, face=None,
              direction="u", parameter=0.5):
        obj.addProperty("App::PropertyString", "Kind", "Curve", "spline, polyline or iso")
        obj.addProperty("App::PropertyString", "Mode", "Curve", "interpolate or poles")
        obj.addProperty("App::PropertyVectorList", "Points", "Curve", "Points or poles (when no Vertices)")
        obj.addProperty("App::PropertyLinkSubList", "Vertices", "Curve", "Vertices the curve passes through")
        obj.addProperty("App::PropertyInteger", "Degree", "Curve", "Degree of a pole spline")
        obj.addProperty("App::PropertyBool", "Closed", "Curve")
        obj.addProperty("App::PropertyLinkSub", "Face", "Curve", "Face of an iso curve")
        obj.addProperty("App::PropertyString", "Direction", "Curve", "u or v (iso curve)")
        obj.addProperty("App::PropertyFloat", "Parameter", "Curve",
                        "Iso parameter, 0..1 across the face's parameter range")
        obj.Kind, obj.Mode, obj.Degree, obj.Closed = kind, mode, int(degree), bool(closed)
        obj.Points = list(points)
        if vertices:
            obj.Vertices = list(vertices)
        if face is not None:
            obj.Face = face
        obj.Direction, obj.Parameter = direction, float(parameter)
        CurveFeature(obj)

    @followed("Face")
    def execute(self, obj):
        face = None
        if obj.Kind == "iso":
            if obj.Face is None:
                return
            face = _element(obj.Face[0], obj.Face[1][0])
            points = ()
        else:
            points = _vertices_points(obj.Vertices) if obj.Vertices else list(obj.Points)
            for i in range(1, len(points) if obj.Mode != "poles" else 0):
                if (points[i] - points[i - 1]).Length < 1e-7:
                    raise ValueError(f"curve points {i} and {i + 1} coincide")
            if obj.Mode == "poles" and getattr(obj, "MatchLinks", ""):
                from .style_spline import relinked_poles  # noqa: PLC0415 - BUG-951 linked end matches

                FoamApp = _foamcad()
                poles = relinked_poles(obj, [(p.x, p.y, p.z) for p in points], obj.Degree,
                                       list(getattr(obj, "Knots", ())), list(getattr(obj, "Mults", ())))
                points = [FoamApp.Vector(*p) for p in poles]
        obj.Shape = build_curve(obj.Kind, obj.Mode, points, obj.Degree, obj.Closed, face,
                                obj.Direction, obj.Parameter, getattr(obj, "Knots", ()),
                                getattr(obj, "Mults", ()), getattr(obj, "Weights", ()),
                                feature_tangents(obj) if obj.Mode == "interpolate" else (None, None))


def _helix(ctx, params):
    FoamApp = _foamcad()
    radius = to_mm(_needed(ctx, params.get("radius"), "radius", "for a helix"))
    pitch = to_mm(_needed(ctx, params.get("pitch"), "pitch", "for a helix"))
    height = to_mm(_needed(ctx, params.get("height"), "height", "for a helix"))
    if radius <= 0 or pitch <= 0 or height <= 0:
        raise GeometryError("helix radius, pitch and height must be greater than zero")
    taper = to_deg(params["angle"]) if "angle" in params else 0.0
    if not -90.0 < taper < 90.0:
        raise GeometryError("helix angle (taper) must be between -90 and 90 degrees")
    from .features import _place_axis  # noqa: PLC0415

    axis = _place_axis(params.get("axis", "Z"))
    base = FoamApp.Vector(0, 0, 0)
    if params.get("position") is not None:
        base = _points([params.get("position")], "position")[0]
    obj = _doc(ctx).addObject("Part::Helix", params.get("name", "Helix"))
    obj.Radius, obj.Pitch, obj.Height, obj.Angle = radius, pitch, height, taper
    obj.LocalCoord = 1 if params.get("left_handed") else 0
    obj.Placement = FoamApp.Placement(base, FoamApp.Rotation(FoamApp.Vector(0, 0, 1), axis))
    return obj


def fit_spline(wire, pole_count):
    """(curve, report): a cubic B-spline of *pole_count* poles fitted to *wire* by least squares.

    The poles are not points on the source: the source is sampled by arc
    length, the poles solve the least-squares problem (an open fit keeps its
    end points) and the sample parameters are corrected by projection
    FIT_PASSES times. The report gives the sampled deviation both ways.
    """
    import numpy  # noqa: PLC0415
    import Part  # noqa: PLC0415

    Vector = _foamcad().Vector
    closed = wire.isClosed()
    samples = wire.discretize(Number=FIT_SAMPLES + (1 if closed else 0))
    if closed:
        samples = samples[:-1]
    target = numpy.array([_t(v) for v in samples])
    # A unit circle carries the knots; the basis is linear in the poles.
    seed = [Vector(math.cos(a), math.sin(a), 0.0)
            for a in (2 * math.pi * i / pole_count for i in range(pole_count))]
    base = Part.BSplineCurve()
    base.buildFromPoles(seed, closed, 3)
    first, last = base.FirstParameter, base.LastParameter
    span = last - first
    params = [first + span * i / (len(samples) if closed else len(samples) - 1) for i in range(len(samples))]
    curve = base
    for _ in range(FIT_PASSES):
        basis = numpy.zeros((len(params), pole_count))
        origin = numpy.array([_t(base.value(u)) for u in params])
        for j in range(pole_count):
            probe = base.copy()
            probe.setPole(j + 1, seed[j] + Vector(1.0, 0.0, 0.0))
            basis[:, j] = numpy.array([probe.value(u).x for u in params]) - origin[:, 0]
        if closed:
            poles = numpy.linalg.lstsq(basis, target, rcond=None)[0]
        else:
            ends = numpy.outer(basis[:, 0], target[0]) + numpy.outer(basis[:, -1], target[-1])
            inner = numpy.linalg.lstsq(basis[:, 1:-1], target - ends, rcond=None)[0]
            poles = numpy.vstack([target[0], inner, target[-1]])
        curve = Part.BSplineCurve()
        curve.buildFromPoles([Vector(*p) for p in poles], closed, 3)
        params = [curve.parameter(v) for v in samples]
        if not closed:
            params[0], params[-1] = first, last
    edge = curve.toShape()
    measure = wire.discretize(Number=FIT_MEASURE_SAMPLES)
    forward = max((curve.value(curve.parameter(v)) - v).Length for v in measure)
    backward = max(wire.distToShape(Part.Vertex(v))[0] for v in edge.discretize(Number=FIT_MEASURE_SAMPLES))
    return curve, {"pole_count": pole_count, "degree": 3, "closed": closed, "source_samples": len(samples),
                   "measure_samples": FIT_MEASURE_SAMPLES, "passes": FIT_PASSES, "evidence": "bidirectional_sampled",
                   "source_to_fit_mm": round(forward, 6), "fit_to_source_mm": round(backward, 6),
                   "max_deviation_mm": round(max(forward, backward), 6)}


def _fit(ctx, params):
    """The CurveFeature of a CAD.CURVE.CREATE spline fitted to the edge or wire named by `fit`."""
    if params.get("kind", "").lower() != "spline":
        raise GeometryError("fit makes a spline; a polyline takes points or vertices")
    for key in ("degree", "closed"):
        if params.get(key) is not None:
            raise GeometryError(f"a fit is a cubic spline that is closed exactly when its source is; "
                                f"drop {key!r}")
    count = params.get("pole_count")
    if count is None:
        raise GeometryError("a fit needs pole_count (the number of poles to fit)")
    if isinstance(count, bool) or not isinstance(count, int) or not FIT_POLES[0] <= count <= FIT_POLES[1]:
        raise GeometryError(f"pole_count must be an integer {FIT_POLES[0]}..{FIT_POLES[1]}; got {count!r}")
    tolerance = None
    if params.get("tolerance") is not None:
        try:
            tolerance = to_mm(params["tolerance"])
        except UnitError as exc:
            raise GeometryError(f"tolerance: {exc}") from None
        if tolerance <= 0:
            raise GeometryError("tolerance must be greater than zero")
    source = str(params["fit"])
    obj, sub = _resolve(ctx, source, ("Edge",))
    shape = _element(obj, sub)
    wires = [_foamcad_part().Wire(shape)] if sub else shape.Wires
    if len(wires) != 1 or (not sub and len(shape.Edges) != len(wires[0].Edges)):
        raise GeometryError(f"fit needs one edge or an object with one wire; {source} has "
                            f"{len(shape.Wires)} wires and {len(shape.Edges)} edges")
    wire = wires[0]
    if wire.Length < 1e-6:
        raise GeometryError(f"fit: {source} has no length")
    try:
        curve, report = fit_spline(wire, count)
    except Exception as exc:  # noqa: BLE001 - OCC/numpy refuse some inputs
        raise GeometryError(f"CAD.CURVE.CREATE: the fit to {source} failed: {exc}") from None
    report.update(source=source, tolerance_mm=tolerance)
    if tolerance is not None and report["max_deviation_mm"] > tolerance:
        raise GeometryError(f"the {count}-pole fit to {source} deviates {report['max_deviation_mm']:g} mm, "
                            f"over the tolerance {tolerance:g} mm; raise pole_count or the tolerance")
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "Spline"))
    CurveFeature.setup(obj, "spline", "poles", points=curve.getPoles(), degree=3, closed=report["closed"])
    _proxy_view(obj)
    ctx.artifacts.append(OperationArtifact(kind="curve_fit", payload=report))
    return obj


def _foamcad_part():
    import Part  # noqa: PLC0415

    return Part


def _weights_list(value, count, name="weights"):
    """*value* as a list of *count* positive floats (a length-1 list is repeated)."""
    if not isinstance(value, (list, tuple)) or not value:
        raise GeometryError(f"{name} must be a list of positive numbers")
    out = []
    for w in value:
        try:
            w = float(to_scalar(w, bare_ok=True))
        except UnitError as exc:
            raise GeometryError(f"{name}: {exc}") from None
        if not w > 0.0 or w > 1e6:
            raise GeometryError(f"every weight must be greater than 0 (and at most 1e6); got {w:g}")
        out.append(w)
    if len(out) == 1 and count != 1:
        out = out * count
    if len(out) != count:
        raise GeometryError(f"{name} lists {len(out)} values for {count} poles; give one per pole")
    return out


def _advanced_definition(params, points, degree):
    """(knots, mults, weights) a pole spline asks for through CREATE's Advanced inputs; () when not given."""
    knots, mults = params.get("knots"), params.get("mults")
    if (knots is None) != (mults is None):
        raise GeometryError("knots and mults go together: give both, or neither for a clamped uniform spline")
    if knots is not None:
        if (not isinstance(knots, (list, tuple)) or not isinstance(mults, (list, tuple))
                or len(knots) != len(mults) or len(knots) < 2):
            raise GeometryError("knots and mults must be lists of the same length (at least 2)")
        try:
            knots = [float(to_scalar(k, bare_ok=True)) for k in knots]
        except UnitError as exc:
            raise GeometryError(f"knots: {exc}") from None
        if any(b <= a for a, b in zip(knots, knots[1:])):
            raise GeometryError(f"knots must be strictly increasing; got {knots}")
        if not all(isinstance(m, int) and not isinstance(m, bool) and 1 <= m <= degree + 1 for m in mults):
            raise GeometryError(f"every multiplicity must be an integer 1..{degree + 1} (degree + 1)")
        mults = list(mults)
        if sum(mults) != len(points) + degree + 1:
            raise GeometryError(f"multiplicities sum to {sum(mults)}; a degree-{degree} spline of "
                                f"{len(points)} poles needs {len(points) + degree + 1}")
    weights = params.get("weights")
    weights = _weights_list(weights, len(points)) if weights is not None else []
    return list(knots or ()), list(mults or ()), weights


def _attach_definition(obj, knots, mults, weights):
    """Store explicit knots / multiplicities / weights on a spline feature (properties added on demand)."""
    for prop, kind, tip, value in (
            ("Knots", "App::PropertyFloatList", "Knot values of a pole spline", knots),
            ("Mults", "App::PropertyIntegerList", "Knot multiplicities of a pole spline", mults),
            ("Weights", "App::PropertyFloatList", "Pole weights of a rational spline (empty: all 1)", weights)):
        if not hasattr(obj, prop):
            if not value:
                continue
            obj.addProperty(kind, prop, "Curve", tip)
        setattr(obj, prop, list(value))


#: BUG-2499: optional end directions of a spline through points or vertices.
TANGENT_KEYS = ("start_tangent", "end_tangent")


def _tangent(value, name):
    """*value* ([x, y, z] numbers) as a non-zero Vector, or None when not given."""
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise GeometryError(f"{name} must be a direction [x, y, z]")
    try:
        vector = _foamcad().Vector(*(to_scalar(c, bare_ok=True) for c in value))
    except UnitError as exc:
        raise GeometryError(f"{name}: {exc}") from None
    if vector.Length < 1e-12:
        raise GeometryError(f"{name} is a zero vector; give the direction the curve should take, e.g. [1, 0, 0]")
    return vector


def set_tangent(obj, prop, tangent) -> None:
    """BUG-2499: give a spline feature its `StartTangent` / `EndTangent` (added when missing; BUG-2498 relations too)."""
    if prop not in obj.PropertiesList:
        obj.addProperty("App::PropertyVector", prop, "Curve", "End direction of the interpolation")
    setattr(obj, prop, tangent)


def curve_create(ctx: HandlerContext) -> None:
    """CAD.CURVE.CREATE (SM-12): spline, polyline, helix or iso curve."""
    params = ctx.command.params
    kind = str(_require(ctx, "kind")).lower()
    if kind not in CURVE_KINDS:
        raise input_error(GeometryError(
            f"kind {kind!r} is not supported; use spline, polyline, helix or iso"))
    doc = _doc(ctx)
    if kind == "helix":
        obj = _helix(ctx, params)
    elif params.get("fit") is not None:
        given = [k for k in ("points", "poles", "vertices") + TANGENT_KEYS if params.get(k) is not None]
        if given:
            raise GeometryError(f"fit takes its shape from the source; drop {given}")
        obj = _fit(ctx, params)
    elif kind in ("spline", "polyline"):
        for key in ("pole_count", "tolerance"):
            if params.get(key) is not None:
                raise GeometryError(f"{key} applies to a fit; give fit as the edge or curve to fit")
        given = [k for k in ("points", "poles", "vertices") if params.get(k) is not None]
        if len(given) != 1:
            raise GeometryError(f"a {kind} needs exactly one of points, poles or vertices; got {given or 'none'}")
        source = given[0]
        if source == "poles" and kind != "spline":
            raise GeometryError("poles define a spline; a polyline takes points or vertices")
        if params.get("degree") is not None and source != "poles":
            raise GeometryError("degree applies to a pole spline; interpolation through points is cubic")
        closed = bool(params.get("closed", False))
        degree = int(params.get("degree", 3))
        advanced = [k for k in ("weights", "knots", "mults") if params.get(k) is not None]
        if advanced and source != "poles":
            raise GeometryError(f"{', '.join(advanced)} apply to a spline built from poles")
        tangents = [_tangent(params.get(k), k) for k in TANGENT_KEYS]
        if any(t is not None for t in tangents):
            if kind != "spline" or source == "poles":
                raise GeometryError("start_tangent / end_tangent apply to a spline through points or vertices; a "
                                    "pole spline leaves along its first pole leg, a polyline along its first segment")
            if closed:
                raise GeometryError("a closed spline has no start or end; drop start_tangent / end_tangent")
        vertices = []
        if source == "vertices":
            refs = params.get("vertices")
            if not isinstance(refs, (list, tuple)):
                raise GeometryError("vertices must be a list of 'Object.VertexN' references")
            for ref in refs:
                o, s = _resolve(ctx, ref, ("Vertex",))
                if not s:
                    raise GeometryError(f"vertex reference {ref!r} needs a VertexN subelement")
                vertices.append((o, s))
            points = [_element(o, s).Point for o, s in vertices]
        else:
            points = _points(params.get(source), source)
        # Repeated poles are legitimate (a cusp, a zero end tangent); repeated points are not.
        if source != "poles":
            _check_points(points, source, 2)
        if len(points) < 2:
            raise GeometryError(f"{source} needs at least 2 points; got {len(points)}")
        if source == "poles":
            if not 1 <= degree <= 25:
                raise GeometryError(f"degree {degree} must be 1..25")
            if len(points) < degree + 1:
                raise GeometryError(f"a degree-{degree} spline needs at least {degree + 1} poles; got {len(points)}")
        if closed and len(points) < 3:
            raise GeometryError("a closed curve needs at least 3 points")
        if closed and (points[0] - points[-1]).Length < 1e-7:
            raise GeometryError("a closed curve lists each point once; drop the repeated last point")
        if kind == "polyline" and source == "points":
            obj = doc.addObject("Part::Polygon", params.get("name", "Polyline"))
            obj.Nodes, obj.Close = points, closed
        else:
            mode = "poles" if source == "poles" else "interpolate"
            knots, mults, weights = _advanced_definition(params, points, degree) if advanced else ([], [], [])
            try:
                build_curve(kind, mode, points, degree, closed, knots=knots, mults=mults, weights=weights,
                            tangents=tangents)
            except Exception as exc:  # noqa: BLE001 - OCC refuses some point sets
                raise GeometryError(f"CAD.CURVE.CREATE: the {kind} cannot be built: {exc}") from None
            obj = doc.addObject("Part::FeaturePython", params.get("name", kind.capitalize()))
            CurveFeature.setup(obj, kind, mode, points=[] if vertices else points,
                               vertices=vertices, degree=degree, closed=closed)
            if advanced:
                _attach_definition(obj, knots, mults, weights)
            for prop, tangent in zip(("StartTangent", "EndTangent"), tangents):
                if tangent is not None:  # BUG-2499: kept on the feature, bindable as e.g. EndTangent.x
                    set_tangent(obj, prop, tangent)
            _proxy_view(obj)
    elif kind == "iso":
        face_obj, face_sub = _resolve(ctx, _needed(ctx, params.get("face"), "face", "for an iso curve"),
                                      ("Face",))
        if not face_sub:
            raise GeometryError("face must name a face, e.g. 'Body.Face3'")
        direction = str(params.get("direction", "u")).lower()
        if direction not in ISO_DIRECTIONS:
            raise GeometryError(f"direction {direction!r} must be u or v")
        try:
            parameter = to_scalar(params.get("parameter", 0.5), bare_ok=True)
        except UnitError as exc:
            raise GeometryError(f"parameter: {exc}") from None
        if not 0.0 <= parameter <= 1.0:
            raise GeometryError(f"parameter {parameter} must be within 0..1 of the face's range")
        try:
            build_curve("iso", "", (), 0, False, _element(face_obj, face_sub), direction, parameter)
        except ValueError as exc:
            raise GeometryError(f"CAD.CURVE.CREATE: {exc}") from None
        obj = doc.addObject("Part::FeaturePython", params.get("name", "IsoCurve"))
        CurveFeature.setup(obj, "iso", "", face=(face_obj, [face_sub]), direction=direction,
                           parameter=parameter)
        _proxy_view(obj)
    _recompute(ctx, obj)
    _record(ctx, obj)


# ----------------------------------------------------------------- PROJECT


def _faces(links, world=False):
    faces = []
    for obj, subs in links:
        names = [s for s in subs if s]
        shape = _world_shape(obj, _shape(obj)) if world else _shape(obj)
        faces += [shape.getElement(s) for s in names] if names else list(shape.Faces)
    return faces


def _world_shape(obj, shape):
    """BUG-2491: `shape` (in `obj`'s Shape frame) in world coordinates, for ``frame="world"``."""
    from .partdesign import to_world  # noqa: PLC0415

    return to_world(obj, shape)


def project(source_shape, faces, mode, direction, near_only=False, one_way=False):
    """(projected edges, coverage 0..1, missed spans) of *source_shape* on *faces*. ``near_only`` keeps, in
    direction mode, only the edges the line of sight reaches first (BUG-3810: a circle projected onto a
    cylinder landed on its near and far sides, and a single cylinder face cannot be named to keep one).
    ``one_way`` (OD-2, D-B039-5): only what lies ahead of the source along ``direction``; OCCT's parallel
    projection runs both ways, so Flip changed nothing."""
    import Part  # noqa: PLC0415

    edges = source_shape.Edges
    if not edges or not faces:
        raise ValueError("the projection needs source edges and target faces")
    target = Part.makeCompound(faces)
    wires = Part.sortEdges(edges)
    reach = (source_shape.BoundBox.DiagonalLength + target.BoundBox.DiagonalLength) * 2.0 + 1.0
    tolerance = 1e-4 * max(1.0, target.BoundBox.DiagonalLength)
    if mode == "direction":
        result = [e for w in wires for e in target.makeParallelProjection(Part.Wire(w), direction).Edges]
        if one_way:
            result = [e for e in result if _ahead(e, source_shape, direction, reach, tolerance)]
        if near_only:
            result = [e for e in result if not _behind(e, target, direction, reach, tolerance)] or result
    else:
        result = list(target.project(edges).Edges)
    # Coverage: does each sample along the source land on a target face?
    lengths = [e.Length for e in edges]
    total = sum(lengths) or 1.0
    fractions, hits, done = [], [], 0.0
    for edge, length in zip(edges, lengths):
        count = max(2, round(COVERAGE_SAMPLES * length / total))
        for i, point in enumerate(edge.discretize(Number=count)):
            fractions.append((done + length * i / (count - 1)) / total)
            if mode == "direction":
                ray = Part.makeLine(point - direction * (tolerance if one_way else reach), point + direction * reach)
                hits.append(ray.distToShape(target)[0] <= tolerance)
            else:
                info = target.distToShape(Part.Vertex(point))[2]
                hits.append(bool(info) and info[0][0] == "Face")
        done += length
    coverage = sum(hits) / float(len(hits))
    return result, coverage, missed_spans(fractions, hits)


def _ahead(edge, source_shape, direction, reach, tolerance) -> bool:
    """OD-2: whether ``edge`` (at its middle) lies ahead of the source along ``direction``: looking back from it
    the line meets the source curve."""
    import Part  # noqa: PLC0415

    middle = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2)
    unit = direction * (1.0 / direction.Length)
    back = Part.makeLine(middle + unit * tolerance, middle - unit * reach)
    return back.distToShape(source_shape)[0] <= 10.0 * tolerance


def _behind(edge, target, direction, reach, tolerance) -> bool:
    """Whether a target face lies between ``edge`` (at its middle) and the source, looking back along
    ``direction``: the edge is on a far side."""
    import Part  # noqa: PLC0415

    middle = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2)
    unit = direction * (1.0 / direction.Length)  # a copy: Vector.normalize() would change the caller's
    start = middle - unit * max(100.0 * tolerance, 1e-3)
    if (start - middle).Length <= 0.0:
        return False
    return target.distToShape(Part.makeLine(start, middle - unit * reach))[0] <= tolerance


class ProjectedCurveFeature(_Proxy):
    """FeaturePython: Source edges projected onto Targets faces (SM-13)."""

    @staticmethod
    def setup(obj, source, targets, mode, direction, world=False):
        obj.addProperty("App::PropertyLinkSub", "Source", "Projection", "Curve or edge to project")
        obj.addProperty("App::PropertyLinkSubList", "Targets", "Projection",
                        "Faces to project onto (an object with no face listed means all its faces)")
        obj.addProperty("App::PropertyString", "Mode", "Projection", "direction or normal")
        obj.addProperty("App::PropertyVector", "Direction", "Projection", "Projection direction")
        obj.addProperty("App::PropertyFloat", "Coverage", "Result",
                        "Fraction of the source that lands on the targets", 1)
        obj.addProperty("App::PropertyStringList", "MissedSpans", "Result",
                        "Source fractions that miss the targets", 1)
        obj.Source, obj.Targets, obj.Mode, obj.Direction = source, targets, mode, direction
        # BUG-3810: only new projections keep the near side alone, so older ones replay unchanged
        obj.addProperty("App::PropertyBool", "NearSideOnly", "Projection",
                        "direction mode: keep only the curves the line of sight reaches first")
        obj.NearSideOnly = True
        # OD-2: only new projections go one way along Direction, so older ones replay unchanged
        obj.addProperty("App::PropertyBool", "OneWay", "Projection",
                        "direction mode: project only forward along Direction (Flip reverses it)")
        obj.OneWay = True
        if world:  # BUG-2491: only a frame="world" projection has it, so older ones replay unchanged
            obj.addProperty("App::PropertyString", "Frame", "Projection",
                            "world: Direction is a world direction and source and targets are taken to the world")
            obj.Frame = "world"
        ProjectedCurveFeature(obj)

    @followed("Source")
    def execute(self, obj):
        if obj.Source is None:
            return
        import Part  # noqa: PLC0415

        src_obj, subs = obj.Source
        shape = _element(src_obj, subs[0] if subs and subs[0] else "")
        world = "Frame" in obj.PropertiesList and obj.Frame == "world"
        if world:
            shape = _world_shape(src_obj, shape)
        edges, coverage, spans = project(shape, _faces(obj.Targets, world), obj.Mode, obj.Direction,
                                         near_only=bool(getattr(obj, "NearSideOnly", False)),
                                         one_way=bool(getattr(obj, "OneWay", False)))
        obj.Coverage = coverage
        obj.MissedSpans = [f"{a:.4f}..{b:.4f}" for a, b in spans]
        if not edges:
            raise ValueError(f"{src_obj.Name} misses every target face")
        out = Part.makeCompound(edges)
        if world:
            from .partdesign import result_from_world  # noqa: PLC0415

            out = result_from_world(obj, out)
        obj.Shape = out


def curve_project(ctx: HandlerContext) -> None:
    """CAD.CURVE.PROJECT (SM-13): project a curve onto faces; report the parts that miss.

    A direction projection keeps the curves the line of sight reaches first
    (BUG-3810: a cylinder gave its near and far sides). Not Part::ProjectOnSurface: that takes one
    face, projects along a direction only and keeps only the nearest wire,
    so it can neither project along the normal nor report a partial miss.
    """
    params = ctx.command.params
    if str(params.get("mode", "direction")).lower() == "curve":
        from .curve_ext import curve_project_curves  # noqa: PLC0415

        return curve_project_curves(ctx)
    FoamApp = _foamcad()
    from .partdesign import frame_option  # noqa: PLC0415

    world = frame_option(params, "CAD.CURVE.PROJECT")
    src_obj, src_sub = _resolve(ctx, _require(ctx, "source"), ("Edge",))
    refs = _require(ctx, "targets")
    if isinstance(refs, str):
        refs = [refs]
    if not isinstance(refs, (list, tuple)) or not refs:
        raise GeometryError("targets must list faces ('Body.Face3') or objects")
    targets = []
    for ref in refs:
        o, s = _resolve(ctx, ref, ("Face",))
        if o is src_obj:
            raise GeometryError("a curve cannot be projected onto its own object")
        targets.append((o, s))
    mode = str(params.get("mode", "direction")).lower()
    if mode not in PROJECT_MODES:
        raise GeometryError(f"mode {mode!r} must be direction or normal")
    direction = FoamApp.Vector(0, 0, -1)
    if mode == "direction":
        from .features import _place_axis  # noqa: PLC0415

        direction = _place_axis(_needed(ctx, params.get("direction"), "direction", "in direction mode"))
    shape = _element(src_obj, src_sub)
    faces = _faces([(o, [s]) for o, s in targets], world)
    if world:
        shape = _world_shape(src_obj, shape)
    if not shape.Edges:
        raise GeometryError(f"{src_obj.Name} has no edges to project")
    if not faces:
        raise GeometryError("the targets have no faces")
    try:
        edges, coverage, spans = project(shape, faces, mode, direction, near_only=True, one_way=True)
    except Exception as exc:  # noqa: BLE001 - OCC projection failures
        raise GeometryError(f"CAD.CURVE.PROJECT: the projection failed: {exc}") from None
    if not edges:
        raise GeometryError(f"CAD.CURVE.PROJECT: {src_obj.Name} misses every target face "
                            f"along the {mode} projection; nothing was projected"
                            + ("; the targets are behind it: Flip the direction" if mode == "direction" and
                               project(shape, faces, mode, -direction, near_only=True, one_way=True)[0] else ""))
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "ProjectedCurve"))
    ProjectedCurveFeature.setup(obj, (src_obj, [src_sub] if src_sub else []),
                                [(o, s) for o, s in targets], mode, direction, world)
    _proxy_view(obj)
    _recompute(ctx, obj)
    _record(ctx, obj)
    if spans:
        ctx.warnings.append(f"CAD.CURVE.PROJECT: {round((1 - coverage) * 100)}% of {src_obj.Name} "
                            f"misses the targets ({len(spans)} span(s)); only the rest was projected")
    ctx.artifacts.append(OperationArtifact(kind="curve_projection", payload={
        "object": obj.Name, "source": src_obj.Name + (f".{src_sub}" if src_sub else ""),
        "mode": mode, "coverage": round(coverage, 4), "missed_spans": spans,
        "edges": len(obj.Shape.Edges)}))


# --------------------------------------------------------------- INTERSECT


def station_sections(shape, axis, stations):
    """Per station: the edges where the plane {x . axis = station} cuts *shape*."""
    import Part  # noqa: PLC0415
    from FoamApp import Vector  # noqa: PLC0415

    box = shape.BoundBox
    size = box.DiagonalLength + 1.0
    centre = box.Center
    out = []
    for s in stations:
        origin = centre - axis * (centre.dot(axis) - s)
        plane = Part.Plane(origin, Vector(axis)).toShape(-size, size, -size, size)
        out.append(list(shape.section(plane).Edges))
    return out


class IntersectionFeature(_Proxy):
    """FeaturePython: the intersection curves of two linked faces or objects (SM-14)."""

    @staticmethod
    def setup(obj, a, b):
        obj.addProperty("App::PropertyLinkSub", "A", "Intersection")
        obj.addProperty("App::PropertyLinkSub", "B", "Intersection")
        obj.A, obj.B = a, b
        IntersectionFeature(obj)

    @followed("A", "B")
    def execute(self, obj):
        if obj.A is None or obj.B is None:
            return
        shapes = [_element(o, s[0] if s and s[0] else "") for o, s in (obj.A, obj.B)]
        result = shapes[0].section(shapes[1])
        if not result.Edges:
            raise ValueError(f"{obj.A[0].Name} and {obj.B[0].Name} do not intersect")
        obj.Shape = result


class StationSectionsFeature(_Proxy):
    """FeaturePython: sections of Source by planes normal to Axis at Stations (SM-14)."""

    @staticmethod
    def setup(obj, source, axis, stations):
        obj.addProperty("App::PropertyLink", "Source", "Stations")
        obj.addProperty("App::PropertyVector", "Axis", "Stations", "Station planes are normal to this")
        obj.addProperty("App::PropertyFloatList", "Stations", "Stations",
                        "Plane positions along Axis from the origin (mm)")
        obj.addProperty("App::PropertyIntegerList", "EdgeCounts", "Result", "Edges per station", 1)
        obj.Source, obj.Axis, obj.Stations = source, axis, list(stations)
        StationSectionsFeature(obj)

    def execute(self, obj):
        if obj.Source is None:
            return
        import Part  # noqa: PLC0415

        cuts = station_sections(obj.Source.Shape, obj.Axis, obj.Stations)
        obj.EdgeCounts = [len(c) for c in cuts]
        edges = [e for c in cuts for e in c]
        if not edges:
            raise ValueError(f"no station plane cuts {obj.Source.Name}")
        obj.Shape = Part.makeCompound(edges)


def curve_intersect(ctx: HandlerContext) -> None:
    """CAD.CURVE.INTERSECT (SM-14): intersection curves, or sections at stations."""
    params = ctx.command.params
    doc = _doc(ctx)
    kind = str(params.get("kind", "pair")).lower()
    if kind not in INTERSECT_KINDS:
        raise GeometryError(f"kind {kind!r} must be pair or stations")
    if kind == "pair":
        a, sa = _resolve(ctx, _needed(ctx, params.get("a"), "a", "for a pair intersection"), ("Face",))
        b, sb = _resolve(ctx, _needed(ctx, params.get("b"), "b", "for a pair intersection"), ("Face",))
        if a is b and sa == sb:
            raise GeometryError("a and b are the same; pick two different faces or objects")
        try:
            found = _element(a, sa).section(_element(b, sb)).Edges
        except Exception as exc:  # noqa: BLE001 - OCC section failures
            raise GeometryError(f"CAD.CURVE.INTERSECT: the section failed: {exc}") from None
        if not found:
            raise GeometryError(f"CAD.CURVE.INTERSECT: {params['a']} and {params['b']} do not "
                                f"intersect; no curve was created")
        if not sa and not sb:
            obj = doc.addObject("Part::Section", params.get("name", "Intersection"))
            # The stock Boolean view provider hides Base/Tool when they are
            # linked; a section curve does not consume its bodies.
            shown = (a.Visibility, b.Visibility)
            obj.Base, obj.Tool = a, b
            a.Visibility, b.Visibility = shown
        else:
            obj = doc.addObject("Part::FeaturePython", params.get("name", "Intersection"))
            IntersectionFeature.setup(obj, (a, [sa] if sa else []), (b, [sb] if sb else []))
            _proxy_view(obj)
        _recompute(ctx, obj)
        _record(ctx, obj)
        return
    target = _object(ctx, str(_needed(ctx, params.get("target"), "target", "for stations")))
    from .features import _place_axis  # noqa: PLC0415

    axis = _place_axis(params.get("axis", "X"))
    raw = _needed(ctx, params.get("stations"), "stations", "for stations")
    if not isinstance(raw, (list, tuple)) or not raw:
        raise GeometryError("stations must be a non-empty list of lengths")
    try:
        stations = [to_mm(s) for s in raw]
    except UnitError as exc:
        raise GeometryError(f"stations: {exc}") from None
    if getattr(getattr(target, "Shape", None), "isNull", lambda: True)():
        raise GeometryError(f"{target.Name} has no shape to section")
    counts = [len(c) for c in station_sections(target.Shape, axis, stations)]
    if not any(counts):
        raise GeometryError(f"CAD.CURVE.INTERSECT: no station plane cuts {target.Name}")
    obj = doc.addObject("Part::FeaturePython", params.get("name", "Stations"))
    StationSectionsFeature.setup(obj, target, axis, stations)
    _proxy_view(obj)
    _recompute(ctx, obj)
    _record(ctx, obj)
    empty = [s for s, c in zip(stations, counts) if not c]
    if empty:
        ctx.warnings.append(f"CAD.CURVE.INTERSECT: {len(empty)} station(s) miss {target.Name}: "
                            + ", ".join(f"{s:g} mm" for s in empty))
    ctx.artifacts.append(OperationArtifact(kind="station_sections", payload={
        "object": obj.Name, "target": target.Name, "axis": _t(axis), "stations_mm": stations,
        "edge_counts": counts, "empty_stations_mm": empty}))


# ------------------------------------------------------------------- BLEND


def _end_state(edge, end):
    """(point, outward tangent, curvature vector) at the 'start' or 'end' of *edge*."""
    u = edge.FirstParameter if end == "start" else edge.LastParameter
    d1 = _t(edge.derivative1At(u))
    k = curvature_vector(d1, _t(edge.derivative2At(u)))
    return _t(edge.valueAt(u)), d1, k


def _join(edge_a, end_a, edge_b, end_b):
    """gap, turning angle (deg) and relative curvature jump where A's end meets B's end."""
    pa, da, ka = _end_state(edge_a, end_a)
    pb, db, kb = _end_state(edge_b, end_b)
    ta = da if end_a == "end" else scale(da, -1.0)   # A continues past its end this way
    tb = db if end_b == "start" else scale(db, -1.0)  # B carries on from its end this way
    return norm(sub(pa, pb)), angle_deg(ta, tb), curvature_jump(ka, kb), ka, kb, pa


def _bridge_comb(bridge):
    """D5 (R2-B4): the bridge's curvature comb, for the live display of the tension."""
    from .seam_graphic import edge_comb  # noqa: PLC0415

    return edge_comb(bridge)


def curve_blend(ctx: HandlerContext) -> None:
    """CAD.CURVE.BLEND (SM-15): a G0..G2 bridge curve between two chosen edge ends."""
    params = ctx.command.params
    a, sa = _resolve(ctx, _require(ctx, "start"), ("Edge",))
    b, sb = _resolve(ctx, _require(ctx, "end"), ("Edge",))
    picked = {"start_end": _require(ctx, "start_end"), "end_end": _require(ctx, "end_end")}
    ends = []
    for key, obj, s in (("start_end", a, sa), ("end_end", b, sb)):
        if not s and len(obj.Shape.Edges) != 1:
            raise GeometryError(f"{obj.Name} has {len(obj.Shape.Edges)} edges; name one, e.g. '{obj.Name}.Edge1'")
        end = str(picked[key]).lower()
        if end not in CURVE_ENDS:
            raise GeometryError(f"{key} must be 'start' or 'end'")
        ends.append(end)
    sa, sb = sa or "Edge1", sb or "Edge1"
    if a is b and sa == sb and ends[0] == ends[1]:
        raise GeometryError("the blend starts and ends at the same edge end")
    c0, c1 = parse_continuity(params.get("continuity", "G2"))
    tension = parse_tension(params.get("tension", 1.0))
    edges = [_element(a, sa), _element(b, sb)]
    states = [_end_state(e, end) for e, end in zip(edges, ends)]
    if norm(sub(states[0][0], states[1][0])) < 1e-6:
        raise GeometryError("the two chosen edge ends coincide; there is nothing to bridge")
    for (point, d1, _k), level, ref in zip(states, (c0, c1), (params["start"], params["end"])):
        if level >= 1 and norm(d1) < 1e-9:
            raise GeometryError(f"G{level} is impossible at {ref}: the edge has no tangent at that end "
                                f"(zero first derivative); use G0 there")
    import Surface  # noqa: F401, PLC0415 - registers Surface::FeatureBlendCurve

    obj = _doc(ctx).addObject("Surface::FeatureBlendCurve", params.get("name", "BlendCurve"))
    size0, size1 = blend_sizes(ends[0], ends[1], tension)
    obj.StartEdge, obj.EndEdge = (a, [sa]), (b, [sb])
    obj.StartParameter = 0.0 if ends[0] == "start" else 1.0
    obj.EndParameter = 0.0 if ends[1] == "start" else 1.0
    obj.StartContinuity, obj.EndContinuity = c0, c1
    obj.StartSize, obj.EndSize = size0, size1
    _recompute(ctx, obj)
    bridge = obj.Shape.Edges[0] if obj.Shape.Edges else None
    if bridge is None:
        raise GeometryError("CAD.CURVE.BLEND: the blend produced no curve")
    achieved = []
    for edge, end, bend, level in ((edges[0], ends[0], "start", c0), (edges[1], ends[1], "end", c1)):
        gap, angle, jump, *_ = _join(edge, end, bridge, bend) if bend == "start" else _join(bridge, bend, edge, end)
        got = classify_join(gap, angle, jump)
        achieved.append(got)
        if CONTINUITY_ORDER.index(got) < CONTINUITY_ORDER.index(f"G{level}"):
            raise GeometryError(f"CAD.CURVE.BLEND: G{level} was requested at the {bend} but the "
                                f"bridge only reaches {got} (gap {gap:.3g} mm, angle {angle:.3g} deg, "
                                f"curvature jump {jump:.3g}); the previous revision is preserved")
    _record(ctx, obj)
    ctx.artifacts.append(OperationArtifact(kind="curve_blend", payload={
        "object": obj.Name, "requested": [f"G{c0}", f"G{c1}"], "achieved": achieved,
        "tension": list(tension), "start": f"{a.Name}.{sa}:{ends[0]}", "end": f"{b.Name}.{sb}:{ends[1]}",
        "comb": _bridge_comb(bridge)}))


# ----------------------------------------------------------------- ANALYZE


def _edge_report(edge, samples, comb=True):
    """Minimum radius (exact for circles, refined otherwise), inflections and comb samples (None if not *comb*)."""
    u0, u1 = edge.ParameterRange
    kind = type(edge.Curve).__name__

    def k_at(u):
        return curvature_vector(_t(edge.derivative1At(u)), _t(edge.derivative2At(u)))

    us = [u0 + (u1 - u0) * i / (samples - 1) for i in range(samples)]
    ks = [k_at(u) for u in us]
    mags = [norm(k) for k in ks]
    report = {"type": kind, "length": round(edge.Length, 6), "min_radius": None,
              "min_radius_at": None, "inflections": []}
    if kind == "Circle":
        u_best, k_best = (u0 + u1) / 2.0, 1.0 / edge.Curve.Radius
    elif max(mags) <= STRAIGHT:
        u_best, k_best = None, 0.0
    else:
        i = max(range(samples), key=mags.__getitem__)
        lo, hi = us[max(0, i - 1)], us[min(samples - 1, i + 1)]
        u_best, k_best = golden_max(lambda u: norm(k_at(u)), lo, hi)
        if mags[i] > k_best:
            u_best, k_best = us[i], mags[i]
    if u_best is not None and k_best > STRAIGHT:
        report["min_radius"] = round(1.0 / k_best, 6)
        report["min_radius_at"] = [round(c, 6) for c in _t(edge.valueAt(u_best))]
    threshold = max(STRAIGHT, 1e-3 * max(mags))
    for i, j in inflection_brackets(ks, threshold):
        ref = ks[i]
        u = bisect_sign(lambda x: dot(k_at(x), ref), us[i], us[j])
        report["inflections"].append([round(c, 6) for c in _t(edge.valueAt(u))])
    report["comb"] = [[round(c, 6) for c in _t(edge.valueAt(u)) + k] for u, k in zip(us, ks)] if comb else None
    return report


def _nearest_ends(edge_a, edge_b):
    best = None
    for end_a in ("start", "end"):
        for end_b in ("start", "end"):
            pa = edge_a.valueAt(edge_a.FirstParameter if end_a == "start" else edge_a.LastParameter)
            pb = edge_b.valueAt(edge_b.FirstParameter if end_b == "start" else edge_b.LastParameter)
            d = (pa - pb).Length
            if best is None or d < best[0]:
                best = (d, end_a, end_b)
    return best[1], best[2]


def edge_indexer(all_edges, tolerance=1e-6):
    """index_of(edge): the 1-based position in *all_edges* of the edge isSame() matches, or None.

    BUG-2577: a scan of every edge per lookup was quadratic -- 236 of the 260 s that Curve Analysis took on a
    6508-edge body. hashCode() buckets the edges as isSame() does (the shape and its location, not the orientation).

    BUG-2595: Part.sortEdges hands back rebuilt copies of some edges (2814 of the pavilion's join ends), which
    isSame() no longer recognises. An edge with no isSame() match is matched by its geometry instead: the same curve
    type, length, end points (either way round) and mid point, each within *tolerance* mm (coincident duplicates:
    the lowest index).
    """
    buckets = {}
    for i, e in enumerate(all_edges, 1):
        buckets.setdefault(e.hashCode(), []).append((i, e))
    cell = max(tolerance * 1000.0, 1e-9)
    by_mid = []  # built on the first rebuilt edge: {midpoint cell: [(index, signature)]}

    def cell_of(p):
        return tuple(int(math.floor(c / cell)) for c in p)

    def near(a, b):
        return all(abs(x - y) <= tolerance for x, y in zip(a, b))

    def same(a, b):
        return (a[0] == b[0] and abs(a[1] - b[1]) <= tolerance and near(a[4], b[4])
                and ((near(a[2], b[2]) and near(a[3], b[3])) or (near(a[2], b[3]) and near(a[3], b[2]))))

    def by_geometry(edge):
        if not by_mid:
            table = {}
            for i, e in enumerate(all_edges, 1):
                sig = _edge_signature(e)
                table.setdefault(cell_of(sig[4]), []).append((i, sig))
            by_mid.append(table)
        sig = _edge_signature(edge)
        cx, cy, cz = cell_of(sig[4])
        found = [i for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)
                 for i, other in by_mid[0].get((cx + dx, cy + dy, cz + dz), ()) if same(sig, other)]
        return min(found) if found else None  # coincident duplicates: the first, as a scan would find

    def index_of(edge):
        index = next((i for i, e in buckets.get(edge.hashCode(), ()) if e.isSame(edge)), None)
        return by_geometry(edge) if index is None else index

    return index_of


def _edge_signature(edge):
    """(curve type, length, start, end, mid point) of an edge, the points as (x, y, z) tuples (BUG-2595)."""
    u0, u1 = edge.ParameterRange
    return (edge.Curve.TypeId, edge.Length, _t(edge.valueAt(u0)), _t(edge.valueAt(u1)),
            _t(edge.valueAt((u0 + u1) / 2.0)))


def analyze_edges(edges, index_of, samples, tolerances):
    """The curve_analysis payload for *edges*."""
    import Part  # noqa: PLC0415

    reports = []
    comb = len(edges) * samples <= COMB_POINT_BUDGET
    for edge in edges:
        report = {"edge": index_of(edge), **_edge_report(edge, samples, comb)}
        reports.append(report)
    joins = []
    for chain in Part.sortEdges(list(edges)):
        pairs = list(zip(chain, chain[1:]))
        first, last = chain[0], chain[-1]
        if len(chain) == 1:
            if first.isClosed():
                pairs.append((first, first))
        elif Part.Wire(chain).isClosed():
            pairs.append((last, first))
        for ea, eb in pairs:
            end_a, end_b = ("end", "start") if ea is eb else _nearest_ends(ea, eb)
            gap, angle, jump, ka, kb, point = _join(ea, end_a, eb, end_b)
            joins.append({
                "edges": [index_of(ea), index_of(eb)], "point": [round(c, 6) for c in point],
                "gap": round(gap, 9), "angle_deg": round(angle, 6), "curvature_jump": round(jump, 6),
                "inflection": norm(ka) > STRAIGHT and norm(kb) > STRAIGHT and dot(ka, kb) < 0.0,
                "continuity": classify_join(gap, angle, jump, *tolerances)})
    radii = [(r["min_radius"], r["min_radius_at"], r["edge"]) for r in reports if r["min_radius"]]
    smallest = min(radii, key=lambda r: r[0]) if radii else (None, None, None)
    payload = {
        "edges": reports, "joins": joins,
        "min_radius": smallest[0], "min_radius_at": smallest[1], "min_radius_edge": smallest[2],
        "inflection_count": sum(len(r["inflections"]) for r in reports)
        + sum(1 for j in joins if j["inflection"]),
        "worst_continuity": worst(j["continuity"] for j in joins),
        "tolerances": {"gap_mm": tolerances[0], "angle_deg": tolerances[1], "curvature": tolerances[2]},
    }
    if not comb:
        payload["comb_omitted"] = (f"{len(edges)} edges x {samples} samples is over {COMB_POINT_BUDGET} "
                                   "comb points; analyze fewer edges for their combs")
    return payload


def curve_analyze(ctx: HandlerContext) -> None:
    """CAD.CURVE.ANALYZE (SM-16): min radius, inflections and join continuity (read-only)."""
    params = ctx.command.params
    target = _require(ctx, "target")
    if isinstance(target, (list, tuple)):
        return _curve_analyze_many(ctx, target, params)
    obj, subname = _resolve(ctx, target, ("Edge",))
    shape = obj.Shape
    if subname:
        if params.get("edges") is not None:
            raise GeometryError("give either target 'Object.EdgeN' or edges, not both")
        edges = [_element(obj, subname)]
    elif params.get("edges") is not None:
        # BUG-264 NEW-3: "3" (digit text) is an index too; "1 <= '3'" raised TypeError.
        indices = [int(i) for i in params.get("edges")]
        bad = [i for i in indices if not 1 <= i <= len(shape.Edges)]
        if bad:
            raise GeometryError(f"{obj.Name} has {len(shape.Edges)} edges; no edge {bad}")
        edges = [shape.Edges[i - 1] for i in indices]
    else:
        edges = list(shape.Edges)
    if not edges:
        raise GeometryError(f"{obj.Name} has no edges to analyze")
    payload = analyze_edges(edges, edge_indexer(shape.Edges), *_analysis_settings(params))
    payload["target"] = obj.Name + (f".{subname}" if subname else "")
    ctx.artifacts.append(OperationArtifact(kind="curve_analysis", payload=payload))


def _curve_analyze_many(ctx, target, params):
    """M7 D-B044-8: a list of objects and 'Object.EdgeN' references, analysed together, so the joins between
    the curves are reported too; each edge is named 'Object.EdgeN'."""
    if params.get("edges") is not None:
        raise GeometryError("edges applies to one target object; list 'Object.EdgeN' references in target instead")
    if not target:
        raise GeometryError("target lists no curve")
    edges, owners = [], {}
    for text in target:
        obj, subname = _resolve(ctx, str(text), ("Edge",))
        picked = [_element(obj, subname)] if subname else list(obj.Shape.Edges)
        if not picked:
            raise GeometryError(f"{obj.Name} has no edges to analyze")
        edges += picked
        owners.setdefault(obj.Name, edge_indexer(obj.Shape.Edges))

    def index_of(edge):
        for name, indexer in owners.items():
            index = indexer(edge)
            if index is not None:
                return f"{name}.Edge{index}"
        return None

    payload = analyze_edges(edges, index_of, *_analysis_settings(params))
    payload["target"] = [str(text) for text in target]
    ctx.artifacts.append(OperationArtifact(kind="curve_analysis", payload=payload))


def _analysis_settings(params):
    """CAD.CURVE.ANALYZE's samples and (gap, angle, curvature) tolerances, checked."""
    samples = params.get("samples")
    samples = 64 if samples is None else int(samples)  # BUG-264 NEW-11: None is "absent"
    if not 8 <= samples <= 4096:
        raise GeometryError("samples must be 8..4096")
    try:
        tolerances = (
            to_mm(params["tolerance"]) if "tolerance" in params else GAP_TOLERANCE_MM,
            to_deg(params["angle_tolerance"]) if "angle_tolerance" in params else ANGLE_TOLERANCE_DEG,
            to_scalar(params.get("curvature_tolerance", CURVATURE_TOLERANCE), bare_ok=True),
        )
    except UnitError as exc:
        raise GeometryError(f"CAD.CURVE.ANALYZE: {exc}") from None
    if min(tolerances) <= 0:
        raise GeometryError("tolerances must be greater than zero")
    return samples, tolerances


# -------------------------------------------------------------------- EDIT

EDIT_ACTIONS = ("move_poles", "insert_knot", "remove_knot", "raise_degree", "set_weights")
#: The parameters each CAD.CURVE.EDIT action reads besides target and action.
EDIT_PARAMS = {
    "move_poles": ("moves", "poles", "delta", "preserve"),
    "insert_knot": ("parameter", "multiplicity"),
    "remove_knot": ("knot", "tolerance"),
    "raise_degree": ("degree",),
    "set_weights": ("poles", "weights"),
}
#: remove_knot's default deviation bound (mm).
REMOVE_TOLERANCE_MM = 0.01
#: Samples along the curve when measuring an edit's deviation.
DEVIATION_SAMPLES = 200


def end_poles(level, end, count):
    """The 1-based poles that set an open curve's Gk state at *end*: k + 1 of them."""
    span = min(level + 1, count)
    return list(range(1, span + 1)) if end == "start" else list(range(count - span + 1, count + 1))


def _index_list(value, name, count):
    if (not isinstance(value, (list, tuple)) or not value
            or not all(isinstance(i, int) and not isinstance(i, bool) for i in value)):
        raise GeometryError(f"{name} must be a list of 1-based indices")
    if any(not 1 <= i <= count for i in value) or len(set(value)) != len(value):
        raise GeometryError(f"{name} must be distinct indices 1..{count}; got {list(value)}")
    return list(value)


def _deviation(before, after):
    """Largest distance (mm) from *before*, sampled, to *after*."""
    u0, u1 = before.FirstParameter, before.LastParameter
    gap = 0.0
    for i in range(DEVIATION_SAMPLES + 1):
        p = before.value(u0 + (u1 - u0) * i / DEVIATION_SAMPLES)
        gap = max(gap, (after.value(after.parameter(p)) - p).Length)
    return gap


def _edit_target(ctx, name):
    obj = _object(ctx, name)
    if not isinstance(getattr(obj, "Proxy", None), CurveFeature) or obj.Kind != "spline":
        raise input_error(GeometryError(
            f"CAD.CURVE.EDIT edits a spline made by CAD.CURVE.CREATE; {obj.Name} "
            f"is a {getattr(obj, 'Kind', '') or obj.TypeId}"))
    if obj.Vertices:
        raise GeometryError(f"{obj.Name} passes through linked vertices; move those vertices, or "
                            f"recreate it from points or poles to edit it here")
    return obj


def _check_ends(before, after, preserve, moved):
    """Refuse an edit that leaves an end below the continuity *preserve* asks for."""
    old, new = before.toShape(), after.toShape()
    for end, level in zip(("start", "end"), preserve):
        if level is None:
            continue
        pa, da, ka = _end_state(old, end)
        pb, db, kb = _end_state(new, end)
        gap, angle, jump = norm(sub(pa, pb)), angle_deg(da, db), curvature_jump(ka, kb)
        got = classify_join(gap, angle, jump)
        if CONTINUITY_ORDER.index(got) >= CONTINUITY_ORDER.index(f"G{level}"):
            continue
        near = end_poles(level, end, before.NbPoles)
        hit = sorted(set(moved) & set(near))
        hint = f"; G{level} there depends on poles {near}" + (f", and {hit} moved" if hit else "")
        if level == 1:
            hint += "; the pole next to the end may only slide along the end tangent"
        raise GeometryError(f"CAD.CURVE.EDIT: G{level} at the {end} is not preserved: the edit leaves "
                            f"{got} there (gap {gap:.3g} mm, angle {angle:.3g} deg, curvature jump "
                            f"{jump:.3g}){hint}; the curve is unchanged")


def _move_poles(ctx, obj, before, after, payload):
    params = ctx.command.params
    groups = params.get("moves")
    if groups is None:
        groups = [{"poles": _needed(ctx, params.get("poles"), "poles", "to move"),
                   "delta": _needed(ctx, params.get("delta"), "delta", "to move the poles by")}]
    elif params.get("poles") is not None or params.get("delta") is not None:
        raise GeometryError("give either moves or poles with delta, not both")
    elif (not isinstance(groups, (list, tuple)) or not groups
          or not all(isinstance(g, dict) and set(g) == {"poles", "delta"} for g in groups)):
        raise GeometryError("moves must be a list of {poles, delta} groups")
    # several groups are one edit (one undo step); a pole named twice gets the sum
    total = {}
    for group in groups:
        delta = _points([group["delta"]], "delta")[0]
        for i in _index_list(group["poles"], "poles", before.NbPoles):
            total[i] = total.get(i, _foamcad().Vector()) + delta
    moved = sorted(total)
    preserve = None
    if params.get("preserve") is not None:
        if obj.Closed:
            raise GeometryError("preserve applies to the ends of an open curve; this curve is closed")
        preserve = parse_preserve(params["preserve"])
    for i in moved:
        after.setPole(i, before.getPole(i) + total[i])
    if preserve is not None:
        _check_ends(before, after, preserve, moved)
        payload["preserved"] = ["none" if level is None else f"G{level}" for level in preserve]
    payload.update(moved_poles=moved, delta_mm=list(_t(delta)) if len(groups) == 1 else None,
                   moves=len(groups))


def _insert_knot(ctx, obj, before, after, payload):
    params = ctx.command.params
    try:
        fraction = to_scalar(_needed(ctx, params.get("parameter"), "parameter", "to insert a knot at"),
                             bare_ok=True)
    except UnitError as exc:
        raise GeometryError(f"parameter: {exc}") from None
    if not 0.0 < fraction < 1.0:
        raise GeometryError(f"parameter {fraction} must be strictly between 0 and 1 of the curve's range")
    mult = params.get("multiplicity", 1)
    if not isinstance(mult, int) or isinstance(mult, bool) or not 1 <= mult <= before.Degree:
        raise GeometryError(f"multiplicity must be 1..{before.Degree} (the degree); got {mult!r}")
    u = before.FirstParameter + fraction * (before.LastParameter - before.FirstParameter)
    after.insertKnot(u, mult, 1e-9)
    payload.update(parameter=fraction, knot_value=u, multiplicity=mult)


def _remove_knot(ctx, obj, before, after, payload):
    params = ctx.command.params
    index = _needed(ctx, params.get("knot"), "knot", "to remove (a 1-based knot index)")
    interior = list(range(1, before.NbKnots + 1) if obj.Closed else range(2, before.NbKnots))
    if not isinstance(index, int) or isinstance(index, bool) or index not in interior:
        raise GeometryError(f"knot must be an interior knot index of {obj.Name} "
                            f"({interior or 'it has none'}); got {index!r}")
    try:
        tolerance = to_mm(params["tolerance"]) if params.get("tolerance") is not None else REMOVE_TOLERANCE_MM
    except UnitError as exc:
        raise GeometryError(f"tolerance: {exc}") from None
    if tolerance <= 0:
        raise GeometryError("tolerance must be greater than zero")
    removed = after.removeKnot(index, 0, tolerance)
    deviation = _deviation(before, after) if removed else None
    if not removed or deviation > tolerance:
        measured = f"; it would move the curve {deviation:.3g} mm" if deviation is not None else ""
        raise GeometryError(f"CAD.CURVE.EDIT: knot {index} of {obj.Name} cannot be removed within "
                            f"{tolerance:g} mm{measured}; raise tolerance or keep the knot; "
                            f"the curve is unchanged")
    payload.update(knot=index, tolerance_mm=tolerance)


def _raise_degree(ctx, obj, before, after, payload):
    degree = _needed(ctx, ctx.command.params.get("degree"), "degree", "to raise to")
    if not isinstance(degree, int) or isinstance(degree, bool) or not before.Degree < degree <= 25:
        raise GeometryError(f"degree must be above the current {before.Degree} and at most 25; got {degree!r}")
    after.increaseDegree(degree)


def _set_weights(ctx, obj, before, after, payload):
    """D5 (R2-m56): set pole weights; a weight above 1 pulls the curve toward its pole, below 1 pushes it away."""
    params = ctx.command.params
    values = _needed(ctx, params.get("weights"), "weights", "to set (one number, or one per listed pole)")
    if params.get("poles") is None:
        indices = list(range(1, before.NbPoles + 1))
    else:
        indices = _index_list(params["poles"], "poles", before.NbPoles)
    weights = _weights_list(values, len(indices))
    for index, weight in zip(indices, weights):
        after.setWeight(index, weight)
    payload.update(weighted_poles=indices, weights=[round(w, 9) for w in after.getWeights()])


def curve_edit(ctx: HandlerContext) -> None:
    """CAD.CURVE.EDIT (SM-17): edit a spline's stored definition (poles, knots, degree)."""
    params = ctx.command.params
    obj = _edit_target(ctx, _require(ctx, "target"))
    action = str(_require(ctx, "action")).lower()
    if action not in EDIT_ACTIONS:
        raise GeometryError(f"action {action!r} is not supported; use {', '.join(EDIT_ACTIONS)}")
    stray = sorted(k for a, keys in EDIT_PARAMS.items() if a != action for k in keys
                   if k not in EDIT_PARAMS[action] and params.get(k) is not None)
    if stray:
        raise GeometryError(f"{', '.join(stray)} {'does' if len(stray) == 1 else 'do'} not apply to {action}")
    before = spline_curve(obj.Mode, list(obj.Points), obj.Degree, obj.Closed,
                          getattr(obj, "Knots", ()), getattr(obj, "Mults", ()), getattr(obj, "Weights", ()),
                          feature_tangents(obj))
    after = before.copy()
    payload = {"object": obj.Name, "action": action, "degree_before": before.Degree,
               "poles_before": before.NbPoles, "knots_before": before.NbKnots}
    {"move_poles": _move_poles, "insert_knot": _insert_knot, "remove_knot": _remove_knot,
     "raise_degree": _raise_degree, "set_weights": _set_weights}[action](ctx, obj, before, after, payload)
    payload["deviation_mm"] = round(_deviation(before, after), 9)
    if obj.Mode != "poles":
        # M7 D-B041-4: an information line (the panel's commit report), not a warning: the edit converts it
        payload["note"] = (f"{obj.Label} was interpolated through points; it is now defined by its "
                           f"{after.NbPoles} poles")
    for prop, kind, tip in (("Knots", "App::PropertyFloatList", "Knot values of a pole spline"),
                            ("Mults", "App::PropertyIntegerList", "Knot multiplicities of a pole spline")):
        if not hasattr(obj, prop):
            obj.addProperty(kind, prop, "Curve", tip)
    obj.Mode, obj.Degree = "poles", after.Degree
    obj.Points, obj.Knots, obj.Mults = after.getPoles(), after.getKnots(), after.getMultiplicities()
    weights = after.getWeights() if after.isRational() else []
    if weights or hasattr(obj, "Weights"):
        _attach_definition(obj, after.getKnots(), after.getMultiplicities(), weights)
    _recompute(ctx, obj)
    _record(ctx, obj, created=False)
    payload.update(degree=after.Degree, poles=after.NbPoles, knots=after.NbKnots, rational=bool(weights))
    ctx.artifacts.append(OperationArtifact(kind="curve_edit", payload=payload))


CURVE_HANDLERS = {
    "CAD.CURVE.CREATE": curve_create,
    "CAD.CURVE.PROJECT": curve_project,
    "CAD.CURVE.INTERSECT": curve_intersect,
    "CAD.CURVE.BLEND": curve_blend,
    "CAD.CURVE.ANALYZE": curve_analyze,
    "CAD.CURVE.EDIT": curve_edit,
}
