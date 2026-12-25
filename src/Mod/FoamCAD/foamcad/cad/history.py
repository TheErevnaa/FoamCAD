# SPDX-License-Identifier: LGPL-2.1-or-later
"""PM-1 / PM-2 / PM-3 (Q04): rollback bar, insert-at-bar, suppress with dependents, error states and repair.

FoamCAD has no per-feature freeze, so a feature that must not compute is *held*: its inputs are written into
one hidden JSON property (``FoamHold``), its link properties are cleared, its result shape is emptied and the
touched flag is dropped. Nothing upstream can then touch it, so a recompute never runs it, and its stored
definition (size, edge list, tool) is unchanged. Releasing the hold writes the inputs back; the next
recompute rebuilds it. All of this is ordinary property edits inside the facade transaction, so one command
is one revision, one receipt and one undo step.

A hold carries *reasons*; the feature is released only when its last reason is removed:

* ``rollback``  - behind the rollback bar (root: the feature the bar sits on, position ``after``/``before``)
* ``suppress``  - suppressed by the user, or because a parent is (root: the suppressed feature)
* ``error``     - the feature failed to rebuild after an edit: ``detail`` is the located reason, ``cause`` the
                  upstream edit that triggered it (the stored definition stays editable; no invalid shape)
* ``blocked``   - downstream of an ``error`` feature (root: the failing feature)

PartDesign Body features (BUG-632) are not held: a Body orders its features by its ``Tip``, and PartDesign
features carry a native ``Suppressed`` flag. A rollback bar inside a Body moves the Tip (the feature the bar sits
on, or the one before it) and records the bar and the original Tip in the Body's ``FoamBodyBar`` property; roll
forward restores the Tip. Suppress sets the native flag. Both report through the same ``state_of`` /
``reasons`` / ``bar`` as the hold machinery, so the tree shows them the same way.

Profile objects (sketches) are held by flag only: they keep their geometry and links, so they stay editable
and the features that read them are what stop computing.

Operations (registered by :func:`register_history`):

* ``CAD.HISTORY.ROLLBACK``  put the bar after/before a feature, or roll forward to the end
* ``CAD.HISTORY.INSERT``    run a modelling operation at the bar (or after a named feature) and splice
                            the features that followed it onto the new feature
* ``CAD.FEATURE.SUPPRESS``  suppress / unsuppress a feature with its dependents (reported)
* ``CAD.FEATURE.EDIT``      edit a parameter or re-attach a reference; a rebuild failure becomes an error state
                            instead of rolling the edit back; on an error feature this is the repair
"""

from __future__ import annotations

from .tolerance_health import valid_in_own_frame  # noqa: E402 - BUG-2497: the one validity rule

import json
import math

from ..facade.dispatch import HandlerContext, _consumes
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.params import input_error
from .handlers import (
    GeometryError, _doc, _failure_detail, _object, _record, _require, invalid_names,
)
from .units import to_deg, to_mm, to_scalar

HOLD_PROP = "FoamHold"

ROLLBACK, SUPPRESS, ERROR, BLOCKED = "rollback", "suppress", "error", "blocked"
#: Display precedence of a feature's state when several reasons apply.
_PRECEDENCE = (ERROR, BLOCKED, SUPPRESS, ROLLBACK)
STATE_KINDS = ("ok", *_PRECEDENCE)

_LINK_SINGLE = {"App::PropertyLink", "App::PropertyLinkGlobal", "App::PropertyLinkChild"}
_LINK_SUB = {"App::PropertyLinkSub", "App::PropertyLinkSubGlobal", "App::PropertyLinkSubChild"}
_LINK_LIST = {"App::PropertyLinkList", "App::PropertyLinkListGlobal", "App::PropertyLinkListChild"}
_LINK_SUBLIST = {"App::PropertyLinkSubList", "App::PropertyLinkSubListGlobal", "App::PropertyLinkSubListChild"}
LINK_TYPES = _LINK_SINGLE | _LINK_SUB | _LINK_LIST | _LINK_SUBLIST

#: Link properties FoamCAD rebuilds itself from the stored definition (a fillet's EdgeLinks come from Base and
#: Edges); writing the old value back would restore element names of a shape that has since been regenerated.
_DERIVED_LINKS = frozenset({"EdgeLinks"})

#: Objects held by flag only (they keep geometry and links).
_PROFILE_TYPES = ("Sketcher::SketchObject", "Part::Part2DObject")

#: Objects the hold machinery never touches.
_STRUCTURAL_PREFIXES = ("App::Origin", "App::OriginFeature", "App::Line", "App::Plane", "App::Part",
                        "App::DocumentObjectGroup", "PartDesign::Body", "Spreadsheet::")


# ------------------------------------------------------------------ the hold record


def _raw(obj) -> dict | None:
    if HOLD_PROP not in getattr(obj, "PropertiesList", ()):
        return None
    text = getattr(obj, HOLD_PROP)
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def load(obj) -> dict | None:
    """The hold record of *obj*, or None when it computes normally."""
    record = _raw(obj)
    return record if record is not None and record.get("reasons") else None


def _save(obj, record: dict | None) -> None:
    if HOLD_PROP not in obj.PropertiesList:
        if record is None:
            return
        obj.addProperty("App::PropertyString", HOLD_PROP, "FoamCAD",
                        "Why this feature is not computing (rollback, suppression or error); JSON")
        obj.setEditorMode(HOLD_PROP, 2)
    _GENERATION[0] += 1  # BUG-1721: invalidate the cached bar
    setattr(obj, HOLD_PROP, "" if record is None else json.dumps(record, sort_keys=True))
    if record is not None and record.get("reasons") and not record.get("shell"):
        obj.purgeTouched()  # a held feature must never be recomputed: writing the record touched it


def _is_profile(obj) -> bool:
    return obj.TypeId in _PROFILE_TYPES or obj.isDerivedFrom("Part::Part2DObject")


def _is_cutter(obj) -> bool:
    """What a hole or pocket command made only to cut with; no body of the user's."""
    return obj.Name.startswith(("HoleTool", "PocketTool"))


def _is_structural(obj) -> bool:
    return obj.TypeId.startswith(_STRUCTURAL_PREFIXES)


def _require_holdable(ctx: HandlerContext, doc, names) -> None:
    """Refuse a hold that would reach a PartDesign Body feature (those use the Body's Tip / Suppressed flag)."""
    inside = [n for n in names if doc.getObject(n) is not None
              and doc.getObject(n).TypeId.startswith("PartDesign::") and not _is_structural(doc.getObject(n))]
    if inside:
        raise GeometryError(
            f"{ctx.command.command_id}: {', '.join(inside)} belong to a PartDesign Body and a Part-level feature "
            f"they depend on cannot be held; roll back or suppress the Body feature itself (the Body Tip and "
            f"Suppressed flag are used for those), or the Part-level feature that does not feed a Body.")


# ------------------------------------------------- PartDesign Body features (BUG-632)

BODY_BAR_PROP = "FoamBodyBar"


def body_of(obj):
    """The PartDesign Body that owns *obj*, or None."""
    try:
        parent = obj.getParentGeoFeatureGroup()
    except Exception:  # noqa: BLE001 - objects without a geo group
        return None
    return parent if parent is not None and parent.TypeId == "PartDesign::Body" else None


def is_body_feature(obj) -> bool:
    """A solid PartDesign feature inside a Body (it has a BaseFeature link), not a sketch, datum or the Body."""
    return (getattr(obj, "TypeId", "").startswith("PartDesign::") and obj.TypeId != "PartDesign::Body"
            and "BaseFeature" in getattr(obj, "PropertiesList", ()) and body_of(obj) is not None)


def body_features(body) -> list:
    """The Body's solid features in build order."""
    return [o for o in body.Group if is_body_feature(o)]


def body_bar_record(body) -> dict | None:
    if BODY_BAR_PROP not in getattr(body, "PropertiesList", ()):
        return None
    try:
        record = json.loads(getattr(body, BODY_BAR_PROP) or "null")
    except ValueError:
        return None
    return record if isinstance(record, dict) and record.get("root") else None


def _body_reasons(obj) -> list[dict]:
    found: list[dict] = []
    if not is_body_feature(obj):
        return found
    record = body_bar_record(body_of(obj))
    if record is not None and obj.Name in record.get("held", ()):
        found.append({"kind": ROLLBACK, "root": record["root"], "position": record.get("position", "after"),
                      "detail": f"behind the rollback bar ({record.get('position', 'after')} {record['root']}); "
                                f"the Body Tip is earlier"})
    if getattr(obj, "Suppressed", False):
        found.append({"kind": SUPPRESS, "root": obj.Name, "detail": "suppressed by the user"})
    return found


def _save_body_bar(body, record: dict | None) -> None:
    if BODY_BAR_PROP not in body.PropertiesList:
        if record is None:
            return
        body.addProperty("App::PropertyString", BODY_BAR_PROP, "FoamCAD",
                         "Rollback bar inside this Body (moved Tip and the original one); JSON")
        body.setEditorMode(BODY_BAR_PROP, 2)
    _GENERATION[0] += 1  # BUG-1721: invalidate the cached bar
    setattr(body, BODY_BAR_PROP, "" if record is None else json.dumps(record, sort_keys=True))


def set_body_bar(doc, target, position: str) -> list[str]:
    """Move the Body's Tip so *target* is the last computed feature (``after``) or the first held one (``before``)."""
    body = body_of(target)
    group = body_features(body)
    index = group.index(target)
    if position == "after":
        tip, held = target, group[index + 1:]
    else:
        tip, held = (group[index - 1] if index else None), group[index:]
    record = body_bar_record(body) or {}
    original = record.get("tip_before", body.Tip.Name if body.Tip is not None else "")
    release_body_bars(doc, skip=body)
    _save_body_bar(body, {"root": target.Name, "position": position, "tip_before": original,
                          "held": [o.Name for o in held]})
    body.Tip = tip
    return [o.Name for o in held]


def release_body_bars(doc, skip=None) -> list[str]:
    """Roll every Body bar forward (the Tip returns to where it was). Returns the features computed again."""
    restored: list[str] = []
    for body in [o for o in doc.Objects if o.TypeId == "PartDesign::Body"]:
        record = body_bar_record(body)
        if record is None:
            continue
        if body is skip:
            continue
        original = doc.getObject(record.get("tip_before") or "")
        if original is not None:
            body.Tip = original
        restored.extend(record.get("held", ()))
        _save_body_bar(body, None)
    return restored


def reasons(obj) -> list[dict]:
    record = load(obj)
    return (list(record["reasons"]) if record else []) + _body_reasons(obj)


def state_of(obj) -> dict:
    """The display state of one feature: ``{"kind", "reason", "cause", "root", "position"}``."""
    held = reasons(obj)
    for kind in _PRECEDENCE:
        for item in held:
            if item["kind"] == kind:
                return {"kind": kind, "reason": item.get("detail", ""), "cause": item.get("cause", ""),
                        "root": item.get("root", ""), "position": item.get("position", "")}
    return {"kind": "ok", "reason": "", "cause": "", "root": "", "position": ""}


