# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A3-13: the stock Sketcher tool settings shown in the Options dock.

While a sketch is in edit, every stock draw tool with a settings widget (line, rectangle, circle, arc, slot,
polygon, B-spline, offset, fillet... the "Tool Parameters" box of the task panel) shows that same stock widget in
the Options dock, where every other tool's options are; the empty task box is out of view meanwhile.

No core change: the Sketcher owns the widget (``TaskSketcherTool`` holds it in a ``std::unique_ptr`` and
replaces it on every tool change), so the widget is only borrowed, never deleted here:

* the box's group container reports each new widget (``ChildAdded``); it is hosted with
  ``options_host.host_widget`` once the Sketcher has decided whether the box shows (``setHidden``);
* the Sketcher deleting it (tool change, leaving the sketch) releases the dock, and so does the Sketcher hiding the
  box when the tool ends (Esc: ``TaskDlgEditSketch::slotToolChanged`` hides it and keeps the widget, BUG-3231);
* Esc, the dock's close button or another tool releasing the dock first gives the widget back to its box,
  so the Sketcher still finds it where it put it.
"""

from __future__ import annotations

import re
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

TOOL_ID = "SketcherToolSettings"
BOX_CLASS = "SketcherGui::TaskSketcherTool"

_HOST = {"widget": None, "home": None, "box": None, "returned": None, "generation": 0, "ended": False,
         "box_max": None}
_OBSERVER = []


def should_host(is_widget, box_shown, returned):
    """Whether a child just added to the tool box's container goes to the Options dock (pure): a widget the
    Sketcher shows (it hides the box for a tool whose widget is not visible), and not the one this module just
    gave back to the box."""
    return bool(is_widget) and bool(box_shown) and not returned


def _alive(obj):
    if obj is None:
        return False
    try:
        import shiboken6  # noqa: PLC0415

        return shiboken6.isValid(obj)
    except ImportError:  # pragma: no cover - older shim
        return True


def _qt():
    from .options_host import _qt as qt  # noqa: PLC0415

    return qt()


def _find_box():  # pragma: no cover - GUI
    """The stock "Tool Parameters" box and its group container, or (None, None)."""
    import FoamGui  # noqa: PLC0415

    _, _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    for box in window.findChildren(QtWidgets.QWidget) if window is not None else ():
        if box.metaObject().className() == BOX_CLASS:
            # QSint::TaskGroup has no Q_OBJECT: it is the box's direct QFrame child with a layout (the
            # separator frame has none, the header is a TaskHeader)
            for group in box.children():
                if (isinstance(group, QtWidgets.QFrame) and group.metaObject().className() == "QFrame"
                        and group.layout() is not None):
                    return box, group
    return None, None


def _collapse(box):  # pragma: no cover - GUI
    """Take the emptied task box out of view without hiding it (BUG-3231): the Sketcher ends a tool by hiding the
    box, and a box already hidden here would get no Hide event for that."""
    if _HOST["box_max"] is None:
        _HOST["box_max"] = box.maximumHeight()
    box.setMaximumHeight(0)


def _expand(box):  # pragma: no cover - GUI
    if _HOST["box_max"] is not None:
        box.setMaximumHeight(_HOST["box_max"])
        _HOST["box_max"] = None


def _watch_hide(box):  # pragma: no cover - GUI
    """BUG-3231: the Sketcher hiding the box (the tool ended) releases the dock."""
    from .options_host import _event_filter  # noqa: PLC0415

    QtCore, _, _ = _qt()
    if getattr(box, "_foamcad_hide_watch", None) is not None:
        return

    def hidden(_watched, event):
        if event.type() == QtCore.QEvent.Hide:
            generation = _HOST["generation"]
            QtCore.QTimer.singleShot(0, lambda: _ended(generation))
        return False

    box._foamcad_hide_watch = _event_filter(hidden, box)
    box.installEventFilter(box._foamcad_hide_watch)


def _ended(generation):  # pragma: no cover - GUI
    """The Sketcher hid the tool box itself (not its task panel): the tool ended, the dock is released and the
    widget goes back to the box, which stays hidden."""
    box = _HOST["box"]
    if _HOST["generation"] != generation or _HOST["widget"] is None or not (_alive(box) and box.isHidden()):
        return
    from .options_host import release_widget  # noqa: PLC0415

    _HOST["ended"] = True
    release_widget(TOOL_ID)


def owns_status(context_tool_id):
    """BUG-3427: whether the status bar's tool text is this module's (pure): only then does the tool's end clear it;
    a tool that opened meanwhile keeps its own text."""
    return str(context_tool_id or "") == TOOL_ID


def _clear_status():  # pragma: no cover - GUI
    """BUG-3427: the sketch tool's "type values in Options" text goes with the tool."""
    try:
        from . import statusbar  # noqa: PLC0415

        if owns_status(statusbar._TOOL_CONTEXT[0]):
            statusbar.set_tool_context()
    except Exception:  # noqa: BLE001 - status furniture is supplementary
        pass


