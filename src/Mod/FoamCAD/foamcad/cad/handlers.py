# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAD operation handlers for the Model workspace (Master Plan FC3, 5.1, 6.4).

Master Plan 3.5:

    The GUI must not contain a second independent implementation of FoamCAD
    business logic.

So the geometry lives here, behind the Facade, and a GUI command is a thin
wrapper that builds a Command and calls `execute`. Both the toolbar button and
an automated FoamStudy job run this same code -- which is what makes FC2's
"GUI and API use the same mutation path" hold as the operation set grows, and
what FC3's exit criterion "users can create representative parts from scratch"
is measured against.

Handlers deliberately receive only the draft revision, the region table, and
the document (Contract A). They cannot commit, journal, or advance the head, so
those cannot be forgotten here.

This module imports FoamCAD, unlike the rest of `foamcad`. It is the adapter
layer 3.2 asks for: the thin boundary between FoamCAD's governed model and the
kernel. Import errors are raised at call time rather than import time so the
package stays loadable in a bare interpreter.
"""

from __future__ import annotations

from .tolerance_health import valid_in_own_frame  # noqa: E402 - BUG-2497: the one validity rule

import math
import time
from typing import Any

from ..facade.dispatch import Facade, HandlerContext
from ..facade.envelope import EntityRef, Quantity
from ..facade.params import input_error
from ..revision.model import geometry_signature, update_inventory_entry
from ..semantic.region import PublishIntent
from .units import to_deg, to_mm, to_scalar
from .volume import solid_mass_properties, volume as precise_volume
from .support_reference import (
    DATUM_PLANE_TYPES,
    SupportReferenceError,
    support_reference_from_params,
)


class GeometryError(RuntimeError):
    """A CAD operation could not be performed.

    The Facade converts this into a rollback, so the previous revision stays
    intact (16.5, Gate D). *diagnostics* (SM-04) are structured findings about
    the failure; the rollback returns them as a ``rollback_diagnostics`` artifact.
    """

    def __init__(self, message="", diagnostics=()):
        super().__init__(message)
        self.diagnostics = list(diagnostics)


def _foamcad():
    """Import FoamCAD lazily.

    Keeps `foamcad.cad` importable without a FoamCAD runtime, so the units and
    registration logic stay unit-testable.
    """
    try:
        import FoamApp  # noqa: PLC0415

        return FoamApp
    except ImportError as exc:  # pragma: no cover - only outside FoamCAD
        raise GeometryError(
            "this operation requires a FoamCAD runtime; foamcad.cad.handlers "
            "cannot execute geometry outside one"
        ) from exc


def _doc(ctx: HandlerContext):
    if ctx.document is None:
        raise GeometryError(
            f"{ctx.command.command_id} needs a document, but none is bound to the "
            f"Facade. Construct the Facade with document=<FoamCAD document>."
        )
    return ctx.document


def _require(ctx: HandlerContext, name: str) -> Any:
    try:
        return ctx.command.params[name]
    except KeyError:
        given = sorted(ctx.command.params)
        raise input_error(GeometryError(
            f"{ctx.command.command_id} requires parameter {name!r}; given: {given}"
        )) from None


def _object(ctx: HandlerContext, name: str):
    """Resolve an object by its FoamCAD internal Name.

    Name, never Label: a Label is a user-editable UI string, and resolving by
    it would break the moment someone renamed a body in the tree (16.3).
    """
    obj = _doc(ctx).getObject(name)
    if obj is None:
        raise GeometryError(
            f"{ctx.command.command_id}: no object named {name!r} in document "
            f"{_doc(ctx).Name!r}"
        )
    return obj


def _invalid_objects(doc) -> list:
    objects = getattr(doc, "Objects", ())
    try:  # BUG-2328: isValid() is the "Invalid" of State without building the State list per object
        return [o for o in objects if not o.isValid()]
    except AttributeError:  # a test double without isValid
        return [o for o in objects if "Invalid" in (getattr(o, "State", None) or ())]


def objects_of_types(doc, types) -> list:
    """The objects of `doc` whose TypeId is one of `types`, in document order.

    BUG-2328: Document.findObjects filters by type in C++, so a scan for a few feature types does not read a
    Python attribute of every object of the document after each command. A type no loaded module defines has no
    objects. A document without findObjects (a test double) is scanned directly."""
    if doc is None:
        return []
    find = getattr(doc, "findObjects", None)
    if not callable(find):
        return [o for o in getattr(doc, "Objects", ()) or () if getattr(o, "TypeId", "") in types]
    found = []
    for type_id in dict.fromkeys(types):
        try:
            found.extend(o for o in find(Type=type_id) if o.TypeId == type_id)
        except TypeError:  # not a document object type here
            continue
    if len(types) > 1 and len(found) > 1:
        found.sort(key=lambda o: o.ID)  # object ids are given in creation order, the order of Document.Objects
    return found


#: BUG-4528: (id(document), property names) -> [the document, its ChangeSeq read up to, names of the objects seen
#: carrying one of the properties]. The document is held so its id is not reused while the entry lives (a Document
#: takes no weak reference); a handful of entries, the least recently used dropped.
_TAGGED: dict = {}


def objects_tagged(doc, props: tuple) -> list:
    """The objects of `doc` that carry one of the (dynamic) properties `props`, in document order.

    BUG-4528: the passes after every command (derived profiles, re-extraction, zone splits) looked for their marker
    property on every object of the document, so a command cost more the bigger the model. A FoamCAD document keeps a
    change journal (Document.changedSince): the names of the objects carrying a marker are kept here and only the
    objects created or changed since the last call are looked at. Every name ever seen is kept, so an object an undo
    takes away and a redo brings back is found again; each one is checked again on every call. A document without a
    journal (a test double), or one whose journal no longer reaches back (ResyncRequired, or a read made at or before
    ChangeTombFloor: a restore into the document resets the journal there without recording what it read), is scanned
    in full. FOAMCAD_VERIFY_INCREMENTAL=1 checks the answer against a full scan."""
    if doc is None:
        return []

    def carries(obj) -> bool:
        return any(hasattr(obj, p) for p in props)

    since = getattr(doc, "changedSince", None)
    key = (id(doc), props)
    entry = _TAGGED.get(key)
    if entry is not None and entry[0] is doc and callable(since) and entry[1] > getattr(doc, "ChangeTombFloor", 0):
        try:
            delta = since(entry[1])
        except Exception:  # noqa: BLE001 - ResyncRequired (the journal starts later): scan in full below
            entry = None
        else:
            entry[2].update(name for _id, name, changed in delta["changed"] if any(p in changed for p in props))
            entry[1] = delta["to"]
            _TAGGED[key] = _TAGGED.pop(key)  # most recently used last
    else:
        entry = None
    if entry is None:
        seq = getattr(doc, "ChangeSeq", None) if callable(since) else None
        found = [o for o in getattr(doc, "Objects", ()) or () if carries(o)]
        if isinstance(seq, int):
            _TAGGED.pop(key, None)
            while len(_TAGGED) >= 16:
                del _TAGGED[next(iter(_TAGGED))]
            _TAGGED[key] = [doc, seq, {o.Name for o in found}]
        return found
    found = [o for o in map(doc.getObject, entry[2]) if o is not None and carries(o)]
    if len(found) > 1:
        found.sort(key=list(doc.Objects).index)  # document order
    from ..param.registry import IncrementalMismatch, verify_incremental  # noqa: PLC0415

    if verify_incremental():
        full = [o for o in doc.Objects if carries(o)]
        if [o.Name for o in full] != [o.Name for o in found]:
            raise IncrementalMismatch(f"objects carrying {props}: journal {[o.Name for o in found]}, "
                                      f"full scan {[o.Name for o in full]}")
    return found


def _failure_detail(obj) -> str:
    """`Label (Name): <FoamCAD status string>` -- the real reason, not just the state."""
    name = getattr(obj, "Name", "?")
    label = getattr(obj, "Label", "") or name
    text = name if label == name else f"{label} ({name})"
    from ..facade.messages import element_text  # noqa: PLC0415

    status = ""
    getter = getattr(obj, "getStatusString", None)
    if callable(getter):
        try:
            status = element_text(" / ".join(line.strip() for line in str(getter()).splitlines() if line.strip()))
        except Exception:  # noqa: BLE001 - the detail is a courtesy, never a new failure
            status = ""
    crossing = revolution_crossing(obj) if status and status != "Valid" else ""
    if crossing:  # BUG-2480: say which axis the profile crosses and where, not the kernel's words
        status = crossing
    if not status or status == "Valid":  # BUG-2722: a loft that is wrong for its sections has no kernel error
        from . import loft_precheck  # noqa: PLC0415

        status = (loft_precheck.fault(obj) or {}).get("message", status)
    return f"{text}: {status}" if status and status != "Valid" else text


def _recompute(ctx: HandlerContext, obj, unchanged=None, known_broken=()) -> None:
    """Recompute and fail loudly if the feature did not survive.

    3.8 forbids silent geometry modification; a touched-but-failed feature that
    nobody notices is the same class of problem. *unchanged* is the shape *obj* had before a placement-only
    edit: if the recompute left *obj* with the same shape (moved, not rebuilt) the command produced no new
    geometry, so it is not re-validated (BUG-672: 1.8 s for one quadcopter body). *known_broken* names objects
    the caller found broken before its edits but not yet recomputed (BUG-4384: joints saved with a lost element
    reference); their failure is not this command's.
    """
    doc = _doc(ctx)
    from .merge_observer import take_moved  # noqa: PLC0415
    from .partdesign import join_container, sync_merge_frames  # noqa: PLC0415

    # BUG-2188: join_container never moves an App::Part (an Assembly) or a non-GeoFeature, so their Shape -- an
    # Assembly's is the compound of every component, O(n) per insert -- is not built just to be tested here.
    derived = getattr(obj, "isDerivedFrom", None)
    joinable = not callable(derived) or (derived("App::GeoFeature") and not derived("App::Part"))
    shape = getattr(obj, "Shape", None) if joinable else None
    if shape is not None and shape.isNull():
        join_container(ctx, obj)  # BUG-2487: a result never built yet joins its inputs' App::Part first

    # Headless, the merge observer may already have moved the tools this op carried.
    for name in [tool.Name for tool in sync_merge_frames(doc)] + take_moved(doc):
        ref = EntityRef("object", name)
        if ref not in ctx.modified:
            ctx.modified.append(ref)
    deferred = getattr(ctx, "deferred", None)  # stub contexts in tests have none
    if deferred is not None:
        # CAD.BATCH (SM-01b): rebuilt and checked by flush_deferred at the barrier.
        if all(item is not obj for item in deferred):
            deferred.append(obj)
        return
    # Objects already broken before this command are not its fault; anything
    # that breaks now is (TD-L1-017: a pattern left a downstream Fillet
    # Invalid and still committed).
    started = time.perf_counter()
    stale = _stale_model_objects(doc, obj)
    from .feature_repair import excuse_lost  # noqa: PLC0415 - imports this module

    already = ({o.Name for o in _invalid_objects(doc)} | _settled_loft_faults(obj) | set(known_broken)
               | excuse_lost(ctx, doc))
    stale -= already
    already |= stale
    validity = time.perf_counter() - started
    started = time.perf_counter()
    if getattr(doc, "RecomputesFrozen", False) is True:
        # Hold Rebuild (BUG-083) freezes recomputes for native section edits;
        # a skipped recompute here would validate the stale model.
        doc.recompute(None, True)
    else:
        doc.recompute()
    _follow_derived(ctx, doc)
    ctx.add_time("recompute_s", time.perf_counter() - started)
    started = time.perf_counter()
    try:
        _check_recomputed(ctx, doc, obj, already, unchanged)
    finally:
        ctx.add_time("validity_s", validity + time.perf_counter() - started)
    failed = [o for o in _invalid_objects(doc) if o.Name in stale] if stale else []  # BUG-4528: no scan when none
    if failed:
        ctx.warnings.append(
            f"{len(failed)} model object(s) were waiting for a rebuild and failed it; the drawing did not change "
            f"them: {'; '.join(_failure_detail(o) for o in failed)}")


def _stale_model_objects(doc, obj) -> set:
    """BUG-3847: names of the model objects already waiting for a rebuild when a drawing object is recomputed.

    A drawing reads the model and never edits it, so a stale joint that fails the rebuild is not the new sheet's
    fault: DRAWING.NEW_SHEET was rolled back for it until a manual rebuild. Only for drawing objects: elsewhere a
    touched object may be one this command has just edited, and its failure must still roll the command back.
    """
    if not str(getattr(obj, "TypeId", "")).startswith("TechDraw::"):
        return set()
    users = set(getattr(obj, "InListRecursive", ()) or ())
    return {o.Name for o in doc.Objects
            if "Touched" in (getattr(o, "State", None) or ()) and o not in users
            and not str(getattr(o, "TypeId", "")).startswith("TechDraw::")}


_FOLLOW_PASSES = 4


def _follow_derived(ctx: HandlerContext, doc) -> None:
    """Let thin/offset profiles, up-to-vertex planes and up-to-body lengths follow their source (BUG-523/524)."""
    from .solid_edit import sync_derived  # noqa: PLC0415

    changed = None
    warnings = getattr(ctx, "warnings", None)
    for _ in range(_FOLLOW_PASSES):
        # BUG-833: after the first pass only the objects following what the previous pass changed are looked at.
        changed, problems = sync_derived(doc, changed)
        for text in problems:
            if warnings is not None and text not in warnings:
                warnings.append(text)
        if not changed:
            return
        for name in changed:
            ref = EntityRef("object", name)
            if ref not in ctx.modified and ref not in getattr(ctx, "created", ()):
                ctx.modified.append(ref)
        if getattr(doc, "RecomputesFrozen", False) is True:
            doc.recompute(None, True)
        else:
            doc.recompute()
    # BUG-833: still changing after the last pass means two derived objects follow each other; say so.
    text = (f"derived objects did not settle after {_FOLLOW_PASSES} passes ({', '.join(changed)} still "
            "changing); they may follow each other in a loop -- check their sources")
    if warnings is not None and text not in warnings:
        warnings.append(text)


def invalid_names(doc, ctx=None) -> set:
    """Names of the objects already broken, captured before a deferred run: in an error state, or a loft that is
    wrong for its sections (BUG-2722), or a feature whose edge has an unreadable name (BUG-5054: with *ctx*, one of
    those that fails is named in a warning)."""
    from . import loft_precheck  # noqa: PLC0415
    from .feature_repair import excuse_lost  # noqa: PLC0415

    return ({o.Name for o in _invalid_objects(doc)} | set(loft_precheck.faults(loft_precheck.features(doc)))
            | excuse_lost(ctx, doc))


def _loft_faults(obj) -> dict:
    """{name: fault} of the lofts `obj` is or feeds whose sections make them wrong (BUG-2722)."""
    from . import loft_precheck  # noqa: PLC0415

    return loft_precheck.faults(loft_precheck.lofts_using(obj))


def _settled_loft_faults(obj) -> set:
    """Names of the wrong lofts `obj` is or feeds that were wrong before this command: nothing they are built
    from is waiting for the recompute. A primitive or a moved section has its new shape as soon as the command
    writes it, so a loft the command is about to make wrong already measures wrong here, and is not excused."""
    from . import loft_precheck  # noqa: PLC0415

    def pending(o):
        return "Touched" in (getattr(o, "State", None) or ())

    lofts = loft_precheck.lofts_using(obj)
    found = loft_precheck.faults(lofts)
    return {loft.Name for loft in lofts
            if loft.Name in found and not any(pending(o) for o in [loft, *loft.OutListRecursive])}


def flush_deferred(ctx: HandlerContext, objects: list, already: set) -> None:
    """One recompute for a run of deferred sketch edits, then the per-edit checks."""
    doc = _doc(ctx)
    started = time.perf_counter()
    if getattr(doc, "RecomputesFrozen", False) is True:
        doc.recompute(None, True)
    else:
        doc.recompute()
    ctx.add_time("recompute_s", time.perf_counter() - started)
    started = time.perf_counter()
    try:
        for obj in objects:
            _check_recomputed(ctx, doc, obj, already)
    finally:
        ctx.add_time("validity_s", time.perf_counter() - started)
    from .sketch_operations import mixed_loft_warnings  # noqa: PLC0415 - imports this module
    ctx.warnings.extend(w for w in mixed_loft_warnings(objects) if w not in ctx.warnings)


RIGID = "rigid"  # `unchanged=` for a placement-only edit of a container whose compound is rebuilt


def _same_shape(shape, before) -> bool:
    """True when *shape* is *before* at another location (same TShape): a move, not a new result.

    *before* may be ``RIGID`` for a container (an App::Part's compound is rebuilt from its members, so it has a
    new TShape although only its Placement changed)."""
    if before is None:
        return False
    if before == RIGID:
        return True
    try:
        return bool(not before.isNull() and shape.isPartner(before))
    except Exception:  # noqa: BLE001 - a double without isPartner is validated as before
        return False


def _checked_valid(shape) -> bool:
    """``shape.isValid()``, asked once per TShape: a shape the edit's own compute already validated (or an
    earlier check passed) is not validated again (PLAN-021 2A: 1-2 s per Pull on a 2000-face body)."""
    from ..direct import stack  # noqa: PLC0415 - the memo lives with the direct edits that fill it

    if stack.known_valid(shape):
        return True
    if not valid_in_own_frame(shape):
        return False
    stack.mark_valid(shape)
    return True


#: Part Boolean features whose execute validates the unrefined result itself when Part's CheckModel preference is
#: on (FeaturePartBoolean.cpp / FeaturePartFuse.cpp / FeaturePartCommon.cpp: throwIfInvalidIfCheckModel).
_SELF_CHECKED_BOOLEANS = frozenset({"Part::Cut", "Part::Common", "Part::Fuse", "Part::MultiFuse",
                                    "Part::MultiCommon"})


def _self_checked(obj, shape) -> bool:
    """True when *obj* is an unrefined Part Boolean that just recomputed with Part's own result check on: its
    execute already ran the same ``isValid`` (FCBRepAlgoAPIHelper::isValid) on this very shape and would have
    failed the recompute otherwise. BUG-2185: asking again cost 13-15 s on the pavilion Cut. A refined result is
    a different shape (the check runs before the refine), so it is still validated here."""
    if str(getattr(obj, "TypeId", "")) not in _SELF_CHECKED_BOOLEANS or getattr(obj, "Refine", True) is not False:
        return False
    state = getattr(obj, "State", None) or ()
    if "Invalid" in state or "Touched" in state:
        return False
    import FoamApp  # noqa: PLC0415

    if not FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Part/Boolean").GetBool("CheckModel", True):
        return False
    from ..direct import stack  # noqa: PLC0415

    stack.mark_valid(shape)  # a later check of the same shape in this commit (the repair report) reads the memo
    return True


def _signed_volume(shape) -> float:
    """``shape.Volume``, measured once per shape in a commit (BUG-2185: 2.4-3.9 s each on the pavilion Cut, which
    the inverted-solid check, the repair report and the revision signature each measured again)."""
    from . import shape_memo  # noqa: PLC0415

    volume = shape_memo.recall_volume(shape)
    if volume is None:
        volume = float(shape.Volume)
        shape_memo.remember_volume(shape, volume)
    return volume


def _check_recomputed(ctx: HandlerContext, doc, obj, already, unchanged=None) -> None:
    """Raise if *obj* or a dependent not in *already* is now broken."""
    from .feature_repair import lost_its_link, say_lost  # noqa: PLC0415 - imports this module
    from .history import waiting_text, waits_for  # noqa: PLC0415

    failed = waits_for(obj)
    if failed is not None:  # F-2-2: the recompute skipped it
        if getattr(obj, "Shape", None) is not None and obj.Shape.isNull():
            body = next((o for o in obj.OutList if waits_for(o) is not None), obj)
            raise GeometryError(f"{ctx.command.command_id}: {waiting_text(body, failed)}")
        ctx.warnings.append(waiting_text(obj, failed))
    if getattr(obj, "State", None) and "Invalid" in obj.State and not lost_its_link(ctx, doc, obj):
        raise GeometryError(
            f"{ctx.command.command_id}: {obj.Name} failed to recompute "
            f"(state: {obj.State}) -- {_failure_detail(obj)}. The previous "
            f"revision is preserved.",
            [_diagnosis(ctx, obj, obj, "TARGET_INVALID")],
        )
    broken = [o for o in _invalid_objects(doc) if o.Name not in already and o is not obj]
    if broken:
        raise GeometryError(
            f"{ctx.command.command_id}: {obj.Name} broke {len(broken)} dependent "
            f"object(s): {'; '.join(_failure_detail(o) for o in broken)}. "
            f"The previous revision is preserved.",
            [_diagnosis(ctx, obj, o, "DEPENDENT_INVALID") for o in broken],
        )
    say_lost(ctx, doc, already)
    _say_long_sweeps(ctx, obj)
    # BUG-2722: OCC builds a loft over a section of no size, or over sections out of station order, as a wrong
    # shape it reports valid; only CAD.LOFT's own pre-check refused those. Whatever built or edited the loft
    # (another loft option, a section edit, a raw Part::Loft or a PartDesign loft) is refused the same way
    # (a loft the kernel itself could not build was reported above, as before).
    for name, failure in _loft_faults(obj).items():
        if name not in already:
            from . import loft_precheck  # noqa: PLC0415

            raise loft_precheck.feature_error(doc.getObject(name), failure, ctx.command.command_id)
    # BUG-2188: a RIGID container (an assembly) is not re-validated, so its compound is not even fetched: building it
    # cost 0.2 s of a 0.55 s INSERT batch at 2000 links.
    shape = None if unchanged == RIGID else getattr(obj, "Shape", None)
    # An offloaded result was validated in the worker (isValid can cost 30 s on a big shell).
    if (shape is not None and not shape.isNull() and _attested(ctx, obj) is None
            and not _same_shape(shape, unchanged) and not _self_checked(obj, shape) and not _checked_valid(shape)):
        crossing = _crossing_profiles(obj)
        hint = (f" Profile(s) {', '.join(crossing)} cross themselves; fix those sections."
                if crossing else "")
        cause = f"self-crossing profile(s): {', '.join(crossing)}" if crossing else "unknown"
        raise GeometryError(
            f"{ctx.command.command_id}: {obj.Name} produced an invalid shape.{hint} "
            f"The previous revision is preserved.",
            [_diagnosis(ctx, obj, obj, "INVALID_SHAPE", cause)],
        )


def _say_long_sweeps(ctx: HandlerContext, obj) -> None:
    """PLAN-038 F-2-17: name the sweeps an earlier version made past their sections; a rebuild leaves them so."""
    from .loft_precheck import is_sweep  # noqa: PLC0415
    from .sweep_span import longer_than_sections  # noqa: PLC0415

    for one in (obj, *(getattr(obj, "InListRecursive", None) or ())):
        if is_sweep(one) and longer_than_sections(one):
            note = (f"{one.Label} does not end at its first and last section: an earlier version made it along the "
                    f"whole path. It stays as it is; make it again to get only the part between them.")
            if note not in ctx.warnings:
                ctx.warnings.append(note)


def _diagnosis(ctx: HandlerContext, root, obj, code: str, cause: str = "unknown") -> dict:
    """One structured rollback finding (SM-04). *cause* is stated only when measured."""
    status = ""
    getter = getattr(obj, "getStatusString", None)
    if callable(getter):
        try:
            status = str(getter()).strip()
        except Exception:  # noqa: BLE001 - the detail is a courtesy, never a new failure
            status = ""
    chain = _dependency_chain(root, obj)
    by_name = {getattr(o, "Name", None): o for o in getattr(ctx.document, "Objects", ())}
    return {"code": code, "operation": ctx.command.command_id, "object": getattr(obj, "Name", "?"),
            "label": getattr(obj, "Label", ""), "type_id": str(getattr(obj, "TypeId", "")),
            "state": list(getattr(obj, "State", None) or ()), "native_error": status,
            "chain": chain, "cause": cause,
            "evidence": [_measure(by_name[name]) for name in chain if name in by_name]}


def _measure(obj) -> dict:
    """What a chain member measured as at the failure (F7): facts, not a cause."""
    shape = getattr(obj, "Shape", None)
    measured = {"object": obj.Name, "type_id": str(getattr(obj, "TypeId", "")),
                "state": list(getattr(obj, "State", None) or ()), "shape": shape is not None}
    if shape is None:
        return measured
    try:
        measured["null"] = shape.isNull()
        if not measured["null"]:
            measured.update(valid=valid_in_own_frame(shape), solids=len(shape.Solids), shells=len(shape.Shells),
                            faces=len(shape.Faces))
    except Exception as exc:  # noqa: BLE001 - a measurement that fails is reported, never raised
        measured["error"] = str(exc)
    return measured


def _dependency_chain(root, obj) -> list:
    """Names from *root* to *obj* along InList (who uses whom); [] if *obj* is not downstream."""
    if obj is root:
        return [root.Name]
    previous, queue = {root.Name: None}, [root]
    while queue:
        current = queue.pop(0)
        for user in getattr(current, "InList", ()) or ():
            if user.Name in previous:
                continue
            previous[user.Name] = current.Name
            if user is obj or user.Name == obj.Name:
                chain, name = [], user.Name
                while name is not None:
                    chain.append(name)
                    name = previous[name]
                return chain[::-1]
            queue.append(user)
    return []


def _crossing_profiles(obj) -> list:
    """Input sketches with a closed wire that crosses itself (a loft/pad's usual cause)."""
    import Part  # noqa: PLC0415

    found = []
    for src in getattr(obj, "OutList", ()):
        if not str(getattr(src, "TypeId", "")).startswith(("Sketcher::", "Part::Part2DObject")):
            continue
        for index, wire in enumerate(getattr(getattr(src, "Shape", None), "Wires", ()), 1):
            try:
                bad = wire.isClosed() and not Part.Face(wire).isValid()
            except Exception:  # noqa: BLE001 - a non-planar wire is not this diagnosis
                bad = False
            if bad:
                found.append(f"{src.Name} (wire {index})")
    return found


def _record(ctx: HandlerContext, obj, *, created: bool = True) -> None:
    if created:
        from .partdesign import join_container  # noqa: PLC0415 - partdesign imports this module

        join_container(ctx, obj)
        try:  # BUG-3550 (PLAN-027 C): a result keeps the colour of the body it was made from
            from .assembly_operations import carry_appearance  # noqa: PLC0415

            carry_appearance(obj)
        except Exception:  # noqa: BLE001 - display state never fails an edit
            pass
    ref = EntityRef("object", obj.Name)
    (ctx.created if created else ctx.modified).append(ref)
    pre = _attested(ctx, obj)
    ctx.revision.body_inventory[obj.Name] = {
        "type_id": obj.TypeId,
        "label": obj.Label,
        **geometry_signature(obj, pre.signature_fields() if pre is not None else None),
    }


# ---------------------------------------------------------------- primitives

#: The world axes a primitive's rotation and a Part revolve take (the spec's enum reads this table).
_AXIS_VECTORS = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}
#: CAD.DATUM.CREATE kinds ("line" and "coordinate_system" are aliases).
DATUM_KINDS = ("plane", "axis", "point", "lcs")

_PRIMITIVES = {
    "box": ("Part::Box", {"length": "Length", "width": "Width", "height": "Height"}),
    "cylinder": ("Part::Cylinder", {"radius": "Radius", "height": "Height"}),
    "sphere": ("Part::Sphere", {"radius": "Radius"}),
    "cone": ("Part::Cone", {"radius1": "Radius1", "radius2": "Radius2", "height": "Height"}),
    "torus": ("Part::Torus", {"radius1": "Radius1", "radius2": "Radius2"}),
}


#: Which property holds the sweep angle of each primitive that has one (BUG-2307).
_SWEEP_ANGLE = {"cylinder": "Angle", "cone": "Angle", "sphere": "Angle3", "torus": "Angle3"}


def create_primitive(ctx: HandlerContext) -> None:
    """CAD.PRIMITIVE.CREATE (6.3).

    Every dimension arrives as a Quantity and is converted through
    `units`, so `length=Quantity(1.0, "in")` yields 25.4 mm rather than 1 mm.
    """
    doc = _doc(ctx)
    kind = str(_require(ctx, "kind")).lower()

    if kind not in _PRIMITIVES:
        raise GeometryError(
            f"unknown primitive {kind!r}; supported: {sorted(_PRIMITIVES)}"
        )

    type_id, dimension_map = _PRIMITIVES[kind]
    obj = doc.addObject(type_id, ctx.command.params.get("name", kind.capitalize()))

    for param, prop in dimension_map.items():
        if param in ctx.command.params:
            setattr(obj, prop, to_mm(ctx.command.params[param]))

    if "angle" in ctx.command.params:
        # BUG-2307: the sweep is `Angle` on a cylinder and cone, `Angle3` on a sphere and torus (their Angle1 /
        # Angle2 are the latitude limits / tube section); a box has none.
        angle_property = _SWEEP_ANGLE.get(kind)
        if angle_property is None:
            raise GeometryError(
                f"CAD.PRIMITIVE.CREATE: a {kind} has no sweep angle; angle applies to "
                f"{sorted(_SWEEP_ANGLE)}")
        setattr(obj, angle_property, to_deg(ctx.command.params["angle"]))

    placement = ctx.command.params.get("position")
    if placement is not None:
        FoamApp = _foamcad()
        obj.Placement.Base = FoamApp.Vector(*(to_mm(p) for p in placement))

    if "rotation" in ctx.command.params:
        FoamApp = _foamcad()
        axes = _AXIS_VECTORS
        axis = str(ctx.command.params.get("axis", "Z")).upper()
        if axis not in axes:
            raise GeometryError("Rotation axis must be X, Y or Z")
        obj.Placement.Rotation = FoamApp.Rotation(
            FoamApp.Vector(*axes[axis]), to_deg(ctx.command.params["rotation"])
        )
    reference = ctx.command.params.get("reference")
    if reference:
        base = _object(ctx, str(reference))
        if base is obj:
            raise GeometryError("A primitive cannot use itself as its coordinate reference")
        obj.Placement = base.Placement.multiply(obj.Placement)

    _recompute(ctx, obj)
    _record(ctx, obj)


# ------------------------------------------------------------------ sketches


#: The three datum planes CAD.SKETCH.CREATE has always accepted.
_SKETCH_PLANES = ("XY", "XZ", "YZ")


def _sketch_rotations(FoamApp) -> dict:
    """Rotations taking a sketch's local XY onto each datum plane."""
    return {
        "XY": FoamApp.Rotation(0, 0, 0, 1),
        "XZ": FoamApp.Rotation(FoamApp.Vector(1, 0, 0), 90),
        # D47 (BUG-3609): the stock YZ plane (local x world Y, y world Z, normal +X), seen from +X as the Right
        # view, so a positive Pull of a region goes +X toward the viewer (was Rotation(Y, -90): Z, Y, normal -X).
        "YZ": FoamApp.Rotation(0.5, 0.5, 0.5, 0.5),
    }


def _sketch_support(ctx: HandlerContext):
    """Resolve and validate `support=` / `support_face=` for CAD.SKETCH.CREATE.

    Every check runs BEFORE the sketch is created, so a rejected request leaves
    the document exactly as it found it. The Facade rolls the revision back
    either way, but an orphaned `Sketcher::SketchObject` sitting in the tree is
    a visible artifact of a command that reported failure, and 3.8 does not
    allow the geometry and the report to disagree.
    """
    params = ctx.command.params
    try:
        reference = support_reference_from_params(params, _doc(ctx).Name)
    except SupportReferenceError as exc:
        raise GeometryError(f"CAD.SKETCH.CREATE: {exc}") from exc
    if reference is None:
        raise GeometryError("CAD.SKETCH.CREATE: support reference is missing")
    base = _object(ctx, reference.object_name)
    if params.get("context_host"):
        # AS-10: a part edited in place may sketch only on its own geometry or on a controlled reference.
        from .context_edit import check_support_in_host  # noqa: PLC0415
        check_support_in_host(ctx, base, params["context_host"])
    type_id = getattr(base, "TypeId", "")
    # A whole datum plane -- Part::Plane, a PartDesign datum or an origin
    # plane -- attaches at object level. A plane that also has a real Face1
    # (Part::Plane) may be picked by that face instead; it then takes the
    # ordinary face route below, exactly like a face on a solid.
    if type_id in DATUM_PLANE_TYPES and reference.face_index is None:
        return base, None

    index = reference.face_index
    if index is None:
        raise GeometryError("CAD.SKETCH.CREATE: solid support needs a FaceN subelement")

    shape = getattr(base, "Shape", None)
    if shape is None or not shape.Faces:
        raise GeometryError(
            f"CAD.SKETCH.CREATE: {base.Name} has no faces to sketch on"
        )
    if not 1 <= index <= len(shape.Faces):
        raise GeometryError(
            f"CAD.SKETCH.CREATE: Face{index} does not exist on {base.Name}; "
            f"it has {len(shape.Faces)} face(s)"
        )

    face = shape.Faces[index - 1]
    surface = type(face.Surface).__name__
    is_planar = (surface == "Plane") or (hasattr(face, "isPlanar") and callable(face.isPlanar) and face.isPlanar())
    if not is_planar and hasattr(face, "findPlane") and callable(face.findPlane):
        try:
            if face.findPlane() is not None:
                is_planar = True
        except Exception:
            pass
    if not is_planar:
        raise GeometryError(
            f"CAD.SKETCH.CREATE: {base.Name}.Face{index} is a {surface}, not a "
            f"planar face. A sketch needs a plane to lie in: pick a flat face, "
            f"or pass plane= for a datum plane."
        )
    return base, index


#: Station frames along the global axes (SM-43): (sketch x, sketch y, normal),
#: right-handed, the normal pointing up the axis so a positive offset is a
#: station further along it. X stations see the YZ section (fuselage
#: frames), Z stations the XY one (waterlines).
_STATION_AXES = {
    "X": ((0, 1, 0), (0, 0, 1), (1, 0, 0)),
    "Y": ((0, 0, 1), (1, 0, 0), (0, 1, 0)),
    "Z": ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
}
#: Objects that are a line as a whole: a datum axis inside or outside a Body,
#: or an origin axis.
DATUM_LINE_TYPES = ("App::Line", "Part::DatumLine", "PartDesign::Line")


