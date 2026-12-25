# SPDX-License-Identifier: LGPL-2.1-or-later
"""Wrap (``CAD.WRAP``): emboss, deboss or scribe a flat sketch onto a cylinder, cone, plane, sphere or free-form face.

The sketch is a flat pattern; the wrap keeps its lengths (a cylinder and a cone develop flat, so the map is
isometric and a wrapped area equals the sketch area). The sketch plane must be parallel to the cylinder or
cone axis, or to the plane face, and the pattern lands on the side of the surface that faces the sketch plane:

* cylinder: sketch x becomes arc length around the axis, measured from the line nearest the sketch plane (turn
  the pattern with ``angle``), sketch y stays the distance along the axis;
* cone: the sketch is developed about the cone apex, with the origin at its axial station; x is arc length
  there, and a distance along the axis in the sketch is a distance along the generator;
* plane: the sketch is projected straight onto the face;
* sphere (BUG-915): mapped along great circles from the sketch origin; any other face (torus, B-spline): projected
  along the sketch normal. Neither can be isometric, so the report carries ``max_stretch`` and a warning says so.

``emboss`` raises the footprint by ``depth`` and fuses it, ``deboss`` cuts it that deep, ``scribe`` only splits the
face along the wrapped curves (open curves must cross the face edge to edge). The footprint is built on the
surface itself and thickened with a filled offset, so walls follow the surface normal. Curves are sampled and
interpolated in the surface's parameter space; the sampling doubles until the wrapped boundary is within 1e-4 mm of
the exact map and that error is reported as ``max_wrap_error_mm``. Holes in the sketch (inner loops) stay holes.
A pattern that leaves the face, or is wider than the circumference, is refused.
"""

from __future__ import annotations

import math

from ..facade.envelope import OperationArtifact
from .feature_common import (TOL_MM, check_solid, cut_refined, face_of, fuse_refined, is_sketch, plane_normal,
                             profile_edges, publish, refuse, sorted_wires)
from .handlers import GeometryError, HandlerContext, _foamcad, _require
from .units import to_deg, to_mm
from .volume import volume as precise_volume

OP = "CAD.WRAP"
MODES = ("emboss", "deboss", "scribe")
WRAP_TOL_MM = 1e-4
SAMPLE_STEPS = (16, 32, 64, 128, 256)


class _Map:
    """The isometric map from the sketch plane to a cylinder or cone (a callable world point -> wrapped point)."""

    def __init__(self, kind, apex, axis, radius, r0, e, sigma, alpha, station, angle, origin):
        self.kind, self.apex, self.axis, self.radius = kind, apex, axis, radius
        self.r0, self.e, self.sigma, self.alpha, self.station, self.angle = r0, e, sigma, alpha, station, angle
        self.origin = origin

    def phi_of(self, point):
        """The unwrapped angle about the axis of the wrapped point (also the circumference measure)."""
        d = point - self.apex
        if self.kind == "cylinder":
            return d.dot(self.e) / self.radius + self.angle
        y = self.sigma * (point - self.origin).dot(self.axis) + self.station
        return math.atan2(d.dot(self.e), y) / math.sin(self.alpha) + self.angle

    def __call__(self, point):
        d = point - self.apex
        if self.kind == "cylinder":
            phi = d.dot(self.e) / self.radius + self.angle
            return self.apex + self.axis * d.dot(self.axis) + (self.r0 * math.cos(phi) + self.e * math.sin(phi)) * self.radius
        x = d.dot(self.e)
        y = self.sigma * (point - self.origin).dot(self.axis) + self.station
        length = math.hypot(x, y)
        phi = math.atan2(x, y) / math.sin(self.alpha) + self.angle
        ring = (self.r0 * math.cos(phi) + self.e * math.sin(phi)) * (length * math.sin(self.alpha))
        return self.apex + self.axis * (self.sigma * length * math.cos(self.alpha)) + ring


