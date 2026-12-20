# SPDX-License-Identifier: LGPL-2.1-or-later
"""Large-assembly handling (AS-8 / UX-0.9, Q20): lightweight, suppress and large mode.

``CAD.ASSEMBLY.LIGHTWEIGHT``       show occurrences as their bounding box instead of the full shape
``CAD.ASSEMBLY.SUPPRESS.COMPONENT`` hide occurrences and take their joints out of the solve
``CAD.ASSEMBLY.LARGE_MODE``         lightweight for every occurrence once the count exceeds a threshold,
                                    with a notice the GUI shows

The exact definition is never touched. A lightweight occurrence is an ``App::Link`` whose
``LinkedObject`` is swapped for a hidden ``Part::Feature`` holding the source's bounding box (one proxy
per distinct source, shared by every occurrence of it); the name of the exact source is stored on the
occurrence and put back by the same operation with ``enabled=false``. A proxy is a snapshot of the
source's box: it is refreshed the next time lightweight is applied to that source, not live.

Suppress hides the occurrence and sets ``Suppressed`` on the joints that reference it (the native
solver then leaves them out); only joints this operation suppressed are un-suppressed again.
"""

from __future__ import annotations

import json

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef
from .assembly_configs import _is_assembly_group
from .assembly_export import exact_key, exact_object, open_documents
from .assembly_operations import (
    _assembly,
    _emit,
    _existing_joint_group,
    _helpers,
    _is_assembly,
    _is_container,
)

EXACT_PROPERTY = "FoamCADExactSource"      # on an occurrence: name of its exact source while lightweight
SUPPRESS_PROPERTY = "FoamCADSuppressed"    # on an occurrence: JSON {"joints": [...], "was_visible": bool}
PROXY_PROPERTY = "FoamCADLightweightProxy"  # on a proxy: JSON {"source": name, "bbox": [...]}
LARGE_PROPERTY = "FoamCADLargeMode"        # on the assembly: JSON, see ``large_mode_state``
DETACH_PROPERTY = "FoamCADLightweightDetached"  # on an occurrence: JSON [[joint, 1|2], ...] (BUG-4316)
LINK_TYPE = "App::Link"
DEFAULT_THRESHOLD = 500
_OUTPUT_NO_RECOMPUTE = 8 | 16  # App::Prop_Output | Prop_NoRecompute


def _error(ctx, message):
    return _helpers()[0](f"{ctx.command.command_id}: {message}")


# ------------------------------------------------------------------ reading

def _walk(assembly) -> list:
    """Every member below *assembly* (nested assemblies and containers included), in tree order."""
    result, seen, stack = [], set(), list(getattr(assembly, "Group", ()) or ())
    stack.reverse()
    while stack:
        item = stack.pop()
        name = getattr(item, "Name", None)
        if name in seen or getattr(item, "TypeId", "").startswith("App::Origin"):
            continue
        seen.add(name)
        result.append(item)
        if not _is_assembly_group(item) and (_is_assembly(item) or _is_container(item)):
            stack.extend(reversed(list(getattr(item, "Group", ()) or ())))
    return result


def occurrences(assembly) -> list:
    """The ``App::Link`` occurrences below *assembly*, nested assemblies included."""
    return [obj for obj in _walk(assembly) if getattr(obj, "TypeId", "") == LINK_TYPE]


def exact_source_name(occurrence) -> str:
    return getattr(occurrence, EXACT_PROPERTY, "") or ""


def is_lightweight(occurrence) -> bool:
    return bool(exact_source_name(occurrence))


def _suppress_record(occurrence) -> dict | None:
    text = getattr(occurrence, SUPPRESS_PROPERTY, "") or ""
    if not text:
        return None
    try:
        record = json.loads(text)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def is_suppressed(occurrence) -> bool:
    return _suppress_record(occurrence) is not None


def summary(assembly) -> dict:
    """Counts the GUI and the Q20 harness report: occurrences, lightweight, suppressed, exact."""
    found = occurrences(assembly)
    light = sum(1 for o in found if is_lightweight(o))
    suppressed = sum(1 for o in found if is_suppressed(o))
    exact = sum(1 for o in found if not is_lightweight(o) and not is_suppressed(o))
    return {"occurrences": len(found), "lightweight": light, "suppressed": suppressed, "exact": exact}


def _empty_large() -> dict:
    return {"active": False, "threshold": DEFAULT_THRESHOLD, "count": 0, "applied": [], "notice": ""}


