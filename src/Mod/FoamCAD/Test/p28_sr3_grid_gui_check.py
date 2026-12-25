# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-028 A5 dynamic grid through Display > Scene > Dynamic Grid.

On a box lifted to z = 50: the options panel shows every CAD.SCENE.GRID.SET field, a typed value previews in the
view without storing, Esc puts the view back, Done stores the grid as one undo step; the grid sits at the box's
lowest point and follows it after a move; the ground plane is present and not pickable; Fit to model and Remove
grid work. Then a grid on the pavilion while the stall monitor records the GUI thread's longest turn (the lowest
point is the Scene display's cached scene box, measured on a worker: Gui/scene_fx/scene_box).
"""
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

from job_wait import resolve, wait_idle  # noqa: E402

PAVILION = os.environ.get("FOAMCAD_BLOCK_PAVILION") or r"N:\FoamCAD\Pavilion_Handoff\Pavilion_Shell_vents50.step"


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import stall_monitor
    from Gui.commands import invoke
    from Gui.scene_fx import grid_view, offthread, scene_box
    from foamcad.scene import model as m
    from foamcad.scene import objects as so

    output = Path(os.environ.get("FOAMCAD_P28_SR3_OUT") or os.path.join(tempfile.gettempdir(), "foamcad-p28-sr3"))
    output.mkdir(parents=True, exist_ok=True)
    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def drain(timeout=60.0):
        end = time.time() + timeout
        while time.time() < end:
            app.processEvents()
            if not (offthread.busy() or scene_box.busy()) and wait_idle(1.0):
                settle(0.3)
                if not (offthread.busy() or scene_box.busy()):
                    return True
            time.sleep(0.01)
        return False

    def dock():
        found = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return found if found is not None and found.isVisible() else None

    def set_field(panel, name, value):
        widget = panel._foamcad_fields[name][0]
        if isinstance(widget, QtWidgets.QAbstractButton):
            widget.setChecked(bool(value))
        elif isinstance(widget, QtWidgets.QComboBox):
            widget.setCurrentText(str(value))
        elif hasattr(widget, "setValue"):
            widget.setValue(value)
        else:
            widget.setText(str(value))
        if panel._foamcad_preview is not None:
            panel._foamcad_preview()
        drain()

    def z_of(doc):
        at = grid_view.state(doc).get("at")
        return None if at is None else at[2]

    def open_panel():
        FoamGui.runCommand("FoamCAD_DynamicGrid", 0)
        end = time.time() + 10
        while time.time() < end and dock() is None:
            settle(0.1)
        return dock()

    docs = []
    try:
        doc = FoamApp.newDocument("P28Grid")
        docs.append(doc)
        box = doc.addObject("Part::Feature", "Box")
        box.Shape = Part.makeBox(100, 100, 100)
        box.Placement.Base = FoamApp.Vector(0, 0, 50)
        doc.recompute()
        FoamGui.activeView().viewIsometric()
        FoamGui.SendMsgToActiveView("ViewFit")
        settle()

        ribbon = [b for b in window.findChildren(QtWidgets.QToolButton)
                  if b.objectName().startswith("FoamCADRibbon_") and "DynamicGrid" in b.objectName()]
        check("the Display ribbon has a Dynamic Grid button", bool(ribbon))

        # ---- preview, then Esc -----------------------------------------------------
        undo0 = doc.UndoCount
        panel = open_panel()
        check("Dynamic Grid opens its options panel", panel is not None)
        if panel is None:
            raise RuntimeError("no options panel")
        keys = set(panel._foamcad_fields)
        # PLAN-028 PC: the Placement shows as its Height (GR02)
        wanted = {f.key for f in m.GRID_FIELDS if f.kind != "placement"} | {"height"}
        check("the panel shows every grid field (%s)" % sorted(keys), wanted <= keys)
        check("the panel has Fit to model and Remove grid",
              panel.findChild(QtWidgets.QPushButton, "FoamCADGridFit") is not None
              and panel.findChild(QtWidgets.QPushButton, "FoamCADGridRemove") is not None)
        set_field(panel, "dynamic", True)
        set_field(panel, "ground_plane", True)
        check("the preview draws the grid (%s)" % grid_view.state(doc), grid_view.state(doc)["shown"])
        check("the preview stored nothing", so.grid_of(doc) is None and doc.UndoCount == undo0)
        panel._foamcad_close()
        drain()
        check("Esc / closing puts the view back (%s)" % grid_view.state(doc), not grid_view.state(doc)["shown"])
        check("closing stored nothing", so.grid_of(doc) is None and doc.UndoCount == undo0)

        # ---- Done: one undo step, at the lowest point, following the model --------------
        panel = open_panel()
        set_field(panel, "dynamic", True)
        set_field(panel, "ground_plane", True)
        set_field(panel, "size", 300.0)  # PLAN-028 PC: not the fitted 500, so Fit below changes it
        panel._foamcad_apply()
        wait_idle()
        drain()
        check("Done stores the grid", so.grid_of(doc) is not None)
        check("Done is one undo step (%d -> %d)" % (undo0, doc.UndoCount), doc.UndoCount == undo0 + 1)
        state = grid_view.state(doc)
        check("the grid sits at the lowest point z = 50 (%s)" % (state,), state["shown"] and
              z_of(doc) is not None and abs(z_of(doc) - 50.0) < 1e-3)
        check("the ground plane is present", state.get("ground_plane"))
        drawn = list(state.get("grids", {}).values())  # PLAN-028 PC: one item per grid in the view's grid node
        check("the grid is not pickable", bool(drawn) and not any(item["pickable"] for item in drawn))
        FoamGui.activeView().saveImage(str(output / "p28-sr3-grid.png"), 600, 400, "Current")
        box.Placement.Base = FoamApp.Vector(0, 0, -30)
        doc.recompute()
        drain()
        check("after the move the grid follows to z = -30 (%s)" % (grid_view.state(doc),),
              z_of(doc) is not None and abs(z_of(doc) + 30.0) < 1e-3)
        box.ViewObject.Visibility = False
        other = doc.addObject("Part::Feature", "High")
        other.Shape = Part.makeBox(10, 10, 10, FoamApp.Vector(200, 0, 20))
        doc.recompute()
        drain()
        check("a hidden body is left out: the grid moves to z = 20 (%s)" % (grid_view.state(doc),),
              z_of(doc) is not None and abs(z_of(doc) - 20.0) < 1e-3)
        box.ViewObject.Visibility = True
        drain()

        # ---- Fit to model, Remove grid ------------------------------------------------
        panel = open_panel()
        size0 = float(so.read_fields(so.grid_of(doc), m.GRID_FIELDS)["size"])
        panel.findChild(QtWidgets.QPushButton, "FoamCADGridFit").click()
        wait_idle()
        drain()
        size1 = float(so.read_fields(so.grid_of(doc), m.GRID_FIELDS)["size"])
        check("Fit to model sizes the grid from the model (%.1f -> %.1f mm)" % (size0, size1), size1 != size0)
        panel = dock()
        if panel is not None:
            panel.findChild(QtWidgets.QPushButton, "FoamCADGridRemove").click()
            wait_idle()
            drain()
        check("Remove grid deletes it", so.grid_of(doc) is None and not grid_view.state(doc)["shown"])

        # ---- the pavilion: GUI-thread time with the stall monitor ---------------------
        if not os.path.exists(PAVILION):
            check("the model file is there: %s is missing, nothing was measured (BUG-4452)" % PAVILION, False)
        else:
            pav = FoamApp.newDocument("P28GridPavilion")
            docs.append(pav)
            shell = pav.addObject("Part::Feature", "Pavilion")
            shell.Shape = Part.read(PAVILION)
            pav.recompute()
            FoamGui.SendMsgToActiveView("ViewFit")
            drain()
            started = stall_monitor.active() is None
            monitor = stall_monitor.active() or stall_monitor.start()
            events0 = len(monitor.events) if monitor else 0
            t0 = time.perf_counter()
            timings0 = len(offthread.TIMINGS)
            resolve(invoke(m.OP_GRID_SET, dynamic=True, ground_plane=True))
            drain(120.0)
            shell.Placement.Base = FoamApp.Vector(0, 0, 25)
            pav.recompute()
            drain(120.0)
            took = time.perf_counter() - t0
            events = [e for e in (monitor.events[events0:] if monitor else []) if e["at_s"] >= t0 - 0.05]
            worst = max((e["blocked_ms"] for e in events), default=0.0)
            work = [(k, round(w * 1000, 1), round(a * 1000, 1)) for k, w, a in offthread.TIMINGS[timings0:]]
            low = shell.Shape.BoundBox.ZMin
            print("pavilion grid: %.2f s wall, GUI-thread longest turn %.1f ms over %d stall events; "
                  "worker jobs (key, worker ms, GUI apply ms): %s" % (took, worst, len(events), work), flush=True)
            check("the pavilion grid sits at its lowest point %.2f (%s)" % (low, grid_view.state(pav)),
                  z_of(pav) is not None and abs(z_of(pav) - low) < 1e-2)
            check("the GUI thread never blocked over 250 ms for the pavilion grid (%.1f ms)" % worst,
                  monitor is not None and worst < 250.0)
            FoamGui.activeView().saveImage(str(output / "p28-sr3-grid-pavilion.png"), 600, 400, "Current")
            if started:
                stall_monitor.stop()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("the check ran to the end", False)
    finally:
        if dock() is not None:
            try:
                dock()._foamcad_close()
            except Exception:  # noqa: BLE001
                pass
        for d in docs:
            try:
                FoamApp.closeDocument(d.Name)
            except Exception:  # noqa: BLE001
                pass
    print("P28 SR-3 grid GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p28_sr3_grid_gui_check"):
    sys.exit(main())
