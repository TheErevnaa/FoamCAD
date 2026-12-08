# SPDX-License-Identifier: LGPL-2.1-or-later
# gui_evidence long session: 1500 s -- BUG-2185: the pavilion Cut was 23.6-175 s in a worker; undo, redo and the warm wait
r"""BUG-2185 / BUG-2186: the routed pavilion Cut as a GUI user runs it, with the GUI thread measured throughout
(live GUI check, run under Distribution/gui_evidence.py).

Run: python Distribution/gui_evidence.py --script Test/bug2185_pavilion_cut_gui_check.py --timeout 1500

Replaces the 2026-11-09 driver (`Plan/artifacts/commit-redo-gui-20261109/run_cut.sh` with the multicore P0
drivers, D: paths) that `commit_redo_gate_check.py` reads. The fixture is the same: `pavilion.base.brep` (2336 faces)
less `pavilion.tool.brep` (48 solids) from FOAMCAD_2185_FIXTURES (default N:\FoamCAD\scratch\responsive_fixtures),
two Part::Feature bodies in a new document. Phases, each with a 25 ms heartbeat timer on the GUI thread:

  cut    `Gui.commands.invoke("CAD.BOOLEAN.CUT", base, tool, refine=True)`, exactly the Cut card's commit (scheduled:
         a worker computes it), until the receipt is done, the undo step is in and the scheduler is idle
  undo   Std_Undo, until the undo count drops, then a settle
  redo   Std_Redo, until it is back, then a settle

Bars (the register's): no GUI turn over BUG2185_BLOCK_S (2.0 s) in any phase, and the cut phase (invoke to landed)
under BUG2185_PHASE_S (8.0 s). The kernel Boolean of this fixture alone took 11.9-13.9 s (plan-021 P1 PROFILE.md),
so the phase bar is reported with the worker's own timings (`timings`) for the owner's decision on the bar.
FOAMCAD_2185_WARM_S (default 20) is the wait for the pool's warm copy before the clock starts; FOAMCAD_2185_RUNS
(default 1) repeats the whole fixture. A turn over the bar is classed `machine` or `gui` (BUG-2637) when the session
has the watcher; a `machine` turn is reported, not failed (ERE-3 is shared). Rows go to FOAMCAD_BLOCK_OUT
(default <TEMP>/foamcad-gui-block) as bug2185.jsonl. This file is a test: it pumps events while it waits for the GUI.
"""
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

BEAT_MS = 25
BLOCK_S = float(os.environ.get("BUG2185_BLOCK_S") or 2.0)
PHASE_S = float(os.environ.get("BUG2185_PHASE_S") or 8.0)
WARM_S = float(os.environ.get("FOAMCAD_2185_WARM_S") or 20.0)
RUNS = int(os.environ.get("FOAMCAD_2185_RUNS") or 1)
FIXTURES = Path(os.environ.get("FOAMCAD_2185_FIXTURES") or r"N:\FoamCAD\scratch\responsive_fixtures")
CUT_CAP_S, HISTORY_CAP_S, SETTLE_S = 900.0, 120.0, 4.0
PHASES = ("cut", "undo", "redo")
#: Modules whose functions are timed as stall-monitor stages during the run (FOAMCAD_2185_STAGES=0: none), so a long
#: turn names the step that held the GUI thread (adoption, history, display, autosave); extra ones in
#: FOAMCAD_2185_STAGE_EXTRA (comma list).
STAGE_MODULES = ("Gui.job_host", "foamcad.sched.adopt", "foamcad.sched.scheduler", "foamcad.sched.pool_executor",
                 "Gui.history_observer", "Gui.commands", "Gui.offload_host", "Gui.autosave", "Gui.tree_state",
                 "Gui.region_display", "foamcad.facade.dispatch", "foamcad.facade.history") + tuple(
    m for m in (os.environ.get("FOAMCAD_2185_STAGE_EXTRA") or "").split(",") if m)


