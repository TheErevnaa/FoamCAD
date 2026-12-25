# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X3: the D9 contract in Sketch, Drafting, File and Assembly-activate, driven through the MCP input
tools in the live window (run with Distribution/gui_slot.py; the session record is the result).

BUG-3343 an empty click commits Offset Entities and the own-dock Sketch Fillet / Chamfer; BUG-3342 one Esc ends a
Sketcher line after its first point; BUG-3344/3368/3365 refusals are listed by ui_state; BUG-3354 a Draft field
refuses "abc"; BUG-3356 Esc cancels a Polyline with 0 undo steps; BUG-3357 one Esc ends Draft Edit and Trimex;
BUG-3355 Fillet takes two preselected lines and fits its radius; BUG-3382 Esc closes the Activate Assembly task;
BUG-3320 Esc closes Revision Comparison; BUG-3350 the Sketch Text OK button takes a click; BUG-3322 Find Command
takes typing and Esc.
"""

import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import time

import FoamApp as App
import p24_live as L

NAME = "w7x3_contract_p24_gui_check"


def _arm(name):
    def f(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        g = FoamGui.getDocument(doc.Name)
        if g.getInEdit() is not None:
            g.resetEdit()
        g.setEdit(name)
        v = g.ActiveView
        animated = v.isAnimationEnabled()
        v.setAnimationEnabled(False)  # a turn still running moves the camera again after the position set below
        v.viewTop()
        v.setAnimationEnabled(animated)
        v.setCameraType("Orthographic")
        v.getCameraNode().height.setValue(60)
        v.getCameraNode().position.setValue(0, 0, 100)
        return True
    return f


def _leave_edit(doc):
    import FoamGui
    g = FoamGui.getDocument(doc.Name)
    if g.getInEdit() is not None:
        g.resetEdit()
    return True


def _select(name, subs):
    def f(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        for s in subs:
            FoamGui.Selection.addSelection(doc.Name, name, s)
        return True
    return f


def _hints(doc=None):
    """The Sketcher tool's status-bar hint (shown while a draw tool runs)."""
    import FoamGui
    from PySide6 import QtWidgets
    label = FoamGui.getMainWindow().findChild(QtWidgets.QLabel, "hintLabel")
    return label.text() if label is not None else ""


def _draft_fixture(doc):
    import Draft
    from draftutils import params
    params.set_param("RelativeMode", False)
    for obj in list(doc.Objects):
        try:
            doc.removeObject(obj.Name)
        except Exception:  # noqa: BLE001 - removed with its owner
            pass
    V = App.Vector
    Draft.make_line(V(0, 0, 0), V(40, 0, 0)).Label = "XL1"
    Draft.make_line(V(40, 0, 0), V(40, 30, 0)).Label = "XL2"
    Draft.make_wire([V(0, 60, 0), V(40, 60, 0), V(40, 90, 0)], closed=False).Label = "XW"
    doc.recompute()
    import FoamGui
    v = FoamGui.ActiveDocument.ActiveView
    v.viewTop()
    FoamGui.SendMsgToActiveView("ViewFit")
    return {o.Label: o.Name for o in doc.Objects}


def _draft_cmd(doc=None):
    cmd = getattr(App, "activeDraftCommand", None)
    return type(cmd).__name__ if cmd is not None else None


def _tooltip(name):
    def f(doc=None):
        import FoamGui
        from PySide6 import QtWidgets
        w = FoamGui.getMainWindow().findChild(QtWidgets.QLineEdit, name)
        return (w.text(), w.toolTip()) if w is not None else None
    return f


def _jobs_idle(doc=None):
    from job_wait import jobs_idle
    return jobs_idle()


def settle(live, undo0, seconds=60.0):
    """BUG-3497: wait for a commit to land: the undo count past *undo0* and no command running or queued in the
    workers (``job_wait.jobs_idle`` on the GUI thread). A routed commit lands its undo step when its worker ends,
    seconds after the click on a busy machine, and an empty click applies only after the double-click interval; a
    fixed 0.8 s pause read the count too early, and the next section's Esc then cancelled the running commit.
    True when it landed within *seconds* (a commit that never comes fails the check after them)."""
    end = time.monotonic() + seconds
    while (live.undo() or 0) <= (undo0 or 0) or not live.gui(_jobs_idle):
        if time.monotonic() > end:
            return False
        time.sleep(0.2)
    return True


def _messages(live):
    p = live.panel() or {}
    return [m.get("text") if isinstance(m, dict) else m for m in p.get("messages") or []]