def _sketch_station(ctx: HandlerContext):
    """Resolve `station=` for CAD.SKETCH.CREATE (SM-43), before anything is made.

    Returns ("placement", Placement) for a global axis, or ("attach", (obj,
    sub), offset mm) for a datum line or a straight edge.
    """
    FoamApp = _foamcad()
    params = ctx.command.params
    station = params["station"]
    clash = [key for key in ("plane", "position", "offset", "support", "support_ref", "support_face")
             if params.get(key) is not None]
    if clash:
        raise GeometryError(
            f"CAD.SKETCH.CREATE: station= says where the sketch lies by itself; "
            f"drop {', '.join(clash)} (the station's own offset= moves it along the axis)"
        )
    if not isinstance(station, dict) or "axis" not in station or set(station) - {"axis", "offset"}:
        raise GeometryError(
            'CAD.SKETCH.CREATE: station must be {"axis": "X" | "Y" | "Z" | <datum line> | '
            '"<object>.EdgeN", "offset": <length>}'
        )
    offset = to_mm(station["offset"]) if station.get("offset") is not None else 0.0
    axis = str(station["axis"])
    if axis.upper() in _STATION_AXES:
        x, y, z = (FoamApp.Vector(*v) for v in _STATION_AXES[axis.upper()])
        rotation = FoamApp.Rotation(x, y, z, "ZXY")
        return "placement", FoamApp.Placement(z * offset, rotation)

    name, _, sub = axis.partition(".")
    obj = _object(ctx, name)
    if sub:
        try:
            edge = obj.Shape.getElement(sub)
        except Exception:
            edge = None
        if edge is None or edge.isNull() or not sub.startswith("Edge"):
            raise GeometryError(f"CAD.SKETCH.CREATE: station axis {axis!r}: {obj.Name} has no edge {sub}")
        if type(edge.Curve).__name__ not in ("Line", "LineSegment"):
            raise GeometryError(
                f"CAD.SKETCH.CREATE: station axis {axis} is a {type(edge.Curve).__name__}, "
                f"not a straight edge; a station runs along a line"
            )
    elif getattr(obj, "TypeId", "") not in DATUM_LINE_TYPES:
        raise GeometryError(
            f"CAD.SKETCH.CREATE: station axis {obj.Name} is a {getattr(obj, 'TypeId', '?')}, "
            f"not a datum line; pass X, Y, Z, a datum axis or an \"Object.EdgeN\" straight edge"
        )
    return "attach", (obj, sub), offset


def create_sketch(ctx: HandlerContext) -> None:
    """CAD.SKETCH.CREATE (6.2).

    Creates an attached sketch. Geometry inside it is added by the Sketcher
    itself; FC3 owns creation and attachment, which is what a Pad needs.

    There are two ways to say where the sketch lies, and they are mutually
    exclusive.

    `plane=` names one of the three datum planes and gives an unattached sketch
    whose Placement this handler sets outright. That is the original contract
    and nothing about it has changed.

    `support=` plus `support_face=` names a planar face on an existing object
    and gives an ATTACHED sketch, through FoamCAD's own `AttachmentSupport`
    with `MapMode = "FlatFace"` -- the same mechanism the stock Sketcher's "map
    sketch to face" uses. Attached rather than baked on purpose: the whole
    point of sketching on a face is that the sketch belongs to the face, so
    when the face moves the sketch moves with it. Baking the placement would
    produce a sketch that silently detaches the first time the model is edited,
    which looks like it works and then quietly does not.

    The attachment inherits FoamCAD's topological naming behaviour: `Face3` is
    an index into the current shape, so an upstream edit that renumbers faces
    re-aims the attachment. That is the kernel's limitation rather than this
    handler's, it is what the stock Sketcher does too, and it is written into
    the capability matrix rather than papered over here.

    `station={"axis": ..., "offset": ...}` (SM-43) is the third way: a section
    plane square to an axis, `offset` along it. X / Y / Z give an unattached
    sketch (see `_STATION_AXES`); a datum line, origin axis or "Obj.EdgeN"
    straight edge gives one attached NormalToEdge, so it follows the line.
    """
    doc = _doc(ctx)
    FoamApp = _foamcad()
    params = ctx.command.params

    # Resolve and validate first; create nothing until the request is known to
    # be answerable.
    station = _sketch_station(ctx) if params.get("station") is not None else None
    # ``support_ref`` is the complete API/agent representation.  Legacy
    # ``support`` remains accepted for existing saved workflows, but it must
    # not be the gate that decides whether attachment validation happens.
    support = params.get("support_ref") if params.get("support_ref") is not None else params.get("support")
    if station is not None:
        pass  # _sketch_station refused every other placement key
    elif support is not None:
        if "plane" in params:
            raise GeometryError(
                "CAD.SKETCH.CREATE: pass either plane= or support=, not both. "
                "A sketch lies on one plane, and the face's own plane is the "
                "one support= is asking for."
            )
        if params.get("position") is not None:
            raise GeometryError(
                "CAD.SKETCH.CREATE: position= cannot be combined with support=. "
                "An attached sketch's placement belongs to the attachment "
                "engine and would be overwritten. Use offset= to stand the "
                "sketch off the face along its normal."
            )
        base_object, face_index = _sketch_support(ctx)
        if face_index is not None and not params.get("context_host"):
            # BUG-3943: a face picked on a Body's tip feature is in the Body's frame; the sketch (outside the
            # Body) attaches to the same face of the Body, where it is seen.
            from .linked_edit import body_of_tip  # noqa: PLC0415

            base_object = body_of_tip(base_object) or base_object
    else:
        plane = str(params.get("plane", "XY")).upper()
        if plane not in _SKETCH_PLANES:
            raise GeometryError(
                f"unknown sketch plane {plane!r}; supported: "
                f"{', '.join(_SKETCH_PLANES)}, or a planar face via support="
            )

    obj = doc.addObject("Sketcher::SketchObject", params.get("name", "Sketch"))

    if station is not None and station[0] == "placement":
        obj.Placement = station[1]
    elif station is not None:
        # NormalToEdge gives a plane through the line's origin (a finite
        # edge's start) whose normal points BACK along the line, for every
        # line kind; the half turn about X faces it forward, so the offset
        # runs the same way as the line, as it does for X/Y/Z.
        (line, sub), offset = station[1], station[2]
        obj.AttachmentSupport = [(line, (sub,) if sub else "")]
        obj.MapMode = "NormalToEdge"
        obj.AttachmentOffset = FoamApp.Placement(
            FoamApp.Vector(0, 0, -offset), FoamApp.Rotation(FoamApp.Vector(1, 0, 0), 180)
        )
    elif support is not None:
        if face_index is None:
            obj.AttachmentSupport = [(base_object, "")]
            obj.MapMode = "ObjectXY"
        else:
            obj.AttachmentSupport = [(base_object, (f"Face{face_index}",))]
            obj.MapMode = "FlatFace"
        offset = params.get("offset")
        if offset is not None:
            # Along the sketch's own normal, which after FlatFace is the face
            # normal -- the same meaning offset= carries on the plane branch.
            obj.AttachmentOffset = FoamApp.Placement(
                FoamApp.Vector(0, 0, to_mm(offset)), FoamApp.Rotation()
            )
    else:
        rotation = _sketch_rotations(FoamApp)[plane]
        # `position` places the sketch anywhere; `offset` is the common special
        # case of standing the sketch off its plane along the normal. A sweep
        # profile must sit at the path's start point, which needs the general
        # form.
        #
        # The offset is rotated into the sketch's own frame, which is the
        # meaning it has always claimed and the meaning it carries on the
        # support= branch, where AttachmentOffset is local by construction.
        # Until ADR-R5-002 it was applied along global Z unrotated, which on
        # XY happened to coincide with the normal and on XZ/YZ slid the sketch
        # WITHIN its own plane.
        # BUG-2766: with both, `offset` stands the sketch off `position` along the normal (it was dropped).
        position = params.get("position")
        offset = params.get("offset")
        base = rotation.multVec(
            FoamApp.Vector(0, 0, to_mm(offset) if offset is not None else 0)
        )
        if position is not None:
            base = base + FoamApp.Vector(*(to_mm(p) for p in position))
        obj.Placement = FoamApp.Placement(base, rotation)

    _recompute(ctx, obj)
    _record(ctx, obj)
    _report_sketch_frame(ctx, obj)


def _report_sketch_frame(ctx: HandlerContext, sketch) -> None:
    """BUG-2291: say which world directions the new sketch's x, y and normal are.

    The YZ plane's local x is world Y and its y world Z (normal +X, D47; before, x was world Z and the normal
    -X); an agent that sizes a width/height or places `Placement.Base` for it from the plane name alone may
    swap them. The frame is in the reply, whatever the plane or support was.
    """
    try:
        FoamApp = _foamcad()
        rotation = sketch.Placement.Rotation
        axes = {name: [round(c, 6) + 0.0 for c in (rotation.multVec(FoamApp.Vector(*v)).x,
                                                   rotation.multVec(FoamApp.Vector(*v)).y,
                                                   rotation.multVec(FoamApp.Vector(*v)).z)]
                for name, v in (("x", (1, 0, 0)), ("y", (0, 1, 0)), ("normal", (0, 0, 1)))}
        origin = sketch.Placement.Base
    except Exception:  # noqa: BLE001 - a frame that cannot be read is simply not reported
        return
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415

    ctx.artifacts.append(OperationArtifact(kind="sketch_frame", payload={
        "object": sketch.Name, "local_x": axes["x"], "local_y": axes["y"], "normal": axes["normal"],
        "origin": [origin.x, origin.y, origin.z]}))


def _sketch_rectangle(sketch, width_mm: float, height_mm: float) -> None:
    """Add a closed, fully-constrained rectangle.

    Fully constrained on purpose: 6.2 requires constraint status to be
    meaningful, and an under-constrained profile silently changes shape when a
    later parameter moves.
    """
    import Part as _Part  # noqa: PLC0415
    import Sketcher as _Sketcher  # noqa: PLC0415

    FoamApp = _foamcad()
    half_w, half_h = width_mm / 2.0, height_mm / 2.0
    corners = [
        FoamApp.Vector(-half_w, -half_h, 0),
        FoamApp.Vector(half_w, -half_h, 0),
        FoamApp.Vector(half_w, half_h, 0),
        FoamApp.Vector(-half_w, half_h, 0),
    ]
    for i in range(4):
        sketch.addGeometry(
            _Part.LineSegment(corners[i], corners[(i + 1) % 4]), False
        )
    for i in range(4):
        sketch.addConstraint(
            _Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1)
        )
    sketch.addConstraint(_Sketcher.Constraint("Horizontal", 0))
    sketch.addConstraint(_Sketcher.Constraint("Horizontal", 2))
    sketch.addConstraint(_Sketcher.Constraint("Vertical", 1))
    sketch.addConstraint(_Sketcher.Constraint("Vertical", 3))

    # The four constraints above do NOT finish the job, and this function
    # claimed for a long time that they did.
    #
    # Four line segments carry 16 degrees of freedom. The coincidences remove
    # 8 and the horizontal/vertical pair removes 4, leaving 4: the rectangle's
    # width, its height, and where it sits. So the profile was free to change
    # shape when a later parameter moved -- the precise failure the docstring
    # says it exists to prevent, and 6.2 requires constraint status to be
    # meaningful rather than aspirational.
    #
    # The remaining 4 are removed by two dimensions and one symmetry. Symmetry
    # about the origin is used rather than anchoring a corner because the
    # corners are built symmetrically: anchoring one would silently relocate
    # the rectangle, and this helper's callers position the SKETCH, not the
    # profile inside it.
    sketch.addConstraint(_Sketcher.Constraint("DistanceX", 0, 1, 0, 2, width_mm))
    sketch.addConstraint(_Sketcher.Constraint("DistanceY", 1, 1, 1, 2, height_mm))
    sketch.addConstraint(_Sketcher.Constraint("Symmetric", 0, 1, 2, 1, -1, 1))


def create_rectangle_sketch(ctx: HandlerContext) -> None:
    """CAD.SKETCH.CONSTRAIN: a constrained rectangular profile.

    A convenience over raw Sketcher for the commonest profile. The general
    sketch editor stays the native Sketcher (19.2), reachable in Advanced mode.

    `sketch=` constrains a sketch that already exists; without it one is
    created, as before.

    That parameter is why §18.1's "Create sketch -> Constrain and dimension"
    is two steps rather than one. Until it existed this handler called
    `create_sketch` unconditionally, so the second step built a SECOND sketch
    and left the first orphaned in the document -- the two operations §18 lists
    in sequence could not be performed in sequence. Passing `sketch=` or
    `target=` was silently ignored, which is the part that made it a defect
    rather than a limitation: the caller's intent was expressed and discarded.
    """
    named = ctx.command.params.get("sketch") or ctx.command.params.get("target")
    if named is None:
        create_sketch(ctx)
        sketch = _object(ctx, ctx.created[-1].identifier)
    else:
        sketch = _object(ctx, str(named))
        if not sketch.isDerivedFrom("Sketcher::SketchObject"):  # F-16-9
            raise input_error(GeometryError(f"{ctx.command.command_id}: {sketch.Name} is not a sketch"))
        if getattr(sketch, "GeometryCount", 0):
            # Adding a second profile to an occupied sketch would leave two
            # closed regions and a pad that consumes both. Refused rather than
            # merged: which one the user wanted is not recoverable here.
            raise GeometryError(
                f"{ctx.command.command_id}: {sketch.Name} already carries "
                f"{sketch.GeometryCount} geometries. This adds a profile to an "
                f"empty sketch; edit an existing profile in the Sketcher (19.2)"
            )
        ctx.modified.append(EntityRef("object", sketch.Name))
    _sketch_rectangle(
        sketch, to_mm(_require(ctx, "width")), to_mm(_require(ctx, "height"))
    )
    _recompute(ctx, sketch)

    if not sketch.FullyConstrained:
        ctx.warnings.append(
            f"{sketch.Name} is not fully constrained "
            f"({sketch.GeometryCount} geometries); its shape may change "
            f"unexpectedly when parameters move (6.2)"
        )


# ------------------------------------------------------------------ features


def _optional_object(ctx: HandlerContext, key: str):
    name = ctx.command.params.get(key)
    return None if name is None else _object(ctx, str(name))


def hidden_sketch_note(obj) -> str:
    """BUG-3776 (lead ruling: a consumed sketch stays hidden): the note a commit carries when it hides a shown
    sketch, saying where to find it; "" for anything else or a sketch that was hidden already. Call it before
    hiding."""
    if getattr(obj, "TypeId", "") != "Sketcher::SketchObject" or not getattr(obj, "Visibility", False):
        return ""
    return (f"{getattr(obj, 'Label', '') or obj.Name} is hidden now that this feature uses it; right-click the "
            f"part in the view and choose Show sketch or Edit sketch, or select it in the Structure tree and press "
            f"Space to show it")


def _hide_consumed(ctx: HandlerContext, *operands) -> None:
    """Hide the sketches a Part-level feature consumed, as PartDesign does (BUG-053), and their region surfaces
    (BUG-4102)."""
    from .region_surfaces import hide_region_surfaces  # noqa: PLC0415

    for operand in operands:
        note = hidden_sketch_note(operand)
        if note:
            ctx.warnings.append(note)
        try:
            operand.Visibility = False
        except Exception:
            continue
        ctx.modified.append(EntityRef("object", operand.Name))
        ctx.modified.extend(EntityRef("object", name) for name in hide_region_surfaces(operand))


def _merged_source(ctx: HandlerContext, profile):
    """BUG-4035: what a stand-alone Part::Extrusion / Part::Revolution is built from: `profile` itself, or, when its
    closed loops cross or touch, a hidden feature following it that holds the union of its regions (a Part feature
    makes one face per loop, so overlapping loops gave overlapping solids)."""
    from .sketch_surface import loops_overlap, merged_profile  # noqa: PLC0415

    if not loops_overlap(getattr(profile, "Shape", None)):
        return profile
    merged = merged_profile(_doc(ctx), profile)
    ctx.created.append(EntityRef("object", merged.Name))
    return merged


def pad(ctx: HandlerContext) -> None:
    """CAD.PAD (6.4): extrude a profile into a solid.

    End conditions (`end_condition=`, `up_to_face=`, `length2=`) and `body=` /
    `base=` build a PartDesign Pad in a Body (ADR-IA-001); see `partdesign`.
    """
    from . import partdesign  # noqa: PLC0415

    doc = _doc(ctx)
    profile = _object(ctx, str(_require(ctx, "profile")))
    base = _optional_object(ctx, "base")
    if (base is not None or partdesign.wanted(ctx, profile=profile, direction_ok=True)
            or partdesign.body_by_default(ctx, profile)):  # BUG-3023: no body= is a Body, as in the GUI
        partdesign.build(ctx, type_id="PartDesign::Pad", label="Pad", kind="pad",
                         size_key="length", profile=profile, base=base)
        return
    length_mm = to_mm(_require(ctx, "length"))

    obj = doc.addObject("Part::Extrusion", ctx.command.params.get("name", "Pad"))
    obj.Base = _merged_source(ctx, profile)  # BUG-4035: overlapping loops pad as their union, as on the Body path
    obj.DirMode = "Normal"
    # BUG-2289: the run direction follows the request, not the sketch plane (XY +Z, XZ -Y, YZ +X):
    # `direction` names it, `reversed` turns it round, on this stand-alone Part path as on the Body path.
    direction = partdesign._custom_direction(ctx, profile, "pad", partdesign._end_condition(ctx.command.params))
    if direction is not None:
        obj.DirMode = "Custom"
        # F-21-1: `direction` is a world direction; the extrusion reads Dir in the frame of the part it goes into
        obj.Dir = partdesign.container_frame(profile).Rotation.inverted().multVec(direction)
    if ctx.command.params.get("reversed"):
        obj.Reversed = True
    obj.LengthFwd = length_mm
    obj.Solid = True
    obj.Symmetric = (bool(ctx.command.params.get("symmetric", False))
                     or partdesign._end_condition(ctx.command.params) in ("symmetric", "mid_plane"))

    if "taper" in ctx.command.params:
        obj.TaperAngle = to_deg(ctx.command.params["taper"])

    _recompute(ctx, obj)
    if not obj.Shape.Solids:
        raise GeometryError(
            f"CAD.PAD: {profile.Name} did not produce a solid. The profile must "
            f"be a closed wire. For an open profile use CAD.SURFACE.PROFILE (a surface, not a solid)."
        )
    _record(ctx, obj)
    _hide_consumed(ctx, profile)


def revolve_direction(axis):
    """BUG-2480: a revolve axis direction: X, Y or Z (the world axes, exactly as before), or [x, y, z] numbers."""
    FoamApp = _foamcad()
    if isinstance(axis, (list, tuple)):
        try:
            vector = FoamApp.Vector(*(float(getattr(c, "value", c)) for c in axis))
        except (TypeError, ValueError):
            vector = None
        if len(axis) != 3 or vector is None or vector.Length < 1e-9:
            raise input_error(GeometryError(f"CAD.REVOLVE: axis {list(axis)!r} must be three numbers, not all zero"))
        return vector.normalize()
    key = str(axis).upper()
    if key not in _AXIS_VECTORS:
        raise GeometryError(f"unknown revolve axis {axis!r}; supported: X, Y, Z or a direction [x, y, z]")
    return FoamApp.Vector(*_AXIS_VECTORS[key])


def revolve_axis_base(point):
    """BUG-2480: `axis_base` [x, y, z] (lengths) as a Vector in mm, or None when it is not given."""
    if point is None:
        return None
    return _foamcad().Vector(*(to_mm(c) for c in point))


def revolve_crossing(shape, base, direction, tolerance=1e-6):
    """BUG-2480: where the region of a planar profile crosses the line through `base` along `direction`.

    Returns the two ends of the stretch of that line inside the region, or None when the region lies on one side of
    it. Touching the line (along an edge or at a vertex) is not crossing: a profile may close on its own axis.
    """
    import Part  # noqa: PLC0415

    faces = list(getattr(shape, "Faces", ()))
    if not faces:
        wires = [wire for wire in getattr(shape, "Wires", ()) if wire.isClosed()]
        if not wires:
            return None
        try:
            faces = list(Part.makeFace(wires, "Part::FaceMakerBullseye").Faces)
        except Exception:  # noqa: BLE001 - no region to test: the revolve reports its own failure
            return None
    d = _foamcad().Vector(direction)
    if d.Length < 1e-12:
        return None
    d.normalize()
    for face in faces:
        box = face.BoundBox
        middle = base + d * (box.Center - base).dot(d)
        half = box.DiagonalLength + 1.0
        try:
            common = face.common(Part.LineSegment(middle - d * half, middle + d * half).toShape())
        except Exception:  # noqa: BLE001 - the kernel could not intersect them: no verdict here
            continue
        for edge in common.Edges:
            if edge.Length <= tolerance:
                continue
            mid = edge.valueAt(0.5 * (edge.FirstParameter + edge.LastParameter))
            # the region on both sides of the line here is a crossing; on one side only, the line is its edge
            # (`isInside` counts a point on the boundary as inside, so the two sides are probed)
            try:
                side = d.cross(face.normalAt(*face.Surface.parameter(mid)))
            except Exception:  # noqa: BLE001 - no normal there: no verdict for this piece
                continue
            if side.Length < 1e-12:
                continue
            side.normalize()
            step = max(1e-4 * box.DiagonalLength, 100 * tolerance)
            if face.isInside(mid + side * step, tolerance, True) and face.isInside(mid - side * step, tolerance, True):
                return edge.Vertexes[0].Point, edge.Vertexes[-1].Point
    return None


def revolve_axis_gap(shape, base, direction):
    """PLAN-027 B2 (BUG-3826): the distance from `shape` to the line through `base` along `direction` (0 when it
    touches the line), or None when the kernel cannot measure it."""
    import Part  # noqa: PLC0415

    try:
        d = _foamcad().Vector(direction)
        if d.Length < 1e-12:
            return None
        d.normalize()
        reach = shape.BoundBox.DiagonalLength + (shape.BoundBox.Center - base).Length + 1.0
        return shape.distToShape(Part.LineSegment(base - d * reach, base + d * reach).toShape())[0]
    except Exception:  # noqa: BLE001 - no measure: the caller keeps its own default
        return None


def revolve_crossing_text(profile_name, base, direction, crossing):
    """BUG-2480: the plain refusal for a profile that crosses its revolve axis: which axis, and where."""
    def xyz(v):
        return "(%s)" % ", ".join("%g" % (round(c, 6) + 0.0) for c in (v.x, v.y, v.z))

    named = next((key for key, value in _AXIS_VECTORS.items()
                  if (direction - _foamcad().Vector(*value)).Length < 1e-9), None)
    which = f"the {named} axis" if named else f"the axis along {xyz(direction)}"
    return (f"the profile {profile_name} crosses its revolve axis ({which} through {xyz(base)} mm) from "
            f"{xyz(crossing[0])} to {xyz(crossing[1])} mm. A revolved profile must lie on one side of its "
            f"axis (it may touch it): move the axis (axis_base) or the profile")


def revolution_crossing(obj) -> str:
    """BUG-2480: the plain crossing text for a revolution (Part or PartDesign) whose profile crosses its axis, else
    "". Read after a failed rebuild, so an edit or a regenerate that moves the axis into the profile says so."""
    type_id = str(getattr(obj, "TypeId", ""))
    try:
        if type_id == "Part::Revolution":
            source = obj.Source
        elif type_id in ("PartDesign::Revolution", "PartDesign::Groove"):
            source = obj.Profile[0] if obj.Profile else None
        else:
            return ""
        if source is None:
            return ""
        crossing = revolve_crossing(source.Shape, obj.Base, obj.Axis)
    except Exception:  # noqa: BLE001 - the detail is a courtesy, never a new failure
        return ""
    return revolve_crossing_text(source.Name, obj.Base, obj.Axis, crossing) if crossing else ""


def revolve(ctx: HandlerContext) -> None:
    """CAD.REVOLVE (6.4). ``groove=True`` cuts instead of adding.

    End conditions, `body=` / `base=`, a sketch axis (V_Axis, H_Axis) or an
    edge axis ("Obj.EdgeN") build a PartDesign Revolution or Groove in a Body
    (ADR-IA-001); see `partdesign`.
    """
    from . import partdesign  # noqa: PLC0415

    doc = _doc(ctx)
    FoamApp = _foamcad()
    profile = _object(ctx, str(_require(ctx, "profile")))
    base = _optional_object(ctx, "base")
    raw_axis = ctx.command.params.get("axis") or "Z"
    free_axis = isinstance(raw_axis, (list, tuple)) or str(raw_axis).upper() in ("X", "Y", "Z")
    if ctx.command.params.get("axis_base") is not None and not free_axis:
        # BUG-2480: a sketch line or an edge already fixes where the axis is
        raise input_error(GeometryError(
            f"CAD.REVOLVE: axis_base goes with axis X, Y, Z or a direction [x, y, z]; the axis {raw_axis!r} "
            f"already says where it is"))
    if (base is not None or not free_axis or partdesign.wanted(ctx, profile=profile)
            or partdesign.stand_alone_drops(ctx, "revolution")):
        groove = bool(ctx.command.params.get("groove", False))
        partdesign.build(ctx, type_id="PartDesign::Groove" if groove else "PartDesign::Revolution",
                         label="Groove" if groove else "Revolution",
                         kind="groove" if groove else "revolution",
                         size_key="angle", profile=profile, base=base)
        return

    axis = revolve_direction(raw_axis)
    point = revolve_axis_base(ctx.command.params.get("axis_base"))
    crossing = revolve_crossing(profile.Shape, point or FoamApp.Vector(), axis)
    if crossing is not None:
        raise input_error(GeometryError("CAD.REVOLVE: " + revolve_crossing_text(
            profile.Name, point or FoamApp.Vector(), axis, crossing)))

    obj = doc.addObject("Part::Revolution", ctx.command.params.get("name", "Revolution"))
    obj.Source = _merged_source(ctx, profile)  # BUG-4035: overlapping loops revolve as their union
    obj.Angle = to_deg(ctx.command.params.get("angle", Quantity(360.0, "deg")))
    obj.Solid = True
    obj.Axis = axis
    if point is not None:
        obj.Base = point  # BUG-2480: the point the axis goes through; PARAM.BIND.PROPERTY binds Base.x|y|z

    _recompute(ctx, obj)
    # A profile with no closed loop (e.g. a sketch whose open axis line
    # suppressed its region) recomputes without error but revolves into
    # nothing. Committing that would report success over an empty feature.
    if not obj.Shape.Solids:
        raise GeometryError(
            f"CAD.REVOLVE: {profile.Name} did not produce a solid. The profile "
            f"must be a closed wire or region that does not cross the axis. For an open profile use "
            f"CAD.SURFACE.PROFILE (a surface, not a solid)."
        )
    _record(ctx, obj)
    _hide_consumed(ctx, profile)


# ------------------------------------------------------------------ booleans


def _count(shape, kind: str) -> int:
    """How many elements of `kind` ("Face", "Edge") `shape` has. BUG-5056: the core counts them; the length of
    `Faces` builds a Python object per face, 30-40 ms each time on the pavilion, eight times in one commit."""
    counter = getattr(shape, "countElement", None)
    return int(counter(kind)) if callable(counter) else len(getattr(shape, kind + "s"))


def _inverted(shape) -> bool:
    solids = shape.Solids
    if len(solids) == 1 and _count(shape, "Face") == _count(solids[0], "Face"):
        return _signed_volume(shape) < 0  # one solid and nothing else: the shape's Volume is the solid's (memoised)
    return any(solid.Volume < 0 for solid in solids)


#: Primitives that are a full revolution about their local Z axis when the
#: named sweep is 360 deg: turning one about that axis moves only its seam.
_SEAM_TURNABLE = {"Part::Cylinder": "Angle", "Part::Cone": "Angle",
                  "Part::Sphere": "Angle3", "Part::Torus": "Angle3"}

#: A seam closer than this (mm) to another operand counts as lying on it.
_SEAM_CLEARANCE = 0.01


def _seam_turnable(operand, result) -> bool:
    """Whether `operand` can be turned about its axis without changing anything else."""
    sweep = _SEAM_TURNABLE.get(getattr(operand, "TypeId", ""))
    if sweep is None:
        return False
    angle = getattr(operand, sweep)
    if abs(float(getattr(angle, "Value", angle)) - 360.0) > 1e-9:
        return False
    if getattr(operand, "MapMode", "Deactivated") != "Deactivated":
        return False  # attached: the attachment owns the placement
    if any(str(path).lstrip(".").startswith("Placement")
           for path, _ in getattr(operand, "ExpressionEngine", ())):
        return False
    # Another feature built on it would see its edges renumbered.
    return all(user is result for user in operand.InList)


def _turn_seams_clear(ctx: HandlerContext, result, operands) -> dict | None:
    """Turn a seamed primitive operand so its seam clears the others (BUG-056).

    Only an operand whose seam lies on another operand is turned, by the
    smallest multiple of 5 deg that clears it, and the result must recompute
    valid. Returns what was done, or None with every placement restored.
    """
    import FoamApp  # noqa: PLC0415

    for operand in operands:
        if not _seam_turnable(operand, result):
            continue
        shape = operand.Shape
        seams = [shape.Edges[i - 1] for i in sorted(_seam_indices(shape))]
        others = [o.Shape for o in operands if o is not operand]

        def seam_gap(edges):
            return min(e.distToShape(o)[0] for e in edges for o in others)

        if not seams or seam_gap(seams) >= _SEAM_CLEARANCE:
            continue
        original = operand.Placement
        centre = original.Base
        axis = original.Rotation.multVec(FoamApp.Vector(0, 0, 1))
        failures = 0
        for step in range(1, 36):
            for angle in (5.0 * step, -5.0 * step):
                moved = [e.copy() for e in seams]
                for edge in moved:
                    edge.rotate(centre, axis, angle)
                if seam_gap(moved) < _SEAM_CLEARANCE:
                    continue
                operand.Placement = original.multiply(
                    FoamApp.Placement(FoamApp.Vector(), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), angle)))
                try:
                    _recompute(ctx, result)
                    if getattr(result, "Refine", False) and getattr(result, "RefineSkipped", False):
                        # BUG-2531: Part kept the unrefined result: the refine is still unsound at this angle
                        raise GeometryError("refine still skipped")
                except GeometryError:
                    failures += 1
                    if failures == 3:
                        break
                    continue
                return {"object": operand.Name, "angle_deg": angle,
                        "seam_clearance_mm": round(seam_gap(moved), 6)}
            if failures == 3:
                break
        operand.Placement = original
    return None


#: BUG-2671: OCCT can return a *valid* fuse that is only one operand. FoamScan's office-chair leg (a swept,
#: tapered tube) fused with a caster stem (a revolved cylinder) whose seam lies on the leg's flat end face returned
#: the stem alone (7068.58 mm3), and their common was empty, at every fuzzy value up to 0.01 mm. Turning the stem
#: about its own axis (moving only its seam) gives the right fuse, 204269.94 mm3 = vA + vB - vAB. The slack below
#: is relative to the largest operand: refine and sliver removal move a result's volume by far less.
_LOSS_SLACK = 1.0e-4

_LOSS_OPERATION = {"Part::MultiFuse": "fuse", "Part::Cut": "cut", "Part::Common": "common"}


def _boolean_volume_problem(type_id: str, result_volume: float, solids, slack_mm3: float = 0.0) -> str | None:
    """Why a boolean whose operands' solids have the volumes `solids` (one list per operand, base first) cannot
    have `result_volume` mm3, else None.

    Bounds that hold even when an operand's own solids overlap: a fuse keeps at least its largest solid and at
    most the sum; a cut keeps at most the base's sum and at least its largest solid less the tools' sum; a common
    holds at most the smallest operand's sum. `slack_mm3` widens the bounds (a merge_gap moves faces).
    """
    if type_id not in _LOSS_OPERATION or len(solids) < 2 or not all(solids):
        return None
    base, tools = solids[0], [v for operand in solids[1:] for v in operand]
    every = [v for operand in solids for v in operand]
    slack = _LOSS_SLACK * max(abs(v) for v in every) + slack_mm3
    if type_id == "Part::MultiFuse":
        low, high = max(every), sum(every)
    elif type_id == "Part::Cut":
        low, high = max(base) - sum(tools), sum(base)
    else:
        low, high = 0.0, min(sum(operand) for operand in solids)
    operands = ", ".join(f"{sum(operand):.6g}" for operand in solids)
    if result_volume < low - slack:
        return (f"the {_LOSS_OPERATION[type_id]} result is {result_volume:.6g} mm3, less than the {low:.6g} mm3 it "
                f"must keep (operands {operands} mm3): an operand's volume was lost")
    if result_volume > high + slack:
        return (f"the {_LOSS_OPERATION[type_id]} result is {result_volume:.6g} mm3, more than the {high:.6g} mm3 it "
                f"can hold (operands {operands} mm3)")
    return None


def _parallel_axes(a, b) -> bool:
    return abs(abs(a.normalize().dot(b.normalize())) - 1.0) < 1e-9


def _on_axis(point, centre, axis) -> bool:
    offset = point - centre
    return (offset - axis * offset.dot(axis)).Length < 1e-7


def _revolution_axis(face):
    """(centre, unit axis) of a periodic face's surface of revolution, else None."""
    surface = face.Surface
    kind = type(surface).__name__
    if kind in ("Cylinder", "Cone", "Sphere", "Torus"):
        return surface.Center, surface.Axis.normalize()
    if kind == "SurfaceOfRevolution":
        return surface.Location, surface.Direction.normalize()
    return None


def _turn_symmetric(shape, centre, axis, seams) -> bool:
    """Whether turning `shape` about the axis leaves it unchanged: every face a coaxial surface of revolution or
    a plane square to the axis, every edge but the seams a coaxial circle."""
    for face in shape.Faces:
        kind = type(face.Surface).__name__
        if kind == "Plane":
            if not _parallel_axes(face.Surface.Axis, axis):
                return False
            continue
        own = _revolution_axis(face)
        if own is None or not _parallel_axes(own[1], axis) or not _on_axis(own[0], centre, axis):
            return False
    for edge in shape.Edges:
        if edge.Degenerated or any(edge.isSame(s) for s in seams):
            continue
        curve = edge.Curve
        if (type(curve).__name__ != "Circle" or not _parallel_axes(curve.Axis, axis)
                or not _on_axis(curve.Center, centre, axis) or not edge.isClosed()):
            return False
    return True


