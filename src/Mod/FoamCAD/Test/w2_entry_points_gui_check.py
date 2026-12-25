# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W2 N9-13 / N9-09: one command, every entry point, in the live GUI with real input.

PLAN-015 section 8.1 and 12.2. Routes under test, all driven with QTest (clicks, key presses), never by
calling a command's callback:

  ribbon button click | Find Command (Ctrl+Shift+P, type, Enter) | the single-key shortcut in the 3D view |
  the model tree's right-click menu | keyboard only (Tab / Space / arrows)

Sections
  A  an unavailable command gives its reason where the user looks (no document; no selection), the same
     words on the greyed ribbon button, in the search result and in the status bar
  B  the same command has the same effect from every route: Hide (body selected) and the armed Pull
  C  state stays correct across a new document, a second document, a workbench switch and a close:
     the visible tabs do not change, and every ribbon button agrees with the command behind it
  D  the tree and the viewport agree: a click in the tree selects in the 3D view, a pick in the 3D view
     selects the tree row, and hiding is the same fact in both
  F  view commands (Isometric, Front, Top): the ribbon's drop-down, Find Command and the number keys leave
     the camera in the same orientation
  G  the layout presets (All / Compact / Simple, chosen from the ribbon's own menu) keep the same tabs
     through a new document, a workbench round trip and a close
  E  keyboard only: Tab leaves the ribbon (no trap), Shift+Tab returns, Space starts a tool, Esc ends it,
     the tab bar answers the arrow keys

The record is the harness check() counters (--json); evidence also in N9-13/entry_points_evidence.json.
Input route per section is stated in the labels: "(real input)" everywhere except where a label says API.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import html
import os
import tempfile
import json
import sys
from pathlib import Path

import FoamApp as App
from foamcad.scene.model import is_scene_object  # noqa: E402
from job_wait import wait_idle  # noqa: E402
import FoamGui as Gui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

EVIDENCE = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w2_entry_points_gui_check"))
for _candidate in (Path(__file__).resolve().parent.parent if "__file__" in globals() else None,
                   Path(App.getHomePath()) / "Mod" / "FoamCAD"):
    if _candidate is not None and (_candidate / "foamcad").exists():
        sys.path.insert(0, str(_candidate))
        break

failed = []
facts = {"input_route": "real QTest input for every route; selection set through the API only where a label says so"}


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)


def settle(ms=300):
    QtTest.QTest.qWait(ms)
    Gui.updateGui()


def window():
    return Gui.getMainWindow()


def ribbon_tabs():
    return window().findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")


def buttons_of(page):
    return [b for b in page.findChildren(QtWidgets.QToolButton) if getattr(b, "_foamcad_action_name", "")]


def ribbon_button(action, show=True):
    """The ribbon button that runs *action*; brings its tab forward first."""
    tabs = ribbon_tabs()
    for index in range(tabs.count()):
        if not tabs.tabBar().isTabVisible(index):
            continue
        for button in buttons_of(tabs.widget(index)):
            if button._foamcad_action_name == action and not button.objectName().endswith("Menu"):
                if show and tabs.currentIndex() != index:
                    tabs.setCurrentIndex(index)
                    settle(250)
                return button
    return None


def click(widget, button=QtCore.Qt.LeftButton, pos=None):
    QtTest.QTest.mouseClick(widget, button, QtCore.Qt.NoModifier, pos if pos is not None else widget.rect().center())
    settle(200)


def qt_active():
    """Whether Qt itself has the main window as its active window: the test its shortcut map makes.

    W7-X38 (BUG-3501): ``QWidget.isActiveWindow()`` also answers True when Windows already has the window in the
    foreground but Qt has not yet taken the activation (``QApplication.activeWindow()`` None). Ctrl+Shift+P pressed
    then reaches no shortcut (measured: ``handle_active False``, ``active_window None`` on presses recorded as
    active), and ``activateWindow()`` on a window Windows already holds in front changes nothing, so the state can
    last."""
    return QtWidgets.QApplication.activeWindow() is window()


def activate_window(timeout_ms=30000):
    """W7-X27 (BUG-3501): bring the main window to the front before keyboard input and say whether it is active.

    Another session's window in front leaves FoamCAD inactive: QApplication.focusWidget() is then None and a
    shortcut press has no window to go to. W7-X38: waits for Qt's own active window (``qt_active``); Windows refuses
    the request while another process holds the foreground, so it is repeated each second (bounded: a hang guard);
    when Windows has the window in front and Qt has not followed, Qt is told (``QApplication.setActiveWindow``).
    Returns whether the window became active."""
    win = window()
    popup = QtWidgets.QApplication.activePopupWidget()
    if popup is not None:
        popup.close()
    clock = QtCore.QElapsedTimer()
    clock.start()
    asked = -1000
    synced = 0
    was_active = qt_active()
    while not qt_active() and clock.elapsed() < timeout_ms:
        if clock.elapsed() - asked >= 1000:
            if win.isActiveWindow():  # in front for Windows, not for Qt: the activation Qt did not take
                QtWidgets.QApplication.setActiveWindow(win)
                synced += 1
            else:
                win.raise_()
                win.activateWindow()
            asked = clock.elapsed()
        settle(50)
    if synced:
        facts["qt_activation_synced"] = facts.get("qt_activation_synced", 0) + synced
    if qt_active() and not was_active:
        # the re-activation finishes after the window turns active (the 3D view takes the focus as the active
        # sub-window); a menu opened or a key pressed before that is closed or lost by it
        settle(500)
    facts.setdefault("activations", []).append(qt_active())
    return qt_active()


def focus_widget():
    """The keyboard focus: the application's, else the main window's own focus child (Qt keeps it while another
    application is in front, and it is where keys go when the window is active again)."""
    return QtWidgets.QApplication.focusWidget() or window().focusWidget()


def find_dialog():
    """The open Find command window. BUG-2898 made it non-modal (``activeModalWidget()`` is None while it is
    open); it is found by its objectName."""
    for widget in _qt_live.top_level_widgets():
        if widget.objectName() == "FoamCADFindCommand" and widget.isVisible():
            return widget
    return None


