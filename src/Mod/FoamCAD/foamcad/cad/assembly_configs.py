# SPDX-License-Identifier: LGPL-2.1-or-later
"""Named assembly configurations (display states) and exploded states.

A configuration records which members of one native assembly are shown and,
optionally, where its occurrences sit. Configurations live in one JSON string
property on the assembly (``FoamCADConfigurations``), so they save, reopen and
undo with the document; the facade transaction covers every write.

Placement states never touch joints and never run the solver. The first time a
configuration with stored placements is applied, the current (assembled)
placements are kept in the same property; applying a configuration without
placements, or ``CAD.ASSEMBLY.CONFIG.APPLY`` with no name, puts every
occurrence back on exactly those placements.

An exploded view shows the solved pose plus the offsets of its ``steps``
(`shown_pose`; F-7-3): its stored positions are not used, they are old after the
next edit. A configuration saved with positions has no steps and shows them.

An applied exploded state survives recomputes (BUG-067). Assembly's execute()
re-solves on every recompute (SolveOnRecompute), so the applied placements are
stored too (``exploded``) and `ExplodedStateObserver`, installed by Init.py in
FoamCADCmd and the GUI alike, brings the kept assembled pose up to date right
after the assembly recomputes and shows the exploded one on top of it (F-7-7).
Operations that change the solved pose (`POSE_EDITS`) first collapse to the
assembled pose in their own transaction, so the edit lands on the real positions.
"""

from __future__ import annotations

import functools
import json
from ..facade.dispatch import HandlerContext
from ..facade.envelope import Quantity
from .assembly_operations import (
    _assembly,
    _consumed_operands,
    _emit,
    _helpers,
    _is_assembly,
    _is_container,
    relation_errors,
    settle,
)
from .units import UnitError, to_scalar

PROPERTY = "FoamCADConfigurations"
_OUTPUT_NO_RECOMPUTE = 8 | 16  # App::Prop_Output | Prop_NoRecompute


# ------------------------------------------------------------------ storage

def _empty() -> dict:
    return {"version": 1, "configurations": [], "active": None, "assembled": None,
            "exploded": None}


def stored(assembly) -> dict:
    """The configuration record on `assembly` (read-only; GUI and queries use it)."""
    text = getattr(assembly, PROPERTY, "") or ""
    if not text:
        return _empty()
    try:
        data = json.loads(text)
    except ValueError:
        return _empty()
    if not isinstance(data, dict) or not isinstance(data.get("configurations"), list):
        return _empty()
    return {**_empty(), **data}


def configuration_names(assembly) -> list[str]:
    return [row["name"] for row in stored(assembly)["configurations"]]


def positioned_names(assembly) -> list[str]:
    """M7 D-B055-3: the configurations that store positions (the ones Explode lines can draw)."""
    return [row["name"] for row in stored(assembly)["configurations"] if row.get("placements")]


def _touched(obj) -> bool:
    return "Touched" in (getattr(obj, "State", None) or ())


def _untouch(obj) -> None:
    purge = getattr(obj, "purgeTouched", None)
    if callable(purge):
        purge()


def _write(assembly, data: dict) -> None:
    # Storing a state is not a model change: it must not leave the assembly
    # touched, because Assembly's execute() re-solves (SolveOnRecompute) and
    # would snap an exploded pose back. A pending recompute is left alone.
    pending = _touched(assembly)
    if not hasattr(assembly, PROPERTY):
        assembly.addProperty("App::PropertyString", PROPERTY, "FoamCAD Configurations",
                             "Named display/placement states (CAD.ASSEMBLY.CONFIG.*)",
                             _OUTPUT_NO_RECOMPUTE)
    setattr(assembly, PROPERTY, json.dumps(data, sort_keys=True))
    if not pending:
        _untouch(assembly)


def rename_member(assembly, old, new) -> None:
    """PLAN-038 F-10-4: `new` stands for `old` in every stored state, at the place it has relative to it."""
    data = stored(assembly)
    was = json.dumps(data, sort_keys=True)
    offset = old.Placement.inverse().multiply(new.Placement)

    def renamed(table, value=lambda v: v):
        if table and old.Name in table:
            table[new.Name] = value(table.pop(old.Name))

    def placed(table):
        renamed(table, lambda row: pack(unpack(row).multiply(offset)))

    for row in data["configurations"]:
        for key in ("visible", "hidden", "explicit"):
            if old.Name in (row.get(key) or ()):
                row[key] = list(dict.fromkeys(new.Name if name == old.Name else name for name in row[key]))
        row["hidden"] = [name for name in row["hidden"] if name not in row["visible"]]
        placed(row.get("placements"))
        renamed(row.get("appearance"))
        for step in row.get("steps") or ():
            renamed(step.get("offsets"))
    placed(data.get("assembled"))
    placed(data.get("exploded"))
    if json.dumps(data, sort_keys=True) != was:
        _write(assembly, data)


