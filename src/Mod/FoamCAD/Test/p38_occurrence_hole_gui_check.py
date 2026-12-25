# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-6-17 in the window: a hole on a clicked face of a part that is inserted twice in an assembly.

    python Distribution/gui_evidence.py --script Test/p38_occurrence_hole_gui_check.py --json <out>

A plate, and two occurrences of it, one moved and turned. Hole is started, a real mouse click picks the face, Done
drills: on the turned occurrence with "In PartDesign Body" on and off, and on the plate itself. Every time both
occurrences have the hole at the place that was clicked, no second solid is on screen, and one Undo takes it back.
Before PLAN-038 the first was refused ("'Face6' is not a face of ..."), the second added a solid beside the assembly
and the third left the occurrences undrilled.
"""

import importlib.util
import sys
import traceback
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtTest, QtWidgets

_THIS = Path(__file__).resolve().parent
sys.path.insert(0, str(_THIS))
sys.path.insert(0, str(_THIS.parent))
from job_wait import resolve, wait_idle  # noqa: E402

from foamcad.facade.envelope import Quantity  # noqa: E402
from Gui import toolmode  # noqa: E402
from Gui.commands import invoke  # noqa: E402

_failures, _passes = [], [0]
V = FoamApp.Vector
AT = V(20, 15, 20)  # on the top of the plate, in its own frame
VOLUME = 60 * 50 * 20


def check(condition, text):
    print("  [%s] %s" % ("PASS" if condition else "FAIL", text), flush=True)
    if condition:
        _passes[0] += 1
    else:
        _failures.append(text)
    return bool(condition)


def wait(ms=300):
    QtTest.QTest.qWait(ms)


def mm(value):
    return Quantity(value, "mm")


def run(command, **params):
    result = resolve(invoke(command, **params))
    wait_idle(30.0)
    wait()
    if not result.succeeded:
        raise RuntimeError("%s: %s" % (command, result.message))
    return result


def panel(timeout=4000):
    end = QtCore.QDateTime.currentMSecsSinceEpoch() + timeout
    while True:
        found = next((d for d in FoamGui.getMainWindow().findChildren(QtWidgets.QDockWidget)
                      if getattr(d, "_foamcad_tool_id", "") == "Hole" and d.isVisible() and hasattr(d, "_foamcad_values")), None)
        if found is not None or QtCore.QDateTime.currentMSecsSinceEpoch() > end:
            return found
        wait(50)


def axes(obj):
    """Where the axes of the holes are, in the frame of the plate."""
    back = obj.Placement.inverse()
    return [back.multVec(f.Surface.Center) for f in obj.Shape.Faces if type(f.Surface).__name__ == "Cylinder"]


def drill(live, label, on, body):
    print("\n%s" % label, flush=True)
    doc = FoamApp.newDocument("P38Hole")
    FoamApp.setActiveDocument(doc.Name)
    wait()
    try:
        plate = doc.addObject("Part::Box", "Plate")
        plate.Length, plate.Width, plate.Height = 60, 50, 20
        doc.recompute()
        assembly = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        occ, second = (doc.getObject(run("CAD.ASSEMBLY.INSERT", assembly=assembly, source="Plate", name=name,
                                         position=[mm(x), mm(0), mm(0)]).created[0].identifier)
                       for name, x in (("Occ", 120), ("Second", 240)))
        occ.Placement = FoamApp.Placement(V(150, 5, 40), FoamApp.Rotation(V(0, 0, 1), 90))
        plate.Visibility = on == "Plate"
        doc.recompute()
        picked = {"Plate": plate, "Occ": occ}[on]
        point = picked.Placement.multVec(AT)
        view = FoamGui.activeDocument().activeView()
        view.viewTop()
        view.fitAll()
        wait(600)
        known = {o.Name for o in doc.Objects}
        undo = len(doc.UndoNames)
        FoamGui.Selection.clearSelection()
        FoamGui.runCommand("FoamCAD_Hole")
        wait()
        _gv, vp = live.viewport()
        pos = live.to_qt(view, vp, (point.x, point.y, point.z))
        QtTest.QTest.mouseMove(vp, pos)
        wait(100)
        vp.repaint()
        QtTest.QTest.mouseClick(vp, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, pos)
        wait(500)
        dock = panel(1500)
        if dock is None:
            toolmode.complete()
            dock = panel()
        if not check(dock is not None, "%s: a click on the top opens the form" % label):
            return
        print("  picked %r at %s" % (dock._foamcad_values().get("face"), dock._foamcad_values().get("position")), flush=True)
        dock._foamcad_fields["body"][0].setChecked(body)
        wait()
        result = resolve(dock._foamcad_apply())
        wait_idle(30.0)
        wait(500)
        if not check(result is not None and result.succeeded, "%s: Done drills (%s)" % (label, getattr(result, "message", result))):
            return
        for each in (occ, second):
            found = axes(each)
            check(len(found) == 1 and abs(found[0].x - AT.x) < 1.5 and abs(found[0].y - AT.y) < 1.5 and each.ViewObject.Visibility,
                  "%s: %s has the hole where it was clicked, %s" % (label, each.Label, [tuple(round(c, 2) for c in p) for p in found]))
        beside = [o.Name for o in doc.Objects if o.Name not in known and hasattr(o, "Shape") and o.Shape.Solids
                  and o.ViewObject.Visibility and o.getParentGeoFeatureGroup() is None]
        check(len(beside) == (1 if on == "Plate" else 0), "%s: shown beside the assembly: %s" % (label, beside))
        check(len(doc.UndoNames) == undo + 1, "%s: one undo step" % label)
        dock = panel(100)
        if dock is not None:
            dock._foamcad_close()
        FoamGui.runCommand("Std_Undo")
        wait_idle(30.0)
        wait(400)
        doc.recompute()
        check(all(abs(each.Shape.Volume - VOLUME) < 1e-3 for each in (occ, second)) and plate.ViewObject.Visibility == (on == "Plate"),
              "%s: Undo gives the plate back" % label)
    finally:
        toolmode.disarm()
        dock = panel(100)
        if dock is not None:
            dock._foamcad_close()
        wait()
        FoamApp.closeDocument(doc.Name)
        wait()


def main():
    spec = importlib.util.spec_from_file_location("p38_live_pointer", str(_THIS / "live_pointer_drag_check.py"))
    live = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(live)
    FoamGui.getMainWindow().resize(1600, 1000)
    wait()
    for label, on, body in (("occurrence, in a Body", "Occ", True), ("occurrence, no Body", "Occ", False),
                            ("the part itself, in a Body", "Plate", True), ("the part itself, no Body", "Plate", False)):
        try:
            drill(live, label, on, body)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            check(False, "%s: the case ran to its end" % label)
    print("P38 OCCURRENCE HOLE GUI: %d pass, %d fail" % (_passes[0], len(_failures)), flush=True)
    return 1 if _failures else 0


if __name__ in ("__main__", "p38_occurrence_hole_gui_check") or globals().get("__spec__") is None:
    raise SystemExit(main())
