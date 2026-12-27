# SPDX-License-Identifier: LGPL-2.1-or-later
"""B3 / SF-3: new surfaces from curves -- ruled, planar, profile and boundary patches.

- ``CAD.SURFACE.RULED``: a ruled face between two curves; the pairing of their
  directions is chosen automatically (least twist) unless ``align`` says so.
- ``CAD.SURFACE.PLANAR``: a planar face from closed planar boundary curves (holes
  by nesting); the planarity deviation is measured and a boundary that is not
  planar within ``tolerance`` is refused with the worst edge named.
- ``CAD.SURFACE.PROFILE``: surface output of Pad / Revolve / Sweep for open (or
  closed) profiles -- extrude, revolve or sweep a wire into a shell.
- ``CAD.SURFACE.BOUNDARY``: a patch bounded by 2 or 4 curves with per-edge
  tangency G0 / G1 / G2 taken from a support face. Built as a Hermite boundary
  sum (surface_fit.BoundarySum: exact position and cross derivatives on every
  boundary), fitted by a least-squares B-spline, and *measured*: boundary gap,
  tangent angle and normal-curvature difference are read back at stations along
  each constrained edge and the call is refused with the worst station located
  when a tolerance is exceeded. Spike CR-10 (see the B3 report) records the
  outcome against OCCT's own ``BRepFill_Filling`` route.

Every result is a FeaturePython with links, so editing a source recomputes it.
"""

from __future__ import annotations

import math

from ..facade.envelope import OperationArtifact
from ..facade.params import input_error
from . import surface_fit as fit
from .face_links import followed, remember, texts
from .handlers import GeometryError, HandlerContext, _doc, _object
from .surface_utils import SurfaceUtilityError, _Feature, _fail, _finish, _foamcad, _length
from .units import UnitError, to_deg, to_scalar

OPS = {"ruled": "CAD.SURFACE.RULED", "planar": "CAD.SURFACE.PLANAR",
       "profile": "CAD.SURFACE.PROFILE", "boundary": "CAD.SURFACE.BOUNDARY"}
ALIGN = ("auto", "keep", "reverse")
KINDS = ("extrude", "revolve", "sweep")
AXES = ("X", "Y", "Z")
PROFILE_DIRECTIONS = ("normal", "X", "Y", "Z")
#: Loop slots of a four-edge boundary that sit at v = 1 and u = 1 (the others sit at 0).
HIGH_SIDES = (1, 2)
LEVELS = ("G0", "G1", "G2")
#: Planarity of a planar-surface boundary, mm.
PLANAR_TOLERANCE_MM = 0.01
#: Boundary patch defaults: gap, tangent angle (deg), pole count per direction, stations per edge.
BOUNDARY_GAP_MM = 0.01
BOUNDARY_ANGLE_DEG = 0.5
BOUNDARY_POLES = 12
BOUNDARY_SAMPLES = 41
STATIONS = 17
#: G2 pass: |curvature difference| <= abs + rel * |support curvature|  (1/mm).
G2_ABS = 1e-3
G2_REL = 0.05
JOIN_MM = 1e-4


# ------------------------------------------------------------------ curve helpers


def curve_of(links, pieces=False):
    """One shape (edge or wire) from the (object, subs) links of one curve reference. M7 O1: with ``pieces`` (an
    extrude) curves that do not join (two separate lines of one sketch) are a compound of their wires."""
    edges = []
    for obj, subs in links:
        subs = [s for s in (subs or []) if s]
        edges.extend([obj.Shape.getElement(s) for s in subs] if subs else list(obj.Shape.Edges))
    return _joined(edges, pieces)


def _joined(edges, pieces=False):
    _, Part = _foamcad()
    if not edges:
        raise SurfaceUtilityError("the reference has no edges")
    if len(edges) == 1:
        return edges[0]
    groups = Part.sortEdges(edges)
    if len(groups) != 1 and pieces:
        return Part.Compound([Part.Wire(group) for group in groups])
    if len(groups) != 1:
        raise SurfaceUtilityError(f"the {len(edges)} edges do not form one connected curve "
                                  f"({len(groups)} pieces)")
    return Part.Wire(groups[0])


def _ends(shape):
    if shape.ShapeType == "Edge":
        return shape.valueAt(shape.FirstParameter), shape.valueAt(shape.LastParameter)
    verts = shape.OrderedVertexes
    return verts[0].Point, verts[-1].Point


def ruled(a, b, align="auto"):
    """A ruled face between curves *a* and *b*, and the report."""
    _, Part = _foamcad()
    a, b = a.copy(), b.copy()
    if a.isClosed() != b.isClosed():
        raise SurfaceUtilityError("one curve is closed and the other is open; a ruled surface needs two "
                                  "open curves or two closed curves")
    a0, a1 = _ends(a)
    b0, b1 = _ends(b)
    straight, crossed = a0.distanceToPoint(b0) + a1.distanceToPoint(b1), a0.distanceToPoint(b1) + a1.distanceToPoint(b0)
    flipped = align == "reverse" or (align == "auto" and crossed < straight)
    try:  # M7 D-B040-1: 1 keeps, 2 reverses; without it makeRuledSurface aligns the curves itself
        face = Part.makeRuledSurface(a, b, 2 if flipped else 1)
    except Exception as exc:  # noqa: BLE001 - OCCT message is the reason
        raise SurfaceUtilityError(f"the ruled surface could not be built ({exc})") from None
    if face.Area <= 1e-9 or not face.isValid():
        raise SurfaceUtilityError("the two curves give a degenerate or invalid ruled surface (are they "
                                  "the same curve?)")
    return face, {"align": "reverse" if flipped else "keep", "auto_aligned": align == "auto",
                  "length_1_mm": a.Length, "length_2_mm": b.Length, "area_mm2": face.Area,
                  "twist_saved_mm": (max(straight, crossed) - min(straight, crossed)) if align == "auto" else 0.0}


def folded(face, nu=36, nv=6) -> bool:
    """True when *face* turns back on itself: the normals of neighbouring samples point opposite ways (BUG-3767)."""
    u0, u1, v0, v1 = face.ParameterRange
    rows = []
    for i in range(nu):
        row = []
        for j in range(nv):
            try:
                row.append(face.normalAt(u0 + (u1 - u0) * (i + 0.5) / nu, v0 + (v1 - v0) * (j + 0.5) / nv))
            except Exception:  # noqa: BLE001 - a degenerate point has no normal
                row.append(None)
        rows.append(row)
    pairs = [(rows[i][j], rows[i + 1][j]) for i in range(nu - 1) for j in range(nv)]
    pairs += [(rows[i][j], rows[i][j + 1]) for i in range(nu) for j in range(nv - 1)]
    return any(a is not None and b is not None and a.dot(b) < -0.5 for a, b in pairs)


def fit_plane(points):
    """(centre, unit normal, max deviation index list) of the best plane through points (x, y, z)."""
    import numpy as np  # noqa: PLC0415

    p = np.array(points, dtype=float)
    centre = p.mean(axis=0)
    _, _, vt = np.linalg.svd(p - centre)
    normal = vt[2]
    return centre, normal, np.abs((p - centre) @ normal)