# --------------------------------------------------------------- links in and out


def _read_links(obj) -> dict:
    links = {}
    for prop in obj.PropertiesList:
        kind = obj.getTypeIdOfProperty(prop)
        if kind not in LINK_TYPES or prop in _DERIVED_LINKS \
                or {"ReadOnly", "Immutable"} & set(obj.getPropertyStatus(prop)):
            continue
        value = getattr(obj, prop)
        if kind in _LINK_SINGLE:
            links[prop] = {"t": "link", "v": value.Name if value is not None else None}
        elif kind in _LINK_SUB:
            links[prop] = {"t": "sub", "v": [value[0].Name, list(value[1])] if value else None}
        elif kind in _LINK_LIST:
            links[prop] = {"t": "list", "v": [o.Name for o in value]}
        else:
            links[prop] = {"t": "sublist", "v": [[o.Name, list(subs)] for o, subs in value]}
    return {prop: item for prop, item in links.items() if _has_target(item)}


def _has_target(item: dict) -> bool:
    return bool(item["v"])


def _write_links(doc, obj, links: dict) -> None:
    for prop, item in links.items():
        kind, value = item["t"], item["v"]
        if kind == "link":
            target = doc.getObject(value) if value else None
            setattr(obj, prop, target)
        elif kind == "sub":
            setattr(obj, prop, (doc.getObject(value[0]), list(value[1])) if value else None)
        elif kind == "list":
            setattr(obj, prop, [doc.getObject(name) for name in value])
        else:
            setattr(obj, prop, [(doc.getObject(name), list(subs)) for name, subs in value])


def _clear_links(obj, links: dict) -> None:
    for prop, item in links.items():
        setattr(obj, prop, [] if item["t"] in ("list", "sublist") else None)


def link_targets(links: dict) -> list[str]:
    names: list[str] = []
    for item in links.values():
        value = item["v"]
        if not value:
            continue
        if item["t"] == "link":
            found = [value]
        elif item["t"] == "sub":
            found = [value[0]]
        elif item["t"] == "list":
            found = list(value)
        else:
            found = [name for name, _subs in value]
        names.extend(name for name in found if name not in names)
    return names


def inputs_of(obj) -> list[str]:
    """Names of the objects *obj* is built from, held or live (the dependency edge the tree draws)."""
    record = load(obj)
    if record is not None and not record.get("shell"):
        return link_targets(record["links"])
    return [o.Name for o in obj.OutList]


def users_of(doc, name: str) -> list[str]:
    """Names of the objects built from *name*, held or live."""
    return [o.Name for o in doc.Objects if o.Name != name and name in inputs_of(o)]


def waits_for(obj):
    """The feature that failed to rebuild and that *obj* waits for, or None (F-2-2).

    The recompute skips everything built on a failed feature; such an object keeps its shape from before.
    """
    state = getattr(obj, "State", None) or ()
    if "Touched" not in state or "Invalid" in state or load(obj) is not None:
        return None
    return next((o for o in getattr(obj, "OutListRecursive", ()) if "Invalid" in o.State), None)


def waiting_text(body, failed) -> str:
    name, cause = body.Label or body.Name, failed.Label or failed.Name
    return (f"{name} still has its shape from before: it waits for {cause}, which could not rebuild. "
            f"Undo, or edit or suppress {cause}.")


def descendants(doc, name: str) -> list[str]:
    """Every object built, directly or not, from *name* (held or live), in document order."""
    found: set[str] = set()
    queue = [name]
    while queue:
        for user in users_of(doc, queue.pop()):
            if user not in found:
                found.add(user)
                queue.append(user)
    # topological: a feature comes after everything in the set it is built from
    order = {o.Name: i for i, o in enumerate(doc.Objects)}
    depth = {name: len(ancestors(doc, name) & found) for name in found}
    return sorted(found, key=lambda name: (depth[name], order[name]))


def ancestors(doc, name: str) -> set[str]:
    found: set[str] = set()
    queue = [name]
    obj_of = {o.Name: o for o in doc.Objects}
    while queue:
        current = obj_of.get(queue.pop())
        for source in (inputs_of(current) if current is not None else ()):
            if source not in found:
                found.add(source)
                queue.append(source)
    return found


def replace_input(doc, obj, old: str, new: str) -> bool:
    """Point every link of *obj* at *new* instead of *old* (live links, or the stored ones of a held feature)."""
    record = load(obj)
    changed = False
    if record is not None and not record.get("shell"):
        for item in record["links"].values():
            value = item["v"]
            if item["t"] == "link" and value == old:
                item["v"], changed = new, True
            elif item["t"] == "sub" and value and value[0] == old:
                value[0], changed = new, True
            elif item["t"] == "list":
                if old in value:
                    item["v"] = [new if name == old else name for name in value]
                    changed = True
            elif item["t"] == "sublist":
                for pair in value:
                    if pair[0] == old:
                        pair[0], changed = new, True
        if changed:
            _save(obj, record)
        return changed
    old_obj, new_obj = doc.getObject(old), doc.getObject(new)
    live = _read_links(obj)
    for prop, item in live.items():
        value = item["v"]
        if item["t"] == "link" and value == old:
            setattr(obj, prop, new_obj)
            changed = True
        elif item["t"] == "sub" and value[0] == old:
            setattr(obj, prop, (new_obj, list(value[1])))
            changed = True
        elif item["t"] == "list" and old in value:
            setattr(obj, prop, [new_obj if name == old else doc.getObject(name) for name in value])
            changed = True
        elif item["t"] == "sublist" and any(pair[0] == old for pair in value):
            setattr(obj, prop, [(new_obj if name == old else doc.getObject(name), list(subs))
                                for name, subs in value])
            changed = True
    del old_obj
    return changed


# ------------------------------------------------------------------ hold / release


def _empty_shape(obj) -> None:
    if "Shape" in obj.PropertiesList and not _is_profile(obj):
        import Part  # noqa: PLC0415

        obj.Shape = Part.Shape()


_MISSING_EDGE = "Missing edge link: "
#: (document, feature) -> the edge names `_follow_edge_refs` linked last. A name that does not resolve comes back in
#: the error as a bare "?EdgeN", so a failure right after a release takes its names from here.
_FOLLOWED: dict = {}


def _lost_edge_refs(obj) -> dict | None:
    """BUG-3067: for a fillet/chamfer whose picked edge no longer resolves, the element-map name of every edge.

    ``EdgeLinks`` is not stored in a hold (``_DERIVED_LINKS``): releasing it re-derives the links from the raw edge
    numbers in ``Edges``, so a retry while the picked edge is gone blended whatever edge now has that number. The
    native error names each lost reference (``Missing edge link: ;<mapped>.EdgeN``); the edges that still resolve
    are named from the base's element map, and a lost edge the error gives no name for keeps the name it was last
    linked by (``_FOLLOWED``). ``""`` marks a lost edge whose name is not known.
    """
    if "EdgeLinks" not in getattr(obj, "PropertiesList", ()) or getattr(obj, "Base", None) is None:
        return None
    try:
        status = obj.getStatusString() or ""
    except Exception:  # noqa: BLE001 - no status, no lost reference
        return None
    lost = {}
    for line in status.splitlines():
        text = line.strip()
        if text.startswith(_MISSING_EDGE):
            mapped, _dot, old = text[len(_MISSING_EDGE):].lstrip(";").rpartition(".")
            lost[old.lstrip("?")] = mapped
    if not lost:
        return None
    shape = obj.Base.Shape
    before = _FOLLOWED.pop((obj.Document.Name, obj.Name), None) or {}
    earlier = before.get("names", []) if before.get("base") == obj.Base.Name else []
    names = []
    for i, edge in enumerate(obj.Edges):
        old = f"Edge{int(edge[0])}"
        name = lost[old] if old in lost else (shape.getElementMappedName(old) or "")
        names.append(name or (earlier[i] if old in lost and i < len(earlier) else ""))
    return {"base": obj.Base.Name, "names": names}


def _follow_edge_refs(obj, refs: dict) -> None:
    """BUG-3067: link the released blend's edges by their element-map names, not by their raw numbers.

    A name that resolves in the base as it is now moves the edge to its current number; one that does not stays a
    missing reference, so the rebuild fails with "Missing edge link" (and a retry is refused with that reason)
    instead of blending an edge the feature never picked. Skipped when the base was re-attached to another object.
    """
    base = getattr(obj, "Base", None)
    if base is None or base.Name != refs.get("base") or len(refs.get("names", ())) != len(obj.Edges):
        return
    subs = [f";{name}.Edge{int(edge[0])}" if name else f"?Edge{int(edge[0])}"
            for edge, name in zip(obj.Edges, refs["names"])]
    obj.EdgeLinks = (base, subs)
    _FOLLOWED[(obj.Document.Name, obj.Name)] = refs


def hold(doc, names, reason: dict) -> list[str]:
    """Add *reason* to every named feature, taking each out of the recompute graph. Returns the names."""
    held: list[str] = []
    for name in reversed(list(names)):  # last-built first: each is detached while its inputs still have shapes
        obj = doc.getObject(name)
        if obj is None or _is_structural(obj):
            continue
        record = _raw(obj)
        if record is None:
            shell = _is_profile(obj)
            record = {"links": {}, "visible": bool(getattr(obj, "Visibility", True)), "shell": shell,
                      "reasons": [], "owner": [obj.Name, getattr(obj, "ID", None)]}
            if not shell:
                refs = _lost_edge_refs(obj) if reason["kind"] == ERROR else None
                if refs:
                    record["edge_refs"] = refs
                record["links"] = _read_links(obj)
                record["ids"] = {n: getattr(doc.getObject(n), "ID", None) for n in link_targets(record["links"])}
                _clear_links(obj, record["links"])
                _empty_shape(obj)
            if hasattr(obj, "Visibility"):
                # F-16-11: Undo brings Visibility back only for an object the step has already changed
                _save(obj, record)
                obj.Visibility = False
        record["reasons"] = [r for r in record["reasons"] if (r["kind"], r.get("root")) !=
                             (reason["kind"], reason.get("root"))] + [dict(reason)]
        _save(obj, record)
        held.append(name)
    for name in held:
        doc.getObject(name).purgeTouched()
    return held


def is_held_copy(obj) -> bool:
    """F-12-30: whether the hold record of *obj* was copied with it from another feature. The record names features;
    the ids tell a copy in another document, where the same names may be free or belong to other features."""
    owner = (load(obj) or {}).get("owner")
    return owner is not None and owner != [obj.Name, getattr(obj, "ID", None)]


def lost_inputs(doc, obj) -> list[str]:
    """The inputs the hold record of *obj* names that this document does not have."""
    record = load(obj) or {}
    ids = record.get("ids", {}) if is_held_copy(obj) else {}
    lost = []
    for name in link_targets(record.get("links") or {}):
        source = doc.getObject(name)
        if source is None or (name in ids and getattr(source, "ID", None) != ids[name]):
            lost.append(name)
    return lost


