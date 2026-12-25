# SPDX-License-Identifier: LGPL-2.1-or-later
"""B2 FT-3: guide-curve sweep, normal-to-path profiles, thin, cut and merge faces for ``CAD.SWEEP``.

- ``guide``: one guide curve (object or ``Obj.EdgeN``) the profile follows. The guide
  must touch the profile at the path's start. At 17 stations along the path the
  guide's distance from the path, measured in the plane normal to the path, gives a
  *uniform scale law* k(s) = d(s) / d(0) which the SM-23 law engine sweeps. This is
  an honest one-guide reduction of a two-rail sweep: the profile keeps its shape and
  its pierce point rides the guide. The distance from the guide to the swept surface
  is measured at the stations and reported (``guide_deviation_mm``); a sweep whose
  guide leaves the surface by more than ``tolerance`` is refused, because the guide
  twists about the path or the profile is not similar along it.
- ``guide=[g1, g2]`` (E4, BUG-923): a true two-guide sweep. At GUIDE2_STATIONS stations
  the plane normal to the path cuts the two guides at a and b; the profile is turned so
  its chord a0 -> b0 (where the guides meet it at the start) lies along a -> b with the
  path tangent as its second axis, scaled by |a - b| / |a0 - b0| and moved to a, so both
  pierce points ride their guides. The placed profiles are lofted (``TwoGuideSweepFeature``,
  parametric on the profile, path and both guides); the guides' distance from the result
  is measured and refused above ``tolerance``. The profile keeps its shape (uniform scale).
  ``CAD.SURFACE.SWEEP2`` is the surface tool (an open profile spanning two rails, no path).
  ``guide_scale='across'`` (E5, BUG-923) makes it a true two-rail sweep: the profile is stretched only
  across the guides and keeps its height (``'uniform'``, the default, scales the whole profile), and
  guides that run beside the profile, not on it, carry its extent across their start chord.
- ``profile_orientation='normal_to_path'``: each section is turned about its centre so
  its plane is normal to the path at the path point nearest it, wherever along the path
  it lies; a non-planar section is turned by its mean (Newell) plane (E4, BUG-927);
  ``as_drawn`` (default) sweeps it where it lies.
- ``thin`` / ``thin_side`` (both / inside / outside, and left / right for a one-sided open wall, E5 BUG-924),
  ``cut``, ``merge_faces``: see ``feature_post``. Non-planar
  sections and two-guide sweeps are thinned by offsetting the swept surface (E4, BUG-924).
"""

from __future__ import annotations

import math

from ..facade.envelope import EntityRef, OperationArtifact
from . import feature_post as post
from .handlers import GeometryError, HandlerContext, _doc, _object, _record, _recompute
from .units import to_mm

OP = "CAD.SWEEP"
ORIENTATIONS = ("as_drawn", "normal_to_path")
GUIDE_STATIONS = 17
GUIDE_SAMPLES = 801
#: Placed profiles of a two-guide sweep.
GUIDE2_STATIONS = 33
EXTRA_KEYS = ("guide", "guide_scale", "cut", "thin", "thin_side", "merge_faces", "profile_orientation")


def wanted(params) -> bool:
    given = lambda k: params.get(k) is not None  # noqa: E731
    return given("guide") or given("guide_scale") or given("cut") or given("thin") or bool(params.get("merge_faces")) or (
        params.get("profile_orientation", "as_drawn") != "as_drawn")


# ------------------------------------------------------------------ guide