def _find(data: dict, name: str):
    return next((row for row in data["configurations"] if row["name"] == name), None)


# -------------------------------------------------------------------- scope

def _is_assembly_group(obj) -> bool:
    type_id = getattr(obj, "TypeId", "")
    return type_id.startswith("Assembly::") and type_id.endswith("Group")


def scope(assembly) -> list:
    """Every member a configuration governs: occurrences, nested assemblies and
    containers (recursively), and the assembly's own joint/view groups."""
    result, stack = [], list(getattr(assembly, "Group", ()) or ())
    while stack:
        item = stack.pop(0)
        if item in result or getattr(item, "TypeId", "").startswith("App::Origin") or hasattr(item, "BoundInput"):
            continue  # F-21-1: a stand-in is placed by the input it shows
        result.append(item)
        if not _is_assembly_group(item) and (_is_assembly(item) or _is_container(item)):
            stack.extend(getattr(item, "Group", ()) or ())
    return result


def movable(assembly) -> list:
    """Members whose placement a configuration may store."""
    from ..facade.result_names import counted_twice  # noqa: PLC0415

    members = scope(assembly)
    return [obj for obj in members
            if hasattr(obj, "Placement") and not _is_assembly_group(obj) and not counted_twice(obj, members)
            and not getattr(obj, "isDerivedFrom", lambda *_: False)("App::DocumentObjectGroup")]


def pack(placement) -> list[float]:
    base, q = placement.Base, placement.Rotation.Q
    return [float(base.x), float(base.y), float(base.z), *(float(v) for v in q)]


def unpack(row):
    import FoamApp  # noqa: PLC0415

    return FoamApp.Placement(FoamApp.Vector(*row[:3]), FoamApp.Rotation(*row[3:7]))


def _capture_placements(assembly) -> dict:
    return {obj.Name: pack(obj.Placement) for obj in movable(assembly)}


def assembled_pose(assembly) -> dict:
    """Name -> packed solved placement: the pose kept while exploded, else where the members are. Reads only."""
    return stored(assembly).get("assembled") or _capture_placements(assembly)


def shown_pose(base: dict, row: dict) -> dict:
    """The pose configuration *row* shows on the solved pose *base*: its steps' offsets added, or its own positions."""
    from .assembly_tools import progress_placements  # noqa: PLC0415

    steps = row.get("steps")
    return {**base, **(progress_placements(base, steps, 1.0) if steps else row["placements"])}


def _renewed(assembly, snapshot: dict) -> dict:
    """*snapshot*, the kept assembled pose, solved again for the model as it is now, with the members added since.
    Solved from the snapshot, not from the exploded pose, which would lose the free directions. Moves nothing."""
    members = movable(assembly)
    before = _capture_placements(assembly)
    owners = _owners(assembly)
    watched = [obj for obj in dict.fromkeys([*members, *owners, *_joint_objects(assembly)]) if not _touched(obj)]
    _apply_placements(assembly, snapshot)
    for owner in reversed(owners):  # a sub-assembly before what holds it
        solve = getattr(owner, "solve", None)
        if callable(solve):
            solve(False)
    for member in members:  # a rigid instance's members stand where its sub-assembly has them
        source = getattr(member, "LinkedObject", None)
        parent = getattr(member, "getParentGeoFeatureGroup", lambda: None)()
        if getattr(parent, "Rigid", False) and source in getattr(getattr(parent, "LinkedObject", None), "Group", ()):
            member.Placement = source.Placement
    pose = _capture_placements(assembly)
    for name, row in pose.items():
        if name in snapshot and all(abs(a - b) < 1e-9 for a, b in zip(row, snapshot[name])):
            pose[name] = snapshot[name]  # a solve that changed nothing leaves nothing to undo
    _apply_placements(assembly, before)
    for obj in watched:
        _untouch(obj)
    return pose


def _kept_pose(assembly, data: dict) -> dict:
    """The assembled pose to go back to, or to show a view on. A file saved while exploded by a version that did not
    keep it up to date (no ``solved``) gets one solve."""
    snapshot = data.get("assembled")
    if snapshot and not data.get("solved"):
        return _renewed(assembly, snapshot)
    return snapshot or _capture_placements(assembly)


# ------------------------------------------------------------------- params

def _error(ctx, message):
    return _helpers()[0](f"{ctx.command.command_id}: {message}")


def _name(ctx, required=True) -> str | None:
    raw = ctx.command.params.get("name")
    if raw is None and not required:
        return None
    if not isinstance(raw, str) or not raw.strip():
        raise _error(ctx, "name must be a non-empty string")
    return raw.strip()


def _flag(ctx, key, default=False) -> bool:
    value = ctx.command.params.get(key, default)
    if not isinstance(value, bool):
        raise _error(ctx, f"{key} must be true or false")
    return value


