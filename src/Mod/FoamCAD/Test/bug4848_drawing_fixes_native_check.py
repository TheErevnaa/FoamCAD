# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check, PLAN-037 lane b2: drawing faults of the wiring audit.

BUG-4849 an outline pick took the mirrored edge; BUG-4848 a view's rotation was ignored when an edge picked on the
sheet was matched and when leaders, notes and balloons were placed; BUG-4854 section letters were counted per section
kind and only plane sections had a caption and stayed on the paper; BUG-4851 Refresh Drawing wrote today over a typed
date; BUG-4852 the texts of a vertical series were mirrored; BUG-4853 deleting a crop left the views in the sheet's
corner; BUG-4858 a hatch jumped to another area when the view's faces were renumbered; BUG-4860 a dimension of a turned
sketch was imported with another value; BUG-4867 a deleted note left its leader; BUG-4868 a new revision row moved the
table back; BUG-4869 one of x and y alone was dropped; BUG-4871 a removed hatch was not in the result; BUG-4880 no pick
in a detail or broken view was taken; BUG-4929 a detail of a turned view showed another place; the printed circle
of a detail of a broken view was at the unbroken place; BUG-4951 the rows of a series and of Auto Dimension on a detail or
a broken view were placed by the size of the whole part; BUG-4952 a hatch on a detail lost its area when the base was turned.

Every expected number is the fixture's own.
Run: python Distribution/run_checks.py --filter bug4848_drawing_fixes_native_check --no-units
"""

from __future__ import annotations

import math
import sys
from pathlib import Path
from uuid import uuid4

for extra in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import FoamApp  # noqa: E402
import Part  # noqa: E402

sys.modules["__main__"].App = FoamApp  # TechDraw removes a view's children with a line run in __main__

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.drawing import dims_ext as DX, handlers as HD, sheet_refs as SR  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
MM = lambda v: Quantity(float(v), "mm")  # noqa: E731
passed = failed = 0
lines = []  # printed together at the end: the console's recompute progress would push them out of the record


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    lines.append("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % (detail,)) if detail != "" else ""))


def new_session():
    doc = FoamApp.newDocument("Dw%s" % uuid4().hex[:6])
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    return doc, facade


def run(facade, operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def must(facade, operation, **params):
    result = run(facade, operation, **params)
    if not result.succeeded:
        raise RuntimeError("%s: %s" % (operation, result.message))
    return result


def payload(result, kind):
    return next((a.payload for a in reversed(result.artifacts) if a.kind == kind), {})


def raw(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def prism(points, depth):
    """A solid of an XZ outline, ``depth`` along +y."""
    pts = [V(x, 0, z) for x, z in points]
    return Part.Face(Part.makePolygon(pts + pts[:1])).extrude(V(0, depth, 0))


def stepped():
    """60 wide at the bottom, 40 at the top (the step is on the right), 30 high, 20 deep."""
    return prism([(0, 0), (60, 0), (60, 12), (40, 12), (40, 30), (0, 30)], 20)


def sheet_of(facade, source, direction="front", **more):
    sheet = payload(must(facade, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape"), "drawing_sheet")["sheet"]
    must(facade, "DRAWING.VIEW.BASE", sheet=sheet, source=source, direction=direction, name="Front",
         **dict({"scale": 1.0}, **more))
    return sheet


def drawn_edges(view):
    """[(index, (x, y) of the midpoint, (dx, dy), length)] of the view's own edges: sheet sense, unscaled."""
    out = []
    for index in range(1000):
        try:
            edge = view.getEdgeByIndex(index)
        except Exception:  # noqa: BLE001 - past the last edge
            break
        if edge is None:
            break
        pts = edge.discretize(9)
        d = pts[-1] - pts[0]
        out.append((index, (pts[4].x, pts[4].y), (d.x, d.y), sum((b - a).Length for a, b in zip(pts, pts[1:]))))
    return out


def find_edge(obj, length, z):
    for number, edge in enumerate(obj.Shape.Edges, 1):
        mid = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2)
        if abs(edge.Length - length) < 1e-6 and abs(mid.z - z) < 1e-6 and abs(mid.y) < 1e-6:
            return "%s.Edge%d" % (obj.Name, number)
    raise RuntimeError("no such edge")


def turn(u, v, degrees):
    a = math.radians(degrees)
    return u * math.cos(a) - v * math.sin(a), u * math.sin(a) + v * math.cos(a)


def near(a, b, tol=1e-3):
    return a is not None and b is not None and all(abs(p - q) <= tol for p, q in zip(a, b))


# ------------------------------------------------------------------ picks


def case_outline_4849():
    doc, facade = new_session()
    solid = Part.makeBox(40, 30, 20).fuse(Part.makeCylinder(20, 30, V(20, 0, 20), V(0, 1, 0))).removeSplitter()
    raw(doc, "Round", solid)
    sheet_of(facade, "Round", "right")  # seen along x: 30 wide, 40 high; the top line is the outline of the round
    view = doc.getObject("Front")
    top = max(drawn_edges(view), key=lambda row: row[1][1])
    check("4849: the top line of the view is the 30 mm outline", abs(top[1][1] - 20) < 1e-3 and abs(top[3] - 30) < 1e-3, top)
    r = run(facade, "DRAWING.DIMENSION", view="Front", edge="Front.Edge%d" % top[0], kind="length")
    check("4849: the outline is refused with the outline message", not r.succeeded and "outline (silhouette)" in r.message,
          payload(r, "drawing_dimension") or r.message[:160])
    low = min(drawn_edges(view), key=lambda row: row[1][1])
    r = run(facade, "DRAWING.DIMENSION", view="Front", edge="Front.Edge%d" % low[0], kind="length")
    check("4849: the real edge at the bottom is still taken", r.succeeded and abs(payload(r, "drawing_dimension")["value_mm"] - 30) < 1e-6,
          r.message)


def agrees(view, rotation):
    """Every drawn line of the view is matched to a model edge drawn exactly there; returns the misses."""
    doc = view.Document
    box = HD._union_box(list(view.Source))
    centre = [(box[i] + box[i + 3]) / 2 for i in range(3)]
    d, x = view.Direction, view.XDirection
    up = d.cross(x)
    misses = []
    rows = drawn_edges(view)
    for index, mid, _d, _length in rows:
        try:
            ref = SR.resolve(view, "Edge", index)
        except SR.SheetRefError as exc:
            misses.append((index, mid, str(exc)[:60]))
            continue
        name, _dot, sub = ref.partition(".")
        p = doc.getObject(name).Shape.getElement(sub).discretize(9)[4] - V(*centre)
        if not near(turn(p.dot(x), p.dot(up), rotation), mid, 1e-2):
            misses.append((index, mid, ref))
    return len(rows), misses


def case_every_view_type():
    doc, facade = new_session()
    raw(doc, "Step", stepped())
    sheet_of(facade, "Step", scale=2.0)
    must(facade, "DRAWING.VIEW.PROJECTED", base="Front", direction="top", name="Top")
    must(facade, "DRAWING.VIEW.PROJECTED", base="Front", direction="right", name="Right")
    must(facade, "DRAWING.VIEW.DETAIL", base="Front", at=[MM(40), MM(0), MM(12)], radius=MM(8), name="Det")
    for name in ("Front", "Top", "Right"):
        for rotation in (0, 180, 30):
            view = doc.getObject(name)
            view.Rotation = rotation
            doc.recompute()
            count, misses = agrees(view, rotation)
            check("4848/4849: view %s turned %d: each of its %d lines is its own model edge" % (name, rotation, count),
                  count >= 4 and not misses, misses)


