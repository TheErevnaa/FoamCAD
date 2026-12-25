# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-038 F-14-3, a second window of the document made under an open tool.

Digits and Enter in that window belong to the open tool, as in the window the tool was opened in. Controls: one
window, and a second window made before the tool.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p38_jobs as J  # noqa: E402


def body(run):
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets
    from Gui import options_host

    area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)

    def tabs():
        return [t for t in area.subWindowList() if t.widget().inherits("Gui::View3DInventor")]

    def dock():
        found = options_host._find()
        return found if found is not None and found.isVisible() else None

    def second():
        FoamGui.runCommand("Std_ViewCreate")
        run.pump(timeout=1.5)
        FoamGui.ActiveDocument.ActiveView.viewIsometric()
        FoamGui.ActiveDocument.ActiveView.fitAll()
        run.pump(timeout=0.5)

    def typed(command, sub, prefix, when, where):
        """`when` the second window is made: never, before or after the tool opens; keys go to window `where`."""
        label = "%s, second window %s the tool, keys in window %d" % (command[8:], when, where + 1)
        doc = run.document("Windows")
        box = doc.addObject("Part::Box", "Box")
        box.Length = box.Width = box.Height = 20
        doc.recompute()
        FoamGui.ActiveDocument.ActiveView.viewIsometric()
        FoamGui.ActiveDocument.ActiveView.fitAll()
        if when == "before":
            second()
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "Box", sub)
        FoamGui.runCommand(command)
        run.pump(lambda: dock() is not None, 5)
        run.pump(timeout=1.0)
        if when == "after":
            second()
        run.check("%s: control, the windows and the tool are there" % label,
                  len(tabs()) == (1 if when == "never" else 2) and dock() is not None)
        area.setActiveSubWindow(tabs()[where])
        run.pump(timeout=0.8)
        view = FoamGui.ActiveDocument.ActiveView
        camera = view.getCameraOrientation().Q
        viewport = view.graphicsView().viewport()
        viewport.setFocus(QtCore.Qt.MouseFocusReason)
        QtTest.QTest.keyClick(viewport, QtCore.Qt.Key_3)
        run.pump(timeout=1.0)
        run.check("%s: 3 did not turn the view" % label, view.getCameraOrientation().Q == camera)
        QtTest.QTest.keyClick(QtWidgets.QApplication.focusWidget() or FoamGui.getMainWindow().focusWidget() or viewport,
                              QtCore.Qt.Key_Return)
        run.pump(timeout=2.5)
        made = [o for o in doc.Objects if o.Name.startswith(prefix)]
        wanted = 9200.0 if prefix == "Pull" else 7961.4
        volume = round(made[-1].Shape.Volume, 1) if made else None
        run.check("%s: 3 and Enter apply 3, volume %s" % (label, volume), volume == wanted)

    for command, sub, prefix in (("FoamCAD_Pull", "Face6", "Pull"), ("FoamCAD_Fillet", "Edge1", "Fillet")):
        run.case(typed, command, sub, prefix, "never", 0)
        for when in ("before", "after"):
            for where in (0, 1):
                run.case(typed, command, sub, prefix, when, where)


if __name__ in ("__main__", "p38_second_window_gui_check"):
    RUN = J.Run("P38 SECOND WINDOW GUI", 400)
    body(RUN)
    sys.exit(RUN.end())