def scale_table(spine, guide, stations: int = GUIDE_STATIONS):
    """``[(s, scale)]`` from the guide's distance from `spine` in each station's normal plane.

    Returns (table, worst plane-miss mm). Raises ValueError when the guide does not reach a station
    or sits on the path at the start.
    """
    from FoamApp import Vector  # noqa: PLC0415

    points = spine.discretize(Number=stations)
    samples = guide.discretize(Number=GUIDE_SAMPLES)
    table, distances = [], []
    for k, p in enumerate(points):
        a, b = points[max(k - 1, 0)], points[min(k + 1, len(points) - 1)]
        t = b - a
        if t.Length < 1e-12:
            raise ValueError("the path has a zero-length step")
        t.normalize()
        h = [(g - p).dot(t) for g in samples]
        hits = [(i, 0.0) for i in range(len(h) - 1) if h[i] * h[i + 1] <= 0.0 and h[i] != h[i + 1]]
        if not hits:
            raise ValueError(f"the guide does not cross the plane normal to the path at s = {k / (stations - 1):.2f}; "
                             f"it must span the whole path")
        # the crossing nearest the path wins (a guide may loop past the plane twice)
        best = None
        for i, _ in hits:
            denom = h[i] - h[i + 1]
            u = 0.0 if denom == 0.0 else h[i] / denom
            q = samples[i] + (samples[i + 1] - samples[i]) * u
            d = (q - p).Length
            if best is None or d < best:
                best = d
        distances.append(best)
    if not distances[0] > 1e-9:
        raise ValueError("the guide meets the path at its start; it must run off the path (the distance "
                         "between them sets the profile's size)")
    for k, d in enumerate(distances):
        scale = d / distances[0]
        if not scale > 1e-6:
            raise ValueError(f"the guide meets the path at s = {k / (stations - 1):.2f}; the profile would "
                             f"shrink to nothing there")
        table.append((k / (stations - 1), scale))
    return table, distances


def crossing(point, tangent, samples):
    """The point of the polyline `samples` crossing the plane (point, tangent) nearest `point`, or None."""
    h = [(g - point).dot(tangent) for g in samples]
    best = None
    for i in range(len(h) - 1):
        if h[i] * h[i + 1] > 0.0 or h[i] == h[i + 1]:
            continue
        q = samples[i] + (samples[i + 1] - samples[i]) * (h[i] / (h[i] - h[i + 1]))
        if best is None or (q - point).Length < (best - point).Length:
            best = q
    return best


def _frame(chord, tangent):
    """Rotation matrix whose columns are the chord direction, the tangent made square to it, and their cross."""
    from FoamApp import Matrix  # noqa: PLC0415

    x = chord.normalize() if chord.Length else chord
    z = tangent - x * tangent.dot(x)
    if z.Length < 1e-9:
        raise ValueError("the guides' chord runs along the path; the profile's plane is undefined there")
    z.normalize()
    y = z.cross(x)
    return Matrix(x.x, y.x, z.x, 0, x.y, y.y, z.y, 0, x.z, y.z, z.z, 0, 0, 0, 0, 1)


GUIDE_SCALES = ("uniform", "across")


