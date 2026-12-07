# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2623 / BUG-2625 / BUG-2635: drive a tool on the pavilion to its commit and measure the GUI thread throughout
(live GUI check, run under Distribution/gui_evidence.py).

Run: python Distribution/gui_evidence.py --script Test/bug2623_2635_commit_gui_check.py --timeout 600
(BUG-3041: measured 272 s alone on 2026-11-22, W7-X34; the pavilion preview and Fix All commit are worker runs of
45-140 s each, so the 270 s watchdog of a 300 s session cut it off.)

The block sweep (gui_block_by_tool_check.py) opens a tool, presses Enter only on a form with fields and gives a routed
commit 30 s: Fix Orientation (no fields, a 45 s background preview) was never applied there, and Fix All on the
pavilion was cancelled before it landed. Here each tool, per run:

  open      the command on the selected pavilion body (the options card appears)
  preview   until the background preview has landed (tools with one: Fix Orientation shows its record)
  apply     the card's OK button, until the routed command's receipt is done
  landing   from the receipt until the undo step is in and the scheduler is idle, then a 2 s tail (adopt, display)

A 25 ms heartbeat timer measures every GUI turn; a gap over 500 ms in any phase fails the run. Each run also needs
exactly one undo step and a successful result (the receipt's), and Fix Orientation its record on the card.

Environment: FOAMCAD_COMMIT_TOOLS (default FoamCAD_OrientFix,FoamCAD_RepairFixAll,FoamCAD_EnclosureBox),
FOAMCAD_COMMIT_RUNS (default 1), FOAMCAD_BLOCK_PAVILION (the STEP), FOAMCAD_BLOCK_OUT (JSONL rows go to
commit-rows.jsonl there). A tool written ``Tool@box`` runs on a 1000 x 500 x 300 mm box instead of the pavilion.

BUG-2645: every turn over the bar is classed ``machine`` or ``gui`` by the BUG-2637 classifier
(`stall_monitor.classify_turn` over the watcher's machine samples) when the session has one; without it the turn is
``unknown``. Only a machine turn is excused, and it is reported with its numbers. While the card opens, a widget
that gets a StyleChange after its Polish (re-polished against the window's style sheet) fails the run.
"""
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

import FoamApp
import FoamGui
import Part
import shiboken6
from PySide6 import QtCore, QtWidgets

LIMIT_MS = 500.0
BEAT_MS = 25
PAVILION = os.environ.get("FOAMCAD_BLOCK_PAVILION") or r"N:\FoamCAD\Pavilion_Handoff\Pavilion_Shell_vents50.step"
TOOLS = [t for t in (os.environ.get("FOAMCAD_COMMIT_TOOLS") or
                     "FoamCAD_OrientFix,FoamCAD_RepairFixAll,FoamCAD_EnclosureBox").split(",") if t]
RUNS = int(os.environ.get("FOAMCAD_COMMIT_RUNS") or 1)
PREVIEW_S, COMMIT_S, TAIL_S = 300.0, 400.0, 2.0
#: tools whose card shows a background preview that must land before OK (the record it shows is checked)
PREVIEWED = {"FoamCAD_OrientFix": "Enter applies this to"}
#: tools whose correct pavilion outcome is a refusal (the native reference: Fix All finds nothing with an automatic
#: fix after 117 s); the check is the refusal landing on the card with its reason, no undo step, no long GUI turn
REFUSED = {"FoamCAD_RepairFixAll": "nothing to"}

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui import job_host, panel, stall_monitor  # noqa: E402
from Gui.commands import session  # noqa: E402
from Gui.history_observer import install as install_history  # noqa: E402

app = QtWidgets.QApplication.instance()
window = FoamGui.getMainWindow()
out = Path(os.environ.get("FOAMCAD_BLOCK_OUT") or os.path.join(tempfile.gettempdir(), "foamcad-gui-block"))
out.mkdir(parents=True, exist_ok=True)
rows = out / "commit-rows.jsonl"
passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def pump(seconds, until=None):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        app.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.005)
    return until is None


def options_dock():
    dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    return dock if dock is not None and dock.isVisible() else None


def status_of(dock):
    try:
        return dock._foamcad_status.text()
    except (RuntimeError, AttributeError):
        return ""


# Every routed command goes through JobHost.submit; keep its receipts so the run reads the real result.
host = job_host.host()
receipts = []
_submit = host.submit


def recording_submit(doc, facade, command, then=None, **options):
    receipt = _submit(doc, facade, command, then=then, **options)
    receipts.append((command.command_id, receipt))
    return receipt


host.submit = recording_submit
shape = [None]


def close_all():
    dock = options_dock()
    if dock is not None and getattr(dock, "_foamcad_close", None):
        dock._foamcad_close()
    for name in list(FoamApp.listDocuments()):
        try:
            FoamApp.closeDocument(name)
        except Exception:  # noqa: BLE001
            pass
    pump(0.3)


def fixture(kind="pavilion"):
    close_all()
    doc = FoamApp.newDocument("Commit")
    FoamApp.setActiveDocument(doc.Name)
    if kind == "box":
        body = doc.addObject("Part::Feature", "Box")
        body.Shape = Part.makeBox(1000.0, 500.0, 300.0)
    else:
        if shape[0] is None:
            shape[0] = Part.read(PAVILION)
        body = doc.addObject("Part::Feature", "Pavilion")
        body.Shape = shape[0]
    doc.recompute()
    session(doc)
    install_history().reconcile(doc, "fixture")
    FoamGui.activeDocument().activeView().viewAxonometric()
    pump(1.0)   # the pavilion's own display mesh (background) and the warm copy settle before the clock starts
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, body.Name)
    pump(0.3)
    return doc, body


class StyleEvents(QtCore.QObject):
    """BUG-2645: while a card opens, every widget that gets a StyleChange after its Polish (a re-polish against the
    window's style sheet, with all its children) is counted; the open phase must have none."""

    def __init__(self):
        super().__init__()
        self.polished, self.repolished, self.qt_own, self.where = set(), {}, {}, {}

    def eventFilter(self, obj, event):  # noqa: N802 - Qt's name
        kind = event.type()
        if kind not in (QtCore.QEvent.Polish, QtCore.QEvent.StyleChange) or not obj.isWidgetType():
            return False
        key = shiboken6.getCppPointer(obj)[0]
        if kind == QtCore.QEvent.Polish:
            self.polished.add(key)
        elif key in self.polished:
            chain, w = [], obj
            while w is not None and len(chain) < 3:
                chain.append("%s/%s" % (w.metaObject().className(), w.objectName()))
                w = w.parentWidget()
            name = " < ".join(chain)
            # Qt's own: a combo's first addItem() moves its popup list's two scroll bars into the list (in QComboBox,
            # the same for every combo; Test/test_bug2645_panel_repolish.py); only the rest is the panel's doing
            qt_own = name.startswith("QScrollBar/ < QWidget/qt_scrollarea_") and name.endswith("< QComboBoxListView/")
            target = self.qt_own if qt_own else self.repolished
            target[name] = target.get(name, 0) + 1
            if not qt_own and name not in self.where:   # the Python frames that moved it, for the row
                self.where[name] = ["%s:%d:%s" % (Path(f.filename).name, f.lineno, f.name)
                                    for f in traceback.extract_stack()[-12:-1]]
        return False


def scheduler_idle(doc):
    entry = host.entries.get(doc.Name) if doc.Name in FoamApp.listDocuments() else None
    return entry is None or entry.scheduler.idle()


def classify(spans):
    """BUG-2645: the BUG-2637 class of each (start, end) epoch span, or "unknown" without a classifier."""
    read = getattr(stall_monitor, "read_machine_samples", None)
    judge = getattr(stall_monitor, "classify_turn", None)
    machine = stall_monitor._SHARED.get("machine_out")
    if not spans or read is None or judge is None or not machine:
        return [{"class": "unknown", "reasons": ["no classifier in this session"]} for _s in spans]
    paths = [machine, stall_monitor._SHARED.get("py_out") or machine.replace(".machine.jsonl", ".pystacks.jsonl")]
    end = max(b for _a, b in spans)
    pump(3.0, lambda: bool(read(machine, end, end + 60.0)))   # the watcher's record covering the end has landed
    samples = [r for p in paths for r in read(p, min(a for a, _b in spans) - 1.0, end + 1.0,
                                              kinds=("machine", "python_stacks"))]
    # A Python-stack read waits for the GIL, so a GUI thread holding it in a native call makes that read "late" too:
    # the class that excuses a turn is taken from the machine samples alone; the one with the reads is kept beside it.
    machine_only = [r for r in samples if r.get("kind", "machine") == "machine"]
    out = []
    for a, b in spans:
        verdict = judge(a, b, machine_only)
        with_reads = judge(a, b, samples)
        verdict["with_reads"] = {"class": with_reads["class"], "reasons": with_reads["reasons"],
                                 "py_read_ms": (with_reads.get("watch") or {}).get("py_read_ms")}
        out.append(verdict)
    return out


def drive(tool, run):
    tool, _, kind = tool.partition("@")
    doc, body = fixture(kind or "pavilion")
    names0, undo0 = {o.Name for o in doc.Objects}, doc.UndoCount
    beats, marks = [], []
    heart = QtCore.QTimer()
    heart.setTimerType(QtCore.Qt.PreciseTimer)   # BUG-2645 (PERF r12): a CoarseTimer may coalesce; the clock must not
    heart.setInterval(BEAT_MS)
    heart.timeout.connect(lambda: beats.append(time.perf_counter()))
    del receipts[:]
    row = {"tool": tool, "run": run, "state_icon_cache": hasattr(panel, "state_pixmap")}
    heart.start()
    pump(0.1)
    try:
        marks.append(("open", time.perf_counter()))
        styles = StyleEvents()
        app.installEventFilter(styles)
        try:
            FoamGui.runCommand(tool, 0)
            opened = pump(10.0, lambda: options_dock() is not None)
            pump(0.5)   # the card's first layout and paint
        finally:
            app.removeEventFilter(styles)
        row["repolished"] = styles.repolished
        row["polished"] = len(styles.polished)
        row["qt_own_repolish"] = sum(styles.qt_own.values())
        row["repolished_where"] = styles.where
        dock = options_dock()
        row["opened"] = opened
        if not opened:
            return row
        marks.append(("preview", time.perf_counter()))
        want = PREVIEWED.get(tool)
        if want:
            row["preview_landed"] = pump(PREVIEW_S, lambda: want in status_of(dock))
            row["preview_s"] = round(time.perf_counter() - marks[-1][1], 1)
            row["record_shown"] = status_of(dock)[:400]
        else:
            pump(1.0)
        marks.append(("apply", time.perf_counter()))
        dock._foamcad_apply_button.click()
        done = pump(COMMIT_S, lambda: bool(receipts) and all(r.done for _c, r in receipts))
        row["routed"] = [c for c, _r in receipts]
        row["commit_s"] = round(time.perf_counter() - marks[-1][1], 1)
        marks.append(("landing", time.perf_counter()))
        row["undo_at_receipt"] = doc.UndoCount - undo0
        refused = tool in REFUSED
        pump(30.0, lambda: (refused or doc.UndoCount != undo0) and scheduler_idle(doc))
        row["landing_s"] = round(time.perf_counter() - marks[-1][1], 1)
        pump(TAIL_S)
        row["status_after"] = status_of(dock)[:400]
        row["receipts_done"] = done
        results = []
        for command_id, receipt in receipts:
            result = getattr(receipt, "result", None)
            results.append({"command": command_id, "outcome": str(getattr(receipt, "outcome", "")),
                            "status": str(getattr(getattr(result, "status", None), "value", None)),
                            "message": (getattr(result, "message", "") or "")[:300],
                            # BUG-2646: where a slow commit spent its time (worker, handler, adopt)
                            "timings": {k: round(v, 3) for k, v in (getattr(receipt, "timings", None) or {}).items()
                                        if isinstance(v, (int, float)) and v >= 0.05},
                            "elapsed_s": round(getattr(receipt, "elapsed", 0.0), 2),
                            "created": [getattr(c, "identifier", str(c)) for c in getattr(result, "created", [])
                                        or []]})
        row["results"] = results
    finally:
        heart.stop()
        end = time.perf_counter()
        row["undo_delta"] = doc.UndoCount - undo0
        new = sorted({o.Name for o in doc.Objects} - names0)
        row["new_objects"] = new
        for name in new[-1:]:
            made = doc.getObject(name).Shape
            row["result_shape"] = {"faces": len(made.Faces), "solids": len(made.Solids),
                                   "volume": round(made.Volume, 3), "valid": made.isValid()}
        phases = {}
        for a, b in zip(beats, beats[1:]):
            phase = [name for name, at in marks if at <= a][-1:] or ["open"]
            phases[phase[0]] = max(phases.get(phase[0], 0.0), (b - a) * 1000.0)
        if beats:   # the turn still running when the clock stopped
            phase = [name for name, at in marks if at <= beats[-1]][-1:] or ["open"]
            phases[phase[0]] = max(phases.get(phase[0], 0.0), (end - beats[-1]) * 1000.0)
        row["max_turn_ms"] = {k: round(v, 1) for k, v in phases.items()}
        wall = time.time() - time.perf_counter()
        ticks = beats + [end]
        over = [(a, b) for a, b in zip(ticks, ticks[1:]) if (b - a) * 1000.0 > LIMIT_MS]
        row["over"] = [{"ms": round((b - a) * 1000.0, 1), "at_wall": round(a + wall, 3),
                        "phase": ([n for n, at in marks if at <= a][-1:] or ["open"])[0], **verdict}
                       for (a, b), verdict in zip(over, classify([(a + wall, b + wall) for a, b in over]))]
        # BUG-2645: the beat-file writes that took 20 ms or more (only with PERF r10's timing overlay), per run and
        # beside each turn over the bar they overlap
        slow = stall_monitor._SHARED.get("r10_slow_utime")
        if slow is not None:
            t0 = (beats[0] if beats else end) + wall
            mine = [w for w in slow if t0 <= w[0] <= end + wall]
            row["slow_utime"] = {"count": len(mine), "max_ms": max([w[1] for w in mine] or [0.0]),
                                 "over_100ms": [w for w in mine if w[1] >= 100.0]}
            for turn in row["over"]:
                a, b = turn["at_wall"], turn["at_wall"] + turn["ms"] / 1000.0
                turn["slow_utime"] = [w for w in mine if w[0] <= b and w[0] + w[1] / 1000.0 >= a]
        # BUG-2645: the staged apply's steps (only with PERF r10's adopt overlay): each prepare / apply in the run, and
        # those overlapping a turn over the bar beside it
        steps = stall_monitor._SHARED.get("r10_adopt")
        if steps is not None:
            t0 = (beats[0] if beats else end) + wall
            row["adopt"] = [x for x in steps if t0 <= x["wall"] <= end + wall]
            for turn in row["over"]:
                a, b = turn["at_wall"], turn["at_wall"] + turn["ms"] / 1000.0
                turn["adopt"] = [x for x in row["adopt"] if x["wall"] <= b and x["wall"] + x["ms"] / 1000.0 >= a]
        # BUG-2645: GUI-thread callbacks of 100 ms or more (only with PERF r12's slot profiler overlay): each in the run,
        # and those overlapping a turn over the bar beside it
        slots = stall_monitor._SHARED.get("r12_slots")
        if slots is not None:
            t0 = (beats[0] if beats else end) + wall
            row["slots"] = [x for x in slots if t0 <= x["wall"] + x["ms"] / 1000.0 and x["wall"] <= end + wall]
            for turn in row["over"]:
                a, b = turn["at_wall"], turn["at_wall"] + turn["ms"] / 1000.0
                turn["slots"] = [x for x in row["slots"] if x["wall"] <= b and x["wall"] + x["ms"] / 1000.0 >= a]
        row["load_note"] = "see the session runner's load lines"
        with open(rows, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    return row


for run in range(1, RUNS + 1):
    for tool in TOOLS:
        try:
            row = drive(tool, run)
        except Exception:  # noqa: BLE001
            check("%s run %d raised:\n%s" % (tool, run, traceback.format_exc()), False)
            continue
        tool = tool.partition("@")[0]
        # BUG-2645: a turn over the bar classed "machine" (BUG-2637) is reported with its numbers, not failed
        gui_over = [t for t in row.get("over", []) if t.get("class") != "machine"]
        for t in row.get("over", []):
            print("    over %.1f ms in %s: %s %s %s" % (t["ms"], t["phase"], t.get("class"), t.get("reasons"),
                                                   json.dumps(t.get("watch"))[:300]), flush=True)
        worst = max([t["ms"] for t in gui_over] or [min(LIMIT_MS, max(row.get("max_turn_ms", {}).values() or [0.0]))])
        print("  %-22s run %d  turns %s  undo %+d  preview %s s  commit %s s  landing %s s  %s" % (
            tool, run, row.get("max_turn_ms"), row.get("undo_delta", 0), row.get("preview_s"), row.get("commit_s"),
            row.get("landing_s"), json.dumps(row.get("results"))[:400]), flush=True)
        if tool in REFUSED:
            shown = row.get("status_after", "")
            check("%s run %d: refused (%s), reason on the card (%r), no undo step (%+d), no GUI turn over %d ms "
                  "(%.1f)" % (tool, run, [r["status"] for r in row.get("results", [])], shown[:120],
                              row.get("undo_delta", 0), LIMIT_MS, worst),
                  row.get("opened") and row.get("receipts_done") and REFUSED[tool] in shown.lower()
                  and all(r["status"] == "ROLLED_BACK" for r in row.get("results", [])) and row.get("results")
                  and row.get("undo_delta") == 0 and worst <= LIMIT_MS)
            continue
        ok = [r for r in row.get("results", []) if r["status"] in ("COMMITTED", "REQUIRES_REVIEW")]
        check("%s run %d: opened, committed (%s), one undo step (%+d), no GUI turn over %d ms (%.1f)" % (
            tool, run, [r["status"] for r in row.get("results", [])], row.get("undo_delta", 0), LIMIT_MS, worst),
            row.get("opened") and len(ok) >= 1 and row.get("undo_delta") == 1 and worst <= LIMIT_MS)
        check("%s run %d: the card opened with no widget re-polished (%d polished, re-polished %s, Qt's own combo "
              "scroll bars %s)" % (tool, run, row.get("polished", 0), row.get("repolished"), row.get("qt_own_repolish")),
              row.get("opened") and not row.get("repolished"))
        if tool in PREVIEWED:
            check("%s run %d: the preview landed (%s s) with its record shown" % (tool, run, row.get("preview_s")),
                  row.get("preview_landed") and "deviation" in row.get("record_shown", "").lower())

host.submit = _submit
close_all()
print("bug2623_2635_commit_gui_check: %d pass / %d fail" % (passed, failed), flush=True)
