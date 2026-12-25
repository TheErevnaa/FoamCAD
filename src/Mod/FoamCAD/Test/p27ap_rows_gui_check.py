# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AP, live GUI rows: the step-6 replays of P13b repeated through real input (Qt mouse and key
events on the ribbon, the 3D view, the in-place value boxes and the Options dock).

- R708 BUG-3603: M5 copy, Sketch002 (circle d15, fully constrained), Radius, click the circle, type 18, Enter ->
  "would be over-constrained", never "Invalid constraint index", and no radius or undo step is left behind.
- R717 BUG-3587/4105: M5 copy, Sketch002, Line, click, Length 0 + Enter twice -> "The length of a line can't be 0."
  and no zero-length line or undo step.
- R710 BUG-3658: M5 copy, New Drawing Sheet -> no "Stainless steel Mat.No. 1.4301" on the empty sheet.
- R727 BUG-3686/3687: A1 copy, AsmL2 + the BodyLink plate top face, Project Curve, Done -> a curve on the plate
  (z 8), one undo step, no "No object named 'Chamfer'".
- R759 BUG-3613: M6_bracket copy, Pad's Sketch, double-click the 100 mm label, 110, Enter, Leave Sketch, Ctrl+Z ->
  one undo step for the edit; after Ctrl+Z the dimension and the body are back at 100 and the view shows the body.
- BUG-4109: open the Move panel on a face -> no hang file and no event-loop gap near the hang threshold.

AP_ROWS=R708,R717 runs a subset. Run: python Distribution/gui_evidence.py --script Test/p27ap_rows_gui_check.py
"""
import glob
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PLAN = Path(r"N:\FoamCAD\Plan\artifacts\plan-026-20261123\sessions")
M5 = PLAN / "w1-M5" / "M5.foamcad"
M6 = PLAN / "w1-M6" / "M6_bracket.foamcad"
A1_SET = PLAN / "w2-grid-final-a"
ROWS = [r for r in os.environ.get("AP_ROWS", "R708,R717,R710,R727,R759,B4109").split(",") if r]

failed, passed = [], []


def check(label, ok, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)
    (passed if ok else failed).append(label)
    return ok


def settle(ms=500):
    QtTest.QTest.qWait(ms)


def mw():
    return FoamGui.getMainWindow()


def said():
    """Every text the person could read: FoamCAD's Notices, the notification area and the report view."""
    from Gui import notices

    parts = [n.text for n in notices.NOTICES.entries()]
    for tree in mw().findChildren(QtWidgets.QTreeWidget):
        if "otification" in tree.metaObject().className() or "otification" in (tree.objectName() or ""):
            it = QtWidgets.QTreeWidgetItemIterator(tree)
            while it.value():
                parts.append(" ".join(it.value().text(c) for c in range(tree.columnCount())))
                it += 1
    for edit in mw().findChildren(QtWidgets.QTextEdit):
        if edit.objectName() == "Report view":
            parts.append(edit.toPlainText())
    return "\n".join(parts)


def open_copy(sources, main):
    folder = Path(tempfile.mkdtemp(prefix="p27ap-"))
    for source in sources:
        shutil.copy2(source, folder / Path(source).name)
    doc = FoamApp.openDocument(str(folder / main))
    FoamGui.setActiveDocument(doc.Name)
    settle(1500)
    return doc


def close(doc):
    try:
        gdoc = FoamGui.getDocument(doc.Name)
        if gdoc.getInEdit() is not None:
            gdoc.resetEdit()
        settle(300)
    except Exception:  # noqa: BLE001
        pass
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    settle(500)


# ---- input -------------------------------------------------------------------------------------------------------
def viewport():
    sub = mw().findChild(QtWidgets.QMdiArea).currentSubWindow()
    gv = sub.findChild(QtWidgets.QGraphicsView) if sub is not None else None
    return (gv, gv.viewport()) if gv is not None else (None, None)