def two_guide_sections(profile, spine, guide1, guide2, stations: int = GUIDE2_STATIONS, tolerance: float = 0.01,
                       scale: str = "uniform"):
    """(placed profile copies, report) of a two-guide sweep of the wire `profile` along `spine`.

    The profile's span between the guides is stretched to the distance between them at every station.
    ``scale='uniform'`` scales the whole profile by that ratio; ``'across'`` (the true two-rail sweep,
    E5 BUG-923) stretches it only across the guides and keeps its height. Guides that do not touch the
    profile are allowed: the profile's own extent across the start chord rides them."""
    import Part  # noqa: PLC0415
    from FoamApp import Matrix  # noqa: PLC0415

    points = spine.discretize(Number=stations)
    samples = [g.discretize(Number=GUIDE_SAMPLES) for g in (guide1, guide2)]
    anchors = []
    for k, p in enumerate(points):
        a, b = points[max(k - 1, 0)], points[min(k + 1, len(points) - 1)]
        t = b - a
        if t.Length < 1e-12:
            raise ValueError("the path has a zero-length step")
        t.normalize()
        pair = [crossing(p, t, s) for s in samples]
        for n, q in enumerate(pair, 1):
            if q is None:
                raise ValueError(f"guide {n} does not cross the plane normal to the path at "
                                 f"s = {k / (stations - 1):.2f}; both guides must span the whole path")
        if (pair[1] - pair[0]).Length < 1e-9:
            raise ValueError(f"the guides meet at s = {k / (stations - 1):.2f}; the profile would collapse")
        anchors.append((pair[0], pair[1], t))
    if scale not in GUIDE_SCALES:
        raise ValueError(f"guide_scale must be one of {GUIDE_SCALES}; got {scale!r}")
    size = max(profile.BoundBox.DiagonalLength, 1e-9)
    a0, b0, t0 = anchors[0]
    chord0 = b0 - a0
    on_profile = all(profile.distToShape(Part.Vertex(q))[0] <= max(tolerance, 1e-3 * size) for q in (a0, b0))
    origin, span = a0, chord0.Length
    if not on_profile:
        # the guides run beside the profile: its extent across the start chord is what they carry
        x0 = chord0 * (1.0 / chord0.Length)
        across = [(p - a0).dot(x0) for p in profile.discretize(Number=256)]
        lo, hi = min(across), max(across)
        if not hi - lo > 1e-9 * size:
            raise ValueError("the profile has no extent between the guides")
        origin, span = a0 + x0 * lo, hi - lo
    back = _frame(chord0 * 1.0, t0)
    back.transpose()
    sections, scales = [], []
    for a, b, t in anchors:
        k = (b - a).Length / span
        height = k if scale == "uniform" else 1.0
        section = profile.copy()
        section.translate(origin * -1.0)
        section.transformShape(back)
        grow = Matrix()
        grow.scale(k, height, height)
        # a uniform scale keeps the curves exact; a stretch needs the general transform (B-splines)
        if scale == "across" and abs(k - 1.0) > 1e-12:
            section = section.transformGeometry(grow)
        else:
            section.transformShape(grow)
        section.transformShape(_frame((b - a) * 1.0, t))
        section.translate(a)
        sections.append(section)
        scales.append(k)
    return sections, {"stations": stations, "scale_range": [round(min(scales), 6), round(max(scales), 6)],
                      "start_chord_mm": round(chord0.Length, 6), "scale": scale,
                      "guides_on_profile": on_profile, "profile_span_mm": round(span, 6)}


