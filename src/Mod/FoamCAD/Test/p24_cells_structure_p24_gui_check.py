# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 4, lane CELLS: the Structure-dock cells lane 4-J left NOT-RUN (W4/J/cells_4j.csv), run live.

Parts (env P24_CELLS_PART, comma list; default all):

- tree: the Structure tree context menu. Material (FoamCAD's material form since BUG-3251: it opens and one Esc
  closes it with no undo step; the rest is bug3251_material_panel_p24_gui_check), Make
  Component (label and internal name on its form; Enter one undo step; an empty label refused; route_diff),
  Move to Top Level (a body in a folder; route_diff of CAD.GROUP.ASSIGN group="/"), Insert Feature Here...
  (the modal Insert dialog opened from the tree; route_diff of CAD.HISTORY.INSERT) and Properties (the property
  view shows the object).
- minibar: the selection mini-toolbar (shown on the GUI thread at a fixed place, since it follows the real OS
  cursor the input tools do not move; its buttons are clicked with the input tools). Pull / Offset / Round typed
  and committed, Combine on two bodies (route_diff each); Tangent from a face and from an edge (the reported
  set against DIRECT.SELECT tangent_chain); Measure from a face and from an edge (against CAD.MEASURE).
- overlay: Views tab Toggle grid / Toggle axes against the MCP view_overlay state; the status-bar selection
  filter chips (Smart / Body / Component / Face / Edge / Vertex) and what a viewport click selects with each.
- vpmenu: the viewport context menu in the face, two-bodies, edge and empty scopes: every entry, submenus
  included, against Gui/viewport_menu.menu_model for the same selection; every leaf triggered once (dialogs
  cancelled, model changes undone) and the model-changing leaves replayed over MCP and compared.

Run: python <gui_slot.py> <token> --runtime a --script Test/p24_cells_structure_p24_gui_check.py --json <out>
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from harness import panel_fields, route_diff  # noqa: E402

import FoamApp as App  # noqa: E402

RECORDER = panel_fields.Recorder()
UNITS = {"mm", "cm", "m", "in", "ft", "deg", "rad", "um", "km"}
ROWS = {}


# ---------------------------------------------------------------- helpers (as p24_lane_g_p24_gui_check)
def unplain(value):
    from foamcad.facade import Quantity
    if isinstance(value, list):
        if len(value) == 2 and isinstance(value[0], (int, float)) and not isinstance(value[0], bool) \
                and value[1] in UNITS:
            return Quantity(value[0], value[1])
        return [unplain(v) for v in value]
    if isinstance(value, dict):
        return {k: unplain(v) for k, v in value.items()}
    return value


def use_doc(live, tag):
    made, err = live.c.tool("document_create", name=tag, pid=os.getpid())
    assert not err, made
    live.c.tool("session_attach", session_id=made["session_id"])
    live.made = made

    def activate(doc):
        import FoamGui
        App.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        FoamGui.Selection.clearSelection()
        return doc.Name
    live.gui(activate)
    return made["document"]


def wait_for(test, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.4)
    return False


def settle(live, seconds=30):
    return wait_for(lambda: not live.active().get("options_tool"), seconds)


def close_dialogs(live, presses=4):
    for _ in range(presses):
        if wait_for(lambda: not live.ui().get("dialogs"), 4):
            return True
        live.keys("Escape", wait_ms=500)
        if wait_for(lambda: not live.ui().get("dialogs"), 3):
            return True
        live.ptr(action="click", item="Cancel", wait_ms=500)
    return not live.ui().get("dialogs")


def undo_count(live):
    return live.gui(lambda doc: doc.UndoCount)


def history_len(live):
    return len(live.c.tool("workflow_state")[0].get("history", []))


def commits(mark, op):
    return [c for c in RECORDER.commits(mark) if c["command_id"] == op]


def box(name, size=20, at=(0, 0, 0)):
    def make(live):
        mm = live.mm
        live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(size), width=mm(size), height=mm(size),
                position=[mm(at[0]), mm(at[1]), mm(at[2])])
    return make


def tree_entry(live, obj, text, wait_ms=1500):
    """Right-click *obj* in the Structure tree and click the entry *text*; returns (entry seen, click reply)."""
    for _attempt in range(6):  # the synthetic right-click sometimes brings up no menu (tree_entry_misses)
        if _attempt:
            time.sleep(1.0)
        rc = live.ptr(action="click", button="right", widget="FoamCADStructure", item=obj, wait_ms=800)
        entries = []
        for _ in range(10):  # the popup can come up well after the reply (the menu is built by every manipulator)
            entries = live.menu_entries()
            if entries or live.ui().get("dialogs"):
                break
            time.sleep(0.4)
        found = live.entry(entries, text)
        if found is None:
            ROWS.setdefault("tree_entry_misses", []).append(
                {"obj": obj, "want": text, "click": str(rc)[:400], "entries": [e.get("text") for e in entries]})
            live.keys("Escape", wait_ms=300)
            continue
        if found.get("enabled") is False:
            live.keys("Escape", wait_ms=300)
            return found, None
        out = live.ptr(action="click", item=found.get("text"), wait_ms=wait_ms)
        if not live.entry_missed(*out):
            return found, out
        # an entry that opens a modal dialog answers before its triggered signal is seen: the dialog (or task
        # panel) is the delivery; a retry would right-click into the modal and its Esc would close it
        if wait_for(lambda: bool(live.ui().get("dialogs")) or task_open(live), 3):
            return found, out
    return None, None


def mcp_replay(live, lane, label, fixture, op, params, gui_cap, ignore=()):
    use_doc(live, "M" + label)
    fixture(live)
    h0 = history_len(live)
    ok, reply = live.ex(op, **unplain(params))
    lane.check(ok, "%s: the same %s over MCP commits" % (label, op), "" if ok else str(reply)[:300])
    h1 = history_len(live)
    mcp_cap = live.gui(lambda doc: route_diff.capture_document(doc, history_steps=h1 - h0))
    result = route_diff.compare(gui_cap, mcp_cap, ignore=ignore)
    ROWS.setdefault("diffs", {})[label] = {"command_id": op, "sent": params, "summary": route_diff.summary(result)}
    lane.check(result["verdict"] == "PASS", "%s: route_diff GUI vs MCP" % label, route_diff.summary(result))
    return result


def gui_capture(live, u0):
    u1 = undo_count(live)
    return live.gui(lambda doc: route_diff.capture_document(doc, undo_steps=u1 - u0)), u1


# ---------------------------------------------------------------- tree
def task_open(live):
    return bool(live.active().get("task_dialog"))


def material_case(live, lane):
    """BUG-3251 (owner, 2026-11-20): the tree's Material entry is FoamCAD's form, which commits CAD.MATERIAL.SET
    (it was the stock Material task panel, P24-W4CELLS-003). D9, the refusal and route_diff against MCP are in
    Test/bug3251_material_panel_p24_gui_check.py; here the entry opens that form and Esc closes it unchanged."""
    fixture = box("MBox")
    use_doc(live, "GMat")
    fixture(live)
    live.esc_to_idle()
    live.tree_select("MBox")
    u0 = undo_count(live)
    found, out = tree_entry(live, "MBox", "Material")
    lane.check(found is not None and out is not None, "Material: the tree menu has Material and it runs",
               str(found))
    opened = wait_for(lambda: live.active().get("options_tool") == "SetMaterial", 5)
    live.shot("material-open")
    lane.check(opened and not task_open(live), "Material: the FoamCAD material form opens (BUG-3251)",
               live.active().get("options_tool"))
    live.keys("Escape", wait_ms=700)
    closed = wait_for(lambda: not live.active().get("options_tool"), 3)
    lane.check(closed and undo_count(live) == u0, "Material: one Esc closes the form with no undo step",
               "%s -> %s" % (u0, undo_count(live)))
    live.esc_to_idle()
    ROWS["material"] = {"form": opened, "undo": [u0, undo_count(live)]}


