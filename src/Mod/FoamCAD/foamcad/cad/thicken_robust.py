# SPDX-License-Identifier: LGPL-2.1-or-later
"""Robust THICKEN of a connected set of oriented faces (SM-25 T3).

`thicken_faces(faces, shared, dists, tolerance)` is the geometry behind
CAD.SURFACE.THICKEN once the caller has checked and oriented the faces
(`surface_utils.check_faces` / `unify_orientation`).  `dists` are the signed
offsets of the sides to build (one for a one-sided solid, two for a solid
that spans both sides of the source: o1 along the first normal, -o2 against).

Two routes build the solid; the first whose result *verifies* is kept.  A
skin of `THICK_SOLID_FROM_FACES` faces or more tries the thick solid first
(it is one OCCT operation, 2 s for 196 faces); a smaller one tries slabs and
wedges first (exact, and it fills corners).

1. Thick solid: `makeOffsetShape(..., fill=True)` of the sewn shell, round
   joins, on a copy of the faces.  It fails on many freeform skins and gives
   a mitred or chamfered corner where it works at a vertex, so its result is
   held to the same checks.
2. Slabs and wedges: each face offset alone (exact), a circular sector wedge
   on every shared edge that is convex on that side (an exact prism between
   two planes, a loft otherwise), a spherical sector on every vertex where
   the convex edges close into a ring (the corner of a box), all fused with
   a fuzzy-value ladder.

A result is accepted only as one valid solid with one shell that
- has the volume of its parts: the adaptive volume of the result lies
  between the sum of the parts' volumes less their overlaps at concave edges
  and that sum (one fuse can lose or double a part; checking every part with
  a boolean costs 0.5 s each, a volume 5 ms),
- has no surface point farther from the source than the largest offset and
  every surface that faces away from the source at an offset distance
  (`check_skin`; walls along the normals are recognised by their normal),
- has the sphere sector at the source vertices where corner material is
  expected (`check_corners`, a time-boxed point test), and
- reports its volume by the adaptive integration (`Shape.Volume` is up to
  9 % off on offset surfaces of long B-spline edges, BUG-287).

Anything else is refused with the reason of every attempt.

`makeOffsetShape` can leave its input face in a state that corrupts later
booleans (a folded offset of a cone made the next fuse lose 13 % of its
volume): every call here works on a copy of the faces.
"""

from __future__ import annotations

import math
import threading
import time

from .inside import contains
from .safe_solid import solid_from_shell
from .thicken_topology import as_solid

#: THICKEN fuse ladder (fuzzy value, wedge stations): the first that verifies wins.
LADDER = ((0.0, 9), (1e-4, 9), (1e-4, 17), (1e-3, 17), (1e-4, 33), (1e-3, 33))
#: Relative disagreement allowed between the result's volume and the volume of its parts.
VOLUME_AGREEMENT = 5e-5
#: At most this many concave pairs get an exact overlap volume; the rest are estimated.
EXACT_OVERLAPS = 12
#: OCCT's thick solid is tried first on a skin of at least this many faces.
THICK_SOLID_FROM_FACES = 12
#: A wedge whose gap is narrower than this (mm) is left out: the slab walls coincide.
SKIP_GAP_MM = 1e-6
#: Share of the tolerance an arc's sagitta may use before the wedge profile is an arc.
CHORD_SHARE = 0.1
#: Seconds of CPU time (see `clock`) the corner point test may use (a point test on a freeform solid is 0.1-1 s).
CORNER_BUDGET_S = 8.0
#: Seconds of CPU time (see `clock`) for the whole thicken across every route; then it is refused.  CPU time,
#: not wall-clock time, so that a saturated machine does not refuse a skin it would build in time when idle
#: (BUG-331: the 200-face skin takes 6-7 s idle and was refused at 61-66 s wall at 100 % load).
TIME_BUDGET_S = 30.0
#: A hung call still ends: the wall-clock cap is this many times the budget.
WALL_CAP_FACTOR = 10.0
#: Volume agreement of a quick check (a reference plan without wedges and blends, or a fallback route): the
#: 1 % bound of the curved-volume oracle. The adaptive volume is 0.3 % low on a thick solid made of offset
#: surfaces (airliner skin: 10087 against 10115 mm3 of slabs, and the mesh volume converges to the slabs).
QUICK_AGREEMENT = 1e-2
#: Within this the measured volume is reported as is; beyond it (inside the bound) the volume of the parts is.
REPORT_AGREEMENT = 5e-4
#: A B-spline boundary edge is split so that no piece has more knots than this (BUG-287).
EDGE_KNOTS = 8
#: A ring of normals closer than this (rad) is one normal: nothing to blend.
SAME_NORMAL = 1e-4


def _foamcad():
    import FoamApp  # noqa: PLC0415 - kernel side only
    import Part  # noqa: PLC0415
    return FoamApp, Part


def _su():
    from . import surface_utils  # noqa: PLC0415 - imported late: surface_utils imports this module
    return surface_utils


_TIMINGS: list = []


class _Stage:
    """Context manager that appends (name, seconds) to the timings of the running thicken."""

    def __init__(self, name):
        self.name = name

    def __enter__(self):
        self.t = time.perf_counter()

    def __exit__(self, *exc):
        _TIMINGS.append((self.name, round(time.perf_counter() - self.t, 3)))


class ThickenFailed(ValueError):
    """Raised with the reason of every attempt when no route verifies."""


class TimeUp(ThickenFailed):
    """Raised when the CPU-time budget (or the wall-clock safety cap) is used up."""


_DEADLINE = [None]
#: Wall-clock (perf_counter) deadline of the outermost running thicken: the safety cap behind the CPU budget.
_WALL = [None]


