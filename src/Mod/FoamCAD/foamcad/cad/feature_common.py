# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared input and output helpers for the B1 solid features (boundary boss, rib, thread, scale, split
line, dome, wrap).

Every one of those operations reads a solid (or a face of one) and a profile, computes a new shape and
publishes it as a parametric ``Part::FeaturePython`` (``replay_feature``, BUG-911). The helpers here
resolve references into shapes with located,
actionable refusals (CR-09/CR-10) and check the result before it is published, so each feature module
holds only its own geometry.
"""

from __future__ import annotations

import math
import re

from ..facade.params import input_error
from .handlers import GeometryError, HandlerContext, _doc, _foamcad, _hide_consumed, _object, _record, _recompute

#: Tolerance (mm) every B1 feature declares for "this point is on that surface" and "these two curves meet".
TOL_MM = 1e-4

_SUBREF = re.compile(r"^(?P<name>[^.]+)\.(?P<kind>Face|Edge|Vertex)(?P<index>[0-9]+)$")


def refuse(op: str, message: str, code: str = None):
    """A caller-error refusal: ``raise refuse(OP, "...")``."""
    error = GeometryError(f"{op}: {message}")
    return input_error(error, code) if code else input_error(error)


def optional(ctx: HandlerContext, key: str):
    value = ctx.command.params.get(key)
    return None if value is None or value == "" else value


def solid_shape(shape):
    """The solid-bearing part of ``shape`` (a Body's tip, a compound), or None."""
    return shape if shape is not None and shape.Solids else None


def base_object(ctx: HandlerContext, op: str, key: str = "base"):
    """The solid operand named by ``key`` (an object with at least one solid)."""
    name = ctx.command.params.get(key)
    if name is None:
        raise refuse(op, f"pass {key}: the solid or Body to work on")
    obj = _object(ctx, str(name))
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull() or not shape.Solids:
        raise refuse(op, f"{obj.Name} has no solid; pass a solid, a Body, or a feature that makes one")
    return obj


def split_ref(op: str, ref):
    """``"Obj.Face3"`` -> (``"Obj"``, ``"Face"``, 3); a plain ``"Obj"`` -> (``"Obj"``, None, None)."""
    text = str(ref)
    match = _SUBREF.match(text)
    if match is None:
        if "." in text:
            raise refuse(op, f"{text!r} is not a reference: use Object.FaceN, Object.EdgeN or a plain object name")
        return text, None, None
    return match["name"], match["kind"], int(match["index"])


def face_of(ctx: HandlerContext, op: str, ref, what: str = "face"):
    """(object, 1-based index, face) for an ``Object.FaceN`` reference."""
    name, kind, index = split_ref(op, ref)
    if kind != "Face":
        raise refuse(op, f"{what} must be a face reference such as Part.Face3; got {ref!r}")
    obj = _object(ctx, name)
    faces = obj.Shape.Faces
    if not 1 <= index <= len(faces):
        raise refuse(op, f"{name}.Face{index} does not exist; {name} has {len(faces)} faces", "MISSING_REFERENCE")
    return obj, index, faces[index - 1]


def profile_edges(ctx: HandlerContext, op: str, ref, what: str = "profile"):
    """(object, edges) of a sketch, wire or ``Object.EdgeN`` reference, in the document's global frame."""
    name, kind, index = split_ref(op, ref)
    obj = _object(ctx, name)
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull() or not shape.Edges:
        raise refuse(op, f"{what} {name} has no edges; pass a sketch or curve with geometry")
    if kind == "Edge":
        if not 1 <= index <= len(shape.Edges):
            raise refuse(op, f"{name}.Edge{index} does not exist; {name} has {len(shape.Edges)} edges",
                         "MISSING_REFERENCE")
        return obj, [shape.Edges[index - 1]]
    if kind is not None:
        raise refuse(op, f"{what} must be a sketch, curve or edge; got {ref!r}")
    # A sketch holds construction geometry as well; it is not part of the profile.
    edges = list(shape.Edges)
    return obj, edges


def sorted_wires(op: str, edges, what: str = "profile"):
    """Connected wires of ``edges`` (each a ``Part.Wire``); refuses edges that do not join up."""
    import Part  # noqa: PLC0415

    try:
        groups = Part.sortEdges(list(edges))
    except Exception as exc:  # noqa: BLE001 - the kernel's own text is the located detail
        raise refuse(op, f"the {what} edges could not be joined into a wire ({exc})") from exc
    wires = [Part.Wire(group) for group in groups]
    if not wires:
        raise refuse(op, f"the {what} has no usable edges")
    return wires


def frame_of(obj):
    """The object's placement (the sketch plane for a sketch), or the identity."""
    FoamApp = _foamcad()
    placement = getattr(obj, "Placement", None)
    return placement if placement is not None else FoamApp.Placement()


def is_sketch(obj) -> bool:
    """A sketch, or the stand-in of a sketch of another part (`bound_inputs.SketchHere`): its placement is its plane."""
    return (getattr(obj, "TypeId", "").startswith("Sketcher::")
            or hasattr(obj, "BoundInput") and obj.isDerivedFrom("Part::Part2DObject"))


def plane_normal(obj, wires=None):
    """The unit normal of the profile's plane: the sketch's local Z, else the wire's own plane."""
    FoamApp = _foamcad()
    if is_sketch(obj):
        return frame_of(obj).Rotation.multVec(FoamApp.Vector(0, 0, 1))
    for wire in wires or ():
        try:
            face = wire.copy()
            import Part  # noqa: PLC0415

            plane = Part.Face(Part.Wire(face.Edges)) if wire.isClosed() else None
            if plane is not None:
                return plane.normalAt(0, 0)
        except Exception:  # noqa: BLE001 - an open wire has no face; the next strategy decides
            pass
    # An open planar wire: the normal of the plane through three non-collinear points.
    points = []
    for wire in wires or ():
        points += [v.Point for v in wire.Vertexes]
        # BUG-2743: a Part.Wire has no valueAt (only its edges do); sample the whole chain instead.
        points += list(wire.discretize(Number=9))
    for a in points:
        for b in points:
            for c in points:
                n = (b - a).cross(c - a)
                if n.Length > 1e-6 * max(1.0, (b - a).Length * (c - a).Length):
                    n.normalize()
                    return n
    raise refuse("CAD", "the profile is a straight line in space; it has no plane. Sketch it on a plane, or "
                        "pass a sketch")


def diagonal_mm(shape) -> float:
    box = shape.BoundBox
    return max(float(box.DiagonalLength), 1.0)


def publish(ctx: HandlerContext, op: str, shape, label: str, consumed=(), *, properties=None, name=None):
    """Wrap ``shape`` in a parametric ``Part::FeaturePython`` (BUG-911), record it and hide what it consumed.

    The feature re-runs ``op`` with the same parameters when an input or a parameter property changes
    (``replay_feature``); during that replay this returns the feature being rebuilt with its shape replaced."""
    from .replay_feature import ReplayFeature, active  # noqa: PLC0415

    rebuilding = active()
    if rebuilding is not None:
        rebuilding.Shape = shape
        for prop, (_kind, value) in (properties or {}).items():
            if prop in rebuilding.PropertiesList:
                setattr(rebuilding, prop, value)
        return rebuilding
    obj = _doc(ctx).addObject("Part::FeaturePython", name or ctx.command.params.get("name") or label)
    ReplayFeature.setup(obj, op, ctx.command.params, shape, consumed)
    if getattr(obj, "ViewObject", None) is not None:  # double-click re-opens its parameters (BUG-1073)
        from .surface_utils import VIEW_PROVIDERS  # noqa: PLC0415

        provider = VIEW_PROVIDERS.get("CAD.SOLID_FEATURE")
        if provider is not None:
            try:
                provider(obj.ViewObject)
            except Exception:  # noqa: BLE001 - a view provider is cosmetic; the feature stands
                pass
    for name, (kind, value) in (properties or {}).items():
        try:
            obj.addProperty(kind, name, "FoamCAD", "")
            setattr(obj, name, value)
        except Exception:  # noqa: BLE001 - an annotation property is a courtesy, never a failure
            pass
    _recompute(ctx, obj)
    _record(ctx, obj)
    _hide_consumed(ctx, *consumed)
    return obj


def check_solid(op: str, shape, what: str = "result", *, single: bool = True, validate: bool = True):
    """Refuse an invalid or empty solid result with a located message. ``validate`` False skips the BRepCheck pass
    (BUG-3756: a caller whose result is valid by construction, or one that defers it to the commit)."""
    if shape is None or shape.isNull() or not shape.Solids:
        raise refuse(op, f"no solid was produced for the {what}")
    if validate and not shape.isValid():
        raise GeometryError(f"{op}: the {what} is not a valid solid (the kernel rejected the boolean); "
                            f"change the size slightly or simplify the profile")
    if single and len(shape.Solids) != 1:
        raise GeometryError(f"{op}: the {what} came out as {len(shape.Solids)} separate solids; the feature "
                            f"does not join the part (check that it touches it)")
    if shape.Volume <= 0.0:
        raise GeometryError(f"{op}: the {what} has no volume")
    return shape


def fuse_refined(base_shape, tool_shape):
    result = base_shape.fuse(tool_shape)
    try:
        return result.removeSplitter()
    except Exception:  # noqa: BLE001 - refining is a courtesy; the unrefined fuse stands
        return result


def cut_refined(base_shape, tool_shape):
    result = base_shape.cut(tool_shape)
    try:
        return result.removeSplitter()
    except Exception:  # noqa: BLE001
        return result


def solid_only(shape):
    """A single Solid (or the compound of solids) of ``shape``, dropping stray shells and edges."""
    import Part  # noqa: PLC0415

    solids = shape.Solids
    if len(solids) == 1:
        return solids[0]
    return Part.makeCompound(solids)


def deg(value: float) -> float:
    return math.radians(value)
