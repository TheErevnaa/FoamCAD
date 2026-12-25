"""Native drawing entry with camera restoration and empty-draft cleanup."""
import math

import FoamApp
import FoamGui
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def _return_to_design():
    """Select the Design ribbon page after native drawing has finished."""
    try:
        from . import i18n, ribbon

        shell = getattr(ribbon, "_SHELL", (None,))[0]
        tabs = getattr(shell, "_foamcad_tabs", None)
        if tabs is None:
            return
        for index in range(tabs.count()):
            if i18n.tab_key(tabs, index) == "Design":
                if tabs.currentIndex() != index:
                    tabs.setCurrentIndex(index)
                return
    except Exception as exc:  # noqa: BLE001 - ribbon is presentation only
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] could not return to Design after drawing: {exc}\n"
        )


def _constraint_ids(sketch, attribute):
    try:
        return tuple(int(i) for i in (getattr(sketch, attribute, ()) or ()))
    except Exception:  # noqa: BLE001 - a sketch mid-teardown answers nothing
        return ()


_LENGTH_KINDS = ("Distance", "DistanceX", "DistanceY", "Radius", "Diameter")


def _datum_text(constraint) -> str:
    """BUG-3594: the dimension's value ("25 mm"), so a numbered constraint can be found on the drawing."""
    value = getattr(constraint, "Value", None)
    kind = getattr(constraint, "Type", "")
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return ""
    if kind in _LENGTH_KINDS:
        return f"{value:.4g} mm"
    if kind == "Angle":
        return f"{math.degrees(value):.4g} deg"
    return ""


def _constraint_names(sketch, ids):
    """``3 (Parallel), 4 (Horizontal)`` -- the numbers the Constraints list shows."""
    try:
        constraints = list(sketch.Constraints)
    except Exception:  # noqa: BLE001
        constraints = []
    named = []
    for number in ids:
        constraint = constraints[number - 1] if 0 < number <= len(constraints) else None
        kind = getattr(constraint, "Type", "")
        name = getattr(constraint, "Name", "")
        detail = ", ".join(part for part in (name, kind, _datum_text(constraint)) if part)
        named.append(f"{number} ({detail})" if detail else str(number))
    return ", ".join(named)


def solver_report(sketch):
    """What the sketch's last solve says is wrong, or None (TI-C-010).

    Returns ``(level, text, conflicting)``. ``conflicting`` holds the 1-based
    constraint numbers the solver blamed, the same numbers the native
    Constraints list and ``ConstraintN`` sub-element names use.
    """
    conflicting = _constraint_ids(sketch, "ConflictingConstraints")
    malformed = _constraint_ids(sketch, "MalformedConstraints")
    redundant = _constraint_ids(sketch, "RedundantConstraints")
    partial = _constraint_ids(sketch, "PartiallyRedundantConstraints")
    parts = []
    if conflicting:
        parts.append(tr("over-constrained, conflicting constraints {names}").format(
            names=_constraint_names(sketch, conflicting)))
    if malformed:
        parts.append(tr("malformed constraints {names}").format(names=_constraint_names(sketch, malformed)))
    if redundant:
        parts.append(tr("redundant constraints {names}").format(names=_constraint_names(sketch, redundant)))
    if partial:
        parts.append(tr("partially redundant constraints {names}").format(
            names=_constraint_names(sketch, partial)))
    if not parts:
        return None
    label = getattr(sketch, "Label", "") or getattr(sketch, "Name", "Sketch")
    level = "error" if conflicting or malformed else "warning"
    text = tr("[FoamCAD] {label}: {problems}. Delete one of them or make it a reference (K, X).").format(
        label=label, problems="; ".join(parts))
    return level, text, conflicting


#: The last report shown, keyed by (document, sketch), so the tick below
#: speaks once per change rather than every 350 ms.
_SOLVER_SHOWN = {}


def resolved_text(label, before, after, redundant=False):
    """The line for a conflict that went away (BUG-4192).

    ``before``/``after`` are the constraint counts at the last report and now.
    A conflicting new dimension is taken out when its value is refused; when the
    count fell, say that constraints were removed instead of only "resolved".
    ``redundant``: the last report named only redundant constraints (no conflict),
    which Auto remove redundants takes out (BUG-4257/4267: it read "conflicts").
    """
    removed = (before or 0) - (after or 0)
    if removed > 0 and redundant:
        return tr("[FoamCAD] {Label}: {n} redundant constraint(s) removed; they repeated what the other "
                  "constraints already fix (Auto remove redundants)\n").format(Label=label, n=removed)
    if removed > 0:
        return tr("[FoamCAD] {Label}: constraint conflicts resolved; {n} constraint(s) removed "
                  "(a new dimension whose value conflicts is not kept; make it a reference, K, X, "
                  "to keep it as a measurement)\n").format(Label=label, n=removed)
    return tr("[FoamCAD] {Label}: constraint conflicts resolved\n").format(Label=label)