def reaches(tip, end, text):
    """BUG-4895: the line from ``tip`` runs at the middle of the note's ``text`` and stops at its frame."""
    whole, rest = (text[0] - tip[0], text[1] - tip[1]), (text[0] - end[0], text[1] - end[1])
    straight = abs(whole[0] * rest[1] - whole[1] * rest[0]) < 1e-3 * (whole[0] ** 2 + whole[1] ** 2) ** 0.5
    return straight and 2.0 < abs(rest[1]) < 7.0 and abs(rest[0]) < 20.0 and whole[0] * rest[0] >= 0.0


def case_rotation_4848():
    doc, facade = new_session()
    step = raw(doc, "Step", stepped())
    sheet = sheet_of(facade, "Step", scale=2.0, x=MM(200), y=MM(150))
    view = doc.getObject("Front")
    for rotation in (180, 30, 90):
        view.Rotation = rotation
        doc.recompute()
        long_edge = max(drawn_edges(view), key=lambda row: row[3])
        r = run(facade, "DRAWING.DIMENSION", view="Front", edge="Front.Edge%d" % long_edge[0], kind="length")
        check("4848: turned %d, the long line of the picture measures 60" % rotation,
              r.succeeded and abs(payload(r, "drawing_dimension")["value_mm"] - 60) < 1e-6,
              r.message if not r.succeeded else payload(r, "drawing_dimension")["value_mm"])
        if rotation == 180:
            check("4848: turned 180 the 60 mm line is the one on top", long_edge[1][1] > 0, long_edge)
        name = "Note%d" % rotation
        r = run(facade, "DRAWING.ANNOTATE", kind="note", view="Front", edge=find_edge(step, 60, 0), text="long edge", name=name)
        leader = doc.getObject(payload(r, "drawing_annotation").get("leader") or "")
        want = (200 + 2 * long_edge[1][0], 150 + 2 * long_edge[1][1])
        check("4848: turned %d, the note's arrow touches that line" % rotation, leader and near(drawn_tip(view, leader), want),
              (leader and drawn_tip(view, leader), want))
        info = payload(r, "drawing_annotation")
        # BUG-4881: it stops at the frame, on the way to the middle of the text (it used to run to the middle)
        end = leader and drawn_end(view, leader)
        way, whole = [(p[0] - want[0], p[1] - want[1]) for p in (end or want, (info["x_mm"], info["y_mm"]))]
        check("4848: turned %d, its line ends at the text" % rotation,
              leader and reaches(drawn_tip(view, leader), drawn_end(view, leader), (info["x_mm"], info["y_mm"])),
              (leader and drawn_end(view, leader), info.get("x_mm"), info.get("y_mm")))
        r = run(facade, "DRAWING.ANNOTATE", kind="datum", view="Front", edge=find_edge(step, 60, 0), letter="A",
                name="Dat%d" % rotation)
        info = payload(r, "drawing_annotation")
        check("4848: turned %d, the datum symbol stands on that line" % rotation,
              r.succeeded and near((info["x_mm"], info["y_mm"] - 7.0), want), (info.get("x_mm"), info.get("y_mm"), want))
    # a leader follows a later change of the rotation, and stays as it is on a second refresh
    view.Rotation = 180
    doc.recompute()
    must(facade, "DRAWING.REFRESH", sheet=sheet)
    long_edge = max(drawn_edges(view), key=lambda row: row[3])
    want = (200 + 2 * long_edge[1][0], 150 + 2 * long_edge[1][1])
    leader = doc.getObject("Note90Leader")
    check("4848: after another turn and a refresh the arrow is on the line", near(drawn_tip(view, leader), want),
          (drawn_tip(view, leader), want))
    before = (leader.X.Value, leader.Y.Value, [tuple(p) for p in leader.WayPoints])
    must(facade, "DRAWING.REFRESH", sheet=sheet)
    check("4848: a second refresh leaves it", before == (leader.X.Value, leader.Y.Value, [tuple(p) for p in leader.WayPoints]))


def drawn_tip(view, leader):
    """Where the sheet draws a leader's tip: the view's place + its X, Y at the view's scale, turned with the view
    (QGILeaderLine::getAttachPoint)."""
    s = view.Scale
    u, v = turn(leader.X.Value * s, leader.Y.Value * s, view.Rotation.Value)
    return view.X.Value + u, view.Y.Value + v


def drawn_end(view, leader):
    """The way points are stored Y down and turned with the view as well (DrawLeaderLine::getScaledAndRotatedPoints)."""
    tip = drawn_tip(view, leader)
    last = leader.WayPoints[-1]
    u, v = turn(last.x, -last.y, view.Rotation.Value)
    return tip[0] + u, tip[1] + v


# ------------------------------------------------------------------ sections, title block, series, crop


def case_sections_4854():
    doc, facade = new_session()
    raw(doc, "Block", Part.makeBox(60, 40, 30))
    sheet = sheet_of(facade, "Block", x=MM(375), y=MM(200))  # no room to the right of it
    a = payload(must(facade, "DRAWING.VIEW.SECTION", base="Front", axis="x", side="+", name="Plane"), "drawing_view")
    r = must(facade, "DRAWING.VIEW.SECTION", base="Front", kind="offset", name="Step",
             points=[[MM(10), MM(0), MM(15)], [MM(30), MM(0), MM(15)], [MM(30), MM(0), MM(25)], [MM(50), MM(0), MM(25)]])
    b = payload(r, "drawing_view")
    check("4854: a plane section and then an offset section are A and B", (a["symbol"], b["symbol"]) == ("A", "B"),
          (a["symbol"], b["symbol"]))
    captions = [doc.getObject(n).Caption for n in ("Plane", "Step")]
    check("4854: both carry their title on the sheet", captions == ["SECTION A-A", "SECTION B-B"], captions)
    c = payload(must(facade, "DRAWING.VIEW.SECTION", base="Front", axis="y", side="+", name="Third"), "drawing_view")
    check("4854: the next plane section is C", c["symbol"] == "C", c["symbol"])
    width, height = HD._sheet_size(doc.getObject(sheet))
    inside = b["x_mm"] + b["width_mm"] / 2 <= width and b["x_mm"] - b["width_mm"] / 2 >= 0 and \
        b["y_mm"] + b["height_mm"] / 2 <= height and b["y_mm"] - b["height_mm"] / 2 >= 0
    check("4854: the offset section is on the paper, as a plane section is", inside or any("runs past" in str(w) for w in r.warnings),
          (b["x_mm"], b["y_mm"], b["width_mm"], b["height_mm"], [str(w) for w in r.warnings]))


