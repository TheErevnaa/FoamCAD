# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-8-1: views and dimensions go on to the result when a feature replaces the body they are made of.

`follow_change` is a taker of `facade.succession`: it runs in the command that replaced the body. A drawing saved
before PLAN-038 is still made of the replaced body: `behind` finds its views, and only DRAWING.REFRESH moves them
(`catch_up`). A view made on purpose of a replaced body is marked `EARLIER` when it is made and stays.
"""

from __future__ import annotations

import json

from ..facade import result_names as RN
from . import handlers as HD
from . import model as M

#: Hidden on a view: it was made of a body that was already replaced, so it shows that state on purpose.
EARLIER = "FoamCADEarlierState"
#: Hidden on a dimension or note: {body: its references there}, for the way back when a feature is deleted.
KEPT = "FcKeptRefs"


def results_of(obj) -> list:
    """What the model shows in place of `obj` now: one body, several pieces, or [] when it is not replaced."""
    from ..cad import relation_group as rg  # noqa: PLC0415 - Contract 7

    body = RN._part_design_body(obj)
    if body is not None:
        tip = body.Tip
        if not obj.isDerivedFrom("PartDesign::Feature") or tip is None:
            return []
        if tip is obj:
            return results_of(body)
        return [tip] if obj in tip.OutListRecursive else []
    if getattr(obj, "Visibility", True):
        return []
    recorded = [obj.Document.getObject(name) for name in (getattr(obj, RN.BODY_LABEL, None) or ())[1:]]
    found = [o for o in recorded if o is not None] or _only_user(obj)
    return [] if any(o is obj or rg.together(o, obj) for o in found) else found


def _only_user(obj) -> list:
    """The one feature made of `obj`, for a file in which nothing was recorded; a tool of a boolean is not its body."""
    from ..facade.dispatch import _consumes  # noqa: PLC0415 - dispatch imports this package's handlers

    users = [u for u in dict.fromkeys(obj.InList) if u.isDerivedFrom("Part::Feature") and _consumes(u, obj)]
    made = [u for u in users if (RN._operand(u) or getattr(u, "BaseFeature", None)) is obj]
    return made if len(users) == 1 else []


def now(obj):
    """(the body `obj` goes on as after every later feature, or `obj`; the pieces it ends in, or [])."""
    seen = set()
    while obj.Name not in seen:
        seen.add(obj.Name)
        found = results_of(obj)
        if len(found) != 1:
            return obj, found
        obj = found[0]
    return obj, []


def plain(view) -> bool:
    """A view of picked bodies that is meant to show them as they are now (an assembly's: `_sync_view`)."""
    return (view.isDerivedFrom(HD.VIEW) and not getattr(view, "FcAssembly", "") and not hasattr(view, EARLIER)
            and bool(view.Source))


def behind(view) -> list:
    """[(source, the body that replaced it)] of a view."""
    return [(o, last) for o in view.Source for last in (now(o)[0],) if last is not o] if plain(view) else []


def in_pieces(view) -> list:
    """[(source, its pieces)] of a view whose body was divided: nobody can tell which piece it is meant to show."""
    return [(o, pieces) for o in view.Source for pieces in (now(o)[1],) if pieces] if plain(view) else []


def pieces_texts(doc, sheet=None) -> list:
    return [f"{view.Label} still shows {source.Label}, which is in {len(pieces)} pieces now"
            for view in doc.Objects if view.isDerivedFrom(HD.VIEW)
            and (sheet is None or getattr(view.findParentPage(), "Name", None) == sheet)
            for source, pieces in in_pieces(view)]


def mark_earlier(ctx) -> None:
    """After a command made views: one made of a replaced body shows that on purpose. A view derived from another is
    as its base is."""
    doc = getattr(ctx, "document", None)
    bases = {a.payload["view"]: a.payload.get("base") for a in ctx.artifacts if a.kind == "drawing_view"}
    for ref in ctx.created:
        view = doc.getObject(ref.identifier) if ref.kind == "object" else None
        if view is None or not view.isDerivedFrom(HD.VIEW) or not plain(view):
            continue
        base = doc.getObject(bases.get(view.Name) or "")
        if hasattr(base, EARLIER) if base is not None and base.isDerivedFrom(HD.VIEW) else behind(view):
            view.addProperty("App::PropertyBool", EARLIER, "FoamCAD", "Shows an earlier state of the body on purpose", 8)
            view.setEditorMode(EARLIER, 2)


def catch_up(view) -> list:
    """Move a view that is `behind` to the bodies shown now; the texts that say so."""
    notes = []
    for source, result in behind(view):
        move([view], source, result)
        notes.append(f"{view.Label} now shows {result.Label}, which replaced {source.Label}.")
    return notes


def follow_change(ctx, change) -> None:
    """The taker: every view of the replaced body, and what is measured in it, goes on to the result."""
    if not change.replaces:
        return
    doc, source = ctx.document, change.source
    old = [source, source.Tip] if source.TypeId == "PartDesign::Body" and source.Tip is not None else [source]
    views = [o for o in doc.Objects if o.isDerivedFrom(HD.VIEW) and any(s in o.Source for s in old)
             and not hasattr(o, EARLIER)]
    if not views:
        return
    if change.result is None:
        if not change.copy or len(change.results) > 1:
            ctx.warnings.extend(f"{view.Label} still shows {source.Label}, which is in {len(change.results)} pieces now"
                                for view in views if plain(view))
        return
    for one in old:
        move(views, one, change.result)
    _redraw(ctx, views)


def follow_tip(ctx, before) -> None:
    """A view of the last feature of a Body shows the feature that comes after it (a window's pick names the feature)."""
    doc = ctx.document
    for ref in ctx.created:
        new = doc.getObject(ref.identifier) if ref.kind == "object" else None
        body = RN._part_design_body(new) if new is not None and new.isDerivedFrom("PartDesign::Feature") else None
        old = getattr(new, "BaseFeature", None) if body is not None and body.Tip is new else None
        if old is None or old.Name not in before:
            continue
        views = [o for o in doc.Objects if o.isDerivedFrom(HD.VIEW) and old in o.Source and plain(o)]
        if views:
            move(views, old, new)
            _redraw(ctx, views)


def _redraw(ctx, views) -> None:
    for view in sorted(views, key=lambda v: getattr(v, "BaseView", None) is not None):  # a base before what it carries
        HD.recompute_view(view)
    rows, _extra = HD._refresh_named(ctx, ctx.document, moved=[v.Name for v in views])
    shown = {v.Name for v in views}
    for row in rows:
        dim = ctx.document.getObject(row["dimension"])
        if row["changed"] and row["status"] != M.STATUS_OK and any(r[0].Name in shown for r in dim.References2D):
            state = "is dangling" if row["status"] == M.STATUS_DANGLING else "needs review"
            ctx.warnings.append(f"{ctx.command.command_id}: dimension {dim.Name} {state}: {row['reason']}")


def move(views, source, result) -> None:
    """Make `views` and their dimensions and notes of `result` instead of `source`."""
    for view in views:
        if source not in view.Source:
            continue
        if getattr(view, "FcAssembly", ""):
            from . import assembly_handlers as AH  # noqa: PLC0415 - it imports this package's handlers

            AH._sync_view(view.Document, view)
        else:
            view.Source = list(dict.fromkeys(result if o is source else o for o in view.Source))
    names = {v.Name for v in views if result in v.Source}
    for obj in views[0].Document.Objects if views else ():
        if obj.TypeId == HD.DIMENSION:
            shown = next((ref[0].Name for ref in obj.References2D), "")
        else:
            shown = getattr(obj, "FcView", "") or getattr(getattr(obj, "SourceView", None), "Name", "")
        if shown in names:
            if getattr(obj, "FcPart", "") == source.Name:
                obj.FcPart = result.Name
            if getattr(obj, "FcSource", ""):
                _move_refs(obj, source, result)


def _move_refs(obj, source, result) -> None:
    several = getattr(obj, "FcRefs", "")
    records = json.loads(several) if several else [{
        "source": obj.FcSource, "name": obj.FcEdge, "type": "Edge", "mapped": obj.FcMapped, "geom": obj.FcGeom,
        "sig": obj.FcSig, "ends": getattr(obj, "FcEnds", "")}]
    if not any(rec["source"] == source.Name for rec in records):
        return
    kept = json.loads(getattr(obj, KEPT, "") or "{}")
    back = kept.get(result.Name)
    kept[source.Name] = [dict(rec) for rec in records]
    if back:  # the feature is deleted: the references are what they were
        records = back
    else:
        records = [_carried(rec, source, result) if rec["source"] == source.Name else rec for rec in records]
    HD._set_prop(obj, KEPT, json.dumps(kept))
    obj.setEditorMode(KEPT, 2)
    if several:
        HD._set_prop(obj, "FcRefs", json.dumps(records))
    first = records[0]
    for key, field in (("FcSource", "source"), ("FcEdge", "name"), ("FcMapped", "mapped"), ("FcGeom", "geom"),
                       ("FcSig", "sig"), ("FcEnds", "ends")):
        HD._set_prop(obj, key, first[field])
    if obj.TypeId == HD.DIMENSION:  # bound to the result even when its edge is gone: the flag names what is drawn
        bodies = [(obj.Document.getObject(rec["source"]), rec) for rec in records]
        obj.References3D = [(body, rec["name"]) for body, rec in bodies
                            if int(rec["name"][len(rec["type"]):]) <= body.Shape.countElement(rec["type"])]


def _carried(record, source, result) -> dict:
    """`record` on the result: the same edge by its name, else the old one, which `resolve_identity` then judges."""
    from ..facade.succession import follow_element  # noqa: PLC0415

    numbers = follow_element(source.Shape, record["name"], result.Shape)
    kind = record["type"]
    if len(numbers) == 1 and (kind == "Vertex" or HD._geom_name(result.Shape.Edges[numbers[0] - 1]) == record["geom"]):
        return HD._record_of(result, result.Shape, f"{kind}{numbers[0]}", kind)
    return dict(record, source=result.Name)
