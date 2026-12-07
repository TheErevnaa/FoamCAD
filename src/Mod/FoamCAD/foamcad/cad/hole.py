# SPDX-License-Identifier: LGPL-2.1-or-later
"""Hole tool geometry for CAD.HOLE (TI-B-001, TI-F-006).

A hole is placed on a face: a point on it and the direction into the material
(the reversed face normal).  Every hole type is built along that drilling
axis, measured from the picked point:

    z < 0   clearance above the face, so the cut never ends flush on it
    z = 0   the picked face
    z > 0   into the material

The tool is a FeaturePython object that stores the point and direction in the
base's placement frame.  It rebuilds on recompute, so moving the base carries
the hole and a Through All hole stays through when the base grows.
"""

from __future__ import annotations

import json
import math

HOLE_TYPES = ("simple", "counterbore", "countersink", "tapped", "slot", "pipe_tap")
#: up_to_surface / up_to_vertex end at a picked face or vertex; offset ends a
#: set distance (end_offset, + beyond / - short of) from a picked face (FT-6).
END_CONDITIONS = ("through_all", "blind", "up_to_next", "up_to_surface", "up_to_vertex", "offset")
LIMIT_CONDITIONS = ("up_to_surface", "up_to_vertex", "offset")


def default_end_condition(params) -> str:
    """CAD.HOLE's end condition: the given one; else blind when ``through=false``, or when a ``depth`` is given
    and ``through`` is not (BUG-3441: the depth was silently dropped for a through-all hole; the Hole panel
    shows Depth only for Blind); else through_all."""
    end = params.get("end_condition")
    if end:
        return str(end).strip().lower()
    if params.get("through") is not None:
        return "through_all" if bool(params["through"]) else "blind"
    return "blind" if params.get("depth") is not None else "through_all"

# Pipe threads: designation -> (major diameter mm, pitch mm, tap-drill mm, tapered).
# BSPP "G" is parallel; BSPT "R"/"Rc" and NPT are tapered 1:16 on diameter.
_PIPE = {"1/8": (9.728, 0.907, 8.8), "1/4": (13.157, 1.337, 11.8), "3/8": (16.662, 1.337, 15.2),
         "1/2": (20.955, 1.814, 19.0), "3/4": (26.441, 1.814, 24.5), "1": (33.249, 2.309, 30.5)}
_NPT = {"1/8": (10.287, 0.941, 8.73), "1/4": (13.716, 1.411, 11.11), "3/8": (17.145, 1.411, 14.68),
        "1/2": (21.336, 1.814, 18.26), "3/4": (26.67, 1.814, 23.4), "1": (33.401, 2.209, 29.4)}
PIPE_TAPER = 1.0 / 16.0  # diameter change per unit depth of a tapered pipe thread


# ISO 261 coarse pitch (mm) by nominal diameter, for a bare "M8".
_ISO_COARSE = {1.6: 0.35, 2: 0.4, 2.5: 0.45, 3: 0.5, 4: 0.7, 5: 0.8, 6: 1.0, 8: 1.25,
               10: 1.5, 12: 1.75, 14: 2.0, 16: 2.0, 20: 2.5, 24: 3.0, 30: 3.5, 36: 4.0}


def thread_info(text):
    """(nominal diameter, pitch) in mm for "M8" or "M8x1.25"; None if not metric.

    The thread is cosmetic: CAD.HOLE cuts the tap drill and records these on
    the result; no helix is modelled.
    """
    t = str(text or "").strip().upper().replace(" ", "").replace("×", "X")
    if not t.startswith("M"):
        return None
    size, _, pitch = t[1:].partition("X")
    try:
        nominal = float(size)
        pitch = float(pitch) if pitch else _ISO_COARSE.get(nominal if nominal % 1 else int(nominal))
    except ValueError:
        return None
    return None if pitch is None else (nominal, pitch)


def pipe_thread_info(text):
    """(major diameter, pitch, tap drill, tapered) in mm for "G1/4", "NPT1/2", "Rc3/8"; None if unknown."""
    t = str(text or "").strip().upper().replace(" ", "").replace("-", "")
    for prefix, table, tapered in (("NPT", _NPT, True), ("RC", _PIPE, True), ("RP", _PIPE, False),
                                   ("G", _PIPE, False), ("R", _PIPE, True)):
        if t.startswith(prefix) and t[len(prefix):] in table:
            return (*table[t[len(prefix):]], tapered)
    return None