def large_mode_state(assembly) -> dict:
    """The large-mode record on *assembly* (read-only; the GUI shows ``notice`` from it)."""
    text = getattr(assembly, LARGE_PROPERTY, "") or ""
    if not text:
        return _empty_large()
    try:
        data = json.loads(text)
    except ValueError:
        return _empty_large()
    return {**_empty_large(), **data} if isinstance(data, dict) else _empty_large()


def large_mode_notice(assembly) -> str:
    state = large_mode_state(assembly)
    return state["notice"] if state["active"] else ""


# ------------------------------------------------------------------ writing

def _set_text(obj, prop, text, description) -> None:
    if not hasattr(obj, prop):
        obj.addProperty("App::PropertyString", prop, "FoamCAD Scale", description,
                        _OUTPUT_NO_RECOMPUTE)
    setattr(obj, prop, text)


def _quiet_text(obj, prop, text, description) -> None:
    """Store a state string without leaving *obj* touched (a state write is not a model change)."""
    pending = "Touched" in (getattr(obj, "State", None) or ())
    _set_text(obj, prop, text, description)
    purge = getattr(obj, "purgeTouched", None)
    if not pending and callable(purge):
        purge()


def _flag(ctx, key, default) -> bool:
    value = ctx.command.params.get(key, default)
    if not isinstance(value, bool):
        raise _error(ctx, f"{key} must be true or false")
    return value


def _targets(ctx, assembly) -> list:
    raw = ctx.command.params.get("targets")
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)) or not raw:
        raise _error(ctx, "requires a non-empty targets= list of occurrence names")
    members = {obj.Name: obj for obj in _walk(assembly)}
    result = []
    for name in raw:
        obj = members.get(str(name))
        if obj is None or getattr(obj, "TypeId", "") != LINK_TYPE:
            raise _error(ctx, f"{name!r} is not a direct occurrence or nested occurrence of "
                              f"{assembly.Name} (an App::Link)")
        if obj not in result:
            result.append(obj)
    return result


def _bbox_of(source) -> tuple:
    """The axis-aligned box of *source*'s own geometry, in its own frame (xmin, ymin, zmin, xmax, ...)."""
    import Part  # noqa: PLC0415

    shape = Part.getShape(source, "", needSubElement=False, transform=False)
    # The optimal box does not depend on whether the shape happens to carry a triangulation (the plain
    # BoundBox is looser on a torus until something has tessellated it).
    optimal = getattr(shape, "optimalBoundingBox", None)
    box = optimal(False, False) if callable(optimal) else shape.BoundBox
    if shape.isNull() or not box.isValid():
        raise ValueError(f"{source.Name} has no geometry to take a bounding box from")
    return (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)


def _box_shape(bbox):
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    x0, y0, z0, x1, y1, z1 = bbox
    tiny = 1e-6  # makeBox refuses a zero side: a flat part keeps a hairline box
    return Part.makeBox(max(x1 - x0, tiny), max(y1 - y0, tiny), max(z1 - z0, tiny),
                        FoamApp.Vector(x0, y0, z0))


def _proxy_record(obj) -> dict | None:
    text = getattr(obj, PROXY_PROPERTY, "") or ""
    if not text:
        return None
    try:
        record = json.loads(text)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def _proxy_for(ctx, source, cache: dict):
    """The hidden bounding-box ``Part::Feature`` standing in for *source* (created or refreshed)."""
    doc = ctx.document
    key = exact_key(doc, source)  # BUG-4367: Body of Shaft and Body of BodyLink are two sources
    if key in cache:
        return cache[key]
    try:
        bbox = [round(float(v), 9) for v in _bbox_of(source)]
    except ValueError as exc:
        raise _error(ctx, str(exc)) from None
    proxy = None
    for index in range(1, 1000):
        name = f"{source.Name}_LW" if index == 1 else f"{source.Name}_LW{index}"
        candidate = doc.getObject(name)
        record = _proxy_record(candidate) if candidate is not None else None
        if candidate is None or (record and record.get("source") == key):
            proxy, existed = candidate, candidate is not None
            proxy_name = name
            break
    if proxy is None:
        proxy = doc.addObject("Part::Feature", proxy_name)
        proxy.Label = f"{source.Label} (lightweight box)"
        ctx.created.append(EntityRef("object", proxy.Name))
        existed = False
    if not existed or (_proxy_record(proxy) or {}).get("bbox") != bbox:
        proxy.Shape = _box_shape(bbox)
        _set_text(proxy, PROXY_PROPERTY, json.dumps({"source": key, "bbox": bbox}),
                  "Source this bounding-box stand-in was made from (CAD.ASSEMBLY.LIGHTWEIGHT)")
    if hasattr(source, "Placement"):
        proxy.Placement = source.Placement
    proxy.Visibility = False
    cache[key] = proxy
    return proxy


