# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P4 gate G2: undo/redo of a heavy Boolean must not recompute or block the GUI (BUG-2186).

Run through Distribution/gui_evidence.py with the stall threshold the gate uses:

    FOAMCAD_GUI_STALL_MS=16 python Distribution/gui_evidence.py --script Test/display_undo_gui_check.py

Env: P4_FIXTURE = pavilion (default) | plate900;  P4_ROUNDS (default 2) undo/redo rounds;  P4_OUT = output folder;
P4_OLD_RULE=1 turns the purge rule off (the BEFORE numbers: undo/redo recompute as in TI-B-019).

What it does, all through the GUI path (Gui.commands.invoke for the Cut, FoamGui.runCommand("Std_Undo"/"Std_Redo")):
  1. a document with a Base and a Tool, then CAD.BOOLEAN.CUT (offload on);
  2. P4_ROUNDS x (Std_Undo, Std_Redo), each timed: the synchronous call, the turns that follow until the display is idle,
     the per-stage split from the stall monitor (history.reconcile / sync_semantics / purge / recompute / record);
  3. after each redo: the Cut holds the same TShape as before, is up to date, and its volume is equal to 1e-9;
  4. negative control (a small document): an edit recomputed outside its transaction and then undone must still
     recompute, and the Cut volume must be the original one.
Gate G2: every undo and redo window < 1.0 s on the pavilion, longest single turn <= 50 ms, negative control passes.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import json
import os
import tempfile
import time
import traceback
from pathlib import Path

import FoamApp
import FoamGui
import Part
from PySide6 import QtWidgets

from Gui import stall_monitor
from Gui.commands import invoke, session

FIXTURES = str(Path(__file__).resolve().parents[5] / "scratch" / "responsive_fixtures")  # beside the tree the check runs from
FIXTURE = os.environ.get("P4_FIXTURE", "pavilion")
ROUNDS = int(os.environ.get("P4_ROUNDS", "2"))
OUT = os.environ.get("P4_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-display_undo_gui_check"))
OLD_RULE = os.environ.get("P4_OLD_RULE") == "1"
WINDOW_LIMIT_S = 1.0
TURN_LIMIT_MS = 50.0
SETTLE_S = 3.0

passed = failed = 0
result = {"fixture": FIXTURE, "old_rule": OLD_RULE, "steps": [], "notes": []}


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s %s" % ("PASS" if condition else "FAIL", label, detail), flush=True)


def pump(seconds, until=None):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        QtWidgets.QApplication.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.002)
    return until is None


def display_idle():
    try:
        import PartGui

        return PartGui.displayStats()["pending"] == 0
    except Exception:  # noqa: BLE001 - an older build has no async display queue
        return True


def display_stats(reset=False):
    try:
        import PartGui

        return PartGui.displayStats(reset)
    except Exception:  # noqa: BLE001 - an older build has no async display queue
        return {}


def active_doc():
    return FoamApp.ActiveDocument


def build_fixture():
    doc = FoamApp.newDocument("P4Undo")
    FoamApp.setActiveDocument(doc.Name)
    doc.UndoMode = 1
    if FIXTURE == "plate900":
        base = doc.addObject("Part::Feature", "Base")
        base.Shape = Part.makeBox(1200, 1200, 20)
        tool = doc.addObject("Part::Feature", "Tool")
        tool.Shape = Part.makeCompound([Part.makeCylinder(4, 40, FoamApp.Vector(20 + 38 * i, 20 + 38 * j, -10))
                                        for i in range(30) for j in range(30)])
    else:
        for name in ("Base", "Tool"):
            shape = Part.Shape()
            shape.read(os.path.join(FIXTURES, "pavilion.%s.brep" % name.lower()))
            obj = doc.addObject("Part::Feature", name)
            obj.Shape = shape
    doc.recompute()
    try:
        FoamGui.ActiveDocument.ActiveView.fitAll()
    except Exception:  # noqa: BLE001
        pass
    return doc


def run_cut(doc):
    from foamcad.facade import Quantity  # noqa: F401, PLC0415 - imported for parity with the P0 driver
    from Gui.offload_host import host

    facade = session(doc)
    before = len(host().service_for(doc, facade).jobs())
    names = {o.Name for o in doc.Objects}
    res = _settled(invoke("CAD.BOOLEAN.CUT", base="Base", tool="Tool", refine=True))
    if res is None:  # offloaded: wait for the job, then let the display land
        jobs = host().service_for(doc, facade).jobs()
        check("the Cut was offloaded", len(jobs) > before)
        job = jobs[-1]
        pump(900, lambda: job.done.is_set())
        pump(0.5)
    else:
        check("the Cut succeeded inline", bool(getattr(res, "succeeded", False)), str(getattr(res, "message", ""))[:200])
    pump(SETTLE_S + 2, display_idle)
    cuts = [o for o in doc.Objects if o.Name not in names and hasattr(o, "Shape") and not o.Shape.isNull()]
    return cuts[-1] if cuts else None


def window(label, command, cut_name, shape0, volume0):
    """Run one Std_Undo/Std_Redo; return the record (sync call, following turns, stage split, outcome)."""
    mon = stall_monitor.active()
    doc = active_doc()
    # The caller's own Shape.Volume read (about 1.5 s on the pavilion) is a stall of the check, not of the command:
    # let its heartbeat gap close before the baseline, or it is counted as the first turn of this window (BUG-2224).
    pump(0.25, None)
    ev0, c0 = len(mon.events), mon._clock()
    display_stats(True)  # BUG-2224: the queue's own GUI-thread steps over 20 ms belong to this window
    t0 = time.perf_counter()
    FoamGui.runCommand(command)
    sync_s = time.perf_counter() - t0
    pump(SETTLE_S, None)
    pump(60, display_idle)
    t1 = time.perf_counter()
    events = mon.events[ev0:]
    spans = [s for s in list(mon.spans) if s["t1"] >= c0 and not s.get("off_gui")]
    stages = {}
    for s in spans:
        row = stages.setdefault(s["stage"], {"n": 0, "ms": 0.0, "max_ms": 0.0})
        row["n"] += 1
        row["ms"] += s["excl_ms"]
        row["max_ms"] = max(row["max_ms"], s["dur_ms"])
    turns = [e["blocked_ms"] for e in events]
    cut = doc.getObject(cut_name)
    rec = {"label": label, "sync_s": round(sync_s, 4), "following_turns_ms": turns,
           "block_s": round(sync_s + sum(turns) / 1000.0, 4),
           "max_turn_ms": round(max([sync_s * 1000.0] + turns), 1),
           "stages_ms": {k: {"n": v["n"], "ms": round(v["ms"], 1), "max_ms": round(v["max_ms"], 1)}
                         for k, v in sorted(stages.items(), key=lambda kv: -kv[1]["ms"])},
           "stall_events": [{"blocked_ms": e["blocked_ms"], "stages": [(s["stage"], s["overlap_ms"]) for s in e["stages"]],
                             "stack": e.get("stack", "")[-1500:]}
                            for e in events],
           "display_slow_steps": display_stats().get("slow_steps", []),
           "cut_present": cut is not None}
    if cut is not None:
        rec["state"] = list(cut.State)
        rec["same_tshape"] = bool(shape0 is not None and cut.Shape.isEqual(shape0))
        rec["volume_rel_diff"] = abs(cut.Shape.Volume - volume0) / max(abs(volume0), 1e-12)
    result["steps"].append(rec)
    print("[G2] %s sync %.3f s, following turns %s ms, window block %.3f s, max turn %.1f ms, stages %s, display queue steps %s%s" % (
        label, sync_s, [round(t) for t in turns], rec["block_s"], rec["max_turn_ms"],
        {k: v["ms"] for k, v in rec["stages_ms"].items()},
        [(w, round(ms)) for w, ms in rec["display_slow_steps"]],
        "" if cut is None else ", state %s, same TShape %s" % (rec["state"], rec["same_tshape"])), flush=True)
    return rec


def negative_control():
    """An edit recomputed outside its transaction, then undone: the rule must still recompute (TI-B-019)."""
    doc = FoamApp.newDocument("P4Neg")
    FoamApp.setActiveDocument(doc.Name)
    doc.UndoMode = 1
    base = doc.addObject("Part::Box", "NBase")
    base.Length, base.Width, base.Height = 100, 60, 20
    tool = doc.addObject("Part::Cylinder", "NTool")
    tool.Radius, tool.Height = 10, 60
    tool.Placement = FoamApp.Placement(FoamApp.Vector(50, 30, -10), FoamApp.Rotation())
    doc.recompute()
    doc.openTransaction("cut")
    cut = doc.addObject("Part::Cut", "NCut")
    cut.Base, cut.Tool = base, tool
    doc.recompute()
    doc.commitTransaction()
    pump(1.0)
    volume0 = cut.Shape.Volume
    shape0 = cut.Shape
    doc.openTransaction("edit length")
    base.Length = 140
    doc.commitTransaction()
    doc.recompute()  # outside the transaction, as a native property edit does
    pump(1.0)
    volume_edit = doc.getObject("NCut").Shape.Volume
    mon = stall_monitor.active()
    c0 = mon._clock()
    FoamGui.runCommand("Std_Undo")
    pump(2.0)
    stages = [s["stage"] for s in list(mon.spans) if s["t1"] >= c0]
    cut = doc.getObject("NCut")
    check("negative control: the edit changed the volume", abs(volume_edit - volume0) > 1.0,
          "%.1f -> %.1f" % (volume0, volume_edit))
    check("negative control: undo of the edit recomputed", "history.recompute" in stages, str(stages))
    check("negative control: the Cut is the original volume again", abs(cut.Shape.Volume - volume0) < 1e-6 * volume0,
          "%.6f vs %.6f" % (cut.Shape.Volume, volume0))
    check("negative control: the Cut is up to date", "Touched" not in cut.State, str(list(cut.State)))
    result["negative"] = {"stages": stages, "volume0": volume0, "volume_edit": volume_edit,
                          "volume_after": cut.Shape.Volume, "state": list(cut.State),
                          "new_tshape": not cut.Shape.isEqual(shape0)}
    FoamApp.closeDocument(doc.Name)


def main():
    os.makedirs(OUT, exist_ok=True)
    mon = stall_monitor.active()
    if mon is None:
        print("[FAIL] no stall monitor: run through gui_evidence.py", flush=True)
        return
    if OLD_RULE:
        from foamcad.facade import history

        history.purge_consistent_touched = lambda document: {"purged": [], "left": ["*"]}
        result["notes"].append("purge rule disabled (P4_OLD_RULE=1)")
    result["stall_threshold_ms"] = mon.threshold_ms
    doc = build_fixture()
    pump(2.0, display_idle)
    cut = run_cut(doc)
    check("the Cut result exists", cut is not None)
    if cut is None:
        return
    mon.label = "P4:" + FIXTURE
    cut_name, shape0, volume0 = cut.Name, cut.Shape, cut.Shape.Volume
    result["faces"] = len(cut.Shape.Faces)
    result["volume0"] = volume0
    for n in range(1, ROUNDS + 1):
        for command, label in (("Std_Undo", "undo_%d" % n), ("Std_Redo", "redo_%d" % n)):
            mon.label = "P4:%s:%s" % (FIXTURE, label)
            rec = window(label, command, cut_name, shape0, volume0)
            gone = label.startswith("undo")
            check("%s: the Cut %s" % (label, "is gone" if gone else "is back"), rec["cut_present"] != gone)
            if not gone:
                check("%s: up to date, same TShape, volume equal 1e-9" % label,
                      "Touched" not in rec["state"] and (OLD_RULE or rec["same_tshape"]) and rec["volume_rel_diff"] < 1e-9,
                      "state %s same %s dv %.2e" % (rec["state"], rec["same_tshape"], rec["volume_rel_diff"]))
            if not OLD_RULE:
                check("%s: window block < %.1f s" % (label, WINDOW_LIMIT_S), rec["block_s"] < WINDOW_LIMIT_S,
                      "%.3f s" % rec["block_s"])
                check("%s: longest single turn <= %.0f ms" % (label, TURN_LIMIT_MS), rec["max_turn_ms"] <= TURN_LIMIT_MS,
                      "%.1f ms" % rec["max_turn_ms"])
    mon.label = "P4:negative"
    negative_control()
    result["passed"], result["failed"] = passed, failed
    with open(os.path.join(OUT, "display_undo_%s%s.json" % (FIXTURE, "_oldrule" if OLD_RULE else "")), "w") as f:
        json.dump(result, f, indent=1, default=str)
    print("[%s] display_undo_gui_check: %d passed, %d failed" % ("PASS" if not failed else "FAIL", passed, failed), flush=True)


try:
    main()
except Exception:  # noqa: BLE001
    traceback.print_exc()
    print("[FAIL] display_undo_gui_check raised", flush=True)
finally:
    try:
        for d in list(FoamApp.listDocuments().values()):
            FoamApp.closeDocument(d.Name)
    except Exception:  # noqa: BLE001
        pass
