# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W3-F: drawing panels driven on a real sheet through the MCP input tools.

Rows: BUG-2791 (Detail: centre picked on the base view, a circle on the sheet, x/y placement), BUG-2792 (Callout x/y),
BUG-2793 (Section cutting-line points picked on the sheet), BUG-2799 (Base View ghost under the pointer), BUG-2865
(name fields), BUG-2871 (Crop opens on the selected view), BUG-3151 (a second sheet click right after a keep-open
commit). The page viewport is given an objectName so ``input_pointer`` can address it (fixture set-up); every click,
move and key is an MCP input call. Facade commands the GUI builds are read with ``harness/panel_fields.Recorder``.
Run: python <gui_slot.py> p24-w3-f --runtime f --script Test/w3f_drawing_p24_gui_check.py --json <out.json>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from p24_live import on_gui  # noqa: E402
from harness import panel_fields  # noqa: E402
import FoamApp as App  # noqa: E402

PAGE = "P24W3FPage"
RECORDER = panel_fields.Recorder()
VIEW_AT = (200.0, 150.0)  # the base view's centre on the sheet (mm)


def _page():
    """The drawing page in front; the first one may belong to a document an earlier script left open."""
    import FoamGui
    from Gui import drawing_sheet_pick as P
    from PySide6 import QtWidgets
    pages = P.page_views()
    front = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea).activeSubWindow()
    return next((p for p in pages if front is not None and front.isAncestorOf(p)), pages[0] if pages else None)


def _dock():
    import FoamGui
    from PySide6 import QtWidgets
    for dock in FoamGui.getMainWindow().findChildren(QtWidgets.QDockWidget, "FoamCADOptions"):
        if dock.isVisible() and getattr(dock, "_foamcad_tool_id", ""):
            return dock
    return None


class Sheet:
    def __init__(self, live, lane):
        self.live, self.lane = live, lane
        self.doc = live.made["document"]

    def objects(self, type_id=None):
        name = self.doc
        return on_gui(lambda: [o.Name for o in App.getDocument(name).Objects
                               if type_id is None or o.TypeId == type_id])

    def prop(self, obj, *names):
        doc = self.doc

        def read():
            o = App.getDocument(doc).getObject(obj)
            return [(lambda v: float(getattr(v, "Value", v)) if not isinstance(getattr(o, n, None), str)
                     else getattr(o, n))(getattr(o, n, None)) for n in names]
        return on_gui(read)

    def open_page(self, sheet):
        doc = self.doc

        def show():
            import FoamGui
            FoamGui.getDocument(doc).getObject(sheet).doubleClicked()
        on_gui(show)
        for _ in range(60):
            if on_gui(lambda: _page() is not None):
                break
            time.sleep(0.2)

        def name():
            page = _page()
            if page is None:
                return False
            page.viewport().setObjectName(PAGE)
            return True
        return on_gui(name)

    def px(self, x, y):
        """Viewport pixel of sheet point (x, y) mm, scrolled into view first; and the sheet point under that pixel."""
        def find():
            from PySide6 import QtCore
            from Gui import drawing_sheet_pick as P
            page = _page()
            page.viewport().setObjectName(PAGE)
            scene = QtCore.QPointF(x * 10.0, -y * 10.0)
            at = page.mapFromScene(scene)
            if not page.viewport().rect().adjusted(30, 30, -30, -30).contains(at):
                page.centerOn(scene)
                at = page.mapFromScene(scene)
            back = page.mapToScene(at)
            return [at.x(), at.y()], P.scene_to_sheet(back.x(), back.y())
        return on_gui(find)

    def click(self, x, y, wait_ms=900):
        at, sheet = self.px(x, y)
        out = self.live.ptr(action="click", widget=PAGE, point=at, wait_ms=wait_ms)
        return sheet, out

    def settle(self, cond, seconds=15.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.25)
        return bool(cond())

    def values(self):
        return on_gui(lambda: panel_fields.form_values(_dock()) if _dock() is not None else {})

    def state(self):
        """The open form's commit guards (read from its apply closure) -- why a commit did not go out."""
        def read():
            import FoamGui
            dock = _dock()
            fn = getattr(dock, "_foamcad_apply", None)
            if fn is None:
                return {"dock": dock is not None}
            cells = dict(zip(fn.__code__.co_freevars, fn.__closure__ or ()))
            out = {"tool": getattr(dock, "_foamcad_tool_id", ""), "status_text": dock._foamcad_status.text()[:200],
                   "selection": [(o.ObjectName, list(o.SubElementNames)) for o in FoamGui.Selection.getSelectionEx()],
                   "summary": bool(getattr(dock, "_foamcad_context_summary", False))}
            for key in ("closed", "committing", "preview_state", "invalid_flag", "field_notes", "deferred_receipt"):
                if key in cells:
                    try:
                        out[key] = repr(cells[key].cell_contents)[:160]
                    except ValueError:
                        out[key] = "<empty>"
            try:
                out["document_ok"] = App.listDocuments().get(cells["document"].cell_contents.Name)                     is cells["document"].cell_contents
            except Exception as exc:  # noqa: BLE001
                out["document_ok"] = repr(exc)[:80]
            return out
        return on_gui(read)


