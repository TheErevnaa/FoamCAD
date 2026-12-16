# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI check (BUG-4584): status bar More > Box selects what a drag encloses, also when another window of the
document was active, and the menu says what Box, Lasso and Paint do.

A 20 mm box in the isometric view; real Qt mouse input (QTest) on the 3D canvas:

* control: with the 3D view active, More > Box, then a drag around the box selects it (the whole box, enclosed);
* with the document's spreadsheet the active window (the case a box drag found nothing in), More > Box brings the
  3D view forward and the same drag selects it;
* the More menu's Box, Lasso and Paint entries say how they are used.

Screenshots go to P24_CHECK_EVIDENCE/d1_box_select.

    python Distribution/gui_evidence.py --script Test/d1_box_select_gui_check.py
"""
import os
import tempfile
import time
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()) / "d1_box_select"
OUT.mkdir(parents=True, exist_ok=True)


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)


def pump(seconds, until=None):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        QtWidgets.QApplication.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.005)
    return until is None


def view3d(doc):
    views = [v for v in Gui.getDocument(doc.Name).mdiViewsOfType("Gui::View3DInventor")]
    return views[0] if views else None


def active_kind():
    view = Gui.activeView()
    return type(view).__name__ if view is not None else "None"


def corners(view, box):
    """The box's on-screen bounds in the canvas's Qt coordinates, with a margin."""
    canvas = view.graphicsView().viewport()
    ratio = canvas.devicePixelRatioF()
    xs, ys = [], []
    for v in box.Shape.Vertexes:
        x, y = view.getPointOnScreen(v.Point.x, v.Point.y, v.Point.z)
        xs.append(x / ratio)
        ys.append(canvas.height() - (y + 1) / ratio)
    return (QtCore.QPoint(int(min(xs)) - 25, int(min(ys)) - 25), QtCore.QPoint(int(max(xs)) + 25, int(max(ys)) + 25))


def drag(view, box):
    canvas = view.graphicsView().viewport()
    p0, p1 = corners(view, box)
    QtTest.QTest.mousePress(canvas, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, p0)
    pump(0.05)
    for k in range(1, 11):
        QtTest.QTest.mouseMove(canvas, QtCore.QPoint(p0.x() + (p1.x() - p0.x()) * k // 10,
                                                     p0.y() + (p1.y() - p0.y()) * k // 10))
        pump(0.03)
    QtTest.QTest.mouseRelease(canvas, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, p1)
    pump(1.0)


def picked(box):
    subs = set()
    for entry in Gui.Selection.getSelectionEx():
        if entry.Object.Name == box.Name:
            subs |= set(entry.SubElementNames or ()) or {"<whole>"}
    return subs


def more_action(name):
    button = Gui.getMainWindow().findChild(QtWidgets.QToolButton, "FoamCADSelect" + name)
    return button, getattr(button, "_foamcad_overflow_action", None)


def main():
    doc = App.newDocument("D1BoxSelect")
    box = doc.addObject("Part::Box", "Box")
    box.Length = box.Width = box.Height = 20.0
    sheet = doc.addObject("Spreadsheet::Sheet", "Sheet")
    doc.recompute()
    view = view3d(doc)
    Gui.getMainWindow().setFocus()
    view.viewIsometric()
    view.fitAll()
    pump(1.0)
    try:
        button, action = more_action("Box")
        check(button is not None and action is not None, "the status bar has More > Box")
        for name in ("Box", "Lasso", "Paint"):
            _button, entry = more_action(name)
            text = entry.text() if entry is not None else ""
            check(entry is not None and len(text) > len(name) + 10 and "drag" in text.lower(),
                  "More > %s says how it is used (%r)" % (name, text))
        if action is None:
            return

        Gui.Selection.clearSelection()
        action.trigger()
        pump(0.5)
        drag(view, box)
        got = picked(box)
        check(bool(got), "control: with the 3D view active, More > Box and a drag around the box select it (%s)"
              % sorted(got))
        Gui.getMainWindow().grab().save(str(OUT / "box_select_view_active.png"))

        Gui.Selection.clearSelection()
        Gui.getDocument(doc.Name).setEdit(sheet.Name)  # the spreadsheet opens as the active window
        pump(1.5, lambda: active_kind() != "View3DInventorPy")
        before = active_kind()
        check("3D" not in before and "Inventor" not in before,
              "fixture: the document's spreadsheet is the active window (%s)" % before)
        action.trigger()
        pump(0.8)
        after = active_kind()
        check("Inventor" in after, "More > Box brings the document's 3D view forward (%s -> %s)" % (before, after))
        drag(view, box)
        got = picked(box)
        check(bool(got), "with the spreadsheet active before, More > Box and the same drag select the box (%s)"
              % sorted(got))
        Gui.getMainWindow().grab().save(str(OUT / "box_select_after_sheet.png"))
    finally:
        Gui.Selection.clearSelection()
        try:
            Gui.getDocument(doc.Name).resetEdit()
        except Exception:  # noqa: BLE001
            pass
        App.closeDocument(doc.Name)
    print("screenshots: %s" % OUT, flush=True)


if __name__ in ("__main__", "d1_box_select_gui_check") or globals().get("__spec__") is None:
    main()
