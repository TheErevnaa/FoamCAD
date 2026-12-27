# SPDX-License-Identifier: LGPL-2.1-or-later
"""CFD domain / regions / export chain (wave D2): the solver-prep tools around the CF-4/6/8 ops.

Mesh generation is out of scope (Plan II.0). Everything here is geometry preparation or *intent*
recorded for a downstream mesher: tagged enclosure faces, thin-surface interpretations, refinement
presets, size hints. Each handler either wraps an existing operation (so its checks and its single
undo step are kept) or is a new operation built on the same helpers.

Wrapping works by running the original handler under a command whose params were completed (a
preset resolved, a tolerance estimated), through `_stage`; the Facade still owns the transaction,
so a refusal anywhere rolls the whole operation back.
"""

from __future__ import annotations

import math
from dataclasses import replace
from functools import partial

from ..cad.handlers import GeometryError, _doc, _foamcad, _object, _record, _recompute, _require
from ..cad.partdesign import world_shape
from ..cad.units import to_mm
from ..facade.dispatch import HandlerContext, document_signatures
from ..facade.envelope import EntityRef, OperationArtifact, SemanticImpact
from ..facade.params import input_error
from ..semantic.ids import new_surface_region_id
from ..semantic.names import NameTriple
from ..semantic.region import PublishIntent, SemanticRegion, SemanticRole, TopologicalEntityRef
from . import solver_hints as hints
from .extraction_workflow import _stage


def _refuse(ctx: HandlerContext, message: str):
    return input_error(GeometryError(f"{ctx.command.command_id}: {message}"))


def _with_params(ctx: HandlerContext, handler, **changes) -> None:
    """Run `handler` under this command with `changes` merged over its params ({key: None} drops)."""
    params = dict(ctx.command.params)
    for key, value in changes.items():
        if value is None:
            params.pop(key, None)
        else:
            params[key] = value
    original = ctx.command
    try:
        ctx.command = replace(original, params=params)
        handler(ctx)
    finally:
        ctx.command = original
    # round 15: the tolerance the handler ran with (an estimate here) is given to it, as a requested one would be
    from ..facade.dispatch import given_tolerance  # noqa: PLC0415

    ctx.given_tolerance_mm = max(float(getattr(ctx, "given_tolerance_mm", 0.0) or 0.0), given_tolerance(params))


# ------------------------------------------------------------ refinement presets (R4-B16)


def refinement_with_preset(ctx: HandlerContext) -> None:
    """CFD.REFINEMENT_VOLUME with `preset=`: one choice sizes the box and the intent level.

    The preset fills margin / upstream / downstream (multiples of the selection's largest extent)
    and level; an explicit `margin`, `padding`, `extend`, `flow_*` or `level` in the same call wins,
    so a preset is a starting point, never a lock.
    """
    from . import handlers as H  # noqa: PLC0415

    params = ctx.command.params
    preset = params.get("preset")
    if preset in (None, ""):
        return H.refinement_volume(ctx)
    bounds = H._bounds_of(ctx, H._targets(ctx))
    length = max(bounds.xmax - bounds.xmin, bounds.ymax - bounds.ymin, bounds.zmax - bounds.zmin)
    try:
        values = hints.preset_values(str(preset), length)
    except ValueError as exc:
        raise _refuse(ctx, str(exc)) from None
    changes: dict = {"preset": None}
    if params.get("margins"):
        raise _refuse(ctx, "give a preset or the flow-named margins, not both; a preset sizes by margin/extend")
    if params.get("margin") is None and params.get("padding") is None:
        changes["margin"] = _mm(values["margin_mm"])
    if params.get("level") is None:
        changes["level"] = values["level"]
    if values["needs_flow"]:
        if params.get("flow_axis") is None and params.get("flow_ref") is None:
            raise _refuse(ctx, f"the {values['preset']} preset follows the flow; give flow_axis (e.g. '+x') or "
                               f"flow_ref (a face or edge)")
        if params.get("extend") is None:
            changes["extend"] = {"upstream": _mm(values["upstream_mm"]),
                                 "downstream": _mm(values["downstream_mm"])}
    _with_params(ctx, H.refinement_volume, **changes)
    for artifact in reversed(ctx.artifacts):
        if artifact.kind == "refinement_volume":
            artifact.payload["preset"] = values["preset"]
            artifact.payload["preset_note"] = values["note"]
            artifact.payload["characteristic_length_mm"] = values["length_mm"]
            break


def _mm(value: float):
    from ..cad.units import Quantity  # noqa: PLC0415

    return Quantity(float(value), "mm")


# ------------------------------------------------------------ thin surfaces (R4-B15, R4-m49)


def _region_of(ctx: HandlerContext, sem_id: str):
    for known, region in ctx.regions.regions.items():
        if str(known) == sem_id:
            return region
    raise GeometryError(f"{ctx.command.command_id}: region {sem_id} vanished")


def baffle_with_options(ctx: HandlerContext) -> None:
    """CFD.BAFFLE_DEFINE with `sides` (two|one) and `thickness` (a CHT baffle)."""
    from . import handlers as H  # noqa: PLC0415

    params = ctx.command.params
    sides = str(params.get("sides", "two"))
    thickness = to_mm(params["thickness"]) if params.get("thickness") is not None else 0.0
    try:
        interpretation, note = hints.baffle_treatment(sides, thickness)
    except ValueError as exc:
        raise _refuse(ctx, str(exc)) from None
    _with_params(ctx, H.baffle_define, sides=None, thickness=None)
    for artifact in reversed(ctx.artifacts):
        if artifact.kind == "baffle":
            region = _region_of(ctx, artifact.payload["region"])
            region.downstream_interpretation = interpretation
            region.description = note
            artifact.payload.update({"sides": sides.lower(), "thickness_mm": thickness,
                                     "interpretation": interpretation})
            return
    raise GeometryError(f"{ctx.command.command_id}: the baffle was not recorded")