class HoleSpec:
    """Plain hole parameters in millimetres and degrees."""

    def __init__(self, diameter, hole_type="simple", end_condition="through_all",
                 depth=0.0, tip_angle=0.0, cbore_diameter=0.0, cbore_depth=0.0,
                 csink_diameter=0.0, csink_angle=90.0, thread="",
                 slot_length=0.0, slot_angle=0.0, limit_depth=None, end_offset=0.0, series=(), start_offset=0.0):
        self.diameter = float(diameter)
        self.hole_type = str(hole_type or "simple").lower()
        self.end_condition = str(end_condition or "through_all").lower()
        self.depth = float(depth or 0.0)
        self.tip_angle = float(tip_angle or 0.0)
        self.cbore_diameter = float(cbore_diameter or 0.0)
        self.cbore_depth = float(cbore_depth or 0.0)
        self.csink_diameter = float(csink_diameter or 0.0)
        self.csink_angle = float(csink_angle or 90.0)
        self.thread = str(thread or "")
        self.slot_length = float(slot_length or 0.0)
        self.slot_angle = float(slot_angle or 0.0)
        #: Depth to the picked up-to face/vertex, measured from the hole's start;
        #: the caller resolves it (it follows the limit when the model changes).
        self.limit_depth = None if limit_depth is None else float(limit_depth)
        self.end_offset = float(end_offset or 0.0)
        #: PLAN-029 P29-172 (upstream f394f1b669): the hole starts this far along the drilling direction from the
        #: drilled face (+ into the material, - above it); every depth is measured from that start. 0 = on the face.
        self.start_offset = float(start_offset or 0.0)
        #: Stepped hole: ((diameter, depth or None), ...) stages along the axis; the last may be None (through).
        self.series = tuple((float(d), None if z is None else float(z)) for d, z in (series or ()))

    def validate(self):
        """Return an error message, or None when the spec is buildable."""
        if self.hole_type not in HOLE_TYPES:
            return f"unknown hole type {self.hole_type!r}; supported: {', '.join(HOLE_TYPES)}"
        if self.end_condition not in END_CONDITIONS:
            return (f"unknown end condition {self.end_condition!r}; "
                    f"supported: {', '.join(END_CONDITIONS)}")
        if self.diameter <= 0:
            return f"diameter must be positive, got {self.diameter} mm"
        if self.hole_type == "slot":
            if self.slot_length <= 0:
                return f"a slot hole needs a positive slot_length (centre to centre), got {self.slot_length} mm"
            if self.tip_angle > 0:
                return "a slot hole has a flat bottom; leave the tip angle at 0"
        if self.hole_type == "pipe_tap":
            info = pipe_thread_info(self.thread)
            if info is None:
                return (f"pipe tap needs a pipe thread such as G1/4, Rc3/8 or NPT1/2, got {self.thread!r}; "
                        f"sizes: {', '.join(sorted(_PIPE, key=lambda k: _PIPE[k][0]))}")
            if info[3] and self.end_condition == "through_all":
                return "a tapered pipe thread needs a depth: use Blind or an up-to end, not Through All"
        for index, (d, z) in enumerate(self.series):
            if d <= 0:
                return f"series stage {index + 1}: diameter must be positive, got {d} mm"
            if z is None and index != len(self.series) - 1:
                return f"series stage {index + 1}: only the last stage may omit its depth (it runs through)"
            if z is not None and z <= 0:
                return f"series stage {index + 1}: depth must be positive, got {z} mm"
        if self.end_condition == "blind" and self.depth <= 0:
            return f"a blind hole needs a positive depth, got {self.depth} mm"
        if not 0 <= self.tip_angle < 180:
            return f"tip angle must be 0 (flat) or below 180 degrees, got {self.tip_angle}"
        if self.hole_type == "counterbore":
            if self.cbore_diameter <= self.diameter:
                return (f"counterbore diameter ({self.cbore_diameter} mm) must exceed "
                        f"the hole diameter ({self.diameter} mm)")
            if self.cbore_depth <= 0:
                return f"counterbore depth must be positive, got {self.cbore_depth} mm"
        if self.hole_type == "countersink":
            if self.csink_diameter <= self.diameter:
                return (f"countersink diameter ({self.csink_diameter} mm) must exceed "
                        f"the hole diameter ({self.diameter} mm)")
            if not 0 < self.csink_angle < 180:
                return f"countersink angle must be between 0 and 180 degrees, got {self.csink_angle}"
        return None