class _KeySpy(QtCore.QObject):
    """X38 diagnostic: the key/shortcut events one press produced, with receiver and accepted flag."""
    KINDS = {QtCore.QEvent.ShortcutOverride: "override", QtCore.QEvent.Shortcut: "shortcut",
             QtCore.QEvent.KeyPress: "press", QtCore.QEvent.KeyRelease: "release"}

    def __init__(self):
        super().__init__()
        self.seen = []

    def eventFilter(self, obj, event):
        kind = self.KINDS.get(event.type())
        if kind is not None:
            self.seen.append((kind, obj.metaObject().className() + "/" + obj.objectName(), event.isAccepted()))
        return False


def _press_state(target):
    app = QtWidgets.QApplication
    handle = window().windowHandle()
    fw = QtGui.QGuiApplication.focusWindow()
    fo = handle.focusObject() if handle is not None else None
    name = lambda w: (w.metaObject().className() + "/" + w.objectName()) if w is not None else None  # noqa: E731
    return {"target": name(target), "active_window": name(app.activeWindow()), "focus_window": name(fw),
            "handle_active": handle.isActive() if handle is not None else None, "window_focus_object": name(fo),
            "modal": name(app.activeModalWidget()), "popup": name(app.activePopupWidget())}


def search(query, take=3):
    """Ctrl+Shift+P, type *query* into the search field, wait for the result rows, Enter, wait for it to close.

    W7-X27 (BUG-3501): the window is non-modal since BUG-2898; the old driver waited for a modal dialog that never
    came, so every search returned no rows and chose nothing."""
    record = {"query": query}
    popup = QtWidgets.QApplication.activePopupWidget()
    if popup is not None:
        popup.close()
        settle(150)
    dismiss_recovery_prompt()
    record["window_active"] = activate_window()
    window().setFocus()
    settle(150)
    activations = [0]
    for sc in window().findChildren(QtGui.QShortcut):
        if sc.key().toString().lower() == "ctrl+shift+p":
            sc.activated.connect(lambda: activations.__setitem__(0, activations[0] + 1))
    record["ui_before"] = ui_state()
    target = focus_widget() or window()
    record["key_target"] = target.metaObject().className()
    dialog = None
    record["presses"] = []
    for attempt in range(5):
        # an application shortcut fires only in the active window: another session's window in front makes the press
        # go nowhere (W7-X27, BUG-3501), so each press is made with the window active and the attempts are recorded
        if attempt:
            activate_window()
            target = focus_widget() or window()
        record["presses"].append(qt_active())
        spy = _KeySpy()
        QtWidgets.QApplication.instance().installEventFilter(spy)
        state = _press_state(target)
        QtTest.QTest.keyClick(target, QtCore.Qt.Key_P, QtCore.Qt.ControlModifier | QtCore.Qt.ShiftModifier)
        QtWidgets.QApplication.instance().removeEventFilter(spy)
        state["events"] = spy.seen[:12]
        record.setdefault("press_detail", []).append(state)
        for _ in range(20):  # the window appears at once when the shortcut fires
            settle(100)
            dialog = find_dialog()
            if dialog is not None:
                break
        if dialog is not None:
            break
        # measured 3 of 6 synthetic presses not reaching the shortcut (ep-run8); press again and say so
        record["first_press_ignored"] = activations[0] == 0
    record["shortcut_activations"] = activations[0]
    if dialog is None:
        record["opened"] = False
        facts.setdefault("search_records", []).append(record)
        return record
    field = dialog.findChild(QtWidgets.QLineEdit, "FoamCADFindCommandQuery")
    tree = dialog.findChild(QtWidgets.QTreeWidget)
    clock = QtCore.QElapsedTimer()
    clock.start()
    QtTest.QTest.keyClicks(field, query)
    while clock.elapsed() < 4000 and (field.text() != query or tree.topLevelItemCount() == 0):
        settle(50)
    record["rows_after_ms"] = clock.elapsed()
    record["rows"] = [(tree.topLevelItem(i).text(0), tree.topLevelItem(i).text(2), tree.topLevelItem(i).toolTip(0))
                      for i in range(min(take, tree.topLevelItemCount()))]
    QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
    for _ in range(50):
        settle(100)
        if find_dialog() is None:
            break
    else:
        record["left_open"] = True
        dialog.reject()
    settle(300)
    record["opened"] = True
    facts.setdefault("search_records", []).append(record)
    return record


def last_notice():
    from Gui import statusbar
    return statusbar._LAST_NOTICE[0]


def clear_notice():
    from Gui import statusbar
    statusbar._LAST_NOTICE[0] = ""


def viewport_widget():
    mdi = window().findChild(QtWidgets.QMdiArea)
    sub = mdi.currentSubWindow() if mdi is not None else None
    view = sub.findChild(QtWidgets.QGraphicsView) if sub is not None else None
    return view.viewport() if view is not None else None


def options_dock():
    dock = window().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    return dock if dock is not None and dock.isVisible() else None


def armed_signature():
    from Gui import toolmode
    mode = toolmode.armed()
    dock = options_dock()
    return (getattr(mode, "operation", None) if mode is not None else None,
            sorted(dock._foamcad_fields) if dock is not None and hasattr(dock, "_foamcad_fields") else None)


def escape_tools():
    for _ in range(3):
        QtTest.QTest.keyClick(window(), QtCore.Qt.Key_Escape)
        settle(200)


def make_box(doc, name="Box"):
    """A box through the real Box tool (ribbon click, Enter in the Length field)."""
    undo0 = doc.UndoCount
    button = ribbon_button("FoamCAD_CreateBox")
    click(button)
    settle(400)
    dock = options_dock()
    length = dock._foamcad_fields["length"][0]
    length.setFocus()
    settle(100)
    QtTest.QTest.keyClick(length, QtCore.Qt.Key_Return)  # PLAN-027 D5: nothing was typed, so the first Enter asks
    settle(400)
    if doc.UndoCount == undo0:
        QtTest.QTest.keyClick(length, QtCore.Qt.Key_Return)
    wait_idle(60.0)
    settle(900)
    # W7-X27 (BUG-3501): the Box tool stays open for the next box after Enter, with its value pill on the canvas,
    # which by design takes the letter keys (toolmode.canvas_box_has_keys); H in the 3D view went to the pill and
    # the key route "failed". A user ends the tool with Esc before using the single keys; so does the check.
    facts["box_tool_open_after_enter"] = options_dock() is not None
    escape_tools()
    facts["box_tool_open_after_esc"] = options_dock() is not None
    solids = [o for o in doc.Objects if hasattr(o, "Shape") and not o.Shape.isNull() and o.Shape.Solids]
    return solids[-1] if solids else None


