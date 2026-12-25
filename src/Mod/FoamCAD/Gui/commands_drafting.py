# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-6: the Drafting tab's FoamCAD commands (the Draft <-> Sketch bridge) and the tab's contextual helpers.

Every other Drafting button is a stock Draft command (``Draft_Line``, ``Draft_Move``...). The two converters
here call ``DRAFT.SKETCH.BRIDGE`` so the conversion is one facade step (one undo, journaled); their option
panel shows every option the operation has.
"""

from __future__ import annotations

try:
    from Gui.commands import _FoamCADCommand
    from Gui.drafting_panels import DIRECTIONS, bridge_fields, bridge_params, stretch_request, trim_request
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand  # type: ignore[no-redef]
    from drafting_panels import (  # type: ignore[no-redef]
        DIRECTIONS, bridge_fields, bridge_params, stretch_request, trim_request)
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]


def select_drafting_tab():  # pragma: no cover - GUI
    """Bring the contextual Drafting ribbon tab forward (it stays hidden in the compact preset until pinned)."""
    import FoamGui  # noqa: PLC0415

    install_draft_helpers()  # BUG-990, PLAN-021 A3-19
    window = FoamGui.getMainWindow()
    if window is None:
        return False
    from PySide import QtWidgets  # noqa: PLC0415

    from .i18n import tab_key  # noqa: PLC0415 - tab text is translated

    tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    if tabs is None:
        return False
    for index in range(tabs.count()):
        if tab_key(tabs, index) == "Drafting":
            tabs.setTabVisible(index, True)
            tabs.setCurrentIndex(index)
            return True
    return False


def install_draft_helpers():  # pragma: no cover - GUI
    """Everything FoamCAD adds to the stock Draft tools, idempotent: the facade routes of Trim/Extend, Stretch
    and Split (BUG-990/991) and typed points in every point prompt (PLAN-021 A3-19). To run before any Draft_*
    command starts."""
    from .draft_coords import install_coordinate_entry  # noqa: PLC0415
    from . import draft_placement  # noqa: PLC0415
    from .draft_route import route_draw_tools  # noqa: PLC0415 - M7 OD-4

    draft_placement.install()  # BUG-4769: before the routes, whose fallback is the commit they find
    route_draw_tools()

    route_draft_tools_through_facade()
    route_split_through_facade()
    installed = install_coordinate_entry()
    make_layer_manager_modeless()  # PLAN-021 A3-22
    install_draft_furniture()  # PLAN-021 A3-21
    install_quick_trim()  # PLAN-021 A3-23
    route_fillet_to_options()  # PLAN-021 A3-24
    route_path_array_to_options()  # M7 OD-7 (D-B080-1)
    install_grips()  # PLAN-021 layer lock and BUG-2604 quick trim (no Edit on selection: BUG-2938)
    install_draft_lifecycle()  # BUG-2746
    install_escape_cancels()  # BUG-3356
    report_working_plane()  # BUG-3363
    return installed


# ------------------------------------------------------------------ BUG-3363: Working Plane with a selection


def report_working_plane():  # pragma: no cover - GUI
    """BUG-3363 (W7-X7): with a selection, stock Working Plane takes the plane from it and ends at once, with no
    panel and no word (the button seemed to do nothing). It now says what it did. Idempotent."""
    try:
        from draftguitools import gui_selectplane  # noqa: PLC0415
    except ImportError:
        return False
    tool = gui_selectplane.Draft_SelectPlane
    if getattr(tool, "_foamcad_reported", False):
        return True
    original = tool.Activated

    def activated(self, *args, **kwargs):
        import FoamApp  # noqa: PLC0415
        import FoamGui  # noqa: PLC0415

        selected = FoamGui.Selection.hasSelection()
        result = original(self, *args, **kwargs)
        if selected and getattr(FoamApp, "activeDraftCommand", None) is not self:
            from .drafting_panels import working_plane_message  # noqa: PLC0415
            from .statusbar import user_message, user_warning  # noqa: PLC0415

            if FoamGui.Selection.hasSelection():  # the stock tool clears the selection only when it aligned
                user_warning("[FoamCAD] %s\n" % working_plane_message(False))
            else:
                import WorkingPlane  # noqa: PLC0415

                wp = WorkingPlane.get_working_plane(update=False)
                user_message("[FoamCAD] %s\n" % working_plane_message(True, wp.axis, wp.position))
        return result

    tool.Activated = activated
    tool._foamcad_reported = True
    return True


# ------------------------------------------------------------------ BUG-2746: a Draft tool ends with its panel


def _valid(widget):  # pragma: no cover - GUI
    import shiboken6  # noqa: PLC0415

    try:
        return shiboken6.isValid(widget)
    except TypeError:  # not a Qt object
        return False


def _live_forms(cmd):  # pragma: no cover - GUI
    import FoamGui  # noqa: PLC0415

    from .drafting_panels import panel_widgets  # noqa: PLC0415

    return [w for w in panel_widgets(cmd, getattr(FoamGui, "draftToolBar", None)) if _valid(w)]


def owns_dialog(cmd):  # pragma: no cover - GUI
    """Whether the task dialog on screen is *cmd*'s own panel (one of its forms is shown, or it is the form-less
    task Draft Edit shows)."""
    import FoamGui  # noqa: PLC0415

    if not FoamGui.Control.activeDialog():
        return False
    if any(w.isVisible() for w in _live_forms(cmd)):
        return True
    task = FoamGui.Control.activeTaskDialog()
    return task is not None and shows_draft_panel(cmd, getattr(FoamGui, "draftToolBar", None),
                                                  task.getDialogContent(), _live_forms(cmd))


def dumb_task_owner(bar, on_close_call):
    """The tool a form-less task of the toolbar *bar* belongs to: the owner of its close callback, or, for the
    toolbar's own ``finish`` (``editUi``), the tool the toolbar serves (``sourceCmd``)."""
    owner = getattr(on_close_call, "__self__", None)
    return getattr(bar, "sourceCmd", None) if owner is bar else owner


def holds_dumb_task(cmd, bar, content):
    """W1-B2 (BUG-2938): Draft Edit's panel is the toolbar's form-less task (``makeDumbTask``: a Close button and at
    most an *extra* widget), which `panel_widgets` cannot see. It is *cmd*'s when it was made for *cmd*
    (`dumb_task_owner`) and the dialog on screen shows exactly that task's content (*content*: the task boxes
    ``getDialogContent`` hands back, each holding a form)."""
    owner, extra = getattr(bar, "foamcadDumbTask", (None, None))
    if cmd is None or owner is not cmd:
        return False
    content = list(content)
    return content == [] if extra is None else (len(content) == 1 and (content[0] is extra
                                                                        or _holds(content[0], extra)))


def shows_draft_panel(cmd, bar, content, forms):
    """W1-B2 sweep (early_end_probe): whether the dialog showing *content* (its widgets) is *cmd*'s: one of its
    *forms*, Draft's shared panel of the toolbar *bar* while that is on (the next point prompt of Arc by 3 Points),
    or its form-less task (`holds_dumb_task`). Read from the content (task boxes holding the forms), not from
    visibility: the next panel was not shown yet when the previous one's deletion was handled, and the tool was
    ended."""
    content = list(content)
    if holds_dumb_task(cmd, bar, content):
        return True
    mine = [form for form in forms if form is not None]
    if bar is not None and getattr(bar, "isTaskOn", False) and getattr(bar, "baseWidget", None) is not None:
        mine.append(bar.baseWidget)
    return any(widget is form or _holds(widget, form) for widget in content for form in mine)


def _holds(widget, form):
    """Whether the dialog content *widget* (the task box ``getDialogContent`` hands back) holds *form*."""
    holds = getattr(widget, "isAncestorOf", None)
    try:
        return bool(holds is not None and holds(form))
    except (RuntimeError, TypeError):  # a deleted widget, or not a Qt one
        return False


def clear_point_prompt(bar):
    """W1-B2 (early_end_probe): the toolbar *bar*'s point callback (a Snapper.getPoint prompt) goes with the tool
    that asked for it, as Draft's offUi clears it; a stale one sent the next tool's typed point to the ended tool.
    Returns whether one was set."""
    if bar is None or getattr(bar, "pointcallback", None) is None:
        return False
    bar.pointcallback = None
    return True


def watch_tool(cmd):  # pragma: no cover - GUI
    """Connect the destruction of *cmd*'s panel forms to `_panel_gone` (once per form)."""
    from PySide import QtCore  # noqa: PLC0415

    for form in _live_forms(cmd):
        if form.property("foamcadDraftWatch"):
            continue
        form.setProperty("foamcadDraftWatch", True)
        form.destroyed.connect(lambda *_a, c=cmd: QtCore.QTimer.singleShot(0, lambda: _panel_gone(c)))


def _after_close():  # pragma: no cover - GUI
    """After a Python ``Gui.Control.closeDialog()`` (a script, an MCP client, Draft itself): when no Draft step is
    queued (Draft swaps panels between a tool's phases through its queue), a running Draft tool whose panel went
    ends now, so the caller's next call sees it ended. The deferred `_panel_gone` covers the other routes."""
    import FoamApp  # noqa: PLC0415

    try:
        from draftutils import todo  # noqa: PLC0415
    except ImportError:
        return
    cmd = getattr(FoamApp, "activeDraftCommand", None)
    if cmd is not None and not todo.ToDo.itinerary and not _finishing(cmd) and not _live_forms(cmd):
        _panel_gone(cmd)


def _finishing(cmd, depth=1):
    """Whether *cmd* is being ended further up the call stack: its own finish() or completed() (OrthoArray, Hatch...
    close their panel from it), or `end_draft_tool` for it. Those spin the event loop (end_all_events) between taking
    the view callbacks off and clearing them; ending *cmd* again from there removed the same callbacks twice, and the
    view's removal released a reference it no longer held (BUG-3084: the array tools' completed()). The search
    starts *depth* frames up (1: the caller)."""
    import sys  # noqa: PLC0415

    frame = sys._getframe(depth)
    while frame is not None:
        name, local = frame.f_code.co_name, frame.f_locals
        if (name in ("finish", "completed") and local.get("self") is cmd) or (
                name == "end_draft_tool" and local.get("cmd") is cmd):
            return True
        frame = frame.f_back
    return False