def planar(shapes, tolerance=PLANAR_TOLERANCE_MM):
    """A planar face (with holes by nesting) from closed curves, and the report."""
    _, Part = _foamcad()
    edges = [e for s in shapes for e in (s.Edges if s.ShapeType != "Edge" else [s])]
    if not edges:
        raise SurfaceUtilityError("no boundary edges")
    groups = Part.sortEdges(edges)
    wires = []
    for group in groups:
        wire = Part.Wire(group)
        if not wire.isClosed():
            raise SurfaceUtilityError(f"a boundary loop of {len(group)} edge(s) is not closed (gap "
                                      f"{_gap(wire):.4g} mm); close it first")
        wires.append(wire)
    points, owner = [], []
    for k, e in enumerate(edges):
        for i in range(9):
            points.append(tuple(e.valueAt(e.FirstParameter + (e.LastParameter - e.FirstParameter) * i / 8)))
            owner.append(k)
    centre, normal, dev = fit_plane(points)
    worst = int(dev.argmax())
    if dev[worst] > tolerance:
        raise SurfaceUtilityError(
            f"the boundary is not planar: edge {owner[worst] + 1} of {len(edges)} lies {dev[worst]:.4g} mm "
            f"off the best-fit plane (tolerance {tolerance:g} mm); use Surface Fill or Boundary instead")
    try:
        face = Part.makeFace(wires, "Part::FaceMakerBullseye")
    except Exception as exc:  # noqa: BLE001
        raise SurfaceUtilityError(f"the planar face could not be built ({exc})") from None
    if not face.Faces or not face.isValid():
        raise SurfaceUtilityError("the planar face is invalid (do the loops cross?)")
    return face, {"planarity_mm": float(dev.max()), "loops": len(wires), "holes": max(len(wires) - 1, 0),
                  "normal": [float(c) for c in normal], "area_mm2": face.Area, "tolerance_mm": tolerance}


def _gap(wire):
    pts = [v.Point for v in wire.OrderedVertexes]
    return pts[0].distanceToPoint(pts[-1]) if len(pts) > 1 else 0.0


def profile_surface(wire, kind, *, vector=None, symmetric=False, axis=None, angle=360.0, path=None,
                    frenet=False):
    """A shell from sweeping *wire* (extrude, revolve or sweep), and the report."""
    FoamApp, Part = _foamcad()
    V = FoamApp.Vector
    wire = wire.copy()
    if kind == "extrude":
        v = V(*vector)
        if symmetric:
            wire.translate(v * -0.5)
        shape = wire.extrude(v)
    elif kind == "revolve":
        base, direction = axis
        if symmetric:
            wire.rotate(V(*base), V(*direction), -angle / 2.0)
        shape = wire.revolve(V(*base), V(*direction), angle)
    elif kind == "sweep":
        try:
            spine = path if path.ShapeType == "Wire" else Part.Wire(path.Edges)
            prof = wire if wire.ShapeType == "Wire" else Part.Wire(wire.Edges)
            shape = spine.makePipeShell([prof], False, bool(frenet))
        except Exception as exc:  # noqa: BLE001
            raise SurfaceUtilityError(f"the sweep failed ({exc}); check the profile meets the path") from None
    else:
        raise SurfaceUtilityError(f"unknown kind {kind!r}")
    if not shape.Faces or shape.Area <= 1e-9:
        raise SurfaceUtilityError(f"the {kind} produced no surface (is the profile degenerate, or "
                                  f"does it lie along the {'axis' if kind == 'revolve' else 'direction'}?)")
    if not shape.isValid():
        raise SurfaceUtilityError(f"the {kind} produced an invalid surface")
    return shape, {"kind": kind, "closed_profile": bool(wire.isClosed()), "faces": len(shape.Faces),
                   "area_mm2": shape.Area}


def plane_normal(shape):
    """Unit normal of the plane an (open) planar curve lies in; refuses a non-planar one."""
    pts = [tuple(e.valueAt(e.FirstParameter + (e.LastParameter - e.FirstParameter) * i / 8))
           for e in shape.Edges for i in range(9)]
    centre, normal, dev = fit_plane(pts)
    if dev.max() > 1e-4 * max(shape.BoundBox.DiagonalLength, 1.0):
        raise SurfaceUtilityError("the profile is not planar, so it has no normal to extrude along; give "
                                  "a direction")
    return tuple(float(c) for c in normal)


# ------------------------------------------------------------------ boundary patch


class _Rail:
    """A boundary edge as X(t), t in [0, 1] in the edge's own parameter, optionally traversed backwards.

    The edge parameter (not arc length) keeps X(t) and its derivatives exact and smooth: an arc-length
    reparametrisation is a numerical inversion whose noise a second derivative amplifies.
    """

    def __init__(self, edge, backwards=False):
        self.edge, self.back, self.length = edge, backwards, edge.Length
        self._first, self._span = edge.FirstParameter, edge.LastParameter - edge.FirstParameter

    def _param(self, t):
        t = 1.0 - t if self.back else t
        return self._first + min(max(t, 0.0), 1.0) * self._span

    def point(self, t):
        return _np(self.edge.valueAt(self._param(t)))

    def tangent(self, t):
        """dX/dt."""
        v = _np(self.edge.derivative1At(self._param(t))) * self._span
        return -v if self.back else v

    def second(self, t):
        """d2X/dt2."""
        return _np(self.edge.derivative2At(self._param(t))) * self._span ** 2

    def exact(self, order, t):
        return (self.point, self.tangent, self.second)[order](t)

    def unit(self, t):
        v = self.tangent(t)
        return v / max(float(abs(v @ v) ** 0.5), 1e-300)


def _np(v):
    import numpy as np  # noqa: PLC0415

    return np.array([v.x, v.y, v.z], dtype=float)


class _Support:
    """Cross-boundary geometry of a support face along one rail."""

    def __init__(self, face, rail, side, strict=True, high=False):
        self.face, self.rail, self.side, self.strict, self.high = face, rail, side, strict, high
        self.surface = face.Surface
        self._sign = None

    def frame(self, t, chord=None):
        """(unit cross direction into the patch, normal curvature along it, support normal).

        The direction leaves the support face; where the face's own domain cannot say which way that is
        (a seam), the chord to the opposite boundary decides. A support that leans away from the patch
        is refused with the station named.
        """
        FoamApp, _ = _foamcad()
        import numpy as np  # noqa: PLC0415

        p = self.rail.point(t)
        u, v = self.surface.parameter(FoamApp.Vector(*p))
        su, sv = _np(self.surface.getDN(u, v, 1, 0)), _np(self.surface.getDN(u, v, 0, 1))
        n = np.cross(su, sv)
        n /= max(float(np.linalg.norm(n)), 1e-300)
        w = np.cross(n, self.rail.unit(t))
        w /= max(float(np.linalg.norm(w)), 1e-300)
        a, b = np.linalg.lstsq(np.array([su, sv]).T, w, rcond=None)[0]
        if chord is not None and self.high:
            chord = -chord  # on a high side the direction into the patch runs against the low-to-high chord
        if self._sign is None:
            self._sign = self._orient(u, v, a, b)
            if self._sign == 0.0:
                self._sign = 1.0 if chord is None or float(w @ chord) >= 0 else -1.0
        w, a, b = w * self._sign, a * self._sign, b * self._sign
        if self.strict and chord is not None and float(np.linalg.norm(chord)) > 1e-9 and float(w @ chord) < 0:
            raise SurfaceUtilityError(
                f"the support face of edge {self.side + 1} leans away from the patch at {100 * t:.0f}% along "
                f"it (its tangent plane points the other way from the opposite boundary); pick the face on "
                f"the other side, or use G0 there")
        suu, suv, svv = (_np(self.surface.getDN(u, v, 2, 0)), _np(self.surface.getDN(u, v, 1, 1)),
                         _np(self.surface.getDN(u, v, 0, 2)))
        kappa = float(n @ (a * a * suu + 2 * a * b * suv + b * b * svv))
        return w, kappa, n

    def _orient(self, u, v, a, b):
        """+1 when (a, b) leaves the face, -1 when it points into it, 0 when the domain cannot say."""
        eps = 1e-3 * self.rail.length
        plus = self.face.isPartOfDomain(u + eps * a, v + eps * b)
        minus = self.face.isPartOfDomain(u - eps * a, v - eps * b)
        if plus and not minus:
            return -1.0
        if minus and not plus:
            return 1.0
        return 0.0