def _thin_surface(ctx: HandlerContext, role: SemanticRole, interpretation: str, default_name: str,
                  note: str, kind: str, extra: dict) -> None:
    """A zero-thickness surface declared with a role and its explicit interpretation (12.16)."""
    from . import handlers as H  # noqa: PLC0415

    obj = _object(ctx, str(_require(ctx, "object")))
    shape = getattr(obj, "Shape", None)
    label = ctx.command.command_id
    if shape is None or shape.isNull() or not shape.Faces:
        raise GeometryError(f"{label}: {obj.Name} has no faces to define")
    if shape.Solids:
        raise GeometryError(
            f"{label}: {obj.Name} is a solid; this is a surface the flow crosses. Pick the disc or "
            f"sheet face as a surface object (a solid fan housing is an obstacle: CFD.SUBTRACT_OBSTACLE)."
        )
    faces = ctx.command.params.get("faces")
    references = ([f"Face{int(i)}" for i in faces] if faces
                  else [f"Face{i}" for i in range(1, len(shape.Faces) + 1)])
    for reference in references:
        if not 1 <= int(reference[4:]) <= len(shape.Faces):
            raise GeometryError(f"{label}: {obj.Name} has no {reference}")
    placed = world_shape(obj).Faces
    H._check_baffle_in_fluid(ctx, obj, [placed[int(r[4:]) - 1] for r in references])
    region = SemanticRegion(
        sem_id=new_surface_region_id(),
        names=NameTriple.from_display(str(ctx.command.params.get("name", default_name))),
        role=role,
        intent=PublishIntent.PUBLISH_AS_SURFACE,
        description=note,
        downstream_interpretation=interpretation,
    )
    ctx.regions.add_region(region)
    membership = ctx.regions.membership(region.sem_id, ctx.revision.rev_id)
    signatures = document_signatures(_doc(ctx)) or {}
    for reference in references:
        ref = TopologicalEntityRef(obj.Name, reference, _doc(ctx).Name)
        membership.add(ref, signatures.get(str(ref)))
    ctx.impacts.append(SemanticImpact(
        sem_id=region.sem_id, effect="created",
        note=f"{role.value} over {len(references)} face(s) of {obj.Name}"))
    ctx.artifacts.append(OperationArtifact(kind=kind, payload={
        "object": obj.Name, "region": str(region.sem_id), "faces": references,
        "interpretation": interpretation, "area_mm2": round(sum(
            shape.Faces[int(r[4:]) - 1].Area for r in references), 6), **extra}))
    ctx.warnings.append(
        f"a {role.value.replace('_', ' ')} is a critical region: it is not remapped automatically across an "  # M7 D-B031-10
        f"edit and publication waits for its review. The numbers entered are intent for the solver, "
        f"not a boundary condition FoamCAD sets."
    )


def _num(value):
    """A dimensionless number from a bare number or a 'ratio' Quantity (Contract A.3)."""
    return None if value is None else float(getattr(value, "value", value))


def fan_surface(ctx: HandlerContext) -> None:
    """CFD.FAN_SURFACE (R4-m49): a surface declared a fan disk, with direction and pressure-rise intent."""
    params = ctx.command.params
    direction = str(params.get("direction", "normal"))
    rise = _num(params.get("pressure_rise_pa"))
    if rise is not None and float(rise) < 0.0:
        raise _refuse(ctx, f"pressure_rise_pa must not be negative, got {rise!r}; use direction='reverse' "
                           f"for flow against the face normal")
    try:
        note = hints.fan_note(direction, rise)
    except ValueError as exc:
        raise _refuse(ctx, str(exc)) from None
    _thin_surface(ctx, SemanticRole.FAN_DISK, "fan", "Fan", note, "fan_surface",
                  {"direction": direction, "pressure_rise_pa": None if rise is None else float(rise)})


def porous_jump(ctx: HandlerContext) -> None:
    """CFD.POROUS_JUMP (R4-m49): a surface declared a porous jump, with loss-coefficient intent."""
    k = _num(ctx.command.params.get("loss_coefficient"))
    if k is not None and float(k) < 0.0:
        raise _refuse(ctx, f"loss_coefficient must not be negative, got {k!r}")
    note = "porous jump" + ("" if k is None else f"; intent: loss coefficient K = {float(k):.6g}")
    _thin_surface(ctx, SemanticRole.POROUS_JUMP, "porous_jump", "Porous jump", note, "porous_jump",
                  {"loss_coefficient": None if k is None else float(k)})


# ------------------------------------------------------------ enclosure tagging (R4-m31, R4-B10)

_SIDE_NORMALS = {"-x": (-1, 0, 0), "+x": (1, 0, 0), "-y": (0, -1, 0), "+y": (0, 1, 0),
                 "-z": (0, 0, -1), "+z": (0, 0, 1)}


def _side_faces(shape, box, tolerance: float = 1e-6) -> dict[str, list[str]]:
    """The planar faces of `shape` lying on each side of the enclosure's bounding box."""
    found: dict[str, list[str]] = {side: [] for side in _SIDE_NORMALS}
    for index, face in enumerate(shape.Faces, start=1):
        if type(face.Surface).__name__ != "Plane":
            continue
        u0, u1, v0, v1 = face.ParameterRange
        normal = face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
        centre = face.CenterOfMass
        for side, direction in _SIDE_NORMALS.items():
            axis = "xyz"[[abs(c) for c in direction].index(1)]
            sign = sum(direction)
            if normal.dot(_foamcad().Vector(*direction)) < 1.0 - 1e-6:
                continue
            limit = getattr(box, axis.upper() + ("Max" if sign > 0 else "Min"))
            if abs(getattr(centre, axis) - limit) <= tolerance * max(1.0, abs(limit)):
                found[side].append(f"Face{index}")
    return found


def enclosure_with_tags(ctx: HandlerContext) -> None:
    """CFD.ENCLOSURE.BOX with `tag_faces` ({side: role}): ground / symmetry / inlet / outlet / far-field.

    Roles are geometric (where flow enters, which plane is the floor); the solver owns the boundary
    condition. One surface region per role, over every enclosure face given that role. With
    `subtract_obstacles` the faces are tagged on the fluid domain the cut produced.
    """
    from . import handlers as H  # noqa: PLC0415

    tags = ctx.command.params.get("tag_faces")
    if tags is None:
        return H.enclosure_box(ctx)
    try:
        parsed = hints.parse_face_tags(tags)
    except ValueError as exc:
        raise _refuse(ctx, str(exc)) from None
    _with_params(ctx, H.enclosure_box, tag_faces=None)
    enclosure = next((a for a in reversed(ctx.artifacts) if a.kind == "enclosure"), None)
    bounds = enclosure.payload["enclosure_bounds"] if enclosure is not None else None
    provenance = next((a for a in reversed(ctx.artifacts) if a.kind == "face_provenance"), None)
    name = provenance.payload["result"] if provenance is not None else ctx.created[-1].identifier
    obj = _object(ctx, name)
    FoamApp = _foamcad()
    shape = world_shape(obj)
    box = FoamApp.BoundBox(*bounds["min"], *bounds["max"]) if bounds else shape.BoundBox
    faces_by_side = _side_faces(shape, box)
    from ..naming.handlers import surface_create  # noqa: PLC0415

    by_role: dict[str, list[str]] = {}
    for side, role in parsed.items():
        by_role.setdefault(role, []).extend(f"{obj.Name}.{face}" for face in faces_by_side[side])
    applied = {}
    for role, members in by_role.items():
        if not members:
            continue
        _stage(ctx, "SEM.SURFACE.CREATE", {
            "name": f"{obj.Label} {role.capitalize()}", "role": role, "members": members,
            "description": "enclosure face tagged by CFD.ENCLOSURE.BOX tag_faces (geometric role)",
        }, surface_create)
        applied[role] = members
    for side, role in parsed.items():
        if not faces_by_side[side]:
            ctx.warnings.append(f"side {side} ({role}) has no planar enclosure face to tag")
    if enclosure is not None:
        enclosure.payload["tag_faces"] = dict(parsed)
        enclosure.payload["tagged"] = {role: members for role, members in applied.items()}