def _panel_gone(cmd, tries=10):  # pragma: no cover - GUI
    """A panel form of *cmd* was deleted. Once the event loop has run Draft's own queued steps: if the tool
    showed its next panel (Scale's factors, the next phase of a tool), watch that one; else the panel was
    closed by another route (Edit Sketch's prompt, document close, the API) and the tool ends."""
    import FoamApp  # noqa: PLC0415

    if getattr(FoamApp, "activeDraftCommand", None) is not cmd:
        return  # it finished through its own panel
    if _finishing(cmd):
        return  # its finish spins the event loop (end_all_events); a second finish crashed Point
    try:
        from draftutils import todo  # noqa: PLC0415
    except ImportError:  # outside FoamCAD (unit tests): nothing is queued
        todo = None
    if todo is not None and todo.ToDo.itinerary and tries > 0:  # Draft's own steps (its next panel) are queued
        from PySide import QtCore  # noqa: PLC0415

        QtCore.QTimer.singleShot(20, lambda: _panel_gone(cmd, tries - 1))
        return
    if owns_dialog(cmd):
        watch_tool(cmd)
        return
    end_draft_tool(cmd)


def release_call(tool, call):
    """BUG-3084: the view callback *call* that *tool* is about to take off stops being its ``call``. Stock Draft's
    ``end_callbacks`` cleared only its own argument, so a second finish (or Scale's finish after its typed base point
    had taken the callback off) removed it from the view again, and the view released a reference it no longer held:
    the callable was freed while the tool still pointed at it, and the next ``self.call = None`` corrupted the heap
    (the access violations in tracker code, BUG-3084/3085). Cleared before the removal, which spins the event loop.
    Returns whether it was the tool's ``call``."""
    if call is None or call is not getattr(tool, "call", None):
        return False
    tool.call = None
    return True


def scale_takes_call_off(tool):
    """Whether stock Scale's ``numericInput`` takes the tool's view callback off this time: the typed or picked base
    point (not in pick mode) and the third point of a picked reference distance (two points already there)."""
    if getattr(tool, "call", None) is None:
        return False
    return not getattr(tool, "pickmode", False) or len(getattr(tool, "node", ())) == 2


def drop_point_request(snapper):
    """W1-B2 sweep: a tool that asked the Snapper for a point (Arc by 3 Points) and was ended another way left the
    Snapper's click and move callbacks in the view, so the next click fed the ended tool (its tracker was finalized
    a second time). They go with the tool; its point callback is not called. Returns whether any were there."""
    click, move = getattr(snapper, "callbackClick", None), getattr(snapper, "callbackMove", None)
    if not (click or move):
        return False
    from pivy import coin  # noqa: PLC0415

    try:
        if click:
            snapper.view.removeEventCallbackPivy(coin.SoMouseButtonEvent.getClassTypeId(), click)
        if move:
            snapper.view.removeEventCallbackPivy(coin.SoLocation2Event.getClassTypeId(), move)
    except (AttributeError, RuntimeError):  # the view is gone, and its callbacks with it
        pass
    snapper.callbackClick = snapper.callbackMove = None
    return True


def end_draft_tool(cmd):  # pragma: no cover - GUI
    """Finish the Draft tool *cmd* now: its view callbacks, trackers and snapper go and it stops being the active
    Draft command. A dialog that is not its own (a sketch opened meanwhile) is left alone: the tool's finish sees
    no dialog and Draft's queued closes are dropped. Its own panel, if still shown, closes now, so the next tool
    can show its panel at once (BUG-2938)."""
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    from .drafting_panels import ClosingControl, NoDialog, drop_dialog_closes  # noqa: PLC0415

    if _finishing(cmd, 2):
        # BUG-3119: its own finish is under way up the stack (Esc's `end_if_same` fired while stock end_callbacks
        # spun the event loop). Ending it again from there finalized its ghosts twice; Draft's queued
        # _removeSwitch(None) raised, and that error's notification covered the ribbon and took the next click.
        return
    try:
        from draftutils import todo  # noqa: PLC0415
    except ImportError:
        return
    own = owns_dialog(cmd)
    doc = getattr(cmd, "doc", None)
    try:
        alive = doc is not None and doc.Name in FoamApp.listDocuments()
    except (RuntimeError, ReferenceError):
        alive = False
    if not alive:  # its document closed: nothing may be committed to another one
        for name in ("commitList", "commit_list"):
            if getattr(cmd, name, None):
                setattr(cmd, name, [])
    start = len(todo.ToDo.itinerary)
    control = FoamGui.Control
    real = control._control if isinstance(control, ClosingControl) else control
    FoamGui.Control = NoDialog(real)
    try:  # the array tools take their view callbacks off in completed(), which then calls finish()
        getattr(cmd, "completed", cmd.finish)()
    except Exception as exc:  # noqa: BLE001 - a half-finished tool must still stop being active
        FoamApp.Console.PrintLog("[FoamCAD] %s finish: %s\n" % (type(cmd).__name__, exc))
    finally:
        FoamGui.Control = control
    todo.ToDo.itinerary[start:] = drop_dialog_closes(todo.ToDo.itinerary[start:])
    if getattr(FoamApp, "activeDraftCommand", None) is cmd:
        FoamApp.activeDraftCommand = None
    drop_point_request(getattr(FoamGui, "Snapper", None))
    bar = getattr(FoamGui, "draftToolBar", None)
    clear_point_prompt(bar)
    if bar is not None and getattr(bar, "sourceCmd", None) is cmd:
        bar.sourceCmd = None
        bar.isTaskOn = False
    if own and control.activeDialog():
        control.closeDialog()


def menu_done(bar, cmd):
    """W1-B2 sweep (BUG-2938): a Draft command that asks through the toolbar's popup menu (Add to Layer, Move to
    Group) ends once its menu closed, an entry chosen or the menu dismissed: stock left it the active Draft command
    and the toolbar's source for good, so Esc never ended it. Returns whether it was ended."""
    import FoamApp  # noqa: PLC0415

    if cmd is None:
        return False
    if getattr(bar, "sourceCmd", None) is cmd:
        bar.sourceCmd = None
    if getattr(FoamApp, "activeDraftCommand", None) is not cmd:
        return False
    end_draft_tool(cmd)
    return True


def end_for_menu(bar, cmd):
    """W1-B2 sweep (BUG-2938): a Draft command that asks through the toolbar's popup menu (Add to Layer) is never
    the active Draft command, so starting it left the running tool (Draft Edit) alive with the toolbar's source
    taken over; that tool could then no longer end from its own panel. The running tool ends before the menu
    shows, and *cmd* stays the toolbar's source for the menu entry. Returns the tool ended, or None."""
    import FoamApp  # noqa: PLC0415

    previous = getattr(FoamApp, "activeDraftCommand", None)
    if previous is None or previous is cmd:
        return None
    end_draft_tool(previous)
    bar.sourceCmd = cmd
    return previous


def focus_panel(forms, focus):
    """W1-B2 sweep: Esc reaches a task panel only through the focus (the task view's key handling); the array tools
    left it on the ribbon button, so Esc did not cancel them. Stock Hatch focuses its form for that; the first of
    *forms* gets the focus the same way unless *focus* (the focus widget) is already in one of them (Draft's point
    fields). Returns whether the focus was moved."""
    forms = [form for form in forms if form.isVisible()]
    if not forms or any(form is focus or form.isAncestorOf(focus) for form in forms):
        return False
    forms[0].setFocus()
    return True


def focus_step(cmd, active, owned, forms, focus):
    """One try at giving *cmd*'s panel the focus (`focus_panel`): "stop" when *cmd* is no longer the *active*
    Draft command, "wait" while its dialog is not *owned* or none of its *forms* is shown yet (OrthoArray's panel
    was not shown one event-loop turn after it started), else "done"."""
    if active is not cmd:
        return "stop"
    if not owned or not any(form.isVisible() for form in forms):
        return "wait"
    focus_panel(forms, focus)
    return "done"


def install_escape_cancels():  # pragma: no cover - GUI
    """BUG-3356: Esc in the view (the tool's own key callback) or in its panel (``DraftToolBar.escape``) cancels a
    multi-point Draft tool. Idempotent."""
    try:
        import DraftGui  # noqa: PLC0415
        from draftguitools import gui_beziers, gui_splines, gui_lines  # noqa: PLC0415
    except ImportError:
        return False
    from .drafting_panels import drop_unfinished  # noqa: PLC0415

    bar = DraftGui.DraftToolBar
    if getattr(bar, "_foamcad_escape_cancels", False):
        return True
    stock_escape = bar.escape

    def escape(self):
        cmd = getattr(self, "sourceCmd", None)
        if cmd is not None and _finishing(cmd):
            return None  # BUG-3466/3467: Esc reached the panel while the tool's own finish spins the event loop
        drop_unfinished(cmd)
        return stock_escape(self)

    bar.escape = escape
    bar._foamcad_escape_cancels = True
    for klass in (gui_lines.Wire, gui_splines.BSpline, gui_beziers.BezCurve, gui_beziers.CubicBezCurve):
        stock_action = getattr(klass, "action", None)  # Wire's is Line's: wrapped for Wire alone
        if stock_action is None:
            continue

        def action(self, arg, _stock=stock_action):
            if arg.get("Type") == "SoKeyboardEvent" and arg.get("Key") == "ESCAPE":
                drop_unfinished(self)
            return _stock(self, arg)

        klass.action = action
    return True


def end_active_draft_tool():
    """W1-B2 sweep: a FoamCAD tool that arms ends the Draft tool still running (Draft Line kept its panel and point
    callbacks when Pull armed). Returns the tool ended, or None. BUG-3466/3467: a tool whose own finish is further
    up the stack is left to it: Esc's deferred end (toolmode) ran inside that finish's spun event loop
    (end_all_events) and finished Arc / B-spline a second time; the outer finish then finalized its trackers again
    (Tracker._removeSwitch TypeError) or read its deleted temporary object, and FoamCAD crashed in Coin."""
    import FoamApp  # noqa: PLC0415

    cmd = getattr(FoamApp, "activeDraftCommand", None)
    if cmd is not None and not _finishing(cmd):  # BUG-3466/3467: never from inside the tool's own finish
        end_draft_tool(cmd)
    return cmd


