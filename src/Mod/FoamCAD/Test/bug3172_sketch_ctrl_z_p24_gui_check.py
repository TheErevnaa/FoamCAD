# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-FQ (live), BUG-3172: Ctrl+Z with a sketch open for drawing removes exactly the last action.

w2_family_sketch S4 sends Ctrl+Z with QTest key events to the main window while no widget has the focus (its
canvas clicks are sendEvent clicks, which never move the focus); that Ctrl+Z did nothing, also through the
window-system route and with the focus forced into the view, while Std_Undo from the command removed the arc.
This check takes the user's route: the sketch open for drawing, a line and then an arc drawn with the stock
tools by clicks on the view (MCP input_pointer), Esc, then Ctrl+Z / Ctrl+Y on the view (MCP input_keys).
Fixture over MCP (facade): sketch SK on XY; entering edit and a top orthographic camera are set on the GUI thread.
Run: python <gui_slot.py> <token> --runtime b --script Test/bug3172_sketch_ctrl_z_p24_gui_check.py --json <out>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def enter(doc):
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


def state(doc):
    import FoamGui
    sk = doc.getObject("SK")
    return {"geometry": [g.__class__.__name__ for g in sk.Geometry], "undo": list(doc.UndoNames)[:3],
            "in_edit": FoamGui.getDocument(doc.Name).getInEdit() is not None}


def arm(command):
    def run(_doc):
        import FoamGui
        FoamGui.runCommand(command, 0)
        return command
    return run


def leave(doc):
    import FoamGui
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()


def clicks(live, points):
    for x, y in points:
        live.ptr(action="move", point=[x + 0.5, y + 0.5, 0], wait_ms=150)
        live.ptr(action="click", point=[x, y, 0], wait_ms=400)


def scenario(live, lane):
    ok = live.ex("CAD.SKETCH.CREATE", name="SK", plane="XY")[0]
    if not lane.check(ok and live.gui(enter), "fixture: sketch SK open for drawing", live.gui(state)):
        return
    live.gui(arm("Sketcher_CreateLine"))
    clicks(live, [(-20, -10), (-5, 12)])
    live.keys("Escape", wait_ms=500)
    live.gui(arm("Sketcher_CreateArc"))
    clicks(live, [(10, 0), (20, 0), (10, 10)])
    live.keys("Escape", wait_ms=500)
    drawn = live.gui(state)
    lane.check(drawn["geometry"] == ["LineSegment", "ArcOfCircle"] and drawn["in_edit"],
               "a line, then an arc, drawn by clicks with the sketch still open", drawn)
    undo0 = live.undo()
    live.keys("Ctrl+Z", target="view", wait_ms=1000)
    after = live.gui(state)
    lane.check(after["geometry"] == ["LineSegment"] and live.undo() == (undo0 or 0) - 1 and after["in_edit"],
               "BUG-3172: Ctrl+Z on the view removes exactly the arc, one undo step, the sketch stays open",
               (undo0, live.undo(), after))
    live.keys("Ctrl+Y", target="view", wait_ms=1000)
    again = live.gui(state)
    lane.check(again["geometry"] == ["LineSegment", "ArcOfCircle"], "Ctrl+Y on the view restores the arc", again)
    live.gui(leave)


L.run(scenario, "bug3172_sketch_ctrl_z_p24_gui_check")