def _modified(ctx, obj) -> None:
    ctx.modified.append(EntityRef("object", obj.Name))


def _all_joints(assembly) -> list:
    """Every joint of *assembly* and its sub-assemblies, once."""
    return list({id(j): j for joints in _joint_index(assembly).values() for j in joints}.values())


def _sides(joint, occurrence) -> list:
    """BUG-4316: the connectors (1, 2) of *joint* that take their placement from *occurrence*'s own elements."""
    sides = []
    for index in (1, 2):
        ref = getattr(joint, f"Reference{index}", None)
        if not isinstance(ref, (tuple, list)) or not ref:
            continue
        subs = ref[1] if len(ref) > 1 and isinstance(ref[1], (tuple, list)) else ()
        if ref[0] is occurrence or any(str(s).startswith(occurrence.Name + ".") for s in subs):
            sides.append(index)
    return sides


def _measuring_joint(occurrence, joints):
    """BUG-4316: a Distance joint on *occurrence*: the native solver reads the type of its picked elements from the
    linked shape itself, which a bounding box does not have, so the occurrence cannot stand in as a box."""
    return next((j for j in joints if getattr(j, "JointType", "") == "Distance" and _sides(j, occurrence)), None)


def _is_element(sub) -> bool:
    last = str(sub).rsplit(".", 1)[-1]
    return any(last.startswith(kind) and last[len(kind):].isdigit() for kind in ("Face", "Edge", "Vertex"))


def _objects_only(obj, prop) -> bool:
    """BUG-4555: a plain link list (an assembly's Group) holds objects, never (object, elements) pairs. Reading it for
    every occurrence built the whole Group list once per occurrence: Lightweight on 1,000 occurrences took 2.3 s in
    one GUI turn, about 1 M pair tests, almost all of it the assembly's own Group."""
    try:
        return str(obj.getTypeIdOfProperty(prop)).startswith("App::PropertyLinkList")
    except Exception:  # noqa: BLE001 - no type to go by: read it
        return False


def _element_users(occurrence, joints) -> list:
    """BUG-4384: objects other than joints (a drawing dimension's References3D on A1_alt's Shaft) that name an edge,
    face or vertex of *occurrence*. A box has none of those, so the swap broke them and the whole change rolled
    back with "broke N dependent object(s)"; the occurrence is refused (and large mode leaves it exact) instead."""
    skip = {id(j) for j in joints}
    users = []
    for obj in getattr(occurrence, "InList", None) or ():
        if id(obj) in skip:
            continue
        for prop in getattr(obj, "PropertiesList", None) or ():
            if _objects_only(obj, prop):
                continue
            try:
                value = getattr(obj, prop)
            except Exception:  # noqa: BLE001 - a property that cannot be read names nothing
                continue
            pairs = value if isinstance(value, list) else [value]
            if any(isinstance(pair, tuple) and len(pair) == 2 and pair[0] is occurrence
                   and any(_is_element(s) for s in ((pair[1],) if isinstance(pair[1], str) else pair[1] or ()))
                   for pair in pairs):
                users.append(obj)
                break
    return users


def _detach(ctx, occurrence, joints) -> None:
    """BUG-4316: the box has 6 faces, so a joint that names Face9 of the exact shape broke ("Shape index 9 out of
    bound 6"). Its connector keeps the placement it took from the exact shape (``DetachN``, the native "do not
    recompute PlacementN") while the occurrence is lightweight; only connectors detached here are given back."""
    detached = []
    for joint in joints:
        for index in _sides(joint, occurrence):
            prop = f"Detach{index}"
            if hasattr(joint, prop) and not getattr(joint, prop):
                setattr(joint, prop, True)
                detached.append([joint.Name, index])
                _modified(ctx, joint)
    if detached:
        _set_text(occurrence, DETACH_PROPERTY, json.dumps(detached),
                  "Joint connectors held at the exact shape's placement while this occurrence is lightweight")


