# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live-Qt evidence for PLAN-021 lane 3E: Prepare picks and the region checks.

Driven with the registered commands, view picks and real key events:

  P1  (A6-05) CHT Contact opens with nothing selected and shows Fluid and Solid pick boxes; picking
      a face of Fluid then of Solid fills each box with the body, and Return pairs them in one undo step;
  P2  (BUG-2341) Subtract Obstacle opens with nothing selected; Enclosure and Obstacles fill from picks;
  P3  (A6-04) Define Baffle's Faces is a pick box: picking Sheet.Face1 lists it;
  P4  (A6-04) Symmetry Cut "Plane from face": picking the planar face Mid.Face1 (x = 10) and Return
      cuts the fluid at x = 10;
  P5  (A6-06) Find Unassigned shows rows in the FoamCADChecks dock; choosing a row selects its face;
  P6  (A6-07) Validate and Publish: choosing a finding row selects its face;
  P7  no modal dialog opened.

Run:  python Distribution/gui_evidence.py --script Test/prep_picks_gui_check.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402
import FoamGui  # noqa: E402
import Part  # noqa: E402
from job_wait import wait_idle  # noqa: E402
from PySide6 import QtCore, QtTest, QtWidgets  # noqa: E402

Q = QtCore.Qt
_failures = []
_modal_seen = []


def check(condition, description):
    print("  [%s] %s" % ("PASS" if condition else "FAIL", description), flush=True)
    if not condition:
        _failures.append(description)
    return bool(condition)


def settle(seconds=0.5):
    app = QtWidgets.QApplication.instance()
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        modal = app.activeModalWidget()
        if modal is not None:
            _modal_seen.append(modal.windowTitle())
        time.sleep(0.02)
    wait_idle()


def view_picks():
    return sorted("%s.%s" % (s.ObjectName, sub) if sub else s.ObjectName
                  for s in FoamGui.Selection.getSelectionEx() for sub in (s.SubElementNames or ("",)))


def form(tool):
    for dock in FoamGui.getMainWindow().findChildren(QtWidgets.QDockWidget, "FoamCADOptions"):
        if dock.isVisible() and getattr(dock, "_foamcad_tool_id", "") == tool:
            return dock
    return None


def box_text(dock, name):
    box = dock.findChild(QtWidgets.QLineEdit, "FoamCADPickBox_" + name) if dock is not None else None
    return None if box is None else str(box.text())


def start(command, tool):
    FoamGui.runCommand(command, 0)
    settle(0.8)
    return form(tool)


def arm(dock, name):
    """2B (options_host.first_pick_field): a form opened on a selection arms no pick field, so a person clicks
    the field's pick button first, as here."""
    tools = dock._foamcad_fields[name][1]
    button = getattr(tools, "_foamcad_pick", None)
    if button is not None and not button.isChecked():
        button.click()
        settle(0.3)


def pick(doc, name, sub=""):
    FoamGui.Selection.addSelection(doc.Name, name, sub)
    settle(0.4)


def commit(dock):
    """Return in the form's first typed field (a spin box or an editable line)."""
    for widget, _units in dock._foamcad_fields.values():
        if isinstance(widget, QtWidgets.QAbstractSpinBox) or (
                isinstance(widget, QtWidgets.QLineEdit) and not widget.isReadOnly()):
            widget.setFocus()
            QtTest.QTest.keyClick(widget, Q.Key_Return)
            settle(2.0)
            return True
    return False


def escape(dock):
    # PLAN-021 2B: one Esc closes one layer (picking, a typed edit, a pending value, then the tool).
    # As a person does it: the key goes to a field of the form (a key sent to the dock frame reaches no handler).
    def alive():
        try:
            return dock is not None and dock.isVisible()
        except RuntimeError:  # the form was replaced and deleted
            return False

    for _layer in range(4):
        if not alive():
            break
        fields = [w for w, _u in dock._foamcad_fields.values() if not isinstance(w, QtWidgets.QComboBox)]
        target = fields[0] if fields else dock
        target.setFocus()
        QtTest.QTest.keyClick(target, Q.Key_Escape)
        settle(0.3)
    if alive():
        print("  [INFO] the form is still open after 4 Esc: %r" % getattr(dock, "_foamcad_tool_id", ""), flush=True)


def feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def main():
    vec = FoamApp.Vector
    doc = FoamApp.newDocument("PrepPicks")
    feature(doc, "Fluid", Part.makeBox(20, 10, 10))
    feature(doc, "Solid", Part.makeBox(10, 10, 10, vec(20, 0, 0)))
    feature(doc, "Rock", Part.makeBox(2, 2, 2, vec(4, 4, 4)))
    feature(doc, "Sheet", Part.makePlane(5, 5, vec(2, 2, 5)))
    feature(doc, "Mid", Part.makePlane(10, 10, vec(10, 0, 0), vec(1, 0, 0)))
    doc.recompute()
    settle(0.3)

    # P1 CHT Contact
    FoamGui.Selection.clearSelection()
    dock = start("FoamCAD_ChtSplit", "CHT Contact")
    check(dock is not None, "P1 CHT Contact opens with nothing selected")
    if dock is not None:
        check(box_text(dock, "fluid") == "" and box_text(dock, "solid") == "", "P1 Fluid and Solid pick boxes, empty")
        pick(doc, "Fluid", "Face1")
        pick(doc, "Solid", "Face2")
        check((box_text(dock, "fluid"), box_text(dock, "solid")) == ("Fluid", "Solid"),
              "P1 a face pick fills its role box with the whole body: %r %r"
              % (box_text(dock, "fluid"), box_text(dock, "solid")))
        undo = doc.UndoCount
        commit(dock)
        check(doc.UndoCount == undo + 1, "P1 Return pairs them in one undo step (%d -> %d)" % (undo, doc.UndoCount))
        escape(form("CHT Contact"))

    # P2 Subtract Obstacle
    FoamGui.Selection.clearSelection()
    dock = start("FoamCAD_SubtractObstacle", "Subtract Obstacle")
    check(dock is not None, "P2 Subtract Obstacle opens with nothing selected")
    if dock is not None:
        pick(doc, "Fluid")
        pick(doc, "Rock")
        check((box_text(dock, "enclosure"), box_text(dock, "obstacles")) == ("Fluid", "Rock"),
              "P2 Enclosure and Obstacles fill from picks: %r %r"
              % (box_text(dock, "enclosure"), box_text(dock, "obstacles")))
        escape(dock)

    # P3 Define Baffle
    FoamGui.Selection.clearSelection()
    pick(doc, "Sheet")
    dock = start("FoamCAD_BaffleDefine", "Baffle/Membrane")
    check(dock is not None, "P3 Define Baffle opens on the sheet")
    if dock is not None:
        arm(dock, "faces")
        pick(doc, "Sheet", "Face1")
        check("Sheet.Face1" in (box_text(dock, "faces") or ""), "P3 the picked face is listed: %r" % box_text(dock, "faces"))
        escape(dock)

    # P4 Symmetry Cut, plane from a picked face
    FoamGui.Selection.clearSelection()
    pick(doc, "Fluid")
    dock = start("FoamCAD_SymmetryCut", "Symmetry Cut")
    check(dock is not None, "P4 Symmetry Cut opens on the fluid")
    if dock is not None:
        arm(dock, "plane_from")
        pick(doc, "Mid", "Face1")
        check(box_text(dock, "plane_from") == "Mid.Face1", "P4 Plane from face: %r" % box_text(dock, "plane_from"))
        before = {o.Name for o in doc.Objects}
        commit(dock)
        made = [doc.getObject(n) for n in {o.Name for o in doc.Objects} - before]
        boxes = [o.Shape.BoundBox for o in made if hasattr(o, "Shape") and not o.Shape.isNull()]
        check(any(abs(b.XMin - 10.0) < 1e-6 and abs(b.XMax - 20.0) < 1e-6 for b in boxes),
              "P4 the cut is at x = 10: %s" % [(round(b.XMin, 3), round(b.XMax, 3)) for b in boxes])
        escape(form("Symmetry Cut"))

    # P5 region checks as an issue list
    from Gui.commands import invoke

    doc2 = FoamApp.newDocument("PrepChecks")
    feature(doc2, "Box", Part.makeBox(10, 10, 10))
    doc2.recompute()
    invoke("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=["Box.Face1"])
    settle(0.6)
    FoamGui.runCommand("FoamCAD_FindUnassigned", 0)
    settle(1.5)
    checks = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADChecks")
    rows = checks.findChild(QtWidgets.QListWidget, "FoamCADIssueRows") if checks is not None else None
    check(rows is not None and rows.count() == 5, "P5 Find Unassigned lists 5 faces as rows: %s"
          % (rows.count() if rows is not None else None))
    if rows is not None and rows.count():
        rows.setCurrentRow(1)
        settle(0.4)
        check(len(view_picks()) == 1 and view_picks()[0] in rows.item(1).text(),
              "P5 choosing a row selects its face: %s / %r" % (view_picks(), rows.item(1).text()))

    # P6 publish findings
    from Gui import panel_publish

    pub = panel_publish.show_publish_panel()
    panel_publish.validate_package(pub)
    settle(3.0)
    table = pub._foamcad_findings
    entities = [str(table.item(i, 1).text()) for i in range(table.rowCount())]
    face_rows = [i for i, e in enumerate(entities) if ".Face" in e]
    check(bool(face_rows), "P6 the gate lists face findings: %s" % entities[:6])
    if face_rows:
        FoamGui.Selection.clearSelection()
        table.selectRow(face_rows[0])
        settle(0.4)
        want = entities[face_rows[0]].split("#", 1)[-1]
        check(view_picks() == [want], "P6 choosing a finding row selects %s: %s" % (want, view_picks()))

    check(not _modal_seen, "P7 no modal dialog opened: %s" % sorted(set(_modal_seen)))
    for name in (doc2.Name, doc.Name):
        FoamApp.closeDocument(name)
    print()
    print("PREP PICKS GUI CHECK: %s" % ("FAILED (%d)" % len(_failures) if _failures else "ALL CHECKS PASSED"))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    _code = main()
    if __name__ == "__main__":
        raise SystemExit(_code)