def _members(ctx, assembly, names, key) -> list:
    if isinstance(names, str):
        names = [names]
    if not isinstance(names, (list, tuple)):
        raise _error(ctx, f"{key} must be a list of object names")
    governed = {obj.Name: obj for obj in scope(assembly)}
    result = []
    for name in names:
        obj = governed.get(str(name))
        if obj is None:
            raise _error(ctx, f"{name!r} in {key} is not a member of {assembly.Name}")
        if obj not in result:
            result.append(obj)
    return result


def _metadata(ctx) -> dict:
    value = ctx.command.params.get("metadata", {})
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise _error(ctx, "metadata must be an object (JSON dict)")
    try:
        return json.loads(json.dumps(value))
    except (TypeError, ValueError) as exc:
        raise _error(ctx, f"metadata is not JSON-serialisable ({exc})") from None


def _description(ctx) -> str:
    value = ctx.command.params.get("description", "")
    return "" if value is None else str(value)


def _capture_visibility(assembly, visible_objects=None) -> tuple[list, list]:
    members = scope(assembly)
    if visible_objects is None:
        from .assembly_scale import shown_unless_suppressed  # noqa: PLC0415

        shown = [obj for obj in members if shown_unless_suppressed(obj)]
    else:
        shown = set(visible_objects)
        for obj in visible_objects:  # a shown member's containers must render it
            for parent in members:
                if obj in (getattr(parent, "Group", ()) or ()) and not _is_assembly_group(parent):
                    shown.add(parent)
        shown = [obj for obj in members if obj in shown]
    return [o.Name for o in shown], [o.Name for o in members if o not in shown]


def _store(ctx, assembly, row: dict) -> dict:
    data = stored(assembly)
    existing = _find(data, row["name"])
    if existing is not None:
        if not _flag(ctx, "overwrite"):
            raise _error(ctx, f"configuration {row['name']!r} already exists on "
                              f"{assembly.Name}; pass overwrite=true to replace it")
        data["configurations"][data["configurations"].index(existing)] = row
    else:
        data["configurations"].append(row)
    _write(assembly, data)
    return data


# ------------------------------------------------- per-part states (AS-7)

#: Extra states a configuration can record beside visibility and placements.
STATE_KINDS = ("joints", "appearance")


def _joint_objects(assembly) -> list:
    """Native joints of ``assembly`` and of the sub-assemblies below it."""
    return [j for owner in _owners(assembly) for j in _group_joints(owner)]


def _owners(assembly) -> list:
    return [assembly, *[m for m in scope(assembly) if _is_assembly(m)]]


def _group_joints(owner) -> list:
    group = next((m for m in getattr(owner, "Group", ()) or ()
                  if getattr(m, "TypeId", "") == "Assembly::JointGroup"), None)
    return [j for j in getattr(group, "Group", ()) if hasattr(j, "Suppressed")]


def _appearance_objects(assembly) -> list:
    """Members and linked definitions that carry a stored colour (CAD.APPEARANCE.SET)."""
    from .assembly_operations import COLOR_PROPERTY  # noqa: PLC0415

    seen, out = set(), []
    for member in scope(assembly):
        for obj in (member, getattr(member, "LinkedObject", None)):
            if obj is not None and obj.Name not in seen and hasattr(obj, COLOR_PROPERTY):
                seen.add(obj.Name)
                out.append(obj)
    return out


def _capture_states(assembly, kinds) -> dict:
    from .assembly_operations import COLOR_PROPERTY, TRANSPARENCY_PROPERTY  # noqa: PLC0415
    from .assembly_scale import _referenced, _suppress_record  # noqa: PLC0415

    out = {}
    if "joints" in kinds:
        out["joint_states"] = {j.Name: bool(j.Suppressed) and not any(
            j.Name in (_suppress_record(part) or {}).get("joints", ()) for part in _referenced(j))
            for j in _joint_objects(assembly)}
    if "appearance" in kinds:
        out["appearance"] = {
            o.Name: {"color": [float(c) for c in tuple(getattr(o, COLOR_PROPERTY))[:3]],
                     "transparency": int(getattr(o, TRANSPARENCY_PROPERTY, 0) or 0)}
            for o in _appearance_objects(assembly)}
    return out


def _apply_states(assembly, row: dict) -> list:
    """Restore joint suppression and appearance a configuration recorded; return changed objects."""
    from .assembly_operations import (COLOR_PROPERTY, TRANSPARENCY_PROPERTY,  # noqa: PLC0415
                                      apply_appearance)
    from .assembly_scale import _referenced, is_suppressed, keep_for_restore  # noqa: PLC0415

    changed = []
    by_joint = {j.Name: j for j in _joint_objects(assembly)}
    for name, value in (row.get("joint_states") or {}).items():
        joint = by_joint.get(name)
        holder = next((part for part in _referenced(joint) if is_suppressed(part)), None) if joint is not None else None
        if holder is not None:  # F-7-10: off as long as its part is suppressed
            keep_for_restore(holder, joint=name, on=not value)
        elif joint is not None and bool(joint.Suppressed) != bool(value):
            joint.Suppressed = bool(value)
            changed.append(joint)
    by_object = {o.Name: o for o in _appearance_objects(assembly)}
    shown = []
    for name, look in (row.get("appearance") or {}).items():
        obj = by_object.get(name)
        if obj is None:
            continue
        color, transparency = tuple(look["color"]), int(look["transparency"])
        if tuple(tuple(getattr(obj, COLOR_PROPERTY))[:3]) != color                 or int(getattr(obj, TRANSPARENCY_PROPERTY, 0) or 0) != transparency:
            setattr(obj, COLOR_PROPERTY, color)
            setattr(obj, TRANSPARENCY_PROPERTY, transparency)
            changed.append(obj)
        shown.append(obj)
    if shown:
        apply_appearance(shown, force=True)
    return changed