def _stop_values():  # pragma: no cover - GUI
    from .sketch_values import stop  # noqa: PLC0415

    stop()
    _clear_status()


def _give_back():  # pragma: no cover - GUI
    """``on_close`` of the hosted widget: back into its box, where the Sketcher replaces or deletes it."""
    widget, home, box = _HOST["widget"], _HOST["home"], _HOST["box"]
    ended, _HOST["ended"] = _HOST["ended"], False
    _stop_values()  # BUG-3341: the box gets the stock widget back without live value boxes
    _HOST["widget"] = None
    if _alive(box):
        _expand(box)
    if not (_alive(widget) and _alive(home) and home.layout() is not None):
        return
    _HOST["returned"] = widget
    home.layout().addWidget(widget)
    widget.show()
    if _alive(box) and not ended:  # a tool still running shows its box again; an ended one stays hidden
        box.show()


def _gone(generation):  # pragma: no cover - GUI
    """The Sketcher deleted the hosted widget: release the dock unless a newer widget took it meanwhile."""
    if _HOST["generation"] != generation:
        return
    from .options_host import release_widget  # noqa: PLC0415

    _HOST["widget"] = None
    _stop_values()
    release_widget(TOOL_ID)


_PLACEHOLDER = re.compile(r"^(Checkbox|Parameter) \d+( toolTip)?$")


def buddy_pairs(names):
    """BUG-2936: (label, field) object-name pairs of the Sketcher tool widget, ``label``/``label2``.. beside
    ``parameterOne``.. and ``comboLabelN`` beside ``comboBoxN`` (pure; only pairs whose both names are present)."""
    names = set(names)
    words = ("One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten")
    pairs = [("label" if i == 1 else "label%d" % i, "parameter" + word) for i, word in enumerate(words, 1)]
    pairs += [("comboLabel%d" % i, "comboBox%d" % i) for i in range(1, 5)]
    return [(label, field) for label, field in pairs if label in names and field in names]


def is_placeholder(text):
    """BUG-2936: the stock .ui text a tool checkbox or value label keeps until a tool names it ("Checkbox 2",
    "Parameter 3") (pure)."""
    return bool(_PLACEHOLDER.match(str(text or "")))


def _name_fields(widget, dock):  # pragma: no cover - GUI
    """BUG-2936: each value box is named by the label beside it (a buddy, which readers and the field recorder
    follow), an unused checkbox or value label no longer carries its "Checkbox N" / "Parameter N" placeholder,
    and the dock's own float/close buttons have accessible names."""
    _, _, QtWidgets = _qt()
    children = {child.objectName(): child for child in widget.findChildren(QtWidgets.QWidget) if child.objectName()}
    for label, field in buddy_pairs(children):
        if isinstance(children[label], QtWidgets.QLabel):
            children[label].setBuddy(children[field])
            if is_placeholder(children[label].text()):
                children[label].setText("")
    for box in widget.findChildren(QtWidgets.QCheckBox):
        if is_placeholder(box.text()):
            box.setText("")
        if is_placeholder(box.toolTip()):
            box.setToolTip("")
    for name, text in (("qt_dockwidget_floatbutton", tr("Float")), ("qt_dockwidget_closebutton", tr("Close"))):
        button = dock.findChild(QtWidgets.QAbstractButton, name) if dock is not None else None
        if button is not None and not button.accessibleName():
            button.setAccessibleName(text)