def _loop(shapes, tol):
    """Order four edges as a loop. Returns [(edge, backwards)] for v=0 (u runs), u=1, v=1, u=0 sides."""
    edges = list(shapes)
    ends = [(_np(e.valueAt(e.FirstParameter)), _np(e.valueAt(e.LastParameter))) for e in edges]
    order, used = [0], {0}
    current = ends[0][1]
    flags = [False]
    while len(order) < 4:
        for k in range(4):
            if k in used:
                continue
            if _close(ends[k][0], current, tol):
                order.append(k); used.add(k); flags.append(False); current = ends[k][1]; break
            if _close(ends[k][1], current, tol):
                order.append(k); used.add(k); flags.append(True); current = ends[k][0]; break
        else:
            raise SurfaceUtilityError("the four edges do not form a closed loop (check their end points "
                                      f"meet within {tol:g} mm)")
    if not _close(current, ends[0][0], tol):
        raise SurfaceUtilityError(f"the loop does not close: the last edge ends {_dist(current, ends[0][0]):.4g} mm "
                                  f"from the first edge's start")
    return order, flags


def _close(a, b, tol):
    return _dist(a, b) <= tol


def _dist(a, b):
    return float(((a - b) @ (a - b)) ** 0.5)


class FitShortfall(SurfaceUtilityError):
    """The fitted patch misses a tolerance that more poles would meet (BUG-930): the one failure the pole ladder climbs."""


#: Pole counts tried after the requested one when the patch is built with ``auto_poles``.
BOUNDARY_LADDER = (16, 24, 32, 40, 52, 60)
BOUNDARY_MAX_POLES = 60


def pole_ladder(start, cap=BOUNDARY_MAX_POLES):
    """The pole counts to try: *start*, then each rung of BOUNDARY_LADDER above it, up to *cap*."""
    return [start] + [r for r in BOUNDARY_LADDER if start < r <= cap]


def climb_ladder(build, start):
    """``build(count) -> (face, report)`` at *start* poles, then at each higher rung while it raises
    FitShortfall. The report gains ``poles_tried``. Any other error is raised at once."""
    tried, last = [], None
    for count in pole_ladder(start):
        try:
            face, report = build(count)
        except FitShortfall as exc:
            tried.append(count)
            last = exc
            continue
        report["poles_tried"] = tried + [count]
        return face, report
    raise SurfaceUtilityError(f"the patch misses its tolerances at every pole count tried ({', '.join(map(str, tried))}): "
                              f"{last}")


def fill_params(entries, name, tolerance_mm, angle_deg):
    """CAD.SURFACE.FILL parameters for an n-sided boundary: *entries* are (edge ref, level 0..2, support face ref)."""
    from ..facade.envelope import Quantity  # noqa: PLC0415

    boundaries = []
    for ref, level, support in entries:
        if level == 0:
            boundaries.append(ref)
        else:
            boundaries.append({"edge": ref, "continuity": LEVELS[level], "support": support})
    return {"method": "filling", "name": name, "boundaries": boundaries,
            "tolerance_3d": Quantity(float(tolerance_mm), "mm"), "tolerance_g1": Quantity(float(angle_deg), "deg")}


def build_boundary(shapes, levels, supports, scales, poles=BOUNDARY_POLES, gap_tol=BOUNDARY_GAP_MM,
                   angle_tol=BOUNDARY_ANGLE_DEG, auto_poles=False):
    """(face, report) for 2 or 4 boundary edges with per-edge continuity (0, 1, 2) and support faces.

    With *auto_poles* a fit that misses its gap or continuity tolerance is repeated with more poles
    (``pole_ladder``) and the report names the counts tried (BUG-930)."""
    if auto_poles:
        return climb_ladder(lambda count: _build_boundary(shapes, levels, supports, scales, count, gap_tol, angle_tol),
                            poles)
    return _build_boundary(shapes, levels, supports, scales, poles, gap_tol, angle_tol)


def _build_boundary(shapes, levels, supports, scales, poles, gap_tol, angle_tol):
    import numpy as np  # noqa: PLC0415

    FoamApp, Part = _foamcad()
    n = len(shapes)
    if n not in (2, 4):
        raise SurfaceUtilityError(f"a fitted boundary patch has 2 edges (two opposite curves) or 4 edges (a loop); "
                                  f"got {n}. A loop of 3 or 5+ edges is filled n-sided (CAD.SURFACE.BOUNDARY does it)")
    if n == 4:
        order, flags = _loop(shapes, JOIN_MM * max(1.0, max(s.Length for s in shapes)))
        # sides in loop order: c0 (v=0), d1 (u=1), c1 (v=1, traversed back), d0 (u=0, back)
        side = [(order[0], flags[0]), (order[1], flags[1]), (order[2], not flags[2]), (order[3], not flags[3])]
    else:
        a0, a1 = _ends(shapes[0])
        b0, b1 = _ends(shapes[1])
        back = a0.distanceToPoint(b1) + a1.distanceToPoint(b0) < a0.distanceToPoint(b0) + a1.distanceToPoint(b1)
        side = [(0, False), None, (1, back), None]
    rails = [None if s is None else _Rail(shapes[s[0]], s[1]) for s in side]
    lv = [None if s is None else levels[s[0]] for s in side]
    sup = [None if s is None else supports[s[0]] for s in side]
    sc = [1.0 if s is None else scales[s[0]] for s in side]
    tools = [None if (rails[i] is None or not lv[i] or sup[i] is None) else _Support(sup[i], rails[i], side[i][0], high=i in HIGH_SIDES)
             for i in range(4)]
    c0, c1 = rails[0], rails[2]

    def chord(low, high, t):
        return high.point(t) - low.point(t)

    def make_fields(ids, opposite, adjacent=(None, None)):
        """Callables fn(k, t) for the (low, high) sides *ids*: k = 0 curve, 1 cross slope, 2 cross second derivative."""
        fields = []
        for which, idx in enumerate(ids):
            rail, tool, level = rails[idx], tools[idx], lv[idx]
            cache = {}

            def speed(t, which, fallback):
                # cross-derivative magnitude: blended between the speeds of the side rails meeting at this
                # side's two corners, so the patch reproduces them (the chord only when a side is absent)
                a, b = adjacent
                if a is None or b is None:
                    return float(fallback)
                return float((1 - t) * np.linalg.norm(a.tangent(float(which)))
                             + t * np.linalg.norm(b.tangent(float(which))))

            def along(t, which):
                # the part of the cross second derivative along the side rails' own tangent (their
                # parametrisation's acceleration): lerped between the two corners so they are reproduced
                a, b = adjacent
                if a is None or b is None:
                    return np.zeros(3)
                out = []
                for r in (a, b):
                    unit = r.unit(float(which))
                    out.append(float(r.second(float(which)) @ unit) * unit)
                return (1 - t) * out[0] + t * out[1]

            def fn(k, t, rail=rail, which=which, tool=tool, level=level, idx=idx, cache=cache):
                if k == 0:
                    return rail.point(t)
                chord_vec = chord(opposite[0], opposite[1], t)
                if tool is None:
                    return chord_vec if k == 1 else np.zeros(3)
                key = round(t, 12)
                if key not in cache:
                    cache[key] = tool.frame(t, chord_vec)
                w, kappa, nrm = cache[key]
                m = sc[idx] * speed(t, which, np.linalg.norm(chord_vec))
                if k == 1:
                    return (m * w) if which == 0 else (-m * w)
                return (m * m * kappa * nrm + along(t, which)) if level >= 2 else np.zeros(3)
            fn.exact = lambda order, t, rail=rail: rail.exact(order, t)
            fields.append(fn)
        return fields

    v_fields = make_fields((0, 2), (c0, c1), (rails[3], rails[1]))
    if n == 4:
        u_fields = make_fields((3, 1), (rails[3], rails[1]), (rails[0], rails[2]))
    else:  # two curves: straight sides, no cross data in u
        d_ends = [lambda t, a=c0, b=c1, e=e: a.point(e) + (b.point(e) - a.point(e)) * t for e in (0.0, 1.0)]
        u_fields = [lambda k, t, f=f: f(t) if k == 0 else np.zeros(3) for f in d_ends]
    orders = (max([lv[i] for i in (3, 1) if lv[i] is not None] or [0]),
              max([lv[i] for i in (0, 2) if lv[i] is not None] or [0]))
    patch = fit.BoundarySum(v_fields, u_fields, orders)
    degree = 5 if max(orders) >= 2 else 3
    count = max(int(poles), degree + 1)
    m = max(BOUNDARY_SAMPLES, 4 * count)   # samples well beyond the unknowns keep the fit's curvature honest
    grid = patch.grid(m, m)
    ku, kv = fit.uniform_knots(count, degree), fit.uniform_knots(count, degree)
    try:
        pole_grid = fit.fit_poles(grid, ku, degree, kv, degree)
    except fit.FitError as exc:
        raise SurfaceUtilityError(str(exc)) from None
    surface = _bspline(pole_grid, ku, kv, degree, degree)
    face = surface.toShape()
    report = {"edges": n, "levels": [None if x is None else LEVELS[x] for x in lv],
              "poles": [count, count], "degree": degree, "fit_samples": m}
    # corner / boundary gap
    gaps = []
    for index, rail in enumerate(rails):
        if rail is None:
            continue
        worst = 0.0
        for k in range(STATIONS):
            t = k / (STATIONS - 1)
            p = rail.point(t)
            worst = max(worst, face.distToShape(Part.Vertex(FoamApp.Vector(*p)))[0])
        gaps.append(worst)
    report["boundary_gap_mm"] = max(gaps)
    if report["boundary_gap_mm"] > gap_tol:
        raise FitShortfall(
            f"the patch misses a boundary edge by {report['boundary_gap_mm']:.4g} mm (tolerance {gap_tol:g} mm) "
            f"with {count} x {count} poles; raise poles or relax tolerance"
            + ("; a G1/G2 side only holds if the edges meeting it leave their shared corner tangent to "
               "that side's support face" if any(lv) else ""))
    report["continuity"] = _measure(surface, rails, lv, tools, angle_tol)
    return face, report