def make_component_case(live, lane):
    fixture = box("CBox")
    use_doc(live, "GComp")
    fixture(live)
    live.esc_to_idle()
    live.tree_select("CBox")
    u0, mark = undo_count(live), RECORDER.mark()
    found, out = tree_entry(live, "CBox", "Make Component")
    panel = live.panel()
    live.shot("component-form")
    lane.check(panel.get("tool_id") == "MakeComponent" or live.has_key("label", panel),
               "Make Component: the tree entry opens its form", str(panel.get("objectName")))
    lane.check(live.has_key("label", panel), "Make Component: the form has Label (label)")
    lane.check(live.has_key("name", panel), "Make Component: the form has Internal name (name)")
    # an empty label is refused with a reason, the form stays open
    live.set_field("label", "", then="Delete", verify=False)
    live.keys("Tab", wait_ms=300)
    live.commit("Done", wait_ms=1200)
    still = live.active().get("options_tool")
    st = json.dumps(live.ui(), default=str)
    lane.check(still and undo_count(live) == u0, "Make Component: an empty label is refused; the form stays open",
               "open=%s undo %s -> %s" % (still, u0, undo_count(live)))
    lane.note("Make Component refusal text present: %s" % ("label" in st.lower()))
    r1 = live.set_field("label", "Wheel Unit", then="Tab")
    r2 = live.set_field("name", "WheelUnit", then="Tab", group="Advanced")
    pan = live.panel()
    lane.note("Make Component typed: label %s name %s; fields %s; focus %s" % (
        str(r1)[:200], str(r2)[:200], [(f.get("field"), f.get("value")) for f in pan.get("fields") or []
                                      if f.get("field")], live.ui().get("focus")))
    live.shot("component-typed")
    live.keys("Return", wait_ms=1500)
    settle(live)
    live.esc_to_idle()
    sent = commits(mark, "CAD.COMPONENT.CREATE")
    gui_cap, u1 = gui_capture(live, u0)
    lane.note("Make Component: sent %s undo %s -> %s" % ([c["params"] for c in sent], u0, u1))
    if not lane.check(len(sent) == 1 and u1 == u0 + 1,
                      "Make Component: Enter (focus on Keep tool open after Tab) commits one undo step",
                      "%d commands, undo %s -> %s" % (len(sent), u0, u1)):
        return
    p = sent[-1]["params"]
    lane.check(p.get("label") == "Wheel Unit" and p.get("name") == "WheelUnit",
               "Make Component: label and internal name are sent as typed", str(p))
    mcp_replay(live, lane, "MakeComponent", fixture, "CAD.COMPONENT.CREATE", p, gui_cap)
    # Esc closes the form with no undo step
    use_doc(live, "GComp2")
    fixture(live)
    live.esc_to_idle()
    live.tree_select("CBox")
    u0 = undo_count(live)
    tree_entry(live, "CBox", "Make Component")
    live.keys("Escape", wait_ms=700)
    lane.check(not live.active().get("options_tool") and undo_count(live) == u0,
               "Make Component: one Esc closes the form with no undo step")


def move_top_case(live, lane):
    def fixture(live):
        box("TBox")(live)
        live.ex("CAD.GROUP.ASSIGN", group="Folder", objects=["TBox"])
    use_doc(live, "GTop")
    fixture(live)
    live.esc_to_idle()
    live.tree_select("TBox")
    u0, mark = undo_count(live), RECORDER.mark()
    found, out = tree_entry(live, "TBox", "Move to Top Level")
    lane.check(found is not None and found.get("enabled") is not False,
               "Move to Top Level: the entry is offered for a body in a folder", str(found))
    wait_for(lambda: commits(mark, "CAD.GROUP.ASSIGN"), 10)
    time.sleep(1.0)
    live.esc_to_idle()
    sent = commits(mark, "CAD.GROUP.ASSIGN")
    gui_cap, u1 = gui_capture(live, u0)
    top = live.gui(lambda doc: [g.Name for g in doc.getObject("TBox").InList])
    lane.note("Move to Top Level: sent %s undo %s -> %s parents %s" % ([c["params"] for c in sent], u0, u1, top))
    lane.check(len(sent) == 1 and u1 == u0 + 1 and not any(n.startswith("Folder") for n in top),
               "Move to Top Level: one undo step; the body leaves its folder", "%s %s" % (u1 - u0, top))
    if sent:
        mcp_replay(live, lane, "MoveToTopLevel", fixture, "CAD.GROUP.ASSIGN", sent[-1]["params"], gui_cap)
    # a body already at the top: the entry is there but disabled
    live.esc_to_idle()
    use_doc(live, "GTop2")
    box("UBox")(live)
    live.tree_select("UBox")
    found, _ = tree_entry(live, "UBox", "Move to Top Level")
    lane.check(found is None or found.get("enabled") is False,
               "Move to Top Level: not offered (disabled) for a top-level body", str(found))
    live.keys("Escape", wait_ms=300)


def insert_case(live, lane):
    fixture = box("IBox")
    dialog = "FoamCADInsertAtBar"

    def fields():
        v = live.c.tool("ui_state", panel=dialog)[0]
        p = v.get("panel") or v
        return {f.get("objectName"): f for f in p.get("fields") or []}

    use_doc(live, "GIns")
    fixture(live)
    live.esc_to_idle()
    live.tree_select("IBox")
    u0, mark = undo_count(live), RECORDER.mark()
    found, out = tree_entry(live, "IBox", "Insert Feature Here...", wait_ms=2500)
    lane.note("Insert (tree): entry %s click %s dialogs %s" % (found, str(out)[:400], live.ui().get("dialogs")))
    wait_for(lambda: "FoamCADInsert_params" in fields(), 6)
    f = fields()
    live.shot("insert-tree")
    if not lane.check("FoamCADInsert_params" in f, "Insert (tree): Insert Feature Here... opens the dialog",
                      list(f)[:12]):
        close_dialogs(live)
        return
    for key in ("FoamCADInsert_operation", "FoamCADInsert_after", "FoamCADInsert_on_failure"):
        lane.check(key in f, "Insert (tree): the dialog has %s" % key)
    lane.note("Insert (tree): after=%s operation=%s" % ((f.get("FoamCADInsert_after") or {}).get("value"),
                                                       (f.get("FoamCADInsert_operation") or {}).get("value")))
    live.c.tool("input_keys", widget="FoamCADInsert_params", keys=["Ctrl+A"])
    live.typ('{"edges": [1], "distance": "2 mm"', widget="FoamCADInsert_params", wait_ms=200)
    live.ptr(action="click", widget=dialog, item="OK", wait_ms=800)
    reason = (live.c.tool("input_probe", widget="FoamCADInsert_reason")[0].get("widget") or {})
    lane.check(bool(fields()) and "not valid JSON" in str(reason.get("text")),
               "Insert (tree): a bad JSON line is refused with the reason; the dialog stays open", reason)
    live.c.tool("input_keys", widget="FoamCADInsert_params", keys=["Ctrl+A"])
    live.typ('{"edges": [1], "distance": "2 mm"}', widget="FoamCADInsert_params", wait_ms=200)
    live.ptr(action="click", widget=dialog, item="OK", wait_ms=3000)
    lane.check(not fields().get("FoamCADInsert_params"), "Insert (tree): a good line closes the dialog")
    wait_for(lambda: commits(mark, "CAD.HISTORY.INSERT"), 15)
    time.sleep(1.0)
    live.esc_to_idle()
    sent = commits(mark, "CAD.HISTORY.INSERT")
    gui_cap, u1 = gui_capture(live, u0)
    lane.check(len(sent) == 1 and u1 == u0 + 1, "Insert (tree): one undo step", "%d %s -> %s" % (len(sent), u0, u1))
    if sent:
        mcp_replay(live, lane, "InsertTree", fixture, "CAD.HISTORY.INSERT", sent[-1]["params"], gui_cap)