def _unhold(doc, obj, record: dict) -> None:
    if not record.get("shell"):
        _write_links(doc, obj, record["links"])
        if record.get("edge_refs"):
            _follow_edge_refs(obj, record["edge_refs"])
    if hasattr(obj, "Visibility"):
        obj.Visibility = bool(record.get("visible", True))
    _save(obj, None)
    obj.touch()


def release(doc, predicate, keep=frozenset()) -> list[str]:
    """Remove the reasons *predicate* selects; features left with none compute again. Returns those names.

    A feature in *keep* is never restored (its caller is about to give it a new reason). Restored
    features are brought back one dependency layer at a time with a recompute between layers: a fillet
    re-linked to a base that has no shape yet loses its edge references.
    """
    pending: dict[str, dict] = {}
    for obj in list(doc.Objects):
        record = load(obj)
        if record is None:
            continue
        left = [r for r in record["reasons"] if not predicate(obj, r)]
        if len(left) == len(record["reasons"]):
            continue
        record["reasons"] = left
        if left or obj.Name in keep:
            _save(obj, record)  # a kept feature stays held; its caller adds the new reason
        else:
            pending[obj.Name] = record
    restored: list[str] = []
    while pending:
        ready = [n for n, rec in pending.items()
                 if not (set(link_targets(rec["links"])) & (set(pending) - {n}))] or list(pending)
        for name in ready:
            _unhold(doc, doc.getObject(name), pending.pop(name))
        restored.extend(ready)
        doc.recompute()
    _restore_revealed(doc)
    return restored


#: Marks an object the bar or a suppression made visible, until it is hidden again (PLAN-038 F-3-8). It stands in the
#: document, so it survives a save and never mixes up two documents. An object the user had shown is not marked.
REVEALED_PROP = "FoamRevealed"


def _reveal(obj) -> None:
    if not hasattr(obj, "Visibility") or obj.Visibility:
        return
    obj.Visibility = True
    if REVEALED_PROP not in obj.PropertiesList:
        obj.addProperty("App::PropertyBool", REVEALED_PROP, "FoamCAD",
                        "Shown by the rollback bar or a suppression; hidden again afterwards", 12)  # Hidden, Output
    setattr(obj, REVEALED_PROP, True)


def _restore_revealed(doc) -> None:
    """Hide again the inputs a bar/suppression showed when its last reason is gone."""
    for obj in list(doc.Objects):
        if not getattr(obj, REVEALED_PROP, False):
            continue
        users = [doc.getObject(name) for name in users_of(doc, obj.Name)]
        if any(load(user) for user in users):
            continue
        setattr(obj, REVEALED_PROP, False)
        if any(_consumes(user, obj) for user in users):
            obj.Visibility = False


def reveal_inputs(doc, roots) -> None:
    """Show the result a held root was built from, so the model on screen is its last computed state."""
    for name in roots:
        obj = doc.getObject(name)
        if obj is None:
            continue
        for source in inputs_of(obj):
            src = doc.getObject(source)
            if src is not None and not (_is_profile(src) or _is_structural(src) or _is_cutter(src)) and load(src) is None \
                    and "Shape" in src.PropertiesList:
                _reveal(src)


def left_shown(doc) -> list:
    """[(base, [what is made from it])]: earlier stages an older version left visible after the bar or a suppression.

    It kept no record, and a base shown on purpose looks the same, so this is something to ask about, not to change.
    Only a base whose user has been held at some time counts: its hold property stays, empty.
    """
    from .assembly_operations import _visible_consumers  # noqa: PLC0415

    def solid(obj) -> bool:
        return bool(getattr(getattr(obj, "Shape", None), "Solids", None))

    found = []
    for obj in doc.Objects:
        if not getattr(obj, "Visibility", False) or getattr(obj, REVEALED_PROP, False) \
                or not any(HOLD_PROP in user.PropertiesList and _consumes(user, obj) for user in obj.InList):
            continue
        over = [user for user in _visible_consumers(obj) if solid(user)]
        if over and solid(obj):
            found.append((obj, over))
    return found


def left_shown_text(base, over) -> str:
    last = ", ".join(obj.Label for obj in over)
    text = f"{base.Label} is shown together with {last}, which is made from it."
    if base.getParentGeoFeatureGroup() is not None:  # a component or part is exported and weighed as it is shown
        text = f"{base.Label} is shown together with {last}, which is made from it. Exports and masses count both."
    return text


def sync_held(doc) -> None:
    """Drop the touched flag of every held feature (undo/redo re-write its properties and touch it)."""
    for obj in doc.Objects:
        record = load(obj)
        if record is not None and not record.get("shell"):
            obj.purgeTouched()


# ------------------------------------------------------------------- the bar


#: BUG-1721: the ribbon polls ``bar`` for every RollForward.IsActive; the full scan (every object's hold record)
#: cost ~12 ms at 2000 bodies. The answer is cached per document and refreshed when the undo/redo counters, the
#: object count or this module's own writers (``_save``, the body bar record) change.
_GENERATION = [0]
_BAR_CACHE: dict = {}


def _bar_key(doc):
    return (_GENERATION[0], getattr(doc, "Uid", None), getattr(doc, "UndoCount", 0), getattr(doc, "RedoCount", 0), len(doc.Objects))


def bar(doc) -> dict | None:
    """The rollback bar as ``{"root", "position"}``, or None when the model is fully computed."""
    try:
        key = _bar_key(doc)
        name = doc.Name
    except Exception:  # noqa: BLE001 - a document being torn down: just scan
        return _scan_bar(doc)
    hit = _BAR_CACHE.get(name)
    if hit is not None and hit[0] == key:
        return dict(hit[1]) if hit[1] is not None else None
    found = _scan_bar(doc)
    if len(_BAR_CACHE) > 64:
        _BAR_CACHE.clear()
    _BAR_CACHE[name] = (key, dict(found) if found is not None else None)
    return found


def _scan_bar(doc) -> dict | None:
    for obj in doc.Objects:
        for item in reasons(obj):
            if item["kind"] == ROLLBACK and item.get("root"):
                return {"root": item["root"], "position": item.get("position", "after")}
    for obj in doc.Objects:  # a bar whose held list is empty (the last feature) still shows
        if obj.TypeId == "PartDesign::Body":
            record = body_bar_record(obj)
            if record is not None:
                return {"root": record["root"], "position": record.get("position", "after")}
    return None


def set_bar(doc, root: str, position: str) -> list[str]:
    """Move the bar: features behind it are held. Returns the held names (the bar feature included for 'before')."""
    target = doc.getObject(root)
    behind = descendants(doc, root)
    if position == "before":
        behind = [root, *behind]
    # a profile consumed only by held features goes with them (hidden, still editable)
    for obj in doc.Objects:
        if obj.Name in behind or not _is_profile(obj) or obj.Name == root:
            continue
        users = users_of(doc, obj.Name)
        if users and all(user in behind for user in users):
            behind.append(obj.Name)
    reason = {"kind": ROLLBACK, "root": root, "position": position,
              "detail": f"behind the rollback bar ({position} {target.Label or root})"}
    release_body_bars(doc)
    release(doc, lambda _o, r: r["kind"] == ROLLBACK, keep=frozenset(behind))
    held = hold(doc, behind, reason)
    for name in held:
        doc.getObject(name).purgeTouched()
    reveal_inputs(doc, [root] if position == "before" else [])
    if position == "after" and load(target) is None:
        _reveal(target)
    return held


# ------------------------------------------- suppressing a Part fillet/chamfer (BUG-623)

BYPASS_PROP = "FoamBypass"
#: Part features with no native ``Suppressed`` flag whose suppression is "pass the base straight through".
BYPASSABLE = ("Part::Fillet", "Part::Chamfer")


def _bypass_record(obj) -> dict | None:
    if BYPASS_PROP not in getattr(obj, "PropertiesList", ()):
        return None
    try:
        return json.loads(getattr(obj, BYPASS_PROP) or "null")
    except ValueError:
        return None


def is_bypassable(obj) -> bool:
    return getattr(obj, "TypeId", "") in BYPASSABLE


def suppressed_state(obj) -> bool:
    """Whether *obj* itself is suppressed: its ``Suppressed`` flag, or a hold of its own (CAD.FEATURE.SUPPRESS, the
    bypass of a Part fillet/chamfer)."""
    return bool(getattr(obj, "Suppressed", False)) or any(
        r["kind"] == SUPPRESS and r.get("root") == obj.Name for r in (load(obj) or {}).get("reasons", ()))


def held_by_user(obj) -> bool:
    """Whether CAD.FEATURE.SUPPRESS holds *obj*: it has no shape then, a flagged or bypassed one passes its base."""
    return suppressed_state(obj) and not getattr(obj, "Suppressed", False) and not _bypass_record(obj)


def _set_flag(obj, wanted: bool) -> None:
    obj.Suppressed = wanted
    if load(obj) is not None:
        obj.purgeTouched()  # a held feature must never be recomputed


def suppressed_parent(doc, obj) -> str | None:
    """The feature to unsuppress instead of *obj*, which is suppressed only because that one is. F-12-30: a copy of a
    suppressed feature is restored by itself, also when its original is gone."""
    root = next((r["root"] for r in reasons(obj) if r["kind"] == SUPPRESS), None)
    if root is None or suppressed_state(obj) or doc.getObject(root) is None or (
            is_held_copy(obj) and load(obj)["owner"][0] == root):
        return None
    return root


def release_suppressed(doc, obj) -> list[str]:
    """F-12-23: take back every kind of suppression *obj* has of its own: the ``Suppressed`` flag, the hold and the
    bypass. Returns the names of the features that compute again. Ask `suppressed_parent` before."""
    alone = not suppressed_state(obj)  # a copy: its record names the original
    if any(r["kind"] == SUPPRESS for r in (load(obj) or {}).get("reasons", ())):
        lost = lost_inputs(doc, obj)
        if lost:
            raise GeometryError(
                f"{obj.Label} cannot be restored: this document does not have the features it is made from "
                f"({', '.join(lost)}). Restore the original first, then copy it together with them.")
    flagged = bool(getattr(obj, "Suppressed", False))
    if flagged:
        _set_flag(obj, False)
    restored = release(doc, lambda o, r: r["kind"] == SUPPRESS and (
        o.Name == obj.Name if alone else r.get("root") == obj.Name))
    record = _bypass_record(obj)
    if record:
        for name in record.get("consumers", []):
            consumer = doc.getObject(name)
            if consumer is not None:
                replace_input(doc, consumer, record.get("base", ""), obj.Name)
        base_obj = doc.getObject(record.get("base", ""))
        if record.get("revealed") and base_obj is not None:
            base_obj.Visibility = False
        setattr(obj, BYPASS_PROP, "")
    return restored if obj.Name in restored or not flagged else [obj.Name, *restored]