def edit_given_back(saved, now):
    """BUG-3086: what gives a Draft input field its edit back after the window lost the activation. Gui::InputField
    rewrites its text from the number it last parsed when it loses the focus, even to another window; Draft's fields
    have no unit, so a typed point "-20,95" (the comma read as a group separator) became "-2095.00" and Enter gave X
    only (the first point was lost), and a selected "0.00 mm" lost its selection, so the next point was typed after
    it ("0.00 mm30,50", Arc by 3 Points). *saved* and *now* are (text, selection start or -1, selection length,
    cursor); returns None when nothing changed, else the text to set back and then the selection (start, length) or
    the cursor position."""
    if saved == now:
        return None
    text, start, length, cursor = saved
    return {"text": text if now[0] != text else None,
            "selection": (start, length) if start >= 0 and length else None,
            "cursor": None if start >= 0 and length else cursor}


def _edit_state(field):  # pragma: no cover - GUI
    return field.text(), field.selectionStart(), len(field.selectedText()), field.cursorPosition()


def keep_typed_point(bar):  # pragma: no cover - GUI
    """BUG-3086: the edit in the toolbar *bar*'s input fields (text, selection, cursor) survives the window losing the
    activation: it is given back (`edit_given_back`) once the field's own focus-out has rewritten it. A focus moved
    inside the window (Tab, a click elsewhere) keeps the stock behaviour. Idempotent per field."""
    from PySide import QtCore  # noqa: PLC0415

    for name in ("xValue", "yValue", "zValue", "lengthValue", "angleValue", "radiusValue"):
        field = getattr(bar, name, None)
        if field is None or field.property("foamcadKeepPoint"):
            continue
        field.setProperty("foamcadKeepPoint", True)

        class _Keep(QtCore.QObject):
            def eventFilter(self, watched, event):  # noqa: N802 - Qt API
                if (event.type() == QtCore.QEvent.FocusOut
                        and event.reason() == QtCore.Qt.ActiveWindowFocusReason):
                    saved = _edit_state(watched)
                    QtCore.QTimer.singleShot(0, lambda w=watched, e=saved: _give_back(w, e))
                return False

        keeper = _Keep(field)  # parented to the field: lives and dies with it
        field.installEventFilter(keeper)
        field._foamcad_keep_point = keeper
        if name == "yValue":
            class _Take(QtCore.QObject):
                def eventFilter(self, watched, event):  # noqa: N802 - Qt API
                    if event.type() == QtCore.QEvent.KeyPress and event.key() in (QtCore.Qt.Key_Return,
                                                                                    QtCore.Qt.Key_Enter):
                        return take_typed_point(bar, "yValue")
                    return False

            taker = _Take(field)
            field.installEventFilter(taker)
            field._foamcad_take_point = taker
    _keep_field_on_activation()


def take_typed_point(bar, which):  # pragma: no cover - GUI
    """BUG-2944: Enter in Draft's Y box takes the point (Z keeps what it shows; Tab reaches Z), where stock moved
    to Z and needed a third Enter. Enter in X keeps stock (a single value moves to Y; a whole point "x,y" is
    draft_coords'). Returns whether the key was handled."""
    if which != "yValue" or not (bar.sourceCmd or bar.pointcallback) or not bar.labelx.isVisible():
        return False
    import FoamApp  # noqa: PLC0415

    from .draft_coords import value_problem  # noqa: PLC0415

    if value_problem(bar.yValue.text(), FoamApp.Units.Quantity, bar.yValue, False):
        return False  # draft_coords' own check comes next and refuses it; the point was taken with the Y before
    bar.validatePoint()
    return True


def field_keeps_keyboard(activating, focus_child_in_task_panel):
    """BUG-2937 / W1-B3: whether the main window's ActivationChange skips FreeCAD's MainWindow::changeEvent, whose
    only work for it is re-activating the current MDI sub-window, which moves the keyboard into the 3D view. When
    the window gets the activation back (*activating*) and its focus child, the widget Qt gives the keyboard back
    to, is in the task panel (*focus_child_in_task_panel*: Draft's point fields, Hatch's Scale), it keeps the
    keyboard and its edit; the typed point was appended to the old text or went to the view (Arc by 3 Points,
    Stretch), and Hatch's typed scale went to the view. Anything else keeps the stock behaviour."""
    return bool(activating and focus_child_in_task_panel)


def _in_task_panel(widget):  # pragma: no cover - GUI
    while widget is not None:
        if widget.objectName() == "Tasks" or widget.metaObject().className() == "Gui::TaskView::TaskView":
            return True
        widget = widget.parentWidget()
    return False


def _keep_field_on_activation():  # pragma: no cover - GUI
    import FoamGui  # noqa: PLC0415
    from PySide import QtCore  # noqa: PLC0415

    window = FoamGui.getMainWindow()
    if window is None or window.property("foamcadKeepFieldOnActivation"):
        return
    window.setProperty("foamcadKeepFieldOnActivation", True)

    class _KeepField(QtCore.QObject):
        def eventFilter(self, watched, event):  # noqa: N802 - Qt API
            if event.type() != QtCore.QEvent.ActivationChange or watched is not window:
                return False
            child = window.focusWidget()
            return field_keeps_keyboard(window.isActiveWindow(),
                                        child is not None and child.isVisible() and _in_task_panel(child))

    keeper = _KeepField(window)  # parented to the main window: lives as long as it
    window.installEventFilter(keeper)
    window._foamcad_keep_field = keeper


def _give_back(field, saved):  # pragma: no cover - GUI
    if not _valid(field):
        return
    back = edit_given_back(saved, _edit_state(field))
    if back is None:
        return
    if back["text"] is not None:
        field.setText(back["text"])
    if back["selection"] is not None:
        field.setSelection(*back["selection"])
    else:
        field.setCursorPosition(back["cursor"])


def install_draft_lifecycle():  # pragma: no cover - GUI
    """BUG-2746: every Draft tool ends whenever its panel is closed, by any route. Stock Draft finishes a tool
    only from its own panel buttons and Esc; a panel removed another way (the Edit Sketch prompt, document close,
    `Gui.Control.closeDialog()`) left the tool running with its view callbacks on deleted widgets. BUG-2938: a
    Draft tool (or Hatch) started while another runs ends that one first and closes its panel at once; stock
    queued that close, so the new tool's own panel was refused ("Active task dialog found") and its view
    callback stayed. Idempotent; returns whether it is installed."""
    try:
        import DraftGui  # noqa: PLC0415
        from draftguitools import gui_base, gui_base_original, gui_hatch  # noqa: PLC0415
    except ImportError:
        return False
    import FoamGui  # noqa: PLC0415
    from PySide import QtCore  # noqa: PLC0415

    _keep_field_on_activation()  # also for Hatch's own panel; retried from task_ui if no main window yet
    bar = DraftGui.DraftToolBar
    if not bar.__dict__.get("_foamcad_lifecycle", False):
        stock_task_ui = bar.taskUi

        def task_ui(self, *args, **kwargs):
            result = stock_task_ui(self, *args, **kwargs)
            keep_typed_point(self)
            if self.sourceCmd is not None:
                watch_tool(self.sourceCmd)
            return result

        bar.taskUi = task_ui
        stock_dumb_task = bar.makeDumbTask

        def dumb_task(self, extra=None, on_close_call=None):
            self.foamcadDumbTask = (dumb_task_owner(self, on_close_call), extra)  # see holds_dumb_task
            return stock_dumb_task(self, extra, on_close_call)

        bar.makeDumbTask = dumb_task
        stock_popup = bar.popupMenu

        def popup_menu(self, *args, **kwargs):
            end_for_menu(self, self.sourceCmd)
            result = stock_popup(self, *args, **kwargs)
            cmd = self.sourceCmd
            # an entry's triggered signal comes after aboutToHide, so the check waits for the event loop
            self.groupmenu.aboutToHide.connect(lambda: QtCore.QTimer.singleShot(0, lambda: menu_done(self, cmd)))
            return result

        bar.popupMenu = popup_menu
        bar._foamcad_lifecycle = True
    from .drafting_panels import ClosingControl  # noqa: PLC0415

    if not isinstance(FoamGui.Control, ClosingControl):  # a script's closeDialog ends the tool before it returns
        FoamGui.Control = ClosingControl(FoamGui.Control, _after_close)

    def take_focus(cmd, tries=20):  # every 50 ms for at most a second, until the panel shows
        import FoamApp  # noqa: PLC0415
        from PySide import QtWidgets  # noqa: PLC0415

        active = getattr(FoamApp, "activeDraftCommand", None)
        owned = active is cmd and owns_dialog(cmd)
        forms = _live_forms(cmd) if owned else []
        step = focus_step(cmd, active, owned, forms, QtWidgets.QApplication.focusWidget())
        if step == "wait" and tries > 0:
            QtCore.QTimer.singleShot(50, lambda: take_focus(cmd, tries - 1))

    def ends_previous(stock, focus=False):
        def activated(self, *args, **kwargs):
            import FoamApp  # noqa: PLC0415

            subtool = kwargs.get("is_subtool", args[1] if len(args) > 1 else False)
            previous = getattr(FoamApp, "activeDraftCommand", None)
            if previous is not None and previous is not self and not subtool:
                end_draft_tool(previous)
            result = stock(self, *args, **kwargs)
            QtCore.QTimer.singleShot(0, lambda: watch_tool(self))  # panels made after the base's Activated
            if focus:  # the GuiCommandBase tools' own task panels (arrays): Esc must reach them
                QtCore.QTimer.singleShot(0, lambda: take_focus(self))
            return result

        return activated

    install_callback_release()
    for base in (gui_base_original.DraftTool, gui_base.GuiCommandBase, gui_hatch.Draft_Hatch):
        if not base.__dict__.get("_foamcad_lifecycle", False):  # Draft_Hatch derives from GuiCommandBase
            base.Activated = ends_previous(base.__dict__["Activated"], focus=base is not gui_base_original.DraftTool)
            base._foamcad_lifecycle = True
    return True


