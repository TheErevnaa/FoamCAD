# SPDX-License-Identifier: LGPL-2.1-or-later
"""Thread feature (``CAD.THREAD``): a modelled helical thread on a cylindrical face, or a cosmetic one.

The picked face must be a cylinder face of a solid (a whole one, or part of one -- a D-flat shaft, a half split
at a seam, BUG-912): a rod or boss (external thread; the face is the major
diameter) or a hole (internal thread; the face is the minor, tap-drill diameter). The designation is metric
``M8`` / ``M8x1.25`` (ISO 261 coarse pitch for a bare ``M8``) or inch ``1/4-20`` (a bare ``1/4`` is the UNC
coarse thread); without ``size`` the ISO coarse thread that matches the face diameter is used. The profile is the
60 degree ISO/UNC form: external depth 0.6134 P with a crest flat of P/8, internal depth 0.5413 P.

Modelled threads cut the helical groove (a sweep of the profile along a helix, Frenet frame) from the solid. The
groove starts one pitch outside the free end, so it runs out through the end, and is cut square at
``length``. The kernel's cut can go wrong and still look valid, so the volume taken is compared with the one
computed for the groove, and a thread that is off is not published (PLAN-038 F-3-2). ``runout`` tapers the groove to zero depth over that much of the far end (a thread run-out, the
full-depth thread is ``length - runout``). ``tolerance_class`` (ISO 965: ``6g`` external, ``6H`` internal...)
is validated and recorded in the designation; the modelled form stays the basic profile. ``cosmetic=True`` changes no geometry: the thread is recorded on
the solid (``CosmeticThreads``) and the report lists the circular edges for ``DRAWING.ANNOTATE
kind=cosmetic_thread``.

Declared tolerances: the face diameter must match the designation within 0.1 P (external, major diameter) or
0.25 P (internal, against the minor diameter D - 1.0825 P, which covers common tap drills).
"""

from __future__ import annotations

import math
import re

from ..facade.envelope import OperationArtifact
from .feature_common import check_solid, cut_refined, face_of, publish, refuse, split_ref
from .handlers import GeometryError, HandlerContext, _foamcad, _record, _require
from .hole import _ISO_COARSE, thread_info
from .units import to_mm

OP = "CAD.THREAD"
HANDS = ("right", "left")
FROM_ENDS = ("start", "end")
#: ISO 965 tolerance classes: lower-case positions are external (bolt), upper-case internal (nut).
EXTERNAL_CLASSES = ("3h4h", "4g", "4h", "5g6g", "5h6h", "6e", "6f", "6g", "6h", "7e6e", "7g6g", "7h6h", "8g")
INTERNAL_CLASSES = ("4H", "5G", "5H", "6G", "6H", "7G", "7H")
EXTERNAL_DEPTH = 0.6134  # of the pitch
INTERNAL_DEPTH = 0.5413
CREST_FLAT = 1.0 / 8.0   # external crest flat and internal root flat, of the pitch
MATCH_EXTERNAL = 0.1     # of the pitch
MATCH_INTERNAL = 0.25
OVERSHOOT = 0.05         # of the pitch: the groove profile reaches this far past the face
VOLUME_TOLERANCE = 0.01  # of the computed groove: a right cut is within 0.4 %, a wrong one off by 1.2 % and more
#: Degrees the groove is turned about the axis when the kernel's cut is wrong: it succeeds or not by where it lands.
TURNS = (0.0, 45.0, 100.0, 200.0, 290.0)
#: UNC coarse threads per inch by nominal fractional diameter.
_UNC = {"1/4": 20, "5/16": 18, "3/8": 16, "7/16": 14, "1/2": 13, "9/16": 12, "5/8": 11, "3/4": 10, "7/8": 9, "1": 8}
_INCH = re.compile(r"^(?P<d>\d+/\d+|\d+(?:\.\d+)?)(?:-(?P<tpi>\d+))?(?P<series>UNC|UNF)?$")


def _parse_size(size, pitch_override):
    """(nominal diameter mm, pitch mm, designation) from a designation, or None for no size."""
    text = str(size).strip().upper().replace(" ", "")
    info = thread_info(text)
    if info is not None:
        nominal, pitch = info
        if pitch_override:
            pitch = pitch_override
        return nominal, pitch, f"M{nominal:g}x{pitch:g}"
    match = _INCH.match(text.replace("\"", ""))
    if match:
        d = match["d"]
        inches = float(d.split("/")[0]) / float(d.split("/")[1]) if "/" in d else float(d)
        tpi = int(match["tpi"]) if match["tpi"] else _UNC.get(d)
        if tpi is None:
            raise refuse(OP, f"size {size!r}: give the threads per inch, e.g. {d}-20 (no UNC coarse thread is "
                             f"known for {d} in)")
        pitch = pitch_override or 25.4 / tpi
        return inches * 25.4, pitch, f"{d}-{tpi}"
    raise refuse(OP, f"unknown size {size!r}: use a metric designation such as M8 or M8x1.25, or an inch "
                     f"designation such as 1/4-20")