# --------------------------------------------------------------- operations

def save_configuration(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.CONFIG.SAVE: store a named display (and placement) state."""
    params = ctx.command.params
    assembly = _assembly(ctx)
    name = _name(ctx)
    explicit = params.get("visible") is not None
    visible = _members(ctx, assembly, params["visible"], "visible") if explicit else None
    shown, hidden = _capture_visibility(assembly, visible)
    row = {"name": name, "description": _description(ctx), "visible": shown,
           "hidden": hidden, "explicit": [o.Name for o in visible] if explicit else None,
           "placements": _capture_placements(assembly) if _flag(ctx, "placements") else None,
           "metadata": _metadata(ctx)}
    kinds = params.get("states") or []
    if isinstance(kinds, str):
        kinds = [kinds]
    bad = [k for k in kinds if k not in STATE_KINDS]
    if not isinstance(kinds, (list, tuple)) or bad:
        raise _error(ctx, f"states must be a list drawn from {', '.join(STATE_KINDS)}"
                          + (f"; not {bad}" if bad else ""))
    row.update(_capture_states(assembly, kinds))
    _store(ctx, assembly, row)
    _helpers()[3](ctx, assembly, created=False)
    _emit(ctx, "config_save", assembly=assembly.Name, name=name, visible=shown,
          hidden=hidden, placements=row["placements"] is not None, states=list(kinds))


def _apply_placements(assembly, target: dict) -> list:
    moved = []
    by_name = {obj.Name: obj for obj in movable(assembly)}
    for name, row in target.items():
        obj = by_name.get(name)
        if obj is None:
            continue  # deleted since the state was stored
        if pack(obj.Placement) != [float(v) for v in row]:
            obj.Placement = unpack(row)
            moved.append(obj)
    for obj in moved:  # no recompute may re-solve this pose
        _untouch(obj)
    return moved


def _apply_visibility(assembly, row: dict) -> list:
    from .assembly_scale import is_suppressed, keep_for_restore  # noqa: PLC0415

    changed = []
    members = {obj.Name: obj for obj in scope(assembly)}

    def put(obj, value):
        if is_suppressed(obj):  # F-7-10: stays hidden until it is restored
            keep_for_restore(obj, visible=value)
        elif getattr(obj, "Visibility", value) != value:
            obj.Visibility = value
            changed.append(obj)

    for name in row["hidden"]:
        if name in members:
            put(members[name], False)
    shown = [members[name] for name in row["visible"] if name in members]
    for obj in shown:
        put(obj, True)
    if shown:
        put(assembly, True)
    explicit = set(row.get("explicit") or ())
    for obj in shown:  # CAD.VISIBILITY.SET rule: consumed operands stay hidden
        for operand in _consumed_operands(obj):
            if operand.Name not in explicit:
                put(operand, False)
    return changed


def _show(data: dict, base: dict, row: dict) -> None:
    data.update(assembled=base, exploded=shown_pose(base, row), solved=True)


def _forget(data: dict) -> None:
    data["assembled"] = data["exploded"] = None
    data.pop("solved", None)


def apply_configuration(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.CONFIG.APPLY: restore a stored state, or the assembled pose."""
    assembly = _assembly(ctx)
    pending = _touched(assembly)  # moving members touches it; see _write
    name = _name(ctx, required=False)
    data = stored(assembly)
    assembled = data.get("assembled")
    if name is None:
        if not assembled:
            raise _error(ctx, f"{assembly.Name} is already assembled; give name= to "
                              "apply a stored configuration")
        row = None
    else:
        row = _find(data, name)
        if row is None:
            known = ", ".join(repr(n) for n in configuration_names(assembly)) or "none"
            raise _error(ctx, f"no configuration {name!r} on {assembly.Name} (stored: {known})")
    target = row.get("placements") if row else None
    moved = []
    if target:
        _show(data, _kept_pose(assembly, data), row)
        moved = _apply_placements(assembly, data["exploded"])
    elif assembled:
        moved = _apply_placements(assembly, _kept_pose(assembly, data))
        _forget(data)
    changed = _apply_visibility(assembly, row) if row else []
    if row:
        before = {} if target else {owner.Name: relation_errors(owner) for owner in _owners(assembly)}
        states = _apply_states(assembly, row)
        changed += states
        for owner in () if target else _owners(assembly):  # BUG-4993; a stored pose is not solved
            joints = _group_joints(owner)
            on = [obj for obj in states if obj in joints and not obj.Suppressed]
            if on:
                moved += settle(ctx, owner, on, before[owner.Name])
    data["active"] = name
    _write(assembly, data)
    if not pending:
        _untouch(assembly)
    record = _helpers()[3]
    for obj in dict.fromkeys([*moved, *changed]):
        record(ctx, obj, created=False)
    record(ctx, assembly, created=False)
    from ..drawing.handlers import redraw_assembly  # noqa: PLC0415 - BUG-4900: drawings show the members as they are now

    redraw_assembly(ctx, assembly, moved=bool(moved))
    _emit(ctx, "config_apply", assembly=assembly.Name, name=name,
          moved=[o.Name for o in moved],
          shown=[o.Name for o in changed if getattr(o, "Visibility", False)],
          hidden=[o.Name for o in changed if not getattr(o, "Visibility", True)],
          exploded=bool(data["assembled"]), metadata=(row or {}).get("metadata", {}))


def list_configurations(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.CONFIG.LIST: report the stored configurations (read-only)."""
    assembly = _assembly(ctx)
    data = stored(assembly)
    rows = [{"name": row["name"], "description": row.get("description", ""),
             "visible": row["visible"], "hidden": row["hidden"],
             "placements": sorted(row["placements"]) if row.get("placements") else None,
             "states": [k for k, f in (("joints", "joint_states"), ("appearance", "appearance"))
                        if row.get(f)],
             "metadata": row.get("metadata", {})} for row in data["configurations"]]
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415

    ctx.artifacts.append(OperationArtifact(kind="assembly_configurations", payload={
        "assembly": assembly.Name, "active": data.get("active"),
        "exploded": bool(data.get("assembled")), "configurations": rows}))


def delete_configuration(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.CONFIG.DELETE: forget one stored configuration."""
    assembly = _assembly(ctx)
    name = _name(ctx)
    data = stored(assembly)
    row = _find(data, name)
    if row is None:
        known = ", ".join(repr(n) for n in configuration_names(assembly)) or "none"
        raise _error(ctx, f"no configuration {name!r} on {assembly.Name} (stored: {known})")
    data["configurations"].remove(row)
    if data.get("active") == name:
        data["active"] = None
    _write(assembly, data)
    from .assembly_tools import remove_lines  # noqa: PLC0415

    remove_lines(ctx, assembly, name)
    _helpers()[3](ctx, assembly, created=False)
    _emit(ctx, "config_delete", assembly=assembly.Name, name=name,
          remaining=configuration_names(assembly))


# ------------------------------------------------------------------ explode

def _vector(ctx, raw, key):
    from .units import UnitError, to_mm  # noqa: PLC0415

    if not isinstance(raw, (list, tuple)) or len(raw) != 3:
        raise _error(ctx, f"{key} must be three lengths [x, y, z]")
    try:
        return tuple(to_mm(v) for v in raw)
    except UnitError as exc:
        raise _error(ctx, f"{key}: {exc}") from None


def _local_centre(obj):
    """Bounding-box centre of `obj`'s shape in its own (unplaced) frame."""
    try:
        import Part  # noqa: PLC0415

        shape = Part.getShape(obj, "", transform=False)
        if shape is None or shape.isNull():
            return None
        return shape.BoundBox.Center
    except Exception:  # noqa: BLE001 - a member without a shape has no centre
        return None


def exploded_placements(assembly, moves=(), factor=0.0, centre=None, radial=None) -> dict:
    """Name -> packed exploded placement, from the assembled pose. Pure: reads only.

    ``moves`` is ``[(objects, (dx, dy, dz)), ...]`` in the assembly frame;
    ``radial`` (default: every movable member) moves each member away from
    ``centre`` (default: the members' common bounding-box centre) by ``factor``
    times its centre's offset from it. Moves and radial offsets add.
    BUG-3842: a grounded member stays where it is in the radial spread (it still counts for the centre), as the
    fixed part of an exploded view does; an explicit move of it is the user's and is kept.
    """
    import FoamApp  # noqa: PLC0415

    base = assembled_pose(assembly)
    members = {obj.Name: obj for obj in movable(assembly)}
    offsets = {}
    if factor:
        from .assembly_scale import is_suppressed  # noqa: PLC0415

        targets = [o for o in (radial if radial is not None else members.values()) if not is_suppressed(o)]
        fixed = grounded_names(assembly)
        centres = {}
        for obj in targets:
            local = _local_centre(obj)
            if local is not None and obj.Name in base:
                centres[obj.Name] = unpack(base[obj.Name]).multVec(local)
        if centre is None and centres:
            box = FoamApp.BoundBox()
            for point in centres.values():
                box.add(point)
            centre = box.Center
        centre = FoamApp.Vector(*centre) if centre is not None else FoamApp.Vector()
        for name, point in centres.items():
            if name in fixed:
                continue
            delta = (point - centre) * float(factor)
            offsets[name] = FoamApp.Vector(delta)
    for objects, offset in moves:
        for obj in objects:
            offsets[obj.Name] = offsets.get(obj.Name, FoamApp.Vector()) + FoamApp.Vector(*offset)
    result = {}
    for name, delta in offsets.items():
        if name in base and name in members:
            placement = unpack(base[name])
            placement.Base = placement.Base + delta
            result[name] = pack(placement)
    return result


def grounded_names(assembly) -> set:
    """BUG-3842: the Names of the members a live (not suppressed) grounded joint of the document holds."""
    document = getattr(assembly, "Document", None)
    return {getattr(getattr(joint, "ObjectToGround", None), "Name", None)
            for joint in (getattr(document, "Objects", None) or ())
            if "ObjectToGround" in (getattr(joint, "PropertiesList", None) or ())
            and getattr(joint, "ObjectToGround", None) is not None
            and not getattr(joint, "Suppressed", False)}


def explode_preview(assembly, moves=(), factor=0.0, centre=None, radial=None):
    """A PLANNED result drawing the exploded members as geometry-preview ghosts.

    Read-only: nothing in the document changes. The GUI hands the result to its
    preview overlay with ``scope`` = the moved names.
    """
    return placements_preview(assembly, exploded_placements(assembly, moves, factor, centre, radial))


def placements_preview(assembly, placements):
    """Ghost preview of members at ``name -> packed placement`` (read-only; also the step player)."""
    import Part  # noqa: PLC0415

    from ..facade.envelope import CommandResult, LifecycleState, OperationArtifact  # noqa: PLC0415
    from ..facade.preview import global_placement  # noqa: PLC0415
    from .display_cache import DisplayGeometryCache  # noqa: PLC0415

    members = {obj.Name: obj for obj in movable(assembly)}
    cache, artifacts = DisplayGeometryCache(), []
    for name, row in sorted(placements.items()):
        obj = members[name]
        shape = Part.getShape(obj, "", transform=False)
        if shape is None or shape.isNull():
            continue
        world = global_placement(obj).multiply(obj.Placement.inverse()).multiply(unpack(row))
        key, inventor = cache.encode(shape)
        artifacts.append(OperationArtifact(kind="geometry-preview", payload={
            "object": name, "inventor": inventor, "geometry_key": key,
            "placement": {"position": list(world.Base), "rotation": list(world.Rotation.Q)}}))
    return CommandResult(status=LifecycleState.PLANNED, command_id="CAD.ASSEMBLY.EXPLODE",
                         message=f"{len(artifacts)} member(s) exploded (preview)",
                         artifacts=artifacts)


def _explode_steps(base: dict, placements: dict, moves) -> list:
    """One step per explicit move, then one for any radial remainder (A8, AS-7)."""
    def offset(name):
        return [placements[name][i] - base[name][i] for i in range(3)]

    steps, taken = [], set()
    for number, (objects, _vec) in enumerate(moves, 1):
        names = [o.Name for o in objects if o.Name in placements and o.Name in base]
        taken.update(names)
        if names:
            steps.append({"label": f"Step {number}", "offsets": {n: offset(n) for n in names}})
    rest = [n for n in placements if n not in taken and n in base]
    if rest:
        steps.append({"label": f"Step {len(steps) + 1}", "offsets": {n: offset(n) for n in rest}})
    return steps


def explode(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.EXPLODE: compute exploded placements and save them as a config.

    Nothing is solved and no joint changes. The current state stays as it is
    unless ``apply=true``.
    """
    params = ctx.command.params
    assembly = _assembly(ctx)
    name = _name(ctx)
    moves = []
    for index, move in enumerate(params.get("moves") or ()):
        if not isinstance(move, dict):
            raise _error(ctx, f"moves[{index}] must be {{objects|object, offset}}")
        names = move.get("objects", move.get("object"))
        objects = _members(ctx, assembly, names if names is not None else [], f"moves[{index}]")
        if not objects:
            raise _error(ctx, f"moves[{index}] names no objects")
        unmovable = [o.Name for o in objects if o not in movable(assembly)]
        if unmovable:
            raise _error(ctx, f"moves[{index}]: {unmovable} have no placement to move")
        moves.append((objects, _vector(ctx, move.get("offset"), f"moves[{index}].offset")))
    factor = params.get("factor", 0) or 0
    try:  # dimensionless: Quantity(0.5, "ratio") or a bare number (BUG-068)
        factor = to_scalar(factor, bare_ok=True)
    except UnitError as exc:
        raise _error(ctx, f"factor: {exc}") from exc
    if isinstance(factor, bool) or not isinstance(factor, (int, float)) or factor < 0:
        raise _error(ctx, "factor must be a number >= 0 (or a Quantity with unit 'ratio')")
    centre = params.get("center")
    if centre is not None:
        centre = _vector(ctx, centre, "center")
    radial = (_members(ctx, assembly, params["objects"], "objects")
              if params.get("objects") is not None else None)
    if not moves and not factor:
        raise _error(ctx, "give moves=[{objects, offset}] and/or factor > 0")
    placements = exploded_placements(assembly, moves, float(factor), centre, radial)
    if not placements:
        raise _error(ctx, "nothing moves; the named members have no shape or offset")
    base = assembled_pose(assembly)
    shown, hidden = _capture_visibility(assembly)
    row = {"name": name, "description": _description(ctx) or "Exploded presentation state",
           "visible": shown, "hidden": hidden, "explicit": None,
           "placements": {**base, **placements}, "metadata": _metadata(ctx),
           "steps": _explode_steps(base, placements, moves)}
    _store(ctx, assembly, row)
    _helpers()[3](ctx, assembly, created=False)
    _emit(ctx, "explode", assembly=assembly.Name, name=name, moved=sorted(placements))
    if _flag(ctx, "apply"):
        apply_configuration(ctx)


# --------------------------------------------- exploded state vs. the solver

#: Operations that change an assembly's solved pose. While exploded they first
#: collapse it (same transaction, so undo is one step); see `guard`.
POSE_EDITS = frozenset({
    "CAD.ASSEMBLY.SOLVE", "CAD.ASSEMBLY.GROUND", "CAD.ASSEMBLY.PLACE",
    "CAD.ASSEMBLY.JOINT.CREATE", "CAD.ASSEMBLY.JOINT.EDIT",
    "CAD.ASSEMBLY.JOINT.REPAIR", "CAD.ASSEMBLY.JOINT.REMOVE",
    "CAD.ASSEMBLY.MATE.CREATE", "CAD.ASSEMBLY.MATEREF.APPLY", "CAD.ASSEMBLY.PATTERN",  # F-7-5
    "CAD.ASSEMBLY.DUPLICATE", "CAD.ASSEMBLY.COPY.INDEPENDENT", "CAD.ASSEMBLY.REPARENT",
    "CAD.ASSEMBLY.DRAG", "CAD.ASSEMBLY.FLEXIBLE", "CAD.ASSEMBLY.MOTION.CREATE", "CAD.ASSEMBLY.MOTION.RUN",
    "DIRECT.MOVE.BODY", "DIRECT.MOVE.COMPONENT",
})


def exploded_target(assembly) -> dict | None:
    """Name -> packed placement of the applied exploded state, or None when assembled."""
    if not getattr(assembly, PROPERTY, ""):
        return None
    data = stored(assembly)
    if not data.get("assembled"):
        return None
    if data.get("exploded"):
        return data["exploded"]
    # Stored before BUG-067: the active configuration's placements.
    row = _find(data, data["active"]) if data.get("active") else None
    target = (row or {}).get("placements")
    return {**data["assembled"], **target} if target else None


def reassert(assembly) -> list:
    """After a solve: bring the assembled pose of an exploded assembly up to date and show the exploded one on it."""
    target = exploded_target(assembly)
    if not target:
        return []
    data = stored(assembly)
    kept = data["assembled"]
    base = _renewed(assembly, kept) if _solves_on_recompute() else {**_capture_placements(assembly), **kept}
    row = _find(data, data["active"]) if data.get("active") else None
    fixed = row["placements"] if row and row.get("placements") and not row.get("steps") else ()
    shown = {}
    for name, pose in base.items():
        if name not in target or name not in kept:  # added since
            shown[name] = pose
        elif name in fixed or pose == kept[name]:
            shown[name] = target[name]
        else:
            shown[name] = [pose[i] + target[name][i] - kept[name][i] for i in range(3)] + pose[3:7]
    if base != kept or not data.get("solved"):
        data.update(assembled=base, exploded=shown, solved=True)
        _write(assembly, data)
        target = shown
    return _apply_placements(assembly, target)


def _solves_on_recompute() -> bool:
    import FoamApp  # noqa: PLC0415

    read = getattr(FoamApp, "ParamGet", None)
    return read is None or read("User parameter:BaseApp/Preferences/Mod/Assembly").GetBool("SolveOnRecompute", True)


def collapse(ctx: HandlerContext, assembly) -> list:
    """Restore the exact assembled placements of an exploded `assembly`."""
    data = stored(assembly)
    if not data.get("assembled"):
        return []
    pending = _touched(assembly)
    moved = _apply_placements(assembly, _kept_pose(assembly, data))
    _forget(data)
    data["active"] = None
    _write(assembly, data)
    if not pending:
        _untouch(assembly)
    record = _helpers()[3]
    for obj in moved:
        record(ctx, obj, created=False)
    record(ctx, assembly, created=False)
    _emit(ctx, "collapse", assembly=assembly.Name, moved=[o.Name for o in moved],
          reason=ctx.command.command_id)
    return moved


def _assemblies_for(ctx) -> list:
    params = ctx.command.params
    document = ctx.document
    found = []
    for key in ("assembly", "destination", "target", "base"):
        name = params.get(key)
        obj = document.getObject(name) if document is not None and isinstance(name, str) else None
        if obj is None:
            continue
        if key == "base" or ctx.command.command_id.startswith("DIRECT."):  # a body inside a part moves no component
            found += [o for o in exploded_for_edit(obj) if o not in found]
            continue
        owners = [obj] if _is_assembly(obj) else [
            o for o in (getattr(obj, "InListRecursive", None) or ()) if _is_assembly(o)]
        found += [o for o in owners if o not in found]
    return found


def guard(handlers: dict) -> dict:
    """`handlers` with every POSE_EDITS handler collapsing an exploded assembly first."""

    def wrap(handler):
        @functools.wraps(handler)
        def guarded(ctx: HandlerContext) -> None:
            moved = []
            exploded = [a for a in _assemblies_for(ctx) if getattr(a, PROPERTY, "")]
            if ctx.command.command_id == "CAD.ASSEMBLY.DRAG" and ctx.command.params.get("commit", False) is not True:
                return _on_assembled_pose(exploded, lambda: handler(ctx))
            for assembly in exploded:
                moved += collapse(ctx, assembly)  # no-op unless exploded
            result = handler(ctx)
            if moved and getattr(ctx, "no_change", ""):
                # A PLACE to the assembled pose finds the part already there once collapsed (BUG-4232), but the
                # collapse itself moved the parts: that is the change, committed as one undo step (BUG-067).
                ctx.no_change = ""
            return result

        return guarded

    return {op: wrap(h) if op in POSE_EDITS else h for op, h in handlers.items()}


def _on_assembled_pose(assemblies, run):
    """*run* with the assembled pose on, for a preview: the exploded one is shown again afterwards."""
    shown = [(a, _capture_placements(a), _touched(a)) for a in assemblies if exploded_target(a)]
    for assembly, _pose, _pending in shown:
        _apply_placements(assembly, _kept_pose(assembly, stored(assembly)))
    try:
        return run()
    finally:
        for assembly, pose, pending in shown:
            _apply_placements(assembly, pose)
            if not pending:
                _untouch(assembly)


def exploded_for_edit(obj) -> list:
    """ISSUE-33: exploded assemblies to collapse before `obj` enters edit mode.

    Every stock interactive tool that moves parts needs edit mode: dragging a
    part and the joint task panels need the assembly itself in edit
    (`UtilsAssembly.activeAssembly`), Std_TransformManip edits the moved
    member. Editing anything else (a sketch inside a part) moves no part and
    collapses nothing.
    """
    if obj is None:
        return []
    owners = [obj] if _is_assembly(obj) else [
        o for o in (getattr(obj, "InListRecursive", None) or ()) if _is_assembly(o)]
    return [assembly for assembly in owners
            if exploded_target(assembly) and (assembly is obj or obj in movable(assembly))]


class ExplodedStateObserver:
    """Shows the exploded pose on the new solved one right after its assembly re-solves on recompute."""

    def __init__(self):
        self._busy = False

    def slotRecomputedObject(self, obj):
        if self._busy:
            return
        try:
            if getattr(obj, "TypeId", "") != "Assembly::AssemblyObject" \
                    or not getattr(obj, PROPERTY, ""):
                return
            document = obj.Document
            # Undo/redo restore the members with the state; a restore is not a solve.
            # A replica change set carries the solved state with it (P2): no re-solve on apply.
            if getattr(document, "Transacting", False) or getattr(document, "Restoring", False)                     or getattr(document, "ApplyingChangeSet", False):
                return
        except (ReferenceError, RuntimeError, AttributeError):
            return
        self._busy = True
        try:
            reassert(obj)
        finally:
            self._busy = False


_OBSERVER = []


def install():  # pragma: no cover - application integration
    if not _OBSERVER:
        import FoamApp  # noqa: PLC0415

        _OBSERVER.append(ExplodedStateObserver())
        FoamApp.addDocumentObserver(_OBSERVER[0])
    return _OBSERVER[0]


HANDLERS = {
    "CAD.ASSEMBLY.CONFIG.SAVE": save_configuration,
    "CAD.ASSEMBLY.CONFIG.APPLY": apply_configuration,
    "CAD.ASSEMBLY.CONFIG.LIST": list_configurations,
    "CAD.ASSEMBLY.CONFIG.DELETE": delete_configuration,
    "CAD.ASSEMBLY.EXPLODE": explode,
}

__all__ = ["HANDLERS", "PROPERTY", "stored", "configuration_names", "scope", "movable",
           "pack", "unpack", "exploded_placements", "explode_preview", "save_configuration",
           "apply_configuration", "list_configurations", "delete_configuration", "explode",
           "POSE_EDITS", "exploded_target", "exploded_for_edit", "reassert", "collapse", "guard",
           "ExplodedStateObserver", "install"]