def _clearance(shape):
    return max(1.0, shape.BoundBox.DiagonalLength * 0.01)


def depth_to_next(shape, point, direction):
    """Depth from ``point`` to where the drill line first leaves the material.

    Returns ``(depth, gap)``: ``gap`` is the free distance to the next wall, or
    None when nothing lies beyond.  None depth means the line misses the solid.
    """
    import Part  # noqa: PLC0415

    length = shape.BoundBox.DiagonalLength * 2.0 + 1.0
    start = point - direction * 1e-3
    line = Part.LineSegment(start, start + direction * length).toShape()
    spans = []
    for edge in shape.common(line).Edges:
        ends = sorted((v.Point - point).dot(direction) for v in edge.Vertexes)
        if len(ends) == 2 and ends[1] > 1e-6:
            spans.append((ends[0], ends[1]))
    spans.sort()
    if not spans:
        return None, None
    depth = spans[0][1]
    gap = spans[1][0] - depth if len(spans) > 1 else None
    return depth, gap


def limit_depth_of(shape, point, direction):
    """Depth along ``direction`` from ``point`` to a picked Face or Vertex ``shape``.

    A vertex is projected on the drill axis.  A face is met where the drill line
    crosses its surface (the nearest crossing ahead of the start, else the nearest
    at all); a surface the line misses falls back to the face centre's projection.
    """
    import Part  # noqa: PLC0415

    direction = direction * (1.0 / direction.Length)
    if shape.ShapeType == "Vertex":
        return (shape.Point - point).dot(direction)
    if shape.ShapeType != "Face":
        raise ValueError(f"an up-to limit must be a face or a vertex, not a {shape.ShapeType.lower()}")
    try:
        crossings = [p.X * direction.x + p.Y * direction.y + p.Z * direction.z
                     - (point.x * direction.x + point.y * direction.y + point.z * direction.z)
                     for group in Part.Line(point, point + direction).intersect(shape.Surface)
                     for p in group]
    except Exception:  # noqa: BLE001 - parallel plane / unsupported surface
        crossings = []
    ahead = [d for d in crossings if d > 1e-6]
    if ahead:
        return min(ahead)
    if crossings:
        return min(crossings, key=abs)
    return (shape.CenterOfMass - point).dot(direction)


def _reference_axis(direction):
    """A unit vector square to ``direction``: global X (else Y) with the axis part removed."""
    import FoamApp  # noqa: PLC0415

    for seed in (FoamApp.Vector(1, 0, 0), FoamApp.Vector(0, 1, 0)):
        ref = seed - direction * seed.dot(direction)
        if ref.Length > 1e-6:
            return ref * (1.0 / ref.Length)
    return FoamApp.Vector(1, 0, 0)