def tree_widget():
    """The model tree (Gui::TreeWidget, in the FoamCADStructure dock), shown first if it is hidden."""
    dock = window().findChild(QtWidgets.QDockWidget, "FoamCADStructure")
    if dock is not None and not dock.isVisible():
        dock.show()
        settle(600)

    def owner(widget):
        node = widget
        while node is not None and not isinstance(node, QtWidgets.QDockWidget):
            node = node.parent()
        return node.objectName() if node is not None else None

    views = window().findChildren(QtWidgets.QTreeView)
    facts["tree_scan"] = [(v.metaObject().className(), v.objectName(), owner(v), v.isVisible(), v.width(), v.height(),
                           isinstance(v, QtWidgets.QTreeWidget)) for v in views]
    candidates = [v for v in views if isinstance(v, QtWidgets.QTreeWidget) and v.isVisible() and v.width() > 80
                  and v.metaObject().className() == "Gui::TreeWidget"]
    if candidates:
        facts["tree_rows"] = [i.text(0) for i in candidates[0].findItems("*", QtCore.Qt.MatchWildcard | QtCore.Qt.MatchRecursive)][:40]
    return candidates[0] if candidates else None


def tree_item(tree, label):
    """First row whose text is *label*, found by Qt itself (fresh wrapper; the tree rebuilds under us)."""
    found = tree.findItems(label, QtCore.Qt.MatchExactly | QtCore.Qt.MatchRecursive)
    return found[0] if found else None


def tree_click(tree, label, button=QtCore.Qt.LeftButton):
    """Click a row with the mouse. Rows are looked up afresh after every step: expanding a parent makes the
    tree rebuild its children, which deletes the old row objects."""
    item = tree_item(tree, label)
    if item is None:
        return None
    parent = item.parent()
    while parent is not None:
        parent.setExpanded(True)
        parent = parent.parent()
    settle(300)
    item = tree_item(tree, label)
    if item is None:
        return None
    tree.scrollToItem(item)
    settle(150)
    item = tree_item(tree, label)
    if item is None:
        return None
    rect = tree.visualItemRect(item)
    QtTest.QTest.mouseClick(tree.viewport(), button, QtCore.Qt.NoModifier, rect.center())
    settle(300)
    return tree_item(tree, label)


def dismiss_recovery_prompt():
    """A pending-recovery dialog left by earlier killed sessions is shown again whenever a tool ends and takes the
    active window and every key with it (BUG-1500, N9-10's finding). Close it until it stays closed, without
    choosing Restore or Discard."""
    for _ in range(6):
        shown = [w for w in _qt_live.top_level_widgets()
                 if w.objectName() == "FoamCADRecoveryDialog" and w.isVisible()]
        if not shown:
            break
        for widget in shown:
            widget.close()
            facts["recovery_prompt_closed"] = facts.get("recovery_prompt_closed", 0) + 1
        settle(250)
    window().activateWindow()
    settle(150)


def tree_menu_pick(tree, label, action_name):
    """Right-click a tree row and click the menu entry named *action_name* with the mouse."""
    seen = {}

    def pick(polls=[0]):
        menu = QtWidgets.QApplication.activePopupWidget()
        if menu is None or not isinstance(menu, QtWidgets.QMenu):
            polls[0] += 1
            if polls[0] < 60:
                QtCore.QTimer.singleShot(100, pick)
            else:
                polls[0] = 0
                seen["no_popup"] = ui_state()
            return
        polls[0] = 0
        seen["entries"] = [(a.objectName(), a.text().replace("&", ""), a.isEnabled()) for a in menu.actions() if a.text()]
        target = next((a for a in menu.actions() if a.objectName() == action_name), None)
        if target is None or not target.isEnabled():
            menu.close()
            return
        seen["clicked"] = True
        QtTest.QTest.mouseClick(menu, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, menu.actionGeometry(target).center())

    def failsafe():
        menu = QtWidgets.QApplication.activePopupWidget()
        if menu is not None:
            menu.close()

    dismiss_recovery_prompt()
    item = None
    for _ in range(20):  # the tree may be rebuilding after the previous route
        item = tree_item(tree, label)
        if item is not None:
            tree.scrollToItem(item)
            settle(150)
            item = tree_item(tree, label)
        if item is not None:
            break
        settle(150)
    if item is None:
        seen["row_missing"] = [i.text(0) for i in tree.findItems("*", QtCore.Qt.MatchWildcard | QtCore.Qt.MatchRecursive)][:20]
        return seen
    QtCore.QTimer.singleShot(250, pick)
    QtCore.QTimer.singleShot(12000, failsafe)
    rect = tree.visualItemRect(item)
    QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.RightButton, QtCore.Qt.NoModifier, rect.center())
    for _ in range(15):
        if QtWidgets.QApplication.activePopupWidget() is not None or "entries" in seen:
            break
        settle(100)
    else:
        # QTest's synthetic right click did not raise the tree's menu (ep-run17); the platform's own route is a
        # context-menu event at the same point, so send that and say so
        seen["context_event_sent"] = True
        pos = rect.center()
        QtWidgets.QApplication.sendEvent(tree.viewport(), QtGui.QContextMenuEvent(
            QtGui.QContextMenuEvent.Mouse, pos, tree.viewport().mapToGlobal(pos)))
    for _ in range(90):  # the poller reports when it has seen the menu (or given up); do not return before
        if "entries" in seen or "no_popup" in seen:
            break
        settle(100)
    settle(600)
    return seen


def visible_tabs():
    tabs = ribbon_tabs()
    return [tabs.tabText(i) for i in range(tabs.count()) if tabs.tabBar().isTabVisible(i)]