class _FreeMap:
    """BUG-915: the map onto a face that cannot be unrolled (sphere, torus, free-form), not isometric.

    * sphere: the exponential map at the point nearest the sketch origin -- a sketch point at distance rho from the
      origin lands rho along a great circle, in the same direction, so distances from the origin are exact and
      areas are stretched away from it (a sphere has no isometric map to the plane);
    * other faces: the sketch is projected along its own normal onto the face.
    The stretch of the outlines is measured and reported as ``max_stretch``.
    """

    free = True

    def __init__(self, face, ref, n_s, origin, angle_deg):
        import Part  # noqa: PLC0415

        self.face, self.ref, self.n_s, self.origin = face, ref, n_s, origin
        self.angle = math.radians(angle_deg)
        self.kind = type(face.Surface).__name__
        if self.kind == "Sphere":
            surface = face.Surface
            self.radius, self.centre = surface.Radius, surface.Center
            n0 = origin - self.centre
            if n0.Length < 1e-9:
                raise refuse(OP, f"the sketch origin is at the centre of the sphere {ref}")
            n0.normalize()
            self.n0 = n0
        self._part = Part

    def __call__(self, point):
        if self.kind == "Sphere":
            FoamApp = _foamcad()
            v = point - self.origin
            v = v - self.n0 * v.dot(self.n0)
            rho = (point - self.origin).Length
            if v.Length < 1e-12:
                return self.centre + self.n0 * self.radius
            direction = v * (1.0 / v.Length)
            if abs(self.angle) > 1e-12:
                direction = FoamApp.Rotation(self.n0, math.degrees(self.angle)).multVec(direction)
            theta = rho / self.radius
            if theta > math.pi * 0.95:
                raise refuse(OP, f"the sketch reaches {math.degrees(theta):.0f} degrees of arc on {self.ref}; keep it "
                                 f"within one hemisphere of its origin")
            return self.centre + (self.n0 * math.cos(theta) + direction * math.sin(theta)) * self.radius
        line = self._part.makeLine(point - self.n_s * 1.0e4, point + self.n_s * 1.0e4)
        hits = [v.Point for v in self.face.section(line).Vertexes]
        if not hits:
            raise refuse(OP, f"the sketch does not project onto {self.ref}: a ray along the sketch normal misses the "
                             f"face; move the sketch over the face")
        return min(hits, key=lambda h: (h - point).Length)


def _stretch(mapper, wires):
    """Largest relative change in length of the sketch outlines under ``mapper`` (0 = isometric)."""
    worst = 0.0
    for wire in wires:
        pts = wire.discretize(Number=64)
        mapped = [mapper(p) for p in pts]
        for a, b, ma, mb in zip(pts, pts[1:], mapped, mapped[1:]):
            length = (b - a).Length
            if length > 1e-9:
                worst = max(worst, abs((mb - ma).Length / length - 1.0))
    return worst


def _origin_of(obj, edges):
    if is_sketch(obj):
        return obj.Placement.Base
    return edges[0].Vertexes[0].Point


def _make_map(face, ref, n_s, origin, angle_deg):
    FoamApp = _foamcad()
    surface = face.Surface
    kind = type(surface).__name__
    axis = surface.Axis
    axis.normalize()
    centre = surface.Center if kind == "Cylinder" else surface.Apex
    off_axis = abs(n_s.dot(axis))
    if off_axis > 1e-6:
        raise refuse(OP, f"the sketch plane must be parallel to the {kind.lower()} axis of {ref}, but its normal is "
                         f"{math.degrees(math.asin(min(1.0, off_axis))):.3g} degrees off perpendicular to the axis; "
                         f"sketch on a plane through or beside the axis")
    side = n_s.dot(origin - centre)
    r0 = n_s * (1.0 if side >= -TOL_MM else -1.0)  # a plane through the axis: its front
    e = axis.cross(r0)
    e.normalize()
    angle = math.radians(angle_deg)
    if kind == "Cylinder":
        return _Map("cylinder", centre, axis, surface.Radius, r0, e, 1.0, math.pi / 2, 0.0, angle, origin)
    u0, u1, v0, v1 = face.ParameterRange
    probe = surface.value(0.5 * (u0 + u1), 0.5 * (v0 + v1))
    sigma = 1.0 if (probe - centre).dot(axis) >= 0 else -1.0
    alpha = abs(surface.SemiAngle)
    station = sigma * (origin - centre).dot(axis) / math.cos(alpha)
    if station <= 1e-9:
        raise refuse(OP, f"the sketch origin is at or beyond the apex of the cone {ref}; place the sketch on the "
                         f"side of the apex where the face is")
    return _Map("cone", centre, axis, 0.0, r0, e, sigma, alpha, station, angle, origin)


