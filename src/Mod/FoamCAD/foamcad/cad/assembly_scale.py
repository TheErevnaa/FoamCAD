# SPDX-License-Identifier: LGPL-2.1-or-later
"""Large-assembly handling (AS-8 / UX-0.9, Q20): lightweight, suppress and large mode.

``CAD.ASSEMBLY.LIGHTWEIGHT``       show occurrences as their bounding box instead of the full shape
``CAD.ASSEMBLY.SUPPRESS.COMPONENT`` hide occurrences and take their joints out of the solve
``CAD.ASSEMBLY.LARGE_MODE``         lightweight for every occurrence once the count exceeds a threshold,
                                    with a notice the GUI shows

The exact definition is never touched. A lightweight occurrence is an ``App::Link`` whose
``LinkedObject`` is swapped for a hidden ``Part::Feature`` holding the source's bounding box (one proxy
per distinct source, shared by every occurrence of it) and put back by the same operation with
``enabled=false``. The box knows its part (``definition``): by name in its own document, by a link of its own
to a part in another file, so the part is found again after reopening and Pack and Go takes its file along. The
link does not load that file when the assembly is opened; ``definition`` loads it when it is asked for. A box is
a snapshot: it is refreshed when Lightweight is applied to its source again, not live.

Whoever reads or writes the part as a thing asks ``definition``; whoever needs its shape refuses with
``lightweight_text``.

Suppress hides the occurrence and sets ``Suppressed`` on the joints that reference it (the native
solver then leaves them out); only joints this operation suppressed are un-suppressed again.
"""

from __future__ import annotations

import contextlib
import json

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef
from .assembly_configs import _is_assembly_group, stored
from .assembly_export import exact_key, exact_object, open_documents
from .occurrence_config import _keep_transaction
from .assembly_operations import (
    _assembly,
    _emit,
    _existing_joint_group,
    _helpers,
    _is_assembly,
    _is_container,
    relation_errors,
    settle,
)

EXACT_PROPERTY = "FoamCADExactSource"      # on an occurrence: name of its exact source while lightweight
SUPPRESS_PROPERTY = "FoamCADSuppressed"    # on an occurrence: JSON {"joints": [...], "was_visible": bool}
PROXY_PROPERTY = "FoamCADLightweightProxy"  # on a proxy: JSON {"source": name, "bbox": [...]}
PART_PROPERTY = "FoamCADExactPart"         # on a proxy: link to its part when that is in another file
LARGE_PROPERTY = "FoamCADLargeMode"        # on the assembly: JSON, see ``large_mode_state``
DETACH_PROPERTY = "FoamCADLightweightDetached"  # on an occurrence: JSON [[joint, 1|2], ...] (BUG-4316)
LINK_TYPE = "App::Link"
INSTANCE_TYPE = "Assembly::AssemblyLink"  # a sub-assembly inserted in another assembly
DEFAULT_THRESHOLD = 500
_OUTPUT_NO_RECOMPUTE = 8 | 16  # App::Prop_Output | Prop_NoRecompute


def _kept_lines():
    from ..drawing import kept_lines  # noqa: PLC0415 - the drawing side imports this one

    return kept_lines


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


def box_of(occurrence):
    """The bounding-box stand-in *occurrence* shows, or None. A sub-assembly's instance links the sub-assembly's own
    components, so the box may stand behind more than one link."""
    shown = getattr(occurrence, "LinkedObject", None)
    while getattr(shown, "TypeId", "") == LINK_TYPE:
        shown = getattr(shown, "LinkedObject", None)
    return shown if _proxy_record(shown) is not None else None


def is_lightweight(occurrence) -> bool:
    """Whether a box is shown instead of the part. The record of a component whose box was replaced (files of before
    F-6-5) says nothing; one whose box is gone still names its part."""
    return box_of(occurrence) is not None or (
        getattr(occurrence, "LinkedObject", None) is None and bool(exact_source_name(occurrence)))


