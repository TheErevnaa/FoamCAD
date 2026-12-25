# SPDX-License-Identifier: LGPL-2.1-or-later
"""B2: steps shared by Sweep and Loft after the core feature: thin walls, cut, merge faces.

- ``thin``: a wall of ``thickness`` instead of a solid. Each planar section becomes
  ``ThinProfileFeature`` objects (parametric: Source, Thickness, Side). A closed
  section gives an *outer* and an *inner* loop (the wall lies ``outside`` the section,
  ``inside`` it, or ``both`` ways, half each); the caller sweeps/lofts both and the
  wall is ``Part::Cut(outer, inner)``. An open section gives one closed *outline*,
  ``thickness`` wide about the section with round ends (side ``both``); side ``left`` /
  ``right`` (E5, BUG-924) gives a one-sided band of ``thickness`` on that side of the wire's
  travel direction, seen from the positive side of the section's plane (the side its normal
  points to along +X / +Y / +Z, whichever dominates), with square ends (a planar section).
- ``thin`` on a surface (E4, BUG-924): when the sections are not planar, or the loft is
  shaped by start/end conditions, seams or interior sections, the feature is built as a
  surface and ``ThinShellFeature`` offsets it into a wall (OCCT ``makeOffsetShape`` with
  fill). Which way is "outside" is read from the surface normal against a point inside
  the first section (its centroid); an open non-planar section is still thickened both ways only.
- ``cut``: the result is removed from a target body (``Part::Cut``); a tool that
  misses the target is refused.
- ``merge_faces``: ``Part::Refine`` joins coplanar/co-surface faces the sweep or loft
  left split; the face counts before and after are reported.
"""

from __future__ import annotations

from ..facade.envelope import EntityRef, OperationArtifact
from .containers import placed
from .handlers import GeometryError, HandlerContext, _doc, _object, _record, _recompute
from .units import to_mm

SIDES = ("both", "inside", "outside")
#: One-sided wall of an open planar section: left / right of the wire's travel direction.
OPEN_SIDES = ("left", "right")
ALL_SIDES = SIDES + OPEN_SIDES
ROLES = ("outer", "inner", "outline")


# ------------------------------------------------------------------ pure


def offsets(side: str, thickness: float) -> dict:
    """Signed offset (positive grows the loop) of the outer and inner loops for a closed section."""
    if side == "outside":
        return {"outer": thickness, "inner": 0.0}
    if side == "inside":
        return {"outer": 0.0, "inner": -thickness}
    return {"outer": thickness / 2.0, "inner": -thickness / 2.0}


def check_thin(thickness, side: str) -> float:
    """The thickness in mm, or GeometryError."""
    try:
        mm = to_mm(thickness)
    except Exception as exc:  # noqa: BLE001
        raise GeometryError(f"thin: {exc}") from None
    if not mm > 0.0:
        raise GeometryError(f"thin must be a wall thickness greater than zero; got {mm:g} mm")
    if side not in ALL_SIDES:
        raise GeometryError(f"thin_side must be one of {ALL_SIDES}; got {side!r}")
    return mm


_OPEN_ONLY = ("an open section is thickened both ways (thin_side 'both') or to one side (thin_side 'left' / "
              "'right'); 'inside' and 'outside' need a closed section")