def _oriented_edges(wire):
    """[(edge, forward)] of ``wire`` in chain order."""
    edges = list(wire.OrderedEdges)
    n = len(edges)

    def ends(edge):
        return edge.valueAt(edge.FirstParameter), edge.valueAt(edge.LastParameter)

    if n == 1:
        return [(edges[0], True)]
    first, last = ends(edges[0])
    nxt = ends(edges[1])
    forward = min((last - p).Length for p in nxt) <= min((first - p).Length for p in nxt)
    out = [(edges[0], forward)]
    tail = last if forward else first
    for edge in edges[1:]:
        a, b = ends(edge)
        fwd = (a - tail).Length <= (b - tail).Length
        out.append((edge, fwd))
        tail = b if fwd else a
    return out


def _edge_points(edge, forward, steps, offset=0.0):
    first, last = edge.FirstParameter, edge.LastParameter
    if not forward:
        first, last = last, first
    return [edge.valueAt(first + (last - first) * (k + offset) / steps) for k in range(steps + 1 if offset == 0 else steps)]


def _unwrap(u, previous):
    if previous is None:
        return u
    two_pi = 2.0 * math.pi
    return u + two_pi * round((previous - u) / two_pi)


def _uv_loop(surface, mapper, oriented, steps):
    """The wire as a list of 2D B-spline curves in the surface's parameter space, plus the largest 3D error."""
    import Part  # noqa: PLC0415

    FoamApp = _foamcad()
    V2 = FoamApp.Base.Vector2d
    curves, error, previous_u, uvs = [], 0.0, None, []
    for edge, forward in oriented:
        pts = [mapper(p) for p in _edge_points(edge, forward, steps)]
        row = []
        for p in pts:
            u, v = surface.parameter(p)
            u = _unwrap(u, previous_u)
            previous_u = u
            row.append(V2(u, v))
        params = [k / steps for k in range(steps + 1)]
        curve = Part.Geom2d.BSplineCurve2d()
        curve.interpolate(Points=row, Parameters=params)
        mids = _edge_points(edge, forward, steps, offset=0.5)
        for k, exact in enumerate(mids):
            t = (k + 0.5) / steps
            uv = curve.value(t)
            error = max(error, (surface.value(uv.x, uv.y) - mapper(exact)).Length)
        curves.append(curve)
        uvs += row
    return curves, error, uvs


def _signed_area(uvs):
    return 0.5 * sum(a.x * b.y - b.x * a.y for a, b in zip(uvs, uvs[1:] + uvs[:1]))


def _curved_footprint(face, ref, mapper, wires, ctx):
    """(footprint face, max wrap error, sample points of the outlines) on a cylinder or cone host face."""
    import Part  # noqa: PLC0415

    surface = face.Surface
    faces, worst, outline = [], 0.0, []
    for wire in wires:
        oriented = _oriented_edges(wire)
        for steps in SAMPLE_STEPS:
            curves, error, uvs = _uv_loop(surface, mapper, oriented, steps)
            if error <= 0.1 * WRAP_TOL_MM:
                break
        if error > WRAP_TOL_MM:
            raise GeometryError(f"{OP}: the wrapped outline cannot be fitted to {WRAP_TOL_MM:g} mm "
                                f"(best {error:.3g} mm after {steps} steps per edge); simplify the sketch")
        if _signed_area(uvs) < 0:  # keep every loop counter-clockwise in (u, v): the face is the inside
            oriented = [(e, not f) for e, f in reversed(oriented)]
            curves, error, uvs = _uv_loop(surface, mapper, oriented, steps)
        worst = max(worst, error)
        shapes = [c.toShape(surface) for c in curves]
        loop = Part.Wire(shapes)
        patch = Part.Face(surface, loop)
        patch.fix(1e-7, 1e-7, 1e-4)
        if not patch.isValid():
            raise GeometryError(f"{OP}: the wrapped outline of a loop does not form a valid face on {ref}")
        faces.append(patch)
        outline += [surface.value(p.x, p.y) for p in uvs]
    return _combine(faces), worst, outline