def lightweight_text(occurrences, action: str) -> str:
    """The refusal of *action* for components that show a box."""
    doing = ("exporting it" if action == "export" else "measuring it" if action == "measure"
             else "drawing it" if action == "draw" else "copying it with its joints" if action == "copy joints"
             else "mating it by a face, edge or vertex" if action == "mate"
             else "referring to a face, edge or vertex of it" if action == "refer"
             else "building something from it or checking it" if action == "build" else "comparing geometry")
    names = list(dict.fromkeys(str(o.Label) for o in occurrences))
    label = ", ".join(names[:3]) + (", …" if len(names) > 3 else "")
    return (f"{label} is lightweight (a bounding-box stand-in); restore the exact shape (Lightweight, "
            f"Show as Exact shape) before {doing}")


def refuse_lightweight(ctx, objects, action: str) -> None:
    """Refuse *action* when one of *objects*, or a component below it, shows a box or nothing at all."""
    from .assembly_export import not_exact  # noqa: PLC0415

    text = not_exact(objects, action)
    if text:
        raise _error(ctx, text)


def _part_of_box(box, load=True):
    """The part *box* stands for; None when it is gone. Loads the part's file when it is not open, if asked to."""
    import os  # noqa: PLC0415

    if hasattr(box, PART_PROPERTY):
        part = getattr(box, PART_PROPERTY)
        if part is None and load:
            from .linked_edit import stored_file  # noqa: PLC0415

            path = stored_file(box, PART_PROPERTY)
            if path and os.path.isfile(path):
                import FoamApp  # noqa: PLC0415

                FoamApp.openDocument(path, True)  # hidden, as the file of an exact part is loaded
                part = getattr(box, PART_PROPERTY)
        if part is not None:
            return part
    record = _proxy_record(box)
    key = str(record.get("source") or "")
    part = exact_object(getattr(box, "Document", None), key)
    if "#" not in key or (part is not None and _same_box(part, record)):
        return part
    # a file of before the link: the record holds the session's name of the part document, which may have changed
    name = key.rpartition("#")[2]
    others = [doc.getObject(name) for doc in open_documents() if doc is not getattr(box, "Document", None)]
    return next((obj for obj in others if obj is not None and _same_box(obj, record)), part)


def _same_box(part, record) -> bool:
    try:
        return [round(float(v), 6) for v in _bbox_of(part)] == [round(float(v), 6) for v in record.get("bbox") or ()]
    except Exception:  # noqa: BLE001 - no shape to compare
        return False


def definition(occurrence, load=True):
    """The exact part a component stands for, lightweight or not; None when it is gone (or, with *load* false, when
    its file is not open)."""
    box = box_of(occurrence)
    if box is not None:
        return _part_of_box(box, load)
    linked = getattr(occurrence, "LinkedObject", None)
    return linked if linked is not None else exact_object(getattr(occurrence, "Document", None),
                                                          exact_source_name(occurrence))


def part_file_text(occurrence) -> str:
    """Why ``definition`` of a lightweight component is None, and the way out."""
    from .assembly_operations import missing_part  # noqa: PLC0415

    box = box_of(occurrence)
    if box is not None and hasattr(box, PART_PROPERTY):
        return missing_part(box, PART_PROPERTY, occurrence.Label)
    key = str((_proxy_record(box) or {}).get("source") or "") or exact_source_name(occurrence)
    if not key:
        return missing_part(occurrence)
    doc_name, qualified, name = key.rpartition("#")
    where = "the document"
    if qualified:
        where = f"its part document {doc_name}" + ("" if any(d.Name == doc_name for d in open_documents())
                                                   else ", which is not open")
    return (f"the exact definition {name!r} of {occurrence.Name} no longer exists in {where}, so it cannot be "
            "restored. Choose the part again with Replace component")


def link_same(link, occurrence) -> None:
    """Let *link* show what *occurrence* shows: a copy of a lightweight component is lightweight too, and comes back
    with Exact (F-6-4)."""
    link.LinkedObject = occurrence.LinkedObject
    box = box_of(link)
    if box is not None:
        _set_text(link, EXACT_PROPERTY, str(_proxy_record(box).get("source") or ""), _EXACT_HELP)


