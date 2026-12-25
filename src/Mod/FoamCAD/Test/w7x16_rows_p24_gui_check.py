# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X16 live check: the R2 residue rows BUG-3468, 3469, 3470, 3471, 3473, 3476.

Input tools only (ribbon, tree menu, dialog/card fields); fixtures and the MCP-route comparisons over the facade.

- 3468: Move to Top Level from the tree menu is offered for a body in a Component (not in a folder) and takes it out
  of the component, keeping where it sits, in one undo step; MCP CAD.GROUP.ASSIGN group="/" does the same, and a
  call that would move nothing is refused with a reason.
- 3469: Appearance, transparency 40 + OK: one undo step and a new session revision; one Undo puts it back.
- 3470: Record Operations and Start Agent Session say what they did on the status line.
- 3471: Bounding Box (ribbon) sets ViewObject.BoundingBox of the selected body, as MCP view_overlay does.
- 3473: Place Component (dock), Component pattern and Drag component: typed 'abc' is refused with a reason shown.
- 3476: Duplicate instance from the ribbon on a mated occurrence opens the form with with_joints and
  joint_references; on an occurrence with no mate it duplicates and opens Move (nothing a mate option could do).

Run: python Distribution/gui_slot.py <lane> --runtime x13 --script Test/w7x16_rows_p24_gui_check.py --json <out>
"""

import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p24_live as L  # noqa: E402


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


def steps(live, lane, label, calls):
    bad = [(op, errors(r)) for op, p in calls for ok, r in [live.ex(op, **p)] if not ok]
    lane.check(not bad, "fixture %s" % label, bad)
    live.gui(lambda d: d.recompute())


def box(live, name, at):
    mm = live.mm
    return ("CAD.PRIMITIVE.CREATE", dict(kind="box", name=name, length=mm(10), width=mm(10), height=mm(10),
                                         position=[mm(at[0]), mm(at[1]), mm(at[2])]))


def status_texts(live):
    st = live.ui().get("status_bar") or {}
    return [st.get("message") or ""] + list(st.get("labels") or [])


def says(live, words, seconds=4.0):
    """The status-line text containing *words* shown within *seconds* of now, or None."""
    return wait_for(lambda: next((t for t in status_texts(live) if words.lower() in t.lower()), None), seconds, 0.2)


def tree_entry(live, obj, entry, expand=None):
    """Right-click *obj* in the Structure tree (after expanding *expand*); (entry as shown, click reply)."""
    live.ptr(action="click", widget="FoamCADStructureTabs", item="Structure", wait_ms=500)  # not Views, left by another
    for attempt in range(6):
        if attempt:
            time.sleep(1.0)
        if expand:
            live.ptr(action="click", widget="FoamCADStructure", item=expand, wait_ms=400)
            live.keys("Right", wait_ms=500)
        live.ptr(action="click", button="right", widget="FoamCADStructure", item=obj, wait_ms=800)
        entries = wait_for(lambda: live.menu_entries(), 4, 0.4) or []
        found = live.entry(entries, entry)
        if found is None:
            live.keys("Escape", wait_ms=300)
            continue
        if found.get("enabled") is False:
            live.keys("Escape", wait_ms=300)
            return found, None
        return found, live.ptr(action="click", item=found.get("text"), wait_ms=1500)
    return None, None


# ---------------------------------------------------------------- 3468
def owner_of(live, name):
    def read(d):
        obj = d.getObject(name)
        owner = obj.getParentGeoFeatureGroup()
        g = obj.getGlobalPlacement()
        return (owner.Name if owner else None,
                [round(v, 6) for v in list(g.Base) + list(g.Rotation.Q)])
    return live.gui(read)


def top_level(live, lane):
    mm = live.mm
    steps(live, lane, "3468: body TB in component TC, moved to x=30", [
        box(live, "TB", (5, 0, 0)),
        ("CAD.COMPONENT.CREATE", dict(objects=["TB"], label="TC")),
    ])
    comp = live.gui(lambda d: next(o.Name for o in d.Objects if o.Label == "TC"))
    ok, reply = live.ex("DIRECT.MOVE.COMPONENT", base=comp, position=[mm(30), mm(0), mm(0)])
    lane.note("3468: component %s moved: %s %s" % (comp, ok, "" if ok else errors(reply)))
    before = owner_of(live, "TB")
    u0 = live.undo() or 0
    found, out = tree_entry(live, "TB", "Move to Top Level", expand="TC")
    after = wait_for(lambda: (lambda o: o if o[0] is None else None)(owner_of(live, "TB")), 6) or owner_of(live, "TB")
    u1 = live.undo() or 0
    lane.check(found is not None and found.get("enabled") is not False and out is not None,
               "BUG-3468: Move to Top Level is offered (enabled) for a body directly in a Component", text(found))
    lane.check(before[0] == comp and after[0] is None and u1 == u0 + 1,
               "BUG-3468: the body leaves the component in one undo step",
               "owner %s -> %s, undo %s -> %s" % (before[0], after[0], u0, u1))
    lane.check(after[1] == before[1], "BUG-3468: the body keeps where it sits in the world",
               "global %s -> %s" % (before[1], after[1]))
    live.esc_to_idle()
    live.open_tool("Std_Undo", wait_ms=1500)
    back = wait_for(lambda: (lambda o: o if o[0] == comp else None)(owner_of(live, "TB")), 6)
    lane.check(bool(back) and back[1] == before[1], "BUG-3468: one Undo puts it back in the component",
               text(owner_of(live, "TB")))
    # MCP route: same result; a call that moves nothing is refused with a reason
    ok, reply = live.ex("CAD.GROUP.ASSIGN", group="/", objects=["TB"])
    mods = [m.get("identifier") if isinstance(m, dict) else m for m in (reply.get("modified") or [])] if ok else []
    lane.check(ok and owner_of(live, "TB")[0] is None and owner_of(live, "TB")[1] == before[1],
               "BUG-3468: MCP CAD.GROUP.ASSIGN group='/' takes it out the same way",
               "ok %s modified %s owner %s" % (ok, text(mods, 200), owner_of(live, "TB")))
    ok, reply = live.ex("CAD.GROUP.ASSIGN", group="/", objects=["TB"])
    lane.check(not ok and "nothing to move" in errors(reply),
               "BUG-3468: group='/' on a top-level body is refused with a reason (it said COMMITTED, nothing moved)",
               errors(reply))


def pick(live, name):
    """Select *name* by its Structure row; the selection is fixture set-up, not under test, so when the row is not
    found (a freshly created body the tree has not listed yet) it is set directly."""
    picked = live.tree_select(name)
    if live.gui(lambda d: [o.Name for o in __import__("FoamGui").Selection.getSelection()]) != [name]:
        picked = live.select(name)
    return picked


# ---------------------------------------------------------------- 3469
def appearance(live, lane):
    steps(live, lane, "3469: body AB", [box(live, "AB", (0, 60, 0))])
    live.esc_to_idle()
    picked = pick(live, "AB")
    u0, r0 = live.undo() or 0, live.revision()
    clicked = live.open_tool("FoamCAD_Appearance", wait_ms=1500)
    lane.note("3469 select %s sel %s click %s notices %s" % (
        text(picked, 200), live.gui(lambda d: [o.Name for o in __import__("FoamGui").Selection.getSelection()]),
        text(clicked, 200), live.gui(notices)))
    dialog = wait_for(lambda: next((d for d in live.ui().get("dialogs") or []
                                    if d.get("objectName") == "FoamCADAppearanceDialog"), None), 6)
    live.ptr(action="click", widget="FoamCADAppearanceTransparency", wait_ms=300)
    live.keys("Ctrl+A", wait_ms=100)
    live.typ("40", wait_ms=300)
    live.ptr(action="click", widget="FoamCADAppearanceButtons", item="OK", wait_ms=2000)
    value = wait_for(lambda: live.gui(lambda d: getattr(d.getObject("AB"), "FoamCADTransparency", None) == 40), 8)
    time.sleep(0.5)
    u1, r1 = live.undo() or 0, live.revision()
    lane.note("3469 after OK: %s" % text(live.gui(lambda d: dict(
        props=[p for p in d.getObject("AB").PropertiesList if p.startswith("FoamCAD")],
        view=d.getObject("AB").ViewObject.Transparency, undo=list(d.UndoNames)[:4])), 400)
              + " dialogs %s" % [x.get("objectName") for x in live.ui().get("dialogs") or []])
    lane.check(bool(dialog) and bool(value), "BUG-3469: Appearance dialog, transparency 40 + OK lands",
               "dialog %s, stored %s" % (bool(dialog),
                                         live.gui(lambda d: getattr(d.getObject("AB"), "FoamCADTransparency", None))))
    lane.check(u1 == u0 + 1 and r1 != r0, "BUG-3469: one undo step and a new session revision",
               "undo %s -> %s, revision %s -> %s" % (u0, u1, r0, r1))
    live.esc_to_idle()
    live.open_tool("Std_Undo", wait_ms=1500)
    back = wait_for(lambda: live.gui(lambda d: getattr(d.getObject("AB"), "FoamCADTransparency", 0) != 40
                                     and getattr(d.getObject("AB").ViewObject, "Transparency", 0) != 40), 6)
    lane.check(bool(back), "BUG-3469: one Undo takes the transparency back",
               text(live.gui(lambda d: (getattr(d.getObject("AB"), "FoamCADTransparency", None),
                                        d.getObject("AB").ViewObject.Transparency))))


# ---------------------------------------------------------------- 3470
def notices(_doc):
    from Gui.notices import NOTICES
    return [n.text[:80] for n in NOTICES.entries()[:3]]


def run_advanced(live, action, label, wait_ms=800):
    """Run Advanced-tab button *label*: through the button when the tab shows it, else through Find Command (the
    Standard mode hides the Advanced tab; its commands stay reachable there by design, as in w7x9)."""
    if live._tab_shows("Advanced", "FoamCADRibbon_" + action, clicks=1):
        return live.ptr(action="click", widget="FoamCADRibbon_" + action, wait_ms=wait_ms)
    live.open_tool("FoamCAD_CommandSearch", wait_ms=1500)
    if not wait_for(lambda: any(d.get("objectName") == "FoamCADFindCommand"
                                for d in live.ui().get("dialogs") or []), 6):
        return {"error": "Find Command did not open"}
    live.keys("Ctrl+A", widget="FoamCADFindCommandQuery", wait_ms=200)
    live.typ(label, widget="FoamCADFindCommandQuery", wait_ms=600)
    return live.keys("Return", widget="FoamCADFindCommandQuery", wait_ms=wait_ms)


def agent_buttons(live, lane):
    live.esc_to_idle()
    clicked = run_advanced(live, "FoamCAD_MacroRecord", "Record Operations")
    on = says(live, "recording operations")
    lane.note("3470 click %s notices %s" % (text(clicked, 200), live.gui(notices)))
    lane.check(bool(on), "BUG-3470: Record Operations says on the status line that it is recording",
               text(status_texts(live)))
    run_advanced(live, "FoamCAD_MacroRecord", "Record Operations")
    off = says(live, "macro stopped")
    lane.check(bool(off), "BUG-3470: the second click says it stopped (nothing run, nothing to save)",
               text(status_texts(live)))
    run_advanced(live, "FoamCAD_StartAgentSession", "Start Agent Session")
    started = says(live, "agent session running")
    lane.check(bool(started), "BUG-3470: Start Agent Session says the session is running on the status line",
               text(status_texts(live)))
    lane.note("3470 status texts: %s | %s | %s" % (on, off, started))


# ---------------------------------------------------------------- 3471
def bbox(live, lane):
    steps(live, lane, "3471: bodies BB and BM", [box(live, "BB", (0, 120, 0)), box(live, "BM", (30, 120, 0))])
    state = lambda n: live.gui(lambda d: d.getObject(n).ViewObject.BoundingBox)  # noqa: E731
    live.esc_to_idle()
    pick(live, "BB")
    live.open_tool("FoamCAD_BoundingBox", wait_ms=1000)
    on = wait_for(lambda: state("BB") is True, 4)
    v, _ = live.c.tool("view_overlay", bounding_box=True, objects=["BM"])
    lane.check(bool(on) and state("BM") is True and state("BB") == state("BM"),
               "BUG-3471: the ribbon toggle sets ViewObject.BoundingBox like MCP view_overlay bounding_box",
               "GUI BB %s, MCP BM %s (%s)" % (state("BB"), state("BM"), text(v, 200)))
    checked = live.gui(lambda d: __import__("Gui.ribbon", fromlist=["x"])._command_checked("FoamCAD_BoundingBox"))
    lane.check(checked is True, "BUG-3471: the button reads on", text(checked))
    live.open_tool("FoamCAD_BoundingBox", wait_ms=1000)
    off = wait_for(lambda: state("BB") is False and state("BM") is False, 4)
    lane.check(bool(off), "BUG-3471: the second press hides every box", "BB %s BM %s" % (state("BB"), state("BM")))


# ---------------------------------------------------------------- 3473 / 3476
def assembly(live, lane, tag, y, mated):
    asm = "Asm" + tag
    calls = [box(live, "PA" + tag, (0, y, 0)), box(live, "PB" + tag, (20, y, 0)),
             ("CAD.ASSEMBLY.CREATE", dict(name=asm)),
             ("CAD.ASSEMBLY.INSERT", dict(assembly=asm, source="PA" + tag, name="LA" + tag)),
             ("CAD.ASSEMBLY.INSERT", dict(assembly=asm, source="PB" + tag, name="LB" + tag)),
             ("CAD.ASSEMBLY.GROUND", dict(assembly=asm, target="LA" + tag))]
    if mated:
        calls.append(("CAD.ASSEMBLY.JOINT.CREATE", dict(assembly=asm, joint_type="Fixed", name="J" + tag,
                                                        reference1="%s.LA%s.Face2" % (asm, tag),
                                                        reference2="%s.LB%s.Face1" % (asm, tag))))
    steps(live, lane, "assembly %s (mated %s)" % (asm, mated), calls)
    return asm, "LA" + tag, "LB" + tag


def label_text(_doc, name):
    from PySide6 import QtWidgets
    for top in _qt_live.top_level_widgets():
        found = top if top.objectName() == name else top.findChild(QtWidgets.QLabel, name)
        if found is not None and found.isVisible():
            return found.text()
    return None


def spin_text(_doc, name):
    from PySide6 import QtWidgets
    for top in _qt_live.top_level_widgets():
        found = top.findChild(QtWidgets.QAbstractSpinBox, name)
        if found is not None and found.isVisible():
            return found.text()
    return None


def focus_info(_doc):
    from PySide6 import QtWidgets
    w = QtWidgets.QApplication.focusWidget()
    if w is None:
        return None
    p = w.parentWidget()
    return [type(w).__name__, w.objectName(), type(p).__name__ if p else None, p.objectName() if p else None]


def type_abc(live, widget):
    live.ptr(action="click", widget=widget, wait_ms=300)
    live.keys("Ctrl+A", wait_ms=100)
    live.typ("abc", wait_ms=400)


def refused(live, lane, label, widget, status, close):
    before = live.gui(lambda d: spin_text(d, widget))
    type_abc(live, widget)
    reason = wait_for(lambda: (lambda t: t if t and "not part of a value" in t else None)(
        live.gui(lambda d: label_text(d, status))), 3)
    shown = live.gui(lambda d: spin_text(d, widget))
    lane.note("%s focus after typing: %s" % (label, live.gui(focus_info)))
    lane.check(bool(reason) and shown == before,
               "BUG-3473: %s refuses typed 'abc' with a reason, the value stays" % label,
               "status %r, box %r -> %r" % (live.gui(lambda d: label_text(d, status)), before, shown))
    if label == "Place Component":
        msgs = (live.ui().get("panel") or {}).get("messages") or []
        lane.check(any("not part of a value" in m.get("text", "") for m in msgs),
                   "BUG-3473: Place Component: ui_state lists the reason as a panel message", text(msgs, 300))
    close()


def invalid_values(live, lane):
    asm, la, lb = assembly(live, lane, "V", 180, mated=False)
    live.esc_to_idle()
    live.select(lb)
    live.open_tool("FoamCAD_AssemblyPlace", wait_ms=1500)
    wait_for(lambda: live.gui(lambda d: spin_text(d, "FoamCADPlace_position_x")), 6)
    # the dock previews the picked component in the background; type once that preview has landed, as a user would
    wait_for(lambda: "Preview ready" in (live.gui(lambda d: label_text(d, "FoamCADPlaceStatus")) or ""), 10)
    refused(live, lane, "Place Component", "FoamCADPlace_position_x", "FoamCADPlaceStatus",
            lambda: live.esc_to_idle())
    live.esc_to_idle()
    live.select(lb)
    live.open_tool("FoamCAD_AssemblyPattern", wait_ms=1500)
    wait_for(lambda: live.gui(lambda d: spin_text(d, "FoamCADPatternSpacing")), 6)
    refused(live, lane, "Component pattern", "FoamCADPatternSpacing", "FoamCADPatternStatus",
            lambda: live.keys("Escape", wait_ms=600))
    live.esc_to_idle()
    live.select(lb)
    live.open_tool("FoamCAD_AssemblyDrag", wait_ms=1500)
    wait_for(lambda: live.gui(lambda d: spin_text(d, "FoamCADDragDX")), 6)
    refused(live, lane, "Drag component", "FoamCADDragDX", "FoamCADDragStatus",
            lambda: live.keys("Escape", wait_ms=600))
    live.esc_to_idle()


def duplicate(live, lane):
    asm, la, lb = assembly(live, lane, "D", 240, mated=True)
    live.esc_to_idle()
    live.select(lb)
    u0 = live.undo() or 0
    live.open_tool("FoamCAD_AssemblyDuplicate", wait_ms=2000)
    panel = wait_for(lambda: (lambda p: p if p.get("fields") else None)(live.panel()), 6) or {}
    keys = live.field_keys(panel)
    lane.check(live.has_key("with_joints", panel) and live.has_key("joint_references", panel)
               and (live.undo() or 0) == u0,
               "BUG-3476: ribbon Duplicate instance on a mated occurrence opens the form with with_joints and "
               "joint_references (nothing duplicated yet)", "%s %s" % (panel.get("title"), sorted(keys)[:30]))
    live.esc_to_idle()
    asm2, la2, lb2 = assembly(live, lane, "E", 300, mated=False)
    live.esc_to_idle()
    live.select(lb2)
    u0 = live.undo() or 0
    live.open_tool("FoamCAD_AssemblyDuplicate", wait_ms=2000)
    moved = wait_for(lambda: live.active().get("options_tool") == "Move", 8)
    lane.check(bool(moved) and (live.undo() or 0) == u0 + 1,
               "BUG-3476: with no mate on the occurrence it duplicates (one undo step) and opens Move",
               "tool %s undo %s -> %s" % (live.active().get("options_tool"), u0, live.undo()))
    live.esc_to_idle()


def scenario(live, lane):
    live.c.tool("view_set", camera="iso", fit="all")
    only = os.environ.get("W7X16_PARTS", "").split(",")
    for part in (top_level, appearance, agent_buttons, bbox, invalid_values, duplicate):
        if only != [""] and part.__name__ not in only:
            continue
        try:
            part(live, lane)
        except Exception as exc:  # noqa: BLE001 - one part's crash is its failed check, the rest still run
            lane.check(False, "%s ran" % part.__name__, "%s: %s" % (type(exc).__name__, exc))
        try:
            live.esc_to_idle()
        except Exception:  # noqa: BLE001
            pass
    lane.note("input retries: %s" % (getattr(live, "retries", [])[:10],))


L.run(scenario, "w7x16_rows", timeout=900)
