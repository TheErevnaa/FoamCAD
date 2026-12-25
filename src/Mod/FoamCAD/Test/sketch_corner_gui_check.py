# SPDX-License-Identifier: LGPL-2.1-or-later
"""Sketch Fillet and Sketch Chamfer by mouse in the live window: a pick trims both lines and builds the arc or the
flat line at once (run with Distribution/gui_evidence.py --script; the session record is the result).

BUG-4676..4679 a corner with sizes keeps them, lines that cross or stop short are cut or carried on to the corner;
BUG-4684 pairs picked one after the other never join with a line of the pair before. The geometry of every kind of
corner is proved headless in Test/sketch_corner_native_check.py.

The click rule of 2026-12-21 (BUG-4922): a single click on the tool is one use, then it ends; a double click keeps it
until another tool is chosen. Both ways are tested for both tools.
"""

import time

import FoamApp as App
import p24_live as L

NAME = "sketch_corner_gui_check"


def _arm(name):
    def f(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        g = FoamGui.getDocument(doc.Name)
        if g.getInEdit() is not None:
            g.resetEdit()
        g.setEdit(name)
        v = g.ActiveView
        animated = v.isAnimationEnabled()
        v.setAnimationEnabled(False)  # a turn still running moves the camera again after the position set below
        v.viewTop()
        v.setAnimationEnabled(animated)
        v.setCameraType("Orthographic")
        v.getCameraNode().height.setValue(60)
        v.getCameraNode().position.setValue(0, 0, 100)
        return True
    return f


def settle(live, undo0, seconds=60.0):
    """Wait until the undo count is past *undo0* and no command runs in a worker; False after *seconds*."""
    from job_wait import jobs_idle
    end = time.monotonic() + seconds
    while (live.undo() or 0) <= (undo0 or 0) or not live.gui(lambda doc: jobs_idle()):
        if time.monotonic() > end:
            return False
        time.sleep(0.2)
    return True


def _read(name):
    """{"lines": {number: ((x, y), (x, y))}, "arcs": [...], "sizes": [...], "dof", "selected"} of sketch *name*."""
    def f(doc):
        import FoamGui
        sketch = doc.getObject(name)
        lines, arcs = {}, []
        for i, g in enumerate(sketch.Geometry, 1):
            if hasattr(g, "StartPoint"):
                ends = tuple((round(p.x, 3), round(p.y, 3)) for p in (g.StartPoint, g.EndPoint))
                if hasattr(g, "Radius"):
                    arcs.append((round(g.Radius, 3), ends))
                else:
                    lines[i] = ends
        sketch.solve()
        return {"lines": lines, "arcs": arcs, "dof": sketch.DoF,
                "sizes": sorted((c.Type, round(c.Value, 3)) for c in sketch.Constraints if c.Type.startswith("Distance")),
                "selected": [s for x in FoamGui.Selection.getSelectionEx() for s in x.SubElementNames]}
    return f


def _draw(name, lines, joined=False, sizes=()):
    def f(doc):
        import Part
        import Sketcher
        V = App.Vector
        sketch = doc.getObject(name)
        for a, b in lines:
            sketch.addGeometry(Part.LineSegment(V(*a, 0), V(*b, 0)))
        if joined:
            n = len(lines)
            for i in range(n):
                sketch.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % n, 1))
                sketch.addConstraint(Sketcher.Constraint("Vertical" if i % 2 else "Horizontal", i))
            sketch.addConstraint(Sketcher.Constraint("Coincident", 0, 1, -1, 1))
        for kind, line, value in sizes:
            sketch.addConstraint(Sketcher.Constraint(kind, line, 1, line, 2, value))
        doc.recompute()
        return True
    return f


def _second_click(_doc):
    """The second click of a double click on a menu entry: at the cursor, where the menu was."""
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets
    view = FoamGui.ActiveDocument.ActiveView.graphicsView().viewport()
    at = QtCore.QPointF(QtGui.QCursor.pos())
    local = QtCore.QPointF(view.mapFromGlobal(at.toPoint()))
    E, B = QtCore.QEvent, QtCore.Qt
    for kind, held in ((E.MouseButtonPress, B.LeftButton), (E.MouseButtonRelease, B.NoButton)):
        QtWidgets.QApplication.sendEvent(view, QtGui.QMouseEvent(kind, local, at, B.LeftButton, held, B.NoModifier))


