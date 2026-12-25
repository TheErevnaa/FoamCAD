# SPDX-License-Identifier: LGPL-2.1-or-later
"""Loft section pre-checks and the dry run's deviation report (PLAN-022 R1).

CAD.LOFT hands its sections to OpenCascade. Some section sets are degenerate: OCC then builds a solid that is
reported valid but is wrong (a section of no size pinches the solid to a point; a section behind its neighbour folds
the surface through itself), refuses with a kernel message, or -- on a section with a zero-length edge next to
sections with more edges -- can crash the process. `check` refuses them before OCC is called, with a domain code the
structured error reports (LOFT_SECTION_DEGENERATE, LOFT_SECTIONS_INCOMPATIBLE, LOFT_SECTION_SELF_INTERSECTING,
LOFT_STATION_SPACING). The real build and the dry run call it alike, so their verdicts agree.

Neighbouring sections with different edge counts are not refused: OCC makes them compatible and builds a correct
loft (a rectangle into a triangle, a rounded rectangle into a rectangle). They are reported as ``compatible: false``.

The analysis (`analyse`) is pure Python on section descriptors; `describe` reads them from FoamCAD shapes and
`deviation` measures a built loft against the rule surface of its sections.
"""

from __future__ import annotations

import math

from .handlers import GeometryError, input_error

#: An edge shorter than this share of its section's size (or 1e-6 mm) is a zero-length edge.
ZERO_EDGE_REL = 1.0e-6
#: A section smaller than this share of the largest section (or 1e-6 mm) has no size.
ZERO_SIZE_REL = 1.0e-4
#: Neighbouring sections closer than this share of the larger one's size (or 1e-6 mm) lie at the same station.
SPACING_REL = 1.0e-6
#: Neighbouring sections whose start points turn more than this about their centres are not start-aligned.
START_ALIGN_DEG = 30.0
#: Points per section ring for the self-intersection and spacing reads.
RING_POINTS = 96
#: Segments per curve of a guided loft for the self-crossing read.
CURVE_SEGMENTS = 48


class LoftPrecheckError(GeometryError):
    """A loft refused before OpenCascade was called; ``domain_code``, ``hint``, ``object`` and ``detail`` travel
    to the structured error (facade.params.failure_detail)."""

    def __init__(self, domain_code: str, message: str, hint: str = "", detail: dict | None = None):
        super().__init__(message)
        self.domain_code, self.hint, self.detail = domain_code, hint or None, detail
        self.error_code = "INVALID_INPUT"  # the legacy code: the caller's sections, not the kernel, are at fault


# ------------------------------------------------------------------ pure analysis


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a):
    return math.sqrt(_dot(a, a))


def _unit(a):
    length = _norm(a)
    return (a[0] / length, a[1] / length, a[2] / length) if length > 0 else None


def ring_normal(points):
    """Newell's area-weighted normal of a closed ring, unit, or None for a ring with no area."""
    nx = ny = nz = 0.0
    for (x0, y0, z0), (x1, y1, z1) in zip(points, points[1:] + points[:1]):
        nx += (y0 - y1) * (z0 + z1)
        ny += (z0 - z1) * (x0 + x1)
        nz += (x0 - x1) * (y0 + y1)
    return _unit((nx, ny, nz))


def _segments_cross(p1, p2, q1, q2) -> bool:
    """Whether 2-D segments p1p2 and q1q2 cross properly (touching end to end does not count)."""
    def orient(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    d1, d2 = orient(q1, q2, p1), orient(q1, q2, p2)
    d3, d4 = orient(p1, p2, q1), orient(p1, p2, q2)
    return ((d1 > 0 > d2) or (d1 < 0 < d2)) and ((d3 > 0 > d4) or (d3 < 0 < d4))


def self_intersecting(points, normal) -> bool:
    """Whether a closed planar ring crosses itself (non-adjacent segments crossing properly)."""
    if normal is None or len(points) < 4:
        return False
    u = _unit(_cross(normal, (1.0, 0.0, 0.0) if abs(normal[0]) < 0.9 else (0.0, 1.0, 0.0)))
    v = _cross(normal, u)
    flat = [(_dot(p, u), _dot(p, v)) for p in points]
    count = len(flat)
    segments = [(flat[i], flat[(i + 1) % count]) for i in range(count)]
    boxes = [(min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1])) for a, b in segments]
    for i in range(count):
        for j in range(i + 2, count):
            if i == 0 and j == count - 1:
                continue  # neighbours across the ring's closing point
            bi, bj = boxes[i], boxes[j]
            if bi[1] < bj[0] or bj[1] < bi[0] or bi[3] < bj[2] or bj[3] < bi[2]:
                continue
            if _segments_cross(*segments[i], *segments[j]):
                return True
    return False


def _start_turn(a, b) -> float | None:
    """Degrees between section a's and section b's start directions about their centres, in a's plane."""
    if a.get("normal") is None or a.get("start") is None or b.get("start") is None:
        return None
    ra, rb = _sub(a["start"], a["centroid"]), _sub(b["start"], b["centroid"])
    n = a["normal"]
    rb = _sub(rb, tuple(n[k] * _dot(rb, n) for k in range(3)))
    la, lb = _norm(ra), _norm(rb)
    if la <= 0 or lb <= 0:
        return None
    return math.degrees(math.acos(max(-1.0, min(1.0, _dot(ra, rb) / (la * lb)))))


def analyse(sections, closed_loft: bool = False):
    """(report, failure) for section descriptors in loft order.

    A descriptor: ``{name, vertex, closed, edge_lengths, size, centroid, normal, ring, start}`` (`describe`).
    ``report`` is ``{"sections": [{station, name, edges, closed, self_intersecting, size_mm, offset_mm}],
    "compatible": bool}``; ``failure`` is None or ``(code, message, hint, station)`` for the first refusal.
    """
    rows, failure = [], None

    def refuse(code, message, hint, station):
        nonlocal failure
        if failure is None:
            failure = (code, message, hint, station)

    largest = max([s["size"] for s in sections if not s["vertex"]] + [0.0])
    for station, s in enumerate(sections):
        crossing = bool(s["closed"] and not s["vertex"] and self_intersecting(s.get("ring") or [], s.get("normal")))
        rows.append({"station": station, "name": s["name"], "edges": 0 if s["vertex"] else len(s["edge_lengths"]),
                     "closed": bool(s["closed"]), "self_intersecting": crossing,
                     "size_mm": round(s["size"], 6), "offset_mm": 0.0})
        if s["vertex"]:
            if 0 < station < len(sections) - 1 or closed_loft:
                refuse("LOFT_SECTIONS_INCOMPATIBLE",
                       f"section {s['name']} (station {station}) is a point; a point section may only start or end "
                       f"a loft that is not closed", "move the point section to an end, or give it a size", station)
            continue
        floor = max(ZERO_SIZE_REL * largest, 1.0e-6)
        if s["size"] <= floor:
            refuse("LOFT_SECTION_DEGENERATE",
                   f"section {s['name']} (station {station}) has no size ({s['size']:.3g} mm across, against "
                   f"{largest:.4g} mm for the largest section)",
                   "give the section a size, or end the loft on a point (a vertex) instead", station)
            continue
        limit = max(ZERO_EDGE_REL * s["size"], 1.0e-6)
        short = [i for i, length in enumerate(s["edge_lengths"]) if length <= limit]
        if short:
            refuse("LOFT_SECTION_DEGENERATE",
                   f"section {s['name']} (station {station}) has {len(short)} zero-length edge(s) (edge "
                   f"{', '.join(str(i + 1) for i in short)})",
                   "a corner radius of half the side leaves a zero-length straight edge: drop that edge or make "
                   "the radius smaller than half the side", station)
        if crossing:
            refuse("LOFT_SECTION_SELF_INTERSECTING",
                   f"section {s['name']} (station {station}) crosses itself",
                   "reorder the section's points or edges so its outline does not cross", station)

    shaped = [s for s in sections if not s["vertex"]]
    if len({bool(s["closed"]) for s in shaped}) > 1:
        open_ = [s["name"] for s in shaped if not s["closed"]]
        refuse("LOFT_SECTIONS_INCOMPATIBLE",
               f"loft sections mix closed and open outlines (open: {', '.join(open_)})",
               "make every section a closed outline (for a solid) or every section open (for a surface)",
               next(i for i, s in enumerate(sections) if not s["vertex"] and not s["closed"]))

    # Station spacing along the loft's path, for closed sections of an open-ended loft. The path runs through the
    # sections' centres and may turn (an elbow), so nothing is projected on one axis (BUG-2724): a step is measured
    # off the planes of the two sections it joins (the larger distance: none when the centres coincide or the two
    # sections lie side by side in one plane), and the path turns back at a section when the centres before and
    # after it lie on the same side of its plane, which folds the loft through that section.
    offset, forward, before = 0.0, True, None
    for station in range(len(sections) - 1):
        a, b = sections[station], sections[station + 1]
        rows[station + 1]["offset_mm"] = rows[station]["offset_mm"]
        arrived, before = before, None
        if closed_loft or not (a["closed"] or a["vertex"]) or not (b["closed"] or b["vertex"]):
            continue
        na, nb = (a.get("normal") if not a["vertex"] else None), (b.get("normal") if not b["vertex"] else None)
        step = _sub(b["centroid"], a["centroid"])
        off = [_dot(step, n) for n in (na, nb) if n is not None]
        if not off:
            continue
        scale = max(a["size"], b["size"], 1.0)
        if na is not None and arrived is not None:
            came, leaves = _dot(arrived, na), _dot(step, na)
            if came * leaves < 0 and min(abs(came), abs(leaves)) > SPACING_REL * scale:
                forward = not forward
        before = step
        spacing = max(abs(d) for d in off) * (1.0 if forward else -1.0)
        offset += spacing
        rows[station + 1]["offset_mm"] = round(offset, 6)
        if abs(spacing) <= SPACING_REL * scale:
            refuse("LOFT_STATION_SPACING",
                   f"sections {a['name']} and {b['name']} (stations {station} and {station + 1}) lie at the same "
                   f"station (spacing {spacing:.3g} mm)", "move one section along the loft, or drop it", station + 1)
        elif spacing < 0:
            refuse("LOFT_STATION_SPACING",
                   f"section {b['name']} (station {station + 1}) lies {-spacing:.4g} mm behind section {a['name']} "
                   f"(station {station}): negative spacing folds the loft through itself",
                   "list the sections in their order along the loft", station + 1)

    counts = {len(s["edge_lengths"]) for s in shaped}
    aligned = all((turn is None or turn <= START_ALIGN_DEG)
                  for turn in (_start_turn(a, b) for a, b in zip(shaped, shaped[1:])))
    return {"sections": rows, "compatible": len(counts) <= 1 and aligned}, failure