def install_callback_release():  # pragma: no cover - GUI
    """BUG-3084: a Draft tool's view callback is taken off the view once (`release_call`, `scale_takes_call_off`).
    Idempotent; returns whether it is installed."""
    try:
        from draftguitools import gui_base_original, gui_scale  # noqa: PLC0415
    except ImportError:
        return False
    tool = gui_base_original.DraftTool
    if not tool.__dict__.get("_foamcad_release", False):
        stock_end = tool.end_callbacks

        def end_callbacks(self, call):
            release_call(self, call)
            return stock_end(self, call)

        tool.end_callbacks = end_callbacks
        tool._foamcad_release = True
    scale = gui_scale.Scale
    if not scale.__dict__.get("_foamcad_release", False):
        stock_numeric = scale.numericInput

        def numeric_input(self, *args, **kwargs):
            off = scale_takes_call_off(self)
            result = stock_numeric(self, *args, **kwargs)
            if off:  # stock removed self.call and kept it; its finish removed it again
                self.call = None
            return result

        scale.numericInput = numeric_input
        scale._foamcad_release = True
    return True


class _ModelessUi:
    """``FoamGui`` for the stock layer module, except that ``PySideUic.loadUi`` hands back a dialog whose
    ``exec_`` shows it in the Options dock (A3-13)."""

    def __init__(self, gui):
        self._gui = gui
        self.PySideUic = self

    def __getattr__(self, name):
        return getattr(self._gui, name)

    def loadUi(self, *args, **kwargs):  # noqa: N802 - FoamGui API
        dialog = self._gui.PySideUic.loadUi(*args, **kwargs)
        add_make_current(dialog)
        decorate = add_layer_lock(dialog)
        fold_buttons(dialog)
        modeless(dialog)
        if decorate is not None:  # the rows exist only once the stock code filled them, just before exec_
            host = dialog.exec_
            dialog.exec_ = lambda: (quietly(decorate), show_whole(host()))[1]
        return dialog


#: Dialogs shown in the Options dock, by tool id: the caller owns them while they are hosted (A3-13).
_HOSTED = {}


def modeless(dialog, tool_id="LayerManager", title="Layers"):
    """Make the dialog's blocking run (``exec_``) show it in the Options dock instead (PLAN-021 A3-22, A3-13).
    Returns the dialog."""
    dialog.setModal(False)
    dialog.exec_ = lambda: host_dialog(tool_id, title, dialog)
    return dialog


def host_dialog(tool_id, title, dialog):  # pragma: no cover - GUI
    """PLAN-021 A3-13: show a parentless dialog in the Options dock (``options_host.host_widget``). The dialog
    finishing (OK, Cancel, its own Esc) releases it; Esc, the dock's close button or another tool release it as
    a cancel. On release it is deleted. Returns the dock."""
    from .options_host import host_widget, release_widget  # noqa: PLC0415

    def closed():
        _HOSTED.pop(tool_id, None)
        quietly(dialog.deleteLater)

    _HOSTED[tool_id] = dialog
    dialog.finished.connect(lambda *_: release_widget(tool_id))
    return host_widget(tool_id, title, dialog, on_close=closed)


def quietly(cleanup):
    """BUG-2417: run a cleanup step that may meet a Qt or Coin object already deleted (its view, dialog or
    window closed first); returns whether it ran."""
    try:
        cleanup()
    except (RuntimeError, ReferenceError):
        return False
    return True