def open_to_stay(live, action):
    """A double click on the tool: on its ribbon button, or on its entry when it is only in a drop-down (Chamfer)."""
    place = next((p for p in live.ribbon_all.get(action, [live.ribbon[action]]) if p[1] is None), None)
    if place is not None:
        widget = "FoamCADRibbon_" + action.replace(":", "_")
        live._tab_shows(place[0], widget)
        live.ptr(action="double_click", widget=widget, wait_ms=1500)
        return

    def click(doc):
        __import__("Gui.ribbon", fromlist=["x"])._trigger_menu_action(action)
        _second_click(doc)

    live.gui(lambda doc: __import__("PySide6.QtCore").QtCore.QTimer.singleShot(0, lambda: click(doc)))
    time.sleep(1.5)


def _dock_open(name):
    def f(_doc):
        import FoamGui
        from PySide6 import QtWidgets
        return any(d.isVisible() for d in FoamGui.getMainWindow().findChildren(QtWidgets.QDockWidget, name))
    return f


def _prefs(doc=None):
    p = App.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    p.SetFloat("SketchFilletRadius", 3.0)
    p.SetFloat("SketchChamferDistance", 2.0)
    return True


def _near(p, q):
    return abs(p[0] - q[0]) < 0.02 and abs(p[1] - q[1]) < 0.02