def properties_case(live, lane):
    use_doc(live, "GProps")
    box("PBox")(live)
    live.esc_to_idle()
    live.tree_select("PBox")

    def model_dock(doc):
        import FoamGui
        from PySide6 import QtWidgets
        # the Model dock is kept hidden (M7 D-B074-6); the property editor has its own dock (BUG-5076)
        d = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADProperties")
        if d is None:
            return None
        names = []
        for tv in d.findChildren(QtWidgets.QTreeView):
            m = _qt_live.view_model(tv)
            if m is None or not tv.isVisible():
                continue
            for i in range(m.rowCount()):
                ix = m.index(i, 0)
                for j in range(m.rowCount(ix)):
                    names.append(str(m.data(m.index(j, 0, ix))))
        return {"visible": d.isVisible(), "names": names}

    before = live.gui(model_dock)
    u0 = undo_count(live)
    found, out = tree_entry(live, "PBox", "Properties")
    wait_for(lambda: (live.gui(model_dock) or {}).get("visible"), 5)
    after = live.gui(model_dock) or {}
    live.shot("properties")
    lane.note("Properties: before %s after %s" % (before and before.get("visible"), str(after)[:300]))
    lane.check(after.get("visible"), "Properties: the property view is shown")
    lane.check({"Length", "Width", "Height"} <= set(after.get("names") or []),
               "Properties: it lists the selected box's Length / Width / Height", str(after.get("names"))[:200])
    lane.check(undo_count(live) == u0, "Properties: no undo step")
    tree_entry(live, "PBox", "Properties")
    time.sleep(0.6)
    again = live.gui(model_dock) or {}
    lane.check(again.get("visible"), "Properties: chosen again, the property view stays")
    ROWS["properties"] = {"before": before, "after": after, "again": again}
    live.gui(lambda doc: __import__("Gui.ribbon", fromlist=["x"])._toggle_property_view())  # off for the next cases



# ---------------------------------------------------------------- minibar
def show_bar(live):
    """Populate and show the mini-toolbar for the current selection at a fixed place in the window (it follows
    the real OS cursor, which the input tools do not move); its buttons are then clicked with the input tools."""
    time.sleep(0.6)  # the selection observer's own show (160 ms, at the real cursor) runs and hides it first

    def show(doc):
        import FoamGui
        from PySide6 import QtCore, QtWidgets
        from Gui import minibar
        win = FoamGui.getMainWindow()
        tb = win.findChild(QtWidgets.QToolBar, minibar.TOOLBAR_NAME)
        for name in ("_foamcad_show_timer", "_foamcad_context_timer"):  # both follow the real OS cursor
            timer = getattr(tb, name, None)
            if timer is not None:
                timer.stop()
        entries = FoamGui.Selection.getSelectionEx()
        acts = minibar.actions_for_entries(entries, minibar._active_workflow())
        from Gui.commands import planar_face_pick
        if len(entries) == 1 and len(minibar.selection_kinds(entries)) == 1 and planar_face_pick(entries) is not None:
            acts = (("Draw", "FoamCAD_CreateSketch", "sketch"),) + acts  # as show_at_cursor does
        tb._foamcad_populate(acts)
        tb.move(win.mapToGlobal(QtCore.QPoint(700, 320)))
        tb.show()
        tb.raise_()
        return [a[0] for a in acts]
    return live.gui(show)


def bar_click(live, label, acts):
    if label in acts[:3]:
        out = live.ptr(action="click", widget="FoamCADMiniBar", item=label, wait_ms=1500)
        ROWS.setdefault("bar_clicks", []).append({"label": label, "click": str(out)[:500]})
        return out
    menus, out = [], None
    for _attempt in range(4):  # the More button's menu can open after the click reply, and closes with another window
        more = live.ptr(action="click", widget="FoamCADMiniBar", item="More", wait_ms=600)
        if not wait_for(lambda: bool(live.menu_entries()), 2):
            continue
        menus = [[e.get("text") for e in m.get("entries") or []] for m in live.ui().get("menus") or []]
        out = live.ptr(action="click", item=label, wait_ms=1500)
        if not live.entry_missed(*out):
            break
    ROWS.setdefault("bar_clicks", []).append({"label": label, "more": str(more)[:300], "menus": menus,
                                              "click": str(out)[:500]})
    return out


def top_face_and_edge(live, name):
    def pick(doc):
        shape = doc.getObject(name).Shape
        faces = shape.Faces
        top = max(range(1, len(faces) + 1), key=lambda i: faces[i - 1].CenterOfMass.z)
        edge = next(i for i, e in enumerate(shape.Edges, 1) if any(e.isSame(x) for x in shape.Faces[top - 1].Edges))
        return top, edge
    return live.gui(pick)


def minibar_edit(live, lane, label, fixture, sub, field, value, ops):
    use_doc(live, "GBar" + label)
    fixture(live)
    live.esc_to_idle()
    live.select(sub)
    acts = show_bar(live)
    lane.check(label in acts, "Minibar %s: offered for %s" % (label, sub), acts)
    u0, mark = undo_count(live), RECORDER.mark()
    bar_click(live, label, acts)
    keys = [k for k in field if live.has_key(k)]
    lane.note("Minibar %s: panel %s fields %s" % (label, live.panel().get("tool_id"), sorted(live.field_keys())[:20]))
    if not lane.check(bool(keys), "Minibar %s: the tool opens with a %s field" % (label, "/".join(field))):
        live.esc_to_idle()
        return
    live.set_field(keys[0], value, then="Tab")
    live.commit("Done", wait_ms=3000)
    settle(live)
    live.esc_to_idle()
    sent = [c for c in RECORDER.commits(mark) if c["command_id"] in ops]
    gui_cap, u1 = gui_capture(live, u0)
    lane.note("Minibar %s: sent %s undo %s -> %s" % (label, [(c["command_id"], c["params"]) for c in sent], u0, u1))
    if not lane.check(len(sent) == 1 and u1 == u0 + 1, "Minibar %s: Done commits one undo step" % label,
                      "%d %s -> %s" % (len(sent), u0, u1)):
        return
    typed = float(value.split()[0])
    shown = json.dumps(sent[-1]["params"])
    lane.check(str(typed) in shown or str(int(typed)) in shown, "Minibar %s: the typed %s is what is sent" % (
        label, value), shown[:300])
    mcp_replay(live, lane, "Bar" + label, fixture, sent[-1]["command_id"], sent[-1]["params"], gui_cap)


def minibar_pull(live, lane):
    minibar_edit(live, lane, "Pull", box("PB"), "PB.Face6", ("distance",), "5 mm", ("DIRECT.PULL.PLANAR",))


