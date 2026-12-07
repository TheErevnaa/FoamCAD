"""Live GUI check, BUG-4085: Fill with a box top plus a boss wall picked is refused in words, nothing applied.

Replay R763 (P11b): on tilted K03 with a merged Pad boss (r 8.6, 10 mm), Fill with the top plane and the boss wall
picked and Done was applied silently ('Fill applied') and made a 6-face box of V 36000 (was 26324). This builds the
same body as a turned Part feature, picks the two faces, runs FoamCAD_Fill through its tool panel and presses Done.
Expected: no new object, the body volume unchanged, a refusal in the status line or report; then the wall and cap of
the boss (the real feature) fill to V 24000. Run under Distribution/gui_evidence.py (the session record is the result).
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
    import Part
    from PySide6 import QtWidgets
    from job_wait import resolve, wait_idle

    app = QtWidgets.QApplication.instance()
    window = Gui.getMainWindow()
    V = FoamApp.Vector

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

    doc = FoamApp.newDocument("Bug4085FillGui")
    shape = Part.makeBox(40, 30, 20).fuse(Part.makeCylinder(8.6, 10, V(20, 15, 20))).removeSplitter()
    body = doc.addObject("Part::Feature", "K03")
    body.Shape = shape
    body.Placement = FoamApp.Placement(V(5, 7, 3), FoamApp.Rotation(0, 30, 30))
    doc.recompute()
    Gui.updateGui()
    volume = body.Shape.Volume
    kind = lambda f: type(f.Surface).__name__  # noqa: E731
    top = [i + 1 for i, f in enumerate(body.Shape.Faces) if kind(f) == "Plane" and len(f.Wires) == 2]
    wall = [i + 1 for i, f in enumerate(body.Shape.Faces) if kind(f) == "Cylinder"]
    cap = [i + 1 for i, f in enumerate(body.Shape.Faces)
           if kind(f) == "Plane" and abs(f.Area - 3.141592653589793 * 8.6 ** 2) < 1e-3]
    check(len(top) == 1 and len(wall) == 1 and len(cap) == 1, "fixture faces found", "top %s wall %s cap %s"
          % (top, wall, cap))

    def names():
        return sorted(o.Name for o in doc.Objects)

    def run_fill(faces):
        before, status_before, report_before = names(), len(status), report()
        Gui.Selection.clearSelection()
        for n in faces:
            Gui.Selection.addSelection(doc.Name, "K03", "Face%d" % n)
        settle()
        Gui.runCommand("FoamCAD_Fill")
        settle(30)
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check(dock is not None, "Fill opens its tool panel")
        if dock is not None:
            resolve(dock._foamcad_apply())
        wait_idle()
        settle(30)
        text = report()
        new_report = text[len(report_before):] if text.startswith(report_before[:200]) else text[-1500:]
        new_status = " | ".join(status[status_before:])
        print("status: %s" % new_status[:400])
        print("report: %s" % " ".join(new_report.split())[:600])
        return before, new_status + " " + new_report

    before, said = run_fill(top + wall)
    check(names() == before, "top + wall: no object applied", "%s -> %s" % (before, names()))
    check(abs(body.Shape.Volume - volume) <= 1e-6 * volume, "top + wall: the body is unchanged",
          "V %.1f" % body.Shape.Volume)
    check("refused" in said.lower() and "unchanged" in said.lower(), "top + wall: the refusal is said in words")
    check("Fill applied" not in said, "top + wall: no 'Fill applied'")

    before, said = run_fill(wall + cap)
    made = [o for o in doc.Objects if o.Name not in before and o.isDerivedFrom("Part::Feature")]
    check(bool(made) and abs(made[-1].Shape.Volume - 24000.0) < 1e-3, "wall + cap: the boss fills to V 24000",
          "%s" % [(o.Name, round(o.Shape.Volume, 1)) for o in made])

    FoamApp.closeDocument(doc.Name)
    print("RESULT %d passed, %d failed" % (PASS, FAIL))


main()
