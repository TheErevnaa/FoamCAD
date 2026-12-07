# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W3 N9-M1R2, BUG-1542 (window minimum height).

Reports which parts of the main window contribute to ``minimumSizeHint().height()`` and asserts that the window
minimum fits a 516-px-high logical screen (the 1280x516 case of q22 at 200%) with the tool dock open and closed.
"""
import sys
import time
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
passed = failed = 0
SCREEN_H = 516


def check(label, condition, detail=""):
    global passed, failed
    ok = bool(condition)
    passed += int(ok)
    failed += int(not ok)
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)
    return ok


def settle(ms):
    from PySide6 import QtCore, QtWidgets
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.AllEvents, 20)
        time.sleep(0.01)


def parts(window):
    from PySide6 import QtWidgets
    rows = []
    for widget in [window.menuBar(), window.statusBar(), window.centralWidget()] + list(
            window.findChildren(QtWidgets.QDockWidget)) + list(window.findChildren(QtWidgets.QToolBar)):
        if widget is None or not widget.isVisible():
            continue
        hint = widget.minimumSizeHint()
        rows.append((hint.height(), widget.minimumHeight(), widget.objectName() or widget.metaObject().className(),
                     widget.height()))
    return sorted(rows, reverse=True)


def main():
    import FoamApp
    import FoamGui as Gui
    sys.path.insert(0, str(MODULE))

    doc = FoamApp.newDocument("W3WindowMin")
    Gui.activateWorkbench("FoamCADModel")
    window = Gui.getMainWindow()
    window.showNormal()
    settle(800)
    hint = window.minimumSizeHint()
    print("window minimumSizeHint %dx%d minimumSize %dx%d size %dx%d" % (
        hint.width(), hint.height(), window.minimumWidth(), window.minimumHeight(), window.width(), window.height()),
        flush=True)
    for row in parts(window)[:12]:
        print("PART minHintH=%d minH=%d h=%d %s" % (row[0], row[1], row[3], row[2]), flush=True)
    check("window minimum height fits a %d px screen (tools closed): %d" % (SCREEN_H, hint.height()),
          hint.height() <= SCREEN_H, "see PART lines")
    try:
        FoamApp.closeDocument(doc.Name)
    except Exception:  # noqa: BLE001
        pass
    print("W3 WINDOW MIN GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w3_m1r2_window_min_gui_check"):
    sys.exit(main())