class TwoGuideSweepFeature:
    """FeaturePython: Profile swept along Path with its chord riding Guide1 and Guide2 (BUG-923)."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, profile, path, subs, guide1, guide2, solid: bool, tolerance: float, scale: str = "uniform"):
        g = "Sweep"
        obj.addProperty("App::PropertyLink", "Profile", g, "The profile (both guides start on it)")
        obj.addProperty("App::PropertyLinkSub", "Path", g, "The path the profile's plane stays normal to")
        obj.addProperty("App::PropertyLinkSub", "Guide1", g, "First guide curve")
        obj.addProperty("App::PropertyLinkSub", "Guide2", g, "Second guide curve")
        obj.addProperty("App::PropertyBool", "Solid", g, "Cap the ends into a solid")
        obj.addProperty("App::PropertyInteger", "Stations", g, "Placed profiles")
        obj.addProperty("App::PropertyFloat", "Tolerance", g, "Largest guide distance from the result (mm)")
        obj.addProperty("App::PropertyString", "GuideScale", g,
                        "uniform: the whole profile scales with the guides' distance; across: only across them")
        obj.addProperty("App::PropertyFloat", "GuideDeviation", "Result", "Measured guide distance (mm)", 1)
        obj.Profile, obj.Path = profile, (path, list(subs))
        obj.Guide1, obj.Guide2 = guide1, guide2
        obj.Solid, obj.Stations, obj.Tolerance = bool(solid), GUIDE2_STATIONS, float(tolerance)
        obj.GuideScale = str(scale)
        TwoGuideSweepFeature(obj)

    @staticmethod
    def _guide(link):
        import Part  # noqa: PLC0415

        obj, subs = link[0], [x for x in (link[1] or []) if x]
        if subs:
            return Part.Wire([obj.Shape.getElement(subs[0])])
        wires = Part.sortEdges(obj.Shape.Edges)
        if len(wires) != 1:
            raise ValueError(f"guide {obj.Name} must be one connected curve")
        return Part.Wire(wires[0])

    def execute(self, obj):
        import Part  # noqa: PLC0415

        from .sweep_laws import as_wire, spine_wire  # noqa: PLC0415

        profile = as_wire(obj.Profile.Shape) or obj.Profile.Shape
        spine = spine_wire(obj.Path[0].Shape, list(obj.Path[1] or []))
        guides = [self._guide(obj.Guide1), self._guide(obj.Guide2)]
        sections, report = two_guide_sections(profile, spine, *guides, stations=int(obj.Stations),
                                              tolerance=float(obj.Tolerance),
                                              scale=getattr(obj, "GuideScale", "") or "uniform")
        shape = Part.makeLoft(sections, bool(obj.Solid) and profile.isClosed(), False)
        if obj.Solid and not shape.Solids:
            raise ValueError("the two-guide sweep gave no solid; the profile must be a closed planar wire")
        worst = guide_deviation(shape, guides)
        report["guide_deviation_mm"] = round(worst, 6)
        obj.GuideDeviation = worst
        self.report = report
        if worst > max(float(obj.Tolerance), 1e-3):
            raise ValueError(f"the swept surface leaves a guide by {worst:.4g} mm (tolerance "
                             f"{float(obj.Tolerance):g} mm); the guides are too wavy between stations")
        obj.Shape = shape

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def guide_deviation(shape, guides) -> float:
    """Worst distance from sampled guide points to the faces of `shape`."""
    import Part  # noqa: PLC0415

    faces = Part.Compound(shape.Faces)
    return max(faces.distToShape(Part.Vertex(p))[0] for g in guides for p in g.discretize(Number=GUIDE_STATIONS * 2))


def _link_of(ctx: HandlerContext, ref):
    name, _, sub = str(ref).partition(".")
    obj = _object(ctx, name)
    if sub and not sub.startswith("Edge"):
        raise GeometryError(f"{OP}: a guide must be a curve or an edge ('Obj.EdgeN'); got {ref!r}")
    return obj, ([sub] if sub else [])


def two_guides(ctx: HandlerContext, name, profile, path, subs, refs, solid, tolerance, scale="uniform"):
    """The TwoGuideSweepFeature for `refs` (two guide references)."""
    doc = _doc(ctx)
    links = [_link_of(ctx, r) for r in refs]
    if links[0] == links[1]:
        raise GeometryError(f"{OP}: the two guides must be different curves")
    for link in links:
        if link[0].Name in (profile.Name, path.Name):
            raise GeometryError(f"{OP}: guide {link[0].Name} is the sweep's own profile or path")
    obj = doc.addObject("Part::FeaturePython", name)
    TwoGuideSweepFeature.setup(obj, profile, path, subs, links[0], links[1], solid, tolerance, scale)
    if getattr(obj, "ViewObject", None) is not None:
        obj.ViewObject.Proxy = 0
    try:
        _recompute(ctx, obj)
    except GeometryError as exc:
        raise GeometryError(f"{OP}: {exc}") from None
    _record(ctx, obj)
    return obj


def resolve_guide(ctx: HandlerContext, ref):
    """The guide's shape from 'Obj' or 'Obj.EdgeN' (a wire or one edge)."""
    import Part  # noqa: PLC0415

    name, _, sub = str(ref).partition(".")
    obj = _object(ctx, name)
    if sub:
        if not sub.startswith("Edge"):
            raise GeometryError(f"{OP}: guide must be a curve or an edge ('Obj.EdgeN'); got {ref!r}")
        edge = obj.Shape.getElement(sub)
        return Part.Wire([edge]), obj
    wires = obj.Shape.Wires or ([Part.Wire(obj.Shape.Edges)] if obj.Shape.Edges else [])
    if len(wires) != 1:
        raise GeometryError(f"{OP}: guide {name} must be one connected curve; it has {len(wires)} wires")
    return wires[0], obj


# ------------------------------------------------------------------ orientation


#: Samples of the path used to read the direction of travel at a point (BUG-2288).
TRAVEL_SAMPLES = 512


