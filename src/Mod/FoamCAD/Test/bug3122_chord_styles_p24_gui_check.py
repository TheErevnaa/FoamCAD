# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 OD-A, BUG-3122, live: Ctrl/Shift + right drag goes back to a non-CAD style's own stock behaviour.

Owner decision 2026-11-20. In Blender, Inventor and Revit (and the other non-CAD styles) a Ctrl or Shift right drag
is given back to the navigation style (the held press is replayed), not swallowed. CAD keeps FoamCAD's mapping (its
chords are replayed, BUG-2891) and OpenCascade keeps Shift + right drag swallowed. A still Ctrl+right click still
opens the FoamCAD menu. Driven through the MCP input tools only (``p24_live``).
Run: Distribution/gui_slot.py --script Test/bug3122_chord_styles_p24_gui_check.py
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

#: style -> {modifier: whether the drag must be given back}
CASES = (
    ("Blender", {"ctrl": True, "shift": True}),
    ("Inventor", {"ctrl": True, "shift": True}),
    ("Revit", {"ctrl": True, "shift": True}),
    ("Touchpad", {"ctrl": True}),
    ("CAD", {"ctrl": True, "shift": True}),
    ("OpenCascade", {"ctrl": True, "shift": False}),
)


def fixture(_doc):
    import FoamGui
    FoamGui.ActiveDocument.ActiveView.viewIsometric()
    FoamGui.SendMsgToActiveView("ViewFit")


def set_style(name):
    def apply(_doc):
        import FoamGui
        view = FoamGui.ActiveDocument.ActiveView
        view.setNavigationType("Gui::%sNavigationStyle" % name)
        return str(view.getNavigationType())
    return apply


def state(_doc):
    import FoamGui
    from Gui import gestures
    flt = gestures._FILTER[0]
    return {"replays": getattr(flt, "replays", None), "down": getattr(getattr(flt, "nav", None), "down", None),
            "camera": FoamGui.ActiveDocument.ActiveView.getCamera()}


def clear(_doc):
    import FoamGui
    FoamGui.Selection.clearSelection()


def scenario(live, lane):
    mm = live.mm
    ok = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(20), width=mm(20), height=mm(20))[0]
    if not lane.check(ok, "fixture: a box through the facade"):
        return
    live.gui(fixture)
    live.esc_to_idle()

    def close_menu():
        for _ in range(3):
            if not live.menu_entries():
                return
            live.keys("Escape", wait_ms=400)

    try:
        for style, mods in CASES:
            got = live.gui(set_style(style))
            lane.note("style %s -> %s" % (style, got))
            for mod, replayed in mods.items():
                live.gui(clear)
                close_menu()
                live.gui(fixture)  # CAD's Ctrl+right drag zooms: the next drag starts from the whole box again
                before = live.gui(state)
                live.ptr(action="drag", path=[[10, 10, 20], [14, 12, 20], [30, 25, 20], [45, 35, 20]],
                         button="right", modifiers=[mod], wait_ms=900)
                end = time.monotonic() + 5  # a slow repaint: the reply comes before the last moves and the release
                while live.gui(state)["down"] and time.monotonic() < end:
                    time.sleep(0.2)
                time.sleep(0.4)  # the menu opens after the release
                rows = [str(e.get("text", "")) for e in live.menu_entries()]
                after = live.gui(state)
                close_menu()
                given = (after["replays"] or 0) - (before["replays"] or 0)
                lane.note("%s %s+right drag: replays %s -> %s, buttons down %s, camera moved %s, menu rows %s"
                          % (style, mod, before["replays"], after["replays"], after["down"],
                             after["camera"] != before["camera"], rows[:3]))
                if replayed:
                    lane.check(given == 1, "BUG-3122: %s %s+right drag is given back to the style" % (style, mod),
                               "replays +%s" % given)
                else:
                    lane.check(given == 0, "BUG-3122: %s %s+right drag stays swallowed (FoamCAD mapping)"
                               % (style, mod), "replays +%s" % given)
                lane.check(not any(r.replace("&", "").startswith("Face:") for r in rows),
                           "BUG-3122: %s %s+right drag opens no FoamCAD menu" % (style, mod), rows[:3])
                lane.check(not after["down"], "BUG-3122: %s %s+right drag leaves no button down" % (style, mod),
                           after["down"])
            # a still Ctrl+right click is still FoamCAD's menu in the non-CAD styles
            if style in ("Blender", "Inventor", "Revit"):
                live.gui(clear)
                rows = []
                for _attempt in range(4):
                    live.ptr(action="click", point=[10, 10, 20], button="right", modifiers=["ctrl"], wait_ms=900)
                    rows = [str(e.get("text", "")).replace("&", "") for e in live.menu_entries()]
                    if rows:
                        break
                lane.check(any(r.startswith("Face:") for r in rows),
                           "BUG-3122: %s still Ctrl+right click opens the FoamCAD menu" % style, rows[:3])
                close_menu()
    finally:
        live.gui(set_style("CAD"))
        live.esc_to_idle()


L.run(scenario, "bug3122_chord_styles", timeout=600)
