# SPDX-License-Identifier: LGPL-2.1-or-later
"""Remaining Model-workspace features (Master Plan FC3, 6.4, 6.5, 6.6).

Completes the V1 `cad_modelling` set: pocket, sweep, loft, hole, shell,
patterns, mirror, surface fill/sew, and assembly placement.

Split from `handlers` purely for size; the rules are identical. These are
Facade handlers, so a GUI button and a FoamStudy job run the same code (3.5),
and they receive only the draft revision, the region table, and the document --
never the journal, graph, or head.

Patterns and mirror are live (IA-A-05). On a PartDesign Body or one of its
features they build PartDesign LinearPattern / PolarPattern / Mirrored; on any
other solid a fused Draft ortho / polar array and Part::Mirroring. Draft
imports under FoamCADCmd in this build; only where it fails
to import do patterns fall back to a shape-based copy, with a warning that
count and spacing are then not live parameters.
"""

from __future__ import annotations

import contextvars
import math

from ..facade.envelope import EntityRef, OperationArtifact, Quantity
from ..facade.params import input_error
from .handlers import (
    GeometryError,
    HandlerContext,
    _doc,
    _foamcad,
    _hide_consumed,
    _object,
    _check_recomputed,
    _record,
    _recompute,
    crossing_step,
    invalid_names,
    RIGID,
    _require,
)
from .bim_ops import MAX_STEPS
from .inside import contains
from .pattern_ext import MAX_INSTANCES
from .units import to_deg, to_mm, to_scalar

_AXES = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}


def _axis_vector(name: str):
    key = str(name).upper()
    if key not in _AXES:
        raise GeometryError(f"unknown axis {name!r}; supported: X, Y, Z")
    return _foamcad().Vector(*_AXES[key])


def _as_feature(ctx: HandlerContext, shape, label: str):
    """Wrap a computed shape in a document feature.

    Used where no parametric feature type exists for the operation. The result
    is a real, valid, undoable object; it simply has no live parameters.
    """
    obj = _doc(ctx).addObject("Part::Feature", ctx.command.params.get("name", label))
    obj.Shape = shape
    _recompute(ctx, obj)
    _record(ctx, obj)
    return obj


# ------------------------------------------------------------------- pocket


def pocket(ctx: HandlerContext) -> None:
    """CAD.POCKET (6.4): cut an extruded profile out of a solid.

    Modelled as extrude-then-cut, which keeps both halves parametric: the
    extrusion's length remains editable and the cut follows it.

    End conditions (`end_condition=`, `up_to_face=`, `depth2=`), `body=`, or a
    base or profile already in a Body build a PartDesign Pocket instead
    (ADR-IA-001); see `partdesign`.
    """
    from . import partdesign  # noqa: PLC0415

    doc = _doc(ctx)
    base = _object(ctx, str(_require(ctx, "base")))
    profile = _object(ctx, str(_require(ctx, "profile")))
    if (partdesign.wanted(ctx, profile=profile, base=base) or partdesign.stand_alone_drops(ctx, "pocket")
            or partdesign.body_by_default(ctx, profile)):  # BUG-3023: no body= is a Body, as in the GUI
        partdesign.build(ctx, type_id="PartDesign::Pocket", label="Pocket", kind="pocket",
                         size_key="depth", profile=profile, base=base)
        return
    depth_mm = to_mm(_require(ctx, "depth"))

    tool = doc.addObject("Part::Extrusion", "PocketTool")
    tool.Base = profile
    tool.DirMode = "Normal"
    tool.LengthFwd = depth_mm
    tool.Solid = True
    tool.Reversed = bool(ctx.command.params.get("reversed", True))
    _recompute(ctx, tool)

    if not tool.Shape.Solids:
        raise GeometryError(
            "CAD.POCKET: the profile did not extrude into a solid; it must be a "
            "closed wire"
        )

    obj = doc.addObject("Part::Cut", ctx.command.params.get("name", "Pocket"))
    obj.Base = base
    obj.Tool = tool
    _recompute(ctx, obj)

    if not obj.Shape.Solids:
        raise GeometryError(
            "CAD.POCKET: the result has no solids; the pocket may consume the "
            "whole body"
        )
    if abs(obj.Shape.Volume - base.Shape.Volume) <= max(1e-9, abs(base.Shape.Volume) * 1e-9):
        # TI-F-011: a profile beside the body cuts nothing; say so rather
        # than commit a Pocket that changed no material.
        raise GeometryError(
            f"CAD.POCKET: the profile does not overlap {base.Label}; the pocket "
            "removes no material. Place the profile on the body or flip its direction"
        )
    _record(ctx, obj)
    ctx.modified.append(EntityRef("object", base.Name))


# --------------------------------------------------------------------- hole


def _planar_face(base, face_name) -> bool:
    """Whether ``face_name`` of ``base`` is planar; True when it cannot tell (the PartDesign route then decides)."""
    try:
        face = base.Shape.getElement(str(face_name))
        return type(face.Surface).__name__ == "Plane"
    except Exception:  # noqa: BLE001 - cannot tell
        return True


def curved_part_hole(params, planar) -> bool:
    """BUG-3672: whether a CAD.HOLE is drilled as the Part hole because its face is curved. A PartDesign Hole
    sketches on the face (FlatFace), which a curved face cannot carry, so the default route drills a curved face
    along its normal instead. The Hole panel's default-on "In PartDesign Body" box sends body=True, which means
    that same default, not a demand for a PartDesign Hole; a standard size or screw cut still asks for one.
    `planar()` tells whether the face is planar (called last, only when the rest allows the Part hole)."""
    from . import partdesign  # noqa: PLC0415

    return (params.get("body") in (None, True)
            and partdesign.hole_body_by_default({**params, "body": None})
            and not any(params.get(key) for key in ("size", "standard", "modelled_thread", "cut_type"))
            and not planar())


def _hole_spec(ctx: HandlerContext):
    from .hole import HoleSpec, default_end_condition, pipe_thread_info  # noqa: PLC0415

    params = ctx.command.params
    end = default_end_condition(params)

    def mm(key, default=0.0):
        value = params.get(key)
        return default if value is None else to_mm(value)

    def deg(key, default):
        value = params.get(key)
        return default if value is None else to_deg(value)

    hole_type = str(params.get("hole_type", "simple") or "simple").lower()
    series = []
    for stage in params.get("series") or ():
        if not isinstance(stage, dict) or stage.get("diameter") is None:
            raise GeometryError("CAD.HOLE: each series stage is {diameter, depth}; depth is optional on the last")
        series.append((to_mm(stage["diameter"]), None if stage.get("depth") is None else to_mm(stage["depth"])))
    diameter = params.get("diameter")
    if diameter is not None:
        diameter = to_mm(diameter)
    elif series:
        diameter = series[0][0]
    elif hole_type == "pipe_tap" and pipe_thread_info(params.get("thread")):
        diameter = pipe_thread_info(params.get("thread"))[2]  # the tap drill of the thread
    else:
        diameter = to_mm(_require(ctx, "diameter"))
    spec = HoleSpec(
        diameter=diameter,
        hole_type=hole_type,
        end_condition=end,
        depth=mm("depth"),
        tip_angle=deg("tip_angle", 0.0),
        cbore_diameter=mm("cbore_diameter"),
        cbore_depth=mm("cbore_depth"),
        csink_diameter=mm("csink_diameter"),
        csink_angle=deg("csink_angle", 90.0),
        thread=params.get("thread", ""),
        slot_length=mm("slot_length"),
        slot_angle=deg("slot_angle", 0.0),
        end_offset=mm("end_offset"),
        series=series,
        start_offset=mm("start_offset"),  # P29-172
    )
    error = spec.validate()
    if error:
        raise GeometryError(f"CAD.HOLE: {error}")
    if spec.hole_type == "pipe_tap" and spec.end_condition == "blind" and spec.depth <= 0:
        raise GeometryError("CAD.HOLE: a pipe tap needs a positive depth (the thread length plus the drill run-out)")
    return spec


def _hole_limit(ctx: HandlerContext, spec):
    """The (object, "FaceN"/"VertexN") an up_to_surface / up_to_vertex / offset hole ends at, else None."""
    ref = ctx.command.params.get("up_to")
    if spec.end_condition not in ("up_to_surface", "up_to_vertex", "offset"):
        if ref is not None:
            raise GeometryError(f"CAD.HOLE: up_to applies to the up_to_surface, up_to_vertex and offset end "
                                f"conditions, not {spec.end_condition}")
        return None
    if ref is None:
        raise GeometryError(f"CAD.HOLE: the {spec.end_condition} end needs up_to=, the 'Object.FaceN' "
                            f"{'or Object.VertexN ' if spec.end_condition == 'up_to_vertex' else ''}to end at")
    name, _, sub = str(ref).partition(".")
    obj = _object(ctx, name)
    want = "Vertex" if spec.end_condition == "up_to_vertex" else "Face"
    if not sub.startswith(want):
        raise GeometryError(f"CAD.HOLE: the {spec.end_condition} end needs a {want.lower()} "
                            f"('Object.{want}N'), got {ref!r}")
    try:
        obj.Shape.getElement(sub)
    except Exception as exc:
        raise GeometryError(f"CAD.HOLE: {ref} does not exist") from exc
    return obj, sub


def _hole_face_tool(ctx: HandlerContext, base, face_name: str, spec, frame=None):
    """A HoleTool placed on ``face_name``; it follows later base edits. ``frame``: the Placement that takes the given
    positions into the frame of ``base``'s Shape, when they are in another one."""
    from .hole import OFF_FACE_MM, HoleToolFeature, build_tool, face_frame, limit_depth_of  # noqa: PLC0415

    FoamApp = _foamcad()
    try:
        face = base.Shape.getElement(str(face_name))
    except Exception as exc:
        raise GeometryError(f"CAD.HOLE: {base.Name} has no face {face_name!r}") from exc
    if face.ShapeType != "Face":
        raise GeometryError(f"CAD.HOLE: {face_name!r} is not a face")
    params = ctx.command.params
    picks = list(params.get("positions") or ())
    if not picks and params.get("position") is not None:
        picks = [params["position"]]
    points = [FoamApp.Vector(*(to_mm(c) for c in p)) for p in picks] or [None]
    if frame is not None:
        points = [p if p is None else frame.multVec(p) for p in points]
    edges = _hole_edges(ctx)
    if edges:  # BUG-4218: the centre is measured from two edges, on this face's plane
        from .hole import centre_from_edges  # noqa: PLC0415
        try:
            points = [FoamApp.Vector(*centre_from_edges(face, [e for _ref, e, _d in edges],
                                                        [d for _ref, _e, d in edges]))]
        except ValueError as exc:
            raise GeometryError(f"CAD.HOLE: {exc}") from exc
        u, v = face.Surface.parameter(points[0])
        if not face.isInside(face.valueAt(u, v), 1e-6, True):
            raise GeometryError("CAD.HOLE: the distances from the edges put the hole centre off the face; check "
                                "the distances and which edges were picked")
    limit = _hole_limit(ctx, spec)
    frames = []
    try:
        for picked in points:
            frames.append(face_frame(face, picked, OFF_FACE_MM))  # BUG-4216
        if limit is not None:
            spec.limit_depth = limit_depth_of(limit[0].Shape.getElement(limit[1]), *frames[0])
        for point, direction in frames:
            build_tool(base.Shape, point, direction, spec)
    except ValueError as exc:
        raise GeometryError(f"CAD.HOLE: {exc}") from exc
    inverse = base.Placement.inverse()
    tool = _doc(ctx).addObject("Part::FeaturePython", "HoleTool")
    HoleToolFeature.setup(tool, base, face_name, inverse.multVec(frames[0][0]),
                          inverse.Rotation.multVec(frames[0][1]), spec,
                          extra_points=[inverse.multVec(p) for p, _d in frames[1:]], limit=limit,
                          edges=[(ref, distance) for ref, _e, distance in edges])
    return tool


def _hole_edges(ctx: HandlerContext):
    """BUG-4218: CAD.HOLE ``from_edges`` as [((object, "EdgeN"), edge, distance mm)] x 2, or [] when not given."""
    rows = ctx.command.params.get("from_edges")
    if not rows:
        return []
    params = ctx.command.params
    if params.get("position") is not None or params.get("positions"):
        raise GeometryError("CAD.HOLE: give the centre as from_edges or as position(s), not both")
    if len(rows) != 2:
        raise GeometryError(f"CAD.HOLE: from_edges takes two edges (one per direction), got {len(rows)}")
    edges = []
    for row in rows:
        name, _, sub = str(row["edge"]).partition(".")
        if not sub.startswith("Edge"):
            raise GeometryError(f"CAD.HOLE: from_edges needs edges ('Object.EdgeN'), got {row['edge']!r}")
        owner = _object(ctx, name)
        try:
            edge = owner.Shape.getElement(sub)
        except Exception as exc:
            raise GeometryError(f"CAD.HOLE: {row['edge']} does not exist") from exc
        edges.append(((owner, sub), edge, to_mm(row["distance"])))
    return edges


def _hole_axis_tool(ctx: HandlerContext, base, spec):
    """The original axis/position placement, kept for scripted callers."""
    FoamApp = _foamcad()
    through = spec.end_condition == "through_all"
    if (spec.hole_type != "simple" or spec.end_condition not in ("through_all", "blind") or spec.series
            or ctx.command.params.get("positions")):
        raise GeometryError(
            f"CAD.HOLE: a {spec.hole_type} / {spec.end_condition} hole (or a multi-point / stepped one) needs a face; "
            "select the face to drill"
        )
    depth_mm = base.Shape.BoundBox.DiagonalLength * 2.0 if through else spec.depth
    tool = _doc(ctx).addObject("Part::Cylinder", "HoleTool")
    tool.Radius = spec.diameter / 2.0
    tool.Height = depth_mm

    axis = str(ctx.command.params.get("axis", "Z")).upper()
    position = ctx.command.params.get("position")
    if position is None:  # BUG-264 NEW-11: None is "absent", not a TypeError
        # BUG-1902: a hole at the world origin is rarely meant; ask where instead of committing there.
        raise GeometryError(
            f"CAD.HOLE: no face and no position were given for {base.Name}, so there is nowhere to drill. "
            "Pass face=<'Face3'> (the hole is centred on it unless position= is given) or "
            "position=[x, y, z] with axis=; nothing was changed."
        )
    origin = FoamApp.Vector(*(to_mm(p) for p in position))
    rotations = {
        "Z": FoamApp.Rotation(0, 0, 0, 1),
        "X": FoamApp.Rotation(FoamApp.Vector(0, 1, 0), 90),
        "Y": FoamApp.Rotation(FoamApp.Vector(1, 0, 0), -90),
    }
    if axis not in rotations:
        raise GeometryError(f"unknown hole axis {axis!r}; supported: X, Y, Z")
    if through:
        # Overshoot the bounding box and start outside it: a tool that merely
        # touches the far face can leave a sliver face.
        origin = origin - _axis_vector(axis).multiply(depth_mm / 2.0)
    tool.Placement = FoamApp.Placement(origin, rotations[axis])
    return tool


def hole(ctx: HandlerContext) -> None:
    """CAD.HOLE (6.4): simple, counterbore, countersink or tapped hole.

    With ``face`` the hole is drilled into that face at ``position`` (or the
    face centre) along the reversed face normal, with end condition
    through_all, blind (``depth``, optional ``tip_angle``) or up_to_next.
    ``position`` / ``positions`` are in the frame of ``base``'s Shape (the
    containers above ``base``; the world for a top-level base), on the Part
    and the PartDesign path alike (BUG-2490).
    Without ``face`` the legacy ``axis``/``position``/``through`` placement is
    used.  Tapped holes cut the tap-drill ``diameter`` and record ``thread``.

    A standard ``size`` (``"M8"``), ``standard``, ``cut_type``,
    ``modelled_thread`` or ``body=`` builds a PartDesign Hole in a Body
    instead (IA-A-14); see ``partdesign.hole``. It needs ``face``. With
    ``body`` left out, a hole a PartDesign Hole can build goes into a Body too
    (BUG-3023, ``partdesign.hole_body_by_default``); ``body=False`` keeps the
    Part hole.
    """
    from . import partdesign  # noqa: PLC0415

    doc = _doc(ctx)
    base = _object(ctx, str(_require(ctx, "base")))
    face_name = ctx.command.params.get("face")
    params = ctx.command.params
    if params.get("from_edges") and (not face_name or partdesign.hole_wanted(params)):
        # BUG-4218: the position from edges belongs to the Part hole; a Body's Hole places its centre in its sketch
        raise GeometryError("CAD.HOLE: from_edges needs face= and drills the Part hole (leave body, size, standard, "
                            "cut_type and modelled_thread out); a Body's Hole feature is positioned in its own "
                            "sketch")
    curved = curved_part_hole(params, lambda: _planar_face(base, face_name))
    if curved and params.get("body") is True:
        ctx.warnings.append(f"CAD.HOLE: {face_name} is curved and a Body's Hole feature needs a flat face, so the "
                            f"hole is drilled as a separate cut along the face normal, outside the Body's features")
    if partdesign.hole_wanted(params) and not curved:
        if not face_name:
            raise GeometryError("CAD.HOLE: a standard hole needs face=; select the face to drill")
        partdesign.hole(ctx, base, face_name)
        return
    spec = _hole_spec(ctx)
    frame = None
    body = partdesign._body_of(base)
    if face_name and body is not None and body is not base and body.Tip is base:
        # BUG-3830: the Part hole of a Body's last feature drills the Body, or the Body stays beside the drilled copy
        frame = partdesign.container_frame(body).inverse().multiply(partdesign.container_frame(base))
        base = body
    if face_name:
        tool = _hole_face_tool(ctx, base, face_name, spec, frame)
    else:
        tool = _hole_axis_tool(ctx, base, spec)
    _recompute(ctx, tool)
    try:
        tool.Visibility = False
    except Exception:
        pass

    obj = doc.addObject("Part::Cut", ctx.command.params.get("name", "Hole"))
    obj.Base = base
    obj.Tool = tool
    for prop, value in (("HoleType", spec.hole_type), ("Thread", spec.thread)):
        obj.addProperty("App::PropertyString", prop, "Hole")
        setattr(obj, prop, value)
    if spec.thread:
        # Cosmetic thread: the tap drill is cut; the thread is recorded, not modelled.
        from .hole import pipe_thread_info, thread_info  # noqa: PLC0415

        info = thread_info(spec.thread) or (pipe_thread_info(spec.thread) or (None,))[:2] or None
        if info is not None and info[0] is None:
            info = None
        if info is not None:
            for prop, value in zip(("ThreadDiameter", "ThreadPitch"), info):
                obj.addProperty("App::PropertyLength", prop, "Hole")
                setattr(obj, prop, value)
            if spec.diameter >= info[0]:
                ctx.warnings.append(
                    f"CAD.HOLE: diameter {spec.diameter:g} mm is not a tap drill for "
                    f"{spec.thread} (nominal {info[0]:g} mm); pass the tap-drill diameter"
                )
        ctx.warnings.append(f"CAD.HOLE: the {spec.thread} thread is cosmetic; no helix is modelled")
    _recompute(ctx, obj)
    if spec.thread:
        from .thread_feature import record_hole_thread  # noqa: PLC0415

        if not record_hole_thread(ctx, obj, spec.thread, spec.diameter):
            ctx.warnings.append(f"CAD.HOLE: no round hole face of diameter {spec.diameter:g} mm was found to "
                                f"carry the cosmetic {spec.thread} thread for drawings")

    if not obj.Shape.Solids:
        raise GeometryError(
            "CAD.HOLE: the result has no solids; the hole may be larger than the body"
        )
    try:  # BUG-4291: the tool inside the body; a large filleted body's volume is off by more than a small hole
        removed = base.Shape.common(tool.Shape).Volume
    except Exception:  # noqa: BLE001 - an unmeasurable tool: compare the volumes
        removed = base.Shape.Volume - obj.Shape.Volume
    if removed <= max(1e-7, abs(base.Shape.Volume) * 1e-9):
        raise GeometryError(
            "CAD.HOLE: the hole does not intersect the body; nothing was removed"
        )
    partdesign.refuse_hole_split(base.Label, len(base.Shape.Solids), len(obj.Shape.Solids))
    _record(ctx, obj)
    ctx.modified.append(EntityRef("object", base.Name))


# -------------------------------------------------------------------- sweep


# Part::Sweep's Transition enumeration: how the profile turns at path corners.
SWEEP_TRANSITIONS = ("Transformed", "Right corner", "Round corner")