def _suppress_record(occurrence) -> dict | None:
    text = getattr(occurrence, SUPPRESS_PROPERTY, "") or ""
    if not text:
        return None
    try:
        record = json.loads(text)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def _instance_source(occurrence):
    """The component *occurrence* stands for as a member of a sub-assembly's instance (an AssemblyLink), or None."""
    source = getattr(occurrence, "LinkedObject", None)
    if getattr(source, "TypeId", "") not in (LINK_TYPE, INSTANCE_TYPE):
        return None
    parent = getattr(occurrence, "getParentGeoFeatureGroup", lambda: None)()
    return source if getattr(parent, "TypeId", "") == INSTANCE_TYPE else None


def _shown_by(occurrence) -> list:
    """*occurrence* and the members of sub-assembly instances that stand for it: what refers to one of those refers to
    the shape *occurrence* shows."""
    out = [occurrence]
    for obj in out:
        out += [o for o in getattr(obj, "InList", None) or () if o not in out and _instance_source(o) is obj]
    return out


def _own_component(occurrence):
    """The component whose link says what *occurrence* shows. A member of a sub-assembly's instance follows the
    component of the sub-assembly: a link changed there is made anew at the next rebuild, at the origin when the
    instance is flexible."""
    source = _instance_source(occurrence)
    while source is not None and getattr(source, "TypeId", "") == LINK_TYPE:
        occurrence, source = source, _instance_source(source)
    return occurrence


def is_suppressed(occurrence) -> bool:
    """Suppressed itself, or a member of a sub-assembly's instance whose component is suppressed in the sub-assembly
    (F-7-11). A plain link to a suppressed component is not suppressed."""
    if _suppress_record(occurrence) is not None:
        return True
    source = _instance_source(occurrence)
    return source is not None and is_suppressed(source)


def _follow(member) -> bool:
    """Hide a member of a sub-assembly's instance whose component is suppressed there, or show it again when the
    component is back; True when it changed. A member suppressed by the user himself stays as it is."""
    source, record = _instance_source(member), _suppress_record(member)
    off = source is not None and is_suppressed(source)
    if off and record is None:
        _quiet_text(member, SUPPRESS_PROPERTY, json.dumps({
            "joints": [], "was_visible": bool(member.Visibility), "follows": source.Name}),
            "Suppressed in its own sub-assembly")
        member.Visibility = False
        return True
    if not off and record and record.get("follows"):
        _quiet_text(member, SUPPRESS_PROPERTY, "", "")
        member.Visibility = bool(record.get("was_visible", True))
        return True
    return False


def _follow_instances(occurrence) -> list:
    """The members of the open documents' instances that stand for *occurrence* and changed with it."""
    changed, queue = [], [occurrence]
    while queue:
        source = queue.pop()
        for member in dict.fromkeys(getattr(source, "InList", None) or ()):
            if _instance_source(member) is source:
                queue.append(member)
                if _follow(member):
                    changed.append(member)
    return changed


def shown_unless_suppressed(member) -> bool:
    """F-7-10: what a view records for *member*: a suppressed part is not a hidden one."""
    record = _suppress_record(member)
    return bool(record.get("was_visible", True)) if record else bool(getattr(member, "Visibility", True))


def keep_for_restore(member, *, visible=None, joint=None, on=False) -> None:
    """F-7-10: a view applied while *member* is suppressed changes what its restore brings back, not the member."""
    record = _suppress_record(member)
    if record is None:
        return
    if visible is not None:
        record["was_visible"] = bool(visible)
    if joint is not None:
        record["joints"] = sorted((set(record.get("joints", ())) - {joint}) | ({joint} if on else set()))
    _quiet_text(member, SUPPRESS_PROPERTY, json.dumps(record), "")


