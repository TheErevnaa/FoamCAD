# SPDX-License-Identifier: LGPL-2.1-or-later
"""Real GUI Preview/Done evidence for one valid prepared fluid extraction.

Run only in the serialized GUI evidence lane::

    python Distribution/gui_evidence.py --script Test/extraction_workflow_gui_check.py

Set FOAMCAD_PREPARED_GUI_OUT to choose the screenshot directory. This script
does not launch the GUI itself; the evidence driver owns that process.
"""

from job_wait import preview_result, resolve  # noqa: E402
import json
import os
import sys
import traceback
from pathlib import Path

import FoamApp
import FoamGui
import Part
from PySide6 import QtWidgets

from Gui.commands import session
from foamcad.facade import LifecycleState


OUTPUT = Path(os.environ.get("FOAMCAD_PREPARED_GUI_OUT") or (
    Path(__file__).resolve().parents[5] / "Plan" / "artifacts" /
    "gui-modernization-20260923" / "workflows" / "gui-run"
))
PASSES = []
FAILURES = []


def check(condition, label):
    print("  [%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
    (PASSES if condition else FAILURES).append(label)


def screenshot(window, name):
    FoamGui.updateGui()
    path = OUTPUT / name
    check(window.grab().save(str(path)), "saved " + name)
    return str(path)


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    window = FoamGui.getMainWindow()
    document = FoamApp.newDocument("PreparedFluidGui")
    prefs = FoamApp.ParamGet(
        "User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance")
    original_background = prefs.GetBool("BackgroundPreview", True)
    prefs.SetBool("BackgroundPreview", False)  # deterministic owner-thread preview
    images = {}
    try:
        hollow = Part.makeBox(30, 30, 30).cut(
            Part.makeBox(10, 10, 10, FoamApp.Vector(10, 10, 10)))
        opening = [face for face in hollow.Faces
                   if not (abs(face.CenterOfMass.z - 30) < 1e-7
                           and abs(face.Area - 900) < 1e-7)]
        wall = document.addObject("Part::Feature", "OpenHollowWall")
        wall.Shape = Part.Shell(opening)
        document.recompute()
        # This fixture is native-created, outside the Facade. Reconcile it
        # before measuring preview invariants or opening an Options card.
        from Gui.history_observer import install as install_history
        session(document)
        install_history().reconcile(document, "Prepared fluid fixture")
        view = FoamGui.activeDocument().activeView()
        view.viewAxonometric()
        view.fitAll()
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(document.Name, wall.Name)
        FoamGui.updateGui()
        before = {obj.Name for obj in document.Objects}
        head = session(document).head
        images["before"] = screenshot(window, "prepared-before.png")

        FoamGui.runCommand("FoamCAD_ExtractInternal", 0)
        FoamGui.updateGui()
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check(dock is not None and dock.isVisible(),
              "Extract Internal opens the visible Options card")
        if dock is None:
            return
        dock._foamcad_preview_timer.stop()
        dock._foamcad_fields["cap_openings"][0].setChecked(True)
        dock._foamcad_fields["name_caps"][0].setChecked(True)
        dock._foamcad_preview_timer.stop()
        values = dock._foamcad_values()
        check(values["cap_openings"] and values["name_caps"],
              "Options card selected the full cap/name/extract path")
        planned = preview_result(dock)  # BUG-3037: the preview is scheduled; its outcome arrives later
        print("PREVIEW_DIAGNOSTIC", {
            "status": getattr(getattr(planned, "status", None), "value", None),
            "message": getattr(planned, "message", None),
            "before_objects": sorted(before),
            "after_objects": sorted(obj.Name for obj in document.Objects),
            "head_before": str(head),
            "head_after": str(session(document).head),
        }, flush=True)
        check(planned is not None and planned.status is LifecycleState.PLANNED,
              "Preview plans the complete workflow")
        check({obj.Name for obj in document.Objects} == before
              and session(document).head == head,
              "Preview leaves live model and revision unchanged")
        images["preview"] = screenshot(window, "prepared-preview.png")

        result = resolve(dock._foamcad_apply())
        print("DONE_DIAGNOSTIC", {
            "status": getattr(getattr(result, "status", None), "value", None),
            "message": getattr(result, "message", None),
            "warnings": getattr(result, "warnings", None),
            "objects": sorted(obj.Name for obj in document.Objects),
            "head": str(session(document).head),
            "options_status": getattr(getattr(dock, "_foamcad_status", None), "text", lambda: None)(),
        }, flush=True)
        check(result is not None and (result.succeeded or result.needs_review),
              "Done commits the prepared fluid extraction")
        if result is None:
            return
        caps = [item.payload for item in result.artifacts
                if item.kind == "opening_caps"]
        names = [item.payload for item in result.artifacts
                 if item.kind == "semantic_region"
                 and item.payload.get("display_name", "").startswith("Opening Cap")]
        volumes = [item.payload for item in result.artifacts
                   if item.kind == "extracted_cavities"]
        check(len(caps) == len(names) == len(volumes) == 1
              and caps[0]["complete"]
              and names[0]["members"] == [caps[0]["caps"][0]["member"]],
              "Done retains complete cap identity and its named member")
        fluid_name = volumes[0]["cavities"][0]["object"] if volumes else ""
        fluid = document.getObject(fluid_name)
        check(fluid is not None and abs(fluid.Shape.Volume - 1000) < 1e-6,
              "visible document contains the 1000 mm3 fluid volume")
        view.fitAll()
        images["done"] = screenshot(window, "prepared-done.png")

        document.undo()
        FoamGui.updateGui()
        check({obj.Name for obj in document.Objects} == before,
              "one GUI Undo removes cap and fluid together")
        images["undo"] = screenshot(window, "prepared-undo.png")
        document.redo()
        FoamGui.updateGui()
        check(document.getObject(fluid_name) is not None,
              "one GUI Redo restores fluid volume")
    finally:
        prefs.SetBool("BackgroundPreview", original_background)
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(document.Name)
        (OUTPUT / "result.json").write_text(json.dumps({
            "passes": PASSES, "failures": FAILURES, "images": images,
        }, indent=2) + "\n", encoding="utf-8")


try:
    main()
except Exception:
    FAILURES.append("GUI check raised")
    print("  [FAIL] GUI check raised", flush=True)
    traceback.print_exc()

print("PREPARED GUI: %d pass / %d fail" % (len(PASSES), len(FAILURES)), flush=True)
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(1 if FAILURES else 0)