def sweep(ctx: HandlerContext) -> None:
    """CAD.SWEEP (6.4): sweep a profile along a path.

    SM-23: several ``sections``, a sub-edge path (``path_edges``), the fixed /
    binormal / auxiliary ``mode`` and ``scale``/``twist`` laws. Part::Sweep keeps
    the corrected/Frenet sweeps; the rest go through sweep_laws.SweepFeature,
    as does a solid of a non-planar profile (SM-62), which it caps.
    """
    from . import sweep_ext, sweep_laws, sweep_span  # noqa: PLC0415 - SM-23 kernel, lazy like loft_conditions

    params = ctx.command.params
    if ("profile" in params) == ("sections" in params):
        raise input_error(GeometryError(
            "CAD.SWEEP: give profile (one) or sections (a list), not both"))
    if "profile" in params:
        sections = [_object(ctx, str(params["profile"]))]
    else:
        names = params["sections"]
        if not isinstance(names, (list, tuple)) or not names:
            raise GeometryError("CAD.SWEEP: sections must be a non-empty list of object names")
        sections = [_object(ctx, str(n)) for n in names]
    from . import sweep_helix  # noqa: PLC0415 - FT-13 helix sweep

    helical = sweep_helix.wanted(params)
    path = sweep_helix.make_path(ctx, sections) if helical else _object(ctx, str(_require(ctx, "path")))
    subs = sweep_laws.path_edges(ctx, path, params.get("path_edges"))
    opts = sweep_laws.options(params)
    if helical and "mode" not in params and not params.get("frenet"):
        opts["mode"] = "frenet"  # a helix keeps its profile on the screw only in the Frenet frame
    solid = bool(params.get("solid", True))
    # Part::Sweep's own default (Right corner); Transformed collapses on sharp corners.
    transition = str(params.get("transition", SWEEP_TRANSITIONS[1]))
    if transition not in SWEEP_TRANSITIONS:
        raise GeometryError(
            f"CAD.SWEEP: transition must be one of {SWEEP_TRANSITIONS}; "
            f"got {transition!r}"
        )
    if opts["mode"] == "auxiliary" and str(opts["auxiliary"]) == path.Name:
        raise GeometryError("CAD.SWEEP: the auxiliary spine must be a different object from the path")
    if params.get("profile_orientation", "as_drawn") == "as_drawn":  # turned sections: sweep_ext, once they stand
        path, subs = sweep_span.between(ctx, sections, path, subs)
    _refuse_fold(sections, path, subs, opts)

    if sweep_ext.wanted(params):
        sweep_ext.run(ctx, sections, path, subs, opts, solid, transition)
        return
    _build_sweep(ctx, params.get("name", "Sweep"), sections, path, subs, opts, solid, transition)


def _vsub(p, q):
    return (p[0] - q[0], p[1] - q[1], p[2] - q[2])


def _vdot(p, q):
    return p[0] * q[0] + p[1] * q[1] + p[2] * q[2]


def _vcross(p, q):
    return (p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0])


def _vunit(p):
    n = math.sqrt(_vdot(p, p))
    return (p[0] / n, p[1] / n, p[2] / n) if n > 1e-12 else None


def sweep_fold(samples, sections, fixed=False, scale_at=None, twisted=False):
    """BUG-2522: where a sweep folds through itself, as (fraction along the path, radius, reach), or None.

    `samples`: the path in order, (fraction, point, unit tangent, centre of curvature or None where it is straight).
    `sections`: the profile points of each section. A section is carried along the path from the sample nearest
    its centroid, in a frame transported without twist (or unrotated when `fixed`); at each bend, its reach is how
    far it extends from the path towards the centre of curvature, times `scale_at(fraction)`, or its whole radius
    when the profile is `twisted`. The skin folds where that reach is not less than the radius of curvature."""
    if len(samples) < 2 or not any(sections):
        return None
    frames, u = [], None
    for _, _, tangent, _ in samples:  # a frame transported along the path without twist
        if u is not None:
            u = _vunit(_vsub(u, tuple(_vdot(u, tangent) * c for c in tangent)))
        if u is None:
            seed = (1.0, 0.0, 0.0) if abs(tangent[0]) < 0.9 else (0.0, 1.0, 0.0)
            u = _vunit(_vcross(tangent, seed))
        frames.append((u, _vcross(tangent, u)))
    local = []  # each profile point in its own section's frame: (u, v) coordinates
    for points in sections:
        if not points:
            continue
        centroid = tuple(sum(c) / len(points) for c in zip(*points))
        k = min(range(len(samples)), key=lambda i: _vdot(_vsub(samples[i][1], centroid),
                                                         _vsub(samples[i][1], centroid)))
        origin, tangent = samples[k][1], samples[k][2]
        u0, v0 = frames[k]
        for point in points:
            d = _vsub(point, origin)
            d = _vsub(d, tuple(_vdot(d, tangent) * c for c in tangent))
            local.append(d if fixed else (_vdot(d, u0), _vdot(d, v0)))
    radius_all = max(math.sqrt(_vdot(d, d)) if fixed else math.hypot(*d) for d in local)
    worst = None
    for (fraction, point, _, centre), (u, v) in zip(samples, frames):
        if centre is None:
            continue
        towards = _vsub(centre, point)
        radius = math.sqrt(_vdot(towards, towards))
        if radius <= 0.0:
            continue
        inward = tuple(c / radius for c in towards)
        if twisted:
            reach = radius_all
        elif fixed:
            reach = max(_vdot(d, inward) for d in local)
        else:
            reach = max(a * _vdot(u, inward) + b * _vdot(v, inward) for a, b in local)
        reach *= scale_at(fraction) if scale_at is not None else 1.0
        if reach >= radius and (worst is None or reach - radius > worst[2] - worst[1]):
            worst = (fraction, radius, reach)
    return worst


def _refuse_fold(sections, path, subs, opts):
    """Refuse a sweep that `_fold_text` finds wrong."""
    text = _fold_text(sections, path, subs, opts)
    if text:
        raise input_error(GeometryError(f"CAD.SWEEP: {text}"))


def sweep_fault(obj) -> str:
    """Why the sweep feature `obj` folds through itself with the profile and path it has now, or "" (PLAN-038 F-3-11).

    Between several sections the profile changes, so it folds for certain only where each of them does."""
    from . import loft_precheck, sweep_laws  # noqa: PLC0415

    path, subs = obj.Spine
    if obj.TypeId in loft_precheck.PIPE_TYPES:
        sections = [target if sub is None else loft_precheck._SubSection(target, sub)
                    for target, sub in loft_precheck._links(obj)]
        opts = {"mode": obj.Mode.lower()}
    elif obj.TypeId == "Part::Sweep":
        sections = obj.Sections
        opts = {"mode": "frenet" if obj.Frenet else "corrected"}
    else:
        sections = obj.Sections
        opts = {"mode": obj.Mode, "scale": sweep_laws._scale_input(obj), "twist": list(zip(obj.TwistS, obj.Twist)) or None}
    texts = [_fold_text([section], path, list(subs or ()), opts) for section in sections]
    return texts[0] if texts and all(texts) else ""


def _fold_text(sections, path, subs, opts) -> str:
    """Why the profile reaches past the path's centre of curvature, or "" (BUG-2522): the skin folds
    through itself, OCCT builds it with a vast tolerance, and a later Boolean on it fails (BUG-2503)."""
    from . import sweep_laws  # noqa: PLC0415

    try:
        wire = sweep_laws.spine_wire(path.Shape, subs)
        edges = wire.OrderedEdges
    except Exception:  # noqa: BLE001 - the path is checked, with its own message, when the sweep is built
        return ""
    lengths = [edge.Length for edge in edges]
    total = sum(lengths) or 1.0
    samples, done = [], 0.0
    for edge, length in zip(edges, lengths):
        first, last = edge.ParameterRange
        count = max(8, min(400, int(400 * length / total)))
        for i in range(count + 1):
            t = first + (last - first) * i / count
            if edge.Orientation == "Reversed":
                t = first + last - t
            try:
                tangent = edge.tangentAt(t)
            except Exception:  # noqa: BLE001 - a degenerate point: skip it
                continue
            if edge.Orientation == "Reversed":
                tangent = -tangent
            try:
                centre = edge.centerOfCurvatureAt(t)
                centre = (centre.x, centre.y, centre.z)
            except Exception:  # noqa: BLE001 - straight here: no centre of curvature
                centre = None
            point = edge.valueAt(t)
            tangent = _vunit((tangent.x, tangent.y, tangent.z))
            if tangent is not None:
                samples.append((min(1.0, (done + length * i / count) / total), (point.x, point.y, point.z),
                                tangent, centre))
        done += length
    profiles = []
    for section in sections:
        shape = getattr(section, "Shape", None)
        if shape is None or shape.isNull():
            continue
        points = [(v.X, v.Y, v.Z) for v in shape.Vertexes]
        for edge in shape.Edges:
            points += [(p.x, p.y, p.z) for p in edge.discretize(Number=48)]
        profiles.append(points)
    scale = opts.get("scale")
    scale_at = None
    if scale and not sweep_laws.is_identity(scale, "scale"):
        tables = sweep_laws.axis_tables(scale) if len(scale[0]) == 3 else (scale,)
        scale_at = lambda s: max(abs(sweep_laws.evaluate(table, s)) for table in tables)  # noqa: E731
    worst = sweep_fold(samples, profiles, fixed=opts.get("mode") == "fixed", scale_at=scale_at,
                       twisted=not sweep_laws.is_identity(opts.get("twist"), "twist"))
    if worst is None:
        return ""
    fraction, radius, reach = worst
    return (f"the profile reaches {reach:.4g} mm towards the path's centre of curvature where the "
            f"path bends with radius {radius:.4g} mm ({100 * fraction:.0f}% along it), so the swept skin would "
            f"fold through itself (BUG-2522). Use a path whose radius of curvature stays above the profile's "
            f"reach, or a smaller profile.")


def sweep_advice(normal, tangents, corners, transition) -> str:
    """BUG-3804: why a sweep most likely failed, from the profile's unit `normal` (None when not planar), the path's
    unit end `tangents` and its sharp `corners` (degrees)."""
    if normal is not None and tangents:
        tilt = min(math.degrees(math.acos(min(1.0, abs(_vdot(normal, t))))) for t in tangents)
        if tilt > 1.0:
            return (f"The profile is {tilt:.3g} deg off square to the path where the path starts: sketch it on a plane "
                    f"square to the path there.")
    if corners:
        return (f"The path has {len(corners)} sharp corner(s) (the sharpest turns {max(corners):.3g} deg) and the "
                f"corner transition is {transition}: try another corner transition, or fillet the corners in the "
                f"path sketch.")
    return ("Sweeps fail on self-intersecting paths and on profiles too large for the path's curvature; try a simpler "
            "path or a smaller profile.")


def _sweep_advice(sections, path, subs, transition) -> str:
    """`sweep_advice` of the sweep's own profile and path."""
    from . import sweep_laws  # noqa: PLC0415

    normal, ends, corners = None, [], []
    try:
        shape = sections[0].Shape
        plane = shape.findPlane()
        normal = _vunit(tuple(plane.Axis)) if plane is not None else None
        runs = []
        for edge in sweep_laws.spine_wire(path.Shape, subs).OrderedEdges:
            tangents = [_vunit(tuple(edge.tangentAt(t))) for t in edge.ParameterRange]
            if edge.Orientation == "Reversed":
                tangents = [tuple(-c for c in t) for t in reversed(tangents)]
            runs.append(tangents)
        ends = [runs[0][0], runs[-1][1]]
        turns = [math.degrees(math.acos(max(-1.0, min(1.0, _vdot(a[1], b[0]))))) for a, b in zip(runs, runs[1:])]
        corners = [turn for turn in turns if turn > 1.0]
    except Exception:  # noqa: BLE001 - only the advice is lost; the sweep's own message stands
        pass
    return sweep_advice(normal, ends, corners, transition)


def _build_sweep(ctx, name, sections, path, subs, opts, solid, transition, hide=True):
    """The sweep object itself: Part::Sweep, or a SweepFeature when a mode, law or non-planar
    profile needs it. `hide` hides the consumed sections and path (a helper sweep keeps them)."""
    from . import sweep_laws  # noqa: PLC0415

    if sweep_laws.needs_feature(opts, sections, solid):
        sweep_laws.precheck(sections, path, subs, opts)
        try:
            obj = sweep_laws.sweep_feature(ctx, sections, path, subs, opts, solid, transition, name=name)
        except GeometryError as exc:
            raise GeometryError(f"{exc} {_sweep_advice(sections, path, subs, transition)}") from exc
        if solid and not obj.Shape.Solids:
            raise GeometryError(
                "CAD.SWEEP: no solid was produced; the profile must be a closed wire "
                "when solid=True"
            )
        if hide:
            _hide_consumed(ctx, *sections, path)
        return obj

    obj = _doc(ctx).addObject("Part::Sweep", name)
    obj.Sections = sections
    obj.Spine = (path, subs)
    obj.Solid = solid
    obj.Frenet = opts["mode"] == "frenet"
    obj.Transition = transition

    try:
        _recompute(ctx, obj)
    except GeometryError as exc:
        # Artifact 1 declares the limitation and the fallback for this row.
        raise GeometryError(f"{exc} {_sweep_advice(sections, path, subs, transition)}") from exc

    if obj.Solid and not obj.Shape.Solids:
        raise GeometryError(
            "CAD.SWEEP: no solid was produced; the profile must be a closed wire "
            "when solid=True"
        )
    from .handlers import wild_control_net  # noqa: PLC0415

    if any(wild_control_net(face) for face in obj.Shape.Faces):
        # BUG-2330: Part::Sweep along an interpolated spline can give a surface whose control net spans ~6x
        # the part, a wrong volume, and a tessellation that never returns.
        binormal = _steady_binormal(sweep_laws.spine_wire(path.Shape, subs)) if opts["mode"] == "corrected" else None
        if binormal is None:
            ctx.warnings.append(
                "CAD.SWEEP: the swept surface's control net spreads far beyond the part (BUG-2330); its volume "
                "may be off and inspection or STEP export slow. Mode 'binormal' or 'fixed' builds a clean surface.")
        else:
            was = obj.Shape.Volume
            _doc(ctx).removeObject(obj.Name)
            obj = _build_sweep(ctx, name, sections, path, subs, dict(opts, mode="binormal", binormal=binormal),
                               solid, transition, hide)
            ctx.warnings.append(
                f"CAD.SWEEP: the corrected sweep's surface had a control net far wider than the part (BUG-2330; "
                f"volume {was:.6g} mm3); it was rebuilt in mode 'binormal' about the path's plane normal "
                f"{tuple(round(c, 6) for c in binormal)}, which turns the profile as the corrected frame does on "
                f"a planar path (volume {obj.Shape.Volume:.6g} mm3).")
            return obj
    _record(ctx, obj)
    if hide:
        _hide_consumed(ctx, *sections, path)
    return obj


def _steady_binormal(wire):
    """BUG-2330: the fixed binormal under which a binormal sweep along `wire` turns the profile as the corrected
    (rotation-minimising) frame does: the normal of a planar path, any normal of a straight one; else None."""
    tolerance = 1e-4 * wire.Length
    plane = wire.findPlane(tolerance)
    if plane is not None:
        return tuple(plane.Axis)
    start = wire.Vertexes[0].Point
    axis = wire.Vertexes[-1].Point - start
    if axis.Length <= tolerance:
        return None
    axis.normalize()
    if any((p - start).cross(axis).Length > tolerance for p in wire.discretize(64)):
        return None
    normal = axis.cross(type(axis)(1, 0, 0) if abs(axis.x) < 0.9 else type(axis)(0, 1, 0))
    return tuple(normal.normalize())


# --------------------------------------------------------------------- loft

#: Part::Loft MaxDegree bounds: {2, Geom_BSplineSurface::MaxDegree()} (25).
LOFT_MIN_DEGREE, LOFT_MAX_DEGREE = 2, 25


def loft(ctx: HandlerContext) -> None:
    """CAD.LOFT (6.4): blend between ordered sections.

    Section order is the user's, never inferred. Artifact 1 records "section
    ordering ambiguity" as this row's known limitation, and guessing an order
    would silently produce a different solid than the one intended.
    """
    doc = _doc(ctx)
    from . import loft_ext  # noqa: PLC0415 - B2: centerline / thin / cut / seams / interior

    if ctx.command.params.get("guide_tangents") is not None and ctx.command.params.get("guides") is None:
        raise GeometryError("CAD.LOFT: guide_tangents applies to a guided loft (guides) only")  # BUG-1050
    if ctx.command.params.get("check_compatibility") is not None:
        loft_ext.refuse_compatibility(ctx.command.params)  # BUG-2334
    if loft_ext.wanted(ctx.command.params):
        loft_ext.run(ctx)
        return
    if ctx.command.params.get("guides") is not None and ctx.command.params.get("target") is None:
        from .loft_conditions import guided_loft  # noqa: PLC0415 - SM-22

        guided_loft(ctx)
        return
    target = None
    if ctx.command.params.get("target") is not None:
        target = _relofted_target(ctx)
        names = [s.Name for s in target.Sections]
    else:
        names = _require(ctx, "sections")
    if not isinstance(names, (list, tuple)) or len(names) < 2:
        raise input_error(GeometryError(
            f"CAD.LOFT requires at least two sections in order; got {names!r}"
        ))

    sections = [_object(ctx, str(n)) for n in names]
    from . import loft_precheck  # noqa: PLC0415 - PLAN-022 R1: refuse degenerate sections before OCC

    loft_precheck.guard(sections, bool(ctx.command.params.get("closed", False)))
    if target is None:
        from .loft_conditions import conditioned_loft, conditions_of  # noqa: PLC0415 - SM-22

        specs = conditions_of(ctx.command.params)
        if specs is not None:
            conditioned_loft(ctx, sections, specs)
            _hide_consumed(ctx, *sections)
            return
        for key in ("samples", "tolerance"):
            if ctx.command.params.get(key) is not None:
                raise GeometryError(f"CAD.LOFT: {key} applies to guides or start/end conditions only")
    normalized = _normalized_sections(ctx, doc, sections) if "normalize" in ctx.command.params else None

    if target is not None:
        # SM-02/SM-06: re-loft in place, so everything built on the loft keeps its link.
        target.Sections = normalized
        for section in normalized:  # their deviations are reported even when a batch defers the loft
            section.recompute()
        loft_ext.recompute_unfolded(ctx, target, _recompute)  # BUG-2728
        _record(ctx, target, created=False)
        _record_normalized(ctx, normalized)
        return

    obj = doc.addObject("Part::Loft", ctx.command.params.get("name", "Loft"))
    obj.Closed = bool(ctx.command.params.get("closed", False))
    obj.Sections = loft_ext.part_loft_sections(ctx, obj, normalized or sections)  # BUG-2334
    obj.Solid = bool(ctx.command.params.get("solid", True))
    obj.Ruled = bool(ctx.command.params.get("ruled", False))
    if "max_degree" in ctx.command.params:
        # ISSUE-31: a smooth loft through many-edged sections can need a
        # higher B-spline degree than Part::Loft's default of 5.
        degree = ctx.command.params["max_degree"]
        if isinstance(degree, bool) or not isinstance(degree, int) or not (
                LOFT_MIN_DEGREE <= degree <= LOFT_MAX_DEGREE):
            raise GeometryError(
                f"CAD.LOFT: max_degree must be an integer from {LOFT_MIN_DEGREE} to "
                f"{LOFT_MAX_DEGREE}; got {degree!r}"
            )
        obj.MaxDegree = degree

    loft_ext.recompute_unfolded(ctx, obj, _recompute)  # BUG-2728
    if obj.Solid and not obj.Shape.Solids:
        raise GeometryError(
            "CAD.LOFT: no solid was produced; every section must be a closed wire "
            "when solid=True"
        )
    _record(ctx, obj)
    _hide_consumed(ctx, *sections)
    if normalized:
        _record_normalized(ctx, normalized)


def _relofted_target(ctx: HandlerContext):
    """CAD.LOFT ``target``: an existing loft whose own sections are normalized in place."""
    target = _object(ctx, str(ctx.command.params["target"]))
    if target.TypeId != "Part::Loft":
        raise GeometryError(f"CAD.LOFT target must be a loft; {target.Name} is a {target.TypeId}")
    stray = sorted(k for k in ("sections", "solid", "ruled", "closed", "max_degree", "name",
                               "guides", "start", "end", "samples", "tolerance")
                   if ctx.command.params.get(k) is not None)
    if stray:
        raise GeometryError(f"CAD.LOFT target re-lofts {target.Name} over its own sections with its "
                            f"own settings; {', '.join(stray)} do not apply")
    if "normalize" not in ctx.command.params:
        raise GeometryError("CAD.LOFT target needs normalize: re-lofting in place only normalizes "
                            "the loft's sections")
    from .loft_sections import NormalizedSectionFeature  # noqa: PLC0415

    if any(isinstance(getattr(s, "Proxy", None), NormalizedSectionFeature) for s in target.Sections):
        raise GeometryError(f"{target.Name} is already lofted over normalized sections; edit their "
                            f"Poles or Tolerance instead")
    return target


