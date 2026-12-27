# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P7-DRW: drawing geometry in the GUI process without a wait.

TechDraw runs hidden-line removal (HLR) on a worker thread in the GUI and reports back through the Qt event loop, so a
view has no edges right after ``recompute``.  Nothing here waits, sleeps or processes events: ``when_geometry_ready``
polls on a ``QTimer.singleShot`` chain and calls back, and ``after_apply`` is the hook that restarts TechDraw's own HLR
for the views a pool worker just created or changed (their edges are not part of a change set).

BUG-4262: drawing operations that run in this process (instant and pinned ones, e.g. any drawing of a document that
links other files) never force HLR inline either; ``watch_pending`` reports a view they left drawing if it ends up
with no visible edges, and ``views_busy`` lets the scheduler hold such an operation until the views it reads settle.
"""

from __future__ import annotations

import time

#: Poll interval: starts here, grows by 1.5x per miss up to ``MAX_MS``.
START_MS = 50
MAX_MS = 250


def _qt_schedule(delay_ms, fn):  # pragma: no cover - GUI
    from PySide import QtCore  # noqa: PLC0415

    QtCore.QTimer.singleShot(int(delay_ms), fn)


def _state(view):
    """``"ready"``, ``"empty"``, ``"pending"`` (``handlers.view_state`` in this GUI process) or ``"gone"`` when the
    view object was deleted while we waited."""
    from foamcad.drawing.handlers import view_state  # noqa: PLC0415

    try:
        return view_state(view, gui=True)
    except ReferenceError:  # the view was deleted while we waited
        return "gone"
    except Exception:  # noqa: BLE001 - a view that cannot say is not drawn yet
        return "pending"


def when_geometry_ready(view, callback, timeout_s=60.0, *, schedule=None, clock=time.monotonic):
    """Call ``callback(view)`` once TechDraw has finished drawing the view with visible edges, or ``callback(None)``
    when it finished with none, after ``timeout_s``, or when the view was deleted.  Never blocks; ``callback`` runs
    from a timer tick, or at once when the view is already settled.  ``schedule(delay_ms, fn)`` and ``clock`` are
    injectable for tests."""
    schedule = schedule or _qt_schedule
    deadline = clock() + timeout_s

    def settled(state):
        if state == "ready":
            callback(view)
            return True
        if state in ("gone", "empty"):
            callback(None)
            return True
        return False

    def tick(delay):
        if settled(_state(view)):
            return
        if clock() >= deadline:
            callback(None)
        else:
            nxt = min(MAX_MS, delay * 1.5)
            schedule(delay, lambda: tick(nxt))

    if not settled(_state(view)):
        schedule(START_MS, lambda: tick(START_MS * 1.5))


def recompute_later(view, *, schedule=None):
    """``foamcad.drawing.handlers.RECOMPUTE_LATER``: recompute ``view`` once TechDraw has finished drawing it."""
    def again(_drawn):
        try:
            view.recompute()
        except ReferenceError:  # deleted meanwhile
            pass

    when_geometry_ready(view, again, schedule=schedule)


def _has_hlr(obj):
    return str(getattr(obj, "TypeId", "")).startswith("TechDraw::DrawView") and hasattr(obj, "getVisibleEdges")


def views_in(doc, result):
    """The TechDraw views (objects with hidden-line geometry) a command result created or modified, in order."""
    views, seen = [], set()
    for ref in (*getattr(result, "created", ()), *getattr(result, "modified", ())):
        if getattr(ref, "kind", None) != "object" or ref.identifier in seen:
            continue
        seen.add(ref.identifier)
        obj = doc.getObject(ref.identifier)
        if obj is not None and _has_hlr(obj):
            views.append(obj)
    return views


def restart_geometry(doc, views, done=None, *, schedule=None):
    """Start TechDraw's own asynchronous HLR for ``views``: ``touch()`` then ``doc.recompute([view])``, one view per
    timer tick so no single GUI turn pays for more than one shape copy.  ``done()`` runs after every view has either
    produced its edges or timed out, so the caller can re-bind dimensions against the final geometry."""
    schedule = schedule or _qt_schedule
    queue = list(views)
    state = {"waiting": len(queue)}

    def settled(_view):
        state["waiting"] -= 1
        if state["waiting"] == 0 and done is not None:
            done()

    def step():
        view = queue.pop(0)
        try:
            view.touch()
            doc.recompute([view])
        except ReferenceError:
            settled(None)
            return
        when_geometry_ready(view, settled, schedule=schedule)
        if queue:
            schedule(0, step)

    if not queue:
        if done is not None:
            done()
        return
    schedule(0, step)


#: Drawing objects whose picture is made only by their own repaint: a change set installs their properties while
#: the object is restoring, and TechDraw's view providers skip every repaint of a restoring object.
REPAINT_TYPES = ("TechDraw::DrawViewSymbol", "TechDraw::DrawGeomHatch", "TechDraw::DrawWeldSymbol",
                 "TechDraw::DrawLeaderLine", "TechDraw::DrawRichAnno")


def repaint(doc, result, *, schedule=None, types=REPAINT_TYPES):
    """BUG-4703 / BUG-4704: draw the symbols, hatches and weld symbols a worker's result created or changed, and the
    notes and callouts with their leaders (BUG-4848: a refreshed one stayed on the sheet as it was).  Their
    ``execute`` only asks the sheet for a repaint (a hatch: of the view it fills), so ``touch()`` and a recompute of
    just these objects is that repaint.  It runs from a timer tick, never inside the apply call.  Returns the names
    queued."""
    names, seen = [], set()
    for ref in (*getattr(result, "created", ()), *getattr(result, "modified", ())):
        if getattr(ref, "kind", None) != "object" or ref.identifier in seen:
            continue
        seen.add(ref.identifier)
        obj = doc.getObject(ref.identifier)
        if obj is not None and str(getattr(obj, "TypeId", "")) in types:
            names.append(ref.identifier)
            leader = getattr(obj, "FcLeader", "")  # the result names the note, not its leader
            if leader and leader not in names:
                names.append(leader)

    def paint():
        try:
            found = [obj for obj in (doc.getObject(name) for name in names) if obj is not None]
            for obj in found:
                if obj.TypeId == "TechDraw::DrawGeomHatch":
                    from foamcad.drawing.notes import show_hatch  # noqa: PLC0415

                    show_hatch(obj)
                obj.touch()
            if found:
                doc.recompute(found)
        except ReferenceError:  # the document was closed meanwhile
            pass

    if names:
        (schedule or _qt_schedule)(0, paint)
    return names


def after_apply(facade, child, result, *, schedule=None):
    """``foamcad.sched.adopt.POST_APPLY`` hook: after a worker's result containing TechDraw views is installed, restart
    HLR on the master for those views, then refresh the drawing's tracked dimensions once the edges exist (R2).
    Symbols, hatches and weld symbols in the result are repainted at once (``repaint``)."""
    doc = facade._document
    views = views_in(doc, result)
    # BUG-5178: a dimension was last drawn half installed and has no line ends yet: a resolved one showed 0. A view
    # that is drawn again computes its dimensions itself.
    repaint(doc, result, schedule=schedule,
            types=REPAINT_TYPES if views else (*REPAINT_TYPES, "TechDraw::DrawViewDimension"))
    from foamcad.drawing.dims_ext import apply_ordinate_style  # noqa: PLC0415

    for ref in getattr(result, "created", ()):  # BUG-4898: the worker that made them has no arrows to switch off
        dim = doc.getObject(ref.identifier) if ref.kind == "object" else None
        if dim is not None:
            apply_ordinate_style(dim, getattr(dim, "FcSeries", ""))
    if not views:
        return

    def refresh():
        try:
            from foamcad.drawing import handlers  # noqa: PLC0415

            if handlers.has_tracked(doc.Objects):
                handlers.refresh_document(doc)
        except Exception:  # noqa: BLE001 - the next recompute's observer settles it
            pass

    restart_geometry(doc, views, refresh, schedule=schedule)


class OlderDrawings:
    """A drawing saved by an older version shows in the window what it prints as soon as it is open: its hatches
    (BUG-4897), ordinate dimensions (BUG-4898), detail titles (BUG-4893), leaders (BUG-4848) and the frame and title
    block of a sheet that was not shown yet (BUG-4961). An application
    observer; as in ``cad.material_names``, a document is looked at when it is first activated after it was read.
    Nothing in it reads as changed or in need of a recompute by that."""

    def __init__(self):
        self._created = set()

    def slotCreatedDocument(self, doc):  # noqa: N802 - observer API
        self._created.add(doc.Name)

    def slotDeletedDocument(self, doc):  # noqa: N802 - observer API
        self._created.discard(doc.Name)

    def slotActivateDocument(self, doc):  # noqa: N802 - observer API
        if doc.Name in self._created and not doc.Restoring and not doc.ApplyingChangeSet and doc.Objects:
            self._created.discard(doc.Name)
            show_as_printed(doc)


def show_as_printed(doc):  # pragma: no cover - GUI
    import FoamGui  # noqa: PLC0415
    from foamcad.drawing import assembly_handlers as AH, dims_ext as DX  # noqa: PLC0415
    from foamcad.drawing.notes import show_hatch  # noqa: PLC0415
    from foamcad.drawing.handlers import real_distance_reason  # noqa: PLC0415
    from foamcad.drawing.view_place import follow_reason, older_text  # noqa: PLC0415

    drawn = [obj for obj in doc.Objects if obj.TypeId.startswith("TechDraw::")]
    if not drawn:
        return
    for obj in drawn:  # F-8-2, F-8-3, F-8-7: said only; an older drawing is not changed by opening it
        reason = follow_reason(obj) or real_distance_reason(obj)
        if reason:
            _notify("%s: %s" % (obj.Label, _in_words(reason)))
    older = older_text(drawn)
    if older:
        _notify("%s: %s" % (doc.Label, _in_words(older)))
    gui = FoamGui.getDocument(doc.Name)
    clean = not gui.Modified
    for obj in drawn:
        due = "Touched" in obj.State
        role = getattr(obj, "FcRole", "")
        if obj.TypeId == "TechDraw::DrawGeomHatch" and role:
            show_hatch(obj)
        elif getattr(obj, "FcSeries", ""):
            DX.apply_ordinate_style(obj, obj.FcSeries)
        elif role == "detail" and not obj.Caption:
            obj.Caption = AH.view_title(obj)
        elif obj.TypeId == DX.LEADER and role and obj.AutoHorizontal:
            obj.AutoHorizontal = False
        elif obj.isDerivedFrom("TechDraw::DrawTemplate") and not obj.ViewObject.Visibility:
            # BUG-4961: a file made without a window opens with everything hidden, and a hidden template is missing from
            # Export PDF and Print All until the sheet is first shown; showing the sheet always draws it
            obj.ViewObject.Visibility = True
        else:
            continue
        if not due:
            obj.purgeTouched()
    if clean:
        gui.Modified = False


def _in_words(text):  # pragma: no cover - GUI
    try:
        from .i18n import kernel_words  # noqa: PLC0415
    except ImportError:  # FoamCAD's flat module path
        from i18n import kernel_words  # type: ignore[no-redef]  # noqa: PLC0415
    return kernel_words(text)


def pending_views(result):
    """Names of the views a command result left drawing on TechDraw's thread (``drawing_pending`` artifacts)."""
    from foamcad.drawing.handlers import PENDING_ARTIFACT  # noqa: PLC0415

    names = []
    for artifact in getattr(result, "artifacts", ()) or ():
        if getattr(artifact, "kind", None) == PENDING_ARTIFACT:
            names.extend(n for n in artifact.payload.get("views", ()) if n not in names)
    return names


