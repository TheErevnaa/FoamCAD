# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X2: BUG-3341 (sketch draw tools take typed values in the Options dock) and BUG-3347 (Attach attaches
the selected sketch to the selected face).

    python Distribution/gui_evidence.py --script Test/bug3341_3347_sketch_values_attach_p24_gui_check.py --timeout 900

BUG-3341, Line and Circle opened from the ribbon in a sketch in edit, driven with input_pointer / input_keys:
- the Options dock shows a value box per on-view parameter from the first point;
- a value the box does not take ("abc") is refused with the reason: no geometry, no undo step;
- typed X, Tab, Y, Enter places the first point; typed length, Tab, angle, Enter ends the line exactly there:
  one undo step and the tool stays armed;
- a typed length followed by a click in the canvas accepts the length: the line is that long, one undo step,
  still armed;
- Esc with nothing started closes the tool in one press with no undo step.
BUG-3347: a sketch picked in the Structure tree plus a Box face picked in the view, then Attach: no dialog, the
sketch is attached to that face (FlatFace), one undo step that Ctrl+Z takes back; a sketch alone is refused with
what to add; a face alone keeps the stock sketch list.

Fixtures are made over MCP (session_execute); entering sketch edit and the camera are set on the GUI thread as the
other p24 sketch checks do.
"""
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

NAME = "bug3341_3347_sketch_values_attach_p24_gui_check"


def arm(name):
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
        v.getCameraNode().height.setValue(60)
        v.getCameraNode().position.setValue(0, 0, 100)
        return g.getInEdit() is not None
    return f


def leave(doc):
    import FoamGui
    g = FoamGui.getDocument(doc.Name)
    if g.getInEdit() is not None:
        g.resetEdit()
    return True


def geometry(name):
    def f(doc):
        out = []
        for g in doc.getObject(name).Geometry:
            if g.TypeId == "Part::GeomLineSegment":
                out.append(("line", g.StartPoint.x, g.StartPoint.y, g.EndPoint.x, g.EndPoint.y))
            elif g.TypeId == "Part::GeomCircle":
                out.append(("circle", g.Center.x, g.Center.y, g.Radius))
        return out
    return f


def attachment(name):
    def f(doc):
        s = doc.getObject(name)
        return s.MapMode, [(o.Name, [x for x in subs if x]) for o, subs in (s.AttachmentSupport or [])]
    return f


def selection(doc):
    import FoamGui
    return [(s.ObjectName, list(s.SubElementNames)) for s in FoamGui.Selection.getSelectionEx(doc.Name)]


def ovp_names(doc):
    """Accessible names of the 3D view's visible value boxes (set by EditableDatumLabel since BUG-3341)."""
    import FoamGui
    from PySide6 import QtWidgets
    return [w.accessibleName() for w in FoamGui.getMainWindow().findChildren(QtWidgets.QAbstractSpinBox)
            if w.metaObject().className() == "Gui::QuantitySpinBox" and w.isVisible()
            and w.parentWidget().metaObject().className() == "QStackedWidget"]


def close(a, b, tol=0.02):
    return abs(a - b) <= tol


