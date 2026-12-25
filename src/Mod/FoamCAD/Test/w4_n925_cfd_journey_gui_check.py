# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W4 N9-25, the CFD-prep journey from the GUI (first half).

Oracle: Plan/artifacts/plan015-W4-20261024/N9-25/ORACLE.md (written before the run).  Fixture: the Q08-lite
dirty assembly (_autoprep_fixture).  Route per step is printed on the step line:

  G1  GUI real input: Prepare-tab Auto-Prep button click (QTest.mouseClick), Options dock, a real Return key
      event.  Selection of the body and the 0.8 mm passage wall by FoamGui.Selection (API selection).
  G2  the same on the result: repeat Auto-Prep must be idempotent (objects, geometry digest, undo steps).
  G3  Enclosure (registered ribbon command FoamCAD_EnclosureBox) with typed clearances, "subtract the selected
      bodies", real Return key: fluid = enclosure - body in ONE undo step.
  G4  Std_Undo / Std_Redo restore and re-create that step; save, close, reopen: the fluid is still the same volume.

Regions / CHT / publish are NOT driven through the GUI by this script (headless facade only, see
w4_n925_cfd_journey_check.py).  The read-back is the in-process document; the FoamCAD MCP server did not connect
in this session, so no MCP read-back exists.  Meshability is out of scope.
"""
import hashlib
import math
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    sys.path.insert(0, str(here.parent))
    import _autoprep_fixture as fx
    import w4_n9_22_lib as L

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)[:240]) if detail else ""),
              flush=True)
        return bool(condition)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def dock_now():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def steps_text(dock):
        widget = dock.findChild(QtWidgets.QListWidget, "FoamCADAutoPrepSteps")
        return [widget.item(i).text() for i in range(widget.count())] if widget else []

    def digest(shape):
        return hashlib.sha256(shape.exportBrepToString().encode()).hexdigest()

    def passage_areas(shape):
        return [round(f.Area, 6) for f in shape.Faces if type(f.Surface).__name__ == "Cylinder"
                and abs(f.Surface.Radius - 0.4) < 1e-6]

    def solids_volume(shape):
        return sum(s.Volume for s in shape.Solids)

    def key_return(widget):
        widget.setFocus()
        settle(0.2)
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Return)

    FoamGui.activateWorkbench("FoamCADPrepare")
    settle(0.8)
    doc = FoamApp.newDocument("W4N925GUI")
    tmpdir = Path(tempfile.mkdtemp(prefix="w4_n925_gui_"))
    try:
        obj = fx.build(doc)
        wall = fx.passage_face_index(obj.Shape)
        passage0 = passage_areas(obj.Shape)
        v_plate = 8000.0 - math.pi * 0.4 ** 2 * 10.0 - math.pi * 0.6 ** 2 * 3.0 - 0.5 * 0.01 * 0.01 * 20.0
        check("fixture: passage wall area pi*0.8*10", passage0 == [round(math.pi * 0.8 * 10.0, 6)], passage0)

        # ---- G1 Auto-Prep, GUI real input
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, obj.Name, "Face%d" % wall)
        settle()
        # findChild alone can return a button on an inactive ribbon page.
        # Drive the tab and wait for the visible, enabled command before clicking.
        button = L.ribbon_button("FoamCAD_PrepAuto")
        if not check("G1 [GUI real input] the Prepare tab has the Auto-Prep button",
                     button.isVisible() and button.isEnabled()):
            return 1
        undo0, objs0 = doc.UndoCount, len(doc.Objects)
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        settle(1.0)
        dock = dock_now()
        if not check("G1 [GUI] Auto-Prep opens the Options dock", dock is not None and dock.isVisible()):
            return 1
        fields = getattr(dock, "_foamcad_fields", {})
        preset = fields["preset"][0].currentText() if "preset" in fields else "?"
        print("  preset in the dock: %s" % preset, flush=True)
        dock._foamcad_preview()
        settle(2.0)
        check("G1 [GUI] Preview changed nothing", len(doc.Objects) == objs0 and doc.UndoCount == undo0)
        rows = steps_text(dock)
        print("  preview rows: %s" % rows, flush=True)
        key_return(fields["tolerance"][0])  # D5 (owner 2026-11-24): on untouched values the first Enter asks
        settle(1.0)
        check("G1 [GUI real Return] the first Return commits nothing", doc.UndoCount == undo0)
        key_return(fields["tolerance"][0])
        settle(3.0)
        added = [o for o in doc.Objects if o.Name != obj.Name and hasattr(o, "Shape") and o.Shape.Solids]
        check("G1 [GUI real Return] exactly one new body (%s)" % [o.Name for o in added], len(added) == 1)
        check("G1 [GUI real Return] one undo step (%d -> %d)" % (undo0, doc.UndoCount), doc.UndoCount == undo0 + 1)
        if len(added) != 1:
            return 1
        result = added[0]
        check("G1 oracle: 2 solids after Auto-Prep", len(result.Shape.Solids) == 2, len(result.Shape.Solids))
        # external_aero also removes the 1.2 mm blind hole (+3.392920 mm^3, declared in ORACLE.md); other presets keep it
        expect = v_plate + 6000.0 + (math.pi * 0.6 ** 2 * 3.0 if preset == "external_aero" else 0.0)
        got = solids_volume(result.Shape)
        check("G1 oracle: volume %.4f (preset %s; the sliver adds 0.001)" % (expect, preset),
              abs(got - expect - 0.001) < 5e-3 or abs(got - expect) < 5e-3, got)
        check("G1 oracle: the protected passage wall is unchanged", passage_areas(result.Shape) == passage0,
              passage_areas(result.Shape))
        check("G1 oracle: the original is retained untouched", len(obj.Shape.Solids) == 3)
        xs = sorted(s.BoundBox.XMin for s in result.Shape.Solids)
        check("G1 oracle: the 0.05 mm gap is still there", abs(xs[1] - (fx.PLATE[0] + fx.GAP_MM)) < 1e-6, xs)

        # ---- G2 repeat Auto-Prep
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, result.Name)
        settle()
        n_obj, u1, d1 = len(doc.Objects), doc.UndoCount, digest(result.Shape)
        button = L.ribbon_button("FoamCAD_PrepAuto")
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        settle(1.0)
        dock2 = dock_now()
        check("G2 [GUI] the second Auto-Prep dock opens", dock2 is not None and dock2.isVisible())
        dock2._foamcad_preview()
        settle(2.0)
        rows2 = steps_text(dock2)
        print("  repeat preview rows: %s" % rows2, flush=True)
        key_return(dock2._foamcad_fields["tolerance"][0])
        settle(3.0)
        check("G2 [GUI real Return] idempotent: no new object", len(doc.Objects) == n_obj,
              [o.Name for o in doc.Objects])
        check("G2 idempotent: geometry digest identical", digest(result.Shape) == d1)
        print("  UndoCount after the no-op repeat: %d -> %d" % (u1, doc.UndoCount), flush=True)
        check("G2 idempotent: a no-op Auto-Prep adds no undo step (%d -> %d)" % (u1, doc.UndoCount),
              doc.UndoCount == u1)
        dk = dock_now()
        if dk is not None and dk.isVisible():
            dk._foamcad_close()
            settle(0.5)

        # ---- G3 enclosure + subtract in one step
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, result.Name)
        settle()
        u2, names2 = doc.UndoCount, {o.Name for o in doc.Objects}
        FoamGui.runCommand("FoamCAD_EnclosureBox", 0)
        settle(1.0)
        dock3 = dock_now()
        if not check("G3 [GUI] Create Enclosure opens its Options dock", dock3 is not None and dock3.isVisible()):
            return 1
        if dock3._foamcad_preview_timer is not None:
            dock3._foamcad_preview_timer.stop()
        f3 = dock3._foamcad_fields

        def set_value(name, value):
            widget = f3[name][0]
            if isinstance(widget, QtWidgets.QCheckBox):
                L.tick(widget, bool(value))
            elif isinstance(widget, QtWidgets.QComboBox):
                L.pick_combo(widget, str(value))
            else:
                L.type_number(widget, value)
            if dock3._foamcad_preview_timer is not None:
                dock3._foamcad_preview_timer.stop()

        for name, value in (("upstream", 30.0), ("downstream", 60.0), ("side", 20.0), ("top", 20.0), ("bottom", 20.0)):
            set_value(name, value)
        set_value("subtract_obstacles", True)
        vals = dock3._foamcad_values()
        print("  enclosure values: %s" % {k: vals[k] for k in ("upstream", "downstream", "side", "top", "bottom",
                                                               "subtract_obstacles", "flow_axis")}, flush=True)
        first = next(w[0] for w in f3.values() if not isinstance(w[0], (QtWidgets.QComboBox, QtWidgets.QCheckBox,
                                                                       QtWidgets.QLineEdit)))
        key_return(first)
        settle(3.0)
        new = [o for o in doc.Objects if o.Name not in names2]
        print("  new objects: %s" % [(o.Name, o.TypeId) for o in new], flush=True)
        check("G3 [GUI real Return] one undo step for enclosure + subtract (%d -> %d)" % (u2, doc.UndoCount),
              doc.UndoCount == u2 + 1)
        v_body = solids_volume(result.Shape)
        fluid = next((o for o in new if hasattr(o, "Shape") and o.Shape.Solids
                      and abs(o.Shape.Volume - (160.05 * 60 * 50 - v_body)) < 1e-3), None)
        check("G3 oracle: a fluid solid of volume enclosure - body = %.4f exists" % (160.05 * 60 * 50 - v_body),
              fluid is not None, [(o.Name, round(o.Shape.Volume, 4)) for o in new if hasattr(o, "Shape")])
        if fluid is not None:
            check("G3 oracle: one valid solid, passage bore on its wall",
                  len(fluid.Shape.Solids) == 1 and fluid.Shape.isValid()
                  and passage_areas(fluid.Shape) == passage0, passage_areas(fluid.Shape))
            fluid_name, fluid_vol = fluid.Name, fluid.Shape.Volume

            # ---- G4 undo / redo / save / reopen
            FoamGui.runCommand("Std_Undo", 0)
            settle(1.5)
            gone = doc.getObject(fluid_name) is None
            check("G4 [command] Std_Undo removes the enclosure and the fluid together",
                  gone and not [o for o in doc.Objects if o.Name not in names2], [o.Name for o in doc.Objects])
            FoamGui.runCommand("Std_Redo", 0)
            settle(1.5)
            fluid = doc.getObject(fluid_name)
            check("G4 [command] Std_Redo restores the fluid with the same volume",
                  fluid is not None and abs(fluid.Shape.Volume - fluid_vol) < 1e-6,
                  fluid and fluid.Shape.Volume)
            path = str(tmpdir / "w4_n925.FCStd")
            doc.saveAs(path)
            FoamApp.closeDocument(doc.Name)
            reopened = FoamApp.openDocument(path)
            settle(1.0)
            again = reopened.getObject(fluid_name)
            check("G4 save/reopen: the fluid is back with the same volume and valid",
                  again is not None and abs(again.Shape.Volume - fluid_vol) < 1e-6 and again.Shape.isValid(),
                  again and again.Shape.Volume)
            check("G4 save/reopen: the passage wall on the fluid is unchanged",
                  again is not None and passage_areas(again.Shape) == passage0)
            doc = reopened
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("GUI journey completes without exception", False)
    finally:
        try:
            from Gui.options_host import _dispose_existing
            _dispose_existing()
        except Exception:  # noqa: BLE001
            pass
        try:
            if FoamApp.getDocument(doc.Name):
                FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass
    print("N9-25 CFD GUI JOURNEY: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w4_n925_cfd_journey_gui_check"):
    sys.exit(main())