# ------------------------------------------------------------ rotating / porous axis pick (R4-B12)


def _axis_from_face(ctx: HandlerContext, reference: str, margin_mm: float) -> dict:
    """Zone cylinder params (axis, base, radius, height; mm) that enclose a cylindrical face."""
    FoamApp = _foamcad()
    if "." not in reference:
        raise _refuse(ctx, f"axis_from must be 'Object.FaceN' of a cylindrical face, got {reference!r}")
    name, _, sub = reference.rpartition(".")
    obj = _object(ctx, name)
    try:
        face = world_shape(obj).getElement(sub)
    except Exception:  # noqa: BLE001 - the kernel's message is not actionable
        raise _refuse(ctx, f"{reference} is not a face of {name}") from None
    kind = type(getattr(face, "Surface", None)).__name__
    if kind not in ("Cylinder", "Cone"):
        raise _refuse(ctx, f"axis_from {reference} is a {kind} face; pick a cylindrical face (a shaft, hub, "
                           f"bore or impeller barrel), whose axis becomes the zone axis")
    zone = face_zone(face, margin_mm)
    if zone is None:
        raise _refuse(ctx, f"{reference} has no radius or length to enclose")
    base, axis, radius, height = zone
    return {"axis": [axis.x, axis.y, axis.z], "base": [_mm(base.x), _mm(base.y), _mm(base.z)],
            "radius": _mm(radius), "height": _mm(height), "zone": "cylinder"}


def face_zone(face, margin_mm: float = 0.0):
    """(base, axis, radius, height; mm) of the zone cylinder around a cylindrical face (world), or None."""
    FoamApp = _foamcad()
    surface = getattr(face, "Surface", None)
    kind = type(surface).__name__
    if kind not in ("Cylinder", "Cone"):
        return None
    axis = FoamApp.Vector(surface.Axis)
    axis.normalize()
    centre = FoamApp.Vector(surface.Center)
    vertices = [v.Point for v in face.Vertexes]
    offsets = [(p - centre).dot(axis) for p in vertices] or [0.0, 0.0]
    low, high = min(offsets), max(offsets)
    radial = max(((p - centre) - axis * (p - centre).dot(axis)).Length for p in vertices) if vertices \
        else float(surface.Radius)
    radius = max(float(getattr(surface, "Radius", 0.0)), radial) + margin_mm
    if radius <= 0.0 or high - low <= 0.0:
        return None
    return centre + axis * (low - margin_mm), axis, radius, high - low + 2.0 * margin_mm


def _zone_with_axis(handler):
    def wrapped(ctx: HandlerContext) -> None:
        params = ctx.command.params
        reference = params.get("axis_from")
        if reference in (None, ""):
            return handler(ctx)
        explicit = [k for k in ("axis", "base", "radius", "height", "lengths", "position")
                    if params.get(k) is not None]
        if explicit or str(params.get("zone", "cylinder")).lower() != "cylinder":
            raise _refuse(ctx, f"axis_from sizes the whole cylinder zone; drop {explicit or ['zone']} "
                               f"or drop axis_from")
        margin = to_mm(params["zone_margin"]) if params.get("zone_margin") is not None else 0.0
        if margin < 0.0:
            raise _refuse(ctx, f"zone_margin must not be negative, got {margin} mm")
        changes = _axis_from_face(ctx, str(reference), margin)
        _with_params(ctx, handler, axis_from=None, zone_margin=None, **changes)
        ctx.warnings.append(
            f"zone axis, base, radius and height taken from {reference} (+{margin:.6g} mm); inspect the "
            f"zone before relying on it. Which volume rotates is the analyst's call: no zone is detected."
        )

    return wrapped


def rotating_with_axis(ctx: HandlerContext) -> None:
    from . import handlers as H  # noqa: PLC0415

    _zone_with_axis(H.rotating_region)(ctx)


def porous_with_axis(ctx: HandlerContext) -> None:
    from . import handlers as H  # noqa: PLC0415

    _zone_with_axis(H.porous_region)(ctx)


# ------------------------------------------------------------ CHT gap close (R4-B13)


def cht_with_gap_close(ctx: HandlerContext) -> None:
    """CFD.CHT_SPLIT with `close_gap`: gaps up to that length are closed before the faces are paired.

    The measured nearest distance between the fluid and the solid becomes the fuse tolerance (with a
    5 % margin) when it exceeds `tolerance` but not `close_gap`; the closed gap is disclosed in the
    artifact and a warning. A larger gap is not closed: the original no-contact refusal stands.
    """
    from . import handlers as H  # noqa: PLC0415

    params = ctx.command.params
    if params.get("close_gap") is None:
        return H.cht_split(ctx)
    close = to_mm(params["close_gap"])
    if close < 0.0:
        raise _refuse(ctx, f"close_gap must not be negative, got {close} mm")
    fluid = _object(ctx, str(_require(ctx, "fluid")))
    solid = _object(ctx, str(_require(ctx, "solid")))
    tolerance = to_mm(params.get("tolerance", _mm(0.001)))
    gap = float(world_shape(fluid).distToShape(world_shape(solid))[0])
    before = _volumes((fluid, solid))
    closed = None
    changes: dict = {"close_gap": None}
    if tolerance < gap <= close:
        closed = gap
        changes["tolerance"] = _mm(gap * 1.05)
    _with_params(ctx, H.cht_split, **changes)
    for artifact in reversed(ctx.artifacts):
        if artifact.kind == "cht_contact":
            artifact.payload["closed_gap_mm"] = closed
            artifact.payload["close_gap_limit_mm"] = close
            artifact.payload["measured_gap_mm"] = round(gap, 9)
            break
    if closed is not None:
        ctx.warnings.append(
            f"a {closed:.6g} mm gap between {fluid.Name} and {solid.Name} was closed (limit "
            f"{close:.6g} mm) before pairing; the interface is conformal at the closed position."
        )
        ctx.warnings.extend(volume_changes((fluid, solid), before))
    elif gap > close:
        ctx.warnings.append(
            f"the nearest distance between {fluid.Name} and {solid.Name} is {gap:.6g} mm, above close_gap "
            f"{close:.6g} mm: not closed."
        )


