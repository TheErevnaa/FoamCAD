# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: Assembly > Replace component… Apply (BUG-2421 A1, PLAN-021 round B).

A person selects an occurrence, opens the Replace card, picks the replacement source and presses Replace.
The card says "Replacing…" and then reports the joints when the operation has ended (it is read from the
Receipt's end, never from a pending Receipt). A refused replace (the source already linked) says so and changes
nothing; a done replace is one undo step and Ctrl+Z restores the old source. Every model change is the real
facade op; results are settled through ``job_wait.resolve``.
"""
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, ("  (%s)" % detail) if detail else ""),
              flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def wait(cond, timeout=8000):
        end = QtCore.QDateTime.currentMSecsSinceEpoch() + timeout
        while QtCore.QDateTime.currentMSecsSinceEpoch() < end:
            app.processEvents()
            if cond():
                return True
            QtCore.QThread.msleep(10)
        return bool(cond())

    def pump(ms=100):
        wait(lambda: False, ms)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    def card(name):
        return next((d for d in window.findChildren(QtWidgets.QDialog)
                     if d.objectName() == name and d.isVisible()), None)

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    def box(name, length=10, width=10, height=10):
        return run("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(length), width=mm(width),
                   height=mm(height)).created[0].identifier

    doc = FoamApp.newDocument("ReplaceApplyGUI")
    try:
        FoamApp.setActiveDocument(doc.Name)
        a_src, b_src, wide = box("PartA"), box("PartB"), box("WidePart", 14, 12, 10)
        asm = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        la = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=a_src, name="LA").created[0].identifier
        lb = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=b_src, name="LB").created[0].identifier
        run("CAD.ASSEMBLY.PLACE", target=lb, position=[mm(30), mm(0), mm(0)])
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target=la)
        _idle(30.0)
        link_b = doc.getObject(lb)
        check("fixture: LB links PartB", link_b.LinkedObject.Name == b_src, link_b.LinkedObject.Name)

        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, lb)
        FoamGui.runCommand("FoamCAD_AssemblyReplace")
        wait(lambda: card("FoamCADAssemblyReplaceCard") is not None)
        dialog = card("FoamCADAssemblyReplaceCard")
        check("Replace component… opens the Replace card", dialog is not None)
        if dialog is None:
            raise RuntimeError("no Replace card")
        target = dialog.findChild(QtWidgets.QComboBox, "FoamCADReplaceTarget")
        source = dialog.findChild(QtWidgets.QComboBox, "FoamCADReplaceSource")
        report = dialog.findChild(QtWidgets.QLabel, "FoamCADReplaceReport")
        ok = dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok)
        check("the card opens on the picked occurrence", target.currentText() == lb, target.currentText())
        texts = []
        real_set = report.setText
        report.setText = lambda text: (texts.append(text), real_set(text))  # the card's Python calls only

        def choose(name):
            index = next(i for i in range(source.count()) if source.itemData(i)[1] == name)
            source.setCurrentIndex(index)
            pump(50)

        # ---- refused: the source already linked ---------------------------------------------------------
        undo_before = doc.UndoCount
        choose(b_src)
        texts.clear()
        ok.click()
        wait(lambda: any("did not complete" in t or "refused" in t for t in texts), 30000)
        _idle(30.0)
        pump(200)
        check("a refused replace says so in the card",
              any("did not complete" in t or "Replace refused" in t for t in texts), " | ".join(texts))
        check("a refused replace changes nothing (link and undo stack)",
              link_b.LinkedObject.Name == b_src and doc.UndoCount == undo_before,
              "%s, undo %d -> %d" % (link_b.LinkedObject.Name, undo_before, doc.UndoCount))

        # ---- applied ------------------------------------------------------------------------------------
        choose(wide)  # a new choice clears the refusal, so Replace commits again
        texts.clear()
        ok.click()
        wait(lambda: any(t.startswith("Kept ") for t in texts), 60000)
        _idle(30.0)
        pump(200)
        check("Replace says 'Replacing…' first, then reports the joints",
              texts[:1] == ["Replacing…"] and any(t.startswith("Kept ") for t in texts[1:]), " | ".join(texts))
        check("the occurrence now links the new source", link_b.LinkedObject.Name == wide,
              link_b.LinkedObject.Name)
        check("the replace is one undo step (%d -> %d)" % (undo_before, doc.UndoCount),
              doc.UndoCount == undo_before + 1)
        check("after the replace the card offers Close, not a second Replace", not ok.isEnabled())
        dialog.reject()
        wait(lambda: card("FoamCADAssemblyReplaceCard") is None)

        # ---- one Ctrl+Z restores ------------------------------------------------------------------------
        FoamGui.runCommand("Std_Undo")
        wait(lambda: link_b.LinkedObject.Name == b_src, 30000)
        _idle(30.0)
        check("one Ctrl+Z restores the old source", link_b.LinkedObject.Name == b_src, link_b.LinkedObject.Name)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        _idle(30.0)
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("REPLACE APPLY GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "assembly_replace_apply_gui_check"):
    sys.exit(main())