def _combine(faces):
    """Even-odd combination of loop faces: a loop inside one other loop is a hole, inside two is an island."""
    faces = sorted(faces, key=lambda f: -f.Area)
    footprint = None
    for index, f in enumerate(faces):
        depth = sum(1 for g in faces[:index] if abs(f.common(g).Area - f.Area) < 1e-6 * max(1.0, f.Area))
        if footprint is None:
            footprint = f
        elif depth % 2 == 0:
            footprint = footprint.fuse(f)
        else:
            footprint = footprint.cut(f)
    return footprint


def _check_inside(face, ref, points):
    import Part  # noqa: PLC0415

    worst, where = 0.0, None
    for p in points:
        d = face.distToShape(Part.Vertex(p))[0]
        if d > worst:
            worst, where = d, p
    if worst > TOL_MM:
        raise refuse(OP, f"the wrapped sketch leaves {ref}: its outline is {worst:.3g} mm outside the face (near "
                         f"[{where.x:.3g}, {where.y:.3g}, {where.z:.3g}]); move or shrink the sketch, or pick the "
                         f"neighbouring face too")


def _circumference_check(mapper, wires, face, ref):
    phis = [mapper.phi_of(p) for wire in wires for p in wire.discretize(Number=64)]
    span = max(phis) - min(phis)
    full = 2.0 * math.pi
    if span >= full * (1.0 - 1e-9):
        raise refuse(OP, f"the sketch is wider than the circumference of {ref} (it spans "
                         f"{math.degrees(span):.4g} degrees of {math.degrees(full):.4g}); make it narrower")


def _fit_curve(edge, forward, mapper):
    """(3D B-spline through the wrapped edge, sample points, error): the sampling doubles to 1e-4 mm."""
    import Part  # noqa: PLC0415

    for steps in SAMPLE_STEPS:
        pts = [mapper(p) for p in _edge_points(edge, forward, steps)]
        curve = Part.BSplineCurve()
        curve.interpolate(Points=pts, Parameters=[k / steps for k in range(steps + 1)])
        mids = _edge_points(edge, forward, steps, offset=0.5)
        error = max((curve.value((k + 0.5) / steps) - mapper(m)).Length for k, m in enumerate(mids))
        if error <= 0.1 * WRAP_TOL_MM:
            break
    if error > WRAP_TOL_MM:
        raise GeometryError(f"{OP}: the wrapped curve cannot be fitted to {WRAP_TOL_MM:g} mm (best {error:.3g} "
                            f"mm after {steps} steps per edge); simplify the sketch")
    return curve, pts, error


def _scribe_tools(face, ref, mapper, wires, ctx):
    """Split tool sets for a scribe on a cylinder or cone, best first: closed loops are footprint faces (an exact
    coincident imprint); open curves are the fitted 3D curves, or (second choice, for curves the kernel will not
    take as lying on the face) the section of the face with a wall through the curve along the face normal."""
    import Part  # noqa: PLC0415

    surface = face.Surface
    base, worst = [], 0.0
    closed = [w for w in wires if w.isClosed()]
    if closed:
        footprint, error, _ = _curved_footprint(face, ref, mapper, closed, ctx)
        base.append(footprint)
        worst = max(worst, error)
    splines, walls = [], []
    for wire in (w for w in wires if not w.isClosed()):
        for edge, forward in _oriented_edges(wire):
            curve, pts, error = _fit_curve(edge, forward, mapper)
            worst = max(worst, error)
            shape = curve.toShape()
            shape.fixTolerance(max(1e-7, 4.0 * error))
            splines.append(shape)
            steps = len(pts) - 1
            sides = []
            for sign in (-1.0, 1.0):
                shifted = []
                for q in pts:
                    u, v = surface.parameter(q)
                    shifted.append(q + surface.normal(u, v) * sign)
                rail = Part.BSplineCurve()
                rail.interpolate(Points=shifted, Parameters=[k / steps for k in range(steps + 1)])
                sides.append(rail.toShape())
            walls.append(Part.makeRuledSurface(*sides))
    if not splines:
        return [base], worst
    sets = [base + [Part.makeCompound(splines)]]
    section = face.section(Part.makeCompound(walls))
    if section.Edges:
        sets.append(base + [Part.makeCompound(list(section.Edges))])
    return sets, worst