def _cutter(radius, length, z0, height, point, direction, slot_length=0.0, slot_angle=0.0, taper=0.0):
    """One drilled profile: a round bore or a slot (stadium), ``height`` long from depth ``z0``."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    start = point + direction * z0
    if slot_length > 0:
        ref = _reference_axis(direction)
        ref = FoamApp.Rotation(direction, slot_angle).multVec(ref)
        side = direction.cross(ref)
        half = slot_length / 2.0
        a, b = start - ref * half, start + ref * half
        body = Part.makeCylinder(radius, height, a, direction).fuse(Part.makeCylinder(radius, height, b, direction))
        corners = [a + side * radius, b + side * radius, b - side * radius, a - side * radius, a + side * radius]
        box = Part.Face(Part.makePolygon(corners)).extrude(direction * height)
        return body.fuse(box).removeSplitter()
    if taper:  # ``radius`` is the radius at depth 0; the bore narrows ``taper`` per unit depth on diameter
        top = radius - z0 * taper / 2.0
        end = max(radius - (z0 + height) * taper / 2.0, radius * 0.05)
        return Part.makeCone(top, end, height, start, direction)
    return Part.makeCylinder(radius, height, start, direction)


def build_tool(shape, point, direction, spec: HoleSpec):
    """The tool solid for ``spec`` drilled at ``point`` along ``direction``."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    direction = FoamApp.Vector(direction)
    direction.normalize()
    clearance = _clearance(shape)
    lead = clearance  # the cut starts this far above its start, so it never starts flush on the face
    if spec.start_offset:  # P29-172: the start moves along the drill axis; a start inside the material has no lead-in
        point = point + direction * spec.start_offset
        lead = clearance if spec.start_offset < 0 else 0.0
    radius = spec.diameter / 2.0
    tip = None
    if spec.end_condition == "through_all":
        depth = shape.BoundBox.DiagonalLength * 2.0
    elif spec.end_condition == "up_to_next":
        depth, gap = depth_to_next(shape, point, direction)
        if depth is None:
            raise ValueError("the hole axis does not enter the body at the picked point")
        depth += min(clearance, gap / 2.0) if gap else clearance
    elif spec.end_condition in LIMIT_CONDITIONS:
        if spec.limit_depth is None:
            raise ValueError(f"an {spec.end_condition} hole needs the face or vertex to end at (up_to=)")
        depth = (spec.limit_depth - spec.start_offset
                 + (spec.end_offset if spec.end_condition == "offset" else 0.0))  # limit_depth is from the face
        if depth <= 1e-6:
            raise ValueError(f"the end limit lies {depth:.4g} mm from the hole start; it must be ahead "
                             "of the drilled face, along the drilling direction")
    else:
        depth = spec.depth
        if spec.tip_angle > 0:
            tip = radius / math.tan(math.radians(spec.tip_angle) / 2.0)

    axis = direction

    def at(z):
        return point + direction * z

    slot = spec.slot_length if spec.hole_type == "slot" else 0.0
    taper = 0.0
    if spec.hole_type == "pipe_tap":
        taper = PIPE_TAPER if (pipe_thread_info(spec.thread) or (0, 0, 0, False))[3] else 0.0
    if spec.series:
        parts, z = [], 0.0
        stages = list(spec.series)
        for index, (diameter, stage_depth) in enumerate(stages):
            end = depth if index == len(stages) - 1 and stage_depth is None else z + (stage_depth or 0.0)
            start = -lead if index == 0 else z - 1e-3
            parts.append(_cutter(diameter / 2.0, 0, start, end - start, point, axis))
            z = end
    else:
        parts = [_cutter(radius, 0, -lead, depth + lead, point, axis, slot, spec.slot_angle, taper)]
    if tip and not spec.series:
        parts.append(Part.makeCone(radius, 0.0, tip, at(depth), axis))
    if spec.hole_type == "counterbore":
        parts.append(Part.makeCylinder(spec.cbore_diameter / 2.0, spec.cbore_depth + lead,
                                       at(-lead), axis))
    elif spec.hole_type == "countersink":
        outer = spec.csink_diameter / 2.0
        height = (outer - radius) / math.tan(math.radians(spec.csink_angle) / 2.0)
        if lead > 0.0:
            parts.append(Part.makeCylinder(outer, lead, at(-lead), axis))
        parts.append(Part.makeCone(outer, radius, height, at(0.0), axis))
    tool = parts[0]
    for extra in parts[1:]:
        tool = tool.fuse(extra)
    # Built in world coordinates with an identity placement: a Part feature
    # re-applies its own Placement to the Shape it is given.
    return tool.removeSplitter() if len(parts) > 1 else tool


#: BUG-4216: how far a given hole centre may lie off the drilled face (view picks and typed values round).
OFF_FACE_MM = 0.01


def face_frame(face, position=None, off_face=None):
    """Point on ``face`` and the drilling direction there (into the material).

    ``off_face``: refuse a ``position`` farther than this from the face (mm). BUG-4216: the centre typed for the
    flange top (45, -25) was dropped onto a picked side face 15 mm away and Through All cut 7618 mm3 sideways with
    no word. Left None where a stored seat re-finds a moved face (the hole follows it)."""
    point = face.CenterOfMass if position is None else position
    u, v = face.Surface.parameter(point)
    on_face = face.valueAt(u, v)
    if not face.isInside(on_face, 1e-6, True):
        if position is None:
            raise ValueError("the face centre is not on the face; pick a point on it")
        raise ValueError("the picked point is not on the selected face")
    if off_face is not None and position is not None and (on_face - position).Length > off_face:
        raise ValueError("the hole centre is %.4g mm off the selected face; pick the face the centre lies on, or "
                         "type a centre on this face" % (on_face - position).Length)
    normal = face.normalAt(u, v)
    normal.normalize()
    return on_face, normal * -1.0