def one_sided_outline(wire, thickness: float, side: str):
    """Closed outline of the band `thickness` wide on `side` (left / right) of the planar open `wire`."""
    import Part  # noqa: PLC0415

    plane = wire.findPlane()
    n = plane.Axis
    big = max((abs(n.x), 0), (abs(n.y), 1), (abs(n.z), 2))[1]
    if (n.x, n.y, n.z)[big] < 0.0:
        n = n * -1.0
    pts = wire.discretize(Number=5)
    mid, tangent = pts[2], pts[3] - pts[1]
    left = n.cross(tangent)
    want = 1.0 if side == "left" else -1.0
    off = None
    for d in (thickness, -thickness):  # the sign of an open offset says which side it grows to
        cand = wire.makeOffset2D(d, 0, False, True)
        near = cand.distToShape(Part.Vertex(mid))[1][0][0]
        if (near - mid).dot(left) * want > 0.0:
            off = cand
            break
    if off is None or not off.Edges:
        raise ValueError("the one-sided wall could not be offset from the section")
    a, b = wire.OrderedVertexes[0].Point, wire.OrderedVertexes[-1].Point
    c, d = off.OrderedVertexes[0].Point, off.OrderedVertexes[-1].Point
    if (a - c).Length + (b - d).Length > (a - d).Length + (b - c).Length:
        c, d = d, c
    edges = list(wire.Edges) + list(off.Edges)
    edges += [Part.LineSegment(a, c).toShape(), Part.LineSegment(b, d).toShape()]
    out = Part.Wire(Part.__sortEdges__(edges))
    face = Part.Face(out)
    if not out.isClosed() or not face.isValid() or not band_is_whole(face.Area, wire.Length, off.Length, thickness):
        raise ValueError(f"offsetting the open section {thickness:g} mm to one side did not give a valid "
                         f"band; the wall is thicker than the section's curvature allows")
    return out


def band_is_whole(area: float, length: float, offset_length: float, thickness: float, tol: float = 0.02) -> bool:
    """True when a one-sided band is the whole strip between a wire and its offset.

    Steiner: the strip between a curve and its parallel curve at distance t has area t * (L + L') / 2, with
    L, L' the two lengths. An offset that folded back on itself at a bend tighter than t is trimmed (its
    length and the band's area both drop below what the untrimmed strip needs), so the area stops matching."""
    expect = thickness * (length + offset_length) / 2.0
    return expect > 0.0 and abs(area - expect) <= tol * expect


# ------------------------------------------------------------------ kernel


def thin_wire(shape, thickness: float, side: str, role: str):
    """The wire of a section `shape` for `role` (see the module note)."""
    from .sweep_laws import as_wire, planar  # noqa: PLC0415

    wire = as_wire(shape)
    if wire is None:
        raise ValueError("a thin section must be one wire")
    if not planar(wire):
        raise ValueError("a thin wall needs planar sections (a wall is an offset of the section in its plane)")
    if not wire.isClosed():
        if role != "outline":
            raise ValueError("an open section gives one outline")
        if side in OPEN_SIDES:
            return one_sided_outline(wire, thickness, side)
        if side != "both":
            raise ValueError(_OPEN_ONLY)
        return wire.makeOffset2D(thickness / 2.0, 0)
    if role == "outline":
        raise ValueError("a closed section gives an outer and an inner loop, not an outline")
    if side in OPEN_SIDES:
        raise ValueError(f"thin_side '{side}' is for an open section; a closed one is thickened "
                         f"'inside', 'outside' or 'both'")
    d = offsets(side, thickness)[role]
    if abs(d) < 1e-12:
        return wire
    out = wire.makeOffset2D(d, 0)
    if not out.isClosed():
        raise ValueError(f"offsetting the section by {d:g} mm collapsed it; the wall is thicker than "
                         f"the section allows")
    return out