def apply_suppressed(doc, obj, wanted: bool) -> None:
    """Suppress or restore one feature. A Part fillet/chamfer has no ``Suppressed`` property (and an empty edge
    list is an error), so it is bypassed: its consumers are re-linked to its base and it is held out of the
    recompute (the same hold CAD.FEATURE.SUPPRESS uses); restoring re-links the consumers back."""
    if bool(wanted) == suppressed_state(obj):
        return
    if not wanted:
        release_suppressed(doc, obj)
    elif not is_bypassable(obj):
        _set_flag(obj, True)
    else:
        base = _base_name(obj)
        if not base:
            raise GeometryError(f"{obj.Name} has no base to pass through; it cannot be suppressed")
        consumers = [n for n in users_of(doc, obj.Name)]
        for name in consumers:
            replace_input(doc, doc.getObject(name), obj.Name, base)
        base_obj = doc.getObject(base)
        revealed = bool(not consumers and getattr(obj, "Visibility", False) and base_obj is not None
                        and hasattr(base_obj, "Visibility") and not base_obj.Visibility)
        hold(doc, [obj.Name], {"kind": SUPPRESS, "root": obj.Name, "detail": "suppressed by the user"})
        if revealed:
            base_obj.Visibility = True
        if BYPASS_PROP not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", BYPASS_PROP, "FoamCAD",
                            "Consumers re-linked to the base while this feature is suppressed; JSON")
            obj.setEditorMode(BYPASS_PROP, 2)
        setattr(obj, BYPASS_PROP, json.dumps({"base": base, "consumers": consumers, "revealed": revealed}))
        obj.purgeTouched()


# -------------------------------------------------------- failures after a rebuild


def failed_after(doc, already: set) -> list:
    """Features that did not rebuild: newly Invalid, or an invalid result shape. Held features never count."""
    from . import loft_precheck  # noqa: PLC0415

    failed = []
    for obj in doc.Objects:
        if load(obj) is not None or obj.Name in already or _is_structural(obj):
            continue
        state = getattr(obj, "State", None) or ()
        broken = "Invalid" in state
        shape = getattr(obj, "Shape", None)
        if not broken and shape is not None and not shape.isNull() and not _is_profile(obj):
            try:
                broken = not valid_in_own_frame(shape) or loft_precheck.fault(obj) is not None  # BUG-2722
            except Exception:  # noqa: BLE001 - an unmeasurable shape is not a rebuild failure
                broken = False
        if broken:
            failed.append(obj)
    return failed


def _blend_hint(obj) -> str:
    """For a failed fillet/chamfer: which edges fail and the size that works (the located reason)."""
    from . import handlers as _h  # noqa: PLC0415
    from .browser import BLEND_PARAMETERS  # noqa: PLC0415

    size_param = BLEND_PARAMETERS.get(getattr(obj, "TypeId", ""))
    base = getattr(obj, "Base", None)
    edges = list(getattr(obj, "Edges", ()) or ())
    if not size_param or base is None or not edges or getattr(base, "Shape", None) is None:
        return ""
    if _MISSING_EDGE in (obj.getStatusString() or ""):
        return ""  # BUG-3067: the picked edge is gone; a size hint for whatever edge has its number would mislead
    try:
        return _h._blend_diagnosis(base.Shape, obj.TypeId, [int(e[0]) for e in edges], float(edges[0][1]),
                                   float(edges[0][2]), size_param)
    except Exception:  # noqa: BLE001 - the hint is a courtesy, never a new failure
        return ""


def _blend_location(obj) -> str:
    """Where a failed fillet/chamfer fails: its edges, base and size."""
    from .browser import BLEND_PARAMETERS  # noqa: PLC0415

    size_param = BLEND_PARAMETERS.get(getattr(obj, "TypeId", ""))
    edges = list(getattr(obj, "Edges", ()) or ())
    base = getattr(obj, "Base", None)
    if not size_param or not edges or base is None:
        return ""
    names = ", ".join(f"Edge{int(e[0])}" for e in edges)
    return f"{names} of {base.Name} at {size_param.lower()} {float(edges[0][1]):g} mm."


def mark_failures(ctx: HandlerContext, doc, failed: list, cause: str) -> list[dict]:
    """Turn failed features into error states (and what follows them into blocked ones). Returns the rows."""
    names = {o.Name for o in failed}
    rows: list[dict] = []
    roots = [o for o in failed if not (ancestors(doc, o.Name) & names)]
    for obj in roots:
        detail = _failure_detail(obj)
        hint = _blend_hint(obj)
        where = _blend_location(obj)
        reason = {"kind": ERROR, "root": obj.Name, "operation": ctx.command.command_id,
                  "detail": " ".join(part for part in (f"{detail}.", where, hint) if part), "cause": cause,
                  "chain": [obj.Name]}
        below = descendants(doc, obj.Name)
        hold(doc, [obj.Name], reason)
        blocked = {"kind": BLOCKED, "root": obj.Name, "cause": f"{obj.Label or obj.Name} is in an error state",
                   "detail": f"blocked: its input {obj.Label or obj.Name} failed to rebuild"}
        hold(doc, below, blocked)
        rows.append({"object": obj.Name, "label": obj.Label, "state": ERROR, "reason": reason["detail"],
                     "cause": cause, "blocked": below})
        ctx.modified.append(EntityRef("object", obj.Name))
    # a failure that is only downstream of another failure is covered above
    return rows


def settle(ctx: HandlerContext, doc, already: set, *, cause: str, on_failure: str) -> list[dict]:
    """After a rebuild: refuse (rolling the command back) or record error states for what failed."""
    from .feature_repair import say_lost  # noqa: PLC0415 - imports this module

    say_lost(ctx, doc, already)
    failed = failed_after(doc, already)
    if not failed:
        return []
    inside = [o.Name for o in failed if is_body_feature(o)]
    if on_failure == "refuse" or inside:
        raise GeometryError(
            f"{ctx.command.command_id}: {len(failed)} feature(s) failed to rebuild after {cause}: "
            f"{'; '.join(_failure_detail(o) + (' ' + _blend_hint(o) if _blend_hint(o) else '') for o in failed)}. "
            + (f" ({', '.join(inside)} belong to a PartDesign Body, which cannot keep a feature as an error "
               f"state, so the command was refused)" if inside and on_failure != "refuse" else "")
            + f" The previous revision is preserved.",
            [{"code": "REBUILD_FAILED", "operation": ctx.command.command_id, "object": o.Name,
              "native_error": o.getStatusString(), "cause": cause} for o in failed])
    rows = mark_failures(ctx, doc, failed, cause)
    for row in rows:
        ctx.warnings.append(
            f"{ctx.command.command_id}: {row['label'] or row['object']} could not rebuild ({row['reason']}); "
            f"it stays in the tree as an error state"
            + (f" and {len(row['blocked'])} feature(s) after it are blocked: {', '.join(row['blocked'])}"
               if row["blocked"] else "")
            + ". Edit its parameter or re-attach its reference with CAD.FEATURE.EDIT.")
    ctx.artifacts.append(OperationArtifact(kind="feature_errors", payload={"errors": rows}))
    return rows


def recompute(ctx: HandlerContext, doc) -> None:
    import time  # noqa: PLC0415

    started = time.perf_counter()
    if getattr(doc, "RecomputesFrozen", False) is True:
        doc.recompute(None, True)
    else:
        doc.recompute()
    ctx.add_time("recompute_s", time.perf_counter() - started)


def _record_all(ctx: HandlerContext, doc, names) -> None:
    for name in names:
        obj = doc.getObject(name)
        if obj is not None and not _is_structural(obj):
            _record(ctx, obj, created=False)


# ----------------------------------------------------------------- handlers


def _on_failure(ctx: HandlerContext) -> str:
    value = str(ctx.command.params.get("on_failure", "mark")).strip().lower()
    if value not in FAILURE_MODES:
        raise input_error(GeometryError(f"{ctx.command.command_id}: on_failure must be 'mark' or 'refuse'"))
    return value


def rollback(ctx: HandlerContext) -> None:
    """CAD.HISTORY.ROLLBACK: put the rollback bar on a feature, or roll forward (``roll_forward=True``)."""
    doc = _doc(ctx)
    params = ctx.command.params
    on_failure = _on_failure(ctx)
    already = invalid_names(doc, ctx)
    if params.get("roll_forward"):
        current = bar(doc)
        if current is None:
            ctx.warnings.append("CAD.HISTORY.ROLLBACK: the model is already fully computed; nothing to roll forward")
            return
        restored = release(doc, lambda _o, r: r["kind"] == ROLLBACK)
        restored += release_body_bars(doc)
        recompute(ctx, doc)
        rows = settle(ctx, doc, already - set(restored),
                      cause=f"rolling forward from {current['root']}", on_failure=on_failure)
        root = doc.getObject(current["root"])
        for base, over in left_shown(doc):  # a bar set and saved by an older version
            if root is not None and (base is root or base.Name in inputs_of(root)):
                ctx.warnings.append(f"CAD.HISTORY.ROLLBACK: {left_shown_text(base, over)}")
        _record_all(ctx, doc, restored)
        ctx.artifacts.append(OperationArtifact(kind="rollback", payload={
            "bar": None, "restored": restored, "errors": rows}))
        return
    target = _object(ctx, str(_require(ctx, "to")))
    position = str(params.get("position", "after")).strip().lower()
    if position not in BAR_POSITIONS:
        raise input_error(GeometryError("CAD.HISTORY.ROLLBACK: position must be 'after' or 'before'"))
    if _is_structural(target):
        raise input_error(GeometryError(f"CAD.HISTORY.ROLLBACK: {target.Name} is not a model feature"))
    if is_body_feature(target):  # BUG-632: inside a Body the bar is the Body's Tip
        held = set_body_bar(doc, target, position)
        recompute(ctx, doc)
        ctx.modified.append(EntityRef("object", target.Name))
        ctx.modified.append(EntityRef("object", body_of(target).Name))
        ctx.artifacts.append(OperationArtifact(kind="rollback", payload={
            "bar": {"root": target.Name, "position": position}, "held": held,
            "body": body_of(target).Name, "tip": body_of(target).Tip.Name if body_of(target).Tip else None}))
        return
    _require_holdable(ctx, doc, [target.Name, *descendants(doc, target.Name)])
    held = set_bar(doc, target.Name, position)
    recompute(ctx, doc)
    ctx.modified.append(EntityRef("object", target.Name))
    _record_all(ctx, doc, held)
    if not held:
        # BUG-3333 (W7-X7): "rolled back to Pull" with nothing behind the bar left Roll Forward greyed and the
        # user guessing; the bar holds the features built from the target, and there are none.
        ctx.warnings.append(
            f"CAD.HISTORY.ROLLBACK: nothing is built from {target.Label or target.Name}, so no feature is behind "
            f"the bar and the model stays fully computed (Roll Forward has nothing to do). Roll back to a feature "
            f"that others are built from.")
    ctx.artifacts.append(OperationArtifact(kind="rollback", payload={
        "bar": {"root": target.Name, "position": position}, "held": held}))