def case_date_4851():
    doc, facade = new_session()
    raw(doc, "Block", Part.makeBox(60, 40, 30))
    sheet = payload(must(facade, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape_titleblock"), "drawing_sheet")["sheet"]
    must(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Block", direction="front", name="Front", scale=1.0)
    template = doc.getObject(sheet).Template
    import datetime

    today = datetime.date.today().isoformat()
    check("4851: a new sheet gets today's date", template.EditableTexts.get("date_of_issue") == today,
          template.EditableTexts.get("date_of_issue"))
    must(facade, "DRAWING.TITLEBLOCK.SET", sheet=sheet, fields={"date_of_issue": "2026-01-15"})
    must(facade, "DRAWING.REFRESH", sheet=sheet)
    check("4851: Refresh Drawing keeps the typed date", template.EditableTexts.get("date_of_issue") == "2026-01-15",
          template.EditableTexts.get("date_of_issue"))
    must(facade, "DRAWING.TITLEBLOCK.SET", sheet=sheet, fields={"date_of_issue": ""})
    must(facade, "DRAWING.REFRESH", sheet=sheet)
    check("4851: an empty date is filled", template.EditableTexts.get("date_of_issue") == today,
          template.EditableTexts.get("date_of_issue"))


def vertex(obj, x, z):
    return next("%s.Vertex%d" % (obj.Name, i) for i, v in enumerate(obj.Shape.Vertexes, 1)
                if (v.Point - V(x, 0, z)).Length < 1e-6)


def case_series_4852():
    doc, facade = new_session()
    steps = raw(doc, "Stairs", prism([(0, 0), (90, 0), (90, 10), (60, 10), (60, 30), (30, 30), (30, 80), (0, 80)], 20))
    sheet_of(facade, "Stairs")
    r = must(facade, "DRAWING.DIMENSION.SERIES", view="Front", mode="chain", axis="vertical", name="Up",
             points=[vertex(steps, 90, 0), vertex(steps, 90, 10), vertex(steps, 60, 30), vertex(steps, 30, 80)])
    info = payload(r, "drawing_series")
    texts = [round(doc.getObject(n).Y.Value, 3) for n in info["dimensions"]]
    check("4852: the steps measure 10, 20 and 50", near(info["values_mm"], (10, 20, 50)), info["values_mm"])
    check("4852: each text is level with its own step", near(texts, (5 - 40, 20 - 40, 55 - 40)), texts)


def case_rows_4951():
    """The rows lie 12 mm outside what is drawn: a detail's circle, the closed-up size of a broken view."""
    doc, facade = new_session()
    stairs = raw(doc, "Stairs", prism([(0, 0), (90, 0), (90, 10), (60, 10), (60, 30), (30, 30), (30, 80), (0, 80)], 20))
    raw(doc, "Plate", plate((20, 30, 10), (100, 30, 4)))
    sheet = sheet_of(facade, "Stairs")
    must(facade, "DRAWING.VIEW.DETAIL", base="Front", at=[MM(60), MM(0), MM(20)], radius=MM(35), magnification=2.0, name="Det")
    must(facade, "DRAWING.VIEW.BROKEN", base="Front", start=MM(35), end=MM(55), gap=MM(2), hide_base=False, name="Brk")

    def spots(result, kind):
        info = payload(result, kind)
        dims = [doc.getObject(n) for n in info.get("created", info.get("dimensions", ()))]
        return [tuple(round(float(v), 2) for v in (d.X.Value, d.Y.Value)) for d in dims], [round(v, 3) for v in info["values_mm"]]

    got = spots(must(facade, "DRAWING.DIMENSION.AUTO", view="Det", name="AD"), "drawing_auto_dimension")
    check("4951: Auto Dimension on a detail measures what it shows, 60 and 20, outside its circle",
          got == ([(0.0, 82.0), (82.0, 0.0)], [60.0, 20.0]), got)
    in_detail = [vertex(stairs, *at) for at in ((30, 30), (60, 30), (90, 10))]
    for view, mode, axis, points, want in (
            ("Det", "chain", "horizontal", in_detail, [(-30, -82), (30, -82)]),
            ("Det", "baseline", "horizontal", in_detail, [(-30, -90), (0, -98)]),
            ("Det", "chain", "vertical", in_detail[1:], [(-82, 0)]),
            ("Brk", "chain", "vertical", in_detail[1:], [(-48, -20)])):
        got = spots(must(facade, "DRAWING.DIMENSION.SERIES", view=view, mode=mode, axis=axis, points=points,
                         name="S%s%s" % (view, mode)), "drawing_series")[0]
        check("4951: %s, %s %s: the texts are outside the drawing" % (view, mode, axis),
              len(got) == len(want) and all(near(g, w, 0.02) for g, w in zip(got, want)), (got, want))
    got = spots(must(facade, "DRAWING.DIMENSION.AUTO", view="Brk", name="AB"), "drawing_auto_dimension")
    check("4951: Auto Dimension on a broken view: 90 and 80, outside the closed-up part",
          got == ([(0.0, 52.0), (48.0, 0.0)], [90.0, 80.0]), got)
    must(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Plate", direction="front", name="Flat", scale=1.0)
    must(facade, "DRAWING.VIEW.DETAIL", base="Flat", at=[MM(100), MM(0), MM(30)], radius=MM(12), magnification=2.0, name="Hole")
    got = spots(must(facade, "DRAWING.DIMENSION.AUTO", view="Hole", name="AH"), "drawing_auto_dimension")
    check("4951: Auto Dimension on a detail of a hole gives that hole only", got == ([(-36.0, 0.0)], [8.0]), got)


def place(view):
    return round(view.X.Value, 3), round(view.Y.Value, 3)


def case_crop_4853():
    doc, facade = new_session()
    raw(doc, "Block", Part.makeBox(60, 40, 30))
    sheet_of(facade, "Block", x=MM(150), y=MM(120))
    must(facade, "DRAWING.VIEW.PROJECTED", base="Front", direction="top", name="Top")
    front, top = doc.getObject("Front"), doc.getObject("Top")
    before = place(front), place(top)
    must(facade, "DRAWING.VIEW.CROP", views=["Front"], width=MM(30), height=MM(20), name="Crop")
    must(facade, "DRAWING.DELETE", objects=["Crop"])
    check("4853: deleting the crop puts the view back where it was", place(front) == before[0], (place(front), before[0]))
    must(facade, "DRAWING.VIEW.CROP", views=["Front", "Top"], width=MM(30), height=MM(20), name="Both", x=MM(200), y=MM(80))
    must(facade, "DRAWING.DELETE", objects=["Both"])
    check("4853: two views under one crop go back to their own places", (place(front), place(top)) == before,
          (place(front), place(top), before))
    doc.undo()
    check("4853: one Undo gives the crop back with the views in it",
          doc.getObject("Both") is not None and place(front) == (0, 0) and len(doc.getObject("Both").Views) == 2, place(front))


# ------------------------------------------------------------------ hatch


def plate(*holes):
    shape = Part.makeBox(120, 10, 60)
    for x, z, r in holes:
        shape = shape.cut(Part.makeCylinder(r, 10, V(x, 0, z), V(0, 1, 0)))
    return shape


def hatched_centre(hatch):
    """(x, z) model centre and radius of the area the hatch fills, from the view's own face order."""
    from foamcad.drawing import render_ext as RX

    view, names = hatch.Source
    loop = RX.face_loops(RX.view_loops(view))[int(names[0][4:])]
    box = HD._union_box(list(view.Source))
    s = view.Scale
    u = (min(p[0] for p in loop) + max(p[0] for p in loop)) / 2 / s
    v = (min(p[1] for p in loop) + max(p[1] for p in loop)) / 2 / s
    r = (max(p[0] for p in loop) - min(p[0] for p in loop)) / 2 / s
    return round(u + (box[0] + box[3]) / 2, 2), round(v + (box[2] + box[5]) / 2, 2), round(r, 2)


def case_hatch_4858():
    doc, facade = new_session()
    part = raw(doc, "Plate", plate((20, 30, 10), (100, 30, 5)))
    sheet = sheet_of(facade, "Plate")
    r = must(facade, "DRAWING.HATCH", action="add", view="Front", face="Face2", pattern="square", scale=1.0, name="H")
    hatch = doc.getObject(payload(r, "drawing_hatch")["hatch"])
    check("4858: Face2 is the small hole at x = 100", near(hatched_centre(hatch), (100, 30, 5), 0.05), hatched_centre(hatch))
    part.Shape = plate((20, 30, 10), (100, 30, 5), (60, 30, 7))  # a hole between the two in size
    doc.recompute()
    r = must(facade, "DRAWING.REFRESH", sheet=sheet)
    check("4858: after a hole is added beside it the same area is hatched", near(hatched_centre(hatch), (100, 30, 5), 0.05),
          (hatch.Source[1], hatched_centre(hatch)))
    part.Shape = plate((20, 30, 10), (100, 30, 6), (60, 30, 7))
    doc.recompute()
    must(facade, "DRAWING.REFRESH", sheet=sheet)
    check("4858: it follows its hole to another diameter", near(hatched_centre(hatch), (100, 30, 6), 0.05), hatched_centre(hatch))
    part.Shape = plate((20, 30, 10), (60, 30, 7), (30, 50, 3))  # the hatched hole is gone
    doc.recompute()
    r = must(facade, "DRAWING.REFRESH", sheet=sheet)
    text = " ".join(str(w) for w in r.warnings)
    check("4858: a hatch whose area is gone is flagged", getattr(hatch, "FcStatus", "") == "dangling" and "hatch" in text.lower(),
          (getattr(hatch, "FcStatus", None), text))
    part.Shape = plate((20, 30, 10), (100, 30, 5))
    doc.recompute()
    must(facade, "DRAWING.REFRESH", sheet=sheet)
    check("4858: and is good again when the area is back",
          getattr(hatch, "FcStatus", "") == "ok" and near(hatched_centre(hatch), (100, 30, 5), 0.05), hatched_centre(hatch))
    r = run(facade, "DRAWING.HATCH", action="remove", hatch=hatch.Name)
    check("4871: the removed hatch is in the result", r.succeeded and "H" in [d.identifier for d in r.deleted],
          [d.identifier for d in r.deleted])


def case_hatch_in_detail_4952():
    """Two holes of one size; the hatch stays in the left one whatever the detail's base view is turned by."""
    from foamcad.drawing import render_ext as RX

    doc, facade = new_session()
    raw(doc, "Plate", plate((95, 30, 3), (105, 30, 3), (30, 20, 8)))
    sheet = sheet_of(facade, "Plate")
    must(facade, "DRAWING.VIEW.DETAIL", base="Front", at=[MM(100), MM(0), MM(30)], radius=MM(12), magnification=2.0, name="Det")
    view = doc.Det

    def middle(name):
        loop = RX.face_loops(RX.view_loops(view))[int(name[4:])]
        return tuple((min(p[i] for p in loop) + max(p[i] for p in loop)) / 2 / HD._num(view.Scale) for i in (0, 1))

    faces = ["Face%d" % i for i in range(len(RX.face_loops(RX.view_loops(view))))]
    left = next((f for f in faces if near(middle(f), (-5, 0), 0.05)), None)
    check("4952: the detail has an area for the left hole", left is not None, [middle(f) for f in faces])
    hatch = doc.getObject(payload(must(facade, "DRAWING.HATCH", action="add", view="Det", face=left, pattern="square",
                                       scale=1.0, name="H"), "drawing_hatch")["hatch"])
    for degrees in (40.0, 180.0, -90.0, 0.0):
        doc.Front.Rotation = degrees
        doc.recompute()
        r = must(facade, "DRAWING.REFRESH", sheet=sheet)
        name = hatch.Source[1][0]
        at = middle(name) if name in faces else None
        check("4952: base turned %g: the hatch is still in the left hole" % degrees,
              hatch.FcStatus == "ok" and near(at, turn(-5, 0, degrees), 0.05), (hatch.FcStatus, name, at, list(r.warnings)[:2]))


def case_detail_of_broken():
    """A detail of a broken view shows its place, and its printed circle is around that place on the broken view."""
    doc, facade = new_session()
    raw(doc, "Step", stepped())
    sheet = sheet_of(facade, "Step", x=MM(110), y=MM(200))
    must(facade, "DRAWING.VIEW.BROKEN", base="Front", start=MM(10), end=MM(30), gap=MM(2), name="Brk", hide_base=False)
    for number, (x, z, u, v) in enumerate(((60, 12, 21, -3), (0, 30, -21, 15))):  # as in case_picks_4880
        for degrees in (0.0, 30.0):
            doc.Brk.Rotation = degrees
            doc.recompute()
            name = payload(must(facade, "DRAWING.VIEW.DETAIL", base="Brk", at=[MM(x), MM(0), MM(z)], radius=MM(6),
                                name="D%d%d" % (number, degrees)), "drawing_view")["view"]
            what = "the corner (%d, %d) of a broken view turned %g" % (x, z, degrees)
            points = [(p.x, p.y) for row in drawn_edges(doc.getObject(name))
                      for p in doc.getObject(name).getEdgeByIndex(row[0]).discretize(2)]
            check("near 4950: a detail of %s has it in its middle" % what, any(near(p, (0, 0), 0.02) for p in points), points)
            at = turn(u, v, degrees)
            circles = [[sum(q[k] for q in p[:-1]) / 72 for k in (0, 1)] for p, _s in HD.sheet_content(doc.getObject(sheet))[0]
                       if len(p) == 73]
            check("near 4950: its printed circle is around %s" % what,
                  any(near(c, (110 + at[0], 200 + at[1]), 0.02) for c in circles), (circles, at))
            doc.getObject(sheet).removeView(doc.getObject(name))
            doc.removeObject(name)


# ------------------------------------------------------------------ model dimensions of a turned sketch


def turned_plate(doc, degrees):
    """A 40 x 20 plate of a sketch turned ``degrees`` about its own axis; DistanceX 40 and DistanceY 20 drive it, and
    DistanceX 5 places its left side from the sketch's origin."""
    import Sketcher

    sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
    sketch.Placement = FoamApp.Placement(V(0, 0, 0), FoamApp.Rotation(V(0, 0, 1), degrees))
    corners = [V(5, 3, 0), V(45, 3, 0), V(45, 23, 0), V(5, 23, 0)]
    for a, b in zip(corners, corners[1:] + corners[:1]):
        sketch.addGeometry(Part.LineSegment(a, b))
    for name, args in (("Wide", ("DistanceX", 0, 1, 0, 2, 40.0)), ("High", ("DistanceY", 1, 1, 1, 2, 20.0)),
                       ("Off", ("DistanceX", 0, 1, 5.0))):
        sketch.renameConstraint(sketch.addConstraint(Sketcher.Constraint(*args)), name)
    solid = doc.addObject("Part::Extrusion", "Pad")
    solid.Base = sketch
    solid.DirMode = "Normal"
    solid.LengthFwd = 10
    solid.Solid = True
    doc.recompute()
    return sketch


def case_import_4860():
    for degrees in (0, 30, 90):
        doc, facade = new_session()
        sketch = turned_plate(doc, degrees)
        driven = {c.Name: c.Value for c in sketch.Constraints if c.Name}
        sheet_of(facade, "Pad", "top")
        r = run(facade, "DRAWING.DIMENSION.IMPORT", view="Front")
        info = payload(r, "drawing_import")
        got = {row["item"]: round(row["value_mm"], 4) for row in info.get("items", [])}
        check("4860: sketch turned %d: every imported dimension has the sketch's value" % degrees,
              got and all(abs(driven[k] - v) < 1e-3 for k, v in got.items()), (got, r.message))
        check("4860: sketch turned %d: width and height are imported" % degrees, {"Wide", "High"} <= set(got), got)
        skipped = {row["item"]: row["reason"] for row in info.get("skipped", [])}
        check("4860: sketch turned %d: the distance from the origin is not another edge's length" % degrees,
              "Off" in skipped, (got, skipped))


# ------------------------------------------------------------------ deleting, revision table, x without y


def case_delete_4867():
    doc, facade = new_session()
    step = raw(doc, "Step", stepped())
    sheet_of(facade, "Step")
    edge = find_edge(step, 60, 0)
    made = {
        "note": payload(must(facade, "DRAWING.ANNOTATE", kind="note", view="Front", edge=edge, text="n"), "drawing_annotation")["object"],
        "GD&T frame": payload(must(facade, "DRAWING.ANNOTATE", kind="gdt_frame", view="Front", edge=edge, tolerance="0.1",
                                   characteristic="flatness"), "drawing_annotation")["object"],
        "weld symbol": payload(must(facade, "DRAWING.ANNOTATE", kind="weld", view="Front", edge=edge), "drawing_annotation")["object"],
    }
    for what, name in made.items():
        leader = doc.getObject(name).FcLeader
        r = must(facade, "DRAWING.DELETE", objects=[name])
        check("4867: the %s and its leader both go" % what, doc.getObject(name) is None and doc.getObject(leader) is None,
              payload(r, "drawing_deleted"))
        doc.undo()
        check("4867: one Undo brings the %s and its leader back" % what,
              doc.getObject(name) is not None and doc.getObject(leader) is not None)
        doc.redo()
    left = [o.Name for o in doc.Objects if o.TypeId in ("TechDraw::DrawLeaderLine", "TechDraw::DrawTileWeld")]
    check("4867: nothing of them is left", not left, left)
    # a leader something else uses stays
    note = doc.getObject(payload(must(facade, "DRAWING.ANNOTATE", kind="note", view="Front", edge=edge, text="a"),
                                 "drawing_annotation")["object"])
    leader = note.FcLeader
    second = doc.addObject("TechDraw::DrawRichAnno", "Second")
    doc.getObject("Sheet").addView(second)
    second.AnnoParent = doc.getObject(leader)
    doc.recompute()
    must(facade, "DRAWING.DELETE", objects=[note.Name])
    check("4867: a leader that carries another text stays", doc.getObject(leader) is not None and doc.getObject("Second") is not None)


def case_revision_4868():
    doc, facade = new_session()
    sheet = payload(must(facade, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape_titleblock"), "drawing_sheet")["sheet"]
    first = payload(must(facade, "DRAWING.ANNOTATE", kind="revision", sheet=sheet, text="First issue"), "drawing_annotation")
    table = doc.getObject(first["object"])
    auto = place(table)
    row = lambda: payload(must(facade, "DRAWING.ANNOTATE", kind="revision", sheet=sheet, text="Hole moved"), "drawing_annotation")  # noqa: E731
    row()
    from foamcad.drawing import assembly_handlers as AH

    block = AH.title_block_rect(doc.getObject(sheet))
    check("4868: a table nobody moved still stays clear of the title block", AH._rect(table)[1] >= block[3] - 1e-6,
          (auto, place(table), AH._rect(table), block))
    table.X, table.Y = 120, 200
    doc.recompute()
    corner = AH._rect(table)[0], AH._rect(table)[3]
    row()
    now = AH._rect(table)[0], AH._rect(table)[3]
    check("4868: a table the user moved keeps its top left corner when a row is added", near(now, corner, 0.6), (corner, now))


def case_one_of_xy_4869():
    doc, facade = new_session()
    step = raw(doc, "Step", stepped())
    sheet = sheet_of(facade, "Step")
    edge = find_edge(step, 60, 0)
    must(facade, "CAD.ASSEMBLY.CREATE", name="Asm")
    must(facade, "CAD.ASSEMBLY.INSERT", assembly="Asm", source="Step", name="L1")
    must(facade, "DRAWING.VIEW.BASE", sheet=sheet, assembly="Asm", direction="front", name="VA", scale=1.0)
    must(facade, "DRAWING.BOM", sheet=sheet, assembly="Asm", name="Bom0")
    jobs = {
        "dimension": ("DRAWING.DIMENSION", dict(view="Front", edge=edge, kind="length")),
        "callout": ("DRAWING.DIMENSION.CALLOUT", dict(view="Front", edge=edge, kind="chamfer", size=MM(2))),
        "detail": ("DRAWING.VIEW.DETAIL", dict(base="Front", at=[MM(40), MM(0), MM(12)], radius=MM(5))),
        "BOM": ("DRAWING.BOM", dict(sheet=sheet, assembly="Asm")),
        "balloon": ("DRAWING.BALLOON", dict(view="VA", bom="Bom0", part="Step")),
        "note": ("DRAWING.ANNOTATE", dict(kind="note", sheet=sheet, text="n")),
        "weld": ("DRAWING.ANNOTATE", dict(kind="weld", view="Front", edge=edge)),
        "surface finish": ("DRAWING.ANNOTATE", dict(kind="surface_finish", view="Front", edge=edge)),
        "revision": ("DRAWING.ANNOTATE", dict(kind="revision", sheet=sheet, text="r")),
    }
    for what, (op, params) in jobs.items():
        for key, other in (("x", "y"), ("y", "x")):
            r = run(facade, op, **dict(params, **{key: MM(100)}))
            check("4869: %s with only %s is refused, naming %s" % (what, key, other),
                  not r.succeeded and "both x and y" in r.message, r.message[:160])
        r = run(facade, op, **dict(params, x=MM(100), y=MM(90)))
        check("4869: %s with both is placed" % what, r.succeeded, r.message)


def drawn_vertices(view):
    out = []
    for index in range(1000):
        try:
            vertex = view.getVertexByIndex(index)
        except Exception:  # noqa: BLE001 - past the last one
            break
        if vertex is None:
            break
        point = getattr(vertex, "Point", vertex)
        out.append((index, (point.x, point.y)))
    return out


def off_the_drawing(view, at):
    """How far (sheet mm) the sheet point is from the nearest line the view draws."""
    scale, (ox, oy) = HD._num(view.Scale), HD._view_origin(view)
    spot = Part.Vertex(V((at[0] - ox) / scale, (at[1] - oy) / scale, 0))
    edges = [view.getEdgeByIndex(row[0]) for row in drawn_edges(view)]
    return min(spot.distToShape(e)[0] for e in edges) * scale


def case_picks_4880():
    """Picks in a detail and a broken view; every expected element is the fixture's own."""
    doc, facade = new_session()
    step = raw(doc, "Step", stepped())
    sheet_of(facade, "Step", x=MM(110), y=MM(200))
    detail = dict(base="Front", at=[MM(40), MM(0), MM(12)], radius=MM(8))
    must(facade, "DRAWING.VIEW.DETAIL", name="Det", **detail)
    must(facade, "DRAWING.VIEW.BROKEN", base="Front", start=MM(10), end=MM(30), gap=MM(2), name="Brk", hide_base=False)
    must(facade, "DRAWING.VIEW.BROKEN", base="Front", start=MM(15), end=MM(25), gap=MM(2), name="BrkV", axis="vertical",
         hide_base=False)
    bottom, right, tread, riser = (find_edge(step, *at) for at in ((60, 0), (12, 6), (20, 12), (18, 21)))
    top, left = find_edge(step, 40, 30), find_edge(step, 30, 15)
    # where each drawn line's midpoint is (unscaled, from the view's centre), and what it draws
    wanted = {
        "Det": {(0, 4.04): riser, (4.04, 0): tread, (5.713, -5.713): "circle", (-8.08, 0): "circle"},
        "Brk": {(-16, -15): bottom, (6, -15): bottom, (-21, 0): left, (-16, 15): top, (-4, 15): top, (1, 6): riser,
                (11, -3): tread, (21, -9): right, (-11, 0): "broken", (-9, 0): "broken"},
        "BrkV": {(0, -11): bottom, (30, -5): right, (20, 1): tread, (10, 2.5): riser, (10, 8.5): riser, (-10, 11): top,
                 (-30, -3.5): left, (-30, 8.5): left, (-10, 4): "broken", (-10, 6): "broken"},
    }
    corners = {"Det": {(0, 0): (40, 12)},
               "Brk": {(-21, -15): (0, 0), (21, -15): (60, 0), (21, -3): (60, 12), (1, -3): (40, 12), (1, 15): (40, 30),
                       (-21, 15): (0, 30)}}
    for name, table in wanted.items():
        view = doc.getObject(name)
        for degrees in (0.0, 30.0) if name != "Det" else (0.0,):  # a detail has no turn of its own
            view.Rotation = degrees
            doc.recompute()
            seen = 0
            for index, mid, _d, _length in drawn_edges(view):
                want = next((w for at, w in table.items() if near(turn(at[0], at[1], degrees), mid, 0.02)), None)
                try:
                    got = SR.resolve(view, "Edge", index)
                except SR.SheetRefError as exc:
                    got = str(exc)
                seen += want is not None
                check("4880: %s turned %g: the line at (%.4g, %.4g) is %s" % (name, degrees, mid[0], mid[1], want),
                      want is not None and (got == want if "." in want else want in got and "silhouette" not in got), got)
            check("4880: %s turned %g draws the %d lines expected" % (name, degrees, len(table)), seen == len(table), seen)
            for index, at in drawn_vertices(view) if name in corners else ():
                want = next((c for p, c in corners[name].items() if near(turn(p[0], p[1], degrees), at, 0.02)), None)
                try:
                    got = SR.resolve(view, "Vertex", index)
                    p = step.Shape.getElement(got.split(".")[1]).Point
                    got = (round(p.x, 6), round(p.z, 6))
                except SR.SheetRefError as exc:
                    got = str(exc)
                check("4880: %s turned %g: the point at (%.4g, %.4g) is %s" % (name, degrees, at[0], at[1], want or "cut"),
                      got == want if want else ("circle" if name == "Det" else "broken") in str(got), got)
        view.Rotation = 0.0
        doc.recompute()

    def pick(name, ref):
        view = doc.getObject(name)
        at = next(at for at, w in wanted[name].items() if w == ref)
        return "%s.Edge%d" % (name, next(row[0] for row in drawn_edges(view) if near(row[1], at, 0.02)))

    for name, ref, size in (("Det", riser, 18), ("Brk", bottom, 60), ("Brk", top, 40), ("BrkV", left, 30)):
        r = run(facade, "DRAWING.DIMENSION", view=name, edge=pick(name, ref), kind="length")
        check("4880: a length picked in %s reads the whole model edge, %g mm" % (name, size),
              r.succeeded and abs(payload(r, "drawing_dimension")["value_mm"] - size) < 1e-6, r.message)
        for kind in ("note", "datum", "surface_finish"):
            r = run(facade, "DRAWING.ANNOTATE", kind=kind, view=name, edge=pick(name, ref), text="N", letter="A")
            made = doc.getObject(payload(r, "drawing_annotation").get("object", ""))
            tip = None
            if made is not None:
                dx, dy = (float(v) for v in made.FcOffset.split(","))
                tip = DX.leader_drawn(doc.getObject(made.FcLeader))[0] if kind == "note" \
                    else (HD._num(made.X) - dx, HD._num(made.Y) - dy)
            check("4880: a %s picked in %s points at a drawn line" % (kind, name),
                  tip is not None and off_the_drawing(doc.getObject(name), tip) < 1e-2,
                  r.message if tip is None else (tip, off_the_drawing(doc.getObject(name), tip)))


def case_detail_of_turned_4929():
    """A detail shows the point it was made for whatever its base view is turned by, its lines can be picked, and the
    printed circle on the base view is around that point."""
    doc, facade = new_session()
    step = raw(doc, "Step", stepped())
    sheet = sheet_of(facade, "Step", x=MM(110), y=MM(200))
    detail = dict(base="Front", at=[MM(40), MM(0), MM(12)], radius=MM(8))
    tread, riser = find_edge(step, 20, 12), find_edge(step, 18, 21)
    must(facade, "DRAWING.VIEW.DETAIL", name="Old", **detail)
    for degrees in (0.0, 90.0, 30.0, -135.0):
        doc.Front.Rotation = degrees
        doc.recompute()
        must(facade, "DRAWING.REFRESH")
        made = payload(must(facade, "DRAWING.VIEW.DETAIL", name="New%d" % abs(degrees), **detail), "drawing_view")["view"]
        corner = turn(10, -3, degrees)  # the corner (40, 12) from the middle of the part (30, 15)
        circles = [p for p, _s in HD.sheet_content(doc.getObject(sheet))[0] if len(p) == 73
                   and near([sum(q[k] for q in p[:-1]) / 72 for k in (0, 1)], (110 + corner[0], 200 + corner[1]), 0.02)]
        check("4929: base turned %g: both printed circles are around the corner" % degrees, len(circles) == 2, len(circles))
        for name in ("Old", made):
            view, what = doc.getObject(name), "%s detail, base turned %g" % ("the new" if name == made else "a tracked", degrees)
            points = [(p.x, p.y) for row in drawn_edges(view) for p in view.getEdgeByIndex(row[0]).discretize(2)]
            check("4929: %s: the corner it was made for is in its middle" % what, any(near(p, (0, 0), 0.02) for p in points),
                  points)
            got = {}
            for index, mid, _d, _length in drawn_edges(view):
                try:
                    got[SR.resolve(view, "Edge", index)] = (index, mid)
                except SR.SheetRefError as exc:
                    got[str(exc)[:60]] = (index, mid)
            check("4929: %s: its lines are the step's two edges and the circle" % what,
                  {tread, riser} <= set(got) and all(g in (tread, riser) or "circle" in g for g in got), got)
            for ref, at in ((tread, (4.04, 0)), (riser, (0, 4.04))):
                check("4929: %s: %s is drawn turned with the base view" % (what, ref),
                      ref in got and near(got[ref][1], turn(*at, degrees), 0.02), got)
            if not {tread, riser} <= set(got):
                continue
            r = run(facade, "DRAWING.ANNOTATE", kind="note", view=name, edge="%s.Edge%d" % (name, got[tread][0]), text="N")
            tip = DX.leader_drawn(doc.getObject(doc.getObject(payload(r, "drawing_annotation")["object"]).FcLeader))[0] \
                if r.succeeded else None
            check("4929: %s: a note points at a drawn line" % what, tip is not None and off_the_drawing(view, tip) < 1e-2,
                  r.message if tip is None else (tip, off_the_drawing(view, tip)))
            r = run(facade, "DRAWING.DIMENSION", view=name, edge="%s.Edge%d" % (name, got[riser][0]), kind="length")
            ends = doc.getObject(payload(r, "drawing_dimension")["dimension"]).getLinearPoints() if r.succeeded else []
            ends = [(p.x / HD._num(view.Scale), -p.y / HD._num(view.Scale)) for p in ends]
            want = [(0.0, 0.0), turn(0, 18, degrees)]
            check("4929: %s: the dimension of the riser runs along it, 18 mm" % what,
                  len(ends) == 2 and all(any(near(e, w, 0.02) for e in ends) for w in want)
                  and abs(payload(r, "drawing_dimension")["value_mm"] - 18) < 1e-6, (r.message, ends, want))
        before = V(doc.Old.AnchorPoint)
        must(facade, "DRAWING.REFRESH")
        check("4929: base turned %g: a second refresh changes nothing" % degrees, (doc.Old.AnchorPoint - before).Length < 1e-9)
        for view in [o for o in doc.Objects if o.Name == made]:
            doc.getObject(sheet).removeView(view)  # two circles on the next round again


def case_detail_directions_4880():
    """A detail of any base view, also one of an older drawing, whose detail kept the direction TechDraw starts with."""
    doc, facade = new_session()
    step = raw(doc, "Step", stepped())
    sheet_of(facade, "Step", x=MM(110), y=MM(200))
    corner = (40, 0, 12)  # an edge along y ends here: three lines meet, two or three of them seen from any side
    for look in ("front", "back", "top", "bottom", "right", "left", "iso"):
        must(facade, "DRAWING.VIEW.BASE", sheet="Sheet", source=["Step"], direction=look, scale=1.0, name="B" + look,
             x=MM(110), y=MM(100))
        must(facade, "DRAWING.VIEW.DETAIL", base="B" + look, at=[MM(c) for c in corner], radius=MM(5), name="D" + look)
        view, base = doc.getObject("D" + look), doc.getObject("B" + look)
        sight = Part.makeLine(V(*corner) - base.Direction * 200, V(*corner) + base.Direction * 200)
        near_corner = {"Step.Edge%d" % i for i, e in enumerate(step.Shape.Edges, 1) if e.distToShape(sight)[0] < 1e-6}
        for older in (False, True):
            if older:
                view.Direction, view.XDirection = V(0, -1, 0), V(1, 0, 0)
                doc.recompute()
            got = []
            for index, _mid, _d, _length in drawn_edges(view):
                try:
                    got.append(SR.resolve(view, "Edge", index))
                except SR.SheetRefError as exc:
                    got.append(str(exc))
            lines = [g for g in got if "circle" not in g]
            check("4880: every line of a detail of the %s view%s is one of the part's" % (look, " (older)" * older),
                  lines and set(lines) <= near_corner, got)
        r = run(facade, "DRAWING.REFRESH")
        check("4880: Refresh gives an older detail the direction of its %s view" % look, r.succeeded
              and (view.Direction - base.Direction).Length < 1e-9 and (view.XDirection - base.XDirection).Length < 1e-9,
              [r.message, str(view.Direction), str(view.XDirection)])


def case_round_picks_4880():
    """A hole in a detail and in a broken view: dimension, callout and centre mark sit on the circle drawn there."""
    doc, facade = new_session()
    plate = raw(doc, "Plate", Part.makeBox(60, 20, 30).cut(Part.makeCylinder(4, 20, V(12, 0, 15), V(0, 1, 0))))
    sheet_of(facade, "Plate", x=MM(110), y=MM(200))
    must(facade, "DRAWING.VIEW.DETAIL", base="Front", at=[MM(14), MM(0), MM(15)], radius=MM(8), name="Det")
    must(facade, "DRAWING.VIEW.DETAIL", base="Front", at=[MM(6), MM(0), MM(11)], radius=MM(8), name="Part")
    must(facade, "DRAWING.VIEW.BROKEN", base="Front", start=MM(20), end=MM(50), gap=MM(2), name="Brk", hide_base=False)
    # the middle of the hole from the view's centre: the detail's anchor; 32 mm long once the break is closed
    for name, centre in (("Det", (-2.0, 0.0)), ("Part", (6.0, 4.0)), ("Brk", (-4.0, 0.0))):
        view = doc.getObject(name)
        rims = [i for i, _m, _d, _l in drawn_edges(view) for e in [view.getEdgeByIndex(i)]
                if hasattr(e.Curve, "Radius") and abs(e.Curve.Radius - 4) < 1e-3]
        check("4880: %s draws the rim of the hole" % name, bool(rims), rims)
        refs = []
        for index in rims:
            try:
                refs.append(SR.resolve(view, "Edge", index))
            except SR.SheetRefError as exc:
                refs.append(str(exc))
        check("4880: the rim picked in %s is the hole's edge" % name,
              refs and all(r.startswith("Plate.Edge") and hasattr(plate.Shape.getElement(r[6:]).Curve, "Radius") for r in refs),
              refs)
        if not rims:
            continue
        edge = "%s.Edge%d" % (name, rims[0])
        r = run(facade, "DRAWING.DIMENSION", view=name, edge=edge, kind="diameter")
        check("4880: the diameter picked in %s is 8 mm" % name,
              r.succeeded and abs(payload(r, "drawing_dimension")["value_mm"] - 8) < 1e-6, r.message)
        r = run(facade, "DRAWING.DIMENSION.CALLOUT", view=name, edge=edge, kind="hole")
        tip = DX.leader_drawn(doc.getObject(payload(r, "drawing_callout")["leader"]))[0] if r.succeeded else None
        check("4880: the hole callout picked in %s points at a drawn line" % name,
              tip is not None and off_the_drawing(view, tip) < 1e-2,
              r.message if tip is None else (tip, off_the_drawing(view, tip)))
        for kind, size in (("centre_mark", None), ("cosmetic_thread", 3.4)):
            r = run(facade, "DRAWING.ANNOTATE", kind=kind, view=name, edge=edge)
            tags = payload(r, "drawing_annotation").get("tags") or []
            marks = [c for c in view.CosmeticEdges if c.Tag in tags]
            spots = [((c.Start.x + c.End.x) / 2, (c.Start.y + c.End.y) / 2) for c in marks] if size is None \
                else [(c.Center.x, c.Center.y) for c in marks]
            check("4880: the %s picked in %s sits on the hole" % (kind, name),
                  spots and all(near(s, centre, 1e-2) for s in spots), r.message if not spots else (spots, centre))


def case_leader_stops_4881():
    """The leader of a note or callout stops at its text: at the frame in the window, at the words in print."""
    from foamcad.drawing import dims_ext as DX, handlers as HD, text_size as TS

    doc, facade = new_session()
    raw(doc, "Plate", Part.makeBox(60, 30, 10).cut(Part.makeCylinder(5, 10, V(20, 15, 0))))
    must(facade, "DRAWING.NEW_SHEET", name="Sheet")
    must(facade, "DRAWING.VIEW.BASE", sheet="Sheet", source=["Plate"], direction="top", scale=1.0, name="Top", x=MM(150),
         y=MM(150))
    plate = doc.Plate.Shape
    right = "Plate.Edge%d" % next(i for i, e in enumerate(plate.Edges, 1) if near(e.CenterOfMass, (60, 15, 10)))
    rim = "Plate.Edge%d" % next(i for i, e in enumerate(plate.Edges, 1) if near(e.CenterOfMass, (20, 15, 10)))
    for name, text, x, y in (("Up", "Deburr", 220, 200), ("Side", "Will it fit?", 230, 150), ("Low", "WWWW mmmm iiii", 90, 90)):
        must(facade, "DRAWING.ANNOTATE", kind="note", view="Top", edge=right, text=text, name=name, x=MM(x), y=MM(y))
    must(facade, "DRAWING.ANNOTATE", kind="note", view="Top", edge=right, text="Large", name="Large", x=MM(260), y=MM(80),
         font="Arial", text_height=MM(9))
    must(facade, "DRAWING.DIMENSION.CALLOUT", view="Top", edge=rim, kind="hole", through=True, name="Hole", x=MM(80),
         y=MM(200))
    names = ("Up", "Side", "Low", "Large", "Hole")

    def on_side(point, box):
        """How far ``point`` (from the text's middle) is from the sides of ``box`` (left, right, down, up)."""
        return max(point[0] - box[1], -box[0] - point[0], point[1] - box[3], -box[2] - point[1])

    def window(when):
        for name in names:
            note = doc.getObject(name)
            tip, end = DX.leader_drawn(note.AnnoParent)
            at = (end[0] - tip[0] - note.X.Value, end[1] - tip[1] - note.Y.Value)
            off = on_side(at, TS.note_box(note.AnnoText, True))
            check("4881: %s, the leader of %s stops at its frame" % (when, name), abs(off) < 0.01, (off, at))

    def printed(when):
        lines, texts = HD.sheet_content(doc.Sheet)
        for name in names:
            note = doc.getObject(name)
            tip = DX.leader_drawn(note.AnnoParent)[0]
            place = (tip[0] + note.X.Value, tip[1] + note.Y.Value)
            x, y, words, size = min(texts, key=lambda t: abs(t[0] + TS.printed_width(t[2], t[3]) / 2 - place[0])
                                    + abs(t[1] + 0.35 * t[3] - place[1]))
            wide = TS.printed_width(words, size)
            middle = (x + wide / 2, y + 0.35 * size)  # half way up its capitals
            check("4881: %s, %s is printed at its place" % (when, name), near(middle, place, 0.2), (words, middle, place))
            left, right, down, up = TS.note_box(note.AnnoText, True)
            frame = [(place[0] - left, place[1] - down), (place[0] + right, place[1] + up)]
            check("4881: %s, %s is printed with the frame of the window around its words" % (when, name),
                  any(len(p) == 5 and near(min(p), frame[0], 0.01) and near(max(p), frame[1], 0.01) for p, _s in lines)
                  and frame[0][0] < x and x + wide < frame[1][0], (frame, x, wide))
            ends = [pts[-1] for pts, _s in lines if len(pts) == 2 and near(pts[0], tip, 1e-6)
                    and near((0.0,), (((pts[1][0] - tip[0]) * (place[1] - tip[1]) - (pts[1][1] - tip[1]) * (place[0] - tip[0])),),
                             0.01)]
            gap = [on_side((e[0] - place[0], e[1] - place[1]), (left, right, down, up)) for e in ends]
            check("4881: %s, the printed leader of %s stops at that frame" % (when, name),
                  len(gap) == 1 and abs(gap[0]) < 0.01, (gap, ends))

    window("new")
    printed("new")
    # an older drawing: the leader ends at the middle of the text; and a leader the user bent
    old, bent = doc.Up.AnnoParent, doc.Side.AnnoParent
    old.WayPoints = [V(0, 0, 0), V(doc.Up.X.Value, -doc.Up.Y.Value, 0)]
    old.removeProperty("FcStop")
    way = [V(0, 0, 0), V(10, 10, 0), V(30, 0, 0)]
    bent.WayPoints = way
    doc.Low.AnnoText = DX.rich_html("Short")
    must(facade, "DRAWING.REFRESH")
    names = ("Up", "Low", "Large", "Hole")
    window("refreshed")
    printed("refreshed")
    check("4881: a leader the user bent stays as it is", [near(a, b) for a, b in zip(doc.Side.AnnoParent.WayPoints, way)]
          == [True] * 3, doc.Side.AnnoParent.WayPoints)
    again = [list(doc.getObject(n).AnnoParent.WayPoints) for n in names]
    must(facade, "DRAWING.REFRESH")
    check("4881: a second refresh changes nothing", again == [list(doc.getObject(n).AnnoParent.WayPoints) for n in names])


CASES = (case_outline_4849, case_leader_stops_4881, case_every_view_type, case_rotation_4848, case_sections_4854, case_date_4851, case_series_4852,
         case_picks_4880, case_detail_of_turned_4929, case_detail_directions_4880, case_round_picks_4880,
         case_rows_4951, case_hatch_in_detail_4952, case_detail_of_broken, case_crop_4853, case_hatch_4858, case_import_4860, case_delete_4867, case_revision_4868, case_one_of_xy_4869)


def main():
    for step in CASES:
        try:
            step()
            for name in list(FoamApp.listDocuments()):
                FoamApp.closeDocument(name)
        except Exception as exc:  # noqa: BLE001 - a crash is a failure, not a silent skip
            import traceback

            traceback.print_exc()
            check("%s did not raise" % step.__name__, False, repr(exc))
    print("\n" + "\n".join(lines))
    print("RESULT: %d passed, %d failed" % (passed, failed), flush=True)
    if failed or not passed:
        raise SystemExit(1)


main()
