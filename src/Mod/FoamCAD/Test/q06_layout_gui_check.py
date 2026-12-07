# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: CR-07 / Q06 master layout on the live panel.

The Parameters ribbon tab has a Master Layout group and the Master Layout dock lists the links a
document consumes (live state, update mode combo) and the interfaces it publishes (who uses them).
This drives it: publish from a master, consume into a part through the Consume dialog, see states go
stale, update (one undo step), update the selected manual link, freeze a link, move the master away
and repair (locate, re-point, break) through the real buttons and forms, and watch a cycle be
refused in the panel with nothing changed. Esc cancels a dialog without a commit.

    python Distribution/gui_evidence.py --script Test/q06_layout_gui_check.py
"""
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - A-D5: a routed command result, once it ended
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    commands = sys.modules.get("Gui.commands")
    if commands is None:
        import Gui.commands as commands
    from Gui import panel_layout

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
        # BUG-3147: the panel's buttons run their CAD.LAYOUT.* call in a worker; the next step (an Undo) cancelled an
        # Update still running ("cancelled while running"), so every settle waits for the jobs to end
        _idle()

    def answer_modal(fill):
        def poll():
            modal = app.activeModalWidget()
            if modal is None:
                QtCore.QTimer.singleShot(50, poll)
                return
            try:
                fill(modal)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                modal.reject()
        QtCore.QTimer.singleShot(50, poll)

    work = Path(tempfile.mkdtemp(prefix="foamcad_q06gui_"))
    master_path = str(work / "Master.FCStd")
    window = FoamGui.getMainWindow()
    docs = []

    def rect(sketch, w, h):
        for i in range(sketch.GeometryCount - 1, -1, -1):
            sketch.delGeometry(i)
        pts = [(0, 0), (w, 0), (w, h), (0, h)]
        for i in range(4):
            a, b = pts[i], pts[(i + 1) % 4]
            sketch.addGeometry(Part.LineSegment(FoamApp.Vector(a[0], a[1], 0), FoamApp.Vector(b[0], b[1], 0)), False)

    try:
        for command in ("FoamCAD_LayoutPublish", "FoamCAD_LayoutUnpublish", "FoamCAD_LayoutConsume",
                        "FoamCAD_LayoutUpdate", "FoamCAD_LayoutMode", "FoamCAD_LayoutWhereUsed",
                        "FoamCAD_LayoutRepair"):
            check("ribbon command %s is registered" % command, FoamGui.Command.get(command) is not None)

        # -- the master: a datum plane, a sketch, a parameter
        master = FoamApp.newDocument("MasterGui")
        docs.append(master.Name)
        FoamApp.setActiveDocument(master.Name)
        _settled(commands.invoke("CAD.DATUM.CREATE", kind="plane", plane="XY",
                        position=[__import__("foamcad.facade", fromlist=["Quantity"]).Quantity(v, "mm") for v in (0, 0, 50)],
                        name="MidPlane"))
        sketch = master.addObject("Sketcher::SketchObject", "Profile")
        rect(sketch, 40, 20)
        master.recompute()
        master.saveAs(master_path)
        panel_layout.show_layout_panel()
        settle(0.8)
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADLayoutPanel")
        check("Master Layout dock is present", dock is not None)
        for key in ("consume", "update_all", "update_selected", "locate", "repoint", "break", "publish",
                    "unpublish", "refresh"):
            check("button %s present" % key, window.findChild(QtWidgets.QPushButton, "FoamCADLayout_" + key) is not None)

        # publish through the Publish dialog (fill and Enter == OK)
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(master.getObject("MidPlane"))

        # PLAN-024 W3-H (BUG-2980): the Publish form is non-modal; Done commits it once.
        undo0 = len(master.UndoNames)
        form = panel_layout.publish()
        check("Publish opens a non-modal form", form is not None and not form.isModal())
        form.findChild(QtWidgets.QLineEdit, "FoamCADLayoutPublish_name").setText("Mid")
        kind = form.findChild(QtWidgets.QComboBox, "FoamCADLayoutPublish_kind")
        check("dialog guessed the kind from the selected datum plane: %s" % kind.currentText(),
              kind.currentText() == "datum_plane")
        form.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
        _idle()
        settle(0.6)
        check("Publish form committed Mid in one undo step (%d)" % (len(master.UndoNames) - undo0),
              len(master.UndoNames) == undo0 + 1)
        panel_layout.publish(name="Outline", kind="curve_set", source="Profile")
        settle(0.4)
        table = dock._foamcad_published
        names = [table.item(i, 0).text() for i in range(table.rowCount())]
        check("published table lists both interfaces: %s" % names, names == ["Mid", "Outline"])
        master.save()

        # -- Esc: the consume dialog cancelled changes nothing
        part = FoamApp.newDocument("PartGui")
        docs.append(part.Name)
        FoamApp.setActiveDocument(part.Name)
        part.saveAs(str(work / "Part.FCStd"))
        panel_layout.show_layout_panel()
        settle(0.6)
        answer_modal(lambda dialog: dialog.reject())
        undo0 = len(part.UndoNames)
        result = panel_layout.consume()
        settle(0.4)
        check("Esc on the Consume dialog commits nothing", result is None and len(part.UndoNames) == undo0
              and part.getObject("LayoutReferences") is None)

        # -- consume through the dialog (type the file, pick the interface, OK)
        def fill_consume(dialog):
            edit = dialog.findChild(QtWidgets.QLineEdit, "FoamCADLayoutConsume_source")
            edit.setText(master_path)
            edit.editingFinished.emit()
            box = dialog.findChild(QtWidgets.QComboBox, "FoamCADLayoutConsume_interface")
            check("dialog lists the master's interfaces: %s" % [box.itemText(i) for i in range(box.count())],
                  [box.itemText(i) for i in range(box.count())] == ["Mid", "Outline"])
            box.setCurrentIndex(0)
            dialog.findChild(QtWidgets.QComboBox, "FoamCADLayoutConsume_mode").setCurrentText("manual")
            dialog.accept()
        answer_modal(fill_consume)
        undo0 = len(part.UndoNames)
        result = panel_layout.consume()
        settle(0.8)
        check("Consume dialog committed Mid as one undo step (%s)" % (result.status.value if result else None),
              result is not None and result.succeeded and len(part.UndoNames) == undo0 + 1
              and abs(part.getObject("Mid").Placement.Base.z - 50.0) < 1e-9)
        result = panel_layout.consume(interface="Outline", source=master_path, mode="automatic")
        settle(0.6)
        links = dock._foamcad_links

        def row_of(name):
            for i in range(links.rowCount()):
                if links.item(i, 0).text() == name:
                    return i
            return -1

        def state_of(name):
            return links.item(row_of(name), 5).text()

        check("link table shows both: %s" % [links.item(i, 0).text() for i in range(links.rowCount())],
              row_of("Mid") >= 0 and row_of("Outline") >= 0)
        check("fresh links are Current: Mid %r, Outline %r" % (state_of("Mid"), state_of("Outline")),
              state_of("Mid") == "Current" and state_of("Outline") == "Current")
        combo = window.findChild(QtWidgets.QComboBox, "FoamCADLayoutMode_Mid")
        check("Mid's mode combo reads manual", combo is not None and combo.currentText() == "manual")
        shot = work / "layout_panel.png"
        dock.grab().save(str(shot))
        shutil.copy(str(shot), str(Path(os.environ.get("TEMP", str(work))) / "q06_layout_panel.png"))

        # -- the master changes; states go stale; Update follows automatic only
        FoamApp.setActiveDocument(master.Name)
        master.getObject("MidPlane").Placement = FoamApp.Placement(FoamApp.Vector(0, 0, 70), FoamApp.Rotation())
        rect(master.getObject("Profile"), 60, 30)
        master.recompute()
        master.save()
        FoamApp.setActiveDocument(part.Name)
        window.findChild(QtWidgets.QPushButton, "FoamCADLayout_refresh").click()
        settle(0.8)
        check("after the master changed: Mid %r, Outline %r" % (state_of("Mid"), state_of("Outline")),
              state_of("Mid").startswith("Stale") and state_of("Outline").startswith("Stale"))
        undo0 = len(part.UndoNames)
        window.findChild(QtWidgets.QPushButton, "FoamCADLayout_update_all").click()
        settle(1.0)
        check("Update: the automatic outline followed (60 wide), the manual plane did not (z=50)",
              abs(part.getObject("Outline").Shape.BoundBox.XLength - 60.0) < 1e-6
              and abs(part.getObject("Mid").Placement.Base.z - 50.0) < 1e-9)
        check("Update is one undo step", len(part.UndoNames) == undo0 + 1)
        check("panel: Mid still Stale, Outline Current: %r / %r" % (state_of("Mid"), state_of("Outline")),
              state_of("Mid").startswith("Stale") and state_of("Outline") == "Current")
        part.undo()
        settle(0.4)
        check("one Undo reverts the update (outline 40 wide again)",
              abs(part.getObject("Outline").Shape.BoundBox.XLength - 40.0) < 1e-6)
        part.redo()
        settle(0.4)
        links.setCurrentCell(row_of("Mid"), 0)
        window.findChild(QtWidgets.QPushButton, "FoamCADLayout_update_selected").click()
        settle(1.0)
        check("Update Selected moved the manual plane to z=70",
              abs(part.getObject("Mid").Placement.Base.z - 70.0) < 1e-9 and state_of("Mid") == "Current")

        # -- freeze through the combo
        combo = window.findChild(QtWidgets.QComboBox, "FoamCADLayoutMode_Outline")
        combo.setCurrentIndex(2)
        combo.activated.emit(2)
        settle(0.8)
        check("combo set Outline to frozen: state %r" % state_of("Outline"), state_of("Outline") == "Frozen")
        FoamApp.setActiveDocument(master.Name)
        rect(master.getObject("Profile"), 80, 30)
        master.recompute()
        master.save()
        FoamApp.setActiveDocument(part.Name)
        window.findChild(QtWidgets.QPushButton, "FoamCADLayout_update_all").click()
        settle(1.0)
        check("frozen outline did not propagate (still 60 wide)",
              abs(part.getObject("Outline").Shape.BoundBox.XLength - 60.0) < 1e-6 and state_of("Outline") == "Frozen")
        links.setCurrentCell(row_of("Outline"), 0)
        window.findChild(QtWidgets.QCheckBox, "FoamCADLayout_force").setChecked(True)
        window.findChild(QtWidgets.QPushButton, "FoamCADLayout_update_selected").click()
        settle(1.0)
        check("Update Selected with 'Include frozen' applied it (80 wide)",
              abs(part.getObject("Outline").Shape.BoundBox.XLength - 80.0) < 1e-6)
        window.findChild(QtWidgets.QCheckBox, "FoamCADLayout_force").setChecked(False)

        # -- cycle: the master tries to consume what the part publishes from it
        part.getObject("Mid")
        _settled(commands.invoke("CAD.LAYOUT.PUBLISH", name="PartOut", kind="datum_plane", source="Mid"))
        part.save()
        FoamApp.setActiveDocument(master.Name)
        undo0, count = len(master.UndoNames), len(master.Objects)
        panel_layout.show_layout_panel()
        result = panel_layout.consume(interface="PartOut", source=str(work / "Part.FCStd"), name="FromPart")
        settle(0.6)
        status = dock._foamcad_status.text()
        check("cycle refused in the panel with the chain: %s" % status[:170],
              result is not None and not result.succeeded and "cycle" in status.lower()
              and "Master.FCStd" in status and "Part.FCStd" in status)
        check("model unchanged and no undo step after the refusal",
              len(master.Objects) == count and len(master.UndoNames) == undo0 and master.getObject("FromPart") is None)

        # -- the master goes away: missing, last geometry kept, locate, re-point, break
        master_name, part_name = master.Name, part.Name
        FoamApp.closeDocument(master_name)
        docs.remove(master_name)
        master = None
        FoamApp.setActiveDocument(part_name)
        moved = work / "moved"
        moved.mkdir()
        shutil.move(master_path, str(moved / "Master2.FCStd"))
        window.findChild(QtWidgets.QPushButton, "FoamCADLayout_refresh").click()
        settle(0.8)
        check("moved master: Mid %r, Outline %r" % (state_of("Mid"), state_of("Outline")),
              state_of("Mid").startswith("Missing") and state_of("Outline").startswith("Missing"))
        window.findChild(QtWidgets.QPushButton, "FoamCADLayout_update_all").click()
        settle(0.8)
        check("update keeps the last good geometry and says why in the status line: %s" % dock._foamcad_status.text()[:130],
              abs(part.getObject("Mid").Placement.Base.z - 70.0) < 1e-9 and "not found" in dock._foamcad_status.text())
        links.setCurrentCell(row_of("Mid"), 0)
        # PLAN-024 W3-H (BUG-2981): the Repair form; Locate fills Master file with the candidates and
        # switches to re-point, so a second Done re-points to the first (document-id) candidate.
        undo0 = len(part.UndoNames)
        form = panel_layout.repair(action="locate", search=[str(moved)])
        ok = form.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok)
        ok.click()
        _idle()
        settle(1.0)
        action = form.findChild(QtWidgets.QComboBox, "FoamCADLayoutRepair_action")
        source = form.findChild(QtWidgets.QComboBox, "FoamCADLayoutRepair_source")
        check("Locate listed the moved master and switched to re-point: %r" % source.currentText(),
              action.currentData() == "repoint" and "Master2" in source.currentText()
              and len(part.UndoNames) == undo0)
        ok.click()
        _idle()
        settle(1.0)
        check("Locate found the moved master by document id and re-pointed: state %r" % state_of("Mid"),
              state_of("Mid") == "Current" and len(part.UndoNames) == undo0 + 1)
        links.setCurrentCell(row_of("Outline"), 0)

        form = panel_layout.repair(action="break")
        check("Repair form preset to break the selected link",
              form.findChild(QtWidgets.QComboBox, "FoamCADLayoutRepair_name").currentText() == "Outline")
        form.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
        _idle()
        settle(0.8)
        check("Break Link: Outline stays as independent geometry, the row is gone",
              part.getObject("Outline") is not None and row_of("Outline") < 0 and row_of("Mid") >= 0)
        check("break reports the independence in the status line: %s" % dock._foamcad_status.text()[:130],
              "independent" in dock._foamcad_status.text())
        panel_layout.show_layout_panel()
        dock.grab().save(str(work / "layout_panel_final.png"))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        for name in docs:
            try:
                FoamApp.closeDocument(name)
            except Exception:  # already closed by the check itself
                pass
    print("Q06 LAYOUT GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "q06_layout_gui_check"):
    sys.exit(main())
