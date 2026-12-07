# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q22 / UX-10 / UX-11 in the live GUI: display scaling and a keyboard-only workflow.

Plan row Q22: "Fresh offline install/upgrade, 100/150/200% display scaling and keyboard-only
workflows -> correct dependencies/profile, preserved settings/data and usable focus/labels/status".

Run once per scale (the host passes the environment through to FoamCAD.exe):

    QT_SCALE_FACTOR=1   python Distribution/gui_evidence.py --script Test/q22_scaling_keyboard_gui_check.py
    QT_SCALE_FACTOR=1.5 ...
    QT_SCALE_FACTOR=2   ...

Part A (scaling): maximise the main window, open the Box options panel and assert that the
ribbon, the options panel, the model tree and the status bar are inside the window, not
clipped, and that icons keep their logical size; save a screenshot per scale.
Part B (keyboard only, no mouse events): open Find Command by its shortcut, run Box from the
keyboard, Tab through the options panel (focus stays in the panel, every focusable control has an
accessible name or tooltip), type a value, Enter commits ONE undo step, Esc reverts a typed edit
then cancels with no undo step, and focus does not land on a destroyed or hidden widget.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import json
import os
import tempfile
import sys
import time
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

# W2 N9-13: screenshots and metrics go to this wave's folder; the parity-g1 folder is a finished record
# that earlier runs of this check overwrote.
EVIDENCE = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-q22_scaling_keyboard_gui_check"))
SCALE = os.environ.get("QT_SCALE_FACTOR", "1") or "1"
TAG = "x" + SCALE.replace(".", "_")

failed = []
metrics = {"scale": SCALE}


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)


def settle(n=3):
    for _ in range(n):
        QtWidgets.QApplication.processEvents()
        Gui.updateGui()


def acc_name(widget):
    """What a screen reader would announce: accessible name (incl. buddy label), else tooltip."""
    name = ""
    try:
        iface = QtGui.QAccessible.queryAccessibleInterface(widget)
        if iface is not None:
            name = iface.text(QtGui.QAccessible.Text.Name) or ""
    except Exception:  # noqa: BLE001
        pass
    return (name or widget.accessibleName() or widget.toolTip() or "").strip()


def inside(child, ancestor, slack=2):
    """True when the child's whole rectangle lies inside the ancestor's rectangle."""
    top_left = child.mapTo(ancestor, QtCore.QPoint(0, 0))
    rect = QtCore.QRect(top_left, child.size())
    area = ancestor.rect().adjusted(-slack, -slack, slack, slack)
    return area.contains(rect)


def label_width(button):
    """Widest line of a (possibly two-line) tile label; horizontalAdvance of the whole string sums the lines."""
    return max(button.fontMetrics().horizontalAdvance(line) for line in button.text().replace("&", "").split("\n"))


def key(widget, k, mod=QtCore.Qt.NoModifier):
    QtTest.QTest.keyClick(widget, k, mod)
    settle()