def hold_suppressed(doc, target, below) -> None:
    """Hold *target*, and with it the features *below* it, as suppressed by the user."""
    hold(doc, [target.Name], {"kind": SUPPRESS, "root": target.Name, "detail": "suppressed by the user"})
    child = {"kind": SUPPRESS, "root": target.Name,
             "detail": f"suppressed because its parent {target.Label or target.Name} is suppressed"}
    hold(doc, below, child)
    reveal_inputs(doc, [target.Name])


def suppress(ctx: HandlerContext) -> None:
    """CAD.FEATURE.SUPPRESS: suppress (default) or unsuppress a feature; dependents go with it, and are reported."""
    doc = _doc(ctx)
    params = ctx.command.params
    target = _object(ctx, str(_require(ctx, "object")))
    wanted = params.get("suppressed", True)
    if not isinstance(wanted, bool):
        raise input_error(GeometryError("CAD.FEATURE.SUPPRESS: suppressed must be true or false"))
    policy = str(params.get("dependents", "suppress")).strip().lower()
    if policy not in DEPENDENT_MODES:
        raise input_error(GeometryError("CAD.FEATURE.SUPPRESS: dependents must be 'suppress' or 'refuse'"))
    if _is_structural(target):
        raise input_error(GeometryError(f"CAD.FEATURE.SUPPRESS: {target.Name} is not a model feature"))
    on_failure = _on_failure(ctx)
    already = invalid_names(doc, ctx)
    if is_body_feature(target):  # BUG-632: PartDesign features carry a native Suppressed flag
        _suppress_body_feature(ctx, doc, target, wanted, already, on_failure)
        return
    below = descendants(doc, target.Name)
    if wanted:
        if policy == "refuse" and below:
            raise GeometryError(
                f"CAD.FEATURE.SUPPRESS: suppressing {target.Name} would also suppress {len(below)} dependent "
                f"feature(s): {', '.join(below)}. Pass dependents='suppress' to allow it.")
        _require_holdable(ctx, doc, [target.Name, *below])
        hold_suppressed(doc, target, below)
        recompute(ctx, doc)
        ctx.modified.append(EntityRef("object", target.Name))
        _record_all(ctx, doc, below)
        report = {"object": target.Name, "suppressed": True, "dependents": below}
        if below:
            ctx.warnings.append(
                f"CAD.FEATURE.SUPPRESS: {len(below)} dependent feature(s) are suppressed with "
                f"{target.Label or target.Name}: {', '.join(below)}")
        ctx.artifacts.append(OperationArtifact(kind="feature_suppress", payload=report))
        return
    parent = suppressed_parent(doc, target)
    if parent:
        raise GeometryError(
            f"CAD.FEATURE.SUPPRESS: {target.Name} is suppressed because its parent {parent} is; "
            f"unsuppress {parent} instead.")
    if not suppressed_state(target) and not any(r["kind"] == SUPPRESS for r in reasons(target)):
        ctx.warnings.append(f"CAD.FEATURE.SUPPRESS: {target.Name} is not suppressed; nothing to restore")
        return
    restored = release_suppressed(doc, target)
    recompute(ctx, doc)
    rows = settle(ctx, doc, already - set(restored), cause=f"unsuppressing {target.Name}", on_failure=on_failure)
    ctx.modified.append(EntityRef("object", target.Name))
    _record_all(ctx, doc, restored)
    ctx.artifacts.append(OperationArtifact(kind="feature_suppress", payload={
        "object": target.Name, "suppressed": False, "restored": restored, "errors": rows}))


def passes_base(obj) -> bool:
    """F-3-1: whether *obj* shows its base because of suppressions: a suppressed feature, a pattern whose features are
    all suppressed, or a Body that holds no other features."""
    if getattr(obj, "Suppressed", False):
        return True
    if getattr(obj, "TypeId", "") == "PartDesign::Body":
        features = [f for f in body_features(obj) if f.isDerivedFrom("PartDesign::Feature")
                    and f.TypeId != "PartDesign::FeatureBase"]
        return bool(features) and all(map(passes_base, features))
    originals = getattr(obj, "Originals", None)
    return bool(originals) and all(getattr(o, "Suppressed", False) for o in originals)


def outdated_patterns(doc) -> list[str]:
    """F-3-1: the patterns that show an old shape although all their features are suppressed, as files up to 1.1.6 hold
    them. The next rebuild of such a pattern takes that shape away."""
    found = []
    for obj in doc.Objects:
        base = getattr(obj, "BaseFeature", None)
        if not getattr(obj, "Originals", None) or base is None or getattr(obj, "Suppressed", False) or not passes_base(obj):
            continue
        mine, below = obj.Shape, base.Shape
        if len(mine.Faces) != len(below.Faces) or abs(mine.Volume - below.Volume) > 1e-6 * max(1.0, abs(below.Volume)):
            found.append(obj.Name)
    return found


def lost_place_warning(obj) -> str:
    """F-12-27: what to say when *obj* is restored, or "". Ask before the change. A suppressed primitive of an older
    file did not keep its placement. An attached one finds its place again; every other PartDesign feature takes it
    from its sketch or its base."""
    if (not getattr(obj, "Suppressed", False) or not obj.isDerivedFrom("PartDesign::FeaturePrimitive")
            or getattr(obj, "SuppressedPlacement", None) or getattr(obj, "MapMode", "Deactivated") != "Deactivated"):
        return ""
    body = body_of(obj) or obj
    return (f"This file was saved without the place of {obj.Label} while it was suppressed. It now "
            f"stands at the origin of {body.Label}; set its placement again.")


def _suppress_body_feature(ctx: HandlerContext, doc, target, wanted: bool, already: set, on_failure: str) -> None:
    if bool(getattr(target, "Suppressed", False)) == wanted:
        ctx.warnings.append(f"CAD.FEATURE.SUPPRESS: {target.Name} is already "
                            f"{'suppressed' if wanted else 'not suppressed'}; nothing to do")
        return
    body = body_of(target)
    later = [o.Name for o in body_features(body) if body.Group.index(o) > body.Group.index(target)]
    lost = lost_place_warning(target)
    target.Suppressed = wanted
    recompute(ctx, doc)
    broken = [o for o in body.Group if o.Name not in already and "Invalid" in (getattr(o, "State", None) or ())]
    if broken:  # a sketch attached to the suppressed feature's faces cannot be re-attached by name: refuse
        raise GeometryError(
            f"CAD.FEATURE.SUPPRESS: {'suppressing' if wanted else 'unsuppressing'} {target.Name} leaves "
            f"{', '.join(o.Label or o.Name for o in broken)} unable to rebuild (a sketch attached to "
            f"{target.Name}'s faces loses its reference). Move that sketch's attachment first, or roll back "
            f"before {target.Name} instead. The previous revision is preserved.",
            [{"code": "REBUILD_FAILED", "operation": "CAD.FEATURE.SUPPRESS", "object": o.Name,
              "native_error": o.getStatusString(), "cause": target.Name} for o in broken])
    rows = settle(ctx, doc, already, cause=f"{'suppressing' if wanted else 'unsuppressing'} {target.Name}",
                  on_failure=on_failure)
    ctx.modified.append(EntityRef("object", target.Name))
    if lost and not wanted:
        ctx.warnings.append(lost)
    if wanted:
        for pattern in body.Group:  # F-3-1
            if target in (getattr(pattern, "Originals", None) or ()) and passes_base(pattern):
                ctx.warnings.append(f"{pattern.Label} has nothing left to repeat while {target.Label} is suppressed.")
    if later and wanted:
        ctx.warnings.append(
            f"CAD.FEATURE.SUPPRESS: {', '.join(later)} stay in the Body and now build on the feature before "
            f"{target.Label or target.Name}")
    ctx.artifacts.append(OperationArtifact(kind="feature_suppress", payload={
        "object": target.Name, "suppressed": wanted, "dependents": [], "rebased": later if wanted else [],
        "body": body.Name, "errors": rows}))


# ----------------------------------------------------------- edit / repair


#: Features that take material away from the one before them.
_CUTS = ("PartDesign::Hole", "PartDesign::Pocket", "PartDesign::Groove", "Part::Cut")


def _removes(obj):
    """Whether the subtractive feature `obj` takes material from its base; None when that cannot be said."""
    base = getattr(obj, "Base" if obj.TypeId == "Part::Cut" else "BaseFeature", None)
    shape, before = getattr(obj, "Shape", None), getattr(base, "Shape", None)
    if (shape is None or before is None or shape.isNull() or before.isNull() or getattr(obj, "Suppressed", False)
            or load(obj) is not None or "Invalid" in (getattr(obj, "State", None) or ())):
        return None
    if len(shape.Faces) != len(before.Faces):  # no volume needs to be measured
        return True
    return before.Volume - shape.Volume > 1e-9 * max(1.0, before.Volume)


def cutting(target) -> list:
    """PLAN-038 F-3-7: names of `target` and the features after it that take material away now."""
    return [o.Name for o in dict.fromkeys([target, *(getattr(target, "InListRecursive", None) or ())])
            if (getattr(o, "TypeId", "") in _CUTS or getattr(o, "TypeId", "").startswith("PartDesign::Subtractive"))
            and _removes(o)]


def say_idle_cuts(ctx: HandlerContext, names) -> None:
    """A notice for each of `names` (from `cutting`, before an edit) that takes nothing away any more."""
    for name in names:
        obj = ctx.document.getObject(name)
        if obj is not None and _removes(obj) is False:
            body = body_of(obj) or obj.Base
            ctx.warnings.append(f"{obj.Label} no longer removes anything from {body.Label}.")