# ------------------------------------------------------------------ guided lofts: pure analysis (BUG-2726)


def _segment_gap(p1, q1, p2, q2) -> float:
    """Distance between the 3-D segments p1q1 and p2q2."""
    d1, d2, r = _sub(q1, p1), _sub(q2, p2), _sub(p1, p2)
    a, e, f = _dot(d1, d1), _dot(d2, d2), _dot(d2, r)
    if a <= 0 and e <= 0:
        return _norm(r)
    if a <= 0:
        s, t = 0.0, min(1.0, max(0.0, f / e))
    else:
        c = _dot(d1, r)
        if e <= 0:
            s, t = min(1.0, max(0.0, -c / a)), 0.0
        else:
            b = _dot(d1, d2)
            denom = a * e - b * b
            s = min(1.0, max(0.0, (b * f - c * e) / denom)) if denom > 0 else 0.0
            t = (b * s + f) / e
            if t < 0:
                s, t = min(1.0, max(0.0, -c / a)), 0.0
            elif t > 1:
                s, t = min(1.0, max(0.0, (b - c) / a)), 1.0
    return _norm(_sub(tuple(p1[k] + d1[k] * s for k in range(3)), tuple(p2[k] + d2[k] * t for k in range(3))))


def near_contacts(points) -> list:
    """Pairs (i, j) of segments of the open polyline `points`, not neighbours, that pass within half the shorter
    one's length of each other: where the curve the polyline samples may cross itself."""
    count = len(points) - 1
    lengths = [_norm(_sub(points[i + 1], points[i])) for i in range(count)]
    boxes = [tuple((min(points[i][k], points[i + 1][k]), max(points[i][k], points[i + 1][k])) for k in range(3))
             for i in range(count)]
    found = []
    for i in range(count):
        for j in range(i + 2, count):
            reach = 0.5 * min(lengths[i], lengths[j])
            if any(boxes[i][k][0] - reach > boxes[j][k][1] or boxes[j][k][0] - reach > boxes[i][k][1]
                   for k in range(3)):
                continue
            if _segment_gap(points[i], points[i + 1], points[j], points[j + 1]) <= reach:
                found.append((i, j))
    return found


def analyse_guided(sections, guides, gaps):
    """None or ``(code, message, hint, station)``: why a guided loft (a Gordon surface through open `sections`
    and `guides`) is wrong although the kernel builds it as one valid face.

    A curve descriptor is ``{name, length, crossing}`` (`describe_curve`); ``gaps`` lists
    ``(family, i, j, distance)`` for the curves of one family (``"section"`` or ``"guide"``) that the reader found
    close to each other. A curve of no length pinches the surface to a point, a curve that crosses itself makes
    the surface cross itself, and two curves of one family that touch or cross fold it through itself. ``station``
    is the curve's index in its family."""
    families = {"section": sections, "guide": guides}
    for family, curves in families.items():
        longest = max([c["length"] for c in curves] + [0.0])
        for station, c in enumerate(curves):
            if c["length"] <= max(ZERO_SIZE_REL * longest, 1.0e-6):
                return ("LOFT_SECTION_DEGENERATE",
                        f"{family} {c['name']} ({family} {station}) has no size ({c['length']:.3g} mm long, against "
                        f"{longest:.4g} mm for the longest {family})",
                        f"give the {family} a length, or drop it", station)
            if c["crossing"]:
                return ("LOFT_SECTION_SELF_INTERSECTING", f"{family} {c['name']} ({family} {station}) crosses itself",
                        f"redraw the {family} so it does not cross itself", station)
    for family, i, j, distance in gaps:
        a, b = families[family][i], families[family][j]
        if distance <= max(SPACING_REL * max(a["length"], b["length"], 1.0), 1.0e-6):
            return ("LOFT_STATION_SPACING",
                    f"{family}s {a['name']} and {b['name']} ({family}s {i} and {j}) touch or cross each other "
                    f"({distance:.3g} mm apart): a surface through both folds through itself",
                    f"move one {family} clear of the other, or drop it", j)
    return None


# ------------------------------------------------------------------ built lofts: pure analysis (BUG-2728)

#: Points a rail of a built loft is read at, per span between two sections.
RAIL_SEGMENTS = 16


