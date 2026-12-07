# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W3-F: GUI vs MCP for Drawing Dimension (route_diff; the cell lane 4-F left open).

In a fresh document a part, a sheet and a top base view are made over MCP (the fixture). The page is opened, an edge
of the view is selected, Drawing Dimension is opened from the ribbon and a click on empty sheet places the dimension
(one undo step), all through the MCP input tools. The command the GUI sent is replayed over MCP in a second fresh
document with the same fixture, and the two documents are compared object by object (``harness/route_diff``).
Run: python <gui_slot.py> p24-w3-f --runtime f --script Test/w3f_dimension_route_gui_check.py --json <out.json>
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from p24_live import on_gui  # noqa: E402
from harness import panel_fields, route_diff  # noqa: E402
import FoamApp as App  # noqa: E402

RECORDER = panel_fields.Recorder()
PAGE = "P24W3FDimPage"


def _page():
    from Gui import drawing_sheet_pick as P
    pages = P.page_views()
    return pages[0] if pages else None


class Run:
    def __init__(self, live, lane):
        self.live, self.lane, self.c = live, lane, live.c
        self.doc, self.n, self.rows = None, 0, []

    def fresh(self, tag):
        self.close_doc()
        self.n += 1
        made, err = self.c.tool("document_create", name="W3FD%s%d" % (tag, self.n), pid=os.getpid())
        if err:
            raise RuntimeError("document_create: %s" % made)
        self.doc = made["document"]
        self.c.tool("session_attach", session_id=made["session_id"])

        def activate():
            import FoamGui
            App.setActiveDocument(self.doc)
            FoamGui.setActiveDocument(self.doc)
        on_gui(activate)

    def close_doc(self):
        if self.doc:
            name = self.doc
            self.c.tool("session_detach")
            on_gui(lambda: App.closeDocument(name) if name in App.listDocuments() else None)
            self.doc = None

    def undo(self):
        return on_gui(lambda: App.getDocument(self.doc).UndoCount)

    def capture(self, **kw):
        name = self.doc
        return on_gui(lambda: route_diff.capture_document(App.getDocument(name), **kw))

    def fixture(self):
        """The same part, sheet and view in the current document (MCP for the drawing objects)."""
        name = self.doc

        def part():
            import Part
            doc = App.getDocument(name)
            obj = doc.addObject("Part::Feature", "W3FPart")
            obj.Shape = Part.makeBox(100, 40, 30)
            doc.recompute()
            return obj.Name
        solid = on_gui(part)
        ok1, _ = self.live.ex("DRAWING.NEW_SHEET", name="W3FSheet")
        sheet = on_gui(lambda: [o.Name for o in App.getDocument(name).Objects if o.TypeId == "TechDraw::DrawPage"][0])
        ok2, _ = self.live.ex("DRAWING.VIEW.BASE", sheet=sheet, source=[solid], direction="top", scale=1.0,
                              x=self.live.mm(200.0), y=self.live.mm(150.0))
        view = on_gui(lambda: [o.Name for o in App.getDocument(name).Objects
                               if o.TypeId == "TechDraw::DrawViewPart"][0])
        return ok1 and ok2, sheet, view


def _quantities(live, params):
    """Recorded params back to facade values: [number, unit] pairs become Quantities."""
    def back(v):
        if isinstance(v, list) and len(v) == 2 and isinstance(v[0], (int, float)) and isinstance(v[1], str):
            return live.Q(float(v[0]), v[1])
        if isinstance(v, list):
            return [back(x) for x in v]
        return v
    return {k: back(v) for k, v in params.items()}


def _patient_open(live):
    """``live.open_tool`` made again while the ribbon still lays its tab out: right after a drawing page opens, the
    tool button was reported hidden for a moment (P24-W3F-003)."""
    plain = live.open_tool

    def open_tool(action, wait_ms=1500):
        out = None
        for _attempt in range(5):
            out = plain(action, wait_ms=wait_ms)
            value = out[0] if isinstance(out, tuple) else out
            if not (isinstance(value, dict) and value.get("code") == "MISSING_REFERENCE"):
                return out
            time.sleep(0.8)
        return out
    live.open_tool = open_tool