def _set_parameter(ctx: HandlerContext, obj, prop: str, value) -> str:
    """Write one parameter (blend size, edge list, or an editable dimension). Returns 'old -> new' text."""
    from .browser import BLEND_PARAMETERS, blend_side  # noqa: PLC0415
    from .drivers import refuse_driven  # noqa: PLC0415 - F-12-1

    if blend_side(obj, prop):
        from .features import set_blend_size  # noqa: PLC0415

        return set_blend_size(obj, prop, value)
    if prop == "Edges" and obj.TypeId in BLEND_PARAMETERS:
        if not isinstance(value, (list, tuple)) or not value or not all(isinstance(i, int) for i in value):
            raise input_error(GeometryError("Edges must be a non-empty list of 1-based edge indices"))
        old = [int(e[0]) for e in obj.Edges]
        first = obj.Edges[0]
        obj.Edges = [(int(i), first[1], first[2]) for i in value]
        return f"Edges {old} -> {[int(i) for i in value]}"
    from .replay_feature import decimal_name, widen  # noqa: PLC0415
    from .solid_edit import set_body_limit  # noqa: PLC0415

    prop = decimal_name(obj, prop)
    limit = set_body_limit(obj, prop, value)
    if limit:
        return limit
    if prop not in obj.PropertiesList:
        raise input_error(GeometryError(f"{obj.Name} has no property {prop}"))
    kind = obj.getTypeIdOfProperty(prop)
    refuse_driven(obj, prop)
    prop = widen(obj, prop, value)
    kind = obj.getTypeIdOfProperty(prop)
    old = getattr(obj, prop)
    old_text = getattr(old, "UserString", None) or str(old)
    if kind in ("App::PropertyLength", "App::PropertyDistance"):
        new = to_mm(value)
    elif kind == "App::PropertyAngle":
        new = to_deg(value)
    elif kind == "App::PropertyBool":
        if not isinstance(value, bool):
            raise GeometryError("A Boolean property requires true or false")
        new = value
    elif kind in ("App::PropertyInteger", "App::PropertyIntegerConstraint"):
        if isinstance(value, bool) or not isinstance(value, int):
            raise GeometryError("An integer property requires an integer")
        new = value
    elif kind in ("App::PropertyFloat", "App::PropertyQuantity", "App::PropertyQuantityConstraint"):
        # BUG-1613: PartDesign Fillet.Radius / Chamfer.Size are PropertyQuantityConstraint (a bounded length)
        new = to_scalar(value, bare_ok=True) if kind == "App::PropertyFloat" else to_mm(value)
    else:
        raise GeometryError(f"{prop} is not an editable dimension")
    from .bim_ops import before_size_edit  # noqa: PLC0415 - as CAD.FEATURE.SET does
    from .features import set_dimension  # noqa: PLC0415

    before_size_edit(obj, prop, new)
    set_dimension(obj, prop, new)
    return f"{prop} {old_text} -> {getattr(getattr(obj, prop), 'UserString', None) or new}"


def _swap_member(members: list[str], replace: str | None, target_name: str, label: str) -> list[str]:
    """*members* with the one named *replace* swapped for *target_name* (BUG-2269)."""
    if replace is None:
        if len(members) == 1:
            replace = members[0]
        else:
            raise input_error(GeometryError(
                f"CAD.FEATURE.EDIT: {label} references several objects ({', '.join(members)}); "
                f"name the one to swap in reattach_replace"))
    if replace not in members:
        raise input_error(GeometryError(
            f"CAD.FEATURE.EDIT: {replace!r} is not a member of {label} ({', '.join(members)})"), "MISSING_REFERENCE")
    return [target_name if name == replace else name for name in members]


def _swap_on_path(doc, obj, prop: str, old: list, new: list) -> None:
    """PLAN-038 F-2-17: the hidden path of a sweep runs between the same sections as the sweep, so it takes the swap too."""
    from .sweep_span import is_span  # noqa: PLC0415

    if prop == "Sections":
        for user in {o for name in old for o in doc.getObject(name).InList if is_span(o)}:
            if obj in user.InList or load(obj) is not None:
                user.Sections = [doc.getObject(dict(zip(old, new)).get(o.Name, o.Name)) for o in user.Sections]


def _reattach(doc, obj, prop: str, target_name: str, replace: str | None = None) -> str:
    """Point one link property of *obj* (live or held) at another object; keeps sub-element names.

    A list link (Loft Sections, MultiFuse Shapes) swaps the member named *replace* for the target in place,
    so the order and every other member stay (BUG-2269).
    """
    target = doc.getObject(target_name)
    if target is None:
        raise input_error(GeometryError(f"CAD.FEATURE.EDIT: no object named {target_name!r}"), "MISSING_REFERENCE")
    if replace is not None and doc.getObject(replace) is None:
        raise input_error(GeometryError(f"CAD.FEATURE.EDIT: no object named {replace!r}"), "MISSING_REFERENCE")
    record = load(obj)
    if record is not None and not record.get("shell"):
        item = record["links"].get(prop)
        if item is None:
            raise input_error(GeometryError(f"{obj.Name} has no stored reference {prop!r}; "
                                            f"it has {sorted(record['links'])}"))
        old = item["v"]
        if item["t"] == "link":
            item["v"] = target_name
        elif item["t"] == "sub":
            item["v"] = [target_name, list(old[1])]
        elif item["t"] == "list":
            item["v"] = _swap_member(list(old), replace, target_name, f"{obj.Name}.{prop}")
            _swap_on_path(doc, obj, prop, old, item["v"])
            _save(obj, record)
            return f"{prop} {replace or old[0]} -> {target_name}"
        elif item["t"] == "sublist":
            names = [entry[0] for entry in old]
            swapped = _swap_member(names, replace, target_name, f"{obj.Name}.{prop}")
            item["v"] = [[new, list(entry[1])] for new, entry in zip(swapped, old)]
            _save(obj, record)
            return f"{prop} {replace or names[0]} -> {target_name}"
        else:
            raise GeometryError(f"CAD.FEATURE.EDIT: {prop} has an unknown stored link kind {item['t']!r}")
        _save(obj, record)
        return f"{prop} {old if isinstance(old, str) else old[0]} -> {target_name}"
    kind = obj.getTypeIdOfProperty(prop) if prop in obj.PropertiesList else ""
    if kind in _LINK_LIST:
        current = list(getattr(obj, prop))
        swapped = _swap_member([o.Name for o in current], replace, target_name, f"{obj.Name}.{prop}")
        old_name = replace or current[0].Name
        setattr(obj, prop, [target if name == target_name else doc.getObject(name) for name in swapped])
        _swap_on_path(doc, obj, prop, [o.Name for o in current], swapped)
        return f"{prop} {old_name} -> {target_name}"
    if kind in _LINK_SUBLIST:
        current = list(getattr(obj, prop))
        swapped = _swap_member([o.Name for o, _subs in current], replace, target_name, f"{obj.Name}.{prop}")
        old_name = replace or current[0][0].Name
        setattr(obj, prop, [(doc.getObject(name), list(subs)) for name, (_o, subs) in zip(swapped, current)])
        return f"{prop} {old_name} -> {target_name}"
    if kind not in _LINK_SINGLE | _LINK_SUB:
        raise input_error(GeometryError(f"{obj.Name}.{prop} is not a link reference"))
    current = getattr(obj, prop)
    if prop == "ReferenceAxis" and obj.TypeId in ("PartDesign::Revolution", "PartDesign::Groove"):
        from .partdesign import axis_helpers, retarget_axis  # noqa: PLC0415

        # BUG-2487: keep the picked edge's own name (a binder's Edge1 stands for its support's edge)
        helper = next(iter(axis_helpers(obj)), None)
        bound = list(helper.Support[0][1]) if helper is not None and helper.TypeId.endswith("SubShapeBinder") else None
        old_name = current[0].Name if current else "none"
        retarget_axis(doc, obj, target, bound if bound else (list(current[1]) if current else []))
        return f"{prop} {old_name} -> {target_name}"
    if kind in _LINK_SINGLE:
        old_name = current.Name if current is not None else "none"
        setattr(obj, prop, target)
    else:
        old_name = current[0].Name if current else "none"
        setattr(obj, prop, (target, list(current[1]) if current else []))
    return f"{prop} {old_name} -> {target_name}"


def edit(ctx: HandlerContext) -> None:
    """CAD.FEATURE.EDIT: edit a parameter, re-attach a reference, or just retry; failures become error states.

    On a feature in an error state this is the repair: the corrected definition is rebuilt together with the
    features blocked behind it. Nothing is recorded as failed unless the rebuild still fails.
    """
    from .bound_inputs import reattached  # noqa: PLC0415

    doc = _doc(ctx)
    params = ctx.command.params
    target = _object(ctx, str(_require(ctx, "object")))
    on_failure = _on_failure(ctx)
    prop, attach = params.get("property"), params.get("reattach_property")
    if (prop is None) != ("value" not in params):
        raise input_error(GeometryError("CAD.FEATURE.EDIT: property and value go together"))
    if attach is not None and "reattach_to" not in params:
        raise input_error(GeometryError("CAD.FEATURE.EDIT: reattach_property needs reattach_to"))
    already = invalid_names(doc, ctx)
    cuts = cutting(target)
    changes = []
    if prop is not None:
        changes.append(f"{target.Label or target.Name}.{_set_parameter(ctx, target, str(prop), params['value'])}")
    if attach is not None:
        changes.append(f"{target.Label or target.Name}." + reattached(
            ctx, target, str(attach), str(params["reattach_to"]), params.get("reattach_replace"), _reattach))
    cause = "; ".join(changes) if changes else f"retrying {target.Label or target.Name}"
    if load(target) is not None and not load(target).get("shell"):
        target.purgeTouched()  # a held feature is edited in its stored definition, never recomputed
    # F-2-2: a feature that failed because of an earlier value of *target* is tried again as well
    roots = {target.Name, *descendants(doc, target.Name)} if prop is not None or attach is not None else {target.Name}
    healing = [o.Name for o in doc.Objects if any(
        r["kind"] in (ERROR, BLOCKED) and r.get("root") in roots for r in reasons(o))]
    restored: list[str] = []
    if healing:
        restored = release(doc, lambda _o, r: r["kind"] in (ERROR, BLOCKED) and r.get("root") in roots)
    recompute(ctx, doc)
    label = target.Label or target.Name
    if not changes:
        # A retry that fails again would only record the same error state as a new, empty step (23A A4-structure2):
        # commit nothing and say why, whatever on_failure asks.
        again = failed_after(doc, already - set(restored))
        if again:
            raise GeometryError(
                f"CAD.FEATURE.EDIT: retrying {label} changed nothing: it still fails to rebuild ("
                + "; ".join(" ".join(part for part in (f"{_failure_detail(o)}.", _blend_location(o), _blend_hint(o))
                                     if part) for o in again)
                + ") Edit its parameter or re-attach its reference instead. The previous revision is preserved.",
                [{"code": "REBUILD_FAILED", "operation": ctx.command.command_id, "object": o.Name,
                  "native_error": o.getStatusString(), "cause": cause} for o in again])
    rows = settle(ctx, doc, already - set(restored), cause=cause, on_failure=on_failure)
    say_idle_cuts(ctx, cuts)
    ctx.modified.append(EntityRef("object", target.Name))
    _record_all(ctx, doc, restored)
    if prop is not None:
        from .bim_ops import after_size_edit  # noqa: PLC0415

        after_size_edit(ctx, target, str(prop))
    ctx.artifacts.append(OperationArtifact(kind="feature_edit", payload={
        "object": target.Name, "change": changes, "repaired": [n for n in healing if load(doc.getObject(n)) is None],
        "errors": rows}))
    if not rows and healing:
        ctx.warnings.append(f"CAD.FEATURE.EDIT: {target.Name} rebuilt; {len(restored)} feature(s) recomputed")
    elif not changes and not healing:
        state = state_of(target)
        ctx.no_change = (
            f"CAD.FEATURE.EDIT: {label} already rebuilds without an error; retrying it, nothing changed"
            if state["kind"] == "ok" else
            f"CAD.FEATURE.EDIT: {label} has no error of its own to retry ({state['reason'] or state['kind']}); "
            f"nothing changed" + (f". Fix {state['root']} first" if state["kind"] == BLOCKED and state["root"] else ""))
        ctx.warnings.append(ctx.no_change)