def _station_of(point, sections):
    """The index of the section whose outline `point` lies on (in its plane, within its size); None for none."""
    best, found = None, None
    for k, s in enumerate(sections):
        away = _sub(point, s["centroid"])
        reach, slack = _norm(away), 1.0e-6 * max(s["size"], 1.0)
        if s["vertex"] or s.get("normal") is None:
            if reach > slack:
                continue
        elif abs(_dot(away, s["normal"])) > slack or reach > s["size"] + slack:
            continue
        if best is None or reach < best:
            best, found = reach, k
    return found


def _crossing(points, section):
    """(point, direction) where the polyline `points` passes the plane of `section`, at its crossing nearest the
    section's centre; None when it does not pass it."""
    centre, normal = section["centroid"], section["normal"]
    side = [_dot(_sub(p, centre), normal) for p in points]
    best = None
    for i in range(len(points) - 1):
        a, b = side[i], side[i + 1]
        if a == b or a * b > 0:
            continue
        t = a / (a - b)
        hit = tuple(points[i][k] + t * (points[i + 1][k] - points[i][k]) for k in range(3))
        reach = _norm(_sub(hit, centre))
        if best is None or reach < best[0]:
            best = (reach, hit, _sub(points[i + 1], points[i]))
    return None if best is None else best[1:]


def fold(sections, pieces):
    """None, or the station at which a built loft is folded through itself (BUG-2728).

    `pieces` are the edges of the built loft that run from one section to another (its rails), each
    ``(start point, end point, points)`` with ``points()`` the edge as a polyline from start to end. Three rails
    cut every section they pass in three points; the triangle of those points turns one way about the direction
    the rails run in. Where it turns the other way at a section, the loft's surface joins that section's outline
    to its neighbour's in the opposite direction: OpenCascade's wire compatibility step reversed one wrongly (it
    does for polygon sections that turn about 70 deg or more per step), or the sections were drawn in opposite
    directions and lofted with the step off. The solid is then a bow tie OpenCascade reports valid.
    Sections with fewer than three rails between them (one-edge sections) are not judged."""
    spans: dict = {}
    for start, end, points in pieces:
        a, b = _station_of(start, sections), _station_of(end, sections)
        if a is None or b is None or a == b:
            continue
        if a > b:
            spans.setdefault((b, a), []).append((end, lambda points=points: points()[::-1]))
        else:
            spans.setdefault((a, b), []).append((start, points))
    for (a, b), rails in sorted(spans.items()):
        if len(rails) < 3:
            continue
        first = rails[0]
        second = max(rails, key=lambda r: _norm(_sub(r[0], first[0])))
        third = max(rails, key=lambda r: _norm(_cross(_sub(second[0], first[0]), _sub(r[0], first[0]))))
        lines = [r[1]() for r in (first, second, third)]
        if any(len(line) < 2 for line in lines):
            continue
        turn = None
        for k in range(a, b + 1):
            if k == a:
                cuts = [(line[0], _sub(line[1], line[0])) for line in lines]
            elif k == b:
                cuts = [(line[-1], _sub(line[-1], line[-2])) for line in lines]
            elif sections[k]["vertex"] or sections[k].get("normal") is None:
                continue
            else:
                cuts = [_crossing(line, sections[k]) for line in lines]
            if any(c is None or _unit(c[1]) is None for c in cuts):
                continue
            face = _cross(_sub(cuts[1][0], cuts[0][0]), _sub(cuts[2][0], cuts[0][0]))
            run = tuple(sum(_unit(c[1])[i] for c in cuts) for i in range(3))
            if _unit(face) is None or _unit(run) is None:
                continue
            way = _dot(_unit(face), _unit(run))
            if abs(way) < 0.05:
                continue
            if turn is None:
                turn = way
            elif turn * way < 0:
                return k
    return None


# ------------------------------------------------------------------ FoamCAD shapes


def describe(obj) -> dict:
    """The analysis descriptor of one section object (sketch, wire, curve or vertex)."""
    from .loft_sections import as_section  # noqa: PLC0415

    shape = as_section(obj.Shape)
    name = getattr(obj, "Name", "?")
    if not shape.Edges:
        point = shape.Vertexes[0].Point if shape.Vertexes else None
        centre = (point.x, point.y, point.z) if point is not None else (0.0, 0.0, 0.0)
        return {"name": name, "vertex": True, "closed": True, "edge_lengths": [], "size": 0.0, "centroid": centre,
                "normal": None, "ring": [], "start": centre}
    wires = shape.Wires
    # A section of several wires (an outline with holes) is described by its largest wire; closed when all are.
    wire = max(wires, key=lambda w: w.BoundBox.DiagonalLength) if wires else None
    closed = bool(wires) and all(w.isClosed() for w in wires)
    edges = wire.OrderedEdges if len(wires) == 1 else shape.Edges
    lengths = [float(e.Length) for e in edges]
    size = float(shape.BoundBox.DiagonalLength)
    try:
        ring = [(v.x, v.y, v.z) for v in wire.discretize(Number=RING_POINTS + (1 if closed else 0))]
    except Exception:  # noqa: BLE001 - a wire OCC cannot discretize (zero-length edges) keeps its vertices
        ring = [(v.Point.x, v.Point.y, v.Point.z) for v in shape.Vertexes]
    if closed and len(ring) > 1 and _norm(_sub(ring[0], ring[-1])) < 1e-9:
        ring = ring[:-1]
    centre = tuple(sum(p[k] for p in ring) / len(ring) for k in range(3)) if ring else (0.0, 0.0, 0.0)
    start = ring[0] if ring else centre
    return {"name": name, "vertex": False, "closed": closed, "edge_lengths": lengths, "size": size,
            "centroid": centre, "normal": ring_normal(ring) if closed else None, "ring": ring, "start": start}