def minibar_offset(live, lane):
    minibar_edit(live, lane, "Offset", box("OB"), "OB.Face6", ("distance",), "3 mm", ("DIRECT.OFFSET.FACE",))


def minibar_round(live, lane):
    minibar_edit(live, lane, "Round", box("RB"), "RB.Edge1", ("radius", "distance"), "2 mm",
                 ("DIRECT.PULL.EDGE_ROUND", "DIRECT.PULL.PLANAR", "CAD.FILLET", "DIRECT.FILL.ROUND"))


def minibar_combine(live, lane):
    def fixture(live):
        box("A")(live)
        box("B", at=(10, 10, 0))(live)
    use_doc(live, "GBarCombine")
    fixture(live)
    live.esc_to_idle()
    live.select("A", "B")
    acts = show_bar(live)
    lane.check("Combine" in acts, "Minibar Combine: offered for two bodies", acts)
    u0, mark = undo_count(live), RECORDER.mark()
    bar_click(live, "Combine", acts)
    if live.panel().get("fields"):
        live.commit("Done", wait_ms=3000)
    settle(live)
    live.esc_to_idle()
    sent = [c for c in RECORDER.commits(mark) if c["command_id"].startswith("DIRECT.COMBINE")]
    gui_cap, u1 = gui_capture(live, u0)
    lane.note("Minibar Combine: sent %s undo %s -> %s" % ([(c["command_id"], c["params"]) for c in sent], u0, u1))
    if lane.check(len(sent) == 1 and u1 == u0 + 1, "Minibar Combine: one undo step", "%d %s -> %s" % (
            len(sent), u0, u1)):
        mcp_replay(live, lane, "BarCombine", fixture, sent[-1]["command_id"], sent[-1]["params"], gui_cap)


def rounded_box(live):
    """A box with its four vertical edges rounded: the top face's boundary is one tangent loop of 4 lines and
    4 arcs, and the side faces with the rounds are one tangent chain."""
    box("TB")(live)
    edges = live.gui(lambda doc: [i for i, e in enumerate(doc.getObject("TB").Shape.Edges, 1)
                                  if abs(e.Vertexes[0].Point.z - e.Vertexes[-1].Point.z) > 1e-6])
    ok, v = live.ex("CAD.FILLET", base="TB", edges=edges, radius=live.mm(3), name="Round")
    assert ok, v


def gui_selection(live):
    def sel(doc):
        import FoamGui
        return sorted(s for e in FoamGui.Selection.getSelectionEx() for s in e.SubElementNames)
    return live.gui(sel)


def minibar_tangent_face(live, lane):
    use_doc(live, "GBarTanF")
    rounded_box(live)
    # a side face: it and the rounds either side of it run round the body as one tangent chain
    def side(doc):
        faces = doc.getObject("Round").Shape.Faces
        return max(range(1, len(faces) + 1), key=lambda i: faces[i - 1].CenterOfMass.x)
    top = live.gui(side)
    live.esc_to_idle()
    live.select("Round.Face%d" % top)
    acts = show_bar(live)
    lane.check("Tangent" in acts, "Minibar Tangent (face): offered", acts)
    u0, mark = undo_count(live), RECORDER.mark()
    bar_click(live, "Tangent", acts)
    wait_for(lambda: len(gui_selection(live)) > 1, 15)
    got = gui_selection(live)
    sent = [c for c in RECORDER.since(mark, via="command") if c["command_id"] == "DIRECT.SELECT"]
    lane.note("Minibar Tangent (face): sent %s selection %s" % ([c["params"] for c in sent], got))
    lane.check(undo_count(live) == u0, "Minibar Tangent (face): selection only, no undo step")
    ok, reply = live.ex("DIRECT.SELECT", target="Round", seed=top, intent="tangent_chain")
    faces = []
    for a in (reply or {}).get("artifacts") or []:
        faces = (a.get("payload") or {}).get("faces") or faces
    lane.note("Minibar Tangent (face): MCP DIRECT.SELECT faces %s" % faces)
    lane.check(ok and len(got) > 1 and sorted(faces) == got,
               "Minibar Tangent (face): the selection is the tangent chain DIRECT.SELECT reports over MCP",
               "%s vs %s" % (got, sorted(faces)))
    ROWS["tangent_face"] = {"gui": got, "mcp": faces}
    live.esc_to_idle()


def minibar_tangent_edge(live, lane):
    use_doc(live, "GBarTanE")
    rounded_box(live)

    def chain_edge(doc):
        from foamcad.cad.fillet_suite import tangent_chain
        shape = doc.getObject("Round").Shape
        top = max(shape.Faces, key=lambda f: f.CenterOfMass.z)
        loop = [i for i, e in enumerate(shape.Edges, 1) if any(e.isSame(x) for x in top.Edges)]
        best = next(i for i in loop if shape.Edges[i - 1].Curve.__class__.__name__ == "Line")
        return best, sorted(loop), sorted(tangent_chain(shape, [best]))
    seed, chain, kernel = live.gui(chain_edge)
    lane.note("Minibar Tangent (edge): top loop %s, fillet_suite.tangent_chain %s" % (chain, kernel))
    live.esc_to_idle()
    live.select("Round.Edge%d" % seed)
    acts = show_bar(live)
    lane.check("Tangent" in acts, "Minibar Tangent (edge): offered", acts)
    u0 = undo_count(live)
    bar_click(live, "Tangent", acts)
    wait_for(lambda: len(gui_selection(live)) > 1, 10)
    got = gui_selection(live)
    want = sorted("Edge%d" % i for i in chain)
    lane.note("Minibar Tangent (edge): seed Edge%d selection %s tangent chain %s" % (seed, got, want))
    lane.check(len(want) > 1 and got == want,
               "Minibar Tangent (edge): the selection grows to the tangent edge chain", "%s vs %s" % (got, want))
    lane.check(undo_count(live) == u0, "Minibar Tangent (edge): selection only, no undo step")
    ROWS["tangent_edge"] = {"seed": seed, "gui": got, "chain": want}
    live.esc_to_idle()


def minibar_measure(live, lane, sub, quantity, expect):
    tag = "MeasureFace" if "Face" in sub else "MeasureEdge"
    use_doc(live, "GBar" + tag)
    box("MB")(live)
    live.esc_to_idle()
    live.select(sub)
    acts = show_bar(live)
    lane.check("Measure" in acts, "Minibar %s: offered" % tag, acts)
    u0, mark = undo_count(live), RECORDER.mark()
    bar_click(live, "Measure", acts)
    lane.check(live.active().get("options_tool") == "Measure", "Minibar %s: the Measure tool opens" % tag,
               live.active())
    live.commit("Done", wait_ms=2500)
    time.sleep(1.0)
    live.esc_to_idle()
    sent = [c for c in RECORDER.since(mark, via="command") if c["command_id"] == "CAD.MEASURE"]
    lane.note("Minibar %s: sent %s" % (tag, [c["params"] for c in sent]))
    lane.check(bool(sent) and sub.split(".")[1] in json.dumps(sent[-1]["params"]),
               "Minibar %s: Done measures the picked %s" % (tag, sub), str(sent[-1]["params"] if sent else None))
    lane.check(undo_count(live) == u0, "Minibar %s: no undo step" % tag)
    if not sent:
        return
    ok, reply = live.ex("CAD.MEASURE", **unplain(sent[-1]["params"]))
    text = json.dumps(reply, default=str)
    lane.note("Minibar %s: MCP reply %s" % (tag, text[:500]))
    lane.check(ok and expect in text, "Minibar %s: the same CAD.MEASURE over MCP reports %s %s" % (
        tag, quantity, expect), text[:300])


