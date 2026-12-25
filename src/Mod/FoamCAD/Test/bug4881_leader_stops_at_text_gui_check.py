# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: the leader of a note or a callout stops at its text (BUG-4881, PLAN-037 lane b2).

The sheet is drawn once with the note hidden, so that only its leader is left there: the leader reaches the note's
frame and does not run into it -- for a short and a long text, a note beside, above or below its arrow, its own font
and height, a turned view, a callout, and after the text was changed or the note was moved and the drawing refreshed.
Run: Distribution/gui_evidence.py --script Test/bug4881_leader_stops_at_text_gui_check.py --json <out>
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

RECT, TEXT, NOTE = 65536 + 4, 65536 + 6, 65536 + 27  # TechDraw's item types (QGIUserTypes.h)


def reach(note):
    """How far (mm) the leader of ``note`` runs into its frame; negative: it ends before it.  With it: the size of the
    text as it is drawn (mm)."""
    from foamcad.drawing import dims_ext as DX
    from PySide6 import QtCore, QtGui
    scene = W._page().scene()
    tip = DX.leader_drawn(note.AnnoParent)[0]
    at = QtCore.QPointF((tip[0] + note.X.Value) * 10, -(tip[1] + note.Y.Value) * 10)
    parts = {}
    for item in scene.items():
        if item.type() == NOTE and item.isVisible():
            kids = {k.type(): k for k in item.childItems()}
            off = kids[TEXT].sceneBoundingRect().center() - at
            if abs(off.x()) + abs(off.y()) < 10:
                parts = {"note": item, **kids}
    if not parts:
        return None, "the note is not where it should be"
    box, words = parts[RECT].sceneBoundingRect(), parts[TEXT].boundingRect()
    size = (round(words.width() / 10.0, 2), round(words.height() / 10.0, 2))
    area = box.adjusted(-20, -20, 20, 20)
    image = QtGui.QImage(int(area.width() * 2), int(area.height() * 2), QtGui.QImage.Format_RGB32)
    image.fill(QtGui.QColor("white"))
    painter = QtGui.QPainter(image)
    parts["note"].setVisible(False)
    try:
        scene.render(painter, QtCore.QRectF(image.rect()), area)
    finally:
        parts["note"].setVisible(True)
        painter.end()
    deep = None
    for i in range(image.width()):
        for j in range(image.height()):
            if image.pixelColor(i, j).lightness() < 160:
                x, y = area.left() + (i + 0.5) / 2.0, area.top() + (j + 0.5) / 2.0
                inside = min(x - box.left(), box.right() - x, y - box.top(), box.bottom() - y)
                deep = inside if deep is None else max(deep, inside)
    return None if deep is None else round(deep / 10.0, 2), size


def scenario(live, lane):
    s = W.Sheet(live, lane)
    doc = live.made["document"]
    d = lambda: App.getDocument(doc)  # noqa: E731
    mm = live.mm

    def made(op, **kw):
        ok, reply = live.ex(op, **kw)
        lane.check(ok, "fixture: %s %s" % (op, kw.get("name", "")), "" if ok else str(reply)[:300])
        time.sleep(0.4)
        return ok

    def stops(name, what):
        got = on_gui(lambda: reach(d().getObject(name)))
        lane.check(got[0] is not None and -0.3 <= got[0] <= 0.6, "4881: the leader stops at %s" % what, got)

    try:
        live.esc_to_idle()
        live.feature("Plate", lambda Part, V: Part.makeBox(60, 30, 10).cut(Part.makeCylinder(5, 10, V(20, 15, 0))))
        made("DRAWING.NEW_SHEET", name="Sheet1")
        for name, x, y in (("Top", 110, 240), ("Low", 110, 120), ("Tilt", 290, 210)):
            made("DRAWING.VIEW.BASE", sheet="Sheet1", source=["Plate"], direction="top", scale=1.0, name=name, x=mm(x),
                 y=mm(y))
        on_gui(lambda: (setattr(d().getObject("Tilt"), "Rotation", 30), d().recompute()))
        lane.check(s.open_page("Sheet1"), "the sheet page is open")
        time.sleep(1.5)
        live.tab(live.ribbon["FoamCAD_DrawingNote"][0])
        time.sleep(1.0)
        edges = on_gui(lambda: {"right" if e.CenterOfMass.x > 59 else "rim": "Plate.Edge%d" % i
                                for i, e in enumerate(d().getObject("Plate").Shape.Edges, 1)
                                if (abs(e.CenterOfMass.x - 60) < 1e-6 and abs(e.CenterOfMass.y - 15) < 1e-6
                                    or len(e.Vertexes) == 1) and e.CenterOfMass.z > 9})

        def note(name, view, text, edge="right", **kw):
            made("DRAWING.ANNOTATE", kind="note", view=view, edge=edges[edge], text=text, name=name, **kw)

        note("Short", "Top", "Deburr")
        stops("Short", "a short note")
        note("Long", "Top", "Break all sharp edges by 0.5 mm MAX", edge="rim", x=mm(85), y=mm(275))
        stops("Long", "a long note")
        note("Level", "Low", "Will it fit?", x=mm(190), y=mm(120))
        stops("Level", "a note level with its arrow")
        note("Under", "Low", "Look from below", edge="rim", x=mm(60), y=mm(80))
        stops("Under", "a note below its arrow")
        note("Styled", "Low", "Arial text MW", x=mm(200), y=mm(80), font="Arial", text_height=mm(8))
        stops("Styled", "a note with its own font and height")
        # placed: at its own place TechDraw snaps it level with another view, 1 mm off, in the window only
        note("Turned", "Tilt", "Tilted", x=mm(360), y=mm(260))
        stops("Turned", "a note on a turned view")
        made("DRAWING.DIMENSION.CALLOUT", view="Low", edge=edges["rim"], kind="hole", through=True, name="Hole", x=mm(70),
             y=mm(165))
        stops("Hole", "a callout")
        live.shot("notes")

        def edited():
            from foamcad.drawing import dims_ext as DX
            d().getObject("Short").AnnoText = DX.rich_html("Deburr both")
            d().getObject("Level").X, d().getObject("Level").Y = 60, 30
            d().recompute()
        on_gui(edited)
        time.sleep(1.0)
        stops("Short", "a note whose text was changed")
        stops("Level", "a note that was moved")
        on_gui(lambda: (setattr(d().getObject("Tilt"), "Rotation", 0), d().recompute()))
        time.sleep(1.0)
        stops("Turned", "a note whose view was turned back")
        live.shot("edited")
        undo0 = live.undo()
        made("DRAWING.REFRESH")
        lane.check(live.undo() - undo0 <= 1, "4881: a refresh is at most one step")
        live.keys("Ctrl+Z", wait_ms=1500)
        stops("Short", "it also after an Undo")
    finally:
        try:
            live.esc_to_idle()
        except Exception:  # noqa: BLE001
            pass


L.run(scenario, "bug4881_leader_stops_at_text", timeout=400)
