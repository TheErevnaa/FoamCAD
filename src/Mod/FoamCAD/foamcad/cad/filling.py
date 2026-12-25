# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAD.SURFACE.FILL with constraints (SM-20): a native ``Surface::Filling``.

Chosen only by an explicit ``method="filling"``; every other call keeps the
legacy ``Part.makeFilledFace`` path in `features.surface_fill` unchanged
(plan rule 3, §16.3). The feature is parametric: boundary, guide and point
references are links, so moving a source recomputes the fill.

Request shape::

    boundaries = ["Obj.Edge3",                                   # G0
                  {"edge": "Obj.Edge5", "continuity": "G1",      # G1/G2 need
                   "support": "Obj.Face2"}, ...]                 # a support face
    guides     = [... same forms; free (unbound) constraint edges ...]
    points     = ["Obj.Vertex1", [x, y, z] (length Quantities), ...]
    degree, points_on_curve, iterations, max_degree, max_segments (ints)
    anisotropy (bool), tolerance_3d (length), tolerance_2d (number),
    tolerance_g1 (angle), tolerance_g2 (number, curvature)

Surface::Filling resolves a support face on the same object as its edge
(BoundaryFaces is a list of sub-names), so a support must be a face of the
edge's own object, and that face must own the edge; both are refused
otherwise. The report measures the kernel result by sampling; it is not the
SM-30 continuity check and does not claim G2.

Two kernel behaviours are handled here rather than left to the caller:

- an order-3 plate (the stock default degree) held only by G0 constraints is
  under-determined on a near-planar loop and can balloon far outside it
  (BUG-183); OCCT recommends the highest constraint order + 2, i.e. 2 for G0.
  Degree 2 fits the boundary less closely on curved loops, so the stock
  default is kept and, when it is not requested and every constraint is G0,
  a degree-3 fill reaching beyond its boundaries' box is rebuilt at degree 2
  and kept if that at least halves the overshoot. The degree-2 plate itself
  meets its boundary, but its B-spline approximation at the stock budget
  (max_segments 9, max_degree 8) misses curved loops' corners by up to
  0.2 mm (BUG-209); unless that budget was requested, it is raised step by
  step until the boundary is met within 0.01 mm, or restored and reported;
- BRepFill_Filling::BuildWires records the copy MakeWire makes of an edge
  only when it joins by geometry, not when it also shares a vertex, so a loop
  that mixes shared-vertex joints (edges of one polyline) with merely
  coincident ones closes onto a dangling vertex and the face is unorientable
  (BUG-182). Each boundary edge on a shared joint is then linked through a
  `BoundaryCopy` feature with its own vertices, so every joint is geometric.