#: Turns tried, far side first: the chair stem's seam turned 5 deg fuses valid but reads back from STEP
#: "Unorientable"; at 30, 90 and 180 deg it round-trips valid.
_SEAM_TURNS = (180.0, 90.0, 270.0, 135.0, 225.0, 45.0, 315.0)


def _merge_at_nonmanifold_edges(shape):
    """BUG-4006: ``shape`` with the same-domain faces that meet at an edge of more than two faces merged across it.

    A tool tangent to a face of the base (FoamScan's caster stem against its chair leg's end) leaves the result
    valid in the session with its contact line shared by three faces; the STEP file of that solid reads back with
    "Intersecting wires". Merging the two pieces of the tool's face across that line leaves it on one face, and
    the file reads back valid. Only those edges are opened; ``shape`` itself when nothing is merged faithfully."""
    import Part  # noqa: PLC0415

    shared = [e for e in shape.Edges if len(shape.ancestorsOfType(e, Part.Face)) > 2]
    if not shared:
        return shape
    try:
        unify = Part.ShapeUpgrade.UnifySameDomain(shape.copy(), False, True, False)
        unify.allowInternalEdges(True)
        unify.keepShapes([e for e in shape.Edges if not any(e.isSame(s) for s in shared)])
        unify.build()
        merged = unify.shape()
    except Exception:  # noqa: BLE001 - keep the boolean's own result
        return shape
    if (merged.isNull() or not merged.isValid() or len(merged.Solids) != len(shape.Solids)
            or abs(merged.Volume - shape.Volume) > 1e-6 * max(abs(shape.Volume), 1.0)):
        return shape
    return merged


def _seam_turned_shapes(shapes):
    """Copies of `shapes` with each solid of revolution whose seam lies on another shape turned about its own axis
    by the first of `_SEAM_TURNS` that clears the others (the BUG-056 remedy, for any such solid; each solid of a
    compound operand, such as a pattern, on its own). Returns ``(shapes, turns)``, turns a list of
    ``(index, angle_deg)``; None when no solid qualifies."""
    import Part  # noqa: PLC0415

    def on_face(edges, faces):
        """A seam runs along a face (two neighbouring samples on it), not merely crossing it at a point."""
        for edge in edges:
            near = [Part.Vertex(p).distToShape(faces)[0] < _SEAM_CLEARANCE for p in edge.discretize(11)]
            if any(a and b for a, b in zip(near, near[1:])):
                return True
        return False

    def turned(solid, faces):
        """`solid` turned clear of `faces` and the angle, or None."""
        seams = [solid.Edges[i - 1] for i in sorted(_seam_indices(solid))]
        if not seams or not on_face(seams, faces):
            return None
        owners = [f for f in solid.Faces if any(e.isSame(s) for s in seams for e in f.Edges)]
        axis = _revolution_axis(owners[0]) if owners else None
        if axis is None or not _turn_symmetric(solid, axis[0], axis[1], seams):
            return None
        for angle in _SEAM_TURNS:
            moved = [e.copy() for e in seams]
            for edge in moved:
                edge.rotate(axis[0], axis[1], angle)
            if not on_face(moved, faces):
                copy = solid.copy()
                copy.rotate(axis[0], axis[1], angle)
                return copy, angle
        return None

    out, turns = [s.copy() for s in shapes], []
    for index, shape in enumerate(shapes):
        others = [s for k, s in enumerate(out) if k != index]
        if not others:
            continue
        # The other operands' faces, not their solids: a seam partly inside a solid is at distance 0 from it.
        faces = Part.Compound([f for o in others for f in o.Faces])
        solids = shape.Solids
        parts = solids if len(solids) > 1 and len(shape.Faces) == sum(len(s.Faces) for s in solids) else [shape]
        done = [turned(part, faces) for part in parts]
        if not any(done):
            continue
        kept = [d[0] if d else part for part, d in zip(parts, done)]
        out[index] = kept[0] if len(kept) == 1 else Part.Compound(kept)
        turns.extend((index, d[1]) for d in done if d)
    return (out, turns) if turns else None


def _report_repair(ctx: HandlerContext, obj, strategy: str, detail: dict) -> None:
    """Evidence of which retry made a boolean valid (BUG-056)."""
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415

    worker = _attested(ctx, obj)  # the worker's isValid and Volume of this very shape: not re-measured here
    valid, volume = ((bool(worker.payload["valid"]), float(worker.payload["volume"])) if worker is not None
                     else (_checked_valid(obj.Shape), _signed_volume(obj.Shape)))  # BUG-2185: measured once
    ctx.artifacts.append(OperationArtifact(kind="boolean_repair", payload={
        "object": obj.Name, "strategy": strategy, "valid": valid,
        "volume_mm3": round(volume, 6), **detail}))


#: A B-spline face whose parameter range runs past its (non-periodic)
#: surface's bounds by more than this fraction of the span lies on the
#: surface's extrapolation. Boolean faces stay within 2e-12 on the Porsche,
#: quadcopter and airliner models; the BUG-219 refine merges overran by 0.03-0.3.
_SURFACE_OVERRUN = 1.0e-6


def _overruns(face) -> bool:
    surface = face.Surface
    if type(surface).__name__ != "BSplineSurface":
        return False
    u0, u1, v0, v1 = face.ParameterRange
    bu0, bu1, bv0, bv1 = surface.bounds()
    over_u = 0.0 if surface.isUPeriodic() else max(bu0 - u0, u1 - bu1) / (bu1 - bu0)
    over_v = 0.0 if surface.isVPeriodic() else max(bv0 - v0, v1 - bv1) / (bv1 - bv0)
    return max(over_u, over_v) > _SURFACE_OVERRUN


def _overrun_faces(shape) -> list[int]:
    """1-based indices of B-spline faces that run past their surface's bounds (each face measured once, BUG-2185)."""
    from .fuzzy_boolean import face_fact  # noqa: PLC0415

    return [i for i, face in enumerate(shape.Faces, 1) if face_fact(face, "overrun", _overruns)]


def drop_refine(obj) -> None:
    """Refine off for *obj* because refining this result is unsound (BUG-092/219/2164). RefineIntent keeps the Refine
    the feature was given, so a rebuild where refining is sound again refines like a fresh boolean (BUG-2478). Hidden
    and Output: setting it neither shows nor touches the feature."""
    obj.Refine = False
    if "RefineIntent" not in obj.PropertiesList:
        obj.addProperty("App::PropertyBool", "RefineIntent", "Boolean",
                        "Refine was asked for and is off only because refining this result was unsound", 12)
    obj.RefineIntent = True


def restore_refine(obj) -> None:
    """Refine back on for *obj*: refine was not the cause after all, or a rebuild tries it again (BUG-2478)."""
    obj.Refine = True
    if "RefineIntent" in obj.PropertiesList:
        obj.RefineIntent = False


def _refine_left_surface(ctx: HandlerContext, obj) -> dict | None:
    """Drop Refine from *obj* when refining put a face off its surface (BUG-219).

    Part's face uniter rebuilds merged B-spline faces itself. Two faces that
    meet across the seam of a closed, non-periodic surface become one face
    whose parameter range runs past the surface's last knot, i.e. on its
    extrapolation: a valid solid with the wrong volume (32 % on the Porsche
    body). The check is a parameter-range comparison per face, so it costs
    nothing unless it fires. Returns the evidence when Refine was dropped.
    """
    pre = _attested(ctx, obj)
    faces = pre.payload["overrun_faces"] if pre is not None else _overrun_faces(obj.Shape)
    if not faces:
        return None
    refined_volume = float(obj.Shape.Volume)
    drop_refine(obj)
    _recompute(ctx, obj)
    if len(_overrun_faces(obj.Shape)) >= len(faces):
        # The operands brought those faces; refine did not make them.
        restore_refine(obj)
        _recompute(ctx, obj)
        return None
    return {"faces_off_surface": [f"Face{i}" for i in faces],
            "refined_volume_mm3_approx": round(refined_volume, 6)}


def _max_tolerance(shape) -> float:
    from .tolerance_health import max_tolerance  # noqa: PLC0415 - one tolerance measure for every rule (BUG-2474)

    return max_tolerance(shape)


def refine_inflated(refined: float, operand_max: float, diagonal: float) -> bool:
    """Whether a refined result's largest tolerance is inflated (BUG-2164; the pavilion cut went from 3.6 mm to
    4.07e7 mm); the worker applies the same test. It is the commit rule's bound (`tolerance_health.bound`,
    BUG-2474), so the refine guard and the rule cannot disagree about what is inflated."""
    from .tolerance_health import DIAGONAL, GROWTH  # noqa: PLC0415

    return refined > max(GROWTH * operand_max, DIAGONAL * diagonal)


def _refine_inflated_tolerance(ctx: HandlerContext, obj, operands) -> dict | None:
    """Drop Refine from *obj* when refining inflated its tolerances (BUG-2164).

    Part's face uniter can leave edges whose tolerance spans kilometres on a
    swept body: the solid still passes isValid(), but STEP write/read rebuilds
    those edges wrongly (a face read back at twice its area). Returns the
    evidence when Refine was dropped.
    """
    refined = _max_tolerance(obj.Shape)
    if not refine_inflated(refined, max(_max_tolerance(o.Shape) for o in operands),
                           obj.Shape.BoundBox.DiagonalLength):
        return None
    drop_refine(obj)
    _recompute(ctx, obj)
    unrefined = _max_tolerance(obj.Shape)
    if unrefined >= refined:
        # The tolerance was there without refine; refine did not make it.
        restore_refine(obj)
        _recompute(ctx, obj)
        return None
    return {"refined_max_tolerance_mm": refined, "max_tolerance_mm": unrefined}


def _refine_inflated_early(obj, operands) -> float | None:
    """BUG-2164 tested on the refined result before it is validated (BUG-2185). Recomputes *obj* alone; when refining
    inflated its tolerances, clears Refine and returns the refined largest tolerance, else returns None and changes
    nothing (the caller's recompute then finds *obj* done and validates it as before)."""
    obj.recompute()
    shape = obj.Shape
    if "Invalid" in (getattr(obj, "State", None) or ()) or shape.isNull() or not shape.Solids:
        return None
    if _overrun_faces(shape):
        return None  # BUG-219's off-surface check reads this refined result first, as before
    refined = _max_tolerance(shape)
    if not refine_inflated(refined, max(_max_tolerance(o.Shape) for o in operands), shape.BoundBox.DiagonalLength):
        return None
    drop_refine(obj)
    return refined


def _tighten_refined(obj, operands) -> None:
    """BUG-2488: the refine rule every path shares (`tolerance_health.tight_refined`) on a refined Part boolean
    computed here, against its operands' largest tolerance (the unrefined shape is not at hand): a refine that raised
    the tolerances more than REFINE_GROWTH times gets them from its geometry, installed with the result when valid.
    When edges do not meet (a wide vertex), the shape is left as it is and the size rule above (BUG-2164) stays the
    judge."""
    from .tolerance_health import tight_refined  # noqa: PLC0415

    shape = obj.Shape
    fixed = tight_refined(shape, reference=max(_max_tolerance(o.Shape) for o in operands))
    if fixed is not None and fixed is not shape:
        _install_tightened(obj, fixed, operands[0].Shape.Placement)


def _tighten_blend(obj, base) -> None:
    """BUG-2474: an in-process Fillet by the worker's rule (offload_compute): a blend that left more than
    REFINE_GROWTH times its base's tolerance gets its tolerances from its geometry (`tolerance_health.tightened`;
    the pavilion r2 fillet: 13.15 mm -> 1.096 mm), installed when valid."""
    from .tolerance_health import FLOOR, REFINE_GROWTH, tightened  # noqa: PLC0415

    carried = _max_tolerance(obj.Shape)
    # BUG-5210: a small tolerance is the kernel's own measure of its blend; recomputed, it came out 5 % short of the
    # curve it covers and the sound round failed the self-intersection check ("InvalidCurveOnSurface")
    if carried <= max(REFINE_GROWTH * max(_max_tolerance(base.Shape), FLOOR), 1e-3):
        return
    fixed = tightened(obj.Shape)
    if fixed is not None and _max_tolerance(fixed) < carried:
        _install_tightened(obj, fixed, base.Shape.Placement)


def _install_tightened(obj, fixed, frame) -> None:
    """Install ``fixed`` on ``obj`` when it is valid in the frame of the body it was computed from (BUG-2497),
    marked valid so the commit's own check (`_checked_valid`) does not validate it a second time."""
    from ..direct import stack  # noqa: PLC0415 - the memo lives with the direct edits that fill it

    if not valid_in_own_frame(fixed, frame=frame):
        return
    stack.mark_valid(fixed)
    obj.Shape = fixed
    obj.purgeTouched()


def _refine_kept_unrefined(ctx: HandlerContext, obj, refined: float) -> dict | None:
    """`_refine_inflated_tolerance`'s evidence for a refine `_refine_inflated_early` dropped. If the unrefined result
    has a tolerance as large, refine did not make it: the refined result is restored and validated (and, if refining
    breaks it, dropped as the BUG-092 ladder does)."""
    unrefined = _max_tolerance(obj.Shape)
    if unrefined < refined:
        return {"refined_max_tolerance_mm": refined, "max_tolerance_mm": unrefined}
    restore_refine(obj)
    try:
        _recompute(ctx, obj)
    except GeometryError:
        drop_refine(obj)
        _recompute(ctx, obj)
        ctx.warnings.append(
            f"{ctx.command.command_id}: refining {obj.Name} produced an invalid "
            f"shape; kept the unrefined result (coplanar faces stay split)."
        )
        _report_repair(ctx, obj, "unrefined", {})
    return None


def refine_off_surface(obj) -> list[int]:
    """BUG-252: the BUG-219 check, read-only, for a feature already in the document.

    1-based faces of a ``Refine=True`` feature that run past their B-spline surface's bounds when
    its inputs' faces do not (so refining made them): a model saved before the commit-time guard,
    or recomputed outside a boolean command. Empty when the feature is fine or has no Refine.
    """
    shape = getattr(obj, "Shape", None)
    if not getattr(obj, "Refine", False) or shape is None or shape.isNull():
        return []
    faces = _overrun_faces(shape)
    if not faces:
        return []
    brought = sum(len(_overrun_faces(o.Shape)) for o in getattr(obj, "OutList", ())
                  if getattr(o, "Shape", None) is not None and not o.Shape.isNull())
    return faces if len(faces) > brought else []


def recheck_refined(ctx: HandlerContext, objects) -> None:
    """BUG-2478 (and BUG-252): the refine rules a boolean command applies to the result it creates, applied again
    to the refined Part booleans an edit rebuilt (PARAM.REGENERATE, CAD.FEATURE.SET).

    Part's execute refines whenever Refine is on and checks only the unrefined result. The command decided Refine on
    the operands it was given: a propeller fused at blade twist 25 deg kept Refine, and the same fuse rebuilt at 40
    deg was refined into an invalid solid 134 mm3 short, where a fresh fuse at 40 deg drops the refine (BUG-092). So
    after a rebuild each refined boolean gets the same three rules as at creation, in the same order: a refined
    result that is invalid while the unrefined one is valid (BUG-092), faces refined off their surface (BUG-219),
    tolerances refining inflated (BUG-2164). Each turns Refine off with a warning and keeps the intent
    (`drop_refine`); a boolean a rule turned it off for earlier is refined again first, so every rebuild gives what a
    fresh boolean on the same operands gives, refined or not (25 -> 40 -> 45 deg: refined, unrefined, refined). A
    result invalid either way is left as it is for the caller to refuse. With the Part core patch (BUG-2478, build 3)
    the BUG-092 case is decided in Part's execute, which keeps Refine on and sets RefineSkipped; it is only reported
    here.

    BUG-2486: a PartDesign feature (PartDesign core patch, build 3) refines in FeatureRefine, which keeps the unrefined
    shape and sets RefineSkipped when refining is unsound, with Refine left on; that is reported here the same way.
    """
    if getattr(ctx, "deferred", None) is not None:
        return
    # The document is looked up only for a boolean that is rebuilt here: an edit of a plain feature needs none.
    for obj in objects:
        if str(getattr(obj, "TypeId", "")).startswith("PartDesign::"):
            if getattr(obj, "RefineSkipped", False) is True:
                ref = EntityRef("object", obj.Name)
                if ref not in ctx.modified:
                    ctx.modified.append(ref)
                ctx.warnings.append(f"{ctx.command.command_id}: after the edit, refining {obj.Name} produced an "
                                    f"invalid shape; the unrefined result is kept and Refine stays on, so a later "
                                    f"rebuild refines it again when refining is sound (BUG-2486).")
                _report_repair(ctx, obj, "unrefined", {})
            continue
        if str(getattr(obj, "TypeId", "")) not in _SELF_CHECKED_BOOLEANS:
            continue
        retried = not getattr(obj, "Refine", False) and bool(getattr(obj, "RefineIntent", False))
        if not (getattr(obj, "Refine", False) or retried):
            continue
        if retried:
            restore_refine(obj)
            _doc(ctx).recompute()
        shape = obj.Shape
        if shape.isNull() or "Invalid" in (getattr(obj, "State", None) or ()):
            if retried:  # refined, the boolean fails outright: back to the unrefined result it had
                drop_refine(obj)
                _doc(ctx).recompute()
            continue  # the boolean itself failed: not a refine question
        ref = EntityRef("object", obj.Name)
        if retried and ref not in ctx.modified:
            ctx.modified.append(ref)
        rule = None
        if getattr(obj, "RefineSkipped", False):
            rule = ("unrefined", {}, "produced an invalid shape")
        elif not _checked_valid(shape):
            drop_refine(obj)
            _doc(ctx).recompute()
            if "Invalid" in (obj.State or ()) or obj.Shape.isNull() or not _checked_valid(obj.Shape):
                restore_refine(obj)  # invalid unrefined too: refine is not the cause
                _doc(ctx).recompute()
                continue
            rule = ("unrefined", {}, "produced an invalid shape")
        if rule is None:
            off_surface = _refine_left_surface(ctx, obj) if refine_off_surface(obj) else None
            if off_surface is not None:
                rule = ("unrefined_off_surface", off_surface,
                        f"merged freeform faces across a surface seam into "
                        f"{len(off_surface['faces_off_surface'])} face(s) off their surface, which changes the volume")
        if rule is None and obj.Shape.Solids:
            shapes = getattr(obj, "Shapes", None) or [getattr(obj, "Base", None), getattr(obj, "Tool", None)]
            operands = [o for o in shapes if o is not None and not o.Shape.isNull()]
            inflated = _refine_inflated_tolerance(ctx, obj, operands) if operands else None
            if inflated is not None:
                rule = ("unrefined_tolerance", inflated,
                        f"raised its largest edge tolerance to {inflated['refined_max_tolerance_mm']:.3g} mm, "
                        f"which breaks STEP export")
        if rule is None:
            continue
        if ref not in ctx.modified:
            ctx.modified.append(ref)
        # BUG-2512: say which of the two outcomes happened (a rule turned Refine off, or Part kept it on and skipped it)
        state = ("Refine was turned off for it" if not getattr(obj, "Refine", False)
                 else "Refine stays on")
        ctx.warnings.append(f"{ctx.command.command_id}: after the edit, refining {obj.Name} {rule[2]}; the unrefined "
                            f"result is kept, as a new boolean would, and {state}; a later rebuild refines it again "
                            f"when refining is sound (BUG-092/219/2164, BUG-2478).")
        _report_repair(ctx, obj, rule[0], rule[1])


#: A boolean result solid thinner than this fraction of the model's diagonal
#: (capped at the model tolerance) is a sliver, not a part (BUG-058).
_SLIVER_RELATIVE = 1.0e-3


def sliver_split(solids: list[tuple[float, float]], diagonal_mm: float,
                 tolerance_mm: float | None = None) -> tuple[list[int], float | None, float]:
    """Which result solids are sub-tolerance slivers (BUG-058). Pure.

    `solids` are ``(volume_mm3, area_mm2)``. A solid's mean thickness is
    2V/A (a plate of thickness t has V = A t / 2); it is a sliver when that is
    under ``min(tolerance, 1e-3 x model diagonal)``. Returns ``(sliver indices,
    cut-off volume or None, thickness threshold)``: the cut-off is a volume
    every kept solid exceeds and every sliver does not, so a volume filter
    removes exactly the slivers and stays parametric. None when nothing is a
    sliver, everything is, or the two groups overlap in volume.
    """
    if tolerance_mm is None:
        from ..prep.policy import DEFAULT_TOLERANCE_MM  # noqa: PLC0415
        tolerance_mm = DEFAULT_TOLERANCE_MM
    thickness = min(tolerance_mm, _SLIVER_RELATIVE * diagonal_mm)
    slivers = [i for i, (v, a) in enumerate(solids) if a <= 0.0 or 2.0 * abs(v) / a < thickness]
    kept = [abs(v) for i, (v, _a) in enumerate(solids) if i not in slivers]
    if not slivers or not kept:
        return slivers, None, thickness
    largest_sliver = max(abs(solids[i][0]) for i in slivers)
    smallest_kept = min(kept)
    if largest_sliver >= smallest_kept:
        return slivers, None, thickness
    return slivers, math.sqrt(max(largest_sliver, 1e-300) * smallest_kept), thickness


_FUZZY_OPERATION = {"Part::MultiFuse": "Fuse", "Part::Cut": "Cut", "Part::Common": "Common"}


def _fuzzy_boolean(doc, type_id: str, name: str, base, tools, gap_mm: float, refine: bool):
    """A boolean feature run with OCCT fuzzy value ``gap_mm`` (ISSUE-40)."""
    from .fuzzy_boolean import FuzzyBooleanFeature  # noqa: PLC0415

    obj = doc.addObject("Part::FeaturePython", name)
    FuzzyBooleanFeature.setup(obj, _FUZZY_OPERATION[type_id], base, tools, gap_mm, refine)
    if getattr(obj, "ViewObject", None) is not None:
        obj.ViewObject.Proxy = 0
    return obj


def _report_attached_slivers(ctx: HandlerContext, obj, gap_mm: float) -> None:
    """Report faces of a boolean result narrower than the sliver thickness (ISSUE-40).

    Without a merge gap, such a face marks a sliver still attached to the
    solid: warn and name the option. With one, record what is left.
    """
    shape = obj.Shape
    pre = _attested(ctx, obj)
    _slivers, _cutoff, thickness = sliver_split(
        [], pre.payload["diagonal"] if pre is not None else float(shape.BoundBox.DiagonalLength))
    from .fuzzy_boolean import seed_face_widths, thin_faces  # noqa: PLC0415

    if pre is not None:  # BUG-2185: what the worker measured on this exact shape, for the next Boolean on it
        from ..direct import stack  # noqa: PLC0415
        from . import shape_memo  # noqa: PLC0415

        if pre.payload.get("face_widths"):
            seed_face_widths(shape, pre.payload["face_widths"])  # it measures the faces it makes only
        if pre.payload.get("valid") is True:
            stack.mark_valid(shape)  # its local check trusts the faces it keeps
        solids = shape.Solids
        if len(solids) == 1 and _count(shape, "Face") == _count(solids[0], "Face"):  # the shape's Volume is the solid's
            shape_memo.remember_volume(shape, pre.payload["solids"][0][0])
    thin = list(pre.payload["thin_faces"]) if pre is not None else thin_faces(shape, thickness)
    if gap_mm <= 0.0 and not thin:
        return
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415

    ctx.artifacts.append(OperationArtifact(kind="boolean_cleanup", payload={
        "object": obj.Name, "attached_sliver_faces": thin, "merge_gap_mm": gap_mm,
        "thickness_threshold_mm": thickness,
        "faces": pre.payload["faces"] if pre is not None else len(shape.Faces),
        "volume_mm3": round(pre.payload["volume"] if pre is not None else float(shape.Volume), 9),
        "removed": bool(gap_mm > 0.0 and not thin)}))
    if thin and gap_mm <= 0.0:
        ctx.warnings.append(
            f"{ctx.command.command_id}: {obj.Name} has {len(thin)} face(s) narrower than "
            f"{thickness:g} mm ({', '.join(thin[:5])}): a sliver attached to the solid. "
            f"Re-run with a merge gap (merge_gap, e.g. {thickness:g} mm) to close it."
        )
    elif thin:
        ctx.warnings.append(
            f"{ctx.command.command_id}: {obj.Name} still has {len(thin)} face(s) narrower than "
            f"{thickness:g} mm ({', '.join(thin[:5])}) with a {gap_mm:g} mm merge gap; "
            f"a larger gap may close them."
        )


def _drop_slivers(ctx: HandlerContext, obj, type_id: str, operands, gap_mm: float = 0.0) -> tuple:
    """Remove sub-tolerance solids from a boolean result, parametrically (BUG-058).

    The boolean is kept as ``<name>_Raw`` and a stock Part CompoundFilter
    (window-volume, absolute cut-off) takes the requested name, so later
    commands that name the result get it without the slivers, and a recompute
    after an operand edit filters again. Evidence: a ``boolean_cleanup``
    artifact. A sliver attached to the main solid is not a separate solid and
    is not removed here; the ``merge_gap`` option prevents it (ISSUE-40, see
    `_report_attached_slivers`). Returns ``(result, raw boolean or None)``.
    """
    shape = obj.Shape
    pre = _attested(ctx, obj)
    if pre is None and len(shape.Solids) < 2:
        return obj, None  # BUG-2185: no second solid, no sliver; measuring the one cost 5-7 s on the pavilion Cut
    solids = ([tuple(item) for item in pre.payload["solids"]] if pre is not None
              else [(float(s.Volume), float(s.Area)) for s in shape.Solids])
    if len(solids) < 2:
        return obj, None
    slivers, cutoff, thickness = sliver_split(solids, float(shape.BoundBox.DiagonalLength))
    if not slivers:
        return obj, None
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415

    evidence = {
        "object": obj.Name, "solids": len(solids), "slivers": len(slivers),
        "sliver_volumes_mm3": [round(abs(solids[i][0]), 12) for i in slivers],
        "thickness_threshold_mm": thickness,
        "removed": False,
    }
    children = shape.childShapes() if shape.ShapeType == "Compound" else []
    if cutoff is None or len(children) != len(solids) or any(c.ShapeType != "Solid" for c in children):
        ctx.artifacts.append(OperationArtifact(kind="boolean_cleanup", payload=evidence))
        ctx.warnings.append(
            f"{ctx.command.command_id}: {obj.Name} has {len(slivers)} sub-tolerance solid(s) "
            f"(thinner than {thickness:g} mm) that could not be separated by volume; kept."
        )
        return obj, None

    doc = _doc(ctx)
    name, refine = obj.Name, bool(getattr(obj, "Refine", False))
    doc.removeObject(name)
    if gap_mm > 0.0:
        raw = _fuzzy_boolean(doc, type_id, name + "_Raw", operands[0], operands[1:], gap_mm, refine)
    else:
        raw = doc.addObject(type_id, name + "_Raw")
        if type_id == "Part::MultiFuse":
            raw.Shapes = list(operands)
        else:
            raw.Base, raw.Tool = operands[0], operands[1]
    raw.Refine = refine
    from CompoundTools import CompoundFilter  # noqa: PLC0415 - stock Part module

    clean = doc.addObject("Part::FeaturePython", name)
    CompoundFilter._CompoundFilter(clean)
    if getattr(clean, "ViewObject", None) is not None:
        CompoundFilter._ViewProviderCompoundFilter(clean.ViewObject)
    clean.Label = name
    clean.Base = raw
    clean.FilterType = "window-volume"
    clean.OverrideMaxVal = cutoff
    clean.WindowFrom = 100.0
    clean.WindowTo = 1.0e300
    _recompute(ctx, clean)
    try:
        raw.Visibility = False
    except Exception:  # noqa: BLE001
        pass
    kept = clean.Shape
    evidence.update(object=clean.Name, raw=raw.Name, removed=True, cutoff_volume_mm3=cutoff,
                    volume_before_mm3=round(float(shape.Volume), 9),
                    volume_after_mm3=round(float(kept.Volume), 9),
                    solids_after=len(kept.Solids))
    ctx.artifacts.append(OperationArtifact(kind="boolean_cleanup", payload=evidence))
    ctx.warnings.append(
        f"{ctx.command.command_id}: removed {len(slivers)} sub-tolerance sliver solid(s) "
        f"({sum(evidence['sliver_volumes_mm3']):.3g} mm3, thinner than {thickness:g} mm) "
        f"from {clean.Name}; the unfiltered boolean is {raw.Name}."
    )
    return clean, raw


#: ShapeFix tolerances for an invalid boolean result (BUG-220): precision,
#: minimum and maximum tolerance in mm. The Porsche BODY_Skin common fixes at
#: these with a volume closure of 3.75e-7 against its operands.
_SHAPEFIX_TOLERANCES = (1.0e-7, 1.0e-7, 1.0e-3)


def _shapefix_fallback(ctx: HandlerContext, obj, type_id: str, operands, gap_mm: float,
                       tried: list) -> tuple | None:
    """Commit a ShapeFix-repaired copy of an invalid boolean result (BUG-220).

    Only when *obj* failed and the raw OCCT result of the same operation is
    invalid; a valid raw result means the failure is something else, and it
    is never touched. If ShapeFix makes it a valid solid, the boolean is
    replaced by a non-parametric ``Part::Feature`` of that name holding the
    fixed shape, and ``<name>_Raw`` (hidden) holds the raw result. Returns
    ``(result, raw)``, or None to refuse as before.
    """
    if "Invalid" not in (getattr(obj, "State", None) or ()):
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull() or valid_in_own_frame(shape):
            return None
    from .fuzzy_boolean import compute  # noqa: PLC0415

    try:
        raw_shape = compute(operands[0].Shape, [o.Shape for o in operands[1:]],
                            _FUZZY_OPERATION[type_id], gap_mm, False)
    except Exception:  # noqa: BLE001 - the boolean itself failed; nothing to fix
        return None
    if raw_shape.isNull() or not raw_shape.Solids or valid_in_own_frame(raw_shape):  # BUG-2497: its frame
        return None
    tried.append("ShapeFix on the invalid result")
    fixed = raw_shape.copy()
    try:
        fixed.fix(*_SHAPEFIX_TOLERANCES)
    except Exception:  # noqa: BLE001 - ShapeFix gave up; refuse as before
        return None
    if fixed.isNull() or not fixed.Solids or not valid_in_own_frame(fixed) or _inverted(fixed):
        return None
    try:
        problem = raw_shape.check(True) or ""
    except Exception as exc:  # noqa: BLE001 - check() raises with the BRepCheck findings
        problem = str(exc)
    problem = "; ".join(line.strip() for line in str(problem).splitlines()
                        if line.strip() and line.strip() != "No error")
    doc = _doc(ctx)
    name, label = obj.Name, obj.Label
    doc.removeObject(name)
    raw = doc.addObject("Part::Feature", name + "_Raw")
    raw.Label = raw.Name
    raw.Shape = raw_shape
    result = doc.addObject("Part::Feature", name)
    result.Label = label
    result.Shape = fixed
    _recompute(ctx, result)
    try:
        raw.Visibility = False
    except Exception:  # noqa: BLE001
        pass
    _report_repair(ctx, result, "shapefix", {
        "raw": raw.Name, "parametric": False, "raw_check": problem,
        "tolerances_mm": list(_SHAPEFIX_TOLERANCES),
        "raw_volume_mm3": round(float(raw_shape.Volume), 6),
        "raw_solids": len(raw_shape.Solids), "solids": len(fixed.Solids)})
    ctx.warnings.append(
        f"{ctx.command.command_id}: the boolean result was invalid "
        f"({problem or 'BRepCheck failed'}); ShapeFix repaired it into a valid solid. "
        f"{result.Name} is a NON-parametric copy that will not update when its operands "
        f"change; the raw invalid result is kept hidden as {raw.Name}."
    )
    return result, raw


def _solid_volumes(shape) -> list:
    solids = shape.Solids
    if len(solids) == 1 and _count(shape, "Face") == _count(solids[0], "Face"):
        return [_signed_volume(shape)]  # memoised, measured already by the inside-out check
    return [float(s.Volume) for s in solids]


def _result_volume(ctx: HandlerContext, obj) -> float:
    worker = _attested(ctx, obj)
    return float(worker.payload["volume"]) if worker is not None else _signed_volume(obj.Shape)


def _volume_lost(ctx: HandlerContext, obj, type_id: str, operands, gap_mm: float) -> str | None:
    """BUG-2671: why the boolean result `obj` cannot be that boolean of `operands` by volume, else None."""
    volume = _result_volume(ctx, obj)
    slack = gap_mm * sum(float(o.Shape.Area) for o in operands) if gap_mm > 0.0 else 0.0
    problem = _boolean_volume_problem(type_id, volume, [_solid_volumes(o.Shape) for o in operands], slack)
    if problem is None:
        return None
    # BUG-3539: `Shape.Volume` integrates B-spline faces at fixed points (BUG-2270): the Mavic blade loft read
    # 3619 mm3 per blade where it holds about 3801, while the fuse result's trimmed faces read closer, so a sound
    # hub + blade fuse looked larger than its operands. Before refusing, measure again adaptively (`volume.volume`,
    # the plain read on analytic faces, so only freeform picks pay for it).
    from .volume import volume as precise  # noqa: PLC0415

    try:
        return _boolean_volume_problem(type_id, sum(precise(s) for s in obj.Shape.Solids),
                                       [[precise(s) for s in o.Shape.Solids] for o in operands], slack)
    except Exception:  # noqa: BLE001 - a shape the adaptive integration cannot read keeps the plain verdict
        return problem