# ------------------------------------------------------------------- insert


def insert_anchor(doc, current: dict | None) -> str | None:
    """The feature a new feature is inserted after when the bar is at *current* (None: no bar)."""
    if current is None:
        return None
    root = doc.getObject(current["root"])
    if root is None:
        return None
    if current["position"] == "after":
        return root.Name
    sources = [n for n in inputs_of(root) if doc.getObject(n) is not None and not _is_profile(doc.getObject(n))]
    return sources[0] if sources else None


def _collinear_neighbours(edge, shape) -> int:
    """How many other straight edges of *shape* lie on this edge's line and touch one of its ends."""
    def ends(e):
        return (e.valueAt(e.FirstParameter), e.valueAt(e.LastParameter))

    p0, p1 = ends(edge)
    axis = p1 - p0
    length = axis.Length
    if length <= 0.0:
        return 0
    axis = axis * (1.0 / length)
    tol = 1e-6 * max(1.0, length)
    count = 0
    for other in shape.Edges:
        if type(other.Curve).__name__ != "Line" or other.isSame(edge):
            continue
        q0, q1 = ends(other)
        on_line = all(((q - p0) - axis * ((q - p0).dot(axis))).Length <= tol for q in (q0, q1))
        touches = any(math.dist((a.x, a.y, a.z), (b.x, b.y, b.z)) <= tol for a in (p0, p1) for b in (q0, q1))
        count += int(on_line and touches)
    return count


def _edge_signature(edge, shape=None):
    """The geometry an edge is recognised by after the numbering changes (``semantic.identity.EdgeSig``).

    With the *shape* the edge belongs to, a straight edge also records how many collinear edges touch it, so an
    edge that is only shortened or lengthened (a chamfer at its end) is followed instead of reported lost.
    """
    from ..semantic.identity import EdgeSig  # noqa: PLC0415

    def vec(v):
        return (v.x, v.y, v.z)

    geom = type(edge.Curve).__name__
    first, last = edge.FirstParameter, edge.LastParameter
    round_ = geom.startswith("Circle")
    return EdgeSig(geom=geom, mid=vec(edge.valueAt((first + last) / 2.0)), length=float(edge.Length),
                   radius=float(edge.Curve.Radius) if round_ else None,
                   p0=vec(edge.valueAt(first)) if geom == "Line" else None,
                   p1=vec(edge.valueAt(last)) if geom == "Line" else None,
                   center=vec(edge.Curve.Center) if round_ else None,
                   collinear_neighbours=_collinear_neighbours(edge, shape) if geom == "Line" and shape is not None else None)


def _base_name(follower) -> str:
    """Name of the object a fillet/chamfer is built on (live, or stored while it is held)."""
    record = load(follower)
    if record is not None and not record.get("shell"):
        item = record["links"].get("Base")
        return (item["v"] if item["t"] == "link" else item["v"][0]) if item and item["v"] else ""
    base = getattr(follower, "Base", None)
    return base.Name if base is not None else ""


def remap_blend_edges(follower, old_shape, new_shape) -> dict:
    """BUG-631: re-number a fillet/chamfer's stored edge indices when its base changes to ``new_shape``.

    The edges are stored as positions in the base's edge list; a feature inserted before the blend renumbers
    them, so the old numbers name other edges (or none). Each stored edge is recognised on the new shape by
    its geometry (``classify_edge_reference``); only an unchanged or translated edge is followed. Returns
    ``{"remapped": {old: new}, "unresolved": [old, ...]}``; the property is rewritten only when every edge
    resolved (radii are kept), otherwise it is left for the user to repair.
    """
    from ..semantic.identity import RefStatus, classify_edge_reference  # noqa: PLC0415

    stored = list(getattr(follower, "Edges", ()) or ())
    if not stored or old_shape is None or new_shape is None or old_shape.isNull() or new_shape.isNull():
        return {"remapped": {}, "unresolved": []}
    old_edges, live = old_shape.Edges, {}
    for i, edge in enumerate(new_shape.Edges, start=1):
        live[f"Edge{i}"] = _edge_signature(edge)
    mapping: dict[int, int] = {}
    unresolved: list[int] = []
    for row in stored:
        index = int(row[0])
        if not 1 <= index <= len(old_edges):
            unresolved.append(index)
            continue
        found = classify_edge_reference(_edge_signature(old_edges[index - 1], old_shape), live)
        if found.status in (RefStatus.SAME, RefStatus.MOVED) and found.candidates:
            mapping[index] = int(found.candidates[0].key[4:])
        else:
            unresolved.append(index)
    if unresolved or all(old == new for old, new in mapping.items()):
        return {"remapped": {}, "unresolved": unresolved}
    follower.Edges = [(mapping[int(row[0])], row[1], row[2]) for row in stored]
    return {"remapped": {k: v for k, v in mapping.items() if k != v}, "unresolved": []}


def _splice(ctx: HandlerContext, doc, after: str, followers: list[str], already: set, *, bar_set: bool,
            on_failure: str) -> dict:
    """Make the feature just built on *after* the new input of everything that was built on *after*."""
    made = [doc.getObject(r.identifier) for r in ctx.created]
    built = [o for o in made if o is not None and after in [x.Name for x in o.OutList]]
    if not built:
        raise GeometryError(f"{ctx.command.command_id} did not build on {after}, so it cannot be spliced in after it")
    new = built[-1]
    made_names = {o.Name for o in made if o is not None}
    from .browser import BLEND_PARAMETERS  # noqa: PLC0415

    remapped: dict[str, dict] = {}
    old_shape = getattr(doc.getObject(after), "Shape", None)
    for name in followers:
        follower = doc.getObject(name)
        if (follower is not None and name not in made_names and name != new.Name
                and follower.TypeId in BLEND_PARAMETERS and _base_name(follower) == after):
            result = remap_blend_edges(follower, old_shape, getattr(new, "Shape", None))
            if load(follower) is not None:
                follower.purgeTouched()  # a held feature is edited in its stored definition only
            if result["remapped"] or result["unresolved"]:
                remapped[name] = result
    lost = {name: result["unresolved"] for name, result in remapped.items() if result["unresolved"]}
    if lost and on_failure == "refuse":
        raise GeometryError(
            f"{ctx.command.command_id}: {'; '.join(f'{n} refers to edge(s) {e}' for n, e in lost.items())} that no "
            f"longer exist on {new.Label or new.Name}; building it on the new shape would fillet or chamfer other "
            f"edges. Choose 'keep it as an error state' to insert anyway, then re-pick the edges. "
            f"The previous revision is preserved.")
    spliced = [name for name in followers if name not in made_names and name != new.Name
               and replace_input(doc, doc.getObject(name), after, new.Name)]
    marked: list[dict] = []
    for name, edges in lost.items():  # never let a blend build on edges that are now other edges
        follower = doc.getObject(name)
        reason = {"kind": ERROR, "root": name, "operation": ctx.command.command_id,
                  "detail": f"{follower.Label or name}: edge(s) {edges} no longer exist on {new.Label or new.Name}; "
                            f"re-pick them (Edges) to rebuild it",
                  "cause": f"inserting {new.Label or new.Name} after {after}", "chain": [name]}
        below = descendants(doc, name)
        hold(doc, [name], reason)
        hold(doc, below, {"kind": BLOCKED, "root": name, "cause": f"{follower.Label or name} is in an error state",
                          "detail": f"blocked: its input {follower.Label or name} failed to rebuild"})
        marked.append({"object": name, "label": follower.Label, "state": ERROR, "reason": reason["detail"],
                       "cause": reason["cause"], "blocked": below})
        ctx.warnings.append(
            f"{ctx.command.command_id}: {follower.Label or name} refers to edge(s) {edges} that no longer exist on "
            f"{new.Label or new.Name}; it stays in the tree as an error state"
            + (f" and {len(below)} feature(s) after it are blocked: {', '.join(below)}" if below else "")
            + ". Re-pick its edges with Fix Feature (or CAD.FEATURE.EDIT, property Edges).")
    if bar_set:
        set_bar(doc, new.Name, "after")
    recompute(ctx, doc)
    rows = marked + settle(ctx, doc, already, cause=f"inserting {new.Label or new.Name} after {after}",
                           on_failure=on_failure)
    _record_all(ctx, doc, spliced)
    payload = {"inserted": new.Name, "after": after, "spliced": spliced, "errors": rows, "bar": bar(doc),
               "remapped_edges": {n: r["remapped"] for n, r in remapped.items() if r["remapped"]}}
    ctx.artifacts.append(OperationArtifact(kind="history_insert", payload=payload))
    if spliced:
        ctx.warnings.append(f"{ctx.command.command_id}: inserted {new.Label or new.Name} after {after}; "
                            f"{', '.join(spliced)} now build on it")
    for name, result in remapped.items():
        if result["remapped"]:
            ctx.warnings.append(f"{ctx.command.command_id}: {name}'s edges were renumbered to follow the same "
                                f"geometry on {new.Label or new.Name}: "
                                + ", ".join(f"Edge{a} -> Edge{b}" for a, b in sorted(result["remapped"].items())))
    return payload


def make_insert_handler(facade):
    """CAD.HISTORY.INSERT, bound to the facade whose checks each inner operation reuses."""

    def insert(ctx: HandlerContext) -> None:
        from ..facade import params as params_contract  # noqa: PLC0415
        from ..facade.batch import admitted, _merge  # noqa: PLC0415
        from ..facade.dispatch import LifecycleTrace  # noqa: PLC0415
        from ..facade.envelope import Command  # noqa: PLC0415
        from . import linked_edit  # noqa: PLC0415

        doc = _doc(ctx)
        params = ctx.command.params
        operation = str(_require(ctx, "operation"))
        inner_params = dict(params.get("params") or {})
        if operation not in admitted() or operation not in facade._handlers or operation.startswith(
                ("CAD.HISTORY.", "CAD.BATCH", "CAD.FEATURE.")):
            raise input_error(GeometryError(
                f"CAD.HISTORY.INSERT: {operation} cannot be inserted; give an in-document modelling operation"))
        on_failure = _on_failure(ctx)
        current = bar(doc)
        after = params.get("after")
        if after is None:
            after = insert_anchor(doc, current)
            if after is None:
                raise input_error(GeometryError(
                    "CAD.HISTORY.INSERT: no rollback bar is set; roll back to a feature first or pass after="))
        if doc.getObject(str(after)) is None:
            raise input_error(GeometryError(f"CAD.HISTORY.INSERT: no object named {after!r}"), "MISSING_REFERENCE")
        after = str(after)
        if "base" in params_contract.DECLARED.get(operation, ()) and "base" not in inner_params:
            inner_params["base"] = after
        if inner_params.get("base") == after:
            try:  # BUG-4747: an edit of a linked copy or component is made on its source, so it is inserted there
                redirect = linked_edit.resolve(doc, operation, inner_params)
            except ValueError as exc:
                raise GeometryError(f"CAD.HISTORY.INSERT: {exc}") from None
            if redirect is not None:
                after = redirect.source.Name
        if is_body_feature(doc.getObject(after)):
            raise input_error(GeometryError(
                f"CAD.HISTORY.INSERT: {after} is a PartDesign Body feature; a Body inserts new features after its "
                f"Tip. Roll back to {after} (CAD.HISTORY.ROLLBACK) and add the feature in the Body instead."))
        followers = users_of(doc, after)
        already = invalid_names(doc, ctx)
        child = Command(command_id=operation, actor=ctx.command.actor, source=ctx.command.source,
                        expected_revision=ctx.command.expected_revision,
                        idempotency_key=f"{ctx.command.idempotency_key}#insert", params=inner_params,
                        mode=ctx.command.mode, cancellation_token=ctx.command.cancellation_token)
        facade._validate(child, LifecycleTrace())
        sub = HandlerContext(command=child, revision=ctx.revision, regions=ctx.regions, policy=ctx.policy,
                             document=ctx.document, dry_run=ctx.dry_run)
        linked_edit.run(sub, facade._handlers[operation])
        _merge(ctx, sub)
        _splice(ctx, doc, after, followers, already, bar_set=current is not None, on_failure=on_failure)

    return insert


