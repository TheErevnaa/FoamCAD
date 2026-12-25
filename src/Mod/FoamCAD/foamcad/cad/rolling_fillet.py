# SPDX-License-Identifier: LGPL-2.1-or-later
"""Rolling-ball fillet for concave edge loops OCCT's ChFi3d cannot blend (BUG-057).

A concave fillet of radius r is the material a ball of radius r cannot reach
when it rolls in the corner, touching the faces on both sides. OCCT's fillet
builder needs every face the blend touches to be one of the edge's two faces,
so it fails ("BRep_API: command not done") where the corner crosses a convex
edge: a propeller blade root that pokes through the hub's top rim, where the
ball rides over the rim edge itself, or round the vertical edges of the blade
root's end face.

Here the ball is traced instead. Each concave loop splits the faces it touches
into two sides, A and B; the ball centre (the spine) is where the distance to
A and to B are both r, followed by Newton steps along the A-B gradient cross
product. Distances are to the side's faces as a whole, so a convex edge in
the way (the hub rim) is a contact like any face. At each station the fill
section is the circular arc between the two contact points, closed through
the corner point a little inside the solid; the stations are lofted into a
solid and fused to the part. The arc radius is a hair larger than r, so the
fill meets each face at a small angle and the boolean is transversal, not a
tangent contact OCCT cannot resolve.

Only closed loops of concave edges are taken: an open chain has free ends
that need end caps, which ChFi3d handles where it handles anything.
"""

from __future__ import annotations

import math

from .face_links import listed, unrecorded

#: Fill arc radius = r * (1 + _OVERSIZE): the fill crosses each face at
#: about sqrt(2 * _OVERSIZE) rad (3.6 deg), far enough from tangent for the
#: boolean (2e-4, 1.1 deg, left self-intersections at r 0.3 on the propeller
#: root), and stands r * _OVERSIZE (0.6 um at r 0.3) off the true surface.
_OVERSIZE = 2e-3
#: The section's corner point is pushed this fraction of r into the solid.
_CORNER_DEPTH = 0.05
#: Most stations traced over the whole selection. The step is min(r / 2, 0.25 mm), so a tiny radius on a long loop
#: would trace (and loft) thousands of stations and look like a hang (W1 N9-06a). Each station costs about 0.4 s
#: (trace, section, loft and fuse; the prop root: 177 stations 44 s, 591 stations 98 s); 4000 per loop let r 0.02
#: on the prop root (3 x 1478 stations) run for well over 300 s, so every preview of the panel's default radius
#: hung (BUG-3230). 600 keeps the longest accepted fill near 100 s and refuses the rest at once, with the radius
#: that would work.
MAX_STATIONS = 600
#: What a station may cost at most, s (see MAX_STATIONS): the run limit of a fillet that comes to the ball (BUG-5050).
STATION_LIMIT_S = 0.4


class RollingBallError(Exception):
    """The rolling-ball construction cannot make this fillet; the message says why."""


def concave(shape, edge) -> bool | None:
    """True if `edge` of `shape` is concave (air angle < 180 deg), None if not a 2-face edge."""
    import Part  # noqa: PLC0415

    faces = shape.ancestorsOfType(edge, Part.Face)
    if len(faces) != 2:
        return None
    mid = (edge.FirstParameter + edge.LastParameter) / 2.0
    point = edge.valueAt(mid)
    first = faces[0]
    occurrence = next((e for e in first.Edges if e.isSame(edge)), None)
    if occurrence is None:
        return None
    tangent = occurrence.tangentAt(mid)
    if occurrence.Orientation == "Reversed":
        tangent = -tangent
    n1 = first.normalAt(*first.Surface.parameter(point))
    n2 = faces[1].normalAt(*faces[1].Surface.parameter(point))
    # Material lies left of the oriented boundary edge seen along the outward
    # normal; for a convex edge (n1 x n2) runs with the edge.
    return n1.cross(n2).dot(tangent) < 0.0