def scenario(live, lane):
    RECORDER.install()
    s = Sheet(live, lane)
    try:
        live.esc_to_idle()

        def part(Part, V):
            return Part.makeBox(100, 40, 30).cut(Part.makeCylinder(8, 30, V(30, 20, 0)))
        solid = live.feature("W3FPart", part)
        ok, made = live.ex("DRAWING.NEW_SHEET", name="W3FSheet")
        lane.check(ok, "fixture: a sheet", str(made)[:200])
        sheet = s.objects("TechDraw::DrawPage")[0]
        ok, made = live.ex("DRAWING.VIEW.BASE", sheet=sheet, source=[solid], direction="top", scale=1.0,
                           x=live.mm(VIEW_AT[0]), y=live.mm(VIEW_AT[1]))
        lane.check(ok, "fixture: a top base view at scale 1", str(made)[:200])
        view = s.objects("TechDraw::DrawViewPart")[0]
        lane.check(s.open_page(sheet), "the sheet page is open and addressable")
        time.sleep(1.0)

        def circle_edge():
            v = App.getDocument(s.doc).getObject(view)
            for i in range(len(v.getVisibleEdges())):
                edge = v.getEdgeByIndex(i)
                if "Circle" in type(edge.Curve).__name__:
                    return "Edge%d" % i
            return None
        circle = on_gui(circle_edge)
        lane.note("view %s, circle %s" % (view, circle))

        # ---- BUG-2865: a name field on every drawing panel that makes a named object
        # the page just opened: the ribbon lays its Drawing tab out once before the first tool button is clicked (two
        # runs found the Base View button still hidden right after the page opened)
        live.tab(live.ribbon["FoamCAD_DrawingBaseView"][0])
        time.sleep(1.0)
        for action, label, select in (("FoamCAD_DrawingBaseView", "Base View", (solid,)),
                                      ("FoamCAD_DrawingProjectedView", "Projected View", (view,)),
                                      ("FoamCAD_DrawingSection", "Section View", (view,)),
                                      ("FoamCAD_DrawingDetail", "Detail View", (view,)),
                                      ("FoamCAD_DrawingDimension", "Drawing Dimension", (view + ".Edge0",)),
                                      ("FoamCAD_DrawingNote", "Note", (view,))):
            keys = ["name"] + (["x", "y"] if action in ("FoamCAD_DrawingBaseView", "FoamCAD_DrawingDetail",
                                                        "FoamCAD_DrawingDimension") else [])
            L.keys_case(live, lane, label, action, keys, select=select)

        # ---- BUG-2791: Detail centre picked on the base view, the circle shown, placed by a click on the sheet
        live.select(view)
        live.open_tool("FoamCAD_DrawingDetail")
        time.sleep(0.6)
        undo0, mark = live.undo(), RECORDER.mark()
        target = (VIEW_AT[0] - 20.0, VIEW_AT[1] + 0.0)  # the hole centre: model (30, 20), the box centre (50, 20)
        clicked, _out = s.click(*target)
        time.sleep(0.8)
        vals = s.values()
        at = [float(vals.get(k, [0])[0] if isinstance(vals.get(k), list) else vals.get(k, 0) or 0)
              for k in ("at_x", "at_y", "at_z")]
        want = (50.0 + (clicked[0] - VIEW_AT[0]), 20.0 + (clicked[1] - VIEW_AT[1]), 15.0)
        lane.check(all(abs(a - w) < 0.5 for a, w in zip(at, want)) and live.undo() == undo0,
                   "BUG-2791: a click on the base view sets the detail centre to that model point; nothing commits",
                   {"at": at, "want": want, "undo": [undo0, live.undo()]})
        circle_items = on_gui(lambda: [(round(i.sceneBoundingRect().center().x(), 1),
                                        round(i.sceneBoundingRect().center().y(), 1),
                                        round(i.sceneBoundingRect().width(), 1))
                                       for i in getattr(getattr(_dock(), "_foamcad_marks", None), "visible_items",
                                                        lambda: [])()])
        radius = 10.0
        lane.check(any(abs(c[0] - clicked[0] * 10) < 10 and abs(c[1] + clicked[1] * 10) < 10
                       and abs(c[2] - 2 * radius * 10) < 15 for c in circle_items),
                   "BUG-2791: the detail circle is drawn on the sheet around the picked centre", circle_items)
        placed, _out = s.click(330.0, 80.0)
        s.settle(lambda: len(s.objects("TechDraw::DrawViewDetail")) == 1, 15)
        details = s.objects("TechDraw::DrawViewDetail")
        sent = [c["params"] for c in RECORDER.commits(mark) if c["command_id"] == "DRAWING.VIEW.DETAIL"]
        xy = s.prop(details[0], "X", "Y") if details else None
        lane.check(len(details) == 1 and live.undo() - undo0 == 1 and xy is not None
                   and abs(xy[0] - placed[0]) < 1.0 and abs(xy[1] - placed[1]) < 1.0,
                   "BUG-2791: a click on empty sheet places the detail there and commits one undo step",
                   {"details": details, "xy": xy, "click": placed, "undo": [undo0, live.undo()], "sent": sent})
        live.esc_to_idle()

        # ---- BUG-2791 D9 cells on the new x/y fields: typed + Enter commits there; Esc closes in one press
        live.select(view)
        live.open_tool("FoamCAD_DrawingDetail")
        time.sleep(0.6)
        undo0, mark = live.undo(), RECORDER.mark()
        live.set_field("x", "60", then="Tab")
        live.set_field("y", "240", then=None)
        live.keys("Return", wait_ms=1500)
        s.settle(lambda: len(s.objects("TechDraw::DrawViewDetail")) == 2, 15)
        sent = [c["params"] for c in RECORDER.commits(mark) if c["command_id"] == "DRAWING.VIEW.DETAIL"]
        lane.check(live.undo() - undo0 == 1 and sent and "x" in sent[-1] and "y" in sent[-1],
                   "D9: typed X / Y and Enter commit the detail there (one undo step)",
                   {"undo": [undo0, live.undo()], "sent": sent})
        live.esc_to_idle()
        live.select(view)
        live.open_tool("FoamCAD_DrawingDetail")
        time.sleep(0.6)
        undo0 = live.undo()
        live.set_field("x", "75", then=None)
        live.keys("Escape", wait_ms=600)
        tool = live.active()
        lane.check(not tool.get("options_tool") and live.undo() == undo0,
                   "D9: Esc closes the Detail panel in one press with no undo step", tool)
        live.esc_to_idle()

        # ---- BUG-2792: Callout x/y; a click on the sheet places the callout label there and commits
        if circle:
            live.select(view + "." + circle)
            live.open_tool("FoamCAD_DrawingCallout")
            time.sleep(0.6)
            lane.check(live.has_key("x") and live.has_key("y"), "BUG-2792: the Callout panel has X / Y fields",
                       sorted(live.field_keys()))
            undo0, mark = live.undo(), RECORDER.mark()
            # BUG-4420: on empty paper. (80, 240) lies on the D9 detail (centre (60, 240), 40 mm radius on the
            # sheet); since tools open at their defaults (PLAN-027 B, no recalled Centre) that detail shows the
            # part's corner at the model origin, and the click landed on its y = 0 edge: a pick, rightly no place.
            placed, _out = s.click(140.0, 250.0)
            s.settle(lambda: any(c["command_id"] == "DRAWING.DIMENSION.CALLOUT" for c in RECORDER.commits(mark))
                     and live.undo() != undo0, 15)
            sent = [c["params"] for c in RECORDER.commits(mark) if c["command_id"] == "DRAWING.DIMENSION.CALLOUT"]

            def near(p, key, want):
                v = p.get(key)
                v = v[0] if isinstance(v, (list, tuple)) else v
                return v is not None and abs(float(v) - want) < 1.0
            lane.check(bool(sent) and near(sent[-1], "x", placed[0]) and near(sent[-1], "y", placed[1])
                       and live.undo() - undo0 == 1,
                       "BUG-2792: a click on the sheet places the callout there (one undo step)",
                       {"sent": sent, "click": placed, "undo": [undo0, live.undo()],
                        "status": (live.panel().get("status") or "")[:200], "values": s.values(), "state": s.state()})
            live.esc_to_idle()
        else:
            lane.check(False, "fixture: the base view draws the hole circle")

        # ---- BUG-2793: Section cutting line picked on the base view
        live.select(view)
        live.open_tool("FoamCAD_DrawingSection")
        time.sleep(0.6)
        kind = None
        for _attempt in range(3):  # a combo pop-up that did not open in time is opened again
            name, f = live.scroll_to("kind")
            if f is not None:
                live.ptr(action="click", widget=name, point=live.inside(f, live.geometry(name).get("width") or 270),
                         wait_ms=500)
                live.ptr(action="click", item="offset", wait_ms=500)
                time.sleep(0.3)
            kind = (live.field("kind") or {}).get("value")
            if kind == "offset":
                break
        lane.note("section kind now %r" % kind)
        undo0, mark = live.undo(), RECORDER.mark()
        line = [(VIEW_AT[0] - 55.0, VIEW_AT[1] + 0.0), (VIEW_AT[0] + 0.0, VIEW_AT[1] + 0.0),
                (VIEW_AT[0] + 0.0, VIEW_AT[1] + 10.0), (VIEW_AT[0] + 55.0, VIEW_AT[1] + 10.0)]
        got_points = []
        for x, y in line[1:3]:  # inside the view: (200,150) and (200,160)
            got_points.append(s.click(x, y)[0])
            time.sleep(0.5)
        pts = str((live.field("points") or {}).get("value") or "")
        parts = [p.strip() for p in pts.replace(";", ",").split(",") if p.strip()]
        want = ["%g:%g" % (50.0 + gx - VIEW_AT[0], 20.0 + gy - VIEW_AT[1]) for gx, gy in got_points]

        def matches(part, w):
            try:
                a = [float(n) for n in part.split(":")]
                b = [float(n) for n in w.split(":")]
                return len(a) == 3 and abs(a[0] - b[0]) < 0.5 and abs(a[1] - b[1]) < 0.5
            except ValueError:
                return False
        lane.check(len(parts) == 2 and all(matches(p, w) for p, w in zip(parts, want)) and live.undo() == undo0,
                   "BUG-2793: clicks on the base view add cutting-line points (model x:y:z); nothing commits",
                   {"points": pts, "want": want, "undo": [undo0, live.undo()]})
        marks = on_gui(lambda: len(getattr(getattr(_dock(), "_foamcad_marks", None), "visible_items",
                                           lambda: [])()))
        lane.check(marks >= 1, "BUG-2793: the cutting line is drawn on the sheet", marks)
        live.commit("Done")
        s.settle(lambda: any(c["command_id"] == "DRAWING.VIEW.SECTION" for c in RECORDER.commits(mark)), 15)
        sent = [c["params"] for c in RECORDER.commits(mark) if c["command_id"] == "DRAWING.VIEW.SECTION"]
        lane.check(bool(sent) and len(sent[-1].get("points") or []) == 2 and sent[-1].get("kind") == "offset",
                   "BUG-2793: Enter sends the picked cutting line (kind offset, 2 points)",
                   {"sent": sent, "undo": [undo0, live.undo()], "status": (live.panel().get("status") or "")[:200],
                    "state": s.state()})
        live.esc_to_idle()

        # ---- BUG-2799: the Base View ghost follows the pointer moved over the sheet
        live.select(solid)
        live.open_tool("FoamCAD_DrawingBaseView")
        time.sleep(0.8)
        near, _pt = s.px(64.0, 54.0)
        at, sheet_pt = s.px(60.0, 50.0)
        live.ptr(action="move", widget=PAGE, point=near, wait_ms=200)  # a pointer moves over the sheet
        live.ptr(action="move", widget=PAGE, point=at, wait_ms=400)
        cursor = on_gui(lambda: getattr(getattr(_dock(), "_foamcad_ghost", None), "cursor", "no ghost"))
        rects = on_gui(lambda: [(i.sceneBoundingRect().center().x(), i.sceneBoundingRect().center().y())
                                for _v, i in getattr(getattr(_dock(), "_foamcad_ghost", None), "items", [])
                                if i.isVisible()])
        lane.check(bool(rects) and abs(rects[0][0] - sheet_pt[0] * 10) < 10 and abs(rects[0][1] + sheet_pt[1] * 10) < 10,
                   "BUG-2799: the base view ghost is centred under the pointer",
                   {"ghost": rects, "pointer": sheet_pt, "ghost_cursor": cursor})

        # ---- BUG-3151: two sheet clicks in quick succession with Keep tool open place two views
        # OD-1 (owner, 2026-12-21): a tool started by one click works once, so the box is ticked by hand
        live.ptr(action="click", widget="FoamCADOptions", item="Keep tool open", wait_ms=500)
        lane.check(live.keep_open() is True, "BUG-3151: Keep tool open is ticked", live.keep_open())
        count = len(s.objects("TechDraw::DrawViewPart"))
        undo0, mark = live.undo(), RECORDER.mark()
        # each click is delivered whole (press and release); the second lands while the first view's hidden-line
        # commit still runs in the background
        first, _o1 = s.click(60.0, 50.0, wait_ms=250)

        def picked():
            import FoamGui
            return [(r.ObjectName, r.Object.TypeId, list(r.SubElementNames))
                    for r in FoamGui.Selection.getSelectionEx("", 0)]
        lane.note("BUG-3151: selection after the first sheet click: %s" % on_gui(picked))
        second, _o2 = s.click(340.0, 250.0, wait_ms=250)
        s.settle(lambda: len(s.objects("TechDraw::DrawViewPart")) >= count + 2, 20)
        sent = [c["params"] for c in RECORDER.commits(mark) if c["command_id"] == "DRAWING.VIEW.BASE"]
        lane.check(len(s.objects("TechDraw::DrawViewPart")) == count + 2 and live.undo() - undo0 == 2,
                   "BUG-3151: a second sheet click right after a keep-open commit places a second view",
                   {"views": [count, len(s.objects("TechDraw::DrawViewPart"))], "undo": [undo0, live.undo()],
                    "sent": [(p.get("x"), p.get("y")) for p in sent], "clicks": [first, second]})
        live.esc_to_idle()

        # ---- BUG-2871: Crop opens on the view selected on the sheet
        live.esc_to_idle()
        live.select(view)
        live.open_tool("FoamCAD_DrawingCrop")
        time.sleep(0.6)
        f = live.field("views")
        lane.check(f is not None and view in str(f.get("value")), "BUG-2871: Crop opens with the selected view",
                   f and f.get("value"))
        undo0, mark = live.undo(), RECORDER.mark()
        live.commit("Done")
        s.settle(lambda: len(RECORDER.commits(mark)) >= 1 and live.undo() != undo0, 10)
        lane.check(live.undo() - undo0 == 1, "BUG-2871: Done crops the selected view (one undo step)",
                   {"undo": [undo0, live.undo()], "status": (live.panel().get("status") or "")[:200],
                    "sent": [c["params"] for c in RECORDER.commits(mark)]})
        live.esc_to_idle()

        # ---- BUG-2791 on a cropped view: the view is drawn at the crop window's centre plus its own X / Y
        live.select(view)
        live.open_tool("FoamCAD_DrawingDetail")
        time.sleep(0.6)
        undo0 = live.undo()
        clicked, _out = s.click(VIEW_AT[0] + 10.0, VIEW_AT[1] - 5.0)
        time.sleep(0.8)
        vals = s.values()
        at = [float(vals.get(k, [0])[0] if isinstance(vals.get(k), list) else vals.get(k, 0) or 0)
              for k in ("at_x", "at_y", "at_z")]
        want = (50.0 + (clicked[0] - VIEW_AT[0]), 20.0 + (clicked[1] - VIEW_AT[1]), 15.0)
        lane.check(all(abs(a - w) < 0.5 for a, w in zip(at, want)) and live.undo() == undo0,
                   "BUG-2791: on a cropped view a click sets the detail centre to the model point drawn there",
                   {"at": at, "want": want, "undo": [undo0, live.undo()]})
        live.esc_to_idle()
        live.shot("w3f-end")
    finally:
        RECORDER.uninstall()
        try:
            live.esc_to_idle()
        except Exception:  # noqa: BLE001
            pass


L.run(scenario, "w3f_drawing", timeout=850)