def minibar_measure_face(live, lane):
    minibar_measure(live, lane, "MB.Face6", "area", "400")


def minibar_measure_edge(live, lane):
    minibar_measure(live, lane, "MB.Edge1", "length", "20")



# ---------------------------------------------------------------- viewport menu
VP_MENU = "FoamCADViewportMenu"
VP_SKIP = ("Use the standard view menu",)  # switches the right button to the stock menu for the session
VP_ONLY = [x for x in os.environ.get("P24_VP_ONLY", "").split(",") if x]  # debugging: trigger only these leaves


def vp_fixture(live):
    box("A")(live)
    box("B", at=(40, 0, 0))(live)


def vp_snapshot(doc):
    import FoamGui
    gd = FoamGui.getDocument(doc.Name)
    view = gd.activeView() if gd else None
    cam = ""
    try:
        cam = view.getCamera() if view is not None else ""
    except Exception:  # noqa: BLE001 - a non-3D view
        pass
    vis = {}
    for o in doc.Objects:
        try:
            vis[o.Name] = bool(o.ViewObject.Visibility) if o.ViewObject else None
            vis[o.Name + ":color"] = str(getattr(o.ViewObject, "ShapeAppearance", ""))
            vis[o.Name + ":faces"] = str(getattr(o.ViewObject, "DiffuseColor", ""))
        except Exception:  # noqa: BLE001
            pass
    style = ""
    try:
        style = view.getViewer().getOverrideMode() if view is not None else ""
    except Exception:  # noqa: BLE001
        pass
    from Gui import notices
    newest = notices.NOTICES.items[-1] if notices.NOTICES.items else None
    return {"notice": (newest.stamp, newest.count, newest.level, newest.text) if newest else None,
            "sel": sorted("%s.%s" % (e.ObjectName, s) for e in FoamGui.Selection.getSelectionEx(doc.Name)
                          for s in (e.SubElementNames or ("",))),
            "vis": vis, "cam": cam, "undo": doc.UndoCount, "objects": sorted(o.Name for o in doc.Objects),
            "style": style, "active_doc": FoamGui.activeDocument().Document.Name if FoamGui.activeDocument() else ""}


def vp_zoom_out(doc):  # not in: that moved the point of the right click out of a smaller picture
    import FoamGui
    view = FoamGui.getDocument(doc.Name).activeView()
    for _ in range(2):
        view.zoomOut()


def vp_docks(live, ui=None):
    """The visible docks and the options panel: a leaf that opens a panel shows there."""
    ui = ui or live.ui()
    return (sorted(d.get("objectName") or d.get("title") or "" for d in ui.get("docks") or []
                   if d.get("visible", True)), str(ui.get("panel"))[:200])


def vp_close_panels(doc):
    """Close the panels an earlier scope's leaf left open (Regions list, Section view): the same leaf, chosen with
    its panel already there, has nothing to show."""
    import FoamGui
    from PySide6 import QtWidgets
    shown = {d.objectName(): d for d in FoamGui.getMainWindow().findChildren(QtWidgets.QDockWidget) if d.isVisible()}
    base = ROWS.setdefault("vp_base_docks", sorted(shown))
    for name in set(shown) - set(base):
        shown[name].close()


def vp_expected(doc):
    """The rows viewport_menu builds for the live selection (what the popup should show), as labels by level."""
    import FoamGui
    from Gui import viewport_menu as vm
    sel = vm.picks_from_entries(FoamGui.Selection.getSelectionEx("", 0))
    scope = vm.scope_of(sel) if sel else "Empty"
    rows = vm.menu_model(sel, scope, vm.runtime_state(sel, 0))

    def tree(rows):
        return [[r.label, tree(r.children)] for r in rows if r.key != "-"]
    return {"scope": scope, "rows": tree(rows)}


def vp_select(live, select):
    if select:
        live.select(*select)
    else:
        live.gui(lambda doc: __import__("FoamGui").Selection.clearSelection())


def vp_open(live, select, point, keep=False):
    """Set the selection (unless *keep*), right-click *point* and return the top-level entries of the FoamCAD
    viewport menu. Nothing may run on the GUI thread while it is open: that closes the popup."""
    for _attempt in range(4):
        if live.menu_entries():
            live.keys("Escape", wait_ms=200)
        if not keep or _attempt:
            vp_select(live, select)
        live.ptr(action="click", point=point, button="right", wait_ms=900)
        menus = live.ui().get("menus") or []
        top = next((m for m in menus if m.get("objectName") == VP_MENU), None)
        if top and top.get("entries"):
            return top["entries"]
    return []


def vp_submenu(live, label):
    """Open submenu *label* of the open viewport menu; return its entries."""
    entries, menus = [], []
    for _attempt in range(2):
        out = live.ptr(action="click", item=label, wait_ms=700)
        for _ in range(5):  # a submenu can fill on aboutToShow, after the click reply
            menus = live.ui().get("menus") or []
            subs = [m for m in menus if m.get("objectName") != VP_MENU]
            entries = next((m.get("entries") or m.get("actions") for m in reversed(subs)
                            if m.get("entries") or m.get("actions")), None) or []
            if entries:
                return entries
            time.sleep(0.4)
    ROWS.setdefault("vp_submenu_misses", []).append(
        {"label": label, "click": str(out)[:600],
         "menus": [(m.get("objectName"), m.get("title"), len(m.get("entries") or m.get("actions") or []))
                   for m in menus]})
    return entries


def vp_close(live):
    for _ in range(4):
        if not live.menu_entries():
            return
        live.keys("Escape", wait_ms=300)