def disagreements():
    """Ribbon buttons on the current page whose enabled state differs from the command behind them.

    W7-X27 (BUG-3501): a button with a drop-down is enabled while its own command or a variant in the drop-down is
    (BUG-3071: Show is greyed with nothing selected but Show All under it is valid). For those the button must
    match "command or a live variant", and the command's own state is still compared, through the state the button
    keeps for a click on its face (``_foamcad_primary_on``)."""
    from Gui import ribbon
    tabs = ribbon_tabs()
    bad = []
    for button in buttons_of(tabs.currentWidget()):
        name = button._foamcad_action_name
        if name.startswith(("ui:", "wb:")) or not button.isVisible():
            continue
        enabled, _reason = ribbon.action_availability(name)
        menu = getattr(button, "_foamcad_menu", None)
        if menu is not None:
            expected = bool(enabled) or ribbon.variant_live(menu)
            primary = getattr(button, "_foamcad_primary_on", None)
            if bool(button.isEnabled()) != expected or (primary is not None and bool(primary) != bool(enabled)):
                bad.append((name, button.isEnabled(), enabled, "primary_on=%s" % primary))
        elif bool(button.isEnabled()) != bool(enabled):
            bad.append((name, button.isEnabled(), enabled))
    return bad


def camera_q():
    rotation = Gui.ActiveDocument.ActiveView.getCameraOrientation()
    q = list(rotation.Q)
    if next((v for v in (q[3], q[0], q[1], q[2]) if abs(v) > 1e-9), 1) < 0:
        q = [-v for v in q]
    return tuple(round(v, 4) for v in q)


def ui_state():
    app = QtWidgets.QApplication
    name = lambda w: w.metaObject().className() + ("/" + w.objectName() if w.objectName() else "") if w is not None else None  # noqa: E731
    return {"modal": name(app.activeModalWidget()), "popup": name(app.activePopupWidget()),
            "focus": name(app.focusWidget()), "window": name(app.activeWindow())}


def menu_pick(button, action_name):
    """Open the drop-down of a split ribbon button by clicking its arrow, then click the entry."""
    seen = {}

    def pick(polls=[0]):
        menu = QtWidgets.QApplication.activePopupWidget()
        if menu is None or not isinstance(menu, QtWidgets.QMenu):
            polls[0] += 1
            if polls[0] < 40:
                QtCore.QTimer.singleShot(100, pick)
            else:
                polls[0] = 0
                seen["no_popup"] = ui_state()
            return
        polls[0] = 0
        entries = [a for a in menu.actions() if getattr(a, "_foamcad_action_name", "") == action_name]
        seen["offered"] = [getattr(a, "_foamcad_action_name", "") for a in menu.actions()]
        if not entries or not entries[0].isEnabled():
            menu.close()
            return
        seen["clicked"] = True
        QtTest.QTest.mouseClick(menu, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, menu.actionGeometry(entries[0]).center())

    def failsafe():
        menu = QtWidgets.QApplication.activePopupWidget()
        if menu is not None:
            menu.close()

    dismiss_recovery_prompt()
    option = QtWidgets.QStyleOptionToolButton()
    option.initFrom(button)
    option.features = QtWidgets.QStyleOptionToolButton.MenuButtonPopup
    option.subControls = QtWidgets.QStyle.SC_All
    option.rect = button.rect()
    arrow = button.style().subControlRect(QtWidgets.QStyle.CC_ToolButton, option, QtWidgets.QStyle.SC_ToolButtonMenu, button)
    pos = arrow.center() if arrow.isValid() and not arrow.isEmpty() else QtCore.QPoint(button.width() - 5, button.height() - 5)
    seen["arrow_pos"] = (pos.x(), pos.y())
    QtCore.QTimer.singleShot(250, pick)
    QtCore.QTimer.singleShot(8000, failsafe)
    QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, pos)
    # W7-X27: wait until this pick has an answer; a retry started while it still polled let the old pick click the
    # new menu and the new one report no_popup (v4/v5: the view changed but the row failed)
    for _ in range(60):
        if "offered" in seen or "no_popup" in seen:
            break
        settle(100)
    settle(600)
    return seen


def corner_menu_pick(text):
    """Open the ribbon's layout menu (the tab row's corner button) with the mouse and click the entry *text*."""
    tabs = ribbon_tabs()
    corner = tabs.cornerWidget(QtCore.Qt.TopRightCorner)
    seen = {}

    def pick(polls=[0]):
        menu = QtWidgets.QApplication.activePopupWidget()
        if menu is None or not isinstance(menu, QtWidgets.QMenu):
            polls[0] += 1
            if polls[0] < 40:
                QtCore.QTimer.singleShot(100, pick)
            else:
                polls[0] = 0
                seen["no_popup"] = ui_state()
            return
        polls[0] = 0
        entry = next((a for a in menu.actions() if a.text().replace("&", "") == text), None)
        seen["offered"] = [a.text() for a in menu.actions() if a.text()][:14]
        if entry is None:
            menu.close()
            return
        seen["clicked"] = True
        QtTest.QTest.mouseClick(menu, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, menu.actionGeometry(entry).center())

    def failsafe():
        menu = QtWidgets.QApplication.activePopupWidget()
        if menu is not None:
            menu.close()

    if corner is None:
        return seen
    dismiss_recovery_prompt()
    QtCore.QTimer.singleShot(250, pick)
    QtCore.QTimer.singleShot(8000, failsafe)
    QtTest.QTest.mouseClick(corner, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, corner.rect().center())
    for _ in range(60):
        if "offered" in seen or "no_popup" in seen:
            break
        settle(100)
    settle(700)
    return seen


# --------------------------------------------------------------------------------------------- sections


