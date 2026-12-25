# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 2 lane 2-A round 3: the framework (D9) rows the contract sweep does not reach, live.

(surface) BUG-3028 / 3029 / 3099: the D9 table on the surface and repair panels. Fill and Fix Inexact Edges take
          their pick from a Structure row and Return then commits one undo step (the tree has the keyboard,
          BUG-3028); a click on empty canvas commits one undo step (BUG-3029, also Boundary and Offset Curve) and
          the tool, started by one click, ends after that one use (OD-1, BUG-4738; the double click's side is
          click_use_gui_check); Esc closes in one press; Offset Curve refuses "abc" beside its field and an Enter on
          it commits nothing (BUG-3099).
(enter)   BUG-3031: Return in the 3D view after four Boundary edge clicks commits one undo step, three times over.
(fillet)  BUG-3089: the Draft Fillet card commits at the typed radius on a click on empty canvas (one undo step, the
          tool ends, OD-1) and refuses "abc" (and 0) on Done with a reason, committing nothing.
(undo)    BUG-3092: the ribbon Undo and Redo buttons are reachable by name in the 3D view and undo/redo one step.
(tiles)   BUG-3077 / 3082: a click at the centre of a large ribbon menu tile (Isolate) runs its primary command and
          opens no menu; the 3-Point Rectangle entry of the Create Rectangle drop-down is reached every time.
(views)   BUG-3078: Save View is one undo step; Ctrl+Z takes the saved view away again.
(defeat)  BUG-3154: the Defeature Rule dock is readable by the shared field readers (ui_state lists its fields) and
          one Esc closes it (the ribbon keeps the focus after its tile opened the dock).
(dim)     BUG-3106: the Edit Dimension arrow drags the value in sketch edit (no commit until a click, Enter or Done).

All input is ``input_keys`` / ``input_pointer`` (p24_live); the GUI thread is only read, and builds fixtures.
``P24_W2A3_ROWS`` picks cases (comma list).
Run: python <gui_slot.py> p24-w2-a3 --runtime c --script Test/p24_w2a3_rows_p24_gui_check.py --json ...
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["P24_W1C_IMPORT_ONLY"] = "1"  # test-hygiene-ok: only selects the W1-C module's import-only mode
import p24_live as L  # noqa: E402
from p24_live import on_gui  # noqa: E402
import p24_w1c_surface_gui_check as w1c  # noqa: E402
from p24_w1c_surface_gui_check import Run  # noqa: E402
import FoamApp as App  # noqa: E402

CASES = ("surface", "enter", "fillet", "undo", "tiles", "views", "defeat", "dim")


# ------------------------------------------------------------------------------------------------- fixtures

def fx_plane(doc):
    import Part
    doc.addObject("Part::Feature", "Pq").Shape = Part.makePlane(24, 8)


def fx_rect(doc):
    import Part
    V = App.Vector
    doc.addObject("Part::Feature", "Rect2").Shape = Part.makePolygon(
        [V(0, 0, 0), V(30, 0, 0), V(30, 12, 0), V(0, 12, 0), V(0, 0, 0)])


def fx_boxes(doc):
    import Part
    for name, at in (("BoxP", (60, 30, 0)), ("BoxQ", (-40, 25, 0))):
        doc.addObject("Part::Feature", name).Shape = Part.makeBox(9, 7, 5, App.Vector(*at))


def fx_inflated(doc):
    import Part
    box = Part.makeBox(100, 60, 40)
    limits = Part.ShapeFix.ShapeTolerance()
    for e in box.Edges:
        limits.setTolerance(e, 5.0)
    for v in box.Vertexes:
        limits.setTolerance(v, 5.0)
    doc.addObject("Part::Feature", "Inflated").Shape = box


BOUNDARY4 = (((12, 0, 0), (0, -1, 0)), ((24, 4, 0), (1, 0, 0)), ((12, 8, 0), (0, 1, 0)), ((0, 4, 0), (-1, 0, 0)))


