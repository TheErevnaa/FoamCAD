# SPDX-License-Identifier: LGPL-2.1-or-later
"""Apply the GUI input MCP tools (PLAN-023A) to the live FoamCAD window.

`LiveAgentSession` injects `apply` as the session's `input_controller`; it
runs on the GUI thread. Pointer and key input are simulated Qt events sent
with ``QApplication.sendEvent`` / ``QTest`` to FoamCAD's own widgets, never
operating-system input. Mouse events for the 3D view go to
``graphicsView().viewport()``, the route that reaches Coin (PLAN-023 V1).

Inside an agent request FoamCAD holds editing input off (the progress
sequencer), and an event may open a menu or dialog whose own event loop does
not return until it closes. So `apply` only schedules the events: a
`Sequence` delivers them one per event-loop turn after the request has
returned, and `SessionService.input` waits for it on the MCP caller's thread.

The arguments are already checked (`foamcad.agent.input_tools.validate`).
Targets where a person approves or reviews are refused here, where the
widgets are known (`foamcad.agent.input_tools.blocked`).
"""

from __future__ import annotations

import math
import threading
import time
from typing import Any

from foamcad.agent.input_tools import (BLOCKED_ACTIONS, blocked, blocked_error, clip_text, parse_chord, plain_text,
                                       text_runs)

try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
try:  # BUG-3415: controls placed at the pointer (the minibar) follow the simulated pointer
    from .input_context import current_tab, note_pointer
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from input_context import current_tab, note_pointer  # type: ignore[no-redef]

#: Milliseconds between two simulated events, so the GUI handles one before the next.
STEP_MS = 15

#: P24-W1D-003: how long a step waits for FoamCAD's window to become, and stay, Qt's active window before the
#: call fails (retryable), and how many checks `STEP_MS` apart it must hold after the tools activated it.
ACTIVATE_MS = 1000
SETTLE_CHECKS = 3

#: Steps that deliver no input and so need no active window.
_UNGATED = ("prepare", "settle")

#: A mouse button held by an `input_pointer` press across calls: the widget that took it (Qt's implicit grab).
#: BUG-5065: ``at`` is when the tools last moved it, ``taken`` that the person at the desktop took it over.
_HELD: dict[str, Any] = {"receiver": None, "button": None, "down": False, "at": 0.0, "taken": False}

#: BUG-5065: how long after the tools' last event a held button is kept from the person's pointer. A press whose
#: release never comes (the agent is gone) is let go by the next real move after it, as BUG-2264 has it.
HOLD_S = 30.0

#: Sequences still delivering events (kept alive until they finish).
_SEQUENCES: set = set()

#: BUG-3072: the order calls were made in; a sequence delivers only after every earlier one has (`_behind`).
_SERIAL = [0]

#: BUG-3071/3097: menus the tools opened that another application closed by taking the activation (`_menus_lost`).
_LOST_MENUS: list = []

#: BUG-3072: how often FoamCAD lost the activation to another application (`_activation_changed`), and the focus
#: the tools' last delivered step left with that count (`_note_focus`, `_refocus`).
_ACTIVATION: dict[str, Any] = {"lost": 0, "hooked": False}
_LEFT: dict[str, Any] = {"focus": None, "lost": 0}

#: While a simulated event is being sent: True, and for a context-menu event the global point it was aimed at.
_SENDING: dict[str, Any] = {"on": False, "context_at": None}

_GUARD: list = []


def _guard_menus() -> None:
    """Keep menus the input tools open away from the person at the desktop (session5).

    Qt shows a context menu at the real cursor, wherever the person's mouse
    is, and a popup takes every real mouse event: a real click meant for
    another window picked the entry under the person's cursor (it deleted the
    box). A menu shown while a simulated event is being sent, or while such a
    menu is open (its submenus), is moved to the point the event was aimed at
    and ignores real mouse buttons and moves; real focus changes still close it.
    The filter is on the application only while an event is sent, such a
    menu is open or the tools hold a button.

    BUG-5065: the person's pointer carries no pressed button, so its move over
    a view the tools drag in told FoamCAD that the button was up (BUG-2264):
    the drag ended half-way, the tools' release became a click on what lay
    there and the open tool was applied at the half-way value. Such a move
    does not reach the widget that holds the button; a real press or release
    does, and ends the hold. A real Esc works as before: it cancels the drag and
    the tools' release then ends the gesture (N9-12) or is swallowed (BUG-2264).
    """
    QtCore, _QtGui, _QtTest, QtWidgets = _qt()
    if not _GUARD:
        E = QtCore.QEvent.Type
        real_mouse = {E.MouseButtonPress, E.MouseButtonRelease, E.MouseButtonDblClick, E.MouseMove}
        # BUG-3288: QTest builds input_keys' key events with time stamp 0 (BUG-3246 for clicks)
        keys = {E.KeyPress, E.KeyRelease, E.ShortcutOverride}

        class Guard(QtCore.QObject):
            driven: set = set()
            installed = False

            def eventFilter(self, obj, event):  # noqa: N802 - Qt override
                kind = event.type()
                if kind in keys and _SENDING["on"] and event.timestamp() == 0:
                    event.setTimestamp(_event_time())
                # BUG-3290: a combo box's list too (any popup window the tools open), not only a QMenu: the
                # platform closes it the same way when another application takes the activation
                if kind == E.Show and isinstance(obj, QtWidgets.QWidget) and obj.isWindow() \
                        and obj.windowType() == QtCore.Qt.WindowType.Popup and (_SENDING["on"] or self.driven):
                    self.driven.add(obj)
                    if isinstance(obj, QtWidgets.QMenu) and _SENDING["context_at"] is not None:
                        obj.move(_SENDING["context_at"])
                        _SENDING["context_at"] = None
                elif kind == E.Hide and obj in self.driven:
                    self.driven.discard(obj)
                    if _app().applicationState() != QtCore.Qt.ApplicationState.ApplicationActive:
                        # another application took the activation and the platform closed the menu (live I3
                        # probe: 3 of 20 drop-downs, with six sessions on the machine); the caller is told
                        _LOST_MENUS.append({"objectName": obj.objectName(), "title": _title(obj)})
                    self.release()
                elif kind in real_mouse and event.spontaneous() and obj in self.driven:
                    return True
                if kind in real_mouse and event.spontaneous():
                    if not _holding():
                        self.release()
                    elif kind == E.MouseMove:
                        return obj is _HELD["receiver"] and not event.buttons()
                    elif obj is _HELD["receiver"] and not _SENDING["on"]:
                        _HELD.update(receiver=None, button=None, down=False, taken=True)
                        self.release()
                return False

            def release(self):
                self.driven = {m for m in self.driven if _alive(m) and m.isVisible()}
                if self.installed and not self.driven and not _SENDING["on"] and not _holding():
                    _app().removeEventFilter(self)
                    self.installed = False

        _GUARD.append(Guard())
    guard = _GUARD[0]
    if not guard.installed:
        _app().installEventFilter(guard)
        guard.installed = True


def _holding() -> bool:
    """BUG-5065: whether the tools hold a button that the person's pointer must not let go."""
    return (_HELD["button"] is not None and time.monotonic() - _HELD["at"] < HOLD_S
            and _alive(_HELD["receiver"]))


def end_hold() -> None:
    """BUG-5065: no release may follow (the events stopped half-way, the session ended): a button still held is
    no longer kept from the person's pointer, and its next move lets it go (BUG-2264)."""
    _HELD["at"] = 0.0
    if _GUARD:
        _GUARD[0].release()


def _send_step(step: Any) -> Any:
    """Run one simulated-event step with the menu guard on; its answer: further steps to deliver next, or None."""
    _guard_menus()
    _SENDING["on"] = True
    try:
        return step()
    finally:
        _SENDING["on"] = False
        _SENDING["context_at"] = None
        _GUARD[0].release()


def _qt():
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets  # noqa: PLC0415

    return QtCore, QtGui, QtTest, QtWidgets


def pump(ms: int = 20) -> None:
    """Run the Qt event loop for *ms* milliseconds without holding the GIL while it waits.

    For a script on the GUI thread that waits for an MCP client (a live check). QTest.qWait and
    QApplication.processEvents keep the GIL while they deliver events; when one of those events opens a
    nested loop in C++ (a QMenu, a C++ modal dialog), no Python runs on the GUI thread until it closes,
    so the session pipe thread that answers the client never gets the GIL and the round trip waits
    forever (P24-W1B-001). A local event loop releases the GIL while it waits. Only live checks call this.
    """
    QtCore = _qt()[0]
    loop = QtCore.QEventLoop()
    QtCore.QTimer.singleShot(max(0, int(ms)), loop.quit)
    loop.exec()


def _error(code: str, text: str, retryable: bool | None = None, **details: Any):
    from foamcad.agent.errors import CadApiError, ErrorCode

    return CadApiError(ErrorCode[code], text, retryable=retryable, details=details or None)


def _alive(widget: Any) -> bool:
    from shiboken6 import isValid  # noqa: PLC0415

    return widget is not None and isValid(widget)


def _app():
    return _qt()[3].QApplication.instance()


def _window():
    import FoamGui

    return FoamGui.getMainWindow()


# -- widgets -----------------------------------------------------------------------------------------------


FILE_DIALOG_NAME = "FoamCADFileDialog"  # options_host.FILE_DIALOG_NAME
_QT_FILE_DIALOG_NAME = "QFileDialog"  # the name Qt gives every file dialog it builds (the core's Save / Save As)


def file_dialog_name(name: str, is_file_dialog: bool) -> str:
    """M7 D-B024-6: the name a top-level dialog should carry: a file dialog still named as Qt named it (the core's
    Save and Save As) is the in-app file dialog, as FoamCAD's own Open is. Pure."""
    return FILE_DIALOG_NAME if is_file_dialog and name in ("", _QT_FILE_DIALOG_NAME) else name


def _name_file_dialogs() -> None:
    """Rename the open core file dialogs (`file_dialog_name`), so one name reaches every in-app file dialog."""
    QtWidgets = _qt()[3]
    for top in _app().topLevelWidgets():
        if _alive(top) and isinstance(top, QtWidgets.QFileDialog):
            wanted = file_dialog_name(top.objectName(), True)
            if wanted != top.objectName():
                top.setObjectName(wanted)


def _find_widget(name: str) -> Any:
    """The first visible widget named *name* in any FoamCAD window, dialog or menu."""
    QtWidgets = _qt()[3]
    _name_file_dialogs()  # M7 D-B024-6
    found = []
    for top in _app().topLevelWidgets():
        if not _alive(top):
            continue
        if top.objectName() == name:
            found.append(top)
        found.extend(top.findChildren(QtWidgets.QWidget, name))
    # BUG-2920: findChildren can hand back a wrapper whose C++ widget is gone (a dialog that just opened)
    found = [w for w in found if _alive(w)]
    visible = [w for w in found if w.isVisible()]
    if not visible:
        hidden = " (one exists but is hidden)" if found else ""
        raise _error("MISSING_REFERENCE", f"No visible widget named {name!r}{hidden}; ui_state lists the docks, "
                                          "panel fields, menus and dialogs it sees")
    return visible[0]


def _chain(widget: Any) -> list[str]:
    names = []
    while _alive(widget):  # BUG-2920: a deleted wrapper ends the chain instead of raising
        names.append(widget.objectName())
        widget = widget.parentWidget()
    return names


def _inside(widget: Any, ancestor: Any) -> bool:
    while _alive(widget):
        if widget is ancestor:
            return True
        widget = widget.parentWidget()
    return False


def _is_popup(widget: Any) -> bool:
    QtCore = _qt()[0]
    return _alive(widget) and widget.window().windowType() == QtCore.Qt.WindowType.Popup


#: Wrappers of the open modal dialogs, kept while their dialogs live (P24-W1G-001).
_MODALS: list = []


def _modal() -> Any:
    """The open modal dialog, or None (also for a wrapper whose dialog is gone, BUG-2920).

    P24-W1G-001: the wrapper is kept while the dialog lives. A dialog made in C++ (``QInputDialog.getItem``,
    Fix Feature) has a wrapper only while Python holds one, and the wrappers reached through it (its buttons,
    its focus widget) die with it: an item click on Cancel then raised "already deleted", and Esc to its focus
    was refused as outside the dialog (live W1 G live-final3)."""
    modal = _app().activeModalWidget()
    if not _alive(modal):
        return None
    _MODALS[:] = [kept for kept in _MODALS if _alive(kept) and kept.isVisible()]
    if all(kept is not modal for kept in _MODALS):
        _MODALS.append(modal)
    return modal


def _native(dialog: Any) -> bool:
    """BUG-2923: *dialog* is shown by the operating system (a native file or colour dialog).

    QDialog keeps its own widget off screen (WA_DontShowOnScreen) while the
    platform's dialog is up; simulated Qt events cannot reach the native one.
    """
    QtCore = _qt()[0]
    return _alive(dialog) and dialog.testAttribute(QtCore.Qt.WidgetAttribute.WA_DontShowOnScreen)


def _text(widget: Any) -> str:
    QtWidgets = _qt()[3]
    for kind, read in ((QtWidgets.QAbstractButton, "text"), (QtWidgets.QLabel, "text"),
                       (QtWidgets.QLineEdit, "text"), (QtWidgets.QComboBox, "currentText"),
                       (QtWidgets.QAbstractSpinBox, "text"), (QtWidgets.QGroupBox, "title")):
        if isinstance(widget, kind):
            return str(getattr(widget, read)())
    return str(widget.windowTitle()) if widget.isWindow() else ""


def _describe(widget: Any) -> dict[str, Any] | None:
    if not _alive(widget):
        return None
    return {"objectName": widget.objectName(), "class": widget.metaObject().className(), "text": clip_text(_text(widget))}  # BUG-4404


def _title(widget: Any) -> str:
    return widget.windowTitle() or widget.objectName() or widget.metaObject().className()


def _translated() -> list[str]:
    return [tr(text) for text in BLOCKED_ACTIONS]


def _check_target(widget: Any, actions: list[str] = ()) -> None:
    """Refuse a target where a person approves or reviews, or one a modal dialog shuts off."""
    modal = _modal()
    names = _chain(widget) + (_chain(modal) if modal is not None else [])
    why = blocked(names, actions, _translated())
    if why:
        raise blocked_error(why)
    if _native(modal):
        raise _error("UNSUPPORTED_OPERATION", f"A native (operating-system) dialog {_title(modal)!r} is open: "
                                              "simulated Qt input cannot reach it, and FoamCAD takes no other "
                                              "input until it closes. A person at the desktop must answer it",
                     reason="native_dialog", dialog=_title(modal))
    if modal is not None and not _inside(widget, modal) and not _is_popup(widget):
        # BUG-4429: say how to reach the dialog: its controls by name or text, its own pixels, keys to it
        raise _error("INVALID_INPUT", f"The dialog {_title(modal)!r} is modal: only it (and menus it opens) takes "
                                      "input. Drive it with input_pointer item=<the text of a control, page, tab or "
                                      "button in it> or widget=<a control's objectName> (ui_state `modal` lists "
                                      f"them), or widget={modal.objectName()!r} with point [x, y] in the dialog's "
                                      "own pixels; keys with input_keys target=modal", reason="outside_modal",
                     dialog=_title(modal), dialog_objectName=modal.objectName())


def _refuse_name(name: str | None) -> None:
    """Refuse a blocked widget by name, before looking for it: hidden or not, it is never a target."""
    why = blocked([name]) if name else ""
    if why:
        raise blocked_error(why)