def pick_tangent(candidates, travel):
    """Unit vector (x, y, z) of the candidate tangent most parallel to `travel`, signed to point along it.

    `candidates` are the tangents of the path edges that meet at one point (one edge inside an edge, two
    at a joint); each is a geometric tangent whose sign follows its edge's own parameter direction, not the
    direction the wire is walked (BUG-2288). `travel` is that walking direction, from the sampled path."""
    import math  # noqa: PLC0415

    def unit(v):
        n = math.sqrt(sum(c * c for c in v))
        if n < 1e-12:
            raise ValueError("the path has no direction at the section")
        return tuple(c / n for c in v)

    way = unit(travel)
    best = max((unit(c) for c in candidates), key=lambda c: abs(sum(a * b for a, b in zip(c, way))),
               default=None)
    if best is None:
        return way
    return best if sum(a * b for a, b in zip(best, way)) >= 0.0 else tuple(-c for c in best)


def turn_to(n, t):
    """(axis, angle in radians) of the turn that takes plane normal `n` onto tangent `t` (both unit).

    `n` is flipped first if it points against `t`, so the angle is at most 90 degrees; an angle of 0
    needs no turn (axis is then None)."""
    import math  # noqa: PLC0415

    if sum(a * b for a, b in zip(n, t)) < 0.0:
        n = tuple(-c for c in n)
    dot = max(-1.0, min(1.0, sum(a * b for a, b in zip(n, t))))
    axis = (n[1] * t[2] - n[2] * t[1], n[2] * t[0] - n[0] * t[2], n[0] * t[1] - n[1] * t[0])
    size = math.sqrt(sum(c * c for c in axis))
    angle = math.acos(dot)
    if angle < 1e-9 or size < 1e-12:
        return None, 0.0
    return tuple(c / size for c in axis), angle


def path_tangent(spine, point):
    """Unit tangent of `spine` (a wire) at the path point nearest `point`, in travel direction.

    BUG-2288: the nearest point is often a vertex (a section centred on the path start), and the
    support index distToShape reports for a vertex indexes ``Vertexes``, not ``Edges``; and an edge's
    own tangent runs along its parameter, which may be against the wire's walking direction. The edge is
    found by distance instead, and the sign is taken from the sampled walk of the wire."""
    import Part  # noqa: PLC0415

    _dist, pairs, _info = spine.distToShape(Part.Vertex(point))
    foot = pairs[0][0]
    samples = spine.discretize(Number=TRAVEL_SAMPLES)
    near = min(range(len(samples)), key=lambda i: (samples[i] - foot).Length)
    lo, hi = max(near - 1, 0), min(near + 1, len(samples) - 1)
    travel = samples[hi] - samples[lo]
    tol = max(1e-6, 1e-6 * spine.BoundBox.DiagonalLength)
    candidates = []
    for edge in spine.Edges:
        gap, _p, info = edge.distToShape(Part.Vertex(foot))
        if gap > tol:
            continue
        first, last = edge.FirstParameter, edge.LastParameter
        if (edge.valueAt(first) - foot).Length <= tol:
            u = first
        elif (edge.valueAt(last) - foot).Length <= tol:
            u = last
        else:
            u = info[0][2]
        d = edge.tangentAt(u)
        candidates.append((d.x, d.y, d.z))
    x, y, z = pick_tangent(candidates, (travel.x, travel.y, travel.z))
    from FoamApp import Vector  # noqa: PLC0415

    return Vector(x, y, z)


