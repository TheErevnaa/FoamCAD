# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-23: shared helpers of the assembly and drawing journey drivers (live GUI only).

Nothing here is product code. The helpers wrap QTest mouse/key events on real widgets and record, per journey
step, the route (GUI real input / SETUP facade / READ in-session read-back), the oracle and the result.
"""

from __future__ import annotations

import os
import tempfile
import json
import sys
import time
from pathlib import Path

EVIDENCE = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_n923_common"))


def bootstrap_path(file_name):
    """Make ``foamcad``, ``Gui`` and the Test folder importable the way the other GUI checks do."""
    here = Path(file_name).resolve().parent
    for candidate in (here.parent, here):
        if str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))


class Recorder:
    """[PASS]/[FAIL] lines (the session record counts them) plus a JSON step table."""

    def __init__(self, name):
        self.name = name
        self.steps = []
        self.passed = 0
        self.failed = 0

    def trace(self, text):
        """Append to a trace file at once, so a native crash still leaves the last line reached."""
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        with open(EVIDENCE / ("trace_%s.log" % self.name), "a", encoding="utf-8") as fh:
            fh.write(text + chr(10))

    def step(self, step, route, oracle, ok, detail=""):
        ok = bool(ok)
        self.trace(("PASS " if ok else "FAIL ") + step + " -- " + str(detail)[:300])
        self.passed += int(ok)
        self.failed += int(not ok)
        print("[%s] %s | %s | %s%s" % ("PASS" if ok else "FAIL", step, route, oracle,
                                      (" -- " + str(detail)) if detail != "" else ""), flush=True)
        self.steps.append({"step": step, "route": route, "oracle": oracle, "result": "pass" if ok else "fail",
                           "detail": str(detail)})
        return ok

    def limit(self, step, route, oracle, detail=""):
        """A declared limit: reported, never counted as a pass or a fail."""
        print("[LIMIT] %s | %s | %s -- %s" % (step, route, oracle, detail), flush=True)
        self.steps.append({"step": step, "route": route, "oracle": oracle, "result": "limit", "detail": str(detail)})

    def note(self, text):
        self.trace("note: " + text)
        print("  note: " + text, flush=True)

    def dump(self):
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        (EVIDENCE / ("steps_%s.json" % self.name)).write_text(
            json.dumps({"passed": self.passed, "failed": self.failed, "steps": self.steps}, indent=1),
            encoding="utf-8")
        print("%s: %d pass, %d fail (steps_%s.json)" % (self.name.upper(), self.passed, self.failed, self.name), flush=True)


class Kit:
    """Qt helpers bound to the live main window."""

    def __init__(self):
        import FoamGui
        from PySide6 import QtCore, QtGui, QtTest, QtWidgets
        self.FoamGui = FoamGui
        self.QtCore, self.QtGui, self.QtTest, self.QtWidgets = QtCore, QtGui, QtTest, QtWidgets
        self.Q = QtCore.Qt
        self.app = QtWidgets.QApplication.instance()
        self.window = FoamGui.getMainWindow()
        self.lost = []  # (widget, wanted, got, attempt) for typed text that did not arrive intact

    # ------------------------------------------------------------------ pumping
    def pump(self, ms=60):
        end = time.time() + ms / 1000.0
        while time.time() < end:
            self.app.processEvents()
            time.sleep(0.005)

    def settle(self, timeout=300.0):
        self.app.processEvents()
        from job_wait import jobs_idle
        self.wait(jobs_idle, timeout)  # PLAN-019 P3: a scheduled apply finishes on a pool worker
        self.FoamGui.updateGui()

    def wait(self, cond, timeout=5.0):
        end = time.time() + timeout
        while time.time() < end:
            self.app.processEvents()
            try:
                if cond():
                    return True
            except Exception:
                pass
            time.sleep(0.01)
        try:
            return bool(cond())
        except Exception:
            return False

    # ------------------------------------------------------------------ input
    def click(self, widget, ms=120):
        self.QtTest.QTest.mouseClick(widget, self.Q.LeftButton)
        self.pump(ms)

    def type_into(self, widget, text, select=True):
        for attempt in (1, 2, 3):
            # BUG-4424: with another application in front Qt has no focus widget, and FoamCAD's value-key filter
            # (toolmode._view_value_key) takes a digit, '-' or '.' sent to a field for a key typed in the view: R23
            # rerun 2 typed "C:\...\fctmp\Rb\..." for every export path. Input needs the active window, as the MCP
            # input tools ensure (P24-W1D-003).
            self.activate()
            widget.setFocus()
            self.pump(40)
            if select and hasattr(widget, "selectAll"):
                widget.selectAll()
            self.QtTest.QTest.keyClicks(widget, text)
            self.pump(60)
            if not isinstance(widget, self.QtWidgets.QLineEdit) or widget.text() == text:
                return True
            self.lost.append((widget.objectName() or type(widget).__name__, text, widget.text(), attempt))
        return False

    def key(self, widget, key, modifier=None):
        if modifier is None:
            self.QtTest.QTest.keyClick(widget, key)
        else:
            self.QtTest.QTest.keyClick(widget, key, modifier)
        self.pump(80)

    def pick_combo(self, combo, text):
        """Choose an entry by typing it on the focused combo (keyboard search); True when it took."""
        self.activate()  # BUG-4424: as type_into
        combo.setFocus()
        self.pump(40)
        self.QtTest.QTest.keyClicks(combo, text)
        self.pump(80)
        if combo.currentText().lower() == text.lower():
            return True
        index = combo.findText(text)
        if index < 0 and combo.currentText().lower().startswith(text.lower()):
            return True  # G-N923-DRAW: a prefix counts only when no entry is exactly the text ("1:1" is not "1:10")
        if index >= 0:
            combo.setCurrentIndex(index)
            return False
        return False

    # ------------------------------------------------------------------ ribbon
    def ribbon_button(self, command):
        """The ribbon QToolButton of *command*, switching tabs with real tab clicks until it is usable."""
        tabs = self.window.findChild(self.QtWidgets.QTabWidget, "FoamCADRibbonTabs")

        def find():
            for w in self.window.findChildren(self.QtWidgets.QToolButton, "FoamCADRibbon_" + command):
                if w.isVisible() and w.isEnabled():
                    return w
            return None
        found = find()
        if found is not None or tabs is None:
            return found
        bar = tabs.tabBar()
        for i in range(tabs.count()):
            if not bar.isTabVisible(i):
                continue
            self.QtTest.QTest.mouseClick(bar, self.Q.LeftButton, self.Q.NoModifier, bar.tabRect(i).center())
            self.pump(150)
            found = find()
            if found is not None:
                return found
        return None

    def ribbon_menu_entry(self, command, label=None):
        """Click a drop-down entry (a QAction in some button's menu) whose text is *label*."""
        tabs = self.window.findChild(self.QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        bar = tabs.tabBar() if tabs is not None else None
        for i in range(tabs.count() if tabs is not None else 0):
            if not bar.isTabVisible(i):
                continue
            self.QtTest.QTest.mouseClick(bar, self.Q.LeftButton, self.Q.NoModifier, bar.tabRect(i).center())
            self.pump(150)
            for owner in self.window.findChildren(self.QtWidgets.QToolButton):
                menu = owner.menu()
                if menu is None or not owner.isVisible():
                    continue
                for action in menu.actions():
                    # BUG-2606: the ribbon names an entry "FoamCADRibbonMenu_<command>" (Place is in Move's menu since
                    # PLAN-021 A5-15), so the bare command name never matched one
                    if action.objectName() in (command, "FoamCADRibbonMenu_" + command.replace(":", "_")) \
                            or (label and action.text().replace("&", "") == label):
                        menu.popup(owner.mapToGlobal(owner.rect().bottomLeft()))
                        self.pump(300)
                        self.QtTest.QTest.mouseClick(menu, self.Q.LeftButton, self.Q.NoModifier,
                                                     menu.actionGeometry(action).center())
                        self.pump(500)
                        return True
        return False

    def press_ribbon(self, command, label=None):
        """Real click on the ribbon button (or its drop-down entry). Returns how it was reached."""
        button = self.ribbon_button(command)
        if button is not None:
            self.click(button, 400)
            return "ribbon button"
        if self.ribbon_menu_entry(command, label):
            return "ribbon drop-down entry"
        return None

    # ------------------------------------------------------------------ dialogs / docks
    def card(self, name):
        return next((d for d in self.window.findChildren(self.QtWidgets.QDialog)
                     if d.objectName() == name and d.isVisible()), None)

    def dock(self, name):
        for d in self.window.findChildren(self.QtWidgets.QDockWidget, name):
            return d
        return None

    def answer_input_dialog(self, text, delay_ms=250):
        """Arm a one-shot timer that answers the next modal QInputDialog (list or text) with *text* by key input."""
        QtCore, QtWidgets, QtTest, Q = self.QtCore, self.QtWidgets, self.QtTest, self.Q
        state = {"done": False, "seen": None}

        def answer():
            modal = self.app.activeModalWidget()
            if not isinstance(modal, QtWidgets.QInputDialog):
                state["polls"] = state.get("polls", 0) + 1
                if state["polls"] < 80:
                    QtCore.QTimer.singleShot(100, answer)
                return
            state["seen"] = modal.windowTitle()
            combo = modal.findChild(QtWidgets.QComboBox)
            if combo is not None:
                index = combo.findText(text)
                combo.setCurrentIndex(index if index >= 0 else 0)
                state["picked"] = combo.currentText()
            else:
                edit = modal.findChild(QtWidgets.QLineEdit)
                if edit is not None:
                    edit.setText(text)
            QtTest.QTest.keyClick(modal, Q.Key_Return)
            state["done"] = True

        QtCore.QTimer.singleShot(delay_ms, answer)
        return state

    def wait_action_enabled(self, action_name, limit_s=3.0):
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < limit_s:
            self.settle()
            actions = [a for a in self.window.findChildren(self.QtGui.QAction) if a.objectName() == action_name]
            if actions and all(a.isEnabled() for a in actions):
                return True
            time.sleep(0.02)
        return False

    def ctrl(self, doc, key):
        """Ctrl+<key> sent to the 3D view widget (undo = Z, redo = Y)."""
        FoamGui = self.FoamGui
        try:
            view = FoamGui.getDocument(doc.Name).ActiveView
            target = view.graphicsView() if hasattr(view, "graphicsView") else self.window
        except Exception:
            target = self.window
        self.settle()
        self.wait_action_enabled("Std_Undo" if key == self.Q.Key_Z else "Std_Redo")
        how = self.activate()
        target.setFocus()
        self.QtTest.QTest.keyClick(target, key, self.Q.ControlModifier)
        self.pump(200)
        self.settle()
        return how

    def activate(self):
        """BUG-2622: Ctrl+Z / Ctrl+Y are window shortcuts, and Qt matches a window shortcut only while its window is
        the application's active window. When another application took the foreground during a run (other GUI
        sessions on the machine), the key reached the view, no shortcut matched and nothing was undone. Make the
        main window active before a shortcut key: through the desktop when it allows, otherwise in Qt alone (the
        key is a synthetic event, so Qt's own active window is what decides). Returns how it became active."""
        window = self.window
        if window.isActiveWindow():
            return "active"
        window.raise_()
        window.activateWindow()
        if self.QtTest.QTest.qWaitForWindowActive(window, 1000):
            return "activated"
        self.QtWidgets.QApplication.setActiveWindow(window)
        self.pump(50)
        return "qt-active" if window.isActiveWindow() else "not active"