"""

from __future__ import annotations

import math

from ..facade.envelope import OperationArtifact
from ..facade.params import input_error
from .containers import placed
from .face_links import followed, remember, texts
from .handlers import GeometryError, _doc, _foamcad, _object, _record, _recompute
from .units import to_deg, to_mm, to_scalar

OP = "CAD.SURFACE.FILL"
#: OD-10: the 3D tolerance the Fill panel opens with; also the default of both fill methods.
DEFAULT_TOLERANCE_3D_MM = 0.01
#: GeomAbs_Shape values Surface::Filling stores in BoundaryOrder/UnboundOrder.
ORDERS = {"G0": 0, "G1": 1, "G2": 3}
#: Keys only the filling path reads; sent without method="filling" they are refused.
KEYS = ("boundaries", "guides", "points", "degree", "points_on_curve", "iterations",
        "max_degree", "max_segments", "anisotropy", "tolerance_2d", "tolerance_3d",
        "tolerance_g1", "tolerance_g2", "frame")
#: (key, property, minimum) for the integer settings.
_INTEGERS = (("degree", "Degree", 1), ("points_on_curve", "PointsOnCurve", 1),
             ("iterations", "Iterations", 1), ("max_degree", "MaximumDegree", 1),
             ("max_segments", "MaximumSegments", 1))
#: Plan §12.1 acceptance values, used only to warn about a measured result.
_G0_WARN_MM = 0.01
_G1_WARN_DEG = 0.5
#: A fill reaching further than this fraction of its boundaries' box diagonal
#: beyond that box is reported as a possible balloon (a dome stays well below).
_BULGE_WARN = 0.5
#: A default (degree 3) all-G0 fill overshooting its boundaries' box by more
#: than this fraction of its diagonal is rebuilt at degree 2 (BUG-183) ...
_RETRY_OVER = 0.01
#: ... and degree 2 is kept only when its overshoot is below this fraction of degree 3's.
_RETRY_GAIN = 0.5
#: (max_segments, max_degree) tried in turn when the degree-2 retry misses its
#: boundary by more than _G0_WARN_MM at the stock budget (BUG-209).
_RETRY_BUDGETS = ((20, 14), (50, 14), (100, 14))
_SAMPLES = 33
_JOIN_MM = 1e-5
#: The fill methods `method` names (the spec's enum reads this table).
METHODS = ("legacy", "filling", "constrained")
#: Keys the constrained method (GeomFill_ConstrainedFilling, BUG-1064) reads; the rest of KEYS are refused.
CONSTRAINED_KEYS = ("boundaries", "max_degree", "max_segments", "tolerance_3d", "tolerance_g1")


def wanted(ctx) -> bool:
    """True for the filling path; refuses new keys on the legacy path."""
    params = ctx.command.params
    method = params.get("method", "legacy")
    if method not in METHODS:
        raise GeometryError(f"{OP}: unknown method {method!r}; supported: {', '.join(METHODS)}")
    extra = sorted(k for k in KEYS if k in params)
    if method == "legacy" and extra:
        raise input_error(GeometryError(
            f"{OP}: {extra} need method=\"filling\"; the legacy fill (Part.makeFilledFace) "
            f"has no constraints, and the method is never inferred from the keys"
        ))
    if method == "constrained":
        stray = sorted(k for k in KEYS if k in params and k not in CONSTRAINED_KEYS)
        if stray:
            raise input_error(GeometryError(
                f"{OP}: {stray} do not apply to method=\"constrained\"; it reads {list(CONSTRAINED_KEYS)} "
                f"(the plate-fitting settings, guides and points belong to method=\"filling\")"
            ))
    return method in ("filling", "constrained")


def _split(ctx, ref, what: str):
    name, _, sub = str(ref).partition(".")
    if not name or not sub:
        raise GeometryError(f"{OP}: {what} must be 'Object.Sub', got {ref!r}")
    return _object(ctx, name), sub


def _element(ctx, obj, sub: str, prefix: str, what: str):
    items = getattr(obj.Shape, prefix + "s")
    index = sub[len(prefix):]
    if not sub.startswith(prefix) or not index.isdigit() or not 1 <= int(index) <= len(items):
        raise GeometryError(
            f"{OP}: {what} {obj.Name}.{sub} does not exist; it must be {prefix}N with "
            f"{obj.Name} having {len(items)} {prefix.lower()}s"
        )
    return items[int(index) - 1]


def _edge_spec(ctx, item, what: str) -> dict:
    """Resolve one boundary/guide entry and validate its support face."""
    if isinstance(item, dict):
        unknown = sorted(set(item) - {"edge", "continuity", "support"})
        if unknown:
            raise GeometryError(f"{OP}: {what} accepts edge, continuity, support; got {unknown}")
        ref, continuity, support = item.get("edge"), item.get("continuity", "G0"), item.get("support")
    else:
        ref, continuity, support = item, "G0", None
    continuity = str(continuity).upper()
    if continuity not in ORDERS:
        raise GeometryError(f"{OP}: {what} continuity {continuity!r} is not one of G0, G1, G2")
    obj, sub = _split(ctx, ref, f"{what} edge")
    edge = _element(ctx, obj, sub, "Edge", f"{what} edge")
    face_sub, face = "", None
    if support is not None:
        owner, face_sub = str(support).rpartition(".")[::2]
        if owner and owner != obj.Name:
            raise GeometryError(
                f"{OP}: {what} support {support} is on {owner}, but {obj.Name}.{sub} is on "
                f"{obj.Name}; Surface::Filling needs the support face on the edge's own object"
            )
        face = _element(ctx, obj, face_sub, "Face", f"{what} support")
        if not any(edge.isSame(e) for e in face.Edges):
            raise GeometryError(
                f"{OP}: {what} support {obj.Name}.{face_sub} does not own {obj.Name}.{sub}; "
                f"pick the face that the edge bounds"
            )
    elif continuity != "G0":
        raise GeometryError(f"{OP}: {what} {obj.Name}.{sub} is {continuity} and needs a support face")
    return {"obj": obj, "sub": sub, "edge": edge, "continuity": continuity,
            "support": face_sub, "face": face}


def _chain(specs: list) -> list:
    """Order the boundary into one connected closed loop (the kernel needs it consecutive)."""
    def ends(spec):
        vs = spec["edge"].Vertexes
        return vs[0].Point, vs[-1].Point

    rest, ordered = list(specs[1:]), [specs[0]]
    start, tip = ends(specs[0])
    while rest:
        for i, spec in enumerate(rest):
            a, b = ends(spec)
            if a.distanceToPoint(tip) <= _JOIN_MM or b.distanceToPoint(tip) <= _JOIN_MM:
                tip = b if a.distanceToPoint(tip) <= _JOIN_MM else a
                ordered.append(rest.pop(i))
                break
        else:
            names = ", ".join(f"{s['obj'].Name}.{s['sub']}" for s in rest)
            raise GeometryError(f"{OP}: boundary edges {names} do not connect to the rest of the loop")
    if start.distanceToPoint(tip) > _JOIN_MM:
        raise GeometryError(
            f"{OP}: the boundary is not closed (ends {start.distanceToPoint(tip):.6g} mm apart); "
            f"a fill needs a closed loop"
        )
    return ordered


class BoundaryCopy:
    """FeaturePython proxy: a linked edge, or the support face holding it, copied
    with its own vertices so Surface::Filling sees no shared vertex (BUG-182)."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, source, sub: str):
        obj.addProperty("App::PropertyLinkSub", "Source", "Boundary", "Edge or support face copied")
        obj.Source = (source, [sub])
        BoundaryCopy(obj)

    @followed("Source")
    def execute(self, obj):
        source, subs = obj.Source
        shape = source.Shape.getElement(subs[0]).copy()
        # BUG-946: a recompute replaces the Location of an assigned shape with Placement
        placement = placed(obj, shape.Placement)
        obj.Shape = shape
        obj.Placement = placement

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        remember(obj)

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def _shares_vertex(a, b) -> bool:
    return any(va.isSame(vb) for va in a.Vertexes for vb in b.Vertexes)