def _blocked_now() -> str:
    """Why delivery must stop now: a modal dialog where a person decides opened meanwhile."""
    modal = _modal()
    return blocked(_chain(modal), (), _translated()) if modal is not None else ""


def _close_popups(widget: Any) -> list[str]:
    """Close open menus *widget* is not in, as a real click or key elsewhere does."""
    closed, app = [], _app()
    popup = app.activePopupWidget()
    while popup is not None and not _inside(widget, popup):
        closed.append(_title(popup))
        popup.close()
        following = app.activePopupWidget()
        if following is popup:
            break
        popup = following
    return closed


def _activate(widget: Any) -> bool:
    """Make *widget*'s window Qt's active window, without taking the desktop focus from anyone.

    Focus-in/out events and window shortcuts (Esc, Ctrl+Z) follow Qt's active
    window; an inactive FoamCAD (another session, the owner's own app in
    front) would otherwise ignore them.
    """
    QtWidgets = _qt()[3]
    top = widget.window()
    if _is_popup(widget) or _app().activeWindow() is top:
        return False
    setter = getattr(QtWidgets.QApplication, "setActiveWindow", None)
    if setter is None:
        return False
    setter(top)
    return True


def _host(widget: Any) -> Any:
    """The top-level window that must be active for input to *widget*: its own window, or for a widget embedded
    in a view's scene (Spreadsheet's grid) the window of that view."""
    top = widget.window()
    embedding = _embedding(top)
    return embedding[0].window() if embedding is not None else top


def _settled(top: Any) -> bool:
    """*top* is Qt's active window and the focus has arrived in it.

    P24-W1D-003: shortcuts (a panel's Return/Ctrl+Enter) match only in the active window, FoamCAD's Enter/Esc
    filter routes on the application's focus widget, and a pressed button lifts on a focus-out; input sent while
    another window holds the activation is lost while the call reports it delivered."""
    app = _app()
    return app.activeWindow() is top and (not _alive(top.focusWidget()) or app.focusWidget() is not None)


def _view_widgets(document: Any, front: bool = True) -> tuple[Any, Any]:
    """*document*'s 3D view and its viewport widget, the view brought to the front as clicking its tab does.

    BUG-4128: only input sent to the view brings it to the front; a read (ui_state, input_probe, a screenshot)
    passes ``front=False`` and leaves the tab the user shows, so the active document stays the shown one."""
    from .view_tools import _Active, _view

    _gui_document, view = _view(document)
    viewport = view.graphicsView().viewport()
    if front and not _in_front(viewport):
        with _Active(document, restore=False):
            pass
    return view, viewport


def _in_front(viewport: Any) -> bool:
    """BUG-4128: whether *viewport* is the one shown. A view behind another tab still says isVisible() (the tabbed
    area keeps every sub-window shown), so input sent there went to a view nobody saw and made its document the
    active one while the tab showed another."""
    if not viewport.isVisible():
        return False
    QtWidgets = _qt()[3]
    widget = viewport
    while widget is not None and not isinstance(widget, QtWidgets.QMdiSubWindow):
        widget = widget.parentWidget()
    if widget is None:
        return True
    # BUG-4311: not widget.mdiArea(); that call re-parented the main QMdiArea's wrapper under this short-lived
    # sub-window, and a later collection deleted the C++ area while the main window still used it.
    host = widget.parentWidget()
    area = host.parentWidget() if host is not None else None
    if not isinstance(area, QtWidgets.QMdiArea):
        return True
    return current_tab(area) is widget


def front_page(document: Any) -> Any:
    """BUG-4425: the sheet (the QGraphicsView) of *document*'s drawing page when that page is the tab in front, else
    None. A view `point` went to the 3D view and brought it over the page the caller had put in front (ui_state
    activate_window): a zoom aimed at the sheet zoomed the model, and the next screenshot showed the model."""
    QtWidgets = _qt()[3]
    area = _window().findChild(QtWidgets.QMdiArea)
    sub = current_tab(area) if area is not None else None
    widget = sub.widget() if sub is not None else None
    if document is None or not _alive(widget) or not widget.inherits("TechDrawGui::MDIViewPage"):
        return None
    import FoamGui

    page = getattr(FoamGui.activeView(), "getPage", lambda: None)()  # the page that tab shows, and its document
    if page is None or page.Name != widget.objectName() or page.Document.Name != document.Name:
        return None
    sheet = widget.findChild(QtWidgets.QGraphicsView)
    return sheet if _alive(sheet) and sheet.isVisible() else None


def page_name(sheet: Any) -> str | None:
    """BUG-4425: the Name of the drawing page whose sheet *sheet* is (its page window's objectName, as ui_state's
    windows list it; the sheet itself is named <page>View)."""
    widget = sheet
    while _alive(widget) and not widget.inherits("TechDrawGui::MDIViewPage"):
        widget = widget.parentWidget()
    return widget.objectName() if _alive(widget) else None


def _view_pixel(view: Any, viewport: Any, point: list[float]) -> tuple[float, float]:
    """A view `point` as viewport pixels (origin top-left); [x, y, z] mm is projected."""
    if len(point) == 2:
        return float(point[0]), float(point[1])
    import FoamApp

    x, y = view.getPointOnScreen(FoamApp.Vector(*point))
    ratio = viewport.devicePixelRatioF()
    return x / ratio, (view.getSize()[1] - y - 1) / ratio


def _click_focus(widget: Any, local: Any = None) -> None:
    """Give focus as a real press would: Qt does this only for spontaneous (OS) presses, never for sent ones.

    The rule of QApplicationPrivate::giveFocusAccordingToFocusPolicy (BUG-2924): from the widget pressed up
    to its window, the first enabled widget under the point that takes click focus (it and its focus proxy)
    gets it; the walk stops at a widget (or its proxy) that has the focus already.
    """
    QtCore = _qt()[0]
    click = QtCore.Qt.FocusPolicy.ClickFocus.value

    def takes(w):
        proxy = w
        while _alive(proxy.focusProxy()):
            proxy = proxy.focusProxy()
        return all(x.focusPolicy().value & click == click for x in (w, proxy))

    point = local.toPoint() if hasattr(local, "toPoint") else local
    while _alive(widget):
        if widget.isEnabled() and (point is None or widget.rect().contains(point)) and takes(widget):
            widget.setFocus(QtCore.Qt.FocusReason.MouseFocusReason)
            return
        if widget.isWindow():
            return
        proxy = widget.focusProxy() if _alive(widget.focusProxy()) else widget
        if proxy.hasFocus():
            return
        if point is not None:
            point = point + widget.pos()
        widget = widget.parentWidget()


def _embedding(window: Any) -> tuple[Any, Any] | None:
    """(view, proxy) when top-level *window* is embedded in the scene of a visible QGraphicsView (Spreadsheet's
    grid in its ZoomableView), else None. Resolved on every call and never kept: a proxy made in C++ comes back
    as a plain QGraphicsItem wrapper (``toGraphicsObject()`` gives its class), and the wrapper
    ``graphicsProxyWidget()`` returns was already deleted live (PLAN-024 0-C probe bug2924)."""
    import shiboken6

    QtWidgets = _qt()[3]
    if not _alive(window) or window.parentWidget() is not None or window is _window():
        return None
    target = shiboken6.getCppPointer(window)[0]
    for view in _app().allWidgets():
        try:
            if not (isinstance(view, QtWidgets.QGraphicsView) and _alive(view) and view.isVisible()):
                continue
            scene = view.scene()
            for item in scene.items() if scene is not None else []:
                proxy = item.toGraphicsObject() if item.isWidget() else None
                embedded = proxy.widget() if hasattr(proxy, "widget") else None
                if embedded is not None and shiboken6.getCppPointer(embedded)[0] == target:
                    return view, proxy
        except RuntimeError:  # a wrapper deleted under us: not this view
            continue
    return None


def _route(base: Any, locals_: list[Any]) -> tuple[Any, list[Any]]:
    """The widget the mouse events go to and the global points for points *locals_* of *base*.

    A widget embedded in a QGraphicsScene is not where it shows: its points go through the scene to the
    viewport of the view showing it, so the view takes the focus and Qt's scene gives it to the embedded
    widget and delivers the events, as for a real press (BUG-2924). The view is returned, not its viewport: a
    ``viewport()`` wrapper dies with the wrapper of the view it came from (live, PLAN-024 0-C probe bug2924
    probe_r2), so the viewport is found again under each point by ``childAt`` in ``_receiver``."""
    QtCore = _qt()[0]
    embedding = _embedding(base.window()) if _alive(base) else None
    if embedding is None:
        return base, [base.mapToGlobal(local) for local in locals_]
    view, proxy = embedding
    window = base.window()
    viewport = view.viewport()
    points = []
    for local in locals_:
        inside = local if base is window else QtCore.QPointF(base.mapTo(window, local))
        at = QtCore.QPointF(view.mapFromScene(proxy.mapToScene(inside)))
        points.append(viewport.mapToGlobal(at))
    return view, points


def _columns(model: Any) -> int:
    """Column count; list models make columnCount private in PySide6 and always have one column."""
    QtCore = _qt()[0]
    return 1 if isinstance(model, QtCore.QAbstractListModel) else model.columnCount()


def _documents(document: Any) -> tuple[str, set[str]] | None:
    """(the session document's label, every open document's label) for scoping tree rows (BUG-2921)."""
    try:
        import FoamApp

        return document.Label, {d.Label for d in FoamApp.listDocuments().values()}
    except Exception:  # noqa: BLE001 - no FoamCAD documents (unit tests): no scoping
        return None


def _scoped(hits: list[Any], documents: tuple[str, set[str]] | None, text: str) -> list[Any]:
    """BUG-2921: of the rows matching *text* in a tree that lists the open documents, those of the session's
    document (and document rows themselves); other trees keep every hit.

    A model tree shows each open document with its objects under it, so the same object name can be a row of
    several documents; the session's document is the one the caller drives. A name only other documents have
    is refused, not clicked there.
    """
    if not hits or documents is None:
        return hits
    session, labels = documents

    def owner(index):
        index = index.parent()
        while index.isValid():
            if str(index.data() or "") in labels:
                return str(index.data())
            index = index.parent()
        return None

    owners = [owner(hit) for hit in hits]
    if not any(owners):
        return hits
    mine = [hit for hit, doc in zip(hits, owners) if doc == session]
    rest = [hit for hit, doc in zip(hits, owners) if doc is None]
    if not mine and not rest:
        others = sorted({doc for doc in owners if doc})
        raise _error("MISSING_REFERENCE", f"{text!r} is a row of document {', '.join(map(repr, others))} only, not "
                                          f"of this session's document {session!r}; attach to that document's "
                                          "session to drive it", reason="other_document", documents=others)
    return mine + rest


def _item(base: Any, text: str, documents: tuple[str, set[str]] | None = None) -> tuple[Any, Any, list[str]]:
    """The widget and local point of the row, menu entry, tab, button or labelled field *text* in *base*, and the
    entry text."""
    QtCore, _QtGui, _QtTest, QtWidgets = _qt()
    want = plain_text(text)
    if isinstance(base, QtWidgets.QMenu):
        for action in base.actions():
            if action.isVisible() and not action.isSeparator() and plain_text(action.text()) == want:
                return base, QtCore.QPointF(base.actionGeometry(action).center()), [action.text()]
    flags = QtCore.Qt.MatchFlag.MatchFixedString | QtCore.Qt.MatchFlag.MatchRecursive
    views = ([base] if isinstance(base, QtWidgets.QAbstractItemView) else []) + base.findChildren(
        QtWidgets.QAbstractItemView)
    for view in [v for v in views if _alive(v) and v.isVisible() and v.model() is not None]:
        model = view.model()
        if not model.rowCount():
            continue
        hits = []
        for column in range(_columns(model)):
            hits += model.match(model.index(0, column), QtCore.Qt.ItemDataRole.DisplayRole, text, -1, flags)
        for hit in _scoped(hits, documents, text):
            view.scrollTo(hit)
            rect = view.visualRect(hit)
            if rect.isValid():
                # BUG-3215: the view, not its viewport: a ``viewport()`` wrapper dies with the wrapper of the view
                # it came from (a combo's popup list), and `_receiver` finds the viewport under the point again
                return view, QtCore.QPointF(view.viewport().mapTo(view, rect.center())), []
    bars = ([base] if isinstance(base, QtWidgets.QTabBar) else []) + base.findChildren(QtWidgets.QTabBar)
    for bar in [b for b in bars if _alive(b) and b.isVisible()]:
        for index in range(bar.count()):
            if plain_text(bar.tabText(index)) == want:
                return bar, QtCore.QPointF(bar.tabRect(index).center()), []
    buttons = ([base] if isinstance(base, QtWidgets.QAbstractButton) else []) + base.findChildren(
        QtWidgets.QAbstractButton)
    found = []
    for button in [b for b in buttons if _alive(b) and b.isVisible()]:
        action = button.defaultAction() if isinstance(button, QtWidgets.QToolButton) else None
        texts = {plain_text(button.text())} | ({plain_text(action.text())} if action is not None else set())
        if want in texts:
            found.append((button, action))
    if found:
        button = one_button(found, text, _title(base))
        return button, aim(button), []  # BUG-4429: a check box's box and text, not its row's middle
    # BUG-4429: a field by the label beside it (Preferences' "Recovery interval (minutes)" spin box)
    labelled = [w for w in base.findChildren(QtWidgets.QWidget) if _alive(w) and w.isVisible()
                and (_field(w) or ("",))[0] in ("combo", "spin", "text", "text_area", "slider")
                and plain_text(_label(w)) == want]
    if len(labelled) == 1:
        return labelled[0], aim(labelled[0]), []
    if labelled:
        raise _error("AMBIGUOUS_REFERENCE", f"{text!r} labels {len(labelled)} fields in {_title(base)!r}: "
                                            f"{', '.join(w.objectName() or '(no objectName)' for w in labelled)}; "
                                            "name one by its objectName with `widget`",
                     fields=[w.objectName() for w in labelled])
    raise _error("MISSING_REFERENCE", f"No visible row, menu entry, tab or button {text!r} in "
                                      f"{_title(base)!r}", views=_views_seen(views, text))


def aim(widget: Any) -> Any:
    """BUG-4429: the local point a click on *widget* by name or text goes to: the middle of what takes the click.

    A check box or radio button takes a click only on its box and text (``hitButton``, the style's click rect); in a
    form row it spans the whole width, so a press at its middle (R24: Preferences' "Save recovery copies") toggled
    nothing. Other widgets take a click anywhere: their middle."""
    QtCore, _QtGui, _QtTest, QtWidgets = _qt()
    element = {QtWidgets.QCheckBox: QtWidgets.QStyle.SubElement.SE_CheckBoxClickRect,
               QtWidgets.QRadioButton: QtWidgets.QStyle.SubElement.SE_RadioButtonClickRect}
    for kind, sub in element.items():
        if isinstance(widget, kind):
            option = QtWidgets.QStyleOptionButton()
            widget.initStyleOption(option)
            rect = widget.style().subElementRect(sub, option, widget).intersected(widget.rect())
            if not rect.isEmpty():
                return QtCore.QPointF(rect.center())
    return QtCore.QPointF(widget.rect().center())


