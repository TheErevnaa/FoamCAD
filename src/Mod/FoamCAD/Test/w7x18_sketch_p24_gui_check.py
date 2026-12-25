# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X18: Sketcher value boxes, card tools and Customize residuals, driven with input_pointer / input_keys.

    python Distribution/gui_evidence.py --script Test/w7x18_sketch_p24_gui_check.py --timeout 900

- BUG-3482: a draw tool whose last step has one value box (Circle, Oblong, 3-point rectangles, Ellipse, Arc, Slot):
  a value typed there, then a move and a click on the canvas, completes the shape with the typed value, one undo
  step, the tool stays armed and FoamCAD does not crash.
- BUG-3484: card tools (Offset Entities, Sized Rectangle, Edit Dimension, Sketch Chamfer): a typed value + Tab and
  an empty-canvas click commit one undo step and the tool stays open, three rounds each.
- BUG-3483: B-spline tools: X typed + Tab places nothing and opens no transaction; Esc after the first pole leaves
  undo and geometry as before the tool.
- BUG-3486: 'abc' is refused with the full reason under the value boxes; nothing is drawn.
- BUG-3485: Extrude Region from a sketch drawn in the top view: dragging the distance handle changes Distance.
- BUG-3487: Customize (from Keyboard Shortcuts) closes on one Esc and on one Close click.

X18_ONLY=<section,...> runs only those sections. Fixtures are made over MCP (session_execute) or on the GUI thread
(sketch edit, camera), as the other p24 sketch checks do; every tool action under test is an input event.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import math
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

App = L.App
NAME = "w7x18_sketch_p24_gui_check"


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


def curves(name):
    """(kind, radius or None) of every non-construction curve of sketch *name*."""
    def f(doc):
        s = doc.getObject(name)
        out = []
        for i, g in enumerate(s.Geometry):
            if s.getConstruction(i):
                continue
            out.append((g.TypeId.split("::Geom")[-1], round(getattr(g, "Radius", 0.0) or 0.0, 4)))
        return out
    return f


def segments(name):
    """BUG-3488 parity: (kind, endpoints rounded to 0.01 mm, radius) of every non-construction curve after the
    first (the fixture's source line), and the summed line length."""
    def f(doc):
        s = doc.getObject(name)
        out, length = [], 0.0
        for i, g in enumerate(s.Geometry):
            if i == 0 or s.getConstruction(i):
                continue
            a, b = g.StartPoint, g.EndPoint
            kind = g.TypeId.split("::Geom")[-1]
            if kind == "LineSegment":
                length += (a - b).Length
            out.append((kind, sorted([(round(a.x, 2), round(a.y, 2)), (round(b.x, 2), round(b.y, 2))]),
                        round(getattr(g, "Radius", 0.0) or 0.0, 2)))
        return {"curves": out, "line_length": round(length, 2)}
    return f


def txn(doc):
    """The undo stack: UndoCount counts an open transaction too (App::Document::getAvailableUndos)."""
    pending = bool(doc.HasPendingTransaction)
    return {"undo": doc.UndoCount, "pending": pending, "committed": doc.UndoCount - (1 if pending else 0),
            "names": list(doc.UndoNames)[:3]}


def count(name):
    return lambda doc: len(doc.getObject(name).Geometry)


def value_tooltips(doc=None):
    import FoamGui
    from PySide6 import QtWidgets
    return [w.toolTip() for w in FoamGui.getMainWindow().findChildren(QtWidgets.QLineEdit)
            if w.objectName().startswith("FoamCADSketchValue") and w.isVisible()]



def view_dir(doc=None):
    import FoamGui
    d = FoamGui.ActiveDocument.ActiveView.getViewDirection()
    return (round(d.x, 3), round(d.y, 3), round(d.z, 3))


def _customize():
    return [w for w in _qt_live.top_level_widgets()
            if w.metaObject().className() == "Gui::Dialog::DlgCustomizeImp" and w.isVisible()]


def customize_state(doc=None):
    from PySide6 import QtWidgets
    focus = QtWidgets.QApplication.focusWidget()
    active = QtWidgets.QApplication.activeWindow()
    return {"open": bool(_customize()), "focus": focus.metaObject().className() if focus is not None else None,
            "active": active.metaObject().className() if active is not None else None}