def section_a_unavailable():
    from Gui import ribbon, toolmode
    check(App.ActiveDocument is None, "A: starts with no document open")
    clear_notice()
    record = search("extrude")
    facts["A_search_nodoc"] = record
    rows = record.get("rows") or []
    check(bool(rows) and rows[0][0].lower().startswith("pull"), "A: Find Command ranks Pull first for 'extrude' (real input) %s" % rows[:1])
    notice = last_notice().lower()
    check("unavailable" in notice and "document" in notice,
          "A: choosing Pull with no document says why in the status bar: %r" % last_notice()[:120])
    check(toolmode.armed() is None and options_dock() is None, "A: nothing was armed and no options panel opened")
    check(QtWidgets.QApplication.activeModalWidget() is None and find_dialog() is None, "A: no dialog was left open")
    # The ribbon button says the same thing.
    pull = ribbon_button("FoamCAD_Pull")
    check(pull is not None and not pull.isEnabled(), "A: the ribbon's Pull is greyed out with no document")
    # the tip is rich text (PLAN-034 D16 a), so the reason is compared with the text the tip displays
    tip = html.unescape(pull.toolTip() if pull is not None else "")
    reason = ribbon.action_availability("FoamCAD_Pull")[1]
    check(bool(reason) and reason.split(" - ")[0] in tip, "A: its tooltip carries the same reason (%r in %r)" % (reason[:50], tip[-120:]))
    check(reason.split(" - ")[0].lower() in notice, "A: the search notice and the tooltip give the same reason")

    doc = App.newDocument("EP_A")
    App.setActiveDocument(doc.Name)
    Gui.setActiveDocument(doc.Name)
    settle(1200)
    clear_notice()
    hide = ribbon_button("FoamCAD_HideSelection")
    check(hide is not None and not hide.isEnabled(), "A: Hide is greyed out with an empty selection")
    record = search("hide")
    facts["A_search_nosel"] = record
    notice = last_notice()
    expected = ribbon.action_availability("FoamCAD_HideSelection")[1]
    check("select" in expected and "current context" not in expected, "A: Hide's reason names the selection (%r)" % expected)
    check(expected in notice, "A: choosing Hide with nothing selected shows that reason (%r)" % notice[:140])
    check(expected in html.unescape(hide.toolTip() if hide is not None else ""),
          "A: the greyed Hide button shows it too")
    made = [o.Name for o in doc.Objects if not is_scene_object(o)]  # PLAN-028: a new document gets its scene
    steps = doc.UndoCount - any(is_scene_object(o) for o in doc.Objects)  # the scene is an undo step of its own (BUG-4892)
    check(not made and steps == 0, "A: the refused commands changed nothing (%s, undo steps %d)" % (made, steps))
    return doc


def hide_state(obj):
    return bool(obj.Visibility)


def section_b_same_effect(doc):
    from Gui import toolmode
    box = make_box(doc)
    check(box is not None, "B: the Box tool made a body to work on")
    if box is None:
        return None
    Gui.Selection.clearSelection()
    settle(200)

    routes = {}

    def select_box():
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, box.Name)  # API selection: the route under test is the command
        settle(900)

    def deltas(run):
        undo, redo = doc.UndoCount, doc.RedoCount
        before = box.Visibility
        run()
        settle(700)
        return {"visible_before": before, "visible_after": box.Visibility,
                "undo_steps": doc.UndoCount - undo, "redo_added": doc.RedoCount - redo}

    def restore():
        if not box.Visibility:
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(doc.Name, box.Name)
            settle(500)
            if Gui.Command.get("FoamCAD_ShowSelection").isActive():
                Gui.runCommand("FoamCAD_ShowSelection")
                settle(500)
            box.Visibility = True
            settle(300)

    # ribbon
    select_box()
    routes["ribbon"] = deltas(lambda: click(ribbon_button("FoamCAD_HideSelection")))
    restore()
    # Find Command
    select_box()
    routes["search"] = deltas(lambda: search("hide selection"))
    restore()
    # the single key in the 3D view
    select_box()
    vp = viewport_widget()

    def press_h():
        vp.setFocus()
        settle(150)
        facts["B_key_before"] = dict(ui_state(), hide_active=Gui.Command.get("FoamCAD_HideSelection").isActive(),
                                     selection=[o.Name for o in Gui.Selection.getSelection()],
                                     armed=str(toolmode.armed()), vp_focus=vp.hasFocus(),
                                     window_active=qt_active(),
                                     pills=[(w.objectName(), w.metaObject().className(),
                                             w.parentWidget().metaObject().className() if w.parentWidget() else None)
                                            for w in QtWidgets.QApplication.allWidgets()
                                            if w.isVisible() and (w.objectName() == "FoamCADFloatingPill"
                                                                  or w.objectName().startswith("FoamCADCanvasLabel_"))],
                                     viewport_keys=toolmode.viewport_keys_enabled(),
                                     in_edit=str(Gui.ActiveDocument.getInEdit()))
        QtTest.QTest.keyClick(vp, QtCore.Qt.Key_H)

    routes["key"] = deltas(press_h)
    restore()
    # the tree menu
    tree = tree_widget()
    check(tree is not None, "B: a model tree is on screen")
    if tree is not None:
        label = box.Label
        item = tree_click(tree, label)
        check(item is not None, "B: the tree lists %r" % label)
        seen = {}

        def tree_route():
            # W7-X27 (BUG-3501): another application in front closes the menu (no_popup, no active window, ep_g4);
            # bring the window to the front and ask again; tree_menu_pick returns only once its pick has answered
            for attempt in range(1, 6):
                activate_window()
                seen.clear()
                seen.update(tree_menu_pick(tree, label, "FoamCAD_HideSelection"))
                seen["attempt"] = attempt
                if seen.get("clicked") or seen.get("entries"):
                    break

        routes["tree"] = deltas(tree_route)
        facts["B_tree_menu_entries"] = seen.get("entries")
        facts["B_tree_menu"] = seen
        check(seen.get("clicked") is True, "B: the tree menu offers FoamCAD Hide and it was clicked with the mouse")
        restore()
    facts["B_hide_routes"] = routes
    shapes = {name: (r["visible_after"], r["undo_steps"], r["redo_added"]) for name, r in routes.items()}
    for name, r in routes.items():
        check(r["visible_before"] is True and r["visible_after"] is False,
              "B: Hide from the %s hides the selected body (%s)" % (name, r))
    check(len(set(shapes.values())) == 1,
          "B: Hide leaves the same trace from every route (visible, undo steps, redo): %s" % shapes)

    # Pull armed with nothing selected: same tool, same option panel from the ribbon, search and key.
    Gui.Selection.clearSelection()
    settle(500)
    sigs = {}
    click(ribbon_button("FoamCAD_Pull"))
    settle(500)
    sigs["ribbon"] = armed_signature()
    escape_tools()
    search("extrude")
    settle(500)
    sigs["search"] = armed_signature()
    escape_tools()
    vp = viewport_widget()
    vp.setFocus()
    settle(150)
    QtTest.QTest.keyClick(vp, QtCore.Qt.Key_P)
    settle(800)
    sigs["key"] = armed_signature()
    escape_tools()
    facts["B_pull_signatures"] = sigs
    check(all(s[0] for s in sigs.values()), "B: Pull arms from the ribbon, from Find Command and from the P key %s" % sigs)
    check(len({json.dumps(s) for s in sigs.values()}) == 1, "B: all three routes arm the same operation with the same option fields")
    check(toolmode.armed() is None and options_dock() is None, "B: Esc leaves no tool armed")
    return box


