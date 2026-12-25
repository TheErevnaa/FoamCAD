# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, Edit 3D Sketch: BUG-4838 a click goes to the field on show after an earlier use of Move point, and
BUG-4861 a pick for a constraint, a deletion or a removal places no point.
Run: Distribution/gui_evidence.py --script Test/bug4838_edit_3d_sketch_clicks_gui_check.py --json <out>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

TOOL = "FoamCAD_Sketch3DEdit"


def view(doc):
    import FoamGui
    v = FoamGui.getDocument(doc.Name).ActiveView
    v.setAnimationEnabled(False)
    v.viewTop()
    v.setCameraType("Orthographic")
    v.getCameraNode().height.setValue(80)
    v.getCameraNode().position.setValue(10, 0, 100)


def form(_doc):
    import FoamGui
    from PySide6 import QtWidgets
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    if dock is None or not dock.isVisible() or "points" not in getattr(dock, "_foamcad_fields", {}):
        return None
    if "action" not in dock._foamcad_fields:
        return {"points": dock._foamcad_fields["points"][0].text(),
                "markers": len(dock._foamcad_pole_session.points)}
    out = {n: dock._foamcad_fields[n][0].text() for n in ("points", "to", "first", "second")}
    session = dock._foamcad_pole_session
    out["markers"], out["drawn"] = len(session.points), session.layers.getNumChildren()
    out["at"] = "%s.%s" % tuple(dock._foamcad_fields[n][0].value() for n in ("element", "point"))
    out["action"] = dock._foamcad_fields["action"][0].currentText()
    return out


def choose(field, label):
    """The user's choice of *label* in a choice box (``activated`` tells it from a value the program set)."""
    def pick(_doc):
        import FoamGui
        from PySide6 import QtWidgets
        dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        box = dock._foamcad_fields[field][0]
        index = [box.itemText(i) for i in range(box.count())].index(label)
        box.setCurrentIndex(index)
        box.activated.emit(index)
    return pick


def action(label):
    return choose("action", label)


def vertices(name):
    return lambda doc: [tuple(round(c, 2) for c in v.Point) for v in doc.getObject(name).Shape.Vertexes]


def scenario(live, lane):
    P = lambda *p: [live.mm(c) for c in p]  # noqa: E731
    ok, made = live.ex("CAD.SKETCH3D.CREATE", name="Path", elements=[
        {"kind": "polyline", "points": [P(-15, -10, 0), P(5, -10, 0), P(12, 8, 0)]}])
    if not lane.check(ok, "a 3D sketch of three points", made):
        return
    name = live.gui(lambda doc: doc.Objects[-1].Name)
    live.gui(view)

    def opened():
        live.esc_to_idle()
        live.gui(lambda _d: __import__("FoamGui").Selection.clearSelection())
        live.select(name)
        live.open_tool(TOOL)
        time.sleep(0.5)
        return live.gui(form)

    def click(x, y):
        live.ptr(action="move", point=[x + 0.5, y + 0.5, 0], wait_ms=100)
        live.ptr(action="click", point=[x, y, 0], wait_ms=600)
        time.sleep(0.5)  # apart from the next click

    # BUG-4838: one use of Move point
    lane.check(opened() is not None, "Edit 3D Sketch opens")
    live.gui(action("Move point"))
    time.sleep(0.3)
    click(12, 8)
    click(20, 15)
    got = live.gui(form)
    lane.check(bool(got["to"]) and not got["points"] and got["at"] == "1.3",
               "Move point: the picked point is point 3 and the click fills To", got)
    undo = live.undo()
    live.commit("Done")
    live.wait_closed()
    time.sleep(1)
    lane.check((live.undo() or 0) == undo + 1, "Move point: Done is one undo step")
    lane.check(any(abs(x - 20) < 1 and abs(y - 15) < 1 for x, y, _z in live.gui(vertices(name))),
               "Move point: the point is at the clicked place", live.gui(vertices(name)))

    # opened again on Add element: two clicks are two points
    got = opened()
    lane.check(got["action"] == "Add element" and not got["points"], "opened again: Add element, no points", got)
    click(-20, 12)
    click(-5, 18)
    got = live.gui(form)
    live.shot("reopened")
    lane.check(len([p for p in got["points"].split(";") if p.strip()]) == 2, "two clicks are two points", got)
    lane.check(got["markers"] == 2 and got["drawn"] == 1, "two markers are drawn", got)
    lane.check(not got["to"], "the hidden To field stays empty", got)
    undo, count = live.undo(), len(live.gui(vertices(name)))
    live.keys("Escape", wait_ms=800)
    lane.check(live.gui(form) is None and live.undo() == undo, "Esc closes the form and changes nothing")

    # the same, applied: one undo step, one Undo takes it back
    opened()
    click(-20, 12)
    click(-5, 18)
    undo = live.undo()
    live.commit("Done")
    live.wait_closed()
    time.sleep(1)
    more = len(live.gui(vertices(name)))
    lane.check(more == count + 2 and live.undo() == undo + 1, "Done adds the element in one undo step", more)
    live.gui(lambda _d: __import__("FoamGui").runCommand("Std_Undo"))
    time.sleep(1.5)
    lane.check(len(live.gui(vertices(name))) == count, "one Undo takes it back")

    # a click that snaps to geometry is a point too, not a new target
    opened()
    click(5, -10)
    click(-25, 15)
    got = live.gui(form)
    lane.check(got is not None and got["points"].count(";") == 1 and "Vertex" in got["points"] and got["markers"] == 2,
               "a click on the sketch's own point and one in space are two points", got)
    live.esc_to_idle()
    live.gui(lambda _d: __import__("FoamGui").Selection.clearSelection())
    live.open_tool("FoamCAD_Sketch3D")
    time.sleep(0.5)
    click(5, -10)
    click(-25, 15)
    got = live.gui(form)
    lane.check(got is not None and got["points"].count(";") == 1 and "Vertex" in got["points"] and got["markers"] == 2,
               "3D Sketch: a click on a model point and one in space are two points", got)

    # BUG-4861: picks for a constraint are no points
    opened()
    live.gui(action("Add constraint"))
    time.sleep(0.3)

    live.gui(choose("constraint", "Parallel"))
    live.set_field("first", "9.9")  # not the default 1.1, so the pick is seen
    click(-5, -10)
    click(12.5, 2.5)
    got = live.gui(form)
    live.shot("constraint")
    lane.check(got["first"] == "1.1" and got["second"] == "1.2", "the two picks fill First and Second", got)
    lane.check(got["drawn"] == 0 and got["markers"] == 0, "no marker is drawn for them", got)
    live.gui(action("Add element"))
    time.sleep(0.3)
    got = live.gui(form)
    lane.check(not got["points"], "Add element then shows no points", got)
    click(-20, 12)
    got = live.gui(form)
    lane.check(bool(got["points"]) and got["markers"] == 1 and got["drawn"] == 1, "and takes clicks again", got)
    for label in ("Delete element", "Remove constraint"):
        live.gui(action(label))
        time.sleep(0.3)
        points = live.gui(form)["points"]
        click(-10, 5)
        got = live.gui(form)
        lane.check(got["points"] == points and got["drawn"] == 0, "%s: a click places no point" % label, got)
    live.esc_to_idle()


L.run(scenario, "bug4838_edit_3d_sketch_clicks_gui_check", timeout=500)