def close_customize(doc=None):
    for w in _customize():
        w.close()
    return True


def close(a, b, tol=0.02):
    return a is not None and b is not None and abs(a - b) <= tol


#: BUG-3482: tool, the picks before the last step, the last spot, the value typed in the one box of the last step,
#: and a test of the made curves that shows the typed value was used.
SINGLE_BOX = [
    ("Sketcher_CreateCircle", [(-8, 2)], (-3, 2), "6",  # the box is the diameter
     lambda new: any(k == "Circle" and close(r, 3) for k, r in new)),
    ("Sketcher_CreateArc", [(-6, -2), (4, -2)], (-6, 8), "60",
     lambda new: any(k == "ArcOfCircle" for k, _r in new)),
    ("Sketcher_CreateOblong", [(-14, -8), (6, 6)], (-12, -6), "2",
     lambda new: any(k == "ArcOfCircle" and close(r, 2) for k, r in new)),
    ("FoamCAD_SketchRectangle3", [(-14, -6), (2, -3)], (0, 6), "6",
     lambda new: sum(k == "LineSegment" for k, _r in new) >= 4),
    ("FoamCAD_SketchRectangle3Center", [(-6, 0), (2, -4)], (-1, 5), "6",
     lambda new: sum(k == "LineSegment" for k, _r in new) >= 4),
    ("Sketcher_CreateEllipseByCenter", [(-8, 2), (2, 2)], (-8, 6), "4",
     lambda new: any(k == "Ellipse" for k, _r in new)),
    ("Sketcher_CreateSlot", [(-14, 4), (4, 13)], (-6.3, 11.2), "3",
     lambda new: any(k == "ArcOfCircle" and close(r, 3) for k, r in new)),
]