def reveal(widget: Any) -> None:
    """BUG-4429: scroll *widget* into the view of every scroll area it is in, as a person does before clicking a
    control of a long dialog page (Preferences > FoamCAD), so a screenshot shows what the click changed."""
    QtWidgets = _qt()[3]
    parent = widget.parentWidget()
    while _alive(parent):
        if isinstance(parent, QtWidgets.QScrollArea) and parent.widget() is not None \
                and parent.widget().isAncestorOf(widget):
            parent.ensureWidgetVisible(widget, 0, 0)
        parent = parent.parentWidget()


def _reveal_in_modal(widget: Any) -> None:
    """BUG-4429: `reveal` a control of the open modal dialog named by a call (docks and panels keep their scroll)."""
    modal = _modal()
    if modal is not None and _alive(widget) and widget is not modal and _inside(widget, modal):
        reveal(widget)


def one_button(found: list[tuple[Any, Any]], text: str, title: str) -> Any:
    """BUG-4240: the one button of *found* [(button, its default action or None)] an ``item`` names.

    The first match was clicked: the Section View panel has the plane box's Clear before its own Clear, so
    ``item: "Clear"`` cleared the picked plane and left the section on. Buttons that run the same action are one
    entry; distinct buttons with the same text are refused, each named, so the caller names one by ``widget``."""
    actions = {id(action) for _button, action in found}
    if len(found) == 1 or (None not in {a for _b, a in found} and len(actions) == 1):
        return found[0][0]
    named = [{"objectName": button.objectName(), "tooltip": button.toolTip(),
              "at": [button.mapTo(button.window(), button.rect().center()).x(),
                     button.mapTo(button.window(), button.rect().center()).y()]} for button, _action in found]
    names = ", ".join(entry["objectName"] or "(no objectName, window point %s)" % entry["at"] for entry in named)
    raise _error("AMBIGUOUS_REFERENCE", f"{text!r} names {len(found)} buttons in {title!r}: {names}; name one "
                                        "by its objectName with `widget` (or click its window point)",
                 buttons=named)


def _views_seen(views: list[Any], text: str) -> list[dict[str, Any]]:
    """BUG-3290: what the item views of a refused ``item=`` call held, so a miss says why (shown, rows, match)."""
    QtCore = _qt()[0]
    seen = []
    for view in views:
        if not _alive(view):
            continue
        model = view.model()
        rows = model.rowCount() if model is not None else 0
        hits = model.match(model.index(0, 0), QtCore.Qt.ItemDataRole.DisplayRole, text, -1,
                           QtCore.Qt.MatchFlag.MatchFixedString) if rows else []
        rect = view.visualRect(hits[0]) if hits else None
        seen.append({"class": view.metaObject().className(), "visible": view.isVisible(), "rows": rows,
                     "hits": len(hits), "size": [view.width(), view.height()],
                     "window_visible": view.window().isVisible(),
                     "rect": None if rect is None else [rect.x(), rect.y(), rect.width(), rect.height()]})
    return seen


#: The wrapper of the popup the last item call picked from (BUG-3215).
_POPUPS: list = []


def _popup_item(text: str, documents: tuple[str, set[str]] | None) -> tuple[Any, Any, list[str]]:
    """An item without a widget: the entry of the open popup menu or list, else the button of the open modal
    dialog (whose buttons often have no object name).

    BUG-2919: a popup that does not have the entry (the completer list a file name field opened) does not hide
    the modal dialog's buttons.
    """
    popup = _app().activePopupWidget()
    if _alive(popup):
        # BUG-3215: the wrappers findChildren hands back for a combo's popup list die with the popup's wrapper
        # ("already deleted" while the list lives); keep it until the next popup call
        _POPUPS[:] = [popup]
    bases = [b for b in (popup if _alive(popup) else None, _modal()) if b is not None]
    if not bases:
        raise _error("MISSING_REFERENCE", "item without widget picks an entry of the open popup menu or list, "
                                          "or a button of the open modal dialog, and none is open (an open menu also closes on any real mouse click "
                                          "on the desktop and when another window takes the foreground, as it "
                                          "does for a person; open it again)")
    for base in bases[:-1]:
        try:
            return _item(base, text, documents)
        except Exception as exc:  # noqa: BLE001 - not there (MISSING_REFERENCE): look in the modal dialog
            if getattr(getattr(exc, "code", None), "name", "") != "MISSING_REFERENCE":
                raise
    return _item(bases[-1], text, documents)


def _held() -> Any:
    """The widget holding a pressed button, or None.

    BUG-2918: a holder that is gone, or outside the modal dialog that opened meanwhile, holds nothing: Qt
    takes the implicit grab away when a modal dialog opens.
    """
    held = _HELD["receiver"]
    if held is None:
        return None
    modal = _modal()
    if not _alive(held) or (modal is not None and not _inside(held, modal) and not _is_popup(held)):
        _HELD.update(receiver=None, button=None, down=False)
        return None
    return held


def _receiver(base: Any, point: Any, is_view: bool) -> Any:
    """The widget a mouse event at global *point* goes to: the one holding the button, else the one there."""
    held = _held()
    if held is not None:
        return held
    if is_view:
        return base
    child = base.childAt(base.mapFromGlobal(point).toPoint())
    return child if child is not None else base


def system_drag_view(receiver: Any, point: Any) -> Any:
    """BUG-4211: the item view whose own drag a press at global *point* on *receiver* would start, or None.

    A drag there runs `QDrag.exec`, the system drag-and-drop loop, inside the move event that starts it. That loop
    follows the physical mouse, which simulated input never moves or releases: in W1d-2 a Structure tree drag held
    the GUI thread and the session bridge for about 6 minutes, then ended with nothing dropped. Such a drag is
    delivered as the drag-and-drop events the loop would send instead (`_pointer`)."""
    QtWidgets = _qt()[3]
    view = receiver
    while view is not None and not isinstance(view, QtWidgets.QAbstractItemView):
        view = view.parentWidget()
    if view is None or receiver not in (view, view.viewport()):
        return None
    if not view.dragEnabled() or view.dragDropMode() == QtWidgets.QAbstractItemView.DragDropMode.NoDragDrop:
        return None
    return view if view.indexAt(view.viewport().mapFromGlobal(point).toPoint()).isValid() else None


def end_view_drag(view: Any) -> None:
    """BUG-4211: end *view*'s drag as `QAbstractItemView::startDrag` returning does (its mouseMoveEvent then sets
    NoState and stops the auto scroll).

    The DragEnter the view gets as a drop target puts it in DraggingState, and Gui::TreeWidget's dropEvent (unlike
    QAbstractItemView's) never leaves it. In that state the view's next mouse move, with or without a button (the
    next input_pointer call's first move, or the move TreeWidget posts on every key press while its drag filter is
    on), starts `QDrag.exec` from the press position: R22 hang-28580-*-113154/113226/113258, the system loop
    waiting for the physical mouse."""
    if not _alive(view):
        return
    QtWidgets = _qt()[3]
    view.setState(QtWidgets.QAbstractItemView.State.NoState)
    view.stopAutoScroll()


def drag_and_drop_steps(view: Any, points: list, button: Any, modifiers: Any, count: int,
                        info: dict[str, Any], now_at: Any = lambda point: point) -> list[tuple[str, Any]]:
    """BUG-4211: the steps after the press of a drag that starts *view*'s own drag (`system_drag_view`).

    No mouse move reaches the view (a move would start the system loop); the widget under each point gets the
    DragEnter / DragMove events the loop sends, carrying the view's own mime data for its selection, and the last
    point gets the drop when its widget accepted the move, else a DragLeave. ``info["dropped"]`` says which (the
    drop was delivered; ``drop_accepted`` is the event's own flag, which Gui::TreeWidget never sets, so it says
    nothing about whether the tree moved anything: the document's undo history does). No release follows, as after a
    real drop: the view keeps the selection the drag carried; the sequence ends the view's drag as its startDrag
    would (`end_view_drag`), also when it stops before the drop."""
    QtCore, QtGui, _QtTest, QtWidgets = _qt()
    state: dict[str, Any] = {"data": None, "over": None, "accepted": False}

    def under(point):
        window = view.window()
        child = window.childAt(window.mapFromGlobal(point).toPoint())
        return child if child is not None else window

    def payload():
        if state["data"] is None:  # read after the press: the selection the press made is what is dragged
            indexes = view.selectionModel().selectedIndexes() if view.selectionModel() is not None else []
            state["data"] = view.model().mimeData(indexes) or QtCore.QMimeData()
        return state["data"]

    def leave():
        if state["over"] is not None and _alive(state["over"]):
            QtWidgets.QApplication.sendEvent(state["over"], QtGui.QDragLeaveEvent())
        state["over"] = None

    actions = view.model().supportedDragActions()

    def move(where):
        def send():
            point = now_at(where)
            target = under(point)
            local = target.mapFromGlobal(point).toPoint()
            if target is not state["over"]:
                leave()
                enter = QtGui.QDragEnterEvent(local, actions, payload(), button, modifiers)
                QtWidgets.QApplication.sendEvent(target, enter)
                state["over"] = target
            event = QtGui.QDragMoveEvent(local, actions, payload(), button, modifiers)
            QtWidgets.QApplication.sendEvent(target, event)
            state["accepted"] = event.isAccepted()
            note_pointer(point.toPoint(), QtGui.QCursor.pos())
        return send

    def drop():
        point = now_at(points[-1])
        target = state["over"]
        _HELD.update(receiver=None, button=None, down=False)  # the press's button is up with the drop
        if target is None or not _alive(target) or not state["accepted"]:
            leave()
            info["dropped"] = False
            return
        local = target.mapFromGlobal(point)
        event = QtGui.QDropEvent(local, actions, payload(), button, modifiers)
        QtWidgets.QApplication.sendEvent(target, event)
        state["over"] = None
        info["dropped"], info["drop_accepted"] = True, bool(event.isAccepted())

    steps: list[tuple[str, Any]] = []
    for a, b in zip(points, points[1:]):
        for k in range(1, count + 1):
            at = QtCore.QPointF(a.x() + (b.x() - a.x()) * k / count, a.y() + (b.y() - a.y()) * k / count)
            steps.append(("drag move", move(at)))
    if len(points) == 1:
        steps.append(("drag move", move(points[0])))
    steps.append(("drop", drop))
    info["drag_and_drop"] = _describe(view)
    return steps


def _modifiers(names: Any) -> Any:
    QtCore = _qt()[0]
    value = QtCore.Qt.KeyboardModifier.NoModifier
    for name in names or ():
        value |= {"ctrl": QtCore.Qt.KeyboardModifier.ControlModifier,
                  "shift": QtCore.Qt.KeyboardModifier.ShiftModifier,
                  "alt": QtCore.Qt.KeyboardModifier.AltModifier}[name]
    return value


def _focus_target() -> Any:
    """Where a key goes: the open menu, else the focus of the modal dialog, the active window or the main window."""
    app = _app()
    popup = app.activePopupWidget()
    if _alive(popup):
        # Qt's rule for a key while a popup is open: the popup's focus widget, else the popup (a completer list
        # forwards typing to its field, BUG-2919). BUG-3261: a combo box's open list is a frame holding the list
        # view that has the focus; the frame itself ignores Down and Return.
        focus = popup.focusWidget()
        return focus if _alive(focus) and _inside(focus, popup) else popup
    top = _modal() or app.activeWindow()
    if not _alive(top):
        # BUG-3209: with no window active, an open card takes the key, not the main; BUG-3262: else the window
        # FoamCAD had active last (the non-modal Find command), not the main window's 3D view
        top = _open_card() or _last_window() or _window()
    focus = top.focusWidget()
    if not _alive(focus):
        return top  # BUG-2920: a deleted focus wrapper falls back to the window
    # a view showing an embedded widget (Spreadsheet's grid): keys go to the embedded widget's focus
    target = _embedded_focus(focus) if isinstance(focus, _qt()[3].QGraphicsView) else None
    if target is not None:
        import shiboken6

        for widget in _app().allWidgets():
            if _alive(widget) and shiboken6.getCppPointer(widget)[0] == target:
                return widget
    return focus


def _open_card() -> Any:
    """The open adopted card in front (assembly cards: Part properties, Explode steps, ...), or None."""
    try:
        from .assembly_card_host import open_card
    except ImportError:  # FoamCAD's flat module path
        from assembly_card_host import open_card  # type: ignore[no-redef]

    card = open_card()
    return card if _alive(card) else None


def _embedded_focus(view: Any) -> int | None:
    """The address of the focus of the widget embedded in *view*'s scene that has the scene's focus.

    An address, not a widget: the embedded widget's wrapper dies with the proxy's wrapper it came from (live,
    PLAN-024 0-C probe bug2924 wrapper_probe, live-r2-v3), so the proxies are kept until the address is taken
    and the caller finds the widget again.

    A scene whose window is not active (another application in front) has no focus item (live, PLAN-024 0-C
    live-r2-w3-3); it gives the focus back when the window is active again, as the tools make it before a key.
    The answer is then the one embedded widget keeping a focus widget of its own, or the only one there is."""
    import shiboken6

    try:
        scene = view.scene()
        if scene is None:
            return None
        focus = scene.focusItem()
        items = [focus] if focus is not None else [] if scene.isActive() else scene.items()
        proxies = [item.toGraphicsObject() for item in items if item.isWidget()]
        widgets = [proxy.widget() for proxy in proxies if hasattr(proxy, "widget")]
        widgets = [widget for widget in widgets if _alive(widget)]
        held = [widget for widget in widgets if _alive(widget.focusWidget())]
        embedded = held[0] if len(held) == 1 else widgets[0] if len(widgets) == 1 else None
        if embedded is None:
            return None
        inner = embedded.focusWidget()
        return shiboken6.getCppPointer(inner if _alive(inner) else embedded)[0]
    except RuntimeError:  # a scene item deleted under us: the view itself
        return None


def _activation_changed(state: Any) -> None:
    if state != _qt()[0].Qt.ApplicationState.ApplicationActive:
        _ACTIVATION["lost"] += 1


def _focus_changed(_old: Any, new: Any) -> None:
    if _alive(new):
        _ACTIVATION["window"] = new.window()


def _last_window() -> Any:
    """The window that last had the keyboard focus, while it is still shown, or None."""
    top = _ACTIVATION.get("window")
    return top if _alive(top) and top.isVisible() and not _is_popup(top) else None


def _watch_activation() -> None:
    if not _ACTIVATION["hooked"]:
        _app().applicationStateChanged.connect(_activation_changed)
        _app().focusChanged.connect(_focus_changed)  # BUG-3262: the window to give the keys back to
        _ACTIVATION["hooked"] = True


def _note_focus() -> None:
    """Remember the focus a delivered step left (when FoamCAD is active), for `_refocus`."""
    focus = _app().focusWidget()
    if _alive(focus):
        _LEFT.update(focus=focus, lost=_ACTIVATION["lost"])


def _refocus() -> dict[str, Any] | None:
    """BUG-3072: put back the focus the tools' last step left when another application took the activation since
    and FoamCAD moved the focus meanwhile (it gives it to the active 3D view on a deactivation or activation).

    Live I3 camera f3: a click focused the Camera panel's Target X, another session came to the front and went,
    and the next call's "55.0000 mm" was typed into the 3D view (its "0" set the isometric view) while the field
    kept its old value. A person's focus does not move when another window flashes up; neither does the tools'.
    Keys for a named widget, an open menu or a modal dialog are not touched. Returns the widget refocused."""
    left = _LEFT["focus"]
    if _ACTIVATION["lost"] == _LEFT["lost"]:
        return None
    _LEFT["lost"] = _ACTIVATION["lost"]  # once per loss: a focus moved on purpose afterwards is kept
    if not _alive(left) or not left.isVisible() or not left.isEnabled() or _alive(_app().activePopupWidget()):
        return None
    top = left.window()
    modal = _modal()
    if modal is not None and modal is not top:
        return None
    if top.focusWidget() is left:
        return None
    left.setFocus(_qt()[0].Qt.FocusReason.ActiveWindowFocusReason)
    return _describe(left)