def solver_feedback_step(shown, key, report, count, label, refusals=0):
    """What the tick says for one sketch now (pure; *shown* is ``_SOLVER_SHOWN``, updated in place).

    Returns ``(level, text)`` -- level ``"error"``/``"warning"``/``"message"`` -- or None to stay quiet.
    *refusals* is the status bar's running count of tool refusals (``statusbar.refusal_count``). BUG-4267/4192
    (R12-B): the Dimension tool refused a repeated or conflicting new dimension (its own notice), and the cleared
    report then read "redundant constraint(s) removed ... (Auto remove redundants)" over it, which nothing had
    removed. When a refusal came after the last report, the clearing says nothing.
    """
    text = report[1] if report else ""
    previous, before, was_warning, seen = shown.get(key, (None, count, False, refusals))
    if previous == text:
        return None
    shown.clear()
    shown[key] = (text, count, bool(report) and report[0] == "warning", refusals)
    if report is None:
        if previous and refusals == seen:
            return "message", resolved_text(label, before, count, redundant=was_warning)
        return None
    return report[0], text + "\n"


def poll_solver_feedback():  # pragma: no cover - GUI
    """Name and select conflicting constraints of the sketch in edit (TI-C-010).

    Called from the ribbon's enablement tick. Reads the solver's own verdict;
    it never edits the sketch.
    """
    gui = FoamGui.activeDocument()
    in_edit = gui.getInEdit() if gui is not None else None
    sketch = getattr(in_edit, "Object", None)
    from . import sketch_status_chip

    sketch_status_chip.refresh(sketch if sketch is not None and str(
        getattr(sketch, "TypeId", "")).startswith("Sketcher::") else None)
    if sketch is None or not str(getattr(sketch, "TypeId", "")).startswith("Sketcher::"):
        _SOLVER_SHOWN.clear()
        return
    key = (sketch.Document.Name, sketch.Name)
    report = solver_report(sketch)
    count = len(getattr(sketch, "Constraints", None) or ())
    from .statusbar import refusal_count, user_error, user_message, user_warning

    said = solver_feedback_step(_SOLVER_SHOWN, key, report, count, sketch.Label, refusal_count())
    if said is None:
        return
    level, text = said
    {"error": user_error, "warning": user_warning}.get(level, user_message)(text)
    if report is None:
        return
    conflicting = report[2]
    if conflicting:
        # Highlight exactly what the native "click to select" link would.
        FoamGui.Selection.clearSelection()
        for number in conflicting:
            FoamGui.Selection.addSelection(
                sketch.Document.Name, sketch.Name, f"Constraint{number}")


def _sketch_in_edit(document):  # pragma: no cover - GUI
    gui = FoamGui.getDocument(document.Name) if document is not None else None
    in_edit = gui.getInEdit() if gui is not None else None
    return getattr(in_edit, "Object", None)


def redraw_sketch_in_edit(facade, child, result, in_edit=_sketch_in_edit):
    """``foamcad.sched.adopt.POST_APPLY`` hook (BUG-4314): geometry a routed facade command added to the sketch open
    in edit arrived as a worker's change set, and nothing solved the master's sketch, so the edit view (which redraws
    only after a solve) did not draw it. Solves that sketch when the result changed it; returns its name or None."""
    sketch = in_edit(getattr(facade, "_document", None))
    if sketch is None or not str(getattr(sketch, "TypeId", "")).startswith("Sketcher::"):
        return None
    names = {getattr(ref, "identifier", None) for ref in (*getattr(result, "created", ()), *getattr(result, "modified", ()))
             if getattr(ref, "kind", "object") == "object"}
    if sketch.Name not in names:
        return None
    sketch.solve()
    return sketch.Name


#: Sketches whose region sync and selection hand-over the next finished edit must skip.
_SKIP_REGION_SYNC = set()


def skip_region_sync(name):
    """Make the draw session's cleanup leave sketch ``name`` alone once (SK-5)."""
    _SKIP_REGION_SYNC.add(name)


#: BUG-3730: (document, sketch) pairs opened by `begin`, whose own cleanup runs the region sync when they are left.
_DRAWING = set()