def _unshare(ctx, doc, name: str, bounds: list) -> list:
    """Links for each boundary: its own, or a BoundaryCopy when the loop mixes
    shared-vertex joints with geometric ones (BUG-182). Returns (obj, edge, face) subs."""
    n = len(bounds)
    shared = [_shares_vertex(bounds[i]["edge"], bounds[(i + 1) % n]["edge"]) for i in range(n)]
    links = [(s["obj"], s["sub"], s["support"]) for s in bounds]
    if n < 2 or all(shared) or not any(shared):
        return links
    for i, spec in enumerate(bounds):
        if not (shared[i] or shared[i - 1]):
            continue
        copy = doc.addObject("Part::FeaturePython", f"{name}Boundary")
        if spec["face"] is None:
            BoundaryCopy.setup(copy, spec["obj"], spec["sub"])
            edge_sub = "Edge1"
        else:
            BoundaryCopy.setup(copy, spec["obj"], spec["support"])
            k = next(j for j, e in enumerate(spec["face"].Edges) if e.isSame(spec["edge"]))
            edge_sub = f"Edge{k + 1}"
        if getattr(copy, "ViewObject", None) is not None:
            copy.ViewObject.Proxy = 0
        copy.Visibility = False  # BUG-2237: the App property, so a scheduled (headless worker) run hides it too
        _recompute(ctx, copy)
        _record(ctx, copy)
        links[i] = (copy, edge_sub, "Face1" if spec["face"] is not None else "")
    return links


def _wire_boundaries(ctx) -> list:
    """`boundary` + `wire` with no `boundaries`: that wire's edges, all G0."""
    params = ctx.command.params
    if params.get("boundary") is None:
        raise GeometryError(f"{OP}: method=\"filling\" needs boundaries= (or boundary= a wire object)")
    source = _object(ctx, str(params["boundary"]))
    if source.Shape.Faces:
        raise GeometryError(
            f"{OP}: {source.Name} has faces; list the hole's edges in boundaries= with their "
            f"support faces"
        )
    wires = source.Shape.Wires
    index = int(params.get("wire", 0))
    if not 0 <= index < len(wires):
        raise GeometryError(f"{OP}: wire {index} does not exist; {source.Name} has {len(wires)} wires (0-based)")
    edges = source.Shape.Edges
    return [f"{source.Name}.Edge{next(i for i, e in enumerate(edges) if e.isSame(w)) + 1}"
            for w in wires[index].Edges]


