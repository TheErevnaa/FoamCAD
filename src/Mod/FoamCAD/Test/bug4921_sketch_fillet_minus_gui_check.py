# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-037 lane c2, BUG-4921: the value boxes of Sketch Fillet and Sketch Chamfer take "-", "e" and "E" like every
other value box, in the live window (typed keys; the session record is the result).

"10-2" is 8, "0.2 inch" is a length, "3e0" is 3; a result of zero or below is refused with the words of the other
boxes, and so is "2 inches" (their parser knows "in" and "inch"), and no letter typed in the box starts a shortcut.
"""

import time

import FoamApp as App
import p24_live as L

NAME = "bug4921_sketch_fillet_minus_gui_check"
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

    def used(label, box, value, want, get):
        """*value* typed and Enter: used as *want*, in one undo step that one Undo takes back."""
        undo = live.undo()
        for _ in range(3):
            put(box, value)
            typed = str(text(box)).replace(" ", "")
            if typed != value.replace(" ", ""):
                continue  # another window took the focus while the text was typed, and Qt put the number back
            live.keys("Return", widget=box, wait_ms=1200)
            idle()
            if "Kept" not in str(text(status_of(box))):
                break  # else another window took the focus between the text and Enter
        lane.check(typed == value.replace(" ", ""), "%s: the box shows every key of %s" % (label, value), typed)
        lane.check(get() == want and live.undo() - undo == 1, "%s: %s is used as %s, one undo step" % (label, value, want),
                   (get(), shape(), live.undo() - undo))
        if live.undo() > undo:
            live.keys("ctrl+z", wait_ms=1200)
        lane.check(shape() == (4, []), "%s: one Undo takes it back" % label, shape())

    def refused(label, box, value, reason):
        for _ in range(3):
            put(box, value, "Return")
            said = str(text(status_of(box)))
            if "Kept" not in said:
                break
        lane.check(shape() == (4, []) and reason in said, "%s: %s is refused: %s" % (label, value, reason),
                   (shape(), said))

    def status_of(box):
        return ("FoamCADSketchFillet" if "Fillet" in box else "FoamCADSketchChamfer") + "Status"

    def cut():
        """How far the chamfer cuts back the two lines at (24, 14): (along the top, along the side)."""
        def look(doc):
            ends = [p for g in doc.getObject("XBOX").Geometry for p in (g.StartPoint, g.EndPoint)]
            top = [24 - p.x for p in ends if abs(p.y - 14) < 1e-6 and p.x > 5]
            side = [14 - p.y for p in ends if abs(p.x - 24) < 1e-6 and p.y > 5]
            return sorted((round(min(top), 2), round(min(side), 2))) if top and side else None
        return live.gui(look)

    live.gui(_prefs)
    live.ex("CAD.SKETCH.CREATE", name="XBOX", plane="XY")
    live.gui(_draw)

    F, C = "FoamCADSketchFilletRadius", "FoamCADSketchChamfer"
    fillet, chamfer = "FoamCAD_SketchFillet", "FoamCAD_SketchChamfer"
    begin(fillet)
    for value, reason in (("-3", "below the smallest"), ("2-2", "below the smallest"), ("2 inches", "inches"),
                          ("2-", "")):
        refused("Fillet", F, value, reason)
    lane.check(text(F) == "2-", "an unfinished 2- stays in the box to be put right", text(F))
    # every key goes to the box as a real key: none of them may start a tool or close this one
    live.keys("Ctrl+A", widget=F, wait_ms=100)
    for ch in "inchesEl":
        live.keys(ch, widget=F, wait_ms=80)
    lane.check(str(text(F)).lower() == "inchesel" and shape() == (4, []),
               "letters go into the box and start no shortcut", (text(F), shape()))
    live.shot("letters")
    live.keys("Escape", widget=F, wait_ms=1000)
    lane.check(text(F) is None and shape() == (4, []), "Esc closes the tool, nothing drawn", (text(F), shape()))
    for value, want in (("10-2", 8.0), ("0.2 inch", 5.08), ("3e0", 3.0), ("4E0", 4.0)):
        begin(fillet)
        used("Fillet", F, value, want, lambda: (shape()[1] or [None])[0])

    begin(chamfer)
    for value in ("-3", "2-2"):
        refused("Chamfer distance", C + "Distance", value, "below the smallest")
    for value, want in (("10-5", 5.0), ("0.2 inch", 5.08), ("3e0", 3.0)):
        begin(chamfer)
        used("Chamfer distance", C + "Distance", value, [want, want], cut)

    begin(chamfer)
    live.ptr(action="click", widget=C + "Equal", wait_ms=400)
    refused("Chamfer second distance", C + "Distance2", "-3", "below the smallest")
    put(C + "Distance", "6-2")
    used("Chamfer second distance", C + "Distance2", "9-2", [4.0, 7.0], cut)

    begin(chamfer)
    live.ptr(action="click", widget=C + "ByAngle", wait_ms=400)
    refused("Chamfer angle", C + "Angle", "-30", "below the smallest")
    put(C + "Distance", "6-2")
    used("Chamfer angle", C + "Angle", "40-10", [2.31, 4.0], cut)
    live.esc_to_idle()


L.run(scenario, NAME, timeout=600)