def to_qt(world):
    _gv, vp = viewport()
    x, y = FoamGui.ActiveDocument.ActiveView.getPointOnScreen(float(world[0]), float(world[1]), float(world[2]))
    return QtCore.QPoint(round(x / vp.devicePixelRatioF()), round(vp.height() - (y + 1) / vp.devicePixelRatioF()))


def mouse(kind, pos, button=QtCore.Qt.LeftButton, modifiers=QtCore.Qt.NoModifier):
    _gv, vp = viewport()
    buttons = QtCore.Qt.NoButton if kind in (QtCore.QEvent.MouseMove, QtCore.QEvent.MouseButtonRelease) else button
    event = QtGui.QMouseEvent(kind, QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos)),
                              QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseMove else button, buttons, modifiers)
    QtWidgets.QApplication.sendEvent(vp, event)


def hover(pos, modifiers=QtCore.Qt.NoModifier):
    mouse(QtCore.QEvent.MouseMove, pos, modifiers=modifiers)
    settle(60)


def click(pos, modifiers=QtCore.Qt.NoModifier, double=False):
    hover(pos, modifiers)
    mouse(QtCore.QEvent.MouseButtonPress, pos, modifiers=modifiers)
    mouse(QtCore.QEvent.MouseButtonRelease, pos, modifiers=modifiers)
    if double:
        mouse(QtCore.QEvent.MouseButtonDblClick, pos, modifiers=modifiers)
        mouse(QtCore.QEvent.MouseButtonRelease, pos, modifiers=modifiers)
    settle(400)


def ribbon(action):
    """Click the ribbon button of *action*, first clicking its tab when the button is hidden."""
    from Gui import ribbon_spec  # noqa: PLC0415

    tabs = [tab.label for tab in ribbon_spec.RIBBON_SPEC for group in tab.groups for b in group.buttons
            if b.action == action or any(e.action == action for e in b.menu)]
    name = "FoamCADRibbon_" + action.replace(":", "_")

    def shown():  # one action can have several buttons (BUG-3202); the one on the tab in front
        return next((b for b in mw().findChildren(QtWidgets.QToolButton, name) if b.isVisible()), None)

    for tab in [None] + tabs:
        if shown() is not None:
            break
        for bar in mw().findChildren(QtWidgets.QTabBar):
            index = next((i for i in range(bar.count()) if bar.tabText(i).replace("&", "") == tab), -1)
            if index >= 0 and bar.isVisible():
                QtTest.QTest.mouseClick(bar, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, bar.tabRect(index).center())
                settle(500)
                break
    button = shown()
    if button is None:
        print("  ribbon: no visible %s (%d buttons, tabs %s)" % (
            name, len(mw().findChildren(QtWidgets.QToolButton, name)), tabs), flush=True)
        return False
    QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                            QtCore.QPoint(button.width() // 2, button.height() // 3))
    settle(800)
    return True


def in_place_box(wait_ms=3000):
    end = time.monotonic() + wait_ms / 1000.0
    while time.monotonic() < end:
        boxes = [b for b in mw().findChildren(QtWidgets.QAbstractSpinBox, "SketcherInPlaceDatum") if b.isVisible()]
        if boxes:
            return boxes[0]
        settle(100)
    return None


def type_into(widget, text):
    widget.setFocus()
    QtTest.QTest.keyClick(widget, QtCore.Qt.Key_A, QtCore.Qt.ControlModifier)
    QtTest.QTest.keyClicks(widget, text)
    settle(150)
    QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Return)
    settle(800)


def esc(times=3):
    _gv, vp = viewport()
    for _ in range(times):
        if vp is not None:
            QtTest.QTest.keyClick(vp, QtCore.Qt.Key_Escape)
        settle(300)


def world(sketch, x, y):
    return sketch.getGlobalPlacement().multVec(FoamApp.Vector(x, y, 0))