# ------------------------------------------------------------ share topology (R4-B14)


def _auto_bodies(ctx: HandlerContext, tolerance: float) -> list[str]:
    """Visible solid leaf bodies of the document that touch another one within `tolerance`."""
    doc = _doc(ctx)

    def free(o):  # nothing uses it, and the Parts and folders that hold it are shown too
        return getattr(o, "Visibility", True) and all(
            (p.isDerivedFrom("App::Part") or p.isDerivedFrom("App::DocumentObjectGroup"))
            and o in p.Group and free(p) for p in o.InList)

    solids = [o for o in doc.Objects
              if o.isDerivedFrom("Part::Feature") and not o.Shape.isNull() and o.Shape.Solids
              and o.Name != "SharedTopology" and free(o)]
    shapes = [world_shape(o) for o in solids]
    touching: set[str] = set()
    for i in range(len(solids)):
        for j in range(i + 1, len(solids)):
            if shapes[i].distToShape(shapes[j])[0] <= tolerance + 1e-9:
                touching.update((solids[i].Name, solids[j].Name))
    return [o.Name for o in solids if o.Name in touching]


def share_topology_auto(ctx: HandlerContext) -> None:
    """PREP.SHARE_TOPOLOGY with an automatic body list, tolerance estimate and overlap ownership.

    `bodies` absent takes every visible solid body that touches another; with `auto_tolerance` the
    fuse tolerance is estimated from the gaps between the bodies (`solver_hints.estimate_tolerance`);
    `overlap_owner` ('first' or 'last' of the listed bodies) keeps an overlap in that body and cuts it
    from the other instead of refusing.
    """
    from . import handlers as H  # noqa: PLC0415

    params = ctx.command.params
    owner = str(params.get("overlap_owner", "refuse")).lower()
    if owner not in hints.OVERLAP_OWNERS:
        raise _refuse(ctx, f"overlap_owner must be one of {', '.join(hints.OVERLAP_OWNERS)}, got {owner!r}")
    names = list(params.get("bodies") or ())
    auto_tol = bool(params.get("auto_tolerance", False))
    changes: dict = {"auto_tolerance": None, "overlap_owner": None}
    tolerance = to_mm(params.get("tolerance", _mm(0.0)))
    auto_bodies = not names
    if auto_bodies:
        reach = tolerance
        if auto_tol:  # joint gaps up to 1e-3 of the document's extent count as touching
            boxes = [world_shape(o).BoundBox for o in _doc(ctx).Objects
                     if getattr(o, "Shape", None) is not None and not o.Shape.isNull() and o.Shape.Solids]
            if boxes:
                union = boxes[0]
                for box in boxes[1:]:
                    union = union.united(box)
                reach = max(reach, 1e-3 * union.DiagonalLength)
        names = _auto_bodies(ctx, reach)
        if len(names) < 2:
            raise _refuse(ctx, f"found {len(names)} touching visible solid bodies (reach {reach:.6g} mm); name "
                               f"the bodies, or raise the tolerance / use auto_tolerance")
        changes["bodies"] = names
    objs = [_object(ctx, str(n)) for n in names]
    for obj in objs:  # fix2: a body without a shape (a Scene) is refused by name before any shape is read
        if getattr(obj, "Shape", None) is None or not obj.Shape.Solids or obj.isDerivedFrom("App::Part"):
            raise _refuse(ctx, f"{obj.Label} is not a solid body; share topology joins solid bodies only, so "
                               f"take it out of the list")
    shapes = [world_shape(o) for o in objs]
    if auto_tol:
        box = shapes[0].BoundBox
        for shape in shapes[1:]:
            box = box.united(shape.BoundBox)
        gaps = [shapes[i].distToShape(shapes[j])[0]
                for i in range(len(objs)) for j in range(i + 1, len(objs))]
        try:
            tolerance, basis = hints.estimate_tolerance(gaps, box.DiagonalLength)
        except ValueError as exc:
            raise _refuse(ctx, str(exc)) from None
        changes["tolerance"] = _mm(tolerance)
        ctx.warnings.append(f"tolerance estimated at {tolerance:.6g} mm: {basis}")
    before = _volumes(objs)
    moved = []
    if owner != "refuse":
        from ..cad.overlap import measure  # noqa: PLC0415
        from ..prep.policy import DEFAULT_TOLERANCE_MM  # noqa: PLC0415

        for i in range(len(objs)):
            for j in range(i + 1, len(objs)):
                found = measure(shapes[i], shapes[j], DEFAULT_TOLERANCE_MM, contact=False)
                if found.failed:  # BUG-4909: not known to be clear of each other
                    raise _refuse(ctx, f"{objs[i].Name} and {objs[j].Name} could not be compared for an overlap "
                                       f"({found.failed}); repair them first")
                if found.exceeds(1e-9 * min(sum(s.Volume for s in shapes[i].Solids),  # BUG-1860
                                            sum(s.Volume for s in shapes[j].Solids))):
                    keeper, cutter = hints.overlap_owner_index(owner, i, j)
                    trimmed = shapes[cutter].cut(shapes[keeper])
                    if not trimmed.Solids:
                        raise _refuse(ctx, f"{objs[keeper].Name} swallows {objs[cutter].Name}; nothing would be left")
                    H._hold(objs[cutter], trimmed)
                    _recompute(ctx, objs[cutter])
                    shapes[cutter] = world_shape(objs[cutter])
                    ctx.modified.append(EntityRef("object", objs[cutter].Name))
                    moved.append({"keeper": objs[keeper].Name, "cut": objs[cutter].Name,
                                  "overlap_mm3": None if found.volume is None else round(found.volume, 6)})
    _with_params(ctx, H.share_topology, **changes)
    for artifact in reversed(ctx.artifacts):
        if artifact.kind == "shared_topology":
            artifact.payload["overlap_owner"] = owner
            artifact.payload["overlaps_resolved"] = moved
            artifact.payload["auto_bodies"] = auto_bodies
            artifact.payload["auto_tolerance"] = auto_tol
            break
    for item in moved:
        ctx.warnings.append(
            f"overlap{'' if item['overlap_mm3'] is None else ' of %.6g mm^3' % item['overlap_mm3']} "
            f"kept in {item['keeper']} and cut from {item['cut']} "
            f"(overlap_owner={owner}); that is an ownership decision, check it is the one you meant."
        )
    ctx.warnings.extend(volume_changes(objs, before))


