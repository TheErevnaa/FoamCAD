# SPDX-License-Identifier: LGPL-2.1-or-later
"""FT-13 helix sweep: ``CAD.SWEEP`` with ``helix_pitch`` builds its own helical path.

The helix axis is the global X/Y/Z axis or any direction, through the origin or through ``helix_origin``, or a
straight edge / datum line (``helix_axis="Obj.Edge3"`` or a line object) that gives both (BUG-1053); the helix
starts at the profile's centre, so the radius is that centre's distance from the axis -- the profile is where the
thread/spring wire is, and no separate curve has to be made, placed and picked first. A profile in a
plane through the axis (a thread tooth, a spring wire section) sweeps a volume of exactly
area x 2 pi x centre radius x turns (Pappus on a screw motion), which the check uses.
"""

from __future__ import annotations

from .handlers import GeometryError, HandlerContext, _doc, _foamcad, _record, _recompute
from .units import to_mm

KEYS = ("helix_pitch", "helix_turns", "helix_axis", "helix_origin", "helix_left")


def wanted(params) -> bool:
    return params.get("helix_pitch") is not None


def _axis_line(ctx: HandlerContext, params):
    """(point on the axis, unit direction) from ``helix_axis`` and ``helix_origin``."""
    from .features import _place_axis  # noqa: PLC0415

    FoamApp = _foamcad()
    raw = params.get("helix_axis", "Z")
    origin = FoamApp.Vector()
    text = raw if isinstance(raw, str) else ""
    if text and text.strip().upper() not in ("X", "Y", "Z") and "," not in text:
        # A straight edge ("Obj.EdgeN") or a line object (datum axis, a one-line sketch or wire).
        name, _, sub = text.strip().partition(".")
        obj = _doc(ctx).getObject(name)
        if obj is None:
            raise GeometryError(f"CAD.SWEEP: helix_axis {text!r} is not X, Y, Z, a direction or an edge / line "
                                f"object of this document")
        shape = getattr(obj, "Shape", None)
        if sub:
            try:
                edges = [obj.getSubObject(sub)] if shape is None else [shape.getElement(sub)]
            except Exception:  # noqa: BLE001 - a missing sub-element is the refusal below
                edges = []
        else:
            edges = list(shape.Edges) if shape is not None else []
        lines = [e for e in edges if e is not None and hasattr(e, "Curve") and type(e.Curve).__name__ in
                 ("Line", "LineSegment")]
        if len(lines) != 1:
            raise GeometryError(f"CAD.SWEEP: helix_axis {text!r} must be one straight edge or a line object")
        edge = lines[0]
        a, b = edge.valueAt(edge.FirstParameter), edge.valueAt(edge.LastParameter)
        if (b - a).Length < 1e-9:
            raise GeometryError(f"CAD.SWEEP: helix_axis {text!r} has no length")
        direction = (b - a)
        direction.normalize()
        return a, direction
    direction = _place_axis(raw)
    if params.get("helix_origin") is not None:
        point = params["helix_origin"]
        if not isinstance(point, (list, tuple)) or len(point) != 3:
            raise GeometryError("CAD.SWEEP: helix_origin must be three lengths [x, y, z]")
        origin = FoamApp.Vector(*(to_mm(c) for c in point))
    return origin, direction


def make_path(ctx: HandlerContext, sections):
    """The `Part::Helix` for this sweep (recorded as created), starting at the first profile's centre."""
    FoamApp = _foamcad()
    params = ctx.command.params
    if params.get("path") is not None:
        raise GeometryError("CAD.SWEEP: helix_pitch makes its own path; drop path (or drop helix_pitch)")
    pitch = to_mm(params["helix_pitch"])
    turns = float(params.get("helix_turns", 1))
    if pitch <= 0 or turns <= 0:
        raise GeometryError("CAD.SWEEP: helix_pitch and helix_turns must be greater than zero")
    point, axis = _axis_line(ctx, params)
    shape = sections[0].Shape
    centre = shape.BoundBox.Center
    try:
        import Part  # noqa: PLC0415

        if shape.Wires and shape.Wires[0].isClosed():
            centre = Part.Face(shape.Wires[0]).CenterOfMass
    except Exception:  # noqa: BLE001 - the box centre is the fallback for a non-planar profile
        pass
    along = point + axis * (centre - point).dot(axis)
    radial = centre - along
    if radial.Length < 1e-6:
        raise GeometryError(
            f"CAD.SWEEP: the profile centre lies on the helix axis, so the helix would have no radius; "
            f"sketch the profile away from the axis (or change helix_axis / helix_origin)")
    radius = radial.Length
    radial.normalize()
    obj = _doc(ctx).addObject("Part::Helix", f"{params.get('name', 'Sweep')}Path")
    obj.Radius, obj.Pitch, obj.Height = radius, pitch, pitch * turns
    obj.LocalCoord = 1 if params.get("helix_left") else 0
    # Rotation taking local X to the radial direction and local Z to the axis.
    y = axis.cross(radial)
    matrix = FoamApp.Matrix(radial.x, y.x, axis.x, 0, radial.y, y.y, axis.y, 0, radial.z, y.z, axis.z, 0, 0, 0, 0, 1)
    obj.Placement = FoamApp.Placement(along, FoamApp.Rotation(matrix))
    _recompute(ctx, obj)
    _record(ctx, obj)
    return obj
