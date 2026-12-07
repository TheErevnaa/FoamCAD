# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2739 (High; confirmed by the lane's second pass only): Pull never applies a hidden remembered draft.

Baseline fault (PLAN-023 L1-002/L1-019): Draft in the collapsed Advanced group is remembered: a second Pull with only
distance 5 opened with a hidden draft of 10 and built PullTaper 9828.85 instead of a 10000 straight pull.
Acceptance (PLAN-024 wave 1, lane 1-H, decision D5): a hidden option is never applied silently: a remembered
non-default value in a collapsed group expands and marks the group, or is not remembered.

Steps (input tools; picks of Face6 are fixture set-up): Pull 1 on Box1 (20 mm cube) with the Advanced group opened,
draft 10 and distance 5, Done. Pull 2 on Box2 (20 mm cube) types only distance 5, Done. Pull 2 passes when its draft
field opened at 0, or opened visible (group expanded) showing the remembered value; and when the draft was hidden
the result must be the straight pull, total volume 10000 mm3.
Run: python <gui_slot.py> <token> --runtime baseline --script Test/bug2739_pull_hidden_draft_p24_gui_check.py ...
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def number(text):
    try:
        return float(str(text).replace(",", ".").split()[0])
    except (ValueError, IndexError):
        return None


def volume_right_of(x0):
    def read(doc):
        import FoamGui
        total, names = 0.0, []
        for o in doc.Objects:
            shape = getattr(o, "Shape", None)
            vo = FoamGui.getDocument(doc.Name).getObject(o.Name)
            if shape is None or not shape.Solids or vo is None or not vo.Visibility:
                continue
            if shape.BoundBox.XMin >= x0 - 1e-6:
                total += shape.Volume
                names.append(o.Name)
        return round(total, 3), names
    return read


def open_advanced(live):
    panel = live.panel()
    btn = next((f for f in panel.get("fields") or [] if f.get("kind") == "button" and f.get("visible")
                and "dvanced" in str(f.get("text") or f.get("label") or "")), None)
    if btn is not None and not btn.get("value"):
        live.ptr(action="click", widget=panel.get("objectName") or L.DOCK_NAME, item=btn.get("text") or "Advanced",
                 wait_ms=600)
    return btn, live.field("draft")


def scenario(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box1", length=mm(20), width=mm(20), height=mm(20))
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box2", length=mm(20), width=mm(20), height=mm(20),
            position=[mm(100), mm(0), mm(0)])
    # Pull 1: draft 10 set in the Advanced group
    live.esc_to_idle()
    live.select("Box1.Face6")
    live.open_tool("FoamCAD_Pull")
    # distance first: a Tab out of the draft field scrolls the panel, so a distance typed after it went to the draft
    live.set_field("distance", "5 mm")
    adv, draft = open_advanced(live)
    lane.note("Advanced control: %s; draft field after opening it: %s" % (adv, draft))
    live.set_field("draft", "10")
    d1 = live.field("draft")
    lane.note("Pull 1 draft field before Done: %s" % d1)
    if not lane.check(d1 is not None and number(d1.get("value")) == 10.0,
                      "fixture: Pull 1 has draft 10 typed in the opened Advanced group", d1):
        return
    live.commit("Done", wait_ms=3000)
    live.esc_to_idle()
    # Pull 2: only the distance
    live.select("Box2.Face6")
    live.open_tool("FoamCAD_Pull")
    panel = live.panel()
    d2 = live.field("draft", panel)
    live.shot("pull2-open")
    shown = number(d2.get("value")) if d2 else None
    visible = bool(d2 and d2.get("visible"))
    lane.note("Pull 2 draft field on open: %s" % d2)
    lane.check(d2 is not None, "Pull 2 has a draft field")
    lane.check(shown == 0 or visible, "a remembered draft is not hidden: draft opens at 0 or visible with its value",
               "draft value %r, visible %s" % (d2.get("value") if d2 else None, visible))
    live.set_field("distance", "5 mm")
    live.commit("Done", wait_ms=3000)
    live.esc_to_idle()
    vol, names = live.gui(volume_right_of(50))
    live.shot("pull2-after")
    if not visible:
        lane.check(abs(vol - 10000.0) < 1e-2, "Pull 2 with only distance 5 builds the straight pull (10000 mm3)",
                   "volume %s of %s" % (vol, names))
    else:
        lane.note("draft was visible on Pull 2 (volume %s of %s)" % (vol, names))


L.run(scenario, "bug2739_pull_hidden_draft_p24_gui_check")
