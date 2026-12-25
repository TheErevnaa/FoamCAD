# SPDX-License-Identifier: LGPL-2.1-or-later
"""The name of a body a command produces (PLAN-027 D4, ADR-DRAFT-result-naming option 1).

A result that replaces a body keeps that body's label; the replaced object takes the name of its operation (or
"<label> original") and stays in the feature tree only. A new body, a copy or a split piece is "<source label> <n>",
where the counter replaces the suffix the source already carries. A name the caller asked for is never changed.

`name_results` runs once per command in the dispatcher; a handler that labels its own objects (a copy) calls
`next_label`.
"""

from __future__ import annotations

import re

#: Hidden on a replaced object: [the label it handed over, the results' names]; given back when they are deleted.
BODY_LABEL = "FoamCADBodyLabel"
_OUTPUT_NO_RECOMPUTE = 8 | 16  # App::Prop_Output | Prop_NoRecompute: never touches the body
_SUFFIX = re.compile(r"(?: copy(?: \d+)?| \d+)$")
_OPERANDS = ("TargetBody", "Base", "Source", "Shapes", "Faces", "Links")


def stem(label: str) -> str:
    """`label` without the copy suffix or counter it carries ("PropFR copy 2 copy" -> "PropFR")."""
    while True:
        short = _SUFFIX.sub("", label)
        if short == label or not short:
            return label
        label = short


def next_label(document, source_label: str, first: int = 2) -> str:
    """The first free "<stem> <n>", counting from `first`."""
    taken = {str(getattr(o, "Label", "")) for o in getattr(document, "Objects", ())}
    base, number = stem(str(source_label)), first
    while f"{base} {number}" in taken:
        number += 1
    return f"{base} {number}"


def _operand(obj):
    """The body `obj` was made from, or None."""
    for prop in _OPERANDS:
        value = getattr(obj, prop, None)
        if isinstance(value, (list, tuple)):
            value = value[0] if value else None
        if hasattr(value, "Name") and hasattr(value, "TypeId") and hasattr(value, "Label"):
            return value
    return None


def _solids(obj) -> bool:
    return bool(getattr(getattr(obj, "Shape", None), "Solids", None))


def _part_design_body(obj):
    parent = obj.getParentGeoFeatureGroup() if hasattr(obj, "getParentGeoFeatureGroup") else None
    return parent if getattr(parent, "TypeId", "") == "PartDesign::Body" else None


def _bare(text: str) -> str:
    return re.sub(r"\W", "_", str(text)).rstrip("0123456789")


def _source(ctx, obj, before: set):
    """``(body, replaced)``: the body from before this command that `obj` was made from."""
    from .dispatch import _consumes  # noqa: PLC0415 - dispatch imports this module

    user, replaced, seen = obj, True, {obj.Name}
    while True:
        base, linked = _operand(user), True
        if base is None and not getattr(user, "OutList", None):
            # a plain shape (a split, an imprint, a repaired boolean) has no link to the body its handler hid
            base, linked = _named(ctx, user), False
        if base is None or base.Name in seen:
            return None, False
        seen.add(base.Name)
        replaced = replaced and (_consumes(user, base) if linked else not getattr(base, "Visibility", True))
        if base.Name in before:
            return base, replaced
        user = base


def command_of(ctx, obj):
    """The command that made `obj`: the one that runs, or in a batch the step's."""
    return (getattr(ctx, "made_by", None) or {}).get(obj.Name, ctx.command)


def _named(ctx, obj):
    """The body that the command which made `obj` was given, or None."""
    params = command_of(ctx, obj).params
    name = next((params.get(k) for k in ("base", "target", "body", "face") if params.get(k)), None)
    return ctx.document.getObject(name.partition(".")[0]) if isinstance(name, str) else None