def _one_frame(objects):
    """BUG-2494: the one container frame of the fill's linked objects. Surface::Filling (and the constrained
    patch) read every link in its own object's Shape frame, so links in different frames (a moved App::Part
    beside the top level) would be filled as if they sat together: refused instead."""
    from .partdesign import shared_frame  # noqa: PLC0415

    frame = shared_frame(objects)
    if frame is None:
        names = ", ".join(sorted({o.Name for o in objects}))
        raise GeometryError(
            f"{OP}: the boundaries, guides and points ({names}) sit in containers with different placements; "
            f"a fill reads each in its own object's coordinates, so they cannot make one fill. Pick edges of "
            f"objects in one container")
    return frame


def _holder(objects):
    """The App::Part every linked object sits in, or None: a typed point's Part::Vertex joins it, so the fill
    joins it too (BUG-2487) instead of staying at the top level beside its Part-local boundary."""
    parents = {o.getParentGeoFeatureGroup() for o in objects}
    if len(parents) != 1:
        return None
    (outer,) = parents
    return outer if outer is not None and outer.isDerivedFrom("App::Part") else None


def _points(ctx, doc, name: str, frame=None, holder=None) -> list:
    """(object, "VertexN") links; coordinates become editable Part::Vertex features. `frame`: the typed
    coordinates are world ones, taken into that frame (BUG-2494 ``frame="world"``); `holder`: the App::Part
    the vertices join."""
    FoamApp = _foamcad()
    links = []
    for i, item in enumerate(ctx.command.params.get("points") or ()):
        if isinstance(item, (list, tuple)):
            if len(item) != 3:
                raise GeometryError(f"{OP}: points[{i}] must be [x, y, z] lengths, got {item!r}")
            xyz = [to_mm(v) for v in item]
            if frame is not None:
                xyz = list(frame.inverse().multVec(FoamApp.Vector(*xyz)))
            vertex = doc.addObject("Part::Vertex", f"{name}Point")
            vertex.X, vertex.Y, vertex.Z = xyz
            if holder is not None:
                holder.Group = holder.Group + [vertex]  # not addObject: see partdesign.join_container
            _recompute(ctx, vertex)
            _record(ctx, vertex)
            links.append((vertex, "Vertex1", FoamApp.Vector(*xyz)))
        else:
            obj, sub = _split(ctx, item, f"points[{i}]")
            links.append((obj, sub, _element(ctx, obj, sub, "Vertex", f"points[{i}]").Point))
    return links


def _settings(ctx, obj) -> dict:
    params = ctx.command.params
    for key, prop, low in _INTEGERS:
        if key in params:
            value = params[key]
            if isinstance(value, bool) or not isinstance(value, int) or value < low:
                raise GeometryError(f"{OP}: {key} must be an integer >= {low}; got {value!r}")
            setattr(obj, prop, value)
    if obj.MaximumDegree < obj.Degree:
        raise GeometryError(f"{OP}: max_degree {obj.MaximumDegree} is below degree {obj.Degree}")
    if "anisotropy" in params:
        obj.Anisotropy = bool(params["anisotropy"])
    obj.Tolerance3d = DEFAULT_TOLERANCE_3D_MM  # OD-10: not the Surface::Filling 1e-4; a given tolerance_3d sets it below
    for key, prop, convert in (("tolerance_3d", "Tolerance3d", to_mm),
                               ("tolerance_2d", "Tolerance2d", lambda v: to_scalar(v, bare_ok=True)),
                               ("tolerance_g1", "TolAngular", lambda v: math.radians(to_deg(v))),
                               ("tolerance_g2", "TolCurvature", lambda v: to_scalar(v, bare_ok=True))):
        if key in params:
            value = convert(params[key])
            if not value > 0.0:
                raise GeometryError(f"{OP}: {key} must be positive; got {value}")
            setattr(obj, prop, value)
    return {"degree": obj.Degree, "degree_source": "request" if "degree" in params else "default",
            "points_on_curve": obj.PointsOnCurve,
            "iterations": obj.Iterations, "max_degree": obj.MaximumDegree,
            "max_segments": obj.MaximumSegments, "anisotropy": bool(obj.Anisotropy),
            "tolerance_3d_mm": obj.Tolerance3d, "tolerance_2d": obj.Tolerance2d,
            "tolerance_g1_deg": math.degrees(obj.TolAngular), "tolerance_g2": obj.TolCurvature}


