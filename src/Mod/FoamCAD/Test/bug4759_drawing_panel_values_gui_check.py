# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: the drawing panels show and send what is on them (PLAN-037 lane b2).

BUG-4759 Hatch > edit opens on the chosen hatch's own values, so changing one leaves the rest; BUG-4792 a change of
Kind in the Annotation panel brings that kind's fields; BUG-4795 a typed 0 is sent (margin, gaps, reference); BUG-4848 a
note's leader is drawn to its edge, on a turned view too.
Run: Distribution/gui_evidence.py --script Test/bug4759_drawing_panel_values_gui_check.py --json <out>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)  # these modules run their scenario at import: not here
try:
    import p24_w3a_route_gui_check as R  # noqa: E402
    import w3f_drawing_p24_gui_check as W  # noqa: E402
finally:
    L.run = _run
import FoamApp as App  # noqa: E402
from p24_live import on_gui  # noqa: E402

REC = W.RECORDER


def number(value):
    value = value[0] if isinstance(value, (list, tuple)) else value
    try:
        return float(getattr(value, "value", value))
    except (TypeError, ValueError):
        return None


def scenario(live, lane):
    REC.install()
    s = W.Sheet(live, lane)
    choose = R.Run(live, lane).choose
    doc = live.made["document"]

    def obj(name, *props):
        def read():
            o = App.getDocument(doc).getObject(name)
            return None if o is None else [getattr(o, p) for p in props]
        return on_gui(read)

    def sent(mark, op):
        return [c["params"] for c in REC.commits(mark) if c["command_id"] == op]

    def shows(key):
        return (live.field(key) or {}).get("value")

    def open_tool(action, *select):
        live.esc_to_idle()
        live.select(*select)
        live.open_tool(action)
        s.settle(lambda: bool(live.panel().get("fields")), 10)
        return live.undo()

    def finish(undo0, button=True):
        """Done (or Enter), then Esc to idle; the undo steps made."""
        if button:
            live.commit("Done", wait_ms=2500)
        else:
            live.keys("Return", wait_ms=2500)
        s.settle(lambda: live.undo() > undo0, 15)
        live.esc_to_idle()
        return live.undo() - undo0

    try:
        live.esc_to_idle()
        solid = live.feature("Part1", lambda Part, V: Part.makeBox(100, 40, 30).cut(
            Part.makeCylinder(8, 30, V(30, 20, 0))))
        for op, kw in (("DRAWING.NEW_SHEET", dict(name="Sheet1")),
                       ("DRAWING.VIEW.BASE", dict(sheet="Sheet1", source=[solid], direction="top", scale=1.0, name="Top",
                                                  x=live.mm(150), y=live.mm(150))),
                       ("DRAWING.HATCH", dict(action="add", view="Top", face="Face0", pattern="square", scale=2.0,
                                              name="Fill"))):
            ok, reply = live.ex(op, **kw)
            lane.check(ok, "fixture: %s" % op, "" if ok else str(reply)[:200])
        lane.check(s.open_page("Sheet1"), "the sheet page is open")
        time.sleep(1.0)
        live.tab(live.ribbon["FoamCAD_DrawingNote"][0])
        time.sleep(1.0)

        # ---- BUG-4759
        hatch = lambda: obj("Fill", "NamePattern", "ScalePattern", "PatternRotation")  # noqa: E731
        first = hatch()
        undo0 = open_tool("FoamCAD_DrawingHatch")
        lane.check(choose("action", "edit") and choose("hatch", "Fill"), "4759: edit and the hatch are chosen",
                   [shows("action"), shows("hatch")])
        lane.check(shows("pattern") == "square" and number(shows("scale")) == 2.0 and shows("face") == "Face0",
                   "4759: the panel shows the chosen hatch's own values",
                   [shows(k) for k in ("pattern", "scale", "rotation", "face")])
        live.shot("4759-edit")
        live.set_field("rotation", "45", then=None)
        steps = finish(undo0, button=False)
        now = hatch()
        lane.check(steps == 1 and now[:2] == first[:2] and abs(now[2] - 45.0) < 1e-6,
                   "4759: only the rotation typed, Enter: pattern and scale stay, one step", [first, now, steps])
        live.keys("Ctrl+Z", wait_ms=1500)
        s.settle(lambda: hatch() == first, 10)
        lane.check(hatch() == first, "4759: one Undo takes it back", hatch())
        live.ex("DRAWING.HATCH", action="edit", hatch="Fill", rotation=live.deg(45))
        undo0 = open_tool("FoamCAD_DrawingHatch")
        choose("action", "edit"), choose("hatch", "Fill")
        lane.check(abs((number(shows("rotation")) or 0) - 45.0) < 1e-6, "4759: the panel shows the rotation of 45",
                   shows("rotation"))
        live.set_field("rotation", "0", then="Tab")
        steps = finish(undo0)
        lane.check(steps == 1 and hatch() == first, "4759: a rotation typed back to 0 is taken", [hatch(), steps])
        undo0 = open_tool("FoamCAD_DrawingHatch")
        choose("action", "edit"), choose("hatch", "Fill")
        live.keys("Escape", wait_ms=800)
        live.esc_to_idle()
        lane.check(hatch() == first and live.undo() == undo0, "4759: Esc leaves the hatch as it was", hatch())

        # ---- BUG-4792
        undo0 = open_tool("FoamCAD_DrawingNote", "Top")
        live.set_field("x", "250", then="Tab")
        lane.check(choose("kind", "datum"), "4792: Kind is changed to datum", shows("kind"))
        s.settle(lambda: live.has_key("letter"), 6)
        keys = live.field_keys()
        live.shot("4792-datum")
        lane.check("letter" in keys and "text" not in keys, "4792: Note, then Datum: the Datum fields appear",
                   sorted(keys))
        lane.check(shows("kind") == "datum" and shows("view") == "Top" and number(shows("x")) == 250.0,
                   "4792: the kind, the view and the typed X are kept", [shows(k) for k in ("kind", "view", "x")])
        live.set_field("letter", "C", then="Tab")
        live.set_field("y", "60", then=None)
        mark = REC.mark()
        steps = finish(undo0, button=False)
        got = sent(mark, "DRAWING.ANNOTATE")
        lane.check(steps == 1 and bool(got) and got[-1].get("kind") == "datum" and got[-1].get("letter") == "C",
                   "4792: Enter places the datum, one step", [steps, got])
        undo0 = open_tool("FoamCAD_DrawingNote", "Top")
        lane.check(shows("kind") == "note" and live.has_key("text"), "4792: the Note button opens on a note again",
                   shows("kind"))
        choose("kind", "weld")
        s.settle(lambda: live.has_key("weld_type"), 6)
        lane.check(live.has_key("weld_type") and not live.has_key("letter"), "4792: and the weld fields appear",
                   sorted(live.field_keys()))
        live.keys("Escape", wait_ms=800)
        lane.check(not live.active().get("options_tool") and live.undo() == undo0,
                   "4792: one Esc closes the panel, nothing is made", live.active())

        # ---- BUG-4848: a leader is drawn from its edge to its note
        def ink(points):
            """Whether the page draws a line through the middle of the leader's first leg."""
            from PySide6 import QtCore, QtGui
            (x0, y0), (x1, y1) = points[0], points[1]
            x, y, r = (x0 + x1) / 2.0, (y0 + y1) / 2.0, 1.0
            image = QtGui.QImage(40, 40, QtGui.QImage.Format_RGB32)
            image.fill(QtGui.QColor("white"))
            painter = QtGui.QPainter(image)
            W._page().scene().render(painter, QtCore.QRectF(0, 0, 40, 40),
                                     QtCore.QRectF((x - r) * 10, -(y + r) * 10, 20 * r, 20 * r))
            painter.end()
            return sum(image.pixelColor(i, j).lightness() < 128 for i in range(40) for j in range(40))
        for turn in (0, 30):
            name = "Lead%d" % turn

            def turned(d, turn=turn):
                d.getObject("Top").Rotation = turn
                d.recompute()
            live.gui(turned)
            time.sleep(1.0)
            ok, reply = live.ex("DRAWING.ANNOTATE", kind="note", view="Top", edge=on_gui(lambda: next(
                "%s.Edge%d" % (solid, i) for i, e in enumerate(App.getDocument(doc).getObject(solid).Shape.Edges, 1)
                if abs(e.CenterOfMass.x - 100) < 1e-6 and abs(e.CenterOfMass.y - 20) < 1e-6 and e.CenterOfMass.z > 29)),
                text="N", name=name, x=live.mm(240), y=live.mm(200))
            time.sleep(1.5)

            def look():
                from foamcad.drawing import dims_ext as DX
                d = App.getDocument(doc)
                lead = d.getObject(getattr(d.getObject(name), "FcLeader", ""))
                pts = [tuple(p) for p in DX.leader_drawn(lead)]
                return pts, ink(pts), lead.AutoHorizontal
            pts, dark, level = on_gui(look) if ok else ((), 0, None)
            lane.check(ok and dark > 5, "4848: the leader is drawn from its edge to its note (view turned %d)" % turn,
                       [pts, dark, "AutoHorizontal %s" % level] if ok else str(reply)[:200])
        live.shot("4848-leaders")
        live.gui(lambda d: (setattr(d.getObject("Top"), "Rotation", 0), d.recompute()))  # Broken wants it straight

        # ---- BUG-4795
        for action, op, before in (("FoamCAD_DrawingProjectedView", "DRAWING.VIEW.PROJECTED", ()),
                                   ("FoamCAD_DrawingSection", "DRAWING.VIEW.SECTION", ()),
                                   ("FoamCAD_DrawingBroken", "DRAWING.VIEW.BROKEN", ())):
            mark = REC.mark()
            undo0 = open_tool(action, "Top")
            live.set_field("gap", "0", then="Tab")
            steps = finish(undo0)
            got = sent(mark, op)
            lane.check(steps == 1 and bool(got) and number(got[-1].get("gap")) == 0.0,
                       "4795: %s sends a gap of 0" % op, [steps, got])
            live.ex("DRAWING.REFRESH")
        for margin in ("0", "20"):
            path = live.folder / ("margin%s.pdf" % margin)
            mark = REC.mark()
            undo0 = open_tool("FoamCAD_DrawingPrint")
            live.set_field("path", str(path).replace("\\", "/"), then="Tab")
            choose("paper", "A4"), choose("scale", "fit")
            live.set_field("margin", margin, then="Tab")
            live.commit("Done", wait_ms=2500)
            s.settle(path.exists, 20)
            live.esc_to_idle()
            got = sent(mark, "DRAWING.PRINT")
            lane.check(path.exists() and bool(got) and number(got[-1].get("margin")) == float(margin),
                       "4795: Print sends a margin of %s" % margin, got)

        # the reference of a two-reference dimension: the second one is under review
        def raw(cut):
            def shape(Part, V):
                box = Part.makeBox(100, 50, 20, V(300, 0, 0))
                return box.cut(Part.makeBox(20, 15, 20, V(340, -5, 10))) if cut else box
            return shape
        live.feature("Raw", raw(False))

        def edge_at(z):
            shape = App.getDocument(doc).getObject("Raw").Shape
            return next("Raw.Edge%d" % i for i, e in enumerate(shape.Edges, 1) if abs(e.Length - 100) < 1e-6
                        and abs(e.CenterOfMass.y) < 1e-6 and abs(e.CenterOfMass.z - z) < 1e-6)
        low, high = on_gui(lambda: (edge_at(0), edge_at(20)))
        live.ex("DRAWING.VIEW.BASE", sheet="Sheet1", source=["Raw"], direction="front", name="RawFront",
                x=live.mm(300), y=live.mm(250))
        ok, reply = live.ex("DRAWING.DIMENSION", view="RawFront", edge=low, edge2=high, kind="distance", name="Rev")
        lane.check(ok, "fixture: a distance between two edges", "" if ok else str(reply)[:200])

        def split(d):
            import Part
            d.getObject("Raw").Shape = raw(True)(Part, App.Vector)
            d.recompute()
        live.gui(split)
        live.ex("DRAWING.REFRESH")
        lane.check(s.settle(lambda: obj("Rev", "FcStatus") == ["review"], 10), "fixture: its second edge is split",
                   obj("Rev", "FcStatus"))
        undo0 = open_tool("FoamCAD_DrawingResolve")
        lane.check(number(shows("reference")) == 1.0, "4795: Reference opens on the one under review",
                   shows("reference"))
        mark = REC.mark()
        live.set_field("reference", "0", then="Tab")
        live.commit("Done", wait_ms=2500)
        time.sleep(1.5)
        lane.check(obj("Rev", "FcStatus") == ["review"] and live.undo() == undo0,
                   "4795: a typed reference 0 is asked for, and refused: that one is not split",
                   [obj("Rev", "FcStatus"), (live.panel().get("status") or "")[:160]])
        live.set_field("reference", "1", then="Tab")
        steps = finish(undo0)
        lane.check(steps == 1 and obj("Rev", "FcStatus") == ["ok"], "4795: reference 1 resolves it, one step",
                   [steps, obj("Rev", "FcStatus")])

    finally:
        try:
            live.esc_to_idle()
        except Exception:  # noqa: BLE001
            pass


L.run(scenario, "bug4759_drawing_panel_values", timeout=500)