def native_edit_sync(owned, skipped, dependents_are_regions):
    """BUG-3730: whether a sketch that left edit mode outside a `begin` session gets its region sync (pure).

    Only `begin` (New Sketch) ran CAD.SKETCH.REGION.SYNC, so a sketch opened by Edit Sketch, Sketch Mode or a
    double-click in the tree was left as a bare outline with no region to pick, and an existing region went stale.
    *owned*: a `begin` session handles it; *skipped*: Extrude Region took it; *dependents_are_regions*: nothing
    but its own derived region objects uses it (a sketch consumed by a Pad keeps no extra surface)."""
    return not owned and not skipped and bool(dependents_are_regions)


def _only_regions_use(sketch):
    """True when every object that uses ``sketch`` is one of its derived region objects (SourceSketch link)."""
    for user in getattr(sketch, "InList", ()) or ():
        source = getattr(user, "SourceSketch", None)
        if source is None or getattr(source, "Name", None) != sketch.Name:
            return False
    return True


#: (document, sketch) whose region sync has not settled, and the tool waiting for a sketch to be finished.
_SYNCING: set = set()
_WAITING = [None]
_NOTE = [""]


def said_tool_started(text, report, prompt):
    """Say that the sketch was finished to start a tool (pure: ``report`` writes the Report view line, ``prompt``
    is ``statusbar.notify``).

    A warning in the prompt: it makes room for the whole sentence and the tool's own hint does not cover it. A
    message in the Report view (BUG-4712): a console warning also raises the notification bubble along the
    window's bottom edge, which in a narrow window lies over the Options panel's Done; a press on the bubble only
    closes it, so the first Done of the tool just opened (Helix) did nothing."""
    report(text)
    prompt(text, "warning")


def finish_then(title, start):  # pragma: no cover - GUI
    """PLAN-032 D2 (BUG-4657): finish the open sketch as Leave Sketch does, then ``start()`` the tool chosen, once
    the sketch's surfaces are made and selected. A tool opened over an open sketch closed itself at once and left
    the sketch's Line tool drawing under the next clicks."""
    from PySide import QtCore

    from . import native_tasks
    from .sketch_fillet import sketch_in_edit
    from .statusbar import notify

    sketch = sketch_in_edit()
    document, label = sketch.Document, sketch.Label
    key = (document.Name, sketch.Name)
    token = _WAITING[0] = object()
    _NOTE[0] = ""
    timer = QtCore.QTimer(FoamGui.getMainWindow())
    idle, ticks = [0], [0]

    def settled():
        ticks[0] += 1
        try:
            same = _WAITING[0] is token and FoamApp.ActiveDocument is document
            # the broker's own closing recompute of Leave Sketch comes before the tool
            open_still = same and (sketch_in_edit() is not None or document.Name in native_tasks._pending)
        except ReferenceError:
            same = open_still = False
        idle[0] = 0 if open_still or key in _DRAWING or key in _SYNCING else idle[0] + 1
        if same and idle[0] < 2 and ticks[0] < 400:  # 20 s: a sketch that cannot be left keeps its edit
            return
        timer.stop()
        timer.deleteLater()
        if _WAITING[0] is token:
            _WAITING[0] = None
        if not same or open_still:
            return
        start()
        said = tr("Finished {sketch} to start {tool}.").format(sketch=label, tool=title)
        said_tool_started("[FoamCAD] %s\n" % " ".join(filter(None, (said, _NOTE[0]))), FoamApp.Console.PrintMessage,
                          notify)

    timer.timeout.connect(settled)

    def leave():
        native_tasks.run_command("Sketcher_LeaveSketch")
        timer.start(50)

    QtCore.QTimer.singleShot(0, leave)  # outside the chosen command's own transaction guard (BUG-2770)


def region_note(payload):
    """D3 (BUG-4663): what a region sync has to tell about the sketch's lines, or "" (pure)."""
    lines = list(payload.get("left_out") or ())
    if not lines:
        return ""
    shown = ", ".join(lines[:5]) + (", ..." if len(lines) > 5 else "")
    if payload.get("result"):
        return tr("{count} line(s) bound no closed area and were left out of the surface: {lines}").format(
            count=len(lines), lines=shown)
    return tr("No surface made: the sketch has no closed area yet (open: {lines})").format(lines=shown)


def _stale_region(document, name):
    """True when sketch ``name`` has a region object that waits for the edit's recompute."""
    sketch = document.getObject(name)
    regions = [o for o in getattr(sketch, "InList", ()) if getattr(o, "SourceSketch", None) is not None]
    return bool(regions) and any("Touched" in o.State for o in [sketch, *regions])