def _infer_size(diameter, external, pitch_override):
    for nominal, pitch in sorted(_ISO_COARSE.items()):
        pitch = pitch_override or pitch
        minor = nominal - 1.0825 * pitch
        if external and abs(diameter - nominal) <= MATCH_EXTERNAL * pitch:
            return nominal, pitch, f"M{nominal:g}x{pitch:g}"
        if not external and abs(diameter - minor) <= MATCH_INTERNAL * pitch:
            return nominal, pitch, f"M{nominal:g}x{pitch:g}"
    raise refuse(OP, f"no ISO coarse thread matches a {diameter:g} mm {'external' if external else 'internal'} "
                     f"diameter; pass size, for example M8 or 1/4-20")


def _cylinder(obj, index, face, ref):
    surface = face.Surface
    if type(surface).__name__ != "Cylinder":
        raise refuse(OP, f"{ref} is a {type(surface).__name__.lower()} face, not a cylinder: pick the round face of a "
                         f"rod, boss or hole")
    axis = surface.Axis
    axis.normalize()
    base = surface.Center
    u0, u1, v0, v1 = face.ParameterRange
    # The trimmed face's v range is its axial extent (v runs along the axis from the surface centre); a partial
    # face (a flat on the shaft, a half at a seam) is threaded where it has material: the groove is cut whole.
    ts = [(face.valueAt(u, v) - base).dot(axis) for u in (u0, 0.5 * (u0 + u1), u1) for v in (v0, v1)]
    lo, hi = min(ts), max(ts)
    radius = surface.Radius
    if hi - lo <= 1e-9:
        raise refuse(OP, f"{ref} has no length along its axis")
    um, vm = 0.5 * (u0 + u1), 0.5 * (v0 + v1)
    point = face.valueAt(um, vm)
    radial = point - (base + axis * (point - base).dot(axis))
    external = face.normalAt(um, vm).dot(radial) > 0
    return surface, axis, base, radius, lo, hi, external


def _end_choice(ctx, obj, face, base, axis, lo, hi, from_end):
    """+1 when the thread starts at the low end of the axis, -1 at the high end."""
    text = str(from_end or "start")
    if text.lower() in FROM_ENDS:
        return 1 if text.lower() == "start" else -1
    name, kind, index = split_ref(OP, text)
    if kind != "Edge" or name != obj.Name:
        raise refuse(OP, f"from_end {text!r} must be 'start', 'end' or a circular edge of {obj.Name}, "
                         f"for example {obj.Name}.Edge2")
    edges = obj.Shape.Edges
    if not 1 <= index <= len(edges):
        raise refuse(OP, f"{text} does not exist; {obj.Name} has {len(edges)} edges", "MISSING_REFERENCE")
    t = (edges[index - 1].CenterOfMass - base).dot(axis)
    if min(abs(t - lo), abs(t - hi)) > 1e-6 + 1e-6 * (hi - lo):
        raise refuse(OP, f"{text} is not one of the two end circles of the cylinder face")
    return 1 if abs(t - lo) < abs(t - hi) else -1


def _groove(radius, pitch, height, external, left):
    """The helical groove solid in a local frame: axis +Z, helix start at (radius, 0, 0)."""
    import Part  # noqa: PLC0415

    FoamApp = _foamcad()
    tan30 = math.tan(math.radians(30.0))
    e = OVERSHOOT * pitch
    if external:
        depth = EXTERNAL_DEPTH * pitch
        opening = (1.0 - CREST_FLAT) * pitch
        x_out, x_in = radius + e, radius - depth
        w_out = opening + 2 * e * tan30
        w_in = opening - 2 * depth * tan30
    else:
        depth = INTERNAL_DEPTH * pitch
        root = CREST_FLAT * pitch
        x_out, x_in = radius + depth, radius - e
        w_out = root
        w_in = root + 2 * (depth + e) * tan30
    pts = [FoamApp.Vector(x_in, 0, -w_in / 2), FoamApp.Vector(x_out, 0, -w_out / 2),
           FoamApp.Vector(x_out, 0, w_out / 2), FoamApp.Vector(x_in, 0, w_in / 2)]
    profile = Part.makePolygon(pts + [pts[0]])
    spine = Part.Wire(Part.makeHelix(pitch, height, radius, 0.0, left))
    solid = spine.makePipeShell([profile], True, True)
    if solid.isNull() or not solid.isValid():
        raise GeometryError(f"{OP}: the thread groove could not be swept (pitch {pitch:g} mm on radius "
                            f"{radius:g} mm); the pitch is too coarse for this diameter")
    if solid.Volume < 0:
        solid.reverse()
    return solid, depth