def _volumes(objs) -> dict:
    return {o.Name: sum(s.Volume for s in o.Shape.Solids) for o in objs}


def volume_changes(objs, before: dict, rel: float = 1e-6) -> list[str]:
    """D-B030-6: one line per body whose volume a gap close or tolerance fuse changed (a face moved to meet its
    neighbour), so the change is said, not only measured afterwards."""
    lines = []
    for o in objs:
        old, new = before.get(o.Name), sum(s.Volume for s in o.Shape.Solids)
        if old is not None and abs(new - old) > rel * max(abs(old), 1.0):
            lines.append(f"{o.Name}: a face moved to meet its neighbour; its volume went from {old:.6g} to "
                         f"{new:.6g} mm^3 ({new - old:+.6g} mm^3).")
    return lines


# ------------------------------------------------------------ subtract obstacle naming (R4-B11)

WALL_NAMING = ("none", "combined", "per_obstacle")


def subtract_with_naming(ctx: HandlerContext) -> None:
    """CFD.SUBTRACT_OBSTACLE with `name_walls`: one wall region, or one per obstacle, in the same step."""
    from . import handlers as H  # noqa: PLC0415

    params = ctx.command.params
    mode = str(params.get("name_walls", "none")).lower()
    if mode not in WALL_NAMING:
        raise _refuse(ctx, f"name_walls must be one of {', '.join(WALL_NAMING)}, got {mode!r}")
    prefix = str(params.get("wall_prefix") or "Wall")
    if mode == "none":
        if params.get("wall_prefix"):
            raise _refuse(ctx, "wall_prefix needs name_walls = combined or per_obstacle")
        return H.subtract_obstacle(ctx)
    _with_params(ctx, H.subtract_obstacle, name_walls=None, wall_prefix=None)
    record = next(a for a in reversed(ctx.artifacts) if a.kind == "face_provenance")
    result = _object(ctx, record.payload["result"])
    walls = record.payload["faces"]["wall"]
    from ..naming.handlers import surface_create  # noqa: PLC0415

    if not walls:
        ctx.warnings.append("no wall faces were classified, so no wall region was named")
        return
    groups: list[tuple[str, list[str]]] = []
    if mode == "combined" or len(record.payload["obstacles"]) == 1:
        groups.append((prefix, list(walls)))
    else:
        placed = world_shape(result).Faces
        faces = [placed[int(w[4:]) - 1] for w in walls]
        remaining = list(range(len(walls)))
        for name in record.payload["obstacles"]:
            obstacle = _object(ctx, name)
            on = H._on_skin([faces[k] for k in remaining], world_shape(obstacle).Faces)
            mine = [remaining[k] for k, flag in enumerate(on) if flag]
            if mine:
                groups.append((f"{prefix} {obstacle.Label}", [walls[k] for k in mine]))
                remaining = [k for k in remaining if k not in mine]
        if remaining:
            groups.append((f"{prefix} unassigned", [walls[k] for k in remaining]))
            ctx.warnings.append(f"{len(remaining)} wall face(s) matched no single obstacle and were grouped as "
                                f"'{prefix} unassigned'")
    for name, members in groups:
        _stage(ctx, "SEM.SURFACE.CREATE", {
            "name": name, "role": "wall", "members": [f"{result.Name}.{m}" for m in members],
            "description": f"obstacle wall named by CFD.SUBTRACT_OBSTACLE name_walls={mode}",
            # BUG-2296: the combined wall group is "the rest of the fluid body", so a thickness
            # edit that keeps the face count remaps it without review.
            **({"remainder_of": [result.Name]} if mode == "combined" else {}),
        }, surface_create)
    record.payload["wall_regions"] = [{"name": n, "faces": m} for n, m in groups]


# ------------------------------------------------------------ cap all openings (R4-B8, R4-m26)


def _plane_faces(shape, centre, normal, tolerance: float) -> list[int]:
    """1-based indexes of planar faces lying in the plane (centre, normal) and facing along `normal`."""
    found = []
    for index, face in enumerate(shape.Faces, start=1):
        if type(face.Surface).__name__ != "Plane":
            continue
        u0, u1, v0, v1 = face.ParameterRange
        n = face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
        offset = (face.CenterOfMass - centre).dot(normal)
        if abs(offset) <= tolerance and n.dot(normal) > 1.0 - 1e-6:
            found.append(index)
    return found