def check(objects, closed_loft: bool = False) -> dict:
    """Refuse a degenerate section set before OpenCascade sees it; returns the section report otherwise."""
    report, failure = analyse([describe(o) for o in objects], closed_loft)
    if failure is not None:
        code, message, hint, station = failure
        raise LoftPrecheckError(code, f"CAD.LOFT: {message}; the loft was not built", hint,
                                {"station": station, **report})
    return report


def guard(objects, closed_loft: bool = False, operation: str = "CAD.LOFT") -> None:
    """`check` for the CAD.LOFT handler: a section the reader cannot describe is left to OCC, never refused here."""
    try:
        descriptors = [describe(o) for o in objects]
    except Exception:  # noqa: BLE001 - not a shape this reader knows; Part::Loft reports it as before
        return
    report, failure = analyse(descriptors, closed_loft)
    if failure is not None:
        code, message, hint, station = failure
        raise LoftPrecheckError(code, f"{operation}: {message}; the loft was not built", hint,
                                {"station": station, **report})


def describe_curve(name, edge) -> dict:
    """The analysis descriptor of one open curve (a section or a guide) of a guided loft."""
    import Part  # noqa: PLC0415

    length = float(edge.Length)
    first, last = edge.FirstParameter, edge.LastParameter
    crossing = False
    if length > 1.0e-6 and not edge.isClosed():  # a closed curve is refused by the Gordon builder, in its words
        at = [first + (last - first) * k / CURVE_SEGMENTS for k in range(CURVE_SEGMENTS + 1)]
        points = [edge.valueAt(t) for t in at]
        limit = max(SPACING_REL * max(length, 1.0), 1.0e-6)
        curve = edge.Curve
        for i, j in near_contacts([(p.x, p.y, p.z) for p in points]):
            if Part.Edge(curve, at[i], at[i + 1]).distToShape(Part.Edge(curve, at[j], at[j + 1]))[0] <= limit:
                crossing = True
                break
    return {"name": name, "length": length, "crossing": crossing}


def _curve_gaps(family, edges) -> list:
    """``(family, i, j, distance)`` for the edges of one family whose boxes meet (the others are apart)."""
    gaps = []
    for i in range(len(edges)):
        for j in range(i + 1, len(edges)):
            a, b = edges[i].BoundBox, edges[j].BoundBox
            a.enlarge(1.0e-6 + SPACING_REL * max(a.DiagonalLength, b.DiagonalLength))
            if a.intersect(b):
                gaps.append((family, i, j, float(edges[i].distToShape(edges[j])[0])))
    return gaps


def check_guided(sections, guides):
    """`analyse_guided` of ``(name, edge)`` sections and guides."""
    return analyse_guided([describe_curve(n, e) for n, e in sections], [describe_curve(n, e) for n, e in guides],
                          _curve_gaps("section", [e for _, e in sections])
                          + _curve_gaps("guide", [e for _, e in guides]))


def guard_guided(sections, guides, operation: str) -> None:
    """BUG-2726: refuse a guided loft the Gordon builder would build wrong, before it is built. Curves the reader
    cannot describe are left to the builder."""
    try:
        failure = check_guided(sections, guides)
    except Exception:  # noqa: BLE001 - not curves this reader knows; the builder reports them as before
        return
    if failure is not None:
        code, message, hint, station = failure
        raise LoftPrecheckError(code, f"{operation}: {message}; the surface was not built", hint,
                                {"station": station})


# ------------------------------------------------------------------ loft features already in a document

#: The features that hand their sections to OpenCascade's loft whoever created them (BUG-2722): a Part::Loft a
#: script or an opened document brings, PartDesign's lofts, and CAD.LOFT's own after a section was edited.
LOFT_TYPES = ("Part::Loft", "PartDesign::AdditiveLoft", "PartDesign::SubtractiveLoft")


#: The FeaturePython proxy of a guided loft (CAD.LOFT ``guides``, CAD.SURFACE.NETWORK profiles + guides): a Gordon
#: surface, which has the same wrong-but-valid results from degenerate curves (BUG-2726).
GUIDED_PROXY = "NetworkSurfaceFeature"


def is_guided(obj) -> bool:
    return (getattr(obj, "TypeId", "") == "Part::FeaturePython"
            and type(getattr(obj, "Proxy", None)).__name__ == GUIDED_PROXY)


