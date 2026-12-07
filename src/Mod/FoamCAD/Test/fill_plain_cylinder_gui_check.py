"""Live GUI check: Fill Round / Fill Holes with a plain cylinder side selected must not crash.

Fix round 4 (ribbon audit): Design > Edit > Fill > Fill Round with Cyl.Face1 of a Part
cylinder killed FoamCAD.exe (0xC0000374); Fill Holes left an empty `FillHole` object and
raised an access violation.  Drives FoamCAD_FillRound / FoamCAD_FillHole through the GUI
command layer; the process surviving to write the session record is itself the first
assertion.  Run under Distribution/gui_evidence.py (the session record is the result).
"""
import sys

PASS = FAIL = 0


def check(condition, label, detail=""):
    global PASS, FAIL
    PASS += int(bool(condition))
    FAIL += int(not condition)
    print("[%s] %s %s" % ("PASS" if condition else "FAIL", label, detail))
    sys.stdout.flush()


def main():
    import FoamApp
    import FoamGui as Gui
    from PySide6 import QtWidgets
    from job_wait import resolve, wait_idle

    app = QtWidgets.QApplication.instance()
    window = Gui.getMainWindow()

    def settle(n=10):
        for _ in range(n):
            app.processEvents()

    status = []
    window.statusBar().messageChanged.connect(lambda m: status.append(m) if m else None)

    def report():
        for dock in window.findChildren(QtWidgets.QDockWidget):
            if dock.objectName() == "Report view":
                for cls in (QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit):
                    w = dock.findChild(cls)
                    if w is not None:
                        return w.toPlainText()
        return ""

    doc = FoamApp.newDocument("FillPlainCylGui")
    cyl = doc.addObject("Part::Cylinder", "Cyl")
    cyl.Radius, cyl.Height = 5, 20
    doc.recompute()
    Gui.updateGui()

    def names():
        return sorted(o.Name for o in doc.Objects)

    for command, word in (("FoamCAD_FillRound", "round"), ("FoamCAD_FillHole", "Fill")):
        before, status_before, report_before = names(), len(status), report()
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, "Cyl", "Face1")
        settle()
        Gui.runCommand(command)
        settle(30)
        # The tool opens its panel and previews first; Apply (Done) is the
        # commit boundary, and the refusal is reported only then.
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check(dock is not None, "%s opens its tool panel" % command)
        if dock is not None:
            resolve(dock._foamcad_apply())
        wait_idle()
        settle(30)
        new_report = report()[len(report_before):] if report().startswith(report_before[:200]) else report()[-1500:]
        new_status = " | ".join(status[status_before:])
        print("[%s] status: %s" % (command, new_status[:300]))
        print("[%s] report: %s" % (command, " ".join(new_report.split())[:500]))
        check(True, "%s with Cyl.Face1: process survived" % command)
        check(names() == before, "%s leaves no object behind" % command, "%s -> %s" % (before, names()))
        check("Cyl" in new_status or "Face1" in new_status or "round" in new_status.lower()
              or "Face1" in new_report or "round" in new_report.lower(),
              "%s reports a refusal naming the face / round" % command)
        check("access violation" not in new_report.lower() and "unknown opcode" not in new_report.lower(),
              "%s: no access violation / interpreter error in the report" % command)
        doc.recompute()
        check(not [o.Name for o in doc.Objects if "Invalid" in o.State], "%s: nothing invalid after recompute" % command)

    # the session is still sane afterwards
    box = doc.addObject("Part::Box", "Box")
    doc.recompute()
    check(abs(box.Shape.Volume - 1000.0) < 1e-6, "the interpreter and document still work afterwards")
    FoamApp.closeDocument(doc.Name)
    print("RESULT %d passed, %d failed" % (PASS, FAIL))


main()