class SuppressedMembersObserver:
    """A sub-assembly's instance makes its members anew when it is recomputed; those suppressed there are hidden."""

    def slotRecomputedObject(self, obj):  # noqa: N802 - FoamCAD API
        try:
            document = obj.Document if obj.TypeId == INSTANCE_TYPE else None
            if document is None or any(getattr(document, state, False)
                                       for state in ("Transacting", "Restoring", "ApplyingChangeSet")):
                return
            for member in obj.Group:
                _follow(member)
        except (ReferenceError, RuntimeError, AttributeError):  # deleted with the recompute
            return


_OBSERVER = []


def install():  # pragma: no cover - application integration
    if not _OBSERVER:
        import FoamApp  # noqa: PLC0415

        _OBSERVER.append(SuppressedMembersObserver())
        FoamApp.addDocumentObserver(_OBSERVER[0])
    return _OBSERVER[0]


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

_EXACT_HELP = "Exact definition kept while this occurrence is lightweight"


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


def _stands_for(box, record, source, key) -> bool:
    """Whether *box* was made from *source*. Names of part documents change from session to session, so a box with a
    link goes by that."""
    if hasattr(box, PART_PROPERTY):
        return _part_of_box(box) is source
    return record.get("source") == key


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
        if candidate is None or (record and _stands_for(candidate, record, source, key)):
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
    if "#" in key and not hasattr(proxy, PART_PROPERTY):
        proxy.addProperty("App::PropertyXLink", PART_PROPERTY, "FoamCAD Scale",
                          "The part this bounding-box stand-in was made from")
        if hasattr(proxy, "setPropertyStatus"):
            proxy.setPropertyStatus(PART_PROPERTY, "AllowPartial")  # its file is loaded when it is asked for
        setattr(proxy, PART_PROPERTY, source)
    if hasattr(source, "Placement"):
        proxy.Placement = source.Placement
    proxy.Visibility = False
    cache[key] = proxy
    return proxy


def _modified(ctx, obj) -> None:
    ctx.modified.append(EntityRef("object", obj.Name))


def _all_joints(assembly) -> list:
    """Every joint of *assembly*, its sub-assemblies and the other assemblies of the document, once: a sub-assembly's
    component is joined there too, through an instance."""
    joints = {id(j): j for joints in _joint_index(assembly).values() for j in joints}
    for group in getattr(getattr(assembly, "Document", None), "Objects", None) or ():
        if getattr(group, "TypeId", "") == "Assembly::JointGroup":
            joints.update((id(j), j) for j in group.Group)
    return list(joints.values())


def _joints_of(by_part, occurrence) -> list:
    """The joints of `_joints_by_part` on *occurrence*, or on a member of an instance that stands for it."""
    return list({id(j): j for obj in _shown_by(occurrence) for j in by_part.get(obj.Name, ())}.values())


def _joints_by_part(joints) -> dict:
    """BUG-4824: ``{occurrence name: its joints}``, read once for a change of many parts: large mode on 1,000 parts and
    999 joints went through every joint for every part, twice, 36 of its 40 s."""
    index: dict = {}
    for joint in joints:
        names = {getattr(getattr(joint, "ObjectToGround", None), "Name", None)}
        for number in (1, 2):
            ref = getattr(joint, f"Reference{number}", None)
            if isinstance(ref, (tuple, list)) and ref:
                subs = ref[1] if len(ref) > 1 and isinstance(ref[1], (tuple, list)) else ()
                names |= {getattr(ref[0], "Name", None)} | {n for s in subs for n in str(s).split(".")[:-1]}
        for name in names:
            index.setdefault(name, []).append(joint)
    return index


def _sides(joint, occurrence) -> list:
    """BUG-4316: the connectors (1, 2) of *joint* that take their placement from *occurrence*'s own elements."""
    names = {o.Name for o in _shown_by(occurrence)}
    sides = []
    for index in (1, 2):
        ref = getattr(joint, f"Reference{index}", None)
        if not isinstance(ref, (tuple, list)) or not ref:
            continue
        subs = ref[1] if len(ref) > 1 and isinstance(ref[1], (tuple, list)) else ()
        if getattr(ref[0], "Name", None) in names or any(not names.isdisjoint(str(s).split(".")[:-1]) for s in subs):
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
    shown = _shown_by(occurrence)
    for obj in [o for own in shown for o in getattr(own, "InList", None) or ()]:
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
            if any(isinstance(pair, tuple) and len(pair) == 2 and pair[0] in shown
                   and any(_is_element(s) for s in ((pair[1],) if isinstance(pair[1], str) else pair[1] or ()))
                   for pair in pairs):
                users.append(obj)
                break
    return users