def empty_point(run):
    view = run.c.tool("ui_state")[0].get("view") or {}
    w, h = view.get("width", 800), view.get("height", 600)
    for p in ([20, 20], [w - 30, 30], [30, h - 30], [w - 30, h - 30], [w // 2, 20]):
        hit = (run.c.tool("input_probe", point=p)[0].get("view") or {}).get("hit")
        if not hit:
            return p
    return None


def field_note(field):
    """The reason beside *field* in the options dock (the host's FoamCADFieldError_<field> line), or None."""
    def read():
        from PySide6 import QtWidgets
        from Gui.options_host import _find
        dock = _find()
        if dock is None:
            return None
        label = dock.findChild(QtWidgets.QLabel, "FoamCADFieldError_" + field)
        return label.text() if label is not None and label.isVisible() and label.text() else None
    return on_gui(read)


def _panel_words():
    """Every text the options dock shows in a label."""
    import FoamGui
    from PySide6 import QtWidgets
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    return " | ".join(lab.text() for lab in dock.findChildren(QtWidgets.QLabel) if lab.isVisible()) if dock else ""


def wait_ready(run, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end and run.state()["can_commit"] is False:
        time.sleep(0.5)


# ------------------------------------------------------------------------------------------------- setups

def setup_fill(run):
    run.fresh("F", [fx_plane, fx_boxes])
    run.open_tool("FoamCAD_SurfaceFill")
    run.tree_pick("Pq")
    time.sleep(1.2)


def setup_boundary(run):
    run.fresh("B", [fx_plane, fx_boxes])
    run.open_tool("FoamCAD_SurfaceBoundary")
    for pt, out in BOUNDARY4:
        run.click_edge("Pq", pt, out)
    time.sleep(1.2)


def setup_offset(run):
    run.fresh("O", [fx_rect, fx_boxes])
    run.tree_pick("Rect2")
    run.live.open_tool("FoamCAD_CurveOffset")
    time.sleep(1.0)
    run.live.set_field("distance", "-2", then="Tab")
    time.sleep(1.0)


def setup_inexact(run):
    run.fresh("I", [fx_inflated, fx_boxes])
    run.esc_presses()
    run.tree_pick("Inflated")
    run.open_tool_keep("FoamCAD_PrepFixInexactEdges")
    time.sleep(1.5)


class Run3(Run):
    def open_tool_keep(self, action):
        """Open *action* from the ribbon without Esc first (Esc in the view would clear the tree pick)."""
        out = self.live.open_tool(action)
        time.sleep(0.8)
        return out


# ------------------------------------------------------------------------------------------------- cases

def surface_contract(run, lane, label, setup, *, tree=False, value=False, typed=None, route=None):
    """One panel through the D9 items: Esc, empty canvas click, Return, (value) Tab, abc+Tab, abc+Enter.

    ``typed`` (field, text): typed before the canvas click. A tool whose target came with it (Fix Inexact Edges)
    has no pending value until one is typed; then the click commits it, as in Pull. ``route`` (fixtures): the
    canvas commit is compared with the same facade call over MCP on a fresh document (route_diff)."""
    rows = {"panel": label}
    # Esc: one press, no undo step
    setup(run)
    st = run.state()
    lane.check(st["open"], "%s: the panel opens with its pick" % label, st["status"])
    u0 = st["undo"]
    presses = run.esc_presses()
    rows["esc"] = [presses, run.state()["undo"] - u0]
    lane.check(presses == 1 and run.state()["undo"] == u0, "%s: Esc closes in one press, 0 undo steps (D9)" % label,
               rows["esc"])
    # empty canvas click: one undo step (BUG-3029), then the tool ends: it was started by one click (OD-1)
    setup(run)
    if typed:
        run.live.set_field(typed[0], typed[1], then="Tab")
        time.sleep(1.0)  # the preview of the typed value starts after the edit
    wait_ready(run)
    rows["before_click"] = {k: run.state().get(k) for k in ("can_commit", "preview", "status")}
    u0 = run.state()["undo"]
    pt = empty_point(run)
    if pt:
        time.sleep(1.0)
        mark = w1c.RECORDER.mark()
        out = run.c.tool("input_pointer", action="click", point=pt, wait_ms=1500)[0] or {}
        st2 = run.wait_undo(u0, 10.0)
        tool = (run.c.tool("ui_state")[0].get("active_tool") or {})
        rows["canvas"] = {"undo": st2["undo"] - u0, "open": st2["open"], "tool": tool.get("options_tool"),
                          "trace": on_gui(_canvas_trace), "activated": out.get("activated_window")}
        lane.check(st2["undo"] - u0 == 1 and not st2["open"] and not tool.get("options_tool"),
                   "BUG-3029 %s: a click on empty canvas commits one undo step and the tool ends (OD-1)" % label,
                   rows["canvas"])
        if route and st2["undo"] - u0 == 1:  # the canvas commit makes what the same facade call over MCP makes
            commits = w1c.RECORDER.commits(mark)
            run.esc_presses()
            run.route("BUG-3029 %s canvas commit" % label, commits, route)
    else:
        lane.check(False, "%s: an empty canvas point to click" % label)
    run.esc_presses()
    # Return: one undo step (with a tree pick the tree has the keyboard: BUG-3028)
    setup(run)
    wait_ready(run)
    u0 = run.state()["undo"]
    if typed:  # it opens with its target and nothing typed: the first Return only asks for a value (D5, BUG-4221)
        for _ in range(2):  # a second press only when the first one went into activating the window
            sent = run.c.tool("input_keys", keys=["Return"], wait_ms=1500)[0] or {}
            asked = on_gui(_panel_words)
            if "press Enter again" in asked or not sent.get("activated_window"):
                break
        lane.check("press Enter again" in asked and run.state()["undo"] == u0,
                   "%s: the first Return with nothing typed asks once, 0 undo steps (D5)" % label, asked[-300:])
    sent = run.c.tool("input_keys", keys=["Return"], wait_ms=1500)[0] or {}
    st2 = run.wait_undo(u0, 10.0)
    receiver = (sent.get("receiver") or {}).get("class")
    if st2["undo"] == u0 and sent.get("activated_window"):  # the press only activated the window: not the product's
        lane.note("%s: Return activated the window first (%s); pressed again" % (label, receiver))
        sent = run.c.tool("input_keys", keys=["Return"], wait_ms=1500)[0] or {}
        st2 = run.wait_undo(u0, 10.0)
        receiver = (sent.get("receiver") or {}).get("class")
    rows["enter"] = {"undo": st2["undo"] - u0, "receiver": receiver}
    lane.check(st2["undo"] - u0 == 1, "%s%s: Return commits one undo step (receiver %s)" % (
        "BUG-3028 " if tree else "", label, receiver), rows["enter"])
    run.esc_presses()
    if value:
        setup(run)
        u0 = run.state()["undo"]
        run.live.set_field("distance", "-3", then="Tab")
        time.sleep(1.0)
        rows["tab"] = run.state()["undo"] - u0
        lane.check(rows["tab"] == 0, "%s: typing and Tab only accept (no commit)" % label, rows["tab"])
        run.live.set_field("distance", "abc", then="Tab")  # BUG-3227: read back before Tab, as for Return below
        time.sleep(1.0)
        st3 = run.state()
        rows["abc_tab"] = {"note": field_note("distance"), "status": st3["status"], "undo": st3["undo"] - u0,
                           "value": st3["values"].get("distance")}
        lane.check(bool(rows["abc_tab"]["note"]) and st3["undo"] == u0,
                   "BUG-3099 %s: 'abc' is refused with a reason beside the field, no commit" % label, rows["abc_tab"])
        run.live.set_field("distance", "abc", then="Return")  # verified: the field shows "abc" before Return
        st4 = run.wait_undo(u0, 4.0)
        time.sleep(1.0)  # the reason line is laid out after the refusal
        rows["abc_enter"] = {"note": field_note("distance"), "status": st4["status"], "undo": st4["undo"] - u0}
        lane.check(st4["undo"] == u0 and bool(rows["abc_enter"]["note"]),
                   "BUG-3099 %s: Enter on 'abc' commits nothing and the reason stays" % label, rows["abc_enter"])
        run.esc_presses()
    run.rows.append(rows)
    lane.note("%s: %s" % (label, json.dumps(rows, default=str)[:700]))


def _canvas_trace():
    try:
        from Gui import options_host
        return list(getattr(options_host, "CANVAS_TRACE", []))[-3:]
    except Exception:  # noqa: BLE001
        return None


def surface(live, lane):
    run = Run3(live, lane)
    try:
        surface_contract(run, lane, "Fill", setup_fill, tree=True, route=[fx_plane, fx_boxes])
        surface_contract(run, lane, "Fix Inexact Edges", setup_inexact, tree=True, typed=("tolerance", "0.005"))
        surface_contract(run, lane, "Boundary", setup_boundary)
        surface_contract(run, lane, "Offset Curve", setup_offset, value=True)
    finally:
        run.esc_presses()
        run.close_doc()
        (Path(live.folder) / "surface_rows.json").write_text(json.dumps(run.rows, indent=1, default=str),
                                                              encoding="utf-8")


def enter(live, lane):
    """BUG-3031: Return in the view commits Boundary (4 edge clicks) every time."""
    run = Run3(live, lane)
    try:
        for i in range(3):
            setup_boundary(run)
            st = run.state()
            listed = (st["rows"] or {}).get("edges") or []
            if not lane.check(len(listed) == 4, "BUG-3031 try %d: four edges listed" % (i + 1), listed):
                run.esc_presses()
                continue
            wait_ready(run)
            ready = run.state()
            u0 = ready["undo"]
            sent = run.c.tool("input_keys", keys=["Return"], wait_ms=1500)[0] or {}
            st2 = run.wait_undo(u0, 10.0)
            info = {"undo": st2["undo"] - u0, "can_commit": ready["can_commit"], "preview": ready["preview"],
                    "receiver": (sent.get("receiver") or {}).get("class"), "activated": sent.get("activated_window"),
                    "focus_before": sent.get("focus"), "open_after": st2["open"]}
            if st2["undo"] == u0 and sent.get("activated_window"):
                lane.note("BUG-3031 try %d: the press activated the window first; pressed again" % (i + 1))
                run.c.tool("input_keys", keys=["Return"], wait_ms=1500)
                st2 = run.wait_undo(u0, 10.0)
                info["undo"] = st2["undo"] - u0
            lane.check(info["undo"] == 1, "BUG-3031 try %d: Return in the view commits Boundary, one undo step"
                       % (i + 1), info)
            run.esc_presses()
    finally:
        run.esc_presses()
        run.close_doc()


# ---- Draft Fillet card (BUG-3089)

def _lines(live, i):
    def build(doc):
        import Draft
        import FoamGui
        V = App.Vector
        x = 200.0 * i
        a = Draft.make_line(V(x, 0, 0), V(x + 60, 0, 0))
        b = Draft.make_line(V(x + 60, 0, 0), V(x + 60, 60, 0))
        doc.recompute()
        FoamGui.SendMsgToActiveView("ViewFit")
        return a.Name, b.Name
    return live.gui(build)


def _count(live):
    return live.gui(lambda d: (d.UndoCount, len(d.Objects)))


_KEYLOG = []


def _key_log_install():
    """Diagnosis only (P24_W2A3_DIAG): every letter key press and who saw it, in order."""
    from PySide6 import QtCore, QtWidgets

    class Log(QtCore.QObject):
        def eventFilter(self, obj, ev):  # noqa: N802 - Qt API
            if ev.type() in (QtCore.QEvent.KeyPress, QtCore.QEvent.ShortcutOverride) and ev.text().isalpha():
                le = QtWidgets.QApplication.focusWidget()
                _KEYLOG.append((int(ev.type()), ev.text(), type(obj).__name__, obj.objectName(),
                                le.text() if hasattr(le, "text") else None))
            return False
    _KEYLOG.clear()
    _KEYLOG.append(Log(QtWidgets.QApplication.instance()))
    QtWidgets.QApplication.instance().installEventFilter(_KEYLOG[0])


def _key_log_take():
    from PySide6 import QtWidgets
    QtWidgets.QApplication.instance().removeEventFilter(_KEYLOG[0])
    return [str(x) for x in _KEYLOG[1:]]


def _fillet_card(live, i):
    live.esc_to_idle()
    a, b = _lines(live, i)
    live.select(a + ".Edge1", b + ".Edge1")
    live.open_tool("Draft_Fillet")
    time.sleep(0.8)
    return a, b


def fillet(live, lane):
    _fillet_card(live, 1)
    u0 = _count(live)
    live.set_field("radius", "9", then="Tab")
    view = live.ui().get("view") or {}
    h = view.get("height", 600)
    out = live.ptr(action="click", point=[40, h - 40], wait_ms=1200)
    time.sleep(1.0)
    u1 = _count(live)
    t = live.active()
    lane.check(u1[0] - u0[0] == 1, "BUG-3089: a click on empty canvas commits the Fillet at the box value, one undo "
               "step", "before=%s after=%s active=%s press=%s" % (u0, u1, t, str(out)[:200]))
    lane.check(not t.get("options_tool"), "BUG-3089: the Fillet tool ends after its one use (OD-1)", t)
    live.esc_to_idle()

    _fillet_card(live, 2)
    u0 = _count(live)
    if os.environ.get("P24_W2A3_DIAG"):
        on_gui(_key_log_install)
    live.set_field("radius", "abc", then="Tab")  # verified: the field shows "abc" before the Tab
    if os.environ.get("P24_W2A3_DIAG"):
        lane.note("key log: %s" % on_gui(_key_log_take))
    time.sleep(0.5)
    reason = field_note("radius")
    live.commit("Done")
    time.sleep(1.0)
    u1 = _count(live)
    lane.check(u1 == u0 and bool(reason or field_note("radius")),
               "BUG-3089: 'abc' then Done commits nothing and a reason is shown beside the radius",
               "before=%s after=%s reason=%r / %r" % (u0, u1, reason, field_note("radius")))
    live.shot("fillet-abc")
    live.set_field("radius", "0", then="Tab")
    live.commit("Done")
    time.sleep(1.0)
    u2 = _count(live)
    lane.check(u2 == u0 and bool(field_note("radius")), "BUG-3089: radius 0 then Done commits nothing, with a reason",
               "before=%s after=%s reason=%r" % (u0, u2, field_note("radius")))
    live.esc_to_idle()


# ---- ribbon Undo / Redo by name (BUG-3092)

def undo(live, lane):
    live.esc_to_idle()
    ok, _v = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="UBox", length=live.mm(5), width=live.mm(5),
                     height=live.mm(5))
    lane.check(ok, "fixture: a box over MCP")
    live.c.tool("view_set", camera="iso", fit="all")
    counts = lambda: live.gui(lambda d: (d.UndoCount, d.RedoCount, d.getObject("UBox") is not None))  # noqa: E731
    c0 = counts()
    for name, want in (("FoamCADRibbon_Std_Undo", (c0[0] - 1, c0[1] + 1, False)),
                       ("FoamCADRibbon_Std_Redo", (c0[0], c0[1], True))):
        live.tab("Design")
        probe = live.c.tool("input_probe", widget=name)[0] or {}
        widget = probe.get("widget") or {}
        out, err = live.ptr(action="click", widget=name, point=[12, 12], wait_ms=1500)
        time.sleep(0.8)
        now = counts()
        lane.check(not err and widget.get("visible") is not False and now == want,
                   "BUG-3092: the ribbon %s button is reachable by name in the 3D view and does one step"
                   % name.rsplit("_", 1)[-1],
                   {"counts": [c0, now], "want": want, "widget": {k: widget.get(k) for k in ("visible", "enabled",
                                                                                            "geometry")},
                    "reply": str(out)[:300]})
    for chord, want in (("Ctrl+Z", (c0[0] - 1, c0[1] + 1, False)), ("Ctrl+Shift+Z", (c0[0], c0[1], True))):
        live.c.tool("view_set", camera="iso")
        live.keys(chord, wait_ms=1500)
        time.sleep(0.6)
        lane.check(counts() == want, "BUG-3092: %s does one step" % chord, {"counts": counts(), "want": want})


# ---- ribbon tiles (BUG-3077 / 3082)

def _menus_open(live):
    return bool(live.c.tool("ui_state", panel="FoamCADRibbonTabs")[0].get("menus"))


def tiles(live, lane):
    live.esc_to_idle()
    for name in ("TA", "TB"):
        live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=live.mm(5), width=live.mm(5),
                height=live.mm(5), position=[live.mm(0 if name == "TA" else 20), live.mm(0), live.mm(0)])
    live.c.tool("view_set", camera="iso", fit="all")
    action = "FoamCAD_IsolateSelection"
    for attempt in range(3):
        live.select("TA")
        tab, _parent, _label = live.ribbon[action]
        live.tab(tab)
        widget = live.geometry("FoamCADRibbon_" + action)
        w, h = widget.get("width", 60), widget.get("height", 60)
        menu_rect = on_gui(lambda: _menu_rect("FoamCADRibbon_" + action))
        out, err = live.ptr(action="click", widget="FoamCADRibbon_" + action, point=[w // 2, h // 2], wait_ms=1500)
        time.sleep(0.8)
        opened = _menus_open(live)
        hidden = live.gui(lambda d: not d.getObject("TB").Visibility if d.getObject("TB") else None)
        lane.check(not opened and hidden, "BUG-3077 try %d: a click at the centre of the Isolate tile runs Isolate "
                   "(the other box hidden), no menu opens" % (attempt + 1),
                   {"size": [w, h], "menu_rect": menu_rect, "menu_open": opened, "other_hidden": hidden,
                    "reply": str(out)[:200]})
        if opened:
            live.keys("Escape", wait_ms=300)
        live.gui(lambda d: [setattr(o, "Visibility", True) for o in d.Objects if hasattr(o, "Visibility")])
    live.esc_to_idle()
    live.ex("CAD.SKETCH.CREATE", name="RS", plane="XY")

    def edit(doc):
        import FoamGui
        gdoc = FoamGui.getDocument(doc.Name)
        if gdoc.getInEdit() is None:
            gdoc.setEdit("RS")
        gdoc.ActiveView.viewTop()
    for attempt in range(3):
        live.esc_to_idle()
        live.gui(edit)
        time.sleep(0.5)
        out = live.open_tool("FoamCAD_SketchRectangle3")
        armed = live.active()
        reached = not (isinstance(out, tuple) and out[1] is True and "not reached" in str(out[0]))
        lane.check(reached, "BUG-3082 try %d: the 3-Point Rectangle entry of the drop-down is reached"
                   % (attempt + 1), {"reply": str(out)[:300], "active": armed})
        live.esc_to_idle()
    live.gui(lambda d: __import__("FoamGui").getDocument(d.Name).resetEdit())


def _menu_rect(name):
    """The menu-button sub-control of ribbon button *name* as Qt's style draws it (x, y, w, h)."""
    import FoamGui
    from PySide6 import QtWidgets
    button = FoamGui.getMainWindow().findChild(QtWidgets.QToolButton, name)
    if button is None:
        return None
    option = QtWidgets.QStyleOptionToolButton()
    button.initStyleOption(option)
    r = button.style().subControlRect(QtWidgets.QStyle.CC_ToolButton, option, QtWidgets.QStyle.SC_ToolButtonMenu,
                                      button)
    return [r.x(), r.y(), r.width(), r.height(), button.width(), button.height()]


# ---- named views (BUG-3078)

def views(live, lane):
    live.esc_to_idle()
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="VBox", length=live.mm(5), width=live.mm(5), height=live.mm(5))
    live.c.tool("view_set", camera="iso", fit="all")

    def saved(doc):
        from Gui import commands_views  # 4-FQ: the views live in the camera store (BUG-2855/3070), not in Meta
        return commands_views.view_names(doc)
    u0 = live.undo()
    before = live.gui(saved)
    out = live.open_tool("FoamCAD_SaveNamedView", wait_ms=800)
    time.sleep(0.8)
    # the stock name dialog: type a name, OK with Return
    live.keys("Ctrl+A", wait_ms=100)
    live.typ("ViewA", wait_ms=200)
    live.keys("Return", wait_ms=1200)
    time.sleep(0.8)
    after = live.gui(saved)
    u1 = live.undo()
    lane.check("ViewA" in after and u1 == (u0 or 0) + 1, "BUG-3078: Save View stores ViewA as one undo step",
               {"views": [before, after], "undo": [u0, u1], "open": str(out)[:200]})
    live.c.tool("view_set", camera="iso")
    live.keys("Ctrl+Z", wait_ms=1500)
    time.sleep(0.6)
    lane.check("ViewA" not in live.gui(saved), "BUG-3078: Ctrl+Z takes the saved view away",
               {"views": live.gui(saved), "undo": live.undo()})


# ---- Edit Dimension drag (BUG-3106)

def _dim_handle():
    from Gui.options_host import _find
    dock = _find()
    h = getattr(dock, "_foamcad_handle", None) if dock is not None else None
    if h is None or getattr(h, "direction", None) is None:
        return None
    d = h.direction
    p = h.arrow_points()[0] if hasattr(h, "arrow_points") else h.handle_point()
    widget = dock._foamcad_fields[h.name][0]
    return {"point": [p.x, p.y, p.z], "direction": [d.x, d.y, d.z], "scale": float(getattr(h, "scale", 5.0)),
            "name": h.name, "value": float(widget.value()), "moving": bool(getattr(h, "moving", False))}


def dim(live, lane):
    """BUG-3106: the Edit Dimension arrow drags the value (signed DistanceX -35 of a line, in sketch edit)."""
    live.esc_to_idle()
    mm = live.mm
    live.ex("CAD.SKETCH.CREATE", name="SN", plane="XY")
    live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch="SN", geometry="line", start=[mm(0), mm(0)], end=[mm(-35), mm(0)])
    live.ex("CAD.SKETCH.CONSTRAINT.ADD", sketch="SN", constraint="distance_x", geometry=0, point=1,
            other_geometry=0, other_point=2, value=mm(-35), name="DX")
    doc = live.made["document"]

    def arm():
        import FoamGui
        sk = App.getDocument(doc).getObject("SN")
        j = next(i for i, c in enumerate(sk.Constraints) if c.Name == "DX")
        FoamGui.Selection.clearSelection()
        g = FoamGui.getDocument(doc)
        if g.getInEdit() is None:
            g.setEdit("SN")
        g.ActiveView.viewTop()
        g.ActiveView.fitAll()
        FoamGui.Selection.addSelection(doc, "SN", "Constraint%d" % (j + 1))
    for attempt in range(3):
        live.esc_to_idle()
        on_gui(arm)
        time.sleep(1.0)
        live.open_tool("FoamCAD_SketchEditDimension")
        time.sleep(1.0)
        info = on_gui(_dim_handle)
        if not info:
            lane.check(False, "BUG-3106 try %d: Edit Dimension shows a drag handle" % (attempt + 1), live.active())
            continue
        p, d, sc = info["point"], info["direction"], info["scale"]
        start = [p[i] + d[i] * sc * 0.75 for i in range(3)]
        path = [start] + [[start[i] + d[i] * sc * k for i in range(3)] for k in (0.25, 0.6, 1.0)]
        u0 = live.undo()
        live.c.tool("input_pointer", action="move", point=start, wait_ms=400)  # hover first, as a hand does
        live.shot("dim-try%d" % (attempt + 1))
        out = live.c.tool("input_pointer", action="drag", path=path, steps=10, wait_ms=1200)[0] or {}
        time.sleep(0.8)
        after = on_gui(_dim_handle) or {}
        moved = abs(after.get("value", info["value"]) - info["value"]) > 1e-6
        lane.check(moved and live.undo() == u0,
                   "BUG-3106 try %d: dragging the Edit Dimension arrow changes the value, no commit" % (attempt + 1),
                   {"before": info, "after": after, "undo": [u0, live.undo()], "trace": _canvas_trace(),
                    "pressed": out.get("pressed"), "receiver": out.get("receiver")})
        time.sleep(1.0)
        settled = on_gui(_dim_handle) or {}
        settled["selection"] = on_gui(lambda: [x.FullName for x in __import__("FoamGui").Selection.getSelectionEx("", 0)])
        settled["trace"] = _canvas_trace()
        lane.check(not settled.get("moving"), "BUG-3106 try %d: the drag ends with the release" % (attempt + 1),
                   settled)
        if moved:  # D9: the drag filled the box; a click on empty canvas commits it (one undo step)
            view = live.ui().get("view") or {}
            spot = [40, (view.get("height") or 600) - 40]
            # 4-FQ BUG-3228: the selection around the click (a box selection here was the Sketcher's rubber band)
            sel = lambda: str(__import__("Gui.options_host", fromlist=["_selection_stamp"])._selection_stamp())
            sel0 = on_gui(sel)
            live.ptr(action="click", point=spot, wait_ms=1500)
            time.sleep(1.5)
            print("diag BUG-3228: selection stamp before the click %s, after %s" % (sel0, on_gui(sel)), flush=True)
            value = on_gui(lambda: App.getDocument(doc).getObject("SN").Constraints[0].Value)
            lane.check(live.undo() == u0 + 1 and abs(value - after["value"]) < 1e-6,
                       "BUG-3106 try %d: a click on empty canvas commits the dragged value, one undo step"
                       % (attempt + 1), {"undo": [u0, live.undo()], "constraint": value, "dragged": after["value"],
                                         "trace": _canvas_trace(), "view": [view.get("width"), view.get("height")],
                                         "selection": on_gui(lambda: [x.FullName for x in __import__(
                                             "FoamGui").Selection.getSelectionEx("", 0)])})
        live.esc_to_idle()
    on_gui(lambda: __import__("FoamGui").getDocument(doc).resetEdit())


# ---- Defeature Rule dock (BUG-3154)

def defeat(live, lane):
    live.esc_to_idle()
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="DBox", length=live.mm(20), width=live.mm(20),
            height=live.mm(20))
    live.select("DBox")
    live.open_tool("FoamCAD_DefeatureRule")
    time.sleep(1.0)
    panel = live.panel()
    keys = sorted(live.field_keys(panel))
    lane.check(panel.get("objectName") in ("FoamCADOptions", "FoamCADDefeatureRule") and any(
        "tolerance" in str(k).lower() for k in keys),
        "BUG-3154: ui_state's default panel is the open Defeature Rule tool, with its fields",
        {"panel": panel.get("objectName"), "title": panel.get("title"), "keys": keys[:40]})
    t0 = live.active()
    lane.check(t0.get("tool_dock") == "FoamCADDefeatureRule", "BUG-3154: ui_state's active tool names the open "
               "Defeature Rule dock", t0)
    sent = live.keys("Escape", wait_ms=800)
    t1 = live.active()
    lane.check(t0.get("tool_dock") and not t1.get("tool_dock"), "BUG-3154: one Esc closes the Defeature Rule tool",
               {"active": t1, "esc": str(sent)[:400]})
    live.esc_to_idle()