def groove_volume(radius, pitch, full_depth, runout, external) -> float:
    """What the groove takes from a whole shank or hole wall: ``full_depth`` mm at full depth, then the run-out.

    At any height the groove takes the share width / pitch of the circle at each radius, wherever it starts.
    """
    depth = (EXTERNAL_DEPTH if external else INTERNAL_DEPTH) * pitch
    slope, strips, total = 2.0 * math.tan(math.radians(30.0)), 400, 0.0
    for i in range(strips):
        y = (i + 0.5) / strips * depth  # from the face into the material
        width = (1.0 - CREST_FLAT) * pitch - y * slope if external else CREST_FLAT * pitch + (depth - y) * slope
        reach = radius - y if external else radius + y
        total += width / pitch * 2.0 * math.pi * reach * depth / strips * (full_depth + runout * (1.0 - y / depth))
    return total


def _clip(radius, depth, pitch, full_depth, runout, external):
    """The room of the groove: cut square at the length, or tapering to zero depth over the last ``runout``."""
    import Part  # noqa: PLC0415

    FoamApp = _foamcad()
    big = radius + depth + 2.0 * pitch
    clip = Part.makeCylinder(big, full_depth + 2.0 * pitch, FoamApp.Vector(0, 0, -2.0 * pitch))
    if runout > 1e-9:
        # Run-out: the groove's depth falls linearly to zero over the last `runout` of the length.
        start = FoamApp.Vector(0, 0, full_depth)
        if external:  # keep the groove outside a cone rising from the root to the major radius
            taper = Part.makeCylinder(big, runout, start).cut(Part.makeCone(radius - depth, radius, runout, start))
        else:  # keep the groove inside a cone shrinking from the root to the minor radius
            taper = Part.makeCone(radius + depth, radius, runout, start)
        clip = clip.fuse(taper)
    return clip


def _wall(radius, depth, start, height, external):
    """The part of the shank, or of the wall round the hole, that a groove of this depth can reach."""
    import Part  # noqa: PLC0415

    at = _foamcad().Vector(0, 0, start)
    if external:
        return Part.makeCylinder(radius, height, at)
    return Part.makeCylinder(radius + 2.0 * depth, height, at).cut(Part.makeCylinder(radius, height, at))


def _tools(radius, pitch, length, full_depth, runout, external, left, whole):
    """The solids to cut, one after the other until one gives a right thread, in the local frame of ``_groove``.

    PLAN-038 F-3-2: a groove that ends near an end face of the body is cut right or wrong by chance, and one that
    runs past it cuts into a head or shoulder there. So the groove is cut from a wall three pitches longer at both
    ends, that is trimmed to the length, and what is missing in it is the tool: it touches nothing beside the
    thread. A thread that ends within the face takes the groove itself first, which is faster.
    """
    import Part  # noqa: PLC0415

    FoamApp = _foamcad()
    groove, depth = _groove(radius, pitch, length + 2.0 * pitch, external, left)
    groove.translate(FoamApp.Vector(0, 0, -pitch))
    clip = _clip(radius, depth, pitch, full_depth, runout, external)
    if not whole:
        yield groove.common(clip)
    long_wall = _wall(radius, depth, -3.0 * pitch, length + 6.0 * pitch, external)
    wall = _wall(radius, depth, 0.0, length, external)
    room = Part.makeCylinder(radius + 3.0 * depth, length)
    for turn in TURNS:
        turned = groove.copy()
        turned.rotate(FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 0, 1), turn)
        tool = wall.cut(long_wall.cut(turned).common(room))
        yield tool.common(clip) if runout > 1e-9 else tool