#: `fault` codes of what the kernel built wrong and reports valid (PLAN-038 F-3-11): a solid without a volume, and
#: a sweep whose profile no longer fits round a bend of its path (CAD.SWEEP refuses that one when it is made).
NO_VOLUME, SWEEP_FOLDS = "NO_VOLUME", "SWEEP_FOLDS"


#: PartDesign's sweeps: a stock command makes them, FoamCAD's commands edit them and what they are built from.
PIPE_TYPES = ("PartDesign::AdditivePipe", "PartDesign::SubtractivePipe")


def is_sweep(obj) -> bool:
    return getattr(obj, "TypeId", "") in ("Part::Sweep", *PIPE_TYPES) or (
        getattr(obj, "TypeId", "") == "Part::FeaturePython"
        and type(getattr(obj, "Proxy", None)).__name__ == "SweepFeature")


def is_loft(obj) -> bool:
    """Whether `obj` is a feature `fault` judges: a loft over sections, a guided loft, or a sweep."""
    return getattr(obj, "TypeId", "") in LOFT_TYPES or is_guided(obj) or is_sweep(obj)


def features(doc) -> list:
    """The loft features of the document `doc` (`is_loft`), found by type."""
    from .handlers import objects_of_types  # noqa: PLC0415

    return [o for o in objects_of_types(doc, (*LOFT_TYPES, *PIPE_TYPES, "Part::Sweep", "Part::FeaturePython")) if is_loft(o)]


class _SubSection:
    """A section linked as one sub-element of an object (PartDesign: a face or an edge of a body)."""

    def __init__(self, obj, sub):
        self.Name, self.Shape = f"{obj.Name}.{sub}", obj.getSubObject(sub)


def _links(obj) -> list:
    """``(object, sub-element or None)`` per section of the loft feature `obj`, in loft order."""
    links = list(getattr(obj, "Sections", None) or ())
    profile = getattr(obj, "Profile", None)  # PartDesign: the first section
    if profile is not None:
        links.insert(0, profile)
    found = []
    for link in links:
        target, subs = (link[0], [s for s in (link[1] or ()) if s]) if isinstance(link, (list, tuple)) else (link, [])
        if target is not None:
            found.append((target, subs[0] if len(subs) == 1 else None))
    return found


def feature_sections(obj):
    """(sections in loft order, closed) of the loft feature `obj`; None for any other object."""
    if getattr(obj, "TypeId", "") not in LOFT_TYPES:
        return None
    return ([target if sub is None else _SubSection(target, sub) for target, sub in _links(obj)],
            bool(getattr(obj, "Closed", False)))


def _built(obj):
    """The loft's own shape: PartDesign keeps it beside the body it was added to or cut from."""
    shape = getattr(obj, "AddSubShape", None)
    if shape is None or shape.isNull():
        shape = getattr(obj, "Shape", None)
    return None if shape is None or shape.isNull() else shape


def built_fold(obj, sections):
    """None, or the `analyse` failure of the built loft `obj` being folded through itself at one of its
    `sections` (descriptors, in loft order): read off the loft's shape, see `fold` (BUG-2728)."""
    shape = None if getattr(obj, "Closed", False) else _built(obj)
    if shape is None:
        return None

    def piece(edge):
        ends = edge.Vertexes
        if len(ends) != 2:
            return None
        a, b = (tuple(v.Point) for v in ends)

        def points():
            found = [tuple(p) for p in edge.discretize(Number=RAIL_SEGMENTS * (len(sections) - 1) + 1)]
            return found if _norm(_sub(found[0], a)) <= _norm(_sub(found[0], b)) else found[::-1]

        return a, b, points

    station = fold(sections, [p for p in map(piece, shape.Edges) if p is not None])
    if station is None:
        return None
    name = sections[station]["name"]
    return ("LOFT_FAILED",
            f"the loft is folded through itself at section {name} (station {station}): its surface joins that "
            f"section's outline to its neighbour's in the opposite direction, so the solid is a wrong shape "
            f"OpenCascade reports valid",
            "loft with check_compatibility false (Part::Loft CheckCompatibility off) and the sections drawn in the "
            "same direction", station)


def _loft_failure(obj, links):
    if len(links) < 2:
        return None
    sections = [describe(target if sub is None else _SubSection(target, sub)) for target, sub in links]
    closed = bool(getattr(obj, "Closed", False))
    hint = "Turn Closed off, or give sections that form a ring." if closed else ""
    return analyse(sections, closed)[1] or built_fold(obj, sections) or _no_volume(obj, hint)


def _no_volume(obj, hint=""):
    """The failure of a feature whose solid the kernel built without a sound volume, or None."""
    from .safe_solid import result_problem  # noqa: PLC0415

    shape = _built(obj)
    if shape is None or not shape.Solids or not result_problem(shape, shape):
        return None
    return NO_VOLUME, "the result has no sound volume", hint, None


def _sweep_failure(obj):
    from .features import sweep_fault  # noqa: PLC0415

    text = sweep_fault(obj)
    return (SWEEP_FOLDS, text, "", None) if text else _no_volume(obj)


def _guided_failure(obj):
    from .network import _named  # noqa: PLC0415

    return check_guided(_named(obj.Profiles), _named(obj.Guides))