def _loops(shape, edges):
    """Split `edges` (Part.Edge of `shape`) into closed vertex-connected loops; None if any is open."""
    remaining = list(edges)
    loops = []
    while remaining:
        loop = [remaining.pop(0)]
        grew = True
        while grew:
            grew = False
            for edge in list(remaining):
                if any(v.isSame(w) for v in edge.Vertexes for w in (x for e in loop for x in e.Vertexes)):
                    loop.append(edge)
                    remaining.remove(edge)
                    grew = True
        # Closed: every vertex of the loop is shared by exactly two of its edges.
        counts = []
        for edge in loop:
            for vertex in edge.Vertexes:
                counts.append(sum(1 for e in loop for w in e.Vertexes if w.isSame(vertex)))
        if any(c != 2 for c in counts) and not (len(loop) == 1 and loop[0].isClosed()):
            return None
        loops.append(loop)
    return loops


def _sides(shape, loop):
    """The loop's two face sets (A, B): every loop edge has one face on each side."""
    import Part  # noqa: PLC0415

    index = {}

    def key(face):
        for k, f in index.items():
            if f.isSame(face):
                return k
        index[len(index)] = face
        return len(index) - 1

    pairs = []
    for edge in loop:
        faces = shape.ancestorsOfType(edge, Part.Face)
        pairs.append((key(faces[0]), key(faces[1])))
    colour = {pairs[0][0]: 0}
    changed = True
    while changed:
        changed = False
        for a, b in pairs:
            for x, y in ((a, b), (b, a)):
                if x in colour and y not in colour:
                    colour[y] = 1 - colour[x]
                    changed = True
                elif x in colour and colour[y] == colour[x]:
                    raise RollingBallError(
                        "the edges do not split their faces into two sides (a face lies on "
                        "both sides of the loop)")
    if len(colour) != len(index):
        raise RollingBallError("the loop's faces are not connected through its edges")
    side_a = [index[k] for k, c in colour.items() if c == 0]
    side_b = [index[k] for k, c in colour.items() if c == 1]
    return Part.makeCompound(side_a), Part.makeCompound(side_b)


def _closest(shape, point):
    import Part  # noqa: PLC0415

    dist, pairs, _info = shape.distToShape(Part.Vertex(point))
    return dist, pairs[0][0]


def _newton(side_a, side_b, centre, radius, iterations=12):
    """Move `centre` until it is `radius` from both sides; (centre, contact A, contact B, gA, gB)."""
    for _ in range(iterations):
        da, pa = _closest(side_a, centre)
        db, pb = _closest(side_b, centre)
        if da < 1e-9 or db < 1e-9:
            raise RollingBallError("the ball centre fell onto a face")
        ga, gb = (centre - pa) / da, (centre - pb) / db
        fa, fb = da - radius, db - radius
        if abs(fa) < 1e-7 * max(radius, 1.0) and abs(fb) < 1e-7 * max(radius, 1.0):
            return centre, pa, pb, ga, gb
        g = ga.dot(gb)
        det = 1.0 - g * g
        if det < 1e-8:
            raise RollingBallError("the two sides are tangent there; there is no corner to fill")
        alpha = (-fa + g * fb) / det
        beta = (-fb + g * fa) / det
        step = ga * alpha + gb * beta
        if step.Length > radius:
            step = step * (radius / step.Length)
        centre = centre + step
    raise RollingBallError("the ball centre did not settle (the corner is too tight for the radius)")