def _bspline(poles, ku, kv, du, dv):
    FoamApp, Part = _foamcad()
    s = Part.BSplineSurface()
    kd, km = fit.mults_and_knots(ku)
    vd, vm = fit.mults_and_knots(kv)
    grid = [[FoamApp.Vector(*poles[i, j]) for j in range(poles.shape[1])] for i in range(poles.shape[0])]
    s.buildFromPolesMultsKnots(grid, km, vm, kd, vd, False, False, du, dv)
    return s


def _cross_curvature(surface, p, w):
    """Normal curvature of *surface* along tangent direction w at point p, and the unit normal."""
    FoamApp, _ = _foamcad()
    import numpy as np  # noqa: PLC0415

    u, v = surface.parameter(FoamApp.Vector(*p))
    su, sv = _np(surface.getDN(u, v, 1, 0)), _np(surface.getDN(u, v, 0, 1))
    n = np.cross(su, sv)
    n /= max(float(np.linalg.norm(n)), 1e-300)
    wt = w - n * float(w @ n)
    wt /= max(float(np.linalg.norm(wt)), 1e-300)
    a, b = np.linalg.lstsq(np.array([su, sv]).T, wt, rcond=None)[0]
    suu, suv, svv = (_np(surface.getDN(u, v, 2, 0)), _np(surface.getDN(u, v, 1, 1)),
                     _np(surface.getDN(u, v, 0, 2)))
    return float(n @ (a * a * suu + 2 * a * b * suv + b * b * svv)), n, (u, v)


def _measure(surface, rails, levels, tools, angle_tol):
    """Per constrained side: tangent angle and curvature excess at STATIONS; refuse on failure."""
    rows = []
    for index, (rail, level, tool) in enumerate(zip(rails, levels, tools)):
        if tool is None:
            continue
        worst_angle = worst_curv = 0.0
        at_angle = at_curv = 0.0
        for k in range(STATIONS):
            t = k / (STATIONS - 1)
            w, kappa_s, ns = tool.frame(t)
            kappa_p, npatch, _ = _cross_curvature(surface, rail.point(t), w)
            cos = abs(float(npatch @ ns))
            angle = math.degrees(math.acos(min(1.0, cos)))
            if angle > worst_angle:
                worst_angle, at_angle = angle, t
            if level >= 2:
                sign = 1.0 if float(npatch @ ns) >= 0 else -1.0
                excess = abs(sign * kappa_p - kappa_s) - (G2_ABS + G2_REL * abs(kappa_s))
                if excess > worst_curv:
                    worst_curv, at_curv = excess, t
        row = {"side": tool.side + 1, "level": LEVELS[level], "angle_deg": worst_angle, "angle_at": at_angle}
        if level >= 2:
            row.update(curvature_excess=worst_curv, curvature_at=at_curv)
        rows.append(row)
        if worst_angle > angle_tol:
            raise FitShortfall(
                f"edge {tool.side + 1} (G{level}) leaves its support {worst_angle:.3g} deg off tangent at "
                f"{100 * at_angle:.0f}% along it (tolerance {angle_tol:g} deg); raise poles, or lower "
                f"the tangent scale")
        if level >= 2 and worst_curv > 0:
            raise FitShortfall(
                f"edge {tool.side + 1} (G2) misses its support's curvature at {100 * at_curv:.0f}% along it "
                f"(by {worst_curv:.3g} /mm beyond the allowance); "
                f"use G1 there, or raise poles")
    return rows


# ------------------------------------------------------------------ tangent / curvature extension


EXTEND_STATIONS = 41
EXTEND_ROWS = 5
EXTEND_POLES = 14
EXTEND_SEW_MM = 1e-3


def ring_pairs(n):
    """(i, next i) around a closed ring of *n* items; nothing for a single item."""
    return [] if n < 2 else [(i, (i + 1) % n) for i in range(n)]


def _sewn(parts):
    """The sewn shell of *parts* when it is one valid shell, else the plain compound."""
    _, Part = _foamcad()
    whole = Part.Compound(parts).copy()
    sewn = whole.copy()
    try:
        sewn.sewShape(EXTEND_SEW_MM)
        return sewn if sewn.isValid() and len(sewn.Shells) == 1 else whole
    except Exception:  # noqa: BLE001 - an unsewn set is still reported
        return whole