def _threaded(shape, placement, radius, pitch, length, runout, external, left, whole):
    """*shape* with the thread cut into it, or None when the kernel cuts no right one."""
    full_depth = length - runout
    want = groove_volume(radius, pitch, full_depth, runout, external)
    depth = (EXTERNAL_DEPTH if external else INTERNAL_DEPTH) * pitch
    volume, inside = shape.Volume, None
    for tool in _tools(radius, pitch, length, full_depth, runout, external, left, whole):
        taken = tool.Volume
        tool.Placement = placement.multiply(tool.Placement)
        result = cut_refined(shape, tool)
        if result.isNull() or len(result.Solids) != 1 or not result.isValid():
            continue
        removed = volume - result.Volume
        if abs(removed - want) <= VOLUME_TOLERANCE * want:
            return result
        if inside is None:
            wall = _wall(radius, depth, 0.0, length, external)
            wall.Placement = placement
            inside = abs(shape.common(wall).Volume - wall.Volume) <= 1e-6 * wall.Volume
        # a flat, a slot or another hole in the wall: less than the whole groove is right, if it is all there was
        if not inside and removed > 1e-6 and abs(taken - want) <= VOLUME_TOLERANCE * want \
                and abs(shape.common(tool).Volume - removed) <= VOLUME_TOLERANCE * want:
            return result
    return None


def _circle_edges(obj, face, origin_first):
    """``Obj.EdgeN`` references of the face's circular edges, the thread's starting end first."""
    out = []
    shape_edges = obj.Shape.Edges
    for edge in face.Edges:
        if type(edge.Curve).__name__ != "Circle":
            continue
        for index, candidate in enumerate(shape_edges, 1):
            if candidate.isSame(edge):
                out.append((index, edge.CenterOfMass))
                break
    out.sort(key=lambda item: (item[1] - origin_first).Length)
    return [f"{obj.Name}.Edge{index}" for index, _ in out]


def record_hole_thread(ctx: HandlerContext, obj, designation: str, diameter: float, near=None) -> bool:
    """A tapped CAD.HOLE: record its thread as ``CosmeticThreads`` on the result and report the circular edges.

    The hole's own round face (internal cylinder of the tap-drill `diameter`) is the thread face, so the
    entry has the same ``Obj.FaceN|designation|depth|hand|internal`` shape as ``CAD.THREAD cosmetic=True``
    and `DRAWING.ANNOTATE kind=cosmetic_thread` takes the reported edges. `near` (a point on the hole's axis, in
    the frame of ``obj.Shape``) skips other holes of the same size, as a Body's shape holds every earlier hole
    (BUG-3293). False when no such face exists.
    """
    for index, face in enumerate(obj.Shape.Faces, 1):
        if type(face.Surface).__name__ != "Cylinder" or abs(2.0 * face.Surface.Radius - diameter) > 1e-4:
            continue
        try:
            _s, axis, centre, radius, lo, hi, external = _cylinder(obj, index, face, f"{obj.Name}.Face{index}")
        except GeometryError:
            continue
        if external:
            continue
        if near is not None and (near - centre).cross(axis).Length > 1e-4 * max(1.0, radius):
            continue
        edges = _circle_edges(obj, face, centre + axis * lo)
        entry = f"{obj.Name}.Face{index}|{designation}|{hi - lo:g}|right|internal"
        if not hasattr(obj, "CosmeticThreads"):
            obj.addProperty("App::PropertyStringList", "CosmeticThreads", "FoamCAD", "Cosmetic threads (for drawings)")
        obj.CosmeticThreads = list(obj.CosmeticThreads) + [entry]
        ctx.artifacts.append(OperationArtifact(kind="thread_report", payload={
            "face": f"{obj.Name}.Face{index}", "designation": designation, "length_mm": round(hi - lo, 9),
            "external": False, "cosmetic": True, "edges": edges, "source": "CAD.HOLE"}))
        return True
    return False


