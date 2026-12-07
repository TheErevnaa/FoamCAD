# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W4-FW, BUG-3201 / BUG-3202: the live-check helper reaches a ribbon tool right after a drawing page opens.

Baseline faults (W3-F live runs): ``p24_live.open_tool`` clicked the first tab of an action's ribbon index; Make
Drawing is on the Measure tab too, in a group the layout hides while the Drawing tab shows, so the click found only a
hidden copy (BUG-3202, the W3-F check overrode the index by hand); and right after a page was opened by a double click
the tool button was reported hidden for a moment (BUG-3201, the W3-F check retried five times).
Acceptance: with neither work-around, ``open_tool`` opens Base View and Make Drawing on their panels right after the
page view opens, and Esc closes each with no undo step.
Run: python <gui_slot.py> p24-fw --runtime b --script Test/fw_ribbon_places_p24_gui_check.py --json <out.json>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from p24_live import on_gui  # noqa: E402
import FoamApp as App  # noqa: E402


def scenario(live, lane):
    live.esc_to_idle()
    doc = live.made["document"]
    solid = live.feature("FWPart", lambda Part, V: Part.makeBox(60, 40, 20))
    ok, made = live.ex("DRAWING.NEW_SHEET", name="FWSheet", template="A3_Landscape_titleblock")
    lane.check(ok, "fixture: a title-block sheet", str(made)[:200])
    sheet = on_gui(lambda: [o.Name for o in App.getDocument(doc).Objects if o.TypeId == "TechDraw::DrawPage"][0])
    places = [p[0] for p in live.ribbon_all.get("FoamCAD_DrawingMake", ())]
    lane.note("Make Drawing places: %s; first: %s" % (places, live.ribbon["FoamCAD_DrawingMake"][0]))
    for action, select in (("FoamCAD_DrawingBaseView", (solid,)), ("FoamCAD_DrawingMake", (solid,))):
        live.esc_to_idle()

        def open_page(_doc):
            import FoamGui
            FoamGui.getDocument(doc).getObject(sheet).doubleClicked()  # the page view opens (fixture set-up)
            return FoamGui.activeWorkbench().name()
        lane.note("page opened; workbench %s" % on_gui(lambda: open_page(None)))
        live.select(*select)
        undo = on_gui(lambda: App.getDocument(doc).UndoCount)
        out, err = live.open_tool(action)
        tool = live.active().get("options_tool")
        lane.check(not err and tool is not None, "%s: open_tool opens its panel right after the page opens" % action,
                   "open: %s; options_tool=%s" % (str(out)[:200], tool))
        live.shot("%s-panel" % action)
        live.keys("Escape", wait_ms=800)
        lane.check(not live.active().get("options_tool") and on_gui(lambda: App.getDocument(doc).UndoCount) == undo,
                   "%s: Esc closes the panel with no undo step" % action)
    live.esc_to_idle()


L.run(scenario, "fw_ribbon_places", timeout=600)