def name_results(ctx, before: set) -> None:
    """Label the bodies this command made; `before` holds the object names the document had."""
    if not hasattr(ctx.document, "getObject"):  # none, or a stand-in without objects
        return
    # BUG-4222: a node this command deleted and made again under the same name (a folded Pull, D21) is new
    gone = {ref.identifier for ref in ctx.deleted if getattr(ref, "kind", None) == "object"}
    before = before - gone if hasattr(before, "__sub__") else set(before) - gone  # BUG-4528: a set or _NamesBefore
    _restore(ctx, before)
    command = ctx.command
    if not command.command_id.startswith(("DIRECT.", "CAD.")) or command.params.get("name"):
        return
    from .dispatch import _consumes  # noqa: PLC0415 - dispatch imports this module

    # BUG-4877: a step of a batch asks for its own name (a re-edit re-runs the feature under the label it had)
    steps = command.params.get("steps") if command.command_id == "CAD.BATCH" else ()
    asked = {str(step["params"].get("name") or "") for step in steps or () if isinstance(step.get("params"), dict)}
    made: dict = {}
    for ref in ctx.created:
        obj = ctx.document.getObject(ref.identifier) if ref.kind == "object" else None
        if (obj is None or obj.Name in before or obj.Label in asked
                or not getattr(obj, "isDerivedFrom", lambda _t: False)("Part::Feature")
                or obj.TypeId.startswith("PartDesign::") or _part_design_body(obj) is not None
                or _SUFFIX.search(obj.Label) or _bare(obj.Label) != _bare(obj.Name) or not _solids(obj)
                or any(_consumes(user, obj) for user in obj.InList)):
            continue
        base, replaced = _source(ctx, obj, before)
        if base is None or not _solids(base) or base.isDerivedFrom("App::Link"):
            continue
        body = _part_design_body(base) if base.TypeId.startswith("PartDesign::") else None
        made.setdefault((body or base).Name, []).append((obj, replaced))
    for name, results in made.items():
        base = ctx.document.getObject(name)
        label = base.Label
        if all(replaced for _obj, replaced in results):
            _remember(base, label, [obj.Name for obj, _replaced in results])
        if len(results) == 1 and results[0][1]:
            operation = _operand(base) is not None and base.Name != label
            base.Label = base.Name if operation else f"{label} original"
            results[0][0].Label = label
        else:
            for obj, replaced in results:
                obj.Label = next_label(ctx.document, label, 1 if replaced and len(results) > 1 else 2)
        for obj, _is in results:
            row = ctx.revision.body_inventory.get(obj.Name)
            if row is not None:
                row["label"] = obj.Label
        row = ctx.revision.body_inventory.get(name)
        if row is not None:
            row["label"] = base.Label


def _remember(base, label: str, results: list) -> None:
    if BODY_LABEL not in getattr(base, "PropertiesList", ()):
        base.addProperty("App::PropertyStringList", BODY_LABEL, "FoamCAD",
                         "Name this body handed to the results made from it, and those results", _OUTPUT_NO_RECOMPUTE)
        base.setEditorMode(BODY_LABEL, 2)
    setattr(base, BODY_LABEL, [label, *results])


def replaced(obj) -> bool:
    """Whether `obj` is the hidden body a split, an imprint or another unlinked result stands for (BUG-3838)."""
    if BODY_LABEL not in (getattr(obj, "PropertiesList", None) or ()) or getattr(obj, "Visibility", True):
        return False
    return any(obj.Document.getObject(name) is not None for name in getattr(obj, BODY_LABEL)[1:])


def counted_twice(obj, members) -> bool:
    """Whether `obj` is replaced and its result is a member beside it: an assembly has the part once (F-10-4)."""
    return replaced(obj) and bool(set(getattr(obj, BODY_LABEL)[1:]) & {m.Name for m in members})


def hidden_base(obj) -> dict | None:
    """BUG-4302: a note for a read addressed to `obj`, when `obj` is the hidden base a command replaced; else None.

    A Direct Edit hands the body's label to its result and keeps the base, under its old Name, hidden. A read by
    that Name still answers for the base (a tool that edits the base needs it), and this note names the visible
    results it stands for, followed through later edits, so the reader is not left measuring a hidden body."""
    if not replaced(obj):
        return None
    results, todo, seen = [], [obj], set()
    while todo:
        cur = todo.pop(0)
        if cur is None or cur.Name in seen:
            continue
        seen.add(cur.Name)
        if replaced(cur):
            todo.extend(cur.Document.getObject(name) for name in getattr(cur, BODY_LABEL)[1:])
        elif cur is not obj:
            results.append(cur)
    if not results:
        return None
    shown = ", ".join(f"{r.Label!r} (Name {r.Name!r})" for r in results)
    return {"name": obj.Name, "label": obj.Label,
            "visible": [{"name": r.Name, "label": r.Label} for r in results],
            "message": f"{obj.Name!r} is the hidden base {obj.Label!r} that an edit replaced; the body shown is "
                       f"{shown}: address that Name to read what the user sees"}


def _restore(ctx, before: set) -> None:
    """Give a body its name back when the result that had it was deleted. A user made by this same command (a
    folded Pull's new node, D21) does not keep it: `name_results` names that user from the name given back."""
    if not ctx.deleted:
        return
    from .dispatch import _consumes  # noqa: PLC0415 - dispatch imports this module

    for obj in getattr(ctx.document, "Objects", ()):
        stored = getattr(obj, BODY_LABEL, None)
        if stored and not any(name in before and ctx.document.getObject(name) is not None for name in stored[1:])                 and not any(_consumes(user, obj) for user in obj.InList if user.Name in before):  # BUG-3991
            taken = any(o.Label == stored[0] for o in ctx.document.Objects if o is not obj)
            obj.Label = next_label(ctx.document, stored[0]) if taken else stored[0]
            setattr(obj, BODY_LABEL, [])
            row = ctx.revision.body_inventory.get(obj.Name)
            if row is not None:
                row["label"] = obj.Label