#: The stock widget class of a Sketcher tool with on-view parameters (a controllable draw tool).
DEFAULT_WIDGET_CLASS = "SketcherGui::SketcherToolDefaultWidget"
VALUES_PANEL = "FoamCADSketchValuesPanel"


def values_only(class_name, box_shown, returned, ovp_visibility):
    """BUG-3446: whether a tool whose box the Sketcher keeps hidden still gets a panel of value boxes (pure): the
    Point tool has on-view X/Y boxes but no visible stock widget. Not when the user turned the on-view boxes off
    (*ovp_visibility* 0: the Line tool hides its widget then)."""
    return (str(class_name) == DEFAULT_WIDGET_CLASS and not box_shown and not returned
            and int(ovp_visibility) != 0)


def tool_ended(hint, seen_hint):
    """BUG-3446: whether a tool shown by its value panel alone has ended (pure): it showed input hints and they are
    gone (``ToolHandler::deactivate`` clears them; the hidden box gives no other sign)."""
    return bool(seen_hint) and not str(hint or "").strip()


def _ovp_visibility():  # pragma: no cover - GUI
    import FoamApp  # noqa: PLC0415

    from .sketch_values import OVP_GROUP, OVP_PREF  # noqa: PLC0415

    return FoamApp.ParamGet(OVP_GROUP).GetInt(OVP_PREF, 1)


#: PLAN-034 item 14: what an armed stock tool waits for, by its handler name (``SketcherGui.activeTool()``).
TOOL_PROMPTS = {
    "DSH_Symmetry": "Mirror: pick the mirror line, axis or point.",  # i18n-ok: shown through tr() in _status_text
}


def tool_prompt(active_tool):
    """The status line of the armed stock tool *active_tool*, "" for a tool with no line of its own (pure)."""
    return TOOL_PROMPTS.get(str(active_tool or ""), "")


def _active_tool():  # pragma: no cover - GUI
    try:
        import SketcherGui  # noqa: PLC0415

        return str(SketcherGui.activeTool() or "")
    except Exception:  # noqa: BLE001 - no sketcher GUI: the general text shows
        return ""


def _status_text():  # pragma: no cover - GUI
    try:  # A3-11 (b): the draw tool's status text names the Shift suppression
        from .commands_sketch import SUPPRESS_HINT  # noqa: PLC0415
        from .statusbar import set_tool_context  # noqa: PLC0415

        prompt = tool_prompt(_active_tool())
        if prompt:
            set_tool_context(TOOL_ID, tr(prompt))
            return
        set_tool_context(TOOL_ID, tr("Sketch tool: type values in Options. {SUPPRESS_HINT}").format(
                                      SUPPRESS_HINT=SUPPRESS_HINT))
    except Exception:  # noqa: BLE001 - status furniture is supplementary
        pass