def overshoot(face, edges) -> list:
    """[how far the face's box reaches beyond the boundary edges' box, that box's diagonal] in mm."""
    import Part  # noqa: PLC0415

    fb = face.optimalBoundingBox()
    eb = Part.Compound(edges).optimalBoundingBox()
    over = max(eb.XMin - fb.XMin, fb.XMax - eb.XMax, eb.YMin - fb.YMin, fb.YMax - eb.YMax,
               eb.ZMin - fb.ZMin, fb.ZMax - eb.ZMax, 0.0)
    return [over, eb.DiagonalLength]


def measure(face, spec, corner_trim: float = 0.0) -> dict:
    """Sampled distance from the edge to the fill's surface and, with a support,
    the tangent-plane angle between fill and support. The angle is unoriented
    (a fill's normal side is arbitrary); `normals_opposed` says which way it ran.
    `corner_trim` leaves that fraction at each end of the edge out of the angle: at a corner the
    fill's normal is fixed by the two boundaries meeting there, so the constrained fill (which
    blends the support normal out over the end 20%) is only tangent to its support between them."""
    import Part  # noqa: PLC0415

    edge, support = spec["edge"], spec["face"]
    surface = face.Surface
    gap = angle = 0.0
    opposed = []
    for k in range(_SAMPLES):
        p = edge.valueAt(edge.FirstParameter + (edge.LastParameter - edge.FirstParameter) * k / (_SAMPLES - 1))
        u, v = surface.parameter(p)
        gap = max(gap, surface.value(u, v).distanceToPoint(p), face.distToShape(Part.Vertex(p))[0])
        if support is not None and corner_trim <= k / (_SAMPLES - 1) <= 1.0 - corner_trim:
            su, sv = support.Surface.parameter(p)
            raw = math.degrees(face.normalAt(u, v).getAngle(support.normalAt(su, sv)))
            opposed.append(raw > 90.0)
            angle = max(angle, min(raw, 180.0 - raw))
    report = {"edge": f"{spec['obj'].Name}.{spec['sub']}", "continuity": spec["continuity"],
              "support": f"{spec['obj'].Name}.{spec['support']}" if spec["support"] else None,
              "samples": _SAMPLES, "max_gap_mm": gap}
    if support is not None:
        report["max_normal_angle_deg"] = angle
        report["normals_opposed"] = all(opposed) if all(opposed) or not any(opposed) else "mixed"
    if spec["continuity"] == "G2":
        report["g2_measured"] = False  # curvature comparison is SM-30's job
    return report


def _boundary_gap(obj, bounds) -> float:
    """Worst sampled distance from the boundary edges (corners included) to the fill's surface."""
    face = obj.Shape.Faces[0]
    return max(measure(face, s)["max_gap_mm"] for s in bounds)


def _fit_budget(ctx, obj, bounds, settings: dict, over3: float) -> None:
    """BUG-209: raise the approximation budget of a degree-2 retry until it meets its boundary."""
    stock_gap = _boundary_gap(obj, bounds)
    if stock_gap <= _G0_WARN_MM:
        return
    edges = [s["edge"] for s in bounds]
    stock = obj.MaximumSegments, obj.MaximumDegree
    for segments, degree in _RETRY_BUDGETS:
        obj.MaximumSegments, obj.MaximumDegree = segments, degree
        _recompute(ctx, obj)
        shape = obj.Shape
        if (not shape.isNull() and shape.Faces and shape.Faces[0].isValid()
                and overshoot(shape.Faces[0], edges)[0] < _RETRY_GAIN * over3):
            gap = _boundary_gap(obj, bounds)
            if gap <= _G0_WARN_MM:
                settings["max_segments"], settings["max_degree"] = segments, degree
                settings["degree_source"] += (
                    f"; max_segments {segments}, max_degree {degree} to meet the boundary within "
                    f"{_G0_WARN_MM} mm ({stock_gap:.4g} -> {gap:.4g} mm, BUG-209)")
                return
    obj.MaximumSegments, obj.MaximumDegree = stock
    _recompute(ctx, obj)
    settings["degree_source"] += (
        f"; misses its boundary by {stock_gap:.4g} mm and no budget up to max_segments "
        f"{_RETRY_BUDGETS[-1][0]}, max_degree {_RETRY_BUDGETS[-1][1]} met {_G0_WARN_MM} mm (BUG-209)")