def _sync_regions(document, name):
    """Run CAD.SKETCH.REGION.SYNC on sketch ``name`` and select its region (or the sketch) when it settles.

    BUG-4916: regions the sketch has already follow it in a recompute, which is no undo step; the sync then finds
    them as they are and only selects them. Run first, it made them again as a step on top of the user's edit."""
    from PySide import QtCore

    from . import native_tasks
    from .statusbar import user_warning

    def select(result):
        # BUG-2421: runs when REGION.SYNC settles (now, or when a routed worker ends).
        outcome = None
        if result is not None and result.succeeded:
            note = next((region_note(artifact.payload) for artifact in result.artifacts
                         if artifact.kind == "sketch_region_sync"), "")
            _NOTE[0] = note
            if note:
                # after the command's own closing status line, which would replace it
                QtCore.QTimer.singleShot(0, lambda: user_warning("[FoamCAD] %s\n" % note))
            payload = next(
                (
                    artifact.payload for artifact in result.artifacts
                    if artifact.kind == "sketch_region_sync"
                    and artifact.payload.get("result")
                ),
                None,
            )
            if payload is not None:
                outcome = {
                    "object": document.getObject(payload["result"]),
                    "subelement": payload.get("subelement"),
                }
        FoamGui.Selection.clearSelection()
        if outcome is not None and outcome.get("object") is not None:
            target_obj = outcome["object"]
            subelem = outcome.get("subelement")
            if subelem:
                FoamGui.Selection.addSelection(document.Name, target_obj.Name, subelem)
            else:
                FoamGui.Selection.addSelection(document.Name, target_obj.Name)
        else:
            FoamGui.Selection.addSelection(document.Name, name)
        _SYNCING.discard(key)

    def sync(_recomputed=None):
        if FoamApp.ActiveDocument is not document:  # closed or left while the recompute ran
            _SYNCING.discard(key)
            return
        try:
            # Geometry derived from a finished sketch must use the
            # same transaction/history path as a toolbar action or an
            # agent request.  This callback owns only the native edit
            # lifecycle and selection presentation.
            when_done(invoke("CAD.SKETCH.REGION.SYNC", source=name), select)
        except Exception as exc:
            FoamApp.Console.PrintLog(f"[FoamCAD] sketch region sync: {exc}\n")
            select(None)

    def rebuild():
        try:
            if document.Name in native_tasks._pending:  # Leave Sketch's own recompute is still to come
                QtCore.QTimer.singleShot(50, rebuild)
            elif (FoamApp.ActiveDocument is document and _stale_region(document, name)
                    and not document.RecomputesFrozen):
                when_done(native_tasks.recompute_scheduled(document, label="Leave Sketch"), sync)
            else:
                sync()
        except ReferenceError:  # the document was closed meanwhile
            _SYNCING.discard(key)

    from .commands import invoke, when_done

    key = (document.Name, name)
    _SYNCING.add(key)
    rebuild()


def sketch_left_edit(document, name):  # pragma: no cover - GUI
    """BUG-3730: the Gui observer's slotResetEdit for a sketch (any entry path). Decided now, while a `begin`
    session's own 150 ms cleanup cannot have run yet; the sync itself runs on the next event-loop turn."""
    from PySide import QtCore

    owned = (document.Name, name) in _DRAWING
    skipped = name in _SKIP_REGION_SYNC
    if skipped and not owned:
        _SKIP_REGION_SYNC.discard(name)  # Extrude Region on a sketch opened by Edit Sketch: consumed here
    # BUG-3817: the Sketcher's Close recomputes natively after this slot, so a fillet the edit renamed edges under
    # stays "Invalid edge link" unless DOC.RECOMPUTE re-attaches it (looked at once that recompute has run)
    QtCore.QTimer.singleShot(0, lambda: _heal_after_leave(document))
    if owned or skipped:
        return
    QtCore.QTimer.singleShot(0, lambda: _after_native_edit(document, name))


def _heal_after_leave(document):  # pragma: no cover - GUI
    try:
        if FoamApp.getDocument(document.Name) is not document:
            return
        if FoamGui.getDocument(document.Name).getInEdit() is not None:
            return  # still editing: the leave that follows decides
    except ReferenceError:
        return
    from .native_tasks import heal_lost_dressups

    heal_lost_dressups(document, label="Leave Sketch")