def _reattach(ctx, occurrence) -> None:
    try:
        detached = json.loads(getattr(occurrence, DETACH_PROPERTY, "") or "[]")
    except ValueError:
        detached = []
    for name, index in detached:
        joint = ctx.document.getObject(name)
        if joint is not None and hasattr(joint, f"Detach{index}"):
            setattr(joint, f"Detach{index}", False)
            _modified(ctx, joint)
    if detached:
        setattr(occurrence, DETACH_PROPERTY, "")


def _set_lightweight(ctx, occurrence, enabled: bool, cache: dict, joints=()) -> bool:
    """Swap one occurrence; False when it was already in the requested state."""
    if enabled == is_lightweight(occurrence):
        return False
    if enabled:
        source = getattr(occurrence, "LinkedObject", None)
        if source is None:
            raise _error(ctx, f"{occurrence.Name} has no linked definition to represent")
        measuring = _measuring_joint(occurrence, joints)
        if measuring is not None:
            raise _error(ctx, f"{occurrence.Name} cannot be shown as a lightweight box: its Distance joint "
                              f"{measuring.Label} measures from the part's own faces, which a box does not have. "
                              f"Keep {occurrence.Name} exact, or suppress that joint first")
        users = _element_users(occurrence, joints)
        if users:
            names = ", ".join(getattr(o, "Label", o.Name) for o in users[:3])
            more = f" and {len(users) - 3} more" if len(users) > 3 else ""
            raise _error(ctx, f"{occurrence.Name} cannot be shown as a lightweight box: {names}{more} "
                              f"refer{'s' if len(users) == 1 else ''} to its own edges, faces or vertices, "
                              f"which a box does not have. Keep {occurrence.Name} exact")
        proxy = _proxy_for(ctx, source, cache)
        _detach(ctx, occurrence, joints)
        occurrence.LinkedObject = proxy
        _set_text(occurrence, EXACT_PROPERTY, exact_key(ctx.document, source),
                  "Exact definition kept while this occurrence is lightweight")
    else:
        key = exact_source_name(occurrence)
        source = exact_object(ctx.document, key)
        if source is None:
            doc_name, qualified, name = key.rpartition("#")
            where = "the document"
            if qualified:
                is_open = any(d.Name == doc_name for d in open_documents())
                where = f"its part document {doc_name}" + ("" if is_open else ", which is not open")
            raise _error(ctx, f"the exact definition {name!r} of {occurrence.Name} no longer "
                              f"exists in {where}, so it cannot be restored")
        proxy = getattr(occurrence, "LinkedObject", None)
        occurrence.LinkedObject = source
        setattr(occurrence, EXACT_PROPERTY, "")
        _reattach(ctx, occurrence)
        if proxy is not None and _proxy_record(proxy) is not None:
            cache[proxy.Name] = proxy
    _modified(ctx, occurrence)
    return True


def _drop_unused_proxies(ctx, proxies) -> None:
    """BUG-4387: Exact left every hidden "(lightweight box)" stand-in in the document and tree. A box no occurrence
    links any more is removed in the same undo step (Lightweight makes a fresh one when it is needed again)."""
    doc = ctx.document
    for proxy in proxies:
        if any(getattr(obj, "LinkedObject", None) is proxy for obj in doc.Objects):
            continue
        name = proxy.Name
        doc.removeObject(name)
        ctx.deleted.append(EntityRef("object", name))


def _lost_references(joints) -> list:
    """BUG-4384: joints whose first picked element is already marked lost ("?Face9": the part no longer has the
    face the reference was made on). A1_alt was saved that way; the native joint fails such a joint on its next
    recompute ("Broken link in: Reference1"), whatever started it."""
    lost = []
    for joint in joints:
        for index in (1, 2):
            ref = getattr(joint, f"Reference{index}", None)
            subs = ref[1] if isinstance(ref, (tuple, list)) and len(ref) > 1 else ()
            if isinstance(subs, (tuple, list)) and subs and "?" in str(subs[0]):
                lost.append(joint)
                break
    return lost


def _failed(obj) -> bool:
    is_valid = getattr(obj, "isValid", None)
    return not is_valid() if callable(is_valid) else "Invalid" in (getattr(obj, "State", None) or ())