def _menus_lost() -> list[dict[str, Any]]:
    """BUG-3071/3097: the menus the tools opened that another application closed since the last report, once.

    Windows closes an application's open menus when another application comes to the front, as for a person
    switching windows; with other sessions starting on the machine this closed a drop-down right after it
    opened. The reply says so, so the caller opens it again instead of reading an empty menu list."""
    lost = list(_LOST_MENUS)
    del _LOST_MENUS[:]
    return lost


def _now() -> dict[str, Any]:
    """What may hold the input after a sequence: an open menu or dialog, and the focus."""
    popup, modal = _app().activePopupWidget(), _modal()
    popup = popup if _alive(popup) else None
    return {"popup": {**_describe(popup), "title": _title(popup)} if popup is not None else None,
            "modal": _title(modal) if modal is not None else None,
            "native_dialog": _title(modal) if _native(modal) else None, "focus": _describe(_focus_target()),
            "menus_closed_by_activation": _menus_lost()}


class Sequence:
    """Simulated events delivered one per event-loop turn, `STEP_MS` apart, after the request has returned.

    `SessionService.input` waits for it on its own thread (`wait`) and then
    reads `report` on the GUI thread. A step that opens a menu or a modal
    dialog does not return until it closes; the report then says so.
    """

    def __init__(self, steps: list[tuple[str, Any]], info: dict[str, Any], window: Any = None,
                 focus: Any = None) -> None:
        QtCore = _qt()[0]
        self.owner_thread = threading.get_ident()
        self.steps, self.info = steps, info
        self.window = window  # the top-level window that must be active for a step (`_gate`), or None
        self.focus = focus  # the widget the keys are for, which gets the focus after an activation, or None
        self.info.setdefault("activated_window", False)
        self.sent = self.returned = 0
        self.error = ""
        self.failure = None  # a retryable CadApiError `report` raises: the input could not be delivered
        self.cancelled = False
        self.on_finish = None  # a callable run once when the sequence ends (`_finish`)
        self._deadline = None
        self._confirm = 0
        self._focus = None  # the window's focus widget before the tools activated it (False: none, or put back)
        self._done = threading.Event()
        self.refocus = False  # keys for whatever has the focus: put back a focus a foreign activation moved
        self.keep = None  # [widget] the keys go to: the focus the call began with, then wherever its own steps moved it
        self.direct = False  # BUG-3267: deliver in the same call that activates the window (key input, `_gate`)
        _watch_activation()
        _SERIAL[0] += 1
        self.serial = _SERIAL[0]
        _SEQUENCES.add(self)
        QtCore.QTimer.singleShot(0, self._next)

    def _next(self) -> None:
        try:
            return self._advance()
        except Exception as exc:  # noqa: BLE001 - BUG-4348: a raise in a timer callback left the call unanswered
            self.error = f"input pump: {type(exc).__name__}: {exc}"  # and every later call queued behind it
            return self._finish()

    def _advance(self) -> None:
        if self.cancelled or self.returned == len(self.steps):
            return self._finish()
        why = _blocked_now()
        if why:
            self.error = f"stopped: a dialog where a person decides opened ({why})"
            return self._finish()
        if self._behind():
            _qt()[0].QTimer.singleShot(STEP_MS, self._next)
            return None
        label, step = self.steps[self.returned]
        if self.refocus and label not in _UNGATED:
            moved = _refocus()
            if moved is not None:
                self.info["focus_restored_after_activation"] = moved
        if self.keep is not None and label not in _UNGATED:
            try:
                self._keep_focus()
            except RuntimeError:  # BUG-4348: the kept widget was deleted while it was checked (a Spreadsheet
                self.keep[0] = None  # alias commit rebuilt its table); the keys go where the focus is
        if _HELD["taken"] and label in ("drag move", "release"):  # BUG-5065: its release would be a click there
            _HELD["taken"] = False
            self.failure = _error(
                "UNSUPPORTED_OPERATION",
                f"The person at the desktop pressed the mouse during the drag, which ended it; {label!r} and the "
                f"events after it were not delivered ({self.sent} of {len(self.steps)} sent). Read ui_state, "
                "then retry the call", retryable=True, reason="pointer_taken", step=label, events_sent=self.sent,
                events=len(self.steps))
            return self._finish()
        gate = self._gate(label) if self.window is not None and label not in _UNGATED else "go"
        if gate == "wait":
            _qt()[0].QTimer.singleShot(STEP_MS, self._next)
            return None
        if gate == "fail":
            return self._finish()
        self.sent += 1
        try:
            more = _send_step(step)
        except Exception as exc:  # noqa: BLE001 - reported to the caller, the rest is not sent
            self.error = f"{label}: {type(exc).__name__}: {exc}"
            return self._finish()
        if more:  # BUG-4403: the rest of a text run, for the widget a key moved the focus to
            self.steps[self.returned + 1:self.returned + 1] = more
        self.returned += 1
        if label not in _UNGATED:
            _note_focus()
            if self.keep is not None:
                now = _focus_target()
                self.keep[0] = now if _alive(now) else self.keep[0]
        _qt()[0].QTimer.singleShot(STEP_MS, self._next)

    def _keep_focus(self) -> None:
        """BUG-3072, live I3 camera i4: between the call and its text step something other than the call moved the
        focus from the panel field the call was made for to the 3D view (the window stayed active), and "5 mm"
        opened the in-canvas box there and set another dimension. The keys go where the call began, or where its
        own earlier steps (Tab, a menu) put the focus; a widget gone, hidden or behind a popup or dialog is not
        fought over."""
        kept = self.keep[0]
        if not _alive(kept) or not kept.isVisible() or not kept.isEnabled() or _alive(_app().activePopupWidget()):
            return
        modal = _modal()
        if (modal is not None and modal is not kept.window()) or _focus_target() is kept:
            return
        top = kept.window()
        if top.focusWidget() is kept and _app().activeWindow() is not top:
            return  # the activation gate gives the window back with this focus
        QtWidgets, now = _qt()[3], _focus_target()
        fields = (QtWidgets.QAbstractSpinBox, QtWidgets.QLineEdit, QtWidgets.QComboBox)
        if isinstance(now, fields) and not isinstance(kept, fields):
            return  # BUG-5167: the tool a click opened took the keyboard since; its digits went back to the ribbon
        kept.setFocus(_qt()[0].Qt.FocusReason.OtherFocusReason)
        self.info["focus_kept"] = _describe(kept)

    def _behind(self) -> bool:
        """BUG-3072: an earlier call still delivering its events goes first.

        A call answers after its ``wait_ms`` even when its events are still queued (under load the activation
        gate and a busy event loop delay them); the next call's events were then delivered in between, so the
        keys typed for a field reached it before the click that focuses it, or went to the 3D view. A sequence
        whose step is inside a menu's or dialog's own loop is not waited for: the next call answers it."""
        return any(other.serial < self.serial and not other._done.is_set() and not other.cancelled
                   and other.sent == other.returned for other in list(_SEQUENCES))

    def _gate(self, label: str) -> str:
        """P24-W1D-003: "go" once the window is Qt's active window with its focus settled, "wait" while it is
        being made so, "fail" (with a retryable `failure`) when it cannot be within `ACTIVATE_MS`.

        Another window (another application in front) can take the activation back after the tools gave it to
        FoamCAD; a pointer step is delivered only after the activation has held for `SETTLE_CHECKS` checks (a
        list or menu it opens would be closed by the next change). BUG-3267: a key step (`direct`) is delivered
        in the same call that makes the window Qt's active window, before the event loop runs again: the
        activation and the focus are Qt's own state, set synchronously, and no other window (another FoamCAD
        session on the machine) can take them back before the keys have arrived. With several live sessions on
        the machine they took the activation from each other within the settle wait, and keys were lost or a call
        failed. A key step waits only when the activation could not be set at once. The activation must not move
        the focus either: FoamCAD gives it to the active 3D view when the window is activated or deactivated (live
        round3 after1, after5), so the widget the keys are for (else the one that had it before) gets it."""
        try:
            top = self.window()
        except RuntimeError:
            top = None
        if not _alive(top) or _is_popup(top) or _alive(_app().activePopupWidget()):
            return "go"  # a menu or list holds the input itself
        if _settled(top):
            if self._confirm > 0:
                self._confirm -= 1
                return "wait"
            before = self._focus
            if (before and _alive(before) and _app().focusWidget() is not before and _inside(before, top)
                    and before.isVisible() and before.isEnabled()):
                before.setFocus(_qt()[0].Qt.FocusReason.ActiveWindowFocusReason)
                self.info["focus_restored"] = _describe(before)
                self._focus = False  # once: a widget that takes the focus again is not fought over
                self._confirm = SETTLE_CHECKS
                return "wait"
            self._deadline = self._focus = None
            return self._lifted(label)
        if self._focus is None:
            focus = self.focus() if self.focus is not None else None
            focus = focus if _alive(focus) and focus.focusPolicy() != _qt()[0].Qt.FocusPolicy.NoFocus \
                else top.focusWidget()
            self._focus = focus if _alive(focus) else False
        now = time.monotonic()
        if self._deadline is None:
            self._deadline = now + ACTIVATE_MS / 1000.0
        elif now > self._deadline:
            active = _app().activeWindow()
            self.failure = _error(
                "UNSUPPORTED_OPERATION",
                f"The FoamCAD window {_title(top)!r} could not be made the active window: another window keeps "
                f"taking the activation, so {label!r} and the events after it were not delivered "
                f"({self.sent} of {len(self.steps)} sent). Retry the call",
                retryable=True, reason="window_not_active", step=label, events_sent=self.sent,
                events=len(self.steps), window=_describe(top), active_window=_describe(active),
                activations=self.info.get("activations", 0))
            return "fail"
        _activate(top)
        self.info["activated_window"] = True
        self.info["activations"] = self.info.get("activations", 0) + 1
        if self.direct:  # BUG-3267: the keys now, while the activation just set still holds
            before = self._focus
            if (before and _alive(before) and _app().focusWidget() is not before and _inside(before, top)
                    and before.isVisible() and before.isEnabled()):
                before.setFocus(_qt()[0].Qt.FocusReason.ActiveWindowFocusReason)
                self.info["focus_restored"] = _describe(before)
            if _settled(top):
                self._deadline = self._focus = None
                self._confirm = 0
                return self._lifted(label)
        self._confirm = SETTLE_CHECKS
        return "wait"

    def _lifted(self, label: str) -> str:
        """A release on a button that lost its press since: another window took the activation in between
        (QAbstractButton lifts on a focus-out), so the click would not happen and is reported as failed.

        BUG-2750/3095: also when the activation came back without the tools (another application in front for a
        moment, live AU5 camera_probe3 case D: Done "clicked", the panel stayed open with nothing stored). Only a
        button the press left down counts: a drop-down arrow's press returns once its menu has closed."""
        held = _HELD["receiver"]
        if (label != "release" or not _HELD.get("down") or not _alive(held)
                or not isinstance(held, _qt()[3].QAbstractButton) or held.isDown()):
            return "go"
        _HELD.update(receiver=None, button=None, down=False)
        self.failure = _error(
            "UNSUPPORTED_OPERATION",
            f"Another window took the activation between the press and the release on {_title(held)!r}; the "
            "button lost its press, so the click did not happen. Retry the call",
            retryable=True, reason="press_lifted", receiver=_describe(held), events_sent=self.sent,
            activations=self.info.get("activations", 0))
        return "fail"

    def _finish(self) -> None:
        if self.failure or self.error or self.cancelled:
            end_hold()
        if getattr(self, "on_finish", None) is not None:  # BUG-4211: whether the steps all ran or it stopped
            hook, self.on_finish = self.on_finish, None
            try:
                hook()
            except Exception as exc:  # noqa: BLE001 - reported, the call is still answered
                self.error = self.error or f"finish: {type(exc).__name__}: {exc}"
        self._done.set()
        _SEQUENCES.discard(self)

    def wait(self, timeout: float) -> bool:
        return self._done.wait(timeout)

    def cancel(self) -> None:
        self.cancelled = True

    def report(self) -> dict[str, Any]:
        if self.failure is not None:
            raise self.failure  # never a "completed" for input the activation swallowed
        done = self._done.is_set() and not self.error and not self.cancelled
        note = None
        if not self._done.is_set():
            note = ("the last event is still being handled: a menu or dialog it opened is waiting for input"
                    if self.sent > self.returned else "events are still being delivered; wait_ms was too short")
        return {**self.info, "completed": done, "events_sent": self.sent, "events": len(self.steps),
                "error": self.error or None, "note": note, **_now()}


# -- input_pointer -------------------------------------------------------------------------------------------