def section_c_state(doc, box):
    tabs = ribbon_tabs()
    base_tabs = visible_tabs()
    base_current = tabs.tabText(tabs.currentIndex())
    facts["C_tabs"] = {"visible": base_tabs, "current": base_current}
    settle(1200)
    check(not disagreements(), "C: every button on the current tab agrees with its command (one document) %s" % disagreements()[:3])

    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, box.Name)
    settle(1500)
    check(not disagreements(), "C: ... and with a body selected %s" % disagreements()[:3])
    hide = ribbon_button("FoamCAD_HideSelection")
    check(hide is not None and hide.isEnabled(), "C: Hide is enabled once a body is selected")

    # second document: buttons follow the active document, tabs stay
    doc2 = App.newDocument("EP_C2")
    App.setActiveDocument(doc2.Name)
    Gui.setActiveDocument(doc2.Name)
    settle(1800)
    check(visible_tabs() == base_tabs, "C: a second document does not change the visible tabs %s" % visible_tabs())
    hide = ribbon_button("FoamCAD_HideSelection", show=False)
    check(hide is not None and not hide.isEnabled(), "C: Hide is disabled again in the empty second document")
    check(not disagreements(), "C: buttons agree with their commands in the second document %s" % disagreements()[:3])
    Gui.setActiveDocument(doc.Name)
    App.setActiveDocument(doc.Name)
    settle(1800)
    check(not disagreements(), "C: buttons agree after switching back to the first document %s" % disagreements()[:3])

    # workbench round trip, from the tab the user started on (looking up a button above moved the tab)
    for value in range(tabs.count()):
        if tabs.tabText(value) == base_current:
            tabs.setCurrentIndex(value)
            break
    settle(600)
    Gui.activateWorkbench("PartWorkbench")
    settle(1800)
    facts["C_part_workbench_tab"] = ribbon_tabs().tabText(ribbon_tabs().currentIndex())
    Gui.activateWorkbench("FoamCADModel")
    settle(2200)
    check(visible_tabs() == base_tabs, "C: a workbench round trip leaves the same visible tabs %s" % visible_tabs())
    now_current = tabs.tabText(tabs.currentIndex())
    check(now_current == base_current, "C: ... and returns to the %r tab (now %r)" % (base_current, now_current))
    check(not disagreements(), "C: buttons agree with their commands after the workbench round trip %s" % disagreements()[:3])

    # closing the second document leaves no stale state
    App.closeDocument(doc2.Name)
    settle(1500)
    check(App.ActiveDocument is not None and visible_tabs() == base_tabs, "C: closing a document keeps the tabs (active: %s)" % (
        App.ActiveDocument.Name if App.ActiveDocument else None))
    check(not disagreements(), "C: buttons agree after closing a document %s" % disagreements()[:3])


def section_d_tree_viewport(doc, box):
    from Gui import toolmode
    tree = tree_widget()
    if tree is None:
        check(False, "D: a model tree is on screen")
        return
    Gui.Selection.clearSelection()
    settle(400)
    # tree -> viewport
    tree_click(tree, box.Label)
    selected = [o.Name for o in Gui.Selection.getSelection(doc.Name)]
    check(box.Name in selected, "D: clicking the tree row selects the body in the 3D view (real input): %s" % selected)
    # viewport -> tree
    Gui.Selection.clearSelection()
    settle(500)
    view = Gui.ActiveDocument.ActiveView
    vp = viewport_widget()
    centre = box.Shape.BoundBox.Center
    x, y = view.getPointOnScreen(centre.x, centre.y, centre.z)
    ratio = vp.devicePixelRatioF()
    pos = QtCore.QPoint(round(x / ratio), round(vp.height() - (y + 1) / ratio))
    QtTest.QTest.mouseMove(vp, pos)
    settle(250)
    QtTest.QTest.mouseClick(vp, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, pos)
    settle(700)
    selected = [o.Name for o in Gui.Selection.getSelection(doc.Name)]
    item = tree_item(tree, box.Label)
    check(box.Name in selected, "D: a click on the body in the 3D view selects it %s" % selected)
    check(item is not None and item.isSelected(), "D: ... and the tree row is highlighted")
    # an Esc/background click clears both
    QtTest.QTest.mouseClick(vp, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, QtCore.QPoint(6, 6))
    settle(600)
    check(not Gui.Selection.getSelection(doc.Name) and (item is None or not item.isSelected()),
          "D: clicking empty space clears the 3D selection and the tree highlight")
    # hide/show is one fact in both
    Gui.Selection.addSelection(doc.Name, box.Name)
    settle(700)
    click(ribbon_button("FoamCAD_HideSelection"))
    settle(700)
    in_view = bool(box.ViewObject.Visibility)
    check(not in_view and not box.Visibility, "D: Hide sets the body's visibility off (App %s, Gui %s)" % (box.Visibility, in_view))
    # the tree draws a hidden object differently from a shown one (not by colour alone: font or decoration)
    item = tree_item(tree, box.Label)
    probe = lambda: (item.font(0).italic(), item.font(0).strikeOut(), item.foreground(0).color().name(),  # noqa: E731
                     item.icon(0).cacheKey() if not item.icon(0).isNull() else 0)
    hidden_look = probe()
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, box.Name)
    settle(500)
    click(ribbon_button("FoamCAD_ShowSelection"))
    settle(700)
    shown_look = probe()
    facts["D_tree_look"] = {"hidden": hidden_look, "shown": shown_look}
    check(box.Visibility and bool(box.ViewObject.Visibility), "D: Show brings the body back in the viewport")
    check(hidden_look != shown_look, "D: the tree row looks different when the body is hidden (%s vs %s)" % (hidden_look, shown_look))
    Gui.Selection.clearSelection()
    settle(300)