def fold_buttons(dialog):  # pragma: no cover - GUI
    """PLAN-038 F-19-6: the stock form has all its buttons in one row, wider than the panel that shows it, so Cancel
    and OK lay outside. Two in a row, those two last."""
    try:
        from PySide import QtWidgets  # noqa: PLC0415
    except ImportError:  # headless: no dialog
        return
    if not isinstance(dialog, getattr(QtWidgets, "QWidget", ())):
        return
    row = dialog.findChild(QtWidgets.QHBoxLayout, "horizontalLayout")
    buttons = []
    while row.count():
        widget = row.takeAt(0).widget()
        if widget is not None:
            buttons.append(widget)
    last = [dialog.buttonCancel, dialog.buttonOK]
    grid = QtWidgets.QGridLayout()
    actions = [button for button in buttons if button not in last]
    for index, button in enumerate(actions + [None] * (len(actions) % 2) + last):
        if button is not None:
            grid.addWidget(button, index // 2, index % 2)
    row.addLayout(grid)
    dialog.tree.setMinimumHeight(130)  # the button rows must not press the list down to one layer


def show_whole(dock):  # pragma: no cover - GUI
    """PLAN-038 F-19-6: the panel opens as high as the form needs, so Cancel and OK show without scrolling."""
    if dock is not None:
        import FoamGui  # noqa: PLC0415
        from PySide import QtCore, QtWidgets  # noqa: PLC0415

        def fit():  # the scroll range is what does not show; it is right only once the dock is laid out
            hidden = dock.widget().verticalScrollBar().maximum()
            window = FoamGui.getMainWindow()
            above = window.findChild(QtWidgets.QDockWidget, "FoamCADStructure")
            if hidden and above is not None:
                window.resizeDocks([above, dock], [above.height() - hidden, dock.height() + hidden],
                                   QtCore.Qt.Vertical)

        QtCore.QTimer.singleShot(100, lambda: quietly(fit))
    return dock


def make_layer_manager_modeless():  # pragma: no cover - GUI
    """PLAN-021 A3-22: the stock dialog blocks the window with `exec_()`; the Layer Manager opens modeless, so
    the view and the tree stay usable while it is open. Idempotent; returns whether it is patched."""
    try:
        from draftguitools import gui_layers  # noqa: PLC0415
    except ImportError:
        return False
    if not isinstance(gui_layers.Gui, _ModelessUi):
        gui_layers.Gui = _ModelessUi(gui_layers.Gui)
    if not getattr(gui_layers.Layer, "_foamcad_routed", False):  # New Layer asks for the name first
        gui_layers.Layer.Activated = lambda self: open_new_layer()
        gui_layers.Layer._foamcad_routed = True
    return True


def add_make_current(dialog):  # pragma: no cover - GUI
    """PLAN-021 A3-22: a Make Current button in the Layer Manager: the layer picked in its list becomes Draft's
    current layer (its autogroup, shown in the Draft tray): new Draft objects go on it. Returns the button."""
    try:
        from PySide import QtGui, QtWidgets  # noqa: PLC0415
    except ImportError:  # headless: no dialog
        return None
    import FoamGui  # noqa: PLC0415

    from .drafting_panels import layer_at  # noqa: PLC0415

    bar = getattr(FoamGui, "draftToolBar", None)
    row = dialog.findChild(QtWidgets.QHBoxLayout, "horizontalLayout")
    if bar is None or row is None or getattr(dialog, "tree", None) is None:
        return None
    button = QtWidgets.QPushButton(QtGui.QIcon(":/icons/Draft_AutoGroup.svg"), tr("Make Current"), dialog)
    button.setObjectName("FoamCADLayerMakeCurrent")
    button.setToolTip(tr("New Draft objects go on the layer picked in the list (press OK first for a new row)"))

    def make_current():
        model = dialog.tree.model()
        names = [model.item(r, 1).toolTip() if model.item(r, 1) is not None else "" for r in range(model.rowCount())]
        name = layer_at(names, dialog.tree.currentIndex().row())
        if name:
            bar.setAutoGroup(name)

    button.clicked.connect(make_current)
    row.insertWidget(row.indexOf(dialog.buttonIsolate) + 1, button)
    return button


def add_layer_lock(dialog):  # pragma: no cover - GUI
    """PLAN-021 layer lock: a Lock / Unlock button in the Layer Manager (``DRAFT.LAYER`` lock / unlock, one undo
    step) and the stock Draft_Lock icon on each locked layer's row. Returns the row decorator, None headless."""
    try:
        from PySide import QtGui, QtWidgets  # noqa: PLC0415
    except ImportError:  # headless: no dialog
        return None

    from .drafting_panels import layer_at  # noqa: PLC0415

    if not isinstance(dialog, getattr(QtWidgets, "QWidget", ())):  # the stock Layer Manager ui is a QDialog
        return None
    row = dialog.findChild(QtWidgets.QHBoxLayout, "horizontalLayout")
    if row is None or getattr(dialog, "tree", None) is None:
        return None
    icon = QtGui.QIcon(":/icons/Draft_Lock.svg")
    button = QtWidgets.QPushButton(icon, tr("Lock / Unlock"), dialog)
    button.setObjectName("FoamCADLayerLock")
    button.setToolTip(tr("Lock the layer picked in the list (its objects cannot be picked or modified), or unlock it"))

    def names():
        model = dialog.tree.model()
        return [model.item(r, 1).toolTip() if model.item(r, 1) is not None else "" for r in range(model.rowCount())]

    def decorate():
        import FoamApp  # noqa: PLC0415

        doc, model = FoamApp.ActiveDocument, dialog.tree.model()
        if doc is None or model is None:
            return
        for r, name in enumerate(names()):
            layer = doc.getObject(name) if name else None
            if model.item(r, 1) is not None:
                model.item(r, 1).setIcon(icon if getattr(layer, "Locked", False) is True else QtGui.QIcon())

    def toggle():
        import FoamApp  # noqa: PLC0415

        from .commands import invoke  # noqa: PLC0415
        from .statusbar import user_error  # noqa: PLC0415

        doc = FoamApp.ActiveDocument
        name = layer_at(names(), dialog.tree.currentIndex().row())
        layer = doc.getObject(name) if doc is not None and name else None
        if layer is None:
            user_error(tr("[FoamCAD] Lock: pick a layer in the list (press OK first for a new row)\n"))
            return

        def done(result):
            if result is None or not result.succeeded:
                user_error(tr("[FoamCAD] Lock: %s\n") % (kernel_words(getattr(result, "message", "")) or tr("refused")))
                return
            apply_layer_locks(doc)
            quietly(decorate)  # the Layer Manager may have closed meanwhile

        invoke("DRAFT.LAYER", then=done, action="unlock" if getattr(layer, "Locked", False) is True else "lock",
               layer=name)

    button.clicked.connect(toggle)
    row.insertWidget(row.indexOf(dialog.buttonIsolate) + 1, button)
    return decorate


def apply_layer_locks(doc):  # pragma: no cover - GUI
    """PLAN-021 layer lock: a locked layer's objects are not pickable in the view (``ViewObject.Selectable``, view
    state) and leave the selection; an unlocked layer's objects are pickable again."""
    import FoamGui  # noqa: PLC0415

    from .drafting_panels import layer_lock_states  # noqa: PLC0415

    for name, pickable in layer_lock_states(doc.Objects).items():
        obj = doc.getObject(name)
        view = getattr(obj, "ViewObject", None)
        if view is not None and hasattr(view, "Selectable") and view.Selectable != pickable:
            view.Selectable = pickable
        if not pickable:
            FoamGui.Selection.removeSelection(obj)


def drop_locked_picks():  # pragma: no cover - GUI
    """PLAN-021 layer lock: picks of objects on a locked layer (a tree click still reaches them) leave the
    selection, so no modify tool or edit acts on them. Returns the names dropped."""
    import FoamGui  # noqa: PLC0415

    from foamcad.cad.draft_2d import locked_layer  # noqa: PLC0415

    dropped = []
    for obj in FoamGui.Selection.getSelection():
        if locked_layer(obj) is not None:
            FoamGui.Selection.removeSelection(obj)
            dropped.append(obj.Name)
    return dropped


def open_new_layer():  # pragma: no cover - GUI
    """PLAN-021 A3-22: New Layer asks for the name (and line width) first, runs ``DRAFT.LAYER create`` (one undo
    step, journaled), and can make the new layer the current one."""
    import FoamGui  # noqa: PLC0415

    from .commands import invoke  # noqa: PLC0415
    from .drafting_panels import LAYER_COLOURS, FieldRefusal, new_layer_params  # noqa: PLC0415
    from .family_async import call  # noqa: PLC0415
    from .options_host import FieldError, OptionField, show_options  # noqa: PLC0415
    from .statusbar import user_error  # noqa: PLC0415

    colours = tuple(LAYER_COLOURS)
    fields = (
        OptionField("name", "Name", "text", "Layer", help="The layer's name in the tree and the Layer Manager."),
        OptionField("line_width", "Line width", "number", 2.0, minimum=0.1, maximum=100.0),
        OptionField("line_colour", "Line colour", "choice", "Default", choices=colours,
                    help="The colour of the layer's lines; Default keeps Draft's preference."),
        OptionField("face_colour", "Face colour", "choice", "Default", choices=colours,
                    help="The colour of the layer's faces; Default keeps Draft's preference."),
        OptionField("current", "Make current", "bool", True, help="New Draft objects go on this layer."),
    )

    def apply(values):
        try:
            params = new_layer_params(values)
        except FieldRefusal as exc:
            raise FieldError(exc.field, exc.text) from exc  # BUG-3365: refused beside its field

        def made(result):
            if result is None or not result.succeeded:
                user_error(tr("[FoamCAD] New Layer: %s\n") % (
                    kernel_words(getattr(result, "message", "")) or tr("refused")))
            elif values.get("current") and result.created and hasattr(FoamGui, "draftToolBar"):
                FoamGui.draftToolBar.setAutoGroup(result.created[-1].identifier)

        return call(invoke, "DRAFT.LAYER", made, **params)

    return show_options("Draft_Layer", "New Layer", fields, apply,
                        instructions=tr("Type the layer name; Done creates it (one undo step), Esc cancels."),
                        prompt=tr("Type the layer name, then Done."))


def show_draft_furniture(on):  # pragma: no cover - GUI
    """PLAN-021 A3-21: Draft's tray (working plane, style, construction, current layer) and its status-bar
    snap and annotation-scale widgets, which stock Draft shows only when its workbench activates."""
    import FoamGui  # noqa: PLC0415

    tray = getattr(getattr(FoamGui, "draftToolBar", None), "tray", None)
    if tray is not None:
        tray.setVisible(bool(on))
    try:
        from draftutils import init_draft_statusbar  # noqa: PLC0415
    except ImportError:
        return
    (init_draft_statusbar.show_draft_statusbar if on else init_draft_statusbar.hide_draft_statusbar)()


def install_draft_furniture():  # pragma: no cover - GUI
    """Show the Draft furniture while the Drafting tab is current, hide it on the other tabs (idempotent)."""
    import FoamGui  # noqa: PLC0415

    if not hasattr(FoamGui, "draftToolBar"):  # Draft's GUI is not loaded: nothing to show
        return
    window = FoamGui.getMainWindow()
    if window is None:
        return
    try:
        from PySide import QtWidgets  # noqa: PLC0415
    except ImportError:  # headless: no tabs, no furniture
        return

    from .i18n import tab_key  # noqa: PLC0415

    tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    if tabs is None or tabs.property("foamcadDraftFurniture"):
        return
    tabs.setProperty("foamcadDraftFurniture", True)
    tabs.currentChanged.connect(lambda index: show_draft_furniture(tab_key(tabs, index) == "Drafting"))
    show_draft_furniture(tab_key(tabs, tabs.currentIndex()) == "Drafting")


def install_quick_trim():  # pragma: no cover - GUI
    """PLAN-021 A3-23: Trim/Extend started with nothing selected works in quick mode: the click on a line or
    open wire carries its nearer end to the nearest crossing with any other visible object (trim or extend,
    ``DRAFT.MODIFY trim_extend`` with that boundary: one undo step), and a double-clicked tool stays armed for the
    next click (OD-1); Esc ends it. Where no crossing exists, or with a selection made first, the stock drag runs.
    Idempotent; returns whether it is installed."""
    try:
        from draftguitools import gui_trimex  # noqa: PLC0415
    except ImportError:
        return False
    tool = gui_trimex.Trimex
    if getattr(tool, "_foamcad_quick_installed", False):
        return True
    stock_activated, stock_proceed = tool.Activated, tool.proceed

    def activated(self):
        import FoamGui  # noqa: PLC0415

        self._foamcad_quick_pick = not FoamGui.Selection.getSelection()
        self._foamcad_proceeded = False  # the command instance is reused for every start
        return stock_activated(self)

    def proceed(self):
        self._foamcad_proceeded = True
        if getattr(self, "_foamcad_quick_pick", False) and quick_trim(self):
            return None
        return stock_proceed(self)

    tool.Activated, tool.proceed = activated, proceed
    tool._foamcad_quick_installed = True
    return True


def proceed_quick_pick():  # pragma: no cover - GUI
    """BUG-2604: a quick-mode Trim/Extend proceeds on the pass after its pick lands in the selection. The stock
    view callback proceeds only on the next view event (the click's own release is taken by the selection node),
    so a click not followed by a mouse move trimmed nothing until the next move."""
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    tool = getattr(FoamApp, "activeDraftCommand", None)
    if (getattr(tool, "_foamcad_quick_pick", False) and not getattr(tool, "_foamcad_proceeded", True)
            and FoamGui.Selection.hasSelection()):
        tool.proceed()


def quick_trim(tool):  # pragma: no cover - GUI
    """One quick-mode click (A3-23); returns whether it trimmed (else the stock flow goes on)."""
    import FoamGui  # noqa: PLC0415
    from draftutils import utils  # noqa: PLC0415

    from foamcad.cad.draft_2d import end_crossings  # noqa: PLC0415

    from .drafting_panels import nearest_boundary, nearest_end  # noqa: PLC0415

    picks = FoamGui.Selection.getSelectionEx("", 0)
    if len(picks) != 1 or not picks[0].PickedPoints:
        return False
    obj = picks[0].Object
    if utils.get_type(obj) != "Wire" or obj.Closed or len(obj.Points) < 2:
        return False
    points = [obj.Placement.multVec(p) for p in obj.Points]
    end = nearest_end([tuple(p) for p in points], tuple(picks[0].PickedPoints[0]))
    if end == "start":
        points.reverse()
    base, tip = points[-2], points[-1]
    if (tip - base).Length < 1e-9:
        return False
    crossings = {}
    for other in obj.Document.Objects:
        shape = getattr(other, "Shape", None)
        if (other is obj or not getattr(other, "Visibility", False) or shape is None or shape.isNull()
                or shape.Solids or not shape.Edges):
            continue
        hits = end_crossings(base, tip, shape)  # the facade's own search for this boundary
        if hits:
            crossings[other.Name] = [tuple(p) for p in hits]
    target = nearest_boundary(tuple(base), tuple(tip), crossings)
    if target is None:
        return False

    from .commands import invoke, when_done  # noqa: PLC0415
    from .statusbar import user_error  # noqa: PLC0415

    tool.obj = None
    tool.finish()
    result = invoke("DRAFT.MODIFY", action="trim_extend", objects=[obj.Name], end=end,  # BUG-2604: names, not objects
                    boundary=target[0])

    def done(final):
        if final is None or not final.succeeded:
            user_error(tr("[FoamCAD] Trim/Extend: %s\n") % (
                kernel_words(getattr(final, "message", "")) or tr("refused")))
            return
        from PySide import QtCore  # noqa: PLC0415

        from .options_host import stays_open  # noqa: PLC0415

        if stays_open():  # OD-1: a single click trims once
            QtCore.QTimer.singleShot(0, _rearm_trim)

    when_done(result, done)  # 2D.2: re-armed when its worker ends, on the trimmed geometry
    return True


def _rearm_trim():  # pragma: no cover - GUI
    import FoamGui  # noqa: PLC0415

    from .native_tasks import run_command  # noqa: PLC0415 - stock Draft tool, ledger NF-042

    FoamGui.Selection.clearSelection()  # quick mode again: the next click picks
    run_command("Draft_Trimex")


def route_fillet_to_options():  # pragma: no cover - GUI
    """PLAN-021 A3-24: Draft_Fillet opens an options card instead of the stock radius box: it starts with
    nothing selected (pick the two edges in the view), ghosts the fillet while the values change, and with
    "Keep tool open" takes the next corner. Done runs ``DRAFT.MODIFY fillet``: one undo step, journaled.
    Idempotent; returns whether it is routed."""
    try:
        from draftguitools import gui_fillets  # noqa: PLC0415
    except ImportError:
        return False
    tool = gui_fillets.Fillet
    if getattr(tool, "_foamcad_routed", False):
        return True

    def is_active(self):
        import FoamApp  # noqa: PLC0415

        return FoamApp.ActiveDocument is not None

    tool.IsActive = is_active
    tool.Activated = lambda self, name="Fillet": open_fillet()
    tool._foamcad_routed = True
    return True


def open_fillet():  # pragma: no cover - GUI
    from types import SimpleNamespace  # noqa: PLC0415

    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    from foamcad.cad.draft_2d import fillet_edges  # noqa: PLC0415
    from foamcad.facade import Quantity  # noqa: PLC0415

    from .commands import invoke  # noqa: PLC0415
    from .draft_route import current_layer  # noqa: PLC0415
    from .drafting_panels import fillet_params, fillet_picks, scaled_radius  # noqa: PLC0415
    from .options_host import OptionField, show_options  # noqa: PLC0415
    from .sketch_tools import _clear_ghost_with, clear_ghost, show_polylines  # noqa: PLC0415

    try:
        from draftutils import params as draft_params  # noqa: PLC0415

        radius, chamfer = float(draft_params.get_param("FilletRadius")), bool(draft_params.get_param("FilletChamferMode"))
    except Exception:  # noqa: BLE001 - Draft's preferences are missing: its own defaults
        radius, chamfer = 100.0, False
    # BUG-4682: the two lines are trimmed to the fillet unless it is switched off. Draft's own FilletDeleteMode starts
    # off, which left the untrimmed lines lying under the new curve.
    preferences = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    delete = preferences.GetBool("DraftFilletReplaces", True)
    selection = FoamGui.Selection.getSelectionEx("", 0)
    picked = tuple(fillet_picks([(sel.ObjectName, tuple(sel.SubElementNames),
                                  bool(getattr(getattr(sel.Object, "Shape", None), "Edges", None)))
                                 for sel in selection]))  # BUG-3355: a whole object counts as its first edge
    remembered = radius
    # BUG-2774: the starting radius fits the selection (the first edge of each object is the one rounded)
    radius = scaled_radius(radius, [sel.Object.Shape.Edges[0].Length for sel in selection[:2]
                                    if getattr(getattr(sel.Object, "Shape", None), "Edges", None)])
    auto = [radius]  # BUG-3355: the radius the card filled in; edges picked later rescale it until it is typed
    fields = (
        OptionField("edges", "Edges", "pick", picked[:2], kinds=("Edge",), limit=2,
                    help="Two lines, wires or arcs that meet at a corner; the first edge of each is rounded."),
        OptionField("radius", "Radius", default=radius, minimum=0.0001, help="Fillet radius (chamfer length), mm."),
        OptionField("chamfer", "Chamfer", "bool", chamfer, help="A straight cut instead of an arc."),
        OptionField("delete", "Delete original objects", "bool", delete,
                    help="Replace the two picked objects with their trimmed edges and the fillet. Off: they stay as they are, under it."),
    )

    def refused(text):
        clear_ghost()
        return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=text, artifacts=())

    def request(values):
        params = fillet_params(values)
        doc = FoamApp.ActiveDocument
        objects = [doc.getObject(name) for name in params["objects"]] if doc is not None else [None]
        if None in objects:
            raise ValueError(tr("a picked object is no longer in the document"))
        if any(len(o.Shape.Edges) > 1 for o in objects):
            params["delete"] = False   # BUG-4682: replacing a wire would take its other edges with it
        return params, objects

    holder = []

    def fit_radius(params, objects):
        """BUG-3355: edges picked after the card opened get the radius that fits them, as a preselection does
        (Draft's remembered 100 mm did not fit two short lines, and Done refused it), unless one was typed."""
        lengths = [o.Shape.Edges[0].Length for o in objects if getattr(getattr(o, "Shape", None), "Edges", None)]
        fit = scaled_radius(remembered, lengths)
        if not holder or abs(params["radius"] - auto[0]) > 1e-9 or abs(fit - auto[0]) <= 1e-9:
            return
        auto[0] = params["radius"] = fit
        entry = (getattr(holder[0], "_foamcad_fields", None) or {}).get("radius")
        widget = entry[0] if isinstance(entry, (tuple, list)) else entry
        if hasattr(widget, "setValue"):
            widget.setValue(fit)

    def ghost(values):
        refs = values.get("edges") or ()
        picked = {str(r).strip().partition(".")[0] for r in ([refs] if isinstance(refs, str) else refs) if str(r).strip()}
        if len(picked) < 2:  # M7 D-B078-4: still picking; a hint, not a refusal
            clear_ghost()
            from foamcad.facade.envelope import LifecycleState  # noqa: PLC0415

            return SimpleNamespace(status=LifecycleState.PLANNED, succeeded=False, needs_review=False, artifacts=(),
                                   warnings=(), message=tr("Pick an edge on each of two lines, wires or arcs that "
                                                           "meet at a corner."))
        try:
            params, objects = request(values)
            fit_radius(params, objects)
            edges = fillet_edges(objects, params["radius"], params["chamfer"])
        except Exception as exc:  # noqa: BLE001 - ValueError / OCC refusal: the refusal is the card
            return refused(str(exc))
        if not edges:
            if fillet_edges(objects, 1e-3, params["chamfer"]) and holder:
                # BUG-2943: the corner takes a fillet, only not this big one: refused beside the Radius field
                text = tr("{radius:g} mm does not fit these edges; type a smaller radius").format(
                    radius=params["radius"])
                holder[0]._foamcad_mark_field_error("radius", text, focus=False)
                return refused(tr("Radius: {text}").format(text=text))
            return refused(tr("the edges do not meet at a corner, or the radius is too large for them"))
        show_polylines([[tuple(p) for p in edge.discretize(48)] for edge in edges])
        from foamcad.facade.envelope import LifecycleState  # noqa: PLC0415

        return SimpleNamespace(status=LifecycleState.PLANNED, succeeded=False, needs_review=False, artifacts=(), warnings=(),
                               message=tr("ready: Done applies the fillet (one undo step)") if params["delete"] else
                               tr("ready: Done adds the fillet; the picked objects stay as they are"))

    def apply(values):
        clear_ghost()
        try:
            params, objects = request(values)
        except ValueError as exc:
            return refused(str(exc))
        try:
            draft_params.set_param("FilletRadius", params["radius"])
            draft_params.set_param("FilletChamferMode", params["chamfer"])
        except Exception:  # noqa: BLE001 - preferences are a convenience
            pass
        preferences.SetBool("DraftFilletReplaces", bool(values.get("delete", False)))
        return invoke("DRAFT.MODIFY", action="fillet", objects=[o.Name for o in objects],  # BUG-2604: names
                      radius=Quantity(params["radius"], "mm"), chamfer=params["chamfer"], delete=params["delete"],
                      **current_layer())  # BUG-4790

    dock = show_options("Draft_Fillet", "Fillet", fields, apply, preview=ghost,
                        instructions=tr("Pick two edges that meet at a corner, type the radius; Done applies "
                                     "(one undo step), Esc cancels."),
                        prompt=tr("Pick two edges that meet at a corner, then type the radius."))
    if dock is not None:
        holder.append(dock)
        for key, entry in (getattr(dock, "_foamcad_fields", None) or {}).items():
            widget = entry[0] if isinstance(entry, (tuple, list)) else entry
            if hasattr(widget, "objectName") and not widget.objectName():
                widget.setObjectName("FoamCADDraftFillet_" + key)  # BUG-2943: every field findable by name
    _clear_ghost_with(dock)
    return dock