def _pointer(document: Any, args: dict[str, Any]) -> Sequence:
    QtCore, QtGui, _QtTest, QtWidgets = _qt()
    Qt, E = QtCore.Qt, QtCore.QEvent.Type
    action = args["action"]
    button = {"left": Qt.MouseButton.LeftButton, "right": Qt.MouseButton.RightButton,
              "middle": Qt.MouseButton.MiddleButton}[args.get("button", "left")]
    modifiers = _modifiers(args.get("modifiers"))
    view = None
    actions: list[str] = []
    named = None  # BUG-3131: a widget named by the call; its points are found again when each event is sent
    framed = None  # BUG-4426: the widget the call named, whose frame `point` and `path` (and pressed.at) are in
    sheet = None
    if "widget" in args or "item" in args:
        _refuse_name(args.get("widget"))
        documents = _documents(document) if "item" in args else None
        if "item" in args and "widget" not in args:
            base, local, actions = _popup_item(args["item"], documents)
            _reveal_in_modal(base)
            base, points = _route(base, [local])
        elif "item" in args:
            called = _find_widget(args["widget"])
            base, local, actions = _item(called, args["item"], documents)
            _reveal_in_modal(base)
            found, (base, points) = base, _route(base, [local])
            if base is found:  # BUG-3131 for an item too: a task panel button laid out anew moves under the press
                named, points, framed = found, [local], called
        else:
            base = _find_widget(args["widget"])
            frame = args.get("path") or ([args["point"]] if "point" in args else [None])
            if frame == [None]:
                _reveal_in_modal(base)
            # BUG-4429: no point: the middle of what takes the click (a check box's box and text)
            locals_ = [QtCore.QPointF(*p) if p is not None else aim(base) for p in frame]
            named, (base, points) = base, _route(base, locals_)
            if base is named:  # not embedded in a scene: keep the points in the widget, mapped at delivery
                points, framed = locals_, named
            else:
                named = None
    else:
        if _modal() is not None:  # BUG-4429: refused before the view is raised behind the dialog, naming how to drive it
            _check_target(_window())
        frame = args.get("path") or [args["point"]]
        sheet = front_page(document) if all(len(p) == 2 for p in frame) else None
        if sheet is not None:  # BUG-4425: the drawing page shown takes the input, as a person's click there does
            base = sheet.viewport()
            points = [base.mapToGlobal(QtCore.QPointF(*p)) for p in frame]
        else:
            raised = not _in_front(_view_widgets(document, front=False)[1])  # BUG-4128: said in the result
            view, base = _view_widgets(document)
            pixels = [_view_pixel(view, base, p) for p in frame]
            x, y = pixels[0]
            if action in ("click", "double_click", "press", "drag") and not (
                    0 <= x < base.width() and 0 <= y < base.height()):
                # BUG-4601: a person cannot press where the view does not show; a drag begun inside may still leave
                raise _error("INVALID_INPUT", f"The point is outside the visible 3D view (pixel [{x:.0f}, {y:.0f}] "
                                              f"in a {base.width()}x{base.height()} view): frame it first "
                                              "(view_focus or view_set) and press where input_probe says inside",
                             reason="outside_view", view_pixel=[round(x, 1), round(y, 1)],
                             view_size=[base.width(), base.height()])
            points = [base.mapToGlobal(QtCore.QPointF(*p)) for p in pixels]
    is_view = view is not None

    pressed_origin = [None]

    def now_at(point):
        """The global position of *point* now: a named widget may have moved (a ribbon re-laid out) since the
        call was made, and a press at the old position would miss it (BUG-3131). From the press on, the points
        stay where the widget was at the press: a drag that moves the widget itself (a canvas label dragged aside)
        would otherwise chase it, each move adding the distance already moved (BUG-2810)."""
        if named is None:
            return point
        if pressed_origin[0] is not None:
            return pressed_origin[0] + point
        return named.mapToGlobal(point)

    first = _receiver(base, now_at(points[0]), is_view)
    if isinstance(first, QtWidgets.QMenu) and not actions:
        entry = first.actionAt(first.mapFromGlobal(now_at(points[0])).toPoint())
        actions = [entry.text()] if entry is not None else []
    _check_target(first, actions)

    info: dict[str, Any] = {"action": action, "receiver": _describe(first), "view": is_view}
    if is_view:  # BUG-4128: the view clicked is the session document's, brought to the front if another was shown
        info["view_document"], info["raised_view"] = document.Name, raised
    elif sheet is not None:  # BUG-4425: the session document's drawing page in front took it; no tab switched
        info["view_document"], info["raised_view"] = document.Name, False
        info["drawing_page"] = page_name(sheet)
    entry = first.actionAt(first.mapFromGlobal(now_at(points[-1])).toPoint()) if isinstance(first, QtWidgets.QMenu) else None
    if entry is not None:  # a menu that closes mid-click (a real click elsewhere) leaves the entry untriggered
        info["triggered"] = False

        def triggered(*_args):
            info["triggered"] = True
        entry.triggered.connect(triggered)
    if is_view:
        info["view_pixels"] = [[round(c, 1) for c in _view_pixel(view, base, p)] for p in frame]

    def prepare():
        info["closed_popups"] = _close_popups(first)

    called_at = now_at(points[0]).toPoint() if named is not None else None

    def mouse(kind, where, which=Qt.MouseButton.NoButton):
        def send():
            point = now_at(where)
            if kind == E.MouseButtonPress and named is not None:
                pressed_origin[0] = named.mapToGlobal(QtCore.QPointF(0, 0))
            receiver = _receiver(base, point, is_view)
            if kind == E.MouseButtonPress:
                held = which
            elif kind == E.MouseButtonRelease:
                held = Qt.MouseButton.NoButton
            else:
                held = _HELD["button"] or Qt.MouseButton.NoButton
            local = receiver.mapFromGlobal(point)
            if kind == E.MouseButtonPress:
                # BUG-3131: the reply names the widget that took the press, where, and whether it moved since
                info["pressed"] = {**(_describe(receiver) or {}), "at": [round(local.x()), round(local.y())],
                                   "receiver_at": [round(local.x()), round(local.y())],
                                   "inside": receiver.rect().contains(local.toPoint())}
                if framed is not None and _alive(framed):  # BUG-4426: `at` is in the frame of the call's `point`
                    mine = framed.mapFromGlobal(point)  # and `path` (the widget named, the Structure dock, also for
                    info["pressed"]["at"] = [round(mine.x()), round(mine.y())]  # an `item`), so a drag aimed from
                    info["pressed"]["widget_at"] = info["pressed"]["at"]  # a click's reply lands where it clicked;
                    # `receiver_at` is in the receiver (a tree's viewport); widget_at (BUG-4211) is the same as `at`
                if called_at is not None and point.toPoint() != called_at:
                    info["moved"] = [point.toPoint().x() - called_at.x(), point.toPoint().y() - called_at.y()]
                _click_focus(receiver, local)
            event = QtGui.QMouseEvent(kind, local, point, which, held, modifiers)
            event.setTimestamp(_event_time())  # BUG-3246: as an operating-system event carries its time
            note_pointer(point.toPoint(), QtGui.QCursor.pos())
            if kind == E.MouseButtonRelease:
                # BUG-2918: the button is up before the release is handled. A release that opens a modal dialog
                # returns only when the dialog closes; the calls answering that dialog must not go to this one.
                _HELD.update(receiver=None, button=None, down=False)
            _HELD["at"] = time.monotonic()
            QtWidgets.QApplication.sendEvent(receiver, event)
            if kind == E.MouseButtonPress:
                _HELD.update(receiver=receiver, button=which, taken=False,
                             down=isinstance(receiver, QtWidgets.QAbstractButton) and receiver.isDown())
        return send

    def context(where):
        def send():
            point = now_at(where)
            receiver = _receiver(base, point, is_view)
            if isinstance(receiver, QtWidgets.QMenu):
                return
            event = QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Reason.Mouse,
                                            receiver.mapFromGlobal(point).toPoint(), point.toPoint(), modifiers)
            _SENDING["context_at"] = point.toPoint()  # the menu opens here, not at the person's cursor
            QtWidgets.QApplication.sendEvent(receiver, event)
        return send

    def wheel(where):
        def send():
            point = now_at(where)
            receiver = _receiver(base, point, is_view)
            notch = 120 if args["delta"] > 0 else -120
            target = receiver
            while True:
                event = QtGui.QWheelEvent(target.mapFromGlobal(point), point, QtCore.QPoint(0, 0),
                                          QtCore.QPoint(0, notch), _HELD["button"] or Qt.MouseButton.NoButton,
                                          modifiers, Qt.ScrollPhase.NoScrollPhase, False)
                event.setTimestamp(_event_time())  # BUG-3288: as BUG-3246 for clicks
                event.ignore()
                QtWidgets.QApplication.sendEvent(target, event)
                # BUG-4309: Qt climbs only a real (spontaneous) wheel to the parents; a sent one stopped at the
                # radio, label or list under the pointer, so an options panel never scrolled. Climb as Qt does.
                if (is_view or event.isAccepted() or target.isWindow()
                        or target.testAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
                        or target.parentWidget() is None):
                    break
                target = target.parentWidget()
            if is_view and receiver.parentWidget() is not None:
                # A sent wheel event does not climb from the GL surface to the viewer, where Quarter hands it to
                # Coin (bug2264_navigation_gui_check): send it to the viewer as well, as a real wheel reaches both.
                event = QtGui.QWheelEvent(receiver.mapFromGlobal(point), point, QtCore.QPoint(0, 0),
                                          QtCore.QPoint(0, notch), _HELD["button"] or Qt.MouseButton.NoButton,
                                          modifiers, Qt.ScrollPhase.NoScrollPhase, False)
                event.setTimestamp(_event_time())
                QtWidgets.QApplication.sendEvent(receiver.parentWidget(), event)
        return send

    start, end = points[0], points[-1]
    steps: list[tuple[str, Any]] = [("prepare", prepare)]
    if action != "release":
        steps.append(("move", mouse(E.MouseMove, start)))
    if action in ("click", "double_click", "press", "drag"):
        steps.append(("press", mouse(E.MouseButtonPress, start, button)))
    if action in ("click", "double_click"):
        steps.append(("release", mouse(E.MouseButtonRelease, start, button)))
    if action == "double_click":
        steps.append(("double click", mouse(E.MouseButtonDblClick, start, button)))
        steps.append(("release", mouse(E.MouseButtonRelease, start, button)))
    # BUG-4211: a drag that starts an item view's own drag (the Structure tree) is delivered as drag-and-drop
    # events; its moves would start the system loop, which waits for the physical mouse
    dropping = system_drag_view(first, now_at(start)) if action == "drag" and not is_view else None
    if dropping is not None:
        steps.extend(drag_and_drop_steps(dropping, points, button, modifiers, args.get("steps", 8), info, now_at))
    elif action == "drag":
        count = args.get("steps", 8)
        for a, b in zip(points, points[1:]):
            for k in range(1, count + 1):
                at = QtCore.QPointF(a.x() + (b.x() - a.x()) * k / count, a.y() + (b.y() - a.y()) * k / count)
                steps.append(("drag move", mouse(E.MouseMove, at)))
    if action == "release" or (action == "drag" and dropping is None):
        steps.append(("release", mouse(E.MouseButtonRelease, end, button)))
    if action in ("click", "release") and button == Qt.MouseButton.RightButton and not is_view:
        steps.append(("context menu", context(end)))  # the 3D view's own navigation opens its menu
    if action == "scroll":
        steps.extend(("wheel", wheel(start)) for _ in range(abs(args["delta"])))

    def settle():
        if entry is not None:
            try:
                entry.triggered.disconnect(triggered)
            except (RuntimeError, TypeError):  # the menu and its entry are gone already
                pass
    steps.append(("settle", settle))
    sequence = Sequence(steps, info, lambda: _host(_held() or base))
    if dropping is not None:  # the first step runs on a later event-loop turn, after this is set
        sequence.on_finish = lambda: end_view_drag(dropping)
    return sequence


# -- input_keys ----------------------------------------------------------------------------------------------


def _event_time() -> int:
    """The time stamp of a simulated pointer, wheel (BUG-3288) or key event: milliseconds on the clock Windows
    stamps its input with (the system tick count, which ``time.monotonic`` reads). BUG-3246: a constructed event carries 0, so every click
    looked as soon after the one before as could be, and FoamCAD's multi-click gestures (gestures.advance_click)
    took two clicks at one point seconds apart for a double click: the second was swallowed and grew the selection
    (an empty-canvas click on Fill Round never reached the tool, which did not commit)."""
    return int(time.monotonic() * 1000)


def _key(name: str) -> Any:
    """Qt key for a parsed key name, or the character itself (QTest's character overload)."""
    Qt = _qt()[0].Qt
    if len(name) == 1:
        return getattr(Qt.Key, "Key_" + name.upper()) if name.isalnum() and name.isascii() else name
    return getattr(Qt.Key, "Key_Return" if name == "Enter" else "Key_" + name)


def _press(widget: Any, name: str, modifiers: Any = None) -> None:
    """Press and release one key: a key name or one character.

    BUG-2917: QTest's character overloads abort the whole process (0xC0000409) on a character outside
    printable ASCII (a line break, 'é', '°'); such a character is sent as a key event carrying it as text, as
    a keyboard layout does.
    """
    QtCore, _QtGui, QtTest, _QtWidgets = _qt()
    modifiers = QtCore.Qt.KeyboardModifier.NoModifier if modifiers is None else modifiers
    if len(name) == 1 and not (name.isascii() and name.isprintable()):
        for kind in (QtTest.QTest.KeyAction.Press, QtTest.QTest.KeyAction.Release):
            QtTest.QTest.sendKeyEvent(kind, widget, QtCore.Qt.Key.Key_unknown, name, modifiers)
        return
    QtTest.QTest.keyClick(widget, _key(name), modifiers)
    if modifiers != QtCore.Qt.KeyboardModifier.NoModifier:
        # BUG-5139: the chord's last event carries its modifiers, and Qt kept them as held (the next drag was a
        # Ctrl-drag). A release with none ends them.
        try:
            QtTest.QTest.keyRelease(widget, QtCore.Qt.Key.Key_Control, QtCore.Qt.KeyboardModifier.NoModifier)
        except RuntimeError:  # the chord closed the widget it went to
            QtTest.QTest.keyRelease(_focus_target(), QtCore.Qt.Key.Key_Control,
                                    QtCore.Qt.KeyboardModifier.NoModifier)


def _type(widget: Any, text: str) -> None:
    """Type *text* (no line breaks or tabs: `text_runs` makes those keys) one character at a time."""
    QTest = _qt()[2].QTest
    if text.isascii() and text.isprintable():
        QTest.keyClicks(widget, text)
        return
    for char in text:
        if char.isascii() and char.isprintable():
            QTest.keyClick(widget, char)  # the character overload keeps its case, as keyClicks does
        else:
            _press(widget, char)


def _keys(document: Any, args: dict[str, Any]) -> Sequence:
    QtWidgets = _qt()[3]
    fixed = None
    if "widget" in args:
        _refuse_name(args["widget"])
        fixed = _find_widget(args["widget"])
        text_types = (QtWidgets.QPlainTextEdit, QtWidgets.QTextEdit, QtWidgets.QLineEdit)
        if isinstance(fixed, QtWidgets.QDockWidget) and isinstance(fixed.widget(), text_types):
            # D-B093-4: a dock (Python console, Report view) does not take keys; they went up to the main window,
            # where 2 and 3 are view shortcuts. The text field it holds gets them.
            fixed = fixed.widget()
    elif args.get("target") == "view":
        fixed = _view_widgets(document)[1]
    elif args.get("target") == "modal" and _modal() is None:  # BUG-4429: keys meant for a dialog never reach the main
        raise _error("MISSING_REFERENCE", "target=modal: no modal dialog is open (ui_state `modal` is null); the keys "
                                          "were not sent", reason="no_modal")

    def target():
        return fixed if fixed is not None and _alive(fixed) else _focus_target()

    moved = _refocus() if fixed is None else None
    first = target()
    chords = [parse_chord(chord) for chord in args.get("keys", ())]
    actions: list[str] = []
    if isinstance(first, QtWidgets.QMenu) and ("text" in args or any(key != "Escape" for _m, key in chords)):
        actions = [a.text() for a in first.actions()]  # a menu with a review decision takes only Escape
    _check_target(first, actions)
    info: dict[str, Any] = {"receiver": _describe(first)}
    if moved is not None:
        info["focus_restored_after_activation"] = moved

    def prepare():
        if fixed is not None:
            info["closed_popups"] = _close_popups(first)

    def type_run(run):
        """BUG-4403: a key can move the focus (a digit on a combo of an Options form goes to its value field,
        BUG-4319); the rest of the run then goes where the focus went, as a typist's next key does, in the next
        step, after the event loop has handled the move. Characters for one widget stay one step."""
        widget = target()
        for index, char in enumerate(run):
            _type(widget, char)
            rest = run[index + 1:]
            if rest and target() is not widget:
                return [("text", lambda r=rest: type_run(r))]
        return None

    steps: list[tuple[str, Any]] = [("prepare", prepare)]
    if "text" in args:
        # BUG-2917: a line break is the Return key and a tab the Tab key, as typed on a keyboard
        for kind, run in text_runs(args["text"]):
            steps.append(("text" if kind == "text" else run,
                          (lambda r=run: type_run(r)) if kind == "text" else (lambda r=run: _press(target(), r))))
    for chord, (mods, name) in zip(args.get("keys", ()), chords):
        steps.append((chord, lambda n=name, m=_modifiers(mods): _press(target(), n, m)))
    steps.append(("settle", lambda: None))
    sequence = Sequence(steps, info, lambda: _host(target()), (lambda: fixed) if fixed is not None else None)
    sequence.refocus = fixed is None and not isinstance(first, QtWidgets.QMenu)
    sequence.direct = True  # BUG-3267: keys do not wait for an activation another session can take back
    # BUG-4012: only a widget that holds its window's focus is kept. A dialog whose activation had not arrived yet
    # (a busy machine) has no focus widget, so `_focus_target` names the dialog itself; keeping that took the focus
    # off the field the late activation gave it, and the text went to the dialog.
    if sequence.refocus and _alive(first) and first is not _window() and first.window().focusWidget() is first:
        sequence.keep = [first]
    return sequence


