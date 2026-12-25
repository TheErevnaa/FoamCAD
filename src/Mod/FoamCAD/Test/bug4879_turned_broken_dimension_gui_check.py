# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4879, BUG-4886: in the window and in the PDF a dimension lies on the lines the view draws.

A 100 x 40 plate on a sheet at 1:1. Its long edge is dimensioned in a plain view, in the same view turned by 30
degrees and in a broken view. The straight lines the dimension adds to the open page are read from its scene: two
extension lines must go through the ends of the drawn edge, square to it, with the dimension line between them. The
same lines must be in the PDF written with Export PDF from the ribbon. One undo takes a dimension away.
Run through ``Distribution/gui_evidence.py --script``.
"""
import math
import re
import sys
import tempfile
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from _drawing_page import Sheet, wait_idle  # noqa: E402
from p24_live import on_gui  # noqa: E402
import FoamApp as App  # noqa: E402

AT = {"Front": (120.0, 200.0), "Brk": (300.0, 90.0)}
DIM_LINES = 65536 + 17  # UserType::QGIDimLines (TechDraw/Gui/QGIUserTypes.h)
NUMBER = re.compile(rb"[-+]?(?:\d+\.?\d*|\.\d+)")


def scene_lines():
    """Straight dimension lines of the open page: ((x, y), (x, y)) in sheet mm, longer than 2 mm."""
    def read():
        import shiboken6
        from PySide6 import QtWidgets
        out = []
        for item in Sheet.page().scene().items():
            if item.type() != DIM_LINES or not item.isVisible():
                continue
            # the page's own item classes reach Python as plain items; this one is a path item
            item = shiboken6.wrapInstance(shiboken6.getCppPointer(item)[0], QtWidgets.QGraphicsPathItem)
            path = item.mapToScene(item.path())
            points = [path.elementAt(i) for i in range(path.elementCount())]
            for a, b in zip(points, points[1:]):
                if b.isLineTo():
                    out.append(((a.x / 10, -a.y / 10), (b.x / 10, -b.y / 10)))
        return out
    return [s for s in on_gui(read) if math.dist(*s) > 2.0]


def pdf_lines(path):
    """The straight lines of a PDF page in sheet mm."""
    out = []
    for blob in re.findall(rb"stream\r?\n(.*?)\r?\nendstream", Path(path).read_bytes(), re.S):
        try:
            text = zlib.decompress(blob)
        except zlib.error:
            continue
        matrix, stack, values, last = (1, 0, 0, 1, 0, 0), [], [], None
        for word in text.split():
            if NUMBER.fullmatch(word):
                values.append(float(word))
                continue
            if word == b"q":
                stack.append(matrix)
            elif word == b"Q" and stack:
                matrix = stack.pop()
            elif word == b"cm" and len(values) >= 6:
                a, b, c, d, e, f = values[-6:]
                A, B, C, D, E, F = matrix
                matrix = (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D, e * A + f * C + E, e * B + f * D + F)
            elif word in (b"m", b"l") and len(values) >= 2:
                x, y = values[-2:]
                a, b, c, d, e, f = matrix
                here = ((a * x + c * y + e) * 25.4 / 72, (b * x + d * y + f) * 25.4 / 72)
                if word == b"l" and last:
                    out.append((last, here))
                last = here
            values = []
    return out


def off_line(point, line):
    (x0, y0), (x1, y1) = line
    return abs((x1 - x0) * (point[1] - y0) - (y1 - y0) * (point[0] - x0)) / math.dist(*line)


def direction(line):
    return math.degrees(math.atan2(line[1][1] - line[0][1], line[1][0] - line[0][0])) % 180


def turned_by(line, angle):
    d = abs(direction(line) - angle % 180)
    return min(d, 180 - d)


def same(a, b, tol=0.15):
    return any(math.dist(a[0], p) < tol and math.dist(a[1], q) < tol for p, q in (b, b[::-1]))


def on_the_edge(lane, tag, new, ends, angle):
    """The dimension's own lines *new* against the drawn edge *ends*; returns its extension lines."""
    square = [s for s in new if turned_by(s, angle + 90) < 0.2]
    along = [s for s in new if turned_by(s, angle) < 0.2]
    held = [[s for s in square if off_line(p, s) < 0.1] for p in ends]
    lane.check(all(held), "%s: an extension line goes through both ends of the drawn edge" % tag,
               {"ends": ends, "lines": [[(round(x, 2), round(y, 2)) for x, y in s] for s in new][:8]})
    reach = [((p[0] - ends[0][0]) * math.cos(math.radians(angle)) + (p[1] - ends[0][1]) * math.sin(math.radians(angle)))
             for s in along for p in s]
    lane.check(bool(reach) and abs(min(reach)) < 0.2 and abs(max(reach) - math.dist(*ends)) < 0.2,
               "%s: the dimension line spans the drawn edge" % tag, reach and (min(reach), max(reach)))
    return held[0][:1] + held[1][:1]