def route_path_array_to_options():  # pragma: no cover - GUI
    """M7 OD-7 (D-B080-1): Draft_PathArray made four copies at once with no card. It now opens an options card
    (count, alignment, link array) for the selected object and path, ghosts the copies while the values change,
    and Done runs ``DRAFT.MODIFY array_path``: one undo step, journaled. Idempotent; returns whether it is routed."""
    try:
        from draftguitools import gui_patharray  # noqa: PLC0415
    except ImportError:
        return False
    tool = gui_patharray.PathArray
    if getattr(tool, "_foamcad_routed", False):
        return True
    tool.Activated = lambda self, name="Path array": open_path_array(link=self.use_link)  # BUG-4805: Path Link Array
    tool._foamcad_routed = True
    return True


#: The Path Array card's Alignment choices -> DRAFT.MODIFY align.
PATH_ALIGN_CHOICES = {"Off (keep the base's orientation)": "off", "Original": "original", "Frenet": "frenet",
                      "Tangent": "tangent"}


def path_array_params(values, base, path, edges=()):
    """M7 OD-7: the Path Array card's values as ``DRAFT.MODIFY`` array_path parameters (pure); *edges*: the edges of
    the path that were picked (BUG-4791), none for the whole path."""
    count = int(values.get("count") or 0)
    if count < 2:
        raise ValueError(tr("a path array needs at least 2 copies"))
    return {"action": "array_path", "objects": [base], "path": path, "count": count,
            "align": PATH_ALIGN_CHOICES.get(values.get("align"), "off"), "link": bool(values.get("link", False)),
            **({"path_edges": list(edges)} if edges else {})}


def open_path_array(link=False):  # pragma: no cover - GUI
    from types import SimpleNamespace  # noqa: PLC0415

    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    from foamcad.cad.draft_2d import path_array_outlines  # noqa: PLC0415

    from .commands import invoke  # noqa: PLC0415
    from .draft_route import current_layer  # noqa: PLC0415
    from .options_host import OptionField, show_options  # noqa: PLC0415
    from .sketch_tools import _clear_ghost_with, clear_ghost, show_polylines  # noqa: PLC0415
    from .statusbar import user_error  # noqa: PLC0415

    picked = FoamGui.Selection.getSelectionEx("", 0)
    selection = [sel.Object for sel in picked]
    if len(selection) != 2 or not getattr(getattr(selection[1], "Shape", None), "Edges", None):
        user_error(tr("[FoamCAD] Path Array: select the object to repeat, then the path (a wire or curve)\n"))
        return None
    base, path = selection[0].Name, selection[1].Name
    edges = [name for name in picked[1].SubElementNames if name.startswith("Edge")]
    fields = (
        OptionField("count", "Copies", "int", 4, minimum=2, maximum=1000,
                    help="Copies along the path, the first at its start and the last at its end."),
        OptionField("align", "Alignment", "choice", next(iter(PATH_ALIGN_CHOICES)), tuple(PATH_ALIGN_CHOICES),
                    help="Off keeps each copy turned as the base; the others turn it with the path (Draft AlignMode)."),
        OptionField("link", "Link array", "bool", link,
                    help="Copies are links to the base (lighter; they follow it) instead of one fused shape."),
    )

    def refused(text):
        clear_ghost()
        return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=text, artifacts=())

    def ghost(values):
        try:
            params = path_array_params(values, base, path, edges)
        except ValueError as exc:
            return refused(str(exc))
        try:
            lines = path_array_outlines(FoamApp.ActiveDocument, base, path, params["count"], params["align"],
                                        edges=edges)
        except Exception:  # noqa: BLE001 - no ghost for this path; Done still reports the real result
            lines = []
        clear_ghost()
        if lines:
            show_polylines(lines)
        from foamcad.facade.envelope import LifecycleState  # noqa: PLC0415

        return SimpleNamespace(status=LifecycleState.PLANNED, succeeded=False, needs_review=False, artifacts=(),
                               warnings=(), message=tr("ready: Done makes the path array (one undo step)"))

    def apply(values):
        clear_ghost()
        try:
            params = path_array_params(values, base, path, edges)
        except ValueError as exc:
            return refused(str(exc))
        return invoke("DRAFT.MODIFY", **params, **current_layer())  # BUG-4790

    dock = show_options("Draft_PathArray", "Path Array", fields, apply, preview=ghost,
                        instructions=tr("Copies of {base} along {path}. Done makes the array (one undo step), "
                                        "Esc cancels.").format(base=selection[0].Label, path=selection[1].Label),
                        prompt=tr("Set the copies and alignment, then Done."))
    _clear_ghost_with(dock)
    return dock