def _seam_turned_shape(obj, type_id: str, operands, gap_mm: float) -> tuple:
    """The boolean of `operands` recomputed with each solid of revolution whose seam lies on another operand
    turned about its own axis (BUG-2671, the BUG-056 remedy on shape copies): ``(shape, turns, why)``, shape None
    (and `why` the reason) when no turn applies or the result is not a valid solid within the volume bounds."""
    from .fuzzy_boolean import compute  # noqa: PLC0415

    turns = []
    turned = _seam_turned_shapes([o.Shape for o in operands])
    shape, why = None, "no operand is a solid of revolution with its seam on another operand"
    if turned is not None:
        shapes, turns = turned
        for refine in dict.fromkeys((bool(getattr(obj, "Refine", False)), False)):
            try:
                candidate = _merge_at_nonmanifold_edges(
                    compute(shapes[0], shapes[1:], _FUZZY_OPERATION[type_id], gap_mm, refine))
            except Exception as exc:  # noqa: BLE001 - the turned boolean failed too
                why = f"the seam-turned boolean failed ({exc})"
                continue
            if candidate.isNull() or not candidate.Solids or not valid_in_own_frame(candidate) or _inverted(candidate):
                why = "the seam-turned boolean is not a valid solid"
                continue
            slack = gap_mm * sum(float(s.Area) for s in shapes) if gap_mm > 0.0 else 0.0
            why = _boolean_volume_problem(type_id, float(candidate.Volume),
                                          [_solid_volumes(o.Shape) for o in operands], slack)
            if why is None:
                shape = candidate
                break
    return shape, turns, why


def _seam_turned_result(ctx: HandlerContext, obj, type_id: str, operands, gap_mm: float, lost: str):
    """`_seam_turned_shape` committed in place of `obj` (`_commit_seam_turned`); refuses with `lost` when there
    is none."""
    shape, turns, why = _seam_turned_shape(obj, type_id, operands, gap_mm)
    command = ctx.command.command_id
    if shape is None:
        raise GeometryError(
            f"{command}: {lost}; refused rather than committed. Turning a seam off the other operand did not "
            f"help ({why}). Move one operand so the two cross by a clear margin instead of touching at a face, "
            f"edge or seam, and retry."
        )
    return _commit_seam_turned(ctx, obj, operands, shape, turns, lost)


def _seam_try(ctx: HandlerContext, obj, type_id: str, operands, gap_mm: float, why: str):
    """H-1: `_seam_turned_shape` committed in place of `obj` with `why`, else None (nothing changed)."""
    shape, turns, _ = _seam_turned_shape(obj, type_id, operands, gap_mm)
    return None if shape is None else _commit_seam_turned(ctx, obj, operands, shape, turns, why)


def _commit_seam_turned(ctx: HandlerContext, obj, operands, shape, turns, lost: str):
    """`shape` as a non-parametric ``Part::Feature`` in place of `obj`, with a warning and repair evidence."""
    command = ctx.command.command_id
    doc = _doc(ctx)
    name, label = obj.Name, obj.Label
    doc.removeObject(name)
    result = doc.addObject("Part::Feature", name)
    result.Label = label
    result.Shape = shape
    _recompute(ctx, result)
    moved = [{"object": operands[i].Name, "angle_deg": angle} for i, angle in turns]
    _report_repair(ctx, result, "seam_turned_copy", {"parametric": False, "lost": lost, "turned": moved})
    ctx.warnings.append(
        f"{command}: {lost}. Recomputed with the seam of "
        f"{', '.join(dict.fromkeys(m['object'] for m in moved))} turned about its own axis (its geometry is unchanged); "
        f"{result.Name} is a NON-parametric copy that will not update when its operands change."
    )
    return result


def _body_operand(ctx: HandlerContext, obj):
    """BUG-2272: a PartDesign feature inside a Body is not a legal boolean operand (its link leaves the
    boolean's scope and the Body stays visible as a duplicate). The Tip feature is the Body's shape, so the
    Body stands in for it; an inner feature is refused with that remedy."""
    if not getattr(obj, "TypeId", "").startswith("PartDesign::"):
        return obj
    body = obj.getParentGeoFeatureGroup() if hasattr(obj, "getParentGeoFeatureGroup") else None
    if body is None or getattr(body, "TypeId", "") != "PartDesign::Body":
        return obj
    if getattr(body, "Tip", None) is not obj:
        raise GeometryError(
            f"{ctx.command.command_id}: {obj.Name} is a feature inside {body.Name}, not its Tip; "
            f"use {body.Name} as the operand (or set the Tip to {obj.Name} first)."
        )
    return body


def _refuse_same_body(ctx: HandlerContext, operands) -> None:
    """BUG-5155, 5225: one body picked twice, by itself or through the Symmetry / Pattern group that holds it."""
    from .group_input import HELPER  # noqa: PLC0415
    from .relation_group import relation  # noqa: PLC0415

    for i, first in enumerate(operands):
        for j, second in enumerate(operands):
            if i == j:
                continue
            if (first.Name == second.Name or relation(first) and second in first.Group
                    or hasattr(first, HELPER) and second in first.OutList):  # the body made of a whole group
                raise input_error(GeometryError(
                    f"{ctx.command.command_id}: {second.Label} was picked twice, so both picks are the same body; "
                    f"pick two different bodies."))


def _say_apart(ctx: HandlerContext, obj, operands) -> None:
    """BUG-5201: a Merge of bodies that do not touch is one object with separate solids; say so."""
    if ctx.command.command_id not in ("DIRECT.COMBINE.MERGE", "CAD.BOOLEAN.FUSE"):
        return
    made = len(obj.Shape.Solids)
    held = [len(o.Shape.Solids) for o in operands]
    if made > 1 and (made >= sum(held) or max(held) == 1):
        ctx.warnings.append(
            f"{ctx.command.command_id}: {', '.join(o.Label for o in operands)} do not touch everywhere, so the result "
            f"holds {made} separate solids. Tools such as Pull work on one solid at a time: undo, move the bodies "
            f"together and merge again if one solid was meant.")


def _boolean(ctx: HandlerContext, type_id: str, label: str) -> None:
    """The CAD.BOOLEAN.* handlers' body: read base / tool(s) / merge_gap / name / refine from the params."""
    base = _object(ctx, str(_require(ctx, "base")))
    if type_id == "Part::MultiFuse" and ctx.command.params.get("tools"):
        tools = [_object(ctx, str(name)) for name in ctx.command.params["tools"]]
    else:
        tools = [_object(ctx, str(_require(ctx, "tool")))]
    base, *tools = (_body_operand(ctx, o) for o in (base, *tools))
    _refuse_same_body(ctx, (base, *tools))
    for obj in (base, *tools):  # fix2: an object without a shape (the Scene, a light) was an internal error
        if getattr(obj, "Shape", None) is None:
            raise input_error(GeometryError(
                f"{ctx.command.command_id}: {obj.Label} has no shape, so it cannot be combined: Combine merges, "
                f"subtracts and intersects solids. Take it out of the selection and combine again."))
    refine = ctx.command.params["refine"] if "refine" in ctx.command.params else None
    if type_id == "Part::Common" and ctx.command.params.get("regions") is not None:
        from . import boolean_regions  # noqa: PLC0415 - FT-14 region-pick Intersect

        boolean_regions.run(ctx, base, tools[0], ctx.command.params["regions"], ctx.command.params.get("merge_gap"),
                            ctx.command.params.get("name", label), refine)
        return
    _boolean_of(ctx, type_id, base, tools, ctx.command.params.get("merge_gap"),
                ctx.command.params.get("name", label), refine)


def _offered(ctx: HandlerContext, type_id: str, base, tools, gap_mm: float, refine):
    """The worker-computed result offered to this boolean, if it is for exactly these operands and usable.

    A result that needs the handler's repair paths (invalid, inside-out, slivers, refine overrun) is not
    used: the stock handler then computes it in-process, and says so in a warning.
    """
    pre = getattr(ctx, "precomputed", None)
    if pre is None or not pre.matches(type_id, base, tools, gap_mm, refine):
        return None
    usable, why = pre.usable()
    if not usable:
        ctx.warnings.append(f"{ctx.command.command_id}: the background result was not used ({why}); "
                            f"computed in-process instead.")
        return None
    if pre.shape is None:
        pre.load()
    return pre


def _offered_blend(ctx: HandlerContext, type_id: str, base, indices: list, size_mm: float):
    """The worker-computed fillet for exactly this base, edges and radius, if usable (see `_offered`)."""
    pre = getattr(ctx, "precomputed", None)
    if type_id != "Part::Fillet" or pre is None or not pre.matches_blend(base, indices, size_mm):
        return None
    usable, why = pre.usable()
    if not usable:
        ctx.warnings.append(f"{ctx.command.command_id}: the background result was not used ({why}); "
                            f"computed in-process instead.")
        return None
    if pre.shape is None:
        pre.load()
    return pre


def _worker_blend_failure(ctx: HandlerContext, type_id: str, base, indices: list, size_mm: float):
    """The offload worker's report of a blend it tried on exactly this base, edges and radius, else None."""
    pre = getattr(ctx, "precomputed", None)
    if type_id != "Part::Fillet" or pre is None or not pre.matches_blend(base, indices, size_mm):
        return None
    return pre.blend_failure()


def _attested(ctx: HandlerContext, obj):
    """The offload result whose attestations hold for `obj`, else None."""
    pre = getattr(ctx, "precomputed", None)
    return pre if pre is not None and pre.attests(obj) else None


def _boolean_of(ctx: HandlerContext, type_id: str, base, tools, gap, name: str, refine) -> None:
    """A boolean on explicit operands (`gap` as the merge_gap quantity or None, `refine` None = leave the
    FoamCAD default). Takes no params so a caller (THICKEN result=add|cut) reads only its own keys."""
    doc = _doc(ctx)
    pre = _offered(ctx, type_id, base, tools, to_mm(gap) if gap is not None else 0.0, refine)
    # A worker already checked the operands (offload); that check costs a Volume per solid.
    inverted = [] if pre is not None else [o.Name for o in (base, *tools) if _inverted(o.Shape)]
    if inverted:
        # BUG-093: OCC passes an inside-out solid as valid; a boolean on it
        # returns the complement or nothing, never the intended body.
        raise GeometryError(
            f"{ctx.command.command_id}: {', '.join(inverted)} holds an inside-out "
            f"solid (negative volume); rebuild it before combining it further."
        )

    gap = to_mm(gap) if gap is not None else 0.0
    if gap < 0.0:
        raise GeometryError(f"{ctx.command.command_id}: merge_gap must not be negative")
    apart = common_kept_nothing(ctx.command.command_id, type_id, base, tools, gap)
    if apart:
        raise GeometryError(apart)  # BUG-4544: bodies whose boxes are apart: refused before any boolean
    if gap > 0.0:
        # ISSUE-40: faces closer than the gap fuse, so no attached sliver.
        obj = _fuzzy_boolean(doc, type_id, name, base, tools, gap, bool(refine))
    else:
        obj = doc.addObject(type_id, name)
        if type_id == "Part::MultiFuse":
            obj.Shapes = [base, *tools]
        else:
            obj.Base = base
            obj.Tool = tools[0]
    if refine is not None:
        obj.Refine = bool(refine)
    if pre is not None and pre.payload.get("refine_dropped"):
        drop_refine(obj)  # the worker found refine inflated the tolerances (BUG-2164) and delivered the unrefined shape
    if pre is not None:
        pre.install(obj)  # the worker's validated shape; the recompute below finds nothing touched
    # BUG-2185: the BUG-2164 tolerance test runs before the refined result is validated, so a refine dropped anyway
    # is not validated first (13-15 s on the pavilion Cut).
    early_refined_tol = (_refine_inflated_early(obj, (base, *tools))
                         if (pre is None and gap == 0.0 and getattr(obj, "Refine", False)
                             and getattr(ctx, "deferred", None) is None
                             and not any("Touched" in (getattr(o, "State", None) or ()) for o in (base, *tools)))
                         else None)

    tried, repaired = [], None
    try:
        try:
            _recompute(ctx, obj)
        except GeometryError:
            # BUG-056: a primitive's seam crossing the other operand (a hub
            # cylinder's seam through a blade root) breaks the fuse or its
            # refine. Turning that primitive about its own axis moves only the
            # seam; the result stays parametric and refined.
            turned = _turn_seams_clear(ctx, obj, (base, *tools)) if type_id == "Part::MultiFuse" else None
            if turned is not None:
                ctx.warnings.append(
                    f"{ctx.command.command_id}: the first attempt produced an invalid shape "
                    f"because the seam of {turned['object']} crossed another operand; turned "
                    f"{turned['object']} {turned['angle_deg']:g} deg about its own axis (its "
                    f"geometry is unchanged) and the result is valid."
                )
                _report_repair(ctx, obj, "seam_shift", turned)
            else:
                if type_id == "Part::MultiFuse":
                    tried.append("turning seams off the other operands")
                if not obj.Refine:
                    raise
                # BUG-092: refine (face merging) can turn a valid boolean result
                # invalid. It is cosmetic, so keep the unrefined result instead.
                tried.append("the unrefined result")
                drop_refine(obj)
                _recompute(ctx, obj)
                ctx.warnings.append(
                    f"{ctx.command.command_id}: refining {obj.Name} produced an invalid "
                    f"shape; kept the unrefined result (coplanar faces stay split)."
                )
                _report_repair(ctx, obj, "unrefined", {})
    except GeometryError as exc:
        # BUG-220: an invalid result that ShapeFix repairs is committed as a
        # non-parametric copy, with a warning; anything else refuses as before.
        repaired = _shapefix_fallback(ctx, obj, type_id, (base, *tools), gap, tried)
        if repaired is None:
            # H-1 (BUG-2671): an invalid result where a seam lies on the other operand (the chair leg less its stem)
            seamed = _seam_try(ctx, obj, type_id, (base, *tools), gap, "the boolean result was invalid")
            repaired = None if seamed is None else (seamed, None)
        if repaired is None:
            for operand in (base, *tools):  # BUG-3766: a body whose faces cross fails every boolean; say which
                crossing = crossing_step(operand, then="combine")
                if crossing is None and _contact_crossing(operand, [o for o in (base, *tools) if o is not operand]):
                    crossing = (f"They cross where {', '.join(o.Label for o in (base, *tools) if o is not operand)} "
                                f"meets it. Surface > Analyse > Check Self-Intersection names the step that made the "
                                f"crossing: change or remove that step, or repair the body, then combine again.")
                if crossing is not None:
                    raise GeometryError(
                        f"{ctx.command.command_id}: {operand.Label} cannot be combined: its faces cross each other "
                        f"(it fails the self-intersection check), so no boolean with it is valid. {crossing}",
                        diagnostics=[{"kind": "boolean_failed", "object": operand.Name, "self_intersecting": True,
                                      "tried": [str(exc), *tried]}]) from exc
            plain = (non_solid_operand_text(ctx.command.command_id, (base, *tools))
                     or common_kept_nothing(ctx.command.command_id, type_id, base, tools, gap, exact=True))
            if plain:  # BUG-4543 / BUG-4544: the reason in words, not the kernel's ("Null shape", "no solids")
                raise GeometryError(plain) from exc
            # BUG-056: a seam or face lying exactly on the other operand's edge
            # (a cylinder's seam on a blade root) fails with no hint.
            also = f" Also tried: {', '.join(tried)}." if tried else ""
            raise GeometryError(
                f"{exc}{also} Booleans often fail where the operands share a face, edge or "
                f"a primitive's seam exactly; rotate or move one operand slightly "
                f"(e.g. turn a cylinder about its axis) and retry."
            ) from exc
        obj = repaired[0]
    if (repaired is None and pre is None and type_id == "Part::MultiFuse"
            and bool(getattr(obj, "RefineSkipped", False))):
        # BUG-2531: since the BUG-2478 Part patch the refine that a seam crossing breaks no longer raises (execute
        # keeps the unrefined result and sets RefineSkipped), so the BUG-056 seam shift is tried here as well
        # before the unrefined result is accepted
        turned = _turn_seams_clear(ctx, obj, (base, *tools))
        if turned is not None:
            ctx.warnings.append(
                f"{ctx.command.command_id}: the first attempt produced an invalid shape "
                f"because the seam of {turned['object']} crossed another operand; turned "
                f"{turned['object']} {turned['angle_deg']:g} deg about its own axis (its "
                f"geometry is unchanged) and the result is valid."
            )
            _report_repair(ctx, obj, "seam_shift", turned)
        else:
            _recompute(ctx, obj)  # the operands are back where they were: the result follows (nothing if untouched)
    skipped = repaired is None and bool(getattr(obj, "RefineSkipped", False))
    if skipped:
        # BUG-2478 Part core patch (build 3): execute itself kept the valid unrefined result and Refine stays on.
        ctx.warnings.append(
            f"{ctx.command.command_id}: refining {obj.Name} produced an invalid "
            f"shape; kept the unrefined result (coplanar faces stay split)."
        )
        _report_repair(ctx, obj, "unrefined", {})
    worker = _attested(ctx, obj)
    if worker is not None and worker.payload.get("refined_off_surface"):
        off_surface = worker.payload["refined_off_surface"]  # the worker decided BUG-219 and delivered unrefined
    else:
        off_surface = _refine_left_surface(ctx, obj) if getattr(obj, "Refine", False) and not skipped else None
    if off_surface is not None:
        ctx.warnings.append(
            f"{ctx.command.command_id}: refining {obj.Name} merged freeform faces across "
            f"a surface seam into {len(off_surface['faces_off_surface'])} face(s) off their "
            f"surface, which changes the volume; kept the unrefined result (those faces "
            f"stay split)."
        )
        _report_repair(ctx, obj, "unrefined_off_surface", off_surface)
    if worker is not None and worker.payload.get("refine_dropped") and not worker.payload.get("refined_off_surface"):
        inflated = {"refined_max_tolerance_mm": worker.payload["refined_max_tolerance_mm"],
                    "max_tolerance_mm": worker.payload["max_tolerance_mm"]}
    elif worker is not None and worker.payload.get("max_tolerance_mm") is not None:
        inflated = None  # the worker measured the delivered shape against its operands: no scan here
    elif early_refined_tol is not None and repaired is None:
        inflated = _refine_kept_unrefined(ctx, obj, early_refined_tol)
    else:
        inflated = (_refine_inflated_tolerance(ctx, obj, (base, *tools))
                    if getattr(obj, "Refine", False) and not skipped and obj.Shape.Solids else None)
    if inflated is not None:
        ctx.warnings.append(
            f"{ctx.command.command_id}: refining {obj.Name} raised its largest edge "
            f"tolerance to {inflated['refined_max_tolerance_mm']:.3g} mm, which breaks STEP "
            f"export; kept the unrefined result (coplanar faces stay split)."
        )
        _report_repair(ctx, obj, "unrefined_tolerance", inflated)
    elif worker is None and repaired is None and not skipped and getattr(obj, "Refine", False) and obj.Shape.Solids:
        _tighten_refined(obj, (base, *tools))
    if not obj.Shape.Solids and repaired is None:
        # H-1 (BUG-2671): the common of the chair leg and its stem came back empty with the stem's seam on the leg
        seamed = _seam_try(ctx, obj, type_id, (base, *tools), gap, "the result had no solids")
        if seamed is not None:
            obj, repaired = seamed, (seamed, None)
    if not obj.Shape.Solids:
        plain = (common_kept_nothing(ctx.command.command_id, type_id, base, tools, gap, exact=True)
                 or non_solid_operand_text(ctx.command.command_id, (base, *tools)))
        raise GeometryError(plain or (
            f"{ctx.command.command_id}: the result has no solids. The operands "
            f"may not intersect as expected."
        ))
    if _attested(ctx, obj) is None and _inverted(obj.Shape):
        raise GeometryError(
            f"{ctx.command.command_id}: the result contains an inside-out solid "
            f"(negative volume); the operands likely overlap along a thin or "
            f"tangent wall."
        )
    lost = _volume_lost(ctx, obj, type_id, (base, *tools), gap)
    if lost is not None:
        # BUG-2671: OCCT returned a valid result that lost an operand (a seam lying on the other operand's face):
        # never committed as it is; recomputed with the seam turned clear, or refused.
        repaired = (_seam_turned_result(ctx, obj, type_id, (base, *tools), gap, lost), None)
        obj = repaired[0]
    elif type_id == "Part::Common" and repaired is None:
        # H-1: a common has no volume floor of its own; one with a seam on the other operand may hold only part of
        # the overlap, so the seam-turned common is computed too and the larger valid one kept.
        shape, turns, _ = _seam_turned_shape(obj, type_id, (base, *tools), gap)
        volume = _result_volume(ctx, obj)
        if shape is not None and float(shape.Volume) > volume + _LOSS_SLACK * max(volume, float(shape.Volume)):
            obj = _commit_seam_turned(ctx, obj, (base, *tools), shape, turns,
                                      f"the common was {volume:.6g} mm3, the seam-turned common "
                                      f"{float(shape.Volume):.6g} mm3")
            repaired = (obj, None)
    if repaired is None:
        obj, raw = _drop_slivers(ctx, obj, type_id, (base, *tools), gap)
    else:
        raw = repaired[1]  # non-parametric: no volume filter to hang on it
    _report_attached_slivers(ctx, obj, gap)
    _say_apart(ctx, obj, (base, *tools))
    # BUG-4560: the volumes are measured only when the rule needs them (a Cut whose topology did not change); a Fuse
    # or Common measured both on the owner thread for nothing (2 x 1.4 s on the pavilion's routed first edit)
    untouched = cut_removed_nothing(ctx.command.command_id, type_id, lambda: _volume_of(base.Shape),
                                    lambda: _volume_of(obj.Shape), base.Shape, obj.Shape)
    if untouched:
        raise GeometryError(f"{ctx.command.command_id}: {', '.join(t.Label for t in tools)} {untouched} "
                            f"{base.Label}, so nothing would be removed: move the bodies so they overlap, then "
                            f"subtract again.")

    _record(ctx, obj)
    if raw is not None:
        ctx.created.append(EntityRef("object", raw.Name))
    # The operands are consumed into the result: they are modified, not deleted,
    # because FoamCAD keeps them as children of the boolean feature.
    for operand in (base, *tools):
        try:
            operand.Visibility = False
        except Exception:
            pass
        ctx.modified.append(EntityRef("object", operand.Name))


def _volume_of(shape):
    try:
        return _signed_volume(shape) if shape.Solids else None
    except Exception:  # noqa: BLE001 - a shape that cannot be measured is not judged
        return None


def cut_removed_nothing(command_id, type_id, base_volume, result_volume, base_shape=None, result_shape=None) -> str:
    """BUG-3725: a Subtract / Cut whose result keeps the base's whole volume removed nothing (the tool does not
    overlap the base); committing it was a silent no-op with an undo step. Returns the words for the refusal
    ("does not overlap"), or "" when the cut removed something or cannot be judged.

    BUG-4001: the volume slack is relative to the base, so a real cut of less than 1e-4 of a large body (a 400 mm
    box at a corner of the vents50 pavilion shell) read as "does not overlap". A cut that removes material gives the
    result faces or edges the base did not have; when both shapes are given, a changed face or edge count is a cut.

    BUG-4560: either volume may be a callable, called only once the cheaper tests leave the volume to decide."""
    if type_id != "Part::Cut" or command_id not in ("DIRECT.COMBINE.SUBTRACT", "CAD.BOOLEAN.CUT"):
        return ""
    if base_shape is not None and result_shape is not None:
        try:
            if (_count(base_shape, "Face") != _count(result_shape, "Face")
                    or _count(base_shape, "Edge") != _count(result_shape, "Edge")):
                return ""
        except Exception:  # noqa: BLE001 - unreadable topology: the volume decides, as before
            pass
    base_volume = base_volume() if callable(base_volume) else base_volume
    if base_volume is None or base_volume <= 0.0:
        return ""
    result_volume = result_volume() if callable(result_volume) else result_volume
    if result_volume is None:
        return ""
    return "does not overlap" if abs(result_volume - base_volume) <= _LOSS_SLACK * base_volume else ""


_COMMON_COMMANDS = ("DIRECT.COMBINE.INTERSECT", "CAD.BOOLEAN.COMMON")


def boxes_apart(a, b, gap_mm: float = 0.0) -> bool:
    """True when bounding boxes *a* and *b* (XMin..ZMax) are more than *gap_mm* apart on some axis: the solids in
    them cannot overlap, even with that merge gap."""
    return any(getattr(a, lo) > getattr(b, hi) + gap_mm or getattr(b, lo) > getattr(a, hi) + gap_mm
               for lo, hi in (("XMin", "XMax"), ("YMin", "YMax"), ("ZMin", "ZMax")))


def common_no_overlap_text(command_id, base_label, tool_labels) -> str:
    """BUG-4544: an Intersect of bodies that do not overlap refused in the words Subtract uses (BUG-3725), not as
    "Common could not be built: ... the result has no solids"."""
    return (f"{command_id}: {', '.join(tool_labels)} does not overlap {base_label}, so nothing would be kept: move "
            f"the bodies so they overlap, then intersect again.")


def common_kept_nothing(command_id, type_id, base, tools, gap_mm: float = 0.0, exact: bool = False) -> str:
    """BUG-4544: the no-overlap refusal for an Intersect / Common whose operands do not overlap, else "".
    Their bounding boxes apart (beyond the merge gap) decide it without a boolean; with *exact*, an exact common
    with no volume does too (called only once the boolean has failed or come back empty)."""
    if type_id != "Part::Common" or command_id not in _COMMON_COMMANDS:
        return ""
    try:
        shapes = [o.Shape for o in (base, *tools)]
        if not all(s.Solids for s in shapes):
            return ""
        apart = any(boxes_apart(shapes[0].BoundBox, s.BoundBox, gap_mm) for s in shapes[1:])
        if not apart and exact:
            common = shapes[0].common(shapes[1:])
            apart = not common.Solids or abs(float(common.Volume)) <= _LOSS_SLACK * abs(float(shapes[0].Volume))
    except Exception:  # noqa: BLE001 - unreadable operands are not judged here
        return ""
    return common_no_overlap_text(command_id, base.Label, [t.Label for t in tools]) if apart else ""


def _shape_kind(shape) -> str:
    try:
        if shape.Faces:
            return "a surface"
        if shape.Edges:
            return "a sketch or wire"
    except Exception:  # noqa: BLE001
        pass
    return "empty"


def non_solid_operand_text(command_id, operands) -> str:
    """BUG-4543: a failed boolean with an operand that holds no solid (a surface, a sketch) said as that, not as
    the kernel's "Null shape"; "" when every operand holds a solid."""
    flat = []
    for o in operands:
        try:
            if not o.Shape.Solids:
                flat.append(o)
        except Exception:  # noqa: BLE001 - an operand without a readable shape is not named
            pass
    if not flat:
        return ""
    o = flat[0]
    return (f"{command_id}: {o.Label} is {_shape_kind(o.Shape)}, not a solid, so it cannot be combined: Combine "
            f"merges, subtracts and intersects solids. Thicken a surface (Surface > Thicken) or extrude a sketch "
            f"into a solid, then combine again.")


def fuse(ctx: HandlerContext) -> None:
    """CAD.BOOLEAN.FUSE (6.4). ``tools=[...]`` fuses N bodies in one step.

    Part::MultiFuse, not Part::Fuse (IF-02): each nested Part::Fuse doubles
    the length of its mapped element names, so a chain of 22 fuses took 45 s
    and 2 GB. Nested MultiFuse keeps the names bounded and stays parametric.
    """
    _boolean(ctx, "Part::MultiFuse", "Fusion")


def cut(ctx: HandlerContext) -> None:
    """CAD.BOOLEAN.CUT (6.4)."""
    _boolean(ctx, "Part::Cut", "Cut")


def common(ctx: HandlerContext) -> None:
    """CAD.BOOLEAN.COMMON (6.4)."""
    _boolean(ctx, "Part::Common", "Common")


def body_merge(ctx: HandlerContext) -> None:
    """CAD.BODY.MERGE (IA-A-04): combine Bodies with a PartDesign Boolean."""
    from . import partdesign  # noqa: PLC0415

    partdesign.merge(ctx)


# ------------------------------------------------------------------- blends


def _edge_indices(ctx: HandlerContext, base) -> list[int]:
    """The 1-based edge indices a blend should act on.

    `edges` names them directly; `faces` means the edges bounding those faces
    (a picked face was once ignored here and every edge rounded). Neither is
    refused (BUG-1903): pass every index to round them all.
    """
    edges = ctx.command.params.get("edges")
    faces = ctx.command.params.get("faces")
    shape = base.Shape
    # BUG-057: a periodic face's seam joins the face to itself; it is no
    # corner, and OCCT fails the whole blend on it. A picked face or "every
    # edge" never means its seam.
    seams = _seam_indices(shape)
    if edges is None and faces is not None:
        edges = []
        for face in faces:
            if not 1 <= int(face) <= len(shape.Faces):
                raise GeometryError(
                    f"{ctx.command.command_id}: face {face} does not exist; "
                    f"{base.Name} has {len(shape.Faces)} faces (1-based)"
                )
            for edge in shape.Faces[int(face) - 1].Edges:
                index = next(i for i, e in enumerate(shape.Edges, 1) if e.isSame(edge))
                if index not in edges and index not in seams:
                    edges.append(index)
    if edges is None:
        every = [i for i in range(1, len(shape.Edges) + 1) if i not in seams]
        # BUG-1903: rounding every edge on a missing selection is never what was meant; refuse and name the way out.
        raise GeometryError(
            f"{ctx.command.command_id}: no edges or faces were given for {base.Name}, so nothing says what to "
            f"{'round' if 'FILLET' in ctx.command.command_id else 'bevel'}. Pass edges=[...] or faces=[...] "
            f"(1-based, {base.Name} has {len(shape.Edges)} edges), or edges=[1..{len(shape.Edges)}] to take all "
            f"{len(every)} deliberately; nothing was changed."
        )
    indices = [int(e) for e in edges]
    if not indices:
        raise GeometryError(f"{ctx.command.command_id}: no edges selected")
    for index in indices:
        if not 1 <= index <= len(shape.Edges):
            raise GeometryError(
                f"{ctx.command.command_id}: edge {index} does not exist; "
                f"{base.Name} has {len(shape.Edges)} edges (1-based)"
            )
    picked = [i for i in indices if i in seams]
    if picked:
        raise GeometryError(
            f"{ctx.command.command_id}: {', '.join(f'Edge{i}' for i in picked)} of "
            f"{base.Name} is the seam of a closed face (the face meets itself there), "
            f"not a corner between two faces; it cannot be blended. Deselect it."
        )
    return indices


def _seam_indices(shape) -> set[int]:
    """1-based indices of `shape`'s seam edges (a periodic face's own join)."""
    # BUG-2187: one `ancestorsOfType` per edge walks the whole shape each time (28 ms apiece on the 2353-face
    # pavilion: 169-197 s before the blend started). The edge -> faces map is built in a single pass over the
    # faces instead (0.4 s); `isSeam` is still asked of every face that holds the edge, so the answer is the same.
    # BUG-4560: `findSubShape` per face edge still cost ~1 s on vents50 in the routed Common's owner turn (H-1 seam
    # check); each face edge is now placed by its hashCode bucket and `isSame` (TShape + Location, as `findSubShape`
    # matches it), the way `curves.py` places edges.
    edges = shape.Edges
    buckets: dict = {}
    for index, edge in enumerate(edges, 1):
        buckets.setdefault(edge.hashCode(), []).append((index, edge))
    seams = set()
    for face in shape.Faces:
        for edge in face.Edges:
            try:
                index = next((i for i, e in buckets.get(edge.hashCode(), ()) if e.isSame(edge)), None)
                if index is None or index in seams:
                    continue
                if not edges[index - 1].Degenerated and edges[index - 1].isSeam(face):
                    seams.add(index)
            except Exception:  # noqa: BLE001 - an edge OCCT cannot place or classify is not a seam
                continue
    return seams


_CROSSING_SEEN: dict = {}


def _self_intersecting(shape) -> bool:
    """Whether the shape fails OCCT's check with the boolean (self-intersection) pass. The pass takes about
    40 s on the drone airframe, so a verdict is kept per shape (a recompute makes a new shape)."""
    try:
        key = shape.hashCode()
    except Exception:  # noqa: BLE001 - a double without hashCode is checked every time
        key = None
    if key is not None and key in _CROSSING_SEEN:
        return _CROSSING_SEEN[key]
    try:
        shape.check(True)
        found = False
    except Exception as exc:  # noqa: BLE001 - check() raises with its findings
        found = "SelfIntersect" in str(exc)
    if key is not None:
        if len(_CROSSING_SEEN) >= 64:
            _CROSSING_SEEN.clear()
        _CROSSING_SEEN[key] = found
    return found


def _contact_crossing(obj, others) -> bool:
    """BUG-3766: on a failed boolean with no stored verdict (D22), whether ``obj``'s faces cross each other where
    ``others`` meet it: the faces touching them and their neighbours (`crossing.local_crossing`). Refusal path only:
    the check is a boolean pass over that region (26 s on the drone airframe's tail, against 35 s for the body)."""
    from . import crossing  # noqa: PLC0415

    try:
        if crossing.stored(obj) is not None:
            return False  # a stored CLEAN verdict stands; a stored CROSSING was named by crossing_step
        shape = obj.Shape
        tools = [o.Shape for o in others if getattr(o, "Shape", None) is not None and not o.Shape.isNull()]
        if not tools:
            return False
        import Part  # noqa: PLC0415

        reach = Part.Compound(tools)
        tolerance = max(1e-6, 1e-7 * shape.BoundBox.DiagonalLength)
        box = reach.BoundBox
        box.enlarge(tolerance)
        touching = [i for i, face in enumerate(shape.Faces, 1)
                    if face.BoundBox.intersect(box) and face.distToShape(reach)[0] <= tolerance]
        return crossing.local_crossing(shape, touching, _self_intersecting)
    except Exception:  # noqa: BLE001 - the check could not run: the refusal as it was
        return False


def _freeform_edges(shape, indices) -> bool:
    """Whether any picked edge is neither a line nor a circle: the blends that came out crossing (M8, the
    drone wing root) rolled along B-spline edges; analytic edges are not checked, to spare the boolean pass."""
    for i in indices:
        try:
            if type(shape.Edges[i - 1].Curve).__name__ not in ("Line", "LineSegment", "Circle"):
                return True
        except Exception:  # noqa: BLE001 - an unreadable edge is treated as freeform
            return True
    return False


#: BUG-3756: OCCT's fillet along a free-form (B-spline) edge longer than this does not finish in interactive time.
#: Measured on the pavilion ring's roof ridge (a degree-10, 99-pole B-spline between ruled B-spline faces), R 1 mm:
#: the ridge scaled to 24.2 m filleted in 0.08 s, scaled to 36.3 m and above it ran past 200-400 s (242 m: 10+ min in
#: the GUI); moving the body 100 m changed nothing, so the edge's length decides. Lines and circles are not limited.
FREEFORM_FILLET_MAX_MM = 25000.0