def _notify(text):  # pragma: no cover - GUI
    try:
        from .statusbar import notify  # noqa: PLC0415
    except ImportError:  # FoamCAD's flat module path
        from statusbar import notify  # type: ignore[no-redef]  # noqa: PLC0415
    notify(text, "warning")


def watch_pending(doc, result, *, report=None, schedule=None, timeout_s=60.0, clock=time.monotonic):
    """BUG-4262: after a drawing operation that ran in this process committed with views still drawing, tell the
    user when one of them finishes with no visible edges (the check the handler could not wait for), or is still
    drawing after ``timeout_s``.  Never blocks.  ``report(text)`` defaults to a status-line warning."""
    report = report or _notify
    for name in pending_views(result):
        view = doc.getObject(name)
        if view is None:
            continue

        def done(ready, name=name):
            if ready is not None:
                return
            try:
                obj = doc.getObject(name)
            except Exception:  # noqa: BLE001 - the document was closed meanwhile
                return
            if obj is None:  # deleted or undone meanwhile
                return
            label, state = getattr(obj, "Label", name), _state(obj)
            if state == "empty":
                from foamcad.drawing.handlers import empty_advice  # noqa: PLC0415

                report("Drawing view %s has no visible edges; %s (Undo removes the view)" % (label, empty_advice(obj)))
            elif state == "pending":
                report("Drawing view %s is still being drawn after %d s; it shows on the sheet when it is done"
                       % (label, int(timeout_s)))

        when_geometry_ready(view, done, timeout_s=timeout_s, schedule=schedule, clock=clock)


