# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-3637 (PLAN-026 R833), a sketch edit made in the Sketcher's own task
panel that breaks a dependent feature is refused and rolled back when the sketch is left.

M5 (a copy of PLAN-026 w4-draft-M5): Sketch in edit, Constraint5 60 -> 65 as the Insert Length dialog commits it
(one "Modify sketch constraints" command, then the Sketcher's own recompute), then

1. the task panel's Close button (the replay's route: TaskDlgEditSketch::reject, inline recompute), and
2. Leave Sketch through FoamCAD's broker (recompute frozen, then DOC.RECOMPUTE on a worker).

Each must end with Constraint5 back at 60, Revolution and Body valid and rebuilt, no Invalid object in the
document, and the notice "<Sketch> broke 1 dependent object(s): Revolution ...". 3: an edit that breaks nothing
(a closed rectangle padded, its width 20 -> 24) commits and stays.
4 (the replay's real input, BUG-3637 reopened): Edit Sketch, Tasks Constraints list, double-click Constraint5,
type 65 in the Insert Length dialog, OK, Close. The list's double click opened no command, so the edit left no undo
step and the guard could only say "could not be undone"; it must leave one step and be rolled back like 1.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

FIXTURE = _os_bug4533.environ.get("BUG3637_FIXTURE") or r"N:\FoamCAD\Plan\artifacts\plan-026-20261123\sessions\w4-draft-M5\M5.foamcad"


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def notices():
        for name, module in list(sys.modules.items()):
            log = getattr(module, "NOTICES", None)
            if name.endswith("notices") and hasattr(log, "entries"):
                return [n.text for n in log.entries()]
        return []

    def jobs_done(doc_name, limit=120.0):
        in_flight = None
        for name, module in list(sys.modules.items()):
            if name.endswith("job_host") and hasattr(module, "in_flight"):
                in_flight = module.in_flight
        end = time.time() + limit
        while time.time() < end:
            settle(0.3)
            if in_flight is None or not in_flight(doc_name):
                settle(1.0)  # the guard polls every 100 ms, then the rebuild after its undo
                if in_flight is None or not in_flight(doc_name):
                    return True
        return False

    def broken(doc):
        return [o.Name for o in doc.Objects if not o.isValid()]

    def open_copy(folder, tag):
        path = str(folder / ("M5_%s.foamcad" % tag))
        shutil.copy(FIXTURE, path)
        doc = FoamApp.openDocument(path)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        settle(2.0)
        jobs_done(doc.Name)
        return doc

    def type_datum(doc, sketch, index, value):
        """What the Insert Length dialog does on OK: one command around setDatum, then the sketch's own solve."""
        doc.openTransaction("Modify sketch constraints")
        sketch.setDatum(index, FoamApp.Units.Quantity("%g mm" % value))
        doc.commitTransaction()
        sketch.recompute()
        settle(0.5)

    def click_close():
        for button in FoamGui.getMainWindow().findChildren(QtWidgets.QPushButton):
            if button.isVisible() and button.text().replace("&", "") == "Close":
                button.click()
                return True
        return False

    def refused_case(doc, label):
        sketch, revolution, body = doc.getObject("Sketch"), doc.getObject("Revolution"), doc.getObject("Body")
        check("%s: Constraint5 is back at 60 (%s)" % (label, sketch.Constraints[4].Value),
              abs(sketch.Constraints[4].Value - 60.0) < 1e-9)
        check("%s: no Invalid object in the tree (%s)" % (label, broken(doc)), not broken(doc))
        check("%s: Revolution and Body are rebuilt (%s / %s)" % (label, revolution.State, body.State),
              "Touched" not in revolution.State and "Touched" not in body.State)
        check("%s: Body volume is the original (%.3f)" % (label, body.Shape.Volume),
              abs(body.Shape.Volume - start_volume) < 1e-3)
        said = [t for t in notices() if "broke 1 dependent object(s)" in t and "Revolution" in t]
        check("%s: the refusal is shown (%s)" % (label, said[:1]), bool(said))
        check("%s: the edit left no step to undo past the start (undo %d -> %d)" % (label, start_undo, doc.UndoCount),
              doc.UndoCount >= start_undo)

    folder = Path(tempfile.mkdtemp(prefix="foamcad-bug3637-"))
    docs = []
    start_volume = 216304.382
    try:
        # 1. Tasks Close
        doc = open_copy(folder, "close")
        docs.append(doc)
        start_undo = doc.UndoCount
        check("M5 opens valid (%s)" % broken(doc), not broken(doc))
        start_volume = doc.getObject("Body").Shape.Volume
        gui = FoamGui.getDocument(doc.Name)
        gui.setEdit("Sketch")
        settle(1.5)
        type_datum(doc, doc.getObject("Sketch"), 4, 65)
        check("Close: the Sketcher task panel's Close button is found", click_close())
        check("Close: the closing recompute ends", jobs_done(doc.Name))
        check("Close: the sketch is no longer in edit", gui.getInEdit() is None)
        refused_case(doc, "Close")

        # 2. Leave Sketch through the broker
        doc = open_copy(folder, "leave")
        docs.append(doc)
        start_undo = doc.UndoCount
        gui = FoamGui.getDocument(doc.Name)
        gui.setEdit("Sketch")
        settle(1.5)
        type_datum(doc, doc.getObject("Sketch"), 4, 65)
        broker = next(m for n, m in list(sys.modules.items())
                      if n.endswith("native_tasks") and hasattr(m, "run_command"))  # the app's own instance
        broker.run_command("Sketcher_LeaveSketch")
        check("Leave Sketch: the brokered recompute ends", jobs_done(doc.Name))
        check("Leave Sketch: the sketch is no longer in edit", gui.getInEdit() is None)
        refused_case(doc, "Leave Sketch")

        # 4. the real route: Tasks Constraints list double-click, Insert Length dialog, OK, Close
        from PySide6 import QtCore, QtTest  # noqa: PLC0415

        doc = open_copy(folder, "list")
        docs.append(doc)
        start_undo = doc.UndoCount
        gui = FoamGui.getDocument(doc.Name)
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "Sketch")
        FoamGui.runCommand("Sketcher_EditSketch")
        settle(2.0)
        check("list: Edit Sketch puts the sketch in edit", gui.getInEdit() is not None)
        lists = FoamGui.getMainWindow().findChildren(QtWidgets.QListWidget, "listWidgetConstraints")
        if lists and not lists[0].isVisible():  # the replay clicks the Tasks tab and opens Constraints
            dock = lists[0]
            while dock is not None and not isinstance(dock, QtWidgets.QDockWidget):
                dock = dock.parentWidget()
            if dock is not None:
                dock.show()
                dock.raise_()
            parent = lists[0].parentWidget()
            while parent is not None and not lists[0].isVisible():
                if hasattr(parent, "setExpanded") and not parent.isVisible() is False:
                    parent.setExpanded(True)
                parent.show()
                parent = parent.parentWidget()
            settle(0.8)
        print("    constraint lists: %s" % [(w.objectName(), w.isVisible(), w.count()) for w in lists], flush=True)
        check("list: the Constraints list is shown (%d)" % len(lists), bool(lists) and lists[0].isVisible())
        widget = lists[0]
        items = [widget.item(i) for i in range(widget.count())
                 if widget.item(i).text().split(" ")[0] == "Constraint5"]
        check("list: Constraint5 is listed (%s)" % [i.text() for i in items], bool(items))
        widget.scrollToItem(items[0])
        settle(0.3)
        answered = []

        tries = [0]

        def answer():
            dialogs = [w for w in _qt_live.top_level_widgets() if isinstance(w, QtWidgets.QDialog) and w.isVisible()]
            dialog = app.activeModalWidget() or (dialogs[0] if dialogs else None)
            spin = dialog.findChild(QtWidgets.QAbstractSpinBox, "labelEdit") if dialog else None
            if tries[0] % 10 == 0:
                print("    answer try %d: modal %s dialogs %s" % (tries[0], dialog and dialog.objectName(),
                                                                [d.objectName() for d in dialogs]), flush=True)
            if spin is None:
                tries[0] += 1
                if tries[0] < 50:
                    QtCore.QTimer.singleShot(100, answer)
                return
            spin.setFocus()
            spin.selectAll()
            QtTest.QTest.keyClicks(spin, "65 mm")
            box = dialog.findChild(QtWidgets.QDialogButtonBox, "buttonBox")
            answered.append(spin.text())
            box.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).click()

        QtCore.QTimer.singleShot(300, answer)
        rect = widget.visualItemRect(items[0])
        QtTest.QTest.mouseDClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton,
                                 QtCore.Qt.KeyboardModifier.NoModifier, rect.center())
        settle(1.0)
        print("    double-clicked %r at %s; current %r" % (items[0].text(), rect.center(),
                                                         widget.currentItem() and widget.currentItem().text()),
              flush=True)
        if not answered:  # the stock list also opens the dialog on Enter (itemActivated)
            tries[0] = 0
            QtCore.QTimer.singleShot(300, answer)
            widget.setCurrentItem(items[0])
            widget.setFocus()
            QtTest.QTest.keyClick(widget, QtCore.Qt.Key.Key_Return)
            settle(1.0)
            print("    after Enter: answered %s" % answered, flush=True)
        sketch = doc.getObject("Sketch")
        check("list: the Insert Length dialog took the typed value (%s)" % answered, bool(answered))
        check("list: Constraint5 reads 65 before Close (%s)" % sketch.Constraints[4].Value,
              abs(sketch.Constraints[4].Value - 65.0) < 1e-9)
        check("list: the edit is one undo step (undo %d -> %d, %s)" % (start_undo, doc.UndoCount, doc.UndoNames[:1]),
              doc.UndoCount == start_undo + 1)
        check("list: the Close button is found", click_close())
        check("list: the closing recompute ends", jobs_done(doc.Name))
        check("list: the sketch is no longer in edit", gui.getInEdit() is None)
        refused_case(doc, "list")
        bad = [t for t in notices() if "could not be undone" in t]
        check("list: no 'could not be undone' notice (%s)" % bad[:1], not bad)

        # 3. an edit that breaks nothing commits
        import Part  # noqa: PLC0415

        doc = FoamApp.newDocument("Bug3637Valid")
        docs.append(doc)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        body = doc.addObject("PartDesign::Body", "Body")
        sketch = body.newObject("Sketcher::SketchObject", "Sketch")
        sketch.AttachmentSupport = [(doc.getObject("XY_Plane") or body.Origin.OriginFeatures[3], "")]
        sketch.MapMode = "FlatFace"
        V = FoamApp.Vector
        corners = [V(0, 0, 0), V(20, 0, 0), V(20, 10, 0), V(0, 10, 0)]
        for i in range(4):
            sketch.addGeometry(Part.LineSegment(corners[i], corners[(i + 1) % 4]))
        import Sketcher  # noqa: PLC0415

        for i in range(4):
            sketch.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
        sketch.addConstraint(Sketcher.Constraint("Horizontal", 0))
        sketch.addConstraint(Sketcher.Constraint("Horizontal", 2))
        sketch.addConstraint(Sketcher.Constraint("Vertical", 1))
        sketch.addConstraint(Sketcher.Constraint("Vertical", 3))
        width = sketch.addConstraint(Sketcher.Constraint("DistanceX", 0, 1, 0, 2, 20.0))
        pad = body.newObject("PartDesign::Pad", "Pad")
        pad.Profile = sketch
        pad.Length = 5
        doc.recompute()
        settle(1.0)
        check("valid: the padded rectangle builds (%s)" % broken(doc), not broken(doc))
        gui = FoamGui.getDocument(doc.Name)
        gui.setEdit("Sketch")
        settle(1.5)
        type_datum(doc, sketch, width, 24)
        check("valid: the task panel's Close button is found", click_close())
        check("valid: the closing recompute ends", jobs_done(doc.Name))
        check("valid: the width edit stays (%s)" % sketch.Constraints[width].Value,
              abs(sketch.Constraints[width].Value - 24.0) < 1e-9)
        check("valid: the Pad is rebuilt at 24 x 10 x 5 (%.3f)" % pad.Shape.Volume,
              abs(pad.Shape.Volume - 1200.0) < 1e-6 and not broken(doc))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        for d in docs:
            try:
                FoamApp.closeDocument(d.Name)
            except Exception:  # noqa: BLE001 - already closed
                pass
        shutil.rmtree(folder, ignore_errors=True)
    print("BUG-3637 SKETCH CLOSE GUARD GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug3637_sketch_close_guard_gui_check"):
    sys.exit(main())