def _endless_fillet_edges(shape, indices) -> list:
    """``[(index, length mm)]`` of the picked free-form edges longer than FREEFORM_FILLET_MAX_MM (BUG-3756)."""
    out = []
    for i in indices:
        try:
            edge = shape.Edges[i - 1]
            if _freeform_edges(shape, [i]) and edge.Length > FREEFORM_FILLET_MAX_MM:
                out.append((i, float(edge.Length)))
        except Exception:  # noqa: BLE001 - an unreadable edge is left to the fillet's own checks
            continue
    return out


def _endless_fillet_text(op: str, label: str, too_long) -> str:
    """BUG-3756: the plain refusal of a fillet OCCT would not finish."""
    named = ", ".join(f"Edge{i} ({length / 1000.0:.1f} m)" for i, length in too_long)
    return (f"{op}: not filleted: {named} of {label} {'is a free-form edge' if len(too_long) == 1 else 'are free-form edges'} "
            f"longer than {FREEFORM_FILLET_MAX_MM / 1000.0:g} m. The fillet kernel does not finish on free-form edges "
            f"that long (it runs for many minutes without a result), so it is not started. Split the edge into "
            f"pieces under {FREEFORM_FILLET_MAX_MM / 1000.0:g} m (Split Face or Split Body), or round a smaller "
            f"region of the body.")


def _solid_inputs(obj) -> list:
    return [o for o in getattr(obj, "OutList", ()) or ()
            if getattr(getattr(o, "Shape", None), "Solids", None)]


def _crossing(obj, full: bool) -> bool:
    """D22: the stored verdict of ``obj`` (crossing.stored); with ``full`` and none stored, the boolean pass, kept."""
    from . import crossing  # noqa: PLC0415

    state = crossing.stored(obj)
    if state is None and full:
        state = crossing.CROSSING if _self_intersecting(obj.Shape) else crossing.CLEAN
        try:
            crossing.store(obj, state)
        except Exception:  # noqa: BLE001 - an object that takes no property is checked again next time
            pass
    return state == crossing.CROSSING


def crossing_step(obj, budget: int = 24, then: str = "shell", full: bool = False):
    """BUG-3906: when ``obj``'s faces cross each other, a sentence naming the earliest step in its history
    whose faces cross while its inputs' do not; None when ``obj`` passes the check. ``budget`` bounds the
    number of checked objects (each check costs a boolean pass).

    D22: an edit (``full`` False) reads only the verdicts stored on the objects, by Check Geometry
    (CAD.CHECK.GEOMETRY, ``full`` True: the whole-body pass where none is stored) and by earlier edits."""
    if not _crossing(obj, full):
        return None
    seen, step = {obj.Name}, obj
    while budget > 0:
        bad = None
        for source in _solid_inputs(step):
            if source.Name in seen:
                continue
            seen.add(source.Name)
            budget -= 1
            if _crossing(source, full):
                bad = source
                break
            if budget <= 0:
                break
        if bad is None:
            break
        step = bad
    if step is obj:
        if getattr(obj, "OutList", None):
            return f"The crossing is made by its own last step, {obj.Label}: change or undo it, then {then} again."
        return (f"{obj.Label} has no earlier step, so the crossing came in with it (an imported or fixed body): "
                f"repair the body, then {then} again.")
    if getattr(step, "OutList", None):
        return f"The crossing starts at the step {step.Label}: change or remove that step, then {then} again."
    return (f"The crossing comes from {step.Label}, which has no earlier step (an imported or fixed body): "
            f"repair it, then {then} again.")


def _blend(ctx: HandlerContext, type_id: str, label: str, size_param: str, size2_param: str | None = None) -> None:
    doc = _doc(ctx)
    base = _object(ctx, str(_require(ctx, "base")))
    size_mm = to_mm(_require(ctx, size_param))
    size2_mm = size_mm if size2_param is None else to_mm(_require(ctx, size2_param))

    indices = _edge_indices(ctx, base)
    if type_id == "Part::Fillet":
        too_long = _endless_fillet_edges(base.Shape, indices)
        if too_long:
            raise GeometryError(_endless_fillet_text(ctx.command.command_id, base.Label, too_long),
                                diagnostics=[{"kind": "blend_failed_edges", "object": base.Name,
                                              "edges": [f"Edge{i}" for i, _length in too_long],
                                              "scope": "alone", size_param: size_mm}])

    from . import partdesign  # noqa: PLC0415

    # FT-7 (D4): an edge of a Body feature is blended by a PartDesign feature on the Body's tip; a
    # Part::Fillet linked to a Body feature is out of the Body's scope and leaves the tree broken.
    if partdesign.blend(ctx, base, "PartDesign::" + type_id.split("::")[1], indices, size_mm, size2_mm):
        return

    obj = doc.addObject(type_id, ctx.command.params.get("name", label))
    obj.Base = base
    # Part::Fillet and Part::Chamfer take the same (index, start, end) triple.
    # Both slots carry the same number for a CONSTANT blend (the variable
    # fillet is CAD.FILLET.VARIABLE, below); a two-distance chamfer puts its
    # second distance in the second slot.
    obj.Edges = [(i, size_mm, size2_mm) for i in indices]
    pre = _offered_blend(ctx, type_id, base, indices, size_mm) if size2_param is None else None
    if pre is not None:
        pre.install(obj)  # the worker's validated shape (BUG-2187); the recompute below finds nothing touched
    known = _worker_blend_failure(ctx, type_id, base, indices, size_mm) if size2_param is None else None

    attempt_started = time.perf_counter()
    try:
        if known is not None:
            # BUG-2263: the worker already ran OCCT on exactly these edges and failed; running it again here
            # blocks (or, on the edges that crashed the GUI process, kills) the GUI. Go to the fallbacks.
            raise GeometryError(known["error"])
        _recompute(ctx, obj)
    except GeometryError as exc:
        attempt_s = known["attempt_s"] if known is not None else time.perf_counter() - attempt_started
        rolled, why = None, None
        if type_id == "Part::Fillet":
            rolled, why = _rolling_fillet(ctx, obj, base, indices, size_mm)
        crossing = crossing_step(base, then="blend") if rolled is None else None
        if crossing is not None:
            # BUG-3666 / BUG-3819: the drone airframe's faces cross from FilletWingRoot on; no radius can blend there
            raise GeometryError(
                f"{ctx.command.command_id}: {base.Label} could not be blended here: its faces cross each other (it "
                f"fails the self-intersection check), and OCCT's {label.lower()} failed on these edges. Blends on "
                f"such a body are unreliable: some edges take one, others fail at every size. {crossing}",
                diagnostics=[{"kind": "blend_failed_edges", "object": base.Name, "self_intersecting": True,
                              "edges": [f"Edge{i}" for i in indices], "tried": [str(exc)]}]) from exc
        if rolled is None:
            # 6.4 / artifact 1: blends fail on tight or overlapping geometry. The
            # matrix declares the fallback ("reduce radius or manual"), so say so
            # rather than leaving the user with a bare OCCT failure -- and, since
            # BUG-057, name the edges and the size that do work.
            also = f" The rolling-ball fallback was not used: {why}." if why else ""
            found: dict = {}
            if known is not None and known["diagnosis"]:
                diagnosis, found = known["diagnosis"], dict(known["found"])
            else:
                diagnosis = _blend_diagnosis(base.Shape, type_id, indices, size_mm, size2_mm, size_param, found,
                                             attempt_s=attempt_s)
            # BUG-1462: the failing edges are also data, so the GUI can select them.
            finding = {"kind": "blend_failed_edges", "object": base.Name,
                       "edges": [f"Edge{i}" for i in found.get("edges", indices)],
                       "scope": found.get("scope", "selection"), size_param: size_mm}
            raise GeometryError(f"{exc}{also} {diagnosis}", diagnostics=[finding]) from exc
        obj = rolled
    else:
        if pre is None and type_id == "Part::Fillet":
            _tighten_blend(obj, base)
        from . import crossing  # noqa: PLC0415 - D22: only the faces the blend touched, and their neighbours

        if _freeform_edges(base.Shape, indices) \
                and crossing.local_crossing(obj.Shape, crossing.touched(base.Shape, obj.Shape), _self_intersecting) \
                and not crossing.local_crossing(base.Shape, crossing.touched(obj.Shape, base.Shape),
                                                _self_intersecting):
            # BUG-3983: OCCT calls the blend valid, but its faces cross; every later Shell, offset or boolean on
            # the body fails far from here (M8's first Fillet, the drone's FilletWingRoot)
            raise GeometryError(
                f"{ctx.command.command_id}: the {label.lower()} of {len(indices)} edge(s) at {size_mm:g} mm makes "
                f"{base.Label}'s faces cross each other (the result fails the self-intersection check), so later "
                f"Shell, offset and boolean steps on it would fail. Use a smaller size, or blend fewer edges at once.")
        if crossing.stored(base) == crossing.CLEAN:
            crossing.store(obj, crossing.CLEAN)  # D22: a clean body stays clean after a clean local check, in the file

    _record(ctx, obj)
    try:
        base.Visibility = False
    except Exception:
        pass
    ctx.modified.append(EntityRef("object", base.Name))


def _rolling_fillet(ctx: HandlerContext, failed, base, indices: list[int], radius_mm: float):
    """BUG-057: fill closed concave edge loops OCCT's fillet refused; (feature, None) or (None, why).

    A blade root crossing a hub rim makes the fillet ride over the rim edge,
    which OCCT's fillet builder cannot do. The selection qualifies when it is
    closed loops of concave edges (the whole junction round); the failed
    Part::Fillet is replaced, under the same name, by a parametric
    rolling-ball fillet (Base, Edges, Radius).
    """
    from . import rolling_fillet  # noqa: PLC0415

    shape = base.Shape
    reason = rolling_fillet.applicable(shape, [shape.Edges[i - 1] for i in indices])
    if reason is not None:
        return None, reason
    doc = _doc(ctx)
    name = failed.Name
    doc.removeObject(name)
    obj = doc.addObject("Part::FeaturePython", name)
    rolling_fillet.RollingFilletFeature.setup(obj, base, indices, radius_mm)
    if getattr(obj, "ViewObject", None) is not None:
        obj.ViewObject.Proxy = 0
    try:
        _recompute(ctx, obj)
    except GeometryError as exc:
        doc.removeObject(obj.Name)
        doc.recompute()
        return None, f"it failed too ({exc})"
    before, after = float(shape.Volume), float(obj.Shape.Volume)
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415

    ctx.artifacts.append(OperationArtifact(kind="blend_fallback", payload={
        "object": obj.Name, "method": "rolling_ball", "edges": list(indices),
        "radius_mm": radius_mm, "volume_before_mm3": round(before, 6),
        "volume_after_mm3": round(after, 6), "faces": len(obj.Shape.Faces)}))
    ctx.warnings.append(
        f"{ctx.command.command_id}: OCCT's fillet could not blend these edges (the corner "
        f"rides over a convex edge, e.g. a blade root crossing a hub rim); {obj.Name} is a "
        f"rolling-ball fillet of the same {len(indices)} edge(s) at r {radius_mm:g} mm instead "
        f"(parametric: Base, Edges, Radius)."
    )
    return obj, None


def _blend_works(shape, type_id: str, edges: list, size: float, size2: float) -> bool:
    """Whether OCCT blends `edges` of `shape` into a valid solid."""
    try:
        if type_id == "Part::Fillet":
            result = shape.makeFillet(size, edges)
        else:
            result = shape.makeChamfer(size, size2, edges)
        return bool(result.Solids) and result.isValid()
    except Exception:  # noqa: BLE001 - OCCT reports a failed blend by raising
        return False


def _edge_label(index: int, edge) -> str:
    curve = _safe_curve(edge)
    curve = type(curve).__name__.lower() if curve is not None else "other"
    first, last = edge.ParameterRange
    mid = edge.valueAt((first + last) / 2)
    return (f"Edge{index} ({curve}, {edge.Length:.3g} mm, mid "
            f"({mid.x:.3f}, {mid.y:.3f}, {mid.z:.3f}))")


def _safe_curve(edge):
    try:
        return edge.Curve
    except Exception:  # noqa: BLE001 - some curve types have no Python wrapper
        return None


#: Seconds of CPU time (thicken_robust.clock) the failure diagnosis may spend re-trying blends (BUG-057, BUG-344).
_BLEND_DIAGNOSIS_S = 20.0


#: A diagnosis trial is about this share of what the failed whole-selection attempt cost (BUG-2274): OCCT's
#: blend time is dominated by the model, not by the number of edges (a 12-edge junction took minutes).
_TRIAL_COST_SHARE = 0.25


def _smooth_edge(shape, edge) -> bool:
    """Whether ``edge`` joins two faces whose normals agree at its middle: a tangent junction has no corner to
    blend, and OCCT answers "no suitable edges"."""
    try:
        import Part  # noqa: PLC0415

        faces = shape.ancestorsOfType(edge, Part.Face)
        if len(faces) != 2 or edge.isSeam(faces[0]):
            return False
        middle = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2)
        one, two = (f.normalAt(*f.Surface.parameter(middle)) for f in faces)
        return one.dot(two) > 1.0 - 1e-6
    except Exception:  # noqa: BLE001 - unreadable: the trials below decide
        return False


def _open_edge(shape, edge) -> bool:
    """BUG-4168: whether only one face meets ``edge`` (the free boundary of a surface body): it is no corner, so no
    round or chamfer of any size exists there."""
    try:
        import Part  # noqa: PLC0415

        return len(shape.ancestorsOfType(edge, Part.Face)) == 1
    except Exception:  # noqa: BLE001 - unreadable: the trials below decide
        return False


def _blend_diagnosis(shape, type_id: str, indices: list[int], size: float, size2: float,
                     size_param: str, found: "dict | None" = None, attempt_s: float = 0.0,
                     shown: float = 1.0) -> str:
    """Why a blend failed, by re-trying parts of it on the base shape (BUG-057).

    OCCT says only "command not done". Tried here: each edge alone, then each
    pair of picked edges that meet at a vertex, then the whole set at smaller
    sizes. The result names the edges to deselect or round separately and the
    largest size tried that works, so the next attempt is not a guess.

    `found`, when given, receives {"scope": "alone" | "pairs" | "selection", "edges": [1-based indices]}:
    the edges the diagnosis holds responsible (BUG-1462).

    `shown` turns a size into the figure the user typed, where that is not the size itself (BUG-5154: an offset-face
    chamfer types an offset, half the leg on a square edge).

    `attempt_s` is what the failed attempt on the whole selection cost. A trial that, at that rate, no longer
    fits in the time left is not started: an OCCT call cannot be interrupted, so the budget is checked before
    it, and a 12-edge diagnosis no longer spends minutes in trials (BUG-2274).
    """
    from .thicken_robust import Deadline  # noqa: PLC0415 - CPU-time budget with a wall cap (BUG-344)

    deadline = Deadline(_BLEND_DIAGNOSIS_S)
    begun = time.perf_counter()
    trial_s = max(0.0, float(attempt_s)) * _TRIAL_COST_SHARE

    def out_of_time():
        return deadline.expired() or (trial_s and _BLEND_DIAGNOSIS_S - (time.perf_counter() - begun) < trial_s)

    edges = {i: shape.Edges[i - 1] for i in indices}
    ratio = size2 / size if size else 1.0

    def works(subset, value=size):
        return _blend_works(shape, type_id, [edges[i] for i in subset], value, value * ratio)

    notes = []
    alone = []
    blend = "round" if type_id == "Part::Fillet" else "chamfer"
    open_edges = [i for i in indices if _open_edge(shape, edges[i])]
    if open_edges:
        # BUG-4168: a surface body's boundary edge was blamed on the size ("No radius down to 0.2 mm blends ...")
        found = {} if found is None else found
        found.update(scope="alone", edges=list(open_edges))
        notes.append(f"{', '.join(f'Edge{i}' for i in open_edges)}: only one face meets "
                     f"{'it' if len(open_edges) == 1 else 'them'} (the open edge of a surface, not a corner of a "
                     f"solid), so there is no corner to {blend} at any size; pick edges where two faces meet.")
        if len(open_edges) == len(indices):
            return " ".join(notes)
        indices = [i for i in indices if i not in open_edges]
    smooth = [i for i in indices if _smooth_edge(shape, edges[i])]
    if smooth:
        # BUG-3833: on the M10 import a line between the top plane and a tangent cylinder was called "no suitable
        # edges" and listed as failing at every size
        found = {} if found is None else found
        found.update(scope="alone", edges=list(smooth))
        notes.append(f"{', '.join(f'Edge{i}' for i in smooth)}: its two faces already meet smoothly (tangent), so "
                     f"there is no corner to {'round' if type_id == 'Part::Fillet' else 'chamfer'}; leave "
                     f"{'it' if len(smooth) == 1 else 'them'} out.")
        if len(smooth) == len(indices):
            return " ".join(notes)
        indices = [i for i in indices if i not in smooth]
    for index in indices:
        if out_of_time():
            notes.append(f"(diagnosis stopped: the blend attempt took {attempt_s:.0f} s, so each trial would take "
                         f"about {trial_s:.0f} s of its {_BLEND_DIAGNOSIS_S:g} s budget)" if trial_s else
                         "(diagnosis stopped at its time limit)")
            break
        if not works([index]):
            alone.append(index)
    found = {} if found is None else found
    if alone:
        found.update(scope="alone", edges=list(alone))
        notes.append(
            f"These edges fail even on their own at {size_param} {size * shown:g} mm: "
            f"{'; '.join(_edge_label(i, edges[i]) for i in alone)}."
        )
    elif len(indices) > 1 and not out_of_time():
        clashes, clashing = [], set()
        for n, a in enumerate(indices):
            for b in indices[n + 1:]:
                if out_of_time():
                    break
                shared = [v.Point for v in edges[a].Vertexes
                          if any(v.isSame(w) for w in edges[b].Vertexes)]
                if shared and not works([a, b]):
                    p = shared[0]
                    clashes.append(f"Edge{a}+Edge{b} at ({p.x:.3f}, {p.y:.3f}, {p.z:.3f})")
                    clashing.update((a, b))
        if clashes:
            found.update(scope="pairs", edges=sorted(clashing))
            notes.append(
                f"Every edge blends on its own, but these adjoining edges fail together "
                f"(the blends cannot be joined at their shared corner): {'; '.join(clashes)}. "
                f"Blend them in separate steps, or leave one out."
            )
        else:
            notes.append(
                "Every edge blends on its own and every adjoining pair too; only the full "
                f"set fails ({', '.join(f'Edge{i}' for i in indices)}). Blend the edges in smaller groups."
            )
    if not found.get("edges"):  # the whole selection is what failed, or the diagnosis ran out of time
        found.update(scope="selection", edges=list(indices))
    for factor in (0.5, 0.25, 0.1):
        if out_of_time():
            break
        if works(indices, size * factor):
            notes.append(f"The same selection blends at {size_param} {size * factor * shown:g} mm.")
            break
    else:
        notes.append(f"No {size_param} down to {size * 0.1 * shown:g} mm blends the whole selection.")
    return " ".join(notes)


def fillet(ctx: HandlerContext) -> None:
    """CAD.FILLET (6.4). Rows, chordal width, full round, propagation check and the
    rolling-ball method (FT-7) are in fillet_suite."""
    from . import fillet_suite  # noqa: PLC0415

    if fillet_suite.wanted(ctx.command.params):
        fillet_suite.fillet_advanced(ctx)
        return
    _blend(ctx, "Part::Fillet", "Fillet", "radius")


_CHAMFER_MODES = ("equal", "two_distances", "distance_angle", "vertex", "offset_face")
#: The sizes besides `distance` that a mode uses (PLAN-038 F-3-6: any other one given is refused, not dropped).
_CHAMFER_SIZES = {"two_distances": ("distance2",), "distance_angle": ("angle", "flip"),
                  "vertex": ("vertices", "distance2", "distance3")}


def chamfer(ctx: HandlerContext) -> None:
    """CAD.CHAMFER (6.4, IA-A-19).

    `mode`: "equal" (`distance`), "two_distances" (`distance`, `distance2`;
    Part::Chamfer's per-edge pair) or "distance_angle" (`distance`, `angle`).
    Part::Chamfer has no angle, so distance-angle is a PartDesign Chamfer in
    the base's Body, adopting the base as the Body's BaseFeature if needed
    (ADR-IA-001). Which face takes `distance` follows the edge's orientation;
    `flip=True` swaps it. `vertex` cuts the corners named by `vertices` (FT-8;
    `distance`, optional `distance2`/`distance3` per corner edge); `offset_face`
    offsets the adjacent faces inward by `distance` (see chamfer_ext).
    """
    mode = str(ctx.command.params.get("mode", "equal")).strip().lower().replace("-", "_")
    unused = [key for key in ("distance2", "distance3", "angle", "flip", "vertices")
              if ctx.command.params.get(key) not in (None, False, [], ()) and key not in _CHAMFER_SIZES.get(mode, ())]
    if unused and mode in _CHAMFER_MODES:
        raise input_error(GeometryError(f"Chamfer: mode {mode} does not use {', '.join(unused)}. Leave them out or "
                                        f"choose another mode."))
    if mode == "equal":
        _blend(ctx, "Part::Chamfer", "Chamfer", "distance")
    elif mode == "two_distances":
        _blend(ctx, "Part::Chamfer", "Chamfer", "distance", "distance2")
    elif mode == "distance_angle":
        _chamfer_distance_angle(ctx)
    elif mode == "vertex":
        _chamfer_vertex(ctx)
    elif mode == "offset_face":
        _chamfer_offset_face(ctx)
    else:
        raise GeometryError(f"CAD.CHAMFER: unknown mode {mode!r}; supported: {list(_CHAMFER_MODES)}")


def _chamfer_vertex(ctx: HandlerContext) -> None:
    from .chamfer_ext import ChamferExtError, VertexChamferFeature, vertex_chamfer  # noqa: PLC0415

    doc = _doc(ctx)
    base = _object(ctx, str(_require(ctx, "base")))
    params = ctx.command.params
    picks = params.get("vertices")
    if not picks:
        raise GeometryError("CAD.CHAMFER: mode vertex needs vertices=[n, ...] (1-based vertex indices of "
                            f"{base.Name}, which has {len(base.Shape.Vertexes)})")
    shape = base.Shape
    for index in picks:
        if not 1 <= int(index) <= len(shape.Vertexes):
            raise GeometryError(f"CAD.CHAMFER: vertex {index} does not exist; {base.Name} has "
                                f"{len(shape.Vertexes)} vertices (1-based)")
    distances = [to_mm(_require(ctx, "distance"))]
    for key in ("distance2", "distance3"):
        if params.get(key) is not None:
            distances.append(to_mm(params[key]))
    if any(d <= 0 for d in distances):
        raise GeometryError("CAD.CHAMFER: chamfer distances must be positive")
    vertices = [shape.Vertexes[int(i) - 1] for i in picks]
    try:
        _result, removed = vertex_chamfer(shape, vertices, distances)
    except ChamferExtError as exc:
        raise GeometryError(f"CAD.CHAMFER: {exc}") from exc
    if removed <= 1e-9:
        raise GeometryError(f"CAD.CHAMFER: the vertex chamfer removed no material from {base.Name}")
    inverse = base.Placement.inverse()
    obj = doc.addObject("Part::FeaturePython", params.get("name", "VertexChamfer"))
    VertexChamferFeature.setup(obj, base, [inverse.multVec(v.Point) for v in vertices], distances)
    try:
        _recompute(ctx, obj)
    except GeometryError as exc:
        raise GeometryError(f"{exc} Try a smaller distance.") from exc
    _record(ctx, obj)
    try:
        base.Visibility = False
    except Exception:  # noqa: BLE001
        pass
    ctx.modified.append(EntityRef("object", base.Name))


def _chamfer_offset_face(ctx: HandlerContext) -> None:
    from .chamfer_ext import ChamferExtError, offset_face_legs  # noqa: PLC0415

    doc = _doc(ctx)
    base = _object(ctx, str(_require(ctx, "base")))
    offset = to_mm(_require(ctx, "distance"))
    if offset <= 0:
        raise GeometryError("CAD.CHAMFER: the offset distance must be positive")
    indices = _edge_indices(ctx, base)
    try:
        legs = offset_face_legs(base.Shape, indices, offset)
    except ChamferExtError as exc:
        raise GeometryError(f"CAD.CHAMFER: {exc}") from exc
    obj = doc.addObject("Part::Chamfer", ctx.command.params.get("name", "Chamfer"))
    obj.Base = base
    obj.Edges = [(i, leg, leg) for i, leg in zip(indices, legs)]
    obj.addProperty("App::PropertyLength", "OffsetFaceDistance", "Chamfer",
                    "Offset-face chamfer: how far the adjacent faces are offset inward")
    obj.OffsetFaceDistance = offset
    obj.setEditorMode("OffsetFaceDistance", 1)  # BUG-4823: a record; the legs in Edges are the size
    try:
        _recompute(ctx, obj)
    except GeometryError as exc:
        raise GeometryError(f"{exc} Try a smaller offset or fewer edges. "
                            f"{_blend_diagnosis(base.Shape, 'Part::Chamfer', indices, max(legs), max(legs), 'offset', shown=offset / max(legs))}"
                            ) from exc
    _record(ctx, obj)
    try:
        base.Visibility = False
    except Exception:  # noqa: BLE001
        pass
    ctx.modified.append(EntityRef("object", base.Name))
    ctx.warnings.append(
        f"CAD.CHAMFER: offset-face legs {', '.join(f'{leg:.4g}' for leg in legs)} mm were derived from the "
        f"{offset:g} mm offset and each edge's included angle when the chamfer was made; they do not re-derive "
        f"if the base's angles change.")


def _chamfer_distance_angle(ctx: HandlerContext) -> None:
    from . import partdesign  # noqa: PLC0415

    doc = _doc(ctx)
    base = _object(ctx, str(_require(ctx, "base")))
    distance = to_mm(_require(ctx, "distance"))
    angle = to_deg(_require(ctx, "angle"))
    if not 0.0 < angle < 90.0:
        raise GeometryError(f"CAD.CHAMFER: angle must be between 0 and 90 degrees, got {angle:g}")
    indices = _edge_indices(ctx, base)

    known = {o.Name for o in doc.Objects}
    body = partdesign.body_for(ctx, profile=None, base=base)
    tip = body.Tip
    if base not in (body, tip, body.BaseFeature):
        raise GeometryError(
            f"CAD.CHAMFER: {base.Name} is not the tip of {body.Name}; chamfer the Body "
            f"({tip.Name if tip else 'empty'}) so edge numbers refer to its current shape"
        )
    before = body.Shape.Volume
    obj = doc.addObject("PartDesign::Chamfer", ctx.command.params.get("name", "Chamfer"))
    body.addObject(obj)
    obj.Base = (tip, [f"Edge{i}" for i in indices])
    obj.ChamferType = "Distance and Angle"
    obj.Size = distance
    obj.Angle = angle
    obj.FlipDirection = bool(ctx.command.params.get("flip", False))
    try:
        _recompute(ctx, obj)
    except GeometryError as exc:
        raise GeometryError(f"{exc} Try a smaller distance or angle, or select fewer edges.") from exc
    if body.Shape.Volume >= before - 1e-9:
        raise GeometryError(f"CAD.CHAMFER: {obj.Name} removed no material from {body.Name}")
    _record(ctx, obj)
    if body.Name in known:
        ctx.modified.append(EntityRef("object", body.Name))
    else:
        _record(ctx, body)


# ------------------------------------------------- material accounting (3.8)


def _material_mm3(shape) -> float:
    """How much material a shape holds, in mm3.

    |Volume|, never the signed number OCCT reports. A solid whose faces point
    inward has a NEGATIVE volume, and a prep guard that differenced the signed
    values once read an orientation flip -- which moves no material at all --
    as a change of twice the part. 3.8 is about the material that is present,
    so ask for material and nothing else.

    Zero for a shape with no solids: a shell has a surface, not a volume, and
    subtracting its "volume" from a solid's would report the whole part.
    """
    if not shape.Solids:
        return 0.0
    return abs(float(shape.Volume))


def _report_material_moved(
    ctx: HandlerContext,
    *,
    operation: str,
    base,
    before,
    after,
    created: list[str],
) -> None:
    """Emit the 3.8 receipt for an operation that deliberately moves material.

    CAD.FILLET.VARIABLE and CAD.DRAFT both change the volume of the part on
    purpose: that is what the user asked for. 3.8 does not forbid moving
    geometry, it forbids moving it *silently*, so the deviation is reported
    here whether or not anyone reads it.

    The tolerance is UNBOUNDED, and that is a deliberate difference from the
    repair operations in `foamcad.prep`. A repair has a budget because it is
    supposed to preserve the designed shape; a design operation's deviation IS
    the intent, and policing a 7 mm fillet against a 0.01 mm healing budget
    would refuse the operation for doing exactly what it was asked to do. The
    record therefore reports and does not police.

    Deviation is measured from the material moved, not from vertex travel.
    `prep._deviation` walks vertex-to-shape distance, which is structurally
    blind here: a fillet and an inward draft both leave every new vertex
    inside the original solid, where `distToShape` is 0 by definition -- the
    same blind spot prep documents for a filled void, seen from the other
    side. The characteristic length (cube root) keeps the figure in mm and
    comparable with the budgets used elsewhere.
    """
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415
    from ..prep.policy import (  # noqa: PLC0415
        OperationRecord,
        RepairPolicy,
        Tolerance,
        TopologyDelta,
    )

    moved = round(abs(_material_mm3(after) - _material_mm3(before)), 9)
    topology = TopologyDelta(
        faces_before=len(before.Faces),
        faces_after=len(after.Faces),
        edges_before=len(before.Edges),
        edges_after=len(after.Edges),
        solids_before=len(before.Solids),
        solids_after=len(after.Solids),
    )
    record = OperationRecord(
        operation=operation,
        input_revision=str(ctx.revision.rev_id),
        entities=[base.Name],
        tolerance=Tolerance(policy=RepairPolicy.UNBOUNDED),
        changed_entity_count=abs(topology.faces_changed),
        max_deviation_mm=round(moved ** (1.0 / 3.0), 9) if moved > 0.0 else 0.0,
        topology=topology,
        created=list(created),
        # Signed, as OCCT reports it, so the receipt does not hide an
        # orientation the reader may want to see. The *deviation* above is the
        # one derived from |Volume|.
        volume_before_mm3=round(float(before.Volume), 9) if before.Solids else None,
        volume_after_mm3=round(float(after.Volume), 9) if after.Solids else None,
        validation="valid" if valid_in_own_frame(after) else "invalid",
    )
    record.warnings.append(
        # BUG-4182: user words only; the spec clause and the characteristic length stay in the record
        f"{operation} moved {moved:.6g} mm3 of material on {base.Name}."
    )
    if topology.changed:
        record.warnings.append(
            f"{operation} changed the topology: {topology.describe()}. "  # D-B050-3: what changed
            f"Any named region on the affected "
            f"faces needs review."
        )

    ctx.artifacts.append(
        OperationArtifact(kind="operation_record", payload=record.to_dict())
    )
    for warning in record.warnings:
        ctx.warnings.append(warning)


# --------------------------------------------------------- variable fillet


def _fillet_stations(ctx: HandlerContext, start_mm: float, end_mm: float):
    """SM-61: ``[(fraction of edge length, radius mm), ...]`` from 0 to 1, with
    the caller's `stations` ({at, radius}) between radius_start and
    radius_end; None when there are none."""
    raw = ctx.command.params.get("stations")
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple)) or not raw:
        raise GeometryError("CAD.FILLET.VARIABLE: stations must be a non-empty list of {at, radius}")
    out = [(0.0, start_mm)]
    for i, station in enumerate(raw):
        if not isinstance(station, dict) or set(station) != {"at", "radius"}:
            raise GeometryError(
                f"CAD.FILLET.VARIABLE: stations[{i}] must be {{at, radius}}, got {station!r}")
        at, radius = float(station["at"]), to_mm(station["radius"])
        if not out[-1][0] < at < 1.0:
            raise GeometryError(
                f"CAD.FILLET.VARIABLE: stations[{i}].at is {at:g}; stations lie strictly between "
                f"0 (the edge's start) and 1 (its end), in increasing order")
        if radius <= 0.0:
            raise GeometryError(
                f"CAD.FILLET.VARIABLE: stations[{i}].radius must be greater than zero, got {radius:g} mm")
        out.append((at, radius))
    return out + [(1.0, end_mm)]