class OrientedProfileFeature:
    """FeaturePython: Source turned about its centre so its plane is normal to the path."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, source, path, subs):
        obj.addProperty("App::PropertyLink", "Source", "Profile", "The section to orient")
        obj.addProperty("App::PropertyLinkSub", "Path", "Profile", "The path it is made normal to")
        obj.addProperty("App::PropertyAngle", "Turned", "Result", "Rotation applied to the section", 1)
        obj.Source, obj.Path = source, (path, list(subs))
        OrientedProfileFeature(obj)

    def execute(self, obj):
        from FoamApp import Placement, Rotation, Vector  # noqa: PLC0415

        from .sweep_laws import planar, spine_wire  # noqa: PLC0415

        shape = obj.Source.Shape
        link, subs = obj.Path[0], list(obj.Path[1] or [])
        spine = spine_wire(link.Shape, subs)
        plane = shape.findPlane() if planar(shape) else None
        centre = shape.CenterOfMass if shape.Faces else _centre(shape)
        t = path_tangent(spine, centre)
        # E4 (BUG-927): a non-planar section is turned by its mean (Newell) plane
        n = plane.Axis if plane is not None else _newell(shape)
        axis, radians = turn_to((n.x, n.y, n.z), (t.x, t.y, t.z))
        angle = math.degrees(radians)
        # BUG-2355: a sketch's shape carries its Placement as a Location, which the feature's own (identity)
        # Placement replaces on assignment; bake it into the geometry so the section stays where it was drawn.
        out = shape.copy()
        out.Placement = Placement()
        out.transformShape(shape.Placement.toMatrix(), True)
        if axis is not None:
            # a copy with the geometry turned, not a Location (that would be folded into the Placement)
            out.transformShape(Placement(Vector(), Rotation(Vector(*axis), angle), centre).toMatrix(), True)
            if plane is not None:  # BUG-2288: the turned section must now be normal to the path
                m = out.findPlane().Axis
                if abs(m.dot(t)) < 1.0 - 1e-6:
                    raise ValueError(f"the section could not be turned normal to the path (off by "
                                     f"{math.degrees(m.getAngle(t if m.dot(t) > 0 else -t)):.3g} degrees)")
        obj.Turned = angle
        obj.Shape = out

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def _newell(shape):
    """Unit normal of the mean plane of a closed curve (Newell's method over sampled points)."""
    from FoamApp import Vector  # noqa: PLC0415

    points = shape.discretize(Number=128) if not shape.Faces else shape.Faces[0].OuterWire.discretize(Number=128)
    n = Vector()
    for a, b in zip(points, points[1:] + points[:1]):
        n += Vector((a.y - b.y) * (a.z + b.z), (a.z - b.z) * (a.x + b.x), (a.x - b.x) * (a.y + b.y))
    if n.Length < 1e-12:
        raise ValueError("a profile turned normal to the path needs an area (a closed, non-degenerate curve)")
    return n.normalize()


def _centre(shape):
    points = shape.discretize(Number=64) if shape.Edges and not shape.Faces else [v.Point for v in shape.Vertexes]
    from FoamApp import Vector  # noqa: PLC0415

    c = Vector()
    for p in points:
        c += p
    return c * (1.0 / len(points))


def orient_sections(ctx: HandlerContext, sections, path, subs):
    """Normal-to-path copies of `sections` (hidden helper objects), in order."""
    doc = _doc(ctx)
    out = []
    for n, section in enumerate(sections, 1):
        obj = doc.addObject("Part::FeaturePython", f"{section.Name}Normal")
        OrientedProfileFeature.setup(obj, section, path, subs)
        if getattr(obj, "ViewObject", None) is not None:
            obj.ViewObject.Proxy = 0
        try:
            _recompute(ctx, obj)
        except GeometryError as exc:
            raise GeometryError(f"{OP}: {exc}") from None
        obj.Visibility = False
        _record(ctx, obj)
        out.append(obj)
    return out


# ------------------------------------------------------------------ handler


def run(ctx: HandlerContext, sections, path, subs, opts, solid, transition) -> None:
    """CAD.SWEEP with guide / orientation / thin / cut / merge_faces."""
    from . import sweep_laws, sweep_span  # noqa: PLC0415
    from .features import _build_sweep  # noqa: PLC0415
    from .handlers import _hide_consumed  # noqa: PLC0415

    params = ctx.command.params
    name = params.get("name", "Sweep")
    side = str(params.get("thin_side", "both"))
    if side != "both" and params.get("thin") is None:
        raise GeometryError(f"{OP}: thin_side applies to thin only")
    orientation = str(params.get("profile_orientation", "as_drawn"))
    if orientation not in ORIENTATIONS:
        raise GeometryError(f"{OP}: profile_orientation must be one of {ORIENTATIONS}; got {orientation!r}")
    thickness = post.check_thin(params["thin"], side) if params.get("thin") is not None else None
    if thickness is not None and not solid:
        raise GeometryError(f"{OP}: thin makes a wall (a solid); it cannot be combined with solid=False")
    if params.get("cut") is not None and not solid:
        raise GeometryError(f"{OP}: cut removes a solid tool; solid=False sweeps a surface")
    cut_from = _object(ctx, str(params["cut"])) if params.get("cut") is not None else None
    if cut_from is not None and cut_from.Name in {s.Name for s in sections} | {path.Name}:
        raise GeometryError(f"{OP}: cut target {cut_from.Name} is the sweep's own profile or path")

    sources = list(sections)
    if orientation == "normal_to_path":
        sources = orient_sections(ctx, sections, path, subs)
    path, subs = sweep_span.between(ctx, sources, path, subs)

    report = {"orientation": orientation}
    guide = guide_obj = None
    refs = params.get("guide")
    if isinstance(refs, (list, tuple)):
        return _run_two_guides(ctx, sections, sources, path, subs, opts, solid, thickness, side, cut_from,
                               report, name, list(refs))
    if params.get("guide_scale") is not None:
        raise GeometryError(f"{OP}: guide_scale applies to a pair of guides (guide=[g1, g2])")
    if params.get("guide") is not None:
        # BUG-926: several sections (a centreline loft) take the guide as a scale law on the blended section
        if params.get("scale") is not None:
            raise GeometryError(f"{OP}: give a guide or a scale law, not both (the guide sets the scale)")
        spine = sweep_laws.spine_wire(path.Shape, subs)
        guide, guide_obj = resolve_guide(ctx, params["guide"])
        profile = sources[0].Shape
        from .sweep_laws import as_wire  # noqa: PLC0415

        profile_wire = as_wire(profile) or profile
        start = spine.Vertexes[0].Point if spine.Vertexes else None
        try:
            table, distances = scale_table(spine, guide)
        except ValueError as exc:
            raise GeometryError(f"{OP}: {exc}") from None
        tolerance = opts["tolerance"]
        touch = profile_wire.distToShape(guide)[0]
        size = max(profile.BoundBox.DiagonalLength, 1e-9)
        if touch > max(tolerance, 1e-3 * size):
            raise GeometryError(
                f"{OP}: the guide must start on the profile; it is {touch:.4g} mm off it. Draw the guide "
                f"from a point of the profile.")
        opts = dict(opts, scale=table)
        report["guide"] = {"object": guide_obj.Name, "stations": len(table),
                           "end_scale": table[-1][1], "start_distance_mm": distances[0]}

    solids = bool(solid)
    if thickness is None:
        obj = _build_sweep(ctx, name, sources, path, subs, opts, solids, transition)
        result = obj
    elif post.needs_shell(sources):
        # E4 (BUG-924): a non-planar section has no in-plane offset; the wall is offset from the surface
        inside = post.inside_point(sources, side)
        wall_outer = surface = _build_sweep(ctx, f"{name}Surface", sources, path, subs, opts, False, transition,
                                            hide=False)
        result = post.thin_shell(ctx, name, surface, thickness, side, inside)
        _hide_consumed(ctx, *sections, path)
        report["thin"] = {"thickness_mm": thickness, "side": side, "kind": "surface offset"}
    else:
        outer, inner = post.thin_sections(ctx, sources, thickness, side, name)
        wall_outer = _build_sweep(ctx, f"{name}Outer", outer, path, subs, opts, solids, transition,
                                  hide=False)
        wall_inner = _build_sweep(ctx, f"{name}Inner", inner, path, subs, opts, solids, transition,
                                  hide=False) if inner else None
        result = post.thin_wall(ctx, name, wall_outer, wall_inner)
        _hide_consumed(ctx, *sections, path)
        report["thin"] = {"thickness_mm": thickness, "side": side,
                          "kind": "wall" if inner else "outline"}
    if guide is not None:
        report["guide"]["guide_deviation_mm"] = _guide_deviation(
            (result if thickness is None else wall_outer).Shape, guide)
        if report["guide"]["guide_deviation_mm"] > max(opts["tolerance"], 1e-3):
            raise GeometryError(
                f"{OP}: the swept surface leaves the guide by {report['guide']['guide_deviation_mm']:.4g} mm "
                f"(tolerance {opts['tolerance']:g} mm). The guide twists about the path, or the profile is "
                f"not similar along it; a one-guide sweep scales the profile uniformly.")
    final = post.finish(ctx, name, result, cut_from=cut_from, merge_faces=bool(params.get("merge_faces")))
    report.update({"feature": final.Name, "path": path.Name, "sections": [s.Name for s in sections]})
    ctx.artifacts.append(OperationArtifact(kind="sweep_ext", payload=report))
    if final is not result and cut_from is not None:
        ctx.warnings.append(f"{OP}: {result.Name} was cut from {cut_from.Name} as {final.Name}.")


def _run_two_guides(ctx, sections, sources, path, subs, opts, solid, thickness, side, cut_from, report, name,
                    refs) -> None:
    """CAD.SWEEP guide=[g1, g2]: the TwoGuideSweepFeature, thinned, cut and merged like any sweep."""
    from .handlers import _hide_consumed  # noqa: PLC0415

    params = ctx.command.params
    if len(refs) != 2:
        raise GeometryError(f"{OP}: guide takes one curve or a list of two; got {len(refs)}")
    if len(sources) != 1:
        raise GeometryError(f"{OP}: guides apply to one profile; give profile, not {len(sources)} sections")
    from .sweep_laws import is_identity  # noqa: PLC0415

    for key in ("scale", "twist"):  # the parsed laws (twist_turns arrives as twist); an identity law is no law
        if not is_identity(opts.get(key), key):
            raise GeometryError(f"{OP}: two guides set the profile's size and turn; {key} does not apply")
    if opts.get("mode") not in (None, "corrected") or params.get("transition") is not None:
        raise GeometryError(f"{OP}: two guides set the profile's frame; mode, frenet and transition do not apply")
    tolerance = opts["tolerance"]
    scale = str(params.get("guide_scale", "uniform"))
    if scale not in GUIDE_SCALES:
        raise GeometryError(f"{OP}: guide_scale must be one of {GUIDE_SCALES}; got {scale!r}")
    if thickness is None:
        result = two_guides(ctx, name, sources[0], path, subs, refs, bool(solid), tolerance, scale)
        feature = result
    else:
        inside = post.inside_point(sources, side)
        feature = two_guides(ctx, f"{name}Surface", sources[0], path, subs, refs, False, tolerance, scale)
        result = post.thin_shell(ctx, name, feature, thickness, side, inside)
        report["thin"] = {"thickness_mm": thickness, "side": side, "kind": "surface offset"}
    _hide_consumed(ctx, *sections, path)
    report["guides"] = {"objects": [str(r) for r in refs], **dict(getattr(feature.Proxy, "report", {}) or {})}
    final = post.finish(ctx, name, result, cut_from=cut_from, merge_faces=bool(params.get("merge_faces")))
    report.update({"feature": final.Name, "path": path.Name, "sections": [s.Name for s in sections]})
    ctx.artifacts.append(OperationArtifact(kind="sweep_ext", payload=report))
    if final is not result and cut_from is not None:
        ctx.warnings.append(f"{OP}: {result.Name} was cut from {cut_from.Name} as {final.Name}.")


def _guide_deviation(shape, guide) -> float:
    """Worst distance from the guide to the swept lateral surface, sampled at the stations."""
    import Part  # noqa: PLC0415

    side = Part.Compound(shape.Faces)
    worst = 0.0
    for p in guide.discretize(Number=GUIDE_STATIONS * 2):
        worst = max(worst, side.distToShape(Part.Vertex(p))[0])
    return worst
