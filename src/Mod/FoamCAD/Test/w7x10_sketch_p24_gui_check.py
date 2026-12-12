# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X10: Sketcher and Drafting residuals, driven with input_pointer / input_keys.

    python Distribution/gui_evidence.py --script Test/w7x10_sketch_p24_gui_check.py --timeout 900

- BUG-3428: a sketch draw tool opened from the ribbon shows its value boxes in Options with no pointer move into
  the view (keyboard only), and typed values place the point.
- BUG-3446: the Point tool shows X and Y value boxes; typed X, Tab, Y, Enter places the point exactly, one undo step.
- BUG-3427: the "Sketch tool: type values in Options" status text goes when the tool ends.
- BUG-3445: Rectangle, Slot and Arc completed from typed values, then one Esc ends the tool.
- BUG-3364: the Construction Mode ribbon button shows its state and follows each click.
- BUG-3351: View Sketch in edit turns the camera to the sketch normal; the Snap entry (Grid menu) shows its state.
- BUG-3432: an empty click commits the own-dock Sketch Fillet, read with a bounded wait (three tries).
- BUG-3456: Mirror clicked at once after its edges are selected (after a completed Scale) is armed, shows its
  options and mirrors; the ribbon button is enabled by then.
- BUG-3459: Extend to empty space takes one undo step (the stock auto-constraint step is the second, C++).
- BUG-3352: Convert Entities projects a Box picked in the tree and intersects a body crossing the plane.
- BUG-3353: the card tools' in-canvas handles are listed in ui_state and dragged (Offset Entities, Edit Dimension,
  Sized Rectangle); Fillet, Chamfer, Corner Trim and Convert have none (D9 sub-point 1 N/A).
- BUG-3358: the Drafting Line panel has Name, Layer and Plane, the line gets them in one undo step on that plane;
  the Move panel has Name and Layer.

Fixtures are made over MCP (session_execute) or on the GUI thread (sketch edit, camera, a Draft layer), as the other
p24 sketch checks do; every tool action under test is an input event.
"""
import json
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

App = L.App
NAME = "w7x10_sketch_p24_gui_check"
STATUS = "type values in Options"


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
            if kind == "Point":
                out.append((kind, round(g.X, 4), round(g.Y, 4)))
            elif hasattr(g, "StartPoint"):
                out.append((kind, round(g.StartPoint.x, 4), round(g.StartPoint.y, 4), round(g.EndPoint.x, 4),
                            round(g.EndPoint.y, 4)))
            else:
                out.append((kind,))
        return out
    return f


def select(name, subs):
    def f(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        for s in subs:
            FoamGui.Selection.addSelection(doc.Name, name, s)
        return True
    return f


def hints(doc=None):
    import FoamGui
    from PySide6 import QtWidgets
    label = FoamGui.getMainWindow().findChild(QtWidgets.QLabel, "hintLabel")
    return label.text() if label is not None else ""


def tool_context(doc=None):
    """The status bar's tool text (shown in place of the hints while no hint is up)."""
    from Gui import statusbar
    return list(statusbar._TOOL_CONTEXT)


def cursor_in_view(doc=None):
    """Whether the real cursor is over the 3D view (BUG-3428 is about a pointer that never went there)."""
    import FoamGui
    from PySide6 import QtGui
    view = FoamGui.activeDocument().activeView().graphicsView().viewport()
    return view.rect().contains(view.mapFromGlobal(QtGui.QCursor.pos()))


def button_state(name):
    def f(doc=None):
        import FoamGui
        from PySide6 import QtWidgets
        b = FoamGui.getMainWindow().findChild(QtWidgets.QAbstractButton, name)
        return None if b is None else (b.isCheckable(), b.isChecked())
    return f


def button_enabled(name):
    def f(doc=None):
        import FoamGui
        from PySide6 import QtWidgets
        b = FoamGui.getMainWindow().findChild(QtWidgets.QAbstractButton, name)
        return None if b is None else b.isEnabled()
    return f


def construction(doc=None):
    import FoamGui
    bar = getattr(FoamGui, "draftToolBar", None)
    return None if bar is None else bool(bar.isConstructionMode())