# -- input_probe ---------------------------------------------------------------------------------------------


def _selection() -> tuple[Any, list[dict[str, Any]]]:
    import FoamGui

    pre = FoamGui.Selection.getPreselection()
    preselection = ({"document": pre.DocumentName, "object": pre.ObjectName,
                     "sub_elements": list(pre.SubElementNames)} if getattr(pre, "ObjectName", "") else None)
    selection = [{"document": s.DocumentName, "object": s.ObjectName, "sub_elements": list(s.SubElementNames)}
                 for s in FoamGui.Selection.getSelectionEx("*")]
    return preselection, selection


def _geometry(widget: Any) -> dict[str, int]:
    """*widget*'s rectangle in main-window pixels."""
    QtCore = _qt()[0]
    corner = _window().mapFromGlobal(widget.mapToGlobal(QtCore.QPoint(0, 0)))
    return {"x": corner.x(), "y": corner.y(), "width": widget.width(), "height": widget.height()}


#: SoFCUnifiedSelection::getPriority: a vertex over an edge over a face.
_PICK_PRIORITY = (("Vertex", 3), ("Edge", 2), ("Face", 1))


def click_hit(infos: Any) -> Any:
    """BUG-3905: of a view's ``getObjectsInfo`` hits (front first), the one a click there selects, or None.

    A click (SoFCUnifiedSelection::getPickedList) takes the front hit, but a later edge or vertex hit of the same
    object whose point is within 0.2 (Coin's ``SbVec3f::equals``: squared distance) of the front point wins over
    a face. The probe took the front hit alone, at a smaller radius (4 px) than the viewer's, so it named a face
    where the click selected an edge."""
    infos = list(infos or ())
    if not infos:
        return None

    def owner(info):
        parent = info.get("ParentObject")
        return info.get("Document"), getattr(parent, "Name", None) or info.get("Object")

    def priority(info):
        name = str(info.get("Component") or "").rpartition(".")[2]
        return next((rank for prefix, rank in _PICK_PRIORITY if name.startswith(prefix)), 0)

    def point(info):
        return tuple(float(info.get(k, 0.0)) for k in ("x", "y", "z"))

    picked, rank, front = infos[0], priority(infos[0]), point(infos[0])
    for info in infos[1:]:
        if owner(info) != owner(infos[0]):
            break
        here = point(info)
        if priority(info) > rank and sum((a - b) ** 2 for a, b in zip(front, here)) <= 0.2:
            picked, rank = info, priority(info)
    return picked


#: BUG-4337: a front dragger's name in the probe, by the manip or dragger class on the picked path.
_DRAGGER_NAMES = {"ClipPlaneManip": "section_plane"}


def path_dragger(path: Any, is_dragger: Any) -> dict[str, Any] | None:
    """BUG-4337: the outermost dragger or manip on a picked *path* (a press there drags it and selects nothing), or
    None: ``{"class": <its dragger's class>, "name": <known name, else that class>}``. A pick path stops at a manip
    (its dragger is a hidden child), so a manip counts as its dragger; the Section View jack (a clip-plane manip)
    is named ``section_plane``."""
    for index in range(path.getLength()):
        node = path.getNode(index)
        name = node.getTypeId().getName().getString()
        if not (is_dragger(node) or name.endswith("Manip")):
            continue
        dragger = node.getDragger() if hasattr(node, "getDragger") else None
        kind = dragger.getTypeId().getName().getString() if dragger is not None else name
        return {"class": kind, "name": _DRAGGER_NAMES.get(name, kind)}
    return None


def _front_pick(view: Any, viewport: Any, pixel: tuple[float, float], read: Any) -> Any:
    """``read(picked_point)`` for the front hit at view *pixel*, picked as the viewer picks (its pick radius, the
    whole scene graph, draggers and the sketch edit nodes included), or None when nothing is there. *read* runs
    while the pick action lives: its picked path is freed with it."""
    from pivy import coin

    manager = view.getViewer().getSoRenderManager()
    try:
        radius = float(view.getViewer().getPickRadius())
    except Exception:  # noqa: BLE001 - a viewer without the accessor: the stock radius
        radius = 5.0
    ratio = viewport.devicePixelRatioF()
    action = coin.SoRayPickAction(manager.getViewportRegion())
    action.setPoint(coin.SbVec2s(int(round(pixel[0] * ratio)), int(round(view.getSize()[1] - pixel[1] * ratio - 1))))
    action.setRadius(radius)
    action.apply(manager.getSceneGraph())
    picked = action.getPickedPoint()
    return None if picked is None else read(picked)


def _front_dragger(view: Any, viewport: Any, pixel: tuple[float, float]) -> dict[str, Any] | None:
    """BUG-4337: the dragger a click at view *pixel* takes first, or None. ``getObjectsInfo`` skips nodes outside a
    view provider, so the probe named a face behind the Section View jack that a click never reached."""
    from pivy import coin

    kind = coin.SoDragger.getClassTypeId()
    return _front_pick(view, viewport, pixel, lambda picked: path_dragger(picked.getPath(),
                                                                          lambda node: node.isOfType(kind)))


def front_gizmo(view: Any, pixel: tuple[float, float]) -> dict[str, Any] | None:
    """BUG-4421: the light gizmo handle a click at view *pixel* takes, or None. The gizmos are unpickable to a ray
    (``getObjectsInfo`` and the dragger pick look through them) and take the press in the view's event filter,
    before Coin, so the probe named the face behind a light's badge that the click selected the light instead."""
    from .scene_fx import gizmo

    found = gizmo.press_taken_at(view, pixel[0], pixel[1])
    return None if found is None else {"class": "LightGizmo", "name": "light_gizmo", "light": found[0],
                                       "handle": found[1]}


#: BUG-4338: the sketch edit-mode node (``EditModeCoinManager``) a pick path passes through, and what it draws.
SKETCH_EDIT_ROOT = "Sketch_EditRoot"
#: Name prefixes: the geometry layers are ``PointSet<layer>`` and ``CurvesLineSet<layer*10+sublayer>``.
_SKETCH_NODES = (("ConstraintGroup", "constraint"), ("OriginPointSet", "root_point"),
                 ("RootCrossLineSet", "axis"), ("PointSet", "vertex"), ("CurvesLineSet", "edge"))


def _sketch_kind(names: list[str]) -> str | None:
    return next((what for prefix, what in _SKETCH_NODES for name in names if name.startswith(prefix)), None)


def sketch_element(names: list[str], constraint: int | None, local: tuple[float, float],
                   edges: list[tuple[str, float]], vertices: list[tuple[str, float]]) -> dict[str, Any] | None:
    """BUG-4338: the sketch element a pick in sketch edit took, as the Sketcher names it in a selection
    (``EdgeN``, ``VertexN``, ``ConstraintN``, ``RootPoint``, ``H_Axis``/``V_Axis``), or None when the path is not
    under the sketch's edit root. *names*: the node names along the pick path; *constraint*: the child index under
    ``ConstraintGroup``; *local*: the picked point in sketch coordinates; *edges* and *vertices*: (sub-element name,
    distance to it), the nearest is taken. An edit node it cannot map gives ``sub_element`` "" and says so."""
    if SKETCH_EDIT_ROOT not in names:
        return None
    kind = _sketch_kind(names)
    sub = ""
    if kind == "constraint" and constraint is not None:
        sub = "Constraint%d" % (constraint + 1)
    elif kind == "root_point":
        sub = "RootPoint"
    elif kind == "axis":
        sub = "H_Axis" if abs(local[1]) <= abs(local[0]) else "V_Axis"
    elif kind == "vertex" and vertices:
        sub = min(vertices, key=lambda pair: pair[1])[0]
    elif kind == "edge" and edges:
        sub = min(edges, key=lambda pair: pair[1])[0]
    result = {"kind": kind or "other", "sub_element": sub}
    if not sub:
        result["note"] = ("the press lands on a sketch edit-mode node (%s) the probe cannot name; "
                          "ui_state's selection after a click shows what it took" % (names[-1] if names else "?"))
    return result


def _curve_distance(geometry: Any, point: Any) -> float:
    """BUG-4338: the distance from *point* to a sketch curve, through the curve's own projection (``parameter``,
    clamped to its trimmed range) and ``value``; a sketch point is its X, Y."""
    if not hasattr(geometry, "parameter"):
        return math.hypot(geometry.X - point.x, geometry.Y - point.y)
    u = geometry.parameter(point)
    first, last = getattr(geometry, "FirstParameter", u), getattr(geometry, "LastParameter", u)
    return (geometry.value(min(max(u, first), last)) - point).Length


def _sketch_hit(document: Any, view: Any, viewport: Any, pixel: tuple[float, float]) -> dict[str, Any] | None:
    """BUG-4338: in sketch edit, the element under view *pixel* as the Sketcher's own pick takes it, or None (not in
    sketch edit, or nothing of the sketch there). ``getObjectsInfo`` never reports the edit-mode nodes, so the probe
    said null for every sketch edge, point and dimension."""
    import FoamApp
    import FoamGui

    gui_document = FoamGui.getDocument(document.Name)
    edited = gui_document.getInEdit() if gui_document is not None else None
    sketch = getattr(edited, "Object", None)
    if sketch is None or getattr(sketch, "TypeId", "") != "Sketcher::SketchObject":
        return None

    def read(picked):
        path = picked.getPath()
        nodes = [path.getNode(i) for i in range(path.getLength())]
        names = [node.getName().getString() for node in nodes]
        constraint = None
        if "ConstraintGroup" in names:
            at = names.index("ConstraintGroup")
            constraint = path.getIndex(at + 1) if at + 1 < path.getLength() else None
        point = picked.getPoint()
        return names, constraint, FoamApp.Vector(point[0], point[1], point[2])

    found = _front_pick(view, viewport, pixel, read)
    if found is None:
        return None
    names, constraint, world = found
    local = sketch.getGlobalPlacement().inverse().multVec(world)
    edges, vertices = [], []
    kind = _sketch_kind(names)
    if kind == "edge":
        # ExternalGeo[0] and [1] are the H and V axes (geoId -1, -2); [k] is ExternalEdge(k - 1), as the Sketcher
        # names it in a selection
        candidates = [("Edge%d" % (i + 1), g) for i, g in enumerate(sketch.Geometry)] +             [("ExternalEdge%d" % (k - 1), g) for k, g in enumerate(getattr(sketch, "ExternalGeo", []) or []) if k >= 2]
        for name, geometry in candidates:
            try:
                edges.append((name, _curve_distance(geometry, local)))
            except Exception:  # noqa: BLE001 - a geometry with no shape: not a candidate
                pass
    elif kind == "vertex":
        index = 0
        while True:
            try:
                geo_id, pos = sketch.getGeoVertexIndex(index)
            except Exception:  # noqa: BLE001 - past the last vertex
                break
            if geo_id == -2000:  # GeoEnum::GeoUndef: past the last vertex
                break
            vertices.append(("Vertex%d" % (index + 1), (sketch.getPoint(geo_id, pos) - local).Length))
            index += 1
        # BUG-4373: last, so a vertex on the origin is the vertex (the Sketcher's click takes Vertex1 there)
        vertices.append(("RootPoint", local.Length))  # the layer's point set draws the origin too
    element = sketch_element(names, constraint, (local.x, local.y), edges, vertices)
    if element is None:
        return None
    return {"document": document.Name, "object": sketch.Name, "label": sketch.Label,
            "sub_element": element["sub_element"], "sub_name": None, "sketch_edit": element,
            "point": [round(float(v), 6) for v in (world.x, world.y, world.z)]}


def _probe(document: Any, args: dict[str, Any]) -> dict[str, Any]:
    QtCore = _qt()[0]
    preselection, selection = _selection()
    result: dict[str, Any] = {"preselection": preselection, "selection": selection}
    if "point" in args:
        view, viewport = _view_widgets(document, front=False)  # BUG-4128: a read leaves the shown tab
        x, y = _view_pixel(view, viewport, args["point"])
        ratio, height = viewport.devicePixelRatioF(), view.getSize()[1]
        # BUG-3905: every hit at the viewer's own pick radius, and the one a click selects (`click_hit`)
        info = click_hit(view.getObjectsInfo((int(round(x * ratio)), int(round(height - y * ratio - 1)))))
        hit = None
        if info:
            import FoamApp

            owner = FoamApp.getDocument(info["Document"]) if info.get("Document") else None
            obj = owner.getObject(info["Object"]) if owner is not None and info.get("Object") else None
            hit ={"document": info.get("Document"), "object": info.get("Object"),
                   "label": getattr(obj, "Label", None), "sub_element": info.get("Component") or "",
                   "sub_name": info.get("SubName"),
                   "point": [round(float(info[k]), 6) for k in ("x", "y", "z")] if "x" in info else None}
        try:
            blocked_by = front_gizmo(view, (x, y))
        except Exception:  # noqa: BLE001 - no scene lights module: no gizmo
            blocked_by = None
        try:
            blocked_by = blocked_by or _front_dragger(view, viewport, (x, y))
        except Exception:  # noqa: BLE001 - no pivy or no scene: the document hit as before
            pass
        try:
            sketched = _sketch_hit(document, view, viewport, (x, y))
        except Exception:  # noqa: BLE001 - no pivy, no Part: the document hit as before
            sketched = None
        if sketched is not None:
            hit = sketched  # BUG-4338: in sketch edit a click takes the sketch's own element
        result["view"] = {"pixel": [round(x, 1), round(y, 1)],
                          "inside": 0 <= x < viewport.width() and 0 <= y < viewport.height(),
                          # BUG-4337: a dragger in front takes the click; the object hit is only behind it
                          "hit": None if blocked_by else hit, "blocked_by": blocked_by,
                          "behind": hit if blocked_by else None,
                          "handle": _handle_at(view, viewport, (x, y))}  # W7-X1: the tool handle a press takes
        sheet = front_page(document) if len(args["point"]) == 2 else None
        if sheet is not None:  # BUG-4425: a click at this point goes to the drawing page in front, not this view
            result["view"]["drawing_page"] = page_name(sheet)
    if "window_point" in args:
        widget = _window().childAt(QtCore.QPoint(int(args["window_point"][0]), int(args["window_point"][1])))
        result["window"] = None if widget is None else {**_describe(widget), "parents": _chain(widget)[1:12],
                                                         "geometry": _geometry(widget)}
    if "widget" in args:
        widget = _find_widget(args["widget"])
        result["widget"] = {**_describe(widget), "enabled": widget.isEnabled(), "geometry": _geometry(widget),
                            "parents": _chain(widget)[1:12]}
    return result


# -- tool handles (PLAN-024 W7-X1) -------------------------------------------------------------------------------


def _handle_owner() -> Any:
    """The open options panel's in-canvas handle (``manipulator.attach``), or None."""
    from .options_host import _find

    dock = _find()
    if dock is None or not dock.isVisible():
        return None
    return getattr(dock, "_foamcad_handle", None)