def run():
    for candidate in (Path(__file__).resolve().parent if "__file__" in globals() else None,
                      Path(App.getHomePath()) / "Mod" / "FoamCAD"):
        if candidate is not None and (candidate / "foamcad").exists():
            sys.path.insert(0, str(candidate))
            break

    scale = float(SCALE)
    doc = App.newDocument("Q22Gui")
    App.setActiveDocument(doc.Name)
    Gui.setActiveDocument(doc.Name)
    window = Gui.getMainWindow()
    # The harness launches FoamCAD.exe, which does not read FoamCAD's branding.xml; FoamCAD.exe starts in
    # StartWorkbench FoamCADModel, so enter it as the product would.
    metrics["workbench_before"] = Gui.activeWorkbench().name() if Gui.activeWorkbench() else None
    Gui.activateWorkbench("FoamCADModel")
    settle(20)
    metrics["workbench"] = Gui.activeWorkbench().name() if Gui.activeWorkbench() else None
    window.showMaximized()
    window.activateWindow()
    settle(10)
    EVIDENCE.mkdir(parents=True, exist_ok=True)

    screen = window.screen()
    avail = screen.availableGeometry()
    metrics["screen_logical"] = [avail.width(), avail.height()]
    metrics["device_pixel_ratio"] = screen.devicePixelRatio()
    metrics["logical_dpi"] = screen.logicalDotsPerInch()
    metrics["window"] = [window.width(), window.height()]
    metrics["window_min_hint"] = [window.minimumSizeHint().width(), window.minimumSizeHint().height()]
    metrics["window_min"] = [window.minimumWidth(), window.minimumHeight()]
    print("window minimumSizeHint=%s minimumSize=%s" % (metrics["window_min_hint"], metrics["window_min"]), flush=True)
    print("scale=%s screen=%dx%d dpr=%.2f dpi=%.1f window=%dx%d" % (
        SCALE, avail.width(), avail.height(), screen.devicePixelRatio(), screen.logicalDotsPerInch(),
        window.width(), window.height()), flush=True)

    # ------------------------------------------------------------------ Part A: scaling
    check(window.isVisible() and window.width() <= avail.width() + 16 and window.height() <= avail.height() + 16,
          "main window fits the %dx%d logical screen (%dx%d)" % (avail.width(), avail.height(),
                                                                 window.width(), window.height()))

    tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    check(tabs is not None and tabs.isVisible(), "ribbon tab widget is visible")
    if tabs is not None:
        check(inside(tabs, window), "ribbon lies inside the main window")
        bar = tabs.tabBar()
        last = bar.tabRect(max(0, bar.count() - 1))
        shown = [i for i in range(bar.count()) if bar.isTabVisible(i)]
        metrics["ribbon_tabs"] = len(shown)
        check(len(shown) >= 4, "ribbon shows its tabs (%d)" % len(shown))
        buttons = [b for b in tabs.currentWidget().findChildren(QtWidgets.QToolButton)
                   if b.objectName().startswith("FoamCADRibbon_") and b.isVisible()]
        check(len(buttons) >= 8, "current ribbon page has visible buttons (%d)" % len(buttons))
        clipped = []
        unnamed = []
        small_icon = []
        for button in buttons:
            if not inside(button, tabs.currentWidget()):
                continue  # scrolled out of the page; reachable through the ribbon scroll arrows
            # Text must fit the button; sizeHint is not used because it reserves the menu-arrow
            # indicator that a split button draws beside the text, not under it.
            icon_only = button.toolButtonStyle() == QtCore.Qt.ToolButtonIconOnly  # label is the accessible name
            text_w = label_width(button)
            if not icon_only and text_w > button.width() - 2:
                clipped.append((button.text(), text_w, button.width()))
            if not acc_name(button):
                unnamed.append(button.objectName())
            if button.iconSize().width() < 16 or button.icon().isNull():
                small_icon.append((button.objectName(), button.iconSize().width(), button.icon().isNull()))
            elif not button.icon().pixmap(button.iconSize()).width() >= 16 * min(1.0, scale):
                small_icon.append((button.objectName(), "pixmap", button.icon().pixmap(button.iconSize()).width()))
        metrics["ribbon_buttons_visible"] = len(buttons)
        check(not clipped, "no ribbon button label is clipped at %sx (%s)" % (SCALE, clipped[:3]))
        check(not unnamed, "every visible ribbon button has an accessible name (%s)" % unnamed[:3])
        check(not small_icon, "ribbon icons are present and at least 16 logical px (%s)" % small_icon[:3])
        if buttons:
            metrics["ribbon_icon_logical"] = buttons[0].iconSize().width()

        # W2 N9-13: every tab, not only the one that happens to be current. A button that does not fit
        # must be reachable by scrolling (the page's own scroll bar), have its label intact, and a name.
        per_tab = {}
        problems = []
        current = tabs.currentIndex()
        for index in shown:
            tabs.setCurrentIndex(index)
            settle(4)
            page = tabs.currentWidget()
            label = tabs.tabText(index)
            visible = [b for b in page.findChildren(QtWidgets.QToolButton)
                       if b.objectName().startswith("FoamCADRibbon_") and b.isVisible()]
            # Design holds a stack of two scroll pages (full, compact); the one on screen is the one to scroll
            scroll = page if isinstance(page, QtWidgets.QScrollArea) else next(
                (a for a in page.findChildren(QtWidgets.QScrollArea) if a.isVisible()), None)
            bar = scroll.horizontalScrollBar() if scroll is not None else None
            outside = [b for b in visible if not inside(b, page)]
            if outside:
                if bar is None or bar.maximum() <= 0:
                    problems.append("%s: %d buttons are outside the page and it cannot scroll" % (label, len(outside)))
                else:
                    bar.setValue(bar.maximum())
                    settle(2)
                    # at the far end, every button that was off the right edge has to have come into view
                    far = [b for b in visible if b.mapTo(page, QtCore.QPoint(0, 0)).x() + b.width() > page.width() + 24]
                    if far:
                        problems.append("%s: %d buttons stay outside the page at the end of the scroll (%s; scroll max %d, page %d, viewport %d, widest right edge %d)" % (
                            label, len(far), [b.objectName() for b in far[:2]], bar.maximum(), page.width(),
                            scroll.viewport().width() if scroll is not None else -1,
                            max(b.mapTo(page, QtCore.QPoint(0, 0)).x() + b.width() for b in far)))
                    bar.setValue(0)
                    settle(1)
            cut = [b.text() for b in visible if inside(b, page)
                   and b.toolButtonStyle() != QtCore.Qt.ToolButtonIconOnly
                   and label_width(b) > b.width() - 2]
            nameless = [b.objectName() for b in visible if not acc_name(b)]
            if cut:
                problems.append("%s: clipped labels %s" % (label, cut[:3]))
            if nameless:
                problems.append("%s: unnamed %s" % (label, nameless[:3]))
            per_tab[label] = {"visible": len(visible), "outside": len(outside), "clipped": len(cut)}
        tabs.setCurrentIndex(current)
        settle(2)
        metrics["per_tab"] = per_tab
        check(len(per_tab) == len(shown) and sum(v["visible"] for v in per_tab.values()) > 40,
              "all %d ribbon tabs were audited (%d buttons)" % (len(per_tab), sum(v["visible"] for v in per_tab.values())))
        check(not problems, "on every tab no label is clipped and every off-screen button can be scrolled to (%s)" % problems[:4])

    # Tool: Box through the ribbon's own command so the options panel is the real one.
    undo0 = doc.UndoCount
    Gui.runCommand("FoamCAD_CreateBox")
    settle(8)
    dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    check(dock is not None and dock.isVisible(), "Box opens the options panel")
    if dock is not None:
        check(inside(dock, window) or dock.isFloating(), "options panel lies inside the main window")
        fields = dock._foamcad_fields
        metrics["option_fields"] = sorted(fields)
        hidden = []
        elided = []
        for name, pair in fields.items():
            widget = pair[0]
            if not widget.isVisibleTo(dock):
                continue  # advanced drawer, collapsed by design
            if widget.width() < 40:
                hidden.append((name, widget.width()))
            hint = widget.sizeHint()
            if hint.width() > widget.width() + 4 and not isinstance(widget, QtWidgets.QAbstractSpinBox):
                elided.append((name, hint.width(), widget.width()))
        check(not hidden, "option fields have usable width (%s)" % hidden[:3])
        check(not elided, "option fields are not squeezed below their size hint (%s)" % elided[:3])
        labels = [lab for lab in dock.findChildren(QtWidgets.QLabel) if lab.isVisibleTo(dock) and lab.text()]
        cut = [lab.text() for lab in labels
               if not lab.wordWrap() and lab.fontMetrics().horizontalAdvance(lab.text()) > lab.width() + 2
               and lab.sizeHint().width() > lab.width() + 2]
        check(not cut, "option labels are not cut off (%s)" % cut[:3])

    # model tree and status bar
    all_docks = [(d.objectName(), d.windowTitle(), d.isVisible()) for d in window.findChildren(QtWidgets.QDockWidget)]
    metrics["all_docks"] = all_docks
    print("docks:", all_docks, flush=True)
    if not [t for t in window.findChildren(QtWidgets.QTreeView) if t.isVisible() and t.width() > 80]:
        metrics["active_workbench"] = Gui.activeWorkbench().name() if Gui.activeWorkbench() else None
        try:
            from Gui import structure
            structure.toggle_structure()  # the ribbon's Structure toggle: FoamCAD's dock around the native tree
            settle(8)
            metrics["tree_opened_with_structure_toggle"] = True
        except Exception as exc:  # noqa: BLE001
            metrics["tree_open_error"] = str(exc)
            print("structure toggle failed (BUG-762):", exc, flush=True)
            model = window.findChild(QtWidgets.QWidget, "Model")
            if model is not None:
                model.show()  # fallback so the tree geometry is still measured
                settle(8)
    trees = [t for t in window.findChildren(QtWidgets.QTreeView) if t.isVisible() and t.width() > 80]
    check(bool(trees), "a model tree view is visible (%d)" % len(trees))
    metrics["docks"] = sorted(d.objectName() for d in window.findChildren(QtWidgets.QDockWidget) if d.isVisible())
    for tree in trees[:1]:
        check(inside(tree, window), "model tree lies inside the main window")
    status = window.statusBar()
    check(status.isVisible() and inside(status, window), "status bar is visible and inside the window")
    check(status.height() >= status.fontMetrics().height(), "status bar is at least one text line tall (%d px)" % status.height())
    prompt = window.findChild(QtWidgets.QWidget, "FoamCADPromptZone")
    if prompt is not None:
        check(prompt.isVisible() and inside(prompt, window), "tool prompt zone is visible inside the window")
    opt_status = window.findChild(QtWidgets.QLabel, "FoamCADOptionsStatus")
    check(opt_status is not None, "options panel has a status line")

    shot = EVIDENCE / ("screenshot_%s_tool.png" % TAG)
    window.grab().save(str(shot))
    check(shot.is_file() and shot.stat().st_size > 5000, "screenshot saved: %s" % shot.name)
    if dock is not None:
        dock_shot = EVIDENCE / ("screenshot_%s_options.png" % TAG)
        dock.grab().save(str(dock_shot))

    # Close the tool for Part B with Esc (keyboard only).
    if dock is not None:
        first = dock._foamcad_fields[sorted(dock._foamcad_fields)[0]][0]
        first.setFocus()
        settle()
        key(first, QtCore.Qt.Key_Escape)
    check(doc.UndoCount == undo0, "opening and cancelling Box leaves the undo stack unchanged")

    # ------------------------------------------------------------------ Part B: keyboard only
    kb = {}
    metrics["keyboard"] = kb
    # B1 command search by shortcut
    opened = {}

    def find_dialog():
        # BUG-2898: Find command is a non-modal window now; find it by name, not as the modal widget
        return next((w for w in _qt_live.top_level_widgets()
                     if w.objectName() == "FoamCADFindCommand" and w.isVisible()), None)

    def activate_window():
        # W7-X32 (BUG-3510): a shortcut reaches FoamCAD only while its window is the active one; another
        # application's window in front left the press unheard.
        # Windows refuses the activation while another process holds the foreground, so the request is repeated
        # each second until the window is active (bounded: a hang guard, not a verdict).
        # W7-X38 (BUG-3517): "active" is Qt's own active window, the test its shortcut map makes.
        # window.isActiveWindow() also answers True when Windows has the window in front but Qt has not taken the
        # activation yet (QApplication.activeWindow() None, focusWidget() None): Ctrl+Z then reached no shortcut,
        # and activateWindow() on a window Windows already holds in front changes nothing. Qt is told then.
        def qt_active():
            return QtWidgets.QApplication.activeWindow() is window

        was_active = qt_active()
        end = time.time() + 30.0
        asked = 0.0
        while time.time() < end and not qt_active():
            if time.time() - asked > 1.0:
                if window.isActiveWindow():  # in front for Windows, not for Qt
                    QtWidgets.QApplication.setActiveWindow(window)
                    kb["qt_activation_synced"] = kb.get("qt_activation_synced", 0) + 1
                else:
                    window.raise_()
                    window.activateWindow()
                asked = time.time()
            settle(1)
            time.sleep(0.05)
        if not qt_active():
            print("  the main window could not be made active in 30 s (another application holds the foreground)",
                  flush=True)
        elif not was_active:
            # the re-activation finishes after isActiveWindow() turns true (the 3D view takes the focus as the
            # active sub-window, then the BUG-3115 keeper answers): let it finish before the step sets a focus
            end = time.time() + 0.5
            while time.time() < end:
                settle(1)
                time.sleep(0.02)

    def drive_search():
        # W7-X32 (BUG-3510): Find Command is non-modal (BUG-2898), so the press returns at once; wait for the
        # window here instead of reading the result 8 event-loop passes later, before any timer had run.
        dialog = None
        for _attempt in range(5):
            activate_window()
            QtTest.QTest.keyClick(window, QtCore.Qt.Key_P, QtCore.Qt.ControlModifier | QtCore.Qt.ShiftModifier)
            end = time.time() + 4.0
            while time.time() < end and dialog is None:
                settle(1)
                time.sleep(0.05)
                dialog = find_dialog()
            opened["presses"] = _attempt + 1
            if dialog is not None:
                break
        opened["dialog"] = dialog.objectName() if dialog else None
        if dialog is None:
            return
        end = time.time() + 5.0
        while time.time() < end and not dialog.isActiveWindow():
            dialog.activateWindow()
            settle(1)
            time.sleep(0.05)
        # The focus widget of the Find Command window: the application's focus widget is None while another
        # application's window is in front, the window's own one is still where typing goes.
        focus = QtWidgets.QApplication.focusWidget()
        if focus is None or focus.window() is not dialog:
            focus = dialog.focusWidget()
        opened["focus"] = focus.accessibleName() if focus else None
        opened["focus_class"] = type(focus).__name__ if focus else None
        QtTest.QTest.keyClicks(focus, "box")
        settle()
        tree = dialog.findChild(QtWidgets.QTreeWidget)
        first = tree.topLevelItem(0) if tree is not None else None
        opened["first_hit"] = first.text(0) if first else None
        opened["hits"] = tree.topLevelItemCount() if tree is not None else 0
        # Down then Up through the results with the keyboard, then Enter to run.
        QtTest.QTest.keyClick(focus, QtCore.Qt.Key_Down)
        QtTest.QTest.keyClick(focus, QtCore.Qt.Key_Up)
        opened["current_after_updown"] = tree.currentItem().text(0) if tree and tree.currentItem() else None
        QtTest.QTest.keyClick(focus, QtCore.Qt.Key_Return)

    def drive_search_late():
        # fail-safe: never leave the Find command window open
        dialog = find_dialog()
        if dialog is not None:
            dialog.reject()

    window.setFocus()
    settle()
    drive_search()
    for _ in range(100):  # Enter runs the hit through the scheduler: wait for its options panel (10 s at most)
        tool = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        if tool is not None and tool.isVisible():
            break
        settle(1)
        time.sleep(0.1)
    drive_search_late()
    kb["search"] = opened
    check(opened.get("dialog") == "FoamCADFindCommand", "Ctrl+Shift+P opens Find Command (%r)" % opened.get("dialog"))
    check(opened.get("focus") == "Search commands",
          "focus starts in the search field (%r / %s)" % (opened.get("focus"), opened.get("focus_class")))
    check((opened.get("first_hit") or "").lower().startswith("box"),
          "typing 'box' ranks Box first (%r of %s hits)" % (opened.get("first_hit"), opened.get("hits")))
    check(bool(opened.get("current_after_updown")), "Up/Down keep a current result")
    dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    check(dock is not None and dock.isVisible(), "Enter in Find Command started the Box tool (options panel up)")
    if dock is None:
        return

    # B2 Tab order through the options panel
    names = sorted(dock._foamcad_fields)
    kb["fields"] = names
    check({"length", "width", "height"} <= set(names), "Box options include length/width/height (%s)" % names)
    start = dock._foamcad_fields["length"][0]
    kb["tab_rounds_lost"] = 0
    for _round in range(5):
        activate_window()  # W7-X32: Tab moves focus only in the active window (another app in front: no focus at all)
        seq = []
        start.setFocus()
        settle()
        seen_ids = set()
        # W7-X38: a re-activation that lands after setFocus gives the keyboard to the 3D view (the active
        # sub-window); that walk would start outside the panel, so it is begun again
        lost = QtWidgets.QApplication.focusWidget() is not start and _round < 4
        if lost:
            kb["tab_rounds_lost"] += 1
            continue
        for _ in range(40):
            focus = QtWidgets.QApplication.focusWidget()
            if focus is None:
                lost = QtWidgets.QApplication.activeWindow() is None
                break
            if id(focus) in seen_ids:
                break
            seen_ids.add(id(focus))
            seq.append(focus)
            if not dock.isAncestorOf(focus):
                break  # focus left the panel; recorded as the final stop
            key(focus, QtCore.Qt.Key_Tab)
        # W7-X38: another process took the activation mid-walk (focusWidget None, no active window): the walk
        # says nothing about the panel's Tab order, so it is walked again from the start
        if not lost:
            break
        kb["tab_rounds_lost"] += 1
    in_dock = [w for w in seq if dock.isAncestorOf(w)]
    kb["tab_sequence"] = [(type(w).__name__, acc_name(w)) for w in seq]
    check(len(seq) >= 4, "Tab visits at least four controls (%d)" % len(seq))
    check(seq and seq[0] is start, "Tab traversal starts on the first option field")
    check(len(in_dock) >= 7 and all(dock.isAncestorOf(w) for w in seq[:7]),
          "first seven Tab stops (3 fields + 3 unit boxes + Placement) stay inside the options panel (%d)" % len(in_dock))
    kb["tab_leaves_after"] = len(in_dock)
    primary = {name: dock._foamcad_fields[name] for name in ("length", "width", "height")}
    for name, pair in primary.items():
        check(pair[0] in seq, "Tab reaches the %s field" % name)
    unnamed = [(type(w).__name__, w.objectName()) for w in in_dock if not acc_name(w)]
    check(not unnamed, "every Tab stop in the options panel has an accessible name or tooltip (%s)" % unnamed)
    outside = [(type(w).__name__, w.objectName(), acc_name(w)) for w in seq if not dock.isAncestorOf(w)]
    kb["first_stop_outside_panel"] = outside
    check(all(acc_name(w) for w in seq if not dock.isAncestorOf(w)),
          "the first stop after the panel has an accessible name (%s)" % outside)
    # units combo boxes next to length fields are separate focus stops; each needs a name saying what it is
    for name, pair in primary.items():
        if pair[1] is not None:
            label = acc_name(pair[1])
            check(bool(label) and "unit" in label.lower() or name in label.lower(),
                  "units selector of %s is labelled (%r)" % (name, label))

    # B3 type a value, Enter commits one undo step
    activate_window()
    undo = doc.UndoCount
    objects = len(doc.Objects)
    keep = getattr(dock, "_foamcad_keep_open", lambda: False)()
    length = dock._foamcad_fields["length"][0]
    length.setFocus()
    settle()
    key(length, QtCore.Qt.Key_A, QtCore.Qt.ControlModifier)
    QtTest.QTest.keyClicks(length, "37")
    settle()
    key(length, QtCore.Qt.Key_Return)
    settle(12)
    for _ in range(100):  # W7-X32: Enter commits through the scheduler; wait for the step (10 s at most)
        if doc.UndoCount != undo:
            break
        settle(1)
        time.sleep(0.1)
    settle(12)
    boxes = [o for o in doc.Objects if o.TypeId.startswith("Part::") and hasattr(o, "Shape") and o.Shape.Volume > 0]
    check(doc.UndoCount == undo + 1, "Enter commits exactly one undo step (%d -> %d)" % (undo, doc.UndoCount))
    check(len(doc.Objects) > objects, "Enter created the box (%d -> %d objects)" % (objects, len(doc.Objects)))
    lengths = sorted(round(o.Shape.BoundBox.XLength, 3) for o in boxes)
    check(37.0 in lengths, "typed length 37 mm is the box's X extent (%s)" % lengths)
    dock_after = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    if keep:
        # D9 (owner, 2026-11-19): "Keep tool open" starts ticked, so Enter commits and the tool opens again on a
        # fresh form; Esc then ends it.
        check(dock_after is not None and dock_after.isVisible(),
              "D9: with Keep tool open ticked the Box panel is open again after Enter")
        key(dock_after._foamcad_fields["length"][0], QtCore.Qt.Key_Escape)
        for _ in range(20):
            dock_after = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
            if dock_after is None or not dock_after.isVisible():
                break
            key(dock_after._foamcad_fields[sorted(dock_after._foamcad_fields)[0]][0], QtCore.Qt.Key_Escape)
            time.sleep(0.05)
        check(doc.UndoCount == undo + 1, "Esc on the re-opened Box commits nothing more (%d)" % doc.UndoCount)
    check(dock_after is None or not dock_after.isVisible(), "options panel closes after Enter%s"
          % (" and Esc" if keep else ""))
    focus = QtWidgets.QApplication.focusWidget()
    ok_focus = focus is None or (focus.isVisible() and not isinstance(focus, QtWidgets.QDockWidget))
    kb["focus_after_commit"] = type(focus).__name__ if focus else None
    check(ok_focus, "focus after Enter is on a visible widget (%s)" % kb["focus_after_commit"])

    # B4 Esc: first reverts a typed edit, second cancels, nothing committed
    undo = doc.UndoCount
    objects = len(doc.Objects)
    Gui.runCommand("FoamCAD_CreateBox")
    settle(8)
    dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    check(dock is not None and dock.isVisible(), "Box can be started again for the Esc test")
    if dock is not None:
        length = dock._foamcad_fields["length"][0]
        default = length.value()
        activate_window()
        length.setFocus()
        settle()
        key(length, QtCore.Qt.Key_A, QtCore.Qt.ControlModifier)
        QtTest.QTest.keyClicks(length, "91")
        settle()
        key(length, QtCore.Qt.Key_Escape)
        still = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        reverted = still is not None and still.isVisible()
        kb["esc1_keeps_panel"] = reverted
        if reverted:
            check(abs(still._foamcad_fields["length"][0].value() - default) < 1e-9,
                  "first Esc reverts the typed edit to %s" % default)
            key(still._foamcad_fields["length"][0], QtCore.Qt.Key_Escape)
        else:
            check(True, "Esc closed the panel straight away (typed edit discarded)")
        gone = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check(gone is None or not gone.isVisible(), "Esc cancels the tool and closes the panel")
    check(doc.UndoCount == undo and len(doc.Objects) == objects, "Esc commits nothing (undo %d, objects %d)" % (doc.UndoCount, len(doc.Objects)))
    focus = QtWidgets.QApplication.focusWidget()
    kb["focus_after_esc"] = type(focus).__name__ if focus else None
    check(focus is None or (focus.isVisible() and not isinstance(focus, QtWidgets.QDockWidget)),
          "focus after Esc is on a visible widget (%s)" % kb["focus_after_esc"])

    # B5 undo by keyboard
    kb["std_undo_shortcut"] = Gui.Command.get("Std_Undo").getInfo().get("shortcut")
    kb["undo_available"] = doc.UndoCount
    kb["undo_actions"] = [
        (a.text(), a.shortcut().toString(), a.isEnabled(), a.shortcutContext().name if hasattr(a.shortcutContext(), "name") else int(a.shortcutContext()),
         [type(o).__name__ for o in a.associatedObjects()][:4])
        for a in window.findChildren(QtGui.QAction) if a.text().replace("&", "").startswith("Undo")]
    kb["ctrl_z_presses"] = []
    for _attempt in range(3):
        activate_window()  # W7-X32: Ctrl+Z is a window shortcut, heard only while the window is the active one
        window.setFocus()
        kb["focus_before_ctrl_z"] = type(QtWidgets.QApplication.focusWidget()).__name__
        heard = QtWidgets.QApplication.activeWindow() is window
        undo_before = doc.UndoCount
        key(window, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
        for _ in range(40):  # the undo is applied from the event loop; allow up to 4 s
            if len(doc.Objects) < objects:
                break
            QtTest.QTest.qWait(100)
            settle(1)
        kb["ctrl_z_presses"].append({"qt_active": heard, "focus": kb["focus_before_ctrl_z"]})
        # W7-X38 (BUG-3517): pressed again only when this press provably changed nothing (no undo taken) and the
        # window had lost Qt's activation to another process meanwhile; a press that was heard is the verdict
        if len(doc.Objects) < objects or doc.UndoCount != undo_before or heard:
            break
    kb["after_ctrl_z"] = {"objects": len(doc.Objects), "undo": doc.UndoCount, "redo": doc.RedoCount}
    check(len(doc.Objects) == objects - 1,
          "Ctrl+Z removes the committed box (objects %d -> %d, undo %d redo %d)" % (
              objects, len(doc.Objects), doc.UndoCount, doc.RedoCount))

    out = EVIDENCE / ("metrics_%s.json" % TAG)
    out.write_text(json.dumps(metrics, indent=2, default=str), encoding="utf-8")
    print("metrics written: %s" % out, flush=True)


try:
    run()
except Exception:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    check(False, "script raised")
print("Q22 GUI CHECK scale=%s: %d failed" % (SCALE, len(failed)), flush=True)
if failed:
    raise AssertionError("failed: %s" % failed)
