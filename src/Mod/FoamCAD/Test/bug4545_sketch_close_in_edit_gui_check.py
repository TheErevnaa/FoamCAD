# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-4545 / BUG-4546, a sketch document closed while the sketch is in edit
with a Sketcher tool armed, the way the B392 soak's leftover states end.

1. App.closeDocument with a tool armed (no resetEdit first): Gui::Document::beforeDelete resets the edit with
   Application::setEditDocument(nullptr); the tool's deactivation solves, and ViewProviderSketch::slotSolverUpdate
   dereferenced the then-null editDocument() (access violation read of 0x1f8, B392 run4 foamcad.log 1462-1470).
2. The document's only 3D view closed with a tool armed: the task dialog's reject() on the view-closed signal reached
   ViewProviderDocumentObject::getActiveView with the Gui document already out of the map.
3. Afterwards no task dialog, edit document or modal message box is left behind (the leftover dialog's selection
   observers were the 234 Selection.cpp access violations), and TempoVis does not try to restore details of the
   closed sketch documents ("Unknown document", BUG-4546).

4. BUG-4549: right after setEdit (before any event is processed, so before the first camera change), the axes
   cross line set never asks for more vertices than its coordinate node holds (numVertices [2, 2] against the
   single default point drove the NVIDIA driver past the array in SoLineSet::GLRender).

Each case is driven for every tool the soak arms, twice. The session's own FoamCAD.log (--log-file) is read back for
"Access violation" and the TempoVis restore errors written during the run.
"""
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _qt_live  # noqa: E402 - BUG-4533: walk top-level widgets through the helper

TOOLS = ("Sketcher_CreatePoint", "Sketcher_Dimension", "Sketcher_ConstrainRadius", "Sketcher_CreateLine")


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtWidgets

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

    # gui_evidence starts FoamCAD with --log-file <path>
    args = list(sys.argv) + list(QtWidgets.QApplication.arguments())
    log_path = next((args[i + 1] for i, a in enumerate(args[:-1]) if a == "--log-file"), "")         or FoamApp.ConfigGet("LoggingFile")
    log_start = 0
    try:
        with open(log_path, "rb") as fh:
            log_start = len(fh.read())
    except OSError:
        log_path = ""
    print("log file: %r from byte %d" % (log_path, log_start), flush=True)

    def new_log():
        if not log_path:
            return ""
        with open(log_path, "rb") as fh:
            return fh.read()[log_start:].decode("utf-8", "replace")

    def modal_boxes():
        return [w for w in _qt_live.top_level_widgets() if isinstance(w, QtWidgets.QMessageBox) and w.isVisible()]

    def cross_counts():
        """(vertices the RootCrossLineSet draws, points RootCrossCoordinate holds), read from the edit root."""
        from pivy import coin
        sets = coin.SoNode.getByName("RootCrossLineSet")
        coords = coin.SoNode.getByName("RootCrossCoordinate")
        if sets is None or coords is None:
            return None
        counts = [int(v) for v in sets.numVertices.getValues()]
        drawn = sum(counts) if counts and counts[0] >= 0 else coords.point.getNum()
        return drawn, coords.point.getNum()

    def sketch_in_edit(name, tool, cross=None):
        V = FoamApp.Vector
        doc = FoamApp.newDocument(name)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        sk = doc.addObject("Sketcher::SketchObject", "Sketch")
        sk.addGeometry(Part.LineSegment(V(-30, -15, 0), V(30, -15, 0)), False)
        sk.addGeometry(Part.LineSegment(V(30, -15, 0), V(30, 15, 0)), False)
        sk.addGeometry(Part.LineSegment(V(30, 15, 0), V(-30, 15, 0)), False)
        sk.addGeometry(Part.LineSegment(V(-30, 15, 0), V(-30, -15, 0)), False)
        sk.addGeometry(Part.Circle(V(0, 0, 0), V(0, 0, 1), 8), False)
        doc.recompute()
        gui = FoamGui.getDocument(doc.Name)
        gui.setEdit(sk.Name)
        if cross is not None:
            cross.append(cross_counts())
        settle(0.8)
        FoamGui.runCommand(tool)
        settle(0.5)
        # a change pending in the armed tool's transaction (what the soak's placing click leaves): the Dimension
        # tool's deactivated() then solves, from inside the edit reset the close starts
        doc.openTransaction("B4545 pending change")
        sk.addGeometry(Part.LineSegment(V(-20, 0, 0), V(20, 0, 0)), False)
        settle(0.3)
        return doc, gui

    def leftovers(label):
        settle(0.5)
        boxes = modal_boxes()
        for box in boxes:
            box.reject()
        check("%s: no modal message box left (%s)" % (label, [b.text()[:80] for b in boxes]), not boxes)
        check("%s: no task dialog left open" % label, not FoamGui.Control.activeDialog())

    try:
        cross = []
        doc, gui = sketch_in_edit("B4549Cross", "Sketcher_CreatePoint", cross)
        check("cross: RootCrossLineSet draws no more vertices than RootCrossCoordinate holds right after setEdit "
              "(drawn, held) = %s" % (cross[0],), cross[0] is not None and cross[0][0] <= cross[0][1])
        gui.resetEdit()
        settle(0.3)
        FoamApp.closeDocument(doc.Name)
        n = 0
        for rnd in range(2):
            for tool in TOOLS:
                n += 1
                # 1. close the document itself while the tool is armed
                doc, gui = sketch_in_edit("B4545Doc%d" % n, tool)
                check("doc %d %s: sketch in edit before the close" % (n, tool), gui.getInEdit() is not None)
                FoamApp.closeDocument(doc.Name)
                leftovers("doc %d %s" % (n, tool))
                # 2. close the document's only 3D view while the tool is armed
                doc, gui = sketch_in_edit("B4545View%d" % n, tool)
                name = doc.Name
                gui.Modified = False  # no save prompt: the close goes straight to the document's deletion
                area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
                sub = area.currentSubWindow() if area else None  # BUG-4945: activeSubWindow is None in an inactive window
                check("view %d %s: the sketch's view is found" % (n, tool), sub is not None)
                if sub is not None:
                    sub.close()
                settle(0.8)
                if name in FoamApp.listDocuments():  # the view closed but the document stayed: close it too
                    FoamApp.closeDocument(name)
                leftovers("view %d %s" % (n, tool))
        # a fresh sketch still edits and closes cleanly afterwards
        doc, gui = sketch_in_edit("B4545After", "Sketcher_CreatePoint")
        check("after: a new sketch enters edit", gui.getInEdit() is not None)
        gui.resetEdit()
        settle(0.5)
        FoamApp.closeDocument(doc.Name)
        leftovers("after")

        text = new_log()
        violations = [line for line in text.splitlines() if "Access violation" in line]
        check("FoamCAD.log was read back (%d bytes)" % len(text), bool(text))
        check("no access violation logged (%d): %s" % (len(violations), violations[:2]), not violations)
        restores = [line for line in text.splitlines()
                    if "TempoVis.restore: failed" in line or "Unknown document" in line]
        check("no TempoVis restore error for a closed document (%d): %s" % (len(restores), restores[:2]),
              not restores)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        for name in list(FoamApp.listDocuments()):
            if name.startswith(("B4545", "B4549")):
                try:
                    FoamApp.closeDocument(name)
                except Exception:  # noqa: BLE001 - already closed
                    pass
    print("BUG-4545 SKETCH CLOSE IN EDIT GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug4545_sketch_close_in_edit_gui_check"):
    sys.exit(main())