def scenario(live, lane):
    RECORDER.install()
    _patient_open(live)
    run = Run(live, lane)
    try:
        live.esc_to_idle()
        run.fresh("G")
        ok, sheet, view = run.fixture()
        lane.check(ok, "fixture: sheet and top base view over MCP")
        doc = run.doc

        def show():
            import FoamGui
            FoamGui.getDocument(doc).getObject(sheet).doubleClicked()
        on_gui(show)
        for _ in range(60):
            if on_gui(lambda: _page() is not None):
                break
            time.sleep(0.2)
        time.sleep(1.0)

        def straight_edge():
            v = App.getDocument(doc).getObject(view)
            for i in range(len(v.getVisibleEdges())):
                e = v.getEdgeByIndex(i)
                if "Line" in type(e.Curve).__name__ and e.Length > 50:
                    return "Edge%d" % i
            return "Edge0"
        edge = on_gui(straight_edge)
        undo0, mark = run.undo(), RECORDER.mark()
        on_gui(lambda: _select(doc, view, edge))  # fixture: the edge picked on the sheet
        live.open_tool("FoamCAD_DrawingDimension", wait_ms=2000)
        time.sleep(0.8)
        f = live.field("edge")
        lane.check(f is not None and edge in str(f.get("value")), "the Dimension panel opens on the selected edge",
                   f and f.get("value"))

        def px():
            from PySide6 import QtCore
            page = _page()
            page.viewport().setObjectName(PAGE)
            scene = QtCore.QPointF(200.0 * 10.0, -195.0 * 10.0)
            at = page.mapFromScene(scene)
            if not page.viewport().rect().adjusted(30, 30, -30, -30).contains(at):
                page.centerOn(scene)
                at = page.mapFromScene(scene)
            return [at.x(), at.y()]
        point = on_gui(px)
        live.ptr(action="click", widget=PAGE, point=point, wait_ms=900)
        end = time.monotonic() + 20
        while time.monotonic() < end and not (RECORDER.commits(mark) and run.undo() != undo0):
            time.sleep(0.25)
        time.sleep(0.8)
        commits = [c for c in RECORDER.commits(mark) if c["command_id"] == "DRAWING.DIMENSION"]
        lane.check(run.undo() - undo0 == 1 and len(commits) == 1,
                   "a click on empty sheet commits the dimension (one undo step)",
                   {"undo": [undo0, run.undo()], "commits": [c["params"] for c in commits]})
        live.esc_to_idle()
        if not commits:
            return
        sent = dict(commits[0]["params"])
        lane.note("GUI sent DRAWING.DIMENSION %s" % json.dumps(sent, default=str))
        gui_cap = run.capture(undo_steps=1)
        run.fresh("M")
        ok, _sheet, _view = run.fixture()
        undo0 = run.undo()
        ok_dim, value = live.ex("DRAWING.DIMENSION", **_quantities(live, sent))
        result = route_diff.compare(gui_cap, run.capture(gui=True, undo_steps=run.undo() - undo0))
        summary = route_diff.summary(result)
        lane.check(ok and ok_dim and summary.endswith("PASS"),
                   "Drawing Dimension: GUI and MCP give the same objects (route_diff)",
                   summary if ok_dim else json.dumps(value, default=str)[:300])
        run.rows.append({"case": "Drawing Dimension, as sent", "params": sent, "summary": summary, "diff": result})
    finally:
        RECORDER.uninstall()
        try:
            live.esc_to_idle()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass
        (Path(live.folder) / "rows.json").write_text(json.dumps(run.rows, indent=1, default=str), encoding="utf-8")


def _select(doc, view, edge):
    import FoamGui
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc, view, edge)


L.run(scenario, "w3f_dim_route", timeout=600)
