# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2735 (Critical): Edit Dimension keeps the sign of a negative DistanceX (live).

Baseline fault (PLAN-023 L2-002, confirmed by V1): on a DistanceX of -20 the Edit Dimension card shows "0.0001 mm"
(the field minimum); Enter on that unchanged value sets DX=0.0001 and collapses the 20 mm line, one undo step.
Over MCP, CAD.SKETCH.CONSTRAINT.SET -30 works.
Acceptance (PLAN-024 wave 1, lane 1-A): Edit Dimension keeps the sign and never changes an untouched value.

Fixture over MCP (facade): sketch SN with the line (0,0)->(-20,0) and DistanceX DX=-20, as the L2 run. Entering
edit mode and selecting the constraint are fixture set-up on the GUI thread (a constraint label cannot be targeted
by a model point). The tool is then driven with input tools only: ribbon click, read the value field, click it and
press Enter unchanged; then reopen, type -30 and press Enter.
Run: python <gui_slot.py> <token> --runtime baseline --script Test/bug2735_edit_dimension_sign_p24_gui_check.py ...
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


def arm(doc):
    import FoamGui
    sk = doc.getObject("SN")
    j = next(i for i, c in enumerate(sk.Constraints) if c.Name == "DX")
    FoamGui.Selection.clearSelection()
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is None:
        gdoc.setEdit("SN")
    FoamGui.Selection.addSelection(doc.Name, "SN", "Constraint%d" % (j + 1))
    return j


def state(doc):
    sk = doc.getObject("SN")
    doc.recompute()
    j = next(i for i, c in enumerate(sk.Constraints) if c.Name == "DX")
    return sk.Constraints[j].Value, round(sum(e.Length for e in sk.Shape.Edges), 6)


def leave(doc):
    import FoamGui
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()


def scenario(live, lane):
    mm = live.mm
    P = lambda x, y: [mm(x), mm(y)]  # noqa: E731
    ok = live.ex("CAD.SKETCH.CREATE", name="SN", plane="XY")[0]
    ok = ok and live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch="SN", geometry="line", start=P(0, 0), end=P(-20, 0))[0]
    ok2, v = live.ex("CAD.SKETCH.CONSTRAINT.ADD", sketch="SN", constraint="distance_x", geometry=0, point=1,
                     other_geometry=0, other_point=2, value=mm(-20), name="DX")
    before = live.gui(state)
    if not lane.check(ok and ok2 and abs(before[0] + 20) < 1e-6, "fixture: DX = -20 on a 20 mm line",
                      "%s %s" % (before, "" if ok2 else str(v)[:200])):
        return

    # 1. open on the negative dimension and press Enter on the untouched value
    live.gui(arm)
    live.open_tool("FoamCAD_SketchEditDimension")
    panel = live.panel()
    f = live.field("value", panel)
    live.shot("edit-dimension-open")
    shown = number(f.get("value")) if f else None
    lane.note("panel=%s value field=%s" % (panel.get("objectName"), f))
    lane.check(shown is not None and abs(shown + 20) < 1e-6, "the card shows the signed value -20",
               "shown %r" % (f.get("value") if f else None))
    undo0 = live.undo()
    if f:
        x, y, w, h = f["rect"]
        live.ptr(action="click", widget=panel.get("objectName") or L.DOCK_NAME, point=[x + min(w // 2, 30), y + h // 2],
                 wait_ms=200)
        live.keys("Return", wait_ms=1500)
    after = live.gui(state)
    lane.check(abs(after[0] + 20) < 1e-6 and abs(after[1] - 20) < 1e-6,
               "Enter on the untouched value changes nothing (DX -20, line 20 mm)", "DX=%s length=%s" % after)
    lane.check(live.undo() == undo0, "no undo step for an untouched value (%s -> %s)" % (undo0, live.undo()))
    live.esc_to_idle()

    # 2. type -30 and Enter (MCP CAD.SKETCH.CONSTRAINT.SET -30 works)
    live.gui(arm)
    live.open_tool("FoamCAD_SketchEditDimension")
    if live.field("value") is not None:
        live.set_field("value", "-30 mm", then="Return")
    typed = live.gui(state)
    lane.check(abs(typed[0] + 30) < 1e-6 and abs(typed[1] - 30) < 1e-6,
               "typing -30 and Enter sets DX -30 (line 30 mm), as over MCP", "DX=%s length=%s" % typed)
    live.esc_to_idle()
    live.gui(leave)


L.run(scenario, "bug2735_edit_dimension_sign_p24_gui_check")
