# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 PA, navigation area: scene effects step aside for a pick panel (NV06) and the cached model box holds
still while a task panel is open (NV07), as upstream SceneFX/pauses.py, driven through the live GUI.

    python Distribution/gui_evidence.py --script Test/p28_pa_navigation_gui_check.py

Prints one [PASS] / [FAIL] line per row id. The pick panel is the plane choice of a new sketch in a body with
nothing selected (PartDesign_NewSketch -> TaskFeaturePick). Env: P28_OUT = output folder.
"""
import json
import os
import tempfile
import time
import traceback

import FoamApp
import FoamGui
from PySide6 import QtWidgets

from foamcad.scene import model as m
from Gui.commands import invoke
from Gui.scene_fx import navigation, pauses
from Gui.scene_fx import scene_box as bounds

OUT = os.environ.get("P28_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()),
                                             "foamcad-p28_pa_navigation_gui_check"))
passed = failed = 0
result = {"rows": {}}


def check(row, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    result["rows"].setdefault(row, []).append(bool(condition))
    print("[%s] %s %s" % ("PASS" if condition else "FAIL", row, detail), flush=True)


def pump(seconds, until=None):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        QtWidgets.QApplication.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.002)
    return until is None


def main():
    os.makedirs(OUT, exist_ok=True)
    doc = FoamApp.newDocument("P28PANavigation")
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 40, 30, 20
    body = doc.addObject("PartDesign::Body", "Body")
    doc.recompute()
    view = FoamGui.getDocument(doc.Name).ActiveView
    view.viewIsometric()
    view.fitAll()
    view.setActiveObject("pdbody", body)
    invoke(m.OP_SET, shadows=True)  # effects on: the effect watch runs
    pump(1.0)
    bounds.mark_dirty(doc)
    pump(5.0, lambda: bounds.measured(doc))
    before = bounds.box(doc)
    check("NV07", before is not None, "box measured: %s" % (before,))

    FoamGui.Selection.clearSelection()
    FoamGui.runCommand("PartDesign_NewSketch")
    opened = pump(3.0, lambda: bool(pauses._open_panels()))  # the merge moved the pick panels to pauses (PC, SH09)
    check("NV06", opened, "plane choice of a new sketch open")
    paused = pump(3.0, navigation.is_editing)
    check("NV06", opened and paused, "effects paused while the pick panel is open")

    # NV07 a change of the model while the panel is open does not move the box ...
    box.Length = 120
    doc.recompute()
    pump(1.5)
    held = bounds.box(doc)
    grown = abs(box.Shape.BoundBox.XLength - 120.0) < 1e-6
    check("NV07", opened and grown and held == before, "box held while the panel is open: %s" % (held,))
    held_generation = bounds._GENERATION.get(doc.Name, 0)

    FoamGui.Control.closeDialog()
    pump(0.5)
    resumed = pump(3.0, lambda: not navigation.is_editing())
    check("NV06", resumed, "effects back once the panel closed")
    # ... and is measured once it closes. Closing the plane choice cancels PartDesign_NewSketch, whose transaction
    # takes the length change back (fix-Q): the box is measured again and matches the model as it now stands
    landed = pump(5.0, lambda: bounds._LANDED.get(doc.Name, 0) >= held_generation and not bounds.busy())
    bb = box.Shape.BoundBox
    model = (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)
    now = bounds.box(doc)
    check("NV07", landed and now is not None and max(abs(a - b) for a, b in zip(now, model)) < 1e-6,
          "box measured after the panel closed: %s, model %s" % (now, model))


try:
    main()
except Exception:  # noqa: BLE001
    traceback.print_exc()
    print("[FAIL] p28_pa_navigation_gui_check raised", flush=True)
    failed += 1
finally:
    result["passed"], result["failed"] = passed, failed
    try:
        os.makedirs(OUT, exist_ok=True)
        with open(os.path.join(OUT, "p28_pa_navigation.json"), "w", encoding="utf-8") as f:
            json.dump(result, f, indent=1, default=str)
    except OSError:
        pass
    print("[%s] p28_pa_navigation_gui_check: %d passed, %d failed"
          % ("PASS" if not failed else "FAIL", passed, failed), flush=True)
    try:
        FoamGui.Control.closeDialog()
    except Exception:  # noqa: BLE001
        pass
    try:
        for d in list(FoamApp.listDocuments().values()):
            FoamApp.closeDocument(d.Name)
    except Exception:  # noqa: BLE001
        pass