# ---- rows --------------------------------------------------------------------------------------------------------
def r708():
    doc = open_copy([M5], "M5.foamcad")
    try:
        sketch = doc.getObject("Sketch002")
        FoamGui.ActiveDocument.setEdit(sketch.Name)
        settle(1500)
        circle = sketch.Geometry[0]
        n0, u0, text0 = len(sketch.Constraints), doc.UndoCount, len(said())
        check("R708 fixture: Sketch002 is a fully constrained circle", sketch.solve() == 0 and "Circle" in
              type(circle).__name__, "%d constraints, %s" % (n0, type(circle).__name__))
        check("R708: the ribbon Radius tool is clicked", ribbon("Sketcher_ConstrainRadius"))
        rim = world(sketch, circle.Center.x + circle.Radius, circle.Center.y)
        click(to_qt(rim))
        box = in_place_box()
        check("R708: clicking the circle opens the in-place value box", box is not None)
        if box is not None:
            type_into(box, "18")
        settle(1000)
        new = said()[text0:]
        check("R708 BUG-3603: the refusal says the sketch would be over-constrained",
              "over-constrained" in new, new[-400:])
        check("R708 BUG-3603: no 'Invalid constraint index'", "Invalid constraint index" not in new, new[-400:])
        check("R708: the refused radius is not kept (%d -> %d constraints)" % (n0, len(sketch.Constraints)),
              len(sketch.Constraints) == n0)
        check("R708: the circle keeps d15 (r %.3f)" % sketch.Geometry[0].Radius,
              abs(sketch.Geometry[0].Radius - 7.5) < 1e-6)
        check("R708: no undo step for the refused value (%d -> %d, %s)" % (u0, doc.UndoCount, doc.UndoNames[:3]),
              doc.UndoCount == u0)
        esc()
    finally:
        close(doc)


def r717():
    doc = open_copy([M5], "M5.foamcad")
    try:
        sketch = doc.getObject("Sketch002")
        FoamGui.ActiveDocument.setEdit(sketch.Name)
        settle(1500)
        g0, u0, text0 = len(sketch.Geometry), doc.UndoCount, len(said())
        check("R717: the ribbon Line tool is clicked", ribbon("Sketcher_CreatePolyline"))
        start = to_qt(world(sketch, 30.0, 30.0))
        hover(start + QtCore.QPoint(5, 5))
        click(start)
        hover(start + QtCore.QPoint(40, -20))
        hover(start + QtCore.QPoint(60, -30))
        settle(800)
        length = next((b for b in mw().findChildren(QtWidgets.QLineEdit)
                       if b.objectName().startswith("FoamCADSketchValue") and b.isVisible()
                       and "length" in b.accessibleName().lower()), None)
        check("R717: the Options dock shows the Length box", length is not None,
              str([b.accessibleName() for b in mw().findChildren(QtWidgets.QLineEdit)
                   if b.objectName().startswith("FoamCADSketchValue")]))
        if length is not None:
            QtTest.QTest.mouseClick(length, QtCore.Qt.LeftButton)
            type_into(length, "0")
            if length.isVisible():
                QtTest.QTest.keyClick(length, QtCore.Qt.Key_Return)
            settle(1200)
        new = said()[text0:]
        bar = mw().statusBar().currentMessage() if mw().statusBar() else ""
        check("R717 BUG-3587: the zero length is refused with a message", "can't be 0" in new, new[-300:] or bar)
        esc()
        settle(800)
        lines = [g for g in sketch.Geometry[g0:] if hasattr(g, "length")]
        check("R717 BUG-4105: no zero-length line was added (%d -> %d geometries)" % (g0, len(sketch.Geometry)),
              not any(g.length() < 1e-7 for g in lines), str([round(g.length(), 6) for g in lines]))
        check("R717 BUG-4105: no undo step (%d -> %d, %s)" % (u0, doc.UndoCount, doc.UndoNames[:3]),
              doc.UndoCount == u0)
    finally:
        close(doc)