def _record_normalized(ctx: HandlerContext, normalized) -> None:
    for section in normalized:
        _record(ctx, section)
        section.Visibility = False
    ctx.artifacts.append(OperationArtifact(kind="loft_normalization", payload={
        "tolerance_mm": float(normalized[0].Tolerance.Value),
        "poles": int(normalized[0].Poles),
        "mode": "exact" if normalized[0].Poles == 0 else "refit",
        "sections": [{"source": n.Source.Name, "normalized": n.Name,
                      "edges_in": len(n.Source.Shape.Edges),
                      "max_deviation_mm": round(float(n.MaxDeviation.Value), 6),
                      "reversed": bool(n.Reversed)} for n in normalized]}))


def _normalized_sections(ctx: HandlerContext, doc, sections) -> list:
    """SM-06: one NormalizedSection per source section, sharing direction, seam and poles.

    ``normalize`` is ``{"tolerance": <length>}`` with an optional ``poles``
    (0 keeps single B-spline edges exact). Without ``poles``, the smallest
    count in POLE_STEPS that keeps every section within the tolerance is used.
    """
    from . import loft_sections as ls  # noqa: PLC0415

    spec = ctx.command.params["normalize"]
    if not isinstance(spec, dict) or "tolerance" not in spec:
        raise GeometryError("CAD.LOFT: normalize must be {\"tolerance\": <length>} with an "
                            "optional \"poles\"; the tolerance bounds how far a refit section "
                            f"may move; got {spec!r}")
    tolerance_mm = to_mm(spec["tolerance"])
    if not tolerance_mm > 0.0:
        raise GeometryError(f"CAD.LOFT: normalize tolerance must be positive; got {tolerance_mm}")
    shapes = [s.Shape for s in sections]
    try:
        closed, axes, reference = ls.plan(shapes)
    except ValueError as exc:
        raise GeometryError(f"CAD.LOFT: cannot normalize: {exc}") from exc
    ref = tuple(reference)
    if "poles" in spec:
        poles = spec["poles"]
        if isinstance(poles, bool) or not isinstance(poles, int) or not (poles == 0 or poles >= 4):
            raise GeometryError(f"CAD.LOFT: normalize poles must be 0 (exact) or an integer >= 4; "
                                f"got {poles!r}")
    elif all(ls._single_bspline(s) is not None for s in shapes):
        poles = 0
    else:
        poles, worst = None, {}
        for count in ls.POLE_STEPS:
            worst = {s.Name: ls.normalize(shape, count, tuple(a), ref)[1]
                     for s, shape, a in zip(sections, shapes, axes)}
            if max(worst.values()) <= tolerance_mm:
                poles = count
                break
        if poles is None:
            listed = ", ".join(f"{k}: {v:.4g} mm" for k, v in worst.items())
            raise GeometryError(
                f"CAD.LOFT: no pole count up to {ls.POLE_STEPS[-1]} keeps every section within "
                f"{tolerance_mm:.4g} mm ({listed}); raise the tolerance or simplify the sections")
    out = []
    for section, axis in zip(sections, axes):
        obj = doc.addObject("Part::FeaturePython", f"{section.Name}_Normalized")
        ls.NormalizedSectionFeature.setup(obj, section, poles, tolerance_mm, axis, reference)
        if getattr(obj, "ViewObject", None) is not None:
            obj.ViewObject.Proxy = 0
        out.append(obj)
    return out


# -------------------------------------------------------------------- shell


def shell(ctx: HandlerContext) -> None:
    """CAD.SHELL (6.4): hollow a solid, optionally opening faces."""
    doc = _doc(ctx)
    base = _object(ctx, str(_require(ctx, "base")))
    thickness_mm = to_mm(_require(ctx, "thickness"))
    refuse_crossing(base, "CAD.SHELL")

    if ctx.command.params.get("face_thickness"):
        _per_face_shell(ctx, doc, base, thickness_mm)
        return

    faces = ctx.command.params.get("faces", ())
    if not faces:
        # BUG-090: no open face means a closed hollow skin. Part::Thickness
        # needs faces to remove, so cut an offset copy out of the solid instead.
        _closed_shell(ctx, doc, base, thickness_mm)
        return

    for index in faces:
        if not 1 <= int(index) <= len(base.Shape.Faces):
            raise GeometryError(
                f"CAD.SHELL: face {index} does not exist; {base.Name} has "
                f"{len(base.Shape.Faces)} faces (1-based)"
            )

    obj = doc.addObject("Part::Thickness", ctx.command.params.get("name", "Shell"))
    obj.Faces = (base, [f"Face{int(i)}" for i in faces])
    obj.Value = -abs(thickness_mm) if ctx.command.params.get("inward", True) else abs(thickness_mm)

    from .closed_shell import TIMED_OUT  # noqa: PLC0415
    from .occt_threads import KERNEL_DEADLINE_S, kernel_deadline, stopped_by_deadline  # noqa: PLC0415

    try:
        with kernel_deadline():  # BUG-4343: bounded, as every rung after it
            _recompute(ctx, obj)
        _check_thickness(base, obj, thickness_mm)
    except GeometryError as exc:
        doc.removeObject(obj.Name)
        inward = ctx.command.params.get("inward", True)
        tried = _open_shell(ctx, doc, base, faces, thickness_mm, inward)
        if tried is None:
            return
        # BUG-3664 / BUG-3906: plain words; the kernel's texts go to the diagnostics, and "try a smaller
        # thickness" only when a thinner wall really builds.
        why = ("did not finish within its time budget" if stopped_by_deadline(exc) else
               "gave a degenerate shape" if "did not come out right" in str(exc) else "could not offset its faces")
        # BUG-4343: a fallback the deadline stopped says so; the thinner probe would run as long, so it is not run
        fallback = (f"The closed-shell fallback's offset of the whole body did not finish in {KERNEL_DEADLINE_S:g} s "
                    f"either, so it was stopped. Shell the body before its freeform faces were added, or simplify "
                    f"them." if any(str(t).find(TIMED_OUT) >= 0 for t in tried) else
                    f"The closed-shell fallback failed too. {thinner_hint(base.Shape, faces, thickness_mm, inward)}")
        raise GeometryError(
            f"CAD.SHELL: {base.Label} could not be hollowed at {abs(thickness_mm):g} mm: the thickness "
            f"method {why}. {fallback}",
            diagnostics=[{"kind": "shell_failed", "object": base.Name, "thickness_mm": abs(thickness_mm),
                          "tried": [str(exc), *tried]}],
        ) from exc
    _record(ctx, obj)
    # The shell replaces the solid it hollows; leaving the base shown hides
    # the new cavity behind the original faces.
    try:
        base.Visibility = False
    except Exception:
        pass
    ctx.modified.append(EntityRef("object", base.Name))


def stopped_at_budget(exc) -> bool:
    """BUG-4392: whether a CAD.SHELL refusal had a method stopped by the kernel deadline (the thickness method's own
    error, or a closed-shell rung's `TIMED_OUT`), read from the diagnostics `shell` attaches."""
    from .closed_shell import TIMED_OUT  # noqa: PLC0415
    from .occt_threads import stopped_by_deadline  # noqa: PLC0415

    tried = [str(t) for d in getattr(exc, "diagnostics", None) or () if isinstance(d, dict)
             and d.get("kind") == "shell_failed" for t in d.get("tried") or ()]
    return any(stopped_by_deadline(t) or TIMED_OUT in t for t in tried)


def refuse_crossing(base, op: str) -> None:
    """BUG-3666 / BUG-3983 (R116, D22): a body whose stored verdict says its faces cross is refused at once, naming
    the step; no offset method works on faces that cross (BUG-3906), and trying them took over a minute on the M8
    walk. Only stored verdicts are read (Check Self-Intersection, earlier edits): no boolean pass here."""
    where = crossing_step(base)
    if where is not None:
        raise GeometryError(
            f"{op}: {base.Label} cannot be hollowed: its faces cross each other (it fails the self-intersection "
            f"check), so no wall can be offset from them at any thickness. {where}",
            diagnostics=[{"kind": "shell_failed", "object": base.Name, "self_intersecting": True, "tried": []}])


def _feature_kind(ctx: HandlerContext, spec: dict, faces) -> None:
    """BUG-872: `feature` = boss | pocket states whether the patterned faces are material or empty space."""
    kind = ctx.command.params.get("feature")
    if kind is None or str(kind).lower() == "auto":
        return
    kind = str(kind).lower()
    if kind not in ("boss", "pocket"):
        raise GeometryError(f"{ctx.command.command_id}: feature must be auto, boss or pocket; got {kind!r}")
    if not faces:
        raise GeometryError(f"{ctx.command.command_id}: feature applies to a pattern of faces; pass faces")
    spec["feature"] = kind


def _per_face_shell(ctx: HandlerContext, doc, base, thickness_mm: float) -> None:
    """CAD.SHELL with `face_thickness` = [{face, thickness}, ...] (FT-9): see shell_ext."""
    from .shell_ext import PerFaceShellError, PerFaceShellFeature, build, build_outward  # noqa: PLC0415

    inward = bool(ctx.command.params.get("inward", True))
    overrides = {}
    for entry in ctx.command.params["face_thickness"]:
        if not isinstance(entry, dict) or entry.get("face") is None or entry.get("thickness") is None:
            raise GeometryError("CAD.SHELL: each face_thickness entry is {face, thickness}")
        overrides[int(entry["face"])] = to_mm(entry["thickness"])
    opened = [int(i) for i in ctx.command.params.get("faces") or ()]
    try:
        (build if inward else build_outward)(base.Shape, set(opened), abs(thickness_mm), overrides)
    except PerFaceShellError as exc:
        raise GeometryError(f"CAD.SHELL: {exc}") from exc
    obj = doc.addObject("Part::FeaturePython", ctx.command.params.get("name", "Shell"))
    PerFaceShellFeature.setup(obj, base, opened, abs(thickness_mm), overrides, inward)
    _recompute(ctx, obj)
    _record(ctx, obj)
    try:
        base.Visibility = False
    except Exception:  # noqa: BLE001
        pass
    ctx.modified.append(EntityRef("object", base.Name))


def thinner_hint(shape, faces, thickness_mm: float, inward=True) -> str:
    """BUG-3664: the next step after a failed shell. "Try a smaller thickness" only when OCCT offsets this
    body at a tenth of the wall; otherwise the faces, not the thickness, are the cause."""
    from .occt_threads import KERNEL_DEADLINE_S, kernel_deadline, stopped_by_deadline  # noqa: PLC0415

    thin = abs(thickness_mm) / 10.0
    value = -thin if inward else thin
    try:
        shape = shape.copy()  # BUG-298: a probe; the body's own shape is never offset in place
        with kernel_deadline():  # BUG-4343
            if faces:
                made = shape.makeThickness([shape.Faces[int(i) - 1] for i in faces], value, 1e-3, False, False, 0, 0)
            else:
                made = shape.makeOffsetShape(value, 1e-3, join=0, fill=False)
        works = made.isValid() and not made.isNull() and bool(made.Solids or made.Shells)
    except Exception as exc:  # noqa: BLE001 - the kernel refused the thinner wall too
        if stopped_by_deadline(exc):
            return (f"A {thin:g} mm wall did not finish within {KERNEL_DEADLINE_S:g} s either, so the kernel cannot "
                    f"offset this body's faces in reasonable time: shell the body before its freeform faces were "
                    f"added, or simplify them.")
        works = False
    if works:
        most = _thickest_wall(shape, faces, abs(thickness_mm), inward) if inward and not made.isNull() else None
        if most:
            return f"The thickest wall that fits is about {most:g} mm."
        return f"A {thin:g} mm wall builds, so try a smaller thickness."
    return (f"A {thin:g} mm wall fails too, so the thickness is not the cause: the kernel cannot offset some of "
            f"this body's faces (thin freeform faces or tight blends). Shell the body before those faces were "
            f"added, or simplify them.")


def _thickest_wall(shape, faces, thickness_mm: float, inward=True) -> float | None:
    """The thickest inward wall below `thickness_mm` that builds, rounded down; None when it takes over 2 s to find."""
    import time  # noqa: PLC0415

    from .closed_shell import too_near  # noqa: PLC0415

    picked = {int(i) - 1 for i in faces or ()}
    opened = [shape.Faces[i] for i in picked]
    walls = [face for i, face in enumerate(shape.Faces) if i not in picked]
    box, low, high, end = None, 0.0, thickness_mm, time.perf_counter() + 2.0
    while high - low > 0.02 * high:
        middle = 0.5 * (low + high)
        try:
            if opened:
                made = shape.makeThickness(opened, -middle, 1e-3, False, False, 0, 0)
            else:
                made = shape.makeOffsetShape(-middle, 1e-3, join=0, fill=False)
            if box is None:
                box = shape.optimalBoundingBox()
                box.enlarge(1e-6)
            # BUG-5222: the Shell's own checks (`_check_thickness`): for walls far too thick the kernel hands back a
            # valid solid smaller than the body but almost as large, or one that stands out of it
            fits = (made.isValid() and bool(made.Solids) and 0.0 < made.Volume < shape.Volume * 0.999
                    and box.isInside(made.optimalBoundingBox())
                    and too_near(walls, made.Faces, middle, opened) is None)
        except Exception:  # noqa: BLE001 - this wall does not fit
            fits = False
        low, high = (middle, high) if fits else (low, middle)
        if time.perf_counter() > end:
            return None
    return float(f"{low:.2g}") if float(f"{low:.2g}") <= low else float(f"{low * 0.98:.2g}")


def _check_thickness(base, obj, thickness_mm: float) -> None:
    """BUG-152: Part::Thickness can 'succeed' with a degenerate shape (a wall
    as thick as the airliner fuselage gave a valid solid of the base's own
    volume spanning a 1e100 box). A shell lies within the base's box grown by
    the thickness and holds less than the base plus that growth. The boxes are
    the tight ones: BoundBox bounds B-spline poles, and an offset surface's
    poles stand further out than the base's (BUG-165, the quadcopter shell).
    BUG-5116: Part::Thickness makes this check itself at every rebuild.
    F-2-15: an inward wall thicker than the body has room for came back as a tube."""
    from .closed_shell import too_near  # noqa: PLC0415

    box, grown = base.Shape.optimalBoundingBox(), obj.Shape.optimalBoundingBox()
    box.enlarge(abs(thickness_mm) * 1.01 + 1e-6)
    if not obj.Shape.Solids or not box.isInside(grown) or (
            obj.Value < 0 and obj.Shape.Volume >= base.Shape.Volume * 0.999):
        raise GeometryError("The wall did not come out right on the body as it is now. Undo the change, or delete "
                            "this shell and shell the body again.")  # word for word as Part::Thickness says it
    if obj.Value < 0:
        opened = {str(name) for name in obj.Faces[1]}
        walls, rims = [], []
        for index, face in enumerate(base.Shape.Faces, 1):
            (rims if f"Face{index}" in opened else walls).append(face)
        if too_near(walls, obj.Shape.Faces, thickness_mm, rims) is not None:
            raise GeometryError(f"{base.Label} has no room for a {abs(thickness_mm):g} mm wall, so nothing was changed. "
                                f"Use a smaller thickness.")


def _void_warning(ctx: HandlerContext, base, shell) -> None:
    """BUG-151: a body with internal voids (more shells than solids, as the
    Porsche body has) can get a wall around each void, a separate solid
    (outward; inward the operand-tree core fills a void the fuse made)."""
    voids = len(base.Shape.Shells) - len(base.Shape.Solids)
    extra = len(shell.Shape.Solids) - len(base.Shape.Solids)
    if voids > 0 and extra > 0:
        ctx.warnings.append(
            f"CAD.SHELL: {base.Name} has {voids} internal void(s); the shell walls them as "
            f"{extra} separate solid(s) besides its own wall.")


def _open_shell(ctx: HandlerContext, doc, base, faces, thickness_mm: float, inward: bool):
    """ISSUE-31 / SM-60: an open shell when Part::Thickness fails.

    OCCT's thick-solid gives up on lofts through multi-edge (arc-chain)
    sections ("BRep_Tool:: no parameter on edge", the airliner fuselage) and
    on fused lofts minus arches (the Porsche body) while the closed shell
    still succeeds, whole or per boolean operand. So: the closed shell
    (closed_shell.build) minus a ShellOpening, the wall behind each opened
    face. Both keep the thickness, so CAD.FEATURE.SET edits the open shell
    like a closed one. Outward, the offset's rounded lip beyond the opened
    face's rim stays (at most one thickness proud of it). Returns None on
    success, else what failed.
    """
    from .closed_shell import ShellFailed, ShellOpening, build, lost_walls, wall_point  # noqa: PLC0415

    name = ctx.command.params.get("name", "Shell")
    try:
        closed, method, approximate, tried = build(
            doc, base, thickness_mm, inward, f"{name}_Closed", lambda o: _recompute(ctx, o))
    except ShellFailed as exc:
        return list(exc.args[0])
    core = closed.Tool if inward else closed.Base
    opening = doc.addObject("Part::FeaturePython", f"{name}_Opening")
    ShellOpening.setup(opening, base, core, faces, thickness_mm, inward, closed)
    obj = doc.addObject("Part::Cut", name)
    obj.Refine = False  # refining this cut fails on the fuselage, as in closed_shell
    obj.Base, obj.Tool = closed, opening
    obj.addProperty("App::PropertyLength", "ShellThickness", "Shell",
                    "Wall thickness of this open shell; editable (CAD.FEATURE.SET)")
    obj.ShellThickness = abs(thickness_mm)
    obj.addProperty("App::PropertyLinkListHidden", "ShellOffsets", "Shell",
                    "The offset features ShellThickness drives")
    obj.ShellOffsets = list(closed.ShellOffsets)
    obj.addProperty("App::PropertyLinkHidden", "ShellOpening", "Shell",
                    "The opened faces' wall that ShellThickness drives")
    obj.ShellOpening = opening
    try:
        _recompute(ctx, obj)
    except GeometryError as exc:
        return tried + [f"opening faces {list(faces)} of the closed shell: {exc}"]
    still = [int(i) for i in faces
             if contains(obj.Shape, wall_point(base.Shape.Faces[int(i) - 1], thickness_mm, inward), 1e-6, True)]
    if not obj.Shape.Solids or still:
        raise GeometryError(
            f"CAD.SHELL: opening faces {list(faces)} of the {'inward' if inward else 'outward'} shell of "
            f"{base.Name} left " + (f"wall behind faces {still}" if still else "no solid"))
    lost = lost_walls(closed.Shape, obj.Shape, base.Shape, [int(i) for i in faces], thickness_mm, inward)
    if lost:  # BUG-233: the cut may take only the wall behind the opened faces
        raise GeometryError(
            f"CAD.SHELL: opening faces {list(faces)} of the {'inward' if inward else 'outward'} shell of "
            f"{base.Name} also removed the wall behind faces {lost}")
    closed.Visibility = opening.Visibility = base.Visibility = False
    ctx.warnings.append(
        f"CAD.SHELL: Part::Thickness failed on {base.Name}, so the shell is its closed "
        f"{'inward' if inward else 'outward'} offset ({method}) minus the opened faces' wall, "
        f"cut along the inner wall's normals"
        + ("" if inward else ", with the offset's rounded lip left at the opening's rim")
        + "; ShellThickness stays editable."
        + (f" {base.Name}'s operands were offset one by one; the wall is {thickness_mm:g} mm or "
           f"thicker where operands meet." if approximate else ""))
    _void_warning(ctx, base, obj)
    ctx.artifacts.append(OperationArtifact(kind="open_shell_fallback", payload={
        "object": obj.Name, "closed": closed.Name, "opening": opening.Name, "method": method,
        "failed": tried, "inward": bool(inward), "opened_faces": [int(i) for i in faces],
        "thickness_mm": thickness_mm, "offsets": [o.Name for o in obj.ShellOffsets]}))
    _record(ctx, obj)
    ctx.modified.append(EntityRef("object", base.Name))
    return None


