# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pattern extensions for CAD.PATTERN.LINEAR / CIRCULAR / DRIVEN (FT-11).

``ShapePattern`` is a live ``Part::FeaturePython`` that copies a solid (or the volume
enclosed by chosen faces) to a computed set of placements and fuses them in (or cuts
them out, for a depression).  The placement maths is pure and lives in the module
functions so the headless checks can test it without a document:

* ``linear_offsets`` / ``grid_placements`` -- one or two directions, uniform or
  variable spacing, skipped instances, an up-to reference that sets the count;
* ``circular_placements`` -- instances about an axis, skipped instances;
* ``curve_placements`` / ``point_placements`` / ``table_placements`` / ``fill_placements``
  -- driven patterns: along a curve, at sketch/object points, at table offsets, or
  filling a planar face on a square or staggered grid.

A plain count + spacing pattern without these options stays on the Draft array /
PartDesign pattern in ``features.py``; this module is reached only by the new options.
"""

from __future__ import annotations

import json
import math

from .face_links import followed, listed, remember, unrecorded

KINDS = ("linear", "circular", "curve", "points", "table", "fill")
DRIVERS = KINDS[2:]  # CAD.PATTERN.DRIVEN drivers (the spec's enum reads this table)
LAYOUTS = ("square", "hex")
MAX_INSTANCES = 10000  # as the Count fields of the pattern panels


class PatternExtError(Exception):
    """A pattern option that cannot be honoured; the message says what to change."""


def _fc():
    import FoamApp  # noqa: PLC0415

    return FoamApp


#: BUG-2506: the fuzzy value (mm) of the one-copy-at-a-time fuse that follows a failed one-shot fuse.
FUSE_FUZZY_MM = 1e-3


def _volume(shape) -> float:
    """The sum of the solids' volumes. OCCT integrates a compound of B-spline solids in one pass with another
    accuracy than each solid: three disjoint lofted blades measured 2298.50 mm3 as a compound and 3 x 762.28 =
    2286.84 mm3 as solids (BUG-2478 / prop_root fixtures), so a compound against its parts is not a like test."""
    return sum(solid.Volume for solid in shape.Solids)


def _fused_ok(fused, parts) -> bool:
    """A plausible union of `parts`: valid, no more solids than they hold, no smaller than the largest part and no
    larger than their sum."""
    if fused.isNull() or not fused.isValid() or not 0 < len(fused.Solids) <= sum(len(p.Solids) for p in parts):
        return False
    volumes = [_volume(p) for p in parts]
    return max(volumes) * (1 - 1e-6) <= _volume(fused) <= sum(volumes) * (1 + 1e-6)


#: BUG-4299: a copy whose box covers more than this share of the base's box (per axis, multiplied) nearly
#: coincides with it.
NEAR_COINCIDENT = 0.5
#: Surfaces OCCT's boolean handles analytically; any other face (a loft's or sweep's B-spline, an offset or
#: extrusion surface) makes a body free-form.
ANALYTIC_SURFACES = ("Plane", "Cylinder", "Cone", "Sphere", "Toroid")


def _box(shape):
    b = shape.BoundBox
    return (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)


def box_overlap(a, b) -> float:
    """The share of the smaller of boxes `a` and `b` ((xmin, ymin, zmin, xmax, ymax, zmax)) they have in common,
    taken per axis and multiplied: 1.0 for one box inside the other, 0.0 for boxes apart. A flat axis (both boxes
    thin along it) counts as shared when the boxes meet along it."""
    share = 1.0
    for k in range(3):
        common = min(a[k + 3], b[k + 3]) - max(a[k], b[k])
        if common < -1e-9:
            return 0.0
        smaller = min(a[k + 3] - a[k], b[k + 3] - b[k])
        share *= 1.0 if smaller <= 1e-9 else min(1.0, max(0.0, common) / smaller)
    return share


def free_form(shape) -> bool:
    """Whether a face of `shape` lies on a surface other than a plane, cylinder, cone, sphere or torus."""
    for face in shape.Faces:
        kind = str(getattr(face.Surface, "TypeId", type(face.Surface).__name__)).rpartition("::")[2]
        if kind.replace("Geom", "", 1) not in ANALYTIC_SURFACES:
            return True
    return False


def _same_turn(a, b) -> bool:
    """Whether shapes `a` and `b` are turned alike (a translated copy); a turned copy (a circular pattern, whose
    axis-aligned boxes say little about how much the solids share) is not judged by its box."""
    try:
        turn = b.Placement.Rotation.multiply(a.Placement.Rotation.inverted())
        return abs(float(turn.Angle)) < 1e-6
    except AttributeError:  # a shape stub without a placement: judged by its box alone
        return True


def stacked_copies(parts):
    """BUG-4299: ``(index, share, step, extent)`` when copies in `parts` (the base first) nearly coincide: copy
    ``index`` (1 or later; R12-B2: two copies too) still covers ``share`` (more than `NEAR_COINCIDENT`) of the base's
    box.
    ``step`` is the distance between the base's and the first copy's box centres, ``extent`` the base's length along
    that step (the spacing at which the copies stand apart). None otherwise, or for shapes without a box. Boxes only:
    microseconds, where the fuse it spares ran for minutes."""
    try:
        boxes = [_box(part) for part in parts]
    except Exception:  # noqa: BLE001 - a shape without a box (a stub, a null shape): nothing to tell
        return None
    base = boxes[0]
    for index in range(1, len(boxes)):
        share = box_overlap(base, boxes[index])
        if share > NEAR_COINCIDENT and _same_turn(parts[0], parts[index]):
            break
    else:
        return None
    first = boxes[1]
    delta = [(first[k] + first[k + 3] - base[k] - base[k + 3]) / 2.0 for k in range(3)]
    step = math.sqrt(sum(d * d for d in delta))
    extent = (sum(abs(d) * (base[k + 3] - base[k]) for k, d in enumerate(delta)) / step) if step > 1e-9 else 0.0
    return index, share, step, extent


def refuse_stacked_copies(parts) -> None:
    """BUG-4299: refuse at once a fuse of nearly coincident copies of a free-form base.

    Measured on the Pusher_Drone airframe (FilletFinBoom, 46 faces, 38 of them B-spline or revolved): two copies
    5 mm apart fused in 18 s into a valid solid, but three took 126 s for one multi-fuse that returned a 4-face,
    64 mm3 shell; `fuse_copies` then tried its two fallbacks, about 8 min in all on the audit laptop, before its
    refusal. Where three copies cover one region, OCCT meets near-coincident free-form faces of three solids at
    once. R12-B2 (ERE-3): two copies 5 mm apart ran 92.7 s in the GUI and then failed ("meet only on a line or at
    points", which named a flat face on the axis, not the cause), so two near copies are refused by the same rule.
    Analytic bases (a box 2 mm apart fuses in 0.02 s) and copies that overlap only in part (blades meeting at a
    hub) are left to the fuse."""
    stacked = stacked_copies(parts)
    if stacked is None:
        return
    try:
        if not free_form(parts[0]):
            return
    except Exception:  # noqa: BLE001 - a stub without faces: leave it to the fuse
        return
    index, share, step, extent = stacked
    raise PatternExtError(
        f"the copies are {step:.4g} mm apart on a body {extent:.4g} mm long along the pattern, so copy {index + 1} "
        f"still covers {100.0 * share:.1f} % of the first; fusing nearly coincident copies of a "
        f"free-form body (lofts, sweeps, fillets) can run for minutes and then fail, so it was not tried. Use a spacing of at "
        f"least {extent:.4g} mm for separate copies, or pick a feature's faces and tick Pattern picked faces to "
        f"repeat only that feature")


def fuse_copies(parts):
    """Fuse pattern instances into one shape (BUG-2506).

    One multi-fuse first. OCCT fails it when the copies all meet on one line: a flat face of the base holds the
    pattern axis, so every copy's face passes through it. The multi-fuse then leaves the copies unfused (one solid
    more than the copies, no volume removed) and removing its splitter edges raised "Bnd_Box is void". The copies
    are then fused one at a time with a 1e-3 mm fuzzy value, which resolves that contact. That result keeps its
    splitter edges: removing them failed the same way or left a 3.5 mm tolerance. A result that is still not a
    plausible union (OCCT left it invalid for some angles) is refused in plain words. Three or more nearly
    coincident copies of a free-form base (two or more) are refused before any fuse (BUG-4299,
    `refuse_stacked_copies`).
    """
    refuse_stacked_copies(parts)
    try:
        fused = parts[0].multiFuse(parts[1:]).removeSplitter()
        if _fused_ok(fused, parts):
            return fused
    except Exception:  # noqa: BLE001 - OCCT's own failure; the fallback below decides
        pass
    try:
        fused = parts[0]
        for part in parts[1:]:
            fused = fused.fuse(part, FUSE_FUZZY_MM)
    except Exception:  # noqa: BLE001
        fused = None
    if fused is None or not _fused_ok(fused, parts):
        # BUG-4005: since D47 a YZ circle's seam lies at world +Y; on the BUG-2506 loft the copy-at-a-time fuse then
        # left no solid (count 5) or an invalid one (count 6), while one fuzzy fuse of all the copies is the union
        try:
            fused = parts[0].fuse(parts[1:], FUSE_FUZZY_MM)
        except Exception:  # noqa: BLE001
            fused = None
    if fused is None or not _fused_ok(fused, parts):
        raise PatternExtError("the pattern copies could not be fused into one valid solid: they meet only on a line "
                              "or at points (for example a flat face of the base holds the pattern axis); move the "
                              "base so it crosses the axis or stays clear of it")
    return fused


def _vec(value):
    FoamApp = _fc()
    if isinstance(value, FoamApp.Vector):
        return FoamApp.Vector(value)
    return FoamApp.Vector(*(float(getattr(c, "Value", c)) for c in value))


def _room(count) -> None:
    """Refuse more instances than a pattern may hold, before any list of them is built (F-16-1, F-16-15)."""
    if not count <= MAX_INSTANCES:  # written so that a NaN is refused too
        raise PatternExtError(f"{count:.6g} instances is more than the {MAX_INSTANCES} a pattern may hold")


def parse_skip(value) -> list[int]:
    """Instance numbers to leave out: a list, or a string such as "2, 5-7"."""
    if value in (None, "", [], ()):
        return []
    if isinstance(value, (list, tuple)):
        return sorted({int(v) for v in value})
    out: set[int] = set()
    for part in str(value).replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        low, dash, high = part.partition("-") if "-" in part[1:] else (part, "", part)
        try:
            low, high = int(low), int(high)
        except ValueError:
            raise PatternExtError(f"skip: '{part}' is not a number or a range such as 2-4") from None
        if dash and high >= MAX_INSTANCES:
            raise PatternExtError(f"skip {part} is outside 1..{MAX_INSTANCES - 1} (the instances after the seed)")
        out.update(range(low, high + 1))
    return sorted(out)


def linear_offsets(count: int, spacing: float, spacings=None) -> list[float]:
    """Distance of each instance from the seed along one direction (the seed is 0)."""
    if spacings:
        if len(spacings) != count - 1:
            raise PatternExtError(f"variable spacing needs {count - 1} spacings (one between each pair of the "
                                  f"{count} instances), got {len(spacings)}")
        offsets = [0.0]
        for step in spacings:
            if step <= 0:
                raise PatternExtError("variable spacings must be positive")
            offsets.append(offsets[-1] + step)
        return offsets
    if count < 1:
        raise PatternExtError(f"count must be at least 1, got {count}")
    _room(count)
    return [i * spacing for i in range(count)]


def count_up_to(distance: float, spacing: float) -> int:
    """Instances (seed included) that fit within ``distance`` at ``spacing``."""
    if spacing <= 0:
        raise PatternExtError("spacing must be positive to pattern up to a reference")
    if distance <= 1e-9:
        raise PatternExtError("the up-to reference is not ahead of the seed along the pattern direction; "
                              "flip the direction or pick a reference beyond the seed")
    _room(distance / spacing)
    return int(math.floor(distance / spacing + 1e-9)) + 1


def reference_distance(reference, origin, direction) -> float:
    """How far ``reference`` (a Part shape or a point) lies from ``origin`` along ``direction``.

    A planar face is its plane; a vertex is its point; any other shape its far
    bounding-box corner along the direction.
    """
    FoamApp = _fc()
    if isinstance(reference, FoamApp.Vector):
        return (reference - origin).dot(direction)
    faces = getattr(reference, "Faces", ())
    if len(faces) == 1 and type(faces[0].Surface).__name__ == "Plane":
        return (faces[0].CenterOfMass - origin).dot(direction)
    if getattr(reference, "Vertexes", None) and len(reference.Vertexes) == 1:
        return (reference.Vertexes[0].Point - origin).dot(direction)
    box = reference.BoundBox
    corners = [FoamApp.Vector(x, y, z) for x in (box.XMin, box.XMax) for y in (box.YMin, box.YMax)
               for z in (box.ZMin, box.ZMax)]
    return max((c - origin).dot(direction) for c in corners)


def reference_angle(reference, origin, axis, center) -> float:
    """Angle in degrees (0..360, right-handed about ``axis``) from ``origin`` to ``reference`` about the axis.

    A vertex is its point; any other shape its centre of mass (a planar face's centre).
    """
    import math as _m  # noqa: PLC0415

    FoamApp = _fc()
    if isinstance(reference, FoamApp.Vector):
        point = reference
    elif getattr(reference, "Vertexes", None) and len(reference.Vertexes) == 1 and not reference.Edges:
        point = reference.Vertexes[0].Point
    else:
        point = reference.CenterOfMass if hasattr(reference, "CenterOfMass") else reference.BoundBox.Center

    def radial(p):
        r = p - center
        return r - axis * r.dot(axis)

    a, b = radial(origin), radial(point)
    if a.Length < 1e-9 or b.Length < 1e-9:
        raise PatternExtError("the seed or the up-to reference lies on the pattern axis; no angle can be measured")
    angle = _m.degrees(_m.atan2(a.cross(b).dot(axis), a.dot(b)))
    return angle + 360.0 if angle < -1e-9 else angle


def grid_placements(direction, offsets, direction2=None, offsets2=None, skip=()):
    """Translation placements of every grid instance except the seed (0,0) and the ``skip`` numbers.

    Instances are numbered row by row from the seed: number = i + j * len(offsets).
    """
    FoamApp = _fc()
    offsets2 = offsets2 if direction2 is not None and offsets2 else [0.0]
    direction2 = direction2 if direction2 is not None else FoamApp.Vector(0, 1, 0)
    skipped = set(skip)
    if 0 in skipped:
        raise PatternExtError("instance 0 is the seed and cannot be skipped")
    total = len(offsets) * len(offsets2)
    _room(total)
    bad = [s for s in skipped if not 0 < s < total]
    if bad:
        raise PatternExtError(f"skip {bad} is outside 1..{total - 1} (the instances after the seed)")
    out = []
    for j, b in enumerate(offsets2):
        for i, a in enumerate(offsets):
            number = i + j * len(offsets)
            if number == 0 or number in skipped:
                continue
            out.append(FoamApp.Placement(direction * a + direction2 * b, FoamApp.Rotation()))
    return out


def circular_placements(axis, center, count: int, total_angle: float, skip=()):
    """Rotation placements about ``axis`` through ``center``: ``count`` instances over ``total_angle`` degrees.

    A full turn spreads them evenly (no copy on the seed); less puts the last copy at ``total_angle``.
    """
    FoamApp = _fc()
    if count < 2:
        raise PatternExtError(f"count must be at least 2, got {count}")
    _room(count)
    divisor = count if abs(total_angle - 360.0) < 1e-9 else count - 1
    skipped = set(skip)
    if 0 in skipped:
        raise PatternExtError("instance 0 is the seed and cannot be skipped")
    bad = [s for s in skipped if not 0 < s < count]
    if bad:
        raise PatternExtError(f"skip {bad} is outside 1..{count - 1} (the instances after the seed)")
    return [FoamApp.Placement(FoamApp.Vector(), FoamApp.Rotation(axis, total_angle / divisor * i), center)
            for i in range(1, count) if i not in skipped]


def curve_placements(edges, count: int, align: bool = False, skip=()):
    """Copies of a seed at ``count`` equally spaced points along ``edges`` (instance 0 sits at the curve start).

    The seed travels rigidly: its offset from the curve start is kept. With ``align`` it also
    turns about the start point to follow the curve's tangent, so the offset turns with it.
    """
    import Part  # noqa: PLC0415

    FoamApp = _fc()
    if count < 2:
        raise PatternExtError(f"count must be at least 2, got {count}")
    _room(count)
    wire = edges if isinstance(edges, Part.Wire) else Part.Wire(Part.__sortEdges__(list(edges)))
    length = wire.Length
    if length <= 1e-9:
        raise PatternExtError("the driving curve has no length")
    closed = wire.isClosed()
    points, tangents = [], []
    for i in range(count):
        s = length * i / (count if closed else count - 1)
        edge, param = _locate(wire, s)
        points.append(edge.valueAt(param))
        tangents.append(edge.tangentAt(param))
    skipped = set(skip)
    bad = [s for s in skipped if not 0 < s < count]
    if bad:
        raise PatternExtError(f"skip {bad} is outside 1..{count - 1} (the instances after the seed)")
    out = []
    for i in range(1, count):
        if i in skipped:
            continue
        rotation = FoamApp.Rotation(tangents[0], tangents[i]) if align else FoamApp.Rotation()
        out.append(FoamApp.Placement(points[i] - points[0], rotation, points[0]))
    return out


def _locate(wire, distance):
    """(edge, parameter) at ``distance`` along ``wire`` (edges in wire order)."""
    travelled = 0.0
    for edge in wire.OrderedEdges:
        if travelled + edge.Length >= distance - 1e-9:
            return edge, edge.getParameterByLength(min(max(distance - travelled, 0.0), edge.Length))
        travelled += edge.Length
    last = wire.OrderedEdges[-1]
    return last, last.LastParameter


def point_placements(points, seed_point, skip=()):
    """Copies that carry ``seed_point`` to each of ``points`` (skipping any already at the seed)."""
    FoamApp = _fc()
    skipped = set(skip)
    out = []
    for number, point in enumerate(points, 1):
        if number in skipped:
            continue
        move = _vec(point) - seed_point
        if move.Length < 1e-6:
            continue
        out.append(FoamApp.Placement(move, FoamApp.Rotation()))
    if len(out) > MAX_INSTANCES:
        raise PatternExtError(f"{len(out)} instances is more than the {MAX_INSTANCES} a pattern may hold")
    return out


def table_placements(rows, seed_point, skip=()):
    """Copies at explicit offsets from the seed: rows of [dx, dy, dz] or [dx, dy, dz, rotation about Z in degrees].

    A rotation turns the copy about its own reference point ``seed_point`` before the offset moves it.
    """
    FoamApp = _fc()
    skipped = set(skip)
    out = []
    for number, row in enumerate(rows, 1):
        if number in skipped:
            continue
        row = [float(getattr(c, "Value", c)) for c in row]
        if len(row) not in (3, 4):
            raise PatternExtError(f"table row {number} needs 3 offsets (x, y, z) or 4 with a rotation, got {len(row)}")
        rotation = FoamApp.Rotation(FoamApp.Vector(0, 0, 1), row[3]) if len(row) == 4 else FoamApp.Rotation()
        out.append(FoamApp.Placement(FoamApp.Vector(*row[:3]), rotation, seed_point))
    return out


def fill_placements(face, spacing: float, seed_point, direction=None, layout: str = "square", margin: float = 0.0):
    """Copies carrying ``seed_point`` to a grid filling the planar ``face`` (the seed's own spot is not repeated).

    ``layout`` square: rows and columns ``spacing`` apart; hex: alternate rows offset by half a step and
    rows ``spacing * sqrt(3)/2`` apart.  ``margin`` keeps instances that far inside the face's outline.
    """
    import Part  # noqa: PLC0415

    FoamApp = _fc()
    if layout not in LAYOUTS:
        raise PatternExtError(f"unknown fill layout {layout!r}; supported: {', '.join(LAYOUTS)}")
    if spacing <= 0:
        raise PatternExtError("fill spacing must be positive")
    if type(face.Surface).__name__ != "Plane":
        raise PatternExtError("a fill pattern needs a planar face to fill")
    origin = face.CenterOfMass
    normal = face.normalAt(0, 0)
    u = (direction if direction is not None else FoamApp.Vector(1, 0, 0))
    u = u - normal * u.dot(normal)
    if u.Length < 1e-9:
        u = FoamApp.Vector(0, 1, 0) - normal * normal.y
    u.normalize()
    v = normal.cross(u)
    lift = normal * (seed_point - origin).dot(normal)  # keep the seed's height above the face
    box = face.BoundBox
    reach = box.DiagonalLength
    row_step = spacing * (math.sqrt(3) / 2.0 if layout == "hex" else 1.0)
    rows = int(reach / row_step) + 1
    cols = int(reach / spacing) + 1
    if (2 * rows + 1) * (2 * cols + 1) > 200000:
        raise PatternExtError("the fill spacing is too small for this face")
    outline = face.OuterWire
    out = []
    for r in range(-rows, rows + 1):
        shift = spacing / 2.0 if layout == "hex" and r % 2 else 0.0
        for c in range(-cols, cols + 1):
            p = origin + u * (c * spacing + shift) + v * (r * row_step)
            if not face.isInside(p, 1e-6, True):
                continue
            if margin > 0 and Part.Vertex(p).distToShape(outline)[0] < margin - 1e-9:
                continue
            target = p + lift
            move = target - seed_point
            if move.Length < 1e-6:
                continue
            out.append(FoamApp.Placement(move, FoamApp.Rotation()))
            if len(out) > MAX_INSTANCES:
                raise PatternExtError(f"the fill holds more than {MAX_INSTANCES} instances; increase the spacing")
    if not out:
        raise PatternExtError("no grid position fits inside the face (with its margin); reduce the spacing or margin")
    return out


def driven_placements(spec: dict, skip, ref_shape, seed_point):
    """The placements of a driven pattern (kind curve, points, table or fill), its reference's shape given."""
    kind = spec["kind"]
    if kind == "curve":
        if ref_shape is None:
            raise PatternExtError("a curve pattern needs its driving curve (Reference)")
        return curve_placements(ref_shape.Edges, int(spec["count"]), bool(spec.get("align")), skip)
    if kind == "points":
        if ref_shape is not None:
            points = [v.Point for v in ref_shape.Vertexes]
        else:
            points = [_vec(p) for p in spec.get("points", ())]
        if not points:
            raise PatternExtError("a points pattern needs points (a sketch/object with vertices, or a list)")
        return point_placements(points, seed_point, skip)
    if kind == "table":
        return table_placements(spec.get("rows", ()), seed_point, skip)
    if kind == "fill":
        if ref_shape is None or not ref_shape.Faces:
            raise PatternExtError("a fill pattern needs a planar face to fill (Reference)")
        direction = _vec(spec["direction"]) if spec.get("direction") is not None else None
        return fill_placements(ref_shape.Faces[0], float(spec["spacing"]), seed_point, direction,
                               spec.get("layout", "square"), float(spec.get("margin", 0.0)))
    raise PatternExtError(f"unknown pattern kind {kind!r}")


def _cap_on_neighbour(shape, picked, group, wire):
    """The face of ``shape`` (not picked) whose surface carries every edge of ``group``, trimmed to ``wire``."""
    import Part  # noqa: PLC0415

    chosen = {f.hashCode() for f in picked}
    for face in shape.Faces:
        if face.hashCode() in chosen:
            continue
        # The rim edges may be geometrically on the face without being the same TShape (a fused body can leave
        # coincident twins), so test the edge midpoints against the surface instead of edge identity.
        if all(face.distToShape(Part.Vertex(e.valueAt((e.FirstParameter + e.LastParameter) / 2.0)))[0] < 1e-6
               for e in group):
            try:
                # Face(face, wire) on a periodic or infinite surface builds an invalid face; trim the bare
                # surface by the wire and let fix() build its pcurves.
                cap = Part.Face(face.Surface, wire)
                cap.fix(1e-6, 1e-6, 1e-6)
            except Part.OCCError:
                continue
            if cap.isValid() and cap.Area > 1e-9:
                return cap
    return None


def feature_volume(shape, faces):
    """The solid enclosed by ``faces`` of ``shape`` closed with a planar cap over their free boundary."""
    import Part  # noqa: PLC0415

    from .safe_solid import solid_from_shell  # noqa: PLC0415

    picked = [shape.Faces[i - 1] for i in faces]
    shell = Part.Shell(picked)
    free = []
    for edge in shell.Edges:
        owners = shell.ancestorsOfType(edge, Part.Face)
        # a cylinder's seam touches its one face twice; a drill tip's apex is a degenerated edge (BUG-4292)
        if len(owners) == 1 and not edge.isSeam(owners[0]) and not edge.Degenerated:
            free.append(edge)
    if not free:
        raise PatternExtError("the picked faces form a closed skin; pick the faces of a boss or a pocket "
                              "(its side and floor/top faces), without the face it sits on")
    groups = Part.sortEdges(free)
    caps = []
    for group in groups:
        # One open boundary: a boss or a pocket sitting on a flat face.  Two (or more): a through hole, open at
        # both ends -- each end is closed with its own planar cap, so the wall encloses the cylinder it cut (BUG-1800).
        wire = Part.Wire(group)
        cap, failure = None, None
        try:
            cap = Part.Face(wire)
            if type(cap.Surface).__name__ != "Plane":
                cap = None
        except Part.OCCError as exc:
            failure = exc
        if cap is None:
            # BUG-872: a feature sitting on a curved face is closed with that face's own surface, bounded by the rim.
            cap = _cap_on_neighbour(shape, picked, group, wire)
        if cap is None:
            raise PatternExtError("the picked faces do not close onto a cap; a pattern of faces needs a feature "
                                  "whose open rim lies on one other face of the body"
                                  + (f" ({failure})" if failure else ""))
        caps.append(cap)
    compound = Part.Compound(picked + caps)
    compound.sewShape()
    shells = compound.Shells
    if len(shells) != 1:
        raise PatternExtError("the picked faces could not be closed into one volume"
                              + ("; they have more than one open boundary and do not form one connected feature"
                                 if len(groups) > 1 else ""))
    solid = solid_from_shell(shells[0])
    if solid.Volume < 0:
        solid.reverse()
    if solid.Volume <= 1e-9 or not solid.isValid():
        raise PatternExtError("the picked faces enclose no valid volume")
    return solid


def feature_delta(base):
    """BUG-872: (seed, cut) for a Body or Body feature that was built on an earlier feature, else None.

    The seed is what the feature itself added (its shape minus the shape it was built on) or removed (that shape
    minus its own), so a pattern of a feature copies the boss or pocket instead of the whole accumulated solid.
    """
    feature = base
    if getattr(base, "TypeId", "") == "PartDesign::Body":
        feature = getattr(base, "Tip", None)
    previous = getattr(feature, "BaseFeature", None) if feature is not None else None
    if feature is None or previous is None or feature.Shape.isNull() or previous.Shape.isNull():
        return None
    now, before = feature.Shape, previous.Shape
    added, removed = now.cut(before), before.cut(now)
    if added.Volume > 1e-9 and removed.Volume <= 1e-9:
        return added, False
    if removed.Volume > 1e-9 and added.Volume <= 1e-9:
        return removed, True
    return None


def apply_copies(base_shape, seed, placements, cut: bool | None = None):
    """``base_shape`` with ``seed`` copied to each placement: fused in, or cut out when ``cut``.

    ``cut`` None decides from the seed: a volume mostly inside the base is material (fuse), otherwise
    it is empty space (cut), which is how a boss differs from a pocket.
    """
    if cut is None:
        inside = base_shape.common(seed).Volume if seed.Volume > 0 else 0.0
        cut = inside < 0.5 * seed.Volume
    copies = []
    for placement in placements:
        copy = seed.copy()
        copy.Placement = placement.multiply(copy.Placement)
        copies.append(copy)
    if not copies:
        raise PatternExtError("every instance was skipped or fell on the seed; nothing to pattern")
    if cut:
        result = base_shape.cut(copies)
    else:
        result = base_shape.fuse(copies)
    return result.removeSplitter(), cut


class ShapePattern:
    """FeaturePython proxy: Base (or the volume of its Faces) copied to the placements ``Spec`` describes."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, base, spec: dict, faces=()):
        obj.addProperty("App::PropertyLink", "Base", "Pattern")
        obj.addProperty("App::PropertyString", "Spec", "Pattern",
                        "The pattern as JSON: kind linear/circular/curve/points/table/fill and its parameters")
        obj.addProperty("App::PropertyLinkSub", "Reference", "Pattern",
                        "Up-to reference (linear) or the driving curve / points / face (driven patterns)")
        obj.addProperty("App::PropertyIntegerList", "Faces", "Pattern",
                        "1-based faces of Base whose enclosed volume is patterned (empty: the feature the Body base added or removed, else the whole body)")
        obj.addProperty("App::PropertyInteger", "Count", "Pattern", "Instances in the first direction (seed included)")
        obj.addProperty("App::PropertyLength", "Spacing", "Pattern", "Distance between instances in the first direction")
        obj.addProperty("App::PropertyInteger", "Count2", "Pattern", "Instances in the second direction")
        obj.addProperty("App::PropertyLength", "Spacing2", "Pattern", "Distance between instances in the second direction")
        obj.addProperty("App::PropertyString", "Skip", "Pattern", "Instance numbers left out, e.g. '2, 5-7'")
        obj.Base = base
        obj.Faces = [int(f) for f in faces]
        obj.Spec = json.dumps(spec)
        obj.Count = int(spec.get("count", 1))
        obj.Count2 = int(spec.get("count2", 1))
        obj.Spacing = float(spec.get("spacing", 0.0))
        obj.Spacing2 = float(spec.get("spacing2", 0.0))
        obj.Skip = str(spec.get("skip", "") or "")
        ShapePattern(obj)

    def _placements(self, obj, seed, seed_point):
        spec = json.loads(obj.Spec)
        kind = spec["kind"]
        skip = parse_skip(obj.Skip)
        ref_shape = None
        link = getattr(obj, "Reference", None)
        if link and link[0] is not None:
            ref_obj, subs = link
            whole = ref_obj.Shape
            if kind in ("linear", "circular") and (
                    whole.isNull() or not (whole.Vertexes or whole.Edges or whole.Faces)):
                # F-16-1: the box of an empty shape is 1e306 mm wide, and the pattern asked for that many places
                raise PatternExtError(f"{ref_obj.Label} has no geometry, so the pattern has no distance to fill; draw "
                                      f"something in it or pick another reference")
            sub = subs[0] if subs else ""
            ref_shape = whole.getElement(sub) if sub else whole
        if kind == "linear":
            d1 = _vec(spec["direction"]).normalize()
            count = int(obj.Count)
            spacing = float(obj.Spacing.Value)
            spacings = spec.get("spacings")
            if ref_shape is not None:
                count = count_up_to(reference_distance(ref_shape, seed_point, d1), spacing)
            offsets = linear_offsets(count, spacing, spacings)
            if spec.get("direction2") is not None:
                d2 = _vec(spec["direction2"]).normalize()
                offsets2 = linear_offsets(int(obj.Count2), float(obj.Spacing2.Value), spec.get("spacings2"))
            else:
                d2, offsets2 = None, None
            return grid_placements(d1, offsets, d2, offsets2, skip)
        if kind == "circular" and ref_shape is not None and spec.get("angle_step"):
            axis, center, step = _vec(spec["axis"]).normalize(), _vec(spec["center"]), float(spec["angle_step"])
            count = count_up_to(reference_angle(ref_shape, seed_point, axis, center), step)
            if count < 2:
                raise PatternExtError(f"the up-to reference is less than one angle_spacing ({step:g} deg) from the "
                                      f"seed; nothing to pattern")
            return circular_placements(axis, center, count, step * (count - 1), skip)
        if kind == "circular":
            return circular_placements(_vec(spec["axis"]).normalize(), _vec(spec["center"]), int(obj.Count),
                                       float(spec["angle"]), skip)
        return driven_placements({**spec, "count": int(obj.Count), "spacing": float(obj.Spacing.Value)}, skip,
                                 ref_shape, seed_point)

    @followed("Reference")
    def execute(self, obj):
        base = getattr(obj, "Base", None)
        if base is None:
            return
        shape = base.Shape
        faces = listed(obj, base, "Faces", "Face")
        delta = None if faces else feature_delta(base)
        seed = feature_volume(shape, faces) if faces else (delta[0] if delta else shape)
        seed_point = seed.CenterOfMass
        placements = self._placements(obj, seed, seed_point)
        if delta:
            result, _cut = apply_copies(shape, seed, placements, delta[1])
        elif faces:
            result, _cut = apply_copies(shape, seed, placements,
                                        {"boss": False, "pocket": True}.get(json.loads(obj.Spec).get("feature")))
        else:
            parts = []
            for placement in placements:
                copy = shape.copy()
                copy.Placement = placement.multiply(copy.Placement)
                parts.append(copy)
            if not parts:
                raise PatternExtError("every instance was skipped or fell on the seed; nothing to pattern")
            # BUG-3941: a surface body's copies are kept side by side (a compound); there is no solid to fuse
            if shape.Solids:
                result = fuse_copies([shape, *parts])
            else:
                import Part  # noqa: PLC0415

                result = Part.makeCompound([shape, *parts])
        if not result.isValid() or (shape.Solids and not result.Solids):
            raise PatternExtError("the patterned result is not a valid solid; the copies may touch only at an "
                                  "edge or overlap in a way OCCT cannot resolve")
        obj.Shape = result

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        remember(obj)
        if unrecorded(obj, "Faces", obj.Base):
            listed(obj, obj.Base, "Faces", "Face")

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass
