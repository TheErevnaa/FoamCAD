# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 2 lane 2-C, live: menus, minibar, gestures, shortcuts, search and the status bar.

Run through ``Distribution/gui_slot.py --script Test/p24_w2c_menus_p24_gui_check.py``; driven through the MCP input
tools only (``p24_live``). Rows: BUG-2806, 2807 (datum / sketch / sketch-edge menus and minibar), 2879 (menu height),
2880 (Select-through once each), 2881 (standard-menu row), 2815 (Esc clears the selection), 2891 (Ctrl/Shift+right
click), 2893 (shortcut conflicts), 2898 (Find command is non-modal), 2890 (pick cursor, hover readout), 2899 (minibar
on faces of two bodies), 2900 (linked face warning).
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

BODY_ONLY = {"Subtract", "Split", "Make Component", "Name Volume", "Auto-Prep", "Cap Openings"}
MENU = "FoamCADViewportMenu"


def fixture(doc):
    import FoamApp
    import FoamGui
    import Part
    V = FoamApp.Vector
    plane = doc.addObject("Part::DatumPlane", "DPlane")
    plane.Placement = FoamApp.Placement(V(70, 10, 0), FoamApp.Rotation())
    sketch = doc.getObject("Sk")
    sketch.addGeometry(Part.LineSegment(V(0, -40, 0), V(30, -40, 0)), False)
    link = doc.addObject("App::Link", "Lnk")
    link.LinkedObject = doc.getObject("Box")
    link.Placement = FoamApp.Placement(V(-60, 0, 0), FoamApp.Rotation())
    doc.recompute()
    FoamGui.ActiveDocument.ActiveView.viewIsometric()
    FoamGui.SendMsgToActiveView("ViewFit")
    return [o.Name for o in doc.Objects]


def selection(_doc):
    import FoamGui
    return [(e.ObjectName, tuple(e.SubElementNames)) for e in FoamGui.Selection.getSelectionEx("", 0)]


def clear(_doc):
    import FoamGui
    FoamGui.Selection.clearSelection()


def minibar_rows(_doc):
    """The rows the minibar shows for the current selection (its own `actions_for_entries`), and whether it is up."""
    from PySide6 import QtWidgets
    import FoamGui
    from Gui.minibar import actions_for_entries
    bar = FoamGui.getMainWindow().findChild(QtWidgets.QToolBar, "FoamCADMiniBar")
    shown = [a.text() for a in bar.actions() if a.isVisible() and a.text()] if bar is not None and bar.isVisible()         else None
    return {"rows": [r[0] for r in actions_for_entries(FoamGui.Selection.getSelectionEx("", 0))], "shown": shown}


def view_state(_doc):
    """The 3D view's cursor shape, the hover readout and the camera (reads only)."""
    from PySide6 import QtWidgets
    import FoamGui
    from Gui.input_context import is_model_viewport
    views = [w for w in QtWidgets.QApplication.allWidgets() if is_model_viewport(w) and w.isVisible()]
    hover = FoamGui.getMainWindow().findChild(QtWidgets.QLabel, "FoamCADHoverReadout")
    return {"cursor": [int(v.cursor().shape().value) for v in views],
            "hover": hover.text() if hover is not None else None,
            "camera": FoamGui.ActiveDocument.ActiveView.getCamera()}


def conflicts(_doc):
    from Gui import shortcuts
    return shortcuts.find_conflicts(shortcuts.rows())


def f11_state(_doc):
    import FoamApp
    import FoamGui
    from Gui import shortcuts
    stored = sorted(FoamApp.ParamGet("User parameter:BaseApp/Preferences/Shortcut").GetStrings())
    owners = shortcuts.find_conflicts(shortcuts.rows()).get("F11", [])
    plan = shortcuts.reassign_plan(shortcuts.rows(), set(stored))  # read only: the check must not fix it
    info = {}
    for name in ("Std_MacroStepInto", "Std_FullScreen", "Std_ViewFullscreen"):
        try:
            info[name] = FoamGui.Command.get(name).getInfo().get("shortcut")
        except Exception as exc:  # noqa: BLE001
            info[name] = "missing (%s)" % type(exc).__name__
    from Gui import gestures
    return {"owners": owners, "stored": stored, "plan": plan, "shortcut": info, "at_install": gestures._RESOLVED[0],
            "seen": shortcuts.LAST_RESOLVE}