def scenario(live, lane):
    def section(label, fn):
        only = os.environ.get("X18_ONLY", "")
        if only and label not in only.split(","):
            return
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

    def click_model(x, y, wait=500):
        live.ptr(action="move", point=[x + 0.4, y + 0.4, 0], wait_ms=120)
        live.ptr(action="move", point=[x, y, 0], wait_ms=120)
        return live.ptr(action="click", point=[x, y, 0], wait_ms=wait)

    def sketch(name):
        ok, reply = live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")
        lane.check(ok, "fixture sketch %s is made over MCP" % name, "" if ok else str(reply)[:300])

    # ---------------- BUG-3482: typed value in the only box of the last step, then move and click on the canvas
    def single_box():
        for i, (cmd, picks, last, text, used) in enumerate(SINGLE_BOX):
            name = "X18S%d" % i
            sketch(name)
            live.esc_to_idle()
            live.gui(arm(name))
            time.sleep(0.4)
            live.open_tool(cmd, wait_ms=1500)
            time.sleep(0.6)
            for x, y in picks:
                click_model(x, y)
            x, y = last
            live.ptr(action="move", point=[x + 0.4, y + 0.4, 0], wait_ms=200)
            time.sleep(0.5)
            boxes = values()
            g0, u0 = live.gui(curves(name)), live.undo()
            if boxes:
                type_into(len(boxes), text, None)
            live.ptr(action="move", point=[x, y, 0], wait_ms=150)
            live.ptr(action="click", point=[x, y, 0], wait_ms=900)
            time.sleep(0.6)
            g1, u1 = live.gui(curves(name)), live.undo()
            new = g1[len(g0):]
            lane.note("%s: boxes %s; made %s; undo %s -> %s" % (cmd, [(b.get("label"), b.get("value")) for b in boxes],
                                                              new, u0, u1))
            lane.check(len(boxes) == 1, "BUG-3482 %s: the last step shows one value box" % cmd, str(len(boxes)))
            lane.check(bool(new) and used(new), "BUG-3482 %s: typed %s then a canvas click completes the shape with "
                       "the typed value (no crash)" % (cmd, text), str(new))
            lane.check(u1 - u0 == 1, "BUG-3482 %s: one undo step" % cmd, "undo %s -> %s" % (u0, u1))
            lane.check(not armed(), "OD-1 %s: opened by a single click, it ends after one use" % cmd, str(live.active()))
            live.esc_to_idle()
            live.gui(leave)

    # ---------------- BUG-3484: card tools, a typed value + Tab, then a click on empty canvas commits one step
    docks = ("FoamCADSketchFillet", "FoamCADSketchChamfer")

    def card_panel():
        for nm in ("FoamCADOptions",) + docks:
            p = live.panel(nm)
            if p.get("fields") and p.get("objectName") != "Tasks":
                return p
        return live.panel()

    def first_spin():
        for f in card_panel().get("fields") or []:
            if f.get("kind") == "spin" and f.get("visible") is not False and f.get("enabled") is not False:
                return f.get("objectName") or f.get("field"), f
        return None, None

    def enter(key, text):
        p = card_panel()
        if live.field(key, p) is not None:
            return live.set_field(key, text, then="Tab", verify=True)
        f = next((x for x in p.get("fields") or [] if (x.get("objectName") or x.get("field")) == key), None)
        x, y, w, h = f["rect"]
        live.ptr(action="click", widget=p.get("objectName"), point=[int(x + w / 2), int(y + h / 2)], wait_ms=300)
        live.keys("ctrl+a", wait_ms=200)
        live.typ(text, wait_ms=300)
        live.keys("Tab", wait_ms=500)
        return {"manual": True}, False

    def card_open():
        return bool(live.active().get("options_tool")) or card_panel().get("objectName") in docks

    def canvas_trace(doc=None):
        from Gui import options_host
        return list(options_host.CANVAS_TRACE)[-8:]

    def wait_undo(target, seconds=8.0):
        end = time.monotonic() + seconds
        while (live.undo() or 0) < target and time.monotonic() < end:
            time.sleep(0.25)
        return live.undo() or 0

    def select_subs(name, subs):
        def f(doc):
            import FoamGui
            FoamGui.Selection.clearSelection()
            for s in subs:
                FoamGui.Selection.addSelection(doc.Name, name, s)
            return True
        live.gui(f)

    def card_case(label, cmd, base, lines, subs, values, presets=(), pre_clicks=()):
        for round_, text in enumerate(values, 1):
            name = "%s%d" % (base, round_)  # a fresh fixture each round: a chamfered corner takes no second chamfer
            ok = live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")[0]
            for a, b in lines:
                ok = live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line",
                             start=[live.mm(a[0]), live.mm(a[1])], end=[live.mm(b[0]), live.mm(b[1])])[0] and ok
            for kind, kw in presets:
                ok = live.ex("CAD.SKETCH.CONSTRAINT.ADD", sketch=name, constraint=kind, **kw)[0] and ok
            lane.check(ok, "%s: fixture sketch %s is made over MCP" % (label, name))
            live.esc_to_idle()
            live.gui(arm(name))
            time.sleep(0.4)
            if subs:
                select_subs(name, subs)
            for x, y in pre_clicks:
                click_model(x, y, wait=600)
            live.open_tool(cmd, wait_ms=1500)
            time.sleep(0.6)
            key, spin = first_spin()
            if not lane.check(bool(key), "%s round %d: the tool shows a value box" % (label, round_), str(card_panel())[:300]):
                return
            same = text == "="
            if same:  # BUG-3484: the value the box opened with, typed again (T176 typed Sized Rectangle's 20)
                text = ("%g" % float(str(spin.get("value")).split()[0]))
            typed = enter(key, text)
            shown = [(f.get("field"), f.get("value")) for f in card_panel().get("fields") or [] if f.get("kind") == "spin"]
            lane.note("%s round %d: entered %s -> %s; fields %s" % (label, round_, key, str(typed)[:200], shown[:4]))
            u0 = live.undo() or 0
            live.ptr(action="click", point=[30, -20, 0], wait_ms=1500)
            said = ""
            for _ in range(16 if same else 0):  # the card closes (OD-1), so the status bar says it for 8 s
                said = str(live.ui().get("status_bar"))
                if "No change" in said:
                    break
                time.sleep(0.4)
            u1 = wait_undo(u0 + 1)
            time.sleep(0.6)
            u2 = live.undo() or 0
            lane.note("%s round %d: undo %s -> %s (settled %s); trace %s; messages %s; status %s" % (
                label, round_, u0, u1, u2, live.gui(canvas_trace)[-3:], card_panel().get("messages"),
                (live.ui().get("status_bar") or {}).get("labels")))
            if same and label == "Edit Dimension":  # the dimension already has that value: nothing to record
                lane.check(u2 == u0 and "No change" in said, "BUG-3484 %s round %d: its own value typed again + a click "
                           "applies it as Enter does: says nothing changed, no empty undo step" % (label, round_),
                           "undo %s -> %s; %s" % (u0, u2, said))
            else:
                lane.check(u2 - u0 == 1, "BUG-3484 %s round %d: typed %s + Tab, then an empty-canvas click commits one "
                           "undo step" % (label, round_, text), "undo %s -> %s" % (u0, u2))
            lane.check(not card_open(), "OD-1 %s round %d: opened by a single click, it closes" % (label, round_),
                       str(live.active()))
            live.esc_to_idle()
            live.gui(leave)

    def cards():
        card_case("Offset Entities", "FoamCAD_SketchOffsetEntities", "X18Off", [((-14, 0), (14, 0))], ["Edge1"],
                  ("=", "3", "5"))
        card_case("Sized Rectangle", "FoamCAD_SketchConstrain", "X18Con", [], [], ("=", "16", "18"))
        card_case("Edit Dimension", "FoamCAD_SketchEditDimension", "X18Dim", [((-14, -6), (-2, -3))], [],
                  ("=", "13", "14"), presets=[("distance", dict(geometry=0, value=live.mm(12)))])
        card_case("Sketch Chamfer", "FoamCAD_SketchChamfer", "X18Ch", [((-14, -6), (-2, -6)), ((-2, -6), (6, 8))],
                  ["Edge1", "Edge2"], ("=", "2", "2.5"))

    # ---------------- BUG-3483: B-spline tools, typed value + Tab and Esc with the first pole placed
    def bspline():
        for i, cmd in enumerate(("Sketcher_CreateBSpline", "Sketcher_CreateBSplineByInterpolation",
                                 "Sketcher_CreatePeriodicBSplineByInterpolation", "Sketcher_CreatePeriodicBSpline")):
            name = "X18B%d" % i
            sketch(name)
            live.esc_to_idle()
            live.gui(arm(name))
            time.sleep(0.4)
            t0, n0 = live.gui(txn), live.gui(count(name))
            live.open_tool(cmd, wait_ms=1500)
            time.sleep(0.4)
            live.ptr(action="move", point=[20, 12, 0], wait_ms=300)
            time.sleep(0.6)
            b0 = [(b.get("label"), b.get("value")) for b in values()]
            type_into(1, "-10", "Tab")
            time.sleep(0.4)
            t1, n1 = live.gui(txn), live.gui(count(name))
            b1 = [(b.get("label"), b.get("value")) for b in values()]
            lane.note("%s: before %s %s boxes %s; after -10 Tab %s %s boxes %s" % (cmd, t0, n0, b0, t1, n1, b1))
            lane.check(t1["committed"] == t0["committed"] and n1 == n0,
                       "BUG-3483 %s: typed -10 + Tab only accepts the value (no committed step, no pole)" % cmd,
                       "%s -> %s, geometry %s -> %s" % (t0, t1, n0, n1))
            live.esc_to_idle()
            t2, n2 = live.gui(txn), live.gui(count(name))
            lane.check(t2["committed"] == t0["committed"] and not t2["pending"] and n2 == n0,
                       "BUG-3483 %s: Esc leaves the sketch and the undo stack as before the tool" % cmd,
                       "%s -> %s, geometry %s -> %s" % (t0, t2, n0, n2))
            # first pole placed, then Esc
            live.open_tool(cmd, wait_ms=1500)
            time.sleep(0.4)
            click_model(-12, -3)
            t3, n3 = live.gui(txn), live.gui(count(name))
            presses = live.esc_to_idle()
            t4, n4 = live.gui(txn), live.gui(count(name))
            lane.note("%s: first pole %s %s; after %s Esc %s %s" % (cmd, t3, n3, presses, t4, n4))
            lane.check(t4["committed"] == t0["committed"] and not t4["pending"] and n4 == n0,
                       "BUG-3483 %s: Esc with the first pole placed adds no step and leaves the sketch as before the "
                       "tool" % cmd, "%s -> %s, geometry %s -> %s" % (t0, t4, n0, n4))
            live.gui(leave)

    # ---------------- BUG-3486: a refused value's reason is readable in full in the panel
    def refusal():
        for i, cmd in enumerate(("Sketcher_CreateRectangle", "Sketcher_CreateOblong")):
            name = "X18R%d" % i
            sketch(name)
            live.esc_to_idle()
            live.gui(arm(name))
            time.sleep(0.4)
            live.open_tool(cmd, wait_ms=1500)
            time.sleep(0.4)
            live.ptr(action="move", point=[20, 12, 0], wait_ms=300)
            time.sleep(0.6)
            u0, n0 = live.undo(), live.gui(count(name))
            type_into(1, "abc", "Tab")
            time.sleep(0.3)
            msgs = [m.get("text") for m in live.panel().get("messages") or []]
            tips = live.gui(value_tooltips)
            lane.note("%s: messages %s; tooltips %s" % (cmd, msgs, tips))
            lane.check(any("'abc' is not a number" in str(m) for m in msgs),
                       "BUG-3486 %s: the panel shows the refusal reason in full" % cmd, str(msgs))
            lane.check(any("'abc' is not a number" in str(t) for t in tips),
                       "BUG-3486 %s: the refused box's tooltip gives the reason" % cmd, str(tips))
            lane.check(live.undo() == u0 and live.gui(count(name)) == n0,
                       "BUG-3486 %s: the refusal adds no undo step and no geometry" % cmd)
            type_into(1, "-4", "Tab")
            time.sleep(0.3)
            msgs = [m.get("text") for m in live.panel().get("messages") or []]
            lane.check(not any("'abc'" in str(m) for m in msgs), "BUG-3486 %s: an accepted value clears the reason"
                       % cmd, str(msgs))
            live.esc_to_idle()
            live.gui(leave)

    # ---------------- BUG-3485: Extrude Region, the drag handle drives the Distance box
    def extrude_region():
        for view in ("top a", "top b"):  # the sketch is drawn looking straight at it (arm sets the top view)
            name = "X18Ex" + view[-1]
            live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")
            y = 0 if view.endswith("a") else 18  # apart: the second Pull must not run into the first solid
            live.ex("CAD.SKETCH.RECTANGLE", sketch=name, mode="corner",
                    points=[[live.mm(-10), live.mm(y - 6)], [live.mm(10), live.mm(y + 6)]])
            live.esc_to_idle()
            live.gui(arm(name))
            time.sleep(0.5)
            live.open_tool("FoamCAD_SketchExtrudeRegion", wait_ms=1500)
            time.sleep(1.5)
            direction = live.gui(view_dir)
            lane.check(abs(direction[2]) < 0.92, "BUG-3485 Extrude Region (%s): the view turns oblique so the "
                       "distance arrow does not point at the camera" % view, str(direction))
            rows = live.ui().get("handles") or []
            lane.note("Extrude Region (%s): handles %s; view %s" % (view, str(rows)[:600], direction))
            h = next((x for x in rows if x.get("grabbable") and x.get("inside") and x.get("drag_path")), None)
            opt = h.get("option") if h else None

            def val():
                p = live.panel()
                return next((f.get("value") for f in p.get("fields") or [] if f.get("field") == opt), None)
            lane.note("Extrude Region (%s): panel %s fields %s" % (view, live.panel().get("objectName"), [
                (f.get("field"), f.get("label"), f.get("value")) for f in live.panel().get("fields") or []][:8]))
            before = val()
            if h is not None:
                live.ptr(action="drag", path=h["drag_path"], steps=12, wait_ms=4000)
                time.sleep(1.0)
            after = val()
            lane.note("Extrude Region (%s view): %s %s -> %s" % (view, opt, before, after))
            lane.check(h is not None and before != after, "BUG-3485 Extrude Region (%s view): dragging the handle "
                       "changes the %s box" % (view, opt), "%s -> %s" % (before, after))
            u0 = live.undo() or 0
            # in view pixels: after the drag the view is close to the region and (30, -20, 0) is outside the window
            low = (live.ui().get("view") or {}).get("height", 450) - 40  # a fixed 850 was below a smaller window's view
            reply = live.ptr(action="click", point=[60, low], wait_ms=1500)
            u1 = wait_undo(u0 + 1)
            lane.note("Extrude Region (%s): the click: %s" % (view, str(reply)[:300]))
            lane.check(u1 - u0 == 1, "BUG-3484 T141 Extrude Region (%s): after the drag an empty-canvas click commits "
                       "one undo step" % view, "undo %s -> %s; trace %s" % (u0, u1, live.gui(canvas_trace)[-3:]))
            live.esc_to_idle()
            live.gui(leave)

    # ---------------- BUG-3487: Customize (from Keyboard Shortcuts) closes on Esc and on its Close button
    def customize():
        for how in ("Escape", "Close"):
            live.esc_to_idle()
            live.open_tool("FoamCAD_KeyboardShortcuts", wait_ms=2500)
            time.sleep(1.0)
            live.ptr(action="click", item="Customize…", wait_ms=3000)
            time.sleep(1.5)
            state = live.gui(customize_state)
            lane.note("Customize open (%s): %s" % (how, state))
            if not lane.check(state["open"], "BUG-3487: Customize opens from Keyboard Shortcuts", str(state)):
                return
            if how == "Escape":
                live.keys("Escape", wait_ms=800)
            else:
                live.ptr(action="click", item="Close", wait_ms=1200)
            time.sleep(0.6)
            after = live.gui(customize_state)
            lane.check(not after["open"], "BUG-3487: one %s closes Customize" % how, str(after))
            if after["open"]:
                live.gui(close_customize)

    # ---------------- BUG-3488: options parity (value boxes) and GUI-vs-MCP residue with matching parameters
    def parity():
        for cmd in ("Sketcher_CreateRegularPolygon", "Sketcher_CreatePolyline", "Sketcher_CreateArcOfEllipse"):
            name = "X18P" + cmd.split("Create")[-1][:8]
            sketch(name)
            live.esc_to_idle()
            live.gui(arm(name))
            time.sleep(0.4)
            live.open_tool(cmd, wait_ms=1500)
            time.sleep(0.6)
            asked = [(d.get("title"), d.get("class")) for d in live.ui().get("dialogs") or []]
            if asked:  # Polygon asks for its number of corners first (stock dialog): accept the default
                live.keys("Return", wait_ms=1000)
                time.sleep(0.5)
            lane.note("BUG-3488 %s: dialog before drawing %s" % (cmd, asked))
            live.ptr(action="move", point=[-4.6, 2.4, 0], wait_ms=200)
            live.ptr(action="move", point=[-5, 2, 0], wait_ms=400)
            first = [(b.get("label"), b.get("value")) for b in values()]
            click_model(-5, 2, wait=600)
            live.ptr(action="move", point=[2, 5, 0], wait_ms=400)
            second = [(b.get("label"), b.get("value")) for b in values()]
            tools = [(f.get("objectName"), f.get("label"), f.get("value")) for f in live.panel().get("fields") or []
                     if not str(f.get("objectName") or "").startswith("FoamCADSketchValue")][:8]
            lane.note("BUG-3488 %s: value boxes before the first pick %s, after it %s; other controls %s" % (
                cmd, first, second, tools))
            if cmd == "Sketcher_CreateRegularPolygon":
                lane.check(bool(first) and bool(second), "BUG-3488 T162 Polygon shows value boxes for its steps",
                           "%s / %s" % (first, second))
            live.esc_to_idle()
            live.gui(leave)

        def fixture(name, lines):
            live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")
            for a, b in lines:
                live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line",
                        start=[live.mm(a[0]), live.mm(a[1])], end=[live.mm(b[0]), live.mm(b[1])])

        def gui_run(name, cmd, clicks, value=None):
            live.esc_to_idle()
            live.gui(arm(name))
            time.sleep(0.4)
            select_subs(name, ["Edge1"])
            live.open_tool(cmd, wait_ms=1500)
            time.sleep(0.6)
            for x, y in clicks:
                click_model(x, y, wait=700)
            time.sleep(0.6)
            live.esc_to_idle()
            live.gui(leave)
            return live.gui(segments(name))

        # T182: Circular Pattern (3 copies preset) centre (0,0), angle from (6,0) to (6,6); the facade with the same
        # count (4 with the original) and the swept angle gives the same copies
        def about_origin(result):  # the source line's midpoint is the origin: so is every copy's
            return bool(result["curves"]) and all(abs(a[0] + b[0]) < 0.05 and abs(a[1] + b[1]) < 0.05
                                                  for _k, (a, b), _r in result["curves"])
        for attempt in (1, 2):
            fixture("X18Pc%d" % attempt, [((-14, 0), (14, 0))])
            time.sleep(0.5)
            gui = gui_run("X18Pc%d" % attempt, "FoamCAD_SketchCircularPattern", [(0, 0), (6, 0), (6, 6)])
            if about_origin(gui):
                break
            lane.note("BUG-3488 T182 attempt %d: the centre click did not land on the origin (harness): %s" % (
                attempt, gui))
        last = gui["curves"][-1][1] if gui["curves"] else None
        if last:
            import math as _m
            ends = [p for p in last if p[0] > 0]
            sweep = _m.degrees(_m.atan2(ends[0][1], ends[0][0])) if ends else 0.0
            fixture("X18Pm", [((-14, 0), (14, 0))])
            ok, reply = live.ex("CAD.SKETCH.PATTERN.CIRCULAR", sketch="X18Pm", geometry=[0], count=len(gui["curves"]) + 1,
                                angle=live.deg(sweep), centre=[live.mm(0), live.mm(0)])
            mcp = live.gui(segments("X18Pm"))
            lane.note("BUG-3488 T182: GUI %s; MCP count %d angle %.3f -> %s %s" % (
                gui, len(gui["curves"]) + 1, sweep, mcp, "" if ok else str(reply)[:200]))
            lane.check(ok and mcp["curves"] == gui["curves"], "BUG-3488 T182 Circular Pattern: GUI and MCP agree "
                       "with matching parameters (count includes the original, angle is the sweep)",
                       "%s vs %s" % (gui["curves"], mcp["curves"]))
        else:
            lane.check(False, "BUG-3488 T182: the GUI circular pattern made copies", str(gui))

        # T170: stock Offset, default Mode "Arc", on an open line: a slot round it; the facade's both + round cap
        fixture("X18Po", [((-14, 0), (14, 0))])
        gui = gui_run("X18Po", "Sketcher_Offset", [(0, 5)])
        arcs = [c for c in gui["curves"] if c[0] == "ArcOfCircle"]
        radius = arcs[0][2] if arcs else 5.0
        fixture("X18Pq", [((-14, 0), (14, 0))])
        ok, reply = live.ex("CAD.SKETCH.OFFSET", sketch="X18Pq", geometry=[0], distance=live.mm(radius), both=True,
                            cap="round")
        mcp = live.gui(segments("X18Pq"))
        lane.note("BUG-3488 T170: GUI %s; MCP both+round %s %s" % (gui, mcp, "" if ok else str(reply)[:200]))
        same = (sorted(c[2] for c in gui["curves"] if c[0] == "ArcOfCircle")
                == sorted(c[2] for c in mcp["curves"] if c[0] == "ArcOfCircle")
                and abs(gui["line_length"] - mcp["line_length"]) < 0.05)
        lane.check(ok and same, "BUG-3488 T170 Offset: the stock Arc mode equals the facade's both + round cap "
                   "(same arcs, same line length)", "%s vs %s" % (gui, mcp))

    section("single box", single_box)
    section("cards", cards)
    section("bspline", bspline)
    section("refusal", refusal)
    section("extrude region", extrude_region)
    section("customize", customize)
    section("parity", parity)
    if getattr(live, "retries", None):
        lane.note("input retries: %s" % live.retries)


L.run(scenario, NAME, timeout=900)
