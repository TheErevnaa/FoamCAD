# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-23: sweep orientation modes, sub-edge paths and scale/twist laws (``CAD.SWEEP``).

``Part::Sweep`` covers sections along a path with the corrected-Frenet or
Frenet frame. The rest goes through a ``SweepFeature`` (FeaturePython). Spike
SM-23a (Plan/artifacts/surface-modeling-20261001/sm23a) chose this route:

- ``fixed``/``binormal``/``auxiliary`` modes call the stock
  ``Part.BRepOffsetAPI.MakePipeShell`` binding (setTrihedronMode,
  setBiNormalMode, setAuxiliarySpine). No core change.
- Scale and twist laws are built here. Stock MakePipeShell has no law in its
  Python binding, and the multi-section route cannot twist ("uncompatible
  wires") and stays 0.2 mm off a scale law at any station count. Instead:
  the one-profile sweep's own placed profiles come from ``simulate(n)``, each
  an exact rigid copy of the profile. Each is scaled by k(s) about its path
  point and turned by theta(s) about its frame axis. All of them are affine
  images of the same B-splines, so their poles are compatible by
  construction. Every pole column is interpolated over s (as the SM-22 skin).
  Stations are added where the exact law section at an interval midpoint is
  further than ``tolerance`` from the skin. The corrected/Frenet frames are
  not smooth along a B-spline path (first-order convergence on uniform
  stations), so the refinement is local.

SM-62: a non-planar profile has no plane to cap, so MakePipeShell's
``makeSolid`` leaves the sweep an open shell. `capped_pipe` closes it with
the profile's own face at the start and the same face moved, rigidly, onto
the profile the sweep placed at the end (``firstShape``/``lastShape``). The
corrected, Frenet, fixed and binormal sweeps of one profile move it rigidly,
so the moved face fits that end exactly; the fit is measured, and a misfit
is refused. A bare non-planar wire is capped by a surface filled through
its edges (``Part.makeFilledFace``). A law sweep scales and turns its ends,
so its non-planar end caps are filled surfaces as well.

s is the arc-length fraction along the path, measured as the chord length
through a dense station pool. Laws are tables of (s, value) through which a
monotone cubic (PCHIP) passes. A table never overshoots its values, so a
positive scale table stays positive.
"""

from __future__ import annotations

import bisect
import math

from ..facade.envelope import OperationArtifact
from .handlers import GeometryError, HandlerContext, _doc, _object, _recompute, _record
from .safe_solid import solid_from_shell
from .units import to_deg, to_mm, to_scalar

OP = "CAD.SWEEP"
#: Orientation modes. corrected and frenet are Part::Sweep's own.
MODES = ("corrected", "frenet", "fixed", "binormal", "auxiliary")
#: MakePipeShell transition modes, in Part::Sweep's Transition order.
TRANSITIONS = ("Transformed", "Right corner", "Round corner")
DEFAULT_TOLERANCE_MM = 0.01
#: Dense station pool the law stations are picked from (2**k + 1).
POOL = 513
START_STATIONS = 9
#: Besides the interval midpoints, every CHECK_STEP-th pool station is measured (BUG-2471).
CHECK_STEP = 8
#: Refinement rounds before a law sweep still off its law is refused (BUG-2471). Halving the intervals
#: reaches neighbouring pool stations from START_STATIONS in log2((POOL - 1) / (START_STATIONS - 1)) = 6
#: rounds; the rest is room for the check stations, each round adding at least one.
MAX_ROUNDS = 24
#: Points sampled per profile edge when measuring a section's deviation.
EDGE_SAMPLES = 16
#: Path corners above this break a law sweep's skin (it would round them).
KINK_DEG = 0.5


# ------------------------------------------------------------------ pure


def parse_law(raw, kind):
    """``scale``/``twist`` -> sorted [(s, value)] (twist in degrees). Raises ValueError.

    A single value is the end value of a linear law from 1 (scale) or 0 deg
    (twist). A table is [[s, value], ...] from s = 0 to s = 1. A scale table
    may instead be [[s, kx, ky], ...] (BUG-2472): a law per profile axis
    (`profile_axes`), rows of (s, kx, ky); every row has the same width.
    """
    convert = (lambda v: to_scalar(v, bare_ok=True)) if kind == "scale" else to_deg
    if not isinstance(raw, (list, tuple)):
        table = [(0.0, 1.0 if kind == "scale" else 0.0), (1.0, convert(raw))]
    else:
        table = []
        for row in raw:
            if kind == "scale" and isinstance(row, (list, tuple)) and len(row) == 3:
                s = row[0]
                if isinstance(s, bool) or not isinstance(s, (int, float)):
                    raise ValueError(f"{kind}: s must be a number from 0 to 1; got {s!r}")
                table.append((float(s), convert(row[1]), convert(row[2])))
                continue
            if not isinstance(row, (list, tuple)) or len(row) != 2:
                if kind == "scale":
                    raise ValueError(f"scale: each row must be [s, k] or [s, kx, ky]; got {row!r}")
                raise ValueError(f"{kind}: each row must be [s, value]; got {row!r}")
            s = row[0]
            if isinstance(s, bool) or not isinstance(s, (int, float)):
                raise ValueError(f"{kind}: s must be a number from 0 to 1; got {s!r}")
            table.append((float(s), convert(row[1])))
        if len({len(row) for row in table}) > 1:
            raise ValueError("scale: every row must have the same number of values ([s, k] throughout, or "
                             "[s, kx, ky] throughout)")
        if len(table) < 2:
            raise ValueError(f"{kind}: a table needs at least two rows (s = 0 and s = 1)")
        if table[0][0] != 0.0 or table[-1][0] != 1.0:
            raise ValueError(f"{kind}: the table must start at s = 0 and end at s = 1")
        if any(b[0] <= a[0] for a, b in zip(table, table[1:])):
            raise ValueError(f"{kind}: s must increase strictly down the table")
    if kind == "scale":
        bad = [v for row in table for v in row[1:] if not v > 0.0]
        if bad:
            raise ValueError(f"scale must be positive everywhere; got {bad[0]}")
    return table


def _slopes(xs, ys):
    """Fritsch-Carlson PCHIP slopes: monotone, no overshoot."""
    n = len(xs)
    h = [xs[i + 1] - xs[i] for i in range(n - 1)]
    d = [(ys[i + 1] - ys[i]) / h[i] for i in range(n - 1)]
    if n == 2:
        return [d[0], d[0]]
    m = [0.0] * n
    for i in range(1, n - 1):
        if d[i - 1] * d[i] > 0.0:
            w1, w2 = 2 * h[i] + h[i - 1], h[i] + 2 * h[i - 1]
            m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])
    for i, j, k in ((0, 0, 1), (n - 1, n - 2, n - 3)):
        hj, hk = h[j], h[k if k < n - 1 else j]
        e = ((2 * hj + hk) * d[j] - hj * d[k]) / (hj + hk)
        if e * d[j] <= 0.0:
            e = 0.0
        elif d[j] * d[k] < 0.0 and abs(e) > abs(3 * d[j]):
            e = 3 * d[j]
        m[i] = e
    return m


def evaluate(table, s):
    """The law *table* at s in [0, 1]."""
    xs = [x for x, _ in table]
    ys = [y for _, y in table]
    m = _slopes(xs, ys)
    i = min(max(bisect.bisect_right(xs, s) - 1, 0), len(xs) - 2)
    h = xs[i + 1] - xs[i]
    t = (s - xs[i]) / h
    h00, h10 = (1 + 2 * t) * (1 - t) ** 2, t * (1 - t) ** 2
    h01, h11 = t * t * (3 - 2 * t), t * t * (t - 1)
    return h00 * ys[i] + h10 * h * m[i] + h01 * ys[i + 1] + h11 * h * m[i + 1]


def is_identity(table, kind):
    rest = 1.0 if kind == "scale" else 0.0
    return table is None or all(v == rest for row in table for v in row[1:])


def axis_tables(table):
    """A per-axis scale table [(s, kx, ky)] -> ([(s, kx)], [(s, ky)]) (BUG-2472)."""
    return [(s, kx) for s, kx, _ in table], [(s, ky) for s, _, ky in table]


def arc_fractions(points):
    """Cumulative chord length through *points*, as fractions of the total."""
    acc, out = 0.0, [0.0]
    for a, b in zip(points, points[1:]):
        acc += sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5
        out.append(acc)
    if not acc > 0.0:
        raise ValueError("the path has no length")
    return [v / acc for v in out]


def profile_stations(path_s, path_points, centres):
    """Arc fraction of each profile along the path: the first at 0, the last at 1, the others at the pool
    station whose path point is nearest the profile's centre (BUG-926: a multi-profile law sweep).

    `path_s[j]`/`path_points[j]` are the pool's arc fractions and path points. Raises ValueError when the
    profiles are not in path order (fractions must strictly increase)."""
    if len(centres) < 2:
        raise ValueError("a multi-profile law sweep needs at least two profiles")
    out = [0.0]
    for c in centres[1:-1]:
        d = [sum((a - b) ** 2 for a, b in zip(p, c)) for p in path_points]
        out.append(path_s[d.index(min(d))])
    out.append(1.0)
    if any(b <= a + 1e-9 for a, b in zip(out, out[1:])):
        raise ValueError("the profiles are not in path order (each must lie further along the path than the "
                         "one before); reorder the sections")
    return out


def blend_locals(locals_, ss, s):
    """Pole list at arc fraction `s` blended through the profiles' local poles `locals_[i][k] = (x, y, z)`
    given at the fractions `ss`: a monotone cubic (PCHIP) per coordinate, linear for two profiles."""
    xs = list(ss)
    i = min(max(bisect.bisect_right(xs, s) - 1, 0), len(xs) - 2)
    h = xs[i + 1] - xs[i]
    t = (s - xs[i]) / h
    h00, h10 = (1 + 2 * t) * (1 - t) ** 2, t * (1 - t) ** 2
    h01, h11 = t * t * (3 - 2 * t), t * t * (t - 1)
    out = []
    for k in range(len(locals_[0])):
        q = []
        for axis in range(3):
            ys = [row[k][axis] for row in locals_]
            m = _slopes(xs, ys)
            q.append(h00 * ys[i] + h10 * h * m[i] + h01 * ys[i + 1] + h11 * h * m[i + 1])
        out.append(tuple(q))
    return out


# ------------------------------------------------------------------ kernel


def _pipe(spine, mode, binormal, auxiliary, transition):
    import Part  # noqa: PLC0415
    from FoamApp import Vector  # noqa: PLC0415

    ps = Part.BRepOffsetAPI.MakePipeShell(spine)
    if mode == "frenet":
        ps.setFrenetMode(True)
    elif mode == "corrected":
        ps.setFrenetMode(False)
    elif mode == "binormal":
        ps.setBiNormalMode(Vector(*binormal))
    elif mode == "fixed":
        point, tangent = _start(spine)
        ps.setTrihedronMode(point, tangent)
    elif mode == "auxiliary":
        # OCCT 8's curvilinear-equivalence matching distorts the profile along the
        # auxiliary normal (BUG-2177: a parallel line spine gave +-150 mm sections);
        # its normal-plane projection matches OCCT 7's result for the same spines.
        ps.setAuxiliarySpine(auxiliary, int(str(Part.OCC_VERSION).split(".")[0]) < 8, 0)
    ps.setTransitionMode(TRANSITIONS.index(transition))
    return ps


def planar(shape) -> bool:
    """Whether `shape` (a profile) lies in one plane."""
    return shape.findPlane() is not None


def profile_wire(shape):
    """The one closed loop of a profile: a face's outer wire, or its wire."""
    if shape.Faces:
        if len(shape.Faces) != 1 or len(shape.Faces[0].Wires) != 1:
            raise ValueError("a face profile must be one face without holes; sweep its outer wire instead")
        return shape.Faces[0].OuterWire
    wire = as_wire(shape)
    if wire is None or not wire.isClosed():
        raise ValueError("a non-planar profile must be one closed wire")
    return wire


def profile_loops(shape):
    """The closed loops of a planar profile, the outer one first: more than one is a profile with holes (BUG-3601)."""
    import Part  # noqa: PLC0415

    if len(shape.Wires) < 2 or not all(w.isClosed() for w in shape.Wires):
        return [shape]
    faces = shape.Faces or Part.makeFace(shape.Wires, "Part::FaceMakerBullseye").Faces
    if len(faces) != 1:
        raise ValueError(f"the profile has {len(faces)} separate closed regions; sweep one region at a time")
    outer = faces[0].OuterWire
    return [outer] + [w for w in faces[0].Wires if not w.isSame(outer)]


def as_wire(shape):
    """A profile's one wire; a bare edge (CAD.CURVE.CREATE gives a closed curve as
    one Edge, BUG-179) is made a wire. None when there is not exactly one."""
    import Part  # noqa: PLC0415

    if shape.Wires:
        return shape.Wires[0] if len(shape.Wires) == 1 else None
    return Part.Wire(Part.__sortEdges__(shape.Edges)) if shape.Edges else None


def profile_cap(shape):
    """The face that caps a profile: its own face, else a face through its wire
    (a plane, or a surface filled through the edges when it is not planar)."""
    import Part  # noqa: PLC0415

    if shape.Faces:
        return shape.Faces[0]
    wire = profile_wire(shape)
    return Part.Face(wire) if planar(wire) else Part.makeFilledFace(wire.Edges)


def rigid(source, placed, samples: int = 48):
    """``(matrix, misfit mm)``: the rigid motion taking wire `source` onto
    `placed`, a copy of it the sweep moved, judged at `samples` points."""
    from FoamApp import Matrix  # noqa: PLC0415

    placed = placed.Wires[0] if placed.Wires else placed
    p, q = source.discretize(Number=samples), placed.discretize(Number=samples)
    a, b = 0, samples // 3
    c = max(range(samples), key=lambda i: (p[i] - p[a]).cross(p[b] - p[a]).Length)

    def frame(o, x, y):
        x = x - o
        x.normalize()
        z = x.cross(y - o)
        z.normalize()
        y = z.cross(x)
        return Matrix(x.x, y.x, z.x, o.x, x.y, y.y, z.y, o.y, x.z, y.z, z.z, o.z, 0, 0, 0, 1)

    m = frame(q[a], q[b], q[c]).multiply(frame(p[a], p[b], p[c]).inverse())
    return m, max((m.multVec(u) - v).Length for u, v in zip(p, q))


def capped_pipe(spine, profiles, caps, mode, binormal, auxiliary, transition):
    """A solid sweep of closed non-planar `profiles`, capped by `caps` (the
    first and last profile's faces) moved onto the sweep's ends. Raises
    ValueError when the sweep or the caps do not close into a valid solid."""
    import Part  # noqa: PLC0415

    ps = _pipe(spine, mode, binormal, auxiliary, transition)
    wires = [profile_wire(p) for p in profiles]
    # Left to itself, OCCT ties a non-planar section to the path point nearest
    # its wire, which is not the path's start, and the whole sweep slides back
    # along the path; the end sections are pinned to the path's ends instead.
    pins = {len(wires) - 1: spine.OrderedVertexes[-1], 0: spine.OrderedVertexes[0]}
    for i, wire in enumerate(wires):
        if i in pins:
            ps.add(wire, pins[i], WithContact=False, WithCorrection=False)
        else:
            ps.add(wire, WithContact=False, WithCorrection=False)
    ps.build()
    lateral = ps.shape()
    size = max(spine.BoundBox.DiagonalLength, wires[0].BoundBox.DiagonalLength)
    ends = []
    for wire, cap, placed in ((wires[0], caps[0], ps.firstShape()), (wires[-1], caps[-1], ps.lastShape())):
        m, misfit = rigid(wire, placed)
        if misfit > 1e-6 * size + 1e-7:
            raise ValueError(f"the sweep does not carry the profile rigidly to its end ({misfit:.3g} mm "
                             f"off), so its face cannot cap it; set solid to false for a surface")
        end = cap.copy()
        end.transformShape(m)
        ends.append(end)
    shell = Part.Shell(lateral.Faces + ends)
    shell.sewShape()
    shells = shell.Shells if shell.ShapeType != "Shell" else [shell]
    if len(shells) != 1 or not shells[0].isClosed():
        raise ValueError("the swept walls and the profile's faces do not close into one shell")
    solid = solid_from_shell(shells[0])
    if solid.Volume < 0:
        solid.reverse()
    if not solid.isValid():
        raise ValueError("the capped sweep is not a valid solid; the profile may be too large for "
                         "the path's curvature (it self-intersects)")
    return solid


def _start(spine):
    """(point, unit tangent) where the path starts, in its travel direction."""
    e = spine.OrderedEdges[0]
    forward = e.Orientation == "Forward"
    u = e.FirstParameter if forward else e.LastParameter
    t = e.tangentAt(u)
    return e.valueAt(u), t if forward else -t


def _points(shape):
    out = []
    for e in shape.Edges:
        a, b = e.ParameterRange
        out += [e.valueAt(a + (b - a) * i / 6) for i in range(6)]
    return out


def _rigid(src, dst):
    """Kabsch: (R, c, worst residual) with dst ~= R src + c."""
    import numpy as np  # noqa: PLC0415

    a = np.array([[q.x, q.y, q.z] for q in src])
    b = np.array([[q.x, q.y, q.z] for q in dst])
    ca, cb = a.mean(0), b.mean(0)
    u, _, vt = np.linalg.svd((a - ca).T @ (b - cb))
    r = vt.T @ np.diag([1.0, 1.0, float(np.sign(np.linalg.det(vt.T @ u.T)))]) @ u.T
    return r, cb - r @ ca, float(np.abs((a - ca) @ r.T + cb - b).max())


def _stations(spine, profile, mode, binormal, auxiliary):
    """Pool of (s, R, c): the rigid motion of the profile at each simulated station."""
    from FoamApp import Vector  # noqa: PLC0415

    ps = _pipe(spine, mode, binormal, auxiliary, TRANSITIONS[0])
    ps.add(profile, WithContact=False, WithCorrection=False)
    src = _points(profile)
    start = _start(spine)[0]
    pool = []
    for sec in ps.simulate(POOL):
        r, c, residual = _rigid(src, _points(sec))
        if residual > 1e-6:
            raise ValueError(f"internal: a simulated station is not a rigid copy ({residual:.3g} mm)")
        pool.append((r, c))
    centres = [tuple(r @ [start.x, start.y, start.z] + c) for r, c in pool]
    return [(s, r, c) for s, (r, c) in zip(arc_fractions(centres), pool)], Vector(start)


def profile_axes(shape):
    """(x, y) unit vectors: the profile's local axes, along which a per-axis scale law [s, kx, ky] stretches
    it (BUG-2472).

    They are the X and Y axes of the profile's own placement (a sketch's X and Y), laid into the profile's
    plane: X projected onto the plane, Y square to it in the plane on the side of the placement's Y. When
    the placement's X is normal to the plane, its Y is projected instead and takes X's place. A non-planar
    profile keeps its placement's axes. The sweep carries them rigidly with the profile, and the twist law
    turns them with the section, so kx always acts along the same line of the profile."""
    from FoamApp import Vector  # noqa: PLC0415

    rot = shape.Placement.Rotation
    x, y = rot.multVec(Vector(1, 0, 0)), rot.multVec(Vector(0, 1, 0))
    plane = shape.findPlane()
    if plane is None:
        return x, y
    n = Vector(plane.Axis)
    n.normalize()
    px = x - n * x.dot(n)
    if px.Length < 1e-9:
        px = y - n * y.dot(n)
    px.normalize()
    py = n.cross(px)
    if py.dot(y) < 0.0:
        py = -py
    return px, py


def _station_poles(curves, station, start, axis, scale, twist, axes=None):
    """Poles of every profile curve at *station*: moved, scaled about the path, twisted
    about the moved start tangent *axis*. A per-axis scale (rows (s, kx, ky), BUG-2472)
    stretches along the moved profile *axes* before the twist turns them."""
    from FoamApp import Rotation, Vector  # noqa: PLC0415

    s, r, c = station

    def move(q):
        return Vector(*(r @ [q.x, q.y, q.z] + c))

    p = move(start)
    a = Vector(*(r @ [axis.x, axis.y, axis.z]))
    turn = Rotation(a, evaluate(twist, s) if twist else 0.0)
    if scale and len(scale[0]) == 3:
        xs, ys = axis_tables(scale)
        kx, ky = evaluate(xs, s), evaluate(ys, s)
        ux, uy = (Vector(*(r @ [v.x, v.y, v.z])) for v in axes)

        def grow(v):
            return v + ux * ((kx - 1.0) * v.dot(ux)) + uy * ((ky - 1.0) * v.dot(uy))

        return [[p + turn.multVec(grow(move(q) - p)) for q in cv.getPoles()] for cv in curves]
    k = evaluate(scale, s) if scale else 1.0
    return [[p + turn.multVec((move(q) - p) * k) for q in cv.getPoles()] for cv in curves]


def _skin(curves, rows, params):
    import Part  # noqa: PLC0415

    faces = []
    for i, cv in enumerate(curves):
        columns = []
        for j in range(cv.NbPoles):
            col = Part.BSplineCurve()
            col.interpolate(Points=[row[i][j] for row in rows], Parameters=params)
            columns.append(col)
        c0 = columns[0]
        weights = cv.getWeights()
        srf = Part.BSplineSurface()
        srf.buildFromPolesMultsKnots(
            poles=[col.getPoles() for col in columns],
            umults=cv.getMultiplicities(), vmults=c0.getMultiplicities(),
            uknots=cv.getKnots(), vknots=c0.getKnots(),
            uperiodic=cv.isPeriodic(), vperiodic=False, udegree=cv.Degree, vdegree=c0.Degree,
            weights=[[w] * c0.NbPoles for w in weights])
        faces.append(srf.toShape())
    return faces


def _section(curves, poles, spans=None):
    """Edges of the section whose poles are `poles`; with `spans`, one edge per C0 span (BUG-926)."""
    import Part  # noqa: PLC0415

    edges = []
    for cv, row in zip(curves, poles):
        out = cv.copy()
        for index, q in enumerate(row, 1):
            out.setPole(index, q)
        if spans:
            for a, b in spans:
                piece = out.copy()
                piece.segment(a, b)
                edges.append(piece.toShape())
        else:
            edges.append(out.toShape())
    return edges


def _c0_spans(curve):
    """(a, b) parameter spans between the C0 joins (knots of full multiplicity) of `curve`; [] when smooth."""
    if curve.isPeriodic():
        return []
    ks, ms = curve.getKnots(), curve.getMultiplicities()
    cuts = [ks[0]] + [k for k, m in zip(ks[1:-1], ms[1:-1]) if m >= curve.Degree] + [ks[-1]]
    return list(zip(cuts, cuts[1:])) if len(cuts) > 2 else []


def _patches(face, spans):
    """`face` (a skin of one B-spline surface) cut into one face per C0 span of its u direction."""
    out = []
    for a, b in spans:
        patch = face.Surface.copy()
        v0, v1 = patch.bounds()[2:]
        patch.segment(a, b, v0, v1)
        out.append(patch.toShape())
    return out


def _deviation(faces, edges):
    import Part  # noqa: PLC0415

    side = Part.Compound(faces)
    worst = 0.0
    for e in edges:
        a, b = e.ParameterRange
        for i in range(EDGE_SAMPLES):
            worst = max(worst, side.distToShape(Part.Vertex(e.valueAt(a + (b - a) * i / EDGE_SAMPLES)))[0])
    return worst


def _check_smooth(spine):
    edges = spine.OrderedEdges
    for a, b in zip(edges, edges[1:]):
        ta = a.tangentAt(a.LastParameter if a.Orientation == "Forward" else a.FirstParameter)
        tb = b.tangentAt(b.FirstParameter if b.Orientation == "Forward" else b.LastParameter)
        if a.Orientation != "Forward":
            ta = -ta
        if b.Orientation != "Forward":
            tb = -tb
        angle = math.degrees(ta.getAngle(tb))
        if angle > KINK_DEG:
            raise ValueError(f"the path turns {angle:.3g} deg at a corner; a scale/twist law needs a "
                             f"tangent-continuous path (round the corner first)")


def _adaptive_skin(curves, rows, pool, tolerance):
    """(faces, report) of the skin through the pool stations `rows`, refined where it leaves the law.

    Each round measures the interval midpoints and, once they are all within `tolerance`, every
    CHECK_STEP-th pool station as well; any station off the law is added and the skin rebuilt. So the
    refinement steers by the same stations the reported deviation is measured at (BUG-2471: it used to
    stop on the midpoints and then report a check station 0.01011 mm off). Every round adds at least one
    pool station, so the loop ends; it stops early when every measured station is within tolerance, and
    at the latest after MAX_ROUNDS, when the report's deviation (and where) says it is still off."""
    chosen = list(range(0, POOL, (POOL - 1) // (START_STATIONS - 1)))
    rounds = 0
    while True:
        rounds += 1
        faces = _skin(curves, [rows[i] for i in chosen], [pool[i][0] for i in chosen])
        add, worst, where = [], 0.0, 0

        def measure(i):
            nonlocal worst, where
            d = _deviation(faces, _section(curves, rows[i]))
            if d > worst:
                worst, where = d, i
            if d > tolerance:
                add.append(i)

        for a, b in zip(chosen, chosen[1:]):
            if b - a >= 2:
                measure((a + b) // 2)
        if not add:
            used = set(chosen)
            for i in range(0, POOL, CHECK_STEP):
                if i not in used:
                    measure(i)
        if not add or rounds >= MAX_ROUNDS:
            break
        chosen = sorted(set(chosen) | set(add))
    return faces, {"method": "law", "stations": len(chosen), "rounds": rounds,
                   "max_deviation_mm": worst, "worst_s": pool[where][0], "tolerance_mm": tolerance,
                   "pool": POOL}


def law_sweep(profile, spine, mode, binormal, auxiliary, scale, twist, tolerance, axes=None):
    """(side faces, end sections, report) for one profile under scale/twist laws (`axes`: a per-axis
    scale's profile axes)."""
    _check_smooth(spine)
    pool, start = _stations(spine, profile, mode, binormal, auxiliary)
    axis = _start(spine)[1]
    curves = [e.Curve.toBSpline(e.FirstParameter, e.LastParameter) for e in profile.Edges]
    rows = [_station_poles(curves, st, start, axis, scale, twist, axes) for st in pool]
    faces, report = _adaptive_skin(curves, rows, pool, tolerance)
    return faces, (_section(curves, rows[0]), _section(curves, rows[-1])), report


class _Poles:
    """Just enough of a B-spline for `_station_poles`: its poles."""

    def __init__(self, poles):
        self._poles = poles

    def getPoles(self):
        return self._poles


def compatible_curves(profiles, tolerance):
    """One B-spline per profile, all sharing pole count and knots (BUG-926), and the fit deviation.

    Exact when the profiles have the same number of edges (``loft_conditions.exact_fit``); otherwise the
    fitted ladder of ``loft_sections``, at the first pole count within `tolerance`."""
    from . import loft_conditions as lc  # noqa: PLC0415
    from . import loft_sections as ls  # noqa: PLC0415

    shapes = [ls.as_section(p) for p in profiles]
    fit = lc.exact_fit(shapes)
    if fit is not None:
        return fit[1], fit[2]
    worst = None
    for poles in ls.POLE_STEPS:
        _closed, curves, dev = lc._fit(shapes, poles)
        worst = dev
        if dev <= tolerance:
            return curves, dev
    raise ValueError(f"the profiles cannot be fitted to a common form within {tolerance:g} mm "
                     f"(best {worst:.4g} mm)")


def law_sweep_multi(profiles, spine, mode, binormal, auxiliary, scale, twist, tolerance, axes=None):
    """(side faces, end sections, report) for several profiles under scale/twist laws (BUG-926).

    The frame at every station is the rigid motion the stock pipe gives the first profile. Each profile
    is carried back to that profile's frame at the station nearest it; the sections in between are the
    profiles' local poles blended along the path (monotone cubic, linear for two) and carried out again,
    then scaled about the path point and twisted about the path tangent exactly as for one profile."""
    _check_smooth(spine)
    profile0 = as_wire(profiles[0]) or profiles[0]
    curves, fit = compatible_curves(profiles, tolerance)
    pool, start = _stations(spine, profile0, mode, binormal, auxiliary)
    axis = _start(spine)[1]
    where = [tuple(r @ [start.x, start.y, start.z] + c) for _s, r, c in pool]
    centres = [tuple(sum(q[i] for q in cv.getPoles()) / cv.NbPoles for i in range(3)) for cv in curves]
    fractions = profile_stations([st[0] for st in pool], where, centres)
    inverse = []
    for f in fractions:
        j = min(range(len(pool)), key=lambda n: abs(pool[n][0] - f))
        inverse.append(pool[j])
    local = []
    for cv, (_s, r, c) in zip(curves, inverse):
        local.append([tuple(r.T @ ([q.x, q.y, q.z] - c)) for q in cv.getPoles()])
    from FoamApp import Vector  # noqa: PLC0415

    rows = []
    for st in pool:
        blended = blend_locals(local, fractions, st[0])
        rows.append(_station_poles([_Poles([Vector(*q) for q in blended])], st, start, axis, scale, twist, axes))
    # the curves carry knots, degree and weights; their poles are replaced per station by `_section`
    faces, report = _adaptive_skin(curves[:1], rows, pool, tolerance)
    report.update(profiles=len(profiles), profile_stations=[round(f, 6) for f in fractions],
                  profile_fit_mm=fit)
    # exact fits join their edges C0; one face per span, like Part::Loft (OCCT booleans want C1 faces)
    spans = _c0_spans(curves[0])
    if spans:
        faces = [patch for f in faces for patch in _patches(f, spans)]
    return faces, (_section(curves[:1], rows[0], spans), _section(curves[:1], rows[-1], spans)), report


def build(profiles, spine, mode, binormal, auxiliary, scale, twist, tolerance, solid, transition):
    """(shape, report) for the SweepFeature."""
    import Part  # noqa: PLC0415

    # BUG-2470: an identity table keeps the law's properties (bindable) but builds the plain sweep
    scale = None if is_identity(scale, "scale") else scale
    twist = None if is_identity(twist, "twist") else twist
    loops = [profile_loops(p) for p in profiles] if solid and all(planar(p) for p in profiles) else []
    if any(len(each) > 1 for each in loops):  # BUG-3601: a ring profile is its outer sweep less its inner ones
        if len({len(each) for each in loops}) != 1:
            raise ValueError("every profile needs the same number of closed loops")
        shape, report = build([each[0] for each in loops], spine, mode, binormal, auxiliary, scale, twist, tolerance,
                              solid, transition)
        for k in range(1, len(loops[0])):
            inner, _ = build([each[k] for each in loops], spine, mode, binormal, auxiliary, scale, twist, tolerance,
                             solid, transition)
            shape = shape.cut(inner)
        if len(shape.Solids) != 1 or not shape.isValid():
            raise ValueError("the sweep of the profile's holes does not leave one valid solid")
        report.update(holes=len(loops[0]) - 1)
        return shape.Solids[0], report
    if scale is None and twist is None:
        if solid and not all(planar(p) for p in profiles):
            caps = [profile_cap(profiles[0]), profile_cap(profiles[-1])]
            shape = capped_pipe(spine, profiles, caps, mode, binormal, auxiliary, transition)
            return shape, {"method": "pipe", "mode": mode, "sections": len(profiles),
                           "caps": "profile faces"}
        ps = _pipe(spine, mode, binormal, auxiliary, transition)
        for prof in profiles:
            ps.add(as_wire(prof) or prof, WithContact=False, WithCorrection=False)
        ps.build()
        if solid and not ps.makeSolid():
            raise ValueError("no solid was produced; the sections must be closed planar wires")
        return ps.shape(), {"method": "pipe", "mode": mode, "sections": len(profiles)}
    # The law samples the profile's loop, so a face profile (SM-62) gives its outer wire.
    loops = [profile_wire(p) if p.Faces else as_wire(p) or p for p in profiles]
    axes = profile_axes(profiles[0]) if scale and len(scale[0]) == 3 else None
    if len(loops) == 1:
        faces, ends, report = law_sweep(loops[0], spine, mode, binormal, auxiliary, scale, twist,
                                        tolerance, axes)
    else:  # BUG-926: several profiles under a law (a centreline loft with twist / scale / guide)
        faces, ends, report = law_sweep_multi(loops, spine, mode, binormal, auxiliary, scale, twist,
                                              tolerance, axes)
    if report["max_deviation_mm"] > tolerance:
        raise ValueError(f"the law sweep is {report['max_deviation_mm']:.4g} mm off its law at s = "
                         f"{report['worst_s']:.4g} (tolerance {tolerance:g} mm) after {report['stations']} "
                         f"stations and {report['rounds']} refinement rounds (the limit is {MAX_ROUNDS})")
    if solid:
        try:
            wires = [Part.Wire(Part.__sortEdges__(edges)) for edges in ends]
            caps = [Part.Face(w) if planar(w) else Part.makeFilledFace(w.Edges) for w in wires]
            if not all(planar(w) for w in wires):
                report["caps"] = "filled"
        except Part.OCCError as exc:
            raise ValueError(f"solid needs a closed planar profile ({exc}); set solid to false for "
                             f"a surface") from None
        shape = solid_from_shell(Part.Shell(faces + caps))
        if shape.Volume < 0:
            shape.reverse()
    else:
        shape = Part.Shell(faces)
    if not shape.isValid():
        raise ValueError("the law sweep is not a valid shape; the profile may be too large for the "
                         "path's curvature or the twist too fast (it self-intersects)")
    report.update(mode=mode)
    return shape, report


# ------------------------------------------------------------------ feature


def _table_props(table):
    return ([s for s, _ in table], [v for _, v in table]) if table else ([], [])


def _scale_props(table):
    """(ScaleS, Scale, ScaleX, ScaleY): a uniform law fills Scale, a per-axis law ScaleX / ScaleY (BUG-2472)."""
    if table and len(table[0]) == 3:
        return [row[0] for row in table], [], [row[1] for row in table], [row[2] for row in table]
    return (*_table_props(table), [], [])


def _scale_input(obj):
    """The scale law the properties hold: [(s, kx, ky)] when ScaleX is set, else [(s, k)]; None when empty."""
    xs = list(getattr(obj, "ScaleX", []) or [])
    if xs:
        return list(zip(obj.ScaleS, xs, obj.ScaleY)) or None
    return list(zip(obj.ScaleS, obj.Scale)) or None


class SweepFeature:
    """FeaturePython: a sweep with an orientation mode Part::Sweep lacks, or scale/twist laws."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, sections, spine, mode, binormal, auxiliary, scale, twist, tolerance, solid,
              transition):
        obj.addProperty("App::PropertyLinkList", "Sections", "Sweep", "Profiles in path order")
        obj.addProperty("App::PropertyLinkSub", "Spine", "Sweep", "Path object and edges")
        obj.addProperty("App::PropertyEnumeration", "Mode", "Sweep", "Profile orientation")
        obj.addProperty("App::PropertyVector", "Binormal", "Sweep", "Fixed binormal (binormal mode)")
        obj.addProperty("App::PropertyLink", "Auxiliary", "Sweep", "Auxiliary spine (auxiliary mode)")
        obj.addProperty("App::PropertyFloatList", "ScaleS", "Law", "Scale law stations (s)")
        obj.addProperty("App::PropertyFloatList", "Scale", "Law", "Scale at each station")
        obj.addProperty("App::PropertyFloatList", "ScaleX", "Law",
                        "Scale along the profile's X axis at each station (a per-axis law)")
        obj.addProperty("App::PropertyFloatList", "ScaleY", "Law",
                        "Scale along the profile's Y axis at each station (a per-axis law)")
        obj.addProperty("App::PropertyFloatList", "TwistS", "Law", "Twist law stations (s)")
        obj.addProperty("App::PropertyFloatList", "Twist", "Law", "Twist (deg) at each station")
        obj.addProperty("App::PropertyLength", "Tolerance", "Law", "Largest deviation from the law")
        obj.addProperty("App::PropertyBool", "Solid", "Sweep", "Cap the ends into a solid")
        obj.addProperty("App::PropertyEnumeration", "Transition", "Sweep", "Corner treatment")
        obj.addProperty("App::PropertyInteger", "Stations", "Result", "Law stations used", 1)
        obj.addProperty("App::PropertyLength", "MaxDeviation", "Result", "Deviation from the law", 1)
        obj.Mode = list(MODES)
        obj.Transition = list(TRANSITIONS)
        obj.Sections = list(sections)
        obj.Spine = spine
        obj.Mode = mode
        if binormal is not None:
            obj.Binormal = tuple(binormal)
        obj.Auxiliary = auxiliary
        obj.ScaleS, obj.Scale, obj.ScaleX, obj.ScaleY = _scale_props(scale)
        obj.TwistS, obj.Twist = _table_props(twist)
        obj.Tolerance = float(tolerance)
        obj.Solid = bool(solid)
        obj.Transition = transition
        SweepFeature(obj)

    @staticmethod
    def inputs(obj):
        link, subs = obj.Spine[0], list(obj.Spine[1] or [])
        return dict(
            profiles=[s.Shape for s in obj.Sections],
            spine=spine_wire(link.Shape, subs),
            mode=obj.Mode,
            binormal=tuple(obj.Binormal),
            auxiliary=spine_wire(obj.Auxiliary.Shape, []) if obj.Auxiliary else None,
            scale=_scale_input(obj),
            twist=list(zip(obj.TwistS, obj.Twist)) or None,
            tolerance=float(obj.Tolerance), solid=bool(obj.Solid), transition=obj.Transition)

    def execute(self, obj):
        shape, report = build(**self.inputs(obj))
        obj.Stations = int(report.get("stations", 0))
        obj.MaxDeviation = float(report.get("max_deviation_mm", 0.0))
        obj.Shape = shape
        self.report = report

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def spine_wire(shape, subs):
    """One wire from *shape*'s named edges (all edges when *subs* is empty)."""
    import Part  # noqa: PLC0415

    edges = [shape.getElement(n) for n in subs] if subs else shape.Edges
    if not edges:
        raise ValueError("the path has no edges")
    groups = Part.sortEdges(edges)
    if len(groups) != 1:
        raise ValueError(f"the path edges form {len(groups)} separate chains; they must join end "
                         f"to end")
    return Part.Wire(groups[0])


# ------------------------------------------------------------------ handler


def _vector(raw, key):
    if not isinstance(raw, (list, tuple)) or len(raw) != 3 or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in raw):
        raise GeometryError(f"{OP}: {key} must be a direction [x, y, z]; got {raw!r}")
    if not any(raw):
        raise GeometryError(f"{OP}: {key} must not be the zero vector")
    return tuple(float(v) for v in raw)


def options(params):
    """Validated SM-23 options: mode, binormal, auxiliary name, laws, tolerance."""
    if "mode" in params and "frenet" in params:
        raise GeometryError(f"{OP}: give mode or frenet, not both (frenet=true is mode='frenet')")
    mode = str(params.get("mode", "frenet" if params.get("frenet") else "corrected")).lower()
    if mode not in MODES:
        raise GeometryError(f"{OP}: mode must be one of {', '.join(MODES)}; got {mode!r}")
    if (mode == "binormal") != ("binormal" in params):
        raise GeometryError(f"{OP}: binormal is required for mode 'binormal' and applies to it only")
    if (mode == "auxiliary") != ("auxiliary" in params):
        raise GeometryError(f"{OP}: auxiliary is required for mode 'auxiliary' and applies to it only")
    binormal = _vector(params["binormal"], "binormal") if mode == "binormal" else None
    laws = {}
    if params.get("twist_turns") is not None:
        # FT-3 (D4): a twist by whole and part turns along the path (one turn = 360 deg).
        if "twist" in params:
            raise GeometryError(f"{OP}: give twist (an angle or table) or twist_turns, not both")
        turns = params["twist_turns"]
        if isinstance(turns, bool) or not isinstance(getattr(turns, "value", turns), (int, float)):
            raise GeometryError(f"{OP}: twist_turns must be a number of turns (negative turns the other way)")
        from ..facade import Quantity  # noqa: PLC0415

        params = dict(params)
        params["twist"] = Quantity(float(getattr(turns, "value", turns)) * 360.0, "deg")
    for kind in ("scale", "twist"):
        if kind not in params:
            continue
        try:
            table = parse_law(params[kind], kind)
        except (ValueError, TypeError) as exc:
            raise GeometryError(f"{OP}: {exc}") from None
        # BUG-2470: a table keeps the law feature and its properties (bindable) even when it is the identity;
        # build() sweeps an identity law plainly. A single value of 1 (or 0 deg) is no law, as before.
        laws[kind] = table if isinstance(params[kind], (list, tuple)) or not is_identity(table, kind) else None
    guided = params.get("guide") is not None  # B2: a guide curve is a scale law derived from it
    if "tolerance" in params:
        if not laws and not guided:
            raise GeometryError(f"{OP}: tolerance applies to guides and scale/twist laws only")
        tolerance = to_mm(params["tolerance"])
        if not tolerance > 0.0:
            raise GeometryError(f"{OP}: tolerance must be positive; got {tolerance}")
    else:
        tolerance = DEFAULT_TOLERANCE_MM
    if (laws or guided) and "transition" in params:
        raise GeometryError(f"{OP}: transition does not apply with a scale/twist law; a law sweep "
                            f"needs a tangent-continuous path")
    return {"mode": mode, "binormal": binormal, "auxiliary": params.get("auxiliary"),
            "scale": laws.get("scale"), "twist": laws.get("twist"), "tolerance": tolerance}


def path_edges(ctx, path, raw):
    """['EdgeN', ...] from 1-based indices, checked against the path object."""
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)) or not raw:
        raise GeometryError(f"{OP}: path_edges must be a non-empty list of 1-based edge indices")
    count = len(path.Shape.Edges)
    out = []
    for item in raw:
        index = int(item)
        if not 1 <= index <= count:
            raise GeometryError(f"{OP}: path edge {index} is not an edge of {path.Name} "
                                f"({count} edges)")
        out.append(f"Edge{index}")
    return out


def needs_feature(opts, sections=(), solid=False):
    """Part::Sweep cannot build it: another mode, a law, or (SM-62) a solid of
    a non-planar profile, which Part::Sweep leaves an open shell, or (BUG-3601) of a profile with holes."""
    return (opts["mode"] not in ("corrected", "frenet") or opts["scale"] or opts["twist"]
            or (solid and not all(planar(s.Shape) and len(s.Shape.Wires) < 2 for s in sections)))


def precheck(sections, path, subs, opts):
    """Refuse a law sweep the kernel cannot build, before any object exists."""
    for section in sections:
        try:
            if planar(section.Shape):
                profile_loops(section.Shape)
        except ValueError as exc:
            raise GeometryError(f"{OP}: {exc}") from None
    if not (is_identity(opts["scale"], "scale") and is_identity(opts["twist"], "twist")):
        try:
            _check_smooth(spine_wire(path.Shape, subs))
        except ValueError as exc:
            raise GeometryError(f"{OP}: {exc}") from None


def sweep_feature(ctx: HandlerContext, sections, path, subs, opts, solid, transition, name=None):
    """CAD.SWEEP through the SweepFeature (SM-23)."""
    params = ctx.command.params
    auxiliary = _object(ctx, str(opts["auxiliary"])) if opts["auxiliary"] else None
    obj = _doc(ctx).addObject("Part::FeaturePython", name or params.get("name", "Sweep"))
    SweepFeature.setup(obj, sections, (path, subs), opts["mode"], opts["binormal"], auxiliary,
                       opts["scale"], opts["twist"], opts["tolerance"], solid, transition)
    if getattr(obj, "ViewObject", None) is not None:
        obj.ViewObject.Proxy = 0
    _recompute(ctx, obj)
    _record(ctx, obj)
    report = dict(getattr(obj.Proxy, "report", {}) or {})
    report.update({"feature": obj.Name, "sections": [s.Name for s in sections],
                   "path": path.Name, "path_edges": subs})
    ctx.artifacts.append(OperationArtifact(kind="sweep_laws", payload=report))
    return obj
