# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1920 / BUG-1921: the agent route that repairs a PartDesign fillet or chamfer whose edges were lost.

A regenerate that changes the topology under a fillet suppresses it (``PARAM.REGENERATE`` writes the native
``Suppressed`` flag so the Body shows the edited model).  The stored edge names are then dead: unsuppressing the
fillet fails with ``Invalid edge link``.  The GUI answers with Fix Feature; an agent had nothing: unsuppress
was refused with a message about a sketch that does not exist, and ``CAD.FEATURE.EDIT`` committed a silent no-op.

This module wraps the two registered handlers (the history module is not touched):

* ``CAD.FEATURE.SUPPRESS`` (restore): when the fillet's own edges cannot be found, they are looked up again from
  the geometry remembered when the fillet was made or last edited (``semantic.identity``: SAME or a unique MOVED
  edge only).  Where nothing safe is found, the refusal names the cause and the way out.
* ``CAD.FEATURE.EDIT``: ``property="Edges"`` re-picks the edges of a fillet or chamfer (1-based edge numbers of
  its base shape), ``unsuppress=true`` restores a suppressed feature in the same step, and editing a suppressed
  feature without it says that nothing was rebuilt (never a silent commit).
* ``CAD.FILLET`` / ``CAD.CHAMFER`` remember the geometry of the edges they were made on.
"""

from __future__ import annotations

import json
import re

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.params import input_error
from . import history as _h
from .handlers import GeometryError, _doc, _object, _require, invalid_names

#: PartDesign dress-ups whose ``Base`` holds the picked edges as element names.
DRESSUPS = ("PartDesign::Fillet", "PartDesign::Chamfer")
#: Hidden property holding the remembered edge geometry (JSON: ``{"states": [{"base", "refs"}]}``).
RECORD_PROP = "FoamEdgeRefs"
#: Remembered geometry states kept per feature (a model returned to an earlier size matches an older state).
MAX_STATES = 6
#: A base with more edges than this is not measured (the record is skipped, not guessed).
MAX_EDGES = 2500

_EDGE_TAIL = re.compile(r"(?:^|\.)Edge(\d+)$")


def is_dressup(obj) -> bool:
    return getattr(obj, "TypeId", "") in DRESSUPS and _h.is_body_feature(obj)


def _suppressed(obj) -> bool:
    return bool(getattr(obj, "Suppressed", False))


def _picked(target):
    """(base object, [1-based edge numbers]) of a dress-up, from its stored element names."""
    link = getattr(target, "Base", None)
    if not link or link[0] is None:
        return None, []
    numbers = []
    for sub in link[1]:
        found = _EDGE_TAIL.search(str(sub))
        if found:
            numbers.append(int(found.group(1)))
    return link[0], numbers


# ------------------------------------------------------------------ remembered edge geometry


def _live_signatures(shape) -> dict:
    live = {}
    for index, edge in enumerate(shape.Edges, start=1):
        try:
            live[f"Edge{index}"] = _h._edge_signature(edge)
        except Exception:  # noqa: BLE001 - a degenerated edge has no curve to measure; it can match nothing
            continue
    return live


def _states(target) -> list:
    text = getattr(target, RECORD_PROP, "") if RECORD_PROP in target.PropertiesList else ""
    if not text:
        return []
    try:
        return list(json.loads(text).get("states", []))
    except ValueError:
        return []


def _same_edges(a: list, b: list) -> bool:
    def key(refs):
        return [json.dumps({k: (round(v, 5) if isinstance(v, float) else v)
                            for k, v in sorted(r["edge"].items()) if k in ("geom", "length", "radius")}, sort_keys=True)
                + json.dumps([round(c, 5) for c in r["edge"]["mid"]]) for r in refs]
    return key(a) == key(b)


def remember(target) -> bool:
    """Store the geometry of the edges a healthy fillet or chamfer is built on. Returns True when a state was added."""
    if not is_dressup(target) or _suppressed(target) or "Invalid" in (getattr(target, "State", None) or ()):
        return False
    base, numbers = _picked(target)
    shape = getattr(base, "Shape", None)
    if base is None or not numbers or shape is None or shape.isNull() or len(shape.Edges) > MAX_EDGES:
        return False
    from ..semantic.identity import DurableRef  # noqa: PLC0415

    live = list(_live_signatures(shape).values())
    refs = []
    for number in numbers:
        if not 1 <= number <= len(shape.Edges):
            return False
        try:
            signature = _h._edge_signature(shape.Edges[number - 1], shape)
        except Exception:  # noqa: BLE001
            return False
        refs.append(DurableRef.capture_edge(base.Name, signature, live).to_dict())
    states = [s for s in _states(target) if not (s.get("base") == base.Name and _same_edges(s["refs"], refs))]
    try:
        from . import edge_refind  # noqa: PLC0415

        rows = edge_refind.describe(shape, [f"Edge{n}" for n in numbers])
    except Exception:  # noqa: BLE001 - the rows only add re-finding by neighbours/pieces; the refs above stay
        rows = None
    states.append({"base": base.Name, "refs": refs, **({"rows": rows} if rows else {})})
    if RECORD_PROP not in target.PropertiesList:
        target.addProperty("App::PropertyString", RECORD_PROP, "FoamCAD",
                           "Geometry of the edges this fillet or chamfer was made on (JSON); lets a lost edge be found again")
        target.setEditorMode(RECORD_PROP, 2)
    setattr(target, RECORD_PROP, json.dumps({"states": states[-MAX_STATES:]}, sort_keys=True))
    target.purgeTouched()
    return True


def resolve_edges(target, base):
    """(numbers, how, why): the edges of *base* that match the remembered geometry, or None with the reasons.

    Only an edge that is unchanged (SAME) or the single translated look-alike (MOVED) is accepted, and only when
    every remembered edge resolves to a different one; a state that matches exactly is preferred to a moved one.
    """
    from ..semantic.identity import DurableRef, RefStatus, classify_edge_reference  # noqa: PLC0415

    states = [s for s in _states(target) if s.get("base") == base.Name]
    if not states:
        return None, "", ["no edge geometry was remembered for it (made before this record existed)"]
    live = _live_signatures(base.Shape)
    best, why = None, []
    for age, state in enumerate(reversed(states)):
        picks, kinds, stop = [], [], None
        for ref in state["refs"]:
            result = classify_edge_reference(DurableRef.from_dict(ref).edge, live)
            if result.safe_to_apply and result.candidates:
                picks.append(int(result.candidates[0].key[4:]))
                kinds.append(result.status)
            else:
                stop = f"{result.status.value}: {'; '.join(result.reasons)}"
                break
        if stop is not None:
            why.append(stop)
            continue
        if len(set(picks)) != len(picks):
            why.append("two remembered edges resolve to the same edge")
            continue
        rank = (0 if all(k is RefStatus.SAME for k in kinds) else 1, age)
        if best is None or rank < best[0]:
            how = "unchanged" if rank[0] == 0 else "translated"
            best = (rank, picks, f"remembered geometry ({how}, state {len(states) - age} of {len(states)})")
    if best is None:
        from . import edge_refind  # noqa: PLC0415

        for age, state in enumerate(reversed(states)):
            if not state.get("rows"):
                continue
            found = edge_refind.resolve(state["rows"], base.Shape)
            if found.chosen:  # BUG-1611: moved, cut into pieces, or told apart by neighbouring faces
                text = edge_refind.found_text(found)
                return ([int(n[4:]) for n in found.chosen],
                        f"remembered geometry (state {len(states) - age} of {len(states)}, found again by "
                        f"identity{': ' + text if text else ''})", [])
            why.append(edge_refind.explain(found, target.Name, base.Name))
        return None, "", list(dict.fromkeys(w for w in why if w))[:3]
    return best[1], best[2], []


# ------------------------------------------------------------------ restore / re-pick


def _label(obj) -> str:
    return obj.Label or obj.Name


def _way_out(target, base) -> str:
    base_name = base.Name if base is not None else "its base"
    return (f"Re-pick its edges: CAD.FEATURE.EDIT object={target.Name} property=Edges value=[1-based edge numbers of "
            f"{base_name}, from document_inspect] unsuppress=true")


def _set_edges(target, base, numbers) -> None:
    target.Base = (base, [f"Edge{n}" for n in numbers])


def _restore(ctx: HandlerContext, doc, target, already: set, on_failure: str, inner_error=None) -> dict:
    """Unsuppress a dress-up (the flag is set here); find lost edges again from the remembered geometry.

    Returns the artifact payload.  Raises ``GeometryError`` (the facade rolls the command back) when it cannot rebuild.
    """
    body = _h.body_of(target)
    target.Suppressed = False
    _h.recompute(ctx, doc)
    healed = ""
    if "Invalid" in (getattr(target, "State", None) or ()):
        native = target.getStatusString()
        base, numbers = _picked(target)
        found, how, why = (None, "", [])
        if base is not None and not base.Shape.isNull():
            found, how, why = resolve_edges(target, base)
        if found:
            old = list(numbers)
            _set_edges(target, base, found)
            _h.recompute(ctx, doc)
            if "Invalid" not in (getattr(target, "State", None) or ()):
                healed = f"Edges {old} -> {found} ({how})"
                ctx.warnings.append(
                    f"CAD.FEATURE.SUPPRESS: {_label(target)}'s edges could not be found by name; re-attached by "
                    f"{how}: Edges {old} -> {found}. Check the result, or re-pick with CAD.FEATURE.EDIT property=Edges")
            else:
                why = [f"the remembered edges {found} still do not rebuild it ({target.getStatusString()})"]
        if not healed:
            raise GeometryError(
                f"CAD.FEATURE.SUPPRESS: {_label(target)} cannot be restored: its picked edges "
                f"{numbers or 'are not recorded'} do not resolve on {base.Name if base is not None else 'its base'} "
                f"after the edit (native error: {native}). "
                + (f"The remembered geometry of its edges was not found again ({'; '.join(why)}). " if why else "")
                + _way_out(target, base) + ". The previous revision is preserved.",
                [{"code": "REBUILD_FAILED", "operation": ctx.command.command_id, "object": target.Name,
                  "native_error": native, "cause": target.Name}])
    broken = [o for o in body.Group if o.Name not in already and o is not target
              and "Invalid" in (getattr(o, "State", None) or ())]
    if broken:
        raise GeometryError(
            f"{ctx.command.command_id}: unsuppressing {_label(target)} leaves {', '.join(_label(o) for o in broken)} "
            f"unable to rebuild ({'; '.join(o.getStatusString() for o in broken)}). "
            f"The previous revision is preserved.",
            [{"code": "REBUILD_FAILED", "operation": ctx.command.command_id, "object": o.Name,
              "native_error": o.getStatusString(), "cause": target.Name} for o in broken])
    rows = _h.settle(ctx, doc, already, cause=f"restoring {target.Name}", on_failure=on_failure)
    remember(target)
    ctx.modified.append(EntityRef("object", target.Name))
    return {"object": target.Name, "suppressed": False, "restored": [target.Name], "errors": rows,
            "reattached": healed}


#: Features that do not build without the edge or face they name, and the link that names it.
_NAMING_LINKS = {
    "Part::Fillet": "EdgeLinks", "Part::Chamfer": "EdgeLinks", "Part::Thickness": "Faces",
    "PartDesign::Fillet": "Base", "PartDesign::Chamfer": "Base", "PartDesign::Draft": "Base",
    "PartDesign::Thickness": "Base", "Sketcher::SketchObject": "AttachmentSupport",
}


def lost_links(doc) -> set:
    """BUG-5054, 5115: names of the features that still build, but whose edge or face has a name nobody can read, or one
    of another element.

    A mapped name holds numbers of strings ("#2b;:M;FUS"). Up to 1.1.6 a shape could be saved without those strings;
    the next rebuild loses such an edge whatever is edited, so the edit did not break it. Their dependents are
    included: they fail with it. A combined body of such a file can have the names of other elements; the next rebuild
    looks for those edges and faces by geometry only.
    """
    from .handlers import objects_of_types  # noqa: PLC0415
    from .name_repair import _links, misnamed_shapes  # noqa: PLC0415

    lost = set()
    wrong = {o.Name for body in misnamed_shapes(doc) for o in (body, *body.InListRecursive)}
    if wrong:  # whatever names an edge or face of them: a joint and a dimension too
        users = {name for (name, _prop), rows in _links(doc.Objects).items() if any(b in wrong and s for b, s in rows)}
        lost = {o.Name for name in users for o in (doc.getObject(name), *doc.getObject(name).InListRecursive)}
    for obj in objects_of_types(doc, tuple(_NAMING_LINKS)):
        try:
            value = getattr(obj, _NAMING_LINKS[obj.TypeId])
            base, subs = value[0] if isinstance(value, list) else value
            subs = [sub.rsplit(".", 1)[-1] for sub in subs if "Edge" in sub or "Face" in sub]
            shape = base.Shape if subs else None
            if shape is None or shape.Hasher is None:
                continue
            numbers = {n for sub in subs for n in re.findall("#([0-9a-f]+)", str(shape.getElementMappedName(sub)))}
            if any(shape.Hasher.getID(int(number, 16)) is None for number in numbers):
                lost.add(obj.Name)
                lost.update(o.Name for o in obj.InListRecursive)
        except (AttributeError, TypeError, ValueError, IndexError, KeyError):  # no link, or a test double
            continue
    return lost


def excuse_lost(ctx, doc) -> set:
    """``lost_links`` before a rebuild; those that build now are kept for ``say_lost``."""
    lost = lost_links(doc)
    if lost and ctx is not None:
        ctx.at_risk = (getattr(ctx, "at_risk", None) or set()) | {n for n in lost if doc.getObject(n).isValid()}
    if ctx is not None and getattr(ctx, "gone_before", None) is None:
        from .name_repair import misnamed_shapes  # noqa: PLC0415

        if misnamed_shapes(doc):
            ctx.gone_before = gone_links(doc)
    return lost


def gone_links(doc) -> set:
    """(object, the object it refers to) of the links to an edge or face that is gone; Undo or a new choice brings it back."""
    from .name_repair import _links  # noqa: PLC0415

    return {(name, base) for (name, _prop), rows in _links(doc.Objects).items() for base, subs in rows
            if base and any("?" in sub for sub in ([subs] if isinstance(subs, str) else subs))}


def lost_its_link(ctx, doc, obj) -> bool:
    """Did *obj* build before this command and fail only because its edge or face had an unreliable name (``lost_links``)?
    ``say_lost`` names it; it does not refuse the edit."""
    return obj.Name in (getattr(ctx, "at_risk", None) or ()) and obj.Name in {name for name, _base in gone_links(doc)}


def gone_text(doc, gone) -> str:
    """BUG-5115: what to tell the user of links to a wrongly named body that the edit could not carry over."""
    label = lambda name: _label(doc.getObject(name)) if doc.getObject(name) else name  # noqa: E731
    return (f"{len(gone)} feature(s) lost their edge or face in this rebuild: "
            f"{', '.join(f'{label(name)} (on {label(base)})' for name, base in sorted(gone))}. An earlier version saved "
            f"wrong names for the edges and faces of that body; the edit is kept. Pick the edges or faces again, or undo "
            f"the edit")


def lost_text(failed) -> str:
    """What to tell the user of features that failed because nobody can read the names of their edges or faces."""
    return (f"{len(failed)} feature(s) failed in this rebuild: {', '.join(_label(o) for o in failed)}. An earlier "
            f"version saved the names of their edges or faces so that they are not reliable; the edit is kept. Pick the "
            f"edges or faces again")


def say_lost(ctx, doc, already) -> None:
    """After the rebuild: name the features of `already` that built before it and do not now. They do not refuse the
    edit, but their loss is never silent."""
    names = (getattr(ctx, "at_risk", None) or set()) & set(already)
    before = getattr(ctx, "gone_before", None)
    gone = gone_links(doc) - before if before is not None else set()
    if gone:
        ctx.gone_before = before | gone
        ctx.warnings.append(f"{ctx.command.command_id}: {gone_text(doc, gone)}")
    names -= {name for name, _base in getattr(ctx, "gone_before", None) or ()}  # told by the line above
    failed = [o for o in (doc.getObject(n) for n in sorted(names)) if o is not None and not o.isValid()]
    if failed:
        ctx.at_risk -= {o.Name for o in failed}
        ctx.warnings.append(f"{ctx.command.command_id}: {lost_text(failed)}")


def lost_dressups(doc) -> list:
    """BUG-3817/3613: names of the switched-on fillets/chamfers in error, the ones ``heal_lost_edges`` may re-attach.

    A native recompute (the Sketcher's Close, an undo or redo) leaves them "Invalid edge link"; the GUI then hands
    the document to DOC.RECOMPUTE, which heals them. Empty when nothing is lost, so no needless rebuild runs.
    """
    return [o.Name for o in getattr(doc, "Objects", ()) if is_dressup(o) and not _suppressed(o)
            and "Invalid" in (getattr(o, "State", None) or ())]


def heal_lost_edges(doc) -> list:
    """BUG-3612/3817/3845: re-attach the fillets/chamfers a native edit left with lost edges, from remembered geometry.

    Leaving the sketcher rebuilds through DOC.RECOMPUTE, which did not follow dress-ups as CAD.SKETCH.CONSTRAINT.SET
    and PARAM.REGENERATE do, so a sketch dimension edited in the sketcher left the Fillet "Invalid edge link" and
    the Body stale. Only a feature in error whose remembered edges resolve safely (``resolve_edges``: unchanged or
    the single moved look-alike) and that then rebuilds is changed; anything else is left for the failure report.
    Returns ``[(name, old edge names, new edge names, how)]``.
    """
    healed = []
    for target in [o for o in getattr(doc, "Objects", ()) if is_dressup(o)]:
        if _suppressed(target) or "Invalid" not in (getattr(target, "State", None) or ()):
            continue
        base, _numbers = _picked(target)
        shape = getattr(base, "Shape", None)
        if base is None or shape is None or shape.isNull() or "Invalid" in (getattr(base, "State", None) or ()):
            continue
        try:
            found, how, _why = resolve_edges(target, base)
        except Exception:  # noqa: BLE001 - nothing safe to re-attach: the failure report names it
            continue
        if not found:
            continue
        old_link = target.Base
        old_names = [str(sub).lstrip("?") for sub in old_link[1]]  # a lost name reads "?Edge47"
        _set_edges(target, base, found)
        doc.recompute()
        if "Invalid" in (getattr(target, "State", None) or ()):
            target.Base = old_link
            doc.recompute()
            continue
        remember(target)
        healed.append((target.Name, old_names, [f"Edge{n}" for n in found], how))
    return healed


#: Distance (mm) and normal tolerance within which a face lies in the plane a sketch was attached to.
_PLANE_TOL = 1e-6


def _lost_attachment(obj) -> bool:
    """An attached object (a sketch, a datum) in error whose support names a face that is no longer there."""
    support = getattr(obj, "AttachmentSupport", None) or ()
    return (str(getattr(obj, "MapMode", "Deactivated")) != "Deactivated"
            and "Invalid" in (getattr(obj, "State", None) or ())
            and any(str(sub).startswith("?") for _base, subs in support for sub in subs))


def lost_references(doc) -> list:
    """BUG-4088: ``lost_dressups`` plus the attached sketches whose support face was lost; what DOC.RECOMPUTE heals."""
    return lost_dressups(doc) + [o.Name for o in getattr(doc, "Objects", ()) if _lost_attachment(o)]


def _coplanar_face(shape, placement):
    """The one face of `shape` in the plane of `placement` (its XY plane, facing its Z), or None."""
    from FoamApp import Vector  # noqa: PLC0415

    normal = placement.Rotation.multVec(Vector(0, 0, 1))
    origin = placement.Base
    found, holding = [], []
    for number, face in enumerate(shape.Faces, 1):
        if type(face.Surface).__name__ != "Plane":
            continue
        u0, u1, v0, v1 = face.ParameterRange
        if face.normalAt((u0 + u1) / 2, (v0 + v1) / 2).getAngle(normal) > _PLANE_TOL:
            continue
        if abs((origin - face.Surface.Position).dot(normal)) > _PLANE_TOL * max(1.0, origin.Length):
            continue
        found.append(number)
        if face.isInside(origin, _PLANE_TOL, True):
            holding.append(number)
    if len(found) == 1:
        return found[0]
    return holding[0] if len(holding) == 1 else None


def heal_lost_attachments(doc) -> list:
    """BUG-4088: re-attach a flat-face sketch whose support face a native edit merged or renumbered.

    Editing Pad002.Length 25 -> 35 made its top coplanar with the boss top: the two faces fused, the toponaming name
    of the old face had no successor, and HoleSketch failed "AttachEngine3D: subshape not found Pad002.Face16". The
    sketch's own Placement still holds where it was, so the one face of the support lying in that plane (or, of
    several, the one holding the sketch origin) is the support now; the offset is set so the sketch stays exactly
    where it was. A face that moved or tilted, or a plane matching no single face, is left for the failure report.
    Returns ``[(name, old face names, new face names, how)]``.
    """
    healed, tried = [], set()
    while True:  # BUG-4219: healing one sketch can lose the face the next one stands on (HoleSketch003 -> 004)
        lost = [o for o in getattr(doc, "Objects", ()) if _lost_attachment(o) and o.Name not in tried]
        if not lost:
            break
        for target in lost:
            tried.add(target.Name)
            support = list(target.AttachmentSupport)
            if str(target.MapMode) != "FlatFace" or len(support) != 1 or len(support[0][1]) != 1:
                continue
            base = support[0][0]
            shape = getattr(base, "Shape", None)
            if shape is None or shape.isNull() or "Invalid" in (getattr(base, "State", None) or ()):
                continue
            old_offset, placement = target.AttachmentOffset, target.Placement
            number = _coplanar_face(shape, placement)
            if number is None:
                continue
            old_names = [str(sub).lstrip("?") for sub in support[0][1]]
            try:
                target.AttachmentSupport = [(base, (f"Face{number}",))]
                target.AttachmentOffset = type(placement)()
                target.positionBySupport()
                target.AttachmentOffset = target.Placement.inverse().multiply(placement)
                doc.recompute()
                kept = ("Invalid" not in (getattr(target, "State", None) or ())
                        and target.Placement.isSame(placement, 1e-6))
            except Exception:  # noqa: BLE001 - the engine refused the face: put the support back
                kept = False
            if not kept:
                target.AttachmentSupport, target.AttachmentOffset, target.Placement = support, old_offset, placement
                doc.recompute()
                continue
            healed.append((target.Name, old_names, [f"Face{number}"], "the face in the same plane"))
    return healed


def repair_suppress(inner):
    """Wrap ``CAD.FEATURE.SUPPRESS``: restoring a dress-up whose edges were lost finds them again or says why not."""

    def handler(ctx: HandlerContext):
        params = ctx.command.params
        doc = _doc(ctx)
        target = doc.getObject(str(params.get("object"))) if params.get("object") is not None else None
        if (target is None or params.get("suppressed", True) is not False or not is_dressup(target)
                or not _suppressed(target)):
            if target is not None and is_dressup(target) and params.get("suppressed", True) is True:
                remember(target)  # the geometry it had while it worked, before it is switched off
            return inner(ctx)
        on_failure = _h._on_failure(ctx)
        payload = _restore(ctx, doc, target, invalid_names(doc, ctx), on_failure)
        ctx.artifacts.append(OperationArtifact(kind="feature_suppress", payload=payload))
        return None

    handler.__wrapped__ = inner
    handler.__doc__ = inner.__doc__
    return handler


def _repick(target, value) -> str:
    base, numbers = _picked(target)
    if base is None:
        raise GeometryError(f"CAD.FEATURE.EDIT: {_label(target)} has no base shape to pick edges on")
    if (not isinstance(value, (list, tuple)) or not value
            or not all(isinstance(i, int) and not isinstance(i, bool) for i in value)):
        raise input_error(GeometryError("CAD.FEATURE.EDIT: Edges must be a non-empty list of 1-based edge numbers"))
    if len(set(value)) != len(value):
        raise input_error(GeometryError("CAD.FEATURE.EDIT: Edges lists an edge twice"))
    count = len(base.Shape.Edges) if not base.Shape.isNull() else 0
    outside = [i for i in value if not 1 <= i <= count]
    if outside:
        raise input_error(GeometryError(
            f"CAD.FEATURE.EDIT: edge(s) {outside} do not exist on {base.Name}, which has {count} edges "
            f"(Edge1..Edge{count}); read them with document_inspect"))
    _set_edges(target, base, [int(i) for i in value])
    return f"Edges {numbers} -> {[int(i) for i in value]}"


def repair_edit(inner):
    """Wrap ``CAD.FEATURE.EDIT``: re-pick a dress-up's edges, restore it in the same step, never edit a suppressed feature silently."""

    def handler(ctx: HandlerContext):
        params = ctx.command.params
        doc = _doc(ctx)
        target = _object(ctx, str(_require(ctx, "object")))
        wants_restore = params.get("unsuppress")
        if wants_restore is not None and not isinstance(wants_restore, bool):
            raise input_error(GeometryError("CAD.FEATURE.EDIT: unsuppress must be true or false"))
        on_edges = params.get("property") == "Edges" and target.TypeId in DRESSUPS
        suppressed = _h.is_body_feature(target) and _suppressed(target)
        if on_edges and (params.get("value") is None or "value" not in params):
            raise input_error(GeometryError("CAD.FEATURE.EDIT: property and value go together"))
        if wants_restore and not _h.is_body_feature(target):
            raise input_error(GeometryError(
                f"CAD.FEATURE.EDIT: unsuppress applies to a PartDesign Body feature; {_label(target)} is not one"))
        if not (on_edges or suppressed or wants_restore):
            return inner(ctx)
        on_failure = _h._on_failure(ctx)
        already = invalid_names(doc, ctx)
        changes = []
        if on_edges:
            if params.get("reattach_property") is not None:
                raise input_error(GeometryError("CAD.FEATURE.EDIT: re-pick the edges and re-attach a link in two commands"))
            changes.append(f"{_label(target)}.{_repick(target, params['value'])}")
            _h.recompute(ctx, doc)
        else:
            inner(ctx)  # the parameter / link edit as before; a suppressed feature is not rebuilt by it
        payload = {"object": target.Name, "change": changes, "repaired": [], "errors": []}
        if suppressed and wants_restore:
            restored = _restore(ctx, doc, target, already, on_failure)
            payload["repaired"] = [target.Name]
            payload["errors"] = restored["errors"]
            if restored.get("reattached"):
                payload["change"].append(restored["reattached"])
            ctx.warnings.append(f"CAD.FEATURE.EDIT: {_label(target)} was suppressed; it is restored and rebuilt")
        elif suppressed:
            ctx.warnings.append(
                f"CAD.FEATURE.EDIT: {_label(target)} is suppressed, so this edit is stored but nothing rebuilt from it. "
                f"Pass unsuppress=true to restore it in the same step, or run CAD.FEATURE.SUPPRESS with suppressed=false")
        elif on_edges:
            rows = _h.settle(ctx, doc, already, cause="; ".join(changes), on_failure=on_failure)
            payload["errors"] = rows
            remember(target)
        elif wants_restore:
            ctx.warnings.append(f"CAD.FEATURE.EDIT: {_label(target)} is not suppressed; unsuppress had nothing to restore")
        if on_edges:
            ctx.modified.append(EntityRef("object", target.Name))
            ctx.artifacts.append(OperationArtifact(kind="feature_edit", payload=payload))
        elif suppressed and wants_restore:
            ctx.artifacts.append(OperationArtifact(kind="feature_edit", payload=payload))
        return None

    handler.__wrapped__ = inner
    handler.__doc__ = inner.__doc__
    return handler


def remembering(inner):
    """Wrap a fillet / chamfer creator: remember the geometry of the edges it was made on."""

    def handler(ctx: HandlerContext):
        result = inner(ctx)
        doc = ctx.document
        if doc is not None:
            for ref in ctx.created:
                obj = doc.getObject(ref.identifier)
                if obj is not None and is_dressup(obj):
                    remember(obj)
        return result

    handler.__wrapped__ = inner
    handler.__doc__ = inner.__doc__
    return handler


def register_repair(facade) -> None:
    """Wrap the registered handlers (after ``register_history``)."""
    handlers = getattr(facade, "_handlers", {})
    for operation, wrap in (("CAD.FEATURE.SUPPRESS", repair_suppress), ("CAD.FEATURE.EDIT", repair_edit),
                            ("CAD.FILLET", remembering), ("CAD.CHAMFER", remembering)):
        if operation in handlers:
            handlers[operation] = wrap(handlers[operation])
