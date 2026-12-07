# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-B: the Draft tool lifecycle over every Drafting tool, driven with the MCP input tools (live).

BUG-2746 (High): every Draft tool is finished whenever its panel is closed, by any route; no error on mouse moves
afterwards. BUG-2938: selecting a Draft object does not start Draft Edit, and a tool started while Edit (or another
Draft tool) runs ends that one and shows its own panel (Hatch, OrthoArray, Add to Layer were refused with "Active task
dialog found" and left a view callback). BUG-2942: Scale with Edit active reports no eventFilter TypeError.
BUG-2940: Scale about a typed base point gives the stock Draft world result. BUG-2774: the Fillet radius default fits
the selection (5 mm on two 20 mm lines).

Sections: (A) every Drafting tool with a panel, opened from the ribbon and closed through the API
(Gui.Control.closeDialog), then mouse moves in the 3D view; (B) the other routes: Edit Sketch prompt, document close,
Draft -> Draft switch, Edit -> Hatch / OrthoArray / Add to Layer, Draft -> FoamCAD tool; (C) the row checks above.
Each tool is opened once (no loops). The harness finishes any leftover tool between cases so one fault does not hide
the next; every leftover is a failed check first.
Run: python <gui_slot.py> <token> --runtime d --script Test/draft_lifecycle_p24_gui_check.py --json ...
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

#: (ribbon action, what to select first) for section A; the draw tools need nothing selected.
API_CASES = [(a, ()) for a in ("Draft_Line", "Draft_Wire", "Draft_Rectangle", "Draft_Circle", "Draft_Arc",
                               "Draft_Arc_3Points", "Draft_Polygon", "Draft_Ellipse", "Draft_BSpline",
                               "Draft_BezCurve", "Draft_Point", "Draft_Dimension", "Draft_Text", "Draft_Label",
                               "Draft_ShapeString", "Draft_SelectPlane")] + \
            [(a, ("W",)) for a in ("Draft_Move", "Draft_Rotate", "Draft_Scale", "Draft_Offset", "Draft_Trimex",
                                   "Draft_Mirror", "Draft_Stretch", "Draft_Split", "Draft_Edit",
                                   "Draft_OrthoArray", "Draft_PolarArray")] + \
            [("Draft_Hatch", ("R",))]


#: Small ribbon split buttons whose menu strip covers the centre (BUG-2931); see Sweep.start.
SPLIT_SMALL = ("Draft_Text", "Draft_OrthoArray")


def fixture(doc):
    import Draft
    import FoamApp
    import FoamGui
    from draftutils import params
    V = FoamApp.Vector
    params.set_param("RelativeMode", False)  # typed points are absolute (A4 Stretch ran with Relative on)
    Draft.make_wire([V(0, 0, 0), V(30, 0, 0), V(30, 20, 0)], closed=False).Label = "W"
    Draft.make_rectangle(40, 30, placement=FoamApp.Placement(V(60, 0, 0), FoamApp.Rotation())).Label = "R"
    Draft.make_line(V(0, 40, 0), V(20, 40, 0)).Label = "L1"
    Draft.make_line(V(20, 40, 0), V(20, 60, 0)).Label = "L2"
    Draft.make_line(V(20, 80, 0), V(80, 80, 0)).Label = "S"
    doc.addObject("Sketcher::SketchObject", "Sk")
    doc.recompute()
    FoamGui.SendMsgToActiveView("ViewFit")
    return {o.Label: o.Name for o in doc.Objects}


def count_errors():
    """Chain sys.excepthook (PyErr_Print reports callback errors through it) and Draft's queue error printer (a
    step raising in ToDo.doTasks, such as a tracker finalized twice); returns (already-deleted, all, last)."""
    import sys as _sys
    from draftutils import todo
    hook = _sys.excepthook
    if getattr(hook, "_p24_all", None) is None:
        seen, previous = [], hook  # W1-B2: the chained hook is bound apart; `hook` itself recursed into counting

        def counting(kind, value, tb):
            seen.append("%s: %s" % (kind.__name__, value))
            return previous(kind, value, tb)
        counting._p24_all = seen
        _sys.excepthook = counting
        hook = counting
        err = todo._err

        def queue_error(text, *a, **k):
            seen.append("ToDo: " + str(text).strip().splitlines()[-1])
            return err(text, *a, **k)
        todo._err = queue_error
    seen = hook._p24_all
    return sum("already deleted" in s for s in seen), len(seen), list(seen[-3:])


def finish_leftover(doc):
    import FoamApp
    dc = getattr(FoamApp, "activeDraftCommand", None)
    if dc is not None and hasattr(dc, "finish"):
        try:
            dc.finish()
        except Exception:  # noqa: BLE001
            FoamApp.activeDraftCommand = None
        return type(dc).__name__
    return None


def leave_edit(doc):
    import FoamGui
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()


def in_edit(doc):
    import FoamGui
    obj = FoamGui.getDocument(doc.Name).getInEdit()
    return getattr(getattr(obj, "Object", None), "Name", None)


def close_dialog(doc):
    import FoamGui
    FoamGui.Control.closeDialog()


class Sweep:
    def __init__(self, live, lane, names):
        self.live, self.lane, self.names = live, lane, names

    def state(self):
        t = self.live.active()
        return t.get("draft_command"), t.get("task_dialog")

    def idle(self):
        self.close_menus()
        self.live.esc_to_idle()
        left = self.live.gui(finish_leftover)
        if left:
            self.lane.note("the harness finished the leftover %s" % left)
        self.live.gui(leave_edit)

    def close_menus(self):
        for _ in range(3):
            if not self.live.ui().get("menus"):
                return
            self.live.keys("Escape", wait_ms=300)

    def select(self, labels):
        if labels:
            self.live.select(*[self.names[x] for x in labels])
        else:
            self.live.gui(lambda d: __import__("FoamGui").Selection.clearSelection())

    def start(self, action, labels=(), wait_ms=1500):
        self.select(labels)
        out, err = open_tool(self, action, wait_ms=wait_ms)
        menu = isinstance(out, dict) and (out.get("popup") or (out.get("details") or {}).get("reason") == "press_lifted")
        if menu and action in SPLIT_SMALL:
            # W1-B2: BUG-2931 (ribbon, not this lane): on the small split buttons (Text, Array) the menu arrow takes
            # 17 of 27 px, so the centre press opens the menu (and the release is lost to it). The tool is started
            # from the face strip instead.
            self.lane.note("%s: the centre click opened the button's menu (BUG-2931): %s; clicking the button face"
                           % (action, str(out)[:160]))
            self.close_menus()
            for _ in range(3):  # a retryable refusal (the closing menu took the activation) is sent again
                out, err = self.live.ptr(action="click", widget="FoamCADRibbon_" + action, point=[4, 16],
                                         wait_ms=wait_ms)
                if not (err and isinstance(out, dict) and out.get("retryable")):
                    break
                time.sleep(0.3)
        landed = ((out.get("focus") or {}).get("class") if isinstance(out, dict) else None) == "RibbonScroll"
        if landed and action not in SPLIT_SMALL and self.state()[0] is None:
            # W1-B4 (proofA-1): the click reply named the Move button, but the keyboard went from the 3D view to the
            # ribbon's scroll area, which takes it only when pressed itself: the press landed beside the button
            # (the ribbon was still moving after the last panel closed) and no tool started. Clicked once more.
            self.lane.note("INPUT-INTERFERENCE: %s: the ribbon click landed on RibbonScroll, not the button; "
                           "clicked again: %s" % (action, str(out)[:200]))
            out, err = open_tool(self, action, wait_ms=wait_ms)
        self.opened = (out, err)  # W1-B2: what the ribbon click returned, for a tool that did not start
        self.close_menus() if action == "Draft_AddToLayer" else None
        return self.state()

    def probe(self, label):
        before = L.on_gui(count_errors)
        st = self.live.ui()
        view = st.get("view") or {}
        w, h = view.get("width", 800), view.get("height", 600)
        for i in range(5):
            self.live.ptr(action="move", point=[w // 3 + 29 * i, h // 3 + 13 * i], wait_ms=60)
        self.live.ptr(action="click", point=[w // 2, 30], wait_ms=400)  # empty canvas, away from the fixture and the NaviCube
        self.live.keys("Escape", target="view", wait_ms=300)
        after = L.on_gui(count_errors)
        alive = bool(self.live.ui().get("workbench"))
        deleted, errors = after[0] - before[0], after[1] - before[1]
        self.lane.check(alive and deleted == 0 and errors == 0,
                        "%s: mouse moves and a click afterwards raise no error" % label,
                        "answers=%s already-deleted=%d errors=%d %s" % (alive, deleted, errors,
                                                                        after[2] if errors else ""))


def section_a(s):
    """Every tool with a panel: closed through the API, the tool must end."""
    for action, labels in API_CASES:
        case = L.on_gui(count_errors)  # W1-B2: errors anywhere in the case, the harness's idle included
        s.idle()
        s.lane.note("A: %s" % action)
        cmd, dialog = s.start(action, labels)
        name = action[len("Draft_"):]
        # W1-B2: Hatch has a panel and no running Draft command (its panel is the whole tool), so a panel without a
        # command is closed and judged like the others; a ribbon click that started nothing is a failure, not a note
        if not s.lane.check(cmd is not None or dialog, "%s: the ribbon button starts the tool" % name,
                            "draft_command=%s task_dialog=%s ribbon click: %s" % (cmd, dialog, s.opened)):
            continue
        before = L.on_gui(count_errors)
        s.live.gui(close_dialog)
        time.sleep(0.4)
        after = s.state()
        errors = L.on_gui(count_errors)
        s.lane.check(after[0] is None and not after[1] and errors[1] == before[1],
                     "%s: closing its panel through the API ends the tool without an error" % name,
                     "running %s; after: draft_command=%s task_dialog=%s errors=%d %s" % (
                         cmd, after[0], after[1], errors[1] - before[1], errors[2] if errors[1] != before[1] else ""))
        s.probe(name)
        end = L.on_gui(count_errors)
        s.lane.check(end[1] == case[1], "%s: no error anywhere in the case (start, close, mouse, harness idle)" % name,
                     "%d errors %s" % (end[1] - case[1], end[2] if end[1] != case[1] else ""))


def route_sketch(s):
    s.idle()
    cmd, _ = s.start("Draft_Rectangle")
    if not s.lane.check(cmd is not None, "Edit Sketch route: Rectangle runs (%s)" % cmd):
        return
    s.live.ptr(action="double_click", widget="FoamCADStructure", item="Sk", wait_ms=1500)
    dialogs = s.live.ui().get("dialogs") or []
    s.lane.note("prompt: %s" % [(d.get("text"), [b.get("text") for b in d.get("buttons", [])]) for d in dialogs])
    if dialogs:
        s.live.ptr(action="click", item="Yes", wait_ms=2000)
    for _ in range(20):  # W1-B2: the prompt gone and the sketch's panel shown (at most 5 s), before judging
        after = s.state()
        if after[0] is None and after[1] and not s.live.ui().get("dialogs"):
            break
        time.sleep(0.25)
    sketch = s.live.gui(in_edit)
    s.lane.check(after[0] is None, "Edit Sketch -> Yes: the Draft tool ends", "draft_command=%s" % after[0])
    s.lane.check(sketch == s.names["Sk"] and after[1],
                 "Edit Sketch -> Yes: the sketch is in edit with its panel", "in edit=%s task_dialog=%s" % (
                     sketch, after[1]))
    s.probe("Edit Sketch route")
    s.live.gui(leave_edit)


def route_document_close(s):
    s.idle()

    def second(doc):
        import FoamApp
        import FoamGui
        other = FoamApp.newDocument("P24Other")
        FoamGui.activeDocument().activeView().viewTop()
        return other.Name

    other = s.live.gui(second)
    cmd, _ = s.start("Draft_Line")
    if s.lane.check(cmd is not None, "document close route: Line runs in a second document (%s)" % cmd):
        def close(doc):
            import FoamApp
            import FoamGui
            FoamApp.closeDocument(other)
            FoamApp.setActiveDocument(doc.Name)
            FoamGui.setActiveDocument(doc.Name)  # W1-B2: the Gui module has setActiveDocument, no activateDocument
        s.live.gui(close)
        time.sleep(0.5)
        after = s.state()
        s.lane.check(after[0] is None and not after[1], "document close: the Draft tool ends with its document",
                     "draft_command=%s task_dialog=%s" % after)
        s.probe("document close route")
    else:
        s.live.gui(lambda d: __import__("FoamApp").closeDocument(other))


def route_switch(s):
    s.idle()
    first, _ = s.start("Draft_Line")
    second, dialog = s.start("Draft_Circle")
    s.lane.check(first == "Line" and second == "Circle" and dialog,
                 "Draft -> Draft switch: the second tool runs with its panel",
                 "first=%s second=%s task_dialog=%s" % (first, second, dialog))
    s.live.esc_to_idle()
    after = s.state()
    s.lane.check(after[0] is None, "Draft -> Draft switch: Esc ends the second tool, none is left",
                 "draft_command=%s" % after[0])
    s.probe("Draft -> Draft switch")


def route_edit_then(s, action, labels, expect):
    s.idle()
    edit, _ = s.start("Draft_Edit", ("W",))
    cmd, dialog = s.start(action, labels)
    panel = s.live.panel() if dialog else {}
    labels = [f.get("label") for f in (panel.get("fields") or [])]
    s.lane.note("Edit -> %s: draft_command=%s task_dialog=%s fields=%s ribbon click: %s" % (
        action, cmd, dialog, [(f.get("label"), f.get("value")) for f in (panel.get("fields") or [])][:12],
        str(getattr(s, "opened", None))[:300]))
    s.live.shot("edit-then-%s" % action)
    if expect == "panel":
        # W1-B2: Hatch is a panel-only tool (no activeDraftCommand, as in section a); its own panel is the one titled
        # Hatch, and Edit must have ended
        own = cmd not in (None, "Edit") or (action == "Draft_Hatch" and cmd is None and "Hatch" in labels)
        s.lane.check(edit == "Edit" and own and dialog,
                     "Edit -> %s: the new tool shows its own panel" % action,
                     "edit=%s now=%s task_dialog=%s" % (edit, cmd, dialog))
    else:  # Add to Layer: a menu, Esc'd above; Edit must have ended
        s.lane.check(edit == "Edit" and cmd != "Edit", "Edit -> %s: Edit ends" % action,
                     "edit=%s now=%s" % (edit, cmd))
    s.live.esc_to_idle()
    after = s.state()
    s.lane.check(after[0] is None and not after[1], "Edit -> %s: Esc leaves no tool running" % action,
                 "draft_command=%s task_dialog=%s" % after)
    s.probe("Edit -> %s" % action)


def route_foamcad_tool(s):
    s.idle()
    cmd, _ = s.start("Draft_Line")
    open_tool(s, "FoamCAD_Pull")
    t = s.live.active()
    s.lane.note("Draft Line -> FoamCAD Pull: %s" % t)
    s.lane.check(t.get("draft_command") is None, "Draft -> FoamCAD Pull: the Draft tool ends",
                 "draft_command=%s options_tool=%s" % (t.get("draft_command"), t.get("options_tool")))
    s.live.esc_to_idle()
    s.probe("Draft -> FoamCAD Pull")


def no_edit_on_select(s):
    s.idle()
    s.live.tree_select("W")
    time.sleep(1.0)
    cmd, dialog = s.state()
    s.lane.check(cmd is None and not dialog, "selecting a Draft object starts no tool (BUG-2938)",
                 "draft_command=%s task_dialog=%s" % (cmd, dialog))


def world_points(doc, name):
    return [[round(c, 6) for c in v.Point] for v in doc.getObject(name).Shape.Vertexes]


def scale_case(s):
    """BUG-2940: GUI Scale of S by 2 about (80, 80): the world result equals stock Draft.scale and DRAFT.MODIFY."""
    s.idle()

    def copies(doc):
        import Draft
        a, b = Draft.make_copy(doc.getObject(s.names["S"])), Draft.make_copy(doc.getObject(s.names["S"]))
        doc.recompute()
        Draft.scale([a], __import__("FoamApp").Vector(2, 2, 2), center=__import__("FoamApp").Vector(80, 80, 0))
        doc.recompute()
        return a.Name, b.Name, world_points(doc, a.Name), world_points(doc, b.Name)

    stock_name, mcp_name, stock, start = s.live.gui(copies)
    expected = sorted([[round(80 + 2 * (p[0] - 80), 6), round(80 + 2 * (p[1] - 80), 6), p[2]] for p in start])
    ok, reply = s.live.ex("DRAFT.MODIFY", action="scale", objects=[mcp_name], factor=2,
                          center=[s.live.mm(80), s.live.mm(80)])
    mcp = s.live.gui(lambda d: world_points(d, mcp_name))
    cmd, _ = s.start("Draft_Scale", ("S",))
    gui = None
    if s.lane.check(cmd == "Scale", "Scale runs (%s)" % cmd):
        spot = scale_steps(s, "80,80", "2")
        s.lane.check(spot is not None, "Scale shows its factor panel after the base point", str(spot))
        gui = s.live.gui(lambda d: world_points(d, s.names["S"]))
    s.lane.note("Scale x2 about (80,80): stock %s, MCP %s (ok=%s), GUI %s" % (stock, mcp, ok, gui))
    # W1-B2: the world vertices, not the Points property: Points are in the line's Placement, which stock scale
    # moves (A4 read Points (40,100)-(160,100) as the result). Expected: c + 2 (p - c) for every vertex p of S
    s.lane.check(sorted(stock) == expected, "stock Draft.scale x2 about (80,80) moves each vertex to c + 2 (p - c)",
                 "start=%s stock=%s expected=%s" % (start, stock, expected))
    s.lane.check(ok and sorted(mcp) == sorted(stock), "DRAFT.MODIFY scale matches stock Draft about its centre",
                 "stock=%s mcp=%s" % (stock, mcp))
    s.lane.check(gui is not None and sorted(gui) == sorted(stock),
                 "GUI Scale about a typed base point matches stock Draft (BUG-2940)", "stock=%s gui=%s" % (stock, gui))


def task_spin(index):
    """(named ancestor, [x, y]) of the *index*-th spin box of the visible task panel, for a pointer click; read-only."""
    import FoamGui
    from PySide6 import QtCore, QtWidgets
    win = FoamGui.getMainWindow()
    views = [w for w in win.findChildren(QtWidgets.QWidget) if w.inherits("Gui::TaskView::TaskView") and w.isVisible()]
    if not views:
        return None
    spins = [w for w in views[0].findChildren(QtWidgets.QDoubleSpinBox) if w.isVisible()]
    if len(spins) <= index:
        return None
    anchor = views[0]
    while anchor is not None and not anchor.objectName():
        anchor = anchor.parentWidget()
    if anchor is None:
        return None
    # W1-B2: the task view sits in a QWidget named "Tasks" inside the QDockWidget "Tasks"; input_pointer resolves the
    # name to the dock, so the point is mapped to the outermost widget of that name (the click hit the dock's title
    # offset above the spin box, modify_probe)
    while anchor.parentWidget() is not None and anchor.parentWidget().objectName() == anchor.objectName():
        anchor = anchor.parentWidget()
    centre = spins[index].mapTo(anchor, spins[index].rect().center())
    return anchor.objectName(), [centre.x(), centre.y()]


def edit_then_scale(s):
    """BUG-2942: Scale while Edit runs: no eventFilter TypeError."""
    s.idle()
    before = L.on_gui(count_errors)
    s.start("Draft_Edit", ("W",))
    cmd, dialog = s.start("Draft_Scale", ("S",))
    s.live.ptr(action="move", point=[300, 200], wait_ms=200)
    # W1-B2: the A-L2b-003 flow went on to a base point, a factor and OK; the TypeError was reported in that flow
    done = scale_steps(s, "80,80", "3") if cmd == "Scale" else None
    after = L.on_gui(count_errors)
    s.lane.check(cmd == "Scale" and done and after[1] == before[1],
                 "Edit -> Scale: Scale runs to OK and no error is raised (BUG-2942)",
                 "now=%s factor panel=%s errors=%d %s" % (cmd, done, after[1] - before[1], after[2]))
    s.live.esc_to_idle()


def scale_steps(s, base, factor):
    """Scale's base point typed into the point panel, then *factor* in the first spin box and OK; returns the spin
    box spot, or None when the factor panel did not come."""
    type_point(s, base)
    for _ in range(12):  # W1-B4: Scale shows the factor panel through ToDo.delay, after the Enter's reply
        spot = s.live.gui(lambda d: task_spin(0))
        if spot is not None:
            break
        time.sleep(0.25)
    if spot is not None:
        s.live.ptr(action="click", widget=spot[0], point=spot[1], wait_ms=200)
        s.live.keys("Ctrl+A", wait_ms=100)
        s.live.typ(factor, wait_ms=100)
        s.live.keys("Tab", wait_ms=300)
        s.live.ptr(action="click", widget=spot[0], item="OK", wait_ms=2000)
    return spot


def stretch_case(s):
    """Stretch cell (A4): GUI Stretch of rectangle (50,10)-(70,70) by (10,0), typed with Relative off, equals the
    DRAFT.MODIFY twin on a copy (the audit typed with Relative on)."""
    s.idle()

    def twin(doc):
        import Draft
        import FoamApp
        V = FoamApp.Vector
        a = Draft.make_wire([V(20, 120, 0), V(60, 120, 0), V(60, 160, 0)])
        b = Draft.make_wire([V(20, 120, 0), V(60, 120, 0), V(60, 160, 0)])
        doc.recompute()
        return a.Name, b.Name

    gui_name, mcp_name = s.live.gui(twin)
    ok, _ = s.live.ex("DRAFT.MODIFY", action="stretch", objects=[mcp_name],
                      region=[[s.live.mm(50), s.live.mm(110)], [s.live.mm(70), s.live.mm(170)]],
                      delta=[s.live.mm(10), s.live.mm(0)])
    # W1-B2: start() selects its labels and clears the selection when given none, so the wire selected here was
    # dropped before Stretch started (Stretch then asked for a selection and the typed points went nowhere)
    s.names["StretchW"] = gui_name
    cmd, _ = s.start("Draft_Stretch", ("StretchW",))
    panel = s.live.panel()
    rel = next((f.get("value") for f in panel.get("fields") or [] if f.get("objectName") == "isRelative"), None)
    for p in ("50,110", "70,170", "60,140", "70,140"):
        type_point(s, p)
    mcp = s.live.gui(lambda d: world_points(d, mcp_name))
    for _ in range(20):  # W1-B2: the GUI Stretch commits through the facade job, after the last Enter (modify_probe)
        gui = s.live.gui(lambda d: (d.recompute(), world_points(d, gui_name))[1])
        if gui == mcp:
            break
        time.sleep(0.25)
    s.lane.check(cmd == "Stretch" and ok and gui == mcp, "Stretch: GUI result equals the DRAFT.MODIFY twin",
                 "relative=%s gui=%s mcp=%s" % (rel, gui, mcp))


def fillet_default(s):
    """BUG-2774: the Fillet card's radius fits the two picked 20 mm lines."""
    s.idle()
    s.live.select(s.names["L1"] + ".Edge1", s.names["L2"] + ".Edge1")
    open_tool(s, "Draft_Fillet")
    panel = s.live.panel()
    radius = next((f.get("value") for f in panel.get("fields") or [] if f.get("field") == "radius"), None)
    s.lane.check(radius is not None and str(radius).replace(" ", "").startswith("5") and
                 not str(radius).startswith("50"), "Fillet radius default on two 20 mm lines is 5 mm (BUG-2774)",
                 "radius field=%s" % radius)
    s.live.esc_to_idle()


def arc3(s):
    """BUG-2937: Arc by 3 Points makes an arc from three typed points."""
    s.idle()

    def arcs(doc):
        return sorted(o.Name for o in doc.Objects if getattr(getattr(o, "Proxy", None), "Type", "") == "Circle")

    before = s.live.gui(arcs)
    cmd, _ = s.start("Draft_Arc_3Points")
    typed = [type_point(s, p) for p in ("50,30", "30,50", "44.142136,44.142136")]
    made = sorted(set(s.live.gui(arcs)) - set(before))
    s.lane.check(cmd is not None and len(made) == 1, "Arc by 3 Points makes one arc from typed points (BUG-2937)",
                 "ran=%s new=%s" % (cmd, made))
    s.lane.check(all(typed), "Arc by 3 Points: every typed point's input completed (BUG-3087)", typed)


INPUT_MS = 5000  # BUG-3087: an input call's upper bound; it returns once its events were handled


def completed(reply):
    """Whether an input_keys / input_pointer *reply* ((value, error) from the client) says its events were all
    handled (BUG-3087)."""
    out, err = reply
    return not err and isinstance(out, dict) and out.get("completed") is True


def type_point(s, text):
    """*text* typed into Draft's point panel and entered. BUG-3087: each call waits for its reply's `completed`, not
    a fixed 100 ms, so the next call's events never start while these are still being delivered. Returns whether
    all three completed."""
    replies = select_and_type(s.lane, s.live.keys, s.live.typ, text)
    replies.append(s.live.keys("Enter", widget="xValue", wait_ms=INPUT_MS))
    late = [i for i, reply in enumerate(replies) if not completed(reply)]
    if late:
        s.lane.note("point %r: input not completed (step %s): %s" % (text, late, str(replies[late[0]])[:300]))
    return not late


def field_text(reply):
    """The focused field's text in an input reply ((value, error) from the client), or None when it names none."""
    out, _err = reply
    focus = out.get("focus") if isinstance(out, dict) else None
    return focus.get("text") if isinstance(focus, dict) else None


def select_and_type(lane, keys, typ, text, field="xValue", tries=3):
    """[Ctrl+A reply, typing reply] for *text* typed over the whole of *field*.

    W1-B4 (lifeB-2 in verify-ecb46e4c85): another session's window took the activation between the Ctrl+A and the
    typing; the typing reply said ``activated_window`` and ``focus_restored``, and the field read '-27.15 mm80,80':
    the selection was gone, the point was refused and Scale's factor panel never came. That is input the tool never
    got, so it is typed again, only when a reply shows that foreign activation, and noted. A field that does not
    read *text* without one is noted as such and left to the caller's checks."""
    for attempt in range(tries):
        replies = [keys("Ctrl+A", widget=field, wait_ms=INPUT_MS), typ(text, widget=field, wait_ms=INPUT_MS)]
        now = field_text(replies[1])
        if now in (None, text):
            return replies
        if not any(isinstance(r[0], dict) and r[0].get("activated_window") for r in replies):
            lane.note("%s typed %r reads %r, with no foreign activation in between" % (field, text, now))
            return replies
        lane.note("INPUT-INTERFERENCE: %s typed %r reads %r; another window took the activation between Ctrl+A and "
                  "the typing (attempt %d), typed again" % (field, text, now, attempt + 1))
    return replies


def open_tool(s, action, **kw):
    """The ribbon control of *action* clicked once its tab is shown: the one tab click waits for its reply's
    `completed` (p24_live.tab waits a fixed 500 ms; when the click first had to activate the window again the tool's
    button was still hidden, lifeB-3 in W1-B3; a second tab click of its own was cut and took the tool's click,
    finB-1). The same change is the patch request p24-live-tab-wait-completed.diff."""
    s.live.tab = lambda label: s.live.ptr(action="click", widget="FoamCADRibbonTabs", item=label, wait_ms=INPUT_MS)
    try:
        return s.live.open_tool(action, **kw)
    finally:
        del s.live.tab  # the class's own tab() again


def keep_progress(lane, folder):
    """Every check and note also goes to progress.txt at once (a hung session leaves no record otherwise)."""
    path = Path(folder) / "progress.txt"
    check, note = lane.check, lane.note

    def write(line):
        with path.open("a", encoding="utf-8") as out:
            out.write(line + "\n")

    def checked(ok, label, detail=""):
        write(("[PASS] " if ok else "[FAIL] ") + label + (" -- %s" % detail if detail not in ("", None) else ""))
        return check(ok, label, detail)

    def noted(text):
        write("[INFO] " + str(text))
        return note(text)

    lane.check, lane.note = checked, noted


def hold_input_sequences():
    """W1-B2 harness guard for proposed row P24-W1B2-001, not a product fix. The MCP client thread drops the last
    reference to an input-tools Sequence; PySide's auto-disconnect of its single-shot timer then runs off the GUI
    thread and races the timer's deleteLater (heap corruption: W1/B2 runs/crash-2746-1, runs/crash-sweep-a1). Each
    Sequence is kept until the next report, which runs on the GUI thread, so it is freed there. The product fix is
    the session.py patch request in W1/B2/patches."""
    import sys as _sys
    for name in ("Gui.input_tools", "input_tools"):
        seq = getattr(_sys.modules.get(name), "Sequence", None)
        if seq is None or getattr(seq.report, "_p24_hold", False):
            continue
        kept = []

        def report(self, _original=seq.report, _kept=kept):
            _kept[:] = [self]
            return _original(self)
        report._p24_hold = True
        seq.report = report


def scenario(live, lane):
    keep_progress(lane, live.folder)
    L.on_gui(hold_input_sequences)
    names = live.gui(fixture)
    L.on_gui(count_errors)
    s = Sweep(live, lane, names)
    part = os.environ.get("P24_DRAFT_PART", "all")  # "a" or "b": one session each when the machine is slow
    if part in ("all", "a"):
        section_a(s)
    if part == "a":
        return
    cases = [("no_edit_on_select", no_edit_on_select), ("route_document_close", route_document_close),
             ("route_switch", route_switch),
             ("edit_hatch", lambda s: route_edit_then(s, "Draft_Hatch", ("R",), "panel")),
             ("edit_orthoarray", lambda s: route_edit_then(s, "Draft_OrthoArray", ("S",), "panel")),
             ("edit_addtolayer", lambda s: route_edit_then(s, "Draft_AddToLayer", ("S",), "menu")),
             ("route_foamcad_tool", route_foamcad_tool), ("edit_then_scale", edit_then_scale),
             ("scale_case", scale_case), ("stretch_case", stretch_case), ("fillet_default", fillet_default),
             ("arc3", arc3), ("route_sketch", route_sketch)]
    only = [x for x in os.environ.get("P24_DRAFT_ONLY", "").split(",") if x]  # W1-B2: an isolation run names cases
    if only:
        lane.note("part b cases run: %s (P24_DRAFT_ONLY); the others NOT RUN" % only)
    for name, case in cases:
        if only and name not in only:
            continue
        if name == "route_sketch" and os.environ.get("P24_SKIP_MODAL_DOUBLE_CLICK"):  # P24-W1B-001
            lane.note("Edit Sketch route NOT RUN: P24_SKIP_MODAL_DOUBLE_CLICK is set")
            continue
        case(s)
    s.idle()


L.run(scenario, "draft_lifecycle_p24_gui_check", timeout=880)