def _at_the_bar(facade, operation: str, inner):
    """Wrap a creation operation: built on the feature the rollback bar sits on, it inserts there (PM-1)."""

    def wrapped(ctx: HandlerContext) -> None:
        doc = ctx.document
        current = bar(doc) if doc is not None else None
        anchor = insert_anchor(doc, current)
        if anchor is None or str(ctx.command.params.get("base")) != anchor:
            return inner(ctx)
        followers = users_of(doc, anchor)
        already = invalid_names(doc, ctx)
        inner(ctx)
        if any(doc.getObject(r.identifier) is not None and anchor in [x.Name for x in doc.getObject(r.identifier).OutList]
               for r in ctx.created):
            _splice(ctx, doc, anchor, followers, already, bar_set=True, on_failure="mark")
        return None

    wrapped.__wrapped__ = inner
    wrapped.__doc__ = inner.__doc__
    return wrapped


REORDER_DIRECTIONS = ("earlier", "later")
#: Features that make material from a sketch; every other solid feature needs a solid before it.
_STARTS_A_BODY = ("PartDesign::Pad", "PartDesign::Revolution", "PartDesign::Loft", "PartDesign::Pipe",
                  "PartDesign::Helix")
#: The solid a Body was made on (its BaseFeature), always its first feature.
_BASE_SOLID = "PartDesign::FeatureBase"


def _feature_block(body, feature) -> list:
    """The feature plus the sketches/datums only it uses (they travel with it in the tree)."""
    group = list(body.Group)
    companions = [o for o in feature.OutList
                  if o in group and not is_body_feature(o) and o.TypeId != "App::Origin"
                  and all(user is feature or user not in group for user in o.InList)]
    return sorted(companions, key=group.index) + [feature]


def _on_the_same_line(old, new) -> bool:
    """Whether the edge `new` lies where `old` did: the same, or longer or shorter at its ends."""
    import Part  # noqa: PLC0415

    if type(old.Curve).__name__ != type(new.Curve).__name__:
        return False
    return any(a.distToShape(Part.Vertex(b.valueAt((b.FirstParameter + b.LastParameter) / 2.0)))[0] <= 1e-6
               for a, b in ((old, new), (new, old)))


def _keep_edges(ctx: HandlerContext, doc, body, blends: dict) -> None:
    """PLAN-038 F-3-9: put the fillets and chamfers of `body` (`blends`: name -> base, edges, base shape before the
    move) on the edges they were on. Nothing moves in space by a change of order, so an edge found elsewhere is
    another edge, and the move is refused."""
    from .edge_refind import describe, resolve  # noqa: PLC0415
    from .feature_repair import remember  # noqa: PLC0415

    for obj in body_features(body):  # in build order: each one's base is right before its edges are looked up
        if obj.Name not in blends:
            continue
        _, subs, old = blends[obj.Name]
        base, now = obj.Base
        shape = getattr(base, "Shape", None)
        if not subs or len(subs) != len(now) or shape is None or shape.isNull() or "Invalid" in base.State:
            continue  # picked by face, or built on nothing: the scan for what does not rebuild names it
        found = resolve(describe(old, subs), shape).chosen
        if not found or not all(any(_on_the_same_line(old.getElement(s), shape.getElement(f)) for s in subs)
                                for f in found):
            raise GeometryError(
                f"CAD.FEATURE.REORDER: {obj.Label} no longer finds its edges on {base.Label} in this order. "
                "The order is unchanged.")
        if found != [str(name) for name in now]:
            obj.Base = (base, found)
            recompute(ctx, doc)
            remember(obj)


def reorder(ctx: HandlerContext) -> None:
    """CAD.FEATURE.REORDER: move a PartDesign feature one place earlier or later in its Body (R1-m75).

    The feature's own profile sketch moves with it. The Body is rebuilt in the new order; if any
    feature no longer rebuilds (a pocket with nothing to cut, a sketch on a face that is created
    later) the command is refused naming it and the document is restored by the Facade.
    """
    doc = _doc(ctx)
    target = _object(ctx, str(_require(ctx, "feature")))
    direction = str(ctx.command.params.get("direction", "later")).strip().lower()
    if direction not in REORDER_DIRECTIONS:
        raise input_error(GeometryError(
            f"CAD.FEATURE.REORDER: direction must be one of {list(REORDER_DIRECTIONS)}, not {direction!r}"))
    if not is_body_feature(target):
        raise input_error(GeometryError(
            f"CAD.FEATURE.REORDER: {target.Name} is not a solid feature inside a PartDesign Body "
            "(sketches follow their feature; direct edits use DIRECT.STACK.REORDER)"))
    body = body_of(target)
    features = body_features(body)
    index = features.index(target)
    neighbour_index = index - 1 if direction == "earlier" else index + 1
    if neighbour_index < 0 or neighbour_index >= len(features):
        raise GeometryError(f"CAD.FEATURE.REORDER: {target.Label or target.Name} is already the "
                            f"{'first' if direction == 'earlier' else 'last'} feature in {body.Label or body.Name}")
    neighbour = features[neighbour_index]
    order = [o for o in features if o is not target]
    order.insert(neighbour_index, target)
    first = order[0]
    if features[0].TypeId == _BASE_SOLID and first is not features[0]:
        raise GeometryError(
            f"CAD.FEATURE.REORDER: {body.Label or body.Name} is built on the solid {features[0].Label}, which stays "
            "its first feature. The order is unchanged.")
    if first.TypeId not in (*_STARTS_A_BODY, _BASE_SOLID) and not first.TypeId.startswith("PartDesign::Additive"):
        raise GeometryError(
            f"CAD.FEATURE.REORDER: {first.Label or first.Name} ({first.TypeId.split('::')[-1]}) would become the "
            f"first feature of {body.Label or body.Name} with no solid to work on. Move a Pad, Revolution, "
            "Loft or Pipe first instead. The order is unchanged.")
    before_volume = float(body.Shape.Volume) if getattr(body, "Shape", None) is not None and not body.Shape.isNull() else 0.0
    already = invalid_names(doc, ctx)
    from ..param.handlers import _dressup_snapshot  # noqa: PLC0415 - param imports cad

    blends = _dressup_snapshot(doc, features)
    block = _feature_block(body, target)
    other = _feature_block(body, neighbour)
    for obj in block:
        body.removeObject(obj)
    group = list(body.Group)
    if direction == "earlier":
        anchor = min(other, key=lambda o: group.index(o) if o in group else 10 ** 9)
        position = group.index(anchor)
        before_anchor = group[position - 1] if position else None
        chain = block
        for obj in chain:
            if before_anchor is None:
                body.insertObject(obj, anchor, False)
            else:
                body.insertObject(obj, before_anchor, True)
                before_anchor = obj
    else:
        anchor = neighbour
        for obj in block:
            body.insertObject(obj, anchor, True)
            anchor = obj
    last = body_features(body)[-1]
    body.Tip = last
    recompute(ctx, doc)
    _keep_edges(ctx, doc, body, blends)
    broken = [o for o in doc.Objects if o.Name not in already and "Invalid" in (getattr(o, "State", None) or ())]
    if broken:
        raise GeometryError(
            f"CAD.FEATURE.REORDER: moving {target.Label or target.Name} {direction} leaves "
            f"{', '.join(o.Label or o.Name for o in broken)} unable to rebuild "
            f"({'; '.join(o.getStatusString() for o in broken)}). The order is unchanged.",
            [{"code": "REBUILD_FAILED", "operation": "CAD.FEATURE.REORDER", "object": o.Name,
              "native_error": o.getStatusString(), "cause": target.Name} for o in broken])
    after_volume = float(body.Shape.Volume)
    if abs(after_volume - before_volume) > 1e-6 * max(1.0, abs(before_volume)):
        ctx.warnings.append(
            f"CAD.FEATURE.REORDER: the Body's volume changed from {before_volume:g} to {after_volume:g} mm3 "
            "because the order of these features matters; undo restores it")
    ctx.modified.append(EntityRef("object", target.Name))
    ctx.modified.append(EntityRef("object", body.Name))
    ctx.artifacts.append(OperationArtifact(kind="feature_reorder", payload={
        "feature": target.Name, "direction": direction, "past": neighbour.Name, "body": body.Name,
        "order": [o.Name for o in body_features(body)], "tip": body.Tip.Name,
        "volume_before_mm3": before_volume, "volume_after_mm3": after_volume}))


FAILURE_MODES = ("mark", "refuse")
DEPENDENT_MODES = ("suppress", "refuse")
BAR_POSITIONS = ("after", "before")

HISTORY_OPS = ("CAD.HISTORY.ROLLBACK", "CAD.HISTORY.INSERT", "CAD.FEATURE.SUPPRESS", "CAD.FEATURE.EDIT",
               "CAD.FEATURE.REORDER")


def register_history(facade) -> list[str]:
    """Bind the four history operations to *facade* (called from ``foamcad.cad.register_all``)."""
    facade.register("CAD.HISTORY.ROLLBACK", rollback)
    facade.register("CAD.FEATURE.SUPPRESS", suppress)
    facade.register("CAD.FEATURE.EDIT", edit)
    facade.register("CAD.FEATURE.REORDER", reorder)
    facade.register("CAD.HISTORY.INSERT", make_insert_handler(facade))
    from ..facade import params as params_contract  # noqa: PLC0415

    for operation in sorted(getattr(facade, "_handlers", {})):
        if operation not in HISTORY_OPS and operation != "CAD.BATCH" and "base" in params_contract.DECLARED.get(operation, ()):
            facade._handlers[operation] = _at_the_bar(facade, operation, facade._handlers[operation])
    return list(HISTORY_OPS)


__all__ = ["HISTORY_OPS", "register_history", "state_of", "bar", "load", "inputs_of", "descendants"]