def cap_all_openings(ctx: HandlerContext) -> None:
    """CFD.CAP_ALL_OPENINGS (R4-B8, R4-m26): detect every opening of the walls, cap them all, extract the fluid.

    One command for a duct: CFD.DETECT_OPENINGS, then CFD.EXTRACT_INTERNAL with every proposal that can
    be capped accepted (openings that need review stay open and the extraction says so). `extension`
    grows the fluid straight out of each opening by that length (the inlet/outlet extension a solver
    wants for a developed profile); the new end faces are named, role unclassified: which opening is the
    inlet and which the outlet is the analyst's call. Proposals are accepted wholesale here only because
    this command is the explicit cap-all; DETECT_OPENINGS plus `caps_accepted` remains the picky route.

    Run again on the same walls it replaces the fluid it made (F-11-9): the regions on its faces follow, and an
    opening that has a region already gets no second one.
    """
    from . import handlers as H  # noqa: PLC0415
    from ..naming.handlers import PUBLISHED_INTENTS, surface_create  # noqa: PLC0415
    from .cuts import _unique_name  # noqa: PLC0415

    params = ctx.command.params
    extension = to_mm(params["extension"]) if params.get("extension") is not None else 0.0
    if extension < 0.0:
        raise _refuse(ctx, f"extension must not be negative, got {extension} mm")
    walls = H._targets_named(ctx, "walls")
    named = []
    for obj in walls:
        shape = H._wall_shape(obj)
        if shape is None or shape.isNull():
            raise GeometryError(f"{ctx.command.command_id}: {obj.Name} has no shape")
        named.append((obj.Name, shape))
    detection = H._detect(ctx, named)
    proposals = detection.proposals
    if not proposals:
        raise _refuse(ctx, "no opening found: the walls have no free-edge loop and no planar bore face; an "
                           "enclosed cavity needs no cap, use CFD.EXTRACT_INTERNAL")
    accept = [p["id"] for p in proposals if p["status"] == "proposed"]
    skipped = [p for p in proposals if p["status"] != "proposed"]
    if not accept:
        raise _refuse(ctx, "every proposed opening needs review (" + "; ".join(
            f"{p['id']}: {' '.join(p['reasons'])}" for p in skipped) + ")")
    extract_params = {"walls": [o.Name for o in walls], "caps_accepted": accept}
    for key in ("name", "region_name", "policy", "tolerance", "max_deviation", "leak_max_gap"):
        if params.get(key) is not None:
            extract_params[key] = params[key]
    accepted = [p for p in proposals if p["id"] in accept]
    ends: list[dict] = []
    FoamApp = _foamcad()

    def extend(name):
        fluid = _object(ctx, name)
        shape = fluid.Shape
        scale = max(shape.BoundBox.DiagonalLength, 1.0)
        prisms = []
        for p in accepted:
            centre, normal = FoamApp.Vector(*p["centre"]), FoamApp.Vector(*p["normal"])
            normal.normalize()
            indexes = _plane_faces(shape, centre, normal, 1e-6 * scale + 1e-6)
            if not indexes:
                ctx.warnings.append(f"{p['id']}: no fluid face found in the opening plane, so it was not extended")
                continue
            for index in indexes:
                prisms.append(shape.Faces[index - 1].extrude(normal * extension))
        if prisms:
            fused = shape.fuse(prisms).removeSplitter()
            if len(fused.Solids) != 1 or not fused.isValid() or fused.Volume <= shape.Volume:
                raise GeometryError(
                    f"{ctx.command.command_id}: the extension of {extension:.6g} mm did not fuse into one valid "
                    f"solid with the fluid; try a shorter extension or check the opening is a flat cap"
                )
            H._hold(fluid, fused)
            _recompute(ctx, fluid)
            ctx.modified.append(EntityRef("object", fluid.Name))

    _stage(ctx, "CFD.EXTRACT_INTERNAL", extract_params,
           partial(H.extract_internal, again=True, shaped=extend if extension > 0.0 else None))
    cavities = next(a for a in reversed(ctx.artifacts) if a.kind == "extracted_cavities").payload["cavities"]
    if len(cavities) != 1:
        ctx.warnings.append(f"{len(cavities)} fluid volumes were extracted; extension and naming use the first")
    fluid = _object(ctx, cavities[0]["object"])
    shape = fluid.Shape
    scale = max(shape.BoundBox.DiagonalLength, 1.0)
    fresh = 0
    for ordinal, p in enumerate(accepted, start=1):
        centre, normal = FoamApp.Vector(*p["centre"]), FoamApp.Vector(*p["normal"])
        normal.normalize()
        end_centre = centre + normal * extension
        indexes = _plane_faces(shape, end_centre, normal, 1e-6 * scale + 1e-6)
        if not indexes:
            continue
        name = f"Opening {ordinal}" + (" end" if extension > 0.0 else "")
        faces = [TopologicalEntityRef(fluid.Name, f"Face{i}", _doc(ctx).Name) for i in indexes]
        faces = [ref for ref in faces if not any(region.intent in PUBLISHED_INTENTS for region in
                                                 ctx.regions.regions_containing(ref, ctx.revision.rev_id))]
        if params.get("name_caps", True) and faces:
            fresh += 1
            _stage(ctx, "SEM.SURFACE.CREATE", {
                "name": _unique_name(ctx, f"{fluid.Label} {name}"), "role": "unclassified",
                "members": [f"{fluid.Name}.{ref.subelement}" for ref in faces],
                "description": f"opening {p['id']} capped by CFD.CAP_ALL_OPENINGS"
                               + (f", extended {extension:.6g} mm" if extension > 0.0 else ""),
            }, surface_create)
        ends.append({"opening": p["id"], "faces": [f"Face{i}" for i in indexes],
                     "centre_mm": [round(c, 6) for c in end_centre],
                     "area_mm2": round(sum(shape.Faces[i - 1].Area for i in indexes), 6)})
    ctx.artifacts.append(OperationArtifact(kind="cap_all_openings", payload={
        "fluid": fluid.Name, "accepted": accept, "needs_review": [p["id"] for p in skipped],
        "extension_mm": extension, "ends": ends,
    }))
    if skipped:
        ctx.warnings.append(
            f"{len(skipped)} proposed opening(s) need review and were not capped: "
            + ", ".join(p["id"] for p in skipped))
    ctx.warnings.append(
        "all proposed openings were capped by this command; their regions kept their names and roles. An extension "
        "is not re-applied if the walls change and the fluid is refreshed."
        if params.get("name_caps", True) and not fresh else
        "all proposed openings were capped by this command; the end faces are named but not classified as "
        "inlet or outlet. An extension is not re-applied if the walls change and the fluid is refreshed."
    )


# ------------------------------------------------------------ adjacency selection (R4-B19)


_NEIGHBOURS: list = [None]  # (shape, map) of the last shape: a second ring or seed on it is free (BUG-2599)


def _face_neighbours(shape) -> dict[int, set[int]]:
    """1-based face index -> indexes of the faces sharing an edge with it. Read-only to callers.

    The last shape's map is kept with the shape itself: holding it keeps its TShape alive, so `isSame` cannot match
    a different shape that reused the memory."""
    cached = _NEIGHBOURS[0]
    if cached is not None and cached[0].isSame(shape):
        return cached[1]
    by_edge: dict[int, set[int]] = {}
    for index, face in enumerate(shape.Faces, start=1):
        for edge in face.Edges:
            by_edge.setdefault(shape.findSubShape(edge)[1], set()).add(index)
    neighbours: dict[int, set[int]] = {}
    for faces in by_edge.values():
        for a in faces:
            neighbours.setdefault(a, set()).update(faces - {a})
    _NEIGHBOURS[0] = (shape, neighbours)
    return neighbours