def r710():
    doc = open_copy([M5], "M5.foamcad")
    try:
        before = {o.Name for o in doc.Objects}
        check("R710: the ribbon New Drawing Sheet is clicked", ribbon("FoamCAD_DrawingNewSheet"))
        done = next((b for b in mw().findChildren(QtWidgets.QPushButton) if b.isVisible()
                     and b.text().replace("&", "") == "Done"), None)
        check("R710: the New Drawing Sheet panel has Done", done is not None)
        if done is not None:
            QtTest.QTest.mouseClick(done, QtCore.Qt.LeftButton)
        end = time.monotonic() + 30
        pages = []
        while time.monotonic() < end and not pages:
            settle(300)
            pages = [o for o in doc.Objects if o.Name not in before and o.TypeId == "TechDraw::DrawPage"]
        check("R710: a sheet was made", bool(pages))
        if pages:
            settle(2500)
            texts = dict(pages[0].Template.EditableTexts)
            stock = [k for k, v in texts.items() if "Stainless" in str(v)]
            check("R710 BUG-3658: the empty sheet's title block has no 'Stainless steel' text", not stock,
                  "part_material=%r" % texts.get("part_material"))
            check("R710: the title keeps its document name (%r)" % texts.get("title"), bool(texts.get("title")))
    finally:
        close(doc)


def r727():
    doc = open_copy([A1_SET / n for n in ("A1.foamcad", "M5.foamcad", "M6_bracket.foamcad")], "A1.foamcad")
    try:
        import Part

        FoamGui.ActiveDocument.ActiveView.viewTop()
        FoamGui.SendMsgToActiveView("ViewFit")
        settle(1200)
        link = doc.getObject("BodyLink")
        plate = Part.getShape(link, "", needSubElement=False, transform=True).Faces[0]
        check("R727 fixture: BodyLink Face1 is the plate top (z %.3f)" % plate.CenterOfMass.z,
              abs(plate.CenterOfMass.z - 8) < 1e-6)
        view = FoamGui.ActiveDocument.ActiveView
        spot = None
        box = plate.BoundBox
        for fx in (0.75, 0.85, 0.65, 0.9, 0.55):
            for fy in (0.5, 0.3, 0.7, 0.2, 0.8):
                p = FoamApp.Vector(box.XMin + fx * box.XLength, box.YMin + fy * box.YLength, 8)
                if not plate.isInside(p, 1e-6, True):
                    continue
                pos = to_qt(p)
                _gv, vp = viewport()
                info = view.getObjectInfo((pos.x() * vp.devicePixelRatioF(),
                                           (vp.height() - pos.y()) * vp.devicePixelRatioF()))
                if info and info.get("Component") == "Face1" and "M6_bracket" in str(info.get("Document")) \
                        and abs(float(info.get("z", 0)) - 8) < 0.5:
                    spot = pos
                    break
            if spot is not None:
                break
        check("R727: a point of the plate top face is found in the view", spot is not None)
        tree = next(t for t in mw().findChildren(QtWidgets.QTreeWidget) if t.isVisible()
                    and t.findItems("AsmL2", QtCore.Qt.MatchRecursive | QtCore.Qt.MatchExactly))
        item = tree.findItems("AsmL2", QtCore.Qt.MatchRecursive | QtCore.Qt.MatchExactly)[0]
        tree.scrollToItem(item)
        settle(200)
        QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                                tree.visualItemRect(item).center())
        settle(500)
        if spot is not None:
            click(spot, QtCore.Qt.ControlModifier)
        picks = [(s.Object.Document.Name, s.Object.Name, s.SubElementNames) for s in FoamGui.Selection.getSelectionEx()]
        check("R727: AsmL2 and the plate face are picked", len(picks) == 2, str(picks))
        u0, text0, before = doc.UndoCount, len(said()), {o.Name for o in doc.Objects}
        check("R727: the ribbon Project Curve is clicked", ribbon("FoamCAD_CurveProject"))
        settle(1500)
        done = next((b for b in mw().findChildren(QtWidgets.QPushButton) if b.isVisible()
                     and b.text().replace("&", "") == "Done"), None)
        check("R727: the Project Curve panel has Done", done is not None)
        if done is not None:
            QtTest.QTest.mouseClick(done, QtCore.Qt.LeftButton)
        end = time.monotonic() + 60
        made = []
        while time.monotonic() < end and not made:
            settle(400)
            made = [o for o in doc.Objects if o.Name not in before and hasattr(o, "Shape") and o.Shape.Edges
                    and not hasattr(o, "BoundInput")]  # the copy of the bracket the curve is made on
        new = said()[text0:]
        check("R727 BUG-3686/3687: no \"No object named 'Chamfer'\"", "No object named" not in new, new[-300:])
        panel = [w.text() for w in done.window().findChildren(QtWidgets.QLabel) if w.isVisible()] if done is not None and not made else []
        check("R727 BUG-3686/3687: a projected curve was made", bool(made), "%s; panel: %s" % (new[-300:], panel[-12:]))
        if made:
            bb = made[0].Shape.BoundBox
            check("R727: the curve lies on the plate top (z %.3f..%.3f)" % (bb.ZMin, bb.ZMax),
                  abs(bb.ZMin - 8) < 1e-4 and abs(bb.ZMax - 8) < 1e-4)
        check("R727: one undo step (%d -> %d, %s)" % (u0, doc.UndoCount, doc.UndoNames[:2]), doc.UndoCount == u0 + 1)
        esc()
    finally:
        close(doc)


