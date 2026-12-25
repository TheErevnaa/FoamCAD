# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-021 A5-32 / A5-33 / BUG-1001, BIM by clicks through the facade.

The BIM tab shows one Wall button (the facade one). The Wall panel opens taking clicks: two real
mouse clicks in a top view make one wall through CAD.BIM.WALL (one undo step), and the next click
chains a second wall from the first one's end. Esc in the view stops clicking. A Door panel takes
its host wall as a pick and previews before Done.
"""
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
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
    from Gui import preview as gui_preview
    from Gui import ribbon_spec

    output = Path(os.environ.get("FOAMCAD_A5_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-bim_point_pick_gui_check"))).resolve()
    output.mkdir(parents=True, exist_ok=True)
    passed = failed = 0
    Q = QtCore.Qt

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, ("  (%s)" % detail) if detail else ""), flush=True)

    def pump(ms=60):
        end = QtCore.QDateTime.currentMSecsSinceEpoch() + ms
        while QtCore.QDateTime.currentMSecsSinceEpoch() < end:
            app.processEvents()
            QtCore.QThread.msleep(5)

    def wait(cond, timeout=8000):
        end = QtCore.QDateTime.currentMSecsSinceEpoch() + timeout
        while QtCore.QDateTime.currentMSecsSinceEpoch() < end:
            app.processEvents()
            if cond():
                return True
            QtCore.QThread.msleep(10)
        return bool(cond())

    def panel(tool_id):
        return next((d for d in window.findChildren(QtWidgets.QDockWidget)
                     if getattr(d, "_foamcad_tool_id", "") == tool_id and d.isVisible()), None)

    def walls():
        return [o for o in doc.Objects if getattr(o, "IfcType", "") == "Wall" or o.Name.startswith("Wall")]

    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    doc = FoamApp.newDocument("A5Bim")
    try:
        FoamApp.setActiveDocument(doc.Name)
        tab = ribbon_spec.TAB_BY_LABEL["BIM"]
        actions = []

        def walk(buttons):
            for b in buttons:
                actions.append(b.action)
                walk(b.menu)

        for group in tab.groups:
            walk(group.buttons)
        check("A5-32: one Wall button and it is the facade one",
              actions.count("FoamCAD_BimWall") == 1 and "Arch_Wall" not in actions, str(actions))

        view = FoamGui.activeDocument().activeView()
        view.viewTop()
        view.setCameraType("Orthographic")
        view.getCameraNode().height.setValue(12000.0)  # BUG-2420/2562: a 12 m view, so the clicks w/3 apart draw a metres-long wall a 900 mm door fits
        FoamGui.Selection.clearSelection()
        FoamGui.runCommand("FoamCAD_BimWall")
        wait(lambda: panel("BimWall") is not None)
        dock = panel("BimWall")
        check("the Wall panel opens", dock is not None)
        button = dock.findChild(QtWidgets.QPushButton, "FoamCADBimClickPoints")
        check("the panel opens taking view clicks", button is not None and button.isChecked())
        viewport = view.graphicsView().viewport()
        w, h = viewport.width(), viewport.height()
        clicks = [QtCore.QPoint(w // 3, h // 2), QtCore.QPoint(2 * w // 3, h // 2), QtCore.QPoint(2 * w // 3, h // 4)]
        before = len(walls())
        QtTest.QTest.mouseClick(viewport, Q.LeftButton, Q.NoModifier, clicks[0])
        pump(150)
        start = dock._foamcad_values()
        # length fields read back a Quantity (BUG-2427); float() is mm
        check("click 1 sets the start point on the level plane", abs(float(start["start_z"])) < 1e-6
              and (float(start["start_x"]), float(start["start_y"])) != (0.0, 0.0), str(start))
        QtTest.QTest.mouseClick(viewport, Q.LeftButton, Q.NoModifier, clicks[1])
        wait(lambda: len(walls()) == before + 1)
        _idle()
        check("click 2 commits one wall through the facade", len(walls()) == before + 1,
              "%d; panel says %r" % (len(walls()), panel("BimWall")._foamcad_status.text() if panel("BimWall") else None))
        wait(lambda: panel("BimWall") is not None, 3000)
        QtTest.QTest.mouseClick(viewport, Q.LeftButton, Q.NoModifier, clicks[2])
        wait(lambda: len(walls()) == before + 2)
        _idle()
        made = walls()[before:]
        check("click 3 chains a second wall from the first one's end", len(made) == 2, str([o.Name for o in made]))
        window.grab().save(str(output / "bim-wall-chain.png"))
        QtTest.QTest.keyClick(viewport, Q.Key_Escape)
        pump(150)
        count = len(walls())
        QtTest.QTest.mouseClick(viewport, Q.LeftButton, Q.NoModifier, clicks[0])
        pump(300)
        check("Esc in the view stops clicking (a click makes nothing)", len(walls()) == count)
        dock = panel("BimWall")
        if dock is not None:
            dock._foamcad_close()
        FoamGui.SendMsgToActiveView("Undo")
        _idle()
        pump(200)
        check("one undo removes one wall", len(walls()) == count - 1, str(len(walls())))

        host = walls()[before]
        FoamGui.Selection.clearSelection()
        FoamGui.runCommand("FoamCAD_BimDoor")
        wait(lambda: panel("BimDoor") is not None)
        door = panel("BimDoor")
        pick = door.findChild(QtWidgets.QToolButton, "FoamCADPickButton_wall") if door else None  # options_host: a QToolButton
        check("the Door panel has a Wall pick field", pick is not None)
        FoamGui.Selection.addSelection(doc.Name, host.Name, "Face1")
        pump(200)
        box = door.findChild(QtWidgets.QLineEdit, "FoamCADPickBox_wall") if door else None
        check("a view pick fills the host wall", box is not None and host.Name in box.text(),
              box.text() if box else "")
        check("the door previews before Done", wait(lambda: gui_preview._OVERLAY[0] is not None, 8000))
        if door is not None:
            door._foamcad_close()
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        for tool in ("BimWall", "BimDoor"):
            dock = panel(tool)
            if dock is not None:
                dock._foamcad_close()
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("A5 BIM POINT PICK GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bim_point_pick_gui_check"):
    sys.exit(main())
