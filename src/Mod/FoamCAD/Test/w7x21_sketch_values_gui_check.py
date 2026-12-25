# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X21 (BUG-3488, BUG-3141): Polyline, Arc of Ellipse and Extend on the controller handler pattern.

    python Distribution/gui_evidence.py --script Test/w7x21_sketch_values_gui_check.py --timeout 900

- BUG-3488: Polyline, Arc of Ellipse and Extend (after its edge is picked) show value boxes in Options
  (the tools' on-view parameters, mirrored by Gui/sketch_values.py).
- BUG-3488: typed values place geometry (Polyline length/angle, Arc of Ellipse centre/radii/angles,
  Extend increment), each tool use one undo step.
- BUG-3141: a 3-segment closed Polyline is one undo step.
- BUG-4073 (owner D31): Esc in the middle of a Polyline ends it and keeps its segments; a double click ends it too.

Fixtures are made over MCP (session_execute) or on the GUI thread (sketch edit, camera); every tool action under
test is an input event.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

App = L.App
NAME = "w7x21_sketch_values_gui_check"


def arm(name, height=60):
    def f(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        g = FoamGui.getDocument(doc.Name)
        if g.getInEdit() is not None:
            g.resetEdit()
        g.setEdit(name)
        v = g.ActiveView
        animated = v.isAnimationEnabled()
        v.setAnimationEnabled(False)  # a turn still running moves the camera set below
        v.viewTop()
        v.setAnimationEnabled(animated)
        v.setCameraType("Orthographic")
        v.getCameraNode().height.setValue(height)
        v.getCameraNode().position.setValue(0, 0, 100)
        return g.getInEdit() is not None
    return f


def leave(doc):
    import FoamGui
    g = FoamGui.getDocument(doc.Name)
    if g.getInEdit() is not None:
        g.resetEdit()
    return True


def geo(name):
    def f(doc):
        out = []
        for g in doc.getObject(name).Geometry:
            kind = g.TypeId.split("::Geom")[-1]
            if hasattr(g, "StartPoint"):
                out.append((kind, round(g.StartPoint.x, 4), round(g.StartPoint.y, 4), round(g.EndPoint.x, 4),
                            round(g.EndPoint.y, 4)))
            else:
                out.append((kind,))
        return out
    return f


def close(a, b, tol=0.05):
    return a is not None and b is not None and abs(a - b) <= tol


def scenario(live, lane):
    def section(label, fn):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - one broken section is a failed check, the rest still run
            import traceback
            traceback.print_exc()
            lane.check(False, "%s ran to its end" % label, "%s: %s" % (type(exc).__name__, exc))
        try:
            live.esc_to_idle()
            live.gui(leave)
        except Exception:  # noqa: BLE001
            pass

    def values():
        return [f for f in (live.panel().get("fields") or [])
                if str(f.get("objectName") or "").startswith("FoamCADSketchValue") and f.get("visible") is not False]

    def desc():
        return [(f.get("objectName"), f.get("label"), f.get("value")) for f in values()]

    def type_into(n, text, then):
        live.ptr(action="click", widget="FoamCADSketchValue%d" % n, wait_ms=300)
        live.keys("End", wait_ms=300)
        live.keys("shift+Home", wait_ms=300)
        live.typ(text, wait_ms=300)
        if then:
            live.keys(then, wait_ms=600)

    def sketch(name, *lines):
        ok, reply = live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")
        for a, b in lines:
            ok = live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=[live.mm(a[0]), live.mm(a[1])],
                         end=[live.mm(b[0]), live.mm(b[1])])[0] and ok
        lane.check(ok, "fixture sketch %s is made over MCP" % name, "" if ok else str(reply)[:300])

    def start(name, tool):
        live.esc_to_idle()
        live.gui(arm(name))
        time.sleep(0.4)
        live.open_tool(tool, wait_ms=1500)
        time.sleep(0.6)
        live.ptr(action="move", point=[-20, -20, 0], wait_ms=400)  # into the view, away from the geometry
        time.sleep(0.6)

    def click(x, y, wait=700):
        live.ptr(action="move", point=[x, y, 0], wait_ms=200)
        live.ptr(action="click", point=[x, y, 0], wait_ms=wait)

    # ---------------- BUG-3488 + BUG-3141: Polyline
    def polyline():
        sketch("X21Pl")
        start("X21Pl", "Sketcher_CreatePolyline")
        b0 = desc()
        lane.check(len(b0) >= 2, "BUG-3488: Polyline shows X and Y value boxes for its first point", str(b0))
        u0 = live.undo()
        type_into(1, "0", "Tab")
        type_into(2, "0", "Return")
        time.sleep(0.6)
        b1 = desc()
        lane.note("Polyline boxes: first point %s, segment %s" % (b0, b1))
        lane.check(len(b1) >= 2, "BUG-3488: Polyline shows length and angle value boxes per segment", str(b1))
        type_into(1, "10", "Tab")
        type_into(2, "0", "Return")
        time.sleep(0.8)
        lines = [g for g in live.gui(geo("X21Pl")) if g[0] == "LineSegment"]
        lane.check(len(lines) == 1 and all(close(a, b) for a, b in zip(lines[0][1:], (0, 0, 10, 0))),
                   "BUG-3488: typed length 10, angle 0 make that segment", str(lines))
        lane.check(len(desc()) >= 2, "BUG-3488: the boxes come back for the next segment", str(desc()))
        click(10, 10)
        click(0, 0, wait=1200)  # back on the first point closes the polyline
        time.sleep(0.8)
        lines = [g for g in live.gui(geo("X21Pl")) if g[0] == "LineSegment"]
        u1 = live.undo()
        lane.check(len(lines) == 3, "Polyline: three segments, closed on the first point", str(lines))
        lane.check(u1 - u0 == 1, "BUG-3141: the 3-segment polyline is one undo step", "undo %s -> %s" % (u0, u1))
        # BUG-4073 (owner D31, replaces BUG-3141's revert): Esc ends the chain and keeps its segments, one step.
        start("X21Pl", "Sketcher_CreatePolyline")  # OD-1: the closed polyline was the one use of a single click
        g0, u1 = len(live.gui(geo("X21Pl"))), live.undo()
        click(20, 0)
        click(30, 0)
        click(30, 10, wait=900)
        mid = len(live.gui(geo("X21Pl")))
        live.keys("Escape", wait_ms=900)
        time.sleep(0.6)
        g1, u2 = len(live.gui(geo("X21Pl"))), live.undo()
        lane.check(mid - g0 == 2 and g1 == mid and u2 == u1 + 1,
                   "BUG-4073: Esc in the middle of a polyline ends it and keeps its segments, one undo step",
                   "geometry %s -> %s -> %s, undo %s -> %s" % (g0, mid, g1, u1, u2))
        # BUG-4073: a double click places its segment and ends the chain (the next click starts a new one).
        live.esc_to_idle()
        start("X21Pl", "Sketcher_CreatePolyline")
        # BUG-4073: start() leaves the sketch and edits it again; leaving it is a step of its own (the closed
        # triangle's region sync), so the double click is measured from here, not from before the re-arm.
        u2, names = live.undo(), live.gui(lambda doc: list(doc.UndoNames[:3]))
        lane.note("undo after the re-arm: %s %s" % (u2, names))
        click(40, 0)
        click(50, 0)
        live.ptr(action="move", point=[50, 10, 0], wait_ms=200)
        live.ptr(action="double_click", point=[50, 10, 0], wait_ms=1200)
        time.sleep(0.6)
        g2, u3 = len(live.gui(geo("X21Pl"))), live.undo()
        lane.note("undo after the double click: %s %s" % (u3, live.gui(lambda doc: list(doc.UndoNames[:3]))))
        click(60, 10, wait=900)  # a new chain's first point: no segment
        g3 = len(live.gui(geo("X21Pl")))
        lane.check(g2 - g1 == 2 and u3 == u2 + 1 and g3 == g2,
                   "BUG-4073: a double click ends the polyline, keeping its 2 segments in one undo step",
                   "geometry %s -> %s -> %s, undo %s -> %s" % (g1, g2, g3, u2, u3))
        live.esc_to_idle()

    # ---------------- BUG-3488: Arc of Ellipse
    def arc_of_ellipse():
        sketch("X21Ae")
        start("X21Ae", "Sketcher_CreateArcOfEllipse")
        b0 = desc()
        lane.check(len(b0) >= 2, "BUG-3488: Arc of Ellipse shows centre X and Y value boxes", str(b0))
        u0, g0 = live.undo(), len(live.gui(geo("X21Ae")))
        type_into(1, "0", "Tab")
        type_into(2, "0", "Return")
        time.sleep(0.6)
        b1 = desc()
        type_into(1, "10", "Tab")
        type_into(2, "0", "Return")
        time.sleep(0.6)
        b2 = desc()
        type_into(1, "5", "Tab")
        type_into(2, "30", "Return")
        time.sleep(0.6)
        b3 = desc()
        lane.note("Arc of Ellipse boxes: %s / %s / %s / %s" % (b0, b1, b2, b3))
        lane.check(len(b1) >= 2 and len(b2) >= 2 and len(b3) >= 1,
                   "BUG-3488: Arc of Ellipse shows radius/angle boxes at each step", "%s %s %s" % (b1, b2, b3))
        type_into(1, "200", "Return")
        time.sleep(1.0)
        g = live.gui(geo("X21Ae"))
        arcs = [x for x in g[g0:] if x[0] == "ArcOfEllipse"]
        lane.check(len(arcs) == 1, "BUG-3488: typed values make one arc of ellipse", str(g[g0:]))
        if arcs:
            sx, sy = arcs[0][1], arcs[0][2]
            # start parameter 30 deg on a 10 x 5 ellipse along X: (10 cos 30, 5 sin 30)
            lane.check(close(sx, 8.6603) and close(sy, 2.5), "BUG-3488: the arc starts at the typed parameter angle",
                       str(arcs[0]))
            # end 200 deg typed after start 30 deg: the counter-clockwise sweep end - start (170 deg)
            lane.check(close(arcs[0][3], -9.3969) and close(arcs[0][4], -1.7101),
                       "BUG-3488: the arc ends at the typed end angle, swept end - start", str(arcs[0]))
        lane.check(live.undo() - u0 == 1, "BUG-3488: the arc and its internal geometry are one undo step",
                   "undo %s -> %s" % (u0, live.undo()))

    # ---------------- BUG-3488 + BUG-3459: Extend
    def extend():
        sketch("X21Ex", ((-12, 6), (-2, 6)))
        start("X21Ex", "Sketcher_Extend")
        u0 = live.undo()
        click(-3, 6, wait=900)
        at_click = desc()
        # The increment OVP starts at the pick (the view's box takes the focus there); the Options mirror listed its
        # box only after the pointer moved over the view (run21/run22). A user drags out the extension next.
        live.ptr(action="move", point=[2, 7, 0], wait_ms=600)
        time.sleep(0.4)
        b = desc()
        lane.note("Extend boxes: at the pick %s, after one pointer move %s" % (at_click, b))
        lane.check(len(b) >= 1, "BUG-3488: Extend shows an increment value box after its edge is picked", str(b))
        type_into(1, "5", "Return")
        time.sleep(1.0)
        lines = [g for g in live.gui(geo("X21Ex")) if g[0] == "LineSegment"]
        lane.check(bool(lines) and close(lines[0][3], 3.0), "BUG-3488: typed increment 5 extends the line end to x=3",
                   str(lines))
        lane.check(live.undo() - u0 == 1, "BUG-3459: Extend is one undo step", "undo %s -> %s" % (u0, live.undo()))

    section("polyline", polyline)
    section("arc of ellipse", arc_of_ellipse)
    section("extend", extend)
    if getattr(live, "retries", None):
        lane.note("input retries: %s" % live.retries)


L.run(scenario, NAME, timeout=900)
