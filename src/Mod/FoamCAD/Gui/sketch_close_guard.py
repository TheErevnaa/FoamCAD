# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3637: leaving a sketch whose edit broke a dependent feature takes the edit back.

CAD.SKETCH.CONSTRAINT.SET refuses an edit that breaks a downstream feature ("<Sketch> broke N dependent object(s):
...", NS3). A sketch edited in its own task panel (a datum typed in the Constraints list, a dragged point) is
committed by the Sketcher when the sketch is left, outside the facade: on M5 (PLAN-026 R833) Constraint5 60 -> 65
left "Recompute failed -- Revolution: Wire is not closed." and a stale Body, with the edit kept.

`begin` (the sketch enters edit) notes which objects are already broken and starts counting the steps the edit
commits, undoes and redoes (`SessionSteps`; the undo depth stands still once the list is full, BUG-4837). `finish`
(the sketch left edit) waits until the closing recompute has been applied -- inline for the task panel's Close, on
a worker when the broker froze it (Sketcher_LeaveSketch) -- and if a dependent of the sketch is newly broken it
undoes the steps of the edit session (the same native undo as Ctrl+Z), rebuilds, and says why; an edit of more steps
than the undo list keeps cannot be taken back whole and is left. Under Hold Rebuild nothing is rebuilt, so nothing is
found broken. Something else done in the document meanwhile (another step counted) leaves the edit alone: an undo then
would take the user's newer step.
"""

from __future__ import annotations

try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: How often and how long `finish` waits for a brokered recompute (ms, attempts): 5 minutes in all.
POLL_MS = 100
POLL_LIMIT = 3000

_STATE: dict = {}  # document name -> {"sketch", "broken", "steps"}


class SessionSteps:
    """Document observer: the undo steps of *document* made since the sketch entered edit (BUG-4837)."""

    def __init__(self, document, pending=False, sketch=None):
        self.document = document
        self.sketch = sketch
        self.pending = bool(pending)  # a step begun before the edit (New Sketch) lands during it: not the edit's own
        self.own = 0      # steps of the edit on the undo list
        self.below = 0    # older steps the user undid meanwhile
        self.changes = 0  # every step counted, so a later one shows

    def slotChangedObject(self, obj, prop):  # noqa: N802 - FoamCAD API
        """BUG-5142: a constraint is stored before it is solved: Horizontal and Vertical first turn the shape."""
        if prop == "Constraints" and obj.Name == self.sketch and obj.Document.Name == self.document:
            from foamcad.cad.sketch_turn import turn_for_new_constraint  # noqa: PLC0415

            if obj.Document.HasPendingTransaction:  # a command adds it: not undo, redo or the edit's end
                turn_for_new_constraint(obj)

    def slotCommitTransaction(self, document):  # noqa: N802 - FoamCAD API
        if document.Name == self.document:
            self.changes += 1
            if self.pending:
                self.pending = False
            else:
                self.own += 1

    def slotUndoDocument(self, document):  # noqa: N802
        if document.Name == self.document:
            self.changes += 1
            if self.own:
                self.own -= 1
            else:
                self.below += 1

    def slotRedoDocument(self, document):  # noqa: N802
        if document.Name == self.document:
            self.changes += 1
            if self.below:
                self.below -= 1
            else:
                self.own += 1

    def slotAbortTransaction(self, document):  # noqa: N802
        if document.Name == self.document:
            self.pending = False


def broken_names(objects) -> set:
    """Names of `objects` a recompute left Invalid or in error (pure)."""
    names = set()
    for obj in objects:
        state = getattr(obj, "State", None) or ()
        if "Invalid" in state or "Error" in state:
            names.add(getattr(obj, "Name", ""))
    return names


def newly_broken(dependents, before) -> list:
    """The dependents broken now that were not broken before the edit, in the given order (pure)."""
    now = broken_names(dependents)
    return [obj for obj in dependents if getattr(obj, "Name", "") in now and getattr(obj, "Name", "") not in before]


def still_rebuilding(brokered, jobs) -> bool:
    """Whether the closing recompute is still to come (pure): the broker still holds its freeze, or a job of the
    document is running or queued (its result is applied on the GUI thread as the job leaves the list). A failed
    feature stays Touched after its recompute, so Touched says nothing here."""
    return bool(brokered) or bool(jobs)


def heal_first(broken, lost, healed) -> bool:
    """BUG-4219: whether to let DOC.RECOMPUTE re-attach the broken dependents before refusing (pure): once, and
    only when one of them is a lost reference it heals (a hole sketch whose support face was renamed)."""
    lost = set(lost)
    return not healed and any(getattr(obj, "Name", "") in lost for obj in broken)


def undo_steps(own, listed) -> int:
    """How many steps to undo (pure): the edit's *own*, or none when the undo list (*listed* steps) no longer holds
    them all (BUG-4837)."""
    return own if own <= listed else 0


def refusal_text(sketch_label, details, undone, lost=0) -> str:
    """The notice for a refused sketch edit (pure). `details`: one "Label: reason" per broken dependent; `lost`: the
    edit's steps when they are more than the undo list keeps."""
    text = tr("Not applied: {sketch} broke {count} dependent object(s): {details}.").format(
        sketch=sketch_label, count=len(details), details="; ".join(d.rstrip(". ") for d in details))
    if undone:
        return text + " " + tr("The sketch edit was undone.") + "\n"
    if lost:
        return text + " " + tr("The sketch edit could not be undone: its {count} steps are more than the undo list "
                               "keeps; edit the sketch again.").format(count=lost) + "\n"
    return text + " " + tr("The sketch edit could not be undone (it left no undo step); edit the sketch again or use "
                           "Undo.") + "\n"


def _detail(obj) -> str:
    try:
        from foamcad.cad.handlers import _failure_detail  # noqa: PLC0415
    except ImportError:  # pragma: no cover - no kernel: the state is still a reason
        return f"{getattr(obj, 'Label', '?')}: {', '.join(getattr(obj, 'State', ()) or ())}"
    return _failure_detail(obj)


def _dependents(sketch):
    try:
        return list(sketch.InListRecursive)
    except (AttributeError, RuntimeError, ReferenceError):
        return []


def begin(sketch) -> None:  # pragma: no cover - GUI
    import FoamApp  # noqa: PLC0415

    doc = sketch.Document
    _stop_counting(_STATE.pop(doc.Name, None))
    steps = SessionSteps(doc.Name, doc.HasPendingTransaction, sketch.Name)
    FoamApp.addDocumentObserver(steps)
    from foamcad.cad.feature_repair import lost_links  # noqa: PLC0415
    from foamcad.param import handlers as param  # noqa: PLC0415

    dependents = _dependents(sketch)
    loose = [obj for obj in dependents if obj.TypeId in param._LOOSE_DRESSUPS]  # noqa: SLF001
    broken, lost = broken_names(dependents), lost_links(doc)
    _STATE[doc.Name] = {"sketch": sketch.Name, "broken": broken | lost, "at_risk": lost - broken, "steps": steps,
                        "loose": param._dressup_snapshot(doc, loose)}  # noqa: SLF001


def _stop_counting(state) -> None:  # pragma: no cover - GUI
    import FoamApp  # noqa: PLC0415

    if state is not None:
        FoamApp.removeDocumentObserver(state["steps"])


def finish(sketch) -> None:  # pragma: no cover - GUI
    """The sketch left edit: check once the Sketcher has closed its transaction (after this signal)."""
    from PySide import QtCore  # noqa: PLC0415

    doc_name = sketch.Document.Name
    state = _STATE.pop(doc_name, None)
    if state is None or state["sketch"] != sketch.Name:
        _stop_counting(state)
        return
    QtCore.QTimer.singleShot(0, lambda: _check(doc_name, state, None, 0))


def _check(doc_name, state, closed, attempt) -> None:  # pragma: no cover - GUI
    """Look at the sketch's dependents, now or (while they are still being rebuilt) again later."""
    if not _checked(doc_name, state, closed, attempt):
        _stop_counting(state)


def _checked(doc_name, state, closed, attempt) -> bool:  # pragma: no cover - GUI
    """The check itself; True when it will look again."""
    import FoamApp  # noqa: PLC0415
    from PySide import QtCore  # noqa: PLC0415

    doc = FoamApp.listDocuments().get(doc_name)
    sketch = doc.getObject(state["sketch"]) if doc is not None else None
    if sketch is None or doc_name in _STATE:  # closed, deleted, or the sketch (or another) is in edit again
        return False
    steps = state["steps"]
    if closed is None:
        closed = steps.changes
    elif steps.changes != closed:  # the user went on meanwhile: an undo would take their newer step
        FoamApp.Console.PrintLog(f"[FoamCAD] sketch close check of {sketch.Label} dropped: the document moved on\n")
        return False
    from . import job_host, native_tasks  # noqa: PLC0415

    if still_rebuilding(doc_name in native_tasks._pending, job_host.in_flight(doc_name)):  # noqa: SLF001
        if attempt >= POLL_LIMIT:
            return False
        QtCore.QTimer.singleShot(POLL_MS, lambda: _check(doc_name, state, closed, attempt + 1))
        return True
    dependents = _dependents(sketch)
    _follow_loose(doc, state.pop("loose", {}))
    broken = newly_broken(dependents, state["broken"])
    if not broken:
        _say_lost([obj for obj in dependents if obj.Name in state["at_risk"] and not obj.isValid()])
        return False
    from foamcad.cad.feature_repair import lost_references  # noqa: PLC0415

    if heal_first(broken, lost_references(doc), state.get("healed")):
        # BUG-4219: SkFl H 80 -> 90 renamed the flange face HoleSketch003 stands on; DOC.RECOMPUTE re-attaches it
        # (no undo step), so refuse only what is still broken after that
        state["healed"] = True
        native_tasks.heal_lost_dressups(doc, label="Leave Sketch")
        QtCore.QTimer.singleShot(POLL_MS, lambda: _check(doc_name, state, closed, attempt + 1))
        return True
    details = [_detail(obj) for obj in broken]
    own = steps.own
    undone = undo_steps(own, int(doc.UndoCount))
    for _ in range(undone):
        doc.undo()
    from .statusbar import user_error  # noqa: PLC0415

    notice = "[FoamCAD] " + refusal_text(sketch.Label, details, bool(undone), own)
    report = native_tasks._report("Sketch edit undone", doc)  # noqa: SLF001
    if not undone or native_tasks.recompute_scheduled(doc, then=said_after(report, lambda: user_error(notice)),
                                                      label="Sketch edit undone") is None:
        user_error(notice)  # BUG-4376: else said once the rebuild is reported; "Recompute: done" took the status line
    return False


def _follow_loose(doc, snapshot) -> None:  # pragma: no cover - GUI
    """BUG-5054: a file saved up to 1.1.6 can hold a loose fillet or chamfer whose edge has no readable name: it is
    lost at the next edit, whatever that is. Put it back as CAD.SKETCH.CONSTRAINT.SET does."""
    import FoamApp  # noqa: PLC0415
    from foamcad.param import handlers as param  # noqa: PLC0415

    for name in param._follow_dressup_edges(doc, snapshot):  # noqa: SLF001
        FoamApp.Console.PrintWarning(f"{name}: its edges were re-attached by geometry after the edit (the same edges, "
                                     f"found again on the rebuilt shape)\n")


def _say_lost(failed) -> None:  # pragma: no cover - GUI
    """BUG-5054: these do not refuse the edit (their edges have no readable name), but their loss is not silent."""
    if not failed:
        return
    from foamcad.cad.feature_repair import lost_text  # noqa: PLC0415
    from .i18n import kernel_words  # noqa: PLC0415
    from .statusbar import user_warning  # noqa: PLC0415

    user_warning("[FoamCAD] " + kernel_words(lost_text(failed)) + "\n")


def said_after(report, say):
    """``then`` of the rebuild after the undo (pure): the rebuild's own report first, then the refusal (BUG-4376)."""
    def then(result):
        report(result)
        say()
    return then