class _GripObserver:
    """Selection observer of the layer lock and quick Trim/Extend: a pick is handled once the selection settles
    (never inside it). It also gave A3-25's grips; BUG-2938: picking a Draft object no longer starts Draft_Edit,
    whose panel blocked the next tool's (Hatch, OrthoArray, Add to Layer). Edit runs when asked (its button, a
    double-click)."""

    # BUG-2611: one pass per event-loop turn. Each native add queued both passes, and each pass read the whole
    # selection: 2172 faces added natively queued 4344 of them.
    _pending = None

    def _queue(self, picked):
        if self._pending is not None:
            self._pending[0] = self._pending[0] or picked
            return
        from PySide import QtCore  # noqa: PLC0415

        self._pending = [picked]
        QtCore.QTimer.singleShot(0, self._run)

    def _run(self):
        picked, self._pending = self._pending[0], None
        if not picked:  # BUG-2938: a selection no longer starts Draft_Edit, so a removal has nothing to do
            return
        try:
            drop_locked_picks()  # PLAN-021 layer lock
        finally:
            proceed_quick_pick()  # BUG-2604

    def _later(self, *_args):  # pragma: no cover - GUI
        self._queue(False)

    def _picked(self, *_args):  # pragma: no cover - GUI
        self._queue(True)

    removeSelection = clearSelection = _later
    addSelection = setSelection = _picked

    def slotInEdit(self, view_object):  # noqa: N802 - Gui document observer  # pragma: no cover - GUI
        """PLAN-021 layer lock: an object on a locked layer opened for editing (a tree double-click) is closed
        again at once, with the reason on the status bar."""
        from PySide import QtCore  # noqa: PLC0415

        from foamcad.cad.draft_2d import locked_layer  # noqa: PLC0415

        obj = getattr(view_object, "Object", None)
        layer = locked_layer(obj) if obj is not None else None
        if layer is not None:
            QtCore.QTimer.singleShot(0, lambda: refuse_locked_edit(obj, layer))


def refuse_locked_edit(obj, layer):  # pragma: no cover - GUI
    """Leave the edit of *obj*, whose layer is locked."""
    import FoamGui  # noqa: PLC0415

    from .statusbar import user_error  # noqa: PLC0415

    gui_document = FoamGui.getDocument(obj.Document.Name)
    if gui_document is not None and gui_document.getInEdit() is not None:
        gui_document.resetEdit()
    user_error(tr("[FoamCAD] %s is on locked layer %s; unlock the layer first (Layer Manager)\n")
               % (obj.Label, layer.Label))


_GRIPS = {"observer": None}


def install_grips():  # pragma: no cover - GUI
    """The selection observer (layer lock, quick Trim/Extend). Idempotent; returns whether it is installed."""
    import FoamGui  # noqa: PLC0415

    if _GRIPS["observer"] is not None:
        return True
    try:
        from PySide import QtCore  # noqa: F401, PLC0415
    except ImportError:  # headless: no selection to watch
        return False
    add = getattr(getattr(FoamGui, "Selection", None), "addObserver", None)
    if add is None:  # no live selection (a test stub): nothing to watch
        return False
    observer = _GripObserver()
    add(observer)
    if hasattr(FoamGui, "addDocumentObserver"):  # PLAN-021 layer lock: no edit of a locked object
        FoamGui.addDocumentObserver(observer)
    _GRIPS["observer"] = observer
    return True


def open_bridge(direction):  # pragma: no cover - GUI
    """Show the converter's options panel; Apply runs ``DRAFT.SKETCH.BRIDGE`` on the chosen objects."""
    from types import SimpleNamespace  # noqa: PLC0415

    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    from .commands import invoke  # noqa: PLC0415
    from .drafting_panels import FieldRefusal  # noqa: PLC0415
    from .family_async import call  # noqa: PLC0415
    from .options_host import FieldError, show_options  # noqa: PLC0415
    from .statusbar import user_error  # noqa: PLC0415

    title = DIRECTIONS[direction]
    selection = [obj.Name for obj in FoamGui.Selection.getSelection()]
    document = FoamApp.ActiveDocument
    # P24 lane 3-C (BUG-2769): the document's Draft layers, for Draft to Sketch's Layer field
    layers = [(o.Name, o.Label) for o in (document.Objects if document is not None else ())
              if hasattr(getattr(o, "Proxy", None), "addObject") and getattr(o.Proxy, "Type", "") == "Layer"]

    def apply(values):
        try:
            # M7 D-B084-1: an empty Objects box takes what is selected now (a sketch line picked in the view)
            live = [obj.Name for obj in FoamGui.Selection.getSelection()]
            params = bridge_params(direction, values, live or selection, layers)
        except FieldRefusal as exc:
            raise FieldError(exc.field, exc.text) from exc  # D9: refused beside its field
        except ValueError as exc:
            user_error("[FoamCAD] %s: %s\n" % (title, exc))
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=str(exc), artifacts=())
        def converted(result):
            if getattr(result, "succeeded", False):
                select_drafting_tab()

        return call(invoke, "DRAFT.SKETCH.BRIDGE", converted, **params)

    return show_options("Draft_" + direction, title, bridge_fields(direction, selection, layers), apply,
                        instructions=tr("Done converts and adds one undo step, Esc cancels."),  # M7 D-B084-2
                        prompt=tr("Set the options, then Done."))


def route_split_through_facade():  # pragma: no cover - GUI
    """BUG-991: the stock Draft_Split ends in ``Draft.split``, which fails on open wires. After a click on an edge
    run ``DRAFT.MODIFY split`` instead (opens a closed wire, splits an open one into two open wires): one undo
    step, journaled. Idempotent; returns whether the stock tool is routed."""
    try:
        from draftguitools import gui_split  # noqa: PLC0415
    except ImportError:
        return False
    tool = gui_split.Split
    if getattr(tool, "_foamcad_routed", False):
        return True

    def proceed(self, info):
        from foamcad.facade import Quantity  # noqa: PLC0415

        from .commands import invoke, when_done  # noqa: PLC0415
        from .statusbar import user_error  # noqa: PLC0415

        self.end_callbacks(self.call)
        point = self.point
        result = invoke("DRAFT.MODIFY", action="split", objects=[info["Object"]],
                        at=[Quantity(float(c), "mm") for c in (point.x, point.y, point.z)])
        when_done(result, lambda final: final is not None and not final.succeeded and user_error(
            tr("[FoamCAD] Split: %s\n") % (final.message or tr("refused"))))  # 2D.2: reported when its worker ends
        self.finish()

    tool.proceed = proceed
    tool._foamcad_routed = True
    route_draft_tools_through_facade()
    return True


def route_draft_tools_through_facade():  # pragma: no cover - GUI
    """BUG-990: the stock Draft_Trimex and Draft_Stretch edit the wire directly. For an open wire (Trim/Extend) or
    wires (Stretch) run ``DRAFT.MODIFY trim_extend`` / ``stretch`` instead: one undo step, journaled. Cases the
    facade ops cannot express (circles, extrusions, sketches, mixed selections) keep the stock path.
    Idempotent; returns whether both tools are routed."""
    try:
        from draftguitools import gui_stretch, gui_trimex  # noqa: PLC0415
        from draftutils import utils  # noqa: PLC0415
    except ImportError:
        return False

    def mm(v):
        from foamcad.facade import Quantity  # noqa: PLC0415

        return Quantity(float(v), "mm")

    trim = gui_trimex.Trimex
    if not getattr(trim, "_foamcad_routed", False):
        stock_trim = trim.trimObject

        def trim_object(self):
            from .commands import invoke, when_done  # noqa: PLC0415
            from .statusbar import user_error  # noqa: PLC0415

            if self.extrudeMode or utils.getType(self.obj) != "Wire" or self.obj.Closed:
                return stock_trim(self)
            edges = self.redraw(self.point, self.snapped, self.shift, self.alt, real=True)
            place = self.obj.Placement
            old = [tuple(place.multVec(q)) for q in self.obj.Points]
            new = [tuple(edges[0].Vertexes[0].Point)] + [tuple(e.Vertexes[-1].Point) for e in edges]
            asked = trim_request(old, new)
            if asked is None:
                return stock_trim(self)
            result = invoke("DRAFT.MODIFY", action="trim_extend", objects=[self.obj.Name],  # BUG-2604: names
                            end=asked[0], distance=mm(asked[1]))
            when_done(result, lambda final: final is not None and not final.succeeded and user_error(
                tr("[FoamCAD] Trim/Extend: %s\n") % (final.message or tr("refused"))))  # 2D.2: reported when it ends
            for ghost in self.ghost:
                ghost.off()
            self.finish()

        trim.trimObject = trim_object
        trim._foamcad_routed = True

    stretch = gui_stretch.Stretch
    if not getattr(stretch, "_foamcad_routed", False):
        stock_stretch = stretch.doStretch

        def do_stretch(self):
            from .commands import invoke, when_done  # noqa: PLC0415
            from .statusbar import user_error  # noqa: PLC0415

            ops = list(self.ops or [])
            if (not self.displacement or self.displacement.Length <= 0 or not ops
                    or any(utils.getType(o[0]) != "Wire" for o in ops)):
                return stock_stretch(self)
            picked = [tuple(o[0].Placement.multVec(q)) for o in ops
                      for q, hit in zip(o[0].Points, o[1]) if hit]
            if not picked:
                return stock_stretch(self)
            region, delta = stretch_request(picked, tuple(self.displacement))
            result = invoke("DRAFT.MODIFY", action="stretch", objects=[o[0].Name for o in ops],  # BUG-2604: names
                            region=[[mm(c) for c in corner] for corner in region], delta=[mm(c) for c in delta],
                            picked=[[mm(c) for c in p] for p in picked])  # BUG-4746: the region has no height
            when_done(result, lambda final: final is not None and not final.succeeded and user_error(
                tr("[FoamCAD] Stretch: %s\n") % (final.message or tr("refused"))))  # 2D.2: reported when it ends
            self.finish()

        stretch.doStretch = do_stretch
        stretch.addPoint = stretch_typed_corner(stretch.addPoint)
        stretch._foamcad_routed = True
    say_array_needs_a_selection()  # M7 D-B078-3
    face_by_setting()  # BUG-3472
    refuse_zero_sizes()  # BUG-3489/3490
    return True