def _press_takes(view: Any, viewport: Any, pixel: Any, node: Any) -> bool:
    """Whether a press at view *pixel* picks *node* first, with the viewer's pick radius, as the viewer's own event
    handling picks a dragger. The test runs while the pick action lives: its picked path is freed with it."""
    from pivy import coin

    manager = view.getViewer().getSoRenderManager()
    try:
        radius = float(view.getViewer().getPickRadius())
    except Exception:  # noqa: BLE001 - a viewer without the accessor: the stock radius
        radius = 5.0
    ratio = viewport.devicePixelRatioF()
    action = coin.SoRayPickAction(manager.getViewportRegion())
    action.setPoint(coin.SbVec2s(int(round(pixel[0] * ratio)), int(round(view.getSize()[1] - pixel[1] * ratio - 1))))
    action.setRadius(radius)
    action.apply(manager.getSceneGraph())
    picked = action.getPickedPoint()
    return bool(picked is not None and picked.getPath().containsNode(node))


def _rows(view: Any, viewport: Any, takes: Any = None) -> list[dict[str, Any]]:
    from .manipulator import describe_handles

    return describe_handles(_handle_owner(), lambda point: _view_pixel(view, viewport, list(point)), takes)


def _handle_at(view: Any, viewport: Any, pixel: tuple[float, float]) -> str | None:
    """The id of the handle a press at view *pixel* would take, or None."""
    try:
        rows = _rows(view, viewport, lambda node, _candidate: _press_takes(view, viewport, pixel, node))
    except Exception:  # noqa: BLE001 - no view or no handle: nothing to name
        return None
    return next((row["id"] for row in rows if row.get("grabbable")), None)


def _handles(document: Any) -> list[dict[str, Any]]:
    """Every live handle of the open tool: id, the option it drives, the view pixel to press (``pixel``: the first
    of the handle's grab points a pick test, as the viewer makes it, confirms takes this handle; ``grabbable`` the
    verdict) and a ``drag_path`` that grows the value, all in input_pointer's view pixels."""
    try:
        view, viewport = _view_widgets(document, front=False)  # BUG-4128
    except Exception:  # noqa: BLE001 - a document without a 3D view
        return []
    try:
        rows = _rows(view, viewport, lambda node, pixel: _press_takes(view, viewport, pixel, node))
    except Exception:  # noqa: BLE001 - a viewer without a pick action: rows without the verdict
        try:
            rows = _rows(view, viewport)
        except Exception:  # noqa: BLE001
            return []
    for row in rows:
        x, y = row["pixel"]
        row["inside"] = 0 <= x < viewport.width() and 0 <= y < viewport.height()
    return rows


def _pill(document: Any) -> dict[str, Any] | None:
    """BUG-3544: the open tool's floating value pill: shown or not, ``view_rect`` [x, y, width, height] in
    input_pointer's view pixels, ``global_rect`` on the desktop, and the handle ``anchor`` it sits beside and the
    edited body's ``model_rect`` it keeps clear of, both in view pixels. None when no tool has one. The pill is a Qt
    widget over the view: view_capture target="view" renders the scene only and never shows it; a window capture
    (target="window" or ui_state screenshot) paints it."""
    from .manipulator import MoveHandle

    owner = _handle_owner()
    if isinstance(owner, MoveHandle):
        owner = owner.__dict__.get("active")
    pill = getattr(owner, "pill", None)
    if pill is None or getattr(owner, "closed", True):
        return None
    row = pill.placement()
    if row is None:
        return None
    try:
        _view, viewport = _view_widgets(document, front=False)  # BUG-4128
        g = row["global_rect"]
        at = viewport.mapFromGlobal(_qt()[0].QPoint(g[0], g[1]))
    except Exception:  # noqa: BLE001 - no 3D view: the desktop rectangle only
        row["view_rect"] = None
        return row
    dx, dy = at.x() - row["rect"][0], at.y() - row["rect"][1]  # the pill's parent to the view's pixels
    row["view_rect"] = [at.x(), at.y(), g[2], g[3]]
    row["inside_view"] = (row["visible"] and at.x() >= 0 and at.y() >= 0 and at.x() + g[2] <= viewport.width()
                          and at.y() + g[3] <= viewport.height())
    if row["anchor"] is not None:
        row["anchor"] = [row["anchor"][0] + dx, row["anchor"][1] + dy]
    if row["model_rect"] is not None:
        left, top, right, bottom = row["model_rect"]
        row["model_rect"] = [left + dx, top + dy, right + dx, bottom + dy]
    del row["rect"]
    return row


# -- ui_state ------------------------------------------------------------------------------------------------


def _label(widget: Any) -> str:
    QtWidgets = _qt()[3]
    parent = widget.parentWidget()
    layout = parent.layout() if parent is not None else None
    if isinstance(layout, QtWidgets.QFormLayout):
        label = layout.labelForField(widget)
        if label is not None and hasattr(label, "text"):
            return label.text()
    if parent is not None:
        for label in parent.findChildren(QtWidgets.QLabel):
            if label.buddy() is widget:
                return label.text()
    if isinstance(widget, QtWidgets.QAbstractButton) and widget.text():
        return widget.text()  # a text-less button falls through to its accessibleName or tooltip (BUG-3194)
    return widget.accessibleName() or (widget.toolTip() or "").split("\n")[0][:120]


def _field(widget: Any) -> tuple[str, Any] | None:
    """(kind, value) of an input widget, None for anything else."""
    QtWidgets = _qt()[3]
    if isinstance(widget, QtWidgets.QCheckBox):
        return "checkbox", widget.isChecked()
    if isinstance(widget, QtWidgets.QRadioButton):
        return "radio", widget.isChecked()
    if isinstance(widget, QtWidgets.QAbstractButton):
        return "button", widget.isChecked() if widget.isCheckable() else None
    if isinstance(widget, QtWidgets.QComboBox):
        return "combo", widget.currentText()
    if isinstance(widget, QtWidgets.QAbstractSpinBox):
        return "spin", widget.text()
    if isinstance(widget, QtWidgets.QLineEdit):
        parent = widget.parentWidget()
        if isinstance(parent, (QtWidgets.QAbstractSpinBox, QtWidgets.QComboBox)):
            return None
        return "text", widget.text()
    if isinstance(widget, (QtWidgets.QPlainTextEdit, QtWidgets.QTextEdit)):
        return "text_area", clip_text(widget.toPlainText())  # BUG-4404
    if isinstance(widget, QtWidgets.QAbstractSlider) and not isinstance(widget, QtWidgets.QScrollBar):
        return "slider", widget.value()
    if isinstance(widget, QtWidgets.QAbstractItemView):
        model = widget.model()
        if model is None:
            return "list", []
        rows = [" | ".join(str(model.index(r, c).data() or "") for c in range(min(_columns(model), 6)))
                for r in range(min(model.rowCount(), 50))]
        return "list", rows
    return None


def _fields(panel: Any, shown_only: bool = False) -> list[dict[str, Any]]:
    """The input widgets of *panel*, at most 300; *shown_only*: only visible ones, so the hidden pages of a dialog
    (Preferences builds every page) do not use up the 300 before the page shown (BUG-4429)."""
    from shiboken6 import getCppPointer  # noqa: PLC0415

    QtWidgets = _qt()[3]
    names = {}
    for key, value in (getattr(panel, "_foamcad_fields", None) or {}).items():
        widget = value[0] if isinstance(value, (tuple, list)) and value else value
        if isinstance(widget, QtWidgets.QWidget) and _alive(widget):
            names[getCppPointer(widget)[0]] = key
    rows = []
    focus = _app().focusWidget()
    focus = focus if _alive(focus) else None
    for widget in panel.findChildren(QtWidgets.QWidget):
        if shown_only and not widget.isVisible():
            continue
        found = _field(widget)
        if found is None:
            continue
        kind, value = found
        corner = widget.mapTo(panel, _qt()[0].QPoint(0, 0))
        # BUG-3376: a part of a composite field (the direction box and its Flip / Pick buttons, a point's X / Y / Z)
        # is reported under the field it belongs to, with the field's row label when it has none of its own.
        field, owner = _owner_field(widget, panel, names)
        label = _label(widget)
        if owner is not None and not label:
            label = _label(owner)
        full = [corner.x(), corner.y(), widget.width(), widget.height()]
        shown = clip_rect(full, _clips(widget, panel)) if widget.isVisible() else None
        row = {"objectName": widget.objectName(), "label": label, "kind": kind, "value": value,
               "enabled": widget.isEnabled(), "visible": widget.isVisible(),
               # BUG-3072: whether keys go here now (a click meant for a field can land on the box beside it)
               "focused": focus is not None and (focus is widget or widget.isAncestorOf(focus)),
               # BUG-4349: rect is the part the scroll viewports show, so a click at its centre lands on the field
               # (R13-B: the Hole form's Diameter, half below the Options dock's fold, had its centre on the sticky
               # Reset button); full_rect is the whole field. A field scrolled right out keeps its full rect and
               # `in_view` false (BUG-4317). All in panel pixels.
               "rect": shown or full, "full_rect": full,
               "in_view": _in_view(widget, panel)}
        if kind == "combo":
            row["items"] = [widget.itemText(i) for i in range(min(widget.count(), 50))]
        if kind == "button":
            row["text"] = widget.text()
        if field:
            row["field"] = field
        rows.append(row)
        if len(rows) >= 300:
            break
    return rows


def clip_rect(rect: list, clips: list) -> list | None:
    """BUG-4349: *rect* [x, y, width, height] cut to every rectangle of *clips* (same pixels), or None when nothing
    of it is left (pure)."""
    left, top, right, bottom = rect[0], rect[1], rect[0] + rect[2], rect[1] + rect[3]
    for x, y, width, height in clips:
        left, top, right, bottom = max(left, x), max(top, y), min(right, x + width), min(bottom, y + height)
    if right <= left or bottom <= top:
        return None
    return [left, top, right - left, bottom - top]


def _clips(widget: Any, panel: Any) -> list:
    """BUG-4349: the panel and the viewport of every scroll area between *widget* and *panel*, in panel pixels."""
    QtCore, QtWidgets = _qt()[0], _qt()[3]
    clips = [[0, 0, panel.width(), panel.height()]]
    parent = widget.parentWidget()
    while parent is not None and parent is not panel:
        if isinstance(parent, QtWidgets.QAbstractScrollArea) and not isinstance(widget, QtWidgets.QAbstractScrollArea):
            port = parent.viewport()
            corner = port.mapTo(panel, QtCore.QPoint(0, 0))
            clips.append([corner.x(), corner.y(), port.width(), port.height()])
        parent = parent.parentWidget()
    return clips


def _in_view(widget: Any, panel: Any) -> bool:
    """BUG-4317: whether the middle of *widget* shows in *panel*, so a click at its rect lands on it. A field
    scrolled out of its scroll area is still ``visible`` with a rect in panel pixels; a click there (R12-C1b: the
    Pull form's Up to Pick, below the fold of a short Options dock) lands on what is drawn there, the button row's
    Cancel, and the tool closed."""
    if not widget.isVisible():
        return False
    hit = panel.childAt(widget.mapTo(panel, widget.rect().center()))
    return hit is not None and (hit is widget or widget.isAncestorOf(hit))


def _owner_field(widget: Any, panel: Any, names: dict) -> tuple[str | None, Any]:
    """(field name, owning widget) of *widget*: its own registered field, else the nearest registered ancestor
    below *panel* (a composite field's part); (None, None) when it belongs to no field."""
    from shiboken6 import getCppPointer  # noqa: PLC0415

    own = names.get(getCppPointer(widget)[0])
    if own:
        return own, None
    parent = widget.parentWidget()
    while parent is not None and parent is not panel:
        if isinstance(parent, _qt()[3].QComboBox):
            return None, None  # a combo's own popup list is not a part of the field
        key = names.get(getCppPointer(parent)[0])
        if key:
            return key, parent
        parent = parent.parentWidget()
    return None, None


def _default_panel() -> Any:
    """The open FoamCAD tool options panel, else FoamCAD's task panel while a task dialog is open, else an open
    tool dock (``panel.TOOL_DOCKS``: Defeature Rule..., BUG-3154)."""
    import FoamGui

    from .options_host import _find
    from .panel import open_tool_dock

    dock = _find()
    if dock is not None and dock.isVisible():
        return dock
    if FoamGui.Control.activeDialog():
        QtWidgets = _qt()[3]
        return next((w for w in _window().findChildren(QtWidgets.QWidget)
                     if w.inherits("Gui::TaskView::TaskView") and w.isVisible()), None)
    return open_tool_dock()


def _menu(menu: Any) -> dict[str, Any]:
    entries = [{"text": a.text().replace("&", ""), "enabled": a.isEnabled(),
                "checked": a.isChecked() if a.isCheckable() else None, "submenu": a.menu() is not None,
                "shortcut": a.shortcut().toString() or None}
               for a in menu.actions() if a.isVisible() and not a.isSeparator()]
    return {"title": menu.title() or None, "objectName": menu.objectName(), "entries": entries,
            "blocked": blocked((), [e["text"] for e in entries], _translated()) or None}


def _dialog(dialog: Any) -> dict[str, Any]:
    QtWidgets = _qt()[3]
    if isinstance(dialog, QtWidgets.QMessageBox):
        text = "\n".join(t for t in (dialog.text(), dialog.informativeText()) if t)
    else:
        text = "\n".join(label.text() for label in dialog.findChildren(QtWidgets.QLabel)
                         if label.isVisible() and label.text())
    buttons = [{"text": b.text().replace("&", ""), "objectName": b.objectName(), "enabled": b.isEnabled()}
               for b in dialog.findChildren(QtWidgets.QAbstractButton)
               if b.isVisible() and isinstance(b, QtWidgets.QPushButton)]
    if isinstance(dialog, QtWidgets.QFileDialog):  # M7 D-B024-6: one name for every in-app file dialog
        dialog.setObjectName(file_dialog_name(dialog.objectName(), True))
    out = {"title": dialog.windowTitle(), "class": dialog.metaObject().className(),
           "objectName": dialog.objectName(), "modal": dialog.isModal(), "native": _native(dialog),
           "text": clip_text(text), "buttons": buttons,  # BUG-4404
           "blocked": blocked(_chain(dialog), (), _translated()) or None}
    if not isinstance(dialog, QtWidgets.QMessageBox):
        # BUG-3369: a dialog's lists, combos and boxes (the Annotation Style editor's style list and its
        # "Add new..." entry, a file dialog's folder) are named like a panel's, so the input tools can reach them
        out["fields"] = _fields(dialog, shown_only=True)[:120]
        out["frame"] = DIALOG_FRAME  # BUG-4429
    return out


#: BUG-4429: the frame of a dialog's field rects, and the ways to click one.
DIALOG_FRAME = ("fields' rect and full_rect are in this dialog's own pixels (origin the top-left of its client "
                "area): input_pointer widget=<the dialog's objectName> point=[x, y]; or click a field by its "
                "objectName (widget=) or its text or label (item=), which aims at the part that takes the click")