def _reads(user, node) -> list:
    """How *user* takes its shape from *node*: ``None`` for all of it, else the subname of the element."""
    out = []
    for prop in getattr(user, "PropertiesList", None) or ():
        if prop in ("AttachmentSupport", "ExpressionEngine"):  # where it stands, what it is called with: no shape
            continue
        if not str(user.getTypeIdOfProperty(prop)).startswith(("App::PropertyLink", "App::PropertyXLink")):
            continue
        value = getattr(user, prop, None)
        for item in value if isinstance(value, (list, tuple)) and not _is_pair(value) else [value]:
            if item == node:
                out.append(None)
            elif _is_pair(item) and item[0] == node:
                subs = [item[1]] if isinstance(item[1], str) else list(item[1] or ())
                out += [str(sub) if "." in str(sub) else None for sub in subs or [""]]
    return out


def _is_pair(value) -> bool:
    return (isinstance(value, (list, tuple)) and len(value) == 2 and hasattr(value[0], "Name")
            and isinstance(value[1], (str, list, tuple)))


def features_built_from(objects, memo=None) -> list:
    """F-22-14: the features built from the shape *objects* show, on their own or as members of a folder, an assembly
    or a sub-assembly's instance, and the features built from those. *memo* is shared by the calls of one command."""
    from .assembly_export import identity, is_occurrence  # noqa: PLC0415

    memo = {} if memo is None else memo

    def users(node) -> dict:  # {(identity of a feature, subname through node, or None for all of it): the feature}
        key = identity(node)
        if key in memo:
            return memo[key]
        memo[key] = found = {}
        for user in {id(o): o for o in getattr(node, "InList", None) or ()}.values():
            if is_occurrence(user) or _is_assembly(user) or _is_container(user):
                if not _is_assembly_group(user) and (getattr(user, "LinkedObject", None) == node
                                                     or node in (getattr(user, "Group", None) or ())):
                    found.update(users(user))
            elif getattr(user, "isDerivedFrom", lambda _type: False)("Part::Feature") and _proxy_record(user) is None:
                subs = _reads(user, node)
                if subs:
                    found.update({(identity(user), sub): user for sub in subs})
                    found.update({(name, sub): after for (name, _sub), after in users(user).items() for sub in subs})
        return found

    out = {}
    for obj in objects:
        shown = _shown_by(obj)
        names = {o.Name for o in shown}
        for node in shown:
            for (key, sub), feature in users(node).items():
                if sub is None or not names.isdisjoint(sub.split(".")):
                    out.setdefault(key, feature)
    return list(out.values())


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


def _detached(occurrence) -> list:
    try:
        return json.loads(getattr(occurrence, DETACH_PROPERTY, "") or "[]")
    except ValueError:
        return []


def _reattach(ctx, occurrence, but=()) -> None:
    """Give back the connectors `_detach` held, those of the joints named in *but* excepted."""
    detached = _detached(occurrence)
    for name, index in detached:
        joint = ctx.document.getObject(name)
        if joint is not None and name not in but and hasattr(joint, f"Detach{index}"):
            setattr(joint, f"Detach{index}", False)
            _modified(ctx, joint)
    if detached:
        setattr(occurrence, DETACH_PROPERTY, "")


