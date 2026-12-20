# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAD.BIM.*: building-element creation as facade operations (BUG-1001).

The BIM tab's modelling buttons are the stock interactive Arch/BIM commands, which write straight into the
document and so are neither journaled as operations nor reachable from MCP. These operations create the same
objects through the same ``Arch.make*`` constructors, but from typed parameters, inside the facade's
transaction: one undo step, one revision, a ``created`` list, and an MCP tool each. The GUI options panel
(``Gui/bim_panel.py``) and the ribbon call them; so does an agent.

Geometry stays the Arch module's. What is decided here is only *where* an element goes and *how big* it is,
and that is computed by pure functions (``wall_frame``, ``structure_plan``, ``opening_plan``, ``grid_plan``)
so it can be tested without a document.
"""

from __future__ import annotations

import math

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.params import input_error
from .handlers import GeometryError, _doc, _foamcad, _record, _require
from .units import to_deg, to_mm

STRUCTURE_KINDS = ("column", "beam", "slab", "footing")
OPENING_KINDS = ("window", "door")
HIERARCHY_KINDS = ("project", "site", "building")
ALIGNMENTS = ("Center", "Left", "Right")
SECTION_AXES = ("X", "Y", "Z")

#: IFC class each structure kind is filed under (the BIM tab's Column/Beam/Slab buttons set the same).
_STRUCTURE_IFC = {"column": "Column", "beam": "Beam", "slab": "Slab", "footing": "Footing"}
#: Defaults in mm, the values the stock BIM tab's own preferences start from.
DEFAULTS = {"wall_height": 3000.0, "wall_thickness": 200.0, "column": 300.0, "beam_width": 200.0,
            "beam_depth": 400.0, "slab_thickness": 200.0, "door": (900.0, 2100.0), "window": (1200.0, 1200.0),
            "window_sill": 900.0, "level_height": 3000.0, "stairs": (3000.0, 1000.0, 3000.0, 17)}


# -- parameter helpers ------------------------------------------------------------------------------------


def ifc_class(ifc, allowed, name: str) -> str:
    """The entry of *allowed* (an element's IfcType/IfcRole list) that *ifc* names, for element *name*.

    W7-R-H-007: the list spells classes the way the BIM properties show them ("Wall Standard Case"); the IFC
    schema spelling ("IfcWallStandardCase") and any case or spacing of either name the same class. An empty
    list accepts *ifc* as given. Refused with a few of the accepted classes that are closest to it.
    """
    text = str(ifc)
    allowed = [str(a) for a in allowed or ()]
    if not allowed or text in allowed:
        return text
    words = text[3:] if text[:3].lower() == "ifc" and len(text) > 3 and text[3].isupper() else text

    def key(value):
        return "".join(ch for ch in value.lower() if ch.isalnum())

    wanted = {key(text), key(words)}
    for entry in allowed:
        if key(entry) in wanted:
            return entry
    stem = key(words)[:4]
    near = [a for a in allowed if stem and key(a).startswith(stem)][:6] or allowed[:6]
    raise GeometryError(f"{text!r} is not an IFC class {name} accepts; for example: {', '.join(near)}")


def _mm(value) -> float:
    """A length given as a Quantity or a bare number of millimetres."""
    if isinstance(value, bool):
        raise GeometryError(f"a length cannot be {value!r}")
    if isinstance(value, (int, float)):
        out = float(value)
    else:
        out = to_mm(value)
    if not math.isfinite(out):
        raise GeometryError(f"a length must be finite, got {value!r}")
    return out


def _point(value, name: str) -> tuple[float, float, float]:
    try:
        coords = [_mm(v) for v in value]
    except TypeError:
        raise GeometryError(f"{name} must be [x, y, z] (z optional), got {value!r}") from None
    if len(coords) == 2:
        coords.append(0.0)
    if len(coords) != 3:
        raise GeometryError(f"{name} must be [x, y, z] (z optional), got {value!r}")
    return (coords[0], coords[1], coords[2])


def _opt(ctx: HandlerContext, key: str, default=None):
    return ctx.command.params.get(key, default)


def _positive(value: float, name: str) -> float:
    if not value > 0:
        raise GeometryError(f"{name} must be positive, got {value:g} mm")
    return value


# -- pure placement planning ------------------------------------------------------------------------------


def wall_frame(start, end) -> tuple[tuple[float, float, float], float, float]:
    """(origin, length, angle in degrees about +Z) for a straight wall running start -> end in plan.

    The wall stands on the start point's elevation; a difference in elevation between the ends is refused
    because a wall is vertical (use a slab or a sloped roof for that).
    """
    dx, dy = end[0] - start[0], end[1] - start[1]
    if abs(end[2] - start[2]) > 1e-6:
        raise GeometryError("a wall's start and end must be at the same elevation; got z "
                            f"{start[2]:g} and {end[2]:g} mm")
    length = math.hypot(dx, dy)
    if length < 1e-6:
        raise GeometryError("a wall's start and end are the same point")
    return (start, length, math.degrees(math.atan2(dy, dx)))


def _side(direction, thickness: float, align: str) -> tuple[float, float]:
    """Plan offset from a wall's baseline to its mid-plane. ``Left`` grows the thickness towards
    direction x Z and ``Right`` the other way, as the stock walls built on a baseline do."""
    sign = {"Center": 0.0, "Left": 0.5, "Right": -0.5}[align]
    return (direction[1] * thickness * sign, -direction[0] * thickness * sign)


def wall_centre(start, end, thickness: float, align: str = "Center") -> tuple[tuple[float, float, float], float]:
    """(base centre, yaw) of the block of a wall drawn start -> end (BUG-2737).

    A wall without a base object is built centred on its placement, so the placement goes to the middle of
    the baseline, shifted across it by half the thickness for ``Left``/``Right``; the wall then runs from
    ``start`` to ``end`` exactly and two walls drawn end to end share the corner point."""
    origin, length, yaw = wall_frame(start, end)
    ux, uy = (end[0] - start[0]) / length, (end[1] - start[1]) / length
    sx, sy = _side((ux, uy), thickness, align)
    return ((start[0] + ux * length / 2 + sx, start[1] + uy * length / 2 + sy, start[2]), yaw)


def structure_plan(kind: str, *, position=None, start=None, end=None, width=None, depth=None, height=None,
                   thickness=None) -> dict:
    """Dimensions, placement and IFC class of a column, beam, slab or footing.

    column/footing: ``position`` is the centre of the base, ``width`` x ``depth`` the plan section, ``height``
    the rise. beam: ``start``/``end`` are the axis ends, ``width`` x ``depth`` the section (depth is vertical),
    hung below ``start``/``end`` so the top of the beam sits on the axis when ``top_aligned`` is the caller's
    choice (the plan reports ``origin`` at the axis). slab: ``position`` is the centre of the plan rectangle,
    ``width`` (X) x ``depth`` (Y), ``thickness`` its depth; the slab hangs below ``position``'s elevation.
    """
    kind = str(kind).lower()
    if kind not in STRUCTURE_KINDS:
        raise GeometryError(f"unknown structure kind {kind!r}; use one of {list(STRUCTURE_KINDS)}")
    ifc = _STRUCTURE_IFC[kind]
    if kind == "beam":
        if start is None or end is None:
            raise GeometryError("a beam needs start and end")
        dx, dy, dz = end[0] - start[0], end[1] - start[1], end[2] - start[2]
        span = math.sqrt(dx * dx + dy * dy + dz * dz)
        if span < 1e-6:
            raise GeometryError("a beam's start and end are the same point")
        w = _positive(width if width is not None else DEFAULTS["beam_width"], "width")
        d = _positive(depth if depth is not None else DEFAULTS["beam_depth"], "depth")
        yaw = math.degrees(math.atan2(dy, dx))
        pitch = -math.degrees(math.atan2(dz, math.hypot(dx, dy)))
        return {"ifc": ifc, "length": span, "width": w, "height": d, "origin": start,
                "yaw": yaw, "pitch": pitch, "centre_offset": (0.0, -w / 2.0, -d)}
    if position is None:
        raise GeometryError(f"a {kind} needs a position")
    if kind in ("column", "footing"):
        default_w = DEFAULTS["column"] if kind == "column" else 1000.0
        w = _positive(width if width is not None else default_w, "width")
        d = _positive(depth if depth is not None else w, "depth")
        h = _positive(height if height is not None else (3000.0 if kind == "column" else 400.0), "height")
        return {"ifc": ifc, "length": w, "width": d, "height": h, "origin": position, "yaw": 0.0, "pitch": 0.0,
                "centre_offset": (-w / 2.0, -d / 2.0, 0.0)}
    w = _positive(width if width is not None else 4000.0, "width")
    d = _positive(depth if depth is not None else 4000.0, "depth")
    t = _positive(thickness if thickness is not None else DEFAULTS["slab_thickness"], "thickness")
    return {"ifc": ifc, "length": w, "width": d, "height": t, "origin": position, "yaw": 0.0, "pitch": 0.0,
            "centre_offset": (-w / 2.0, -d / 2.0, -t)}


def opening_plan(kind: str, wall_start, wall_end, wall_thickness: float, offset: float, *, width=None, height=None,
                 sill=None) -> dict:
    """Where a window or door goes on a straight wall: ``offset`` mm from the wall's start along its axis.

    The opening's local X runs along the wall, its local Z is up; the returned ``origin`` is the opening's
    lower-left corner on the wall's mid-plane and ``yaw`` the wall's direction. A door sits on the floor
    (sill 0); a window defaults to a 900 mm sill.
    """
    kind = str(kind).lower()
    if kind not in OPENING_KINDS:
        raise GeometryError(f"unknown opening kind {kind!r}; use one of {list(OPENING_KINDS)}")
    base = DEFAULTS[kind]
    w = _positive(width if width is not None else base[0], "width")
    h = _positive(height if height is not None else base[1], "height")
    s = float(sill) if sill is not None else (0.0 if kind == "door" else DEFAULTS["window_sill"])
    if s < 0:
        raise GeometryError("sill cannot be negative")
    origin, length, yaw = wall_frame(wall_start, wall_end)
    if offset < 0 or offset + w > length + 1e-6:
        raise GeometryError(f"a {w:g} mm {kind} at {offset:g} mm does not fit a {length:g} mm wall")
    ux, uy = (wall_end[0] - wall_start[0]) / length, (wall_end[1] - wall_start[1]) / length
    return {"ifc": kind.capitalize(), "width": w, "height": h, "yaw": yaw, "thickness": wall_thickness,
            "origin": (wall_start[0] + ux * offset, wall_start[1] + uy * offset, wall_start[2] + s)}


def grid_plan(x_count: int, x_spacing: float, y_count: int, y_spacing: float) -> dict:
    """Axis positions (mm from the grid origin) for an orthogonal structural grid."""
    for label, count, spacing in (("x", x_count, x_spacing), ("y", y_count, y_spacing)):
        if count < 0 or int(count) != count:
            raise GeometryError(f"{label}_count must be a whole number of bays >= 0")
        if count and not spacing > 0:
            raise GeometryError(f"{label}_spacing must be positive")
    if not x_count and not y_count:
        raise GeometryError("a grid needs x_count or y_count above zero")
    return {"x": [i * x_spacing for i in range(int(x_count) + 1)] if x_count else [],
            "y": [j * y_spacing for j in range(int(y_count) + 1)] if y_count else []}


# -- document helpers -------------------------------------------------------------------------------------


def _arch(ctx: HandlerContext):
    """The Arch module, with this command's document active (the constructors write to the active one)."""
    app = _foamcad()
    doc = _doc(ctx)
    try:
        import Arch  # noqa: PLC0415
    except ImportError as exc:
        raise GeometryError("the BIM module is not available in this build: " + str(exc)) from exc
    if getattr(app, "ActiveDocument", None) is not doc:
        app.setActiveDocument(doc.Name)
    return app, doc, Arch


def _named(ctx: HandlerContext, key: str):
    name = _opt(ctx, key)
    if name in (None, ""):
        return None
    obj = _doc(ctx).getObject(str(name))
    if obj is None:
        raise GeometryError(f"{ctx.command.command_id}: no object named {name!r} for {key}")
    return obj


def _place(app, obj, origin, yaw=0.0, pitch=0.0, offset=(0.0, 0.0, 0.0)):
    """Rotate by yaw (about Z) then pitch (about the rotated Y); put the element's local ``offset`` corner on
    ``origin``."""
    rotation = app.Rotation(app.Vector(0, 0, 1), yaw)
    if pitch:
        rotation = rotation.multiply(app.Rotation(app.Vector(0, 1, 0), pitch))
    base = app.Vector(*origin) + rotation.multVec(app.Vector(*offset))
    obj.Placement = app.Placement(base, rotation)


def _finish(ctx: HandlerContext, obj, kind: str, label=None, level=None, extra=None) -> None:
    if label:
        obj.Label = str(label)
    if level is not None:
        level.addObject(obj)
    ifc = ctx.command.params.get("ifc_type")
    if ifc:
        if not hasattr(obj, "IfcType"):  # BUG-3422: an Arch Axis has no IFC class; say so, not a raw AttributeError
            raise input_error(GeometryError(f"{ctx.command.command_id}: this {kind} has no IFC class; "
                                            "leave out ifc_type"))
        obj.IfcType = str(ifc)
    doc = _doc(ctx)
    doc.recompute()
    _record(ctx, obj)
    if level is not None:
        ctx.modified.append(EntityRef("object", level.Name))
    payload = {"kind": kind, "object": obj.Name, "label": obj.Label, "ifc_type": getattr(obj, "IfcType", None)}
    payload.update(extra or {})
    ctx.artifacts.append(OperationArtifact(kind="bim_element", path="", payload=payload))


# -- handlers ---------------------------------------------------------------------------------------------


def create_level(ctx: HandlerContext) -> None:
    """CAD.BIM.LEVEL: a building storey (an Arch BuildingPart) at an elevation, optionally inside a building."""
    app, doc, Arch = _arch(ctx)
    elevation = _mm(_opt(ctx, "elevation", 0.0))
    height = _positive(_mm(_opt(ctx, "height", DEFAULTS["level_height"])), "height")
    level = Arch.makeFloor(name=_opt(ctx, "label"))
    level.Placement.Base = app.Vector(0, 0, elevation)
    if hasattr(level, "Height"):
        level.Height = height
    parent = _named(ctx, "building")
    _finish(ctx, level, "level", None, parent, {"elevation_mm": elevation, "height_mm": height})


def create_wall(ctx: HandlerContext) -> None:
    """CAD.BIM.WALL: a straight wall start -> end, or a wall on a base sketch/wire/face."""
    app, doc, Arch = _arch(ctx)
    height = _positive(_mm(_opt(ctx, "height", DEFAULTS["wall_height"])), "height")
    thickness = _positive(_mm(_opt(ctx, "thickness", DEFAULTS["wall_thickness"])), "thickness")
    align = str(_opt(ctx, "align", "Center")).capitalize()
    if align not in ALIGNMENTS:
        raise GeometryError(f"align must be one of {list(ALIGNMENTS)}, got {align!r}")
    base = _named(ctx, "base")
    if base is not None:
        wall = Arch.makeWall(base, height=height, width=thickness, align=align)
        extra = {"base": base.Name}
    else:
        start = _point(_require(ctx, "start"), "start")
        end = _point(_require(ctx, "end"), "end")
        _, length, _ = wall_frame(start, end)
        centre, yaw = wall_centre(start, end, thickness, align)
        wall = Arch.makeWall(None, length=length, width=thickness, height=height, align=align)
        _place(app, wall, centre, yaw)
        extra = {"length_mm": length, "yaw_deg": yaw}
    extra.update({"height_mm": height, "thickness_mm": thickness})
    _finish(ctx, wall, "wall", _opt(ctx, "label"), _named(ctx, "level"), extra)


def create_structure(ctx: HandlerContext) -> None:
    """CAD.BIM.STRUCTURE: a column, beam, slab or footing, as a block or on a base profile."""
    app, doc, Arch = _arch(ctx)
    kind = str(_require(ctx, "kind")).lower()
    base = _named(ctx, "base")
    get = lambda key: _mm(ctx.command.params[key]) if key in ctx.command.params else None  # noqa: E731
    if base is not None:
        thickness = _positive(get("thickness") or get("height") or DEFAULTS["slab_thickness"], "thickness")
        element = Arch.makeStructure(base, height=thickness)
        element.IfcType = _STRUCTURE_IFC.get(kind, "Slab")
        extra = {"base": base.Name, "height_mm": thickness}
    else:
        plan = structure_plan(
            kind, position=_point(ctx.command.params["position"], "position") if "position" in ctx.command.params else None,
            start=_point(ctx.command.params["start"], "start") if "start" in ctx.command.params else None,
            end=_point(ctx.command.params["end"], "end") if "end" in ctx.command.params else None,
            width=get("width"), depth=get("depth"), height=get("height"), thickness=get("thickness"))
        element = Arch.makeStructure(None, plan["length"], plan["width"], plan["height"])
        element.IfcType = plan["ifc"]
        # structure_plan's offset assumes the block's min corner sits on its local origin; Arch builds
        # columns/beams/slabs centred on it (in X/Y, and in Z for the horizontal ones), so shift by the
        # block's real min corner.
        doc.recompute()
        lo = element.Shape.BoundBox
        offset = tuple(o - m for o, m in zip(plan["centre_offset"], (lo.XMin, lo.YMin, lo.ZMin)))
        _place(app, element, plan["origin"], plan["yaw"], plan["pitch"], offset)
        extra = {"length_mm": plan["length"], "width_mm": plan["width"], "height_mm": plan["height"]}
    # D-B086-3: Arch names a block by its proportions (a flat slab came out "Beam"); the kind names it
    _finish(ctx, element, kind, _opt(ctx, "label") or kind.capitalize(), _named(ctx, "level"), extra)


def create_opening(ctx: HandlerContext) -> None:
    """CAD.BIM.OPENING: a window or door set into a straight wall at a distance along it."""
    app, doc, Arch = _arch(ctx)
    kind = str(_require(ctx, "kind")).lower()
    wall = _named(ctx, "wall")
    if wall is None:
        raise GeometryError("CAD.BIM.OPENING requires wall")
    start, end, thickness = _wall_axis(app, wall)
    get = lambda key: _mm(ctx.command.params[key]) if key in ctx.command.params else None  # noqa: E731
    plan = opening_plan(kind, start, end, thickness, _mm(_opt(ctx, "offset", 0.0)),
                        width=get("width"), height=get("height"), sill=get("sill"))
    # the opening's profile lies in the wall's mid-plane: local X along the wall, local Y up
    rotation = app.Rotation(app.Vector(0, 0, 1), plan["yaw"]).multiply(app.Rotation(app.Vector(1, 0, 0), 90))
    opening = _make_opening(Arch, kind, plan["width"], plan["height"],
                            app.Placement(app.Vector(*plan["origin"]), rotation))
    opening.IfcType = plan["ifc"]
    opening.Hosts = [wall]
    _finish(ctx, opening, kind, _opt(ctx, "label"), None,
            {"host": wall.Name, "width_mm": plan["width"], "height_mm": plan["height"]})


def _length(value) -> float:
    return float(value.Value) if hasattr(value, "Value") else float(value)


def _wall_axis(app, wall):
    """(start, end, thickness) of a straight wall's mid-plane line at its foot.

    A wall without a base is a block centred on its placement (``create_wall``); a wall on a base follows
    one straight edge, with its mid-plane beside it for ``Left``/``Right`` alignment."""
    thickness = _length(wall.Width)
    base = getattr(wall, "Base", None)
    if base is None:
        half = _length(wall.Length) / 2
        centre = wall.Placement.Base
        u = wall.Placement.Rotation.multVec(app.Vector(1, 0, 0))
        return ((centre.x - u.x * half, centre.y - u.y * half, centre.z),
                (centre.x + u.x * half, centre.y + u.y * half, centre.z), thickness)
    edges = list(getattr(getattr(base, "Shape", None), "Edges", None) or [])
    if len(edges) != 1 or type(edges[0].Curve).__name__ not in ("Line", "LineSegment"):
        raise GeometryError(f"{wall.Name} is not a straight wall (its base {base.Name} is not one straight "
                            "edge); an opening is placed along a straight wall")
    p0, p1 = edges[0].Vertexes[0].Point, edges[0].Vertexes[-1].Point
    length = math.hypot(p1.x - p0.x, p1.y - p0.y)
    if length < 1e-6:
        raise GeometryError(f"{wall.Name}'s base has no length in plan")
    sx, sy = _side(((p1.x - p0.x) / length, (p1.y - p0.y) / length), thickness, str(getattr(wall, "Align", "Center")))
    return ((p0.x + sx, p0.y + sy, p0.z), (p1.x + sx, p1.y + sy, p1.z), thickness)


#: The stock BIM tab's window and door presets and their default frame sizes (mm): H1, H2, H3, W1, W2, O1, O2.
_PRESET = {"window": "Fixed", "door": "Simple door"}
_PRESET_FRAME = (50.0, 50.0, 50.0, 100.0, 50.0, 0.0, 50.0)


def _make_opening(Arch, kind: str, width: float, height: float, placement):
    """A window or door built like the stock BIM tab's: a preset profile sketch at ``placement`` and its
    frame/panel parts, so it has a shape, cuts its host and recomputes after a reopen (BUG-2738).

    The stock constructor names every opening ``Window``; a door is given the internal name ``Door``."""
    real = Arch._initializeArchObject

    def initialise(*args, **kwargs):
        if kind == "door" and kwargs.get("internalName") == "Window":
            kwargs["internalName"] = "Door"
        return real(*args, **kwargs)

    Arch._initializeArchObject = initialise
    try:
        opening = Arch.makeWindowPreset(_PRESET[kind], width, height, *_PRESET_FRAME, placement=placement)
    finally:
        Arch._initializeArchObject = real
    if opening is None:
        raise GeometryError(f"the stock {_PRESET[kind]!r} preset could not build a {width:g} x {height:g} mm {kind}")
    return opening


def _centre(objects):
    """The centre of the bounding box of *objects*' shapes, as (x, y, z)."""
    box = None
    for obj in objects:
        bb = obj.Shape.BoundBox
        box = [bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax] if box is None else [
            min(box[0], bb.XMin), min(box[1], bb.YMin), min(box[2], bb.ZMin),
            max(box[3], bb.XMax), max(box[4], bb.YMax), max(box[5], bb.ZMax)]
    return tuple((box[i] + box[i + 3]) / 2 for i in range(3))


def facing_face(faces, centre) -> int:
    """Index of the largest face whose normal points toward *centre* (pure). *faces*: (area, centre, normal)."""
    best, index = -1.0, None
    for i, (area, at, normal) in enumerate(faces):
        toward = sum(n * (c - a) for n, c, a in zip(normal, centre, at))
        if toward > 1e-9 and area > best:
            best, index = area, i
    if index is None:
        raise GeometryError("CAD.BIM.SPACE: a boundary has no face that looks into the room")
    return index


def _facing_face(obj, centre) -> str:
    faces = []
    for face in obj.Shape.Faces:
        at = face.CenterOfMass
        u, v = face.Surface.parameter(at)
        normal = face.normalAt(u, v)
        faces.append((face.Area, (at.x, at.y, at.z), (normal.x, normal.y, normal.z)))
    return "Face%d" % (facing_face(faces, centre) + 1)


def create_space(ctx: HandlerContext) -> None:
    """CAD.BIM.SPACE: a room volume bounded by walls/slabs, or on a base face."""
    app, doc, Arch = _arch(ctx)
    names = _opt(ctx, "boundaries") or []
    if isinstance(names, str):
        names = [names]
    boundaries = [doc.getObject(n) for n in names]
    if any(b is None for b in boundaries):
        missing = [n for n, b in zip(names, boundaries) if b is None]
        raise GeometryError(f"CAD.BIM.SPACE: no object named {missing}")
    base = _named(ctx, "base")
    if base is None and not boundaries:
        raise GeometryError("CAD.BIM.SPACE needs boundaries or a base")
    if boundaries:
        # D-B087-3: Arch bounds a space by faces; given whole objects it took the first wall as the space's base
        # (a copy of that wall). Each boundary gives the face that looks into the room.
        space = Arch.makeSpace([(b, [_facing_face(b, _centre(boundaries))]) for b in boundaries], base)
    else:
        space = Arch.makeSpace(None, base)
    _finish(ctx, space, "space", _opt(ctx, "label"), _named(ctx, "level"), {"boundaries": [b.Name for b in boundaries]})


def create_roof(ctx: HandlerContext) -> None:
    """CAD.BIM.ROOF: a roof over a closed base wire/sketch with a slope, run, thickness and overhang."""
    app, doc, Arch = _arch(ctx)
    base = _named(ctx, "base")
    if base is None:
        raise GeometryError("CAD.BIM.ROOF requires base (a closed sketch or wire)")
    slope = to_deg(ctx.command.params["slope"]) if "slope" in ctx.command.params else 45.0
    if not 0 < slope < 90:
        raise GeometryError(f"slope must be between 0 and 90 degrees, got {slope:g}")
    run = _positive(_mm(_opt(ctx, "run", 1000.0)), "run")
    thickness = _positive(_mm(_opt(ctx, "thickness", 200.0)), "thickness")
    overhang = _mm(_opt(ctx, "overhang", 0.0))
    if overhang < 0:
        raise GeometryError("overhang cannot be negative")
    roof = Arch.makeRoof(base, angles=[slope], run=[run], thickness=[thickness], overhang=[overhang])
    _finish(ctx, roof, "roof", _opt(ctx, "label"), _named(ctx, "level"),
            {"slope_deg": slope, "run_mm": run, "thickness_mm": thickness, "overhang_mm": overhang})


def create_stairs(ctx: HandlerContext) -> None:
    """CAD.BIM.STAIRS: a straight flight from ``origin`` rising ``height`` over ``length`` in direction ``yaw``."""
    app, doc, Arch = _arch(ctx)
    d_len, d_wid, d_hgt, d_steps = DEFAULTS["stairs"]
    length = _positive(_mm(_opt(ctx, "length", d_len)), "length")
    width = _positive(_mm(_opt(ctx, "width", d_wid)), "width")
    height = _positive(_mm(_opt(ctx, "height", d_hgt)), "height")
    steps = int(_opt(ctx, "steps", d_steps))
    if steps < 2:
        raise GeometryError("stairs need at least 2 steps")
    origin = _point(_opt(ctx, "origin", [0, 0, 0]), "origin")
    yaw = to_deg(ctx.command.params["yaw"]) if "yaw" in ctx.command.params else 0.0
    stairs = Arch.makeStairs(None, length, width, height, steps)
    _place(app, stairs, origin, yaw)
    _finish(ctx, stairs, "stairs", _opt(ctx, "label"), _named(ctx, "level"),
            {"length_mm": length, "width_mm": width, "height_mm": height, "steps": steps,
             "riser_mm": height / steps})


def create_section_plane(ctx: HandlerContext) -> None:
    """CAD.BIM.SECTION_PLANE: a cutting plane through ``origin``, normal along X, Y or Z, over some objects."""
    app, doc, Arch = _arch(ctx)
    axis = str(_opt(ctx, "axis", "Y")).upper()
    if axis not in SECTION_AXES:
        raise GeometryError(f"axis must be one of {list(SECTION_AXES)}, got {axis!r}")
    names = _opt(ctx, "objects") or []
    if isinstance(names, str):
        names = [names]
    objects = [doc.getObject(n) for n in names]
    if any(o is None for o in objects):
        raise GeometryError("CAD.BIM.SECTION_PLANE: unknown object in objects")
    plane = Arch.makeSectionPlane(objects or None)
    origin = _point(_opt(ctx, "origin", [0, 0, 0]), "origin")
    # the plane's normal is its local Z: Y-normal cuts a front elevation, X-normal a side, Z-normal a plan
    rot = {"Z": app.Rotation(), "Y": app.Rotation(app.Vector(1, 0, 0), 90),
           "X": app.Rotation(app.Vector(0, 1, 0), 90)}[axis]
    plane.Placement = app.Placement(app.Vector(*origin), rot)
    # D-B087-1: Arch's section plane takes its size from its view provider (DisplayLength / DisplayHeight); it
    # has no Width / Height of its own, so the typed sizes were dropped
    view = getattr(plane, "ViewObject", None) if getattr(app, "GuiUp", False) else None
    for key, prop in (("size_x", "DisplayLength"), ("size_y", "DisplayHeight")):
        if key in ctx.command.params and view is not None and hasattr(view, prop):
            setattr(view, prop, _positive(_mm(ctx.command.params[key]), key))
    _finish(ctx, plane, "section_plane", _opt(ctx, "label"), None, {"axis": axis, "objects": list(names)})


def create_hierarchy(ctx: HandlerContext) -> None:
    """CAD.BIM.HIERARCHY: a project, site or building grouping existing objects (levels, sites, elements)."""
    app, doc, Arch = _arch(ctx)
    kind = str(_require(ctx, "kind")).lower()
    if kind not in HIERARCHY_KINDS:
        raise GeometryError(f"kind must be one of {list(HIERARCHY_KINDS)}, got {kind!r}")
    names = _opt(ctx, "members") or []
    if isinstance(names, str):
        names = [names]
    members = [doc.getObject(n) for n in names]
    if any(m is None for m in members):
        raise GeometryError("CAD.BIM.HIERARCHY: unknown object in members")
    maker = {"project": Arch.makeProject, "site": Arch.makeSite, "building": Arch.makeBuilding}[kind]
    group = maker(members or None)
    _finish(ctx, group, kind, _opt(ctx, "label"), None, {"members": list(names)})


STOREY = "Building Storey"  # the IfcType of a level (an Arch BuildingPart made by CAD.BIM.LEVEL)


def set_element(ctx: HandlerContext) -> None:
    """CAD.BIM.ELEMENT.SET (PLAN-021 A5-35): re-assign a committed element's level, IFC class or base, one undo step.

    ``level`` moves it into that storey (out of any other); ``no_level`` takes it out of its storey; ``ifc_type``
    must be one of the element's own IfcType choices; ``base`` must be another object and the element must have a
    Base. Nothing to change is refused."""
    doc = _doc(ctx)
    params = ctx.command.params  # every key read as params.get("...") so the declared-keys guard sees them
    element = _named(ctx, "element") if params.get("element") else None
    if element is None:
        raise GeometryError("CAD.BIM.ELEMENT.SET requires element")
    if not hasattr(element, "IfcType"):
        raise GeometryError(f"{element.Name} is not a BIM element (it has no IFC class)")
    level = _named(ctx, "level") if params.get("level") else None
    no_level = bool(params.get("no_level", False))
    if level is not None and no_level:
        raise GeometryError("give level or no_level, not both")
    changed = {}
    if level is not None or no_level:
        if level is not None and (level is element or str(getattr(level, "IfcType", "")) != STOREY):
            raise GeometryError(f"{level.Name} is not a level (a {STOREY})")
        for parent in list(getattr(element, "InList", ()) or ()):
            if parent is not level and str(getattr(parent, "IfcType", "")) == STOREY \
                    and element in (getattr(parent, "Group", ()) or ()):
                parent.removeObject(element)
                ctx.modified.append(EntityRef("object", parent.Name))
        if level is not None and element not in (getattr(level, "Group", ()) or ()):
            level.addObject(element)
            ctx.modified.append(EntityRef("object", level.Name))
        changed["level"] = level.Name if level is not None else None
    ifc = params.get("ifc_type")
    if ifc not in (None, ""):
        allowed = list(element.getEnumerationsOfProperty("IfcType") or ()) \
            if hasattr(element, "getEnumerationsOfProperty") else []
        ifc = ifc_class(ifc, allowed, element.Name)
        element.IfcType = ifc
        changed["ifc_type"] = ifc
    base = _named(ctx, "base") if params.get("base") else None
    if base is not None:
        if base is element:
            raise GeometryError("an element cannot be its own base")
        if not hasattr(element, "Base"):
            raise GeometryError(f"{element.Name} has no base to change")
        element.Base = base
        changed["base"] = base.Name
    if not changed:
        raise GeometryError("CAD.BIM.ELEMENT.SET: nothing to change (give level, no_level, ifc_type or base)")
    doc.recompute()
    ctx.modified.append(EntityRef("object", element.Name))
    ctx.artifacts.append(OperationArtifact(kind="bim_element", path="", payload={
        "kind": "edit", "object": element.Name, "label": element.Label, **changed}))


def create_grid(ctx: HandlerContext) -> None:
    """CAD.BIM.GRID: an orthogonal structural grid of axes (``x_count`` x ``y_count`` bays)."""
    app, doc, Arch = _arch(ctx)
    plan = grid_plan(int(_opt(ctx, "x_count", 0)), _mm(_opt(ctx, "x_spacing", 6000.0)),
                     int(_opt(ctx, "y_count", 0)), _mm(_opt(ctx, "y_spacing", 6000.0)))
    origin = _point(_opt(ctx, "origin", [0, 0, 0]), "origin")
    created = []
    level = _named(ctx, "level")
    # D-B085-4: each line spans the other set's extent, so the two sets cross at the grid points
    extent = {"X": plan["y"][-1] if plan["y"] else 0.0, "Y": plan["x"][-1] if plan["x"] else 0.0}
    # Arch axes: makeAxis(num, size) lays `num` parallel axes; X-axes run along Y, Y-axes along X.
    for label, positions in (("X", plan["x"]), ("Y", plan["y"])):
        if not positions:
            continue
        spacing = positions[1] - positions[0] if len(positions) > 1 else 0.0
        axes = Arch.makeAxis(len(positions), spacing)
        axes.Label = f"{_opt(ctx, 'label', 'Grid')} {label}"
        if extent[label] > 0:
            axes.Length = extent[label]
        if label == "X":
            axes.Placement = app.Placement(app.Vector(*origin), app.Rotation())
        else:  # turned a quarter: its lines run toward -X, so it starts at the far end and ends at the origin
            length = float(getattr(axes.Length, "Value", axes.Length))
            axes.Placement = app.Placement(app.Vector(origin[0] + length, origin[1], origin[2]),
                                           app.Rotation(app.Vector(0, 0, 1), 90))
        created.append(axes)
    for axes in created[:-1]:
        if level is not None:  # D-B085-2: every axis set of the grid is filed in the level, not only the last
            level.addObject(axes)
        doc.recompute()
        _record(ctx, axes)
    _finish(ctx, created[-1], "grid", None, level,
            {"x_positions_mm": plan["x"], "y_positions_mm": plan["y"],
             "axes": [a.Name for a in created]})


BIM_HANDLERS = {
    "CAD.BIM.LEVEL": create_level,
    "CAD.BIM.WALL": create_wall,
    "CAD.BIM.STRUCTURE": create_structure,
    "CAD.BIM.OPENING": create_opening,
    "CAD.BIM.SPACE": create_space,
    "CAD.BIM.ROOF": create_roof,
    "CAD.BIM.STAIRS": create_stairs,
    "CAD.BIM.SECTION_PLANE": create_section_plane,
    "CAD.BIM.HIERARCHY": create_hierarchy,
    "CAD.BIM.GRID": create_grid,
    "CAD.BIM.ELEMENT.SET": set_element,
}