def section_f_view_commands(doc):
    vp = viewport_widget()
    iso = ribbon_button("Std_ViewIsometric")
    facts["F_iso_button"] = bool(iso)
    check(iso is not None and iso.isEnabled(), "F: the ribbon has an enabled Isometric/views button with a document open")
    if iso is None:
        return
    cases = {"Std_ViewFront": ("front", Qt_Key("1")), "Std_ViewTop": ("top", Qt_Key("2"))}
    results = {}
    for command, (word, key) in cases.items():
        shortcut = Gui.Command.get(command).getInfo().get("shortcut", "")
        facts.setdefault("F_shortcuts", {})[command] = shortcut
        # start every route from the isometric view so that a no-op cannot pass
        click(ribbon_button("Std_ViewIsometric"))
        settle(700)
        start = camera_q()
        routes = {}
        for _attempt in range(5):
            # Windows closes an open menu when another application comes to the front (BUG-3071): open it again
            activate_window()
            picked = menu_pick(ribbon_button("Std_ViewIsometric"), command)
            facts.setdefault("F_menu_attempts", []).append((command, sorted(picked)))
            settle(900)
            if picked.get("clicked"):
                break
        routes["ribbon"] = camera_q()
        facts.setdefault("F_menu", {})[command] = picked
        click(ribbon_button("Std_ViewIsometric"))
        settle(700)
        rec = search(word)
        settle(900)
        routes["search"] = camera_q()
        facts.setdefault("F_search_rows", {})[command] = rec.get("rows")
        click(ribbon_button("Std_ViewIsometric"))
        settle(700)
        dismiss_recovery_prompt()
        activate_window()
        vp.setFocus()
        settle(150)
        native = Gui.Command.get(command).getAction()[0]
        fired = [0]
        native.triggered.connect(lambda *_: fired.__setitem__(0, fired[0] + 1))
        facts.setdefault("F_key_state", {})[command] = {
            "ui": ui_state(), "enabled": native.isEnabled(), "shortcut": native.shortcut().toString(),
            "window_active": qt_active(), "viewport_focus": vp.hasFocus()}
        for attempt in range(5):
            # the number key is the stock command's window shortcut: it fires only in the active window (W7-X27)
            if attempt:
                activate_window()
                vp.setFocus()
                settle(150)
            facts["F_key_state"][command].setdefault("presses", []).append(qt_active())
            QtTest.QTest.keyClick(vp, key)
            settle(900)
            if fired[0]:
                break
        facts["F_key_state"][command]["triggered"] = fired[0]
        routes["key"] = camera_q()
        results[command] = (start, routes)
        check(picked.get("clicked") is True, "F: %s is in the Isometric drop-down and was clicked with the mouse" % command)
        check(routes["ribbon"] != start, "F: %s from the drop-down changes the view (%s -> %s)" % (command, start, routes["ribbon"]))
        check(len(set(routes.values())) == 1,
              "F: %s leaves the same camera orientation from the drop-down, Find Command and key %r (shortcut %r): %s" % (
                  command, key, shortcut, routes))
    facts["F_results"] = results


def Qt_Key(char):
    return getattr(QtCore.Qt, "Key_" + char)


def section_g_presets(doc):
    import FoamApp
    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Layout")
    original = prefs.GetString("Preset", "all")
    tabs = ribbon_tabs()
    facts["G_original_preset"] = original
    seen = {}
    try:
        for label, key in (("Compact tools", "compact"), ("Simple (5 tabs)", "simple"), ("All tools", "all")):
            for _attempt in range(5):
                activate_window()  # a menu closed by another application in front (BUG-3071) is opened again
                picked = corner_menu_pick(label)
                settle(700)
                if picked.get("clicked"):
                    break
            check(picked.get("clicked") is True and prefs.GetString("Preset", "all") == key,
                  "G: the layout menu entry %r was clicked and set the %s preset (%s)" % (label, key, picked.get("offered")))
            before = visible_tabs()
            current_before = tabs.tabText(tabs.currentIndex())
            seen[key] = before
            extra = App.newDocument("EP_G_" + key)
            App.setActiveDocument(extra.Name)
            Gui.setActiveDocument(extra.Name)
            settle(1500)
            Gui.activateWorkbench("PartWorkbench")
            settle(1500)
            Gui.activateWorkbench("FoamCADModel")
            settle(2000)
            App.closeDocument(extra.Name)
            settle(1200)
            after = visible_tabs()
            check(after == before, "G: the %s preset shows the same tabs after a new document, a workbench round trip and a close: %s -> %s" % (
                key, before, after))
            check(tabs.tabText(tabs.currentIndex()) in after, "G: the current tab is a visible one (%r)" % tabs.tabText(tabs.currentIndex()))
            check(not disagreements(), "G: buttons agree with their commands in the %s preset %s" % (key, disagreements()[:3]))
            if tabs.tabText(tabs.currentIndex()) != current_before:
                facts.setdefault("G_current_tab_moved", {})[key] = (current_before, tabs.tabText(tabs.currentIndex()))
    finally:
        corner_menu_pick({"compact": "Compact tools", "simple": "Simple (5 tabs)"}.get(original, "All tools"))
        prefs.SetString("Preset", original)
        settle(500)
    facts["G_visible_by_preset"] = seen
    check(len(seen.get("simple", [])) < len(seen.get("all", [])), "G: Simple shows fewer tabs than All (%s < %s)" % (
        len(seen.get("simple", [])), len(seen.get("all", []))))