def host_values(widget):  # pragma: no cover - GUI
    """BUG-3446: the Options dock shows value boxes (no stock controls) for a tool whose stock widget stays hidden.
    The panel goes when the tool ends (its input hints go), when the Sketcher replaces the widget, or as any hosted
    item (Esc in the dock, another tool)."""
    from .options_host import host_widget, release_widget  # noqa: PLC0415

    QtCore, _, QtWidgets = _qt()
    panel = QtWidgets.QWidget()
    panel.setObjectName(VALUES_PANEL)
    panel.setAttribute(QtCore.Qt.WA_DeleteOnClose)  # this panel is ours (the Sketcher's widget is only borrowed)
    QtWidgets.QVBoxLayout(panel).setContentsMargins(4, 4, 4, 4)
    _HOST["generation"] += 1
    generation = _HOST["generation"]
    state = {"seen": bool(_hint_text().strip())}

    def closed():
        _stop_values()
        if _HOST.get("panel") is panel:
            _HOST["panel"] = None
        if _alive(panel):
            panel.close()

    if host_widget(TOOL_ID, tr("Sketch tool"), panel, on_close=closed) is None:
        panel.close()
        return
    _HOST["panel"] = panel

    def watch():
        hint = _hint_text()
        state["seen"] = state["seen"] or bool(hint.strip())
        if _HOST["generation"] != generation:
            timer.stop()
        elif not _alive(widget) or _sketch_viewer() is None or tool_ended(hint, state["seen"]):
            timer.stop()
            release_widget(TOOL_ID)

    timer = QtCore.QTimer(panel)
    timer.setInterval(150)
    timer.timeout.connect(watch)
    timer.start()
    from .sketch_values import mirror  # noqa: PLC0415

    mirror(panel)
    _status_text()


def host(widget, home, box):  # pragma: no cover - GUI
    """Show the Sketcher's tool widget in the Options dock and hide its emptied task box."""
    from .options_host import host_widget  # noqa: PLC0415

    QtCore, _, _ = _qt()
    if not (_alive(widget) and _alive(box)):
        return
    if values_only(widget.metaObject().className(), not box.isHidden(), _HOST["returned"] is widget,
                   _ovp_visibility()):
        host_values(widget)
        return
    if not should_host(True, not box.isHidden(), _HOST["returned"] is widget):
        return
    _HOST["generation"] += 1
    generation = _HOST["generation"]
    dock = host_widget(TOOL_ID, tr("Sketch tool"), widget, on_close=_give_back)
    if dock is None:
        return
    _HOST.update(widget=widget, home=home, box=box, returned=None)
    _name_fields(widget, dock)
    widget.destroyed.connect(lambda *_a: QtCore.QTimer.singleShot(0, lambda: _gone(generation)))
    _collapse(box)
    _watch_hide(box)
    try:
        from .sketch_values import mirror  # noqa: PLC0415

        mirror(widget)  # BUG-3341: a value box per on-view parameter
    except Exception as exc:  # noqa: BLE001 - the stock controls still show without the value boxes
        import FoamApp  # noqa: PLC0415

        FoamApp.Console.PrintWarning("[FoamCAD] sketch tool value boxes: %s\n" % exc)
    _status_text()


def watch_box():  # pragma: no cover - GUI
    """Watch the open sketch's tool box: each widget the Sketcher adds to it is hosted (deferred one event pass,
    after the Sketcher has shown or hidden the box). Returns True when a box was found."""
    from .options_host import _event_filter  # noqa: PLC0415

    QtCore, _, _ = _qt()
    box, group = _find_box()
    if box is None or getattr(group, "_foamcad_tool_host", None) is not None:
        return box is not None

    def added(_watched, event):
        if event.type() == QtCore.QEvent.ChildAdded:
            child = event.child()
            if child.isWidgetType() and child is not _HOST["returned"]:
                QtCore.QTimer.singleShot(0, lambda: host(child, group, box))
        return False

    group._foamcad_tool_host = _event_filter(added, group)
    group.installEventFilter(group._foamcad_tool_host)
    return True


def _is_sketch(view_object):
    return getattr(getattr(view_object, "Object", None), "TypeId", "") == "Sketcher::SketchObject"