def _retry_degree_2(ctx, obj, bounds, settings: dict, fit_budget: bool) -> None:
    """BUG-183: rebuild a ballooned default all-G0 fill at degree 2, keep the better one."""
    edges = [s["edge"] for s in bounds]
    over3, diagonal = overshoot(obj.Shape.Faces[0], edges)
    if over3 <= _RETRY_OVER * diagonal:
        return
    obj.Degree = 2
    _recompute(ctx, obj)
    shape = obj.Shape
    over2 = overshoot(shape.Faces[0], edges)[0] if not shape.isNull() and shape.Faces else None
    if over2 is not None and shape.Faces[0].isValid() and over2 < _RETRY_GAIN * over3:
        settings["degree"] = 2
        settings["degree_source"] = (f"default 3 overshot its boundaries' box by {over3:.4g} mm; "
                                     f"rebuilt at 2 ({over2:.4g} mm, BUG-183)")
        if fit_budget:
            _fit_budget(ctx, obj, bounds, settings, over3)
        return
    obj.Degree = 3
    _recompute(ctx, obj)


def constrained_settings(params) -> dict:
    """Validate the constrained method's settings."""
    out = {}
    for key, default, low in (("max_degree", 8, 2), ("max_segments", 9, 1)):
        value = params.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or value < low:
            raise GeometryError(f"{OP}: {key} must be an integer >= {low}; got {value!r}")
        out[key] = value
    tol = to_mm(params["tolerance_3d"]) if "tolerance_3d" in params else DEFAULT_TOLERANCE_3D_MM
    ang = math.radians(to_deg(params["tolerance_g1"])) if "tolerance_g1" in params else 1e-2
    for key, value in (("tolerance_3d", tol), ("tolerance_g1", ang)):
        if not value > 0.0:
            raise GeometryError(f"{OP}: {key} must be positive; got {value}")
    out["tolerance_3d_mm"], out["tolerance_g1_rad"] = tol, ang
    return out


def constrained_specs(ctx, raw) -> list:
    """The 3 or 4 boundary specs of a constrained fill, as given (the order sets U and V)."""
    if not isinstance(raw, (list, tuple)) or not 3 <= len(raw) <= 4:
        count = len(raw) if isinstance(raw, (list, tuple)) else raw
        raise GeometryError(
            f"{OP}: method=\"constrained\" fills 3 or 4 boundary edges (the first and third face each "
            f"other, as do the second and fourth); got {count!r}. Use method=\"filling\" for an n-sided loop."
        )
    specs = [_edge_spec(ctx, item, f"boundaries[{i}]") for i, item in enumerate(raw)]
    for i, spec in enumerate(specs):
        if spec["continuity"] == "G2":
            raise GeometryError(
                f"{OP}: boundaries[{i}] is G2; GeomFill_ConstrainedFilling holds G0 or G1 per edge "
                f"(use method=\"filling\" for G2)"
            )
    return specs