def thread(ctx: HandlerContext) -> None:
    """CAD.THREAD: a modelled (or cosmetic) ISO / UNC thread on a cylindrical face."""
    FoamApp = _foamcad()
    p = ctx.command.params
    ref = _require(ctx, "face")
    obj, index, face = face_of(ctx, OP, ref)
    if not obj.Shape.Solids:
        raise refuse(OP, f"{obj.Name} has no solid to thread")
    surface, axis, centre, radius, lo, hi, external = _cylinder(obj, index, face, f"{obj.Name}.Face{index}")
    diameter = 2.0 * radius
    pitch_override = to_mm(p["pitch"]) if p.get("pitch") is not None else None
    if pitch_override is not None and pitch_override <= 0:
        raise refuse(OP, "pitch must be greater than zero")
    if p.get("size"):
        nominal, pitch, designation = _parse_size(p["size"], pitch_override)
        expect = nominal if external else nominal - 1.0825 * pitch
        limit = (MATCH_EXTERNAL if external else MATCH_INTERNAL) * pitch
        if abs(diameter - expect) > limit:
            what = "major diameter" if external else "minor (tap drill) diameter"
            raise refuse(OP, f"{obj.Name}.Face{index} has diameter {diameter:g} mm, but {designation.split('x')[0]} "
                             f"needs a {what} of {expect:.3f} mm (within {limit:.3f} mm); use a matching size or "
                             f"resize the {'rod' if external else 'hole'}")
    else:
        nominal, pitch, designation = _infer_size(diameter, external, pitch_override)
    hand = str(p.get("hand", "right")).lower()
    if hand not in HANDS:
        raise refuse(OP, f"hand {hand!r} must be one of: {', '.join(HANDS)}")
    tclass = str(p.get("tolerance_class") or "").strip()
    if tclass:
        allowed = EXTERNAL_CLASSES if external else INTERNAL_CLASSES
        if tclass not in allowed:
            raise refuse(OP, f"tolerance_class {tclass!r} is not an ISO 965 class for an "
                             f"{'external (lower case)' if external else 'internal (upper case)'} thread: use one of "
                             f"{', '.join(allowed)}")
        designation = f"{designation}-{tclass}"
    full = hi - lo
    length = to_mm(p["length"]) if p.get("length") is not None else full
    if length <= 0:
        raise refuse(OP, "length must be greater than zero")
    if length > full + 1e-6:
        raise refuse(OP, f"length {length:g} mm exceeds the cylinder face length {full:g} mm of "
                         f"{obj.Name}.Face{index}")
    if length < pitch:
        raise refuse(OP, f"length {length:g} mm is shorter than one pitch ({pitch:g} mm)")
    runout = to_mm(p["runout"]) if p.get("runout") is not None else 0.0
    if runout < 0 or runout > length - pitch + 1e-9:
        raise refuse(OP, f"runout {runout:g} mm must be between 0 and the length less one pitch "
                         f"({length - pitch:g} mm)")
    sign = _end_choice(ctx, obj, face, centre, axis, lo, hi, p.get("from_end"))
    origin = centre + axis * (lo if sign > 0 else hi)
    direction = axis * sign
    depth = (EXTERNAL_DEPTH if external else INTERNAL_DEPTH) * pitch
    edges = _circle_edges(obj, face, origin)
    cosmetic = bool(p.get("cosmetic", False))
    report = {"face": f"{obj.Name}.Face{index}", "designation": designation, "nominal_diameter_mm": round(nominal, 6),
              "pitch_mm": round(pitch, 9), "hand": hand, "external": external, "length_mm": round(length, 9),
              "depth_mm": round(depth, 9), "cosmetic": cosmetic, "edges": edges,
              "profile": {"flank_angle_deg": 60.0, "crest_flat_pitch": CREST_FLAT},
              "tolerance": {"diameter_match_pitch": MATCH_EXTERNAL if external else MATCH_INTERNAL},
              "tolerance_class": tclass or None, "runout_mm": round(runout, 9),
              "partial_face": abs(face.Area - 2.0 * math.pi * radius * full) > 1e-6 * max(1.0, face.Area)}
    if cosmetic:
        entry = f"{obj.Name}.Face{index}|{designation}|{length:g}|{hand}|{'external' if external else 'internal'}"
        if not hasattr(obj, "CosmeticThreads"):
            obj.addProperty("App::PropertyStringList", "CosmeticThreads", "FoamCAD", "Cosmetic threads (for drawings)")
        obj.CosmeticThreads = list(obj.CosmeticThreads) + [entry]
        _record(ctx, obj, created=False)
        ctx.artifacts.append(OperationArtifact(kind="thread_report", payload=report))
        return
    # A modelled thread: sweep the groove, clip it at the length and cut it.
    placement = FoamApp.Placement(origin, FoamApp.Rotation(FoamApp.Vector(0, 0, 1), direction))
    result = _threaded(obj.Shape, placement, radius, pitch, length, runout, external, hand == "left",
                       length >= full - 1e-6)
    if result is None:
        raise GeometryError(f"Thread: the kernel could not cut a correct {designation} thread over {length:g} mm. "
                            f"Nothing was changed. Try a slightly shorter length.")
    check_solid(OP, result, f"threaded {obj.Name}")
    removed = obj.Shape.Volume - result.Volume
    report["removed_volume_mm3"] = round(removed, 6)
    name = str(p["name"]) if p.get("name") else f"{obj.Name}_Threaded"
    made = publish(ctx, OP, result, "Threaded", consumed=(obj,), name=name,
                   properties={"ThreadDesignation": ("App::PropertyString", designation)})
    report["result"] = made.Name
    ctx.artifacts.append(OperationArtifact(kind="thread_report", payload=report))


THREAD_HANDLERS = {OP: thread}