def clock():
    """The budget clock: CPU seconds this thread has used, plus those of the process's other threads (OCCT's
    parallel workers) divided by the pool size.  A parallel Boolean runs `workers` threads for the wall-clock
    time of one while this thread waits, so it counts about its wall-clock time and the budget is no tighter
    than the old wall-clock one on an idle machine; on a saturated one only the CPU time actually got counts.

    BUG-4150: the other threads' time is divided by the pool size in force while it was used, not by today's. A
    busy machine caps the pool inside a thicken (`load_limited`, nested for the halves route), and dividing the
    process's whole past CPU time (hundreds of seconds in a long session) by the smaller pool moved the clock
    forward at once by more than the 30 s budget: the thicken was refused as a time-out only under load."""
    from .occt_threads import worker_count  # noqa: PLC0415
    own = time.thread_time()
    others = max(time.process_time() - own, 0.0)
    last = getattr(_CLOCK, "last", None)
    if last is None:
        scaled = others / worker_count()
    else:
        scaled = last[1] + max(others - last[0], 0.0) / worker_count()
    _CLOCK.last = (others, scaled)
    return own + scaled


#: BUG-4150: per thread, (other threads' CPU seconds at the last `clock()`, their scaled sum so far).
_CLOCK = threading.local()


class Deadline:
    """A CPU-time budget with a wall-clock cap, for a guard that must not refuse correct work under load (BUG-344).

    The same rule as the thicken budget: `expired()` is true once `budget_s` seconds of `clock()` are used, or once
    wall time passes WALL_CAP_FACTOR times the budget (a hung call still ends).  A wall-clock-only deadline is
    wrong for any guard that gives up on work: a saturated machine stretches the wall time of work that needs the
    same CPU time as ever."""

    def __init__(self, budget_s):
        self.end = clock() + budget_s
        self.wall_end = time.perf_counter() + WALL_CAP_FACTOR * budget_s

    def expired(self):
        return clock() > self.end or time.perf_counter() > self.wall_end


#: Factor on the time budgets of the running thicken (`budget_scale`).
_SCALE = [1.0]


class budget_scale:
    """`with budget_scale(k):` gives the thickens inside k times the usual time budgets.

    For a caller that runs one thicken per skin of many faces (the per-face offsets of THICKEN): the budget is a
    guard against a runaway single call, not a limit on a skin the user asked for.  The deadline is still
    checked between OCCT calls, so a hung call is bounded by k times the budget, not unbounded."""

    def __init__(self, factor):
        self.factor = max(1.0, float(factor))

    def __enter__(self):
        self.saved = _SCALE[0]
        _SCALE[0] = self.factor

    def __exit__(self, *exc):
        _SCALE[0] = self.saved


def _left():
    left = float("inf") if _DEADLINE[0] is None else _DEADLINE[0] - clock()
    if _WALL[0] is not None:
        left = min(left, _WALL[0] - time.perf_counter())
    return left


def _check(doing):
    if _left() <= 0:
        raise TimeUp(f"the {TIME_BUDGET_S:g} s time limit was hit while {doing}")


def _why(exc):
    text = " ".join(str(exc).split())
    for noise in ("class ", "Standard_", "StdFail_"):
        text = text.replace(noise, "")
    return text or type(exc).__name__


def split_long_edges(faces, fuzzy=1e-6):
    """(faces, number of split points): `faces` with every B-spline boundary edge of more than
    EDGE_KNOTS knots split into pieces of at most that many (shared edges are split once).

    `Shape.Volume`, `Face.Area` and the centre of mass integrate a face at a fixed number of points
    along its boundary; one 200-knot edge made the thickened Porsche rear plane 9 % too big (BUG-287).
    On pieces of <= 8 knots they agree with the adaptive integration to 2e-6. Returns the input
    unchanged when no edge is long or the split cannot be done.
    """
    _, Part = _foamcad()
    verts, seen = [], set()
    for f in faces:
        for e in f.Edges:
            if e.hashCode() in seen or e.Degenerated or e.Curve.TypeId != "Part::GeomBSplineCurve":
                continue
            seen.add(e.hashCode())
            knots = [k for k in e.Curve.getKnots() if e.FirstParameter < k < e.LastParameter]
            pieces = -(-len(knots) // EDGE_KNOTS)
            for i in range(1, pieces):
                verts.append(Part.Vertex(e.valueAt(e.FirstParameter + (e.LastParameter - e.FirstParameter) * i / pieces)))
    if not verts:
        return list(faces), 0
    try:
        _, mapping = faces[0].generalFuse(list(faces[1:]) + verts, fuzzy)
        out = [mapping[i][0] for i in range(len(faces))]
    except Exception:  # noqa: BLE001 - keep the faces as given
        return list(faces), 0
    if len(out) != len(faces) or not all(o.isValid() for o in out):
        return list(faces), 0
    return out, len(verts)


# ------------------------------------------------------------------ wedges


def _stations(edge, count):
    return [edge.valueAt(edge.FirstParameter + (edge.LastParameter - edge.FirstParameter) * k / (count - 1))
            for k in range(count)]


def _angle(a, b):
    return math.acos(max(-1.0, min(1.0, a.dot(b))))


def sector_volume(f1, f2, edge, d, count=5, bound=True):
    """Estimated volume of the wedge (convex edge) or of the overlap of the two slabs (concave edge).

    With `bound` it is an upper bound (a wide angle uses the tangent triangle); without it the circular sector."""
    su = _su()
    mean = sum(_angle(su._normal(f1, p), su._normal(f2, p)) for p in _stations(edge, count)) / count
    r = abs(d)
    return r * r * edge.Length * (mean / 2.0 if mean < 1.0 or not bound else math.tan(min(mean, 3.0) / 2.0))


def _gap(f1, f2, edge, d, count=9):
    """Largest width (mm) of the gap between the slab walls of f1 and f2 along `edge`."""
    su = _su()
    return abs(d) * max(_angle(su._normal(f1, p), su._normal(f2, p)) for p in _stations(edge, count))


def wedge(f1, f2, edge, d, stations, tolerance):
    """The sector solid of radius |d| around `edge` from f1's normal to f2's, or None when the
    gap between the two slab walls is narrower than SKIP_GAP_MM along the whole edge."""
    FoamApp, Part = _foamcad()
    su = _su()
    s = 1.0 if d > 0 else -1.0
    r = abs(d)
    # a short edge needs few stations: its normals hardly turn along it
    stations = max(2, min(stations, int(edge.Length / (0.25 * r)) + 2))
    pts = _stations(edge, stations)
    ends = []
    theta = 0.0
    for p in pts:
        n1, n2 = su._normal(f1, p) * s, su._normal(f2, p) * s
        mid = n1 + n2
        if mid.Length < 1e-9:
            raise su.SurfaceUtilityError("the faces fold back onto each other at a shared edge")
        mid.normalize()
        ends.append((p, n1, mid, n2))
        theta = max(theta, _angle(n1, n2))
    if r * theta < SKIP_GAP_MM:
        return None
    chord = r * (1.0 - math.cos(theta / 2.0)) <= CHORD_SHARE * tolerance

    def profile(p, n1, mid, n2):
        a, b, c = p + n1 * r, p + mid * r, p + n2 * r
        if chord:
            return Part.makePolygon([p, a, c, p])
        return Part.Wire([Part.LineSegment(p, a).toShape(), Part.Arc(a, b, c).toShape(),
                          Part.LineSegment(c, p).toShape()])

    planar = (edge.Curve.TypeId == "Part::GeomLine" and f1.Surface.TypeId == "Part::GeomPlane"
              and f2.Surface.TypeId == "Part::GeomPlane")
    if planar:  # constant normals: the sector is an exact prism
        return Part.Face(profile(*ends[0])).extrude(pts[-1] - pts[0])
    return Part.makeLoft([profile(*e) for e in ends], True, False)


# ------------------------------------------------------------------ vertex blends


def _vkey(vertex):
    return vertex.hashCode()


def _rings(faces, gaps):
    """[(vertex point, d, [face index...] in ring order)] where the convex gap edges of one
    side close into a single ring of >= 3 faces and no other selected face touches the vertex."""
    at_vertex = {}
    for i, f in enumerate(faces):
        for v in f.Vertexes:
            at_vertex.setdefault(_vkey(v), (v.Point, set()))[1].add(i)
    out = []
    by_side = {}
    for i, j, e, d in gaps:
        by_side.setdefault(d, []).append((i, j, e))
    for d, items in by_side.items():
        incident = {}
        for i, j, e in items:
            for v in e.Vertexes:
                incident.setdefault(_vkey(v), []).append((i, j))
        for key, pairs in incident.items():
            if len(pairs) < 3:
                continue
            point, around = at_vertex.get(key, (None, set()))
            nodes = {n for pair in pairs for n in pair}
            if point is None or nodes != around or len(nodes) != len(pairs):
                continue
            adj = {n: [] for n in nodes}
            for i, j in pairs:
                adj[i].append(j)
                adj[j].append(i)
            if any(len(v) != 2 for v in adj.values()):
                continue
            ring = [min(nodes)]
            prev = None
            while True:
                nxt = [n for n in adj[ring[-1]] if n != prev]
                step = nxt[0]
                if step == ring[0]:
                    break
                prev = ring[-1]
                ring.append(step)
                if len(ring) > len(nodes):
                    break
            if len(ring) == len(nodes):
                out.append((point, d, ring))
    return out


def _distinct(normals):
    """`normals` without consecutive (cyclic) near-duplicates."""
    out = []
    for n in normals:
        if not out or _angle(out[-1], n) > SAME_NORMAL:
            out.append(n)
    while len(out) > 1 and _angle(out[-1], out[0]) <= SAME_NORMAL:
        out.pop()
    return out


def _cone(point, normals, r):
    """The convex pyramid from `point` along `normals` (a closed ring), reaching 4r, or None when
    the ring of normals is not convex."""
    FoamApp, Part = _foamcad()
    k = len(normals)
    mean = FoamApp.Vector()
    for n in normals:
        mean += n
    if mean.Length < 1e-6:
        return None
    mean.normalize()
    sign = 0.0
    for i in range(k):
        sign += normals[i].cross(normals[(i + 1) % k]).dot(mean)
    if abs(sign) < 1e-9:
        return None
    sign = 1.0 if sign > 0 else -1.0
    for i in range(k):
        m = normals[i].cross(normals[(i + 1) % k]) * sign
        if m.dot(mean) <= 0 or any(m.dot(n) < -1e-9 for n in normals):
            return None
    far = [point + n * (4.0 * r) for n in normals]
    centre = point + mean * (4.0 * r)
    tri = []
    for i in range(k):
        a, b = far[i], far[(i + 1) % k]
        tri.append([point, a, b])
        tri.append([centre, b, a])
    comp = Part.Compound([Part.Face(Part.makePolygon(t + [t[0]])) for t in tri])
    comp.sewShape()
    shells = comp.Shells
    if len(shells) != 1:
        return None
    solid = solid_from_shell(shells[0])
    if solid.Volume < 0:
        solid.reverse()
    return solid


def vertex_blend(point, normals, d):
    """The spherical sector of radius |d| around `point` within the cone of `normals`, or None
    (also when the ring is degenerate: fewer than three distinct normals)."""
    FoamApp, Part = _foamcad()
    normals = _distinct(normals)
    if len(normals) < 3:
        return None
    r = abs(d)
    cone = _cone(point, normals, r)
    if cone is None:
        return None
    mean = FoamApp.Vector()
    for n in normals:
        mean += n
    mean.normalize()
    piece = Part.makeSphere(r, point, mean * -1.0).common(cone)
    if piece.isNull() or not piece.Solids or piece.Volume <= 0:
        return None
    return piece.Solids[0]


# ------------------------------------------------------------------ verification


def _grid(face, n):
    u0, u1, v0, v1 = face.ParameterRange
    out = []
    for i in range(n):
        for j in range(n):
            u = u0 + (u1 - u0) * (i + 0.5) / n
            v = v0 + (v1 - v0) * (j + 0.5) / n
            if face.isPartOfDomain(u, v):
                out.append((face.Surface.value(u, v), face.Surface.normal(u, v)))
    return out


def _face_samples(face, first=3):
    for n in (first, 8, 24):
        out = _grid(face, n)
        if out:
            return out
    return []


def _on_wall(p, nrm, source, top, tolerance):
    """True when the surface at `p` (normal `nrm`) is a wall a slab builds along the normal of a source
    face over one of its edges: a face whose nearest point q to `p` lies on its boundary, within the
    largest offset, with the surface normal across that face's normal at q.  At a concave crease the
    nearest face of the whole source can be another one a hair away, so the normal test alone takes such
    a wall for far skin."""
    _, Part = _foamcad()
    su = _su()
    vertex = Part.Vertex(p)
    n = nrm * (1.0 / nrm.Length)
    for f in source.Faces:
        d, sols, _ = f.distToShape(vertex)
        if d > top + tolerance:
            continue
        q = sols[0][0]
        try:
            nf = su._normal(f, q)
        except Exception:  # noqa: BLE001 - a singular point has no normal
            continue
        v = p - q
        # the surface runs across the face's normal, p lies along that normal from the edge point q
        if abs(n.dot(nf)) < 0.2 and v.cross(nf).Length <= 0.03 * max(v.Length, 1e-12)                 and Part.Compound(f.Edges).distToShape(Part.Vertex(q))[0] < 1e-4:
            return True
    return False


def check_skin(result, source, dists, tolerance):
    """(far sample count, largest error): the surface of `result` must not lie farther than the
    largest offset from `source`, and every surface facing away from the source (its normal along
    the line to the nearest source point) must lie at an offset distance.  Surfaces along the
    normals (walls) are not far skin and only face the bound."""
    _, Part = _foamcad()
    offs = [abs(d) for d in dists]
    top = max(offs)
    first = 3 if len(result.Faces) <= 120 else 1
    far, worst = 0, 0.0
    for f in result.Faces:
        for p, nrm in _face_samples(f, first):
            dist, sols, _ = source.distToShape(Part.Vertex(p))
            if dist < 1e-6:
                continue  # the source side itself
            worst = max(worst, dist - top)
            g = (p - sols[0][0]) * (1.0 / dist)
            if nrm.Length > 1e-12 and abs(nrm.dot(g)) / nrm.Length > 0.5:
                if min(abs(dist - o) for o in offs) > tolerance and _on_wall(p, nrm, source, top, tolerance):
                    continue  # a wall along a normal, next to another face of a concave crease
                far += 1
                worst = max(worst, min(abs(dist - o) for o in offs))
    for v in result.Vertexes:
        worst = max(worst, source.distToShape(Part.Vertex(v.Point))[0] - top)  # a mitred corner pokes out here
    return far, worst


def check_corners(result, faces, dists, ring_points, budget=CORNER_BUDGET_S):
    """(missing, tested): corner sample points -- 0.9 of the offset out from a source vertex of
    >= 3 faces, inside the cone of the face normals there, nearest to that vertex -- that are not
    inside `result`.  Vertices that should have a blend are tested first; the test stops after
    `budget` seconds (a point test on a freeform solid takes 0.1-1 s)."""
    FoamApp, Part = _foamcad()
    su = _su()
    at = {}
    for i, f in enumerate(faces):
        for v in f.Vertexes:
            at.setdefault(_vkey(v), (v.Point, []))[1].append(i)
    todo = []
    for key, (point, idx) in at.items():
        if len(idx) >= 3:
            todo.append((0 if any((point - q).Length < 1e-6 for q in ring_points) else 1, key, point, idx))
    todo.sort(key=lambda x: (x[0], x[1]))
    missing = tested = 0
    t0 = clock()
    for _, _, point, idx in todo:
        try:
            base = [su._normal(faces[i], point) for i in idx]
        except Exception:  # noqa: BLE001 - a singular point has no normal to test
            continue
        local = Part.Compound([faces[i] for i in idx])
        for d in dists:
            r = abs(d)
            ns = _distinct([n * (1.0 if d > 0 else -1.0) for n in base])
            if len(ns) < 3:
                continue
            total = FoamApp.Vector()
            for n in ns:
                total += n
            for u in [total] + [ns[a] + ns[(a + 1) % len(ns)] for a in range(len(ns))]:
                if clock() - t0 > min(budget, max(_left(), 0.0)):
                    return missing, tested
                if u.Length < 1e-6:
                    continue
                x = point + u * (0.9 * r / u.Length)
                if local.distToShape(Part.Vertex(x))[0] < 0.9 * r - 1e-6:
                    continue  # the nearest point is not the vertex: not a corner sample
                tested += 1
                if not contains(result, x, 1e-6, True):
                    missing += 1
    return missing, tested


def reliable_volume(solid):
    """(volume, raw Shape.Volume): the adaptive integration, which is right where `Shape.Volume` is not."""
    raw = float(solid.Volume)
    try:
        from .volume import volume  # noqa: PLC0415
        return float(volume(solid)), raw
    except Exception:  # noqa: BLE001 - keep the raw figure when the adaptive one cannot run
        return raw, raw


class Plan:
    """The parts of one attempt and what is known about the volume they should make."""

    def __init__(self):
        self.slabs, self.wedges, self.blends = [], [], []
        self.extra = 0.0               # estimated volume of wedges left out or failed: may be missing from the parts
        self.overlap_exact = 0.0       # volume shared by two slabs at a concave edge (computed)
        self.overlap_estimated = 0.0   # the same, estimated for the small ones
        self.rings = []                # points that should have a vertex blend
        self.failures = []             # why a wedge or blend could not be built
        self.gaps = 0
        self.skipped = 0               # wedges left out because the gap is within the tolerance
        self.quick = False             # wedges and blends not built: the volume of the wedges is estimated
        self.wedge_estimate = 0.0
        self._volumes = {}

    def volume_of(self, shape):
        key = id(shape)
        if key not in self._volumes:
            # a quick plan only brackets the volume to 1 %: Shape.Volume is enough for slabs on split edges
            # (it agrees with the adaptive integration to 2e-6, which costs 0.17 s a slab)
            vol = float(shape.Volume) if self.quick else reliable_volume(shape)[0]
            self._volumes[key] = (shape, vol)  # the shape is kept: id() stays unique
        return self._volumes[key][1]

    @property
    def parts(self):
        return self.slabs + self.wedges + self.blends


def _verified(plan, result, source, faces, dists, tolerance, skin=None):
    """(solid, stats) when `result` passes every check, else (None, reason).  `skin` is the (far, error) of
    check_skin when the caller has already measured it."""
    if result is None or result.isNull():
        return None, "no shape"
    solids = result.Solids
    if not result.isValid() or len(solids) != 1:
        return None, f"{len(solids)} solid(s), valid: {result.isValid()}"
    solid = solids[0]
    if len(solid.Shells) != 1:
        return None, f"{len(solid.Shells)} shells (an enclosed void)"
    parts = plan.parts
    _check("checking the volume")
    agree = QUICK_AGREEMENT if plan.quick else VOLUME_AGREEMENT

    def bracket(got, total):
        nominal = total + plan.wedge_estimate - plan.overlap_exact - plan.overlap_estimated
        return nominal, nominal * (1.0 - agree), (total + plan.wedge_estimate + plan.extra) * (1.0 + agree)

    with _Stage("volume"):
        # Shape.Volume of the result and its parts is 2e-6 right on edges split to <= 8 knots and costs a few
        # ms; the adaptive integration costs 0.2-8 s a shape.  If the cheap figures already agree to the
        # bound the result has the volume of its parts; if they do not, the adaptive ones decide.
        nominal, low, high = bracket(0.0, sum(float(p.Volume) for p in parts))
        got = float(solid.Volume)
        if not low <= got <= high:
            got = reliable_volume(solid)[0]
            nominal, low, high = bracket(got, sum(plan.volume_of(p) for p in parts))
        total = nominal + plan.overlap_exact + plan.overlap_estimated - plan.wedge_estimate
    if not low <= got <= high:
        return None, (f"the volume {got:.6g} mm3 is not the volume of its parts ({nominal:.6g} mm3, "
                      f"allowed {low:.6g} to {high:.6g}): a part was lost or doubled")
    measured = got
    if plan.quick and not plan.rings and abs(got - nominal) > REPORT_AGREEMENT * nominal:
        # inside the bound, but the adaptive volume of a solid of offset surfaces is up to 0.3 % low: with no
        # corner blend missing from the parts, report the volume of the parts
        got = nominal
    _check("checking the far skin")
    if skin is None:
        with _Stage("skin"):
            skin = check_skin(result, source, dists, tolerance)
    far, err = skin
    if err > tolerance:
        return None, f"the far skin is {err:.4g} mm off the thickness"
    with _Stage("corners"):
        missing, tested = check_corners(result, faces, dists, plan.rings)
    if missing:
        return None, f"{missing} of {tested} corner points are missing from the solid (no vertex blend)"
    return solid, {"far_faces": far, "far_skin_error_mm": err, "parts_volume_mm3": total,
                   "corner_points_tested": tested, "measured_volume_mm3": measured,
                   "volume_override": got if got != measured else None,
                   "volume_basis": "parts" if got != measured else "measured"}


# ------------------------------------------------------------------ plans and routes


def _plan(faces, shared, dists, stations, tolerance, quick=False):
    su = _su()
    plan = Plan()
    plan.quick = quick
    # makeOffsetShape can leave its input face in a state that corrupts later booleans: use copies
    plan.slabs = [su._slab(f.copy(), d) for d in dists for f in faces]
    gaps, concave = [], []
    for d in dists:
        for i, j, e in shared:
            if su._convex(faces[i], faces[j], e, d):
                gaps.append((i, j, e, d))
            else:
                est = sector_volume(faces[i], faces[j], e, d)
                if est > 0.0:
                    concave.append((i, j, d, est))
    plan.gaps = len(gaps)
    for i, j, e, d in gaps:
        _check("building the edge wedges")
        if quick:
            plan.wedge_estimate += sector_volume(faces[i], faces[j], e, d, bound=False)
            continue
        try:
            w = wedge(faces[i], faces[j], e, d, stations, tolerance)
        except su.SurfaceUtilityError:
            raise
        except Exception as exc:  # noqa: BLE001 - OCCT raises plain messages from lofts
            if _gap(faces[i], faces[j], e, d) <= tolerance:
                plan.skipped += 1  # the two walls are within the tolerance of each other: no gap to fill
                plan.extra += sector_volume(faces[i], faces[j], e, d)
                continue
            plan.failures.append(f"the wedge on the edge shared by faces {i + 1} and {j + 1} "
                                 f"({e.Length:.3g} mm) could not be built ({_why(exc)})")
            plan.extra += sector_volume(faces[i], faces[j], e, d)
            continue
        if w is None:
            plan.extra += sector_volume(faces[i], faces[j], e, d)  # the walls coincide: nothing to add
        else:
            plan.wedges.append(w)
    for point, d, ring in _rings(faces, gaps):
        sign = 1.0 if d > 0 else -1.0
        try:
            normals = [su._normal(faces[i], point) * sign for i in ring]
            b = None if quick else vertex_blend(point, normals, d)
        except Exception as exc:  # noqa: BLE001
            normals, b = [], None
            plan.failures.append(f"the corner blend at ({point.x:.4g}, {point.y:.4g}, {point.z:.4g}) "
                                 f"could not be built ({_why(exc)})")
        if b is not None:
            plan.blends.append(b)
            plan.rings.append(point)
        elif len(_distinct(normals)) >= 3:
            plan.rings.append(point)
    # overlaps of the slabs at concave edges: exact for the largest, estimated for the rest
    n = len(faces)
    total = sum(plan.volume_of(p) for p in plan.slabs) if concave else 0.0
    exact = 0
    for i, j, d, est in sorted(concave, key=lambda x: -x[3]):
        if est > 1e-6 * total and exact < EXACT_OVERLAPS and not _left() < 5.0:
            k = dists.index(d)
            try:
                common = plan.slabs[k * n + i].common(plan.slabs[k * n + j])
                plan.overlap_exact += max(0.0, reliable_volume(common)[0]) if common.Solids else 0.0
                exact += 1
                continue
            except Exception:  # noqa: BLE001 - fall back to the estimate
                pass
        plan.overlap_estimated += est
    # a solid across the source: the slab of one face on one side can meet the slab of its neighbour on the
    # other side (a curved edge: 2.4 mm3 each on the 3 mm curved L); they overlap where the parts are summed
    if len(dists) == 2 and not quick:
        k0, k1 = 0, 1
        for i, j, _ in shared:
            for a_, b_ in ((k0 * n + i, k1 * n + j), (k1 * n + i, k0 * n + j)):
                if _left() < 5.0 or not plan.slabs[a_].BoundBox.intersect(plan.slabs[b_].BoundBox):
                    continue
                try:
                    common = plan.slabs[a_].common(plan.slabs[b_])
                    plan.overlap_exact += max(0.0, reliable_volume(common)[0]) if common.Solids else 0.0
                except Exception:  # noqa: BLE001 - an overlap that cannot be measured is left out
                    pass
    return plan


def _slab_route(faces, source, dists, shared, tolerance):
    su = _su()
    last = None
    cache = {}
    for fuzzy, stations in LADDER:
        _check("fusing the slabs and wedges")
        try:
            if stations not in cache:
                with _Stage("parts%d" % stations):
                    cache[stations] = _plan(faces, shared, dists, stations, tolerance)
            plan = cache[stations]
        except TimeUp:
            raise
        except su.SurfaceUtilityError:
            raise
        except Exception as exc:  # noqa: BLE001
            last = f"building the slabs failed ({_why(exc)})"
            continue
        if plan.failures:
            last = plan.failures[0] + (f" (+{len(plan.failures) - 1} more)" if len(plan.failures) > 1 else "")
            continue
        if plan.gaps == 0 and stations > LADDER[0][1]:
            continue
        parts = plan.parts
        if len(parts) == 1:
            result = parts[0]
        else:
            if 0.3 * len(parts) > _left():  # a fuse of this size cannot finish in the time left: do not start it
                raise TimeUp(f"the {TIME_BUDGET_S:g} s time limit was hit before fusing {len(parts)} parts")
            try:
                with _Stage("fuse%g" % fuzzy):
                    fused = parts[0].multiFuse(parts[1:], fuzzy) if fuzzy else parts[0].multiFuse(parts[1:])
                    result = fused.removeSplitter()
            except Exception as exc:  # noqa: BLE001 - a failed fuse tries the next rung
                last = f"fusing {len(parts)} parts failed ({_why(exc)})"
                continue
        solid, info = _verified(plan, result, source, faces, dists, tolerance)
        if solid is None:
            last = info
            continue
        info.update({"method": "slabs_and_wedges", "wedges": len(plan.wedges), "vertex_blends": len(plan.blends), "wedges_skipped": plan.skipped,
                     "stations": stations if plan.gaps else None, "fuzzy": fuzzy})
        return solid, info
    raise ThickenFailed(f"slabs and wedges: {last}")


def _thick_route(faces, shared, source, dists, tolerance):
    _, Part = _foamcad()
    shell = Part.Shell(Part.Compound(faces).copy().Faces)  # a copy: the offset may corrupt its input
    # a solid across the source (offsets on both sides) is the thick solid of the shell moved to the
    # lower skin: one operation, no fuse of two solids glued along the whole source
    steps = [(dists[0], shell)] if len(dists) == 1 else [(min(dists), shell), (max(dists) - min(dists), None)]
    result, last = None, None
    for d, base in steps:
        made = None
        fill = len(dists) == 1 or base is None
        if base is None:
            base = result
        for tol in (tolerance, tolerance * 10.0):
            _check("offsetting the skin")
            try:
                with _Stage("thick%g" % d):
                    made = base.copy().makeOffsetShape(d, tol, False, False, 0, 0, fill)  # BUG-298: retried
            except Exception as exc:  # noqa: BLE001 - OCCT reports a failed offset by raising
                last, made = _why(exc), None
                continue
            if fill and not made.isNull() and made.isValid():
                made = as_solid(made) or made  # a face with a pole comes back as a closed shell (BUG-308)
            ok = len(made.Solids) == 1 if fill else (not made.isNull() and len(made.Faces) > 0)
            if made.isNull() or not made.isValid() or not ok:
                last, made = "no valid solid" if fill else "no valid surface", None
                continue
            break
        if made is None:
            raise ThickenFailed(f"one-piece offset, side {d + 0.0:g} mm: {last}")
        result = made.Solids[0] if fill else made
    # the far skin first: a thick solid that misses it (airliner, 0.05 mm off) is refused without the 1-5 s of
    # reference parts that only the volume check needs
    if result.isValid() and len(result.Solids) == 1:
        with _Stage("skin"):
            skin = check_skin(result, source, dists, tolerance)
        if skin[1] > tolerance:
            raise ThickenFailed(f"one-piece offset: the far skin is {skin[1]:.4g} mm off the thickness")
    else:
        skin = None
    try:
        with _Stage("reference parts"):
            plan = _plan(faces, shared, dists, LADDER[0][1], tolerance, quick=True)
    except TimeUp:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ThickenFailed(f"one-piece offset: the reference parts for the check could not be built ({_why(exc)})")
    solid, info = _verified(plan, result, source, faces, dists, tolerance, skin)
    if solid is None:
        raise ThickenFailed(f"one-piece offset: {info}")
    info.update({"method": "thick_solid", "wedges": len(plan.wedges), "vertex_blends": len(plan.blends),
                 "stations": None, "fuzzy": 0.0})
    return solid, info


def _capped_solid(faces):
    """(solid, caps): the sewn skin closed by a planar face on every free-edge loop, as an outward solid."""
    _, Part = _foamcad()
    shell = Part.Shell(Part.Compound(faces).copy().Faces)
    free = [e for e in shell.Edges if len(shell.ancestorsOfType(e, Part.Face)) == 1]
    if not free:
        raise ThickenFailed("closed shell: the skin has no free edge to close")
    caps = []
    for loop in Part.sortEdges(free):
        wire = Part.Wire(loop)
        if not wire.isClosed():
            raise ThickenFailed("closed shell: a free-edge loop is not closed")
        cap = Part.Face(wire)
        if cap.isNull() or not cap.isValid():
            raise ThickenFailed("closed shell: a free-edge loop has no cap face")
        plane = cap.Surface
        if not hasattr(plane, "Axis") or "Plane" not in type(plane).__name__:
            raise ThickenFailed("closed shell: a free-edge loop is not planar, so it cannot be capped")
        caps.append(cap)
    closed = Part.Compound(shell.Faces + caps)
    closed.sewShape(1e-6)  # a cap does not always share its edges with the skin: sew them
    if len(closed.Shells) != 1 or not closed.Shells[0].isClosed():
        raise ThickenFailed("closed shell: the skin and its caps do not sew into one closed shell")
    solid = Part.Solid(closed.Shells[0])
    if not solid.isValid():
        solid.fix(1e-6, 1e-6, 1e-6)  # a sewn solid can be flagged invalid until its orientation is fixed
    if solid.Volume < 0:
        solid.reverse()
    if not solid.isValid():
        raise ThickenFailed("closed shell: the capped skin is not a valid solid")
    return solid, caps


def _closed_route(faces, shared, source, dists, tolerance):
    """Last resort on the whole shell: close the skin with planar caps, offset the closed solid by
    the end distances (a solid offsets where an open shell does not), and trim what the caps' walls
    added.  Its result is held to the same checks as the other routes."""
    FoamApp, Part = _foamcad()
    su = _su()
    _check("closing the skin")
    with _Stage("closed cap"):
        solid, caps = _capped_solid(faces)
    f0 = faces[0]
    point = f0.valueAt(*[sum(r) / 2.0 for r in (f0.ParameterRange[:2], f0.ParameterRange[2:])])
    normal = su._normal(f0, point)
    outward = 1.0 if not contains(solid, point + normal * (2.0 * tolerance), 1e-9, False) else -1.0
    ends = sorted(set([0.0] + [d * outward for d in dists]))
    lo, hi = ends[0], ends[-1]

    def off(e):
        if e == 0.0:
            return solid
        why = "no valid solid"
        for tol in (tolerance, tolerance * 10.0):
            _check("offsetting the closed shell")
            try:
                with _Stage("closed offset%g" % e):
                    made = solid.copy().makeOffsetShape(e, tol, False, False, 0, 0, False)
                if made.Solids and made.isValid():
                    return made.Solids[0]
            except Exception as exc:  # noqa: BLE001 - OCCT reports a failed offset by raising
                why = _why(exc)
        raise ThickenFailed(f"closed shell: the closed skin cannot be offset by {e:g} mm ({why})")

    def trim(band, grown):
        for cap in caps:
            _check("trimming the caps")
            c = cap.CenterOfMass
            n = cap.normalAt(*cap.Surface.parameter(c))
            if contains(solid, c + n * (2.0 * tolerance), 1e-9, False):
                n = n * -1.0  # outward from the capped solid
            for k in (hi, lo):
                if k == 0.0:
                    continue
                # the wall the offset adds at the cap: the cap grown (outward offset) or shrunk (inward
                # offset) by the distance, as a prism of that height; the skin's own walls stay.  The
                # plain cap (variant 2) is exact where the skin ends square to the cap
                try:
                    area = cap.makeOffset2D(k, 0, False, False, False).Faces if grown else [cap]
                except Exception:  # noqa: BLE001 - a cap that vanishes when shrunk has no inner wall
                    continue
                for g in area:
                    band = band.cut(g.extrude(n * (1.01 * k)))
        return band.removeSplitter()

    with _Stage("closed band"):
        whole = off(hi).cut(off(lo))
        band = None
        for grown in (True, False):
            band = trim(whole, grown)
            if band.isValid() and len(band.Solids) == 1:
                break
    try:
        with _Stage("reference parts"):
            plan = _plan(faces, shared, dists, LADDER[0][1], tolerance, quick=True)
    except TimeUp:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ThickenFailed(f"closed shell: the reference parts for the check could not be built ({_why(exc)})")
    result, info = _verified(plan, band, source, faces, dists, tolerance)
    if result is None:
        raise ThickenFailed(f"closed shell: {info}")
    info.update({"method": "closed_shell", "wedges": len(plan.wedges), "vertex_blends": len(plan.blends),
                 "stations": None, "fuzzy": 0.0})
    return result, info


#: Volume agreement of the two fused halves with the volumes of the halves (the halves are verified alone).
HALVES_AGREEMENT = 5e-4
#: CPU seconds for a solid across the source: two one-sided builds and a fuse.
STRADDLE_BUDGET_S = 60.0


def _straddles(dists):
    return len(dists) == 2 and min(dists) < 0.0 < max(dists)


def _halves_route(faces, shared, source, dists, tolerance):
    """A solid across the source as the fuse of its two one-sided halves (each built and verified alone).

    The thick solid across the source offsets the shell to the lower skin and then fills; near a tight
    radius that first offset is a surface OCCT approximates (airliner skin, 0.25 mm each side with a
    0.28 mm radius: 0.05 mm off) while each one-sided thick solid is right.  The halves share the source
    faces, so their fuse is one solid with no inner face."""
    halves = []
    for d in sorted(dists, reverse=True):
        _check("building the half on one side")
        try:
            halves.append(_run(faces, shared, [d], tolerance, min(TIME_BUDGET_S, _left()), False))
        except TimeUp:
            raise
        except ThickenFailed as exc:
            raise ThickenFailed(f"the half at {d + 0.0:g} mm: {exc}") from None
    (a, ia), (b, ib) = halves
    last = None
    for fuzzy in (0.0, 1e-4):
        _check("fusing the halves")
        try:
            with _Stage("fuse halves%g" % fuzzy):
                fused = a.fuse(b, fuzzy) if fuzzy else a.fuse(b)
                fused = fused.removeSplitter()
        except Exception as exc:  # noqa: BLE001 - OCCT raises plain messages
            last = f"fusing the halves failed ({_why(exc)})"
            continue
        if fused.isNull() or not fused.isValid() or len(fused.Solids) != 1 or len(fused.Solids[0].Shells) != 1:
            last = (f"the fuse of the halves is {len(fused.Solids)} solid(s), valid: {fused.isValid()}")
            continue
        solid = fused.Solids[0]
        _check("checking the volume of the halves")
        with _Stage("halves volume"):
            # the cheap figures first (Shape.Volume, a few ms, right on split edges), the adaptive ones only if
            # they disagree (0.2-8 s a shape)
            va, vb, got = float(a.Volume), float(b.Volume), float(solid.Volume)
            raw = got
            if abs(got - (va + vb)) > HALVES_AGREEMENT * (va + vb):
                va, vb = reliable_volume(a)[0], reliable_volume(b)[0]
                got, raw = reliable_volume(solid)
        if abs(got - (va + vb)) > HALVES_AGREEMENT * (va + vb):
            last = (f"the volume {got:.6g} mm3 is not the sum of the halves ({va + vb:.6g} mm3): "
                    "a part was lost or doubled")
            continue
        _check("checking the far skin")
        with _Stage("skin"):
            far, err = check_skin(solid, source, dists, tolerance)
        if err > tolerance:
            last = f"the far skin is {err:.4g} mm off the thickness"
            continue
        return solid, {"far_faces": far, "far_skin_error_mm": err, "method": "halves_fused",
                       "wedges": ia["wedges"] + ib["wedges"], "vertex_blends": ia["vertex_blends"] + ib["vertex_blends"],
                       "stations": None, "fuzzy": fuzzy, "half_methods": [ia["method"], ib["method"]],
                       "measured": (got, raw) if got != raw else None}
    raise ThickenFailed(f"fused halves: {last}")


def thicken_faces(faces, shared, dists, tolerance):
    """(solid, stats) for the oriented, connected `faces`; raises ThickenFailed listing every attempt.

    The routes share one CPU-time budget of TIME_BUDGET_S (STRADDLE_BUDGET_S for a solid across the
    source, which is two builds and a fuse; a wall-clock cap of WALL_CAP_FACTOR times that ends a hung call): each gets a cumulative share of it, so a slow one cannot
    starve the next, and a skin nothing verifies within it is refused as a time-out."""
    del _TIMINGS[:]
    budget = (STRADDLE_BUDGET_S if _straddles(dists) else TIME_BUDGET_S) * _SCALE[0]
    from .occt_threads import load_limited  # noqa: PLC0415

    # BUG-2267: on a busy machine OCCT's full-width parallel loops burn spin-wait CPU that `clock()` counts, so the
    # CPU budget ran out on a skin that thickens in a few seconds idle; a busy machine gets fewer workers (BUG-1594)
    with load_limited():
        return _run(faces, shared, dists, tolerance, budget, True)


def _run(faces, shared, dists, tolerance, budget, halves):
    _, Part = _foamcad()
    source = Part.Compound(faces)
    tried = []
    outer = _DEADLINE[0]
    outer_wall = _WALL[0]
    if outer_wall is None:
        _WALL[0] = time.perf_counter() + WALL_CAP_FACTOR * budget
    t0 = time.perf_counter()
    c0 = clock()
    thick = lambda: _thick_route(faces, shared, source, dists, tolerance)  # noqa: E731
    slabs = lambda: _slab_route(faces, source, dists, shared, tolerance)  # noqa: E731
    closed = lambda: _closed_route(faces, shared, source, dists, tolerance)  # noqa: E731
    both = lambda: _halves_route(faces, shared, source, dists, tolerance)  # noqa: E731
    big = len(faces) >= THICK_SOLID_FROM_FACES
    if halves and _straddles(dists):
        routes = ([(thick, 0.2), (both, 0.7), (slabs, 0.85), (closed, 1.0)] if big
                  else [(slabs, 0.4), (thick, 0.5), (both, 0.9), (closed, 1.0)])
    elif big:
        routes = [(thick, 0.75), (slabs, 0.85), (closed, 1.0)]
    else:
        routes = [(slabs, 0.8), (thick, 0.9), (closed, 1.0)]
    timed_out = False
    try:
        for run, share in routes:
            t1 = time.perf_counter()
            _DEADLINE[0] = c0 + share * budget
            if outer is not None:
                _DEADLINE[0] = min(_DEADLINE[0], outer)
            try:
                solid, info = run()
            except TimeUp as exc:
                timed_out = True
                tried.append(str(exc))
                continue
            except ThickenFailed as exc:
                tried.append(str(exc))
                continue
            except Exception as exc:  # noqa: BLE001 - a route that crashes in OCCT is one more failed attempt
                tried.append(f"a route failed ({_why(exc)})")
                continue
            _DEADLINE[0] = outer
            _WALL[0] = outer_wall
            measured = info.pop("measured", None)  # the halves route has the volume already
            volume, raw = measured or reliable_volume(solid)
            if info.get("volume_override") is not None:
                volume = info["volume_override"]
            info.update({"volume_mm3": volume, "raw_volume_mm3": raw,
                         "route_seconds": round(time.perf_counter() - t1, 3),
                         "total_seconds": round(time.perf_counter() - t0, 3), "tried": tried,
                         "timings": list(_TIMINGS)})
            return solid, info
    finally:
        _DEADLINE[0] = outer
        _WALL[0] = outer_wall
    text = "no thickened solid verified (" + "; ".join(tried) + ")"
    advice = (" Thicken the skin in smaller groups of faces, or for a closed body use Solid > Thickness "
              "(CAD.SHELL)")
    if timed_out:
        raise TimeUp(f"{text}. The {budget:g} s time limit was hit before any route verified: the skin "
                     f"is too large or too freeform for the time allowed.{advice}")
    raise ThickenFailed(text + "." + advice)
