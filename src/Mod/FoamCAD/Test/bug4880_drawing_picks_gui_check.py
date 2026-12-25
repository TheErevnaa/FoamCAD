# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: picks and arrows on views that do not show the part as it is (PLAN-037 lane b2).

BUG-4880 an edge clicked in a detail or a broken view is the part's edge, and the note's arrow is drawn on it.
Also, from the first pass: a balloon's arrow on a turned view, Auxiliary View with a gap of 0, and Refresh Drawing on a
drawing whose leaders were made flat by an older version (BUG-4848, BUG-4795).
Run: Distribution/gui_evidence.py --script Test/bug4880_drawing_picks_gui_check.py --json <out>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)  # this module runs its scenario at import: not here
try:
    import w3f_drawing_p24_gui_check as W  # noqa: E402
finally:
    L.run = _run
import FoamApp as App  # noqa: E402
from p24_live import on_gui  # noqa: E402

REC = W.RECORDER


def picture(x, y, r):
    """The page within ``r`` mm of sheet point (x, y), 20 pixels a mm: a set of dark pixels as (mm, mm) offsets."""
    from PySide6 import QtCore, QtGui
    n = int(2 * r * 20)
    image = QtGui.QImage(n, n, QtGui.QImage.Format_RGB32)
    image.fill(QtGui.QColor("white"))
    painter = QtGui.QPainter(image)
    W._page().scene().render(painter, QtCore.QRectF(0, 0, n, n),
                             QtCore.QRectF((x - r) * 10, -(y + r) * 10, 20 * r, 20 * r))
    painter.end()
    return {((i + 0.5) / 20.0 - r, r - (j + 0.5) / 20.0) for i in range(n) for j in range(n)
            if image.pixelColor(i, j).lightness() < 160}


