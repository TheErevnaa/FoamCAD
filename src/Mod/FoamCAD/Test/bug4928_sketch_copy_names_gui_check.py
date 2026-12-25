# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4928: Move, Rotate and Scale of sketch curves, drawn by hand, and the names of the constraints.

    python Distribution/gui_evidence.py --script Test/bug4928_sketch_copy_names_gui_check.py

A sketch has a line with the length "Width" and a circle with the radius "Rad". The curves are copied and moved with
the ribbon tools and real clicks: no name may be there twice, and the constraints of the original keep theirs, and what
refers to them. One undo step, and Undo puts the sketch back.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

NAME = "bug4928_sketch_copy_names_gui_check"
SKETCH = "S4928"


def build(doc):
    import FoamApp
    import Part
    import Sketcher

    old = doc.getObject(SKETCH)
    if old is not None:
        doc.getObject("Box4928").setExpression("Length", None)
        doc.removeObject(SKETCH)
    v = FoamApp.Vector
    sketch = doc.addObject("Sketcher::SketchObject", SKETCH)
    sketch.addGeometry([Part.LineSegment(v(4, 4, 0), v(12, 4, 0)), Part.Circle(v(8, 9, 0), v(0, 0, 1), 2)], False)
    sketch.addConstraint([Sketcher.Constraint("Distance", 0, 1, 0, 2, 8.0), Sketcher.Constraint("Radius", 1, 2.0)])
    sketch.renameConstraint(0, "Width")
    sketch.renameConstraint(1, "Rad")
    box = doc.getObject("Box4928") or doc.addObject("Part::Box", "Box4928")
    box.setExpression("Length", SKETCH + ".Constraints.Width")
    doc.recompute()
    return True


def arm(doc):
    import FoamGui

    g = FoamGui.getDocument(doc.Name)
    if g.getInEdit() is not None:
        g.resetEdit()
    FoamGui.Selection.clearSelection()
    g.setEdit(SKETCH)
    view = g.ActiveView
    view.setAnimationEnabled(False)
    view.viewTop()
    view.setCameraType("Orthographic")
    view.getCameraNode().height.setValue(60)
    view.getCameraNode().position.setValue(0, 0, 100)
    for sub in ("Edge1", "Edge2"):
        FoamGui.Selection.addSelection(doc.Name, SKETCH, sub)
    return True


def leave(doc):
    import FoamGui

    FoamGui.getDocument(doc.Name).resetEdit()
    return True


def state(doc):
    sketch = doc.getObject(SKETCH)
    box = doc.getObject("Box4928")
    return {"curves": len(sketch.Geometry), "box": (box.Length.Value, "Invalid" in box.State),
            "constraints": [(c.Name, c.Type, c.First, round(c.Value, 3)) for c in sketch.Constraints]}


def scenario(live, lane):
    before = {"curves": 2, "box": (8.0, False), "constraints": [("Width", "Distance", 0, 8.0), ("Rad", "Radius", 1, 2.0)]}

    def case(label, tool, points, curves, keys=()):
        live.gui(build)
        live.esc_to_idle()
        live.gui(arm)
        time.sleep(0.5)
        undo = live.undo()
        live.open_tool(tool, wait_ms=1500)
        time.sleep(1.0)
        for key in keys:
            live.keys(key, wait_ms=400)
        for p in points:
            live.ptr(action="move", point=p, wait_ms=250)
            live.ptr(action="click", point=p, wait_ms=700)
        end = time.monotonic() + 10
        while live.undo() == undo and time.monotonic() < end:
            time.sleep(0.2)
        time.sleep(0.6)
        live.gui(lambda doc: doc.recompute() and None)
        got = live.gui(state)
        names = [c[0] for c in got["constraints"] if c[0]]
        lane.note("%s: %s" % (label, got))
        lane.check(got["curves"] == curves and len(got["constraints"]) == curves, "%s: the curves and their "
                   "dimensions are there" % label, got)
        lane.check(sorted(names) == ["Rad", "Width"], "%s: every name is there once" % label, names)
        width = [c[3] for c in got["constraints"] if c[0] == "Width"]
        lane.check(width == [round(got["box"][0], 3)] and not got["box"][1],
                   "%s: a box as long as Width still follows it" % label, (width, got["box"]))
        lane.check(live.undo() - undo == 1, "%s: one undo step" % label, (undo, live.undo()))
        live.keys("Escape", wait_ms=500)
        live.keys("Ctrl+Z", target="view", wait_ms=1000)
        live.gui(lambda doc: doc.recompute() and None)
        lane.check(live.gui(state) == before, "%s: Undo puts the sketch back" % label, live.gui(state))
        live.gui(leave)
        live.esc_to_idle()

    move = ([4, 4, 0], [4, -4, 0])
    turn = ([0, 0, 0], [10, 0, 0], [0, 10, 0])
    case("Circular pattern, 3 copies", "FoamCAD_SketchCircularPattern", turn, 8)
    case("Linear pattern, 2 copies", "FoamCAD_SketchLinearPattern", move, 6)
    case("Scale, originals kept", "Sketcher_Scale", ([4, 4, 0], [8, 4, 0], [10, 4, 0]), 4, keys=("u",))
    case("Move", "Sketcher_Translate", move, 2)
    case("Rotate", "Sketcher_Rotate", turn, 2)
    case("Scale", "Sketcher_Scale", ([4, 4, 0], [8, 4, 0], [10, 4, 0]), 2)


L.run(scenario, NAME, timeout=600)