def scenario(live, lane):
    live.esc_to_idle()
    s = Sheet(live)
    plate = live.feature("Plate", lambda Part, V: Part.makeBox(100, 40, 10))
    edge = on_gui(lambda: next("%s.Edge%d" % (plate, n) for n, e in enumerate(
        App.getDocument(s.doc).getObject(plate).Shape.Edges, 1)
        if abs(e.Length - 100) < 1e-6 and e.BoundBox.YMax < 1e-6 and e.BoundBox.ZMin > 9.9))
    ok, made = live.ex("DRAWING.NEW_SHEET", name="Turned", template="A3_Landscape")
    lane.check(ok, "fixture: a sheet", str(made)[:200])
    sheet = s.objects("TechDraw::DrawPage")[0]
    for name, at in (("Front", AT["Front"]), ("Base", AT["Brk"])):  # a broken view takes the place of its base
        ok, made = live.ex("DRAWING.VIEW.BASE", sheet=sheet, source=[plate], direction="top", scale=1.0, name=name,
                           x=live.mm(at[0]), y=live.mm(at[1]))
        lane.check(ok, "fixture: a top view %s" % name, str(made)[:200])
    ok, made = live.ex("DRAWING.VIEW.BROKEN", base="Base", start=live.mm(30), end=live.mm(70), gap=live.mm(4), name="Brk")
    lane.check(ok, "fixture: a broken view", str(made)[:200])

    def place():
        view = App.getDocument(s.doc).getObject("Brk")
        view.X, view.Y = AT["Brk"]
        App.getDocument(s.doc).recompute()
    on_gui(place)
    lane.check(s.open_page(sheet), "the sheet page is open")
    for name in ("Front", "Brk"):
        wait_idle(s.doc, name, 20)
    time.sleep(1.0)

    def ends(name, half, angle):
        """The plate's edge at y 0 on the sheet: its ends are *half* from the view's middle, 20 below it."""
        c, n = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        x, y = AT[name]
        return [(x + u * c + 20 * n, y + u * n - 20 * c) for u in (-half, half)]

    def dimensioned(view, name):
        before = scene_lines()
        ok, made = live.ex("DRAWING.DIMENSION", view=view, edge=edge, kind="length", name=name)
        lane.check(ok, "%s is added" % name, str(made)[:200])
        time.sleep(1.5)
        lane.check(abs(on_gui(lambda: App.getDocument(s.doc).getObject(name).getRawValue()) - 100) < 1e-6,
                   "%s reads 100" % name)
        return [a for a in scene_lines() if not any(same(a, b, 0.01) for b in before)]

    plain = dimensioned("Front", "DimPlain")
    on_the_edge(lane, "plain view", plain, ends("Front", 50, 0), 0)

    def turn(angle):
        d = App.getDocument(s.doc)
        d.openTransaction("Turn")
        d.getObject("Front").Rotation = angle
        d.recompute()
        d.commitTransaction()
    base = scene_lines()
    on_gui(lambda: turn(30))
    wait_idle(s.doc, "Front", 20)
    time.sleep(1.5)
    keep = on_the_edge(lane, "4879: the view turned 30 after it was dimensioned",
                       [a for a in scene_lines() if not any(same(a, b, 0.01) for b in base)], ends("Front", 50, 30), 30)
    broken = dimensioned("Brk", "DimBroken")
    keep += on_the_edge(lane, "4886: broken view", broken, ends("Brk", 32, 0), 0)

    target = Path(tempfile.mkdtemp(prefix="bug4879")) / "sheet.pdf"
    live.open_tool("FoamCAD_DrawingExportPdf")
    time.sleep(0.6)
    lane.check(live.set_field("path", str(target).replace("\\", "/"), then="Tab"), "the PDF file name is typed")
    live.commit("Done", wait_ms=200)
    s.settle(lambda: target.exists() and target.stat().st_size > 1000, 60)
    live.esc_to_idle()
    printed = pdf_lines(target) if target.exists() else []
    lane.check(len(keep) == 4 and all(any(same(a, b) for b in printed) for a in keep),
               "4879, 4886: the PDF has the same extension lines", {"in the PDF": len(printed), "wanted": keep})

    def undo():
        App.getDocument(s.doc).undo()
        return App.getDocument(s.doc).getObject("DimBroken") is None
    lane.check(on_gui(undo), "one undo takes the last dimension away")


if __name__ in ("__main__", "bug4879_turned_broken_dimension_gui_check"):
    L.run(scenario, "bug4879_turned_broken_dimension_gui_check", timeout=300)