def snap_pick(face, point, limit):
    """BUG-4320: a view pick on ``face`` moved onto its exact surface. The view picks the displayed mesh, which
    lies up to its deflection off a curved face (0.034 mm on the drone's FilletFinBoom.Face27, over the BUG-4216
    limit), so a pick whose foot is inside the face and at most ``limit`` (mm, the mesh deflection) away is put on
    the face; any other point is returned unchanged for the centre check to judge. Typed centres never come here."""
    try:
        u, v = face.Surface.parameter(point)
        on_face = face.valueAt(u, v)
    except Exception:  # noqa: BLE001 - no projection: leave the point to the check
        return point
    if (on_face - point).Length > limit or not face.isInside(on_face, 1e-6, True):
        return point
    return on_face


def pick_deflection(length_x, length_y, length_z, deviation=0.5):
    """BUG-4320: the deflection (mm) of a shape's display mesh, as the Part view provider tessellates it: its
    Deviation (%) of the box's summed sides over 300 (BRepMesh linear deflection), never under OFF_FACE_MM."""
    return max(OFF_FACE_MM, (length_x + length_y + length_z) / 300.0 * deviation)


def seat(shape, face_name, point, direction):
    """(FaceN, point, drilling direction) the hole tool stands on now: the stored face when its frame at ``point``
    still drills the same way, else the face `reseat` finds on the drill axis (BUG-3870); None when none does.
    BUG-4215: shared by the recompute and the re-edit form, which must show the face the hole really stands on
    (W1f HoleL's stored HoleR.Face10 had been renumbered onto another face 21 mm away)."""
    if face_name:
        try:
            seated, normal = face_frame(shape.getElement(face_name), point)
            if normal.dot(direction) > 0.5:
                return face_name, seated, normal
        except Exception:  # noqa: BLE001 - the stored name is gone or does not cross the axis
            pass
    found = _reseat(shape, point, direction)
    return None if found is None else (found[2], found[0], found[1])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _scaled(a, k):
    return (a[0] * k, a[1] * k, a[2] * k)


def _unit(a):
    length = math.sqrt(_dot(a, a))
    return None if length < 1e-9 else _scaled(a, 1.0 / length)


def centre_from_lines(normal, middle, lines, distances):
    """BUG-4218: the point of the plane (``normal`` through ``middle``) that lies ``distances[i]`` from
    ``lines[i]`` = (point, direction), measured in that plane on the side of ``middle`` (the face's inside).

    Float triples in, a float triple out; ValueError in words for an edge square to the face, an edge through
    the middle, or parallel edges."""
    n3 = _unit(normal)
    rows = []
    for index, ((point, direction), distance) in enumerate(zip(lines, distances), start=1):
        along = _unit(tuple(d - n * _dot(direction, n3) for d, n in zip(direction, n3)))
        if along is None:
            raise ValueError("edge %d stands square to the face; pick an edge that runs along it" % index)
        across = _unit(_cross(n3, along))
        side = _dot(tuple(m - p for m, p in zip(middle, point)), across)
        if abs(side) < 1e-9:
            raise ValueError("edge %d runs through the middle of the face; pick an edge of its outline" % index)
        if side < 0:
            across = _scaled(across, -1.0)
        rows.append((across, _dot(across, point) + float(distance)))
    (n1, b1), (n2, b2) = rows
    det = _dot(n1, _cross(n2, n3))
    if abs(det) < 1e-6:
        raise ValueError("the two edges are parallel; pick two edges that meet at an angle (one along X and one "
                         "along Y of the face, say)")
    b3 = _dot(n3, middle)
    terms = (_scaled(_cross(n2, n3), b1), _scaled(_cross(n3, n1), b2), _scaled(_cross(n1, n2), b3))
    return tuple(sum(term[i] for term in terms) / det for i in range(3))


def centre_from_edges(face, edges, distances):
    """BUG-4218: the hole centre on planar ``face`` at ``distances`` (mm) from two straight ``edges``, inside the
    face. The edges are read again on every recompute, so the centre follows them (a flange resize)."""
    if type(face.Surface).__name__ != "Plane":
        raise ValueError("a position from edges needs a flat face")
    lines = []
    for index, edge in enumerate(edges, start=1):
        if type(getattr(edge, "Curve", None)).__name__ not in ("Line", "LineSegment"):
            raise ValueError("edge %d is not straight; a position from edges is measured from straight edges"
                             % index)
        a, b = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
        lines.append(((a.x, a.y, a.z), (b.x - a.x, b.y - a.y, b.z - a.z)))
    middle = face.CenterOfMass
    u, v = face.Surface.parameter(middle)
    normal = face.normalAt(u, v)
    return centre_from_lines((normal.x, normal.y, normal.z), (middle.x, middle.y, middle.z), lines, distances)