def scenario(live, lane):
    def section(label, fn):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - one broken section is a failed check, the rest still run
            lane.check(False, "%s ran to its end" % label, "%s: %s" % (type(exc).__name__, exc))
        try:
            live.esc_to_idle()
            live.gui(_leave_edit)
        except Exception:  # noqa: BLE001
            pass

    def empty_click(undo0):
        live.ptr(action="move", point=[25, -18, 0], wait_ms=150)
        reply, refused = live.ptr(action="click", point=[25, -18, 0], wait_ms=1500)
        if refused:  # a click that never reached the view is the check's fault, not the tool's
            lane.check(False, "the empty click reaches the view", reply)
            return
        settle(live, undo0)

    # ---- BUG-3343 / BUG-3344: Sketch card tools ------------------------------------------------------------
    def offset():
        live.ex("CAD.SKETCH.CREATE", name="XOF", plane="XY")
        live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch="XOF", geometry="line", start=[live.mm(-10), live.mm(5)],
                end=[live.mm(10), live.mm(5)])
        live.esc_to_idle()
        live.gui(_arm("XOF"))
        time.sleep(0.4)
        live.gui(_select("XOF", ["Edge1"]))
        live.open_tool("FoamCAD_SketchOffsetEntities", wait_ms=1500)
        time.sleep(0.6)
        live.set_field("distance", "abc", verify=False)
        msgs = _messages(live)
        lane.check(any("abc" in (m or "") for m in msgs), "BUG-3344: ui_state lists the refusal of 'abc'", msgs)
        live.set_field("distance", "4")
        u = live.undo()
        empty_click(u)
        lane.check(live.undo() - u == 1, "BUG-3343: an empty click commits Offset Entities (1 undo step)",
                   "undo+%s" % (live.undo() - u))
        lane.check(not live.active().get("options_tool"), "OD-1: opened by a single click, Offset closes",
                   live.active())

    def own_dock(label, action, dock):
        name = "X" + label[:3].upper()
        live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")
        live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=[live.mm(-14), live.mm(-6)],
                end=[live.mm(-2), live.mm(-6)])
        live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=[live.mm(-2), live.mm(-6)],
                end=[live.mm(6), live.mm(8)])
        live.esc_to_idle()
        live.gui(_arm(name))
        time.sleep(0.4)
        live.gui(_select(name, ["Edge1", "Edge2"]))
        live.open_tool(action, wait_ms=1500)
        time.sleep(0.6)
        u = live.undo()
        empty_click(u)
        lane.check(live.undo() - u == 1, "BUG-3343: an empty click commits %s (1 undo step)" % label,
                   "undo+%s" % (live.undo() - u))
        docks = [d.get("objectName") for d in live.ui().get("docks") or []]
        lane.check(dock not in docks, "OD-1: opened by a single click, %s closes" % label, docks)

    # ---- BUG-3342: Sketcher line, one Esc after the first point -----------------------------------------------
    def line_esc():
        live.ex("CAD.SKETCH.CREATE", name="XLN", plane="XY")
        live.esc_to_idle()
        live.gui(_arm("XLN"))
        time.sleep(0.4)
        live.open_tool("Sketcher_CreateLine", wait_ms=1500)
        time.sleep(0.5)
        live.ptr(action="move", point=[-5, -5, 0], wait_ms=200)
        live.ptr(action="click", point=[-5, -5, 0], wait_ms=600)
        live.ptr(action="move", point=[5, 3, 0], wait_ms=300)
        lane.check(bool(live.gui(_hints)), "line tool runs after its first point", (live.gui(_hints) or "")[-80:])
        live.keys("Escape", wait_ms=800)
        time.sleep(0.3)
        lane.check(not live.gui(_hints) and live.active().get("options_tool") is None,
                   "BUG-3342: one Esc ends the line tool", "hints=%r active=%s" % (live.gui(_hints), live.active()))
        lane.check(live.active().get("editing") == "XLN", "BUG-3342: the sketch stays in edit", live.active())

    # ---- BUG-3350: Sketch Text OK ----------------------------------------------------------------------------
    def sketch_text():
        live.ex("CAD.SKETCH.CREATE", name="XTX", plane="XY")
        live.esc_to_idle()
        live.gui(_arm("XTX"))
        time.sleep(0.4)
        u = live.undo()
        live.open_tool("FoamCAD_SketchText", wait_ms=1500)
        time.sleep(0.6)
        live.typ("AB", widget="FoamCADSketchTextString", wait_ms=600)
        out, err = live.ptr(action="click", widget="FoamCADSketchTextButtons", item="OK", wait_ms=2000)
        settle(live, u)
        lane.check(not err, "BUG-3350: the OK button of the non-modal dialog takes a click", str(out)[:300])
        lane.check(live.undo() - u == 1, "BUG-3350: OK commits the text (1 undo step)",
                   "undo+%s" % (live.undo() - u))

    # ---- Drafting -----------------------------------------------------------------------------------------------
    names = {}

    def draft_value():
        names.update(live.gui(_draft_fixture))
        live.open_tool("Draft_Line", wait_ms=1500)
        time.sleep(0.6)
        live.keys("Ctrl+A", widget="xValue", wait_ms=500)
        live.typ("abc", widget="xValue", wait_ms=500)
        live.keys("Enter", widget="xValue", wait_ms=1200)
        text, tip = live.gui(_tooltip("xValue")) or (None, "")
        lane.check("not a number" in (tip or ""), "BUG-3354: Enter with 'abc' is refused with the reason",
                   "text=%r tip=%r" % (text, tip))
        lane.check(live.gui(_draft_cmd) == "Line", "BUG-3354: the Line tool keeps running", live.gui(_draft_cmd))

    def wire_esc():
        u, n = live.undo(), len(live.gui(lambda d: d.Objects))
        live.open_tool("Draft_Wire", wait_ms=1500)
        time.sleep(0.6)
        for x, y in ((-30, -30), (-10, -30), (-10, -10)):
            live.ptr(action="click", point=[x, y, 0], wait_ms=900)
        live.ptr(action="move", point=[-20, -5, 0], wait_ms=300)
        live.keys("Escape", wait_ms=800)
        time.sleep(0.6)
        lane.check(live.gui(_draft_cmd) is None, "BUG-3356: one Esc ends the Polyline", live.gui(_draft_cmd))
        lane.check(live.undo() - u == 0 and len(live.gui(lambda d: d.Objects)) == n,
                   "BUG-3356: Esc leaves 0 undo steps and no new object",
                   "undo+%s objects+%s" % (live.undo() - u, len(live.gui(lambda d: d.Objects)) - n))

    def one_esc(label, action):
        live.select(names["XW"])
        live.open_tool(action, wait_ms=1500)
        time.sleep(0.8)
        lane.check(live.gui(_draft_cmd) is not None, "%s runs" % label, live.gui(_draft_cmd))
        live.keys("Escape", wait_ms=800)
        time.sleep(0.6)
        a = live.active()
        lane.check(live.gui(_draft_cmd) is None and not a.get("task_dialog"),
                   "BUG-3357: one Esc ends %s" % label, "cmd=%s active=%s" % (live.gui(_draft_cmd), a))

    def fillet():
        live.select(names["XL1"], names["XL2"])
        live.open_tool("Draft_Fillet", wait_ms=1500)
        time.sleep(0.8)
        fields = {f.get("objectName"): f.get("value") for f in live.panel().get("fields") or []}
        radius = fields.get("FoamCADDraftFillet_radius")
        lane.note("fillet fields %s" % fields)
        try:
            value = float(str(radius).split()[0])
        except (TypeError, ValueError):
            value = None
        lane.check(value is not None and 0 < value < 30, "BUG-3355: the radius fits the two picked lines",
                   radius)
        u = live.undo()
        live.commit("Done", wait_ms=3000)
        settle(live, u)
        lane.check(live.undo() - u == 1, "BUG-3355: Done with two preselected lines commits 1 undo step",
                   "undo+%s msgs=%s" % (live.undo() - u, _messages(live)))

    def new_layer():
        live.open_tool("Draft_Layer", wait_ms=1500)
        time.sleep(0.8)
        u = live.undo()
        live.set_field("name", " ", verify=False)
        live.commit("Done", wait_ms=2000)
        time.sleep(0.5)
        msgs = _messages(live)
        lane.check(live.undo() == u and any("name" in (m or "").lower() for m in msgs),
                   "BUG-3365: a blank layer name is refused beside the field", "undo+%s msgs=%s" % (
                       live.undo() - u, msgs))
        out, err = live.c.tool("session_execute", operation_id="DRAFT.LAYER", expected_revision=live.revision(),
                               params={"name": ""})
        lane.check(bool(err) or (isinstance(out, dict) and out.get("succeeded") is False)
                   or str((out or {}).get("status", "")).upper() in ("REJECTED", "FAILED", "REFUSED"),
                   "BUG-3365: MCP refuses an empty layer name", str(out)[:300])

    def draft_to_sketch():
        live.gui(lambda d: __import__("FoamGui").Selection.clearSelection())
        live.open_tool("FoamCAD_DraftToSketch", wait_ms=1500)
        time.sleep(0.8)
        u = live.undo()
        live.commit("Done", wait_ms=2000)
        time.sleep(0.5)
        msgs = _messages(live)
        lane.check(live.undo() == u and any("select" in (m or "").lower() for m in msgs),
                   "BUG-3368: Draft to Sketch with nothing selected says why", msgs)

    # ---- BUG-3382: Activate Assembly --------------------------------------------------------------------------
    def activate():
        live.gui(_leave_edit)
        for n in ("XAsm1", "XAsm2"):
            live.ex("CAD.ASSEMBLY.CREATE", name=n)
        live.select(live.gui(lambda d: [o.Name for o in d.Objects if o.Label == "XAsm1"][0]))
        live.pick("FoamCADAssemblyTreeActions", "Activate assembly")  # PLAN-035 A1: tree menu, off the ribbon
        time.sleep(0.8)
        lane.check(live.active().get("task_dialog"), "Activate Assembly opens its task", live.active())
        live.keys("Escape", wait_ms=800)
        time.sleep(0.5)
        lane.check(not live.active().get("task_dialog"), "BUG-3382: one Esc closes the Activate Assembly task",
                   live.active())

    # ---- BUG-3320: Revision Comparison --------------------------------------------------------------------------
    def revision():
        left = live.revision()
        live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="XRB", length=live.mm(5), width=live.mm(5),
                height=live.mm(5))
        right = live.revision()
        live.esc_to_idle()
        live.open_tool("FoamCAD_RevisionCompare", wait_ms=1500)
        time.sleep(0.8)
        docks = [d.get("objectName") for d in live.ui().get("docks") or []]
        lane.check("FoamCADRevisionCompare" in docks, "Revision Comparison opens", docks)
        live.keys("Escape", wait_ms=800)
        time.sleep(0.4)
        docks = [d.get("objectName") for d in live.ui().get("docks") or []]
        lane.check("FoamCADRevisionCompare" not in docks, "BUG-3320: one Esc closes Revision Comparison", docks)
        out, err = live.c.tool("query", query_id="QUERY.REVISION_COMPARISON", params={"left": left, "right": right})
        lane.check(not err and isinstance(out, dict) and out.get("status") != "REFUSED", "BUG-3320: MCP compares a chosen from/to pair (QUERY.REVISION_COMPARISON left/right)",
                   str(out)[:300])

    # ---- BUG-3322: Find Command ----------------------------------------------------------------------------------
    def find_command():
        def state(doc=None):
            q = [t for t in _qt_live.top_level_widgets()
                 if t.objectName() == "FoamCADFindCommand" and t.isVisible()]
            return q[0]._foamcad_query.text() if q else None
        live.open_tool("FoamCAD_CommandSearch", wait_ms=1500)
        time.sleep(0.8)
        live.typ("fillet", widget="FoamCADFindCommandQuery", wait_ms=600)
        lane.check(live.gui(state) == "fillet", "BUG-3322: typing reaches the Find Command field",
                   repr(live.gui(state)))
        live.keys("Escape", widget="FoamCADFindCommandQuery", wait_ms=800)
        time.sleep(0.3)
        lane.check(live.gui(state) is None, "BUG-3322: one Esc closes Find Command", repr(live.gui(state)))

    def shortcuts():  # modal: no live.gui call while it is open (the job pump waits behind its loop)
        def titles():
            return [d.get("title") for d in live.ui().get("dialogs") or []]
        live.open_tool("FoamCAD_KeyboardShortcuts", wait_ms=1500)
        lane.check("Keyboard shortcuts" in titles(), "Keyboard Shortcuts opens", titles())
        live.keys("Escape", wait_ms=1000)
        lane.check("Keyboard shortcuts" not in titles(), "BUG-3322: one Esc closes Keyboard Shortcuts", titles())
        for _ in range(3):  # never leave the modal dialog open: the window could not close behind it
            if "Keyboard shortcuts" not in titles():
                break
            live.ptr(action="click", item="Close", wait_ms=1000)

    section("offset", offset)
    section("sketch fillet", lambda: own_dock("Fillet", "FoamCAD_SketchFillet", "FoamCADSketchFillet"))
    section("sketch chamfer", lambda: own_dock("Chamfer", "FoamCAD_SketchChamfer", "FoamCADSketchChamfer"))
    section("line esc", line_esc)
    section("sketch text", sketch_text)
    section("draft value", draft_value)
    section("wire esc", wire_esc)
    section("edit esc", lambda: one_esc("Draft Edit", "Draft_Edit"))
    section("trimex esc", lambda: one_esc("Trimex", "Draft_Trimex"))
    section("fillet", fillet)
    section("new layer", new_layer)
    section("draft to sketch", draft_to_sketch)
    section("activate", activate)
    section("revision", revision)
    section("find command", find_command)
    section("keyboard shortcuts", shortcuts)


L.run(scenario, NAME, timeout=900)
