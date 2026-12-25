# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-021 A5-01/A5-02, the Mate card takes picks and previews.

The card opens with nothing selected, slot 1 armed. Picks in the view fill the references in turn
(one by a real mouse click on the viewport), the solved mate previews before anything is committed,
Enter commits one joint and the card stays open for the next pair, one Esc closes the card (D9),
and one Ctrl+Z removes the mate.
"""
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import os
import tempfile
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from Gui import preview as gui_preview
    from foamcad.facade import Quantity

    output = Path(os.environ.get("FOAMCAD_A5_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-assembly_mate_pick_gui_check"))).resolve()
    output.mkdir(parents=True, exist_ok=True)
    passed = failed = 0
    Q = QtCore.Qt

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, ("  (%s)" % detail) if detail else ""), flush=True)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    def pump(ms=60):
        end = QtCore.QDateTime.currentMSecsSinceEpoch() + ms
        while QtCore.QDateTime.currentMSecsSinceEpoch() < end:
            app.processEvents()
            QtCore.QThread.msleep(5)

    def wait(cond, timeout=6000):
        end = QtCore.QDateTime.currentMSecsSinceEpoch() + timeout
        while QtCore.QDateTime.currentMSecsSinceEpoch() < end:
            app.processEvents()
            if cond():
                return True
            QtCore.QThread.msleep(10)
        return bool(cond())

    def card():
        return next((d for d in window.findChildren(QtWidgets.QDialog)
                     if d.objectName() == "FoamCADAssemblyMateCard" and d.isVisible()), None)

    def joints():
        return [o for o in doc.Objects if getattr(o, "JointType", None)]

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    doc = FoamApp.newDocument("A5Mate")
    try:
        FoamApp.setActiveDocument(doc.Name)
        boxes = [run("CAD.PRIMITIVE.CREATE", kind="box", name=n, length=mm(10), width=mm(10), height=mm(10))
                 .created[0].identifier for n in ("PartA", "PartB")]
        asm = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        la = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=boxes[0], name="LA").created[0].identifier
        lb = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=boxes[1], name="LB").created[0].identifier
        run("CAD.ASSEMBLY.PLACE", target=lb, position=[mm(37), mm(12), mm(4)])
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target=la)
        _idle()
        view = FoamGui.activeDocument().activeView()
        view.viewAxonometric()
        view.fitAll()
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, asm)  # the assembly names the target; it is not a reference
        count = len(joints())
        from Gui import options_host as _od1
        _od1.launched(True)  # OD-1: as started by a double click, to go on
        FoamGui.runCommand("FoamCAD_AssemblyMate")
        wait(lambda: card() is not None)
        dialog = card()
        check("Mate opens a non-modal card", dialog is not None and app.activeModalWidget() is None)
        refs = [dialog.findChild(QtWidgets.QLineEdit, "FoamCADMateRef%d" % i) for i in (1, 2)]
        picks = [dialog.findChild(QtWidgets.QPushButton, "FoamCADMatePick%d" % i) for i in (1, 2)]
        status = dialog.findChild(QtWidgets.QLabel, "FoamCADMateStatus")
        check("each reference row has a Pick button", all(p is not None for p in picks))
        check("with no references the first slot is armed", picks[0].isChecked() and not picks[1].isChecked())

        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, la, "Face2")
        pump(100)
        check("a pick fills reference 1 and arms reference 2",
              dialog._foamcad_references()[0].endswith("LA.Face2") and refs[0].text().endswith("/ Face 2")
              and picks[1].isChecked(), refs[0].text())  # BUG-4709: the field shows "<component> / Face 2"

        # Reference 2 by a real click on PartB's -X face (Face1) centre.
        link_b = doc.getObject(lb)
        import Part
        centre = Part.getShape(link_b, "Face1", needSubElement=True).CenterOfMass
        # W6-C3: the card takes room from the view (1425 x 490 px once it opened), so the fit made before it left
        # PartB outside the viewport (its face projected to x 1558) and the click landed on nothing. Fit again, then
        # click by the MCP input_pointer route (input_tools._pointer), which projects the point itself.
        view.fitAll()
        pump(200)
        from Gui import input_tools
        sequence = input_tools._pointer(doc, {"action": "click", "point": [centre.x, centre.y, centre.z]})
        wait(lambda: sequence._done.is_set(), 10000)
        pump(250)
        candidates = sequence.info.get("view_pixels")
        clicked = candidates if refs[1].text() else None
        if not refs[1].text():  # the click missed the face: the programmatic pick keeps the rest measurable
            FoamGui.Selection.addSelection(doc.Name, lb, "Face1")
            pump(100)
        check("a real click in the view fills reference 2", clicked is not None and "LB" in refs[1].text(),
              "%r at %r" % (refs[1].text(), candidates))

        before = link_b.Placement.Base
        overlay = wait(lambda: gui_preview._OVERLAY[0] is not None, 8000)
        dialog.grab().save(str(output / "mate-pick-preview.png"))
        check("the solved mate previews before commit", overlay, str(status.text()))
        check("the preview leaves the model unchanged",
              link_b.Placement.Base.isEqual(before, 1e-9) and len(joints()) == count, str(link_b.Placement.Base))

        ok = dialog.findChild(QtWidgets.QPushButton, "FoamCADCardOk")
        ok.setFocus()
        QtTest.QTest.keyClick(ok, Q.Key_Return)
        wait(lambda: "created" in status.text())
        _idle()
        check("Enter commits exactly one joint", len(joints()) == count + 1, "%d -> %d" % (count, len(joints())))
        check("the card stays open, references cleared, slot 1 armed",
              card() is dialog and not refs[0].text() and not refs[1].text() and picks[0].isChecked(),
              status.text())
        check("the commit removes the preview", gui_preview._OVERLAY[0] is None)

        # BUG-3188 / D9 C10: one Esc closes the card while it is picking too (picking is part of the tool)
        undo = len(doc.UndoNames)
        QtTest.QTest.keyClick(dialog, Q.Key_Escape)
        wait(lambda: card() is None)
        _idle()
        check("one Esc closes the card and commits nothing", card() is None and len(doc.UndoNames) == undo,
              "undo %d -> %d" % (undo, len(doc.UndoNames)))

        # A key sent to a window that is not the active one reaches no shortcut. With another FoamCAD session on
        # the desktop the activation can be elsewhere (PLAN-034 V2: every failure of this row had isActiveWindow
        # False, and the Undo command then removed the mate in one step), so the key is used only when this
        # window is active and the Undo command otherwise.
        window.activateWindow()
        window.raise_()
        by_key = wait(window.isActiveWindow, 2000)
        if by_key:
            QtTest.QTest.keyClick(window, Q.Key_Z, Q.ControlModifier)
        else:
            FoamGui.runCommand("Std_Undo")
        _idle()
        wait(lambda: len(joints()) == count)  # W7-INT3: bounded wait, not a fixed 200 ms pump
        check("one Ctrl+Z removes the mate", len(joints()) == count,
              "%d joints%s" % (len(joints()), "" if by_key else "; window not active, the Undo command was used"))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        dialog = card()
        if dialog is not None:
            dialog.reject()
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("A5 MATE PICK GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "assembly_mate_pick_gui_check"):
    sys.exit(main())