def say_array_needs_a_selection():  # pragma: no cover - GUI
    """M7 D-B078-3: OK in the Array panel with nothing selected said so only in the (hidden) Report; say it in the
    status bar too. Idempotent."""
    try:
        from drafttaskpanels import task_orthoarray  # noqa: PLC0415
    except ImportError:
        return
    panel = task_orthoarray.TaskPanelOrthoArray
    if panel.__dict__.get("_foamcad_said", False):
        return
    stock = panel.validate_input

    def validate_input(self, selection, *args):
        if not selection:
            from .statusbar import user_error  # noqa: PLC0415

            user_error(tr("[FoamCAD] Array: select the object to repeat first, then click OK\n"))
        return stock(self, selection, *args)

    panel.validate_input = validate_input
    panel._foamcad_said = True


def size_problem(what, value):
    """BUG-3489/3490 (W7-X17): why a ShapeString height or Hatch scale of *value* is refused, or None when it is
    greater than 0 (a 0 made a null shape with no word, D9-6). Pure."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return tr("%s must be a number; nothing was made") % what
    if not number > 0:
        return tr("%s must be greater than 0 (it is %g); nothing was made") % (what, number)
    return None


def refuse_zero_sizes():  # pragma: no cover - GUI
    """BUG-3489/3490: the stock ShapeString and Hatch panels' OK refuses a height / scale `size_problem` names: the
    reason goes to the report and the field's tooltip, the field takes the focus, the panel stays open and nothing
    is committed. Idempotent."""
    try:
        from draftguitools import gui_hatch  # noqa: PLC0415
        from drafttaskpanels import task_shapestring  # noqa: PLC0415
    except ImportError:
        return False
    from .statusbar import user_error  # noqa: PLC0415

    def guarded(panel, tool, what, read, field):
        stock = panel.accept
        if panel.__dict__.get("_foamcad_sizes", False):
            return

        def accept(self, *args, **kwargs):
            why = size_problem(tr(what), read(self))
            if why is None:
                return stock(self, *args, **kwargs)
            user_error("[FoamCAD] %s: %s\n" % (tr(tool), why))
            widget = field(self)
            widget.setToolTip(why)
            widget.setFocus()
            return False

        panel.accept = accept
        panel._foamcad_sizes = True

    for panel in (task_shapestring.ShapeStringTaskPanelCmd, task_shapestring.ShapeStringTaskPanelEdit):
        guarded(panel, "ShapeString", "Height", lambda self: self.height, lambda self: self.form.sbHeight)
    guarded(gui_hatch.Draft_Hatch_TaskPanel, "Hatch", "Scale", lambda self: self.form.Scale.value(),
            lambda self: self.form.Scale)
    refuse_zero_properties()  # BUG-3496
    return True


def kept_problem(what, value, kept):
    """BUG-3496 (W7-X20): why a ShapeString Size / Hatch Scale of *value* set on the object (property editor, a
    script) is refused and *kept* restored, or None when *value* is greater than 0 or nothing valid can be restored
    (*kept* missing or not greater than 0). Pure."""
    number = getattr(value, "Value", value)
    before = getattr(kept, "Value", kept)
    try:
        if float(number) > 0 or before is None or not float(before) > 0:
            return None
    except (TypeError, ValueError):
        return None
    return tr("%s must be greater than 0 (it was set to %g); %g was kept") % (what, float(number), float(before))


#: BUG-3496: proxy type -> (tool name, the property that must stay greater than 0)
SIZED_PROPERTIES = {"ShapeString": ("ShapeString", "Size"), "Hatch": ("Hatch", "Scale")}
_KEPT_OBSERVER: list = []


def sized_property(obj, prop):
    """(tool, property) when *prop* of *obj* is one `SIZED_PROPERTIES` guards, else None (pure)."""
    entry = SIZED_PROPERTIES.get(str(getattr(getattr(obj, "Proxy", None), "Type", "") or ""))
    return entry if entry is not None and entry[1] == prop else None


def editor_transaction(name, obj_name, prop):
    """Whether the active transaction *name* is the property editor's edit of exactly *obj_name*.*prop* (its name
    is "Edit <object>.<property>", the first word translated), so rolling it back loses nothing else. Pure."""
    return str(name or "").endswith(" %s.%s" % (obj_name, prop))


def refuse_zero_properties():  # pragma: no cover - GUI
    """BUG-3496: a ShapeString Size or Hatch Scale of 0 or less set on the object (the property editor, after the
    panel's own guard) is put back to its last value with `kept_problem`'s reason in the report; stock recomputed
    a null shape (ShapeString: an OCC traceback; Hatch: nothing, silently). A document observer, so objects of a
    document opened earlier are covered too; a document being opened is left as saved. Idempotent."""
    if _KEPT_OBSERVER:
        return True
    import FoamApp  # noqa: PLC0415
    from .statusbar import user_error  # noqa: PLC0415

    class KeptSizes:
        def __init__(self):
            self.last = {}

        def slotBeforeChangeObject(self, obj, prop):  # noqa: N802 - document observer API
            if sized_property(obj, prop) is not None:
                self.last[(obj.Document.Name, obj.Name)] = getattr(obj, prop, None)

        def slotChangedObject(self, obj, prop):  # noqa: N802 - document observer API
            entry = sized_property(obj, prop)
            document = obj.Document
            if entry is None or any(getattr(document, flag, False)
                                    for flag in ("Restoring", "Transacting", "ApplyingChangeSet")):
                return  # a load, undo/redo or replayed change set is not a user edit to put back
            kept = self.last.get((obj.Document.Name, obj.Name))
            why = kept_problem(tr(prop), getattr(obj, prop, None), kept)
            if why is None:
                return
            user_error("[FoamCAD] %s %s: %s\n" % (tr(entry[0]), obj.Label, why))
            active = FoamApp.getActiveTransaction()
            if active and editor_transaction(active[0], obj.Name, prop):
                FoamApp.closeActiveTransaction(True)  # the property editor's own step: rolled back, no empty undo step
            if kept_problem(tr(prop), getattr(obj, prop, None), kept) is not None:
                setattr(obj, prop, kept)

    observer = KeptSizes()
    FoamApp.addDocumentObserver(observer)
    _KEPT_OBSERVER.append(observer)
    return True


def arc_face_by_setting(commands):
    """BUG-3472 (W7-X17): Arc by 3 Points' commit commands with ``face=None`` in its ``make_arc_3points`` call, so
    Draft applies its "Make face" setting as the Arc tool and DRAFT.DRAW (BUG-3361) do; stock left the default
    False. Other commands, and a call that names ``face``, are kept (pure)."""
    out = []
    for line in commands:
        if "Draft.make_arc_3points(" in line and "face=" not in line and line.rstrip().endswith(")"):
            line = line.rstrip()[:-1] + ", face=None)"
        out.append(line)
    return out


def face_by_setting():  # pragma: no cover - GUI
    """BUG-3472: patch the stock Arc by 3 Points commit with `arc_face_by_setting`. Idempotent."""
    try:
        from draftguitools import gui_arcs  # noqa: PLC0415
    except ImportError:
        return False
    tool = gui_arcs.Arc_3Points
    if not tool.__dict__.get("_foamcad_face", False):
        stock = tool.commit

        def commit(self, name, func):
            return stock(self, name, arc_face_by_setting(func) if isinstance(func, list) else func)

        tool.commit = commit
        tool._foamcad_face = True
    return True


def stretch_typed_corner(stock):
    """W1-B2 (T226): Stretch's ``addPoint`` with the selection rectangle's opposite corner set from the point given
    (stock set it only on a mouse move, so a typed second corner was ignored and nothing was stretched)."""

    def add_point(self, point):
        second = self.step == 2
        if second and getattr(self, "rectracker", None) is not None:
            self.rectracker.update(point)
        result = stock(self, point)
        if second and self.step == 1:  # M7 D-B079-7: the rectangle held no point; Stretch asks for it again
            from .statusbar import user_warning  # noqa: PLC0415

            user_warning(tr("[FoamCAD] Stretch: no point of the selected objects is inside the rectangle (with "
                            "Relative on, the opposite corner is measured from the first one); pick its first corner "
                            "again\n"))
        return result

    return add_point


class DraftToSketch(_FoamCADCommand):
    operation_id = "DRAFT.SKETCH.BRIDGE"
    menu_text = "Draft to Sketch"
    tool_tip = "Turn the selected Draft lines, wires, arcs and circles into one sketch you can constrain and extrude"
    icon_key = "dftosketch"

    def Activated(self):  # pragma: no cover - GUI
        open_bridge("to_sketch")


class SketchToDraft(_FoamCADCommand):
    operation_id = "DRAFT.SKETCH.BRIDGE"
    menu_text = "Sketch to Draft"
    tool_tip = "Turn the selected sketch into Draft wires and circles (Draft editing, hatching, layers)"
    icon_key = "dffromsketch"

    def Activated(self):  # pragma: no cover - GUI
        open_bridge("to_draft")


COMMANDS = {
    "FoamCAD_DraftToSketch": DraftToSketch,
    "FoamCAD_SketchToDraft": SketchToDraft,
}
