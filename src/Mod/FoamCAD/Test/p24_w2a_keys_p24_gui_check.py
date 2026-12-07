# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 2 lane 2-A: keys of the uniform contract (D9) that the contract sweep does not drive, live.

(A) BUG-3108: Ctrl+Z then Ctrl+Y sent back to back (no pause for the 150 ms action-state timer) undoes and redoes;
    BUG-3092: Ctrl+Shift+Z redoes. Five rounds each; any lost chord is a failure.
(C) BUG-2999: in a two-pick tool (Subtract) a plain second click in the view adds the second pick.
(B) BUG-2773 / BUG-2767 / BUG-2960: one Esc closes every stock Draft tool with a panel (and the Draft Fillet card):
    after one press no Draft command runs, no task dialog and no options dock is open.

All input is ``input_keys`` / ``input_pointer`` (p24_live); the GUI thread is only read, and used to build fixtures.
Run: python <gui_slot.py> p24-w2-a --runtime a --script Test/p24_w2a_keys_p24_gui_check.py --json ...
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

DRAW = ("Draft_Line", "Draft_Wire", "Draft_Rectangle", "Draft_Circle", "Draft_Arc", "Draft_Polygon",
        "Draft_Ellipse", "Draft_BSpline", "Draft_Point", "Draft_Dimension", "Draft_Text")
MODIFY = ("Draft_Move", "Draft_Rotate", "Draft_Scale", "Draft_Offset", "Draft_Trimex", "Draft_Mirror",
          "Draft_Stretch", "Draft_Edit", "Draft_OrthoArray")
CASES = [(a, ()) for a in DRAW] + [(a, ("W",)) for a in MODIFY] + [("Draft_Fillet", ("L1", "L2"))]


def fixture(doc):
    import Draft
    import FoamApp
    import FoamGui
    V = FoamApp.Vector
    Draft.make_wire([V(0, 0, 0), V(30, 0, 0), V(30, 20, 0)], closed=False).Label = "W"
    Draft.make_line(V(0, 40, 0), V(20, 40, 0)).Label = "L1"
    Draft.make_line(V(20, 40, 0), V(20, 60, 0)).Label = "L2"
    doc.recompute()
    FoamGui.SendMsgToActiveView("ViewFit")
    return {o.Label: o.Name for o in doc.Objects}


def counts(doc):
    return doc.UndoCount, doc.RedoCount


def finish_leftover(doc):
    import FoamApp
    import FoamGui
    dc = getattr(FoamApp, "activeDraftCommand", None)
    if dc is not None and hasattr(dc, "finish"):
        try:
            dc.finish()
        except Exception:  # noqa: BLE001
            FoamApp.activeDraftCommand = None
    if FoamGui.Control.activeDialog():
        FoamGui.Control.closeDialog()
    return type(dc).__name__ if dc is not None else None


def state(live):
    t = live.active()
    return t.get("draft_command"), bool(t.get("task_dialog")), t.get("options_tool"), t.get("armed")