def fresh_live(live, tag):
    """A new document of this window, attached (the surface cases close theirs and detach)."""
    made, err = live.c.tool("document_create", name="W2A3%s" % tag, pid=os.getpid())
    if err:
        raise RuntimeError("document_create: %s" % made)
    live.c.tool("session_attach", session_id=made["session_id"])
    live.made = made

    def front():
        import FoamGui
        App.setActiveDocument(made["document"])
        FoamGui.setActiveDocument(made["document"])
    on_gui(front)


def scenario(live, lane):
    on_gui(w1c.RECORDER.install)
    part = [p for p in os.environ.get("P24_W2A3_ROWS", ",".join(CASES)).split(",") if p]
    funcs = {"surface": surface, "enter": enter, "fillet": fillet, "undo": undo, "tiles": tiles, "views": views,
             "defeat": defeat, "dim": dim}
    try:
        for label in CASES:
            if label not in part:
                continue
            try:
                if label not in ("surface", "enter"):
                    fresh_live(live, label)
                funcs[label](live, lane)
            except Exception as exc:  # noqa: BLE001 - one case's crash is its failure, the others still run
                import traceback
                traceback.print_exc()
                lane.check(False, "%s ran to its end" % label, "%s: %s" % (type(exc).__name__, exc))
                live.esc_to_idle()
    finally:
        on_gui(w1c.RECORDER.uninstall)
    if getattr(live, "retries", None):
        lane.note("input retries: %s" % live.retries)


L.run(scenario, "p24_w2a3_rows_p24_gui_check", timeout=880)
