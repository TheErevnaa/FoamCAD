"""W7-X23 BUG-3113: Enter in a sketch tool that has no segment yet records nothing.

One probe run (W1-A2) saw Enter record an undo step with no sketch geometry. With the sketch open for drawing
(stock Sketcher tools, clicks and keys on the view by MCP input tools), each case checks geometry and undo count:
* Line, Polyline, Rectangle, Circle, Arc armed, Enter with no click: no geometry, no undo step;
* Polyline with only its first point clicked, Enter: no geometry, no undo step;
* Polyline with two points clicked (one segment), Enter: one line, one undo step (the positive control).
Each case is repeated ``W7X23_ENTER_ROUNDS`` times (default 3). Fixture over MCP (facade): sketch SK on XY.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

ROUNDS = int(os.environ.get("W7X23_ENTER_ROUNDS", "3"))


def enter(doc):  # the sketch open for drawing, seen from the top (as bug3172_sketch_ctrl_z_p24_gui_check)
    import FoamGui
    FoamGui.Selection.clearSelection()
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()
    gdoc.setEdit("SK")
    view = gdoc.ActiveView
    animated = view.isAnimationEnabled()
    view.setAnimationEnabled(False)  # a turn still running moves the camera set below
    view.viewTop()
    view.setAnimationEnabled(animated)
    view.setCameraType("Orthographic")
    view.getCameraNode().height.setValue(80)
    view.getCameraNode().position.setValue(0, 0, 100)
    return gdoc.getInEdit() is not None


def leave(doc):
    import FoamGui
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()


def arm(command):
    def run(_doc):
        import FoamGui
        FoamGui.runCommand(command, 0)
        return command
    return run


def clicks(live, points):
    for x, y in points:
        live.ptr(action="move", point=[x + 0.5, y + 0.5, 0], wait_ms=150)
        live.ptr(action="click", point=[x, y, 0], wait_ms=400)


def counts(doc):
    return len(doc.getObject("SK").Geometry), len(doc.UndoNames), list(doc.UndoNames)[:2]


def in_edit(doc):
    return __import__("FoamGui").getDocument(doc.Name).getInEdit() is not None


def case(live, lane, label, command, points, want_geometry, want_steps):
    if not live.gui(in_edit):
        live.gui(enter)
    g0, u0, _ = live.gui(counts)
    live.gui(arm(command))
    clicks(live, points)
    live.keys("Return", target="view", wait_ms=800)
    g1, u1, names = live.gui(counts)  # read before any Esc: an Esc with no tool running would close the sketch
    live.keys("Escape", target="view", wait_ms=400)  # ends a tool that Enter left running (continuous mode)
    g2, u2, names2 = live.gui(counts)
    lane.note("%s: after Esc geometry %d undo %d %s, in edit %s" % (label, g2, u2, names2, live.gui(in_edit)))
    return lane.check(g1 - g0 == want_geometry and u1 - u0 == want_steps,
                      "BUG-3113 %s: Enter adds %d geometry, %d undo step(s)" % (label, want_geometry, want_steps),
                      "geometry %d->%d undo %d->%d %s" % (g0, g1, u0, u1, names))


def scenario(live, lane):
    ok = live.ex("CAD.SKETCH.CREATE", name="SK", plane="XY")[0]
    if not lane.check(ok and live.gui(enter), "fixture: sketch SK open for drawing"):
        return
    for r in range(ROUNDS):
        for tool in ("Line", "Polyline", "Rectangle", "Circle", "Arc"):
            case(live, lane, "r%d %s, no click" % (r, tool), "Sketcher_Create" + tool, [], 0, 0)
        case(live, lane, "r%d Polyline, first point only" % r, "Sketcher_CreatePolyline", [(-10, -10)], 0, 0)
        case(live, lane, "r%d Polyline, one segment" % r, "Sketcher_CreatePolyline", [(-10, -10), (10, 5)], 1, 1)
    live.gui(leave)


L.run(scenario, "w7x23_sketch_enter_p24_gui_check", timeout=900)