def wrap(ctx: HandlerContext) -> None:
    """CAD.WRAP: emboss, deboss or scribe a sketch onto a cylinder, cone or plane face."""
    import BOPTools.SplitAPI as SplitAPI  # noqa: PLC0415
    import Part  # noqa: PLC0415

    FoamApp = _foamcad()
    p = ctx.command.params
    mode = str(p.get("mode", "emboss")).lower()
    if mode not in MODES:
        raise refuse(OP, f"mode {mode!r} must be one of: {', '.join(MODES)}")
    host, index, face = face_of(ctx, OP, _require(ctx, "face"))
    ref = f"{host.Name}.Face{index}"
    if p.get("base") is not None and str(p["base"]) != host.Name:
        raise refuse(OP, f"face {ref} is not on base {p['base']}")
    if not host.Shape.Solids:
        raise refuse(OP, f"{host.Name} has no solid to wrap onto")
    kind = type(face.Surface).__name__
    sketch_name = p.get("sketch")
    if sketch_name is None:
        raise refuse(OP, "pass sketch: the flat sketch to wrap")
    depth = None
    if mode != "scribe":
        if p.get("depth") is None:
            raise refuse(OP, f"{mode} needs depth: how far to raise or cut the pattern")
        depth = to_mm(p["depth"])
        if depth <= 0:
            raise refuse(OP, "depth must be greater than zero")
    sketch, edges = profile_edges(ctx, OP, sketch_name, "sketch")
    wires = sorted_wires(OP, edges, "sketch")
    if mode != "scribe":
        for number, wire in enumerate(wires, 1):
            if not wire.isClosed():
                raise refuse(OP, f"loop {number} of {sketch.Name} is open; {mode} needs closed outlines (use "
                                 f"mode=scribe for open curves)")
    n_s = plane_normal(sketch, wires)
    n_s.normalize()
    origin = _origin_of(sketch, edges)
    angle = to_deg(p["angle"]) if p.get("angle") is not None else 0.0
    base_shape = host.Shape
    report = {"mode": mode, "host_face": ref, "depth_mm": depth, "tolerance": {"wrap_error_mm": WRAP_TOL_MM}}
    if kind == "Plane":
        n_f = face.normalAt(0, 0)
        n_f.normalize()
        cross = n_s.cross(n_f).Length
        if cross > 1e-6:
            raise refuse(OP, f"the sketch plane must be parallel to the plane face {ref}; it is "
                             f"{math.degrees(math.asin(min(1.0, cross))):.3g} degrees off")
        shift = n_f * (n_f.dot(face.CenterOfMass - origin))
        moved = [e.copy() for e in edges]
        for e in moved:
            e.translate(shift)
        _check_inside(face, ref, [pt for e in moved for pt in e.discretize(Number=32)])
        flat = [Part.Face(w) for w in sorted_wires(OP, moved, "sketch")] if mode != "scribe" else None
        error, tool_sets = 0.0, [[Part.makeCompound(moved)]]
        footprint = _combine(flat) if flat else None
        report["surface"] = "plane"
    else:
        if kind in ("Cylinder", "Cone"):
            mapper = _make_map(face, ref, n_s, origin, angle)
            _circumference_check(mapper, wires, face, ref)
        else:
            mapper = _FreeMap(face, ref, n_s, origin, angle)
            report["max_stretch"] = round(_stretch(mapper, wires), 6)
            ctx.warnings.append(f"{OP}: {ref} is a {kind.lower()} face and cannot be unrolled; the sketch is "
                                f"{'mapped along great circles from its origin' if kind == 'Sphere' else 'projected along its normal'}"
                                f" and its outlines stretch by up to {100 * report['max_stretch']:.2f}%")
        if mode == "scribe":
            tool_sets, error = _scribe_tools(face, ref, mapper, wires, ctx)
            footprint, outline = None, []
        else:
            footprint, error, outline = _curved_footprint(face, ref, mapper, wires, ctx)
        if mode != "scribe":  # a scribe curve may run past the face; only the part on the face is imprinted
            _check_inside(face, ref, outline)
        report["surface"] = kind.lower()
    report["max_wrap_error_mm"] = round(error, 12)
    name = str(p["name"]) if p.get("name") else f"{host.Name}_Wrap"
    if mode == "scribe":
        result = None
        for tools in tool_sets:
            try:
                candidate = SplitAPI.slice(base_shape, tools, "Standard")
            except Exception:  # noqa: BLE001 - the next tool set is tried; the last failure is reported below
                continue
            if len(candidate.Faces) > len(base_shape.Faces):
                result = candidate
                break
        if result is None:
            raise refuse(OP, f"the scribed curves do not divide {ref}: an open curve must cross the face from edge "
                             f"to edge, a closed one must lie inside it")
        drift = abs(precise_volume(result) - precise_volume(base_shape))
        if not result.isValid() or drift > 1e-6 * max(1.0, base_shape.Volume):
            raise GeometryError(f"{OP}: scribing {ref} changed the solid (volume drift {drift:.3g} mm3); the "
                                f"result was rejected")
        report["faces_before"], report["faces_after"] = len(base_shape.Faces), len(result.Faces)
        report["volume_change_mm3"] = 0.0
        report["tolerance"]["volume_drift_relative"] = 1e-6
    else:
        report["footprint_area_mm2"] = round(footprint.Area, 9)
        if kind == "Plane":
            outward = n_f
            solid_tool = footprint.extrude(outward * (depth if mode == "emboss" else -depth))
        else:
            probe = outline[0]
            u, v = face.Surface.parameter(probe)
            host_normal = face.normalAt(u, v)
            patch = next(f for f in footprint.Faces if f.distToShape(Part.Vertex(probe))[0] < TOL_MM)
            up, vp = patch.Surface.parameter(probe)
            facing = 1.0 if patch.normalAt(up, vp).dot(host_normal) > 0 else -1.0
            direction = 1.0 if mode == "emboss" else -1.0
            solid_tool = footprint.makeOffsetShape(facing * direction * depth, 1e-6, False, False, 0, 0, True)
            if solid_tool is not None and not solid_tool.isNull() and not solid_tool.Solids and solid_tool.Shells:
                # a sphere patch offsets to a closed shell that is not yet a solid: close it, outward-facing
                try:
                    closed = Part.Solid(solid_tool.Shells[0])
                    if closed.Volume < 0:
                        closed.reverse()
                    solid_tool = closed
                except Exception:  # noqa: BLE001 - the "could not be built" refusal below names it
                    pass
        if solid_tool is None or solid_tool.isNull() or not solid_tool.Solids or solid_tool.Volume <= 0:
            raise GeometryError(f"{OP}: the {mode} body could not be built on {ref}; try a smaller depth")
        solid_tool = Part.makeCompound(solid_tool.Solids) if len(solid_tool.Solids) > 1 else solid_tool.Solids[0]
        result = fuse_refined(base_shape, solid_tool) if mode == "emboss" else cut_refined(base_shape, solid_tool)
        check_solid(OP, result, f"{mode}ed {host.Name}")
        change = result.Volume - base_shape.Volume
        if (mode == "emboss" and change <= 1e-9) or (mode == "deboss" and change >= -1e-9):
            raise GeometryError(f"{OP}: the {mode} changed no material on {ref}; check the depth and that the "
                                f"pattern is on the face")
        report["volume_change_mm3"] = round(change, 9)
    made = publish(ctx, OP, result, "Wrap", consumed=(host,), name=name)
    report["result"] = made.Name
    ctx.artifacts.append(OperationArtifact(kind="wrap_report", payload=report))


WRAP_HANDLERS = {OP: wrap}