def scenario(live, lane):
    REC.install()
    s = W.Sheet(live, lane)
    doc = live.made["document"]
    d = lambda: App.getDocument(doc)  # noqa: E731

    def corner():
        from PySide6 import QtCore
        at = W._page().mapToScene(QtCore.QPoint(0, 0))
        return round(at.x()), round(at.y())

    def open_tool(action, *select):
        live.esc_to_idle()
        live.select(*select)
        live.open_tool(action)
        s.settle(lambda: bool(live.panel().get("fields")), 10)
        for _ in range(20):  # the page settles beside the panel before it is clicked
            was = on_gui(corner)
            time.sleep(0.4)
            if on_gui(corner) == was:
                break
        return live.undo()

    def finish(undo0):
        live.commit("Done", wait_ms=2500)
        s.settle(lambda: live.undo() > undo0, 15)
        live.esc_to_idle()
        time.sleep(0.8)
        return live.undo() - undo0

    def undone(name):
        live.keys("Ctrl+Z", wait_ms=1500)
        return s.settle(lambda: on_gui(lambda: d().getObject(name)) is None, 10)

    def made(op, **kw):
        ok, reply = live.ex(op, **kw)
        lane.check(ok, "fixture: %s %s" % (op, kw.get("name", "")), "" if ok else str(reply)[:300])
        return ok

    def drawn_at(view, point):
        from foamcad.drawing import dims_ext as DX
        return DX.to_page(d().getObject(view), point)

    try:
        live.esc_to_idle()
        live.feature("Plate", lambda Part, V: Part.makeBox(100, 40, 30).cut(Part.makeCylinder(8, 30, V(30, 20, 0))))
        mm = live.mm
        made("DRAWING.NEW_SHEET", name="Sheet1")
        made("DRAWING.VIEW.BASE", sheet="Sheet1", source=["Plate"], direction="top", scale=1.0, name="Top", x=mm(90),
             y=mm(240))
        lane.check(s.open_page("Sheet1"), "the sheet page is open")
        time.sleep(1.0)
        made("DRAWING.VIEW.DETAIL", base="Top", at=[mm(100), mm(20), mm(30)], radius=mm(12), magnification=2.0, name="Det",
             x=mm(70), y=mm(150))
        made("DRAWING.VIEW.BROKEN", base="Top", start=mm(40), end=mm(70), gap=mm(5), hide_base=False, name="Brk")
        on_gui(lambda: (setattr(d().getObject("Brk"), "X", 250), setattr(d().getObject("Brk"), "Y", 240),
                        d().recompute()))
        time.sleep(1.5)
        live.tab(live.ribbon["FoamCAD_DrawingNote"][0])
        time.sleep(1.0)

        # ---- BUG-4880
        right = on_gui(lambda: {"Edge%d" % i for i, e in enumerate(d().getObject("Plate").Shape.Edges, 1)
                                if abs(e.CenterOfMass.x - 100) < 1e-6 and abs(e.CenterOfMass.y - 20) < 1e-6})
        for view, name in (("Brk", "InBroken"), ("Det", "InDetail")):
            undo0 = open_tool("FoamCAD_DrawingNote")
            s.click(*on_gui(lambda view=view: drawn_at(view, (100, 27, 30))))
            time.sleep(0.6)
            field = (live.field("edge") or {}).get("value")
            lane.check(str(field).startswith(view + ".Edge"), "4880: a click on the edge in %s picks it" % view, field)
            live.set_field("text", name, then="Tab")
            live.set_field("name", name, then="Tab")
            steps = finish(undo0)

            def look(view=view, name=name):
                from foamcad.drawing import dims_ext as DX
                note = d().getObject(name)
                if note is None or not note.FcLeader:
                    return None
                tip = DX.leader_drawn(d().getObject(note.FcLeader))[0]
                # the edge runs straight up through the tip: ink there, 4 mm above and below it
                return [note.FcSource, note.FcEdge, tip, drawn_at(view, (100, 20, 30)),
                        [len(picture(tip[0], tip[1] + k, 0.6)) for k in (-4, 4)]]
            got = on_gui(look)
            lane.check(steps == 1 and got is not None and got[0] == "Plate" and got[1] in right
                       and all(n > 10 for n in got[4]), "4880: the note in %s is tied to the part's edge and its arrow "
                       "is drawn on it, one step" % view, [steps, got or (live.panel().get("status") or "")[:200]])
            live.shot("4880-" + view)
            lane.check(undone(name), "4880: one Undo takes the note in %s back" % view)
        undo0 = open_tool("FoamCAD_DrawingNote")
        s.click(*on_gui(lambda: drawn_at("Det", (100, 27, 30))))
        live.keys("Escape", wait_ms=600)
        lane.check(not live.active().get("options_tool") and live.undo() == undo0,
                   "4880: one Esc after a pick closes the tool, nothing is made", live.active())

        # ---- a drawing of an older version: its leader is flat
        made("DRAWING.ANNOTATE", kind="note", view="Top", edge="Plate." + min(right), text="Old", name="Old")

        def middle():
            from foamcad.drawing import dims_ext as DX
            lead = d().getObject(d().getObject("Old").FcLeader)
            (x0, y0), (x1, y1) = DX.leader_drawn(lead)[:2]
            return [bool(lead.AutoHorizontal), len(picture((x0 + x1) / 2, (y0 + y1) / 2, 0.6))]

        def older():  # as an older drawing opens: nothing is recomputed yet
            lead = d().getObject(d().getObject("Old").FcLeader)
            lead.AutoHorizontal = True
            if "FcTurn" in lead.PropertiesList:
                lead.removeProperty("FcTurn")
            lead.recompute()
        on_gui(older)
        time.sleep(1.0)
        old = on_gui(middle)
        lane.check(old[0] and old[1] < 10, "fixture: the older leader is drawn flat, not to its note", old)
        on_gui(lambda: d().recompute())
        time.sleep(1.0)
        new = on_gui(middle)
        lane.check(not new[0] and new[1] > 10, "4848: a recompute draws an older leader to its note", new)
        on_gui(older)
        time.sleep(1.0)
        undo0 = open_tool("FoamCAD_DrawingRefresh")
        steps = finish(undo0)
        new = on_gui(middle)
        lane.check(steps == 1 and not new[0] and new[1] > 10, "4848: Refresh Drawing draws an older leader to its note, "
                   "one step", [steps, new])
        live.shot("4848-refreshed")
        live.keys("Ctrl+Z", wait_ms=1500)
        # the recompute that follows an Undo refreshes the drawing again, as after every recompute
        lane.check(s.settle(lambda: live.undo() == undo0, 10) and on_gui(middle)[1] > 10,
                   "4848: one Undo takes the step back, the leader stays drawn to its note", on_gui(middle))

        # ---- the view is turned under a note that is there
        on_gui(lambda: (d().recompute(), setattr(d().getObject("Top"), "Rotation", 25), d().recompute()))
        time.sleep(1.0)
        lane.check(on_gui(middle)[1] > 10, "4848: a note's leader is drawn to it after its view is turned", on_gui(middle))
        live.shot("4848-turned")

        # ---- BUG-4929: the detail of the turned view, and its circle on that view
        def turned_detail():
            import math
            a = math.radians(25)
            x, y = (float(getattr(d().getObject("Det"), k)) for k in "XY")
            along = [len(picture(x - k * math.sin(a), y + k * math.cos(a), 0.6)) for k in (-10, -5, 5, 10)]
            x, y = drawn_at("Top", (100, 20, 30))
            ring = [bool(picture(x + 12 * math.cos(a + t / 10.0), y + 12 * math.sin(a + t / 10.0), 0.6))
                    for t in range(-12, 13)]  # the half outside the part
            return along, sum(ring)
        s.settle(lambda: on_gui(turned_detail)[1] > 12, 10)
        along, ring = on_gui(turned_detail)
        lane.check(min(along) > 10, "4929: the detail of a view turned by 25 degrees shows the edge it was made for, turned",
                   along)
        lane.check(ring > 12, "4929: its circle on the turned view is around that place", ring)
        undo0 = open_tool("FoamCAD_DrawingNote")
        s.click(*on_gui(lambda: drawn_at("Det", (100, 24, 30))))
        time.sleep(0.6)
        live.set_field("text", "InTurned", then="Tab")
        live.set_field("name", "InTurned", then="Tab")
        steps = finish(undo0)
        edge = on_gui(lambda: getattr(d().getObject("InTurned"), "FcEdge", None))
        lane.check(steps == 1 and edge in right, "4929: an edge clicked in that detail gets its note, one step",
                   [steps, edge, (live.panel().get("status") or "")[:200]])
        lane.check(undone("InTurned"), "4929: one Undo takes the note back")
        on_gui(lambda: (setattr(d().getObject("Top"), "Rotation", 0), d().recompute()))
        time.sleep(1.0)
        lane.check(on_gui(middle)[1] > 10, "4848: and after it is turned back", on_gui(middle))

        # ---- Auxiliary View, gap 0
        def apart():
            boxes = []
            for v in (d().getObject("Top"), d().getObject("Aux")):
                edges = [e.BoundBox for e in v.getVisibleEdges()]
                boxes.append((float(v.X) + min(b.XMin for b in edges), float(v.X) + max(b.XMax for b in edges),
                              float(v.Y) + min(b.YMin for b in edges), float(v.Y) + max(b.YMax for b in edges)))
            (a, b, c, e), (f, g, h, i) = boxes
            return round(max(f - b, a - g, h - e, c - i), 3)
        gaps = {}
        for gap in ("0", "12"):
            mark = REC.mark()
            undo0 = open_tool("FoamCAD_DrawingAuxiliary", "Top", "Plate." + min(right))
            live.set_field("gap", gap, then="Tab")
            live.set_field("name", "Aux", then="Tab")
            steps = finish(undo0)
            sent = [c["params"].get("gap") for c in REC.commits(mark) if c["command_id"] == "DRAWING.VIEW.AUXILIARY"]
            there = s.settle(lambda: on_gui(lambda: d().getObject("Aux") is not None
                                            and len(d().getObject("Aux").getVisibleEdges()) > 0), 10)
            gaps[gap] = [steps, str(sent), on_gui(apart) if there else (live.panel().get("status") or "")[:200]]
            live.shot("4795-aux-%s" % gap)
            undone("Aux")
        lane.check(all(v[0] == 1 and v[2] != "" for v in gaps.values()) and not isinstance(gaps["0"][2], str)
                   and gaps["12"][2] - gaps["0"][2] > 11.9 and abs(gaps["0"][2]) < 0.1,
                   "4795: Auxiliary View with a gap of 0 touches its base, 12 is 12 mm further", gaps)

        # ---- a balloon on a turned view
        made("CAD.ASSEMBLY.CREATE", name="Asm")
        made("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Plate", name="L1")
        made("DRAWING.VIEW.BASE", sheet="Sheet1", assembly="Asm", direction="front", name="VA", scale=1.0, x=mm(200),
             y=mm(140))
        made("DRAWING.BOM", sheet="Sheet1", assembly="Asm", name="Bom0")
        # off centre: a second part, so that the turn moves the arrow
        live.feature("Pin", lambda Part, V: Part.makeBox(10, 10, 10, V(100, 0, 0)))
        made("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Pin", name="L2")
        made("DRAWING.REFRESH")
        on_gui(lambda: (setattr(d().getObject("VA"), "Rotation", 40), d().recompute()))
        time.sleep(1.5)
        at = on_gui(lambda: drawn_at("VA", (105, 5, 5)))
        before = on_gui(lambda: picture(at[0], at[1], 4.0))
        undo0 = open_tool("FoamCAD_DrawingBalloon", "VA", "Pin")
        live.set_field("part", "Pin", then="Tab")
        live.set_field("name", "Ball", then="Tab")
        steps = finish(undo0)
        ball = on_gui(lambda: None if d().getObject("Ball") is None else d().getObject("Ball").SourceView.Name)
        after = on_gui(lambda: picture(at[0], at[1], 4.0))
        ink = after - before
        near = min((abs(x) + abs(y) for x, y in ink), default=None)
        lane.check(steps == 1 and ball == "VA" and near is not None and near < 0.8
                   and max(sum(1 for x, y in ink if x * a + y * b > 1.5) for a, b in ((1, 0), (-1, 0), (0, 1), (0, -1))),
                   "4848: the balloon's arrow points at its part on a view turned by 40 degrees, one step",
                   [steps, ball, at, near, len(ink), (live.panel().get("status") or "")[:160]])
        live.shot("4848-balloon")
        lane.check(undone("Ball"), "4848: one Undo takes the balloon back")
    finally:
        try:
            live.esc_to_idle()
        except Exception:  # noqa: BLE001
            pass


L.run(scenario, "bug4880_drawing_picks", timeout=500)