def _closed_shell(ctx: HandlerContext, doc, base, thickness_mm: float) -> None:
    """Hollow `base` with no face removed: base minus its inward offset (or the
    outward offset minus base), leaving a closed wall of `thickness_mm`."""
    if not base.Shape.Solids:
        raise GeometryError(f"CAD.SHELL: {base.Name} has no solid to hollow")
    inward = ctx.command.params.get("inward", True)
    name = ctx.command.params.get("name", "Shell")
    # ISSUE-35: Join=Intersection, then Arc, then a tree of operand offsets.
    from .closed_shell import ShellFailed, build, wall_probes  # noqa: PLC0415

    try:
        obj, method, approximate, tried = build(
            doc, base, thickness_mm, inward, name, lambda o: _recompute(ctx, o))
    except ShellFailed as exc:
        raise GeometryError(
            f"CAD.SHELL: no closed shell of {base.Label} at {abs(thickness_mm):g} mm: the geometry kernel "
            f"could not offset the body by any method tried. {thinner_hint(base.Shape, (), thickness_mm, inward)}",
            diagnostics=[{"kind": "shell_failed", "object": base.Name, "thickness_mm": abs(thickness_mm),
                          "tried": list(exc.args[0])}],
        ) from exc
    core = obj.Tool if inward else obj.Base
    expected = abs(core.Shape.Volume - base.Shape.Volume)
    probed = None
    if obj.Shape.Solids and abs(obj.Shape.Volume - expected) > 0.01 * expected:
        probed = wall_probes(obj.Shape, base.Shape, thickness_mm, inward)
    if not obj.Shape.Solids or (probed is not None and probed[0] * 10 > probed[1]):
        raise GeometryError(
            f"CAD.SHELL: the closed shell of {base.Name} came out with volume "
            f"{obj.Shape.Volume:.6g} mm^3, expected {expected:.6g}; the offset "
            "surface crosses itself somewhere, try a smaller thickness."
        )
    if tried:
        ctx.warnings.append(f"CAD.SHELL: {'; '.join(tried)}; used {method}.")
    if probed is not None:
        ctx.warnings.append(
            f"CAD.SHELL: the skin's Shape.Volume ({obj.Shape.Volume:.6g} mm^3) disagrees with its "
            f"offset's ({expected:.6g}), which happens on freeform bodies (BUG-133); it was accepted "
            f"on {probed[1] - probed[0]} of {probed[1]} wall point probes, so do not trust its volume.")
    if approximate:
        ctx.warnings.append(
            f"CAD.SHELL: {base.Name} would not offset as one body, so each of its boolean "
            f"operands was offset and recombined; the wall is {thickness_mm:g} mm or "
            f"thicker where operands meet.")
    _void_warning(ctx, base, obj)
    ctx.artifacts.append(OperationArtifact(kind="closed_shell", payload={
        "object": obj.Name, "method": method, "thickness_mm": thickness_mm,
        "inward": bool(inward), "failed": tried,
        "offsets": [o.Name for o in obj.ShellOffsets],
        "volume_mm3": round(float(obj.Shape.Volume), 6)}))
    base.Visibility = False
    _record(ctx, obj)
    ctx.modified.append(EntityRef("object", base.Name))


# ------------------------------------------------------------------- mirror


def _body_member(ctx: HandlerContext, base):
    """(body, original) when `base` is a Body or one of its features, else None.

    A Body means "the whole body" (TransformMode 'Whole shape'); a feature is
    patterned on its own ('Features'), as PartDesign's own dialogs do.
    """
    from . import partdesign  # noqa: PLC0415

    body = partdesign._body_of(base)
    if body is None or (base is not body and base.getParentGeoFeatureGroup() is not body):
        return None
    return body, None if base is body else base


def _origin_ref(body, role: str):
    for feature in body.Origin.OriginFeatures:
        if getattr(feature, "Role", feature.Label) == role:
            return feature, [""]
    raise GeometryError(f"{body.Name} has no {role} origin feature")


#: CAD.MIRROR's origin planes and their normals (the spec's enum reads this table).
MIRROR_PLANES = {"XY": (0, 0, 1), "XZ": (0, 1, 0), "YZ": (1, 0, 0)}
#: CAD.MIRROR scope: auto = the picked feature in a Body, else the whole solid; features = that one feature
#: (Body only); bodies = the whole solid (a Body mirrors its whole shape).
MIRROR_SCOPES = ("auto", "features", "bodies")


def _plane_ref(ctx: HandlerContext, plane, body=None):
    """XY/XZ/YZ, a datum plane object, or "Obj.FaceN" as a LinkSub value.

    Returns None for XY/XZ/YZ outside a Body (Part::Mirroring's Normal does it).
    """
    from . import partdesign  # noqa: PLC0415

    key = str(plane).upper()
    if key in MIRROR_PLANES:
        return _origin_ref(body, key + "_Plane") if body is not None else None
    name, _, sub = str(plane).partition(".")
    if sub:
        link = partdesign._link_sub(ctx, plane, "plane", "Face")
        return partdesign.into_body(ctx, body, link) if body is not None else link
    datum = _object(ctx, name)
    if body is not None and hasattr(datum, "Shape"):
        datum = partdesign.into_body(ctx, body, (datum, []))[0]  # its stand-in where the Body has other coordinates
    if datum.TypeId in ("App::Plane", "PartDesign::Plane", "Part::DatumPlane"):
        return datum, [""]
    faces = getattr(getattr(datum, "Shape", None), "Faces", ())
    if len(faces) == 1 and faces[0].Surface.TypeId == "Part::GeomPlane":
        # CAD.DATUM.CREATE's plane is a one-face Part::Plane.
        return datum, ["Face1"]
    raise GeometryError(
        f"{ctx.command.command_id}: plane must be XY, XZ, YZ, a datum plane or "
        f"'Object.FaceN'; {datum.Name} is a {datum.TypeId}"
    )


#: The properties a pattern copies into the MultiTransform sub-transformation that stands in for it (BUG-1800).
_PATTERN_PROPS = ("Direction", "Axis", "MirrorPlane", "Reversed", "Mode", "Length", "Offset", "Angle", "Occurrences")


#: The pattern whose copies were picked, while a pattern of faces is being extended into a MultiTransform (BUG-1800).
_EXTENDS = contextvars.ContextVar("foamcad_pattern_extends", default=None)


def _extend_pattern(ctx: HandlerContext, body, extends: str, type_id: str, label: str):
    """BUG-1800: the pattern of a pattern. Returns (the new sub-transformation, body volume before).

    ``extends`` names the pattern whose copies were picked.  A MultiTransform gets one more transformation;
    a LinearPattern / PolarPattern / Mirrored is stood in for by ONE MultiTransform on the same originals whose
    first transformation repeats the earlier pattern and whose second is the new one, so the result is the grid
    (the earlier pattern stays in the tree; the MultiTransform is a superset of it).
    """
    doc = _doc(ctx)
    earlier = _object(ctx, extends)
    before = body.Shape.Volume if body.Shape.Solids else 0.0
    sub = doc.addObject(type_id, ctx.command.params.get("name", label))
    body.addObject(sub)  # no originals and "Whole shape": PartDesign treats it as a MultiTransform child
    if earlier.TypeId == "PartDesign::MultiTransform":
        mt = earlier
        subs = list(mt.Transformations) + [sub]
    else:
        clone = doc.addObject(earlier.TypeId, earlier.Name + "Step")
        body.addObject(clone)
        for prop in _PATTERN_PROPS:
            if prop in earlier.PropertiesList and prop in clone.PropertiesList:
                setattr(clone, prop, getattr(earlier, prop))
        mt = doc.addObject("PartDesign::MultiTransform", ctx.command.params.get("name", "MultiTransform"))
        body.addObject(mt)
        body.Tip = mt
        mt.Originals = list(earlier.Originals)
        subs = [clone, sub]
    mt.Transformations = subs
    return sub, before


def _multi_parent(obj):
    """The MultiTransform that owns ``obj`` as a sub-transformation, else None."""
    for owner in getattr(obj, "InList", ()):
        if owner.TypeId == "PartDesign::MultiTransform" and obj in list(owner.Transformations):
            return owner
    return None


_PATTERN_TYPES = ("PartDesign::LinearPattern", "PartDesign::PolarPattern")


def whole_body_note(body_label: str) -> str:
    """BUG-4198: the status line of a pattern of a whole PartDesign Body (TransformMode 'Whole shape')."""
    return (f"the pattern copies the whole body {body_label}, every feature in it; to pattern one feature only "
            f"(a hole or a pad), pick that feature in the tree or its faces")


def _transform_feature(ctx: HandlerContext, body, original, type_id: str, label: str):
    """Create a PartDesign transform feature on `original` (or the whole body)."""
    extends = _EXTENDS.get()
    if extends:
        return _extend_pattern(ctx, body, str(extends), type_id, label)
    doc = _doc(ctx)
    before = body.Shape.Volume if body.Shape.Solids else 0.0
    obj = doc.addObject(type_id, ctx.command.params.get("name", label))
    body.addObject(obj)
    # addObject leaves the Tip on the previous feature for transforms.
    body.Tip = obj
    if original is None:
        obj.TransformMode = "Whole shape"
        if type_id in _PATTERN_TYPES:  # BUG-4198 (lead ruling Q-A3 (a)): say so, and how to pattern one feature
            ctx.warnings.append(whole_body_note(body.Label))
    else:
        obj.Originals = [original]
    return obj, before


def _is_subtractive(obj) -> bool:
    """A Hole, Pocket or Groove (or another subtractive Body feature): its copies take material away (BUG-1800)."""
    type_id = str(getattr(obj, "TypeId", ""))
    return type_id in ("PartDesign::Hole", "PartDesign::Pocket", "PartDesign::Groove") or "Subtractive" in type_id


def _hole_feature_for_faces(ctx: HandlerContext, kind: str):
    """BUG-1800: picked faces that are the walls of a Hole/Pocket/Groove of a Body resolve to that feature.

    Returns a copy of ``ctx`` whose pattern request names the owning feature (``faces`` dropped), or None when
    the request is not a faces-only pattern of a Body, or the faces are not all cut by one subtractive feature
    (the live ShapePattern route then decides, and refuses a through-hole wall with the way out).
    """
    import dataclasses  # noqa: PLC0415

    from . import linked_edit  # noqa: PLC0415

    params = ctx.command.params
    faces = [int(f) for f in params.get("faces") or ()]
    if not faces or any(params.get(k) not in (None, "", [], ()) for k in _EXT_KEYS[kind] if k != "faces"):
        return None
    base = _object(ctx, str(_require(ctx, "base")))
    base = linked_edit.body_of_tip(base) or base  # BUG-3673: a face picked on the Body may name its tip feature
    member = _body_member(ctx, base)
    if member is None or member[1] is not None or not getattr(base, "Shape", None) or not base.Shape.Solids:
        return None
    body = member[0]
    shape = base.Shape
    if any(not 1 <= i <= len(shape.Faces) for i in faces):
        return None
    owner = None
    for feature in reversed(list(body.Group)):
        if not _is_subtractive(feature):
            continue
        tool = getattr(feature, "AddSubShape", None)
        if tool is None or tool.isNull():
            continue
        tool = _in_world(body, tool)
        if all(shape.Faces[i - 1].distToShape(tool)[0] < 1e-4 and _face_inside(shape.Faces[i - 1], tool)
               for i in faces):
            owner = feature
            break
    earlier = None
    if owner is None:
        earlier = _pattern_for_faces(body, shape, faces)
        if earlier is None:
            return None
    params = {k: v for k, v in params.items() if k != "faces"}
    if earlier is not None:
        # BUG-1800: the faces are the walls of COPIES made by an earlier pattern; trace them back to its source
        # feature and extend that pattern (the pattern of a pattern is a grid of the source).
        source = earlier.Originals[0]
        params["base"] = source.Name
        _EXTENDS.set(earlier.Name)  # read by _transform_feature / _finish_transform; reset by the caller
        ctx.warnings.append(
            f"the picked faces are copies made by {earlier.Name} (of {', '.join(o.Name for o in earlier.Originals)}); "
            + (f"the new pattern is added to {earlier.Name} as a further transformation"
               if earlier.TypeId == "PartDesign::MultiTransform" else
               f"the new pattern is built with {earlier.Name}'s as one MultiTransform of "
               f"{', '.join(o.Name for o in earlier.Originals)}, which includes every copy of {earlier.Name}"))
        return dataclasses.replace(ctx, command=dataclasses.replace(ctx.command, params=params))
    params["base"] = owner.Name
    ctx.warnings.append(f"the picked faces belong to {owner.Name}; the pattern copies that feature")
    return dataclasses.replace(ctx, command=dataclasses.replace(ctx.command, params=params))


def _in_world(body, shape):
    """A copy of a feature's shape (kept in the Body's own frame) moved to where the Body sits in the document."""
    moved = shape.copy()
    moved.Placement = body.Placement.multiply(moved.Placement)
    return moved


def _pattern_for_faces(body, shape, faces):
    """The latest pattern of cuts in ``body`` whose copies the picked faces are the walls of, else None.

    The material a pattern removes is the body before it minus the body after it; faces that lie on the skin of
    that region belong to its copies.  A MultiTransform's own sub-transformations are not features of the body.
    """
    for feature in reversed(list(body.Group)):
        if feature.TypeId not in ("PartDesign::LinearPattern", "PartDesign::PolarPattern", "PartDesign::Mirrored",
                                  "PartDesign::MultiTransform"):
            continue
        originals = list(getattr(feature, "Originals", None) or ())
        base = getattr(feature, "BaseFeature", None)
        if not originals or not all(_is_subtractive(o) for o in originals) or base is None:
            continue
        try:
            removed = _in_world(body, base.Shape.cut(feature.Shape))
        except Exception:  # noqa: BLE001 - an unmeasurable pattern cannot own the faces
            continue
        if not removed.Solids or removed.Volume <= 1e-9:
            continue
        if all(shape.Faces[i - 1].distToShape(removed)[0] < 1e-4 and _face_inside(shape.Faces[i - 1], removed)
               for i in faces):
            return feature
    return None


def _face_inside(face, tool) -> bool:
    """True when ``face`` lies on the skin of ``tool`` (sampled at its centre and four parametric points)."""
    u0, u1, v0, v1 = face.ParameterRange
    for fu, fv in ((0.5, 0.5), (0.25, 0.25), (0.75, 0.25), (0.25, 0.75), (0.75, 0.75)):
        point = face.valueAt(u0 + fu * (u1 - u0), v0 + fv * (v1 - v0))
        if not face.isInside(point, 1e-6, True):
            continue
        import Part  # noqa: PLC0415

        if Part.Vertex(point).distToShape(tool)[0] > 1e-4:
            return False
    return True


def transform_change(obj, before: float, after: float, cut: bool) -> float:
    """BUG-4292: the material a Body pattern `obj` removed (`cut`) or added, as the difference of its shape and its
    BaseFeature's (both Body-local). The body volumes cannot tell it on a large filleted body: the Pusher_Drone
    airframe's volume reads thousands of mm3 off, more than a few small holes, so a pattern of a 2 mm hole was
    refused "removed no material". Falls back to the volumes when the shapes cannot be compared."""
    try:
        was, now = obj.BaseFeature.Shape, obj.Shape
        return float((was.cut(now) if cut else now.cut(was)).Volume)
    except Exception:  # noqa: BLE001 - no BaseFeature shape: compare the body volumes
        return before - after if cut else after - before


def _finish_transform(ctx: HandlerContext, body, obj, before: float) -> None:
    obj = _multi_parent(obj) or obj  # a sub-transformation is built, checked and recorded through its MultiTransform
    _recompute(ctx, obj)
    originals = list(getattr(obj, "Originals", None) or ())
    if originals and all(_is_subtractive(o) for o in originals):
        # A pattern of a hole or pocket removes material; it must remove some, and must not leave pieces behind.
        if not body.Shape.Solids or transform_change(obj, before, body.Shape.Volume, cut=True) <= 1e-9:
            raise GeometryError(
                f"{ctx.command.command_id}: {obj.Name} removed no material from {body.Name}; the copies of "
                f"{', '.join(o.Name for o in originals)} land outside the solid or on existing cuts. Change the "
                f"spacing or direction so the copies fall on material"
            )
    elif not body.Shape.Solids or transform_change(obj, before, body.Shape.Volume, cut=False) <= 1e-9:
        # BUG-3722: the copies may as well lie apart from the Body (a Body keeps one connected solid) as inside it
        raise GeometryError(
            f"{ctx.command.command_id}: {obj.Label} added no material to {body.Label}; its copies fall inside "
            f"the existing solid or do not touch it. Change the spacing, angle or axis so each copy overlaps the "
            f"solid, or pattern a solid that is not in a Body"
        )
    _record(ctx, obj, created=_EXTENDS.get() != obj.Name)
    ctx.modified.append(EntityRef("object", body.Name))


def missing_property_text(target, prop) -> str:
    """BUG-3872: "<target> has no property <prop>", plus the inputs of *target* (its OutList, then theirs) that do
    have it -- a Hole cut's Diameter lives on its tool -- so the refusal says which object to edit."""
    holders, seen, layer = [], {getattr(target, "Name", "")}, list(getattr(target, "OutList", ()) or ())
    for _depth in range(2):
        nxt = []
        for obj in layer:
            name = getattr(obj, "Name", "")
            if not name or name in seen:
                continue
            seen.add(name)
            if prop in (getattr(obj, "PropertiesList", ()) or ()):
                holders.append(name)
            nxt.extend(getattr(obj, "OutList", ()) or ())
        if holders:
            break
        layer = nxt
    text = f"{target.Name} has no property {prop}"
    if holders:
        # "property list shows" stops the facade adding its check-the-spelling hint (params._NEXT_ACTION)
        text += (f"; {prop} is set on {', '.join(holders)}, an input of {target.Name} (its property list shows "
                 f"{prop}): edit that object")
    return text


def same_place(a, b, tol=1e-6) -> bool:
    """BUG-3727/3938/3567: whether shapes *a* and *b* occupy the same place: one bounding box, area, volume and
    vertex set within *tol* of their size. A mirror about a body's own symmetry plane, or a copy moved by zero,
    gives such a coincident copy, which z-fights in the view and silently doubles the body."""
    try:
        if a.isNull() or b.isNull():
            return False
        box_a, box_b = a.BoundBox, b.BoundBox
        size = max(float(box_a.DiagonalLength), 1e-9)
        limit = tol * size
        keys = ("XMin", "YMin", "ZMin", "XMax", "YMax", "ZMax")
        if any(abs(float(getattr(box_a, k)) - float(getattr(box_b, k))) > limit for k in keys):
            return False
        for name, scale in (("Area", size * size), ("Volume", size ** 3)):
            if abs(float(getattr(a, name)) - float(getattr(b, name))) > tol * scale:
                return False
        points = [sorted((round(v.Point.x / limit), round(v.Point.y / limit), round(v.Point.z / limit))
                         for v in s.Vertexes) for s in (a, b)]
        return len(points[0]) == len(points[1]) and all(
            max(abs(p - q) for p, q in zip(u, w)) <= 1 for u, w in zip(*points))
    except Exception:  # noqa: BLE001 - a shape that cannot be measured is not judged coincident
        return False


def coincident_warning(command_id, copy_label, source_label) -> str:
    """The warning for a result that lies exactly on its source (`same_place`)."""
    return (f"{command_id}: {copy_label} lies exactly on {source_label} (same place and shape), so the two "
            f"coincide; undo, or move or delete the copy.")