def snap_param(doc=None):
    return bool(App.ParamGet("User parameter:BaseApp/Preferences/Mod/Sketcher/Snap").GetBool("Snap", True))


def view_dir(doc=None):
    import FoamGui
    d = FoamGui.ActiveDocument.ActiveView.getViewDirection()
    return (round(d.x, 3), round(d.y, 3), round(d.z, 3))


def iso(doc=None):
    import FoamGui
    FoamGui.ActiveDocument.ActiveView.viewIsometric()
    return True


def wp_axis(doc=None):
    import WorkingPlane
    a = WorkingPlane.get_working_plane().axis
    return (round(a.x, 3), round(a.y, 3), round(a.z, 3))


def top_plane(doc=None):
    import WorkingPlane
    from draftutils import params
    params.set_param("RelativeMode", False)
    WorkingPlane.get_working_plane().set_to_top()
    return True


def make_layer(doc):
    import Draft
    layer = Draft.make_layer("X10Layer")
    doc.recompute()
    return layer.Name


def combo_text(name):
    def f(doc=None):
        import FoamGui
        from PySide6 import QtWidgets
        c = FoamGui.getMainWindow().findChild(QtWidgets.QComboBox, name)
        return None if c is None else c.currentText()
    return f


def popup_open(doc=None):
    from PySide6 import QtWidgets
    return QtWidgets.QApplication.activePopupWidget() is not None


def layer_members(layer):
    return lambda doc: [o.Name for o in doc.getObject(layer).Group]


def objects(doc):
    return {o.Name: (o.Label, o.TypeId) for o in doc.Objects}


def wire_points(name):
    def f(doc):
        o = doc.getObject(name)
        return [tuple(round(c, 4) for c in o.Placement.multVec(p)) for p in getattr(o, "Points", [])]
    return f


def box_in_sketch_plane(doc):
    """A Box crossing z=0 (for the intersect mode)."""
    import Part
    o = doc.addObject("Part::Feature", "X10Cross")
    o.Shape = Part.makeBox(10, 6, 8, App.Vector(30, 30, -4))
    doc.recompute()
    return o.Name