def _suspend_box_joints(ctx, occurrence, joints) -> None:
    """F-6-2: files of before a face of a box was refused may hold joints picked on one. The part has another face
    under that number, or none: such a joint keeps its frame, is suppressed and named."""
    held = _detached(occurrence)
    for joint in joints:
        for index in _sides(joint, occurrence):
            subs = getattr(joint, f"Reference{index}")[1]
            if subs and _is_element(subs[0]) and [joint.Name, index] not in held \
                    and not getattr(joint, f"Detach{index}", True):
                setattr(joint, f"Detach{index}", True)
                joint.Suppressed = True
                _modified(ctx, joint)
                ctx.warnings.append(f"{joint.Label} was picked on the lightweight box of {occurrence.Label}, not on "
                                    "the part, so it is suppressed now. Edit the joint and pick a face of the part")


def _data_to_part(ctx, box, part) -> None:
    """Part numbers, material and density that an earlier version wrote onto the box go to the part, where it has
    none of its own."""
    from .assembly_export import METADATA_FIELDS  # noqa: PLC0415
    from .part_properties import DENSITY_PROPERTY, MATERIAL_ID_PROPERTY  # noqa: PLC0415

    for prop in (*METADATA_FIELDS.values(), DENSITY_PROPERTY, MATERIAL_ID_PROPERTY):
        value = getattr(box, prop, None)
        if value and not getattr(part, prop, None):
            if not hasattr(part, prop):
                part.addProperty(box.getTypeIdOfProperty(prop), prop, box.getGroupOfProperty(prop),
                                 box.getDocumentationOfProperty(prop), _OUTPUT_NO_RECOMPUTE)
            setattr(part, prop, value)
            _modified(ctx, part)


def _set_lightweight(ctx, occurrence, enabled: bool, cache: dict, joints=(), built=None) -> bool:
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
        features = features_built_from([occurrence], built)
        if features:
            names = ", ".join(o.Label for o in features[:3]) + (", …" if len(features) > 3 else "")
            raise _error(ctx, f"{occurrence.Name} cannot be shown as a lightweight box: these are built from its shape "
                              f"and would be built from the box: {names}. Keep {occurrence.Name} exact")
        proxy = _proxy_for(ctx, source, cache)
        _detach(ctx, occurrence, joints)
        occurrence.LinkedObject = proxy
        _set_text(occurrence, EXACT_PROPERTY, exact_key(ctx.document, source), _EXACT_HELP)
    else:
        source = definition(occurrence)
        if source is None:
            raise _error(ctx, part_file_text(occurrence))
        proxy = box_of(occurrence)
        occurrence.LinkedObject = source
        setattr(occurrence, EXACT_PROPERTY, "")
        _suspend_box_joints(ctx, occurrence, joints)
        _reattach(ctx, occurrence)
        if proxy is not None:
            _data_to_part(ctx, proxy, source)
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


def restore_exact(ctx, assembly, components) -> list:
    """Before the part of *components* changes (Replace, Configure): the lightweight ones show their exact part again,
    so that the joints are read from its faces, not from the box's (F-6-5). Returns those whose exact part is gone:
    they keep the box until the new part is in, then ``forget_box``."""
    gone, boxes, by_part = [], {}, None
    for component in components:
        if not is_lightweight(component):
            continue
        if definition(component) is None:
            gone.append(component)
            continue
        by_part = _joints_by_part(_all_joints(assembly)) if by_part is None else by_part
        _set_lightweight(ctx, component, False, boxes, _joints_of(by_part, component))
    if by_part is not None:
        _drop_unused_proxies(ctx, list(boxes.values()))
        _kept_lines().give_back(ctx)
        _recompute(ctx, assembly)
    return gone