class ThinProfileFeature:
    """FeaturePython: the offset loop of a section (Source) for a thin wall."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, source, thickness: float, side: str, role: str):
        obj.addProperty("App::PropertyLink", "Source", "Thin", "The section this loop offsets")
        obj.addProperty("App::PropertyLength", "Thickness", "Thin", "Wall thickness")
        obj.addProperty("App::PropertyEnumeration", "Side", "Thin", "Which side of the section the wall lies on")
        obj.addProperty("App::PropertyEnumeration", "Role", "Thin", "outer / inner loop, or the outline of an open section")
        obj.Side, obj.Role = list(ALL_SIDES), list(ROLES)
        obj.Source, obj.Thickness, obj.Side, obj.Role = source, thickness, side, role
        ThinProfileFeature(obj)

    def execute(self, obj):
        try:
            shape = thin_wire(obj.Source.Shape, float(obj.Thickness.Value), obj.Side, obj.Role)
        except ValueError as exc:
            raise ValueError(f"{obj.Source.Name}: {exc}") from None
        # BUG-2355: an unoffset loop is the sketch's own wire, its Placement held as a Location that a recompute
        # replaces with the feature's Placement; carry it over (BUG-946 idiom).
        placement = placed(obj, shape.Placement)
        obj.Shape = shape
        obj.Placement = placement

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def thin_sections(ctx: HandlerContext, sections, thickness: float, side: str, name: str):
    """([outer or outline objects], [inner objects] or None) for `sections`, hidden helpers."""
    from .sweep_laws import as_wire  # noqa: PLC0415

    doc = _doc(ctx)
    closed = []
    for section in sections:
        wire = as_wire(section.Shape)
        if wire is None:
            raise GeometryError(f"CAD thin: {section.Name} is not one wire")
        closed.append(wire.isClosed())
    if any(closed) and not all(closed):
        raise GeometryError("thin: the sections must be all closed or all open")
    outer, inner = [], []
    for n, (section, is_closed) in enumerate(zip(sections, closed), 1):
        roles = ("outer", "inner") if is_closed else ("outline",)
        for role in roles:
            try:  # refuse before any object exists
                thin_wire(section.Shape, thickness, side, role)
            except ValueError as exc:
                raise GeometryError(f"thin: {section.Name}: {exc}") from None
            obj = doc.addObject("Part::FeaturePython", f"{name}{role.capitalize()}Section{n}")
            ThinProfileFeature.setup(obj, section, thickness, side, role)
            if getattr(obj, "ViewObject", None) is not None:
                obj.ViewObject.Proxy = 0
            try:
                _recompute(ctx, obj)
            except GeometryError as exc:
                raise GeometryError(f"thin: {exc}") from None
            obj.Visibility = False
            _record(ctx, obj)
            (inner if role == "inner" else outer).append(obj)
    return outer, (inner or None)


class ThinShellFeature:
    """FeaturePython: the wall of a swept or lofted surface (Source), `Thickness` to `Side`."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, source, thickness: float, side: str, inside):
        obj.addProperty("App::PropertyLink", "Source", "Thin", "The surface the wall is offset from")
        obj.addProperty("App::PropertyLength", "Thickness", "Thin", "Wall thickness")
        obj.addProperty("App::PropertyEnumeration", "Side", "Thin", "Which side of the surface the wall lies on")
        obj.addProperty("App::PropertyVector", "Inside", "Thin",
                        "A point inside the sections: the surface normal pointing away from it is outside")
        obj.Side = list(SIDES)
        obj.Source, obj.Thickness, obj.Side, obj.Inside = source, thickness, side, inside
        ThinShellFeature(obj)

    def execute(self, obj):
        obj.Shape = shell_wall(obj.Source.Shape, float(obj.Thickness.Value), obj.Side, obj.Inside)

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def shell_wall(shape, thickness: float, side: str, inside):
    """Solid wall `thickness` thick on `side` of the faces of `shape` (see ThinShellFeature)."""
    import Part  # noqa: PLC0415

    faces = shape.copy().Faces  # BUG-298: OCCT's offset can corrupt its input faces, here the Source's own
    if not faces:
        raise ValueError("the thin wall's source has no surface")
    surface = Part.Shell(faces) if len(faces) > 1 else faces[0]
    face = faces[0]
    u0, u1, v0, v1 = face.ParameterRange
    u, v = (u0 + u1) / 2.0, (v0 + v1) / 2.0
    outward = 1.0 if (face.valueAt(u, v) - inside).dot(face.normalAt(u, v)) > 0.0 else -1.0
    if side == "both":
        surface = surface.makeOffsetShape(outward * thickness / 2.0, 1e-4)
        signed = -outward * thickness
    else:
        signed = outward * thickness if side == "outside" else -outward * thickness
    wall = surface.makeOffsetShape(signed, 1e-4, fill=True)
    if not wall.Solids or not wall.isValid():
        raise ValueError(f"offsetting the surface by {thickness:g} mm did not give a valid wall; the wall is "
                         f"thicker than the surface's curvature allows")
    return wall.Solids[0] if len(wall.Solids) == 1 else wall