def _after_native_edit(document, name):  # pragma: no cover - GUI
    try:
        if FoamApp.getDocument(document.Name) is not document:
            return
        sketch = document.getObject(name)
        if sketch is None or not sketch.GeometryCount:
            return
        if FoamGui.getDocument(document.Name).getInEdit() is not None:
            return  # another edit began at once (e.g. Edit Sketch on a second sketch)
        if native_edit_sync(False, False, _only_regions_use(sketch)):
            _sync_regions(document, name)
    except ReferenceError:
        return


def discard_route(empty, created_revision, head):
    """BUG-3256: how a new sketch left with nothing drawn goes away. ``"undo"`` when the facade's head is still the
    revision that created it, under only the drawing's own checkpoints (the create is taken back: 0 undo steps for a cancel), ``"discard"`` when something
    was committed since (the empty sketch is removed as a step of its own), None when it is kept."""
    if not empty:
        return None
    return "undo" if created_revision is not None and str(created_revision) == str(head) else "discard"


def _discard(document, name, created_revision):
    """Take an empty new sketch away (BUG-3256): undo its create when nothing came after it, else discard it."""
    from .commands import invoke, session
    head = None
    try:
        from foamcad.facade.history import undo_target
        head = undo_target(session(document))  # the head, or the create under the drawing's own checkpoints
    except Exception:  # noqa: BLE001 - no facade for the document: the discard step still removes it
        pass
    if discard_route(True, created_revision, head) == "undo":
        result = invoke("DOC.HISTORY.UNDO")
        if result is not None and getattr(result, "succeeded", False) and document.getObject(name) is None:
            return
    if document.getObject(name) is not None:
        invoke("CAD.SKETCH.DISCARD_EMPTY", object=name)


def begin(document, name, *, created=False, revision=None):
    """Open sketch ``name`` for drawing. ``revision``: the facade revision that created it (BUG-3256)."""
    from PySide import QtCore
    from .ribbon import _face_the_sketch

    gui = FoamGui.getDocument(document.Name)
    if gui.getInEdit() is not None:
        gui.resetEdit()
    view = gui.activeView()
    camera = view.getCamera()
    if not gui.setEdit(name):
        raise RuntimeError(tr("Could not enter drawing on {name}").format(name=name))
    _face_the_sketch(gui)
    key = (document.Name, name)  # read now: a closed document's Name is gone by the time cleanup fails
    _DRAWING.add(key)
    timer = QtCore.QTimer(FoamGui.getMainWindow())

    def finished():
        try:
            if FoamApp.getDocument(document.Name) is not document:
                _DRAWING.discard(key)  # REV-G (BUG-3989): every exit drops the mark
                timer.stop()
                timer.deleteLater()
                return
            if gui.getInEdit() is not None or FoamApp.ActiveDocument is not document:
                return
            timer.stop()
            _DRAWING.discard((document.Name, name))
            obj = document.getObject(name)
            discard = (created and obj is not None and not obj.GeometryCount
                       and not obj.ConstraintCount and not obj.InList)
            view.setCamera(camera)
            if name in _SKIP_REGION_SYNC:
                # Extrude Region has started Pull on the sketch itself: no
                # derived region, and the selection stays as that tool set it.
                _SKIP_REGION_SYNC.discard(name)
                timer.deleteLater()
                return
            if discard:
                _discard(document, name, revision)
            elif obj is not None and (created or _only_regions_use(obj)):  # BUG-4916: a Pad's sketch gets no surface
                _sync_regions(document, name)
            if obj is not None and not discard and _WAITING[0] is None:  # a chosen Surface tool keeps its tab
                _return_to_design()
            timer.deleteLater()
        except ReferenceError:
            _DRAWING.discard(key)
            timer.stop()
            timer.deleteLater()
        except Exception as exc:
            _DRAWING.discard(key)
            timer.stop()
            FoamApp.Console.PrintWarning(f"[FoamCAD] Drawing cleanup: {exc}\n")
            timer.deleteLater()

    timer.timeout.connect(finished)
    timer.start(150)
    if created:
        # PLAN-021 A3-05: a new sketch opens drawing: Line is armed (Esc drops it, A3-04 keeps the sketch open).
        QtCore.QTimer.singleShot(0, lambda: _arm_line(gui, name))
    return True


def _arm_line(gui, name):  # pragma: no cover - GUI
    """Start the stock Line tool if the new sketch is still the one in edit."""
    try:
        editing = gui.getInEdit()
        if editing is None or editing.Object.Name != name:
            return
        from .native_tasks import run_command  # noqa: PLC0415 - stock Sketcher tool, ledger NF-037

        run_command("Sketcher_CreateLine")
    except (ReferenceError, RuntimeError, AttributeError):
        return