def stall_lines(events, t0, limit=5):
    """The *limit* longest stall-monitor events as (ms, at_s from *t0*, longest stages, last stack frame)."""
    out = []
    for event in sorted(events, key=lambda e: -(e.get("blocked_ms") or 0.0))[:limit]:
        stages = sorted(event.get("stages") or [], key=lambda s: -(s.get("overlap_ms") or 0.0))[:5]
        stack = (event.get("stack") or "").strip().splitlines()
        out.append({"ms": event.get("blocked_ms"), "at_s": round((event.get("at_s") or t0) - t0, 3),
                    "stages": ["%s %s" % (s.get("stage"), s.get("overlap_ms")) for s in stages],
                    "stack": stack[-6:]})
    return out


def phase_turns(beats, marks, end):
    """Longest GUI turn (ms) per phase: *beats* are heartbeat times, *marks* (phase, start) in order, *end* when the
    clock stopped (the turn still running then counts). A beat before the first mark belongs to the first phase."""
    out = {}
    ticks = list(beats) + [end]
    for a, b in zip(ticks, ticks[1:]):
        name = ([n for n, at in marks if at <= a][-1:] or [marks[0][0]])[0]
        out[name] = max(out.get(name, 0.0), (b - a) * 1000.0)
    return {k: round(v, 1) for k, v in out.items()}


def turns_over(beats, marks, end, limit_ms):
    """(start, end, ms, phase) of every heartbeat gap over *limit_ms*."""
    ticks = list(beats) + [end]
    return [(a, b, round((b - a) * 1000.0, 1), ([n for n, at in marks if at <= a][-1:] or [marks[0][0]])[0])
            for a, b in zip(ticks, ticks[1:]) if (b - a) * 1000.0 > limit_ms]