def thin_shell(ctx: HandlerContext, name: str, surface_obj, thickness: float, side: str, inside):
    """A ThinShellFeature wall of `surface_obj` (hidden afterwards)."""
    obj = _doc(ctx).addObject("Part::FeaturePython", name)
    ThinShellFeature.setup(obj, surface_obj, thickness, side, inside)
    if getattr(obj, "ViewObject", None) is not None:
        obj.ViewObject.Proxy = 0
    try:
        _recompute(ctx, obj)
    except GeometryError as exc:
        raise GeometryError(f"thin: {exc}") from None
    try:
        surface_obj.Visibility = False
    except Exception:  # noqa: BLE001
        pass
    _record(ctx, obj)
    return obj


def needs_shell(sections) -> bool:
    """True when a section is not planar, so the wall must be offset from the surface."""
    from .sweep_laws import as_wire, planar  # noqa: PLC0415

    return any(not planar(as_wire(s.Shape) or s.Shape) for s in sections)


def inside_point(sections, side: str):
    """The centroid of the first section (the wall's inside reference); open sections allow 'both' only."""
    from FoamApp import Vector  # noqa: PLC0415

    from .sweep_laws import as_wire  # noqa: PLC0415

    wire = as_wire(sections[0].Shape)
    if wire is None:
        raise GeometryError(f"thin: {sections[0].Name} is not one wire")
    if side in OPEN_SIDES and wire.isClosed():
        raise GeometryError(f"thin: thin_side '{side}' is for an open section; a closed one is thickened "
                            f"'inside', 'outside' or 'both'")
    if not wire.isClosed() and side != "both":
        raise GeometryError("thin: an open non-planar section is thickened both ways (thin_side 'both'); "
                            "a one-sided wall needs a planar open section, or a closed section")
    points = wire.discretize(Number=128)
    c = Vector()
    for p in points:
        c += p
    return c * (1.0 / len(points))


def thin_wall(ctx: HandlerContext, name: str, outer, inner):
    """``Part::Cut(outer, inner)`` as the thin wall, or `outer` itself for an open section's outline."""
    if inner is None:
        return outer
    return cut_objects(ctx, name, outer, inner, "thin wall")


def cut_objects(ctx: HandlerContext, name: str, base, tool, what: str):
    """``Part::Cut(base, tool)``; refuses a tool that removes nothing or empties the base."""
    doc = _doc(ctx)
    obj = doc.addObject("Part::Cut", name)
    obj.Base, obj.Tool = base, tool
    try:
        _recompute(ctx, obj)
    except GeometryError as exc:
        raise GeometryError(f"{exc} (the {what} cut of {base.Name} by {tool.Name})") from exc
    if not obj.Shape.Solids:
        raise GeometryError(f"the {what} cut left no solid; {tool.Name} swallows {base.Name}")
    removed = float(base.Shape.Volume) - float(obj.Shape.Volume)
    if removed <= max(1e-7, abs(base.Shape.Volume) * 1e-9):
        raise GeometryError(f"the {what} does not touch {base.Name}; nothing was removed. Move the "
                            f"swept or lofted tool so it overlaps the body.")
    for operand in (base, tool):
        try:
            operand.Visibility = False
        except Exception:  # noqa: BLE001
            pass
        ctx.modified.append(EntityRef("object", operand.Name))
    _record(ctx, obj)
    return obj


def refine(ctx: HandlerContext, name: str, source):
    """``Part::Refine`` of `source`, reporting the faces merged."""
    doc = _doc(ctx)
    obj = doc.addObject("Part::Refine", name)
    obj.Source = source
    _recompute(ctx, obj)
    before, after = len(source.Shape.Faces), len(obj.Shape.Faces)
    try:
        source.Visibility = False
    except Exception:  # noqa: BLE001
        pass
    ctx.modified.append(EntityRef("object", source.Name))
    _record(ctx, obj)
    ctx.artifacts.append(OperationArtifact(kind="merge_faces", payload={
        "feature": obj.Name, "source": source.Name, "faces_before": before, "faces_after": after}))
    return obj


def finish(ctx: HandlerContext, name: str, result, *, cut_from=None, merge_faces=False):
    """Apply cut then merge_faces to `result`; returns the final object."""
    final = result
    if cut_from is not None:
        final = cut_objects(ctx, f"{name}Cut", cut_from, final, "cut")
    if merge_faces:
        final = refine(ctx, f"{name}Merged", final)
    return final