def r759():
    doc = open_copy([M6], "M6_bracket.foamcad")
    try:
        sketch, body, chamfer = doc.getObject("Sketch"), doc.getObject("Body"), doc.getObject("Chamfer")
        index = next(i for i, c in enumerate(sketch.Constraints) if c.Type == "Distance" and abs(c.Value - 100) < 1e-9)
        x0 = body.Shape.BoundBox.XLength
        check("R759 fixture: the body is 100 long (%.3f)" % x0, abs(x0 - 100) < 1e-6)
        FoamGui.ActiveDocument.setEdit(sketch.Name)
        settle(2000)
        u0 = doc.UndoCount
        # find the 100 mm label: the pointer over it preselects "Constraint<index+1>"
        geo = sketch.Geometry[sketch.Constraints[index].First]
        mid = world(sketch, (geo.StartPoint.x + geo.EndPoint.x) / 2, (geo.StartPoint.y + geo.EndPoint.y) / 2)
        centre, spot, want = to_qt(mid), None, "Constraint%d" % (index + 1)
        for radius in range(0, 120, 6):
            for dx in range(-radius, radius + 1, 6):
                for dy in (-radius, radius) if abs(dx) != radius else range(-radius, radius + 1, 6):
                    pos = centre + QtCore.QPoint(dx, dy)
                    hover(pos)
                    pre = FoamGui.Selection.getPreselection()
                    if pre is not None and pre.SubElementNames and pre.SubElementNames[0].endswith(want):
                        spot = pos
                        break
                if spot is not None:
                    break
            if spot is not None:
                break
        check("R759: the 100 mm label is found under the pointer", spot is not None)
        if spot is not None:
            click(spot, double=True)
        box = in_place_box()
        check("R759: double-clicking the label opens its value box", box is not None)
        if box is not None:
            type_into(box, "110")
        check("R759: the dimension is 110 (%.3f)" % sketch.Constraints[index].Value,
              abs(sketch.Constraints[index].Value - 110) < 1e-6)
        check("R759: the ribbon Leave Sketch is clicked", ribbon("Sketcher_LeaveSketch"))
        settle(4000)
        x1 = chamfer.Shape.BoundBox.XLength
        check("R759: after Leave Sketch the body follows 110 (%.3f)" % x1, abs(x1 - 110) < 1e-6)
        check("R759 BUG-3613: the edit is one undo step (%d -> %d, %s)" % (u0, doc.UndoCount, doc.UndoNames[:3]),
              doc.UndoCount == u0 + 1)
        _gv, vp = viewport()
        mw().raise_()  # a shortcut reaches only the active window; other GUIs share this desktop
        mw().activateWindow()
        settle(500)
        vp.setFocus()
        active = QtWidgets.QApplication.activeWindow()
        QtTest.QTest.keyClick(vp, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
        settle(5000)
        check("R759: Ctrl+Z puts the dimension back to 100 (%.3f, active window %s)" % (
            sketch.Constraints[index].Value, type(active).__name__ if active is not None else None),
              abs(sketch.Constraints[index].Value - 100) < 1e-6)
        x2 = chamfer.Shape.BoundBox.XLength
        check("R759: after Ctrl+Z the body is back at 100 (%.3f)" % x2, abs(x2 - 100) < 1e-6)
        shown = [o.Name for o in doc.Objects if o.Visibility and hasattr(o, "Shape") and not o.Shape.isNull()
                 and o.Shape.Solids and not o.isDerivedFrom("Sketcher::SketchObject")]
        tip = FoamGui.ActiveDocument.getObject(body.Tip.Name)
        check("R759 BUG-3613: after Ctrl+Z the view shows the body (%s, tip %s shown %s)"
              % (shown, body.Tip.Name, tip.Visibility), bool(shown) and tip.Visibility and body.ViewObject.Visibility)
        bad = [o.Name for o in doc.Objects if "Invalid" in o.State]
        check("R759: no feature in error after Ctrl+Z (%s)" % bad, not bad)
    finally:
        close(doc)


def b4109():
    doc = open_copy([M6], "M6_bracket.foamcad")
    try:
        from Gui import stall_monitor

        dump_dir = stall_monitor.hang_dump_dir() if hasattr(stall_monitor, "hang_dump_dir") else os.path.join(
            FoamApp.getUserAppDataDir(), "Diagnostics")
        mine = os.path.join(dump_dir, "hang-%d-*.txt" % os.getpid())
        hangs0 = set(glob.glob(mine))
        FoamGui.ActiveDocument.ActiveView.viewIsometric()
        FoamGui.SendMsgToActiveView("ViewFit")
        settle(1000)
        FoamGui.Selection.clearSelection()
        top = doc.getObject("Chamfer").Shape
        face = max(range(len(top.Faces)), key=lambda i: top.Faces[i].Area)
        pos = to_qt(top.Faces[face].CenterOfMass)
        click(pos)
        picked = [s.SubElementNames for s in FoamGui.Selection.getSelectionEx()]
        check("B4109: a face is picked in the view", any(any(n.startswith("Face") for n in s) for s in picked),
              str(picked))
        gaps, last = [], [time.monotonic()]

        def beat():
            now = time.monotonic()
            gaps.append(now - last[0])
            last[0] = now

        timer = QtCore.QTimer()
        timer.timeout.connect(beat)
        timer.start(50)
        started = time.monotonic()
        clicked = ribbon("FoamCAD_MoveFace")
        settle(4000)
        timer.stop()
        check("B4109: the ribbon Move is clicked", clicked)
        dock = mw().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check("B4109: the Move panel is open", dock is not None and dock.isVisible())
        worst = max(gaps or [0.0])
        check("B4109: opening the Move panel kept the GUI thread responsive (longest gap %.2f s)" % worst,
              worst < 2.0, "%d beats in %.1f s" % (len(gaps), time.monotonic() - started))
        new = sorted(set(glob.glob(mine)) - hangs0)
        check("B4109: no hang file was written (%s)" % new, not new)
        esc()
    finally:
        close(doc)


ALL = {"R708": r708, "R717": r717, "R710": r710, "R727": r727, "R759": r759, "B4109": b4109}
for row in ROWS:
    print("=== %s" % row, flush=True)
    try:
        ALL[row]()
    except Exception:  # noqa: BLE001 - a crash in a row is a failed check
        traceback.print_exc()
        check("%s ran to its end" % row, False)
print("P27AP ROWS GUI: %d pass, %d fail%s" % (len(passed), len(failed), (" -- " + "; ".join(failed)) if failed else ""),
      flush=True)