class _EditObserver:
    """Gui document observer: a sketch opened for editing gets its tool box watched, and the Drafting grid
    gives way to the sketch's own grid until the sketch is left (BUG-2886: one grid at a time)."""

    def slotInEdit(self, view_object):  # noqa: N802 - FoamCAD API
        if not _is_sketch(view_object):
            return
        from . import draft_grid  # noqa: PLC0415

        draft_grid.hide_for_sketch()
        _guard("begin", view_object)  # BUG-3637: note what is broken before the edit
        QtCore, _, _ = _qt()
        QtCore.QTimer.singleShot(0, watch_box)  # the task dialog is shown right after setEdit

    def slotResetEdit(self, view_object):  # noqa: N802 - FoamCAD API
        if not _is_sketch(view_object):
            return
        from . import draft_grid  # noqa: PLC0415

        draft_grid.restore_after_sketch()
        try:  # BUG-3730: every way out of a sketch refreshes its regions, not only New Sketch's
            from . import draw_session  # noqa: PLC0415

            sketch = view_object.Object
            draw_session.sketch_left_edit(sketch.Document, sketch.Name)
        except Exception as exc:  # noqa: BLE001 - leaving the edit must not fail on the region refresh
            import FoamApp  # noqa: PLC0415

            FoamApp.Console.PrintLog(f"[FoamCAD] sketch region refresh: {exc}\n")
        _guard("finish", view_object)  # BUG-3637: an edit that broke a dependent is taken back


def _guard(step, view_object):  # pragma: no cover - GUI
    try:
        from . import sketch_close_guard  # noqa: PLC0415

        getattr(sketch_close_guard, step)(view_object.Object)
    except Exception as exc:  # noqa: BLE001 - entering or leaving the edit must not fail on the check
        import FoamApp  # noqa: PLC0415

        FoamApp.Console.PrintLog(f"[FoamCAD] sketch close check: {exc}\n")


def escape_again(hint_before, hint_after, in_edit, blocked):
    """BUG-3342 (W7-X3): whether one Esc must reach the Sketcher tool once more (pure). A stock draw tool in
    continuous mode takes the first Esc after a point as "start over" (``handleContinuousMode`` resets it) and only
    the next one ends it; D9 asks one Esc to end the tool. A tool shows its input hints in the status bar while it
    runs and clears them when it ends (``ToolHandler::deactivate``), so hints before and still after the Esc mean
    the tool only reset. *blocked*: a dialog or menu holds the input."""
    return bool(in_edit) and not blocked and bool(hint_before) and bool(hint_after)


_ESC = {"filter": None, "busy": False}


def _hint_text():  # pragma: no cover - GUI
    import FoamGui  # noqa: PLC0415

    _, _, QtWidgets = _qt()
    label = FoamGui.getMainWindow().findChild(QtWidgets.QLabel, "hintLabel")
    return label.text() if label is not None else ""


def _sketch_viewer():  # pragma: no cover - GUI
    """The 3D viewer widget of the sketch in edit, or None."""
    import FoamGui  # noqa: PLC0415

    _, _, QtWidgets = _qt()
    document = FoamGui.activeDocument()
    if document is None or not _is_sketch(document.getInEdit()):
        return None
    try:  # BUG-3446: also while no MDI window is active (the ribbon has the focus)
        viewer = document.activeView().graphicsView()
        if viewer is not None and viewer.metaObject().className() == "Gui::View3DInventorViewer":
            return viewer
    except Exception:  # noqa: BLE001 - not a 3D view: the active window's viewer, as before
        pass
    view = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
    view = view.activeSubWindow() if view is not None else None
    return next((w for w in view.findChildren(QtWidgets.QWidget)
                 if w.metaObject().className() == "Gui::View3DInventorViewer"), None) if view is not None else None