def reseat(shape, point, direction):
    """BUG-3870: the drilled face found again on the drill axis when its stored name now names another face.

    A taller boss renumbers its faces, so "Face13" no longer was the boss top and the counterbore stayed at the
    old height, capped under a plug, with no warning. The planar face facing the same way that the drill axis
    crosses nearest the old seat is taken; (point on it, drilling direction) or None when no face qualifies.
    """
    found = _reseat(shape, point, direction)
    return None if found is None else found[:2]


def _reseat(shape, point, direction):
    """`reseat` with the face's name: (point, drilling direction, "FaceN") or None."""
    best = None
    for index, face in enumerate(shape.Faces, start=1):
        if type(face.Surface).__name__ != "Plane":
            continue
        try:
            seated, normal = face_frame(face, point)
        except Exception:  # noqa: BLE001 - the axis does not cross this face
            continue
        if normal.dot(direction) <= 1.0 - 1e-6:
            continue
        distance = (seated - point).Length
        if best is None or distance < best[0]:
            best = (distance, seated, normal, "Face%d" % index)
    return None if best is None else best[1:]


_SPEC_PROPERTIES = (
    ("App::PropertyString", "HoleType", "hole_type"),
    ("App::PropertyString", "EndCondition", "end_condition"),
    ("App::PropertyLength", "Diameter", "diameter"),
    ("App::PropertyLength", "Depth", "depth"),
    ("App::PropertyAngle", "TipAngle", "tip_angle"),
    ("App::PropertyLength", "CounterboreDiameter", "cbore_diameter"),
    ("App::PropertyLength", "CounterboreDepth", "cbore_depth"),
    ("App::PropertyLength", "CountersinkDiameter", "csink_diameter"),
    ("App::PropertyAngle", "CountersinkAngle", "csink_angle"),
    ("App::PropertyString", "Thread", "thread"),
    ("App::PropertyLength", "SlotLength", "slot_length"),
    ("App::PropertyAngle", "SlotAngle", "slot_angle"),
    ("App::PropertyDistance", "EndOffset", "end_offset"),
    ("App::PropertyDistance", "StartOffset", "start_offset"),  # P29-172; a hole saved before it reads 0
)


def _value(prop):
    return float(getattr(prop, "Value", prop))