@contextlib.contextmanager
def exact_while(ctx, part):
    """F-22-17: *part* gets another shape inside this. The lightweight components of the document that stand for it, or
    for something built on it, show their exact part meanwhile, so that their joints are checked and moved like those of
    an exact component; then they are lightweight again, with a box of the new shape."""
    from .assembly_operations import _parent_assembly  # noqa: PLC0415

    changing = {id(o) for o in (part, *part.InListRecursive)}
    by_assembly: dict = {}
    for box in ctx.document.findObjects("Part::Feature", "_LW"):
        if _proxy_record(box) is None or id(_part_of_box(box, load=False)) not in changing:
            continue
        for component in box.InList:
            if getattr(component, "TypeId", "") == LINK_TYPE and box_of(component) is box:
                assembly = _parent_assembly(ctx, component)
                if assembly is not None and _own_component(component) is component:
                    by_assembly.setdefault(assembly.Name, (assembly, []))[1].append(component)
    for assembly, components in by_assembly.values():
        restore_exact(ctx, assembly, components)
    yield
    cache: dict = {}
    for assembly, components in by_assembly.values():
        by_part = _joints_by_part(_all_joints(assembly))
        _kept_lines().keep(ctx, components)
        for component in components:
            _set_lightweight(ctx, component, True, cache, _joints_of(by_part, component))
        _recompute(ctx, assembly)


def forget_box(ctx, component, box, doomed) -> None:
    """*component* has a new part instead of the lost one its *box* stood for: joints not in *doomed* follow it."""
    _reattach(ctx, component, doomed)
    if exact_source_name(component):
        setattr(component, EXACT_PROPERTY, "")
    if box is not None:
        _drop_unused_proxies(ctx, [box])
        _kept_lines().give_back(ctx)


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


def _refresh_boxes(ctx, targets, cache) -> set:
    """Lightweight applied again: a box whose part has changed since is made anew, and one without a link to its part
    in another file (made by an earlier version) gets it. The names of the components concerned. (A part whose file
    is not open was not changed here.)"""
    shown: dict = {}
    for occurrence in targets:
        box = box_of(occurrence)
        if box is not None and occurrence.LinkedObject is box:
            shown.setdefault(box.Name, (box, []))[1].append(occurrence)
    out: set = set()
    for box, users in shown.values():
        part, record = _part_of_box(box, load=False), _proxy_record(box)
        if part is None or _same_box(part, record) and (
                "#" not in str(record.get("source")) or hasattr(box, PART_PROPERTY)):
            continue
        made = _proxy_for(ctx, part, cache)
        for occurrence in users:
            if made is not box:
                occurrence.LinkedObject = made
                _set_text(occurrence, EXACT_PROPERTY, exact_key(ctx.document, part), _EXACT_HELP)
            _modified(ctx, occurrence)
            out.add(occurrence.Name)
        if made is not box:
            _drop_unused_proxies(ctx, [box])
    return out


