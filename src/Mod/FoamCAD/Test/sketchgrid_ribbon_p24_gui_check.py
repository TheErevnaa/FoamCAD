# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-I, BUG-2813 / BUG-2947: the sketch grid from the ribbon, and toggles that show their state.

BUG-2813: Sketch > Grid held only "Snap". It now holds Show Grid, Auto Spacing, Grid Spacing... and Snap to Grid.
Driven with input_pointer / input_keys on a sketch in edit:
* Show Grid and Auto Spacing flip the sketch's view property, one undo step each, and their entries carry a check
  mark that matches the property;
* Grid Spacing opens the options panel (D9): Esc closes it with no change and no undo step; 0 is refused with a
  reason; Enter commits one undo step; a click on empty canvas commits the typed value;
* Snap to Grid flips the Sketcher snap preference (no undo step: a setting) and its entry shows the state;
* route_diff: the same view properties set through CAD.DISPLAY.SET over MCP give the same state as the GUI route.
BUG-2947: Drafting > Snap Lock's menu entries (Angle ... Working Plane) and the snap buttons are checkable and show
whether each snap is on (the snapper's active list); clicking Angle Snap flips it and its check mark.

Fixtures over MCP (facade): two sketches on XY. Entering edit and the camera are fixture set-up on the GUI thread;
view properties, preferences, the undo count and widget check states are read on the GUI thread.
Run: python <gui_slot.py> <token> --runtime j --script Test/sketchgrid_ribbon_p24_gui_check.py --json <out>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

SNAP = "User parameter:BaseApp/Preferences/Mod/Sketcher/Snap"
GRID = "FoamCADRibbon_Sketcher_Grid"
SNAP_LOCK = "FoamCADRibbon_Draft_Snap_Lock"
SNAP_ENTRIES = (("Angle Snap", "Angle"), ("Extension Snap", "Extension"), ("Parallel Snap", "Parallel"),
                ("Special Snap", "Special"), ("Dimension Snap", "Dimensions"),
                ("Working Plane Snap", "WorkingPlane"))
SNAP_BUTTONS = ("Endpoint", "Midpoint", "Center", "Intersection", "Perpendicular", "Near", "Ortho", "Grid")


def arm(name):
    def go(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        gdoc = FoamGui.getDocument(doc.Name)
        if gdoc.getInEdit() is not None:
            gdoc.resetEdit()
        gdoc.setEdit(name)
        view = gdoc.ActiveView
        animated = view.isAnimationEnabled()
        view.setAnimationEnabled(False)  # a turn still running moves the camera set below
        view.viewTop()
        view.setAnimationEnabled(animated)
        view.setCameraType("Orthographic")
        view.getCameraNode().height.setValue(60)
        view.getCameraNode().position.setValue(0, 0, 100)
        return gdoc.getInEdit() is not None
    return go


def panel_texts(_doc):
    """The visible label texts of the options panel (its status line and the notes beside fields)."""
    import FoamGui
    from PySide6 import QtWidgets
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    if dock is None:
        return []
    return [w.text() for w in dock.findChildren(QtWidgets.QLabel) if w.isVisible() and w.text().strip()]


def state(name):
    def read(doc):
        import FoamApp
        vobj = doc.getObject(name).ViewObject
        return {"ShowGrid": bool(vobj.ShowGrid), "GridAuto": bool(vobj.GridAuto),
                "GridSize": round(float(vobj.GridSize.Value), 6), "undo": doc.UndoCount,
                "snap": FoamApp.ParamGet(SNAP).GetBool("SnapToGrid", False)}
    return read


def leave(doc):
    import FoamGui
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()


def snaps(_doc):
    import FoamGui
    return list(getattr(getattr(FoamGui, "Snapper", None), "active_snaps", None) or [])


def button_states(_doc):
    """objectName -> (checkable, checked) of the Drafting snap buttons and Snap Lock's menu entries."""
    import FoamGui
    from PySide6 import QtGui, QtWidgets
    out = {}
    window = FoamGui.getMainWindow()
    for button in window.findChildren(QtWidgets.QToolButton):
        name = button.objectName()
        if name.startswith("FoamCADRibbon_Draft_Snap_"):
            out[name] = (button.isCheckable(), button.isChecked())
    for action in window.findChildren(QtGui.QAction):
        name = action.objectName()
        if name.startswith("FoamCADRibbonMenu_Draft_Snap_"):
            out[name] = (action.isCheckable(), action.isChecked())
    return out


def entry_checked(entries, label):
    found = L.Live.entry(entries, label)
    return None if found is None else found.get("checked")


def scenario(live, lane):
    live.esc_to_idle()
    for name in ("SG1", "SG2"):
        if not lane.check(live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")[0], "fixture %s" % name):
            return
    live.gui(arm("SG1"))
    live.tab(live.ribbon["Sketcher_Grid"][0])

    # ---- BUG-2813: the menu
    s0 = live.gui(state("SG1"))  # read before the menu opens: an open menu's own event loop serves no read
    entries, _ = live.open_menu(GRID, want="Show Grid")
    labels = [str(e.get("text", "")).replace("&", "") for e in entries]
    lane.note("Grid menu: %s" % entries)
    for label in ("Show Grid", "Auto Spacing", "Grid Spacing...", "Snap to Grid", "Snap"):
        lane.check(label in labels, "Sketch > Grid has '%s'" % label, labels)
    lane.check(entry_checked(entries, "Show Grid") is s0["ShowGrid"],
               "Show Grid's check mark matches ShowGrid (%s)" % s0["ShowGrid"], entry_checked(entries, "Show Grid"))
    lane.check(entry_checked(entries, "Auto Spacing") is s0["GridAuto"],
               "Auto Spacing's check mark matches GridAuto (%s)" % s0["GridAuto"],
               entry_checked(entries, "Auto Spacing"))
    lane.check(entry_checked(entries, "Snap to Grid") is s0["snap"],
               "Snap to Grid's check mark matches the preference (%s)" % s0["snap"],
               entry_checked(entries, "Snap to Grid"))
    if entries:
        live.keys("Escape", wait_ms=300)

    # ---- toggles: one undo step each, Ctrl+Z restores
    for label, prop in (("Show Grid", "ShowGrid"), ("Auto Spacing", "GridAuto")):
        before = live.gui(state("SG1"))
        found, clicked = live.pick(GRID, label)
        after = live.gui(state("SG1"))
        lane.check(found is not None and clicked is not None, "%s: the entry was clicked" % label, found)
        lane.check(after[prop] is (not before[prop]), "%s flips %s (%s -> %s)" % (label, prop, before[prop],
                                                                                 after[prop]))
        lane.check(after["undo"] == before["undo"] + 1, "%s: one undo step (%s -> %s)" % (label, before["undo"],
                                                                                         after["undo"]))
        entries, _ = live.open_menu(GRID, want=label)
        lane.check(entry_checked(entries, label) is after[prop], "%s: the check mark follows (%s)" % (label,
                                                                                                    after[prop]),
                   entry_checked(entries, label))
        if entries:
            live.keys("Escape", wait_ms=300)
        live.keys("Ctrl+Z", target="view", wait_ms=800)
        undone = live.gui(state("SG1"))
        lane.check(undone[prop] is before[prop] and undone["undo"] == before["undo"],
                   "%s: one Ctrl+Z restores %s" % (label, prop), undone)

    # ---- Grid Spacing (D9)
    def open_spacing():
        live.esc_to_idle(limit=3)
        live.pick(GRID, "Grid Spacing...")
        return live.panel()

    base = live.gui(state("SG1"))
    panel = open_spacing()
    lane.check(live.has_key("spacing", panel) and live.has_key("auto", panel),
               "Grid Spacing opens a panel with Spacing and Auto spacing", sorted(live.field_keys(panel)))
    live.shot("spacing-panel")
    live.set_field("spacing", "7", then="")
    live.keys("Escape", wait_ms=800)
    esc = live.gui(state("SG1"))
    lane.check(not live.active().get("options_tool"), "Esc closes the Grid Spacing panel in one press",
               live.active())
    lane.check(esc["GridSize"] == base["GridSize"] and esc["undo"] == base["undo"],
               "Esc: no change, no undo step", esc)

    open_spacing()
    live.set_field("spacing", "0", then="Return", verify=False)
    refused = live.gui(state("SG1"))
    lane.check(refused["GridSize"] == base["GridSize"] and refused["undo"] == base["undo"],
               "a spacing of 0 is refused (no change, no undo step)", refused)
    reason = " | ".join(live.gui(panel_texts))
    lane.check("0" in reason and ("more than" in reason or "least" in reason or "minimum" in reason
                                  or "range" in reason.lower()), "the refusal shows a reason", reason[:600])
    live.esc_to_idle(limit=3)

    open_spacing()
    live.set_field("spacing", "5", then="")
    live.tick("auto", False)
    live.keys("Return", wait_ms=1200)
    lane.note("after Enter the panel says: %s" % " | ".join(live.gui(panel_texts)))
    live.wait_closed(10)
    enter = live.gui(state("SG1"))
    lane.check(enter["GridSize"] == 5.0 and enter["GridAuto"] is False,
               "Enter commits the typed spacing and Auto off (5 mm, auto False)", enter)
    lane.check(enter["undo"] == base["undo"] + 1, "Enter: one undo step (%s -> %s)" % (base["undo"], enter["undo"]))

    live.esc_to_idle(limit=3)
    open_spacing()
    live.set_field("spacing", "4", then="")
    live.ptr(action="click", point=[22, -17, 0], wait_ms=1200)  # empty canvas, away from the sketch axes
    live.wait_closed(5)
    canvas = live.gui(state("SG1"))
    lane.check(canvas["GridSize"] == 4.0, "a click on empty canvas commits the typed spacing (4 mm)", canvas)
    lane.check(canvas["undo"] == enter["undo"] + 1, "the canvas click: one undo step (%s -> %s)"
               % (enter["undo"], canvas["undo"]))
    live.esc_to_idle(limit=3)

    # ---- Snap to Grid: a preference
    before = live.gui(state("SG1"))
    live.pick(GRID, "Snap to Grid")
    flipped = live.gui(state("SG1"))
    lane.check(flipped["snap"] is (not before["snap"]), "Snap to Grid flips the preference (%s -> %s)"
               % (before["snap"], flipped["snap"]))
    lane.check(flipped["undo"] == before["undo"], "Snap to Grid records no undo step (a setting)")
    entries, _ = live.open_menu(GRID, want="Snap to Grid")
    lane.check(entry_checked(entries, "Snap to Grid") is flipped["snap"], "Snap to Grid's check mark follows",
               entry_checked(entries, "Snap to Grid"))
    if entries:
        live.keys("Escape", wait_ms=300)
    live.pick(GRID, "Snap to Grid")
    lane.check(live.gui(state("SG1"))["snap"] is before["snap"], "Snap to Grid flips back")

    # ---- route_diff: the GUI result above against CAD.DISPLAY.SET over MCP on SG2
    gui_props = {k: canvas[k] for k in ("ShowGrid", "GridAuto", "GridSize")}
    ok, reply = live.ex("CAD.DISPLAY.SET", objects=["SG2"],
                        properties={"ShowGrid": gui_props["ShowGrid"], "GridAuto": gui_props["GridAuto"],
                                    "GridSize": live.mm(gui_props["GridSize"])})
    mcp = live.gui(state("SG2"))
    mcp_props = {k: mcp[k] for k in ("ShowGrid", "GridAuto", "GridSize")}
    lane.check(ok, "MCP: CAD.DISPLAY.SET commits on a sketch's grid properties", str(reply)[:300])
    lane.check(mcp_props == gui_props, "route_diff GUI vs MCP: same grid properties", {"gui": gui_props,
                                                                                        "mcp": mcp_props})
    live.gui(leave)

    # ---- BUG-2947: Drafting snaps show their state
    live.esc_to_idle()
    live.tab(live.ribbon["Draft_Snap_Lock"][0])
    active = live.gui(snaps)  # read before the menu opens, as s0 above
    entries, _ = live.open_menu(SNAP_LOCK, want="Angle Snap")
    lane.note("snapper active: %s" % active)
    for label, snap in SNAP_ENTRIES:
        lane.check(entry_checked(entries, label) is (snap in active),
                   "Snap Lock > %s is checkable and shows %s" % (label, snap in active),
                   entry_checked(entries, label))
    if entries:
        live.keys("Escape", wait_ms=300)
    states = live.gui(button_states)
    lane.note("snap controls: %s" % states)
    for snap in SNAP_BUTTONS + ("Lock",):
        got = states.get("FoamCADRibbon_Draft_Snap_" + snap)
        lane.check(got == (True, snap in active), "the %s snap button is checkable and shows %s" % (
            snap, snap in active), got)
    before = "Angle" in live.gui(snaps)
    live.pick(SNAP_LOCK, "Angle Snap")
    after = "Angle" in live.gui(snaps)
    lane.check(after is (not before), "Angle Snap flips the snap (%s -> %s)" % (before, after))
    entries, _ = live.open_menu(SNAP_LOCK, want="Angle Snap")
    lane.check(entry_checked(entries, "Angle Snap") is after, "Angle Snap's check mark follows (%s)" % after,
               entry_checked(entries, "Angle Snap"))
    if entries:
        live.keys("Escape", wait_ms=300)
    live.pick(SNAP_LOCK, "Angle Snap")
    lane.check(("Angle" in live.gui(snaps)) is before, "Angle Snap flips back")
    live.shot("drafting-snaps")


L.run(scenario, "sketchgrid_ribbon", timeout=800)