def scenario(live, lane):
    def pick(x, y):
        live.ptr(action="move", point=[x - 0.5, y - 0.5, 0], wait_ms=150)
        live.ptr(action="click", point=[x, y, 0], wait_ms=700)

    def start(name, draw):
        live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")
        live.gui(draw)
        live.esc_to_idle()
        live.gui(_arm(name))
        time.sleep(0.5)

    def section(label, fn):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - a broken section is a failed check, the rest still run
            lane.check(False, "%s ran to its end" % label, "%s: %s" % (type(exc).__name__, exc))
        live.esc_to_idle()

    def ended(tool, name, x, y):
        """After one use of a tool started by a single click: it is closed and a further pick draws nothing."""
        time.sleep(0.6)
        lane.check(not live.gui(_dock_open("FoamCADSketch" + tool)), "%s: a single click is one use, then it ends" % tool)
        was, undo = live.gui(_read(name)), live.undo()
        pick(x, y)
        time.sleep(1.0)
        got = live.gui(_read(name))
        lane.check(live.undo() == undo and (got["lines"], got["arcs"]) == (was["lines"], was["arcs"]),
                   "%s: the next pick after a single click draws nothing" % tool, got)
        live.esc_to_idle()
        live.gui(_arm(name))
        time.sleep(0.5)

    def corners():
        """A 24 x 14 rectangle with both sizes, its corner on the origin: one corner filleted, two chamfered."""
        box = [((0, 0), (24, 0)), ((24, 0), (24, 14)), ((24, 14), (0, 14)), ((0, 14), (0, 0))]
        start("XBOX", _draw("XBOX", box, True, (("DistanceX", 0, 24.0), ("DistanceY", 1, 14.0))))
        before = live.gui(_read("XBOX"))
        lane.check(before["dof"] == 0, "the rectangle is fully sized", before)
        live.open_tool("FoamCAD_SketchFillet", wait_ms=1500)
        undo = live.undo()
        pick(24, 14)
        settle(live, undo)
        got = live.gui(_read("XBOX"))
        live.shot("fillet")
        lane.check(live.undo() - undo == 1 and [a[0] for a in got["arcs"]] == [3.0],
                   "one click on a corner builds one arc of R 3 in one undo step", got)
        lane.check(_near(got["lines"][2][1], (24, 11)) and _near(got["lines"][3][0], (21, 14)),
                   "Fillet trims both lines to the arc", got["lines"])
        lane.check(("DistanceX", 24.0) in got["sizes"] and ("DistanceY", 14.0) in got["sizes"] and got["dof"] == 0,
                   "Fillet keeps the sizes 24 and 14", got["sizes"])
        ended("Fillet", "XBOX", 24, 0)
        open_to_stay(live, "FoamCAD_SketchChamfer")
        undo = live.undo()
        pick(24, 0)
        settle(live, undo)
        undo2 = live.undo()
        pick(0, 14)
        settle(live, undo2)
        got = live.gui(_read("XBOX"))
        live.shot("chamfer")
        lines = got["lines"]
        lane.check(live.undo() - undo == 2 and len(lines) == 6,
                   "one click on each of two corners builds two flat lines", got)
        lane.check(_near(lines[1][1], (22, 0)) and _near(lines[2][0], (24, 2))
                   and _near(lines[3][1], (2, 14)) and _near(lines[4][0], (0, 12)),
                   "Chamfer trims both lines at both corners", lines)
        lane.check(("DistanceX", 24.0) in got["sizes"] and ("DistanceY", 14.0) in got["sizes"] and got["dof"] == 0,
                   "Chamfer keeps the sizes 24 and 14", got["sizes"])
        lane.check(_near(lines[1][0], (0, 0)) and _near(lines[2][1], (24, 11)), "the rest of the shape stays", lines)
        live.keys("ctrl+z", wait_ms=1200)
        lane.check(len(live.gui(_read("XBOX"))["lines"]) == 5, "Undo takes back one chamfer",
                   live.gui(_read("XBOX"))["lines"])
        live.esc_to_idle()
        live.gui(_arm("XBOX"))
        time.sleep(0.5)
        live.open_tool("FoamCAD_SketchChamfer", wait_ms=1500)
        undo = live.undo()
        pick(0, 14)
        settle(live, undo)
        got = live.gui(_read("XBOX"))
        lane.check(live.undo() - undo == 1 and len(got["lines"]) == 6, "Chamfer by a single click builds one flat line", got)
        ended("Chamfer", "XBOX", 0, 0)

    def pairs(tool, action, key):
        """A crossing pair, a pair that stops short and a third pair, each picked line by line."""
        name = "X" + key
        start(name, _draw(name, [((-26, 12), (-10, 12)), ((-14, 16), (-14, 2)),       # cross at (-14, 12)
                                 ((4, 12), (14, 12)), ((18, 8), (18, 0)),             # would meet at (18, 12)
                                 ((-26, -6), (-10, -6)), ((-14, -2), (-14, -16))]))   # cross at (-14, -6)
        open_to_stay(live, action)
        cut = 3.0 if tool == "Fillet" else 2.0
        undo = live.undo()
        for first, second in (((-22, 12), (-14, 5)), ((7, 12), (18, 3)), ((-22, -6), (-14, -12))):
            now = live.undo()
            pick(*first)
            pick(*second)
            settle(live, now)
            time.sleep(0.4)
            got = live.gui(_read(name))
            lane.check(not got["selected"], "%s: nothing stays selected after a pair (BUG-4684)" % tool, got["selected"])
        lane.check(live.gui(_dock_open("FoamCADSketch" + tool)), "%s: a double click keeps the tool after each pair" % tool)
        got = live.gui(_read(name))
        live.shot(name.lower())
        lines = got["lines"]
        lane.check(live.undo() - undo == 3, "%s: three pairs, three undo steps" % tool, live.undo() - undo)
        lane.check(len(got["arcs"]) == 3 if tool == "Fillet" else len(lines) == 9,
                   "%s: one new curve or line per pair" % tool, got)
        lane.check(_near(lines[1][0], (-26, 12)) and _near(lines[1][1], (-14 - cut, 12))
                   and _near(lines[2][0], (-14, 12 - cut)) and _near(lines[2][1], (-14, 2)),
                   "%s: crossing lines are cut back, the picked sides stay" % tool, lines)
        lane.check(_near(lines[3][1], (18 - cut, 12)) and _near(lines[4][0], (18, 12 - cut)),
                   "%s: lines that stop short are carried on to the corner" % tool, lines)
        lane.check(_near(lines[5][1], (-14 - cut, -6)) and _near(lines[6][0], (-14, -6 - cut)),
                   "%s: the third pair joins its own two lines" % tool, lines)

    live.gui(_prefs)
    section("sized corners", corners)
    section("fillet pairs", lambda: pairs("Fillet", "FoamCAD_SketchFillet", "FPAIR"))
    section("chamfer pairs", lambda: pairs("Chamfer", "FoamCAD_SketchChamfer", "CPAIR"))


L.run(scenario, NAME, timeout=600)