def extend_strip(face, edge, length, order):
    """(shape, report): *face* with a strip of *length* across *edge* continuing it at G1 (order 1,
    a straight departure along the face's tangent plane) or G2 (order 2, with the face's normal
    curvature across the edge). Works on any boundary edge, trimmed faces included. The strip is
    sewn to a copy of the face; the report carries the junction gap and the measured tangent angle
    (and, for order 2, the curvature difference) along the edge."""
    strip, info = _strip(face, edge, length, order)
    result = _sewn([face.copy(), strip])
    return result, {"method": "g2_strip" if order >= 2 else "g1_strip", "length_mm": length,
                    "junction_gap_mm": info["gap"], "tangent_angle_deg": info["angle"],
                    "curvature_gap_per_mm": info["curv"],
                    "joined": len(result.Shells) == 1, "area_mm2": result.Area}


def extend_strips_whole(face, length, order):
    """(shape, report): *face* with a G1 / G2 strip across every edge of its outer boundary and a ruled patch
    closing each corner between neighbouring strips (BUG-931), all sewn to a copy of the face.

    The report carries the worst junction gap, tangent angle and curvature gap over the strips, how many
    corners were patched (and why any was not), and whether the result is one shell."""
    _, Part = _foamcad()
    edges = [e for e in face.OuterWire.OrderedEdges if e.Length > 1e-9]
    if not edges:
        raise SurfaceUtilityError("the face has no outer boundary edge to extend")
    strips, infos = [], []
    for edge in edges:
        strip, info = _strip(face, edge, length, order)
        strips.append(strip)
        infos.append(info)
    corners, skipped = [], []
    for i, j in ring_pairs(len(edges)):
        shared = _shared_end(edges[i], edges[j])
        if shared is None:
            skipped.append(f"{i + 1}/{j + 1}: the edges do not meet")
            continue
        a, b = _side_edge(strips[i], shared, face), _side_edge(strips[j], shared, face)
        if a is None or b is None or a.isSame(b):
            skipped.append(f"{i + 1}/{j + 1}: a strip has no side edge at the corner")
            continue
        try:
            corner = Part.makeRuledSurface(a, b)
        except Exception as exc:  # noqa: BLE001 - reported, the strips are still sewn
            skipped.append(f"{i + 1}/{j + 1}: {exc}")
            continue
        if corner.Area > 1e-9:
            corners.append(corner)
    result = _sewn([face.copy()] + strips + corners)
    return result, {"method": "g2_strips" if order >= 2 else "g1_strips", "whole_boundary": True,
                    "length_mm": length, "edges": len(edges), "corners_patched": len(corners),
                    "corners_skipped": skipped,
                    "junction_gap_mm": max(i["gap"] for i in infos),
                    "tangent_angle_deg": max(i["angle"] for i in infos),
                    "curvature_gap_per_mm": max(i["curv"] for i in infos),
                    "joined": len(result.Shells) == 1, "area_mm2": result.Area}


def _shared_end(a, b):
    """The point where edges *a* and *b* meet (their closest pair of end points), or None."""
    ends_a = [a.valueAt(a.FirstParameter), a.valueAt(a.LastParameter)]
    ends_b = [b.valueAt(b.FirstParameter), b.valueAt(b.LastParameter)]
    best = min(((p - q).Length, k, p) for k, (p, q) in enumerate((p, q) for p in ends_a for q in ends_b))
    return best[2] if best[0] < 1e-6 else None


def _side_edge(strip, point, face):
    """The strip edge touching *point* that leaves the face (a side of the strip), or None.

    Of the edges touching *point* the base lies on the face and the side runs away from it, so the side is the
    one whose middle is farthest from the face."""
    _, Part = _foamcad()
    touching = [e for e in strip.Edges if e.Length > 1e-6
                and any((e.valueAt(t) - point).Length < 1e-6 for t in (e.FirstParameter, e.LastParameter))]
    if not touching:
        return None
    def away(e):
        mid = e.valueAt(0.5 * (e.FirstParameter + e.LastParameter))
        return face.distToShape(Part.Vertex(mid))[0]
    best = max(touching, key=away)
    return best if away(best) > 1e-6 else None


def _strip(face, edge, length, order):
    """(strip shape, {"gap", "angle", "curv"}) of the G1 / G2 strip across *edge* (see ``extend_strip``)."""
    FoamApp, Part = _foamcad()
    import numpy as np  # noqa: PLC0415

    rail = _Rail(edge)
    support = _Support(face, rail, 0, strict=False)
    outward = lambda p: p - _np(face.CenterOfMass)  # noqa: E731 - decides a seam-ambiguous direction
    ms, mu = EXTEND_ROWS, EXTEND_STATIONS
    grid = np.zeros((mu, ms, 3))
    frames = []
    for i in range(mu):
        t = i / (mu - 1)
        p = rail.point(t)
        w, kappa, n = support.frame(t, outward(p))
        frames.append((w, kappa, n))
        for j in range(ms):
            s = j / (ms - 1)
            grid[i, j] = p + s * length * w + (0.5 * (s * length) ** 2 * kappa * n if order >= 2 else 0.0)
    ku, kv = fit.uniform_knots(EXTEND_POLES, 3), fit.uniform_knots(3, 2)
    try:
        poles = fit.fit_poles(grid, ku, 3, kv, 2)
    except fit.FitError as exc:
        raise SurfaceUtilityError(str(exc)) from None
    surface = _bspline(poles, ku, kv, 3, 2)
    strip = surface.toShape()
    gap = max(strip.distToShape(Part.Vertex(FoamApp.Vector(*rail.point(i / 16))))[0] for i in range(17))
    angle = curv = 0.0
    for i in range(0, mu, 4):
        w, kappa, n = frames[i]
        kp, npatch, _ = _cross_curvature(surface, rail.point(i / (mu - 1)), w)
        angle = max(angle, math.degrees(math.acos(min(1.0, abs(float(npatch @ n))))))
        sign = 1.0 if float(npatch @ n) >= 0 else -1.0
        curv = max(curv, abs(sign * kp - kappa))
    return strip, {"gap": gap, "angle": angle, "curv": curv}


# ------------------------------------------------------------------ features


class SurfaceRuledFeature(_Feature):
    @staticmethod
    def setup(obj, first, second, align):
        obj.addProperty("App::PropertyLinkSubList", "Curve1", "Ruled", "First curve")
        obj.addProperty("App::PropertyLinkSubList", "Curve2", "Ruled", "Second curve")
        obj.addProperty("App::PropertyEnumeration", "Align", "Ruled", "Direction pairing: auto, keep or reverse")
        obj.Align = list(ALIGN)
        obj.Curve1, obj.Curve2, obj.Align = first, second, align
        SurfaceRuledFeature(obj)

    def __init__(self, obj):
        obj.Proxy = self

    @followed()
    def execute(self, obj):
        face, _ = ruled(curve_of(_group(obj.Curve1)), curve_of(_group(obj.Curve2)), obj.Align)
        obj.Shape = face


def _group(links):
    return [(o, list(s)) for o, s in links]


class SurfacePlanarFeature(_Feature):
    @staticmethod
    def setup(obj, boundary, tolerance):
        obj.addProperty("App::PropertyLinkSubList", "Boundary", "Planar", "Closed boundary curves")
        obj.addProperty("App::PropertyLength", "Tolerance", "Planar", "Largest allowed planarity deviation")
        obj.Boundary, obj.Tolerance = boundary, tolerance
        SurfacePlanarFeature(obj)

    def __init__(self, obj):
        obj.Proxy = self

    @followed()
    def execute(self, obj):
        shapes = [e for o, s in obj.Boundary for e in _edges_of_link((o, list(s)))]
        obj.Shape = planar(shapes, float(obj.Tolerance))[0]


def _referenced(profile, obj, subs, reverse):
    """BUG-5136: the unit direction an edge or face of ``obj`` gives, in the frame of ``profile``'s shape."""
    from ..direct.pull_result import reference_direction  # noqa: PLC0415 - direct imports this package
    from .partdesign import container_frame  # noqa: PLC0415

    vector = container_frame(profile).Rotation.inverted().multVec(reference_direction(obj, subs))
    return [-c if reverse else c for c in vector]


