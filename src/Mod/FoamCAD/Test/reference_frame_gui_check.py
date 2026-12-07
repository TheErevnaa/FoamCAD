# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py; exercise and capture Reference Move."""
from job_wait import wait_idle  # noqa: E402
import os
import tempfile
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtWidgets

    out = Path(os.environ.get("FOAMCAD_REFERENCE_FRAME_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-reference_frame_gui_check"))).resolve()
    out.mkdir(parents=True, exist_ok=True)
    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.options_host import DOCK_NAME
    from foamcad.cad.reference_frames import world_placement

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def same(a, b):
        return (a - b).Length < 1e-6

    doc = FoamApp.newDocument("ReferenceFrameGUI")
    try:
        root = doc.addObject("Assembly::AssemblyObject", "Root")
        nested = root.newObject("Assembly::AssemblyObject", "Nested")
        nested.Placement = FoamApp.Placement(
            FoamApp.Vector(20, 0, 0), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 40))
        source = doc.addObject("Part::Feature", "BlockDefinition")
        source.Shape = Part.makeBox(10, 6, 4)
        occurrence = nested.newObject("App::Link", "BlockOccurrence")
        occurrence.LinkedObject = source
        occurrence.Placement.Base = FoamApp.Vector(12, 0, 0)
        reference = root.newObject("Part::Feature", "ReferenceBlock")
        reference.Shape = Part.makeBox(2, 2, 2)
        reference.Placement = FoamApp.Placement(
            FoamApp.Vector(3, 14, 0), FoamApp.Rotation(FoamApp.Vector(0, 1, 0), 30))
        doc.recompute()
        app = QtWidgets.QApplication.instance()
        view = FoamGui.activeDocument().activeView()
        view.viewAxonometric()
        view.fitAll()
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, occurrence.Name)
        before = world_placement(occurrence)
        FoamGui.runCommand("FoamCAD_DirectMoveComponent")
        for _ in range(30):
            app.processEvents()
        window = FoamGui.getMainWindow()
        dock = window.findChild(QtWidgets.QDockWidget, DOCK_NAME)
        check("Move options dock opens", dock is not None)
        if dock is None:
            return 1
        fields = dock._foamcad_fields
        fields["reference"][0].setCurrentText(reference.Name)
        fields["frame"][0].setCurrentText("Reference")
        fields["anchor_x"][0].setValue(2.0)
        fields["anchor_y"][0].setValue(1.0)
        fields["anchor_z"][0].setValue(0.0)
        fields["position_x"][0].setValue(8.0)
        fields["position_y"][0].setValue(4.0)
        fields["position_z"][0].setValue(2.0)
        fields["axis"][0].setCurrentText("Y")
        fields["rotation"][0].setValue(35.0)
        for _ in range(40):
            app.processEvents()
        handle = getattr(dock, "_foamcad_handle", None)
        check("triad follows Reference frame", handle is not None and
              handle._display_frame == "Reference")
        dock._foamcad_preview()
        for _ in range(40):
            app.processEvents()
        check("preview leaves source pose unchanged",
              same(world_placement(occurrence).Base, before.Base))
        image = out / "reference-frame-move.png"
        check("Options and viewport screenshot saved", window.grab().save(str(image))
              and image.exists())
        dock._foamcad_apply()
        wait_idle()
        for _ in range(30):
            app.processEvents()
        actual = world_placement(occurrence)
        ref_pose = world_placement(reference)
        check("Done places relocated anchor at exact Reference XYZ",
              same(actual.multVec(FoamApp.Vector(2, 1, 0)),
                   ref_pose.multVec(FoamApp.Vector(8, 4, 2))))
        doc.undo()
        check("one native undo restores original pose",
              same(world_placement(occurrence).Base, before.Base))
        doc.redo()
        committed = world_placement(occurrence)
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, occurrence.Name)
        FoamGui.runCommand("FoamCAD_DirectMoveComponent")
        for _ in range(20):
            app.processEvents()
        cancel_dock = window.findChild(QtWidgets.QDockWidget, DOCK_NAME)
        check("Move reopens for cancellation", cancel_dock is not None)
        if cancel_dock is not None:
            cancel_dock._foamcad_fields["position_x"][0].setValue(99.0)
            cancel_dock._foamcad_preview()
            cancel_dock.request_cancel()
            for _ in range(20):
                app.processEvents()
            check("cancel leaves committed pose unchanged",
                  same(world_placement(occurrence).Base, committed.Base))
        path = out / "reference-frame-placement.FCStd"
        doc.saveAs(str(path))
        expected = world_placement(occurrence).Base
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(str(path))
        check("native save/reopen preserves placement",
              same(world_placement(doc.getObject("BlockOccurrence")).Base, expected))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("REFERENCE FRAME GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "reference_frame_gui_check"):
    sys.exit(main())
