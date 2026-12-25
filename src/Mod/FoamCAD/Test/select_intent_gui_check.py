"""Live GUI check: Design > Edit > Select > Tangent Chain / Coplanar / Same Radius / Holes (BUG-356).

The four buttons opened the Inspect dock with every field hidden and the result not
shown.  Each must now show its result (the selected faces and a count, or a clear
"no match" message) in the Inspect dock and select the faces in the viewport.
Run under Distribution/gui_evidence.py (the session record is the result).
"""
import sys

PASS = FAIL = 0


def check(condition, label, detail=""):
    global PASS, FAIL
    PASS += int(bool(condition))
    FAIL += int(not condition)
    print("[%s] %s %s" % ("PASS" if condition else "FAIL", label, detail))
    sys.stdout.flush()


import time


def main():
    import FoamApp
    import FoamGui as Gui
    from PySide6 import QtGui, QtWidgets

    app = QtWidgets.QApplication.instance()
    window = Gui.getMainWindow()

    def settle(n=15):
        for _ in range(n):
            app.processEvents()

    def inspect_state():
        """(header text, visible tree rows as 'Field=Value') of the Inspect dock."""
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADInspect") or next(
            (d for d in window.findChildren(QtWidgets.QDockWidget) if "Inspect" in d.windowTitle()), None)
        if dock is None or not dock.isVisible():
            return None, []
        header = getattr(dock, "_foamcad_header", None)
        tree = getattr(dock, "_foamcad_tree", None)
        rows = []
        if tree is not None:
            it = QtWidgets.QTreeWidgetItemIterator(tree)
            while it.value():
                item = it.value()
                if not item.isHidden():
                    rows.append("%s=%s" % (item.text(0), item.text(1)))
                it += 1
        return (header.text() if header is not None else ""), rows

    def hide_inspect():
        for d in window.findChildren(QtWidgets.QDockWidget):
            if "Inspect" in d.windowTitle():
                d.hide()
        settle()

    doc = FoamApp.newDocument("SelectIntentGui")
    box = doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 40, 30, 20
    cyl = doc.addObject("Part::Cylinder", "Bore")
    cyl.Radius, cyl.Height = 5, 30
    cyl.Placement.Base = FoamApp.Vector(20, 15, -5)
    cut = doc.addObject("Part::Cut", "Holed")
    cut.Base, cut.Tool = box, cyl
    doc.recompute()
    Gui.updateGui()
    faces = cut.Shape.Faces
    hole = next(i for i, f in enumerate(faces, 1) if f.Surface.__class__.__name__ == "Cylinder")
    plane = next(i for i, f in enumerate(faces, 1) if f.Surface.__class__.__name__ == "Plane")
    print("faces:", len(faces), "hole face", hole, "plane face", plane)

    cases = (
        ("FoamCAD_SelectHoles", hole, "Holes"),
        ("FoamCAD_SelectSameRadius", hole, "Same Radius"),
        ("FoamCAD_SelectCoplanar", plane, "Coplanar"),
        ("FoamCAD_SelectTangent", plane, "Tangent Chain"),
        # no match: a planar seed has no cylindrical radius to match
        ("FoamCAD_SelectSameRadius", plane, "Same Radius (planar seed)"),
    )
    last_header = None
    for command, seed, label in cases:
        hide_inspect()
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, "Holed", "Face%d" % seed)
        settle()
        started = time.perf_counter()
        Gui.runCommand(command)
        # PLAN-019 P3: the select command reports from a job; wait (10 s at most) for this command's own result
        # in the Inspect dock instead of reading the previous command's late one.
        from PySide6 import QtTest
        for _ in range(500):
            settle(5)
            header, rows = inspect_state()
            if header is not None and header != last_header:
                break
            QtTest.QTest.qWait(20)
        arrived = time.perf_counter() - started
        settle(30)
        header, rows = inspect_state()
        last_header = header
        print("[%s] header=%r rows=%r" % (label, header, rows[:12]))
        check(header is not None, "%s opens the Inspect dock (its result shown %.2f s after the command)"
              % (label, arrived))
        check(header is not None and arrived <= 1.0,
              "%s: the result reaches the Inspect dock within 1.0 s (%.2f s)" % (label, arrived))
        check(bool(rows), "%s: Inspect shows visible rows (not every field hidden)" % label)
        text = " ".join(rows) + " " + (header or "")
        check(" selected" in (header or "") or "No match" in (header or ""),
              "%s: header states the count or a no-match message" % label)
        if label in ("Holes", "Same Radius"):
            check("No match" not in (header or ""), "%s on a hole seed is a match, not 'No match'" % label)
        if "planar seed" in label:
            check("No match" in (header or ""), "%s: says No match" % label)
        selected = [n for e in Gui.Selection.getSelectionEx() for n in e.SubElementNames]
        print("[%s] viewport selection: %s" % (label, selected))
        if "planar seed" not in label:
            check(len(selected) >= 1, "%s: faces are selected in the viewport" % label)
        if label == "Holes":
            check("Face%d" % hole in selected, "Holes selects the bore face")
    FoamApp.closeDocument(doc.Name)

    # BUG-355: File > Export leaves no Options dock after a cancelled file dialog, and
    # File > Revert is disabled for a never-saved document.
    import os
    import tempfile

    scratch = FoamApp.newDocument("RevertExportGui")
    scratch.addObject("Part::Box", "B")
    scratch.recompute()
    Gui.updateGui()
    settle()
    command = Gui.Command.get("FoamCAD_Revert")
    check(command is not None and "FoamCAD_Revert" in Gui.listCommands(), "FoamCAD_Revert command is registered")
    if command is not None:
        resources = command.getInfo() if hasattr(command, "getInfo") else {}
        print("revert info:", resources)
        check(not command.isActive(), "Revert is disabled on a never-saved document")
        check("saved" in str(resources.get("toolTip", resources)), "Revert tooltip explains it needs a saved file")
        scratch.saveAs(os.path.join(tempfile.mkdtemp(), "r.FCStd"))
        settle()
        Gui.updateGui()
        check(command.isActive(), "Revert is enabled once the document has a file")

    from Gui import options_host  # noqa: PLC0415
    real = QtWidgets.QFileDialog.getSaveFileName
    # BUG-4915: the test machines set FOAMCAD_MCP_INPUT=1, with which FoamCAD opens Qt's own file dialog and never
    # calls the static QFileDialog function replaced below (as BUG-4901). It is read at each dialog.
    os.environ.pop("FOAMCAD_MCP_INPUT", None)
    QtWidgets.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: ("", ""))
    try:
        # a leftover Export dock (as in the audit), then Export with the dialog cancelled
        options_host.show_options("Export", "Export: leftover.step",
                                  (options_host.OptionField("overwrite", "Replace", "bool", False),),
                                  lambda values: None)
        settle()
        check(options_host.active_tool() == "Export", "precondition: an Export Options dock is open")
        Gui.runCommand("FoamCAD_Export")
        settle(30)
        docks = [d for d in window.findChildren(QtWidgets.QDockWidget)
                 if d.objectName() == "FoamCADOptions" and d.isVisible()]
        check(not docks, "cancelled Export dialog leaves no Options dock open (%d)" % len(docks))
    finally:
        QtWidgets.QFileDialog.getSaveFileName = real
    FoamApp.closeDocument(scratch.Name)
    print("RESULT %d passed, %d failed" % (PASS, FAIL))


main()