class ConstrainedFill:
    """FeaturePython proxy: Part.constrainedFilling over linked edges and their support faces (BUG-1064)."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, specs, settings):
        obj.addProperty("App::PropertyLinkSubList", "Boundaries", "Fill",
                        "The 3 or 4 boundary edges; the first and third face each other (U), the second and fourth (V)")
        obj.addProperty("App::PropertyStringList", "Supports", "Fill",
                        "Per boundary: the face (on the edge's object) it leaves tangent to, or empty for position only")
        obj.addProperty("App::PropertyInteger", "MaxDegree", "Fill", "Highest degree of the patch")
        obj.addProperty("App::PropertyInteger", "MaxSegments", "Fill", "Most spans of the patch")
        obj.addProperty("App::PropertyFloat", "Tolerance3d", "Fill", "3D tolerance (mm)")
        obj.addProperty("App::PropertyFloat", "ToleranceAngle", "Fill", "Angular (G1) tolerance (radians)")
        obj.Boundaries = [(s["obj"], [s["sub"]]) for s in specs]
        obj.Supports = [s["support"] for s in specs]
        obj.MaxDegree, obj.MaxSegments = settings["max_degree"], settings["max_segments"]
        obj.Tolerance3d, obj.ToleranceAngle = settings["tolerance_3d_mm"], settings["tolerance_g1_rad"]
        ConstrainedFill(obj)

    @staticmethod
    def bodies(obj):
        """The body each of the supports is on: that of its edge."""
        return [body for body, _subs in obj.Boundaries]

    @followed("Boundaries")
    def execute(self, obj):
        import Part  # noqa: PLC0415

        items = []
        for (source, subs), face_sub in zip(obj.Boundaries, texts(obj, "Supports", self.bodies(obj))):
            items.append((source.Shape.getElement(subs[0]),
                          source.Shape.getElement(face_sub) if face_sub else None))
        obj.Shape = Part.constrainedFilling(
            items, MaxDeg=int(obj.MaxDegree), MaxSeg=int(obj.MaxSegments),
            Tol3d=float(obj.Tolerance3d), TolAng=float(obj.ToleranceAngle))

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        remember(obj, "Supports", bodies=self.bodies(obj))

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def build_constrained(ctx) -> None:
    """method="constrained" (BUG-1064): one Coons-style patch over 3-4 edges with a G0/G1 condition per edge."""
    params = ctx.command.params
    doc = _doc(ctx)
    name = params.get("name", "Filled")
    settings = constrained_settings(params)
    raw = params.get("boundaries")
    if raw is None:
        raw = _wire_boundaries(ctx)
    specs = constrained_specs(ctx, raw)
    _one_frame([s["obj"] for s in specs])
    obj = doc.addObject("Part::FeaturePython", name)
    ConstrainedFill.setup(obj, specs, settings)
    if getattr(obj, "ViewObject", None) is not None:
        obj.ViewObject.Proxy = 0
    _recompute(ctx, obj)
    if obj.Shape.isNull() or len(obj.Shape.Faces) != 1:
        raise GeometryError(f"{OP}: GeomFill_ConstrainedFilling produced no single face")
    face = obj.Shape.Faces[0]
    if not face.isValid() or not face.Area > 0.0:
        raise GeometryError(f"{OP}: GeomFill_ConstrainedFilling produced an invalid face")
    _record(ctx, obj)
    report = {
        "method": "constrained", "feature": obj.Name, "settings": dict(settings),
        "sides": [dict(measure(face, s, corner_trim=0.2), role=("U" if i % 2 == 0 else "V") + ("0" if i < 2 else "1"))
                  for i, s in enumerate(specs)],
        "area_mm2": face.Area,
        "note": "sampled measurement of the kernel result; SM-30 is the continuity check",
    }
    ctx.artifacts.append(OperationArtifact(kind="fill_report", payload=report))
    for item in report["sides"]:
        if item["max_gap_mm"] > _G0_WARN_MM:
            ctx.warnings.append(f"{obj.Name}: {item['edge']} is {item['max_gap_mm']:.4g} mm off the fill")
        if item["continuity"] != "G0" and item.get("max_normal_angle_deg", 0.0) > _G1_WARN_DEG:
            ctx.warnings.append(
                f"{obj.Name}: {item['edge']} meets {item['support']} at up to "
                f"{item['max_normal_angle_deg']:.3g} deg, above {_G1_WARN_DEG} deg")


def build(ctx) -> None:
    """Create the Surface::Filling feature and report what the kernel achieved."""
    if ctx.command.params.get("method") == "constrained":
        build_constrained(ctx)
        return
    import Surface  # noqa: F401, PLC0415  (registers Surface::Filling)

    params = ctx.command.params
    doc = _doc(ctx)
    name = params.get("name", "Filled")
    raw = params.get("boundaries")
    if raw is None:
        raw = _wire_boundaries(ctx)
    if not isinstance(raw, (list, tuple)) or not raw:
        raise GeometryError(f"{OP}: boundaries must be a non-empty list of edges")
    specs = [_edge_spec(ctx, item, f"boundaries[{i}]") for i, item in enumerate(raw)]
    guides = [_edge_spec(ctx, item, f"guides[{i}]") for i, item in enumerate(params.get("guides") or ())]
    from .partdesign import frame_option  # noqa: PLC0415

    world = frame_option(params, OP)
    linked = [s["obj"] for s in specs + guides] + [
        _split(ctx, item, f"points[{i}]")[0] for i, item in enumerate(params.get("points") or ())
        if not isinstance(item, (list, tuple))]
    frame = _one_frame(linked)  # before the loop is chained: edges in two frames do not meet
    bounds = _chain(specs)

    links = _unshare(ctx, doc, name, bounds)
    obj = doc.addObject("Surface::Filling", name)
    settings = _settings(ctx, obj)
    obj.BoundaryEdges = [(o, sub) for o, sub, _ in links]
    obj.BoundaryFaces = [face for _, _, face in links]
    obj.BoundaryOrder = [ORDERS[s["continuity"]] for s in bounds]
    if guides:
        obj.UnboundEdges = [(s["obj"], s["sub"]) for s in guides]
        obj.UnboundFaces = [s["support"] for s in guides]
        obj.UnboundOrder = [ORDERS[s["continuity"]] for s in guides]
    points = _points(ctx, doc, name, frame if world else None, _holder(linked))
    if points:
        obj.Points = [(o, sub) for o, sub, _ in points]
    _recompute(ctx, obj)
    if obj.Shape.isNull() or not obj.Shape.Faces:
        raise GeometryError(f"{OP}: Surface::Filling produced no face")
    if ("degree" not in ctx.command.params and obj.Degree == 3 and obj.MaximumDegree >= 2
            and all(s["continuity"] == "G0" for s in bounds + guides)):
        _retry_degree_2(ctx, obj, bounds, settings,
                        fit_budget="max_segments" not in params and "max_degree" not in params)
    face = obj.Shape.Faces[0]
    if not face.isValid():
        raise GeometryError(f"{OP}: Surface::Filling produced an invalid face")
    if len(obj.Shape.Faces) != 1 or not face.Area > 0.0:
        raise GeometryError(f"{OP}: Surface::Filling produced {len(obj.Shape.Faces)} face(s) of area "
                            f"{face.Area:.4g} mm2 for {len(bounds)} boundary edge(s); expected one face")
    _record(ctx, obj)

    import Part  # noqa: PLC0415

    report = {
        "method": "filling", "feature": obj.Name, "settings": settings,
        "boundaries": [measure(face, s) for s in bounds],
        "guides": [measure(face, s) for s in guides],
        "points": [{"point": f"{o.Name}.{sub}", "xyz_mm": [p.x, p.y, p.z],
                    "distance_mm": face.distToShape(Part.Vertex(p))[0]} for o, sub, p in points],
        "boundary_copies": [f"{o.Name} <- {s['obj'].Name}.{s['support'] or s['sub']}"
                            for (o, _, _), s in zip(links, bounds) if o is not s["obj"]],
        "area_mm2": face.Area,
        "overshoot_mm": overshoot(face, [s["edge"] for s in bounds]),
        "note": "sampled measurement of the kernel result; SM-30 is the continuity check",
    }
    ctx.artifacts.append(OperationArtifact(kind="fill_report", payload=report))
    for item in report["boundaries"] + report["guides"]:
        if item["max_gap_mm"] > _G0_WARN_MM:
            ctx.warnings.append(f"{obj.Name}: {item['edge']} is {item['max_gap_mm']:.4g} mm off the fill")
        if item["continuity"] != "G0" and item.get("max_normal_angle_deg", 0.0) > _G1_WARN_DEG:
            ctx.warnings.append(
                f"{obj.Name}: {item['edge']} meets {item['support']} at up to "
                f"{item['max_normal_angle_deg']:.3g} deg, above {_G1_WARN_DEG} deg"
            )
    over, diagonal = report["overshoot_mm"]
    if over > _BULGE_WARN * diagonal:
        ctx.warnings.append(
            f"{obj.Name}: the fill reaches {over:.4g} mm beyond its boundaries' box (diagonal "
            f"{diagonal:.4g} mm); the plate may have ballooned (BUG-183): try degree 2, max_degree 3")
    for item in report["points"]:
        if item["distance_mm"] > _G0_WARN_MM:
            ctx.warnings.append(f"{obj.Name}: misses {item['point']} by {item['distance_mm']:.4g} mm")
