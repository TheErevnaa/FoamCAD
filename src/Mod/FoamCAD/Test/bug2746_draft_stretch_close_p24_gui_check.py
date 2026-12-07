# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2746 (High; crash row): a running Draft tool is finished whenever its panel is closed (live).

Baseline fault (PLAN-023 L2-019; changed by V1): closing Draft Stretch's panel without finish() leaves the tool alive;
every later mouse move raises "Internal C++ object (QLineEdit) already deleted" and the lane saw a Coin4.dll access
violation on the next key (twice; V1 did not reproduce the crash). Routes that leave it alive: the API route
Gui.Control.closeDialog(), and the user route Edit Sketch while Stretch runs -> "Close this dialog?" -> Yes.
Acceptance (PLAN-024 wave 1, lane 1-B): every Draft tool is finished whenever its panel is closed by any route (Edit
Sketch prompt, document close, tool switch, API), proven with the MCP input tools; no error on mouse move afterwards.

Crash row: ONE attempt per run, never looped. The session record (gui_evidence) keeps any crash report.
Route 1 (user, input tools only): Stretch started from the ribbon on a Draft wire, then a double-click on the sketch
row in the Structure tree and Yes in the stock prompt. Route 2 (API): Stretch started again, then
Gui.Control.closeDialog() on the GUI thread. After each route ui_state must report no running Draft command, and
mouse moves plus a key in the 3D view must leave the window answering.
Run: python <gui_slot.py> <token> --runtime baseline --script Test/bug2746_draft_stretch_close_p24_gui_check.py ...
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def fixture(doc):
    import Draft
    import FoamApp
    V = FoamApp.Vector
    wire = Draft.make_wire([V(0, 0, 0), V(30, 0, 0), V(30, 20, 0)], closed=False)
    doc.addObject("Sketcher::SketchObject", "Sk")
    doc.recompute()
    import FoamGui
    FoamGui.SendMsgToActiveView("ViewFit")
    return wire.Name, wire.Label


def draft_state(live):
    t = live.active()
    return t.get("draft_command"), t.get("task_dialog")


def count_errors():
    """Chain sys.excepthook (PyErr_Print reports callback errors through it) and count "already deleted" errors."""
    import sys as _sys
    hook = _sys.excepthook
    if getattr(hook, "_p24_count", None) is None:
        seen, previous = [], hook  # W1-B2: the chained hook is bound apart; `hook` itself recursed into counting

        def counting(kind, value, tb):
            if "already deleted" in str(value):
                seen.append(str(value))
            return previous(kind, value, tb)
        counting._p24_count = seen
        _sys.excepthook = counting
        hook = counting
    return len(hook._p24_count)