class HoleToolFeature:
    """FeaturePython proxy that rebuilds the hole tool from its base."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, base, face_name, local_point, local_direction, spec: HoleSpec,
              extra_points=(), limit=None, edges=()):
        """``extra_points``: further drill points (base-local) cut by the same tool (multi-point
        placement); ``limit``: (object, "FaceN"/"VertexN") an up-to end follows when the model changes;
        ``edges``: BUG-4218 position from edges, ((object, "EdgeN"), distance mm) twice: the centre is measured
        from those edges on every recompute (PositionEdge1/2, EdgeDistance1/2, which an expression may drive)."""
        obj.addProperty("App::PropertyLink", "HoleBase", "Hole")
        obj.addProperty("App::PropertyString", "HoleFace", "Hole")
        obj.HoleFace = str(face_name or "")
        obj.addProperty("App::PropertyVector", "LocalPoint", "Hole")
        obj.addProperty("App::PropertyVector", "LocalDirection", "Hole")
        obj.addProperty("App::PropertyVectorList", "ExtraPoints", "Hole",
                        "Further drill points of a multi-point hole, in the base's frame")
        obj.addProperty("App::PropertyString", "Series", "Hole",
                        "Stepped hole stages as JSON [[diameter mm, depth mm or null], ...]")
        obj.addProperty("App::PropertyLinkSub", "HoleLimit", "Hole",
                        "Face or vertex an up-to / offset end condition follows")
        for kind, name, attr in _SPEC_PROPERTIES:
            obj.addProperty(kind, name, "Hole")
            value = getattr(spec, attr)
            setattr(obj, name, value)
        obj.HoleBase = base
        obj.LocalPoint = local_point
        obj.LocalDirection = local_direction
        obj.ExtraPoints = list(extra_points)
        obj.Series = json.dumps([list(stage) for stage in spec.series]) if spec.series else ""
        if limit is not None:
            obj.HoleLimit = (limit[0], [limit[1]])
        for index, ((owner, sub), distance) in enumerate(edges, start=1):
            obj.addProperty("App::PropertyLinkSub", "PositionEdge%d" % index, "Hole",
                            "Edge the hole centre is measured from (position from edges)")
            obj.addProperty("App::PropertyDistance", "EdgeDistance%d" % index, "Hole",
                            "Distance of the hole centre from PositionEdge%d, in the face" % index)
            setattr(obj, "PositionEdge%d" % index, (owner, [sub]))
            setattr(obj, "EdgeDistance%d" % index, distance)
        HoleToolFeature(obj)

    @staticmethod
    def edge_centre(obj, face):
        """BUG-4218: the stored position from edges evaluated on ``face`` now, or None for a hole without one."""
        links = [getattr(obj, "PositionEdge%d" % index, None) for index in (1, 2)]
        if not all(link and link[0] is not None and link[1] for link in links):
            return None
        edges = []
        for owner, subs in links:
            sub = subs if isinstance(subs, str) else subs[0]
            try:
                edges.append(owner.Shape.getElement(sub))
            except Exception as exc:
                raise ValueError(f"the edge {owner.Label}.{sub} the hole centre is measured from is gone; "
                                 "edit the hole and pick its edges again") from exc
        distances = [_value(getattr(obj, "EdgeDistance%d" % index)) for index in (1, 2)]
        return centre_from_edges(face, edges, distances)

    @staticmethod
    def seats(obj):
        """BUG-4215: the `seat` (FaceN, point, direction) of each drill point as `execute` finds it, in the frame
        of the base's Shape (as CAD.HOLE takes a centre), None for a point without one; [] without a base face."""
        base = getattr(obj, "HoleBase", None)
        face_name = getattr(obj, "HoleFace", "")
        if base is None or not face_name:
            return []
        direction = base.Placement.Rotation.multVec(obj.LocalDirection)
        return [seat(base.Shape, face_name, base.Placement.multVec(local), direction)
                for local in [obj.LocalPoint, *getattr(obj, "ExtraPoints", ())]]

    @staticmethod
    def spec(obj) -> HoleSpec:
        values = {}
        for _kind, name, attr in _SPEC_PROPERTIES:
            if not hasattr(obj, name):  # a document saved before this property existed
                continue
            value = getattr(obj, name)
            values[attr] = value if isinstance(value, str) else _value(value)
        series = getattr(obj, "Series", "")
        if series:
            values["series"] = json.loads(series)
        return HoleSpec(**values)

    def execute(self, obj):
        base = getattr(obj, "HoleBase", None)
        if base is None or not getattr(base.Shape, "Solids", ()):
            return
        placement = base.Placement
        direction = placement.Rotation.multVec(obj.LocalDirection)
        spec = self.spec(obj)
        face_name = getattr(obj, "HoleFace", "")
        limit = getattr(obj, "HoleLimit", None)
        tools = []
        measured = None
        if face_name and getattr(obj, "PositionEdge1", None):  # BUG-4218: the centre follows its edges
            measured = self.edge_centre(obj, base.Shape.getElement(face_name))
        for local in [obj.LocalPoint, *getattr(obj, "ExtraPoints", ())]:
            point, here = placement.multVec(local), direction
            if measured is not None and not tools:
                point = type(point)(*measured)
            if face_name:
                # Re-seat on the drilled face so an offset face (a taller box, a
                # pulled top) keeps the hole starting at its surface.
                found = seat(base.Shape, face_name, point, here)
                if found is not None:
                    _face, point, here = found
            if limit and limit[0] is not None and limit[1]:
                spec.limit_depth = limit_depth_of(limit[0].Shape.getElement(limit[1][0]), point, here)
            tool = build_tool(base.Shape, point, here, spec)
            if tool.isNull() or not tool.Solids or not tool.isValid():
                raise ValueError(f"the hole tool at drill point {len(tools) + 1} is not a valid solid "
                                 f"(diameter {spec.diameter:g} mm, {spec.hole_type}, {spec.end_condition})")
            tools.append(tool)
        tool = tools[0]
        for extra in tools[1:]:
            tool = tool.fuse(extra)
        tool = tool.removeSplitter() if len(tools) > 1 else tool
        if tool.isNull() or not tool.Solids or not tool.isValid():
            raise ValueError(f"the {len(tools)} hole tools did not fuse into a valid solid")
        obj.Shape = tool

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass
