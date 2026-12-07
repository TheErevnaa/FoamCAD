# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X17 live check: Drafting, Design, Drawing and Assembly residuals of the R2 re-audit, through the GUI.

- BUG-3472: Arc by 3 Points from three typed points has the same MakeFace as DRAFT.DRAW arc through them (Draft's
  "Make face" setting; the GUI tool forced False);
- BUG-3475: Polyline with "abc" typed and Enter keeps the command and refuses the value with the reason (stock ran
  the in-command shortcut A = Exit on the first letter and ended the command with nothing made); "a" alone and
  Enter still finishes the polyline;
- BUG-3477: the stock Array and Polar Array panels show the Fuse, Link array, Z count and interval controls;
  Fuse and a Z count set there reach the array;
- BUG-3478: Base View with an assembly selected: the Draw box holds the assembly and Done draws it through
  ``assembly`` (the view follows it, FcAssembly), one undo step;
- BUG-3479: Suppress Feature with nothing selected, and Enter on an armed Delete Relation with nothing picked,
  refuse with a reason; with a selection both still commit one undo step;
- BUG-3480: Circular Pattern and Pattern: a value typed in the canvas label is taken by a click outside (the box
  shows it) and by Enter (the committed pattern has it), one undo step;
- BUG-3481: Save configuration with the name cleared refuses with a name-required reason (not "no active
  document"); a name then saves;
- BUG-3489 / BUG-3490: ShapeString with height 0 and Hatch with scale 0: OK refuses with the reason, the panel stays
  open and nothing is committed; a height / scale above 0 then makes the object in one undo step.

Run: python Distribution/gui_slot.py <lane> --script Test/w7x17_rows_p24_gui_check.py --json <out>
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import FoamApp as App  # noqa: E402
import p24_live as L  # noqa: E402

INPUT_MS = 5000


def text(v, n=500):
    return json.dumps(v, ensure_ascii=False, default=str)[:n]


def wait_for(cond, seconds=10.0, step=0.3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = cond()
        if value:
            return value
        time.sleep(step)
    return cond()


def errors(reply):
    return text(reply.get("errors") if isinstance(reply, dict) else reply, 700)


def report_tail(_doc=None):
    import FoamGui
    from PySide6 import QtWidgets
    for dock in FoamGui.getMainWindow().findChildren(QtWidgets.QDockWidget):
        if dock.objectName() == "Report view":
            for cls in (QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit):
                w = dock.findChild(cls)
                if w is not None:
                    return w.toPlainText()
    return ""


def said_since(live, mark):
    """Report view text written since *mark* (its length then) plus the status bar now."""
    tail = live.gui(report_tail)[mark:]
    return tail + " | " + text(live.ui().get("status_bar"), 800)


def names(live):
    return live.gui(lambda d: {o.Name for o in d.Objects})


def draft_cmd(_doc=None):
    cmd = getattr(App, "activeDraftCommand", None)
    return type(cmd).__name__ if cmd is not None else None


def top_view(_doc):
    import FoamGui
    from draftutils import params
    params.set_param("RelativeMode", False)
    view = FoamGui.ActiveDocument.ActiveView
    view.viewTop()
    FoamGui.SendMsgToActiveView("ViewFit")
    return True


def tooltip(name):
    def read(_doc=None):
        import FoamGui
        from PySide6 import QtWidgets
        w = FoamGui.getMainWindow().findChild(QtWidgets.QLineEdit, name)
        return (w.text(), w.toolTip()) if w is not None else None
    return read


def start_draft(live, action):
    """Start a Draft tool from the ribbon; a small split button that opened its menu is clicked on its face."""
    out, err = live.open_tool(action, wait_ms=1500)
    if isinstance(out, dict) and (out.get("popup") or (out.get("details") or {}).get("reason") == "press_lifted") \
            or live.ui().get("menus"):
        for _ in range(3):
            if not live.ui().get("menus"):
                break
            live.keys("Escape", wait_ms=300)
        for _ in range(3):
            out, err = live.ptr(action="click", widget="FoamCADRibbon_" + action, point=[4, 16], wait_ms=1500)
            if not (err and isinstance(out, dict) and out.get("retryable")):
                break
    time.sleep(0.6)
    return live.gui(draft_cmd)


def type_point(live, value, field="xValue"):
    live.keys("Ctrl+A", widget=field, wait_ms=INPUT_MS)
    live.typ(value, widget=field, wait_ms=INPUT_MS)
    return live.keys("Enter", widget=field, wait_ms=INPUT_MS)


# ------------------------------------------------------------------ BUG-3472
def arc3(live, lane):
    live.esc_to_idle()
    live.gui(top_view)
    pts = [(50, 30), (30, 50), (44.142136, 44.142136)]
    before, undo0 = names(live), live.undo() or 0
    cmd = start_draft(live, "Draft_Arc_3Points")
    for x, y in pts:
        type_point(live, "%s,%s" % (x, y))
        time.sleep(0.4)
    made = wait_for(lambda: sorted(names(live) - before), 6)
    gui_face = live.gui(lambda d: [bool(getattr(d.getObject(n), "MakeFace", None)) for n in made
                                   if hasattr(d.getObject(n), "MakeFace")])
    undo1 = live.undo() or 0
    live.esc_to_idle()
    before = names(live)
    ok, reply = live.ex("DRAFT.DRAW", kind="arc", points=[[live.mm(x), live.mm(y)] for x, y in pts])
    twin = sorted(names(live) - before)
    mcp_face = live.gui(lambda d: [bool(getattr(d.getObject(n), "MakeFace", None)) for n in twin
                                   if hasattr(d.getObject(n), "MakeFace")])
    setting = live.gui(lambda _d: __import__("draftutils.params", fromlist=["x"]).get_param("MakeFaceMode"))
    lane.check(cmd == "Arc_3Points" and len(gui_face) == 1 and undo1 == undo0 + 1,
               "BUG-3472: Arc by 3 Points from three typed points makes one arc in one undo step",
               "cmd %s, made %s, undo %s -> %s" % (cmd, made, undo0, undo1))
    lane.check(ok and gui_face and gui_face == mcp_face and gui_face[0] == bool(setting),
               "BUG-3472: GUI MakeFace equals the MCP twin's and Draft's Make face setting",
               "GUI %s, MCP %s (%s), setting %s" % (gui_face, mcp_face, errors(reply) if not ok else "ok", setting))


# ------------------------------------------------------------------ BUG-3475
def polyline_abc(live, lane):
    live.esc_to_idle()
    live.gui(top_view)
    for label, first in (("no point", ()), ("one point", ("-60,-60",))):
        before, undo0 = names(live), live.undo() or 0
        mark = len(live.gui(report_tail))
        cmd = start_draft(live, "Draft_Wire")
        for p in first:
            type_point(live, p)
        live.keys("Ctrl+A", widget="xValue", wait_ms=INPUT_MS)
        live.typ("abc", widget="xValue", wait_ms=INPUT_MS)
        live.keys("Enter", widget="xValue", wait_ms=INPUT_MS)
        time.sleep(0.6)
        now = live.gui(draft_cmd)
        field, tip = live.gui(tooltip("xValue")) or (None, "")
        said = said_since(live, mark)
        lane.check(cmd == "Wire" and now == "Wire", "BUG-3475 (%s): Polyline keeps running after abc + Enter" % label,
                   "started %s, now %s" % (cmd, now))
        lane.check("not a number" in (tip or "") and "not a number" in said,
                   "BUG-3475 (%s): abc + Enter is refused with the reason" % label,
                   "field %r tip %r said %s" % (field, tip, said[-400:]))
        live.esc_to_idle()  # Esc drops the command's temporary Polyline object
        lane.check(names(live) == before and (live.undo() or 0) == undo0,
                   "BUG-3475 (%s): nothing is made, no undo step (after Esc)" % label,
                   "new %s undo %s -> %s" % (sorted(names(live) - before), undo0, live.undo()))
    # the shortcut alone still works: two points, then A + Enter finishes the polyline
    before, undo0 = names(live), live.undo() or 0
    cmd = start_draft(live, "Draft_Wire")
    for p in ("-60,-60", "-30,-60", "-30,-30"):
        type_point(live, p)
        time.sleep(0.3)
    live.keys("Ctrl+A", widget="xValue", wait_ms=INPUT_MS)
    live.typ("a", widget="xValue", wait_ms=INPUT_MS)
    mid = live.gui(draft_cmd)
    live.keys("Enter", widget="xValue", wait_ms=INPUT_MS)
    made = wait_for(lambda: sorted(names(live) - before), 6)
    points = live.gui(lambda d: [len(getattr(d.getObject(n), "Points", ())) for n in made])
    lane.check(mid == "Wire" and live.gui(draft_cmd) is None and points == [3] and (live.undo() or 0) == undo0 + 1,
               "BUG-3475: 'a' alone waits for Enter, then finishes the polyline (3 points, one undo step)",
               "while typed %s, after %s, made %s points %s, undo %s -> %s" % (mid, live.gui(draft_cmd), made, points,
                                                                             undo0, live.undo()))
    live.esc_to_idle()


# ------------------------------------------------------------------ BUG-3477
def panel_widgets(names_):
    def read(_doc=None):
        import FoamGui
        from PySide6 import QtWidgets
        window = FoamGui.getMainWindow()
        out, dock = {}, None
        for name in names_:
            w = window.findChild(QtWidgets.QWidget, name)
            out[name] = bool(w is not None and w.isVisible())
            if w is not None and dock is None:
                parent = w
                while parent is not None and not isinstance(parent, QtWidgets.QDockWidget):
                    parent = parent.parentWidget()
                dock = parent.objectName() if parent is not None else None
        return out, dock
    return read


def checked(name):
    def read(_doc=None):
        import FoamGui
        from PySide6 import QtWidgets
        w = FoamGui.getMainWindow().findChild(QtWidgets.QAbstractButton, name)
        return None if w is None else bool(w.isChecked())
    return read


def linear_mode(_doc=None):
    import FoamGui
    from PySide6 import QtWidgets
    w = FoamGui.getMainWindow().findChild(QtWidgets.QAbstractButton, "button_linear_mode")
    return bool(w is not None and w.isVisible() and w.isChecked())


def arrays(live, lane):
    live.esc_to_idle()
    ok, r = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="ArrSeed", length=live.mm(5), width=live.mm(5),
                    height=live.mm(5), position=[live.mm(200), live.mm(0), live.mm(0)])
    lane.check(ok, "BUG-3477 fixture: a seed box", errors(r))
    cases = (("Array", "Draft_OrthoArray", ("checkbox_fuse", "checkbox_link", "spinbox_n_X", "spinbox_n_Y",
                                            "spinbox_n_Z", "input_X_x", "input_Y_y", "input_Z_z")),
             ("Polar Array", "Draft_PolarArray", ("checkbox_fuse", "checkbox_link", "spinbox_number",
                                                  "spinbox_angle", "input_c_x")))
    for label, action, wanted in cases:
        live.esc_to_idle()
        live.select("ArrSeed")
        cmd = start_draft(live, action)
        shown, dock = wait_for(lambda: (lambda r: r if all(r[0].values()) else None)(
            live.gui(panel_widgets(wanted))), 6) or live.gui(panel_widgets(wanted))
        live.shot("3477_%s" % action)
        linear = live.gui(linear_mode)
        if not all(shown.values()) and linear:
            # stock Draft 1.1 Linear mode shows one axis; its button brings back the other two
            lane.note("%s opened in Linear mode (remembered); hidden %s"
                      % (label, [k for k, v in shown.items() if not v]))
            live.ptr(action="click", widget="button_linear_mode", wait_ms=800)
            shown, dock = live.gui(panel_widgets(wanted))
            live.shot("3477_%s_full" % action)
        lane.check(all(shown.values()), "BUG-3477: %s's panel shows Fuse, Link array, counts and intervals" % label,
                   "cmd %s dock %s widgets %s" % (cmd, dock, shown))
        if label == "Array" and all(shown.values()):
            before, undo0 = names(live), live.undo() or 0
            for box, want in (("checkbox_fuse", True), ("checkbox_link", False)):  # the panel remembers both
                was = live.gui(checked(box))
                if was != want:
                    live.ptr(action="click", widget=box, point=[8, 9], wait_ms=500)  # on the indicator
                lane.note("%s: was %s, now %s" % (box, was, live.gui(checked(box))))
            live.ptr(action="click", widget="spinbox_n_Z", wait_ms=300)
            live.keys("Ctrl+A", wait_ms=100)
            live.typ("2", wait_ms=300)
            live.ptr(action="click", widget=dock, item="OK", wait_ms=2000)
            made = wait_for(lambda: sorted(names(live) - before), 8)
            props = live.gui(lambda d: [(str(getattr(d.getObject(n), "Fuse", None)),
                                         int(getattr(d.getObject(n), "NumberZ", 0) or 0), d.getObject(n).TypeId)
                                        for n in made if hasattr(d.getObject(n), "NumberZ")])
            lane.check(len(props) == 1 and props[0][0] == "True" and props[0][1] == 2
                       and props[0][2] != "App::FeaturePython",
                       "BUG-3477: Fuse, Link array off and Z count 2 set in the panel reach the array",
                       "made %s props %s undo %s -> %s" % (made, props, undo0, live.undo()))
        live.esc_to_idle()


# ------------------------------------------------------------------ BUG-3478
def base_view_assembly(live, lane):
    live.esc_to_idle()
    mm = live.mm
    steps = [("CAD.PRIMITIVE.CREATE", dict(kind="box", name="BvA", length=mm(10), width=mm(10), height=mm(10),
                                           position=[mm(0), mm(400), mm(0)])),
             ("CAD.PRIMITIVE.CREATE", dict(kind="cylinder", name="BvB", radius=mm(3), height=mm(15),
                                           position=[mm(20), mm(400), mm(0)])),
             ("CAD.ASSEMBLY.CREATE", dict(name="AsmBv")),
             ("CAD.ASSEMBLY.INSERT", dict(assembly="AsmBv", source="BvA", name="BvLA")),
             ("CAD.ASSEMBLY.INSERT", dict(assembly="AsmBv", source="BvB", name="BvLB")),
             ("DRAWING.NEW_SHEET", dict(template="A4_Landscape_titleblock", name="BvSheet"))]
    bad = [(op, errors(r)) for op, p in steps for ok, r in [live.ex(op, **p)] if not ok]
    lane.check(not bad, "BUG-3478 fixture: an assembly of two parts and a drawing sheet", bad)
    live.gui(lambda d: d.recompute())
    live.esc_to_idle()
    live.select("AsmBv")
    before, undo0 = names(live), live.undo() or 0
    live.open_tool("FoamCAD_DrawingBaseView", wait_ms=2500)
    draw = wait_for(lambda: live.field("source"), 6) or {}
    sheet = (live.field("sheet") or {}).get("value")
    live.shot("3478_base_view")
    lane.check("AsmBv" in str(draw.get("value")), "BUG-3478: Base View opened on an assembly: Draw holds it",
               "Draw %s sheet %s" % (text(draw, 300), sheet))
    live.commit("Done", wait_ms=3000)
    made = wait_for(lambda: sorted(names(live) - before), 10)
    follows = live.gui(lambda d: [str(getattr(d.getObject(n), "FcAssembly", "")) for n in made
                                  if "FcAssembly" in d.getObject(n).PropertiesList])
    lane.check("AsmBv" in follows and (live.undo() or 0) == undo0 + 1,
               "BUG-3478: Done draws the assembly through `assembly` (the view follows it), one undo step",
               "made %s FcAssembly %s undo %s -> %s" % (made, follows, undo0, live.undo()))
    live.esc_to_idle()


# ------------------------------------------------------------------ BUG-3479
def nothing_selected(live, lane):
    live.esc_to_idle()
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="SupBox", length=mm(20), width=mm(20), height=mm(10),
            position=[mm(0), mm(-200), mm(0)])
    edges = live.gui(lambda d: [i for i, e in enumerate(d.getObject("SupBox").Shape.Edges, 1)
                                if e.BoundBox.XLength < 1e-6 and e.BoundBox.YLength < 1e-6][:2])
    ok, r = live.ex("CAD.FILLET", base="SupBox", edges=edges, radius=mm(2), name="SupRound")
    lane.check(ok, "BUG-3479 fixture: a fillet feature", errors(r))
    # Suppress Feature, nothing selected
    live.select()
    undo0, mark = live.undo() or 0, len(live.gui(report_tail))
    live.open_tool("FoamCAD_SuppressFeature", wait_ms=2500)
    time.sleep(1.0)
    said = said_since(live, mark)
    lane.check("Suppress Feature" in said and "select" in said and (live.undo() or 0) == undo0,
               "BUG-3479: Suppress Feature with nothing selected refuses with a reason", said[-500:])
    live.esc_to_idle()
    live.select("SupRound")
    undo0, mark = live.undo() or 0, len(live.gui(report_tail))
    live.open_tool("FoamCAD_SuppressFeature", wait_ms=2500)
    wait_for(lambda: (live.undo() or 0) > undo0, 8)
    said = said_since(live, mark)
    lane.check((live.undo() or 0) == undo0 + 1 and "suppressed SupRound" in said,
               "BUG-3479: Suppress Feature with the feature selected commits one undo step",
               "undo %s -> %s said %s" % (undo0, live.undo(), said[-300:]))
    live.esc_to_idle()
    # Delete Relation armed with nothing picked, then Enter
    for n, x in (("RelA", 0), ("RelB", 40)):
        live.ex("CAD.PRIMITIVE.CREATE", kind="cylinder", name=n, radius=mm(5), height=mm(10),
                position=[mm(x), mm(-300), mm(0)])
    ok, r = live.ex("CAD.RELATION.CREATE", kind="equal", sizes=["RelA.Height", "RelB.Height"], name="CRel")
    lane.check(ok, "BUG-3479 fixture: a relation", errors(r))
    live.select()
    undo0, mark = live.undo() or 0, len(live.gui(report_tail))
    live.open_tool("FoamCAD_FeatureRelationDelete", wait_ms=2500)
    armed = live.active().get("armed")
    live.keys("Return", wait_ms=1500)
    time.sleep(0.8)
    said = said_since(live, mark)
    lane.check("Relation" in str(armed) and "not applied" in said.lower() and "nothing is picked" in said
               and (live.undo() or 0) == undo0,
               "BUG-3479: Enter on Delete Relation with nothing picked refuses with a reason",
               "armed %s said %s" % (armed, said[-500:]))
    live.esc_to_idle()
    live.select("CRel")
    undo0 = live.undo() or 0
    live.open_tool("FoamCAD_FeatureRelationDelete", wait_ms=2500)
    time.sleep(1.0)
    live.commit("Done", wait_ms=3000)
    wait_for(lambda: (live.undo() or 0) > undo0, 8)
    lane.check((live.undo() or 0) == undo0 + 1 and "CRel" not in names(live),
               "BUG-3479: Delete Relation with the relation selected, Done: one undo step, relation gone",
               "undo %s -> %s, CRel left %s" % (undo0, live.undo(), "CRel" in names(live)))
    live.esc_to_idle()


# ------------------------------------------------------------------ BUG-3480
def panel_label_point(_doc):
    """A visible, unfocusable QLabel of the options dock: a click there is a click outside the canvas label."""
    from PySide6 import QtCore, QtWidgets
    from Gui import options_host
    dock = options_host._find()
    for w in dock.findChildren(QtWidgets.QLabel) if dock is not None else ():
        if w.isVisible() and w.text().strip() and w.focusPolicy() == QtCore.Qt.NoFocus and w.width() > 30:
            p = w.mapTo(dock, QtCore.QPoint(min(20, w.width() // 2), w.height() // 2))
            return dock.objectName(), [p.x(), p.y()], w.text()[:40]
    return None, None, None


def numbers_equal(want):
    """Names of the numeric properties of the new objects whose value is *want*."""
    def read(d, made):
        out = []
        for n in made:
            o = d.getObject(n)
            for prop in o.PropertiesList:
                try:
                    v = getattr(o, prop)
                    v = float(getattr(v, "Value", v))
                except Exception:  # noqa: BLE001 - not a number
                    continue
                if abs(v - want) < 1e-6:
                    out.append("%s.%s" % (n, prop))
        return out
    return read


def canvas_label(live, lane):
    live.esc_to_idle()
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="PatBox", length=mm(10), width=mm(10), height=mm(10),
            position=[mm(30), mm(-500), mm(0)])
    live.c.tool("view_set", camera="iso", fit="all")
    for label, action, typed in (("Circular Pattern", "FoamCAD_PatternCircular", ("90", "120")),
                                 ("Pattern", "FoamCAD_PatternLinear", ("15", "25"))):
        live.esc_to_idle()
        live.select("PatBox")
        live.open_tool(action, wait_ms=2500)
        row = None
        for _ in range(20):
            row = next((h for h in live.ui().get("handles") or [] if h.get("option")), None)
            if row is not None:
                break
            time.sleep(0.5)
        if not lane.check(row is not None, "BUG-3480: %s lists a handle" % label,
                          text(live.ui().get("handles"))):
            live.esc_to_idle()
            continue
        option = row.get("option")
        value_box = ("FoamCADFloatingPillValue" if not row.get("canvas_label")  # D8 (BUG-3542): the pill is the box
                     else row["canvas_label"].replace("FoamCADCanvasLabel_", "FoamCADCanvasLabelValue_"))
        # a click outside the label (an unfocusable panel label) takes the typed value into the box
        live.ptr(action="click", widget=value_box, wait_ms=500)
        live.keys("Ctrl+A", wait_ms=100)
        live.typ(typed[0], wait_ms=300)
        pending = (live.field(option) or {}).get("value")
        dock, point, where = live.gui(panel_label_point)
        if dock:
            live.ptr(action="click", widget=dock, point=point, wait_ms=800)
        taken = (live.field(option) or {}).get("value")
        lane.note("%s (%s): typed %s in the label; box before leaving %r, after a click on %r: %r"
                  % (label, option, typed[0], pending, where, taken))
        lane.check(L.Live.shows(taken, typed[0]),
                   "BUG-3480: %s: %s typed in the %s canvas label is in the box after a click outside"
                   % (label, typed[0], option), "box %r" % taken)
        # Enter in the label commits the typed value, one undo step
        before, undo0 = names(live), live.undo() or 0
        live.ptr(action="click", widget=value_box, wait_ms=500)
        live.keys("Ctrl+A", wait_ms=100)
        live.typ(typed[1], wait_ms=300)
        live.keys("Return", wait_ms=2000)
        made = wait_for(lambda: sorted(names(live) - before), 10)
        got = live.gui(lambda d: numbers_equal(float(typed[1]))(d, made))
        lane.check(made and got and (live.undo() or 0) == undo0 + 1,
                   "BUG-3480: %s: %s typed in the %s canvas label + Enter commits it, one undo step"
                   % (label, typed[1], option),
                   "made %s with that value %s undo %s -> %s" % (made, got, undo0, live.undo()))
        live.esc_to_idle()


# ------------------------------------------------------------------ BUG-3481
def config_name(live, lane):
    live.esc_to_idle()
    live.select("AsmBv")
    undo0, mark = live.undo() or 0, len(live.gui(report_tail))
    live.open_tool("FoamCAD_AssemblyConfigSave", wait_ms=2500)
    name, f = live.scroll_to("name")
    if not lane.check(f is not None, "BUG-3481: Save configuration opens its form with a Name field",
                      text(live.panel(), 300)):
        return
    cleared = None
    for _attempt in range(4):  # a click that did not focus the box is made again (nothing is typed elsewhere)
        name, f = live.scroll_to("name")
        out, _err = live.ptr(action="click", widget=name, point=live.inside(f, live.geometry(name).get("width") or 270),
                             wait_ms=400)
        if not str(((out or {}).get("focus") or {}).get("class") or "").endswith(L.Live.EDITORS):
            continue
        live.keys("Ctrl+A", wait_ms=100)
        live.keys("Delete", wait_ms=300)
        cleared = (live.field("name") or {}).get("value")
        if cleared in ("", None):
            break
    live.commit("Done", wait_ms=2500)
    time.sleep(0.8)
    panel = live.panel()
    said = said_since(live, mark) + " " + text(panel.get("status"), 400) + text(panel.get("messages"), 400)
    lane.check(cleared in ("", None) and "needs a name" in said and "no active document" not in said
               and (live.undo() or 0) == undo0 and live.active().get("options_tool"),
               "BUG-3481: Save configuration with an empty name refuses with a name-required reason; the form stays",
               "name %r said %s" % (cleared, said[-600:]))
    live.set_field("name", "X17 cfg", then=None)
    live.commit("Done", wait_ms=3000)
    stored = wait_for(lambda: live.gui(lambda d: "X17 cfg" in __import__(
        "foamcad.cad.assembly_configs", fromlist=["x"]).configuration_names(d.getObject("AsmBv"))), 10)
    lane.check(stored, "BUG-3481: with a name typed, Done saves the configuration", "undo %s -> %s"
               % (undo0, live.undo()))
    live.esc_to_idle()


# ------------------------------------------------------------------ BUG-3489 / BUG-3490
def tasks_open(_doc=None):
    import FoamGui
    return FoamGui.Control.activeDialog()


def zero_sizes(live, lane):
    live.esc_to_idle()

    def rect(d):
        import Draft
        r = Draft.make_rectangle(40, 30, placement=App.Placement(App.Vector(300, 300, 0), App.Rotation()))
        r.Label = "HatchBase"
        d.recompute()
        return r.Name
    base = live.gui(rect)
    for row, action, sel, field, what in (("BUG-3489", "Draft_ShapeString", (), "sbHeight", "Height"),
                                          ("BUG-3490", "Draft_Hatch", (base,), "Scale", "Scale")):
        live.esc_to_idle()
        live.select(*sel)
        before, undo0, mark = names(live), live.undo() or 0, len(live.gui(report_tail))
        cmd = start_draft(live, action)
        wait_for(lambda: live.gui(tasks_open), 6)
        live.keys("Ctrl+A", widget=field, wait_ms=INPUT_MS)
        live.typ("0", widget=field, wait_ms=INPUT_MS)
        live.keys("Tab", wait_ms=600)
        live.ptr(action="click", widget="Tasks", item="OK", wait_ms=2500)
        time.sleep(0.6)
        said = said_since(live, mark)
        still = live.gui(tasks_open)
        live.shot("%s_zero" % row)
        lane.check("must be greater than 0" in said and what in said,
                   "%s: %s with %s 0: OK refuses with the reason" % (row, action, what), said[-500:])
        lane.check(still and names(live) == before and (live.undo() or 0) == undo0,
                   "%s: %s with %s 0: nothing committed, the panel stays open" % (row, action, what),
                   "cmd %s panel open %s new %s undo %s -> %s" % (cmd, bool(still), sorted(names(live) - before),
                                                                undo0, live.undo()))
        if still:
            live.keys("Ctrl+A", widget=field, wait_ms=INPUT_MS)
            live.typ("5", widget=field, wait_ms=INPUT_MS)
            live.keys("Tab", wait_ms=600)
            live.ptr(action="click", widget="Tasks", item="OK", wait_ms=3000)
            made = wait_for(lambda: sorted(names(live) - before), 10)
            null = live.gui(lambda d: [d.getObject(n).Shape.isNull() for n in made])
            lane.check(made and (live.undo() or 0) == undo0 + 1 and not live.gui(tasks_open),
                       "%s: %s 5 then OK makes the object in one undo step" % (row, what),
                       "made %s null %s undo %s -> %s" % (made, null, undo0, live.undo()))
        live.esc_to_idle()


def scenario(live, lane):
    for part in (arc3, polyline_abc, arrays, base_view_assembly, nothing_selected, canvas_label, config_name,
                 zero_sizes):
        try:
            part(live, lane)
        except Exception as exc:  # noqa: BLE001 - one part's crash is its failed check, the rest still run
            lane.check(False, "%s ran" % part.__name__, "%s: %s" % (type(exc).__name__, exc))
        try:
            live.esc_to_idle()
        except Exception:  # noqa: BLE001
            pass
    lane.note("input retries: %s" % (getattr(live, "retries", [])[:10],))


L.run(scenario, "w7x17_rows", timeout=1200)
