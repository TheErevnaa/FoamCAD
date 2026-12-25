# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4832, BUG-4850: a drawing section never stays "being drawn", so the next drawing operation is not held.

- 4832: Section View from the ribbon, kind aligned, three points clicked on the base view, Done. The section is drawn
  and reports no result pending; Export PDF from the ribbon starts at once and not after the two minutes the scheduler
  holds a drawing operation for a view that is still drawing. One undo takes the section away; Esc closes the panel.
- 4850: a box 100 long, cut at 55: with length 50 the cut is empty, with length 100 the section is drawn again.
Driven with the MCP input tools (p24_live). Run through ``Distribution/gui_evidence.py --script``.
"""
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from _drawing_page import Sheet, view_state, wait_idle  # noqa: E402
from p24_live import on_gui  # noqa: E402
import FoamApp as App  # noqa: E402

VIEW_AT = (200.0, 150.0)
LIMIT_S = 30.0  # far below the scheduler's 120 s hold, far above a PDF of this sheet


def aligned(live, lane):
    s = Sheet(live)
    solid = live.feature("Plate", lambda Part, V: Part.makeBox(100, 40, 30).cut(Part.makeCylinder(8, 30, V(30, 20, 0))))
    ok, made = live.ex("DRAWING.NEW_SHEET", name="AlignedSheet")
    lane.check(ok, "fixture: a sheet", str(made)[:200])
    sheet = s.objects("TechDraw::DrawPage")[0]
    ok, made = live.ex("DRAWING.VIEW.BASE", sheet=sheet, source=[solid], direction="top", scale=1.0,
                       x=live.mm(VIEW_AT[0]), y=live.mm(VIEW_AT[1]))
    lane.check(ok, "fixture: a top view", str(made)[:200])
    view = s.objects("TechDraw::DrawViewPart")[0]
    lane.check(s.open_page(sheet), "the sheet page is open")
    time.sleep(1.0)
    live.tab(live.ribbon["FoamCAD_DrawingSection"][0])
    time.sleep(1.0)

    def open_aligned():
        live.select(view)
        live.open_tool("FoamCAD_DrawingSection")
        time.sleep(0.6)
        for _attempt in range(3):  # a list that did not open in time is opened again
            name, f = live.scroll_to("kind")
            if f is not None:
                live.ptr(action="click", widget=name, point=live.inside(f, live.geometry(name).get("width") or 270),
                         wait_ms=500)
                live.ptr(action="click", item="aligned", wait_ms=500)
                time.sleep(0.3)
            if (live.field("kind") or {}).get("value") == "aligned":
                return True
        return False
    lane.check(open_aligned(), "the Section panel is on kind aligned")
    for x, y in ((-45.0, 0.0), (0.0, 0.0), (35.0, 15.0)):
        s.click(VIEW_AT[0] + x, VIEW_AT[1] + y)
        time.sleep(0.4)
    points = str((live.field("points") or {}).get("value") or "")
    lane.check(points.count(":") == 6, "three clicks on the view give three cutting-line points", points)
    undo0 = live.undo()
    live.commit("Done")
    s.settle(lambda: len(s.objects("TechDraw::DrawComplexSection")) == 1, 30)
    sections = s.objects("TechDraw::DrawComplexSection")
    if not lane.check(len(sections) == 1 and live.undo() == undo0 + 1, "Done adds the section as one undo step",
                      {"sections": sections, "undo": [undo0, live.undo()]}):
        return
    live.esc_to_idle()
    waiting, edges = wait_idle(s.doc, sections[0], 15)
    s.settle(lambda: view_state(s.doc, sections[0])[1] > 0, 15)
    waiting, edges = view_state(s.doc, sections[0])
    lane.check(edges > 0, "4832: the aligned section is drawn", edges)
    lane.check(not waiting, "4832: the drawn section reports no result pending", waiting)

    target = Path(tempfile.mkdtemp(prefix="bug4832")) / "sheet.pdf"
    live.open_tool("FoamCAD_DrawingExportPdf")
    time.sleep(0.6)
    lane.check(live.set_field("path", str(target).replace("\\", "/"), then="Tab"), "the PDF file name is typed")
    t0 = time.monotonic()
    live.commit("Done", wait_ms=200)
    while not target.exists() and time.monotonic() - t0 < 150:
        time.sleep(0.2)
    took = time.monotonic() - t0
    lane.check(target.exists() and took < LIMIT_S, "4832: Export PDF starts at once", "%.1f s" % took)
    s.settle(lambda: target.exists() and target.stat().st_size > 1000, 10)
    live.esc_to_idle()

    # Esc on the panel changes nothing; one undo removes the section
    undo0 = live.undo()
    open_aligned()
    live.keys("Escape", wait_ms=600)
    live.esc_to_idle()
    lane.check(live.undo() == undo0 and len(s.objects("TechDraw::DrawComplexSection")) == 1,
               "Esc closes the Section panel with no undo step", [undo0, live.undo()])

    def undo():
        App.getDocument(s.doc).undo()
        return [o.Name for o in App.getDocument(s.doc).Objects if o.TypeId == "TechDraw::DrawComplexSection"]
    left = on_gui(undo)
    lane.check(not left, "one undo takes the section away", left)


def emptied(live, lane, side):
    """4850: at length 50 the plane at 55 misses the bar: one side cuts all of it away (an empty cut), the other nothing.
    The section must come back at length 100."""
    s = Sheet(live)
    tag = "Plus" if side == "+" else "Minus"
    top, cut = "Top%s" % tag, "Cut%s" % tag
    doc = s.doc

    def build():
        d = App.getDocument(doc)
        box = d.addObject("Part::Box", "Bar%s" % tag)
        box.Length, box.Width, box.Height = 100, 20, 20
        d.recompute()
        return box.Name
    box = on_gui(build)
    ok, made = live.ex("DRAWING.NEW_SHEET", name="EmptySheet%s" % tag)
    lane.check(ok, "fixture: a second sheet", str(made)[:200])
    sheet = s.objects("TechDraw::DrawPage")[-1]
    ok, made = live.ex("DRAWING.VIEW.BASE", sheet=sheet, source=[box], direction="top", scale=1.0, name=top)
    lane.check(ok, "fixture: a view of the bar", str(made)[:200])
    ok, made = live.ex("DRAWING.VIEW.SECTION", base=top, axis="x", side=side, offset=live.mm(55), name=cut)
    lane.check(ok, "fixture: a section at 55, side %s" % side, str(made)[:200])
    s.settle(lambda: view_state(doc, cut)[1] > 0, 20)
    waiting, edges = wait_idle(doc, cut, 15)
    lane.check(edges > 0 and not waiting, "4850: the section at 55 of the bar 100 long is drawn", (waiting, edges))

    def length(value):
        d = App.getDocument(doc)
        d.getObject(box).Length = value
        d.recompute()
    on_gui(lambda: length(50))
    waiting, _none = wait_idle(doc, cut, 15)
    lane.check(not waiting, "4850: with length 50 (side %s) no result is pending" % side, waiting)
    on_gui(lambda: length(100))
    s.settle(lambda: view_state(doc, cut) == (False, edges), 20)
    waiting, back = wait_idle(doc, cut, 20)  # a view that changed again while drawn is drawn once more
    box_x = on_gui(lambda: [e.BoundBox.XLength for e in App.getDocument(doc).getObject(cut).getVisibleEdges()])
    lane.check(not waiting and back == edges and max(box_x or [0]) > 19, "4850: with length 100 the section is drawn again",
               {"waiting": waiting, "edges": [edges, back], "width": max(box_x or [0])})
    # the drawn edges could be the old ones: a new width must show in the section
    def widen():
        d = App.getDocument(doc)
        d.getObject(box).Width = 30
        d.recompute()
    on_gui(widen)

    def widest():
        return on_gui(lambda: max([max(e.BoundBox.XLength, e.BoundBox.YLength) for e in
                                   App.getDocument(doc).getObject(cut).getVisibleEdges()] or [0]))
    s.settle(lambda: abs(widest() - 30) < 0.01, 20)
    lane.check(abs(widest() - 30) < 0.01, "4850: the section follows the model after the empty cut", widest())


def scenario(live, lane):
    live.esc_to_idle()
    aligned(live, lane)
    emptied(live, lane, "+")
    emptied(live, lane, "-")


if __name__ in ("__main__", "bug4832_aligned_section_gui_check"):
    L.run(scenario, "bug4832_aligned_section_gui_check", timeout=400)