def select_adjacent(ctx: HandlerContext) -> None:
    """SEM.SELECT_ADJACENT (R4-B19): the faces touching a region (or a face list), ring by ring. Read-only.

    `region` (a stable id) or `seed_faces` (['Object.FaceN', ...]) is the seed; faces of the same object that
    share an edge with it are ring 1, those touching ring 1 ring 2, up to `rings`. `save_as` stores the
    result as a named selection (SEM.SELECTION.SAVE) so "faces touching the inlet" can be reused.
    """
    from ..naming.handlers import _refs, _region, selection_save  # noqa: PLC0415

    params = ctx.command.params
    rings = int(params.get("rings", 1))
    if rings < 1 or rings > 20:
        raise _refuse(ctx, f"rings must be between 1 and 20, got {rings}")
    if (params.get("region") is None) == (params.get("seed_faces") is None):
        raise _refuse(ctx, "give region (a stable id) or seed_faces (['Object.FaceN', ...]), not both and not neither")
    if params.get("region") is not None:
        region = _region(ctx, params["region"])
        membership = ctx.regions.memberships.get((region.sem_id, ctx.revision.rev_id))
        seeds = [r for r in (membership.members if membership else ()) if r.subelement]
        origin = f"region {region.display_name}"
    else:
        seeds = [r for r in _refs(ctx, params["seed_faces"]) if r.subelement]
        origin = "the given faces"
    if not seeds:
        raise _refuse(ctx, f"{origin} holds no faces to start from")
    by_object: dict[str, set[int]] = {}
    for ref in seeds:
        if ref.subelement.startswith("Face"):
            by_object.setdefault(ref.object_name, set()).add(int(ref.subelement[4:]))
    rows: list[dict] = []
    for name, start in by_object.items():
        neighbours = _face_neighbours(_object(ctx, name).Shape)
        seen, frontier = set(start), set(start)
        for ring in range(1, rings + 1):
            nxt: set[int] = set()
            for face in frontier:
                nxt |= neighbours.get(face, set())
            nxt -= seen
            rows.extend({"face": f"{name}.Face{i}", "ring": ring} for i in sorted(nxt))
            seen |= nxt
            frontier = nxt
            if not frontier:
                break
    faces = [row["face"] for row in rows]
    ctx.artifacts.append(OperationArtifact(kind="adjacent_faces", payload={
        "origin": origin, "rings": rings, "count": len(faces), "faces": faces,
        "by_ring": {str(r): [row["face"] for row in rows if row["ring"] == r] for r in range(1, rings + 1)},
    }))
    if not faces:
        ctx.warnings.append(f"no face touches {origin}")
    save = params.get("save_as")
    if save and faces:
        _stage(ctx, "SEM.SELECTION.SAVE", {"name": str(save), "members": faces,
                                           "description": f"faces within {rings} ring(s) of {origin}"},
               selection_save)
        ctx.modified.append(EntityRef("selection", str(save)))  # BUG-4764: a change, so the command is no read


# ------------------------------------------------------------ size hints (R4-m56, R4-m57, R4-m55)


def size_hint(ctx: HandlerContext) -> None:
    """CFD.SIZE_HINT (R4-m56): a per-region target cell size and/or curvature resolution, as intent.

    Recorded on the region (tags `size_hint_mm:` / `curvature_points:`) and carried into the PUB.CFD_GEOMETRY
    manifest. FoamCAD does not mesh: the mesher owns the cell size, this is what the analyst asks of it.
    `clear` removes both hints.
    """
    from ..naming.handlers import _region  # noqa: PLC0415

    params = ctx.command.params
    targets = params.get("regions")
    if targets is None:
        raise _refuse(ctx, "give regions=[<stable id>, ...]")
    if isinstance(targets, str):
        targets = [targets]
    regions = [_region(ctx, t) for t in targets]
    size = to_mm(params["target_size"]) if params.get("target_size") is not None else None
    points = params.get("curvature_points")
    if params.get("clear"):
        if size is not None or points is not None:
            raise _refuse(ctx, "clear removes the hints; give no target_size / curvature_points with it")
    elif size is None and points is None:
        raise _refuse(ctx, "give target_size and/or curvature_points (or clear=True)")
    if size is not None and not size > 0.0:
        raise _refuse(ctx, f"target_size must be positive, got {size} mm")
    if points is not None and not 4 <= int(points) <= 360:
        raise _refuse(ctx, f"curvature_points (cells around a full circle) must be 4..360, got {points!r}")
    changed = []
    for region in regions:
        if params.get("clear"):
            region.tags = frozenset(t for t in region.tags
                                    if not t.startswith((hints.SIZE_TAG, hints.CURVATURE_TAG)))
        else:
            if size is not None:
                region.tags = hints.with_tag(region.tags, hints.SIZE_TAG, size)
            if points is not None:
                region.tags = hints.with_tag(region.tags, hints.CURVATURE_TAG, float(int(points)))
        ctx.impacts.append(SemanticImpact(sem_id=region.sem_id, effect="modified",
                                          note="size hint " + ("cleared" if params.get("clear") else "set")))
        changed.append({"region": str(region.sem_id), "name": region.display_name,
                        "size_hint_mm": hints.tag_value(region.tags, hints.SIZE_TAG),
                        "curvature_points": hints.tag_value(region.tags, hints.CURVATURE_TAG)})
    ctx.artifacts.append(OperationArtifact(kind="size_hints", payload={
        "regions": changed, "owner": "mesher", "note": "intent only"}))