def _trace(shape, loop, radius, step):
    """Stations (centre, contact A, contact B, corner) round one closed concave loop."""
    import Part  # noqa: PLC0415

    side_a, side_b = _sides(shape, loop)
    chain = Part.makeCompound(loop)
    seed = max(loop, key=lambda e: e.Length)
    mid = (seed.FirstParameter + seed.LastParameter) / 2.0
    point = seed.valueAt(mid)
    faces = shape.ancestorsOfType(seed, Part.Face)
    n1 = faces[0].normalAt(*faces[0].Surface.parameter(point))
    n2 = faces[1].normalAt(*faces[1].Surface.parameter(point))
    bisector = n1 + n2
    if bisector.Length < 1e-6:
        raise RollingBallError("a loop edge is a 360 degree slit")
    half = math.radians(n1.getAngle(n2)) / 2.0
    centre = point + bisector.normalize() * (radius / max(math.cos(half), 0.05))
    centre, pa, pb, ga, gb = _newton(side_a, side_b, centre, radius)
    direction = ga.cross(gb)
    if direction.dot(seed.tangentAt(mid)) < 0.0:
        sign = -1.0
    else:
        sign = 1.0
    start = centre
    stations = []
    travelled = 0.0
    previous = None
    perimeter = sum(e.Length for e in loop)
    for _ in range(int(20 * perimeter / step) + 50):
        corner = _closest(chain, centre)[1]
        stations.append((centre, pa, pb, corner))
        tangent = ga.cross(gb)
        if tangent.Length < 1e-9:
            raise RollingBallError("the spine has no direction (the two sides are parallel)")
        tangent = tangent.normalize() * sign
        if previous is not None and tangent.dot(previous) < 0.0:
            tangent = -tangent
            sign = -sign
        previous = tangent
        centre, pa, pb, ga, gb = _newton(side_a, side_b, centre + tangent * step, radius)
        travelled += step
        if travelled > 3.0 * step and (centre - start).Length < 1.5 * step:
            # Back at the start: keep this station only if the start is still
            # ahead of it, so the closing loft span runs forwards, not folded back.
            if (start - centre).dot(tangent) > 0.25 * step:
                stations.append((centre, pa, pb, _closest(chain, centre)[1]))
            return stations
    raise RollingBallError("the ball did not come back round the loop")


def _section(station, radius):
    """Closed wire: fill arc between the contacts, closed through the corner inside the solid."""
    import Part  # noqa: PLC0415

    centre, pa, pb, corner = station
    rho = radius * (1.0 + _OVERSIZE)
    ua, ub = (pa - centre), (pb - centre)
    ua.normalize()
    ub.normalize()
    bis = ua + ub
    if bis.Length < 1e-6:
        raise RollingBallError("the contacts are opposite each other (a slot as wide as 2r)")
    bis.normalize()
    a, b, m = centre + ua * rho, centre + ub * rho, centre + bis * rho
    # The corner, projected into the section plane so the section is planar
    # (a loft caps only planar sections), then pushed a little into the solid.
    normal = ua.cross(ub)
    normal.normalize()
    out = corner - centre
    out = out - normal * out.dot(normal)
    depth = _CORNER_DEPTH * radius
    inner = centre + out + (out.normalize() * depth if out.Length > 1e-12 else bis * depth)
    arc = Part.Arc(a, m, b).toShape()
    return Part.Wire([arc, Part.LineSegment(b, inner).toShape(), Part.LineSegment(inner, a).toShape()])


def _crosses(first, second, wire_first, wire_second):
    """Whether two consecutive section wires cut through each other's plane."""
    import Part  # noqa: PLC0415

    travel = second[0] - first[0]

    def outline(wire):
        points = [v.Point for v in wire.Vertexes]
        arc = wire.Edges[0]
        points.append(arc.valueAt((arc.FirstParameter + arc.LastParameter) / 2.0))
        return points

    for plane_wire, other, sign in ((wire_first, wire_second, 1.0), (wire_second, wire_first, -1.0)):
        plane = Part.Face(plane_wire).Surface
        normal = plane.Axis
        if normal.dot(travel) < 0.0:
            normal = -normal
        if any(sign * (p - plane.Position).dot(normal) < 0.0 for p in outline(other)):
            return True
    return False