class SurfaceProfileFeature(_Feature):
    @staticmethod
    def setup(obj, profile, kind, data):
        obj.addProperty("App::PropertyLinkSubList", "Profile", "Profile", "Profile curve")
        obj.addProperty("App::PropertyLinkSubList", "Path", "Profile", "Sweep path")
        obj.addProperty("App::PropertyString", "Kind", "Profile", "extrude, revolve or sweep")
        obj.addProperty("App::PropertyString", "Data", "Profile", "Kind options (JSON)")
        obj.Profile, obj.Kind, obj.Data = profile, kind, data["json"]
        obj.Path = data["path"] or []
        SurfaceProfileFeature(obj)

    def __init__(self, obj):
        obj.Proxy = self

    @followed()
    def execute(self, obj):
        import json  # noqa: PLC0415

        data = json.loads(obj.Data)
        link = getattr(obj, "DirectionLink", None)
        if link:  # BUG-5136: the direction follows its reference; the height is as stored
            length = math.sqrt(sum(c * c for c in data["vector"]))
            vector = [c * length for c in _referenced(obj.Profile[0][0], link[0], list(link[1]), obj.DirectionReversed)]
            if vector != data["vector"]:
                data["vector"] = vector
                obj.Data = json.dumps(data)
        path = curve_of(_group(obj.Path)) if len(obj.Path) else None
        profile = curve_of(_group(obj.Profile), obj.Kind == "extrude")
        shape, _ = profile_surface(profile, obj.Kind, path=path, **data)
        obj.Shape = shape


class SurfaceBoundaryFeature(_Feature):
    @staticmethod
    def setup(obj, edges, supports, levels, scales, poles, gap, angle, auto_poles=False):
        obj.addProperty("App::PropertyLinkSubList", "Edges", "Boundary", "Boundary edges")
        obj.addProperty("App::PropertyBool", "AutoPoles", "Boundary",
                        "Raise the pole count until the fit meets its tolerances (BUG-930)")
        obj.AutoPoles = bool(auto_poles)
        obj.addProperty("App::PropertyStringList", "Supports", "Boundary", "Support face of each edge ('' = none)")
        obj.addProperty("App::PropertyLinkList", "SupportObjects", "Boundary", "Objects owning the support faces")
        obj.addProperty("App::PropertyStringList", "Levels", "Boundary", "G0/G1/G2 per edge")
        obj.addProperty("App::PropertyFloatList", "Scales", "Boundary", "Tangent magnitude scale per edge")
        obj.addProperty("App::PropertyInteger", "Poles", "Boundary", "Poles per direction of the fitted patch")
        obj.addProperty("App::PropertyLength", "Tolerance", "Boundary", "Boundary gap tolerance")
        obj.addProperty("App::PropertyFloat", "AngleTolerance", "Boundary", "Tangent angle tolerance, degrees")
        obj.Edges, obj.Supports, obj.Levels, obj.Scales = edges, [s[0] for s in supports], levels, scales
        obj.SupportObjects = [s[1] for s in supports if s[1] is not None]
        obj.Poles, obj.Tolerance, obj.AngleTolerance = poles, gap, angle
        SurfaceBoundaryFeature(obj)

    def __init__(self, obj):
        obj.Proxy = self

    def onDocumentRestored(self, obj):
        super().onDocumentRestored(obj)
        remember(obj, "Supports")

    @followed("Edges")
    def execute(self, obj):
        doc = obj.Document
        # One shape per edge: the property reads back consecutive edges of one object as one entry (BUG-2747)
        shapes = [curve_of([(o, [s])]) for o, subs in obj.Edges for s in (subs or [""])]
        supports = []
        for ref in texts(obj, "Supports"):
            if not ref:
                supports.append(None)
                continue
            name, _, sub = ref.partition(".")
            supports.append(doc.getObject(name).Shape.getElement(sub))
        levels = [LEVELS.index(x) for x in obj.Levels]
        obj.Shape = build_boundary(shapes, levels, supports, list(obj.Scales), int(obj.Poles),
                                   float(obj.Tolerance), float(obj.AngleTolerance),
                                   bool(getattr(obj, "AutoPoles", False)))[0]


# ------------------------------------------------------------------ handlers


def _edges_of_link(link):
    obj, subs = link
    subs = [x for x in (subs or []) if x]
    return [obj.Shape.getElement(x) for x in subs] if subs else list(obj.Shape.Edges)


def _curve_refs(ctx, key, op, count=None):
    """[([(object, [sub])], ref)] of a list of curve references, each 'Obj' or 'Obj.EdgeN'."""
    raw = ctx.command.params.get(key)
    if raw is None:
        raise GeometryError(f"{op}: {key} is required")
    raw = [raw] if isinstance(raw, str) else list(raw)
    if not raw or (count is not None and len(raw) != count):
        raise input_error(GeometryError(f"{op}: {key} needs {count if count else 'at least one'} curve "
                                        f"reference(s); got {len(raw)}"))
    out = []
    for ref in raw:
        name, _, sub = str(ref).partition(".")
        obj = _object(ctx, name)
        edges = getattr(getattr(obj, "Shape", None), "Edges", ())
        if sub and not (sub.startswith("Edge") and sub[4:].isdigit() and 1 <= int(sub[4:]) <= len(edges)):
            raise GeometryError(f"{op}: {ref} is not an edge of {name}; give 'Obj' or 'Obj.EdgeN'")
        if not edges:
            raise GeometryError(f"{op}: {name} has no edges")
        out.append(([(obj, [sub] if sub else [""])], str(ref)))
    return out


def surface_ruled(ctx: HandlerContext) -> None:
    """CAD.SURFACE.RULED: ruled face between two curves."""
    op, params = OPS["ruled"], ctx.command.params
    align = str(params.get("align", "auto")).lower()
    if align not in ALIGN:
        raise input_error(GeometryError(f"{op}: align must be one of {', '.join(ALIGN)}; got {params.get('align')!r}"))
    first, second = _curve_refs(ctx, "curves", op, 2)
    try:
        a, b = curve_of(first[0]), curve_of(second[0])
        face, report = ruled(a, b, align)
    except SurfaceUtilityError as exc:
        _fail(op, exc)
    if any(folded(f) for f in face.Faces):  # two wires rule a Shell
        ctx.warnings.append(f"{op}: the surface folds back on itself between these curves and cannot be thickened; "
                            f"use curves that face each other (not two loops beside each other in one plane)")
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "Ruled"))
    SurfaceRuledFeature.setup(obj, first[0], second[0], align)
    report.update(curves=[first[1], second[1]])
    _finish(ctx, obj, op, "ruled_report", report)


def surface_planar(ctx: HandlerContext) -> None:
    """CAD.SURFACE.PLANAR: planar face from closed planar curves."""
    op, params = OPS["planar"], ctx.command.params
    tolerance = _length(params, "tolerance", op, PLANAR_TOLERANCE_MM)
    links = []
    for ref in _curve_refs(ctx, "boundary", op):
        links.extend(ref[0])
    try:
        shapes = [e for lk in links for e in _edges_of_link(lk)]
        _, report = planar(shapes, tolerance)
    except SurfaceUtilityError as exc:
        _fail(op, exc)
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "Planar"))
    SurfacePlanarFeature.setup(obj, links, tolerance)
    _finish(ctx, obj, op, "planar_report", report)