def _recompute(ctx, assembly, lost=()) -> None:
    """Recompute; joints in *lost* (found with a lost reference before this change) do not roll it back, but are
    named in a warning when they fail the rebuild."""
    if not callable(getattr(ctx.document, "recompute", None)):
        return
    _helpers()[4](ctx, assembly, known_broken={j.Name for j in lost})
    failed = [j for j in lost if _failed(j)]
    if failed:
        names = ", ".join(getattr(j, "Label", j.Name) for j in failed)
        ctx.warnings.append(
            f"{names} already named a face, edge or vertex its part no longer has, so "
            f"{'it' if len(failed) == 1 else 'they'} failed the rebuild; this change did not cause it. "
            f"Edit {'that joint' if len(failed) == 1 else 'each joint'} and pick its references again")


def lightweight(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.LIGHTWEIGHT: bounding-box stand-in for occurrences, or restore the exact shape."""
    assembly = _assembly(ctx)
    enabled = _flag(ctx, "enabled", True)
    cache: dict = {}
    changed, unchanged = [], []
    joints = _all_joints(assembly)
    lost = _lost_references(joints)  # before any edit: their failure is not this change's
    for occurrence in _targets(ctx, assembly):
        (changed if _set_lightweight(ctx, occurrence, enabled, cache, joints) else unchanged).append(
            occurrence.Name)
    if changed:
        _modified(ctx, assembly)
        if not enabled:
            _drop_unused_proxies(ctx, list(cache.values()))
        _recompute(ctx, assembly, lost)
    _emit(ctx, "lightweight", assembly=assembly.Name, enabled=enabled, changed=changed,
          unchanged=unchanged, proxies=sorted(p.Name for p in cache.values()) if enabled else [],
          representation="bounding_box", summary=summary(assembly))


# ----------------------------------------------------------------- suppress

def _joint_index(assembly) -> dict:
    """``{occurrence name: [joints]}`` over the joint groups of *assembly* and its sub-assemblies."""
    index: dict = {}
    for owner in [assembly, *[m for m in _walk(assembly) if _is_assembly(m)]]:
        group = _existing_joint_group(owner)
        for joint in getattr(group, "Group", ()) if group is not None else ():
            refs = [getattr(joint, "ObjectToGround", None)]
            for name in ("Reference1", "Reference2"):
                ref = getattr(joint, name, None)
                refs.append(ref[0] if isinstance(ref, (tuple, list)) and ref else ref)
            for ref in refs:
                if ref is not None and joint not in index.setdefault(ref.Name, []):
                    index[ref.Name].append(joint)
    return index


def _grounded(joints, occurrence) -> bool:
    return any(getattr(j, "ObjectToGround", None) is occurrence
               and not getattr(j, "Suppressed", False) for j in joints)


def _referenced(joint) -> list:
    refs = [getattr(joint, "ObjectToGround", None)]
    for name in ("Reference1", "Reference2"):
        ref = getattr(joint, name, None)
        refs.append(ref[0] if isinstance(ref, (tuple, list)) and ref else ref)
    return [r for r in refs if r is not None]


def suppress_component(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.SUPPRESS.COMPONENT: hide occurrences and take their joints out of the solve."""
    assembly = _assembly(ctx)
    wanted = _flag(ctx, "suppressed", True)
    index = _joint_index(assembly)
    targets = _targets(ctx, assembly)
    changed, unchanged, joints_changed = [], [], []
    for occurrence in targets:
        joints = index.get(occurrence.Name, [])
        if wanted and not is_suppressed(occurrence) and _grounded(joints, occurrence):
            raise _error(ctx, f"{occurrence.Name} is the grounded component; ground another "
                              "component first, then suppress it")
    for occurrence in targets:
        joints = index.get(occurrence.Name, [])
        record = _suppress_record(occurrence)
        if wanted == (record is not None):
            unchanged.append(occurrence.Name)
            continue
        if wanted:
            mine = [j for j in joints if not getattr(j, "Suppressed", False)]
            for joint in mine:
                joint.Suppressed = True
            _set_text(occurrence, SUPPRESS_PROPERTY, json.dumps({
                "joints": [j.Name for j in mine],
                "was_visible": bool(getattr(occurrence, "Visibility", True))}),
                "Suppressed by CAD.ASSEMBLY.SUPPRESS.COMPONENT (joints it suppressed)")
            occurrence.Visibility = False
            joints_changed += [j.Name for j in mine]
        else:
            for joint_name in record.get("joints", []):
                joint = ctx.document.getObject(joint_name)
                if joint is None:
                    continue
                holders = [o for o in _referenced(joint)
                           if o is not occurrence and is_suppressed(o)]
                if holders:  # another suppressed component still needs this joint out of the solve
                    other = _suppress_record(holders[0])
                    other["joints"] = sorted({*other.get("joints", []), joint_name})
                    setattr(holders[0], SUPPRESS_PROPERTY, json.dumps(other))
                else:
                    joint.Suppressed = False
                    joints_changed.append(joint_name)
            setattr(occurrence, SUPPRESS_PROPERTY, "")
            if record.get("was_visible", True):
                occurrence.Visibility = True
        _modified(ctx, occurrence)
        changed.append(occurrence.Name)
    if changed:
        _modified(ctx, assembly)
    _emit(ctx, "suppress", assembly=assembly.Name, suppressed=wanted, changed=changed,
          unchanged=unchanged, joints=sorted(set(joints_changed)), summary=summary(assembly))


# --------------------------------------------------------------- large mode

def _threshold(ctx) -> int:
    value = ctx.command.params.get("threshold", DEFAULT_THRESHOLD)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise _error(ctx, "threshold must be a whole number of components, 1 or more")
    return value


def _notice(count: int, threshold: int, applied: int) -> str:
    return (f"Large-assembly mode: {count} components exceed the {threshold}-component threshold. "
            f"{applied} are shown as lightweight bounding boxes (exact geometry is kept); use "
            "Lightweight with Show as Exact shape, or turn large mode off, to see the full shapes.")  # M7 D-B054-8


def large_mode(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.LARGE_MODE: lightweight for all occurrences above a component-count threshold."""
    assembly = _assembly(ctx)
    enabled = _flag(ctx, "enabled", True)
    previous = large_mode_state(assembly)
    found = occurrences(assembly)
    cache: dict = {}
    lost = _lost_references(_all_joints(assembly))
    if enabled:
        threshold = _threshold(ctx)
        applied = list(previous["applied"]) if previous["active"] else []
        if len(found) > threshold:
            joints = _all_joints(assembly)
            for occurrence in found:
                if (is_suppressed(occurrence) or _measuring_joint(occurrence, joints) is not None
                        or _element_users(occurrence, joints)):
                    continue  # BUG-4316/4384: a part a Distance joint or a drawing dimension measures stays exact
                if _set_lightweight(ctx, occurrence, True, cache, joints):
                    applied.append(occurrence.Name)
        else:  # fell back under the threshold: give back what large mode had taken
            by_name = {o.Name: o for o in found}
            for name in applied:
                if name in by_name:
                    _set_lightweight(ctx, by_name[name], False, cache)
            applied = []
        state = {"active": len(found) > threshold, "threshold": threshold, "count": len(found),
                 "applied": applied, "notice": ""}
        if state["active"]:
            state["notice"] = _notice(len(found), threshold, sum(map(is_lightweight, found)))
    else:
        by_name = {o.Name: o for o in found}
        for name in previous["applied"]:
            occurrence = by_name.get(name)
            if occurrence is not None:
                _set_lightweight(ctx, occurrence, False, cache)
        state = {**_empty_large(), "threshold": previous["threshold"], "count": len(found)}
    _quiet_text(assembly, LARGE_PROPERTY, json.dumps(state, sort_keys=True),
                "Large-assembly mode record (CAD.ASSEMBLY.LARGE_MODE)")
    if cache or previous["applied"]:
        _modified(ctx, assembly)
        _drop_unused_proxies(ctx, list(cache.values()))  # BUG-4387: boxes large mode gave back
        _recompute(ctx, assembly, lost)
    _emit(ctx, "large_mode", assembly=assembly.Name, enabled=enabled, active=state["active"],
          threshold=state["threshold"], count=state["count"], applied=state["applied"],
          notice=state["notice"], summary=summary(assembly))


HANDLERS = {
    "CAD.ASSEMBLY.LIGHTWEIGHT": lightweight,
    "CAD.ASSEMBLY.SUPPRESS.COMPONENT": suppress_component,
    "CAD.ASSEMBLY.LARGE_MODE": large_mode,
}


def register_scale(facade) -> list[str]:
    """Bind the large-assembly operations to *facade* (called from ``foamcad.cad.register_all``)."""
    for operation, handler in HANDLERS.items():
        facade.register(operation, handler)
    return sorted(HANDLERS)


__all__ = ["HANDLERS", "register_scale", "occurrences", "summary", "is_lightweight",
           "is_suppressed", "exact_source_name", "large_mode_state", "large_mode_notice",
           "EXACT_PROPERTY", "SUPPRESS_PROPERTY", "LARGE_PROPERTY", "DEFAULT_THRESHOLD"]