def proximity_hints(ctx: HandlerContext) -> None:
    """CFD.PROXIMITY_HINTS (R4-m57): turn thin gaps between bodies into per-region target sizes.

    For every pair of `bodies` closer than `max_gap` (but apart), the nearest faces and the gap are
    measured; `cells_across` cells across the gap gives the target size, which is written as a size
    hint to the surface regions that contain those faces (the finest hint wins). `apply=False` only
    reports. Intent only: nothing is meshed.
    """
    params = ctx.command.params
    names = list(params.get("bodies") or ())
    if len(names) < 2 or len(set(names)) != len(names):
        raise _refuse(ctx, f"needs bodies=[two or more distinct bodies]; got {names!r}")
    max_gap = to_mm(_require(ctx, "max_gap"))
    if not max_gap > 0.0:
        raise _refuse(ctx, f"max_gap must be positive, got {max_gap} mm")
    cells = int(params.get("cells_across", 3))
    apply = bool(params.get("apply", True))
    objs = [_object(ctx, str(n)) for n in names]
    shapes = [world_shape(o) for o in objs]
    rows = []
    for i in range(len(objs)):
        for j in range(i + 1, len(objs)):
            a, b = objs[i], objs[j]
            if shapes[i].distToShape(shapes[j])[0] > max_gap:
                continue
            for fa, face_a in enumerate(shapes[i].Faces, start=1):
                for fb, face_b in enumerate(shapes[j].Faces, start=1):
                    gap = face_a.distToShape(face_b)[0]
                    if not 1e-9 < gap <= max_gap:
                        continue
                    try:
                        hint = hints.proximity_hint_mm(gap, cells)
                    except ValueError as exc:
                        raise _refuse(ctx, str(exc)) from None
                    rows.append({"a": f"{a.Name}.Face{fa}", "b": f"{b.Name}.Face{fb}",
                                 "gap_mm": round(gap, 9), "hint_mm": hint, "regions": []})
    best: dict[str, dict] = {}  # one pair per face is enough: the tightest
    for row in rows:
        for key in (row["a"], row["b"]):
            if key not in best or row["gap_mm"] < best[key]["gap_mm"]:
                best[key] = row
    keep = {id(r) for r in best.values()}
    rows = [r for r in rows if id(r) in keep]
    applied: dict[str, float] = {}
    rev = ctx.revision.rev_id
    touched = {}
    for row in rows:
        for key in (row["a"], row["b"]):
            obj_name, _, sub = key.rpartition(".")
            ref = TopologicalEntityRef(obj_name, sub, _doc(ctx).Name)
            for region in ctx.regions.regions_containing(ref, rev):
                if region.sem_id.kind.value != "surfreg":
                    continue
                if str(region.sem_id) not in row["regions"]:
                    row["regions"].append(str(region.sem_id))
                if apply:
                    merged = hints.merge_hint(hints.tag_value(region.tags, hints.SIZE_TAG), row["hint_mm"])
                    region.tags = hints.with_tag(region.tags, hints.SIZE_TAG, merged)
                    applied[str(region.sem_id)] = merged
                    touched[str(region.sem_id)] = region
    for sem_id, region in touched.items():
        ctx.impacts.append(SemanticImpact(sem_id=region.sem_id, effect="modified",
                                          note=f"proximity size hint {applied[sem_id]:.6g} mm"))
    ctx.artifacts.append(OperationArtifact(kind="proximity_hints", payload={
        "max_gap_mm": max_gap, "cells_across": cells, "pairs": rows, "applied": applied,
        "owner": "mesher", "note": "intent only: FoamCAD does not mesh"}))
    if not rows:
        ctx.warnings.append(f"no pair of faces lies within {max_gap:.6g} mm without touching")
    elif not applied and apply:
        ctx.warnings.append("gaps were measured but no surface region contains the faces, so no hint was written; "
                            "name the faces first (Name Surface)")


# ------------------------------------------------------------ export for solver (R4-B21)


def export_for_solver(ctx: HandlerContext) -> None:
    """PUB.EXPORT_FOR_SOLVER (R4-B21): validate, write the per-region geometry set and the package, in one step.

    The chain a solver hand-off needs, with one set of choices: PUB.VALIDATE_PACKAGE (recorded, never
    skipped), PUB.CFD_GEOMETRY with the chosen `preset` into `output_dir`, then (unless `package=False`)
    PUB.PUBLISH_PACKAGE (exact STEP + STL + manifest) into `output_dir/foamcad_package`, and an
    `export_for_solver.json` summary of every file. The files reach `output_dir` together, or none does; the
    summary is written last, so a refused export leaves no summary claiming success.
    """
    import json  # noqa: PLC0415
    import os  # noqa: PLC0415

    from ..publish import handlers as PH  # noqa: PLC0415
    from ..publish.cfd_geometry import cfd_geometry, replacing_set  # noqa: PLC0415

    params = ctx.command.params
    out = str(_require(ctx, "output_dir"))
    do_package = bool(params.get("package", True))
    _stage(ctx, "PUB.VALIDATE_PACKAGE", {k: params[k] for k in ("require_fluid_volume",) if k in params},
           PH.validate_package)
    verdict = next(a for a in reversed(ctx.artifacts) if a.kind == "package_validation").payload
    # W7-R-H-005: the geometry set runs the same gate, so it takes the same require_fluid_volume.
    geometry_params = {k: params[k] for k in ("preset", "units", "format", "regions", "combined",
                                              "combined_name", "deviation_mm", "require_fluid_volume")
                       if k in params}
    package_dir = os.path.join(out, "foamcad_package")
    with replacing_set(out), PH.all_or_nothing(ctx, out) as staging:
        geometry_params["output_dir"] = staging
        _stage(ctx, "PUB.CFD_GEOMETRY", geometry_params, cfd_geometry)
        if do_package:
            package_params = {"output_dir": os.path.join(staging, "foamcad_package")}
            for k in ("require_fluid_volume", "deviation_mm", "project_id"):
                if k in params:
                    package_params[k] = params[k]
            _stage(ctx, "PUB.PUBLISH_PACKAGE", package_params, PH.publish_package)
    geometry = next(a for a in reversed(ctx.artifacts) if a.kind == "cfd_geometry")
    package = next(a for a in reversed(ctx.artifacts) if a.kind == "package") if do_package else None
    summary = {
        "schema": "foamcad.export_for_solver/1",
        "revision": str(ctx.revision.rev_id),
        "validation": {"publishable": verdict["publishable"], "summary": verdict["summary"]},
        # D-B036-8: the files of the set, relative to this summary (the manifest carries no "files" list)
        "geometry_set": {"manifest": os.path.join(out, "cfd_geometry.json"),
                         "files": [row["file"] for row in geometry.payload.get("regions", {}).values()]
                         + ([geometry.payload["combined"]["file"]] if geometry.payload.get("combined") else [])},
        "package": None if package is None else {"directory": package_dir, "index": package.path},
        "note": "geometry and intent only; meshing and solver setup are downstream",
    }
    path = os.path.join(out, "export_for_solver.json")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(summary, handle, indent=2, sort_keys=True, default=str)
        handle.write("\n")
    ctx.artifacts.append(OperationArtifact(kind="export_for_solver", path=path, payload=summary))


HANDLERS = {
    "CFD.REFINEMENT_VOLUME": refinement_with_preset,
    "CFD.BAFFLE_DEFINE": baffle_with_options,
    "CFD.FAN_SURFACE": fan_surface,
    "CFD.POROUS_JUMP": porous_jump,
    "CFD.ENCLOSURE.BOX": enclosure_with_tags,
    "CFD.ROTATING_REGION": rotating_with_axis,
    "CFD.POROUS_REGION": porous_with_axis,
    "CFD.CHT_SPLIT": cht_with_gap_close,
    "PREP.SHARE_TOPOLOGY": share_topology_auto,
    "CFD.SUBTRACT_OBSTACLE": subtract_with_naming,
    "CFD.CAP_ALL_OPENINGS": cap_all_openings,
    "SEM.SELECT_ADJACENT": select_adjacent,
    "CFD.SIZE_HINT": size_hint,
    "CFD.PROXIMITY_HINTS": proximity_hints,
    "PUB.EXPORT_FOR_SOLVER": export_for_solver,
}
