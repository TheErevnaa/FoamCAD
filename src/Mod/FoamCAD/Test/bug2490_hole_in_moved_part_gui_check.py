# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2490 live half: a Hole picked by a view click on a body inside a moved (shifted and turned) Part.

    python Distribution/gui_evidence.py --script Test/bug2490_hole_in_moved_part_gui_check.py --json <out>

A box sits in an App::Part placed at (60, 25, 0) turned 30 deg about Z. With nothing selected, Hole arms; a real
mouse click on the box's top face opens the form; Done drills. The drilled hole's axis, taken to the world, must
pass through the clicked world point (within 1.5 mm, the pick tolerance of lane3a A2-04). Run twice: the default
PartDesign Hole ("In PartDesign Body" on) and the Part hole (box off) -- the two paths BUG-2490 unified.
"""

import importlib.util
import math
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

_failures = []
_passes = [0]

PART_AT = (60.0, 25.0, 0.0)
PART_TURN = 30.0
LOCAL_CLICK = (10.0, 10.0, 10.0)   # on the top face of the 40 x 30 x 10 box, in the Part's frame
TOL = 1.5


def check(condition, text):
    condition = bool(condition)
    print("  [%s] %s" % ("PASS" if condition else "FAIL", text), flush=True)
    if condition:
        _passes[0] += 1
    else:
        _failures.append(text)
    return condition


def wait(ms=200):
    QtTest.QTest.qWait(ms)
    QtTest.QTest.qWait(ms)


def _live():
    spec = importlib.util.spec_from_file_location("bug2490_live_pointer", str(_THIS / "live_pointer_drag_check.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def panel(tool_id, timeout=4000):
    window = FoamGui.getMainWindow()
    end = QtCore.QDateTime.currentMSecsSinceEpoch() + timeout
    while True:
        found = next((d for d in window.findChildren(QtWidgets.QDockWidget)
                      if getattr(d, "_foamcad_tool_id", "") == tool_id and d.isVisible()), None)
        if found is not None or QtCore.QDateTime.currentMSecsSinceEpoch() > end:
            return found
        wait(50)


def box_text(dock, name):
    widget = dock.findChild(QtWidgets.QLineEdit, "FoamCADPickBox_" + name)
    return widget.text() if widget is not None else None


def world_solids(doc):
    """(name, world shape) of every visible solid, taken through its containers' placements; a Body's features are
    left out (the Body's own Shape is its tip)."""
    out = []
    for o in doc.Objects:
        if o.TypeId == "App::Part" or not hasattr(o, "Shape") or not o.Shape.Solids:
            continue
        parent = o.getParentGeoFeatureGroup()
        if parent is not None and parent.TypeId == "PartDesign::Body":
            continue
        if o.ViewObject is None or not o.ViewObject.Visibility:
            continue
        shape = o.Shape.copy()
        shape.Placement = o.getGlobalPlacement()
        out.append((o.Name, shape))
    return out


def axis_miss(shape, point, radius):
    """Smallest distance from `point` to the axis of a cylindrical face of `radius` (None: no such face)."""
    best = None
    for face in shape.Faces:
        surface = face.Surface
        if type(surface).__name__ != "Cylinder" or abs(surface.Radius - radius) > 0.6:
            continue
        d = surface.Axis.normalize()
        rel = point.sub(surface.Center)
        miss = rel.cross(d).Length
        best = miss if best is None else min(best, miss)
    return best


def drill(live, record, label, partdesign):
    print("\n%s" % label, flush=True)
    doc = FoamApp.newDocument("Bug2490" + ("PD" if partdesign else "Part"))
    FoamApp.setActiveDocument(doc.Name)
    wait(300)
    from Gui import toolmode  # noqa: PLC0415
    try:
        part = doc.addObject("App::Part", "Moved")
        box = doc.addObject("Part::Box", "Block")
        box.Length, box.Width, box.Height = 40.0, 30.0, 10.0
        part.addObject(box)
        part.Placement = FoamApp.Placement(FoamApp.Vector(*PART_AT), FoamApp.Rotation(FoamApp.Vector(0, 0, 1),
                                                                                       PART_TURN))
        doc.recompute()
        world_click = part.Placement.multVec(FoamApp.Vector(*LOCAL_CLICK))
        view = FoamGui.activeDocument().activeView()
        view.viewTop()
        view.fitAll()
        wait(400)
        before = sum(s.Volume for _n, s in world_solids(doc))
        FoamGui.Selection.clearSelection()
        FoamGui.runCommand("FoamCAD_Hole")
        wait(300)
        # BUG-4163: an armed tool shows its targeting panel (the prompt, no form values), not an empty dock
        dock, mode = panel("Hole", 300), toolmode.armed()
        check(mode is not None and mode.command == "FoamCAD_Hole"
              and (dock is None or getattr(dock, "_foamcad_context_summary", False)),
              "%s: Hole with nothing selected arms" % label)
        _gv, vp = live.viewport()
        pos = live.to_qt(view, vp, (world_click.x, world_click.y, world_click.z))
        QtTest.QTest.mouseMove(vp, pos)
        wait(80)
        vp.repaint()
        QtTest.QTest.mouseClick(vp, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, pos)
        wait(400)
        dock = panel("Hole", 1500)
        if dock is None:
            toolmode.complete()
            dock = panel("Hole")
        if not check(dock is not None, "%s: a click on the top face opens the Hole form" % label):
            return
        check(box_text(dock, "face") == "Block.Face6", "%s: the Face box holds the clicked face (%r)"
              % (label, box_text(dock, "face")))
        dock._foamcad_fields["body"][0].setChecked(partdesign)
        wait(200)
        values = dock._foamcad_values()
        position = values.get("position")
        record[label + " position"] = position
        # BUG-2490: CAD.HOLE reads `position` in the frame of the base's Shape, i.e. the Part's frame
        near = position is not None and all(abs(position[i] - LOCAL_CLICK[i]) < TOL for i in range(2))
        check(values.get("centre") == "Picked point" and near,
              "%s: the form's centre is the click in the Part's frame, near (10, 10) (%s, %s)"
              % (label, values.get("centre"), position))
        undo0 = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        wait_idle(30.0)
        wait(400)
        if not check(result is not None and bool(getattr(result, "succeeded", False)),
                     "%s: Done drills the hole (%s)" % (label, str(getattr(result, "message", result))[:120])):
            return
        solids = world_solids(doc)
        after = sum(s.Volume for _n, s in solids)
        check(after < before - 1.0, "%s: the solid lost the hole's volume (%.1f -> %.1f)" % (label, before, after))
        check(len(doc.UndoNames) == undo0 + 1, "%s: the hole is one undo step" % label)
        radius = float(values.get("diameter") or 6.0) / 2.0
        misses = [(name, axis_miss(shape, world_click, radius)) for name, shape in solids]
        misses = [(n, m) for n, m in misses if m is not None]
        record[label + " misses"] = [(n, round(m, 3)) for n, m in misses]
        best = min((m for _n, m in misses), default=None)
        check(best is not None and best < TOL,
              "%s: the hole axis passes through the clicked world point (%s) within %.1f mm (miss %s; %s)"
              % (label, tuple(round(c, 2) for c in world_click), TOL,
                 "none" if best is None else "%.3f" % best, record[label + " misses"]))
    finally:
        try:
            toolmode.disarm()
        except Exception:  # noqa: BLE001
            pass
        dock = panel("Hole", 100)
        if dock is not None:
            dock._foamcad_close()
        wait(200)
        FoamApp.closeDocument(doc.Name)
        wait(200)


def main():
    live = _live()
    window = FoamGui.getMainWindow()
    window.resize(1600, 1000)
    wait(400)
    record = {}
    for label, partdesign in (("PartDesign Hole", True), ("Part hole", False)):
        try:
            drill(live, record, label, partdesign)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            check(False, "%s: the section ran without an exception" % label)
    print("\n  record: %s" % record, flush=True)
    print("BUG-2490 HOLE IN MOVED PART GUI: %d pass, %d fail" % (_passes[0], len(_failures)), flush=True)
    return 1 if _failures else 0


if __name__ in ("__main__", "bug2490_hole_in_moved_part_gui_check") or globals().get("__spec__") is None:
    raise SystemExit(main())