#: How long the scheduler holds a drawing operation for views that are still drawing before it starts it anyway (the
#: handler then refuses in plain words if a view it reads is still not finished).
HOLD_LIMIT_S = 120.0

#: BUG-4432: a drawing operation that waited for views starts this long after the last one finished, so the GUI thread
#: has event-loop turns (paint, input) between drawing that view's result and the operation itself; without it the
#: two ran back to back as one block (906-face plate: about 1 s + 2 s with no turn between).
SETTLE_S = 0.1


def views_busy(doc):
    """Whether any drawing view of ``doc`` is still being drawn on TechDraw's thread (``waitingForResult``)."""
    for obj in getattr(doc, "Objects", ()) or ():
        if not str(getattr(obj, "TypeId", "")).startswith("TechDraw::"):
            continue
        probe = getattr(obj, "waitingForResult", None)
        if not callable(probe):
            continue
        try:
            if probe():
                return True
        except Exception:  # noqa: BLE001 - a view being deleted is not drawing
            continue
    return False


def pinned_hold(doc, clock=time.monotonic):
    """The scheduler's ``pinned_hold(task)`` for ``doc`` (BUG-4262): a drawing operation that runs in this process
    waits in the queue, without blocking, while a view of the document is still drawing (so it reads finished views
    and never makes TechDraw restart one), at most ``HOLD_LIMIT_S``."""
    def hold(task):
        if not str(getattr(task.command, "command_id", "")).startswith("DRAWING."):
            return False
        now = clock()
        first = task.extra.setdefault("hold_started", now)
        if now - first >= HOLD_LIMIT_S:
            return False
        if views_busy(doc):
            task.extra["views_idle_since"] = None
            return True
        if "views_idle_since" not in task.extra:
            return False  # never waited for a view: starts at once
        if task.extra["views_idle_since"] is None:
            task.extra["views_idle_since"] = now
        return now - task.extra["views_idle_since"] < SETTLE_S  # BUG-4432: a turn between the view and the operation
    return hold