def _escape_filter(_watched, event):  # pragma: no cover - GUI
    QtCore, QtGui, QtWidgets = _qt()
    if (_ESC["busy"] or event.type() != QtCore.QEvent.KeyPress or event.key() != QtCore.Qt.Key_Escape
            or event.isAutoRepeat() or event.modifiers() & ~QtCore.Qt.KeypadModifier):
        return False
    blocked = (QtWidgets.QApplication.activeModalWidget() is not None
               or QtWidgets.QApplication.activePopupWidget() is not None)
    if blocked or _sketch_viewer() is None:
        return False
    before = _hint_text()
    if not before:
        return False
    _ESC["busy"] = True  # one check per Esc, whichever widget the key passes first

    def check():
        try:
            viewer = _sketch_viewer()
            blocked_now = (QtWidgets.QApplication.activeModalWidget() is not None
                           or QtWidgets.QApplication.activePopupWidget() is not None)
            if viewer is not None and escape_again(before, _hint_text(), True, blocked_now):
                for kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
                    QtWidgets.QApplication.sendEvent(viewer, QtGui.QKeyEvent(kind, QtCore.Qt.Key_Escape,
                                                                             QtCore.Qt.NoModifier))
        finally:
            _ESC["busy"] = False

    QtCore.QTimer.singleShot(0, check)
    return False


# ---- OD-1 (owner 2026-12-19): one use on a single click, again and again on a double click ----------------

_SKETCHER = "User parameter:BaseApp/Preferences/Mod/Sketcher"
#: FoamCAD commands that start a stock sketch tool in one of its other methods (BUG-4839).
_STARTS = {"FoamCAD_SketchRectangle3": "Sketcher_CreateRectangle",
           "FoamCAD_SketchRectangle3Center": "Sketcher_CreateRectangle"}
_STAYS = [None]  # {"tool": activeTool() name, None until it runs} of the double-clicked tool, else None
_USES: dict = {}


def ends_by_itself(tool) -> bool:
    """Whether the running stock tool, by its ``SketcherGui.activeTool()`` name, ends after one use when the
    "continuous" setting is off (pure). The constraint tools and those without a name of their own (Trim, Split,
    External, Carbon Copy) never read it; no tool ("") has nothing to end."""
    return tool != "DSH_None" and not str(tool).startswith("DSH_Sketcher_Constrain")


def _active_tool():  # pragma: no cover - GUI
    import SketcherGui  # noqa: PLC0415

    return SketcherGui.activeTool()


def _set_continuous(on):  # pragma: no cover - GUI
    import FoamApp  # noqa: PLC0415

    FoamApp.ParamGet(_SKETCHER).SetBool("ContinuousCreationMode", bool(on))


class _OneUse:  # pragma: no cover - GUI
    """Ends a sketch tool that does not end by itself after the first undo step it commits, whether the ribbon, a
    key or a menu started it (BUG-4862), unless it was double-clicked."""

    def slotCommitTransaction(self, document):  # noqa: N802 - FoamCAD API
        viewer = _sketch_viewer()
        tool = _active_tool() if viewer is not None else ""
        if _STAYS[0] is not None or ends_by_itself(tool):
            return
        import FoamGui  # noqa: PLC0415

        if FoamGui.activeDocument().Document.Name == document.Name:
            QtCore, _, _ = _qt()
            QtCore.QTimer.singleShot(0, lambda: _stop_tool(tool))  # not inside the tool's own click


def _stop_tool(tool):  # pragma: no cover - GUI
    import FoamGui  # noqa: PLC0415

    if _sketch_viewer() is not None and _active_tool() == tool and _STAYS[0] is None:
        FoamGui.runCommand("Sketcher_StopOperation")


def repeat_tool(name, stays_open) -> bool:  # pragma: no cover - GUI
    """Set how often the sketch tool *name* works. True when it is running and must start again to go on."""
    if not _STARTS.get(name, name).startswith("Sketcher_") or _sketch_viewer() is None:
        return False
    running = bool(_hint_text())
    _set_continuous(stays_open)
    _STAYS[0] = {"tool": None} if stays_open else None
    if stays_open:
        _once_again_after(_STAYS[0])
    return bool(stays_open) and running


