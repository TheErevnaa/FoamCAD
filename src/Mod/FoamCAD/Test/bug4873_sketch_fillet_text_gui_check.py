# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-037 lane c2, BUG-4873: Sketch Fillet and Sketch Chamfer refuse a value they cannot read, in the live window
(MCP input tools; the session record is the result).

Qt puts the old number back in silence for text that is no value ("3 furlongs"), and the tool then used that number.
Now Enter, Done and a click in the view name the text and change nothing; a value typed after it is used.
"""

import time

import FoamApp as App
import p24_live as L

NAME = "bug4873_sketch_fillet_text_gui_check"
BAD = "3 furlongs"
BOX = [((0, 0), (24, 0)), ((24, 0), (24, 14)), ((24, 14), (0, 14)), ((0, 14), (0, 0))]


def _prefs(_doc):
    values = App.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    values.SetFloat("SketchFilletRadius", 3.0)
    values.SetFloat("SketchChamferDistance", 2.0)


def _draw(doc):
    import Part
    import Sketcher
    sketch = doc.getObject("XBOX")
    for a, b in BOX:
        sketch.addGeometry(Part.LineSegment(App.Vector(*a, 0), App.Vector(*b, 0)))
    for i in range(4):
        sketch.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
        sketch.addConstraint(Sketcher.Constraint("Vertical" if i % 2 else "Horizontal", i))
    doc.recompute()


def _arm(doc):
    import FoamGui
    FoamGui.Selection.clearSelection()
    gui = FoamGui.getDocument(doc.Name)
    if gui.getInEdit() is None:
        gui.setEdit("XBOX")
    view = gui.ActiveView
    view.setAnimationEnabled(False)
    view.viewTop()
    view.setCameraType("Orthographic")
    view.getCameraNode().height.setValue(60)
    view.getCameraNode().position.setValue(0, 0, 100)


def _read(doc):
    """(number of lines, radii of the arcs)"""
    geometry = doc.getObject("XBOX").Geometry
    arcs = [round(g.Radius, 3) for g in geometry if hasattr(g, "Radius")]
    return len(geometry) - len(arcs), arcs


def scenario(live, lane):
    from job_wait import jobs_idle

    def idle(seconds=60.0):
        end = time.monotonic() + seconds
        while not live.gui(lambda _doc: jobs_idle()) and time.monotonic() < end:
            time.sleep(0.2)
        time.sleep(0.5)

    def text(name):
        def look(_doc):
            import FoamGui
            from PySide6 import QtWidgets
            found = [w for w in FoamGui.getMainWindow().findChildren(QtWidgets.QWidget, name) if w.isVisible()]
            return found[-1].text() if found else None
        return live.gui(look)

    def shape():
        return tuple(live.gui(_read))

    def put(widget, value, then=None):
        live.ptr(action="double_click", widget=widget, wait_ms=200)
        live.keys("Ctrl+A", widget=widget, wait_ms=100)
        live.typ(value, widget=widget, wait_ms=300)
        if then:
            reply = live.keys(then, widget=widget, wait_ms=1200)[0]
            idle()
            return ((reply or {}).get("focus") or {}).get("text")  # the box right after the key

    def begin(action):
        """The untouched rectangle with its top right corner picked, and the tool open."""
        live.esc_to_idle()
        for _ in range(4):
            if shape() == (4, []):
                break
            live.keys("ctrl+z", wait_ms=1200)
        live.gui(_arm)
        time.sleep(0.3)
        live.ptr(action="move", point=[23.5, 13.5, 0], wait_ms=150)
        live.ptr(action="click", point=[24, 14, 0], wait_ms=500)
        live.open_tool(action, wait_ms=1500)

    def refused(label, status, bad=BAD):
        said = text(status)
        lane.check(shape() == (4, []) and bad.split()[-1] in str(said),
                   "BUG-4873: %s: refused in words, nothing drawn" % label, (shape(), said))

    live.gui(_prefs)
    live.ex("CAD.SKETCH.CREATE", name="XBOX", plane="XY")
    live.gui(_draw)

    F, S = "FoamCADSketchFilletRadius", "FoamCADSketchFilletStatus"
    fillet = "FoamCAD_SketchFillet"
    begin(fillet)
    undo = live.undo()
    for _ in range(3):
        left = put(F, BAD, "Return")
        if "Kept" not in str(text(S)):
            break  # else another window took the focus between the text and Enter, and Qt put the number back
    live.shot("fillet-enter")
    refused("Fillet, Enter", S)
    lane.check(left.replace(" ", "") == BAD.replace(" ", ""), "the text stays in the box to be put right", left)
    live.keys("Return", widget=F, wait_ms=1200)
    idle()
    refused("Fillet, Enter again", S)
    if shape() == (4, []):
        put(F, "20/5", "Return")
        lane.check(shape()[1] == [4.0] and live.undo() - undo == 1,
                   "a value typed after it is used: 20/5 is R 4, one undo step", (shape(), live.undo() - undo))
        live.keys("ctrl+z", wait_ms=1200)
        lane.check(shape() == (4, []), "one Undo takes the fillet back", shape())

    begin(fillet)
    put(F, BAD)
    live.ptr(action="click", widget="FoamCADSketchFillet", item="Done", wait_ms=1500)
    idle()
    refused("Fillet, Done", S)

    begin(fillet)
    put(F, BAD)
    live.ptr(action="click", point=[-15, -10, 0], wait_ms=1500)
    idle()
    refused("Fillet, a click in the empty view", S)

    begin(fillet)
    put(F, BAD, "Escape")
    lane.check(text(F) is None and shape() == (4, []), "Esc closes the tool, nothing drawn", (text(F), shape()))

    begin(fillet)
    put(F, "0", "Return")
    lane.check(shape() == (4, []) and text(S), "radius 0 is refused in words as before", (shape(), text(S)))

    C = "FoamCADSketchChamfer"
    chamfer = "FoamCAD_SketchChamfer"
    begin(chamfer)
    undo = live.undo()
    put(C + "Distance", BAD, "Return")
    live.shot("chamfer-enter")
    refused("Chamfer distance, Enter", C + "Status")
    if shape() == (4, []):
        for _ in range(3):
            put(C + "Distance", "3", "Return")
            if shape()[0] == 5:
                break  # else the focus was taken as above
        lane.check(shape()[0] == 5 and live.undo() - undo == 1, "a distance typed after it is used, one undo step",
                   (shape(), live.undo() - undo))

    begin(chamfer)
    live.ptr(action="click", widget=C + "Equal", wait_ms=400)
    put(C + "Distance2", BAD, "Return")
    refused("Chamfer second distance, Enter", C + "Status")

    begin(chamfer)
    live.ptr(action="click", widget=C + "ByAngle", wait_ms=400)
    put(C + "Angle", BAD, "Return")
    refused("Chamfer angle, Enter", C + "Status")

    begin(chamfer)
    live.ptr(action="click", widget=C + "ByAngle", wait_ms=400)
    put(C + "Angle", BAD)
    live.ptr(action="click", widget=C, item="Done", wait_ms=1500)
    idle()
    refused("Chamfer angle, Done", C + "Status")
    live.esc_to_idle()


L.run(scenario, NAME, timeout=600)