def vp_scope(live, lane, tag, select, point, want_scope):
    use_doc(live, "GVp" + tag)
    vp_fixture(live)
    live.esc_to_idle()
    vp_select(live, select)
    expected = live.gui(vp_expected)  # before the popup: a GUI-thread call closes it
    entries = vp_open(live, select, point, keep=True)
    lane.check(bool(entries), "Viewport menu (%s): right-click opens the FoamCAD menu" % tag)
    if not entries:
        return
    lane.check(expected["scope"] == want_scope, "Viewport menu (%s): scope %s" % (tag, want_scope), expected["scope"])
    shown, disabled = {}, set()
    for e in entries:
        shown[e["text"]] = None
        if e.get("enabled") is False:
            disabled.add(e["text"])
        if e.get("submenu") and e["text"] != "Select through":
            for _attempt in range(3):  # BUG-3071: the menu can close under the read; open it again
                kids = vp_submenu(live, e["text"])
                vp_close(live)
                vp_open(live, select, point)
                if kids:
                    break
            shown[e["text"]] = [s["text"] for s in kids]
            disabled.update(s["text"] for s in kids if s.get("enabled") is False)
    vp_close(live)
    exp = {label: ([c[0] for c in kids] if kids else None) for label, kids in expected["rows"]}
    exp_top = [label for label in exp if label != "Select through"]
    top = [t for t in shown if t != "Select through"]
    tail = ("Pointer help…", "Use the standard view menu")  # gestures.show_viewport_context_menu adds them last
    titles = [t for t in top if t not in exp_top and t not in tail]
    lane.note("Viewport menu (%s): popup %s" % (tag, json.dumps(shown)))
    lane.note("Viewport menu (%s): model %s" % (tag, json.dumps(exp)))
    leaves = sum(len(v) if v else 1 for v in shown.values())
    lane.note("Viewport menu (%s): %d top rows, %d entries with submenus" % (tag, len(shown), leaves))
    lane.check(not [t for t in exp_top if t not in top] and len(titles) <= 1,
               "Viewport menu (%s): the popup shows every row viewport_menu builds (title row aside)" % tag,
               "missing %s extra %s" % ([t for t in exp_top if t not in top], titles))
    sub_gap = {k: (v, exp.get(k)) for k, v in shown.items() if v is not None and k in exp and v != exp.get(k)}
    lane.check(not sub_gap, "Viewport menu (%s): every submenu lists the rows the model gives it" % tag, sub_gap)
    ROWS.setdefault("vpmenu", {})[tag] = {"shown": shown, "model": exp, "leaves": leaves}
    # trigger every leaf once, from a freshly opened menu each time
    results = []
    for parent, kids in list(shown.items()):
        for leaf in (kids if kids else [None]):
            label = leaf or parent
            if label in VP_SKIP or parent == "Select through" or parent in titles or label in disabled:
                continue
            if VP_ONLY and label not in VP_ONLY:
                continue
            results.append(vp_trigger(live, lane, tag, select, point, parent if leaf else None, label))
    ROWS["vpmenu"][tag]["triggered"] = results
    ROWS["vpmenu"][tag]["disabled"] = sorted(disabled)
    lane.note("Viewport menu (%s): disabled (title or not applicable) %s" % (tag, sorted(disabled)))
    dead = [r["label"] for r in results if not r["effect"]]
    missed = [r["label"] for r in results if not r["delivered"]]
    lane.note("Viewport menu (%s): triggered %d leaves; no visible effect: %s; not delivered: %s" % (
        tag, len(results), dead, missed))
    lane.check(not missed, "Viewport menu (%s): every leaf is reachable and clicks (submenus included)" % tag, missed)
    lane.check(not dead, "Viewport menu (%s): every leaf does something visible" % tag, dead)
    stuck = [(r["label"], r["esc"]) for r in results if r["dialogs"] and (not r["esc"].get("esc_closed")
                                                                         or r["esc"].get("left_open"))]
    lane.check(not stuck, "Viewport menu (%s): a dialog an entry opens closes with one Esc" % tag, stuck)
    behind = [r["label"] for r in results if "esc_after_activate" in r["esc"]]
    if behind:
        lane.note("Viewport menu (%s): FoamCAD was not the foreground app when %s opened (BUG-3071); the dialog "
                  "was activated as a user click would before its one Esc" % (tag, behind))
    # let the last leaf's deferred frames run out before the MCP replay opens new documents: with no pause the
    # face/edge/two scopes crashed at that point (P24-W4CELLS-011, routed with dumps; the crash is not hidden)
    time.sleep(3)
    live.esc_to_idle()
    for r in [r for r in results if r.get("cancelled_sketch")]:
        lane.check(r["undo"] == 0 and not set(r["changed"]) & {"vis", "objects"},
                   "Viewport menu (%s) %s: left with nothing drawn, no sketch and no undo step stay (BUG-3256)" % (
                       tag, r["label"]), r["undo"])
    for r in [r for r in results if r["commits"] and not r.get("cancelled_sketch")]:
        model = [c for c in r["commits"] if not c[0].startswith("DIRECT.SELECT")]  # selection only: no undo step
        if model and r["undo"] == 0 and not set(r["changed"]) & {"vis", "objects"}:
            # nothing changed: a no-op (Show on a shown body) or a refusal; the same op over MCP must agree
            ok, reply = vp_mcp_outcome(live, model[-1])
            with open(str(live.folder / "vp_outcomes.jsonl"), "a", encoding="utf-8") as out:  # survives a crash
                out.write(json.dumps(dict(scope=tag, label=r["label"], ok=bool(ok),
                                          modified=bool(reply.get("modified")) if isinstance(reply, dict) else None)) + "\n")
            lane.note("Viewport menu (%s) %s: GUI made no change; MCP %s %s" % (tag, r["label"], ok, str(reply)[:300]))
            lane.check(not ok or not (reply or {}).get("modified"),
                       "Viewport menu (%s) %s: no change in the GUI, none over MCP either" % (tag, r["label"]))
            continue
        lane.check(r["undo"] == len(model), "Viewport menu (%s) %s: %d model command(s), %d undo step(s)" % (
            tag, r["label"], len(model), r["undo"]), r["commits"])
    return results


def vp_activate(name):
    for w in _qt_live.top_level_widgets():
        if w.isVisible() and (w.objectName() == name or w.windowTitle() == name):
            w.raise_()
            w.activateWindow()
            w.setFocus()


def vp_close_dialogs():
    from PySide import QtWidgets
    for w in _qt_live.top_level_widgets():
        if w.isVisible() and isinstance(w, QtWidgets.QDialog):
            w.reject()


_MCP_DOCS = [0]


def vp_mcp_outcome(live, commit):
    """Run one GUI commit over MCP on the MCP fixture; returns (ok, reply). Only GUI no-ops come here, so one
    fixture serves them all; a commit that changes it fails its own check."""
    # one document, made once and left open: closing a just-made document while its first deferred frame was
    # pending crashed the GUI (P24-W4CELLS-011, Coin SoRenderManager::getViewportRegion); routed, not hidden:
    # see proposed_rows.csv and W4/CELLS/crash
    if not _MCP_DOCS[0]:
        _MCP_DOCS[0] = 1
        _MCP_DOCS.append(use_doc(live, "GVpMcp"))
        _MCP_DOCS.append(live.made)
        vp_fixture(live)
        time.sleep(2)
    live.made = _MCP_DOCS[2]
    live.c.tool("session_attach", session_id=live.made["session_id"])
    ok, reply = live.ex(commit[0], **unplain(commit[1]))
    return ok, reply if isinstance(reply, dict) else {"reply": str(reply)[:300]}