def replay_count(_doc):
    import FoamGui
    from Gui import gestures
    flt = gestures._FILTER[0]
    try:
        style = str(FoamGui.ActiveDocument.ActiveView.getNavigationType())
    except Exception as exc:  # noqa: BLE001
        style = repr(exc)
    return {"replays": getattr(flt, "replays", None), "style": style}


def navigates(_doc):
    import FoamGui
    from Gui import gestures
    return gestures.chord_navigates(str(FoamGui.ActiveDocument.ActiveView.getNavigationType()), "Ctrl")


def modal_state(_doc):
    from PySide6 import QtWidgets
    dialog = next((w for w in _qt_live.top_level_widgets()
                   if w.objectName() == "FoamCADFindCommand" and w.isVisible()), None)
    return {"open": dialog is not None, "modal": QtWidgets.QApplication.activeModalWidget() is not None,
            "dialog_modal": bool(dialog is not None and dialog.isModal())}


def texts(entries):
    return [str(e.get("text", "")).replace("&", "") for e in entries]


def scenario(live, lane):
    mm = live.mm
    ok = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(20), width=mm(20), height=mm(20))[0]
    ok &= live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box2", length=mm(20), width=mm(20), height=mm(20),
                  position=[mm(30), mm(0), mm(0)])[0]
    ok &= live.ex("CAD.SKETCH.CREATE", name="Sk", plane="XY")[0]
    if not lane.check(ok, "fixture: two boxes and a sketch through the facade"):
        return
    lane.note("objects: %s" % live.gui(fixture))
    live.esc_to_idle()
    live.gui(clear)

    def menu_at(point, modifiers=None):
        """Right-click at a world point and read the menu; returns (entries, probe geometry)."""
        entries, geo = [], {}
        for _attempt in range(4):
            kw = {"modifiers": modifiers} if modifiers else {}
            live.ptr(action="click", point=point, button="right", wait_ms=900, **kw)
            entries = live.menu_entries()
            probe = live.c.tool("input_probe", widget=MENU)[0]
            geo = ((probe or {}).get("widget") or {}).get("geometry") or {}
            if entries and geo:  # BUG-3071: another application coming to the front closes the menu in between
                break
        return entries, geo

    def close_menu():
        for _ in range(3):
            if not live.menu_entries():
                return
            live.keys("Escape", wait_ms=400)

    # -- BUG-2879 / 2881 / 2880: the face menu ------------------------------------------------------------------
    top = [10, 10, 20]
    entries, geo = menu_at(top)
    shown = texts(entries)
    live.shot("face-menu")
    lane.note("face menu (%d rows): %s" % (len(shown), shown))
    lane.check(bool(entries), "BUG-2879: right-click on a face opens the FoamCAD menu")
    lane.check(bool(geo) and 0 < geo.get("height", 9999) <= 768,
               "BUG-2879: the viewport menu is at most 768 px tall (%s)" % geo.get("height"), geo)
    lane.check(len([t for t in shown if t]) <= 30, "BUG-2879: the face menu has at most 30 rows (%d)" % len(shown))
    lane.check("Use the standard view menu" in shown and not any("native RMB" in t for t in shown),
               "BUG-2881: the switch row reads 'Use the standard view menu'", shown[-3:])
    through = live.entry(entries, "Select through")
    if through is not None:
        for _attempt in range(8):
            out, _err = live.ptr(action="click", item=through.get("text"), wait_ms=700)
            menus = live.ui().get("menus") or []
            # BUG-3071: another application coming to the front closed the menus: they are opened again
            if menus or (out and not out.get("error") and not out.get("menus_closed_by_activation")):
                break
            menu_at(top)
        menu = next((m for m in reversed(menus) if m.get("objectName") != MENU), None)  # the open submenu
        lane.note("open menus: %s" % [(m.get("objectName"), m.get("title")) for m in menus])
        sub = texts(menu.get("entries") or []) if menu is not None else []
        lane.note("Select through: %s" % sub)
        lane.check(bool(sub) and len(sub) == len(set(sub)), "BUG-2880: Select through lists each candidate once", sub)
    else:
        lane.note("BUG-2880: no Select through row at this point (fewer than two candidates)")
    close_menu()

    # -- BUG-2806: a datum plane ---------------------------------------------------------------------------------
    live.gui(clear)
    entries, _ = menu_at([70, 10, 0])
    shown = texts(entries)
    live.shot("datum-menu")
    lane.note("datum menu: %s" % shown)
    lane.check(any(t.startswith("Datum:") for t in shown), "BUG-2806: the datum plane's menu says Datum", shown[:2])
    lane.check(not (BODY_ONLY & set(shown)), "BUG-2806: no body operations on a datum plane",
               sorted(BODY_ONLY & set(shown)))
    close_menu()

    # -- BUG-2807: a sketch edge and the minibar ----------------------------------------------------------------
    live.gui(clear)
    entries, _ = menu_at([15, -40, 0])
    shown = texts(entries)
    live.shot("sketch-edge-menu")
    lane.note("sketch edge menu: %s" % shown)
    lane.check(any(t.startswith("Sketch edge:") for t in shown), "BUG-2807: a sketch edge's menu says Sketch edge",
               shown[:2])
    lane.check(not ({"Round", "Chamfer", "Edge Ring", "Edge Loop"} & set(shown)),
               "BUG-2807: no solid-edge tools on a sketch edge")
    lane.check("Edit sketch" in shown, "BUG-2807: the sketch edge offers Edit sketch")
    close_menu()
    live.gui(clear)
    live.ptr(action="click", point=[15, -40, 0], wait_ms=1200)
    rows = live.gui(minibar_rows)
    lane.note("minibar on the sketch edge: %s (selection %s)" % (rows, live.gui(selection)))
    lane.check(bool(rows["rows"]) and not ({"Round", "Chamfer"} & set(rows["rows"])),
               "BUG-2807: the minibar offers no Round/Chamfer on a sketch edge", rows)

    # -- BUG-2899: faces of two bodies, minibar --------------------------------------------------------------
    live.gui(clear)
    live.ptr(action="click", point=[10, 10, 20], wait_ms=600)
    live.ptr(action="click", point=[40, 10, 20], modifiers=["ctrl"], wait_ms=1200)
    sel = live.gui(selection)
    rows = live.gui(minibar_rows)
    lane.note("faces on two bodies: %s; minibar %s" % (sel, rows))
    lane.check(len(sel) == 2 and {"Offset", "Fill"} <= set(rows["rows"]),
               "BUG-2899: faces on two bodies get Offset and Fill on the minibar", rows)

    # -- BUG-2815: Esc clears the selection with no tool --------------------------------------------------------
    live.gui(clear)
    live.ptr(action="click", point=[10, 10, 20], wait_ms=800)
    before = live.gui(selection)
    live.keys("Escape", target="view", wait_ms=800)
    after = live.gui(selection)
    lane.check(bool(before) and not after, "BUG-2815: Esc in the view with no tool clears the selection",
               "%s -> %s" % (before, after))

    # -- BUG-2891: Ctrl / Shift + right click -------------------------------------------------------------------
    for mod in ("ctrl", "shift"):
        live.gui(clear)
        entries, _ = menu_at(top, modifiers=[mod])
        shown = texts(entries)
        lane.note("%s+right click: %s" % (mod, shown[:4]))
        lane.check(any(t.startswith("Face:") for t in shown), "BUG-2891: %s+right click opens the FoamCAD menu" % mod,
                   shown[:4])
        close_menu()
    camera = live.gui(view_state)["camera"]
    replays = live.gui(replay_count)
    live.ptr(action="drag", path=[[10, 10, 20], [40, 30, 20]], button="right", modifiers=["ctrl"], wait_ms=900)
    after_drag = live.menu_entries()
    names = [m.get("objectName") for m in live.ui().get("menus") or []]
    lane.note("after the Ctrl+right drag, menu rows: %s" % texts(after_drag or [])[:4])
    close_menu()
    moved = live.gui(view_state)["camera"] != camera
    given_back = live.gui(replay_count)
    if live.gui(navigates):
        lane.check(not after_drag, "BUG-2891: a Ctrl+right drag opens no menu")
    else:
        # BUG-3122 (owner decision 2026-11-20): a style with no Ctrl+right navigation of its own (Blender, the shipped
        # default) gets the press back and answers as stock does, with its own menu; FoamCAD's never opens
        lane.check(MENU not in names and given_back["replays"] == replays["replays"] + 1,
                   "BUG-2891/3122: a Ctrl+right drag is given back to the style and opens no FoamCAD menu", names)
    lane.note("Ctrl+right drag moved the camera: %s; presses given back %s -> %s"
              % (moved, replays, live.gui(replay_count)))

    # -- BUG-2893: shortcut conflicts -----------------------------------------------------------------------------
    lane.note("F11 before the check: %s" % live.gui(f11_state))
    found = live.gui(conflicts)
    lane.note("shortcut conflicts: %s" % found)
    lane.check(not ({"Ctrl", "Esc", "F11"} & set(found)), "BUG-2893: no Ctrl / Esc / F11 shortcut conflict",
               sorted(found))
    lane.check(not found, "BUG-2893: the shortcut table has no conflict", sorted(found))

    # -- BUG-2898: Find command is non-modal ----------------------------------------------------------------------
    live.esc_to_idle()
    live.ptr(action="move", point=[10, 10, 20], wait_ms=200)
    live.keys("s", target="view", wait_ms=1200)
    state = live.gui(modal_state)
    live.shot("find-command")
    lane.check(state["open"] and not state["modal"] and not state["dialog_modal"],
               "BUG-2898: S opens Find command without a modal dialog", state)
    live.keys("Escape", widget="FoamCADFindCommand", wait_ms=600)
    lane.check(not live.gui(modal_state)["open"], "BUG-2898: Esc closes Find command")

    # -- BUG-2890: pick cursor and hover readout ----------------------------------------------------------------
    live.esc_to_idle()
    live.gui(clear)
    live.ptr(action="move", point=[10, 10, 20], wait_ms=700)
    hover = live.gui(view_state)["hover"]
    lane.check(bool(hover) and hover.endswith("of Box"), "BUG-2890: the status bar names the face under the pointer",
               hover)
    live.open_tool("FoamCAD_Pull", wait_ms=1500)
    live.ptr(action="move", point=[12, 12, 20], wait_ms=500)
    armed = live.active()
    cursor = live.gui(view_state)["cursor"]
    lane.note("Pull armed: %s; cursors %s" % (armed, cursor))
    lane.check(bool(armed.get("armed")) and 2 in cursor, "BUG-2890: an armed Pull shows the cross (pick) cursor",
               cursor)
    live.esc_to_idle()
    live.ptr(action="move", point=[14, 12, 20], wait_ms=500)
    cursor = live.gui(view_state)["cursor"]
    lane.check(2 not in cursor, "BUG-2890: back in Select the cross cursor is gone", cursor)

    # -- BUG-2900: a face of a link ---------------------------------------------------------------------------
    live.gui(clear)
    entries, _ = menu_at([-50, 10, 20])
    shown = texts(entries)
    live.shot("link-face-menu")
    lane.note("link face menu: %s" % shown[:4])
    warn = next((e for e in entries if str(e.get("text", "")).startswith("Shared definition")), None)
    lane.check(warn is not None and warn.get("enabled") is False,
               "BUG-2900: a linked face's menu warns that the definition is shared", shown[:4])
    close_menu()
    live.esc_to_idle()
    if getattr(live, "retries", None):
        lane.note("input retries: %s" % live.retries)


L.run(scenario, "p24_w2c_menus", timeout=800)