def fillet_variable(ctx: HandlerContext) -> None:
    """CAD.FILLET.VARIABLE (6.4): a blend whose radius runs start -> end,
    or through `stations` between them (SM-61, `variable_fillet.py`).

    `Part::Fillet` already stores a per-edge `(index, r1, r2)` triple; CAD.FILLET
    simply fills both slots with the same number. So the kernel call is a short
    step from the constant blend. The honesty around it is not.

    Artifact 1 records this row's known limitation as "OCCT support uneven",
    and it is exactly that. OCCT builds the variable blend as an evolved
    surface, and its removed volume is NOT the integral of the constant-radius
    corner rule over a linear r(z): for a 3 -> 7 mm blend on the four vertical
    edges of a 40x40x60 box the kernel yields 94626.738 mm3 where that integral
    predicts 94643.716, seventeen cubic millimetres apart. The corpus therefore
    certifies what IS derivable from the construction -- topology, bounding
    box, mirror symmetry, and closed-form volume BOUNDS -- and records the
    volume itself as uncertified with that reason, rather than promoting the
    kernel's own answer to a golden. 3.10: a number read back from the
    implementation under test certifies nothing, and dressing one up as a
    golden would be worse than leaving the property open.

    The unevenness also shows on the input side: OCCT accepts blends here that
    it refuses one millimetre later, so the failure is reported as a refusal
    with the matrix's declared fallback rather than as a shrug.
    """
    doc = _doc(ctx)
    base = _object(ctx, str(_require(ctx, "base")))
    start_mm = to_mm(_require(ctx, "radius_start"))
    end_mm = to_mm(_require(ctx, "radius_end"))

    # A zero or negative radius is not a small fillet, it is an absent one.
    # OCCT will happily build the r=0 end as a degenerate seam and hand back a
    # solid that looks filleted, which is precisely the plausible-looking
    # result 3.10 exists to prevent.
    for label, value in (("radius_start", start_mm), ("radius_end", end_mm)):
        if value <= 0.0:
            raise GeometryError(
                f"CAD.FILLET.VARIABLE: {label} must be greater than zero, got "
                f"{value:g} mm. A zero-radius end is a degenerate seam, not a "
                f"blend; use CAD.FILLET if no variation is wanted."
            )

    stations = _fillet_stations(ctx, start_mm, end_mm)
    radii = [r for _, r in stations] if stations else [start_mm, end_mm]

    # Equal radii are a constant fillet wearing this operation's name. Refusing
    # keeps the two rows honest about which one ran -- and "constant fillet" is
    # literally this row's declared fallback in artifact 1.
    if max(radii) - min(radii) <= 1e-9:
        raise GeometryError(
            f"CAD.FILLET.VARIABLE: radius_start, radius_end and every station "
            f"are {start_mm:g} mm, which is a constant blend, not a variable one. "
            f"Use CAD.FILLET (this row's declared fallback) so the operation "
            f"journal records what actually ran."
        )

    indices = _edge_indices(ctx, base)
    before = base.Shape

    if stations is None:
        obj = doc.addObject("Part::Fillet", ctx.command.params.get("name", "VariableFillet"))
        obj.Base = base
        obj.Edges = [(i, start_mm, end_mm) for i in indices]
    else:
        from .variable_fillet import VariableFillet  # noqa: PLC0415

        obj = doc.addObject("Part::FeaturePython", ctx.command.params.get("name", "VariableFillet"))
        VariableFillet.setup(obj, base, indices, stations)
        if getattr(obj, "ViewObject", None) is not None:
            obj.ViewObject.Proxy = 0

    try:
        _recompute(ctx, obj)
    except GeometryError as exc:
        raise GeometryError(
            f"{exc} OCCT's support for variable blends is uneven: it refuses "
            f"radii that the constant blend accepts on the same edges. Try a "
            f"smaller radius_start/radius_end, select fewer edges, or fall "
            f"back to CAD.FILLET at a constant radius."
        ) from exc

    # A refusal that arrives as a null shape rather than an Invalid state would
    # otherwise commit an empty feature -- the silent failure 3.10 forbids.
    shape = obj.Shape
    if shape.isNull() or not shape.Solids:
        raise GeometryError(
            f"CAD.FILLET.VARIABLE: {obj.Name} produced no solid for a "
            f"{start_mm:g} -> {end_mm:g} mm blend on {len(indices)} edge(s) of "
            f"{base.Name}. OCCT's support for variable blends is uneven; try a "
            f"smaller radius or CAD.FILLET at a constant radius. The previous "
            f"revision is preserved."
        )

    _record(ctx, obj)
    try:
        base.Visibility = False
    except Exception:
        pass
    ctx.modified.append(EntityRef("object", base.Name))
    _report_material_moved(
        ctx,
        operation="CAD.FILLET.VARIABLE",
        base=base,
        before=before,
        after=shape,
        created=[obj.Name],
    )


# ---------------------------------------------------------------- draft/taper


def _planar_face(base, index: int, *, what: str):
    """Return face `index` (1-based), refusing anything that is not planar.

    A draft is defined by rotating a face about its trace on a PLANE. Handing
    OCCT a cylindrical neutral face gets a null shape and no explanation, so
    the refusal is made here where it can say which face and why.
    """
    faces = base.Shape.Faces
    if not 1 <= index <= len(faces):
        raise GeometryError(
            f"CAD.DRAFT: {what} face {index} does not exist; {base.Name} has "
            f"{len(faces)} faces (1-based)"
        )
    face = faces[index - 1]
    surface = type(getattr(face, "Surface", None)).__name__
    if surface != "Plane":
        raise GeometryError(
            f"CAD.DRAFT: {what} Face{index} of {base.Name} is a {surface}, not "
            f"a plane. A draft angle is measured from a neutral PLANE and "
            f"about a planar face's trace on it; a curved reference has no "
            f"such trace. Select a planar face."
        )
    return face


def _same_face(a, b) -> bool:
    """Whether two faces are the same face, by area and centroid.

    Used to prove that face N of the PartDesign wrapper is face N of the solid
    the caller picked from. Comparing the measured geometry rather than
    trusting index order matters: if the orders ever diverged, the draft would
    silently taper a face nobody selected, which is the §3.8 failure exactly.
    """
    if abs(a.Area - b.Area) > 1e-7:
        return False
    ca, cb = a.CenterOfMass, b.CenterOfMass
    return max(abs(ca.x - cb.x), abs(ca.y - cb.y), abs(ca.z - cb.z)) <= 1e-7


def _body_local(shape, body=None):
    """``shape`` in its Body's frame: a copy, with ``body``'s Placement taken off when it is the Body's own shape."""
    out = shape.copy()
    if body is not None:
        out.Placement = body.Placement.inverse().multiply(out.Placement)
    return out


def _match_face(shape, ref, tol=1e-5):
    """1-based index of the face of ``shape`` that is ``ref`` (same centroid and area), else None."""
    found = None
    for index, face in enumerate(shape.Faces, 1):
        if ((face.CenterOfMass - ref.CenterOfMass).Length <= tol
                and abs(face.Area - ref.Area) <= max(tol, 1e-7 * ref.Area)):
            if found is not None:
                return None
            found = index
    return found


def _match_plane(shape, ref, tol=1e-6):
    """1-based index of the planar face of ``shape`` on ``ref``'s plane (nearest centroid if several), else None.

    A neutral face keeps its plane when an earlier draft group trims its outline.
    """
    normal = ref.normalAt(0, 0)
    offset = ref.CenterOfMass.dot(normal)
    best = None
    for index, face in enumerate(shape.Faces, 1):
        if type(face.Surface).__name__ != "Plane":
            continue
        n = face.normalAt(0, 0)
        if abs(abs(n.dot(normal)) - 1.0) > tol or abs(face.CenterOfMass.dot(normal) - offset) > 1e-5:
            continue
        gap = (face.CenterOfMass - ref.CenterOfMass).Length
        if best is None or gap < best[0]:
            best = (gap, index)
    return best[1] if best else None


def _draft_groups(ctx: HandlerContext, base, indices, neutral_index):
    """The draft groups of CAD.DRAFT: dicts {faces, neutral (face index) | plane (point, normal), reversed}.

    ``draft_mode`` neutral: one group about ``neutral_face`` (or, if that is not planar, a plane
    through its centre square to ``pull_direction``).  parting_line: faces above/below a parting
    plane (``parting_height`` along ``pull_direction``, else ``neutral_face``) taper away from it
    in opposite senses.  step: ``steps`` = [{faces, neutral_face}], each about its own neutral
    face.  ``propagation`` grows every group's faces first.
    """
    from .draft_ext import DRAFT_MODES, DraftExtError, propagate, pull_vector, split_by_parting  # noqa: PLC0415

    params = ctx.command.params
    outward = bool(params.get("outward", False))
    mode = str(params.get("draft_mode", "neutral")).lower()
    if mode not in DRAFT_MODES:
        raise GeometryError(f"CAD.DRAFT: unknown draft_mode {mode!r}; supported: {', '.join(DRAFT_MODES)}")
    propagation = params.get("propagation", "none")
    shape = base.Shape
    try:
        pull = pull_vector(params["pull_direction"]) if params.get("pull_direction") is not None else None
        if mode == "step":
            steps = params.get("steps") or ()
            if not steps:
                raise GeometryError("CAD.DRAFT: draft_mode step needs steps=[{faces, neutral_face}, ...]")
            groups = []
            for step in steps:
                n = int(step["neutral_face"])
                _planar_face(base, n, what="neutral plane")
                faces = [int(f) for f in step["faces"]]
                if n in faces:
                    raise GeometryError(f"CAD.DRAFT: Face{n} is both the neutral plane and a face to taper in the same step")
                npull = shape.Faces[n - 1].normalAt(0, 0)
                groups.append({"faces": propagate(shape, faces, propagation, npull, exclude={n}),
                               "neutral": n, "reversed": outward})
            return groups
        if mode == "parting_line":
            if pull is None:
                if neutral_index is None:
                    raise GeometryError("CAD.DRAFT: a parting-line draft needs pull_direction (or a planar neutral_face to take it from)")
                _planar_face(base, neutral_index, what="neutral plane")
                pull = shape.Faces[neutral_index - 1].normalAt(0, 0)
            if params.get("parting_height") is not None:
                height = to_mm(params["parting_height"])
            elif neutral_index is not None:
                _planar_face(base, neutral_index, what="neutral plane")
                height = shape.Faces[neutral_index - 1].CenterOfMass.dot(pull)
            else:
                raise GeometryError("CAD.DRAFT: a parting-line draft needs parting_height (mm along the pull) or a planar neutral_face on the parting plane")
            faces = propagate(shape, indices, propagation, pull, exclude={neutral_index} if neutral_index else ())
            above, below = split_by_parting(shape, faces, pull, height)
            point = pull * height
            groups = []
            if above:
                groups.append({"faces": above, "plane": (point, pull), "reversed": outward})
            if below:
                groups.append({"faces": below, "plane": (point, pull), "reversed": not outward})
            return groups
        if neutral_index is None:
            raise GeometryError("CAD.DRAFT: neutral_face is required (the face whose section keeps its size)")
        neutral = shape.Faces[neutral_index - 1] if 1 <= neutral_index <= len(shape.Faces) else None
        group = {"reversed": outward}
        if neutral is not None and type(neutral.Surface).__name__ != "Plane" and pull is not None:
            group["plane"] = (neutral.CenterOfMass, pull)
        else:
            _planar_face(base, neutral_index, what="neutral plane")
            group["neutral"] = neutral_index
            pull = neutral.normalAt(0, 0)
        group["faces"] = propagate(shape, indices, propagation, pull, exclude={neutral_index})
        return [group]
    except DraftExtError as exc:
        raise GeometryError(f"CAD.DRAFT: {exc}") from exc


def _draft_plane(doc, body, point, normal, name):
    """A datum plane in ``body`` through ``point`` (world) square to ``normal``: a neutral plane that is no face."""
    FoamApp = _foamcad()
    plane = doc.addObject("PartDesign::Plane", name)
    body.addObject(plane)
    plane.MapMode = "Deactivated"
    local = body.Placement.inverse()
    plane.Placement = FoamApp.Placement(
        local.multVec(point), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), local.Rotation.multVec(normal)))
    doc.recompute()
    return plane


def _draft_part_solid(ctx: HandlerContext, doc, base, groups, angle_deg, indices, neutral_index, before) -> None:
    """CAD.DRAFT of a plain Part solid: one parametric ``Part::FeaturePython`` per group, no Body.

    Each group tapers the previous result through ``TopoShape.makeDraft`` (BRepOffsetAPI_DraftAngle);
    the feature keeps Angle / Reversed editable (see `draft_ext.PartDraftFeature`). Faces of later
    groups are re-found on the previous result by centroid and area, as the Body path does.
    """
    from .draft_ext import DraftExtError, PartDraftFeature  # noqa: PLC0415

    params = ctx.command.params
    base_name = params.get("name", "Draft")
    refs = {i: base.Shape.Faces[i - 1] for i in
            {i for g in groups for i in g["faces"]} | {g["neutral"] for g in groups if "neutral" in g}}
    features, current = [], base
    for number, group in enumerate(groups, 1):
        shape = current.Shape
        picked = [_match_face(shape, refs[i]) for i in group["faces"]]
        if None in picked:
            lost = [group["faces"][k] for k, v in enumerate(picked) if v is None]
            raise GeometryError(
                f"CAD.DRAFT: after the previous draft group Face{lost} can no longer be "
                f"identified; draft them in separate operations")
        if "neutral" in group:
            neutral = (_match_face(shape, refs[group["neutral"]])
                       or _match_plane(shape, refs[group["neutral"]]))
            if neutral is None:
                raise GeometryError(f"CAD.DRAFT: the neutral Face{group['neutral']} changed under an earlier group")
            plane = shape.Faces[neutral - 1].Surface
            point, normal = plane.Position, plane.Axis
        else:
            point, normal = group["plane"]
        obj = doc.addObject("Part::FeaturePython", base_name if len(groups) == 1 else f"{base_name}{number}")
        PartDraftFeature.setup(obj, current, [shape.Faces[i - 1] for i in picked], point, normal,
                               angle_deg, group["reversed"])
        features.append(obj)
        try:
            _recompute(ctx, obj)
        except GeometryError as exc:
            raise GeometryError(
                f"{exc} A draft fails when the taper closes the section before it "
                f"reaches the end of the part, or when the neutral plane does not "
                f"meet every drafted face. Try a smaller angle, a different "
                f"neutral face, or fewer faces."
            ) from exc
        current.Visibility = False
        current = obj
    shape = current.Shape
    if shape.isNull() or not shape.Solids:
        raise GeometryError(
            f"CAD.DRAFT: a {angle_deg:g} degree taper of {len(indices)} "
            f"face(s) of {base.Name} about Face{neutral_index} produced no "
            f"solid. The previous revision is preserved."
        )
    for made in features:
        _record(ctx, made)
    ctx.modified.append(EntityRef("object", base.Name))
    _report_material_moved(
        ctx,
        operation="CAD.DRAFT",
        base=base,
        before=before,
        after=shape,
        created=[o.Name for o in features],
    )


def draft(ctx: HandlerContext) -> None:
    """CAD.DRAFT (6.4): taper faces about a neutral plane.

    Mould and casting geometry needs a pull direction; this is the operation
    that gives it one. It stays parametric, which is what the row's
    `parameterized=required` asks for. A plain Part solid is drafted by a
    `Part::FeaturePython` over `TopoShape.makeDraft` (BRepOffsetAPI_DraftAngle,
    see `draft_ext.PartDraftFeature`) with Angle / Reversed editable and no Body;
    a base already in a Body (the Body or its tip) is drafted there by
    `PartDesign::Draft`, which refuses to run outside one.

    Artifact 1 records this row's known limitation as "Neutral-plane selection
    sensitive", and the sensitivity is the whole difficulty of the operation:
    the neutral plane fixes where the part keeps its designed size, so picking
    the wrong face produces a solid that is valid, plausible, and the wrong
    size everywhere. The handler therefore refuses a non-planar neutral face,
    refuses a neutral face that is also being drafted, and proves that the face
    indices it hands the kernel are the faces the caller selected -- rather
    than letting any of those three become a quiet wrong answer.

    FT-10 options: ``draft_mode`` parting_line / step, ``propagation`` tangent /
    all, ``pull_direction`` (a non-planar neutral face drafts about a plane
    through its centre) -- see `_draft_groups`.
    """
    from . import partdesign  # noqa: PLC0415

    doc = _doc(ctx)
    base = _object(ctx, str(_require(ctx, "base")))
    angle_deg = to_deg(_require(ctx, "angle"))
    params = ctx.command.params
    mode = str(params.get("draft_mode", "neutral")).lower()

    faces = params.get("faces", ())
    if not faces and mode != "step":
        raise GeometryError(
            f"CAD.DRAFT requires at least one face to taper. Pass "
            f"faces=[n, ...] (1-based face indices); {base.Name} has "
            f"{len(base.Shape.Faces)} faces."
        )
    indices = [int(f) for f in faces]
    neutral_index = int(params["neutral_face"]) if params.get("neutral_face") is not None else None
    if neutral_index is None and mode == "neutral":
        _require(ctx, "neutral_face")

    # 0 is a no-op dressed as an operation, and >= 90 degrees folds the face
    # through its own trace. Both are refused rather than handed to OCCT,
    # which answers the first with an unchanged shape and the second with a
    # null one.
    if not 0.0 < angle_deg < 90.0:
        raise GeometryError(
            f"CAD.DRAFT: angle must be greater than 0 and less than 90 "
            f"degrees, got {angle_deg:g}. A zero angle changes nothing and a "
            f"right angle folds the face through its own neutral trace."
        )

    if neutral_index is not None and neutral_index in indices:
        raise GeometryError(
            f"CAD.DRAFT: Face{neutral_index} of {base.Name} is both the "
            f"neutral plane and a face to taper. The neutral plane is the "
            f"section that keeps its designed size, so it cannot also be the "
            f"section that moves."
        )

    curved_neutral = False
    if mode == "neutral":
        n_face = base.Shape.Faces[neutral_index - 1] if 1 <= neutral_index <= len(base.Shape.Faces) else None
        curved_neutral = (n_face is not None and type(n_face.Surface).__name__ != "Plane"
                          and params.get("pull_direction") is not None)
        if not curved_neutral:
            _planar_face(base, neutral_index, what="neutral plane")
    for index in indices:
        face = base.Shape.Faces[index - 1] if 1 <= index <= len(base.Shape.Faces) else None
        if face is not None and type(face.Surface).__name__ in ("Cylinder", "Cone"):
            continue  # OCCT drafts planes, cylinders and cones
        _planar_face(base, index, what="drafted")
    if mode == "neutral" and not curved_neutral:
        neutral_normal = base.Shape.Faces[neutral_index - 1].normalAt(0, 0)
        for index in indices:
            drafted = base.Shape.Faces[index - 1]
            if (type(drafted.Surface).__name__ == "Plane"
                    and abs(drafted.normalAt(0, 0).dot(neutral_normal)) > 0.999):
                raise GeometryError(
                    f"CAD.DRAFT: the neutral plane Face{neutral_index} is parallel "
                    f"to the drafted Face{index}, so there is no pull direction to "
                    f"taper along. Pick a neutral face across the drafted faces, "
                    f"such as the bottom of the part."
                )

    groups = _draft_groups(ctx, base, indices, neutral_index)
    before = base.Shape

    # PartDesign::Draft resolves its links against a Body, and a link reaching
    # outside that Body is reported out-of-scope. A plain solid is adopted as the
    # Body's BaseFeature and the draft references the resulting tip, which is
    # the same solid seen from inside the container; a base already in a Body
    # is drafted there, at its tip.
    existing = partdesign._body_of(base)
    if existing is not None and base is not existing and base.getParentGeoFeatureGroup() is not existing:
        existing = None  # a solid merely adopted as another Body's base feature is still a plain solid
    if existing is None:
        _draft_part_solid(ctx, doc, base, groups, angle_deg, indices, neutral_index, before)
        return
    body = existing
    if base not in (body, body.Tip):
        raise GeometryError(
            f"CAD.DRAFT: {base.Name} is not the tip of {body.Name}; draft the Body "
            f"({body.Tip.Name if body.Tip else 'empty'}) so face numbers refer to its current shape")
    tip = body.Tip
    if tip is None or tip.Shape.isNull():
        raise GeometryError(
            f"CAD.DRAFT: {base.Name} could not be adopted into a "
            f"PartDesign::Body, which PartDesign::Draft requires in order to "
            f"execute. The previous revision is preserved."
        )

    # Prove the wrapper preserved face order before naming faces on it. An
    # index that means a different face inside the Body than outside would
    # taper geometry the caller never selected. Both are compared in the Body's
    # frame (BUG-3930): a feature's shape is Body-local and carries its own
    # Placement (a Pad's is its sketch's); the Body's shape adds the Body's.
    local = _body_local(base.Shape, body if base is body else None)
    tip_local = tip.Shape
    every = {i for g in groups for i in g["faces"]} | {g["neutral"] for g in groups if "neutral" in g}
    for index in every:
        if not _same_face(tip_local.Faces[index - 1], local.Faces[index - 1]):
            raise GeometryError(
                f"CAD.DRAFT: Face{index} of the PartDesign wrapper around "
                f"{base.Name} is not the face the caller selected (area or "
                f"centroid differ). Refusing rather than tapering an "
                f"unselected face."
            )
    refs = {i: tip_local.Faces[i - 1] for i in every}

    features, planes = [], []
    base_name = params.get("name", "Draft")
    for number, group in enumerate(groups, 1):
        current = body.Tip
        current_local = current.Shape
        picked = [_match_face(current_local, refs[i]) for i in group["faces"]]
        if None in picked:
            lost = [group["faces"][k] for k, v in enumerate(picked) if v is None]
            raise GeometryError(
                f"CAD.DRAFT: after the previous draft group Face{lost} can no longer be "
                f"identified; draft them in separate operations")
        obj = doc.addObject("PartDesign::Draft", base_name if len(groups) == 1 else f"{base_name}{number}")
        body.addObject(obj)
        obj.Base = (current, [f"Face{i}" for i in picked])
        if "neutral" in group:
            neutral = _match_face(current_local, refs[group["neutral"]]) or _match_plane(current_local, refs[group["neutral"]])
            if neutral is None:
                raise GeometryError(f"CAD.DRAFT: the neutral Face{group['neutral']} changed under an earlier group")
            obj.NeutralPlane = (current, [f"Face{neutral}"])
        else:
            point, normal = group["plane"]
            plane = _draft_plane(doc, body, point, normal, f"{base_name}Plane")
            planes.append(plane)
            obj.NeutralPlane = (plane, [""])
        obj.Angle = angle_deg
        # Which side the taper opens towards. `outward` is the caller's word for
        # it because "reversed" only means anything once you already know OCCT's
        # default; outward=False narrows the part away from the neutral plane,
        # which is the mould-release case.
        obj.Reversed = bool(group["reversed"])
        # BUG-3930: PartDesign::Draft maps its neutral plane into the base shape's frame through its own
        # Placement, which it copies from the base feature only after that mapping. A new Draft still has the
        # identity, so the plane lay off by the base's Placement (100 mm on K03_r90: the volume grew).
        obj.Placement = current.Placement
        features.append(obj)
        try:
            _recompute(ctx, obj)
        except GeometryError as exc:
            raise GeometryError(
                f"{exc} A draft fails when the taper closes the section before it "
                f"reaches the end of the part, or when the neutral plane does not "
                f"meet every drafted face. Try a smaller angle, a different "
                f"neutral face, or fewer faces."
            ) from exc
        body.Tip = obj
        doc.recompute()

    obj = features[-1]
    # Back to world coordinates, where `before` was measured.
    shape = obj.Shape.copy()
    shape.Placement = body.Placement.multiply(shape.Placement)
    if shape.isNull() or not shape.Solids:
        raise GeometryError(
            f"CAD.DRAFT: a {angle_deg:g} degree taper of {len(indices)} "
            f"face(s) of {base.Name} about Face{neutral_index} produced no "
            f"solid. The taper likely closes the section before the end of the "
            f"part; try a smaller angle or a different neutral plane. The "
            f"previous revision is preserved."
        )

    for made in (*planes, *features):
        _record(ctx, made)
    ctx.modified.append(EntityRef("object", base.Name))
    _report_material_moved(
        ctx,
        operation="CAD.DRAFT",
        base=base,
        before=before,
        after=shape,
        created=[o.Name for o in (*features, *planes)],
    )


# -------------------------------------------------------------------- datums


def create_datum(ctx: HandlerContext) -> None:
    """CAD.DATUM.CREATE (6.3, IA-A-10).

    kind plane, axis, point or lcs. Always a datum: a PartDesign datum in a Body,
    a Part datum outside one (see `partdesign.datum`). A plane with no reference
    is a Part::DatumPlane, never a Part::Plane surface (datum-tool audit D1).
    The legacy support=/support_face=/support_ref= is converted to reference=.
    """
    doc = _doc(ctx)
    FoamApp = _foamcad()
    kind = str(ctx.command.params.get("kind", "plane")).lower()
    kind = {"line": "axis", "coordinate_system": "lcs"}.get(kind, kind)
    if kind not in DATUM_KINDS:
        raise GeometryError(
            f"datum kind {kind!r} is not supported; supported: plane, axis, point, lcs"
        )

    params = ctx.command.params
    legacy = kind == "plane" and (params.get("support") is not None
                                  or params.get("support_ref") is not None)
    if kind == "plane" and params.get("position") is not None and legacy:
        # BUG-3440: position= with offset= is a placed plane shifted along its normal (the Datum panel's World
        # plane Offset); only the legacy support= path cannot take a position.
        raise GeometryError("Pass position= or support=, not both")
    if legacy:
        # The legacy support= path is a reference= to a face, or to a whole datum plane.
        if params.get("reference") is not None:
            raise GeometryError("CAD.DATUM.CREATE: pass reference= or support=, not both")
        base, index = _sketch_support(ctx)
        if "plane" in params:
            raise GeometryError("Choose either a base plane or a support face")
        params = dict(params, reference=base.Name if index is None else f"{base.Name}.Face{index}")
    from . import partdesign  # noqa: PLC0415

    # BUG-2829: context_host / assembly are checked as on CAD.SKETCH.CREATE (AS-10), and are not a placement.
    host = params.get("context_host")
    if params.get("assembly") is not None and not host:
        raise GeometryError("CAD.DATUM.CREATE: assembly= names the assembly holding context_host; pass "
                            "context_host= with it, or leave both out")
    if host:
        from .context_edit import check_support_in_host  # noqa: PLC0415
        refs = params.get("reference")
        refs = [] if refs is None else [refs] if isinstance(refs, str) else list(refs)
        for ref in refs or [None]:
            check_support_in_host(ctx, None if ref is None else _object(ctx, str(ref).partition(".")[0]), host)
    if not any(params.get(k) is not None for k in ("reference", "position", "plane", "offset", "axis", "rotation",
                                                    "mode", "body")):
        # BUG-1904: a datum with no reference and no position has no defined place; ask for one.
        raise GeometryError(
            f"CAD.DATUM.CREATE: no reference and no position were given for the {kind}, so there is nowhere to "
            "put it. Pass reference= (e.g. 'Body.Face3') to attach it, or position=[x, y, z] to place it free; "
            "nothing was changed.")
    obj = partdesign.datum(ctx, kind, params)
    # 16.4: construction geometry must not reach the mesher by accident.
    update_inventory_entry(ctx.revision.body_inventory, obj.Name,
                           {"intent": PublishIntent.CONSTRUCTION_ONLY.value})


def edit_datum(ctx: HandlerContext) -> None:
    """CAD.DATUM.EDIT: move or rotate an existing datum (see `datum_ops.edit_datum`)."""
    from . import datum_ops  # noqa: PLC0415

    datum_ops.edit_datum(ctx)


# --------------------------------------------------------------- measurement


def optimal_bounds(shape, deadline=None):
    """The shape's bounding box, tight rather than merely safe, or None when
    the build cannot compute it (SM-35: the caller then reports the loose box
    and says so).

    `Shape.BoundBox` is a GUARANTEED-enclosing bound, not the smallest one. For
    anything OCCT holds as a rational spline it returns the control polygon's
    extent, which is strictly larger than the geometry: a torus of R=31, r=7
    reports 41.1309 where the true extent is 38, over by exactly 1/cos(pi/8)
    (~8.2%).

    That is defensible for a clash test and wrong for a measurement. 6.7 lists
    "bounding dimensions" as an inspection tool, and an inspection tool that
    over-reports by 8% on a common primitive is reporting the algorithm rather
    than the part.

    `optimalBoundingBox` computes the real extent and is used when the build
    provides it. It is slower, which is the right trade here -- CAD.MEASURE is
    an inspection operation a user invokes deliberately, not a per-command hot
    path (the RG6 signature walk does not go through here). The caller falls
    back to the safe bound when unavailable, since an enclosing box is still true.

    Both flags off (BUG-040): the default useTriangulation=True reads any mesh
    already on the shape, and in the GUI that is the coarse display mesh, so
    the box grew by the display deflection (0.9 mm on a 628 mm fuselage).
    """
    optimal = getattr(shape, "optimalBoundingBox", None)
    if callable(optimal):
        try:
            box = optimal(False, False)
        except Exception:  # noqa: BLE001 - the caller falls back to the guaranteed bound
            return None
        return _clamp_to_trimmed(shape, box, deadline)
    return None


def clamp_box(bounds, points, deflection: float):
    """`bounds` (xmin, ymin, zmin, xmax, ymax, zmax) cut back to the extent of `points` grown by `deflection`.

    Points lie on the shape, so the true box contains their box; a tessellation chord is at most `deflection`
    off the surface, so the true box lies inside their box grown by it. The result is never wider than
    `bounds` and never narrower than the truth.
    """
    lows = [min(p[i] for p in points) - deflection for i in range(3)]
    highs = [max(p[i] for p in points) + deflection for i in range(3)]
    return (*(max(bounds[i], lows[i]) for i in range(3)), *(min(bounds[3 + i], highs[i]) for i in range(3)))


#: BUG-2330: a face whose control net (loose box) spans this many times its tight box is not tessellated.
WILD_NET_RATIO = 4.0
#: BUG-2330: seconds `_clamp_to_trimmed` spends tessellating; the faces left keep the kernel's box.
CLAMP_BUDGET_S = 1.0


def wild_control_net(face) -> bool:
    """BUG-2330: whether the face's control net spreads far beyond the face. A corrected sweep along an
    interpolated spline gave a 299 mm tube a 909-pole net spanning 1957 mm; tessellating it never returned."""
    loose = face.copy(False, False).BoundBox.DiagonalLength
    return loose > WILD_NET_RATIO * max(face.optimalBoundingBox(False, False).DiagonalLength, 1e-9)


def _clamp_to_trimmed(shape, box, deadline=None):
    """BUG-2309: `optimalBoundingBox` without a triangulation bounds each face's whole underlying surface, not
    the part the face keeps, so a spline loft cut by a box kept the loft's uncut extent. For freeform faces the
    box is cut back to a fine tessellation's (see `clamp_box`); analytic shapes are exact and returned as is.
    BUG-2330: face by face within `CLAMP_BUDGET_S`; a face with a wild control net, an analytic face and any
    face left when the budget runs out add the corners of their own kernel box instead.
    BUG-4110: `deadline` (a ``time.perf_counter()`` value) shares one budget across several shapes, so a camera
    fit over every visible object holds the GUI thread ~CLAMP_BUDGET_S in all, not that much per object.
    """
    try:
        from .volume import ANALYTIC  # noqa: PLC0415

        if {type(face.Surface).__name__ for face in shape.Faces} <= ANALYTIC:
            return box
        diagonal = shape.BoundBox.DiagonalLength
        deflection = max(diagonal * 2e-4, 1e-4)
        points = []
        if deadline is None:
            deadline = time.perf_counter() + CLAMP_BUDGET_S
        for face in shape.Faces:
            if (type(face.Surface).__name__ in ANALYTIC or time.perf_counter() > deadline
                    or wild_control_net(face)):
                own = face.optimalBoundingBox(False, False)
                points += [(own.XMin, own.YMin, own.ZMin), (own.XMax, own.YMax, own.ZMax)]
            else:
                points += [(v.x, v.y, v.z) for v in face.copy(False, False).tessellate(deflection)[0]]
        if not points:
            return box
        low_high = clamp_box((box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax), points, deflection)
        if any(low_high[i] > low_high[3 + i] for i in range(3)):
            return box
        return type(box)(*low_high)
    except Exception:  # noqa: BLE001 - the tight box stays what the kernel computed
        return box


def enclosing_bounds(shape):
    """The guaranteed-enclosing (loose) box, read without the shape's mesh.

    BUG-191: once the faces carry a triangulation -- in the GUI, the display
    mesh -- OCCT builds `Shape.BoundBox` from the mesh nodes, which can lie
    inside a curved surface, so the "loose" box stopped enclosing (a bump patch
    lost 0.005 mm under a 0.5 mm mesh). A copy that shares the geometry but not
    the mesh gives the pole-based box again.
    """
    copy = getattr(shape, "copy", None)
    return (copy(False, False) if callable(copy) else shape).BoundBox


def _box_mm(bb) -> dict:
    return {
        "min": [round(bb.XMin, 9), round(bb.YMin, 9), round(bb.ZMin, 9)],
        "max": [round(bb.XMax, 9), round(bb.YMax, 9), round(bb.ZMax, 9)],
    }


def world_bounds(document: Any, names: list[str]) -> tuple[float, ...]:
    """World (xmin, ymin, zmin, xmax, ymax, zmax) of the named objects -- by
    name, else a unique label -- for `view_capture`'s `fit_target` (SM-34).
    Tight where the build can compute it (SM-35), so a camera frames the body
    rather than its spline control polygon.

    BUG-4268: a camera box, read by `view_box` from the faces' display mesh where they have one. The exact
    inspection box (`optimal_bounds`: the surfaces' optimal boxes and a fine fresh tessellation of every
    freeform face) held the GUI thread 5 s and more per MCP view_set / view_capture fit on M1 and Mavic3; a
    display mesh is at most its own deflection off the surface, which a camera fit does not see."""
    import FoamApp
    import Part

    from ..agent.errors import CadApiError, ErrorCode

    box = FoamApp.BoundBox()
    for name in names:
        obj = document.getObject(name)
        if obj is None:
            labelled = document.getObjectsByLabel(name)
            obj = labelled[0] if len(labelled) == 1 else None
        if obj is None:
            raise CadApiError(ErrorCode.MISSING_REFERENCE, f"fit_target {name!r} is not an object in {document.Name!r}")
        shape = Part.getShape(obj)  # in its parent's frame, own placement applied
        if shape.isNull():
            raise CadApiError(ErrorCode.INVALID_INPUT, f"fit_target {name!r} has no geometry to fit")
        placement = getattr(obj, "Placement", None)
        if placement is not None and hasattr(obj, "getGlobalPlacement"):
            parents = obj.getGlobalPlacement().multiply(placement.inverse())
            if not parents.isIdentity():
                shape = shape.transformed(parents.toMatrix())
        box.add(view_box(shape))
    return box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax


def view_box(shape):
    """BUG-4268: the box a camera frames. ``optimalBoundingBox(True, False)`` reads the nodes of a face's
    triangulation (in the GUI, the display mesh, grown by its deflection) and computes the surface's optimal box
    only for a face without one, so it stays tight on spline bodies (SM-35) without remeshing anything."""
    optimal = getattr(shape, "optimalBoundingBox", None)
    if callable(optimal):
        try:
            return optimal(True, False)
        except Exception:  # noqa: BLE001 - the loose box still encloses
            pass
    return shape.BoundBox