def close(a, b, tol=0.02):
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

    def status():
        return " | ".join(str(x) for x in ((live.ui().get("status_bar") or {}).get("labels") or []))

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

    def armed():
        t = live.active()
        return bool(t.get("armed") or t.get("options_tool"))

    def wait_undo(target, seconds=15.0):
        end = time.monotonic() + seconds
        while (live.undo() or 0) < target and time.monotonic() < end:
            time.sleep(0.3)
        return live.undo() or 0

    def sketch(name, *lines):
        ok, reply = live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")
        for a, b in lines:
            ok = live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=[live.mm(a[0]), live.mm(a[1])],
                         end=[live.mm(b[0]), live.mm(b[1])])[0] and ok
        lane.check(ok, "fixture sketch %s is made over MCP" % name, "" if ok else str(reply)[:300])

    # ---------------- BUG-3428 + BUG-3446 + BUG-3427: Point, keyboard only
    def point():
        sketch("X10Pt")
        live.esc_to_idle()
        live.gui(arm("X10Pt"))
        time.sleep(0.4)
        live.open_tool("Sketcher_CreatePoint", wait_ms=1500)  # the click is on the ribbon: the cursor stays there
        time.sleep(1.2)
        in_view = live.gui(cursor_in_view)
        boxes = desc()
        live.shot("point-armed")
        lane.note("Point: cursor in the view after the ribbon click: %s; boxes %s; panel %s"
                  % (in_view, boxes, live.panel().get("objectName")))
        lane.check(len(boxes) >= 2, "BUG-3446/3428: Point shows X and Y value boxes with no pointer move into the view",
                   str(boxes))
        ctx = live.gui(tool_context)
        lane.check(STATUS in ctx[1], "Point: the status bar tool text says to type values in Options", str(ctx)[:300])
        u0, g0 = live.undo(), live.gui(geo("X10Pt"))
        type_into(1, "3", "Tab")
        type_into(2, "4", "Return")
        time.sleep(0.8)
        g1, u1 = live.gui(geo("X10Pt")), live.undo()
        new = [g for g in g1[len(g0):] if g[0] == "Point"]
        lane.check(len(new) == 1 and close(new[0][1], 3) and close(new[0][2], 4),
                   "BUG-3446: typed X 3, Y 4 place the point exactly there", "made %s" % g1[len(g0):])
        lane.check(u1 - u0 == 1, "BUG-3446: one undo step", "undo %s -> %s" % (u0, u1))
        live.shot("point-typed")
        live.keys("Escape", wait_ms=800)
        time.sleep(0.6)
        lane.check(not armed() and not live.gui(hints), "Point: one Esc ends the tool",
                   "active %s hints %r" % (live.active(), live.gui(hints)))
        st, ctx = status(), live.gui(tool_context)
        lane.check(STATUS not in st and STATUS not in ctx[1], "BUG-3427: the sketch tool status text goes when the tool "
                   "ends", "labels %s | tool text %s" % (st[:200], ctx))
        lane.check(live.panel().get("objectName") in (None, "") or not values(),
                   "BUG-3446: the value panel goes with the tool", str(live.panel().get("objectName")))

    # ---------------- BUG-3428: Line, keyboard only (the stock widget is hosted; no pointer move)
    def line_keyboard():
        sketch("X10Ln")
        live.esc_to_idle()
        live.gui(arm("X10Ln"))
        time.sleep(0.4)
        live.open_tool("Sketcher_CreateLine", wait_ms=1500)
        time.sleep(1.2)
        in_view = live.gui(cursor_in_view)
        boxes = desc()
        lane.note("Line: cursor in view %s; boxes %s" % (in_view, boxes))
        lane.check(len(boxes) >= 2, "BUG-3428: Line shows its value boxes with no pointer move into the view",
                   str(boxes))
        u0 = live.undo()
        type_into(1, "-6", "Tab")
        type_into(2, "-2", "Return")
        time.sleep(0.5)
        type_into(1, "10", "Tab")
        type_into(2, "0", "Return")
        time.sleep(0.8)
        lines = [g for g in live.gui(geo("X10Ln")) if g[0] == "LineSegment"]
        lane.check(len(lines) == 1 and all(close(a, b) for a, b in zip(lines[0][1:], (-6, -2, 4, -2))),
                   "BUG-3428: keyboard-only X, Y, length, angle make exactly that line", str(lines))
        lane.check(live.undo() - u0 == 1, "BUG-3428: one undo step", "undo %s -> %s" % (u0, live.undo()))
        live.keys("Escape", wait_ms=800)
        time.sleep(0.6)
        st = status()
        lane.check(not armed() and STATUS not in st, "BUG-3427: one Esc ends Line and its status text goes",
                   "active %s status %s" % (live.active(), st[:200]))

    # ---------------- BUG-3445: one Esc after a completed shape
    def one_esc():
        sketch("X10Sh")
        live.esc_to_idle()
        live.gui(arm("X10Sh"))
        time.sleep(0.4)
        for tool, label in (("Sketcher_CreateRectangle", "Rectangle"), ("Sketcher_CreateSlot", "Slot"),
                            ("Sketcher_CreateArc", "Arc")):
            live.open_tool(tool, wait_ms=1500)
            time.sleep(1.0)
            b0 = desc()
            g0, u0 = len(live.gui(geo("X10Sh"))), live.undo()
            type_into(1, "-8", "Tab")
            type_into(2, "-6", "Return")
            time.sleep(0.5)
            b1 = desc()
            type_into(1, "14", "Tab" if len(b1) >= 2 else "Return")
            if len(b1) >= 2:
                type_into(2, "9" if label == "Rectangle" else "30", "Return")
            time.sleep(0.6)
            b2 = desc()
            if label in ("Arc", "Slot") and b2:
                type_into(1, "40" if label == "Arc" else "3", "Return")
                time.sleep(0.6)
            g1, u1 = len(live.gui(geo("X10Sh"))), live.undo()
            lane.note("%s boxes %s / %s / %s" % (label, b0, b1, b2))
            lane.check(g1 > g0 and u1 - u0 == 1, "BUG-3445: %s made from typed values, one undo step" % label,
                       "geometry %s -> %s, undo %s -> %s" % (g0, g1, u0, u1))
            live.keys("Escape", wait_ms=800)
            time.sleep(0.5)
            lane.check(not armed() and live.undo() == u1, "BUG-3445: one Esc ends %s after the shape, no undo step"
                       % label, "active %s undo %s" % (live.active(), live.undo()))
            live.esc_to_idle()

    # ---------------- BUG-3351: View Sketch and Snap
    def view_sketch():
        sketch("X10VS", ((0, 0), (10, 0)))
        live.esc_to_idle()
        live.gui(arm("X10VS"))
        time.sleep(0.4)
        live.gui(iso)
        time.sleep(0.4)
        before = live.gui(view_dir)
        live.open_tool("Sketcher_ViewSketch", wait_ms=1500)
        time.sleep(1.5)
        after = live.gui(view_dir)
        lane.check(before != (0.0, 0.0, -1.0) and after == (0.0, 0.0, -1.0),
                   "BUG-3351: View Sketch in edit turns the camera to the sketch normal",
                   "view direction %s -> %s" % (before, after))
        for round_ in (1, 2):
            was = live.gui(snap_param)
            found, clicked = live.pick("FoamCADRibbon_Sketcher_Grid", "Snap")
            time.sleep(0.6)
            now = live.gui(snap_param)
            entries, _out = live.open_menu("FoamCADRibbon_Sketcher_Grid", want="Snap")
            entry = live.entry(entries, "Snap") or {}
            live.keys("Escape", wait_ms=300)
            lane.check(found is not None and now is (not was) and entry.get("checked") is now,
                       "BUG-3351: Snap click %d flips the snap setting and the menu entry shows it" % round_,
                       "setting %s -> %s, entry %s (before click %s)" % (was, now, entry, found))

    # ---------------- BUG-3364: Construction Mode
    def construction_mode():
        live.gui(leave)
        name = "FoamCADRibbon_Draft_ToggleConstructionMode"
        live.open_tool("Draft_Line", wait_ms=1500)  # loads the Draft tool bar the toggle belongs to
        time.sleep(0.8)
        live.esc_to_idle()
        for round_ in (1, 2):
            was = live.gui(construction)
            live.open_tool("Draft_ToggleConstructionMode", wait_ms=1500)
            end = time.monotonic() + 3
            state = live.gui(button_state(name))
            while time.monotonic() < end and not (state and state[1] == live.gui(construction)):
                time.sleep(0.3)
                state = live.gui(button_state(name))
            now = live.gui(construction)
            lane.check(was is not None and now is (not was) and state is not None and state[0] and state[1] is now,
                       "BUG-3364: Construction Mode click %d toggles the mode and the button shows it" % round_,
                       "mode %s -> %s, button (checkable, checked) %s" % (was, now, state))
        live.shot("construction")

    # ---------------- BUG-3432: Sketch Fillet empty click, bounded wait
    def fillet():
        for n in (1, 2, 3):
            name = "X10F%d" % n
            sketch(name, ((-14, -6), (-2, -6)), ((-2, -6), (6, 8)))
            live.esc_to_idle()
            live.gui(arm(name))
            time.sleep(0.4)
            live.gui(select(name, ["Edge1", "Edge2"]))
            live.open_tool("FoamCAD_SketchFillet", wait_ms=1500)
            time.sleep(0.6)
            u = live.undo()
            live.ptr(action="move", point=[25, -18, 0], wait_ms=150)
            t0 = time.monotonic()
            live.ptr(action="click", point=[25, -18, 0], wait_ms=1500)
            got = wait_undo(u + 1)
            took = time.monotonic() - t0
            arcs = [g for g in live.gui(geo(name)) if g[0] in ("ArcOfCircle",)]
            lane.check(got - u == 1 and len(arcs) == 1,
                       "BUG-3432: empty click %d commits Sketch Fillet (1 undo step, one arc)" % n,
                       "undo+%s after %.1f s, arcs %s" % (got - u, took, len(arcs)))
            live.esc_to_idle()
            live.gui(leave)

    # ---------------- BUG-3456: Mirror right after Scale
    def scale_mirror():
        sketch("X10SM", ((4, 4), (12, 4)), ((12, 4), (12, 10)))
        live.esc_to_idle()
        live.gui(arm("X10SM"))
        time.sleep(0.4)
        live.gui(select("X10SM", ["Edge1"]))
        u0, g0 = live.undo(), live.gui(geo("X10SM"))
        live.open_tool("Sketcher_Scale", wait_ms=1500)
        time.sleep(0.8)
        for p in ([4, 4, 0], [8, 4, 0], [12, 4, 0]):
            live.ptr(action="move", point=p, wait_ms=200)
            live.ptr(action="click", point=p, wait_ms=700)
        time.sleep(0.8)
        g1 = live.gui(geo("X10SM"))
        lane.note("Scale: %s -> %s, undo %s -> %s" % (g0, g1, u0, live.undo()))
        lane.check(g1 != g0 and live.undo() - u0 == 1, "BUG-3456: Scale from clicks changes Edge1, one undo step",
                   "%s -> %s" % (g0, g1))
        live.keys("Escape", wait_ms=600)
        presses = 1
        live.gui(select("X10SM", ["Edge1", "Edge2"]))
        enabled = live.gui(button_enabled("FoamCADRibbon_Sketcher_Symmetry"))
        u1, n1 = live.undo(), len(live.gui(geo("X10SM")))
        live.open_tool("Sketcher_Symmetry", wait_ms=1500)
        lane.note("Mirror button enabled when the selection was made: %s" % enabled)
        time.sleep(1.0)
        fields = [(f.get("objectName"), f.get("label"), f.get("value")) for f in live.panel().get("fields") or []
                  if f.get("visible") is not False]
        live.shot("mirror-armed")
        lane.check(armed() and len(fields) >= 1, "BUG-3456: Mirror right after Scale is armed and shows its options",
                   "Esc presses after Scale %s; active %s; fields %s" % (presses, live.active(), fields[:8]))
        live.ptr(action="move", point=[20, 0, 0], wait_ms=300)  # the sketch's horizontal axis
        live.ptr(action="click", point=[20, 0, 0], wait_ms=1000)
        time.sleep(0.8)
        n2 = len(live.gui(geo("X10SM")))
        lane.check(n2 > n1 and live.undo() - u1 == 1, "BUG-3456: Mirror about the axis adds the mirrored copy, one "
                   "undo step", "geometry %s -> %s, undo %s -> %s" % (n1, n2, u1, live.undo()))

    # ---------------- BUG-3459: Extend undo steps
    def extend():
        sketch("X10Ex", ((-12, 6), (-2, 6)))
        live.esc_to_idle()
        live.gui(arm("X10Ex"))
        time.sleep(0.4)
        live.open_tool("Sketcher_Extend", wait_ms=1500)
        time.sleep(0.6)
        u0 = live.undo()
        live.ptr(action="move", point=[-3, 6, 0], wait_ms=200)
        live.ptr(action="click", point=[-3, 6, 0], wait_ms=600)
        live.ptr(action="move", point=[9, 13, 0], wait_ms=400)
        live.ptr(action="click", point=[9, 13, 0], wait_ms=1000)
        time.sleep(0.6)
        lines = [g for g in live.gui(geo("X10Ex")) if g[0] == "LineSegment"]
        names = live.ui().get("document") or {}
        lane.check(bool(lines) and lines[0][3] > -1.0 and live.undo() - u0 == 1,
                   "BUG-3459: Extend to empty space takes one undo step", "line %s undo %s -> %s (%s)" % (
                       lines, u0, live.undo(), names.get("undo_names") or names.get("undo_list") or ""))

    # ---------------- BUG-3352: Convert Entities
    def convert():
        ok, reply = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="X10Box", length=live.mm(10), width=live.mm(6),
                            height=live.mm(4))
        lane.check(ok, "fixture box", "" if ok else str(reply)[:300])
        cross = live.gui(box_in_sketch_plane)
        sketch("X10Cv")
        live.esc_to_idle()
        live.gui(arm("X10Cv", height=120))
        time.sleep(0.4)
        live.tree_select("X10Box")
        live.open_tool("FoamCAD_SketchConvertEntities", wait_ms=1500)
        time.sleep(0.8)
        u0, n0 = live.undo(), len(live.gui(geo("X10Cv")))
        live.shot("convert-project")
        r = live.done(u0)
        n1 = len(live.gui(geo("X10Cv")))
        lane.check(n1 - n0 >= 4 and r["undo"] - u0 == 1,
                   "BUG-3352: Convert (Project) of a Box picked in the tree adds its outline, one undo step",
                   "geometry %s -> %s, %s" % (n0, n1, r))
        live.esc_to_idle()
        live.gui(leave)
        live.gui(arm("X10Cv", height=120))
        time.sleep(0.4)
        live.tree_select(cross)
        live.open_tool("FoamCAD_SketchConvertEntities", wait_ms=1500)
        time.sleep(0.8)
        dock = live.panel().get("objectName") or L.DOCK_NAME
        for _try in range(3):
            f = live.field("mode") or {}
            if str(f.get("value")).lower() == "intersect":
                break
            x, y, w, h = f.get("rect") or (8, 118, 300, 24)
            live.ptr(action="click", widget=dock, point=[x + w // 2, y + h // 2], wait_ms=600)
            live.ptr(action="click", item="intersect", wait_ms=800)
        mode = (live.field("mode") or {}).get("value")
        u1, n1 = live.undo(), len(live.gui(geo("X10Cv")))
        r = live.done(u1)
        g2 = live.gui(geo("X10Cv"))
        lane.check(str(mode).lower() == "intersect" and len(g2) - n1 == 4 and r["undo"] - u1 == 1,
                   "BUG-3352: Convert (Intersect) of a body crossing the plane adds its 4-line section, one undo step",
                   "mode %s geometry %s -> %s %s, %s" % (mode, n1, len(g2), g2[n1:], r))

    # ---------------- BUG-3353: card-tool handles
    def handles():
        sketch("X10Hd", ((-10, 5), (10, 5)), ((10, 5), (10, 15)))
        live.ex("CAD.SKETCH.CONSTRAINT.ADD", sketch="X10Hd", constraint="distance", geometry=0, value=live.mm(20))
        live.esc_to_idle()
        live.gui(arm("X10Hd"))
        time.sleep(0.4)
        found = {}
        for label, action, subs, option in (
                ("Offset Entities", "FoamCAD_SketchOffsetEntities", ["Edge1"], "distance"),
                ("Edit Dimension", "FoamCAD_SketchEditDimension", ["Constraint1"], "value"),
                ("Sketch Fillet", "FoamCAD_SketchFillet", ["Edge1", "Edge2"], None),
                ("Sketch Chamfer", "FoamCAD_SketchChamfer", ["Edge1", "Edge2"], None),
                ("Corner Trim", "FoamCAD_SketchCornerTrim", ["Edge1", "Edge2"], None),
                ("Convert Entities", "FoamCAD_SketchConvertEntities", [], None),
                ("Sized Rectangle", "FoamCAD_SketchConstrain", [], "width")):
            live.esc_to_idle()
            live.gui(select("X10Hd", subs))
            live.open_tool(action, wait_ms=1500)
            time.sleep(1.0)
            state = live.ui()
            rows = state.get("handles") or []
            found[label] = [(h.get("id"), h.get("option")) for h in rows]
            lane.note("%s: tool %s handles %s" % (label, (state.get("active_tool") or {}).get("options_tool"),
                                                   json.dumps(rows)[:600]))
            if option is None:
                lane.check(not rows, "BUG-3353: %s has no in-canvas handle (D9 sub-point 1 N/A)" % label, found[label])
                continue
            row = next((h for h in rows if h.get("option") == option), None)
            if not lane.check(row is not None and row.get("inside") and row.get("grabbable") is True,
                              "BUG-3353: ui_state lists %s's '%s' handle inside the view, grabbable" % (label, option),
                              json.dumps(rows)[:300]):
                continue
            panel = state.get("panel") or {}
            before = next((f.get("value") for f in panel.get("fields") or [] if f.get("field") == option), None)
            reply, err = live.ptr(action="drag", path=row["drag_path"], steps=12, wait_ms=4000)
            time.sleep(1.0)
            after = next((f.get("value") for f in live.panel().get("fields") or [] if f.get("field") == option), None)
            live.shot("handle-%s" % label.replace(" ", "_"))
            lane.check(not err and before != after, "BUG-3353: dragging %s's handle changes '%s' (%s -> %s)"
                       % (label, option, before, after), "" if not err else str(reply)[:300])
        lane.note("handles per card tool: %s" % found)

    # ---------------- BUG-3358: Drafting Name / Layer / Plane
    def draft_placement():
        live.gui(leave)
        live.gui(top_plane)
        layer = live.gui(make_layer)
        before = live.gui(objects)
        live.c.tool("view_set", camera="top", fit="all")
        live.open_tool("Draft_Line", wait_ms=1500)
        time.sleep(1.0)
        widgets = {}
        for key in ("name", "layer", "plane", "plane_offset"):
            probe, err = live.c.tool("input_probe", widget="FoamCADDraftPlacement_" + key)
            widgets[key] = not err
        lane.check(all(widgets.values()), "BUG-3358: the Draft Line panel has Name, Layer, Plane and Offset", widgets)
        live.ptr(action="click", widget="FoamCADDraftPlacement_name", wait_ms=300)
        live.typ("X10Named", wait_ms=300)
        for combo, item in (("FoamCADDraftPlacement_layer", "X10Layer"), ("FoamCADDraftPlacement_plane", "XZ (Front)")):
            for _try in range(4):  # a popup another window closed under the click is opened again
                live.ptr(action="click", widget=combo, wait_ms=500)
                live.ptr(action="click", item=item, wait_ms=800)
                if live.gui(combo_text(combo)) == item:
                    break
                live.keys("Escape", wait_ms=300) if live.gui(popup_open) else None
            lane.note("%s shows %r" % (combo, live.gui(combo_text(combo))))
        time.sleep(0.4)
        axis = live.gui(wp_axis)
        lane.check(axis == (0.0, -1.0, 0.0) or axis == (0.0, 1.0, 0.0), "BUG-3358: Plane XZ (Front) sets the working "
                   "plane for the tool", "axis %s" % (axis,))
        u0 = live.undo()
        for text in ("0,0", "10,5"):
            live.ptr(action="click", widget="xValue", wait_ms=300)
            live.keys("ctrl+a", wait_ms=200)
            live.typ(text, wait_ms=300)
            live.keys("Return", wait_ms=800)
        u1 = wait_undo(u0 + 1)
        time.sleep(0.5)
        new = {n: v for n, v in live.gui(objects).items() if n not in before}
        lines = [n for n, (label, _t) in new.items() if label == "X10Named"]
        pts = live.gui(wire_points(lines[0])) if lines else []
        members = live.gui(layer_members(layer))
        live.shot("draft-line")
        lane.check(len(lines) == 1, "BUG-3358: the line takes the typed Name", str(new))
        lane.check(bool(lines) and lines[0] in members, "BUG-3358: the line is on the chosen layer", str(members))
        lane.check(len(pts) == 2 and close(pts[1][0], 10) and close(pts[1][1], 0) and close(abs(pts[1][2]), 5),
                   "BUG-3358: the typed points lie on the XZ plane", str(pts))
        lane.check(u1 - u0 == 1, "BUG-3358: the line, its name and layer are one undo step", "undo %s -> %s" % (u0, u1))
        lane.check(live.gui(wp_axis) == (0.0, 0.0, 1.0), "BUG-3358: the previous (Top) plane is back after the tool",
                   str(live.gui(wp_axis)))
        live.esc_to_idle()
        # Modify: Name and Layer only
        if lines:
            live.select(lines[0])
        live.open_tool("Draft_Move", wait_ms=1500)
        time.sleep(1.0)
        widgets = {}
        for key in ("name", "layer", "plane"):
            probe, err = live.c.tool("input_probe", widget="FoamCADDraftPlacement_" + key)
            widgets[key] = not err
        lane.check(widgets["name"] and widgets["layer"] and not widgets["plane"],
                   "BUG-3358: the Draft Move panel has Name and Layer (no Plane)", widgets)
        live.esc_to_idle()

    section("point", point)
    section("line keyboard", line_keyboard)
    section("one esc", one_esc)
    section("view sketch", view_sketch)
    section("fillet", fillet)
    section("scale mirror", scale_mirror)
    section("extend", extend)
    section("convert", convert)
    section("handles", handles)
    section("construction", construction_mode)
    section("draft placement", draft_placement)
    if getattr(live, "retries", None):
        lane.note("input retries: %s" % live.retries)


L.run(scenario, NAME, timeout=900)
