# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-A r2, BUG-2926 / BUG-3103 / BUG-3107: a B-spline drawn through the real input route is one undo step.

The four spline tools (B-spline, Periodic B-spline, Interpolated, Periodic Interpolated) are opened from the ribbon,
five poles are clicked with input_pointer and the curve is finished by a right click or Esc (input_keys). No
clearUndos and no simulated Qt events: the undo count is the document's own, from before the tool opened.

BUG-3103: the B-spline handler's continuous-mode reset (onReset) opened a new 'Add Sketch B-Spline' command right
after the curve was committed, so the next change (a rebuild while the tool waits, leaving the sketch) was committed
as a second 'Add Sketch B-Spline' step and one Ctrl+Z no longer removed the curve. The check therefore asserts that
no transaction is left open after the finish, rebuilds the document (as an auto-recompute or any observer would),
and only then counts the steps and presses Ctrl+Z on the view.

Fixture over MCP (facade): one sketch on XY per attempt. Entering edit and a top orthographic camera are fixture
set-up on the GUI thread; geometry, the active transaction and the undo stack are read on the GUI thread.
Run: python <gui_slot.py> <token> --runtime c --script Test/bug3103_bspline_one_undo_p24_gui_check.py --json <out>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

TOOLS = (("BSpline", "Sketcher_CreateBSpline"), ("PeriodicBSpline", "Sketcher_CreatePeriodicBSpline"),
         ("Interpolated", "Sketcher_CreateBSplineByInterpolation"),
         ("PeriodicInterpolated", "Sketcher_CreatePeriodicBSplineByInterpolation"))
# >= 3 mm off both sketch axes (stock axis snap) and from each other
POLES = ((-16, 6), (-8, 14), (3, -9), (12, 12), (17, -5))


def armer(name):
    def arm(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        gdoc = FoamGui.getDocument(doc.Name)
        if gdoc.getInEdit() is not None:
            gdoc.resetEdit()
        gdoc.setEdit(name)
        view = gdoc.ActiveView
        animated = view.isAnimationEnabled()
        view.setAnimationEnabled(False)  # a turn still running moves the camera set below
        view.viewTop()
        view.setAnimationEnabled(animated)
        view.setCameraType("Orthographic")
        view.getCameraNode().height.setValue(60)
        view.getCameraNode().position.setValue(0, 0, 100)
        return gdoc.getInEdit() is not None
    return arm


def read(name, rebuild=False):
    def state(doc):
        import FoamApp
        if rebuild:
            doc.recompute()
        sketch = doc.getObject(name)
        return {"types": [type(g).__name__ for g in sketch.Geometry],
                "curves": [i for i, g in enumerate(sketch.Geometry)
                           if type(g).__name__ == "BSplineCurve" and not sketch.getConstruction(i)],
                "undo": doc.UndoCount, "names": list(doc.UndoNames)[:3],
                "open": FoamApp.getActiveTransaction()}
    return state


def leave(doc):
    import FoamGui
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()


def modal_title(_doc):
    from PySide6 import QtWidgets
    modal = QtWidgets.QApplication.activeModalWidget()
    return modal.windowTitle() if modal is not None else None


def scenario(live, lane):
    live.esc_to_idle()
    k = 0
    for label, action in TOOLS:
        for finish in ("rclick", "esc"):
            k += 1
            name = "BS%d" % k
            tag = "%s/%s" % (label, finish)
            if not lane.check(live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")[0], "fixture %s" % name):
                return
            live.gui(armer(name))
            undo0 = live.gui(read(name))["undo"]
            live.open_tool(action, wait_ms=1000)
            for x, y in POLES:
                live.ptr(action="move", point=[x + 0.5, y + 0.5, 0], wait_ms=100)
                live.ptr(action="click", point=[x, y, 0], wait_ms=350)
            if finish == "rclick":
                live.ptr(action="click", point=[POLES[-1][0], POLES[-1][1] + 3, 0], button="right", wait_ms=700)
            else:
                live.keys("Escape", wait_ms=700)
            done = live.gui(read(name))
            lane.check(bool(done["curves"]), "%s: a B-spline curve is made" % tag, done["types"])
            lane.check(done["open"] is None, "%s: no transaction is left open after the finish" % tag, done["open"])
            built = live.gui(read(name, rebuild=True))
            lane.check(built["undo"] == undo0 + 1, "%s: exactly one undo step, also after a rebuild (%s -> %s)"
                       % (tag, undo0, built["undo"]), built["names"])
            if done["curves"]:
                live.keys("Ctrl+Z", target="view", wait_ms=800)
                after = live.gui(read(name))
                lane.check(after["types"] == [] and after["undo"] == undo0,
                           "%s: one Ctrl+Z removes everything the tool made" % tag,
                           "%s undo %s" % (after["types"], after["undo"]))
            lane.check(live.gui(modal_title) is None, "%s: no dialog opened" % tag)
            live.esc_to_idle(limit=2)
            live.gui(leave)


L.run(scenario, "bug3103_bspline_one_undo", timeout=850)