def probe(live, lane, label):
    before = L.on_gui(count_errors)
    lane.note("%s: mouse moves and a key in the view" % label)
    st = live.ui()
    view = st.get("view") or {}
    w, h = view.get("width", 800), view.get("height", 600)
    for i in range(8):
        live.ptr(action="move", point=[w // 3 + 23 * i, h // 3 + 17 * i], wait_ms=60)
    live.keys("X", target="view", wait_ms=300)
    live.keys("Escape", target="view", wait_ms=500)
    lane.check(bool(live.ui().get("workbench")), "%s: the window answers after mouse moves and a key" % label)
    errors = L.on_gui(count_errors) - before
    lane.check(errors == 0, "%s: no 'already deleted' error on mouse moves afterwards" % label, "%d errors" % errors)


def start_stretch(live, wire_label):
    live.esc_to_idle()
    live.ptr(action="click", widget="FoamCADStructure", item=wire_label, wait_ms=400)
    live.open_tool("Draft_Stretch", wait_ms=1500)
    return draft_state(live)


def finish_leftover(doc):
    import FoamApp
    dc = getattr(FoamApp, "activeDraftCommand", None)
    if dc is not None and hasattr(dc, "finish"):
        dc.finish()
        return type(dc).__name__
    return None


def leave_edit(doc):
    import FoamGui
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()


def keep_progress(lane, folder):
    """W1-B2: every check and note also goes to progress.txt at once (a crashed session leaves no record)."""
    path = Path(folder) / "progress.txt"
    check, note = lane.check, lane.note

    def write(line):
        with path.open("a", encoding="utf-8") as out:
            out.write(line + "\n")

    def checked(ok, label, detail=""):
        write(("[PASS] " if ok else "[FAIL] ") + label + (" -- %s" % detail if detail not in ("", None) else ""))
        return check(ok, label, detail)

    def noted(text):
        write("[INFO] " + str(text))
        return note(text)

    lane.check, lane.note = checked, noted


def hold_input_sequences():
    """W1-B2 harness guard for proposed row P24-W1B2-001, not a product fix. The MCP client thread drops the last
    reference to an input-tools Sequence; PySide's auto-disconnect of its single-shot timer then runs off the GUI
    thread and races the timer's deleteLater (heap corruption: W1/B2 runs/crash-2746-1, runs/crash-sweep-a1). Each
    Sequence is kept until the next report, which runs on the GUI thread, so it is freed there. The product fix is
    the session.py patch request in W1/B2/patches."""
    import sys as _sys
    for name in ("Gui.input_tools", "input_tools"):
        seq = getattr(_sys.modules.get(name), "Sequence", None)
        if seq is None or getattr(seq.report, "_p24_hold", False):
            continue
        kept = []

        def report(self, _original=seq.report, _kept=kept):
            _kept[:] = [self]
            return _original(self)
        report._p24_hold = True
        seq.report = report


def scenario(live, lane):
    keep_progress(lane, live.folder)
    L.on_gui(hold_input_sequences)
    wire, wire_label = live.gui(fixture)
    # route 1: Edit Sketch -> Yes (input tools only)
    started = start_stretch(live, wire_label)
    live.shot("stretch-started-1")
    if lane.check(started[0] is not None, "route 1: Draft Stretch runs (draft_command %s)" % started[0]):
        out, err = live.ptr(action="double_click", widget="FoamCADStructure", item="Sk", wait_ms=1500)
        dialogs = live.ui().get("dialogs") or []
        lane.note("prompt: %s" % [(d.get("title"), d.get("text"), [b.get("text") for b in d.get("buttons", [])])
                                  for d in dialogs])
        if dialogs and dialogs[0].get("objectName"):
            live.ptr(action="click", widget=dialogs[0]["objectName"], item="Yes", wait_ms=1500)
        elif dialogs:
            live.keys("Alt+Y", wait_ms=1500)  # keys go to the open dialog first; &Yes
        # W1-B2: read the state once the prompt is gone and the sketch shows its panel (at most 5 s), before any Esc:
        # an Esc into the view would let the stock Stretch finish itself and hide whether closing its panel ended it
        state = {}
        for _ in range(20):
            st = live.ui()
            state = {"dialogs": len(st.get("dialogs") or []), **(st.get("active_tool") or {})}
            if not state["dialogs"] and state.get("editing") and state.get("task_dialog") \
                    and state.get("draft_command") is None:
                break
            time.sleep(0.25)
        lane.note("after Yes: %s" % state)
        lane.check(not state.get("dialogs") and state.get("editing") == "Sk" and state.get("task_dialog"),
                   "route 1: Yes closes the prompt and opens the sketch with its panel",
                   "dialogs=%s editing=%s task_dialog=%s" % (state.get("dialogs"), state.get("editing"),
                                                              state.get("task_dialog")))
        lane.check(state.get("draft_command") is None, "route 1 (Edit Sketch -> Yes): Draft Stretch is finished",
                   "draft_command=%s task_dialog=%s" % (state.get("draft_command"), state.get("task_dialog")))
        live.keys("Escape", wait_ms=800)  # leave the sketch the user opened
        live.gui(leave_edit)
        probe(live, lane, "route 1")
    left = live.gui(finish_leftover)
    if left:
        lane.note("route 1: the harness finished the leftover %s" % left)
    # route 2: the API route
    started = start_stretch(live, wire_label)
    if lane.check(started[0] is not None, "route 2: Draft Stretch runs (draft_command %s)" % started[0]):
        live.gui(lambda d: __import__("FoamGui").Control.closeDialog())
        after = draft_state(live)
        lane.check(after[0] is None, "route 2 (Gui.Control.closeDialog): Draft Stretch is finished",
                   "draft_command=%s task_dialog=%s" % after)
        probe(live, lane, "route 2")
    left = live.gui(finish_leftover)
    if left:
        lane.note("route 2: the harness finished the leftover %s" % left)


L.run(scenario, "bug2746_draft_stretch_close_p24_gui_check")