def judge(row, block_s=BLOCK_S, phase_s=PHASE_S):
    """The verdict lines of one run: [(label, ok)]. A turn over the bar classed `machine` is excused (reported)."""
    lines = []
    gui_over = [t for t in row.get("over", []) if t.get("class") != "machine"]
    for name in PHASES:
        worst = max([t["ms"] for t in gui_over if t["phase"] == name] or [0.0])
        longest = row.get("max_turn_ms", {}).get(name)
        lines.append(("%s: longest GUI turn %s ms, none over %.1f s outside machine stalls (worst gui %.1f ms)" % (
            name, longest, block_s, worst), longest is not None and worst <= block_s * 1000.0))
    lines.append(("cut: committed (%s), one undo step (%+d), undone (%s) and redone (%s)" % (
        row.get("status"), row.get("undo_delta", 0), row.get("undone"), row.get("redone")),
        row.get("status") in ("COMMITTED", "REQUIRES_REVIEW") and row.get("undo_delta") == 1
        and bool(row.get("undone")) and bool(row.get("redone"))))
    lines.append(("cut: phase %.1f s (bar %.1f s; worker %s s)" % (
        row.get("cut_s", -1.0), phase_s, row.get("timings", {}).get("worker_total_s", "?")),
        0.0 <= row.get("cut_s", -1.0) <= phase_s))
    return lines


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui import job_host, stall_monitor  # noqa: PLC0415
    from Gui.commands import invoke, session, when_done  # noqa: PLC0415
    from Gui.history_observer import install as install_history  # noqa: PLC0415

    app = QtWidgets.QApplication.instance()
    out = Path(os.environ.get("FOAMCAD_BLOCK_OUT") or os.path.join(tempfile.gettempdir(), "foamcad-gui-block"))
    out.mkdir(parents=True, exist_ok=True)
    counts = {"pass": 0, "fail": 0}

    def check(label, ok):
        counts["pass" if ok else "fail"] += 1
        print("[%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)

    def pump(seconds, until=None):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            app.processEvents()
            if until is not None and until():
                return True
            time.sleep(0.005)
        return until is None

    host = job_host.host()
    receipts = []
    submit = host.submit

    def recording_submit(doc, facade, command, then=None, **options):
        receipt = submit(doc, facade, command, then=then, **options)
        receipts.append((command.command_id, receipt))
        return receipt

    def idle(doc):
        entry = host.entries.get(doc.Name) if doc.Name in FoamApp.listDocuments() else None
        return entry is None or entry.scheduler.idle()

    def classify(spans):
        read = getattr(stall_monitor, "read_machine_samples", None)
        rule = getattr(stall_monitor, "classify_turn", None)
        machine = stall_monitor._SHARED.get("machine_out")
        if not spans or read is None or rule is None or not machine:
            return [{"class": "unknown", "reasons": ["no classifier in this session"]} for _s in spans]
        end = max(b for _a, b in spans)
        pump(3.0, lambda: bool(read(machine, end, end + 60.0)))
        samples = [r for r in read(machine, min(a for a, _b in spans) - 1.0, end + 1.0, kinds=("machine",))]
        return [rule(a, b, samples) for a, b in spans]

    shapes = {}

    def fixture():
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
        pump(0.3)
        if not shapes:
            shapes["Base"] = Part.read(str(FIXTURES / "pavilion.base.brep"))
            shapes["Tool"] = Part.read(str(FIXTURES / "pavilion.tool.brep"))
        doc = FoamApp.newDocument("Cut2185")
        FoamApp.setActiveDocument(doc.Name)
        for name in ("Base", "Tool"):
            doc.addObject("Part::Feature", name).Shape = shapes[name]
        doc.recompute()
        session(doc)
        install_history().reconcile(doc, "fixture")
        FoamGui.activeDocument().activeView().viewAxonometric()
        FoamGui.SendMsgToActiveView("ViewFit")
        pump(WARM_S)   # the display meshes and the pool's warm copy of the document settle before the clock starts
        return doc

    def drive(run):
        doc = fixture()
        monitor = stall_monitor.active()
        e0 = len(monitor.events) if monitor is not None else 0
        undo_wrap = []
        if os.environ.get("FOAMCAD_2185_STAGES", "1") != "0":
            import importlib.util  # noqa: PLC0415
            spec = importlib.util.spec_from_file_location(
                "blockcheck_for_2185", Path(__file__).resolve().parent / "gui_block_by_tool_check.py")
            blockcheck = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(blockcheck)
            for name in STAGE_MODULES:
                __import__(name)
            blockcheck.instrument(STAGE_MODULES, stall_monitor.stage, undo_wrap)
        row = {"run": run, "fixture": str(FIXTURES), "faces": {n: len(s.Faces) for n, s in shapes.items()}}
        beats, marks = [], []
        heart = QtCore.QTimer()
        heart.setTimerType(QtCore.Qt.PreciseTimer)
        heart.setInterval(BEAT_MS)
        heart.timeout.connect(lambda: beats.append(time.perf_counter()))
        del receipts[:]
        undo0 = doc.UndoCount
        heart.start()
        pump(0.1)
        try:
            marks.append(("cut", time.perf_counter()))
            value = invoke("CAD.BOOLEAN.CUT", base="Base", tool="Tool", refine=True)
            outcome = {}
            when_done(value, lambda result: outcome.setdefault("result", result))  # a Receipt settles later
            row["invoke_return_ms"] = round((time.perf_counter() - marks[-1][1]) * 1000.0, 1)
            row["routed"] = bool(receipts)
            seen = {}

            def landed():
                now = time.perf_counter() - marks[0][1]
                if receipts and all(r.done for _c, r in receipts):
                    seen.setdefault("receipt_done_at_s", round(now, 2))
                if doc.UndoCount != undo0:
                    seen.setdefault("undo_step_at_s", round(now, 2))
                return (not receipts or all(r.done for _c, r in receipts)) and doc.UndoCount != undo0 and idle(doc)
            pump(CUT_CAP_S, landed)
            row.update(seen)
            row["cut_s"] = round(time.perf_counter() - marks[-1][1], 2)
            row["undo_delta"] = doc.UndoCount - undo0
            receipt = receipts[-1][1] if receipts else None
            result = getattr(receipt, "result", None) if receipt is not None else outcome.get("result")
            row["status"] = str(getattr(getattr(result, "status", None), "value", None))
            row["message"] = (getattr(result, "message", "") or "")[:300]
            row["warnings"] = [w[:200] for w in (getattr(result, "warnings", None) or [])]
            row["timings"] = {k: round(v, 3) for k, v in (getattr(receipt, "timings", None) or
                                                         getattr(result, "timings", None) or {}).items()
                              if isinstance(v, (int, float))}
            pump(SETTLE_S)
            made = [o for o in doc.Objects if o.Name not in ("Base", "Tool")]
            if made:
                s = made[-1].Shape
                row["result"] = {"name": made[-1].Name, "refine": getattr(made[-1], "Refine", None),
                                 "faces": len(s.Faces), "solids": len(s.Solids), "volume": round(s.Volume, 3)}
            after_cut = doc.UndoCount
            marks.append(("undo", time.perf_counter()))
            FoamGui.runCommand("Std_Undo", 0)
            row["undone"] = pump(HISTORY_CAP_S, lambda: doc.UndoCount < after_cut and idle(doc))
            pump(SETTLE_S)
            row["undo_s"] = round(time.perf_counter() - marks[-1][1] - SETTLE_S, 2)
            marks.append(("redo", time.perf_counter()))
            FoamGui.runCommand("Std_Redo", 0)
            row["redone"] = pump(HISTORY_CAP_S, lambda: doc.UndoCount == after_cut and idle(doc))
            pump(SETTLE_S)
            row["redo_s"] = round(time.perf_counter() - marks[-1][1] - SETTLE_S, 2)
        finally:
            heart.stop()
            end = time.perf_counter()
            if undo_wrap:
                blockcheck.restore(undo_wrap)
            row["marks_s"] = [(n, round(at - marks[0][1], 3)) for n, at in marks] if marks else []
            if monitor is not None and marks:
                row["stalls"] = stall_lines(list(monitor.events)[e0:], marks[0][1])  # the monitor's clock: perf_counter
            row["max_turn_ms"] = phase_turns(beats, marks or [("cut", end)], end)
            wall = time.time() - time.perf_counter()
            over = turns_over(beats, marks or [("cut", end)], end, BLOCK_S * 1000.0)
            row["over"] = [dict(ms=ms, phase=phase, at_s=round(a - marks[0][1], 3) if marks else None,
                                at_wall=round(a + wall, 3), **verdict)
                           for (a, b, ms, phase), verdict in zip(over, classify([(a + wall, b + wall)
                                                                                 for a, b, _m, _p in over]))]
            with open(out / "bug2185.jsonl", "a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, default=str) + "\n")
        return row

    host.submit = recording_submit
    try:
        for run in range(1, RUNS + 1):
            try:
                row = drive(run)
            except Exception:  # noqa: BLE001
                check("run %d raised:\n%s" % (run, traceback.format_exc()), False)
                continue
            print("  run %d: %s" % (run, json.dumps({k: row.get(k) for k in (
                "cut_s", "undo_s", "redo_s", "max_turn_ms", "status", "timings", "result", "warnings")})[:2000]),
                flush=True)
            for turn in row.get("over", []):
                print("    over %.1f ms in %s at %s s: %s %s" % (turn["ms"], turn["phase"], turn.get("at_s"),
                                                             turn.get("class"), turn.get("reasons")), flush=True)
            for stall in row.get("stalls", []):
                print("    stall %s ms at %s s; stages %s; stack %s" % (stall["ms"], stall["at_s"],
                                                                     ", ".join(stall["stages"]) or "-",
                                                                     " | ".join(stall["stack"][-2:]) or "-"),
                      flush=True)
            for label, ok in judge(row):
                check("run %d %s" % (run, label), ok)
    finally:
        host.submit = submit
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
    print("bug2185_pavilion_cut_gui_check: %d pass / %d fail" % (counts["pass"], counts["fail"]), flush=True)
    return 1 if counts["fail"] else 0


if __name__ in ("__main__", "bug2185_pavilion_cut_gui_check"):
    sys.exit(main())