def _axis(ctx, params, op):
    FoamApp, _ = _foamcad()
    raw = str(params.get("axis", "Z"))
    if raw.upper() in AXES:
        return (0.0, 0.0, 0.0), tuple(1.0 if a == raw.upper() else 0.0 for a in AXES), raw.upper()
    name, _, sub = raw.partition(".")
    obj = _object(ctx, name)
    if not (sub.startswith("Edge") and sub[4:].isdigit() and 1 <= int(sub[4:]) <= len(obj.Shape.Edges)):
        raise input_error(GeometryError(f"{op}: axis must be X, Y, Z or an edge 'Obj.EdgeN'; got {raw!r}"))
    e = obj.Shape.Edges[int(sub[4:]) - 1]
    p, q = e.valueAt(e.FirstParameter), e.valueAt(e.LastParameter)
    d = q - p
    if d.Length < 1e-9:
        raise input_error(GeometryError(f"{op}: axis edge {raw} has no direction"))
    d.normalize()
    return tuple(p), tuple(d), raw


def surface_profile(ctx: HandlerContext) -> None:
    """CAD.SURFACE.PROFILE: extrude / revolve / sweep a profile curve into a surface."""
    import json  # noqa: PLC0415

    op, params = OPS["profile"], ctx.command.params
    kind = str(params.get("kind", "extrude")).lower()
    if kind not in KINDS:
        raise input_error(GeometryError(f"{op}: kind must be one of {', '.join(KINDS)}; got {params.get('kind')!r}"))
    stray = {"extrude": ("axis", "angle", "path", "frenet"), "revolve": ("length", "direction", "path", "frenet"),
             "sweep": ("length", "direction", "axis", "angle")}[kind]
    given = [k for k in stray if params.get(k) is not None]
    if given:
        raise input_error(GeometryError(f"{op}: {', '.join(given)} do not apply to kind={kind}"))
    # M7 O1: several edges of one curve (Pull on a picked chain of sketch lines) make one profile.
    refs = _curve_refs(ctx, "profile", op)
    links = [link for found, _ in refs for link in found]
    reference = None
    ref = refs[0][1] if len(refs) == 1 else [r for _, r in refs]
    symmetric = bool(params.get("symmetric", False))
    data, path_links, path_ref = {"symmetric": symmetric}, [], None
    try:
        wire = curve_of(links, kind == "extrude")
        if kind == "extrude":
            if "length" not in params:
                raise GeometryError(f"{op}: length is required for kind=extrude")
            length = _length(params, "length", op)
            direction = params.get("direction", "normal")
            reverse = bool(params.get("reversed", False))
            if isinstance(direction, str) and direction.upper() not in AXES and direction.lower() != "normal":
                from ..direct.pull_result import direction_reference  # noqa: PLC0415

                try:
                    reference = direction_reference(_doc(ctx), direction)
                    unit = _referenced(links[0][0], *reference, False) if reference else None
                except ValueError as exc:
                    raise input_error(GeometryError(f"{op}: {exc}")) from None
                if reference is None:
                    raise input_error(GeometryError(f"{op}: direction must be 'normal', X, Y, Z, [x, y, z] or "
                                                    "'Obj.EdgeN' / 'Obj.FaceN'"))
            elif isinstance(direction, str) and direction.lower() == "normal":
                unit = plane_normal(wire)
            elif isinstance(direction, str) and direction.upper() in AXES:
                unit = tuple(1.0 if a == direction.upper() else 0.0 for a in AXES)
            elif isinstance(direction, (list, tuple)) and len(direction) == 3:
                n = math.sqrt(sum(float(c) ** 2 for c in direction))
                if n == 0:
                    raise GeometryError(f"{op}: direction must not be the zero vector")
                unit = tuple(float(c) / n for c in direction)
            else:
                raise input_error(GeometryError(f"{op}: direction must be 'normal', X, Y, Z or [x, y, z]"))
            if reverse:
                unit = [-c for c in unit]
            data["vector"] = [c * length for c in unit]
        elif kind == "revolve":
            base, axis_dir, axis_name = _axis(ctx, params, op)
            angle = to_deg(params["angle"]) if params.get("angle") is not None else 360.0
            if not 0 < angle <= 360:
                raise GeometryError(f"{op}: angle must be in (0, 360] degrees; got {angle}")
            data.update(axis=[list(base), list(axis_dir)], angle=angle)
        else:
            (path_links, path_ref), = _curve_refs(ctx, "path", op, 1)
            data["frenet"] = bool(params.get("frenet", False))
        path = curve_of(path_links) if path_links else None
        kwargs = dict(data)
        if kind == "revolve":
            kwargs["axis"] = (kwargs["axis"][0], kwargs["axis"][1])
        _, report = profile_surface(wire, kind, path=path, **kwargs)
    except SurfaceUtilityError as exc:
        _fail(op, exc)
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "ProfileSurface"))
    SurfaceProfileFeature.setup(obj, links, kind, {"json": json.dumps(data), "path": path_links})
    if reference:
        obj.addProperty("App::PropertyLinkSubGlobal", "DirectionLink", "Profile", "The direction follows this")
        obj.addProperty("App::PropertyBool", "DirectionReversed", "Profile", "Against the reference")
        obj.DirectionLink, obj.DirectionReversed = reference, reverse
    from .partdesign import stand_in_body  # noqa: PLC0415 - partdesign imports this package

    stand_in_body(ctx, obj, [o for o, _ in links + path_links])  # BUG-4987
    report.update(profile=ref, path=path_ref)
    _finish(ctx, obj, op, "profile_report", report)


def _support_face(ctx, edge_ref, edge, explicit, op):
    """(Face shape, 'Obj.FaceN', owner object) supporting *edge*: explicit, or the one face found."""
    if explicit is not None:
        name, _, sub = str(explicit).partition(".")
        obj = _object(ctx, name)
        faces = getattr(obj.Shape, "Faces", ())
        if not (sub.startswith("Face") and sub[4:].isdigit() and 1 <= int(sub[4:]) <= len(faces)):
            raise input_error(GeometryError(f"{op}: support {explicit} is not a face (give 'Obj.FaceN')"), "MISSING_REFERENCE")
        return faces[int(sub[4:]) - 1], f"{obj.Name}.{sub}", obj
    _, Part = _foamcad()
    found = []
    mid = [Part.Vertex(edge.valueAt(edge.FirstParameter + (edge.LastParameter - edge.FirstParameter) * f))
           for f in (0.0, 0.25, 0.5, 0.75, 1.0)]
    for obj in _doc(ctx).Objects:
        shape = getattr(obj, "Shape", None)
        if shape is None or not getattr(shape, "Faces", None):
            continue
        for index, face in enumerate(shape.Faces, 1):
            if all(face.distToShape(v)[0] < 1e-5 for v in mid):
                found.append((face, f"{obj.Name}.Face{index}", obj))
    if len(found) != 1:
        raise GeometryError(
            f"{op}: {edge_ref} asks for G1/G2 but "
            + ("no face contains it" if not found else f"{len(found)} faces contain it ({', '.join(f[1] for f in found)})")
            + "; name the support face in 'support'")
    return found[0]