def measure(ctx: HandlerContext) -> None:
    """CAD.MEASURE (6.7).

    Read-only. Its matrix row declares semantic_impact=none, so the Facade
    skips reconciliation for it; the result rides back on the operation
    artifacts rather than mutating anything.
    """
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415
    from .partdesign import world_shape  # noqa: PLC0415 - partdesign imports this module

    quantities = _measure_quantities(ctx.command.params.get("quantities"))
    entities = ctx.command.params.get("entities")
    if entities:
        # Sub-element measure (TI-E-007): one or two picked faces, edges or
        # vertices, reported for the ticked quantities only.
        props = _measure_entities(ctx, list(entities), quantities)
        ctx.artifacts.append(OperationArtifact(kind="measurement", payload=props))
        return

    target = _object(ctx, str(_require(ctx, "target")))
    refuse_lightweight(ctx, [target], "measure")
    shape = world_shape(target)  # F-10-1: a body in a moved Part is measured where it is shown
    # BUG-222: the centroid and inertia come from the same adaptive
    # integration as the volume; when the solids hold every face that
    # integration is the volume, without integrating the shape twice.
    solid_props = solid_mass_properties(shape) if shape.Solids else []
    if len(solid_props) == 1 and sum(len(s.Faces) for s in shape.Solids) == len(shape.Faces):
        volume_mm3 = solid_props[0][0]
    else:
        volume_mm3 = precise_volume(shape)

    props = {
        "object": target.Name,
        # BUG-133: adaptive on freeform faces, where Shape.Volume is off.
        "volume_mm3": round(volume_mm3, 9),
        "area_mm2": round(shape.Area, 9),
        "solids": len(shape.Solids),
        "faces": len(shape.Faces),
        "edges": len(shape.Edges),
        "vertices": len(shape.Vertexes),
        "is_valid": valid_in_own_frame(shape),
        # BUG-093: isValid() passes an inside-out solid; its volume is negative.
        "inverted_solids": sum(1 for solid in shape.Solids if solid.Volume < 0),
        # isClosed() is likewise not defined for every shape type; ask each
        # solid rather than the wrapper around them.
        "is_closed": (
            all(solid.isClosed() for solid in shape.Solids) if shape.Solids else False
        ),
    }
    if shape.Solids:
        # A Part::Cut or Part::Fuse yields a Compound, and Compound has no
        # CenterOfMass -- only solids do. Testing `shape.Solids` proves there
        # is mass, not that the wrapper exposes a centroid. Compute the
        # volume-weighted centroid from the solids, which is correct for a
        # single solid and for a multi-solid compound alike.
        total_volume = sum(v for v, _c, _m in solid_props)
        if total_volume > 0:
            cx = sum(c.x * v for v, c, _m in solid_props) / total_volume
            cy = sum(c.y * v for v, c, _m in solid_props) / total_volume
            cz = sum(c.z * v for v, c, _m in solid_props) / total_volume
            props["center_of_mass_mm"] = [round(cx, 9), round(cy, 9), round(cz, 9)]
    # SM-35: `bounding_box_mm` is the tight box (`bounding_box_kind` says so,
    # or "loose" when the build cannot compute it); the loose `Shape.BoundBox`
    # -- guaranteed to enclose, but up to ~8% large on splines -- rides beside it.
    tight, loose = optimal_bounds(shape), enclosing_bounds(shape)
    props["bounding_box_mm"] = _box_mm(tight if tight is not None else loose)
    props["bounding_box_kind"] = "tight" if tight is not None else "loose"
    props["bounding_box_loose_mm"] = _box_mm(loose)
    if ctx.command.params.get("quantities") is not None:
        props["quantities"] = list(quantities)
        if "area" not in quantities:
            props.pop("area_mm2")
        if "distance" not in quantities:
            for key in ("bounding_box_mm", "bounding_box_kind", "bounding_box_loose_mm"):
                props.pop(key)

    density = _density_kg_m3(ctx, target)
    if ctx.command.params.get("mass") is not None:
        density = _mass_override_density(ctx, volume_mm3, shape)
        props["mass_override_kg"] = _mass_kg(ctx.command.params["mass"])
    if density is not None and shape.Solids:
        props.update(_mass_properties(shape, density, solid_props))
    if ctx.command.params.get("section_plane") is not None:
        props["section"] = _measure_section(ctx, shape)

    ctx.artifacts.append(OperationArtifact(kind="measurement", payload=props))
    ctx.revision.measurements[f"{target.Name}.volume_mm3"] = props["volume_mm3"]
    ctx.revision.measurements[f"{target.Name}.area_mm2"] = round(shape.Area, 9)


# kg/m3 per unit; local rather than in units.py, which has no density table.
_DENSITY_TO_KG_M3 = {"kg/m3": 1.0, "kg/m^3": 1.0, "g/cm3": 1000.0, "g/cm^3": 1000.0,
                     "kg/mm3": 1e9, "kg/mm^3": 1e9, "lb/in3": 27679.9047, "lb/ft3": 16.0184634}


_MASS_TO_KG = {"kg": 1.0, "g": 1e-3, "t": 1000.0, "lb": 0.45359237, "oz": 0.028349523125}


def _number_and_unit(text: str) -> tuple:
    """"2,5 kg" -> (2.5, "kg"); ValueError for no number or an unclear one (7,850)."""
    from .number_text import Cells  # noqa: PLC0415

    return Cells([text]).read(text)


def _mass_kg(value) -> float:
    """`mass=` as kilograms: a number (kg), text such as "2.5 kg", or a mass Quantity."""
    if isinstance(value, str):
        try:
            number, unit = _number_and_unit(value)
        except ValueError:
            raise GeometryError(f"CAD.MEASURE: mass {value!r} is not a number with an optional unit, e.g. '2.5 kg'") from None
        value = Quantity(number, unit) if unit else number
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    unit = str(value.unit).replace(" ", "").lower()
    if unit not in _MASS_TO_KG:
        raise GeometryError(f"CAD.MEASURE: mass unit {value.unit!r} is not supported; use {sorted(_MASS_TO_KG)}")
    return float(value.value) * _MASS_TO_KG[unit]


def _mass_override_density(ctx: HandlerContext, volume_mm3: float, shape):
    """The density that makes this part weigh the stated `mass` (overrides density and material)."""
    from .measure_ext import MeasureExtError, density_for_mass  # noqa: PLC0415

    if not shape.Solids:
        raise GeometryError("CAD.MEASURE: a mass override needs a solid; this object has none")
    try:
        return density_for_mass(_mass_kg(ctx.command.params["mass"]), volume_mm3)
    except MeasureExtError as exc:
        raise GeometryError(f"CAD.MEASURE: {exc}") from exc


def _measure_section(ctx: HandlerContext, shape) -> dict:
    """`section_plane` (XY/XZ/YZ, 'Obj.FaceN' or a normal) at `section_offset` mm: the cross-section's properties."""
    from .measure_ext import MeasureExtError, section_properties  # noqa: PLC0415

    params = ctx.command.params
    offset = to_mm(params["section_offset"]) if params.get("section_offset") is not None else 0.0
    try:
        return section_properties(shape, params["section_plane"], offset, lambda ref: _measure_element(ctx, ref))
    except MeasureExtError as exc:
        raise GeometryError(f"CAD.MEASURE: {exc}") from exc


def _density_kg_m3(ctx: HandlerContext, target):
    material = ctx.command.params.get("material")
    if material is not None and ctx.command.params.get("density") is None:
        from . import materials  # noqa: PLC0415

        found = materials.density_of(str(material))
        if found is None:
            raise GeometryError(
                f"CAD.MEASURE: material {material!r} is not one material of the library with a density; "
                f"give a library id (CAD.MATERIAL.LIST searches them) or one of "
                f"{', '.join(materials.names())}, or pass density=")
        return found
    return density_kg_m3(ctx.command.params.get("density"), target)


def density_kg_m3(value, target, op: str = "CAD.MEASURE"):
    """`density=` (a Quantity, a number in kg/m3, or text such as "7.85 g/cm3"),
    else a real ShapeMaterial. Shared by CAD.MEASURE and QUERY.GEOMETRY_PROPERTIES.

    The "Default" material's 1e-09 kg/mm3 is a placeholder, not a density, so it
    yields no mass rather than a confident wrong one (IA-A-11).
    """
    if value is None or value == "":
        # PLAN-038 F-10-5: the part's own density or material comes first, as in the assembly's mass
        from .assembly_export import part_material, part_metadata  # noqa: PLC0415
        from .assembly_review import _stock_density  # noqa: PLC0415

        known = part_material(target)["density_kg_m3"] or _stock_density(part_metadata(target)["material"])
        if known:
            return known
        material = getattr(target, "ShapeMaterial", None)
        if material is None or material.Name in ("", "Default"):
            return None
        text = material.PhysicalProperties.get("Density")
        if not text:
            return None
        return _foamcad().Units.Quantity(text).getValueAs("kg/m^3").Value
    if isinstance(value, str):
        try:
            number, unit = _number_and_unit(value)
        except ValueError:
            raise GeometryError(
                f"{op}: density {value!r} is not a number with an optional unit, "
                f"e.g. '7850' (kg/m3) or '7.85 g/cm3'"
            ) from None
        value = Quantity(number, unit) if unit else number
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        density = float(value)
    else:
        unit = str(value.unit).replace(" ", "").lower()
        if unit not in _DENSITY_TO_KG_M3:
            raise GeometryError(
                f"{op}: density unit {value.unit!r} is not supported; use "
                f"{sorted(u for u in _DENSITY_TO_KG_M3 if '^' not in u)}"
            )
        density = float(value.value) * _DENSITY_TO_KG_M3[unit]
    if not math.isfinite(density) or density <= 0:
        raise GeometryError(f"{op}: density must be a positive number, got {density}")
    return density


def _mass_properties(shape, density_kg_m3: float, solid_props=None) -> dict:
    """Mass, centre of mass and inertia (about the centre of mass) for solids.

    Per-solid volume inertia summed with the parallel-axis theorem, so a
    multi-solid compound is handled as one rigid part. `solid_props` is
    `solid_mass_properties(shape)` (BUG-222), computed here if not given.
    """
    import numpy  # noqa: PLC0415

    rho = density_kg_m3 * 1e-9  # kg/mm3
    if solid_props is None:
        solid_props = solid_mass_properties(shape)
    volume = sum(v for v, _c, _m in solid_props)
    (v0, c0, _m0), rest = solid_props[0], solid_props[1:]
    com = sum((c * v for v, c, _m in rest), c0 * v0)
    com = com * (1.0 / volume)
    tensor = numpy.zeros((3, 3))
    for v, c, m in solid_props:
        own = numpy.array([[m.A11, m.A12, m.A13], [m.A21, m.A22, m.A23], [m.A31, m.A32, m.A33]])
        d = c - com
        d = numpy.array([d.x, d.y, d.z])
        tensor += own + v * (numpy.dot(d, d) * numpy.eye(3) - numpy.outer(d, d))
    tensor *= rho
    moments, axes = numpy.linalg.eigh(tensor)
    return {
        "density_kg_m3": density_kg_m3,
        "mass_kg": round(volume * rho, 12),
        "inertia_kg_mm2": [[round(float(v), 9) for v in row] for row in tensor],
        "principal_moments_kg_mm2": [round(float(v), 9) for v in moments],
        # Unit eigenvectors, one per principal moment (same order), as rows.
        "principal_axes": [[round(float(axes[r][k]), 9) for r in range(3)] for k in range(3)],
    }


MEASURE_QUANTITIES = ("distance", "angle", "radius", "area")


def _measure_quantities(value) -> tuple:
    """The ticked quantities; None means all of them."""
    if value is None:
        return MEASURE_QUANTITIES
    chosen = tuple(str(q).lower() for q in value)
    unknown = [q for q in chosen if q not in MEASURE_QUANTITIES]
    if unknown:
        raise GeometryError(
            f"CAD.MEASURE: unknown quantities {unknown}; expected any of "
            f"{list(MEASURE_QUANTITIES)}"
        )
    return chosen


def _picked(obj, sub: str) -> list:
    """The component whose element *sub* names ("L1.Face3" of an assembly), so that only its own box counts."""
    path = obj.getSubObjectList(sub) if "." in sub else ()
    return [path[-1]] if path else [obj]


def _measure_element(ctx: HandlerContext, ref: str):
    from .partdesign import world_shape  # noqa: PLC0415 - partdesign imports this module

    name, _, sub = str(ref).partition(".")
    obj = _object(ctx, name)
    refuse_lightweight(ctx, _picked(obj, sub), "measure")
    shape = world_shape(obj)
    if not sub:
        return shape
    try:
        return shape.getElement(sub)
    except Exception as exc:
        raise GeometryError(f"CAD.MEASURE: {ref} does not exist") from exc


def _element_centre(shape):
    if shape.ShapeType == "Vertex":
        return shape.Point
    if shape.ShapeType in ("Face", "Edge"):
        return shape.CenterOfMass
    return shape.BoundBox.Center


def _element_direction(shape):
    """A plane normal or a line direction, else None (no defined angle)."""
    if shape.ShapeType == "Face" and type(shape.Surface).__name__ == "Plane":
        u0, u1, v0, v1 = shape.ParameterRange
        return shape.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
    if shape.ShapeType == "Edge" and type(shape.Curve).__name__ in ("Line", "LineSegment"):
        return shape.Vertexes[-1].Point - shape.Vertexes[0].Point
    return None


def _element_radius(shape):
    if shape.ShapeType == "Edge" and type(shape.Curve).__name__ in ("Circle", "ArcOfCircle"):
        return shape.Curve.Radius
    if shape.ShapeType == "Face" and type(shape.Surface).__name__ in ("Cylinder", "Sphere"):
        return shape.Surface.Radius
    from .measure_ext import disc_radius, torus_radii  # noqa: PLC0415 -- PLAN-029 P29-199
    if shape.ShapeType == "Face":
        torus = torus_radii(shape)
        return torus[1] if torus else disc_radius(shape)
    return None


def _measure_entities(ctx: HandlerContext, refs: list, quantities: tuple) -> dict:
    import math  # noqa: PLC0415

    shapes = [_measure_element(ctx, ref) for ref in refs]
    props: dict = {"entities": [str(r) for r in refs], "quantities": list(quantities)}
    if len(shapes) > 2:
        # BUG-2598: the total length of edges or the total area of faces of three or more picks. The Measure panel
        # asks for it here (in a worker) over measure_ext.QUICK_MANY picks, where the GUI thread does not read it.
        from .measure_ext import angle_about, many_totals  # noqa: PLC0415

        props["count"] = len(shapes)
        props.update(many_totals(shapes))
        about = angle_about(shapes) if "angle" in quantities else None
        if about is not None:  # BUG-3651: two holes about the pattern centre (the third pick)
            props["angle_about_deg"] = round(about, 9)
        return props
    for key, ref, shape in zip(("first", "second"), props["entities"], shapes):
        item: dict = {"ref": ref, "type": shape.ShapeType}
        if "area" in quantities and shape.ShapeType in ("Face", "Shell", "Solid", "Compound"):
            item["area_mm2"] = round(shape.Area, 9)
        if "distance" in quantities and shape.ShapeType in ("Edge", "Wire"):
            item["length_mm"] = round(shape.Length, 9)
        radius = _element_radius(shape)
        if "radius" in quantities and radius is not None:
            item["radius_mm"] = round(radius, 9)
        props[key] = item
    if len(shapes) == 2:
        a, b = shapes
        if "distance" in quantities:
            props["distance_mm"] = round(a.distToShape(b)[0], 9)
            delta = _element_centre(b) - _element_centre(a)
            props["centre_distance_mm"] = round(delta.Length, 9)
            props["delta_mm"] = [round(delta.x, 9), round(delta.y, 9), round(delta.z, 9)]
            props.update(_pair_extras(ctx, a, b))
        if "angle" in quantities:
            da, db = _element_direction(a), _element_direction(b)
            if da is not None and db is not None and da.Length > 0 and db.Length > 0:
                # Undirected: the angle between the planes or lines, 0..90.
                angle = math.degrees(da.getAngle(db))
                props["angle_deg"] = round(min(angle, 180.0 - angle), 9)
            elif (cone := _cone_plane_reading(a, b)) is not None:  # BUG-4272: as the Measure panel reads it
                props["angle_deg"], props["axis_angle_deg"] = cone
            else:
                props["angle_note"] = ("angle needs two planar faces or straight edges; for two holes, add the "
                                       "pattern centre as a third pick for the angle about it")
    return props


def _cone_plane_reading(a, b):
    """BUG-4272: (surface angle, axis-to-normal angle) in degrees for a planar face and a cone face, else None."""
    from .measure_ext import axis_direction, cone_plane_angle, undirected_angle, _direction  # noqa: PLC0415

    axis = axis_direction(a) or axis_direction(b)
    normal = _direction(a) or _direction(b)
    if axis is None or normal is None:
        return None
    _distance, pairs, _info = a.distToShape(b)
    near = pairs[0][1] if axis_direction(b) is not None else pairs[0][0]
    surface = cone_plane_angle(a, b, (near.x, near.y, near.z))
    if surface is None:
        return None
    return round(surface, 9), round(undirected_angle(axis, normal), 9)


def _pair_extras(ctx: HandlerContext, a, b) -> dict:
    """FT-16: min/max distance with the closest-point X/Y/Z deltas, and the distance projected on `project_on`."""
    from .measure_ext import MeasureExtError, pair_report  # noqa: PLC0415

    try:
        return pair_report(a, b, ctx.command.params.get("project_on"), lambda ref: _measure_element(ctx, ref))
    except MeasureExtError as exc:
        raise GeometryError(f"CAD.MEASURE: {exc}") from exc


def _selected_objects(ctx: HandlerContext, minimum: int = 2) -> list:
    """Resolve an ordered, duplicate-free list of object names."""
    names = ctx.command.params.get("targets", ())
    if isinstance(names, str):
        names = [names]
    objects = []
    seen = set()
    for name in names:
        obj = _object(ctx, str(name))
        if obj.Name in seen:
            continue
        seen.add(obj.Name)
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull():
            raise GeometryError(
                f"{ctx.command.command_id}: {obj.Name} has no measurable shape"
            )
        objects.append(obj)
    refuse_lightweight(ctx, objects, "compare")
    if len(objects) < minimum:
        raise GeometryError(
            f"{ctx.command.command_id} needs at least {minimum} distinct shaped "
            f"objects; given: {[obj.Name for obj in objects]}"
        )
    return objects


def interference_threshold(area_mm2: float, tolerance_mm: float,
                           min_volume_mm3: float | None = None) -> float:
    """The common volume a pair must exceed to interfere (BUG-058). Pure.

    An explicit `min_volume_mm3` wins. Otherwise an overlap whose mean
    penetration 2V/A is under the model tolerance is numeric noise from
    near-coincident faces, so the threshold is ``tolerance x A / 2`` (never
    below 1e-9 mm³, the old fixed floor).
    """
    if min_volume_mm3 is not None:
        return max(float(min_volume_mm3), 1.0e-9)
    return max(tolerance_mm * area_mm2 / 2.0, 1.0e-9)


def interference(ctx: HandlerContext) -> None:
    """Exact pairwise common-volume and contact-area inspection.

    BUG-058: an overlap below the threshold (``min_volume``, default from the
    model tolerance, ``tolerance``) is reported as contact, not interference.
    """
    from itertools import combinations  # noqa: PLC0415
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415
    from ..prep.policy import DEFAULT_TOLERANCE_MM  # noqa: PLC0415
    from .overlap import pair_row  # noqa: PLC0415
    from .partdesign import world_shape  # noqa: PLC0415 - partdesign imports this module
    from .units import to_mm3  # noqa: PLC0415

    params = ctx.command.params
    tolerance = to_mm(params["tolerance"]) if params.get("tolerance") is not None else DEFAULT_TOLERANCE_MM
    min_volume = to_mm3(params["min_volume"]) if params.get("min_volume") is not None else None
    if tolerance < 0 or (min_volume is not None and min_volume < 0):
        raise GeometryError("CAD.INTERFERENCE: tolerance and min_volume must not be negative")
    rows = []
    placed = [(obj, world_shape(obj)) for obj in _selected_objects(ctx)]
    for (left, left_shape), (right, right_shape) in combinations(placed, 2):
        rows.append({"left": left.Name, "right": right.Name,
                     **pair_row(left_shape, right_shape, tolerance, min_volume)})
    ctx.artifacts.append(
        OperationArtifact(
            kind="interference_report",
            payload={
                "pairs": rows,
                "interference_count": sum(bool(row["interferes"]) for row in rows),
                "contact_count": sum(row["contact_only"] for row in rows),
                "noise_count": sum(row["below_threshold"] for row in rows),
                "failed_count": sum(bool(row["comparison_failed"]) for row in rows),
                "tolerance_mm": tolerance,
                "min_volume_mm3": min_volume,
            },
        )
    )


def clearance(ctx: HandlerContext) -> None:
    """Exact closest distance for every selected object pair."""
    from itertools import combinations  # noqa: PLC0415
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415
    from .partdesign import world_shape  # noqa: PLC0415 - partdesign imports this module

    rows = []
    placed = [(obj, world_shape(obj)) for obj in _selected_objects(ctx)]
    for (left, left_shape), (right, right_shape) in combinations(placed, 2):
        try:
            distance, points, _info = left_shape.distToShape(right_shape)
        except Exception as exc:
            raise GeometryError(
                f"CAD.CLEARANCE: could not compare {left.Name} and "
                f"{right.Name}: {exc}"
            ) from exc
        witness = []
        if points:
            pair = points[0]
            witness = [
                [round(float(point.x), 9), round(float(point.y), 9), round(float(point.z), 9)]
                for point in pair[:2]
            ]
        rows.append(
            {
                "left": left.Name,
                "right": right.Name,
                "clearance_mm": round(float(distance), 9),
                "touching_or_interfering": float(distance) <= 1.0e-9,
                "witness_points_mm": witness,
            }
        )
    ctx.artifacts.append(
        OperationArtifact(
            kind="clearance_report",
            payload={
                "pairs": rows,
                "minimum_clearance_mm": min(row["clearance_mm"] for row in rows),
            },
        )
    )


#: Sample grid per face for CAD.WALL_THICKNESS (n x n parameter points).
_WALL_SAMPLES = 5
#: Pattern-search halvings after the grid: the final step is 1/2**N of a cell.
_WALL_REFINE_HALVINGS = 8
#: Refinement rays allowed, as a multiple of the coarse pass's ray count.
_WALL_REFINE_BUDGET = 2.0
#: Face pairs, thinnest first, whose sampled minimum is then solved exactly.
_WALL_POLISH_ROWS = 8


def wall_thickness(ctx: HandlerContext) -> None:
    """Minimum wall thickness by inward ray casting (TD-L5-004, ISSUE-26).

    From sample points on every face, a ray runs inward along the negative
    face normal; the length of the chord it cuts through the solid is the local
    thickness. A face-pair distance cannot see a face opposite itself -- a
    cylinder side, a sphere, a torus -- and between adjacent-free faces it
    measured the cylinder's height (30) instead of its diameter (20).

    The samples are a grid, the face's centre and a point just inside the
    middle of each edge (a sliver face the grid misses entirely). A grid alone
    reported a hole drilled 0.2 mm from a wall at the nearest grid point's
    0.33 mm (ISSUE-26), so every face whose samples disagree -- a thickness
    that varies across the face, where a thinner spot can hide between grid
    points -- is then refined by a pattern search in (u, v) from its thinnest
    sample, down to 1/256 of a grid cell. Faces are refined thinnest first,
    within a ray budget of twice the coarse pass, so a large model stays
    bounded. Each ray is cut against the one solid the face belongs to, not
    the whole compound. The thinnest face pairs are then solved exactly by
    `_wall_polish` (ISSUE-26), so a free-form wall converges to its true
    minimum instead of the sampled upper bound wherever the minimum lies at a
    common normal of two faces.
    """
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415
    from .partdesign import world_shape  # noqa: PLC0415 - partdesign imports this module

    target = _object(ctx, str(_require(ctx, "target")))
    shape = world_shape(target)
    if shape is None or shape.isNull() or not shape.Faces:
        raise GeometryError(f"CAD.WALL_THICKNESS: {target.Name} has no faces")
    if not shape.Solids:
        raise GeometryError(
            f"CAD.WALL_THICKNESS: {target.Name} has no solid; wall thickness is "
            f"measured through material, so close or sew the shell first"
        )
    reach = 2.0 * shape.BoundBox.DiagonalLength + 1.0
    lead = 1.0e-6 * reach  # start just outside the face so the chord begins on it
    faces = shape.Faces
    index_of = {}
    for index, face in enumerate(faces, 1):
        index_of.setdefault(face.hashCode(), []).append((index, face))
    owner = {}
    local_of = {}  # BUG-3756: (id(solid), face number in that solid) -> face index, for the solid's ray mesh
    solids = shape.Solids  # one list: every `shape.Solids` makes new wrappers, and the solids are keyed by id
    for solid in solids:
        for local, face in enumerate(solid.Faces):
            for index, same in index_of.get(face.hashCode(), ()):
                if same.isSame(face):
                    owner.setdefault(index, solid)
                    local_of.setdefault((id(solid), local), index)
    local_by_face = {id(faces[index - 1]): local for (_key, local), index in local_of.items()}
    rays = [0]
    # BUG-3756: the rays are cut against the faces whose boxes they cross (`_ray_exit`), not by a Boolean of the
    # whole solid: 0.29 s a ray on the 10-face pavilion ring (741 rays, 216 s), hours on the 2336-face pavilion.
    # The passes stop at a CPU budget; a report that did not sample every face says so.
    deadline = _wall_deadline()
    bounded = {}

    def bounds(solid):
        key = id(solid)
        if key not in bounded:
            grow = 1.0e-6 * reach + 1.0e-6
            listed = []
            for face in solid.Faces:
                box = face.BoundBox
                box.enlarge(grow)
                listed.append((face, box))
            bounded[key] = (solid, listed)  # the solid is held, so its id is not reused
        return bounded[key][1]

    meshed = {}
    edge_count = {}

    def wall_mesh(solid):
        """BUG-3756: (`_WallMesh`, the solid's faces) to cast against, or None (no triangulation)."""
        key = id(solid)
        if key not in meshed:
            # BUG-4023: the triangulation counts against the budget; past it the solid has no mesh
            meshed[key] = (_wall_mesh(solid, deadline.expired), solid.Faces, solid)  # the solid is held
        built = meshed[key]
        return None if built[0] is None else built[:2]

    def exact_domain(face):
        """Whether OCCT's domain test is cheap on ``face``: it rebuilds the face classifier on every call, 1.7 s on
        a pavilion face with thousands of vent edges; such faces are tested on their triangulation instead."""
        key = id(face)
        if key not in edge_count:
            edge_count[key] = len(face.Edges)
        return edge_count[key] <= _WALL_EXACT_DOMAIN_EDGES

    surfaces = {}

    def surface_of(face):
        """(surface, outward sign) of ``face``, read once: `Face.valueAt`/`normalAt` rebuild a face adaptor, whose
        UV bounds walk every edge (5 ms a call on a pavilion face with thousands of vent edges, BUG-3756)."""
        key = id(face)
        if key not in surfaces:
            surfaces[key] = (face.Surface, -1.0 if face.Orientation == "Reversed" else 1.0, face)
        return surfaces[key][:2]

    def chord(solid, face, u, v):
        """(thickness, point, far end) of the inward ray at (u, v), or None."""
        if deadline.expired():
            return None  # BUG-3756: past the budget no ray is cast (one domain test is 1.7 s on a pavilion face)
        try:
            built, own = wall_mesh(solid), local_by_face.get(id(face))
            cheap = built is None or own is None or exact_domain(face)
            if cheap and not face.isPartOfDomain(u, v):
                return None
            surface, sign = surface_of(face)
            try:
                normal = surface.normal(u, v) * sign
            except Exception:  # noqa: BLE001 - a degenerate point (pole) has no normal
                return None
            if normal.Length < 1.0e-12:
                return None  # a degenerate point (pole) has no normal
            normal = normal.normalize()
            point = surface.value(u, v)
            segment = Part.LineSegment(point + normal * lead, point - normal * reach)
            rays[0] += 1
            if built is not None and own is not None:
                # BUG-3756: the triangulation names the face the ray leaves through; the point is then cut exactly
                # on that face's surface, so the chord is as exact as before without a face classifier per hit
                mesh, solid_faces = built
                start, inward = (point.x, point.y, point.z), (-normal.x, -normal.y, -normal.z)
                if not cheap and not mesh.on_face(start, inward, own):
                    return None
                found = mesh.exit(start, inward, own, lead)
                if found is not None:
                    if not found[2]:
                        return None  # the ray enters the material first: it did not start in it
                    exact = _exact_exit(segment, surface_of(solid_faces[found[1]])[0], point, -normal, found[0],
                                        4.0 * mesh.deflection + 1.0e-7 * reach + 1.0e-6)
                    if exact is not None:
                        return (exact[0], point, exact[1])
            try:
                hit = _ray_exit(bounds(solid), segment, point, -normal, 2.0 * lead, 1.0e-7 * reach + 1.0e-6,
                                deadline.expired)
            except Exception:  # noqa: BLE001 - an intersection OCCT cannot do: the Boolean below decides
                hit = None
            if hit is not None:
                return (hit[0], point, hit[1])
            if deadline.expired():
                return None  # the ray was cut short by the budget: no Boolean either
            edges = solid.common(segment.toShape()).Edges
        except Exception:  # noqa: BLE001 - one bad ray is not a failed measurement
            return None
        best = None
        for edge in edges:
            ends = [vertex.Point for vertex in edge.Vertexes]
            if len(ends) != 2:
                continue
            near, far = sorted(ends, key=lambda p: (p - point).Length)
            if (near - point).Length > 1.0e-4 * reach + 1.0e-7:
                continue
            if (far - point).Length <= 2.0 * lead:
                # The lead-in itself: on a free-form face (tolerance above the
                # lead) the boolean keeps the stub outside the face as its own
                # edge, which read as a 1e-4 mm wall (ISSUE-26).
                continue
            if edge.Length > 1.0e-9 and (best is None or edge.Length < best[0]):
                best = (edge.Length, point, far)
        return best

    # BUG-3756: every face is first measured on its solid's triangulation (a ray from each sampled triangle); the
    # _WALL_EXACT_FACES faces thinnest there, and every face of a solid that could not be triangulated, are then
    # measured exactly below.
    mesh_minimum = {}  # face index -> thinnest chord on the triangulation
    for solid in solids:
        if deadline.expired():
            break  # BUG-4023: no triangulation past the budget either
        built = wall_mesh(solid)
        if built is None:
            continue
        for local, value in built[0].face_minima(_WALL_COARSE_RAYS, lead, deadline.expired).items():
            index = local_of.get((id(solid), local))
            if index is not None:
                mesh_minimum[index] = min(value, mesh_minimum.get(index, value))
    exact_faces = set(sorted(mesh_minimum, key=lambda index: (mesh_minimum[index][0], index))[:_WALL_EXACT_FACES])
    exact_faces.update(index for index in owner if not deadline.expired() and wall_mesh(owner[index]) is None)

    coarse = []  # (thickness, face index, u, v, point, far end, spread over the face)
    sampled = 0
    for index, face in enumerate(faces, 1):
        solid = owner.get(index)
        if solid is None or index not in exact_faces:
            continue  # a loose face in the compound bounds no material; the rest were measured on the mesh
        if deadline.expired():
            break
        sampled += 1
        found = []
        if exact_domain(face):
            samples = _wall_samples(face, _WALL_SAMPLES)
        else:
            # BUG-3756: a face with thousands of edges is sampled on the grid and where the triangulated pass found
            # it thinnest, not at its centre of mass and every edge's midpoint (seconds each on such a face)
            samples = list(_wall_samples(face, _WALL_SAMPLES, outline=False))
            if index in mesh_minimum:
                try:
                    samples.append(surface_of(face)[0].parameter(FoamApp.Vector(*mesh_minimum[index][1])))
                except Exception:  # noqa: BLE001 - no projection: the grid still samples the face
                    pass
        for u, v in samples:
            if deadline.expired():
                break
            hit = chord(solid, face, u, v)
            if hit is not None:
                found.append((hit[0], u, v, hit[1], hit[2]))
        if found:
            best = min(found, key=lambda item: item[0])
            spread = max(item[0] for item in found) - best[0]
            coarse.append((best[0], index, best[1], best[2], best[3], best[4], spread))

    spent = rays[0]
    budget = _WALL_REFINE_BUDGET * spent
    refined = []
    for length, index, u, v, point, far, spread in sorted(coarse, key=lambda item: item[0]):
        face, solid = faces[index - 1], owner[index]
        u0, u1, v0, v1 = face.ParameterRange
        su, sv = (u1 - u0) / _WALL_SAMPLES, (v1 - v0) / _WALL_SAMPLES
        halvings = 0 if spread > 1.0e-6 * reach else _WALL_REFINE_HALVINGS + 1
        while halvings <= _WALL_REFINE_HALVINGS and rays[0] - spent < budget and not deadline.expired():
            hits = []
            for a in (-1, 0, 1):
                for b in (-1, 0, 1):
                    hit = (a or b) and chord(solid, face, u + a * su, v + b * sv)
                    if hit:
                        hits.append((hit[0], u + a * su, v + b * sv, hit[1], hit[2]))
            better = min(hits, key=lambda item: item[0], default=None)
            if better is not None and better[0] < length - 1.0e-9:
                length, u, v, point, far = better
            else:
                su, sv = su / 2.0, sv / 2.0
                halvings += 1
        refined.append((length, index, point, far))

    refined.sort(key=lambda item: (item[0], item[1]))
    rows = []
    for length, index, point, far in refined[:50]:  # only these are reported
        tip = Part.Vertex(far)
        # BUG-3756: only the faces whose boxes hold the far end can be the one it lies on
        near = min([face for face, box in bounds(owner[index]) if box.isInside(far)] or owner[index].Faces,
                   key=lambda face: face.distToShape(tip)[0])
        opposite = next(
            (i for i, same in index_of.get(near.hashCode(), ()) if same.isSame(near)), index
        )
        if len(rows) < _WALL_POLISH_ROWS and opposite != index and not deadline.expired():
            if exact_domain(faces[index - 1]) and exact_domain(faces[opposite - 1]):
                length, point = _wall_polish(faces, owner, chord, reach, index, opposite,
                                             length, point)
            else:
                # BUG-3756: BRepExtrema between two faces with thousands of edges runs for minutes; the common normal
                # is found from the sampled pair instead (`_wall_polish_local`)
                length, point = _wall_polish_local(faces, surface_of, chord, owner, reach, index, opposite,
                                                   length, point, far)
        rows.append(
            {
                "faces": [f"Face{index}", f"Face{opposite}"],
                "distance_mm": round(length, 9),
                "point_mm": [round(point.x, 9), round(point.y, 9), round(point.z, 9)],
            }
        )
    rows.sort(key=lambda row: (row["distance_mm"], row["faces"]))
    measured = len(set(mesh_minimum) | (exact_faces if sampled == len(exact_faces) else set()))
    complete = not deadline.expired() and measured == len(owner)
    if not complete:
        ctx.warnings.append(_wall_partial_text(target.Label, measured, len(owner), _WALL_BUDGET_S))
    ctx.artifacts.append(
        OperationArtifact(
            kind="wall_thickness_report",
            payload={
                "object": target.Name,
                "minimum_thickness_mm": rows[0]["distance_mm"] if rows else None,
                "candidate_count": len(refined),
                "minimum_pair": rows[0]["faces"] if rows else [],
                "candidates": rows,
                "rays": rays[0],
                "faces_sampled": measured,
                "faces_total": len(owner),
                "faces_exact": sampled,
                "complete": complete,
                "mesh_minimum_mm": round(min(value for value, _at in mesh_minimum.values()), 9) if mesh_minimum
                else None,
                "method": (
                    f"inward ray casting from a {_WALL_SAMPLES}x{_WALL_SAMPLES} "
                    f"grid, the centre and edge midpoints of each face, refined "
                    f"by pattern search where a face's thickness varies, then the "
                    f"{_WALL_POLISH_ROWS} thinnest face pairs solved exactly "
                    f"(BRepExtrema common normal, accepted only where the inward "
                    f"ray confirms it)"
                ),
            },
        )
    )


