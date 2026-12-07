# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3637: leaving a sketch whose edit broke a dependent feature takes the edit back.

CAD.SKETCH.CONSTRAINT.SET refuses an edit that breaks a downstream feature ("<Sketch> broke N dependent object(s):
...", NS3). A sketch edited in its own task panel (a datum typed in the Constraints list, a dragged point) is
committed by the Sketcher when the sketch is left, outside the facade: on M5 (PLAN-026 R833) Constraint5 60 -> 65
left "Recompute failed -- Revolution: Wire is not closed." and a stale Body, with the edit kept.

`begin` (the sketch enters edit) notes which objects are already broken and the document's undo depth. `finish`
(the sketch left edit) waits until the closing recompute has been applied -- inline for the task panel's Close, on
a worker when the broker froze it (Sketcher_LeaveSketch) -- and if a dependent of the sketch is newly broken it
undoes the steps of the edit session (the same native undo as Ctrl+Z), rebuilds, and says why. Under Hold Rebuild
nothing is rebuilt, so nothing is found broken. Something else done in the document meanwhile (its undo depth moved)
leaves the edit alone: an undo then would take the user's newer step.
"""

from __future__ import annotations

try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: How often and how long `finish` waits for a brokered recompute (ms, attempts): 5 minutes in all.
POLL_MS = 100
POLL_LIMIT = 3000

_STATE: dict = {}  # document name -> {"sketch", "broken", "undo"}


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


def undo_steps(at_edit, now) -> int:
    """Undo steps the edit session added (pure)."""
    return max(0, int(now) - int(at_edit))


def refusal_text(sketch_label, details, undone) -> str:
    """The notice for a refused sketch edit (pure). `details`: one "Label: reason" per broken dependent."""
    text = tr("Not applied: {sketch} broke {count} dependent object(s): {details}.").format(
        sketch=sketch_label, count=len(details), details="; ".join(d.rstrip(". ") for d in details))
    if undone:
        return text + " " + tr("The sketch edit was undone.") + "\n"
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
    doc = sketch.Document
    _STATE[doc.Name] = {"sketch": sketch.Name, "broken": broken_names(_dependents(sketch)),
                        "undo": int(getattr(doc, "UndoCount", 0) or 0)}


def finish(sketch) -> None:  # pragma: no cover - GUI
    """The sketch left edit: check once the Sketcher has closed its transaction (after this signal)."""
    from PySide import QtCore  # noqa: PLC0415

    doc_name = sketch.Document.Name
    state = _STATE.pop(doc_name, None)
    if state is None or state["sketch"] != sketch.Name:
        return
    QtCore.QTimer.singleShot(0, lambda: _check(doc_name, state, None, 0))


def _check(doc_name, state, closed_undo, attempt) -> None:  # pragma: no cover - GUI
    import FoamApp  # noqa: PLC0415
    from PySide import QtCore  # noqa: PLC0415

    doc = FoamApp.listDocuments().get(doc_name)
    sketch = doc.getObject(state["sketch"]) if doc is not None else None
    if sketch is None or doc_name in _STATE:  # closed, deleted, or the sketch (or another) is in edit again
        return
    depth = int(getattr(doc, "UndoCount", 0) or 0)
    if closed_undo is None:
        closed_undo = depth
    elif depth != closed_undo:  # the user went on meanwhile: an undo would take their newer step
        FoamApp.Console.PrintLog(f"[FoamCAD] sketch close check of {sketch.Label} dropped: the document moved on\n")
        return
    from . import job_host, native_tasks  # noqa: PLC0415

    if still_rebuilding(doc_name in native_tasks._pending, job_host.in_flight(doc_name)):  # noqa: SLF001
        if attempt < POLL_LIMIT:
            QtCore.QTimer.singleShot(POLL_MS, lambda: _check(doc_name, state, closed_undo, attempt + 1))
        return
    dependents = _dependents(sketch)
    broken = newly_broken(dependents, state["broken"])
    if not broken:
        return
    from foamcad.cad.feature_repair import lost_references  # noqa: PLC0415

    if heal_first(broken, lost_references(doc), state.get("healed")):
        # BUG-4219: SkFl H 80 -> 90 renamed the flange face HoleSketch003 stands on; DOC.RECOMPUTE re-attaches it
        # (no undo step), so refuse only what is still broken after that
        state["healed"] = True
        native_tasks.heal_lost_dressups(doc, label="Leave Sketch")
        QtCore.QTimer.singleShot(POLL_MS, lambda: _check(doc_name, state, closed_undo, attempt + 1))
        return
    details = [_detail(obj) for obj in broken]
    steps = undo_steps(state["undo"], closed_undo)
    for _ in range(steps):
        doc.undo()
    from .statusbar import user_error  # noqa: PLC0415

    notice = "[FoamCAD] " + refusal_text(sketch.Label, details, bool(steps))
    report = native_tasks._report("Sketch edit undone", doc)  # noqa: SLF001
    if steps and native_tasks.recompute_scheduled(doc, then=said_after(report, lambda: user_error(notice)),
                                                  label="Sketch edit undone") is not None:
        return  # BUG-4376: said once the rebuild is reported; said before, its "Recompute: done" took the status line
    user_error(notice)


def said_after(report, say):
    """``then`` of the rebuild after the undo (pure): the rebuild's own report first, then the refusal (BUG-4376)."""
    def then(result):
        report(result)
        say()
    return then