def preference_pages(dialog: Any) -> dict[str, Any] | None:
    """BUG-4429: the pages of a dialog with a page tree (stock Preferences: ``groupsTreeView``), each group with its
    pages, and the page shown (``current`` [group, page]); None for other dialogs. input_pointer item=<a group or
    page> clicks its row (a group shows its first page)."""
    QtWidgets = _qt()[3]
    tree = dialog.findChild(QtWidgets.QTreeView, "groupsTreeView")
    model = tree.model() if _alive(tree) else None
    if model is None:
        return None
    groups = []
    for row in range(model.rowCount()):
        group = model.index(row, 0)
        groups.append({"group": str(group.data() or ""),
                       "pages": [str(model.index(r, 0, group).data() or "") for r in range(model.rowCount(group))]})
    chosen = tree.selectionModel().selectedIndexes() if tree.selectionModel() is not None else []
    current = None
    if chosen:
        page = chosen[0]
        parent = page.parent()
        current = [str(parent.data() or ""), str(page.data() or "")] if parent.isValid() else [str(page.data() or ""), None]
    return {"groups": groups, "current": current}


def modal_state(window: Any) -> dict[str, Any] | None:
    """BUG-4429: the open modal dialog, as input_pointer and input_keys reach it, or None.

    Its title, class and objectName, ``window_rect`` (where it is in the main window's pixels, the frame of a window
    screenshot and of input_probe's ``window_point``) and ``global_rect``, its buttons and every field shown (rect in
    the dialog's own pixels, ``in_view`` false for one scrolled out: an item= or widget= click scrolls it in first),
    and for the Preferences dialog its ``pages``. A native (operating-system) dialog says ``native`` and has no
    fields: the tools cannot reach it."""
    QtCore, _QtGui, _QtTest, QtWidgets = _qt()
    modal = _modal()
    if modal is None:
        return None
    if isinstance(modal, QtWidgets.QDialog):
        out = _dialog(modal)
    else:
        out = {"title": _title(modal), "class": modal.metaObject().className(), "objectName": modal.objectName(),
               "native": False, "blocked": blocked(_chain(modal), (), _translated()) or None}
    if out.get("native"):
        out.pop("fields", None)
        out.pop("frame", None)
        return out
    out["fields"] = _fields(modal, shown_only=True)  # a Preferences page has over 120
    out["frame"] = DIALOG_FRAME
    corner = modal.mapToGlobal(QtCore.QPoint(0, 0))
    out["global_rect"] = [corner.x(), corner.y(), modal.width(), modal.height()]
    inside = window.mapFromGlobal(corner) if _alive(window) else corner
    out["window_rect"] = [inside.x(), inside.y(), modal.width(), modal.height()]
    pages = preference_pages(modal)
    if pages is not None:
        out["pages"] = pages
    return out


def open_form(dock) -> tuple:
    """BUG-3735: the shown options form's tool id and its title, or (None, None). A family of tools shares one id
    (Replace Face, Offset Face and Shell Faces open under "Pull" for its handles), so the id alone said Pull while
    Replace Face was open; the title names the tool."""
    if dock is None or not dock.isVisible():
        return None, None
    return getattr(dock, "_foamcad_tool_id", None), dock.windowTitle() or None


def sketch_tool(editing: Any) -> dict[str, Any] | None:
    """BUG-4413: the sketcher tool armed in the sketch *editing* (Dimension, a constraint tool, Line...) as ui_state's
    ``armed``: ``tool_id`` is the handler's name (``SketcherGui.activeTool()``: DSH_Dimension, DSH_Line,
    DSH_Sketcher_ConstrainDistance), ``command`` its command where the name gives it. None with no tool armed, outside
    a sketch edit, or on a build without ``activeTool``."""
    if editing is None:
        return None
    try:
        import SketcherGui
        name = str(SketcherGui.activeTool() or "")
    except Exception:  # noqa: BLE001 - no sketcher GUI, or a build before BUG-4413
        return None
    if not name:
        return None
    command = "Sketcher_Dimension" if name == "DSH_Dimension" else (
        name[len("DSH_"):] if name.startswith("DSH_Sketcher_") else None)
    return {"tool_id": name, "command": command, "operation": None}

def _tool_state(document: Any) -> dict[str, Any]:
    import FoamApp
    import FoamGui

    from . import toolmode
    from .assembly_tree import _in_edit
    from .options_host import _find
    from .panel import open_tool_dock

    mode = toolmode.armed()
    gui_document = FoamGui.getDocument(document.Name)
    editing = gui_document.getInEdit() if gui_document is not None else None
    edited = getattr(editing, "Object", None)
    if editing is not None and edited is None:  # BUG-5103: an assembly's view provider has no .Object
        edited = next(filter(_in_edit, document.findObjects("Assembly::AssemblyObject")), None)
    dock = _find()
    draft = getattr(FoamApp, "activeDraftCommand", None)
    return {"armed": {"tool_id": mode.tool_id, "command": mode.command, "operation": mode.operation}
            if mode is not None else sketch_tool(editing),  # BUG-4413
            "options_tool": open_form(dock)[0],
            "options_title": open_form(dock)[1],  # BUG-3735
            "editing": getattr(edited, "Name", None),
            "tool_dock": getattr(open_tool_dock(), "objectName", lambda: None)(),  # BUG-3154
            "task_dialog": bool(FoamGui.Control.activeDialog()),
            "draft_command": (getattr(draft, "featureName", None) or type(draft).__name__) if draft else None}


def _view_state(document: Any) -> dict[str, Any] | None:
    try:
        view, viewport = _view_widgets(document, front=False)  # BUG-4128: ui_state never switches the tab
    except Exception:  # noqa: BLE001 - a document without a 3D view
        return None
    camera = view.getCameraNode()
    from .view_tools import focus_state, section_state

    return {"section": section_state(document, view), "focus": focus_state(document),  # BUG-2781, BUG-2783
            "width": viewport.width(), "height": viewport.height(),
            "device_pixel_ratio": viewport.devicePixelRatioF(), "camera_type": view.getCameraType(),
            "orientation": [round(q, 6) for q in view.getCameraOrientation().Q],
            "position": [round(c, 4) for c in camera.position.getValue().getValue()],
            "height_or_focal": round(camera.height.getValue() if hasattr(camera, "height")
                                     else camera.focalDistance.getValue(), 4)}


def _overlays(window: Any) -> list[Any]:
    """The other windows a window screenshot paints over *window*: open menus, dialogs and floating docks, as
    the user sees them; not tooltips, and not the startup splash, which stays up over the view while FoamCAD
    runs a script (BUG-2925). BUG-4405: nor a widget embedded in a QGraphicsScene (Spreadsheet's grid in its
    zoomable view): Qt makes it a visible top-level window kept off the screen, and it was painted over the view."""
    QtCore, _QtGui, _QtTest, QtWidgets = _qt()
    return [top for top in _app().topLevelWidgets()
            if top is not window and _alive(top) and top.isVisible() and not top.isMinimized()
            and not top.inherits("QTipLabel")
            and not top.testAttribute(QtCore.Qt.WidgetAttribute.WA_DontShowOnScreen)
            and top.graphicsProxyWidget() is None
            and not isinstance(top, QtWidgets.QSplashScreen)
            and top.windowType() != QtCore.Qt.WindowType.SplashScreen]


def paint_overlays(image: Any, window: Any) -> None:
    """Paint the windows `_overlays` names over a grab of *window*, where they sit on screen. BUG-4442: shared by
    ui_state's screenshot and view_capture target=window, which left open menus, popups and dialogs out."""
    QtCore, QtGui = _qt()[:2]
    from .agent_session import grab_widget

    for top in _overlays(window):
        picture = grab_widget(top)  # BUG-5073: a 3D view in a window of its own too
        painter = QtGui.QPainter(image)
        painter.drawPixmap(window.mapFromGlobal(top.mapToGlobal(QtCore.QPoint(0, 0))), picture)
        painter.end()


def popups_left_out(window: Any) -> list[str]:
    """BUG-4442: the visible popups a scene-only capture (view_capture target=view) does not show: the `_overlays`
    windows, and the Python console's call-tip list, a child widget of the console rather than a window."""
    QtWidgets = _qt()[3]
    names = [(top.metaObject().className() + " " + (top.objectName() or top.windowTitle())).strip()
             for top in _overlays(window)]
    return names + ["Gui::CallTipsList" for tips in window.findChildren(QtWidgets.QListWidget)
                    if tips.metaObject().className() == "Gui::CallTipsList" and tips.isVisible()]


def _tabs(window: Any) -> list[tuple[Any, dict[str, Any]]]:
    """BUG-4336: the main window's MDI tabs (3D views, drawing pages), each with ``title`` as the tab shows it,
    the window's ``objectName`` (a drawing page's is the page object's Name), ``class`` and ``front``."""
    QtWidgets = _qt()[3]
    area = window.findChild(QtWidgets.QMdiArea)  # BUG-4311: never QMdiSubWindow.mdiArea()
    if area is None:
        return []
    current = current_tab(area)
    tabs = []
    for sub in area.subWindowList():
        widget = sub.widget()
        if not _alive(widget):
            continue
        info = {"title": sub.windowTitle().replace("[*]", "").strip(), "objectName": widget.objectName(),
                "class": widget.metaObject().className(), "front": sub is current}
        sheet = widget.findChild(QtWidgets.QGraphicsView) if widget.inherits("TechDrawGui::MDIViewPage") else None
        if _alive(sheet):  # BUG-4425: the frame of a view `point` while this page is in front
            info["view_size"] = [sheet.viewport().width(), sheet.viewport().height()]
        tabs.append((sub, info))
    return tabs


def _bring_tab(window: Any, name: str) -> dict[str, Any]:
    """BUG-4336: bring the MDI tab named *name* (its title or objectName, as ``ui_state`` lists them in
    ``windows``) to the front, as clicking its tab does. A drawing page could not be raised through the tools, so
    its sheet could not be picked."""
    QtWidgets = _qt()[3]
    tabs = _tabs(window)
    hits = [t for t in tabs if name in (t[1]["title"], t[1]["objectName"])] or \
        [t for t in tabs if name.casefold() in (t[1]["title"].casefold(), t[1]["objectName"].casefold())]
    titles = [t[1]["title"] for t in tabs]
    if not hits:
        raise _error("MISSING_REFERENCE", f"No window tab named {name!r}; the tabs are {titles}")
    if len(hits) > 1:
        raise _error("INVALID_INPUT", f"{len(hits)} window tabs match {name!r} "
                                      f"({[t[1]['title'] for t in hits]}); pass the full title")
    sub = hits[0][0]
    area = window.findChild(QtWidgets.QMdiArea)
    area.setActiveSubWindow(sub)  # synchronous: the tab is current on return
    if area.currentSubWindow() is not sub:
        raise _error("UNSUPPORTED_OPERATION", f"The tab {hits[0][1]['title']!r} did not come to the front",
                     retryable=True)
    return {**hits[0][1], "front": True}


def _screenshot(document: Any, path: str, name: str | None) -> dict[str, Any]:
    from .agent_session import grab_widget, require_folder

    require_folder(path)
    window = _window()
    widget = _find_widget(name) if name else window
    image = grab_widget(widget)  # BUG-3642/4128: the tabs as they are, none is brought to the front
    if widget is window:
        paint_overlays(image, window)
    if not image.save(path, "PNG"):
        raise _error("INTERNAL_FAILURE", f"Could not write {path}")
    return {"path": path, "widget": name or None, "width": image.width(), "height": image.height()}


def message_label(name: str) -> bool:
    """BUG-3344/3354/3355/3368 (W7-X3): whether a panel label named *name* carries a refusal or a result: a field's
    note (``FoamCADFieldError_<field>``) or the panel's status line (``...Status``). ui_state listed input widgets
    only, so a refused value looked silent to an MCP client."""
    return name.startswith("FoamCADFieldError") or name.endswith("Status")


def _messages(panel: Any) -> list[dict[str, Any]]:
    QtWidgets = _qt()[3]
    return [{"objectName": label.objectName(), "text": clip_text(label.text())}  # BUG-4404: a refusal whole
            for label in panel.findChildren(QtWidgets.QLabel)
            if message_label(label.objectName()) and label.isVisible() and label.text()][:50]


def documents_state(app: Any, gui: Any) -> list[dict[str, Any]]:
    """BUG-4408: every open document with its modified mark (the tab's '*'), so a replay checks it without a
    screenshot. ``modified`` is None for a document with no GUI side. BUG-4397: ``undo`` (its undo step count), so a
    replay sees that a read in one document left the others' undo lists alone."""
    rows = []
    for name, document in app.listDocuments().items():
        gui_document = gui.getDocument(name)
        rows.append({"name": name, "label": getattr(document, "Label", name),
                     "modified": None if gui_document is None else bool(gui_document.Modified),
                     "undo": getattr(document, "UndoCount", None)})
    return rows


def _state(document: Any, args: dict[str, Any]) -> dict[str, Any]:
    import FoamApp
    import FoamGui

    QtWidgets = _qt()[3]
    app, window = _app(), _window()
    brought = _bring_tab(window, args["activate_window"]) if "activate_window" in args else None  # BUG-4336
    panel = _find_widget(args["panel"]) if "panel" in args else _default_panel()
    tops = [w for w in app.topLevelWidgets() if w is not window and _alive(w) and w.isVisible()]
    status = window.statusBar()
    active = FoamApp.ActiveDocument
    documents = documents_state(FoamApp, FoamGui)
    result = {
        "workbench": FoamGui.activeWorkbench().name(),
        "active_tool": _tool_state(document),
        "panel": None if panel is None else {"objectName": panel.objectName(), "title": panel.windowTitle(),
                                             "class": panel.metaObject().className(),
                                             "tool_id": getattr(panel, "_foamcad_tool_id", None),
                                             "fields": _fields(panel), "messages": _messages(panel)},
        "docks": [{"objectName": d.objectName(), "title": d.windowTitle(), "floating": d.isFloating()}
                  for d in window.findChildren(QtWidgets.QDockWidget) if d.isVisible()],
        "menus": [_menu(w) for w in tops if isinstance(w, QtWidgets.QMenu)],
        "dialogs": [_dialog(w) for w in tops if isinstance(w, QtWidgets.QDialog)],
        "modal": modal_state(window),  # BUG-4429
        "status_bar": {"message": status.currentMessage(),
                       "labels": [label.text() for label in status.findChildren(QtWidgets.QLabel)
                                  if label.isVisible() and label.text()]},
        "focus": _describe(_focus_target()),
        "active_window": _describe(app.activeWindow()),
        "document": {"session": document.Name, "active": active.Name if active is not None else None,
                     "undo": document.UndoCount, "redo": document.RedoCount,
                     "undo_names": list(document.UndoNames)[:5], "redo_names": list(document.RedoNames)[:5],
                     "modified": next((row["modified"] for row in documents if row["name"] == document.Name), None)},
        "documents": documents,
        "view": _view_state(document),
        "handles": _handles(document),
        "pill": _pill(document),
        "windows": [info for _sub, info in _tabs(window)],
    }
    if brought is not None:
        result["activated_window"] = brought
    if "screenshot" in args:
        result["screenshot"] = _screenshot(document, args["screenshot"], args.get("screenshot_widget"))
    return result


def apply(document: Any, tool: str, args: dict[str, Any]) -> Any:  # pragma: no cover - GUI host
    """Run one input tool for *document*'s session: a `Sequence` for pointer and keys, else the result."""
    if tool == "input_pointer":
        return _pointer(document, args)
    if tool == "input_keys":
        return _keys(document, args)
    if tool == "input_probe":
        return _probe(document, args)
    if tool == "ui_state":
        return _state(document, args)
    raise _error("INVALID_INPUT", f"unknown input tool {tool!r}")


__all__ = ["Sequence", "apply"]