def _once_again_after(stays):  # pragma: no cover - GUI
    """The double-clicked tool ended: the next one, from a key or a menu too, works once (some tools read the
    setting only when they finish a shape, so it holds as long as the tool runs)."""
    QtCore, _, QtWidgets = _qt()

    def look():
        if _STAYS[0] is not stays:
            return  # another tool took over
        tool = _active_tool() if _sketch_viewer() is not None else ""
        if QtWidgets.QApplication.activeModalWidget() or (tool and stays["tool"] in (None, tool)):
            stays["tool"] = stays["tool"] or tool or None  # a modal window: Polygon still asks before it starts
            QtCore.QTimer.singleShot(400, look)
        else:
            _STAYS[0] = None
            _set_continuous(False)

    QtCore.QTimer.singleShot(1000, look)


def _handover_filter(watched, event):  # pragma: no cover - GUI
    """BUG-4862: a key or a menu entry that starts a sketch tool while a double-clicked one runs starts it for one
    use. A draw tool reads the setting as it starts, so it is off while the command runs, and on again after it when
    the double-clicked tool is still the one running (a view key, a cancelled menu)."""
    stays = _STAYS[0]
    if stays is None:
        return False
    QtCore, _, QtWidgets = _qt()
    if event.type() == QtCore.QEvent.Shortcut:
        starts = watched.objectName().startswith("Sketcher_")
    else:
        starts = event.type() == QtCore.QEvent.Hide and isinstance(watched, QtWidgets.QMenu)
    if not starts or _sketch_viewer() is None:
        return False
    before = _active_tool(), _hint_text()
    _set_continuous(False)

    def after():
        if _STAYS[0] is not stays:
            return
        if QtWidgets.QApplication.activeModalWidget():
            QtCore.QTimer.singleShot(200, after)
            return
        now = (_active_tool(), _hint_text()) if _sketch_viewer() is not None else ("", "")
        if now[0] == before[0] and (now[0] != "DSH_None" or now[1] == before[1]):
            _set_continuous(True)
        else:
            _STAYS[0] = None

    QtCore.QTimer.singleShot(0, after)
    return False


def _install_one_use():  # pragma: no cover - GUI
    import FoamApp  # noqa: PLC0415

    from . import event_dispatch  # noqa: PLC0415
    from .options_host import _event_filter  # noqa: PLC0415

    QtCore, _, QtWidgets = _qt()
    _set_continuous(False)  # OD-1: once, but for a double click
    app = QtWidgets.QApplication.instance()
    _USES["observer"], _USES["filter"] = _OneUse(), _event_filter(_handover_filter, app)
    FoamApp.addDocumentObserver(_USES["observer"])
    event_dispatch.install(app, _USES["filter"], (QtCore.QEvent.Shortcut, QtCore.QEvent.Hide))


def _install_escape():  # pragma: no cover - GUI
    if _ESC["filter"] is not None:
        return
    QtCore, _, QtWidgets = _qt()
    from . import event_dispatch  # noqa: PLC0415
    from .options_host import _event_filter  # noqa: PLC0415

    app = QtWidgets.QApplication.instance()
    _ESC["filter"] = _event_filter(_escape_filter, app)
    event_dispatch.install(app, _ESC["filter"], (QtCore.QEvent.KeyPress,))


def install():  # pragma: no cover - GUI
    """Once per session (the ribbon calls it)."""
    if not _OBSERVER:
        import FoamGui  # noqa: PLC0415

        from . import draft_grid  # noqa: PLC0415

        draft_grid.install()
        import FoamApp  # noqa: PLC0415

        from .sketch_values import OVP_GROUP, apply_ovp_default  # noqa: PLC0415

        apply_ovp_default(FoamApp.ParamGet(OVP_GROUP))  # BUG-3341: value boxes from the first point
        _install_one_use()
        _OBSERVER.append(_EditObserver())
        _install_escape()  # BUG-3342: one Esc ends a Sketcher draw tool
        FoamGui.addDocumentObserver(_OBSERVER[0])
    return _OBSERVER[0]