def _gaps(stations, wires):
    """Spans (i, j) to bridge: consecutive sections from i to j fold through each other.

    Where the ball is wedged between two convex edges at once (a blade root
    crossing the hub rim), its section turns faster than it moves and a loft
    through those sections would fold through itself. Each folded run is
    widened until its end sections, i and j, are clear of each other.
    """
    n = len(stations)
    bad = [k for k in range(n) if _crosses(stations[k], stations[(k + 1) % n],
                                           wires[k], wires[(k + 1) % n])]
    if not bad:
        return []
    if len(bad) == n:
        raise RollingBallError("every fill section folds through the next one")
    # Runs of folded spans, starting after an unfolded span.
    first = next(k for k in range(n) if k not in bad and (k + 1) % n in bad)
    runs, run = [], None
    for offset in range(1, n + 1):
        k = (first + offset) % n
        if k in bad:
            run = [k, k] if run is None else [run[0], k]
        elif run is not None:
            runs.append(run)
            run = None
    gaps = []
    for lo, hi in runs:
        i, j = lo, (hi + 1) % n
        for _ in range(n // 4):
            if not _crosses(stations[i], stations[j], wires[i], wires[j]):
                break
            i, j = (i - 1) % n, (j + 1) % n
        else:
            raise RollingBallError("the fill sections fold through each other round the loop")
        gaps.append((i, j))
    # Widened gaps must not meet.
    covered = []
    for i, j in gaps:
        span = list(range(i, j + 1)) if i < j else list(range(i, n)) + list(range(0, j + 1))
        if any(k in covered for k in span[1:-1]) or len(covered) + len(span) > n - 2:
            raise RollingBallError("the fill sections fold through each other round the loop")
        covered.extend(span)
    return gaps


def _bridge(shape, loop, stations, wires, i, j, radius):
    """Fill for a folded span: a loft from section i to j with the ball's path cut out."""
    import Part  # noqa: PLC0415

    side_a, side_b = _sides(shape, loop)
    n = len(stations)
    centres = []
    k = i
    while True:
        nxt = (k + 1) % n
        centres.append(stations[k][0])
        if k == j:
            break
        # Two more spine points per span keep the scallops between balls small.
        for t in (1.0 / 3.0, 2.0 / 3.0):
            guess = stations[k][0] * (1.0 - t) + stations[nxt][0] * t
            centres.append(_newton(side_a, side_b, guess, radius)[0])
        k = nxt
    piece = Part.makeLoft([wires[i], wires[j]], True, True, False)
    if not piece.Solids:
        raise RollingBallError("a folded span of the fill did not loft into a solid")
    piece = piece.Solids[0]
    if piece.Volume < 0.0:
        piece.reverse()
    rho = radius * (1.0 + _OVERSIZE)
    # One ball at a time: a single cut by all ~50 overlapping balls took 17 s
    # on the prop root, the same result one by one 0.14 s.
    for c in centres:
        piece = piece.cut(Part.makeSphere(rho, c))
    return [s for s in piece.Solids if s.Volume > 0.0]


def _loop_fill(shape, loop, stations, radius):
    """Solids filling one loop: lofts through the sections, bridged where they fold."""
    import Part  # noqa: PLC0415

    wires = [_section(s, radius) for s in stations]
    n = len(stations)
    gaps = _gaps(stations, wires)
    if not gaps:
        fill = Part.makeLoft(wires, True, True, True)
        pieces = list(fill.Solids)
    else:
        pieces = []
        ordered = sorted(gaps)
        for g, (i, j) in enumerate(ordered):
            pieces.extend(_bridge(shape, loop, stations, wires, i, j, radius))
            # The run from this gap's end to the next gap's start.
            nxt = ordered[(g + 1) % len(ordered)][0]
            run = []
            k = j
            while True:
                run.append(wires[k])
                if k == nxt:
                    break
                k = (k + 1) % n
            if len(run) >= 2:
                pieces.extend(Part.makeLoft(run, True, True, False).Solids)
    for piece in pieces:
        if piece.Volume < 0.0:
            piece.reverse()
        if not piece.isValid():
            raise RollingBallError("the fill sections did not loft into a valid solid")
    if not pieces:
        raise RollingBallError("the fill sections did not loft into a solid")
    return pieces


def fill_shape(shape, edges, radius, step=None):
    """The fill solids for closed concave loops `edges` of `shape` at `radius`."""
    import Part  # noqa: PLC0415

    if radius <= 0.0:
        raise RollingBallError("the radius must be positive")
    reason = applicable(shape, edges)
    if reason is not None:
        raise RollingBallError(reason)
    loops = _loops(shape, edges)
    step = step or min(radius / 2.0, 0.25)
    station_limit(sum(e.Length for loop in loops for e in loop), radius, step)
    fills = []
    for loop in loops:
        stations = _trace(shape, loop, radius, step)
        # The ball may not cut into the part anywhere else on its way round.
        for centre, *_ in stations[:: max(1, len(stations) // 60)]:
            clearance = shape.distToShape(Part.Vertex(centre))[0]
            if clearance < radius * (1.0 - 1e-3):
                raise RollingBallError(
                    f"a ball of radius {radius:g} mm does not fit at ({centre.x:.3f}, "
                    f"{centre.y:.3f}, {centre.z:.3f}): the part is only {clearance:.3g} mm away")
        fills.extend(_loop_fill(shape, loop, stations, radius))
    return fills


def station_limit(length, radius, step=None):
    """Refuse a fill that would trace more than MAX_STATIONS stations over loops `length` mm long in all
    (BUG-3230): it would run for minutes and keep the preview worker busy. The message names the smallest radius
    that is accepted (the step is r / 2 up to 0.25 mm)."""
    step = step or min(radius / 2.0, 0.25)
    count = length / step
    if count > MAX_STATIONS:
        smallest = 2.0 * length / MAX_STATIONS
        raise RollingBallError(
            f"a ball of radius {radius:g} mm is too small for these loops ({length:.4g} mm round in all): it would "
            f"trace {count:.0f} stations (limit {MAX_STATIONS}, about {MAX_STATIONS * 0.4 / 60:.0f} min of work); "
            f"use a radius of at least {math.ceil(smallest * 1000.0) / 1000.0:g} mm")
    return count


def time_limit_s(shape, indices, radius) -> float:
    """How long the ball may take round the edges `indices` (1-based) of `shape`; 0 when it does not take them."""
    every = shape.Edges
    edges = [every[int(i) - 1] for i in indices]
    if radius <= 0.0 or applicable(shape, edges) is not None:
        return 0.0
    try:
        return STATION_LIMIT_S * station_limit(sum(e.Length for e in edges), radius)
    except RollingBallError:
        return 0.0  # refused at once: too many stations


def rolling_ball_fillet(shape, edges, radius, step=None):
    """`shape` with closed concave loops `edges` filled to `radius` (raises RollingBallError)."""
    fills = fill_shape(shape, edges, radius, step)
    result = shape.fuse(fills).removeSplitter()
    solids = result.Solids
    if len(solids) != 1 or not result.isValid():
        raise RollingBallError(
            f"fusing the fill gave {len(solids)} solid(s), valid={result.isValid()}")
    # A concave fill only adds material; a clearly smaller or inside-out result is a failed boolean, not a
    # fillet. 1 %: Part.Volume of B-spline faces scatters by mm3 (prop_root_fillet_native_check), more than
    # a thin fill adds.
    if not solids[0].Volume > shape.Volume * 0.99:
        raise RollingBallError(
            f"fusing the fill gave a solid of volume {solids[0].Volume:.6g} mm3, below the part's "
            f"{shape.Volume:.6g} mm3 (a concave fill only adds material)")
    return solids[0]


def applicable(shape, edges) -> str | None:
    """None if `edges` of `shape` are closed loops of concave edges, else why not."""
    for edge in edges:
        state = concave(shape, edge)
        if state is None:
            return "an edge does not join exactly two faces"
        if not state:
            return "the selection includes convex edges; it fills concave corners only"
    if _loops(shape, edges) is None:
        return ("the edges do not form closed loops; select the whole junction round "
                "(every edge where the two parts meet)")
    return None


class RollingFilletFeature:
    """FeaturePython proxy: Base with closed concave edge loops Edges filled to Radius.

    Recomputes from Base like a stock Part::Fillet; Radius is a Length
    property, so CAD.FEATURE.SET and the feature browser edit it.
    """

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, base, edges, radius_mm: float):
        obj.addProperty("App::PropertyLink", "Base", "Fillet")
        obj.addProperty("App::PropertyIntegerList", "Edges", "Fillet",
                        "1-based edges of Base: closed loops of concave edges")
        obj.addProperty("App::PropertyLength", "Radius", "Fillet",
                        "Rolling-ball radius")
        obj.Base = base
        obj.Edges = [int(i) for i in edges]
        obj.Radius = radius_mm
        RollingFilletFeature(obj)

    def execute(self, obj):
        base = getattr(obj, "Base", None)
        if base is None or not obj.Edges:
            return
        listed(obj, base, "Edges", "Edge")
        shape = base.Shape
        obj.Shape = rolling_ball_fillet(shape, [shape.Edges[i - 1] for i in obj.Edges],
                                        float(obj.Radius.Value))

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        if unrecorded(obj, "Edges", obj.Base):
            listed(obj, obj.Base, "Edges", "Edge")

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass
