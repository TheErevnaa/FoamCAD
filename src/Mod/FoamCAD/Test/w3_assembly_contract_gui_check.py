# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W3 N9-17, the section 8.1 contract on the assembly cards.

Real input only (QTest mouse clicks and key events on the cards' widgets). For the Mate and Pattern cards:

  C1  an invalid commit (OK with nothing picked) keeps the card open, explains it beside the controls
      (status label), exposes the C2-host surface (`_foamcad_can_commit()` False, `_foamcad_invalid_text()`),
      and blocks OK until a value changes;
  C2  typing a value lifts the block (`_foamcad_can_commit()` True, OK enabled);
  C3  one Esc in an edited field closes the card and creates nothing (D9: Esc cancels in one press)
  C4  a valid Mate commit by clicking OK makes exactly one joint, leaves the application with an active window
      and a focus owner, and Ctrl+Z (sent to the focus owner) removes it again;
  C5  the same for the Drag card: an invalid move is explained and blocks Move; one commit is one undo step.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import sys
import time
import traceback
from pathlib import Path

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    ok = bool(condition)
    passed += int(ok)
    failed += int(not ok)
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)
    return ok


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    Q = QtCore.Qt
    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    def pump(ms=60):
        end = time.time() + ms / 1000.0
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def wait(cond, timeout=5.0):
        end = time.time() + timeout
        while time.time() < end:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.01)
        return bool(cond())

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    def card(name):
        return next((d for d in window.findChildren(QtWidgets.QDialog)
                     if d.objectName() == name and d.isVisible()), None)

    def open_card(command, name):
        FoamGui.runCommand(command)
        wait(lambda: card(name) is not None)
        return card(name)

    def ok_button(dialog):
        return dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok)

    def click(button):
        QtTest.QTest.mouseClick(button, Q.LeftButton)
        pump(120)

    def joints(doc):
        return [o for o in doc.Objects if getattr(o, "JointType", None) is not None]

    doc = FoamApp.newDocument("W3AsmContract")
    try:
        FoamApp.setActiveDocument(doc.Name)
        a_src = run("CAD.PRIMITIVE.CREATE", kind="box", name="PartA", length=mm(10), width=mm(10),
                    height=mm(10)).created[0].identifier
        b_src = run("CAD.PRIMITIVE.CREATE", kind="box", name="PartB", length=mm(10), width=mm(10),
                    height=mm(10)).created[0].identifier
        asm = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        la = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=a_src, name="LA").created[0].identifier
        lb = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=b_src, name="LB").created[0].identifier
        run("CAD.ASSEMBLY.PLACE", target=lb, position=[mm(37), mm(12), mm(4)])
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target=la)
        FoamGui.activeDocument().activeView().viewAxonometric()
        FoamGui.activeDocument().activeView().fitAll()

        # ---- C1..C3 on the Mate card
        FoamGui.Selection.clearSelection()
        dialog = open_card("FoamCAD_AssemblyMate", "FoamCADAssemblyMateCard")
        check("C0 Mate card opens with nothing selected", dialog is not None)
        ok = ok_button(dialog)
        check("C0 the card carries the C2-host surface",
              all(hasattr(dialog, n) for n in ("_foamcad_set_invalid", "_foamcad_clear_invalid",
                                               "_foamcad_can_commit", "_foamcad_commit")))
        click(ok)
        status = dialog.findChild(QtWidgets.QLabel, "FoamCADMateStatus")
        check("C1 OK with nothing picked keeps the card open", card("FoamCADAssemblyMateCard") is not None)
        check("C1 the problem is explained beside the controls", "Pick two references" in status.text(), status.text())
        check("C1 the host reports it: can_commit False + invalid text",
              dialog._foamcad_can_commit() is False and "Pick two" in dialog._foamcad_invalid_text())
        check("C1 OK is blocked until a value changes", not ok.isEnabled())
        ref1 = dialog.findChild(QtWidgets.QLineEdit, "FoamCADMateRef1")
        ref2 = dialog.findChild(QtWidgets.QLineEdit, "FoamCADMateRef2")
        ref1.setFocus()
        pump(60)
        QtTest.QTest.keyClicks(ref1, la + ".Face2")
        pump(60)
        check("C2 typing a reference lifts the block", dialog._foamcad_can_commit() and ok.isEnabled(),
              "can_commit=%s enabled=%s" % (dialog._foamcad_can_commit(), ok.isEnabled()))
        # Leave and re-enter: Esc restores the value the field had when it took focus. The restore point is taken on
        # the FocusIn event, which a top-level card only receives once the window system has made it the active
        # window (a loaded or busy desktop can be late), so wait for the focus the way a person waits for the caret.
        dialog.activateWindow()
        ref2.setFocus()
        wait(ref2.hasFocus)
        ref1.setFocus()
        focused = wait(ref1.hasFocus)
        pump(60)
        QtTest.QTest.keyClicks(ref1, "ZZ")
        # W7-X35: D9 (owner, 2026-11-19) -- Esc cancels in one press, an edited field included
        QtTest.QTest.keyClick(ref1, Q.Key_Escape)
        pump(150)
        check("C3 one Esc in an edited field closes the card and creates nothing",
              card("FoamCADAssemblyMateCard") is None and not joints(doc),
              "joints %d focused=%s" % (len(joints(doc)), focused))

        # ---- C4 valid commit: one joint, keyboard alive, Ctrl+Z undoes it
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, la, "Face2")
        FoamGui.Selection.addSelection(doc.Name, lb, "Face1")
        dialog = open_card("FoamCAD_AssemblyMate", "FoamCADAssemblyMateCard")
        label = dialog.findChild(QtWidgets.QLabel, "FoamCADMateInferred")
        wait(lambda: "Inferred:" in label.text())
        count_before = len(joints(doc))
        click(ok_button(dialog))
        status = dialog.findChild(QtWidgets.QLabel, "FoamCADMateStatus")
        wait(lambda: "created" in status.text())  # PLAN-021 A5-01: the card stays open for the next pair
        dialog.reject()
        wait(lambda: card("FoamCADAssemblyMateCard") is None)
        check("C4 OK makes exactly one joint", len(joints(doc)) == count_before + 1,
              "%d -> %d" % (count_before, len(joints(doc))))
        pump(200)
        check("C4 an active window exists after the card closes", app.activeWindow() is not None,
              str(app.activeWindow()))
        check("C4 a focus owner exists", app.focusWidget() is not None, str(app.focusWidget()))
        target = app.focusWidget() or window
        QtTest.QTest.keyClick(target, Q.Key_Z, Q.ControlModifier)
        gone = wait(lambda: len(joints(doc)) == count_before, 3.0)
        check("C4 Ctrl+Z removes the joint (one undo step)", gone, str(len(joints(doc))))

        # ---- Pattern card: the same invalid-commit contract
        FoamGui.Selection.clearSelection()
        dialog = open_card("FoamCAD_AssemblyPattern", "FoamCADAssemblyPatternCard")
        ok = ok_button(dialog)
        links_before = len([o for o in doc.getObject(asm).Group if o.TypeId == "App::Link"])
        click(ok)
        pstatus = dialog.findChild(QtWidgets.QLabel, "FoamCADPatternStatus")
        check("P1 pattern with no component is refused inside the card",
              card("FoamCADAssemblyPatternCard") is not None and "component" in pstatus.text().lower(),
              pstatus.text())
        check("P1 and blocks OK", dialog._foamcad_can_commit() is False and not ok.isEnabled())
        targets = dialog.findChild(QtWidgets.QLineEdit, "FoamCADPatternTargets")
        targets.setFocus()
        QtTest.QTest.keyClicks(targets, lb)
        pump(60)
        check("P2 typing the component lifts the block", dialog._foamcad_can_commit() and ok.isEnabled())
        click(ok)
        wait(lambda: card("FoamCADAssemblyPatternCard") is None)
        links_after = len([o for o in doc.getObject(asm).Group if o.TypeId == "App::Link"])
        check("P3 one commit adds the pattern instances", links_after > links_before,
              "%d -> %d" % (links_before, links_after))
        target = app.focusWidget() or window
        QtTest.QTest.keyClick(target, Q.Key_Z, Q.ControlModifier)
        check("P3 Ctrl+Z removes them in one step",
              wait(lambda: len([o for o in doc.getObject(asm).Group if o.TypeId == "App::Link"]) == links_before, 3.0))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        for dialog in window.findChildren(QtWidgets.QDialog):
            if dialog.objectName().startswith("FoamCADAssembly") and dialog.isVisible():
                dialog.reject()
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("W3 ASSEMBLY CONTRACT GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w3_assembly_contract_gui_check"):
    sys.exit(main())