def section_e_keyboard(doc):
    dismiss_recovery_prompt()
    # W7-X27 (BUG-3501): keyboard rows need the window in front; with another application active the
    # application focus is None, so the focus is read from the main window's own focus child (focus_widget).
    tabs = ribbon_tabs()
    dock = window().findChild(QtWidgets.QDockWidget, "FoamCADRibbon") or tabs.parentWidget()
    tabs.setCurrentIndex(0)
    settle(400)
    escape_tools()
    first = next((b for b in buttons_of(tabs.currentWidget()) if b.isVisible() and b.isEnabled()), None)
    check(first is not None, "E: the first tab has a usable button to start from")
    if first is None:
        return

    def traverse():
        """Tab out of the ribbon from its first button, then Shift+Tab back in. Returns (trail, left at, back at)."""
        for _ in range(5):
            first.setFocus(QtCore.Qt.TabFocusReason)
            settle(200)
            if focus_widget() is first:
                break
            # ep_g1: a QGraphicsView kept the focus once; say whose it was
            stray, chain = focus_widget(), []
            while stray is not None and len(chain) < 6:
                chain.append(type(stray).__name__ + ("/" + stray.objectName() if stray.objectName() else ""))
                stray = stray.parentWidget()
            facts.setdefault("E_stray_focus", []).append(chain)
        trail = []
        left_ribbon_at = None
        for step in range(120):
            focus = focus_widget()
            if focus is None:
                trail.append(("<none>", ""))
                break
            in_ribbon = tabs.isAncestorOf(focus) or focus is tabs
            trail.append((type(focus).__name__, getattr(focus, "_foamcad_action_name", "") or focus.objectName()))
            if not in_ribbon:
                left_ribbon_at = step
                break
            QtTest.QTest.keyClick(focus, QtCore.Qt.Key_Tab)
            settle(60)
        back = None
        for step in range(120):
            focus = focus_widget()
            if focus is not None and (tabs.isAncestorOf(focus) or focus is tabs):
                back = step
                break
            QtTest.QTest.keyClick(focus or window(), QtCore.Qt.Key_Backtab)
            settle(60)
        return trail, left_ribbon_at, back

    # W7-X27 (BUG-3501): with another application in front (parallel GUI sessions) the window loses activation
    # and Qt's Tab chain is not walked as the user's would be. An attempt counts when the window was active from
    # its start to its end and the walk started in the ribbon; up to three attempts, the last one is reported.
    attempts = []
    for _attempt in range(3):
        start_active = activate_window()
        trail, left_ribbon_at, back = traverse()
        attempts.append({"active": (start_active, qt_active()), "steps": len(trail),
                         "left": left_ribbon_at, "back": back, "trail": trail[-4:]})
        if start_active and qt_active() and left_ribbon_at != 0:
            break
    facts["E_traversal_attempts"] = attempts
    facts["E_window_active"] = attempts[-1]["active"]
    facts["E_tab_trail"] = trail[-6:]
    facts["E_tab_steps"] = len(trail)
    check(left_ribbon_at is not None, "E: Tab leaves the ribbon within 120 stops (%s; window active %s)" % (
        left_ribbon_at, attempts[-1]["active"]))
    check(all(name != "<none>" for name, _ in trail), "E: focus is never lost to nowhere while tabbing")
    check(back is not None, "E: Shift+Tab returns into the ribbon (%s stops; window active %s)" % (
        back, attempts[-1]["active"]))

    # Space on a focused ribbon button starts the tool; Esc ends it
    activate_window()
    box_button = ribbon_button("FoamCAD_CreateBox")
    box_button.setFocus(QtCore.Qt.TabFocusReason)
    settle(250)
    undo = doc.UndoCount
    QtTest.QTest.keyClick(box_button, QtCore.Qt.Key_Space)
    settle(900)
    check(options_dock() is not None, "E: Space on the focused Box button opens its options panel")
    focus = focus_widget()
    check(focus is not None and focus.isVisible(), "E: focus is on a visible widget after the tool starts (%s)" % (type(focus).__name__ if focus else None))
    if focus is not None:
        QtTest.QTest.keyClick(focus, QtCore.Qt.Key_Escape)
        settle(500)
    escape_tools()
    check(options_dock() is None and doc.UndoCount == undo, "E: Esc ends the tool and makes no undo step")

    # arrows move between tabs when the tab bar has focus
    bar = tabs.tabBar()
    bar.setFocus(QtCore.Qt.TabFocusReason)
    settle(200)
    tabs.setCurrentIndex(0)
    settle(200)
    shown = [i for i in range(bar.count()) if bar.isTabVisible(i)]
    QtTest.QTest.keyClick(bar, QtCore.Qt.Key_Right)
    settle(400)
    check(len(shown) > 1 and tabs.currentIndex() == shown[1],
          "E: Right on the tab bar moves to the next tab (now %r)" % tabs.tabText(tabs.currentIndex()))
    tabs.setCurrentIndex(0)
    settle(200)


def run():
    win = window()
    Gui.activateWorkbench("FoamCADModel")
    settle(2000)
    win.showMaximized()
    win.activateWindow()
    settle(800)
    for name in list(App.listDocuments()):
        App.closeDocument(name)
    settle(800)
    state = {}
    for key, fn in (("A", lambda: state.__setitem__("doc", section_a_unavailable())),
                    ("B", lambda: state.__setitem__("box", section_b_same_effect(state["doc"]))),
                    ("C", lambda: section_c_state(state["doc"], state["box"])),
                    ("D", lambda: section_d_tree_viewport(state["doc"], state["box"])),
                    ("F", lambda: section_f_view_commands(state["doc"])),
                    ("G", lambda: section_g_presets(state["doc"])),
                    ("E", lambda: section_e_keyboard(state["doc"]))):
        dismiss_recovery_prompt()
        try:
            fn()
        except Exception:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(False, "section %s raised" % key)
        escape_tools()


try:
    run()
finally:
    try:
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        (EVIDENCE / "entry_points_evidence.json").write_text(json.dumps(facts, indent=1, default=str), encoding="utf-8")
    except OSError:
        pass
print("W2 ENTRY POINTS GUI CHECK: %d failed" % len(failed), flush=True)
if failed:
    raise AssertionError("failed: %s" % failed)