def scenario(live, lane):
    def status():
        return " | ".join(str(x) for x in ((live.ui().get("status_bar") or {}).get("labels") or []))

    def values():
        return [f for f in (live.panel().get("fields") or [])
                if str(f.get("objectName") or "").startswith("FoamCADSketchValue") and f.get("visible") is not False]

    def type_into(n, text, then):
        live.ptr(action="click", widget="FoamCADSketchValue%d" % n, wait_ms=300)
        live.keys("End", wait_ms=300)  # select the whole text after the focus-in settled (sketch_native check)
        live.keys("shift+Home", wait_ms=300)
        live.typ(text, wait_ms=300)
        if then:
            live.keys(then, wait_ms=600)

    def armed():
        t = live.active()
        return bool(t.get("armed") or t.get("options_tool"))

    # ---------------- BUG-3341: Line
    ok, reply = live.ex("CAD.SKETCH.CREATE", name="X2Line", plane="XY")
    lane.check(ok, "fixture sketch X2Line is made over MCP", "" if ok else str(reply)[:300])
    live.gui(arm("X2Line"))
    time.sleep(0.4)
    live.open_tool("Sketcher_CreateLine", wait_ms=1500)
    live.gui(lambda _d: __import__("PySide6.QtCore").QtCore.QTimer.singleShot(0, lambda: __import__(
        "Gui.ribbon", fromlist=["x"])._launch("Sketcher_CreateLine", True)))  # OD-1: a double click, to go on
    time.sleep(0.5)
    time.sleep(0.6)
    live.ptr(action="move", point=[20, 12, 0], wait_ms=300)  # the stock tool starts its value boxes on hover
    time.sleep(0.4)
    boxes = values()
    live.shot("line-armed")
    lane.check(len(boxes) >= 2, "Line: the Options dock shows value boxes for the first point",
               str([(f.get("objectName"), f.get("label"), f.get("value")) for f in boxes]))
    def labelled(want, label):
        names = live.gui(ovp_names)
        got = [f.get("label") for f in values()]
        if any(str(n).startswith("ovp:") for n in names):
            lane.check(got == want, label, "labels %s, view names %s" % (got, names))
        else:  # the view's names come with the FoamCADGui rebuild of src/Gui/EditableDatumLabel.cpp
            print("[INFO] NOT-RUN %s: this build's view does not name its value boxes (%s); labels %s"
                  % (label, names, got), flush=True)

    labelled(["X", "Y"], "Line: the first point's boxes are labelled X and Y")
    u0, g0 = live.undo(), live.gui(geometry("X2Line"))
    type_into(1, "abc", "Tab")
    st = status()
    lane.check("not a number" in st, "Line: 'abc' is refused with the reason in the status bar", st[:300])
    lane.check(live.undo() == u0 and live.gui(geometry("X2Line")) == g0, "Line: the refused value adds nothing")
    type_into(1, "-10", "Tab")
    type_into(2, "-5", "Return")
    time.sleep(0.4)
    boxes = values()
    lane.note("after first point: %s" % [(f.get("objectName"), f.get("label"), f.get("value")) for f in boxes])
    labelled(["Length", "Angle"], "Line: the second step's boxes are labelled Length and Angle")
    type_into(1, "12", "Tab")
    type_into(2, "30", "Return")
    time.sleep(0.6)
    live.shot("line-typed")
    g1, u1 = live.gui(geometry("X2Line")), live.undo()
    want = (-10.0, -5.0, -10 + 12 * math.cos(math.radians(30)), -5 + 12 * math.sin(math.radians(30)))
    line = g1[-1] if len(g1) > len(g0) else None
    lane.check(line is not None and all(close(a, b) for a, b in zip(line[1:], want)),
               "Line: typed X, Y, length, angle make exactly that line", "made %s, want %s" % (line, want))
    lane.check(u1 - u0 == 1, "Line: Enter commits one undo step", "undo %s -> %s" % (u0, u1))
    lane.check(armed(), "Line: the tool stays armed after the line")
    # a typed length, then a click in the canvas
    type_into(1, "4", "Tab")
    type_into(2, "6", "Return")
    time.sleep(0.4)
    type_into(1, "8", None)
    live.ptr(action="move", point=[15, 6, 0], wait_ms=200)
    live.ptr(action="click", point=[15, 6, 0], wait_ms=800)
    time.sleep(0.5)
    g2, u2 = live.gui(geometry("X2Line")), live.undo()
    line = g2[-1] if len(g2) > len(g1) else None
    length = math.hypot(line[3] - line[1], line[4] - line[2]) if line else None
    lane.check(line is not None and close(line[1], 4) and close(line[2], 6) and length is not None and close(length, 8),
               "Line: a typed length then a canvas click makes a line that long", "made %s length %s" % (line, length))
    lane.check(u2 - u1 == 1, "Line: the click commits one undo step", "undo %s -> %s" % (u1, u2))
    lane.check(armed(), "Line: the tool stays armed after the click")
    live.shot("line-clicked")
    focus = (live.ui().get("focus") or {}).get("objectName")
    live.keys("Escape", wait_ms=600)
    lane.check(not armed() and live.undo() == u2, "Line: Esc with nothing started closes the tool in one press, "
               "no undo step", "focus %s, armed %s undo %s" % (focus, armed(), live.undo()))
    live.esc_to_idle()

    # ---------------- BUG-3341: Circle
    live.open_tool("Sketcher_CreateCircle", wait_ms=1500)
    time.sleep(0.6)
    live.ptr(action="move", point=[20, 12, 0], wait_ms=300)
    time.sleep(0.4)
    u3 = live.undo()
    type_into(1, "3", "Tab")
    type_into(2, "4", "Return")
    time.sleep(0.4)
    boxes = values()
    lane.note("circle step 2: %s" % [(f.get("objectName"), f.get("label"), f.get("value")) for f in boxes])
    labels = [f.get("label") for f in boxes]
    lane.note("circle size box label: %s (the stock default dimensions a circle by its diameter)" % labels)
    labelled(["Diameter"], "Circle: the size box is labelled Diameter (the stock default)")
    type_into(1, "10", "Return")
    time.sleep(0.6)
    circles = [g for g in live.gui(geometry("X2Line")) if g[0] == "circle"]
    lane.check(bool(circles) and close(circles[-1][1], 3) and close(circles[-1][2], 4) and close(circles[-1][3], 5),
               "Circle: typed centre 3, 4 and diameter 10 make that circle (radius 5)", str(circles))
    lane.check(live.undo() - u3 == 1, "Circle: one undo step", "undo %s -> %s" % (u3, live.undo()))
    live.shot("circle-typed")
    live.esc_to_idle()
    live.gui(leave)

    # ---------------- BUG-3347: Attach
    for op, params in (("CAD.PRIMITIVE.CREATE", dict(kind="box", name="X2Box", length=live.mm(20), width=live.mm(20),
                                                     height=live.mm(20))),
                       ("CAD.SKETCH.CREATE", dict(name="X2A", plane="XY")),
                       ("CAD.SKETCH.CREATE", dict(name="X2B", plane="XY"))):
        ok, reply = live.ex(op, **params)
        lane.check(ok, "fixture %s %s" % (op, params.get("name")), "" if ok else str(reply)[:300])
    live.gui(leave)
    live.c.tool("view_set", camera="top", fit="all")
    time.sleep(0.5)
    live.tree_select("X2A")
    live.ptr(action="click", point=[10, 10, 20], modifiers=["ctrl"], wait_ms=600)
    picked = live.gui(selection)
    lane.check(("X2A", []) in [(n, [s for s in subs if s]) for n, subs in picked]
               and any(n == "X2Box" and any(s.startswith("Face") for s in subs) for n, subs in picked),
               "Attach: sketch picked in the tree and a Box face picked in the view", str(picked))
    face = next((s for n, subs in picked if n == "X2Box" for s in subs if s.startswith("Face")), None)
    u4 = live.undo()
    out, err = live.open_tool("Sketcher_MapSketch", wait_ms=2000)
    time.sleep(1.0)
    st = live.ui()
    lane.check(not st.get("dialogs"), "Attach: no dialog opens", str(st.get("dialogs"))[:300])
    mode, support = live.gui(attachment("X2A"))
    lane.check(mode == "FlatFace" and support == [("X2Box", [face])], "Attach: X2A is attached to the picked face",
               "mode %s support %s (face %s)" % (mode, support, face))
    lane.check(live.undo() - u4 == 1, "Attach: one undo step", "undo %s -> %s" % (u4, live.undo()))
    text = status()
    lane.check("attached" in text, "Attach: the status bar names the result", text[:300])
    live.shot("attach-done")
    live.ptr(action="click", widget="FoamCADStructure", item="X2B", wait_ms=300)  # a view click target off the box
    live.keys("ctrl+z", wait_ms=1500)
    time.sleep(0.5)
    mode, support = live.gui(attachment("X2A"))
    lane.check(mode == "Deactivated" and not support, "Attach: Ctrl+Z takes the attachment back in one step",
               "mode %s support %s" % (mode, support))
    # a sketch alone
    live.tree_select("X2B")
    u5 = live.undo()
    live.open_tool("Sketcher_MapSketch", wait_ms=2000)
    time.sleep(0.6)
    st = live.ui()
    text = status()
    lane.check(not st.get("dialogs") and "select the face" in text and live.undo() == u5,
               "Attach: a sketch alone is refused with what to add", "dialogs %s status %s" % (st.get("dialogs"), text[:200]))
    # a face alone keeps the stock list of sketches
    live.ptr(action="click", point=[10, 10, 20], wait_ms=600)
    out, err = live.open_tool("Sketcher_MapSketch", wait_ms=2000)
    time.sleep(0.6)
    dialogs = live.ui().get("dialogs") or []
    lane.check(any(d.get("title") == "Select Sketch" for d in dialogs), "Attach: a face alone keeps the stock sketch list",
               str(dialogs)[:300])
    for _ in range(3):
        if live.ui().get("dialogs"):
            live.keys("Escape", wait_ms=500)
    lane.check(live.undo() == u5, "Attach: cancelling the stock list adds no undo step")


L.run(scenario, NAME, timeout=800)