def mirror(ctx: HandlerContext) -> None:
    """CAD.MIRROR (6.4, IA-A-05). Parametric: Part::Mirroring, or Mirrored in a Body.

    `plane` is XY / XZ / YZ, a datum plane object, or "Object.FaceN" (a planar
    face); the mirror follows the plane when it moves.
    """
    doc = _doc(ctx)
    FoamApp = _foamcad()
    base = _object(ctx, str(_require(ctx, "base")))
    plane = ctx.command.params.get("plane", "XY")
    if _occurrence_pattern(ctx, base, "mirror", plane=plane, pivot=ctx.command.params.get("pivot")):
        # BUG-4763: a body mirror's options a component has no use for are named, not dropped in silence
        unused = (["Fuse with original"] if ctx.command.params.get("fuse") else []) + (
            ["scope"] if str(ctx.command.params.get("scope") or "auto").lower() != "auto" else [])
        if unused:
            ctx.warnings.append(f"{ctx.command.command_id}: {base.Label} is an assembly component, copied as a whole "
                                f"part; {' and '.join(unused)} did not apply")
        return

    member = _body_member(ctx, base)
    scope = str(ctx.command.params.get("scope", "auto")).lower()
    if scope not in MIRROR_SCOPES:
        raise GeometryError(f"CAD.MIRROR: unknown scope {scope!r}; supported: {', '.join(MIRROR_SCOPES)}")
    if scope == "features" and member is None:
        raise GeometryError(f"CAD.MIRROR: scope features mirrors one feature of a PartDesign Body, but "
                            f"{base.Name} is not in a Body; use scope bodies (or auto) to mirror the whole solid")
    if scope == "bodies" and member is not None:
        member = (member[0], None)  # the whole Body, not just the picked feature
    fuse = bool(ctx.command.params.get("fuse", False))
    if member is not None and member[1] is None and not fuse:
        # BUG-3624 (ADR-DM-001): a whole Body mirrors to a separate body beside it, as a loose solid does;
        # PartDesign's Mirrored would fuse the copy into the source. "Fuse with original" keeps that.
        base, member = member[0], None
    if member is not None:
        body, original = member
        if ctx.command.params.get("pivot") is not None:
            raise GeometryError(f"{ctx.command.command_id}: pivot= is not supported in a Body; "
                                f"mirror about a datum plane or a face instead")
        obj, before = _transform_feature(ctx, body, original, "PartDesign::Mirrored", "Mirrored")
        obj.MirrorPlane = _plane_ref(ctx, plane, body)
        _finish_transform(ctx, body, obj, before)
        return

    obj = doc.addObject("Part::Mirroring", ctx.command.params.get("name", "Mirror"))
    obj.Source = base
    ref = _plane_ref(ctx, plane)
    if ref is None:
        obj.Normal = FoamApp.Vector(*MIRROR_PLANES[str(plane).upper()])
        # `pivot`, not `base`: `base` already names the source object, and reusing
        # it here made the handler try to convert an object name to a length.
        pivot = ctx.command.params.get("pivot")
        if pivot is not None:
            obj.Base = FoamApp.Vector(*(to_mm(p) for p in pivot))
    else:
        obj.MirrorPlane = ref

    _recompute(ctx, obj)
    twin = next((o for o in base.InList if o is not obj and o.TypeId == obj.TypeId and o.Source is base
                 and getattr(o, "Visibility", True) and same_place(o.Shape, obj.Shape)), None)
    if twin is not None and not fuse:  # BUG-5214: a second one doubles the material, and nothing on screen shows it
        said = f"{base.Label} already has this mirror copy ({twin.Label})"
        if not getattr(ctx, "in_batch", False):
            raise GeometryError(f"{ctx.command.command_id}: {said}; choose another plane")
        ctx.warnings.append(f"{said}: move or delete one of them")  # BUG-5230: a recipe moves its copy next
    _record(ctx, obj)
    if not ctx.command.params.get("fuse", False) and same_place(base.Shape, obj.Shape):
        ctx.warnings.append(coincident_warning(ctx.command.command_id, obj.Label, base.Label))

    if not fuse:
        _relation_group(ctx, "mirror", base, obj)  # ADR-DM-001 point 1 (BUG-3625)
    if fuse:
        # MultiFuse, not a nested Fuse: bounded element names (IF-02).
        fused = doc.addObject("Part::MultiFuse", "MirrorFusion")
        fused.Shapes = [base, obj]
        _recompute(ctx, fused)
        _record(ctx, fused)


def _occurrence_pattern(ctx: HandlerContext, base, kind: str, **params) -> bool:
    """BUG-3883 / BUG-3882: Mirror or Pattern of an assembly component makes mirrored / patterned occurrences in
    its assembly (CAD.ASSEMBLY.PATTERN), placed from the component's placement. A Part::Mirroring of the link
    read the part in its own coordinates (a link is no GeoFeature, so its placement was dropped) and the result
    landed at the top level, outside the assembly. False when `base` is not an occurrence."""
    from dataclasses import replace  # noqa: PLC0415

    from . import assembly_configs, assembly_tools  # noqa: PLC0415
    from .assembly_operations import _parent_assembly  # noqa: PLC0415

    if getattr(base, "TypeId", "") not in _COMPONENT_TYPES:
        return False
    assembly = _parent_assembly(ctx, base)
    if assembly is None:
        return False
    if getattr(assembly, assembly_configs.PROPERTY, ""):
        assembly_configs.collapse(ctx, assembly)  # F-7-5: copies are placed from the assembled pose
    if kind == "mirror":
        params = _occurrence_mirror(ctx, assembly, **params)
    elif kind == "circular":
        params = _occurrence_circle(ctx, base, assembly, **params)
    elif kind == "linear":
        params = _occurrence_grid(ctx, base, assembly, **params)
    command = ctx.command
    ctx.command = replace(command, params={"assembly": assembly.Name, "target": base.Name, "kind": kind,
                                            **params})
    known = len(getattr(ctx, "created", ()))
    try:
        assembly_tools.pattern(ctx)
    finally:
        ctx.command = command
    _name_occurrences(ctx, [ref.identifier for ref in getattr(ctx, "created", ())[known:]])
    return True


#: The Name a pattern or mirror panel opens with: not a name the user typed.
_PANEL_NAMES = ("", "LinearPattern", "CircularPattern", "DrivenPattern", "Mirror")
#: What an assembly's component is.
_COMPONENT_TYPES = ("App::Link", "Assembly::AssemblyLink")


def _name_occurrences(ctx: HandlerContext, names) -> None:
    """BUG-4763: the typed name is the new component's name in the tree (numbered when there are several)."""
    typed = str(ctx.command.params.get("name") or "").strip()
    if typed not in _PANEL_NAMES:
        for number, name in enumerate(names, 1):
            obj = _object(ctx, name)
            obj.Label = typed if len(names) == 1 else f"{typed} {number}"
            ctx.revision.body_inventory[name] = {**ctx.revision.body_inventory[name], "label": obj.Label}


def _occurrence_grid(ctx: HandlerContext, base, assembly, *, axis2) -> dict:
    """BUG-4748: a linear pattern's one or two directions in the assembly's own frame, as CAD.ASSEMBLY.PATTERN reads
    them."""
    from .assembly_operations import _world_placement  # noqa: PLC0415

    params, command = ctx.command.params, ctx.command.command_id
    extra = [k for k in ("faces", "skip", "up_to", "spacings", "spacings2") if params.get(k) not in (None, "", [], ())]
    if extra:
        raise GeometryError(
            f"{command}: {base.Label} is an assembly component, patterned as whole parts by count and spacing in one "
            f"or two directions; {', '.join(extra)} does not apply. Clear it, or use Edit in Context to pattern the "
            f"part's faces"
        )
    turn = _world_placement(ctx, assembly).inverse().Rotation

    def row(axis, count, spacing):
        way = turn.multVec(_axis_vector(axis) if str(axis).upper() in _AXES else _world_edge(ctx, axis)[0])
        return way, _count(_require(ctx, count)), _require(ctx, spacing)

    rows = [row(params.get("axis", "X"), "count", "spacing")]
    if any(params.get(k) is not None for k in ("axis2", "count2", "spacing2")):
        rows.append(row("Y" if axis2 is None else axis2, "count2", "spacing2"))
        if rows[0][0].cross(rows[1][0]).Length < 1e-6:
            raise GeometryError(f"{command}: the second direction is parallel to the first; pick a different axis2")
    if any(count < 1 for _way, count, _spacing in rows) or all(count == 1 for _way, count, _spacing in rows):
        raise GeometryError(f"{command}: count must be >= 2 in one of the directions")
    out = {}
    for suffix, (way, count, spacing) in zip(("", "2"), [r for r in rows if r[1] > 1]):
        out.update({f"direction{suffix}": [way.x, way.y, way.z], f"count{suffix}": count, f"spacing{suffix}": spacing})
    return out


def _occurrence_mirror(ctx: HandlerContext, assembly, *, plane, pivot=None) -> dict:
    """BUG-4883: XY/XZ/YZ through the `pivot` point (the origin without one), both of the world as for a body, in
    the assembly's own frame. A picked face carries its own plane."""
    from .assembly_operations import _world_placement  # noqa: PLC0415

    normal = MIRROR_PLANES.get("".join(sorted(str(plane).upper())))
    if normal is None:
        return {"plane": plane}
    Vector = _foamcad().Vector
    point = Vector(*(to_mm(p) for p in pivot or (Quantity(0, "mm"),) * 3))
    local = _world_placement(ctx, assembly).inverse()
    return {"plane": (local.multVec(point), local.Rotation.multVec(Vector(*normal)))}


def _occurrence_driven(ctx: HandlerContext, base, assembly, spec: dict) -> None:
    """BUG-4884: a component's driven pattern: occurrences of the same part in its assembly, where a body's copies
    would stand in the world. A pattern feature of the link fused its copies into one loose solid at the top level."""
    import Part  # noqa: PLC0415

    from .assembly_operations import _parent_assembly, _world_placement  # noqa: PLC0415
    from .assembly_tools import copy_components  # noqa: PLC0415
    from .pattern_ext import PatternExtError, driven_placements, parse_skip  # noqa: PLC0415

    def shown(obj, sub=""):
        shape = Part.getShape(obj, sub, needSubElement=bool(sub), transform=True)
        parent = _parent_assembly(ctx, obj)
        return shape if parent is None else shape.transformed(_world_placement(ctx, parent).toMatrix())

    params, command = ctx.command.params, ctx.command.command_id
    solids = shown(base).Solids
    volume = sum(s.Volume for s in solids)
    centre = sum((s.CenterOfMass * (s.Volume / volume) for s in solids), _foamcad().Vector())
    reference = None
    if spec["kind"] != "table" and params.get("reference") is not None:
        obj, (sub,) = _ref_link(ctx, params["reference"])
        reference = shown(obj, sub)
    try:
        moves = driven_placements(spec, parse_skip(spec["skip"]), reference, centre)
    except PatternExtError as exc:
        raise GeometryError(f"{command}: {exc}") from exc
    if not moves:
        raise GeometryError(f"{command}: every instance was skipped or fell on the seed; nothing to pattern")
    world = _world_placement(ctx, assembly)
    names = [link.Name for link in copy_components(ctx, assembly, [
        (base, f"{base.Name}_dri{number}", world.inverse().multiply(move).multiply(world).multiply(base.Placement),
         f"{base.Label} driven {number}") for number, move in enumerate(moves, 1)])]
    for name in names:
        _record(ctx, _object(ctx, name))
    _name_occurrences(ctx, names)


def _occurrence_circle(ctx: HandlerContext, base, assembly, *, count, angle, axis, centre) -> dict:
    """D16: a circular pattern's axis in the assembly's own frame, as CAD.ASSEMBLY.PATTERN reads it."""
    from .assembly_operations import _world_placement  # noqa: PLC0415

    extra = [k for k in ("faces", "skip", "up_to", "angle_spacing") if ctx.command.params.get(k) not in (None, "", [], ())]
    if extra:
        raise GeometryError(
            f"{ctx.command.command_id}: {base.Label} is an assembly component, patterned as whole parts by count and "
            f"angle; {', '.join(extra)} does not apply. Clear it, or use Edit in Context to pattern the part's faces"
        )
    if str(axis).upper() in _AXES:
        direction = _axis_vector(axis)
    else:
        direction, centre = _world_edge(ctx, axis)
    local = _world_placement(ctx, assembly).inverse()
    direction, centre = local.Rotation.multVec(direction), local.multVec(centre)
    return {"count": count, "angle": angle, "axis": [direction.x, direction.y, direction.z],
            "center": [Quantity(v, "mm") for v in centre]}


def _world_edge(ctx: HandlerContext, ref):
    """(direction, point) in the world of "Obj.EdgeN" or "Obj.FaceN", a component's ("Hinge.Pad.Edge5") included:
    a straight edge, a circular edge (its circle's axis) or a cylindrical or conical face (its axis), as
    `_axis_line` reads them (BUG-3936 D25, BUG-3883 D16)."""
    import Part  # noqa: PLC0415

    from .assembly_operations import _parent_assembly, _world_placement  # noqa: PLC0415

    name, _, sub = str(".".join(str(p) for p in ref) if isinstance(ref, (list, tuple)) else ref).partition(".")
    obj = _object(ctx, name)
    element = Part.getShape(obj, sub, needSubElement=True, transform=True)
    kind = getattr(element, "ShapeType", "")
    line = None
    if kind == "Edge" and element.Curve.TypeId == "Part::GeomLine":
        start, end = element.Vertexes[0].Point, element.Vertexes[-1].Point
        line = (end - start, start)
    elif kind == "Edge" and element.Curve.TypeId == "Part::GeomCircle":
        line = (_foamcad().Vector(element.Curve.Axis), _foamcad().Vector(element.Curve.Center))
    elif kind == "Face" and type(element.Surface).__name__ in ("Cylinder", "Cone"):
        line = (_foamcad().Vector(element.Surface.Axis), _foamcad().Vector(element.Surface.Center))
    if line is None:
        raise GeometryError(f"{ctx.command.command_id}: {ref} is not a straight edge, a circular edge or a "
                            f"cylindrical face")
    parent = _parent_assembly(ctx, obj)
    world = _world_placement(ctx, parent) if parent is not None else _foamcad().Placement()
    return world.Rotation.multVec(line[0]).normalize(), world.multVec(line[1])


def _relation_group(ctx: HandlerContext, kind: str, source, copy) -> None:
    """ADR-DM-001 point 1 (BUG-3625): the source and its copy go in a Symmetry / Pattern group node."""
    from .relation_group import group_of, make_group  # noqa: PLC0415

    existed = group_of(source)
    group = make_group(_doc(ctx), kind, source, [copy])
    (ctx.modified if existed is group else ctx.created).append(EntityRef("object", group.Name))


# ----------------------------------------------------------------- patterns


def _pattern(ctx: HandlerContext, placements: list, label: str) -> None:
    """Build a shape-based pattern from transformed copies.

    Only the fallback for a build without the Draft module (see the module
    docstring); its count and spacing are not live parameters.
    """
    base = _object(ctx, str(_require(ctx, "base")))
    if not base.Shape.Solids:
        raise GeometryError(
            f"{ctx.command.command_id}: {base.Name} has no solids to pattern"
        )

    result = base.Shape.copy()
    for placement in placements:
        copy = base.Shape.copy()
        copy.Placement = placement.multiply(copy.Placement)
        result = result.fuse(copy)

    result = result.removeSplitter()
    if not result.isValid():
        raise GeometryError(
            f"{ctx.command.command_id}: the patterned result is invalid; copies "
            f"may overlap in a way OCCT cannot resolve"
        )

    obj = _as_feature(ctx, result, label)
    # BUG-2509: the pattern replaces its base, as the Draft array does: link it (so it is consumed, not a leaf) and hide it.
    obj.addProperty("App::PropertyLink", "Base", "Pattern", "The body this pattern copies")
    obj.Base = base
    base.Visibility = False
    ctx.modified.append(EntityRef("object", base.Name))
    ctx.warnings.append(
        f"{obj.Name} is a shape-based pattern: count and spacing are not live "
        f"parameters, because the Draft module did not import in this build."
    )


def _draft():
    try:
        import Draft  # noqa: PLC0415
    except ImportError:
        return None
    return Draft


def _draft_array(ctx: HandlerContext, base, label: str, **props):
    """A Draft array named as asked, in the command's document.

    Draft's make_array always names the object "Array" and adds it to the
    active document, so `name=` only reached the Label and the next command
    could not find the pattern (BUG-013). This is make_array's non-link path.
    """
    from .fused_array import FusedArray  # noqa: PLC0415 - Draft's Array; FoamCAD fuses the copies (BUG-2506)

    obj = _doc(ctx).addObject("Part::FeaturePython", ctx.command.params.get("name", label))
    FusedArray(obj)
    obj.Base = base
    for prop, value in props.items():
        setattr(obj, prop, value)
    if _foamcad().GuiUp:
        from draftutils import gui_utils  # noqa: PLC0415
        from draftviewproviders.view_array import ViewProviderDraftArray  # noqa: PLC0415

        ViewProviderDraftArray(obj.ViewObject)
        gui_utils.format_object(obj, base)
        obj.ViewObject.Proxy.resetColors(obj.ViewObject)
        base.ViewObject.hide()
    return obj


def _live_array(ctx: HandlerContext, obj, base, label: str) -> None:
    """Finish a Draft array: fused, named, recomputed and recorded."""
    obj.Fuse = True
    obj.Label = ctx.command.params.get("name", label)
    _recompute(ctx, obj)
    if obj.Shape.isNull() or (base.Shape.Solids and not obj.Shape.Solids):  # BUG-3941: a surface's copies are faces
        raise GeometryError(f"{ctx.command.command_id}: {obj.Name} produced no solid")
    _record(ctx, obj)
    base.Visibility = False  # BUG-2504: the array replaces its base; headless too, not only Draft's GUI hide
    ctx.modified.append(EntityRef("object", base.Name))
    _relation_group(ctx, "pattern", base, obj)