#: BUG-2725: the verdict of each loft feature, kept with the shapes it was reached from: {(document, feature):
#: (signature, input shapes, fault)}. Reading a loft's sections costs milliseconds (rings, self-intersection),
#: and every command and every inspection asks about every loft; a verdict is good until an input changes.
_VERDICTS: dict = {}
_VERDICT_LIMIT = 4096


def _same_shape(a, b) -> bool:
    """The same geometry at the same place: the kernel shape is shared, so nothing was rebuilt in between (the
    kept shape cannot be freed and its address reused, so a new shape is never taken for it)."""
    return a.isEqual(b) or (a.isPartner(b) and a.Orientation == b.Orientation and a.Matrix == b.Matrix)


def fault(obj):
    """None, or ``{code, message, hint, station}``: why the loft feature `obj` is wrong for the sections it has
    now, by the rules CAD.LOFT refuses with. OpenCascade builds such a loft and reports it valid (BUG-2722); so
    does the Gordon builder of a guided loft (BUG-2726).
    None for an object that is not a loft feature and for sections the reader cannot describe.

    A loft over sound sections that OpenCascade built folded through itself is LOFT_FAILED (BUG-2728).

    The verdict is reused while the loft and the objects its sections come from keep their shapes (BUG-2725)."""
    if getattr(obj, "TypeId", "") in LOFT_TYPES:
        links = _links(obj)
        signature = ("loft", bool(getattr(obj, "Closed", False)),
                     tuple((getattr(target, "Name", None), sub) for target, sub in links))
        owners = [target for target, _ in links]
        if getattr(obj, "Shape", None) is not None:
            owners.append(obj)  # BUG-2728: the verdict is also read off the loft as it was built
        compute = lambda: _loft_failure(obj, links)  # noqa: E731
    elif is_guided(obj):
        try:
            curves = [[(target, tuple(subs or ())) for target, subs in family] for family in (obj.Profiles, obj.Guides)]
        except Exception:  # noqa: BLE001 - not the feature this reader knows
            return None
        signature = ("guided", *(tuple((target.Name, subs) for target, subs in family) for family in curves))
        owners = [target for family in curves for target, _ in family]
        compute = lambda: _guided_failure(obj)  # noqa: E731
    elif is_sweep(obj):
        try:
            path, subs = obj.Spine
            links = _links(obj)
            signature = ("sweep", path.Name, tuple(subs or ()), tuple((target.Name, sub) for target, sub in links))
            owners = [*(target for target, _ in links), path, obj]  # every option of a sweep is in its own shape
        except Exception:  # noqa: BLE001 - not the feature this reader knows
            return None
        compute = lambda: _sweep_failure(obj)  # noqa: E731
    else:
        return None
    try:
        shapes = [owner.Shape for owner in owners]
        key = (obj.Document.Name, obj.Name)
        hit = _VERDICTS.get(key)
        if (hit is not None and hit[0] == signature and len(hit[1]) == len(shapes)
                and all(_same_shape(a, b) for a, b in zip(hit[1], shapes))):
            return dict(hit[2]) if hit[2] else None
    except Exception:  # noqa: BLE001 - shapes with no identity to compare (a test double): judged every time
        key = None
    try:
        failure = compute()
    except Exception:  # noqa: BLE001 - not sections this reader knows: the kernel's own verdict stands
        return None
    found = None
    if failure is not None:
        code, message, hint, station = failure
        found = {"code": code, "message": message, "hint": hint, "station": station}
    if key is not None:
        if len(_VERDICTS) >= _VERDICT_LIMIT and key not in _VERDICTS:
            _VERDICTS.clear()
        _VERDICTS[key] = (signature, shapes, found)
    return dict(found) if found else None


def faults(objects) -> dict:
    """{name: fault} of the loft features among `objects` that are wrong for their sections."""
    found = {}
    for obj in objects:
        if is_loft(obj):
            failure = fault(obj)
            if failure is not None:
                found[obj.Name] = failure
    return found


def lofts_using(obj) -> list:
    """`obj` when it is a loft feature, and the loft features built on it (directly or through other features)."""
    users = [obj, *(getattr(obj, "InListRecursive", None) or ())]
    return [o for o in users if is_loft(o)]


def blamed(obj, found: dict):
    """(loft name, fault) of the faulty loft `obj` is or is built on, from `found` (`faults`); None otherwise."""
    if not found:
        return None
    for candidate in [obj, *(getattr(obj, "OutListRecursive", None) or ())]:
        name = getattr(candidate, "Name", None)
        if name in found:
            return name, found[name]
    return None


def feature_error(obj, failure, operation: str) -> GeometryError:
    """The refusal of a command that would leave the loft feature `obj` with the fault `failure`."""
    if failure["code"] == NO_VOLUME:
        reason = "the result has no sound volume. Nothing was changed."
        if failure["hint"]:
            reason = ("the result has no sound volume. Nothing was changed. Turn Closed off, or give sections that form "
                      "a ring.")
        return input_error(GeometryError(f"{obj.Label}: {reason}"))
    if failure["code"] == SWEEP_FOLDS:
        return input_error(GeometryError(f"{obj.Label}: {failure['message']}"))
    error = LoftPrecheckError(failure["code"], f"{operation}: loft {obj.Name}: {failure['message']}; OpenCascade "
                              f"builds such a loft as a wrong shape it reports valid, so the command was refused",
                              failure["hint"], {"station": failure["station"]})
    error.object = obj.Name
    return error


