# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-FQ (live), BUG-3197: Hatch leaves its base shape shown, as the stock Draft Hatch does.

Lead decision (register): follow the stock Draft Hatch (the base stays visible; no product change), with a check.
GUI: a rectangle picked, Draft_Hatch from the ribbon, Enter (the task panel's OK): one undo step, a Hatch is made,
the rectangle stays shown. MCP: DRAFT.HATCH on a second rectangle leaves it shown too (route: same visibility).
Run: python <gui_slot.py> <token> --runtime b --script Test/bug3197_hatch_base_visible_gui_check.py --json <out>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def state(_doc):
    import FoamApp
    import FoamGui
    doc = FoamApp.ActiveDocument
    out = {}
    for obj in doc.Objects:
        view = FoamGui.getDocument(doc.Name).getObject(obj.Name)
        out[obj.Name] = {"type": type(getattr(obj, "Proxy", None)).__name__, "label": obj.Label,
                         "visible": bool(view.Visibility) if view is not None else None,
                         "base": getattr(getattr(obj, "Base", None), "Name", None)}
    return out


def scenario(live, lane):
    mm = live.mm
    for name, x in (("RectG", 0.0), ("RectM", 60.0)):
        ok, out = live.ex("DRAFT.DRAW", kind="rectangle", points=[[mm(x), mm(0), mm(0)]], width=mm(40),
                          height=mm(20), name=name)
        lane.check(ok, "fixture: rectangle %s" % name, out)
    before = live.gui(state)
    lane.note("objects: %s" % before)
    by_label = {v["label"]: n for n, v in before.items()}
    gui_rect, mcp_rect = by_label.get("RectG"), by_label.get("RectM")
    lane.check(bool(gui_rect and mcp_rect), "fixture: both rectangles found by label", by_label)

    live.select(gui_rect)
    undo0 = live.undo()
    live.open_tool("Draft_Hatch", wait_ms=2000)
    lane.check(bool(live.active().get("task_dialog")), "GUI: Draft_Hatch opens its task panel on the picked "
               "rectangle", live.active())
    live.keys("Return", wait_ms=2500)
    time.sleep(1.0)
    after = live.gui(state)
    hatches = [n for n, v in after.items() if v["base"] == gui_rect]
    lane.check(live.undo() == undo0 + 1 and len(hatches) == 1,
               "GUI: Enter makes one Hatch of the rectangle in one undo step", (undo0, live.undo(), hatches))
    lane.check(after.get(gui_rect, {}).get("visible") is True,
               "BUG-3197 GUI: the hatched rectangle stays shown (stock Draft Hatch behaviour)", after.get(gui_rect))
    live.esc_to_idle()

    ok, out = live.ex("DRAFT.HATCH", object=mcp_rect)
    after2 = live.gui(state)
    lane.check(ok and after2.get(mcp_rect, {}).get("visible") is True,
               "BUG-3197 MCP: DRAFT.HATCH leaves its rectangle shown", (out if not ok else "", after2.get(mcp_rect)))
    lane.check(after.get(gui_rect, {}).get("visible") == after2.get(mcp_rect, {}).get("visible"),
               "route: GUI Hatch and DRAFT.HATCH leave the base in the same state",
               (after.get(gui_rect), after2.get(mcp_rect)))


L.run(scenario, "bug3197_hatch_base_visible_gui_check", timeout=600)