def surface_boundary(ctx: HandlerContext) -> None:
    """CAD.SURFACE.BOUNDARY: a patch between 2 or 4 curves with per-edge G0/G1/G2; a loop of 3 or 5+ edges is
    filled n-sided with the same per-edge continuity (BUG-930)."""
    op, params = OPS["boundary"], ctx.command.params
    raw = params.get("boundary")
    if not isinstance(raw, (list, tuple)) or len(raw) < 2:
        raise GeometryError(f"{op}: boundary must list at least 2 edges ('Obj.EdgeN' or {{edge, continuity, support, scale}})")
    if len(raw) not in (2, 4):
        return _surface_boundary_nsided(ctx, op, params, raw)
    gap = _length(params, "tolerance", op, BOUNDARY_GAP_MM)
    try:
        angle = to_deg(params["angle_tolerance"]) if params.get("angle_tolerance") is not None else BOUNDARY_ANGLE_DEG
    except UnitError as exc:
        raise GeometryError(f"{op}: angle_tolerance: {exc}") from None
    poles = params.get("poles", BOUNDARY_POLES)
    if isinstance(poles, bool) or not isinstance(poles, int) or not 4 <= poles <= 60:
        try:
            poles = int(to_scalar(poles, bare_ok=True))
        except (UnitError, ValueError, TypeError):
            poles = -1
        if not 4 <= poles <= 60:
            raise input_error(GeometryError(f"{op}: poles must be 4..60; got {params.get('poles')!r}"))
    auto_poles = bool(params.get("auto_poles", True))  # OD-10: as the Boundary panel opens
    edge_links, shapes, levels, supports, scales, refs = [], [], [], [], [], []
    for item in raw:
        spec = item if isinstance(item, dict) else {"edge": item}
        unknown = sorted(set(spec) - {"edge", "continuity", "support", "scale"})
        if unknown:
            raise input_error(GeometryError(f"{op}: an edge entry takes edge, continuity, support, scale; got {unknown}"))
        level = str(spec.get("continuity", "G0")).upper()
        if level not in LEVELS:
            raise input_error(GeometryError(f"{op}: continuity must be G0, G1 or G2; got {spec.get('continuity')!r}"))
        scale = float(to_scalar(spec["scale"], bare_ok=True)) if spec.get("scale") is not None else 1.0
        if not 0.05 <= scale <= 5.0:
            raise input_error(GeometryError(f"{op}: scale must be 0.05..5; got {scale}"))
        links, ref = _edge_one(ctx, spec.get("edge"), op)
        shape = curve_of(links)
        if shape.ShapeType != "Edge":
            raise GeometryError(f"{op}: {ref} is a wire; give one edge per side ('Obj.EdgeN')")
        edge_links.extend(links)
        shapes.append(shape)
        refs.append(ref)
        levels.append(LEVELS.index(level))
        scales.append(scale)
        if level == "G0":
            if spec.get("support") is not None:
                raise input_error(GeometryError(f"{op}: {ref} is G0; a support face only applies to G1/G2"))
            supports.append((None, "", None))
        else:
            face, face_ref, owner = _support_face(ctx, ref, shape, spec.get("support"), op)
            supports.append((face, face_ref, owner))
    try:
        face, report = build_boundary(shapes, levels, [s[0] for s in supports], scales, poles, gap, angle,
                                      auto_poles)
    except SurfaceUtilityError as exc:
        _fail(op, exc)
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "Boundary"))
    SurfaceBoundaryFeature.setup(obj, edge_links, [(s[1], s[2]) for s in supports], [LEVELS[x] for x in levels],
                                 scales, report["poles"][0], gap, angle, auto_poles)
    report.update(edge_refs=refs, supports=[s[1] or None for s in supports])
    _finish(ctx, obj, op, "boundary_report", report)


def _surface_boundary_nsided(ctx, op, params, raw):
    """A loop of 3 or 5+ edges: the n-sided fill with the same per-edge continuity and support faces."""
    import dataclasses  # noqa: PLC0415
    import types  # noqa: PLC0415

    from . import filling  # noqa: PLC0415

    if len(raw) < 3:
        raise GeometryError(f"{op}: boundary needs 2 edges (two opposite curves) or a loop of 3 or more")
    gap = _length(params, "tolerance", op, BOUNDARY_GAP_MM)
    try:
        angle = to_deg(params["angle_tolerance"]) if params.get("angle_tolerance") is not None else BOUNDARY_ANGLE_DEG
    except UnitError as exc:
        raise GeometryError(f"{op}: angle_tolerance: {exc}") from None
    entries = []
    for item in raw:
        spec = item if isinstance(item, dict) else {"edge": item}
        unknown = sorted(set(spec) - {"edge", "continuity", "support", "scale"})
        if unknown:
            raise input_error(GeometryError(f"{op}: an edge entry takes edge, continuity, support, scale; got {unknown}"))
        level = str(spec.get("continuity", "G0")).upper()
        if level not in LEVELS:
            raise input_error(GeometryError(f"{op}: continuity must be G0, G1 or G2; got {spec.get('continuity')!r}"))
        if spec.get("edge") is None:
            raise input_error(GeometryError(f"{op}: an edge entry needs 'edge'"))
        if level == "G0" and spec.get("support") is not None:
            raise input_error(GeometryError(f"{op}: {spec['edge']} is G0; a support face only applies to G1/G2"))
        support = spec.get("support")
        if level != "G0" and support is None:  # BUG-4876: found, as with 2 or 4 edges, on the edge's own object
            [(owner, _sub)], ref = _edge_one(ctx, spec["edge"], op)
            edge = curve_of([(owner, _sub)])
            found = [f"{owner.Name}.Face{i}" for i, face in enumerate(owner.Shape.Faces, 1)
                     if any(edge.isSame(e) for e in face.Edges)]
            if len(found) != 1:
                raise GeometryError(f"{op}: {ref} asks for {level} but "
                                    + (f"{len(found)} faces contain it ({', '.join(found)})" if found
                                       else "no face contains it") + "; name the support face in 'support'")
            support = found[0]
        entries.append((str(spec["edge"]), LEVELS.index(level), None if support is None else str(support)))
    fill = fill_params(entries, params.get("name", "Boundary"), gap, angle)
    if dataclasses.is_dataclass(ctx) and dataclasses.is_dataclass(ctx.command):
        sub = dataclasses.replace(ctx, command=dataclasses.replace(ctx.command, params=fill))
    else:  # a context that is not a dataclass (tests)
        sub = types.SimpleNamespace(**{**vars(ctx), "command": types.SimpleNamespace(
            **{**vars(ctx.command), "params": fill})})
    filling.build(sub)
    for name in ("created", "modified", "deleted", "impacts", "artifacts", "warnings"):  # replace() re-ran __post_init__
        if getattr(sub, name, None) is not getattr(ctx, name, None):
            getattr(ctx, name).extend(getattr(sub, name))
    for name in ("timings", "lineage"):
        if getattr(sub, name, None) is not getattr(ctx, name, None):
            getattr(ctx, name).update(getattr(sub, name))
    ctx.warnings.append(f"{op}: {len(raw)} edges are filled n-sided (Surface::Filling); scale, poles and auto_poles "
                        f"belong to the 2- and 4-edge fit and were not used")


def _edge_one(ctx, ref, op):
    if ref is None:
        raise input_error(GeometryError(f"{op}: an edge entry needs 'edge'"))
    return _curve_refs_single(ctx, ref, op)


def _curve_refs_single(ctx, ref, op):
    name, _, sub = str(ref).partition(".")
    obj = _object(ctx, name)
    edges = getattr(obj.Shape, "Edges", ())
    if not (sub.startswith("Edge") and sub[4:].isdigit() and 1 <= int(sub[4:]) <= len(edges)):
        raise GeometryError(f"{op}: {ref} is not an edge of {name}; give 'Obj.EdgeN'")
    return [(obj, [sub])], f"{obj.Name}.{sub}"


SURFACE_CREATE_HANDLERS = {OPS["ruled"]: surface_ruled, OPS["planar"]: surface_planar,
                           OPS["profile"]: surface_profile, OPS["boundary"]: surface_boundary}