def chords(live, lane):
    """(A) BUG-3108 / BUG-3092."""
    for i in range(3):
        live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="U%d" % i, length=live.mm(5), width=live.mm(5),
                height=live.mm(5))
    view = live.ui().get("view") or {}
    live.ptr(action="click", point=[(view.get("width") or 800) // 2, 30], wait_ms=400)  # focus the view
    for label, keys, want in (("Ctrl+Z then Ctrl+Y back to back", ("Ctrl+Z", "Ctrl+Y"), (0, 0)),
                              ("Ctrl+Z Ctrl+Z Ctrl+Y Ctrl+Y back to back", ("Ctrl+Z", "Ctrl+Z", "Ctrl+Y", "Ctrl+Y"),
                               (0, 0)),
                              ("Ctrl+Z then Ctrl+Shift+Z back to back", ("Ctrl+Z", "Ctrl+Shift+Z"), (0, 0)),
                              ("Ctrl+Z alone", ("Ctrl+Z",), (-1, 1))):
        bad = []
        for r in range(5):
            u0, r0 = L.on_gui(lambda: counts(live.doc()))
            out, err = live.keys(*keys, target="view", wait_ms=400)
            time.sleep(0.4)
            u1, r1 = L.on_gui(lambda: counts(live.doc()))
            if (u1 - u0, r1 - r0) != want:
                bad.append("round %d: undo %d->%d redo %d->%d %s" % (r, u0, u1, r0, r1, str(out)[:120] if err else ""))
            if label == "Ctrl+Z alone":  # put the step back for the next round
                live.keys("Ctrl+Y", target="view", wait_ms=400)
                time.sleep(0.3)
        lane.check(not bad, "BUG-3108/3092: %s (5 rounds)" % label, "; ".join(bad))


def escapes(live, lane, names):
    """(B) one Esc closes each Draft tool / card."""
    for action, labels in CASES:
        live.gui(finish_leftover)
        live.esc_to_idle()
        if labels:
            live.select(*[names[x] for x in labels])
        else:
            live.gui(lambda d: __import__("FoamGui").Selection.clearSelection())
        out, err = live.open_tool(action)
        time.sleep(0.6)
        before = state(live)
        name = action[len("Draft_"):]
        if not (before[0] or before[1] or before[2]):
            lane.check(False, "%s: the ribbon button starts the tool" % name, "state=%s click=%s" % (before, str(out)[:160]))
            continue
        u0 = live.undo()
        live.keys("Escape", wait_ms=500)
        time.sleep(0.9)
        after = state(live)
        closed = not after[0] and not after[1] and not after[2]
        lane.check(closed and live.undo() == u0, "%s: one Esc closes it, 0 undo steps" % name,
                   "before=%s after=%s" % (before, after))
        if not closed:
            live.shot("esc-%s" % name)
    live.gui(finish_leftover)


def selected(doc):
    import FoamGui
    return sorted({s.ObjectName for s in FoamGui.Selection.getSelectionEx("*")})


def two_picks(live, lane):
    """(C) BUG-2999."""
    live.esc_to_idle()
    live.feature("PA", lambda Part, V: Part.makeBox(10, 10, 10, V(100, 0, 0)))
    live.feature("PB", lambda Part, V: Part.makeBox(10, 10, 10, V(130, 0, 0)))
    live.gui(lambda d: (__import__("FoamGui").Selection.clearSelection(),
                        __import__("FoamGui").SendMsgToActiveView("ViewFit")))
    out, err = live.open_tool("FoamCAD_DirectCombineSubtract")
    armed = (live.active().get("armed") or {}).get("command")
    if not lane.check(armed == "FoamCAD_DirectCombineSubtract", "BUG-2999: Subtract arms with nothing selected",
                      "armed=%s click=%s" % (armed, str(out)[:160])):
        return
    u0 = live.undo()
    live.ptr(action="click", point=[105, 5, 10], wait_ms=500)
    first = live.gui(selected)
    live.ptr(action="click", point=[135, 5, 10], wait_ms=800)
    time.sleep(0.5)
    both = live.gui(selected)
    lane.check(first == ["PA"] and both == ["PA", "PB"],
               "BUG-2999: a plain second click adds the second pick (no Ctrl)", "first=%s then=%s" % (first, both))
    live.esc_to_idle()
    lane.check(live.undo() == u0, "BUG-2999: picking alone commits nothing", "undo %s -> %s" % (u0, live.undo()))
    live.gui(lambda d: __import__("FoamGui").Selection.clearSelection())


def scenario(live, lane):
    names = live.gui(fixture)
    part = os.environ.get("P24_W2A_PART", "all")
    if part in ("all", "keys"):
        chords(live, lane)
    if part in ("all", "picks"):
        two_picks(live, lane)
    if part in ("all", "esc"):
        escapes(live, lane, names)
    if getattr(live, "retries", None):
        lane.note("input retries: %s" % live.retries)


L.run(scenario, "p24_w2a_keys_p24_gui_check", timeout=820)