def vp_trigger(live, lane, tag, select, point, parent, label):
    with open(live.folder / "vp_progress.txt", "a", encoding="utf-8") as progress:  # survives a crash
        progress.write("%s %s | %s > %s\n" % (time.strftime("%H:%M:%S"), tag, parent, label))
    use_doc(live, "GVp%s%d" % (tag, abs(hash(label)) % 1000))
    vp_fixture(live)
    live.esc_to_idle()
    vp_select(live, select)
    if label in ("Fit all", "Fit selection"):  # move the camera off the fit first, or fitting changes nothing
        live.gui(vp_zoom_out)
    if parent == "Display style":  # start from another style, or picking the current one changes nothing
        live.gui(lambda doc: __import__("FoamGui").getDocument(doc.Name).activeView().getViewer().setOverrideMode(
            "Shaded" if label == "Points" else "Points"))
    live.gui(vp_close_panels)
    before = live.gui(vp_snapshot)
    u0, mark = undo_count(live), RECORDER.mark()
    docks0 = vp_docks(live)
    for attempt in range(3):  # BUG-3071: a menu closes when another window comes to the front; open it again
        vp_open(live, select, point, keep=not attempt)
        if parent:
            vp_submenu(live, parent)
        out = live.ptr(action="click", item=label, wait_ms=1200)
        delivered = not live.entry_missed(*out) or bool(live.ui().get("dialogs"))
        click = str(out)[:600]
        if delivered:
            break
        vp_close(live)
    time.sleep(0.6)
    ui = live.ui()
    act = live.active()
    dialogs = [d.get("objectName") or d.get("title") for d in ui.get("dialogs") or []]
    tool = act.get("options_tool")
    task = act.get("task_dialog")
    menus = [m.get("objectName") for m in ui.get("menus") or []]
    vp_docks_seen = vp_docks(live, ui)
    esc = {}
    if dialogs:  # D9: one Esc closes what the entry opened
        esc["focus"] = str(ui.get("focus"))[:200]
        esc["active"] = ui.get("active_window")  # ui_state, not live.gui: a modal dialog's loop blocks live.gui
        modal = any(d.get("modal") for d in ui.get("dialogs") or [])
        live.keys("Escape", wait_ms=500)
        esc["esc_closed"] = wait_for(lambda: not live.ui().get("dialogs"), 3)
        if not esc["esc_closed"] and esc["active"] is None and not modal:
            # FoamCAD was not the foreground app (another window in front, BUG-3071), so Windows refused the
            # dialog's activation and the key went to the main window; a user who just clicked the menu has
            # FoamCAD in front. Activate the dialog as that click would, then one Esc again.
            live.gui(lambda doc, name=dialogs[0]: vp_activate(name))
            live.keys("Escape", wait_ms=500)
            esc["esc_after_activate"] = wait_for(lambda: not live.ui().get("dialogs"), 3)
            esc["esc_closed"] = esc["esc_after_activate"]
        if not esc["esc_closed"]:
            esc["cancel"] = str(live.ptr(action="click", widget=dialogs[0], item="Cancel", wait_ms=500))[:300]
            esc["cancel_closed"] = wait_for(lambda: not live.ui().get("dialogs"), 3)
    close_dialogs(live)
    esc["left_open"] = [d.get("objectName") or d.get("title") for d in live.ui().get("dialogs") or []]
    if esc["left_open"] and not any(d.get("modal") for d in live.ui().get("dialogs") or []):
        live.gui(lambda doc: vp_close_dialogs())  # recorded above; the next leaf starts clean
    if task:
        live.ptr(action="click", widget="Tasks", item="Close", wait_ms=600)
        live.ptr(action="click", widget="Tasks", item="Cancel", wait_ms=600)
    settle(live, 10)
    after = live.gui(vp_snapshot)
    calls = RECORDER.since(mark, via="command")
    sent = [c for c in RECORDER.commits(mark)]
    gui_cap, u1 = gui_capture(live, u0)
    changed = [k for k in ("sel", "vis", "cam", "objects", "style", "active_doc", "notice") if before[k] != after[k]]
    docks1 = vp_docks_seen
    if docks1 != docks0:
        changed.append("docks")
    effect = bool(changed or calls or dialogs or tool or task or (u1 != u0) or menus)
    r = {"label": label, "parent": parent, "delivered": delivered, "effect": effect, "changed": changed,
         "dialogs": dialogs, "tool": tool, "task": bool(task), "menus": menus,
         "calls": [c["command_id"] for c in calls], "commits": [(c["command_id"], c["params"]) for c in sent],
         "undo": u1 - u0, "click": "" if delivered else click, "esc": esc,
         "notice": after["notice"][2:] if "notice" in changed else None}
    live.esc_to_idle()
    vp_close(live)
    doc = live.made["document"]
    if sent and sent[-1]["command_id"] in ("CAD.SKETCH.DISCARD_EMPTY", "DOC.HISTORY.UNDO"):  # undone since BUG-3256
        r["cancelled_sketch"] = True  # entered and left a drawing: the empty sketch is discarded, nothing to replay
    elif sent and u1 == u0 + len(sent):
        name = "Vp%s_%s" % (tag, "".join(ch for ch in label if ch.isalnum()))
        replay = mcp_replay(live, lane, name, vp_fixture, sent[-1]["command_id"], sent[-1]["params"], gui_cap)
        r["mcp"] = {"verdict": replay["verdict"], "summary": route_diff.summary(replay)[:300]}
        live.c.tool("document_close", document=live.made["document"], discard_unsaved=True)
    live.c.tool("document_close", document=doc, discard_unsaved=True)
    with open(live.folder / "vp_rows.jsonl", "a", encoding="utf-8") as rows:  # survives a crash (P24-W4CELLS-011)
        rows.write(json.dumps(dict(r, scope=tag), default=str) + "\n")
    return r


def vpmenu_face(live, lane):
    vp_scope(live, lane, "face", ("A.Face6",), [10, 10, 20], "Face")


def vpmenu_two_bodies(live, lane):
    vp_scope(live, lane, "two_bodies", ("A", "B"), [10, 10, 20], "Body")


def vpmenu_edge(live, lane):
    def edge(_doc):
        import Part
        b = Part.makeBox(20, 20, 20)
        return next(i for i, e in enumerate(b.Edges, 1) if (e.CenterOfMass - App.Vector(0, 10, 20)).Length < 1e-6)
    i = live.gui(edge)
    # just outside the silhouette edge (the x=0 face is hidden in the isometric view): right on the line the
    # right-click picked the top face in some runs (r4..r6, s1) and the menu was a face's (P24-W4CELLS-012)
    vp_scope(live, lane, "edge", ("A.Edge%d" % i,), [-0.2, 10, 20.2], "Edge")


def vpmenu_empty(live, lane):
    vp_scope(live, lane, "empty", (), [24, 70], "Empty")


def crash_repro(live, lane):
    """P24-W4CELLS-011 repro: a viewport-menu entry, Esc, close the document, then a new document with a body.
    Control first (Isometric), then Pointer help... (the entry every crash followed); frame_log.txt and
    vp_progress.txt name the step a crash happened in."""
    for leaf in ("Isometric", "Isometric", "Pointer help…", "Pointer help…", "Pointer help…"):
        with open(live.folder / "vp_progress.txt", "a", encoding="utf-8") as progress:
            progress.write("%s repro | %s\n" % (time.strftime("%H:%M:%S"), leaf))
        use_doc(live, "GCr%d" % (abs(hash((leaf, time.monotonic()))) % 100000))
        vp_fixture(live)
        live.esc_to_idle()
        vp_open(live, (), [24, 70])
        live.ptr(action="click", item=leaf, wait_ms=1200)
        if live.ui().get("dialogs"):
            live.keys("Escape", wait_ms=500)
            close_dialogs(live)
        vp_close(live)
        live.c.tool("document_close", document=live.made["document"], discard_unsaved=True)
        with open(live.folder / "vp_progress.txt", "a", encoding="utf-8") as progress:
            progress.write("%s repro | new document after %s\n" % (time.strftime("%H:%M:%S"), leaf))
        use_doc(live, "GCrNext%d" % (abs(hash((leaf, time.monotonic()))) % 100000))
        vp_fixture(live)
        time.sleep(5)
        live.c.tool("document_close", document=live.made["document"], discard_unsaved=True)
    lane.check(True, "crash repro: five cycles ran without a GUI crash")



# ---------------------------------------------------------------- Views tab overlays and the selection filter
def overlay_state(live):
    """The view state view_overlay reports (Gui/view_tools.state, the same reader the MCP reply carries)."""
    def read(doc):
        from Gui import view_tools
        st = view_tools.state(doc)
        return {"grid": st.get("grid"), "axes": st.get("axes")}
    return live.gui(read), None