def _count(value) -> int:
    """An instance count is dimensionless: a plain int (the options dock's
    spin box) or a unitless Quantity (the agent API) are the same request."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return int(to_scalar(value))


def _step(ctx: HandlerContext, key: str, convert, count=None) -> None:
    """F-16-6: a step of zero puts every copy on the seed: one visible solid, with the volume counted once per copy."""
    value = ctx.command.params.get(key)
    if value is not None and (count is None or _count(count) > 1) and abs(convert(value)) < 1e-9:
        raise input_error(GeometryError(f"{ctx.command.command_id}: {key} must not be zero"))


def _direction(ctx: HandlerContext, axis):
    """X/Y/Z, or the direction of a straight edge "Object.EdgeN"."""
    if str(axis).upper() in _AXES:
        return _axis_vector(axis)
    from . import partdesign  # noqa: PLC0415

    obj, sub = partdesign._link_sub(ctx, axis, "axis", "Edge")
    edge = obj.Shape.getElement(sub)
    if edge.Curve.TypeId != "Part::GeomLine":
        raise GeometryError(f"{ctx.command.command_id}: {axis} is not a straight edge")
    return (edge.Vertexes[-1].Point - edge.Vertexes[0].Point).normalize()


def _axis_line(ctx: HandlerContext, axis):
    """(direction, point) of a circular pattern's axis; point is None for X/Y/Z (the axis runs through `centre`).

    BUG-3936 (D25): a straight edge, a circular edge (its circle's axis) or a cylindrical or conical face (its
    axis) carries its own line."""
    if str(axis).upper() in _AXES:
        return _axis_vector(axis), None
    from . import partdesign  # noqa: PLC0415

    sub = str(axis[1]) if isinstance(axis, (list, tuple)) and len(axis) == 2 else str(axis).partition(".")[2]
    obj, sub = partdesign._link_sub(ctx, axis, "axis", "Face" if sub.startswith("Face") else "Edge")
    element = obj.Shape.getElement(sub)
    if sub.startswith("Face"):
        surface = element.Surface
        if type(surface).__name__ in ("Cylinder", "Cone"):
            return _foamcad().Vector(surface.Axis).normalize(), _foamcad().Vector(surface.Center)
    elif element.Curve.TypeId == "Part::GeomLine":
        return (element.Vertexes[-1].Point - element.Vertexes[0].Point).normalize(), element.Vertexes[0].Point
    elif element.Curve.TypeId == "Part::GeomCircle":
        return _foamcad().Vector(element.Curve.Axis).normalize(), _foamcad().Vector(element.Curve.Center)
    raise GeometryError(f"{ctx.command.command_id}: {axis} is not a straight edge, a circular edge or a "
                        f"cylindrical face")


def _body_axis(ctx: HandlerContext, body, axis):
    if str(axis).upper() in _AXES:
        return _origin_ref(body, str(axis).upper() + "_Axis")
    from . import partdesign  # noqa: PLC0415

    return partdesign.into_body(ctx, body, partdesign._link_sub(ctx, axis, "axis", "Edge"))


def origin_axis_matches(rotated, base, direction, centre=None, tol: float = 1e-9) -> bool:
    """BUG-3960: whether a Body's origin axis is the world line along ``direction`` (through ``centre``).

    ``rotated`` is ``direction`` turned by the Body's global placement, ``base`` that placement's origin (tuples).
    With no ``centre`` only the direction counts (a linear pattern steps along it wherever the line lies).
    """
    if sum((a - b) ** 2 for a, b in zip(rotated, direction)) > tol:
        return False
    if centre is None:
        return True
    offset = [b - c for b, c in zip(base, centre)]
    dx, dy, dz = direction
    cross = (offset[1] * dz - offset[2] * dy, offset[2] * dx - offset[0] * dz, offset[0] * dy - offset[1] * dx)
    return sum(c * c for c in cross) <= tol


def _body_world_axis(ctx: HandlerContext, body, axis, label: str, centre=None):
    """X/Y/Z as world axes in a Body (BUG-3960, BUG-3974/3975): the panel's X is the world X, as it is for a loose
    solid, not the Body's own X once the Body is turned. When the Body's origin axis is that world line it is used;
    otherwise a hidden datum line `<label>Axis` in the Body carries it (as a revolve's axis does, BUG-2480).
    ``centre`` (a world point) places the line for a circular pattern; None keeps the Body's origin.
    """
    if str(axis).upper() not in _AXES:
        return _body_axis(ctx, body, axis)
    FoamApp = _foamcad()
    world = _axis_vector(axis)
    placement = body.getGlobalPlacement() if hasattr(body, "getGlobalPlacement") else body.Placement
    rotated = placement.Rotation.multVec(world)
    point = centre if centre is not None else None
    if origin_axis_matches((rotated.x, rotated.y, rotated.z), (placement.Base.x, placement.Base.y, placement.Base.z),
                           (world.x, world.y, world.z),
                           None if point is None else (point.x, point.y, point.z)):
        return _origin_ref(body, str(axis).upper() + "_Axis")
    from . import partdesign  # noqa: PLC0415

    inverse = placement.inverse()
    local_dir = inverse.Rotation.multVec(world)
    local_point = inverse.multVec(point) if point is not None else FoamApp.Vector()
    line = _doc(ctx).addObject("PartDesign::Line", str(ctx.command.params.get("name") or label) + "Axis")
    body.addObject(line)
    line.MapMode = "Deactivated"
    line.Placement = FoamApp.Placement(local_point, FoamApp.Rotation(FoamApp.Vector(0, 0, 1), local_dir))
    line.Visibility = False
    partdesign._mark_axis_helper(line)
    return line, [""]


_EXT_KEYS = {
    "linear": ("axis2", "count2", "spacing2", "skip", "up_to", "spacings", "spacings2", "faces"),
    "circular": ("skip", "faces", "up_to", "angle_spacing"),
}


def _pattern_ext_wanted(ctx: HandlerContext, kind: str) -> bool:
    """FT-11: whether the request uses an option only the live ShapePattern feature implements."""
    params = ctx.command.params
    return any(params.get(key) not in (None, "", [], ()) for key in _EXT_KEYS[kind])


def _ref_link(ctx: HandlerContext, value):
    """('Obj' | 'Obj.FaceN' | 'Obj.EdgeN' | 'Obj.VertexN') as a LinkSub value."""
    name, _, sub = str(value).partition(".")
    return _object(ctx, name), [sub]


def _mm_list(values):
    return [to_mm(v) for v in values]


def _ext_pattern(ctx: HandlerContext, kind: str) -> None:
    """CAD.PATTERN.LINEAR / CIRCULAR / DRIVEN with the FT-11 options: a live `ShapePattern`.

    linear: axis2/count2/spacing2 (second direction), spacings (variable), skip, up_to (a
    reference that sets the count); circular: skip, up_to with angle_spacing (as many instances at that angle
    as fit before the reference, BUG-872); driven kinds: see `pattern_driven`.
    ``faces`` patterns the volume those faces enclose instead of the whole solid.
    """
    from .pattern_ext import ShapePattern  # noqa: PLC0415

    doc = _doc(ctx)
    params = ctx.command.params
    command = ctx.command.command_id
    base = _object(ctx, str(_require(ctx, "base")))
    if not base.Shape.Solids:
        raise GeometryError(f"{command}: {base.Name} has no solids to pattern")
    faces = [int(f) for f in params.get("faces") or ()]
    for index in faces:
        if not 1 <= index <= len(base.Shape.Faces):
            raise GeometryError(f"{command}: face {index} does not exist; {base.Name} has "
                                f"{len(base.Shape.Faces)} faces (1-based)")
    spec = {"kind": kind, "skip": params.get("skip") if isinstance(params.get("skip"), str)
            else ",".join(str(v) for v in params.get("skip") or ())}
    reference = None
    label = "Pattern"
    if kind == "linear":
        label = "LinearPattern"
        direction = _direction(ctx, params.get("axis", "X"))
        spec["direction"] = [direction.x, direction.y, direction.z]
        spec["spacing"] = to_mm(_require(ctx, "spacing"))
        spacings = params.get("spacings")
        if spec["spacing"] < 0 and not spacings and params.get("up_to") is None:
            # F-16-6: the Spacing property holds no negative length (it became 0): the other way along the axis
            direction, spec["spacing"] = direction * -1.0, -spec["spacing"]
            spec["direction"] = [direction.x, direction.y, direction.z]
        if spacings:
            spec["spacings"] = _mm_list(spacings)
            spec["count"] = len(spacings) + 1
            if params.get("count") is not None and _count(params["count"]) != spec["count"]:
                raise GeometryError(f"{command}: {len(spacings)} variable spacings make {len(spacings) + 1} "
                                    f"instances, but count={_count(params['count'])}")
        elif params.get("up_to") is not None:
            spec["count"] = 2  # replaced live by the up-to reference
        else:
            spec["count"] = _count(_require(ctx, "count"))
            if spec["count"] < 1:
                raise GeometryError(f"{command}: count must be >= 1, got {spec['count']}")
        if params.get("up_to") is not None:
            reference = _ref_link(ctx, params["up_to"])
        if any(params.get(k) is not None for k in ("axis2", "count2", "spacing2", "spacings2")):
            direction2 = _direction(ctx, params.get("axis2", "Y"))
            if direction.cross(direction2).Length < 1e-6:
                raise GeometryError(f"{command}: the second direction is parallel to the first; "
                                    f"pick a different axis2")
            spec["spacing2"] = to_mm(_require(ctx, "spacing2"))
            if spec["spacing2"] < 0 and not params.get("spacings2"):
                direction2, spec["spacing2"] = direction2 * -1.0, -spec["spacing2"]
            spec["direction2"] = [direction2.x, direction2.y, direction2.z]
            if params.get("spacings2"):
                spec["spacings2"] = _mm_list(params["spacings2"])
                spec["count2"] = len(params["spacings2"]) + 1
            else:
                spec["count2"] = _count(_require(ctx, "count2"))
    else:
        label = "CircularPattern"
        if params.get("up_to") is not None:
            if params.get("angle_spacing") is None:
                raise GeometryError(f"{command}: up_to sets the count from the angle between instances; pass "
                                    f"angle_spacing")
            step = to_deg(params["angle_spacing"])
            if not 0.0 < step < 360.0:
                raise GeometryError(f"{command}: angle_spacing must be between 0 and 360 deg, got {step:g}")
            spec["angle_step"] = step
            reference = _ref_link(ctx, params["up_to"])
            count = 2  # replaced live by the up-to reference
        elif params.get("angle_spacing") is not None:
            raise GeometryError(f"{command}: angle_spacing applies with up_to; without it use count and angle")
        else:
            count = _count(_require(ctx, "count"))
        direction, centre = _axis_line(ctx, params.get("axis", "Z"))
        if centre is None:
            centre = _foamcad().Vector(*(to_mm(c) for c in params.get("centre", (Quantity(0, "mm"),) * 3)))
        spec.update(axis=[direction.x, direction.y, direction.z], center=[centre.x, centre.y, centre.z],
                    angle=to_deg(params.get("angle", Quantity(360.0, "deg"))), count=count, spacing=0.0)
    obj = doc.addObject("Part::FeaturePython", params.get("name", label))
    _feature_kind(ctx, spec, faces)
    ShapePattern.setup(obj, base, spec, faces)
    if reference is not None:
        obj.Reference = reference
    return _finish_ext_pattern(ctx, obj, base)


def _finish_ext_pattern(ctx: HandlerContext, obj, base) -> None:
    from .pattern_ext import PatternExtError  # noqa: PLC0415

    try:
        obj.Proxy.execute(obj)  # surfaces the actionable reason a recompute would swallow
    except PatternExtError as exc:
        raise GeometryError(f"{ctx.command.command_id}: {exc}") from exc
    _recompute(ctx, obj)
    if obj.Shape.isNull() or (base.Shape.Solids and not obj.Shape.Solids):  # BUG-3941: a surface's copies are faces
        raise GeometryError(f"{ctx.command.command_id}: {obj.Name} produced no solid")
    _record(ctx, obj)
    try:
        base.Visibility = False
    except Exception:  # noqa: BLE001
        pass
    ctx.modified.append(EntityRef("object", base.Name))
    _relation_group(ctx, "pattern", base, obj)


def pattern_driven(ctx: HandlerContext) -> None:
    """CAD.PATTERN.DRIVEN (FT-11): copies placed by a driver instead of a regular grid.

    driver curve: `count` equally spaced instances along the curve `reference` ("Obj" or "Obj.EdgeN"),
    `align` turns them to follow the tangent; points: the vertices of `reference` (a sketch or any
    object with points) or an explicit `points` list; table: `table` rows [dx, dy, dz(, rotation deg about
    Z)] from the seed; fill: a grid of `spacing` (square, or staggered hex) over the planar face
    `reference`, `margin` in from its outline. `skip` leaves instances out; `faces` patterns the
    volume enclosed by those faces instead of the whole solid. Live: the instances follow the driver.
    """
    from .assembly_operations import _parent_assembly  # noqa: PLC0415
    from .pattern_ext import DRIVERS, LAYOUTS, ShapePattern  # noqa: PLC0415

    doc = _doc(ctx)
    params = ctx.command.params
    base = _object(ctx, str(_require(ctx, "base")))
    if not base.Shape.Solids:
        raise GeometryError(f"CAD.PATTERN.DRIVEN: {base.Name} has no solids to pattern")
    driver = str(_require(ctx, "driver")).lower()
    if driver not in DRIVERS:
        raise GeometryError(f"CAD.PATTERN.DRIVEN: unknown driver {driver!r}; supported: {', '.join(DRIVERS)}")
    faces = [int(f) for f in params.get("faces") or ()]
    assembly = _parent_assembly(ctx, base) if getattr(base, "TypeId", "") in _COMPONENT_TYPES else None
    if faces and assembly is not None:
        raise GeometryError(f"CAD.PATTERN.DRIVEN: {base.Label} is an assembly component, patterned as whole parts; "
                            f"faces does not apply. Clear it, or use Edit in Context to pattern the part's faces")
    for index in faces:
        if not 1 <= index <= len(base.Shape.Faces):
            raise GeometryError(f"CAD.PATTERN.DRIVEN: face {index} does not exist; {base.Name} has "
                                f"{len(base.Shape.Faces)} faces (1-based)")
    spec = {"kind": driver, "skip": params.get("skip") if isinstance(params.get("skip"), str)
            else ",".join(str(v) for v in params.get("skip") or ())}
    reference = None
    if driver == "curve":
        reference = _ref_link(ctx, _require(ctx, "reference"))
        spec["count"] = _count(_require(ctx, "count"))
        spec["align"] = bool(params.get("align", False))
    elif driver == "points":
        if params.get("reference") is not None:
            reference = _ref_link(ctx, params["reference"])
        elif params.get("points"):
            spec["points"] = [[to_mm(c) for c in p] for p in params["points"]]
        else:
            raise GeometryError("CAD.PATTERN.DRIVEN: driver points needs reference (a sketch or object with "
                                "points) or points=[[x, y, z], ...]")
    elif driver == "table":
        rows = params.get("table")
        if not rows:
            raise GeometryError("CAD.PATTERN.DRIVEN: driver table needs table=[[dx, dy, dz], ...] offsets from the seed")
        spec["rows"] = [[to_mm(c) if i < 3 else to_deg(c) for i, c in enumerate(row)] for row in rows]
    else:
        reference = _ref_link(ctx, _require(ctx, "reference"))
        spec["spacing"] = to_mm(_require(ctx, "spacing"))
        layout = str(params.get("layout", "square")).lower()
        if layout not in LAYOUTS:
            raise GeometryError(f"CAD.PATTERN.DRIVEN: unknown layout {layout!r}; supported: {', '.join(LAYOUTS)}")
        spec["layout"] = layout
        spec["margin"] = to_mm(params["margin"]) if params.get("margin") is not None else 0.0
        if params.get("axis") is not None:
            d = _direction(ctx, params["axis"])
            spec["direction"] = [d.x, d.y, d.z]
    if assembly is not None:
        return _occurrence_driven(ctx, base, assembly, spec)
    obj = doc.addObject("Part::FeaturePython", params.get("name", "DrivenPattern"))
    _feature_kind(ctx, spec, faces)
    ShapePattern.setup(obj, base, spec, faces)
    if reference is not None:
        obj.Reference = reference
    return _finish_ext_pattern(ctx, obj, base)


def _give_back(ctx: HandlerContext, owning: HandlerContext) -> None:
    """BUG-4765: what the pattern of the owning feature did, reported by the command (`owning` is a copy of `ctx`, with
    result lists of its own)."""
    for name in ("created", "modified", "deleted", "impacts", "artifacts", "warnings"):
        if getattr(owning, name) is not getattr(ctx, name):
            getattr(ctx, name).extend(getattr(owning, name))
    for name in ("timings", "lineage"):
        if getattr(owning, name) is not getattr(ctx, name):
            getattr(ctx, name).update(getattr(owning, name))


def pattern_linear(ctx: HandlerContext) -> None:
    """CAD.PATTERN.LINEAR (6.4, IA-A-05): a live array.

    A Body feature gets a PartDesign LinearPattern; any other solid a fused
    Draft ortho array. Count and spacing stay editable parameters.
    """
    owning = _hole_feature_for_faces(ctx, "linear")
    if owning is not None:
        try:
            pattern_linear(owning)
        finally:
            _EXTENDS.set(None)
        return _give_back(ctx, owning)
    params = ctx.command.params
    if not params.get("spacings"):
        _step(ctx, "spacing", to_mm, params.get("count"))
    if not params.get("spacings2"):
        _step(ctx, "spacing2", to_mm, params.get("count2"))
    base = _object(ctx, str(_require(ctx, "base")))
    if _occurrence_pattern(ctx, base, "linear", axis2=ctx.command.params.get("axis2")):
        return
    if _pattern_ext_wanted(ctx, "linear"):
        return _ext_pattern(ctx, "linear")
    FoamApp = _foamcad()
    count = _count(_require(ctx, "count"))
    spacing_mm = to_mm(_require(ctx, "spacing"))

    if count < 2:
        raise GeometryError(f"CAD.PATTERN.LINEAR: count must be >= 2, got {count}")

    axis = ctx.command.params.get("axis", "X")
    member = _body_member(ctx, base)
    if member is not None:
        body, original = member
        direction_ref = _body_world_axis(ctx, body, axis, "LinearPattern")  # BUG-3960: the panel's world axis
        obj, before = _transform_feature(ctx, body, original, "PartDesign::LinearPattern", "LinearPattern")
        obj.Direction = direction_ref
        obj.Mode = "Spacing"
        obj.Offset = spacing_mm
        obj.Occurrences = count
        _finish_transform(ctx, body, obj, before)
        return

    direction = _direction(ctx, axis)
    Draft = _draft()
    if Draft is None:
        placements = [
            FoamApp.Placement(direction * (spacing_mm * i), FoamApp.Rotation())
            for i in range(1, count)
        ]
        _pattern(ctx, placements, "LinearPattern")
        return
    obj = _draft_array(ctx, base, "LinearPattern", ArrayType="ortho", IntervalX=direction * spacing_mm,
                       IntervalY=FoamApp.Vector(0, 1, 0), IntervalZ=FoamApp.Vector(0, 0, 1),
                       NumberX=count, NumberY=1, NumberZ=1)
    _live_array(ctx, obj, base, "LinearPattern")


def pattern_circular(ctx: HandlerContext) -> None:
    """CAD.PATTERN.CIRCULAR (6.4, IA-A-05): a live polar array.

    A Body feature gets a PartDesign PolarPattern; any other solid a fused
    Draft polar array. `angle` is the total sweep; 360 spreads `count` copies
    evenly, anything less puts the last copy at `angle`.
    """
    owning = _hole_feature_for_faces(ctx, "circular")
    if owning is not None:
        try:
            pattern_circular(owning)
        finally:
            _EXTENDS.set(None)
        return _give_back(ctx, owning)
    if ctx.command.params.get("up_to") is None:
        _step(ctx, "angle", to_deg)
    FoamApp = _foamcad()
    axis = ctx.command.params.get("axis", "Z")
    centre_param = ctx.command.params.get("centre", (Quantity(0, "mm"),) * 3)
    centre = FoamApp.Vector(*(to_mm(p) for p in centre_param))
    angle = ctx.command.params.get("angle", Quantity(360.0, "deg"))
    base = _object(ctx, str(_require(ctx, "base")))
    if _occurrence_pattern(ctx, base, "circular", count=_count(ctx.command.params.get("count", 2)), angle=angle,
                           axis=axis, centre=centre):
        return
    if _pattern_ext_wanted(ctx, "circular"):
        return _ext_pattern(ctx, "circular")
    count = _count(_require(ctx, "count"))
    if count < 2:
        raise GeometryError(f"CAD.PATTERN.CIRCULAR: count must be >= 2, got {count}")

    total = to_deg(angle)
    member = _body_member(ctx, base)
    if member is not None:
        if centre.Length > 1e-9 and str(axis).upper() not in _AXES:
            raise GeometryError(
                f"{ctx.command.command_id}: a straight edge carries its own position; centre= applies with an "
                f"X, Y or Z axis"
            )
        body, original = member
        # BUG-3974/3975: about the world axis through the centre, as for a loose solid, however the Body is turned
        axis_ref = _body_world_axis(ctx, body, axis, "PolarPattern", centre)
        obj, before = _transform_feature(ctx, body, original, "PartDesign::PolarPattern", "PolarPattern")
        obj.Axis = axis_ref
        obj.Angle = total
        obj.Occurrences = count
        _finish_transform(ctx, body, obj, before)
        return

    # An edge or face carries its own position: the pattern turns about it.
    direction, point = _axis_line(ctx, axis)
    if point is not None:
        centre = point

    Draft = _draft()
    if Draft is None:
        # A full revolution must not place a copy on top of the original at 360deg.
        divisor = count if abs(total - 360.0) < 1e-9 else count - 1
        step = total / divisor
        placements = [
            FoamApp.Placement(FoamApp.Vector(), FoamApp.Rotation(direction, step * i), centre)
            for i in range(1, count)
        ]
        _pattern(ctx, placements, "CircularPattern")
        return
    obj = _draft_array(ctx, base, "CircularPattern", ArrayType="polar", Center=centre, Angle=total,
                       NumberPolar=count, Axis=direction)
    _live_array(ctx, obj, base, "CircularPattern")
    _say_overlap(ctx, base, obj, count)


def _say_overlap(ctx: HandlerContext, base, obj, count: int) -> None:
    """BUG-5194: copies turned about a centre in the body itself fall on top of it; say so."""
    one = sum(s.Volume for s in base.Shape.Solids)
    made = sum(s.Volume for s in obj.Shape.Solids)
    if one > 0.0 and made < count * one * (1.0 - 1e-6):
        ctx.warnings.append(
            f"{ctx.command.command_id}: the copies of {base.Label} overlap, so they are merged on top of each other. "
            f"Move the Centre away from the body, or pick another axis, to set them apart.")


# ---------------------------------------------------------------- surfaces


def surface_fill(ctx: HandlerContext) -> None:
    """CAD.SURFACE.FILL (6.5): build a face from a closed boundary.

    `method="filling"` builds a constrained Surface::Filling instead (SM-20,
    see `filling`); without it the legacy path below runs unchanged."""
    import Part as _Part  # noqa: PLC0415

    from . import filling  # noqa: PLC0415

    if filling.wanted(ctx):
        filling.build(ctx)
        return
    # `_require`'s own refusal, spelled out: a `_require` call would publish
    # `boundary` as required in the MCP schema, and the filling path omits it.
    if "boundary" not in ctx.command.params:
        raise input_error(GeometryError(
            f"{ctx.command.command_id} requires parameter 'boundary'; given: "
            f"{sorted(ctx.command.params)}"
        ))
    source = _object(ctx, str(ctx.command.params["boundary"]))
    if source.Shape.Faces:
        # A body with faces (an open shell, a body missing a face): the gap to
        # fill is bounded by its free edges, not by the first face's wire
        # (TI-E-004 patched an existing face instead of the missing one).
        _fill_free_loops(ctx, source)
        return
    wires = source.Shape.Wires
    if not wires:
        raise GeometryError(
            f"CAD.SURFACE.FILL: {source.Name} has no wires to fill"
        )

    index = int(ctx.command.params.get("wire", 0))
    if index >= len(wires):
        raise GeometryError(
            f"CAD.SURFACE.FILL: wire {index} does not exist; {source.Name} has "
            f"{len(wires)} wires (0-based)"
        )
    wire = wires[index]
    if not wire.isClosed():
        raise GeometryError(
            "CAD.SURFACE.FILL: the boundary wire is not closed; a fill needs a "
            "closed loop"
        )

    try:
        face = _Part.makeFilledFace(wire.Edges)
    except Exception as exc:
        raise GeometryError(
            f"CAD.SURFACE.FILL: could not fill the boundary: {exc}. Artifact 1 "
            f"records that continuity is not guaranteed on complex loops; the "
            f"fallback is a manual patch via the Surface workbench."
        ) from exc

    if face.isNull():
        raise GeometryError("CAD.SURFACE.FILL: the fill produced a null face")

    _as_feature(ctx, face, "Filled")


def _free_loops(shape) -> list:
    """The free-edge clusters of `shape`, as wires (closed or not).

    `Part.sortEdges` and `Part.Wire` may rebuild the edges, so the wires are
    compared with the body geometrically, never by `isSame`.

    A sewn shell may leave a loop's corners as separate vertices a hair apart,
    which `Part.Wire` refuses ("command not done"); the loops are then built by
    ShapeFix_FreeBounds, joining ends within the section 12.1 G0 limit
    (BUG-170)."""
    import Part as _Part  # noqa: PLC0415

    from ..prep.diagnose import _free_edges  # noqa: PLC0415
    from .surface_analysis import DEFAULT_G0_MM  # noqa: PLC0415

    free = [shape.Edges[i - 1] for i in _free_edges(shape)]
    if not free:
        return []
    try:
        return [_Part.Wire(cluster) for cluster in _Part.sortEdges(free)]
    except _Part.OCCError:
        bounds = _Part.ShapeFix.FreeBounds(shape, DEFAULT_G0_MM, False, False)
        return bounds.closedWires().Wires + bounds.openWires().Wires


def _loop_gap(a, b) -> float:
    """How far loop `a` sits from loop `b`: the worst vertex-to-loop distance."""
    return max(
        max(a.distToShape(v)[0] for v in b.Vertexes),
        max(b.distToShape(v)[0] for v in a.Vertexes),
    )


def _face_on_loop(shape, faces, wire):
    """Index in `faces` of a detached face bounded by exactly `wire`, or None.

    Detached: every edge of the face is free, so nothing is sewn to it."""
    from ..prep.diagnose import _free_edges  # noqa: PLC0415

    free = [shape.Edges[i - 1] for i in _free_edges(shape)]
    for index, face in enumerate(faces):
        if (
            len(face.Wires) == 1
            and all(any(e.isSame(f) for f in free) for e in face.Edges)
            and _loop_gap(face.OuterWire, wire) <= 1e-7
        ):
            return index
    return None


def _close_free_loops(shape, name: str) -> tuple:
    """`shape` with its free-edge loops closed: (result, solid, patches, gaps).

    The construction `_fill_free_loops` describes; `name` labels the errors."""
    import Part as _Part  # noqa: PLC0415

    if len(shape.Faces) == 1:
        face = _fill_lone_face(shape.Faces[0], name)
        return face, False, [face], []
    loops = [w for w in _free_loops(shape) if w.isClosed()]
    if not loops:
        raise GeometryError(
            f"CAD.SURFACE.FILL: {name} has no closed free-edge loop; "
            f"there is no missing face to fill"
        )

    faces = list(shape.Faces)
    limit = 0.01 * shape.BoundBox.DiagonalLength
    targets = list(range(len(loops)))
    gaps = []
    for i in range(len(loops)):
        for j in range(i + 1, len(loops)):
            if i not in targets or j not in targets:
                continue
            gap = _loop_gap(loops[i], loops[j])
            if gap > limit:
                continue
            for loose in (i, j):
                index = _face_on_loop(shape, faces, loops[loose])
                if index is not None:
                    del faces[index]
                    targets.remove(loose)
                    gaps.append(gap)
                    break

    patches = []
    for i in targets:
        wire = loops[i]
        try:
            face = _Part.Face(wire)
            if not face.isValid():
                raise ValueError("non-planar loop")
        except Exception:
            try:
                face = _Part.makeFilledFace(wire.Edges)
            except Exception as exc:
                raise GeometryError(
                    f"CAD.SURFACE.FILL: could not fill a free-edge loop of "
                    f"{name}: {exc}"
                ) from exc
        if not face.isNull():
            patches.append(face)

    sewn = _Part.Shell(faces + patches)
    sewn.sewShape()
    result = sewn
    solid = False
    if len(sewn.Shells) == 1 and len(sewn.Shells[0].Faces) == len(sewn.Faces)             and sewn.Shells[0].isClosed():
        candidate = _Part.Solid(sewn.Shells[0])
        if candidate.Volume < 0:
            candidate.reverse()
        # A closed shell of coincident faces encloses nothing: never a
        # zero-volume solid (BUG-2736).
        if candidate.isValid() and candidate.Volume > 1e-9 * sewn.BoundBox.DiagonalLength ** 3:
            result, solid = candidate, True

    return result, solid, patches, gaps


def _fill_lone_face(face, name: str):
    """One face on the outer loop of a lone face, its holes filled (BUG-2736).

    A single face has no missing face to close: its free loop is its own
    boundary, and patching that loop made a 2-face, zero-volume "solid". The
    fill of a face is the face on its outer boundary instead."""
    import Part as _Part  # noqa: PLC0415

    wire = face.OuterWire
    try:
        filled = _Part.Face(wire)
        if not filled.isValid():
            raise ValueError("non-planar loop")
    except Exception:
        try:
            filled = _Part.makeFilledFace(wire.Edges)
        except Exception as exc:
            raise GeometryError(
                f"CAD.SURFACE.FILL: could not fill the outer boundary of "
                f"{name}: {exc}"
            ) from exc
    if filled.isNull():
        raise GeometryError(f"CAD.SURFACE.FILL: the fill of {name} produced a null face")
    return filled


class FilledBody:
    """FeaturePython: `Source` with its free-edge loops closed (CAD.SURFACE.FILL).

    Parametric (plan 16.2): an upstream edit of the body recomputes the closed
    solid. A static Part::Feature kept the pre-edit envelope after a GUI pole
    edit (SM-71). The creating command computes the first shape itself, for
    its report and refusals; `execute` reuses it once, then re-closes `Source`.
    """

    def __init__(self, obj):
        obj.Proxy = self
        self.first = None

    @staticmethod
    def setup(obj, source, first):
        obj.addProperty("App::PropertyLink", "Source", "Fill", "The body whose free loops are closed")
        obj.Source = source
        FilledBody(obj).first = first

    def execute(self, obj):
        shape, self.first = getattr(self, "first", None), None
        if shape is None:
            shape = _close_free_loops(obj.Source.Shape, obj.Source.Name)[0]
        obj.Shape = shape

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        self.first = None


def _fill_free_loops(ctx: HandlerContext, source) -> None:
    """Close a faceted body's missing faces into the body itself (L5-006).

    Two kinds of opening are closed, and both end up in ONE sewn shell, made a
    solid when that shell closes:

    * a gap -- a detached face whose boundary sits a hair (within 1% of the
      body's diagonal) off the free loop it should close -- is replaced by a
      face on that loop, and the distance it moved is reported (3.8);
    * a hole -- a closed free loop with nothing opposite -- is patched with a
      face on the loop.

    The gap is closed by replacing the face rather than by sewing at the gap
    tolerance, so the distance the face moved can be reported (3.8).

    TI-E-004 filled the hole with a loose face beside the body, and a gapped
    shell came back as two unrelated faces.
    """
    result, solid, patches, gaps = _close_free_loops(source.Shape, source.Name)
    obj = _doc(ctx).addObject("Part::FeaturePython", ctx.command.params.get("name", "Filled"))
    FilledBody.setup(obj, source, result)
    _recompute(ctx, obj)
    _record(ctx, obj)
    ctx.artifacts.append(
        OperationArtifact(
            kind="fill_report",
            payload={
                "patches": len(patches),
                "gaps_closed": len(gaps),
                "max_gap_mm": max(gaps) if gaps else 0.0,
                "closed": solid or obj.Shape.isClosed(),
                "solid": solid,
            },
        )
    )
    if gaps:
        ctx.warnings.append(
            f"{len(gaps)} detached face(s) of {source.Name} were rebuilt on the "
            f"free loop they should close, moving them by up to "
            f"{max(gaps):.6g} mm (3.8)"
        )
    if not solid and len(source.Shape.Faces) > 1:
        ctx.warnings.append(
            f"{obj.Name} is still open after filling {source.Name}; free edges "
            f"remain that no face on a closed loop could close (6.5)"
        )


# --------------------------------------------------------------- assembly


def _place_axis(axis):
    """X/Y/Z, or any direction as three numbers (a list or "x, y, z" text)."""
    if isinstance(axis, str) and "," in axis:
        axis = axis.split(",")
    if isinstance(axis, (list, tuple)):
        try:
            vector = _foamcad().Vector(*(float(getattr(c, "value", c)) for c in axis))
        except (TypeError, ValueError):
            vector = None
        if len(axis) != 3 or vector is None or vector.Length < 1e-9:
            raise GeometryError(f"axis {axis!r} must be X, Y, Z or three numbers not all zero")
        return vector.normalize()
    return _axis_vector(axis)


def placed_by(ctx: HandlerContext, picked, copying=False):
    """F-2-1: the body that Move and Place put somewhere else for `picked` (`stack.carried`), the anchor of the command
    taken along. Refused when another body is made from the same original: it would move too, without a word."""
    from ..direct.stack import carried, why_not_carried, why_not_moved  # noqa: PLC0415

    params = ctx.command.params
    given = params.get("anchor") or ()
    if len(given) not in (0, 3):
        raise GeometryError("CAD.ASSEMBLY.PLACE: anchor requires three coordinates")
    body, anchor, chain = carried(picked, tuple(to_mm(c) for c in given))
    reason = "" if copying else why_not_carried(picked, body, chain) if chain else why_not_moved(picked)
    if reason:
        raise GeometryError(reason)
    if not chain:
        return picked
    params = dict(params, target=body.Name)
    if given:
        params["anchor"] = [Quantity(c, "mm") for c in anchor]
    object.__setattr__(ctx.command, "params", params)
    return body


def refuse_driven_placement(target, asked) -> None:
    """F-15-8: a move that an expression on the Placement took back is refused by that reason, not as "No change"."""
    reason = "" if target.Placement.isSame(asked, 1e-7) else driven_placement(target)
    if reason:
        raise GeometryError(reason)


def driven_placement(target) -> str:
    """The sentence that an expression sets the Placement of `target`, "" when none does."""
    driven = {str(path).lstrip("."): text for path, text in getattr(target, "ExpressionEngine", ())
              if str(path).lstrip(".").startswith("Placement")}
    if not driven:
        return ""
    return (f"{target.Label} cannot be moved there: its {', '.join(driven)} is set by an expression "
            f"({', '.join(driven.values())}). Change or remove the expression first.")


def assembly_place(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.PLACE (6.6): position a component.

    Parametric: Placement is a live property, so this is editable afterwards
    exactly as the matrix row declares.
    """
    picked = _object(ctx, str(_require(ctx, "target")))
    target = placed_by(ctx, picked)
    params = ctx.command.params
    if params.get("position") is None and params.get("rotation") is None:
        # BUG-3691: a PLACE with nothing to place committed an empty "Assembly Place" undo step (as BUG-1904 Move)
        raise input_error(GeometryError(
            f"CAD.ASSEMBLY.PLACE: no position or rotation was given for {target.Name}, so nothing would move. "
            "Pass position=[x, y, z] and/or rotation=<angle> (with axis=)."))
    if pose_as_shown(target, params, lambda name: _object(ctx, name)):
        ctx.no_change = no_change_note(ctx.command.command_id, picked)  # BUG-4232: D20, no undo step
        return
    placement = place_pose(target, params, lambda name: _object(ctx, name))
    before = RIGID if str(getattr(target, "TypeId", "")) == "App::Part" else getattr(target, "Shape", None)
    prior = ctx.revision.body_inventory.get(target.Name)
    from . import assembly_operations as AO  # noqa: PLC0415
    from .drivers import set_pose  # noqa: PLC0415 - F-12-1

    assembly, joints = AO.related(picked)
    broken, start = (AO.violated(assembly), AO.standing(assembly)) if joints else ([], None)
    set_pose(target, placement)
    if joints:
        if picked is not target:
            _recompute(ctx, picked)
        AO.hold_relations(ctx, picked, assembly, joints, broken, start)
    _recompute(ctx, target, unchanged=before)
    refuse_driven_placement(target, placement)
    _carry_volume(before, target, prior)
    if picked is not target:
        _recompute(ctx, picked)
        _record(ctx, picked, created=False)
    _record(ctx, target, created=False)


def place_pose(target, params, lookup, frame_owner=None):
    """The Placement CAD.ASSEMBLY.PLACE gives `target` for `params`; reads the model, changes nothing.

    `lookup(name)` resolves the reference object. BUG-2587: the placement preview computes the pose with this
    same function, so the preview and the commit cannot disagree on where the body goes. BUG-3679: `frame_owner`
    (a feature's PartDesign Body) is the object whose parent the Local frame is, so a typed position stays
    absolute while the Body that carries the feature moves."""
    FoamApp = _foamcad()
    from .reference_frames import placed_at_anchor
    frame_pose, anchor_local = _place_frame(target, params, lookup, frame_owner)
    position = params.get("position")
    if position is not None and len(position) != 3:
        raise GeometryError("CAD.ASSEMBLY.PLACE: position requires three coordinates")
    coordinates = (FoamApp.Vector(*(to_mm(p) for p in position))
                   if position is not None else None)
    relative = params.get('relative_rotation', False)
    if not isinstance(relative, bool):
        raise GeometryError('relative_rotation must be true or false')
    if position is None:
        from .reference_frames import anchor_in_frame, world_placement
        coordinates = anchor_in_frame(world_placement(target), frame_pose, anchor_local)
    return placed_at_anchor(
        target, frame_pose, coordinates, anchor_local,
        angle=to_deg(params["rotation"]) if "rotation" in params else None,
        axis=_place_axis(params.get("axis", "Z")), relative=relative,
        placement_type=FoamApp.Placement, rotation_type=FoamApp.Rotation)


def _place_frame(target, params, lookup, frame_owner=None):
    """The frame Placement and the target-local anchor that `place_pose` reads `params` in."""
    FoamApp = _foamcad()
    from .reference_frames import frame_placement
    frame = str(params.get("frame", "Local"))
    reference_name = params.get("reference")
    reference = lookup(str(reference_name)) if reference_name else None
    try:
        frame_pose = frame_placement(frame_owner or target, frame, reference, FoamApp.Placement,
                                     FoamApp.Vector, FoamApp.Rotation)
    except ValueError as exc:
        raise GeometryError("CAD.ASSEMBLY.PLACE: " + str(exc)) from exc
    anchor = params.get("anchor", ())
    if anchor:
        if len(anchor) != 3:
            raise GeometryError("CAD.ASSEMBLY.PLACE: anchor requires three coordinates")
        return frame_pose, FoamApp.Vector(*(to_mm(p) for p in anchor))
    return frame_pose, FoamApp.Vector()


#: BUG-4232: the Move and Place panels show a position to 4 decimals of its unit.
SHOWN_STEP = 1e-4


def pose_as_shown(target, params, lookup) -> bool:
    """BUG-4232: whether `params` place `target` where it already is, as a panel shows it: the same orientation and
    every position coordinate within half a shown step (`SHOWN_STEP` of its own unit) of the current one, in the
    same frame and anchor. An untouched panel sends the current position rounded to 4 decimals (-46.3626 for
    -46.362582); writing that moved the part by 1.8e-5 mm and committed an undo step per Enter. Any other typed
    value is at least half a step from the current one, so a real move is never rounded."""
    rotation = params.get("rotation")
    if rotation is not None and to_deg(rotation) != 0.0 and params.get("relative_rotation", False):
        return False
    pose = place_pose(target, params, lookup)
    current = target.Placement
    dot = abs(sum(a * b for a, b in zip(pose.Rotation.Q, current.Rotation.Q)))
    if dot < 1.0 - 1e-12:
        return False
    position = params.get("position")
    if position is None:
        return (pose.Base - current.Base).Length <= 1e-9
    from .reference_frames import anchor_in_frame, world_placement
    frame_pose, anchor_local = _place_frame(target, params, lookup)
    now = anchor_in_frame(world_placement(target), frame_pose, anchor_local)
    for given, value in zip(position, (now.x, now.y, now.z)):
        half_step = 0.5 * SHOWN_STEP * abs(to_mm(Quantity(1.0, given.unit)))
        if abs(to_mm(given) - value) > half_step + 1e-9:
            return False
    return True


def no_change_note(command_id, target) -> str:
    """BUG-4232: the D20 note of a Move or Place whose values are where `target` already is."""
    return (f"{command_id}: No change: {getattr(target, 'Label', target.Name)} is already at these values, so "
            f"nothing was committed. Type a new position or angle to move it.")


def _carry_volume(before, target, prior) -> None:
    """A rigid move keeps the volume: the body's signed volume from its inventory row answers for the moved
    shape, so the signature is not integrated again (BUG-2349: 1.8 s on a cold replica of the pavilion).

    Only when the moved shape is the same TShape as `before` and the row's box is `before`'s box (the row
    describes that shape, not an older one)."""
    from . import shape_memo  # noqa: PLC0415

    volume = prior.get("volume") if isinstance(prior, dict) else None
    box = prior.get("bbox") if isinstance(prior, dict) else None
    shape = getattr(target, "Shape", None)
    if volume is None or box is None or before is None or before is RIGID or shape is None:
        return
    try:
        if not shape.isPartner(before):
            return
        bb = before.BoundBox
        got = (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)
        if len(box) != 6 or any(abs(float(a) - float(b)) > 1e-5 for a, b in zip(got, box)):
            return
    except Exception:  # noqa: BLE001 - a test double or an empty shape: measured as before
        return
    # BUG-2374: the row's volume is the body's own-frame volume (revision.model.geometry_signature), which the
    # move does not change; it answers for the moved shape in its own frame
    shape_memo.remember_volume(shape_memo.in_own_frame(shape), float(volume))


#: The most a count may be: as the operation that made the feature takes (F-16-14, F-16-15).
_COUNT_LIMITS = {"NumberOfSteps": MAX_STEPS, **dict.fromkeys(
    ("Occurrences", "NumberX", "NumberY", "NumberPolar"), MAX_INSTANCES)}
#: F-16-6: the distances and angles between a pattern's copies.
_STEP_PROPERTIES = {"PartDesign::LinearPattern": ("Offset", "Length", "Offset2", "Length2"),
                    "PartDesign::PolarPattern": ("Angle", "Offset"), "ShapePattern": ("Spacing", "Spacing2")}


def set_dimension(target, prop: str, value) -> None:
    """Write one dimension of a feature (CAD.FEATURE.SET, CAD.FEATURE.EDIT); a value out of its limits is refused,
    and so is one the property would clamp (F-16-4: a length of -5 was stored as 0)."""
    import math  # noqa: PLC0415

    limit = _COUNT_LIMITS.get(prop)
    if limit is not None and value > limit:
        raise input_error(GeometryError(f"{prop} must be at most {limit}; got {value}"))
    kind = getattr(target, "TypeId", "")
    if kind == "Part::FeaturePython":
        kind = type(getattr(target, "Proxy", None)).__name__
    if prop in _STEP_PROPERTIES.get(kind, ()) and abs(value) < 1e-9:
        raise input_error(GeometryError(f"{prop} must not be zero"))
    setattr(target, prop, value)
    actual = getattr(target, prop)
    actual = float(getattr(actual, "Value", actual))
    if not math.isclose(actual, float(value), rel_tol=1e-10, abs_tol=1e-10):
        if value < 0 and actual == 0:
            raise input_error(GeometryError(f"{prop} must not be negative; got {value:g}"))
        raise GeometryError(f"{prop} refused the requested value; its bounds would clamp it")


def set_blend_size(obj, prop: str, value) -> str:
    """Write a size of a Part fillet or chamfer into its edge rows; "old -> new". Another size stays (PLAN-038 F-3-3).

    The first size takes the second along only where the two were equal, and only the edges that had the value
    shown follow. The legs of an offset-face chamfer are all made from its one offset, so they scale with it."""
    import math  # noqa: PLC0415

    from .browser import blend_side  # noqa: PLC0415

    size = to_mm(value)
    if not math.isfinite(size) or size <= 0:
        raise GeometryError(f"{prop} must be a positive length")
    side, rows = blend_side(obj, prop), [tuple(row) for row in obj.Edges]
    old = float(rows[0][side]) if rows else size
    if "OffsetFaceDistance" in obj.PropertiesList:
        obj.Edges = [(i, a * size / old, b * size / old) for i, a, b in rows]
        obj.OffsetFaceDistance = float(obj.OffsetFaceDistance.Value) * size / old
        return f"{prop} {old:g} -> {size:g} mm"
    changed = []
    for index, first, second in rows:
        if math.isclose((first, second)[side - 1], old, rel_tol=1e-9):
            if side == 2:
                second = size
            else:
                first, second = size, size if math.isclose(first, second, rel_tol=1e-9) else second
        changed.append((index, first, second))
    obj.Edges = changed
    return f"{prop} {old:g} -> {size:g} mm"


def feature_set(ctx: HandlerContext) -> None:
    """Edit one native dimension and validate its dependents in one transaction."""
    from .history import cutting, say_idle_cuts  # noqa: PLC0415

    cuts = cutting(_object(ctx, str(_require(ctx, "object"))))
    _feature_set(ctx)
    say_idle_cuts(ctx, cuts)


def _feature_set(ctx: HandlerContext) -> None:
    import math

    target = _object(ctx, str(_require(ctx, "object")))
    prop = str(_require(ctx, "property"))
    allowed = {
        "App::PropertyLength", "App::PropertyDistance", "App::PropertyAngle",
        "App::PropertyFloat", "App::PropertyInteger", "App::PropertyBool",
        "App::PropertyQuantity",
        # ISSUE-31: Part::Loft MaxDegree; out-of-range values are refused
        # below because the constraint would clamp them.
        "App::PropertyIntegerConstraint",
        # PLAN-021 A5-27: a drawing view's Scale; a value the constraint would clamp is refused below.
        "App::PropertyFloatConstraint",
    }
    from .browser import blend_side  # noqa: PLC0415
    from .drivers import refuse_driven  # noqa: PLC0415 - F-12-1
    from .replay_feature import decimal_name, widen  # noqa: PLC0415

    prop = decimal_name(target, prop)
    if blend_side(target, prop):
        set_blend_size(target, prop, _require(ctx, "value"))  # TI-B-013: a blend's size lives in its Edges list
        for obj in [target, *getattr(target, "InListRecursive", ())]:
            _recompute(ctx, obj)
            _record(ctx, obj, created=False)
        return
    from .solid_edit import set_body_limit  # noqa: PLC0415

    if set_body_limit(target, prop, _require(ctx, "value")):
        for obj in [target, *getattr(target, "InListRecursive", ())]:
            _recompute(ctx, obj)
            _record(ctx, obj, created=False)
        return
    if prop not in target.PropertiesList:
        raise GeometryError(missing_property_text(target, prop))  # BUG-3872: names where the value lives
    kind = target.getTypeIdOfProperty(prop)
    if (kind == "App::PropertyEnumeration" and prop == "Side"
            and type(getattr(target, "Proxy", None)).__name__ == "SurfaceThickenFeature"):
        # BUG-295: a legacy Thicken's Side (normal / reverse / symmetric) is editable.
        value = str(_require(ctx, "value")).strip().lower()
        choices = list(target.getEnumerationsOfProperty(prop))
        if value not in choices:
            raise input_error(GeometryError(f"Side must be one of {', '.join(choices)}; got {value!r}"))
        target.Side = value
        for obj in [target, *getattr(target, "InListRecursive", ())]:
            _recompute(ctx, obj)
            _record(ctx, obj, created=False)
        return
    if (prop in ("Walls", "WallDirection")
            and type(getattr(target, "Proxy", None)).__name__ == "SurfaceThickenFeature"):
        # T4: the boundary walls of a Thicken: Walls (normal / direction) and WallDirection (X, Y, Z or [x, y, z]).
        value = _require(ctx, "value")
        if prop == "Walls":
            value = str(value).strip().lower()
            choices = list(target.getEnumerationsOfProperty(prop))
            if value not in choices:
                raise input_error(GeometryError(f"Walls must be one of {', '.join(choices)}; got {value!r}"))
            target.Walls = value
        else:
            vector = _place_axis(value)
            target.WallDirection = vector
        for obj in [target, *getattr(target, "InListRecursive", ())]:
            _recompute(ctx, obj)
            _record(ctx, obj, created=False)
        return
    if prop == "FaceOffsets" and type(getattr(target, "Proxy", None)).__name__ == "SurfaceThickenFeature":
        # T6: the per-face offsets of a Thicken: a mapping 'Obj.FaceN' -> [offset1, offset2] (a dict or its JSON; empty clears).
        from .thicken_faces import face_offsets_from_value  # noqa: PLC0415

        if "FaceOffsets" not in target.PropertiesList:  # a Thicken saved before T6
            target.addProperty("App::PropertyString", "FaceOffsets", "Thicken",
                               "Per-face offsets: JSON {'Obj.FaceN': [offset1, offset2]} in mm; empty = none")
        target.FaceOffsets = face_offsets_from_value(_require(ctx, "value"), float(target.Tolerance.Value))
        for obj in [target, *getattr(target, "InListRecursive", ())]:
            _recompute(ctx, obj)
            _record(ctx, obj, created=False)
        return
    if (kind == "App::PropertyString" and type(getattr(target, "Proxy", None)).__name__ == "ReplayFeature"
            and target.getGroupOfProperty(prop) == "Parameters"):
        # BUG-911/1073: a text parameter of a parametric solid feature (thread size, hand...); the replay checks it.
        setattr(target, prop, str(_require(ctx, "value")))
        for obj in [target, *getattr(target, "InListRecursive", ())]:
            _recompute(ctx, obj)
            _record(ctx, obj, created=False)
        return
    if prop in ("Base", "Axis") and getattr(target, "TypeId", "") == "Part::Revolution":
        _set_revolve_axis(ctx, target, prop, _require(ctx, "value"))
        return
    if kind not in allowed:
        raise GeometryError(f"{prop} is not an editable dimension")
    if getattr(target, "getEditorMode", lambda _: 0)(prop) == 1:
        raise GeometryError(f"{prop} is read-only")
    if prop == "Scale" and getattr(target, "FcBase", ""):  # F-8-4: a drawing view that followed its base view's scale
        target.setExpression("Scale", None)
    refuse_driven(target, prop)
    value = _require(ctx, "value")
    prop = widen(target, prop, value)
    kind = target.getTypeIdOfProperty(prop)
    if kind in ("App::PropertyLength", "App::PropertyDistance"):
        value = to_mm(value)
    elif kind == "App::PropertyAngle":
        value = to_deg(value)
    elif kind == "App::PropertyQuantity":
        # Part::Thickness keeps its wall thickness in one (BUG-011).
        unit = getattr(getattr(getattr(target, prop), "Unit", None), "Type", "")
        if unit == "Length":
            value = to_mm(value)
        elif unit == "Angle":
            value = to_deg(value)
        else:
            raise GeometryError(f"{prop} is not an editable dimension ({unit or 'no'} unit)")
    elif kind == "App::PropertyBool":
        if not isinstance(value, bool):
            raise GeometryError("A Boolean property requires true or false")
    elif kind in ("App::PropertyInteger", "App::PropertyIntegerConstraint"):
        if isinstance(value, bool) or not isinstance(value, int):
            raise GeometryError("An integer property requires an integer")
    else:  # App::PropertyFloat: dimensionless, so a bare number is fine (BUG-068)
        value = to_scalar(value, bare_ok=True)
    if not math.isfinite(float(value)):
        raise GeometryError("Dimensions must be finite")
    from .bim_ops import after_size_edit, before_size_edit  # noqa: PLC0415 - imports this package's handlers

    before_size_edit(target, prop, value)
    if prop == "ShellThickness" and hasattr(target, "ShellOffsets"):
        # ISSUE-35: a closed shell's wall lives in the offsets it cuts away.
        if float(value) <= 0:
            raise GeometryError("ShellThickness must be a positive length")
        from .closed_shell import set_thickness  # noqa: PLC0415

        set_thickness(target, float(value))
    if prop == "Refine" and "RefineIntent" in target.PropertiesList:
        target.RefineIntent = False  # BUG-2478: the user's own Refine replaces the one a refine rule kept
    snapshot = _dressup_before(ctx, target)
    already = invalid_names(ctx.document, ctx) if snapshot else set()  # BUG-3870: before _dressup_after's recompute
    set_dimension(target, prop, value)
    if type(getattr(target, "Proxy", None)).__name__ == "SurfaceThickenFeature":
        # BUG-295: the creation rule (offset1 + offset2 above the tolerance) holds for edits too.
        offset1, offset2, _, tolerance = target.Proxy.values(target)
        if offset1 + offset2 <= tolerance:
            raise input_error(GeometryError(
                f"CAD.FEATURE.SET: {prop} = {float(value):g} would leave {target.Name} thinner than its "
                f"tolerance (offset1 + offset2 = {offset1 + offset2:g} mm, tolerance {tolerance:g} mm); "
                f"the edit was refused."))
    _dressup_after(ctx, target, snapshot, already)
    for obj in [target, *getattr(target, "InListRecursive", ())]:
        _recompute(ctx, obj)
        _record(ctx, obj, created=False)
    _recheck_refine(ctx, [target, *getattr(target, "InListRecursive", ())])
    if prop == "ShellThickness" and hasattr(target, "ShellOffsets"):
        _check_shell_edit(ctx, target)
    elif prop == "Value" and target.TypeId == "Part::Thickness":
        _check_thickness(target.Faces[0], target, target.Value.Value)
    after_size_edit(ctx, target, prop)


def _dressup_before(ctx: HandlerContext, target) -> dict:
    """PLAN-027 C (pull/push dress-up re-binding): the fillets/chamfers downstream of *target* and their edges,
    before a dimension edit. A Pad length edit dropped the element names a PartDesign fillet stored ("Missing edge
    link"), so CAD.FEATURE.SET refused it; CAD.SKETCH.CONSTRAINT.SET and PARAM.REGENERATE already follow them."""
    from ..param import handlers as _param  # noqa: PLC0415 - lazy: param imports cad

    doc = getattr(ctx, "document", None)
    dependents = list(getattr(target, "InListRecursive", ()) or ())
    return _param._dressup_snapshot(doc, dependents) if doc is not None and dependents else {}


def _dressup_after(ctx: HandlerContext, target, snapshot: dict, already: set = frozenset()) -> None:
    """Re-attach the dress-ups of *snapshot* the edit broke (same edges, found again by topology or geometry); one
    that cannot be found again refuses the edit, as before. *already*: the objects broken before the edit; anything
    else broken after this recompute refuses it too (BUG-3870: a Hole sketch attached to a lost face committed)."""
    if not snapshot:
        return
    from ..param import handlers as _param  # noqa: PLC0415

    doc = ctx.document
    doc.recompute()
    for followed in _param._follow_dressup_edges(doc, snapshot):
        ctx.modified.append(EntityRef("object", followed))
        ctx.warnings.append(f"{followed}: its edges were re-attached by geometry after the edit (the same "
                            f"edges, found again on the rebuilt shape)")
    lost = [name for name in snapshot if name not in already and _param._bad_state(doc.getObject(name))]
    if lost:  # the recompute above would otherwise count them as broken before this command
        raise GeometryError(f"{ctx.command.command_id}: {target.Name} broke {', '.join(lost)}: its edges could not "
                            f"be found again on the rebuilt shape. The previous revision is preserved.")
    _check_recomputed(ctx, doc, target, already)


def _set_revolve_axis(ctx: HandlerContext, target, prop: str, value) -> None:
    """BUG-2480: a revolution's axis point (Base, [x, y, z] lengths) or direction (Axis, X/Y/Z or [x, y, z]).

    A profile the new axis would cross is refused in plain words, before anything changes."""
    from .handlers import revolve_axis_base, revolve_crossing, revolve_crossing_text, revolve_direction  # noqa: PLC0415

    from .drivers import refuse_driven  # noqa: PLC0415 - F-12-1

    refuse_driven(target, prop)
    if prop == "Base":
        if not isinstance(value, (list, tuple)) or len(value) != 3:
            raise input_error(GeometryError("CAD.FEATURE.SET: Base takes a point [x, y, z] (lengths)"))
        base, axis = revolve_axis_base(value), target.Axis
    else:
        base, axis = target.Base, revolve_direction(value)
    crossing = revolve_crossing(target.Source.Shape, base, axis) if target.Source is not None else None
    if crossing is not None:
        raise input_error(GeometryError(
            "CAD.FEATURE.SET: " + revolve_crossing_text(target.Source.Name, base, axis, crossing)))
    setattr(target, prop, base if prop == "Base" else axis)
    for obj in [target, *getattr(target, "InListRecursive", ())]:
        _recompute(ctx, obj)
        _record(ctx, obj, created=False)
    _recheck_refine(ctx, [target, *getattr(target, "InListRecursive", ())])


def _recheck_refine(ctx: HandlerContext, objects) -> None:
    """BUG-252 / BUG-2478: an edit re-runs the refined booleans downstream of it, and the refine guards run only
    when a boolean is created; check them again (`handlers.recheck_refined`, shared with PARAM.REGENERATE)."""
    from .handlers import recheck_refined  # noqa: PLC0415

    recheck_refined(ctx, objects)


def _check_shell_edit(ctx: HandlerContext, target) -> None:
    """Rebuild a shell whose thickness edit lost its wall (BUG-154), at most
    twice, and refuse the edit if it is still wrong. Inside CAD.BATCH the
    rebuild is deferred to the barrier, so there is nothing to probe yet."""
    from .closed_shell import edit_probes, edit_too_near, lost_walls  # noqa: PLC0415

    if getattr(ctx, "deferred", None) is not None:
        return
    for attempt in range(3):
        bad, total = edit_probes(target)
        if bad * 10 <= total:
            opening = getattr(target, "ShellOpening", None)
            if opening is None:
                break
            lost = lost_walls(target.Base.Shape, target.Shape, opening.Source.Shape, list(opening.OpenFaces),
                              target.ShellThickness.Value, opening.Inward)
            if not lost:
                break
            raise GeometryError(  # BUG-233: the opening may take only the opened faces' wall
                f"CAD.FEATURE.SET: at ShellThickness {target.ShellThickness.Value:g} mm the opening of "
                f"{target.Name} also removed the wall behind faces {lost}; the edit was undone.")
        if attempt < 2:
            for offset in target.ShellOffsets:
                offset.touch()
            for obj in [target, *target.InListRecursive]:
                _recompute(ctx, obj)
    else:
        raise GeometryError(
            f"CAD.FEATURE.SET: {target.Name}'s wall came out missing at {bad} of {total} probe points "
            f"after three rebuilds at ShellThickness {target.ShellThickness.Value:g} mm; the edit was "
            f"undone.")
    if edit_too_near(target) is not None:  # F-2-15
        raise GeometryError(
            f"{target.Label} has no room for a {target.ShellThickness.Value:g} mm wall, so nothing was changed. "
            f"Use a smaller thickness.")


def discard_empty_sketch(ctx: HandlerContext) -> None:
    """Remove only an unused empty drawing draft, never modeled geometry."""
    obj = _object(ctx, str(_require(ctx, "object")))
    if not obj.TypeId.startswith("Sketcher::") or obj.GeometryCount or obj.ConstraintCount or obj.InList:
        raise GeometryError("Only an empty sketch without dependents can be discarded")
    name = obj.Name
    _doc(ctx).removeObject(name)
    ctx.deleted.append(EntityRef("object", name))
    ctx.revision.body_inventory.pop(name, None)


def _shown_areas(surface):
    """BUG-4736: the feature showing the areas of `surface` no Pull has used, else `surface` itself."""
    left = next((user for user in surface.InList if hasattr(user, "UsedAreas") and user.Regions == surface), None)
    return surface if left is None else _shown_areas(left)


def sync_sketch_regions(ctx: HandlerContext) -> None:
    """CAD.SKETCH.REGION.SYNC: refresh a sketch's derived pull target.

    Native Sketcher edit completion is a GUI concern, but creating or updating
    model geometry is not.  Keeping this small adapter in the CAD handler set
    gives GUI and automation one transactional path and makes an otherwise
    harmless repeated completion signal an update instead of a duplicate.
    """
    source = _object(ctx, str(_require(ctx, "source")))
    if not source.TypeId.startswith("Sketcher::"):
        raise GeometryError("CAD.SKETCH.REGION.SYNC: source must be a sketch")

    document = _doc(ctx)
    prior = {obj.Name for obj in document.Objects}
    from .sketch_surface import auto_process_sketch  # noqa: PLC0415

    if "Touched" in source.State:
        # BUG-4656: Leave Sketch syncs before the edit's closing recompute ran; the shape is still the one from
        # before the edit (empty for a new sketch), so its closed areas were not seen.
        source.recompute()
    left_out: list = []  # D3 (BUG-4663): lines that bound no closed area are named, not dropped in silence
    outcome = auto_process_sketch(document, source.Name, left_out)
    if outcome is None:
        # An incomplete sketch is a normal editing state.  It deliberately
        # commits no geometry and needs no warning modal after Draw exits.
        ctx.artifacts.append(
            OperationArtifact(kind="sketch_region_sync", payload={
                "source": source.Name, "status": "no_closed_profile", "left_out": left_out,
            })
        )
        return

    result = outcome["object"]
    _recompute(ctx, result)
    _record(ctx, result, created=result.Name not in prior)
    ctx.artifacts.append(
        OperationArtifact(kind="sketch_region_sync", payload={
            "source": source.Name,
            "result": _shown_areas(result).Name,
            "kind": outcome["kind"],
            "subelement": outcome.get("subelement"),
            "left_out": left_out,
        })
    )


from .dxf_import import DXF_IMPORT_HANDLERS  # noqa: E402  (IO-1: SKETCH.IMPORT.DXF)
from .draft_2d import DRAFT_HANDLERS  # noqa: E402  (DR-6: DRAFT.*)
from ..drawing import DRAWING_HANDLERS  # noqa: E402  (DR-1/2/3/5: DRAWING.*)
from .quality_report import QUALITY_HANDLERS  # noqa: E402  (CR-09: CAD.ANALYZE.CONTINUITY)
from .sketch_edit import SKETCH_EDIT_HANDLERS  # noqa: E402  (SK-1: trim/extend/mirror/offset/chamfer)
from .sketch_transform import SKETCH_TRANSFORM_HANDLERS  # noqa: E402  (SK-1/2: move/rotate/scale/pattern/text)
from .dxf_export import DXF_EXPORT_HANDLERS  # noqa: E402  (IO-2: SKETCH.EXPORT.DXF)
from .layout import LAYOUT_HANDLERS  # noqa: E402  (CR-07: CAD.LAYOUT.*)
from .pack_and_go import PACK_HANDLERS  # noqa: E402  (IO-5: DOC.PACK_AND_GO / DOC.REFERENCES.*)
from .draft_native import DRAFT_NATIVE_HANDLERS  # noqa: E402  (PLAN-024 4-D: DRAFT.EDIT / DRAFT.ANNOTATION_STYLE)
from .clipboard_ops import CLIPBOARD_HANDLERS  # noqa: E402  (PLAN-024 4-D: copy + paste as one op)
from .spreadsheet_ops import SPREADSHEET_HANDLERS  # noqa: E402  (PLAN-024 4-D: CAD.SPREADSHEET.*)
from .bim_native import BIM_NATIVE_HANDLERS  # noqa: E402  (PLAN-024 4-D: axes, classification, IFC dialogs)
from .sketch_auto import SKETCH_AUTO_HANDLERS  # noqa: E402  (PLAN-024 4-D: CAD.SKETCH.CONSTRAINT.AUTO)
from .material_ops import MATERIAL_HANDLERS  # noqa: E402  (PLAN-024 4-D: BUG-3186 CAD.MATERIAL.SET)
from .crossing import CROSSING_HANDLERS  # noqa: E402  (D22: CAD.CHECK.GEOMETRY)

#: Completes the V1 cad_modelling set. Merged into handlers.HANDLERS.
FEATURE_HANDLERS = {
    "CAD.SKETCH.DISCARD_EMPTY": discard_empty_sketch,
    "CAD.SKETCH.REGION.SYNC": sync_sketch_regions,
    "CAD.FEATURE.SET": feature_set,
    "CAD.POCKET": pocket,
    "CAD.HOLE": hole,
    "CAD.SWEEP": sweep,
    "CAD.LOFT": loft,
    "CAD.SHELL": shell,
    "CAD.MIRROR": mirror,
    "CAD.PATTERN.LINEAR": pattern_linear,
    "CAD.PATTERN.CIRCULAR": pattern_circular,
    "CAD.PATTERN.DRIVEN": pattern_driven,
    "CAD.SURFACE.FILL": surface_fill,
    "CAD.ASSEMBLY.PLACE": assembly_place,
    **DXF_IMPORT_HANDLERS,
    **DRAFT_HANDLERS,
    **DRAWING_HANDLERS,
    **QUALITY_HANDLERS,
    **SKETCH_EDIT_HANDLERS,
    **SKETCH_TRANSFORM_HANDLERS,
    **DXF_EXPORT_HANDLERS,
    **LAYOUT_HANDLERS,
    **PACK_HANDLERS,
    **DRAFT_NATIVE_HANDLERS,
    **CLIPBOARD_HANDLERS,
    **SPREADSHEET_HANDLERS,
    **BIM_NATIVE_HANDLERS,
    **SKETCH_AUTO_HANDLERS,
    **MATERIAL_HANDLERS,
    **CROSSING_HANDLERS,
}