def lightweight(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.LIGHTWEIGHT: bounding-box stand-in for occurrences, or restore the exact shape."""
    assembly = _assembly(ctx)
    enabled = _flag(ctx, "enabled", True)
    cache: dict = {}
    changed, unchanged = [], []
    joints = _all_joints(assembly)
    by_part = _joints_by_part(joints)
    lost = _lost_references(joints)  # before any edit: their failure is not this change's
    targets = list({id(o): o for o in map(_own_component, _targets(ctx, assembly))}.values())
    away = [o for o in targets if getattr(o, "Document", None) is not getattr(assembly, "Document", None)]
    if away:
        raise _error(ctx, f"{away[0].Label} belongs to a sub-assembly that is stored in another file. Open that file "
                          "and change the component there")
    if not enabled:
        for occurrence in targets:  # part files are opened before the first change, which stays one undo step
            if is_lightweight(occurrence) and definition(occurrence) is None:
                raise _error(ctx, part_file_text(occurrence))
        _keep_transaction(ctx.document, ctx.command.command_id)
    if enabled:
        _kept_lines().keep(ctx, [o for o in targets if not is_lightweight(o)])
    refreshed = _refresh_boxes(ctx, targets, cache) if enabled else ()
    for occurrence in targets:
        swapped = _set_lightweight(ctx, occurrence, enabled, cache, _joints_of(by_part, occurrence))
        (changed if swapped or occurrence.Name in refreshed else unchanged).append(occurrence.Name)
    if changed:
        _modified(ctx, assembly)
        if not enabled:
            _drop_unused_proxies(ctx, list(cache.values()))
            _kept_lines().give_back(ctx)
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
    before = {} if wanted else relation_errors(assembly)
    changed, unchanged, joints_changed = [], [], []
    for occurrence in targets:
        joints = index.get(occurrence.Name, [])
        if wanted and not is_suppressed(occurrence) and _grounded(joints, occurrence):
            raise _error(ctx, f"{occurrence.Name} is the grounded component; ground another "
                              "component first, then suppress it")
        source = _instance_source(occurrence)
        if not wanted and source is not None and is_suppressed(source):
            raise _error(ctx, f"{occurrence.Label} is suppressed in its own sub-assembly; restore {source.Label} there")
    for occurrence in targets:
        joints = index.get(occurrence.Name, [])
        record = _suppress_record(occurrence)
        if wanted == is_suppressed(occurrence):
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
        for member in _follow_instances(occurrence):
            if member.Document is ctx.document:
                _modified(ctx, member)
    if joints_changed and not wanted and not stored(assembly).get("assembled"):  # an exploded pose is not solved
        for moved in settle(ctx, assembly, [ctx.document.getObject(n) for n in dict.fromkeys(joints_changed)], before):
            _modified(ctx, moved)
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
    own = [o for o in {id(o): o for o in map(_own_component, found)}.values()
           if getattr(o, "Document", None) is getattr(assembly, "Document", None)]
    cache: dict = {}
    all_joints = _all_joints(assembly)
    lost, by_part = _lost_references(all_joints), _joints_by_part(all_joints)
    if enabled:
        threshold = _threshold(ctx)
        applied = list(previous["applied"]) if previous["active"] else []
        if len(found) > threshold:
            # BUG-4316/4384: a part a Distance joint or a drawing dimension measures stays exact
            # F-22-14: and so does one that something is built from
            built = {}
            boxed = [o for o in own if not (is_suppressed(o) or _measuring_joint(o, _joints_of(by_part, o)) is not None
                                            or _element_users(o, _joints_of(by_part, o))
                                            or features_built_from([o], built))]
            _kept_lines().keep(ctx, [o for o in boxed if not is_lightweight(o)])
            for occurrence in boxed:
                joints = _joints_of(by_part, occurrence)
                if _set_lightweight(ctx, occurrence, True, cache, joints, built):
                    applied.append(occurrence.Name)
        else:  # fell back under the threshold: give back what large mode had taken
            by_name = {o.Name: o for o in own}
            for name in applied:
                if name in by_name:
                    _set_lightweight(ctx, by_name[name], False, cache, _joints_of(by_part, by_name[name]))
            applied = []
        state = {"active": len(found) > threshold, "threshold": threshold, "count": len(found),
                 "applied": applied, "notice": ""}
        if state["active"]:
            state["notice"] = _notice(len(found), threshold, sum(map(is_lightweight, found)))
    else:
        by_name = {o.Name: o for o in own}
        for name in previous["applied"]:
            occurrence = by_name.get(name)
            if occurrence is not None:
                _set_lightweight(ctx, occurrence, False, cache, _joints_of(by_part, occurrence))
        state = {**_empty_large(), "threshold": previous["threshold"], "count": len(found)}
    _quiet_text(assembly, LARGE_PROPERTY, json.dumps(state, sort_keys=True),
                "Large-assembly mode record (CAD.ASSEMBLY.LARGE_MODE)")
    if cache or previous["applied"]:
        _modified(ctx, assembly)
        _drop_unused_proxies(ctx, list(cache.values()))  # BUG-4387: boxes large mode gave back
        _kept_lines().give_back(ctx)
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


__all__ = ["HANDLERS", "register_scale", "occurrences", "summary", "is_lightweight", "definition",
           "refuse_lightweight", "lightweight_text", "link_same", "restore_exact", "exact_while", "forget_box",
           "is_suppressed", "exact_source_name", "large_mode_state", "large_mode_notice",
           "EXACT_PROPERTY", "SUPPRESS_PROPERTY", "LARGE_PROPERTY", "DEFAULT_THRESHOLD"]