def overlay_toggle(live, lane, label, action, key):
    use_doc(live, "GOv" + label)
    box("OvBox")(live)
    live.esc_to_idle()
    s0, err = overlay_state(live)
    lane.note("%s: view_overlay state before %s %s" % (label, {k: s0.get(k) for k in ("grid", "axes")}, err or ""))
    u0, rev0 = undo_count(live), live.revision()
    live.open_tool(action)
    wait_for(lambda: overlay_state(live)[0].get(key) != s0.get(key), 5)
    s1, _ = overlay_state(live)
    live.shot("%s-gui" % label)
    lane.check(s1.get(key) == (not s0.get(key)), "%s: the Views-tab button flips the %s overlay" % (label, key),
               "%s -> %s" % (s0.get(key), s1.get(key)))
    lane.check(undo_count(live) == u0 and live.revision() == rev0, "%s: display only, no undo step or revision" % label)
    gui_view = {k: s1.get(k) for k in ("grid", "axes")}
    # back with the button, then the same change over MCP
    live.open_tool(action)
    wait_for(lambda: overlay_state(live)[0].get(key) == s0.get(key), 5)
    s2, _ = overlay_state(live)
    lane.check(s2.get(key) == s0.get(key), "%s: a second click puts it back" % label)
    v, err = live.c.tool("view_overlay", **{key: not s0.get(key)})
    s3, _ = overlay_state(live)
    live.shot("%s-mcp" % label)
    mcp_view = {k: s3.get(k) for k in ("grid", "axes")}
    lane.note("%s: GUI %s MCP %s" % (label, gui_view, mcp_view))
    lane.check(not err and mcp_view == gui_view, "%s: view_overlay %s=%s gives the view state the button gave" % (
        label, key, not s0.get(key)), "%s vs %s" % (mcp_view, gui_view))
    lane.check(undo_count(live) == u0 and live.revision() == rev0, "%s: MCP is display only too" % label)
    live.c.tool("view_overlay", **{key: bool(s0.get(key))})
    ROWS.setdefault("overlay", {})[label] = {"gui": gui_view, "mcp": mcp_view}


def overlay_grid(live, lane):
    overlay_toggle(live, lane, "Grid", "Draft_ToggleGrid", "grid")


def overlay_axes(live, lane):
    overlay_toggle(live, lane, "Axes", "Std_AxisCross", "axes")


def filter_chips(live, lane):
    """The status-bar filter chips: each mode restricts picks in the GUI. Recorded for the route note: no MCP tool
    sets the selection filter (P24-W4CELLS-005)."""
    use_doc(live, "GFilter")
    box("FBox")(live)
    live.esc_to_idle()

    def current(_doc):
        from Gui import statusbar
        return statusbar.selection_filter()

    def set_mode(mode):
        """Through the status-bar chip: Smart first (it clears the other ticks), then the mode."""
        for item in (("Smart",) if mode == "Smart" else ("Smart", mode)):
            if item == "Smart" and live.gui(current) == "Smart":
                continue
            for _attempt in range(4):  # the chip's menu can open after the click reply, and closes with another window
                live.ptr(action="click", widget="FoamCADSelectionFilter", wait_ms=500)
                if (wait_for(lambda: live.entry(live.menu_entries(), item) is not None, 3)
                        and not live.entry_missed(*live.ptr(action="click", item=item, wait_ms=500))):
                    break
        got = live.gui(current)
        lane.check(got == mode, "Filter chip: ticking %s sets the filter to %s" % (mode, mode), got)
        return got

    def mcp_has_filter():
        caps = live.c.tool("capabilities")[0]
        return "filter" in json.dumps(caps).lower() and "selection_filter" in json.dumps(caps).lower()

    seen = {}
    for mode, point, want in (("Face", [10, 10, 20], "Face"), ("Edge", [0, 10, 20], "Edge"),
                              ("Body", [10, 10, 20], ""), ("Vertex", [0, 0, 20], "Vertex")):
        set_mode(mode)
        live.gui(lambda doc: __import__("FoamGui").Selection.clearSelection())
        live.ptr(action="click", point=point, wait_ms=700)
        sel = live.gui(lambda doc: sorted("%s.%s" % (e.ObjectName, s) for e in __import__("FoamGui").Selection
                                          .getSelectionEx(doc.Name) for s in (e.SubElementNames or ("",))))
        seen[mode] = sel
        ok = all(s.split(".", 1)[1].startswith(want) for s in sel) if want else all(s.endswith(".") for s in sel)
        lane.check(bool(sel) and ok, "Filter %s: a pick in the view is restricted to %s" % (mode, mode), sel)
    set_mode("Smart")
    lane.check(live.gui(current) == "Smart", "Filter: back to Smart")
    has = mcp_has_filter()
    lane.note("ROUTED P24-W4CELLS-005: MCP exposes a selection-filter route: %s; GUI picks %s" % (has, seen))
    ROWS["filter"] = {"gui": seen, "mcp_route": has}


PARTS = {"tree": (material_case, make_component_case, move_top_case, insert_case, properties_case),
         "minibar": (minibar_pull, minibar_offset, minibar_round, minibar_combine, minibar_tangent_face, minibar_tangent_edge, minibar_measure_face, minibar_measure_edge),
         "vpmenu": (vpmenu_face, vpmenu_two_bodies, vpmenu_edge, vpmenu_empty),
         "overlay": (overlay_grid, overlay_axes, filter_chips),
         "repro": (crash_repro,)}


def trace_frames(folder):
    """P24-W4CELLS-011 diagnosis: log each deferred frame (document, its views) before it runs; survives a crash."""
    from Gui import native_calls
    original = native_calls.frame_now
    if getattr(original, "_cells_trace", False):
        return

    def traced(doc_name, *args, **kwargs):
        try:
            import FoamApp
            import FoamGui
            gui = FoamGui.getDocument(doc_name) if doc_name in FoamApp.listDocuments() else None
            views = [type(v).__name__ for v in gui.mdiViewsOfType("Gui::View3DInventor")] if gui else None
            line = "%s frame %s listed=%s views=%s active=%s kw=%s" % (
                time.strftime("%H:%M:%S"), doc_name, gui is not None, views,
                FoamApp.ActiveDocument.Name if FoamApp.ActiveDocument else None, kwargs)
        except Exception as exc:  # noqa: BLE001 - diagnosis only
            line = "%s frame %s (trace error %r)" % (time.strftime("%H:%M:%S"), doc_name, exc)
        with open(folder / "frame_log.txt", "a", encoding="utf-8") as log:
            log.write(line + "\n")
            log.flush()
        return original(doc_name, *args, **kwargs)
    traced._cells_trace = True
    native_calls.frame_now = traced


def scenario(live, lane):
    L.on_gui(RECORDER.install)
    L.on_gui(lambda: trace_frames(live.folder))
    only = [c for c in os.environ.get("P24_CELLS_PART", "").split(",") if c] or [p for p in PARTS if p != "repro"]
    cases = [c for p in only for c in PARTS[p]]
    pick = [c for c in os.environ.get("P24_CELLS_CASES", "").split(",") if c]
    try:
        for case in cases:
            if pick and case.__name__ not in pick:
                continue
            try:
                case(live, lane)
            except Exception as exc:  # noqa: BLE001 - one case's crash is its failure, the others still run
                import traceback
                traceback.print_exc()
                lane.check(False, "%s ran to its end" % case.__name__, "%s: %s" % (type(exc).__name__, exc))
                close_dialogs(live)
                live.esc_to_idle()
    finally:
        L.on_gui(RECORDER.uninstall)
        ROWS["retries"] = live.__dict__.get("retries", [])
        (live.folder / "rows.json").write_text(json.dumps(ROWS, indent=1, default=str), encoding="utf-8")


L.run(scenario, "p24_cells_structure_p24_gui_check", timeout=850)