def _grid(face, nu: int, nv: int):
    u0, u1, v0, v1 = face.ParameterRange
    points = []
    for i in range(nu + 1):
        u = u0 + (u1 - u0) * i / nu
        for j in range(nv + 1):
            p = face.valueAt(u, v0 + (v1 - v0) * j / nv)
            points.append((p.x, p.y, p.z))
    return points


def deviation(loft_obj, section_objs) -> dict:
    """PLAN-022 R1 ``deviation`` of a built loft: the largest distance from its lateral surface to the rule surface
    of its sections (straight lines between neighbouring sections), overall (``max_mm``, ``max_rel`` of the loft's
    diagonal) and per span, plus the section report and ``compatible``.

    The built surface is sampled on a parameter grid; each sample's nearest point on a dense grid of each span's
    ruled surface gives its span and a first distance, and the worst samples of each span are measured exactly
    against that span's ruled faces."""
    import numpy as np  # noqa: PLC0415
    import Part  # noqa: PLC0415
    from .loft_sections import as_section  # noqa: PLC0415

    report, _ = analyse([describe(o) for o in section_objs], bool(getattr(loft_obj, "Closed", False)))
    shape = loft_obj.Shape
    wires = []
    for obj in section_objs:
        section = as_section(obj.Shape)
        wires.append(section.Wires[0] if section.Wires else section.Vertexes[0])
    spans = len(wires) - 1
    ends = []  # (centre, unit normal) of each closed planar end section: its cap lies in that plane
    for wire in (wires[0], wires[-1]):
        if getattr(wire, "Edges", None) and wire.isClosed():
            ring = [(v.x, v.y, v.z) for v in wire.discretize(Number=RING_POINTS)]
            normal = ring_normal(ring)
            if normal is not None:
                ends.append((tuple(sum(p[k] for p in ring) / len(ring) for k in range(3)), normal))
    flat = 1e-6 * max(float(shape.BoundBox.DiagonalLength), 1.0)

    def on_end(face):
        points = _grid(face, 3, 3)
        return any(all(abs(_dot(_sub(p, centre), normal)) <= flat for p in points) for centre, normal in ends)

    lateral = [f for f in shape.Faces if not on_end(f)] or list(shape.Faces)
    built = np.array([p for f in lateral for p in _grid(f, 24, 8 * spans)], dtype=float)
    ruled, clouds = [], []
    for k in range(spans):
        part = Part.makeLoft([wires[k], wires[k + 1]], False, True)
        ruled.append(part)
        clouds.append(np.array([p for f in part.Faces for p in _grid(f, 24, 8)], dtype=float))
    cloud = np.concatenate(clouds)
    owner = np.concatenate([np.full(len(c), k) for k, c in enumerate(clouds)])
    best = np.empty(len(built))
    span_of = np.empty(len(built), dtype=int)
    cloud_sq = (cloud ** 2).sum(1)
    for start in range(0, len(built), 512):
        chunk = built[start:start + 512]
        d2 = (chunk ** 2).sum(1)[:, None] + cloud_sq[None, :] - 2.0 * chunk @ cloud.T
        nearest = d2.argmin(1)
        best[start:start + 512] = np.sqrt(np.maximum(d2[np.arange(len(chunk)), nearest], 0.0))
        span_of[start:start + 512] = owner[nearest]
    per_span = []
    for k in range(spans):
        rows = np.flatnonzero(span_of == k)
        worst = 0.0
        for index in rows[np.argsort(best[rows])[::-1][:3]]:
            vertex = Part.Vertex(*built[index])
            worst = max(worst, float(ruled[k].distToShape(vertex)[0]))
        per_span.append({"from_station": k, "to_station": k + 1, "max_mm": round(worst, 6)})
    max_mm = max([s["max_mm"] for s in per_span] + [0.0])
    diagonal = float(shape.BoundBox.DiagonalLength) or 1.0
    return {"max_mm": round(max_mm, 6), "max_rel": round(max_mm / diagonal, 8), "per_span": per_span,
            "sections": [{k: row[k] for k in ("station", "name", "edges", "closed", "self_intersecting", "offset_mm")}
                         for row in report["sections"]],
            "compatible": report["compatible"]}


def section_report(section_objs, closed_loft: bool = False) -> dict:
    """The ``deviation`` block of a loft that was not built: sections and ``compatible``, no distances."""
    report, _ = analyse([describe(o) for o in section_objs], closed_loft)
    return {"max_mm": None, "max_rel": None, "per_span": [],
            "sections": [{k: row[k] for k in ("station", "name", "edges", "closed", "self_intersecting", "offset_mm")}
                         for row in report["sections"]],
            "compatible": report["compatible"]}