#: BUG-3756: CPU seconds the ray passes of one CAD.WALL_THICKNESS may use, a safety net: the triangulated pass
#: measures the 2336-face pavilion well within it. What is left unsampled when it runs out is named in the report
#: and a warning.
_WALL_BUDGET_S = 60.0
#: BUG-3756: deflection of the ray triangulation, as a share of the solid's box diagonal.
_WALL_MESH_REL = 2.0e-5
#: BUG-4023: a curved face is meshed from this share of the diagonal down to _WALL_MESH_REL in steps of sqrt(10),
#: stopping at the last step whose successor is predicted past _WALL_MESH_FACE_TRIANGLES triangles (3 times the
#: last step's count, or its growth if larger) or past _WALL_MESH_STEP_S CPU seconds (10 times the first step's cost,
#: then its growth, at least 3 times): 2e-5 at once ran BRepMesh for an hour and past 7 GB on a d10 sphere, a d4
#: torus tube and a B-spline plate (the plate's steps: 845, 2006, 8387, 41408 triangles in 0.03, 0.08, 1.3, 15.5 s).
#: The count decides on the pavilion's faces, so their mesh does not depend on the machine's load; the time is a
#: second guard.
_WALL_MESH_REL_START = 1.0e-3
_WALL_MESH_STEP_S = 10.0
_WALL_MESH_FACE_TRIANGLES = 30000
#: BUG-3756: rays of the triangulated pass over every face (each face gets at least one).
_WALL_COARSE_RAYS = 20000
#: BUG-3756: faces, thinnest on the triangulation first, then measured exactly (grid, refinement and polish).
_WALL_EXACT_FACES = 12
#: BUG-3756: a face with more edges than this has its domain tested on the triangulation.
_WALL_EXACT_DOMAIN_EDGES = 32
#: Triangles per leaf of the ray mesh's box tree.
_WALL_LEAF = 32


def _wall_mesh(solid, expired=lambda: False):
    """BUG-3756: a `_WallMesh` of a copy of ``solid`` (the document's shape keeps its own triangulation), or None
    (no triangulation, or ``expired`` before it was done, BUG-4023). Each face is meshed on its own
    (`_wall_face_mesh`); the mesh's tolerances follow the coarsest face."""
    try:
        diagonal = solid.BoundBox.DiagonalLength
        copy = solid.copy()
        triangles, owners, used = [], [], []
        for local, face in enumerate(copy.Faces):
            if expired():
                return None
            points, facets, deflection = _wall_face_mesh(face, _WALL_MESH_REL * diagonal,
                                                         _WALL_MESH_REL_START * diagonal, expired)
            used.append(deflection)
            for a, b, c in facets:
                triangles.append([tuple(points[a]), tuple(points[b]), tuple(points[c])])
                owners.append(local)
        return _WallMesh(triangles, owners, max(used)) if triangles else None
    except Exception:  # noqa: BLE001 - no triangulation: every face is measured exactly
        return None


def _wall_face_mesh(face, fine: float, start: float, expired=lambda: False):
    """BUG-4023: (points, facets, deflection) of ``face``: a plane bounded by straight edges at ``fine`` (nothing of it
    refines), any other face from ``start`` toward ``fine`` while the next step is predicted cheap
    (`_WALL_MESH_STEP_S`, `_WALL_MESH_FACE_TRIANGLES`) and ``expired`` is false. A plane is stepped too when an edge
    is curved: twenty 0.6 mm holes in a plate's plane took 13 s at 2e-5."""
    if type(face.Surface).__name__ == "Plane" and all(type(edge.Curve).__name__ == "Line" for edge in face.Edges):
        return (*face.tessellate(fine), fine)
    deflection, before = max(start, fine), None
    while True:
        began = time.process_time()
        points, facets = face.tessellate(deflection)
        spent, count = time.process_time() - began, len(facets)
        if deflection <= fine:
            return points, facets, deflection
        slower = 10.0 if before is None else max(3.0, spent / max(before[0], 1.0e-3))
        larger = 3.0 if before is None else max(3.0, count / max(before[1], 1))
        if spent * slower > _WALL_MESH_STEP_S or count * larger > _WALL_MESH_FACE_TRIANGLES or expired():
            return points, facets, deflection
        before = (spent, count)
        deflection = max(deflection / math.sqrt(10.0), fine)


class _WallMesh:
    """BUG-3756: the triangulation of one solid in a box tree, to cast wall-thickness rays against.

    Triangles keep the orientation of their faces (outward normals), so a ray leaves the material through a
    triangle whose normal points along it. ``query`` returns every crossing of a ray, nearest first."""

    def __init__(self, triangles, owners, deflection, leaf=_WALL_LEAF):
        import numpy as np  # noqa: PLC0415

        tri = np.asarray(triangles, dtype=float).reshape(-1, 3, 3)
        owners = np.asarray(owners, dtype=np.int64)
        e1, e2 = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
        normal = np.cross(e1, e2)
        size = np.linalg.norm(normal, axis=1)
        keep = size > 0.0
        if not keep.any():
            raise ValueError("no triangle with an area")
        tri, owners, e1, e2 = tri[keep], owners[keep], e1[keep], e2[keep]
        normal = normal[keep] / size[keep][:, None]
        centroid = tri.mean(axis=1)
        groups, stack = [], [np.arange(len(tri))]
        while stack:
            ids = stack.pop()
            if len(ids) <= leaf:
                groups.append(ids)
                continue
            spread = centroid[ids]
            axis = int(np.argmax(spread.max(axis=0) - spread.min(axis=0)))
            half = len(ids) // 2
            part = np.argpartition(spread[:, axis], half)
            stack.append(ids[part[half:]])
            stack.append(ids[part[:half]])
        order = np.concatenate(groups)
        counts = np.array([len(ids) for ids in groups])
        self.stop = np.cumsum(counts)
        self.start = self.stop - counts
        self.np, self.deflection = np, float(deflection)
        self.v0, self.e1, self.e2 = tri[:, 0][order], e1[order], e2[order]
        self.normal, self.centroid, self.face = normal[order], centroid[order], owners[order]
        low, high = tri.min(axis=1)[order], tri.max(axis=1)[order]
        grow = 1.0e-3 * self.deflection + 1.0e-9
        self.low = np.minimum.reduceat(low, self.start) - grow
        self.high = np.maximum.reduceat(high, self.start) + grow

    def query(self, origin, direction):
        """(distances, face numbers, leaving flags) of the ray's crossings, nearest first (Moller-Trumbore)."""
        np = self.np
        o, d = np.asarray(origin, dtype=float), np.asarray(direction, dtype=float)
        with np.errstate(divide="ignore", invalid="ignore"):
            inv = 1.0 / d
            a, b = (self.low - o) * inv, (self.high - o) * inv
            near = np.max(np.nan_to_num(np.minimum(a, b), nan=-np.inf), axis=1)
            far = np.min(np.nan_to_num(np.maximum(a, b), nan=np.inf), axis=1)
        leaves = np.nonzero(far >= np.maximum(near, 0.0))[0]
        if not len(leaves):
            return np.zeros(0), np.zeros(0, dtype=np.int64), np.zeros(0, dtype=bool)
        ids = np.concatenate([np.arange(self.start[i], self.stop[i]) for i in leaves])
        e1, e2 = self.e1[ids], self.e2[ids]
        p = np.cross(d, e2)
        det = np.einsum("ij,ij->i", e1, p)
        ok = np.abs(det) > 1.0e-300
        det = np.where(ok, det, 1.0)
        s = o - self.v0[ids]
        u = np.einsum("ij,ij->i", s, p) / det
        q = np.cross(s, e1)
        v = (q @ d) / det
        t = np.einsum("ij,ij->i", e2, q) / det
        eps = 1.0e-9
        hit = ok & (u >= -eps) & (v >= -eps) & (u + v <= 1.0 + eps) & (t > 0.0)
        t, ids = t[hit], ids[hit]
        order = np.argsort(t, kind="stable")
        t, ids = t[order], ids[order]
        return t, self.face[ids], (self.normal[ids] @ d) > 0.0

    def exit(self, start, inward, own, lead):
        """(chord length, face number, leaving) of the ray from ``start`` on face ``own`` along ``inward``: the first
        face it meets past its own (the ray starts ``4 x deflection`` back, so the start face is always crossed),
        or None when it meets none. The length is the triangulation's; callers cut the exact point on that face."""
        np = self.np
        back = 4.0 * self.deflection + lead
        d = np.asarray(inward, dtype=float)
        t, face, leaving = self.query(np.asarray(start, dtype=float) - d * back, d)
        for distance, number, out in zip(t.tolist(), face.tolist(), leaving.tolist()):
            if distance < back - 2.0 * self.deflection:
                continue  # before the start surface (a neighbour bent over the backed-off start)
            if number == own and distance <= back + 2.0 * self.deflection:
                continue  # the start face itself
            return max(distance - back, 0.0), number, out
        return None

    def on_face(self, start, inward, own):
        """Whether ``start`` lies on the triangulation of face ``own`` (the domain test of a face with many edges)."""
        np = self.np
        back = 4.0 * self.deflection
        d = np.asarray(inward, dtype=float)
        t, face, _leaving = self.query(np.asarray(start, dtype=float) - d * back, d)
        return bool(np.any((face == own) & (np.abs(t - back) <= 2.0 * self.deflection)))

    def face_minima(self, rays, lead, expired=lambda: False):
        """{face number: (thinnest chord, (x, y, z) where it starts)} of rays cast inward from the centroids of about
        ``rays`` triangles, every face getting at least its first triangle."""
        np = self.np
        step = max(1, -(-len(self.face) // max(1, int(rays))))
        seen, picked = {}, []
        for i, number in enumerate(self.face.tolist()):
            rank = seen.get(number, 0)
            seen[number] = rank + 1
            if rank % step == 0:
                picked.append(i)
        out = {}
        for i in picked:
            if expired():
                break
            number = int(self.face[i])
            found = self.exit(self.centroid[i], -self.normal[i], number, lead)
            if found is not None and found[2]:
                if number not in out or found[0] < out[number][0]:
                    out[number] = (found[0], tuple(self.centroid[i].tolist()))
        return out


def _exact_exit(segment, surface, start, inward, expected: float, window: float):
    """BUG-3756: ``(distance, point)`` where ``segment`` cuts ``surface`` nearest the triangulation's ``expected``
    distance along ``inward`` from ``start``, or None when no cut lies within ``window`` of it."""
    points, _segments = segment.intersectCS(surface)
    best = None
    for item in points:
        point = type(start)(item.X, item.Y, item.Z)
        distance = (point - start).dot(inward)
        gap = abs(distance - expected)
        if gap <= window and (best is None or gap < best[0]):
            best = (gap, distance, point)
    return None if best is None else (best[1], best[2])


def _wall_deadline():
    from .thicken_robust import Deadline  # noqa: PLC0415 - CPU-time budget with a wall cap (BUG-344)

    return Deadline(_WALL_BUDGET_S)


def _wall_partial_text(label: str, sampled: int, total: int, budget_s: float) -> str:
    """BUG-3756: the warning of a wall-thickness measurement its time budget cut short."""
    return (f"CAD.WALL_THICKNESS: {label} is too large to measure every face within {budget_s:g} s: "
            f"{sampled} of {total} faces were sampled, so the minimum is over those faces only. Measure a copy "
            f"cut down to the region of interest for the rest.")


def _ray_exit(candidates, segment, start, inward, skip: float, tol: float, expired=lambda: False):
    """BUG-3756: ``(distance, point)`` where the inward ray ``segment`` from ``start`` first leaves the material,
    from line-surface intersections with the faces in ``candidates`` (``(face, enlarged box)`` pairs) whose boxes
    the line crosses, or None when no face is hit (the caller then cuts the ray by a Boolean). A hit closer than
    ``skip`` is the face the ray starts on; a hit is on a face when the point lies within ``tol`` of the trimmed
    face (its parameters inside the domain, or the face within ``tol`` of the point)."""
    base, direction = segment.StartPoint, segment.EndPoint - segment.StartPoint
    best = None
    for face, box in candidates:
        if not box.intersect(base, direction):
            continue
        if expired():
            return None  # BUG-3756: the caller's budget ran out mid-ray
        points, _segments = segment.intersectCS(face.Surface)
        for item in points:
            point = type(start)(item.X, item.Y, item.Z)  # a Part.Point; ``start`` is a FoamApp.Vector
            distance = (point - start).dot(inward)
            if distance <= skip or (best is not None and distance >= best[0]):
                continue
            u, v = face.Surface.parameter(point)
            if face.isPartOfDomain(u, v) or _near_face(face, point, tol):
                best = (distance, point, face, u, v)
    if best is None:
        return None
    distance, point, face, u, v = best
    try:
        leaving = face.normalAt(u, v).dot(inward) > 0.0
    except Exception:  # noqa: BLE001 - no normal there (a pole): the Boolean decides
        return None
    # The first face the ray meets must be one it leaves the material through; otherwise the ray did not start in
    # the material (a reversed face) or grazed a face, and the Boolean decides as before
    return (distance, point) if leaving else None


def _near_face(face, point, tol: float) -> bool:
    """Whether ``point`` lies within ``tol`` of the trimmed ``face`` (a hit on its boundary)."""
    import Part  # noqa: PLC0415 - Contract 7: no Part at import

    return face.distToShape(Part.Vertex(point))[0] <= tol


def _wall_polish(faces, owner, chord, reach, index, opposite, length, point):
    """(length, point) of one face pair, solved exactly where it can be (ISSUE-26).

    The sampled minimum is an upper bound on a free-form wall: the pattern
    search stops at 1/256 of a grid cell and can settle in the shallower of
    two dips. BRepExtrema's face-to-face minimum distance is the global
    minimum between the pair, at a common normal. It is accepted only where
    the inward ray from that point (on either face) cuts a chord of the same
    length through the owning solid -- that is what makes it a wall thickness
    rather than, say, the zero distance at an edge two faces share.
    """
    try:
        distance, _pairs, infos = faces[index - 1].distToShape(faces[opposite - 1])
    except Exception:  # noqa: BLE001 - no extrema solution: keep the sampled one
        return length, point
    if distance >= length - 1.0e-9:
        return length, point
    agree = 1.0e-6 * reach + 1.0e-7
    for info in infos:
        for kind, param, side in ((info[0], info[2], index), (info[3], info[5], opposite)):
            if kind != "Face" or side not in owner:
                continue
            hit = chord(owner[side], faces[side - 1], param[0], param[1])
            if hit is not None and abs(hit[0] - distance) <= agree and hit[0] < length:
                length, point = hit[0], hit[1]
    return length, point


def _wall_polish_local(faces, surface_of, chord, owner, reach, index, opposite, length, point, far):
    """BUG-3756: (length, point) of one face pair from the common normal nearest the sampled chord ``point`` ->
    ``far``, by alternating projections between the two surfaces, accepted only where the inward ray from it cuts a
    chord of the same length (the rule of `_wall_polish`, without its BRepExtrema pass over the whole faces)."""
    here, there = surface_of(faces[index - 1])[0], surface_of(faces[opposite - 1])[0]
    p, q, uv = point, far, None
    try:
        for _step in range(_WALL_LOCAL_STEPS):
            uv = here.parameter(q)
            p_next = here.value(*uv)
            q_next = there.value(*there.parameter(p_next))
            moved = (p_next - p).Length + (q_next - q).Length
            p, q = p_next, q_next
            if moved <= 1.0e-9 * reach:
                break
    except Exception:  # noqa: BLE001 - no projection: keep the sampled chord
        return length, point
    distance = (q - p).Length
    if uv is None or distance >= length - 1.0e-9:
        return length, point
    hit = chord(owner[index], faces[index - 1], uv[0], uv[1])
    if hit is not None and abs(hit[0] - distance) <= 1.0e-6 * reach + 1.0e-7 and hit[0] < length:
        return hit[0], hit[1]
    return length, point


#: BUG-3756: alternating-projection steps of `_wall_polish_local`.
_WALL_LOCAL_STEPS = 50


def _wall_samples(face, n: int, outline: bool = True):
    """(u, v) sample parameters: an n x n grid, the centre, and edge midpoints (``outline`` False: the grid only).

    An edge midpoint is pulled 2 % of the way toward the face's parameter
    centre so it lies inside the face rather than on its boundary.
    """
    u0, u1, v0, v1 = face.ParameterRange
    for i in range(n):
        for j in range(n):
            yield u0 + (u1 - u0) * (i + 0.5) / n, v0 + (v1 - v0) * (j + 0.5) / n
    if not outline:
        return
    cu, cv = (u0 + u1) / 2.0, (v0 + v1) / 2.0
    try:
        yield face.Surface.parameter(face.CenterOfMass)
    except Exception:  # noqa: BLE001 - no projection; the grid still samples the face
        pass
    for edge in face.Edges:
        try:
            first, last = edge.ParameterRange
            u, v = face.Surface.parameter(edge.valueAt((first + last) / 2.0))
        except Exception:  # noqa: BLE001 - a degenerate edge has no midpoint to sample
            continue
        yield u + 0.02 * (cu - u), v + 0.02 * (cv - v)


def curvature(ctx: HandlerContext) -> None:
    """Mid-parameter principal curvature, and a grid of extremes, for selected faces.

    ``samples`` (default 8) sets the n x n parameter grid behind each row's
    ``grid``: signed ranges of mean, Gaussian, max and min curvature (convex
    positive) and the tightest radius found, with where (SM-32).
    """
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415
    from . import curvature_map  # noqa: PLC0415

    target = _object(ctx, str(_require(ctx, "target")))
    if ctx.command.params.get("vertices") is not None or ctx.command.params.get("teeth") is not None:
        _curvature_vertices(ctx, target)
        return
    samples = ctx.command.params.get("samples", 8)
    low, high = curvature_map.GRID_SAMPLES_RANGE
    if isinstance(samples, bool) or not isinstance(samples, int) or not low <= samples <= high:
        raise GeometryError(f"CAD.CURVATURE: samples must be a whole number {low}..{high}")
    requested = ctx.command.params.get("faces", ())
    indices = [int(index) for index in requested] if requested else list(
        range(1, len(target.Shape.Faces) + 1)
    )
    rows = []
    for index in indices:
        if not 1 <= index <= len(target.Shape.Faces):
            raise GeometryError(
                f"CAD.CURVATURE: Face{index} does not exist on {target.Name}"
            )
        face = target.Shape.Faces[index - 1]
        u0, u1, v0, v1 = face.ParameterRange
        u, v = (u0 + u1) / 2.0, (v0 + v1) / 2.0
        principal = None
        radius = getattr(face.Surface, "Radius", None)
        try:
            values = face.curvatureAt(u, v)
            principal = [round(float(value), 12) for value in values[:2]]
        except Exception:
            pass
        rows.append(
            {
                "face": f"Face{index}",
                "surface_type": type(face.Surface).__name__,
                "sample_uv": [round(float(u), 9), round(float(v), 9)],
                "principal_curvature_per_mm": principal,
                "analytic_radius_mm": round(float(radius), 9) if radius is not None else None,
                "grid": curvature_map.grid(face, samples),
            }
        )
    ctx.artifacts.append(
        OperationArtifact(
            kind="curvature_report",
            payload={"object": target.Name, "faces": rows, "sampling": "parameter midpoint",
                     "grid_samples_per_side": samples},
        )
    )


def _curvature_vertices(ctx: HandlerContext, target) -> None:
    """``CAD.CURVATURE`` with ``vertices`` and/or ``teeth``: what Curvature Map draws, read in a worker (SM-32).

    ``vertices`` is {face index (1-based, as text): [[x, y, z] or [x, y, z, u, v], ...]} in the shape's own
    coordinates (identity placement, where Part tessellates); u, v are the point's face parameters when the
    caller knows them (BUG-2655). The ``curvature_vertices`` artifact gives, per face, [k1, k2] (convex positive,
    1/mm) or None per point. ``teeth`` is {"samples": n, "edges": [edge index, ...] (empty: every edge)}; the
    ``curvature_teeth`` artifact gives `curvature_map.teeth` of those edges (BUG-2656). Curvature Map sends its
    view mesh and combed edges here (BUG-2653: read on the GUI thread they held it ~2 min on the pavilion); a
    read, so it runs in a worker and changes nothing.
    """
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415
    from . import curvature_map  # noqa: PLC0415

    shape = target.Shape.copy()
    shape.Placement = _foamcad().Placement()
    vertices = ctx.command.params.get("vertices")
    if vertices is not None:
        if not isinstance(vertices, dict):
            raise GeometryError("CAD.CURVATURE: vertices must map a face index to a list of [x, y, z] points")
        count = len(shape.Faces)
        points = {}
        for key, row in vertices.items():
            try:
                index = int(str(key).removeprefix("Face"))
            except ValueError:
                raise GeometryError(f"CAD.CURVATURE: vertices key {key!r} is not a face index") from None
            if not 1 <= index <= count:
                raise GeometryError(f"CAD.CURVATURE: Face{index} does not exist on {target.Name}")
            if not isinstance(row, (list, tuple)) or any(not isinstance(p, (list, tuple)) or len(p) not in (3, 5)
                                                         for p in row):
                raise GeometryError(
                    f"CAD.CURVATURE: vertices of Face{index} must be [x, y, z] or [x, y, z, u, v] points")
            points[index] = row
        found = curvature_map.vertex_principal(shape, points)
        principal = {str(index): [None if k is None else [float("%.9g" % k[0]), float("%.9g" % k[1])]
                                  for k in row]
                     for index, row in found.items()}
        ctx.artifacts.append(
            OperationArtifact(
                kind="curvature_vertices",
                payload={"object": target.Name, "principal": principal,
                         "points": sum(len(row) for row in points.values())},
            )
        )
    wanted = ctx.command.params.get("teeth")
    if wanted is not None:
        low, high = curvature_map.COMB_SAMPLES_RANGE
        samples = wanted.get("samples") if isinstance(wanted, dict) else None
        if isinstance(samples, bool) or not isinstance(samples, int) or not low <= samples <= high:
            raise GeometryError(f"CAD.CURVATURE: teeth samples must be a whole number {low}..{high}")
        indices = wanted.get("edges") or ()
        edges = shape.Edges
        for index in indices:
            if isinstance(index, bool) or not isinstance(index, int) or not 1 <= index <= len(edges):
                raise GeometryError(f"CAD.CURVATURE: Edge{index} does not exist on {target.Name}")
        picked = [edges[i - 1] for i in indices] if indices else list(edges)
        drawn = curvature_map.teeth([e for e in picked if not e.Degenerated], samples)
        ctx.artifacts.append(OperationArtifact(kind="curvature_teeth", payload={"object": target.Name, **drawn}))


# ------------------------------------------------------------- registration

from .sketch_operations import (  # noqa: E402
    add_sketch_constraint,
    create_sketch_geometry,
    delete_sketch_geometry,
    remove_sketch_constraint,
    replace_sketch_geometry,
    sketch_fillet,
)
from .assembly_operations import HANDLERS as ASSEMBLY_HANDLERS  # noqa: E402
from .assembly_configs import HANDLERS as CONFIG_HANDLERS  # noqa: E402
from .assembly_scale import refuse_lightweight  # noqa: E402
from .surface_analysis import surface_continuity, surface_deviation  # noqa: E402

#: artifact-1 operation_id -> handler. The Facade rejects any ID absent from
#: the capability matrix, so this mapping cannot drift into advertising an
#: operation with no declared geometry class, safety, or corpus (6.8).
HANDLERS: dict[str, Any] = {
    "CAD.PRIMITIVE.CREATE": create_primitive,
    "CAD.SKETCH.CREATE": create_sketch,
    "CAD.SKETCH.CONSTRAIN": create_rectangle_sketch,
    "CAD.SKETCH.GEOMETRY.CREATE": create_sketch_geometry,
    "CAD.SKETCH.GEOMETRY.DELETE": delete_sketch_geometry,
    "CAD.SKETCH.GEOMETRY.REPLACE": replace_sketch_geometry,
    "CAD.SKETCH.CONSTRAINT.ADD": add_sketch_constraint,
    "CAD.SKETCH.CONSTRAINT.REMOVE": remove_sketch_constraint,
    "CAD.SKETCH.FILLET": sketch_fillet,
    "CAD.PAD": pad,
    "CAD.REVOLVE": revolve,
    "CAD.BOOLEAN.FUSE": fuse,
    "CAD.BOOLEAN.CUT": cut,
    "CAD.BOOLEAN.COMMON": common,
    "CAD.BODY.MERGE": body_merge,
    "CAD.FILLET": fillet,
    "CAD.FILLET.VARIABLE": fillet_variable,
    "CAD.CHAMFER": chamfer,
    "CAD.DRAFT": draft,
    "CAD.DATUM.CREATE": create_datum,
    "CAD.DATUM.EDIT": edit_datum,
    "CAD.MEASURE": measure,
    "CAD.INTERFERENCE": interference,
    "CAD.CLEARANCE": clearance,
    "CAD.WALL_THICKNESS": wall_thickness,
    "CAD.CURVATURE": curvature,
    "CAD.SURFACE.CONTINUITY": surface_continuity,
    "CAD.SURFACE.DEVIATION": surface_deviation,
}


def _all_handlers() -> dict:
    """HANDLERS plus the feature set.

    Imported here rather than at module top because features.py imports from
    this module; a top-level import would be circular.
    """
    from .features import FEATURE_HANDLERS  # noqa: PLC0415

    from .assembly_configs import guard  # noqa: PLC0415 - BUG-067: collapse before a pose edit
    from .curves import CURVE_HANDLERS  # noqa: PLC0415 - SM-12..16
    from .network import NETWORK_HANDLERS  # noqa: PLC0415 - SM-21
    from .blend import BLEND_HANDLERS  # noqa: PLC0415 - SM-24
    from .surface_utils import SURFACE_UTILITY_HANDLERS  # noqa: PLC0415 - SM-25
    from .sew import SEW_HANDLERS  # noqa: PLC0415 - SM-26
    from .match import MATCH_HANDLERS  # noqa: PLC0415 - SM-27
    from .reference_image import REFERENCE_IMAGE_HANDLERS  # noqa: PLC0415 - SM-42
    from .surface_edit import SURFACE_EDIT_HANDLERS  # noqa: PLC0415 - SM-40
    from .surface_create import SURFACE_CREATE_HANDLERS  # noqa: PLC0415 - B3 SF-3 boundary/ruled/planar/profile
    from .surface_rework import SURFACE_REWORK_HANDLERS  # noqa: PLC0415 - B3 SF-5/6 untrim, delete face, rebuild, NURBS, orient
    from .symmetric import SYMMETRIC_HANDLERS  # noqa: PLC0415 - SM-44
    from .surface_deform import DEFORM_HANDLERS  # noqa: PLC0415 - B4 SF-9 transform, fair, deform, flatten
    from .assembly_scale import HANDLERS as SCALE_HANDLERS  # noqa: PLC0415 - AS-8 lightweight/suppress/large-mode
    from .sketch3d import SKETCH3D_HANDLERS  # noqa: PLC0415 - SK-7 3D sketch
    from .style_spline import STYLE_HANDLERS  # noqa: PLC0415 - SF-1 style-spline editor
    from .curve_ext import CURVE_EXT_HANDLERS  # noqa: PLC0415 - D5 SF-2 offset/trim/on-surface/mesh-section curves
    from .sweep_two_rail import SWEEP2_HANDLERS  # noqa: PLC0415 - D5 SF-6 two-rail sweep
    from .tolerance_report import TOLERANCE_HANDLERS  # noqa: PLC0415 - D5 SF-10 per-edge tolerance report
    from .datum_analysis import DATUM_ANALYSIS_HANDLERS  # noqa: PLC0415 - FT-15/17/18 datums, compare, draft
    from .solid_features import SOLID_FEATURE_HANDLERS  # noqa: PLC0415 - B1 FT-5/13 boundary boss, rib, thread, scale, split line, dome, wrap
    from .part_properties import PART_PROPERTY_HANDLERS  # noqa: PLC0415 - D6 PM-6 material/density/custom properties, PM-3 rename/comment
    from .display_properties import DISPLAY_HANDLERS  # noqa: PLC0415 - BUG-2262 view-provider properties
    from .camera_ops import CAMERA_HANDLERS  # noqa: PLC0415 - BUG-2293 exact cameras, photo match, headless render
    from .bim_ops import BIM_HANDLERS  # noqa: PLC0415 - BUG-1001 building elements as facade operations
    from .assembly_mate_refs import HANDLERS as MATEREF_HANDLERS  # noqa: PLC0415 - BUG-1052 mate references
    from .feature_folders import HANDLERS as FOLDER_HANDLERS  # noqa: PLC0415 - BUG-1074 folders for Body features
    from .link_array import LINK_ARRAY_HANDLERS  # noqa: PLC0415 - PLAN-029 D3 link arrays with suppression
    from .feature_relations import FEATURE_RELATION_HANDLERS  # noqa: PLC0415 - BUG-2498 relations between features
    from ..scene.handlers import SCENE_HANDLERS  # noqa: PLC0415 - PLAN-028 A1/A2/A4 scene, lights, grid

    return guard({**HANDLERS, **FEATURE_HANDLERS, **ASSEMBLY_HANDLERS, **CONFIG_HANDLERS,
                  **LINK_ARRAY_HANDLERS,  # PLAN-029 D3
                  **CURVE_HANDLERS, **NETWORK_HANDLERS, **BLEND_HANDLERS,
                  **SURFACE_UTILITY_HANDLERS, **SEW_HANDLERS, **MATCH_HANDLERS,
                  **REFERENCE_IMAGE_HANDLERS, **SURFACE_EDIT_HANDLERS, **SURFACE_CREATE_HANDLERS, **SURFACE_REWORK_HANDLERS, **SYMMETRIC_HANDLERS, **DEFORM_HANDLERS, **SCALE_HANDLERS,
                  **SKETCH3D_HANDLERS, **STYLE_HANDLERS, **CURVE_EXT_HANDLERS, **SWEEP2_HANDLERS, **TOLERANCE_HANDLERS, **DATUM_ANALYSIS_HANDLERS, **SOLID_FEATURE_HANDLERS, **PART_PROPERTY_HANDLERS, **DISPLAY_HANDLERS, **CAMERA_HANDLERS, **BIM_HANDLERS, **MATEREF_HANDLERS, **FOLDER_HANDLERS, **FEATURE_RELATION_HANDLERS, **SCENE_HANDLERS,
                  "CAD.SURFACE.THICKEN": _typed_thicken_sources(SURFACE_UTILITY_HANDLERS["CAD.SURFACE.THICKEN"])})


def _typed_thicken_sources(handler):
    """BUG-291: a Thicken source that names no object or no such face is a typed refusal
    (MISSING_REFERENCE), not a bare geometry error with no code."""
    import re  # noqa: PLC0415

    def checked(ctx: HandlerContext) -> None:
        raw = ctx.command.params.get("source")
        for ref in ([raw] if isinstance(raw, str) else raw if isinstance(raw, (list, tuple)) else ()):
            name, _, sub = str(ref).partition(".")
            obj = _doc(ctx).getObject(name)
            if obj is None:
                raise input_error(GeometryError(
                    f"{ctx.command.command_id}: no object named {name!r} in document {_doc(ctx).Name!r}"),
                    "MISSING_REFERENCE")
            faces = getattr(getattr(obj, "Shape", None), "Faces", None)
            match = re.fullmatch(r"Face([0-9]+)", sub) if sub else None
            if sub and (match is None or faces is None or not 1 <= int(match.group(1)) <= len(faces)):
                raise input_error(GeometryError(f"{ctx.command.command_id}: {ref} is not a face of {name}"),
                                  "MISSING_REFERENCE" if match else "INVALID_INPUT")
        handler(ctx)

    return checked


def register_all(facade: Facade) -> list[str]:
    """Register every FC3 CAD handler. Returns the operation IDs bound."""
    handlers = _all_handlers()
    for operation_id, handler in handlers.items():
        facade.register(operation_id, handler)
    # SM-01b: the batch runs other handlers through the facade's own checks,
    # so it is bound per facade rather than listed in HANDLERS.
    from ..facade.batch import make_handler  # noqa: PLC0415 - batch imports dispatch
    facade.register("CAD.BATCH", make_handler(facade))
    return sorted([*handlers, "CAD.BATCH"])
