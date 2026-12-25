# SPDX-License-Identifier: LGPL-2.1-or-later
"""Critical-interaction campaign runner (PLAN-015 section 12.3, package N9-02).

The campaign performs model-changing GUI actions with real input and checks each one
against an oracle. It is the instrument behind the "Critical interaction" row of the
campaign table: at least 1,000 completed model-changing GUI actions with zero crash,
wrong target, corruption or bad transaction.

What one action is
    1. The target is chosen by a real mouse click on the 3D canvas (QTest), verified
       against the pick the viewer reports before the click and the selection after it.
    2. The tool is opened by a real click on its visible ribbon button.
    3. The options panel is filled by real mouse and key events (double-click, Ctrl+A,
       typed digits, Tab; Down/Up on combo boxes; a click on check boxes).
    4. The action is committed by a real click on Done, Ctrl+Enter or Enter (chosen by
       the seed), sometimes immediately after typing (no settle) to race the preview.
    5. The oracle runs: the whole visible model equals the expected solids (target,
       collateral), exactly one undo step was added, Ctrl+Z (or the ribbon button)
       restores the previous model exactly with the undo/redo counters back, and Ctrl+Y
       (or the button) restores the committed model.
    Negative actions (cancel, refused input, armed tool then Esc) expect no model change
    and no undo step, or a valid single-step commit; a silent refusal is a failure.

Input route (section 12.4): scene bodies are set up through the facade
(CAD.PRIMITIVE.CREATE), everything under test is real input. Where an action uses an API
(setFocus on a combo box before keystrokes) the record says so in ``route``.

What is not a pass
    * an injection that missed its stage (the click did not select the intended
      element, the ribbon button was not visible, the panel did not open) is
      ``invalid``: counted and reported separately, never as a pass;
    * a 0/0 record, a session that ended mid-action (recorded as ``crash``), a
      session with no journal, a record written before the end of the run;
    * an exit code without assertions.

Seeded and resumable
    The plan is a pure function of (seed, index); the journal (``journal.jsonl``, one
    fsync'd line per event) is the source of truth, so a run that dies resumes at the
    first unfinished index and a dangling ``start`` becomes a ``crash`` result.

Two ways to run it
    Launcher (plain CPython, drives as many GUI sessions as needed)::

        python Distribution/critical_campaign.py --actions 1000 --seed 20261022 --out <dir>

    One GUI session through the evidence runner, parameters from the environment::

        FOAMCAD_CAMPAIGN_ACTIONS=100 FOAMCAD_CAMPAIGN_OUT=<dir> \
            python Distribution/gui_evidence.py --script Distribution/critical_campaign.py

The same file is the launcher (as ``__main__`` outside the GUI) and the in-GUI driver
(as the script ``critical_campaign`` inside ``gui_evidence.py``).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import random
import statistics
import subprocess
import sys
import time
import traceback
from pathlib import Path

HARNESS_VERSION = "1.0"
FORMAT = "foamcad.critical-campaign"
ENV = "FOAMCAD_CAMPAIGN_"
DEFAULT_SEED = 20261022
DEFAULT_ACTIONS = 100

# --------------------------------------------------------------------------------------
# The frozen task set (PLAN-015 section 10 journeys, 12 tasks) and the action classes.
# Pure data: no Qt, no FoamCAD. Plan/artifacts/plan015-W1-*/N9-02/tasks.md is the prose.

TASKS = {
    "T01": "Bracket from a sketch region: pull, hole, fillet (Q01, Q02)",
    "T02": "Early-dimension change with a downstream rebuild (Q02, Q04, Q17)",
    "T03": "Failed feature, refusal and recovery (Q04)",
    "T04": "Direct edit of an imported body: move a face or bore, resize, replace (Q05)",
    "T05": "Configured part family and equations (Q03, Q17)",
    "T06": "Assembly mates and motion (Q06, Q07)",
    "T07": "Assembly drawing with BOM update (Q12)",
    "T08": "Save, interrupt, recover and reopen (Q16)",
    "T09": "Dirty assembly: combine, heal, fill, Auto-Prep (Q08, Q18)",
    "T10": "Manifold: enclosure, fluid extraction, caps, named regions (Q10)",
    "T11": "Conjugate interfaces: ownership and region naming (Q11)",
    "T12": "Exchange: STEP/DXF export, reopen, reimport (Q13, Q14, Q15)",
}

#: id -> (task, weight, model_changing, description). Weights are relative.
ACTION_CLASSES = {
    "PULL_FACE": ("T01", 16, True, "Pull a face (add or cut) with typed distance"),
    "PULL_NEW_BODY": ("T01", 4, True, "Pull a face with Result = New body"),
    "ARMED_PULL": ("T04", 8, True, "Arm Pull, pick the face afterwards (preselect vs select-after)"),
    "ROUND_EDGE": ("T01", 10, True, "Pull an edge: Edge round"),
    "CHAMFER_EDGE": ("T03", 6, True, "Pull an edge: Chamfer"),
    "FILLET_EDGES": ("T01", 10, True, "Fillet one or two edges (ribbon Fillet)"),
    "MOVE_FACE": ("T04", 8, True, "Move a face by a typed distance"),
    "OFFSET_FACE": ("T04", 4, True, "Offset a face by a typed distance"),
    "HOLE_THROUGH": ("T01", 8, True, "Simple through hole on a picked face"),
    "COMBINE": ("T09", 10, True, "Combine two picked bodies: merge, subtract or intersect"),
    "CREATE_BOX": ("T01", 6, True, "Create a box from the ribbon with typed size"),
    "CANCEL_PULL": ("T03", 4, False, "Type a distance, then Esc: nothing may change"),
    "NEG_PULL_TOO_DEEP": ("T03", 3, False, "Pull deeper than the body: refusal or one valid step"),
    "NEG_FILLET_TOO_LARGE": ("T03", 3, False, "Fillet radius larger than the body: refusal or one valid step"),
    "ARM_THEN_ESC": ("T03", 2, False, "Arm Pull with an empty selection, then Esc"),
}

#: Tasks with no GUI-only action class, and why (PLAN-015 W2 N9-M1R). A task is either driven by an
#: ACTION_CLASSES entry or listed here with the reason; test_critical_campaign enforces the partition.
UNDRIVEN_TASKS = {
    "T02": "needs a parametric history to edit (dimension edit then downstream rebuild); no seeded scene builds one from the GUI alone, and the oracle needs the rebuilt volumes of every dependent feature",
    "T05": "needs a configured family/spreadsheet fixture; the configuration table and equations are authored through the family panels (N9-14), which have no seeded-random value domain yet",
    "T06": "assembly mates and motion run through stock Assembly drag (a bypass, bypass.csv B-E6-1); there is no FoamCAD-owned mate command whose result the oracle can predict",
    "T07": "drawing and BOM need an assembly fixture and a drawing page; the BOM text has no volume/bbox oracle in this harness",
    "T08": "save, interrupt and recover needs a process kill and relaunch, which a single in-process campaign session cannot do (N9-03 / the lifecycle matrix own it)",
    "T10": "enclosure, fluid extraction and named regions need the CFD-prep panels (N9-11b) and a region-name oracle, not the solid volume/bbox oracle used here",
    "T11": "conjugate interface ownership needs two touching bodies with materials and a region-ownership oracle; none exists in the harness",
    "T12": "STEP/DXF export, reopen and reimport leave the model unchanged by design, so the volume/bbox oracle cannot distinguish pass from no-op; needs a round-trip comparison oracle",
}

COMMIT_ROUTES = (("done", 45), ("ctrl_enter", 30), ("enter", 15), ("double", 10))
UNDO_ROUTES = (("ctrl_z", 70), ("ribbon", 30))
OUTCOMES = ("pass", "fail", "expected-negative", "invalid", "skip", "timeout", "crash")


def _weighted(rng, pairs):
    total = sum(w for _, w in pairs)
    x = rng.uniform(0, total)
    for item, w in pairs:
        x -= w
        if x <= 0:
            return item
    return pairs[-1][0]


def action_seed(seed: int, index: int, salt: str = "action") -> int:
    return int.from_bytes(hashlib.sha256(("%s:%s:%s" % (seed, salt, index)).encode()).digest()[:8], "big")


def plan_action(seed: int, index: int, only=None) -> dict:
    """The action at *index* of the stream for *seed*: a pure function, so a run resumes anywhere."""
    rng = random.Random(action_seed(seed, index))
    names = [n for n in ACTION_CLASSES if not only or n in only]
    cls = _weighted(rng, [(n, ACTION_CLASSES[n][1]) for n in names])
    task, _, model_changing, _ = ACTION_CLASSES[cls]
    return {"index": index, "class": cls, "task": task, "model_changing": model_changing,
            "seed": action_seed(seed, index),
            "commit_route": _weighted(rng, COMMIT_ROUTES), "undo_route": _weighted(rng, UNDO_ROUTES),
            "settle": rng.random() < 0.7}


# --------------------------------------------------------------------------------------
# Pure oracle arithmetic (unit-tested without FoamCAD).

TOL_VOL_REL = 1e-5
TOL_VOL_ABS = 1e-3
TOL_BBOX = 1e-3


def pull_box(spec: dict, axis: int, sign: int, d: float) -> tuple:
    """(volume, bbox) of an axis-aligned box after its face (axis, sign) moves out by *d* (negative cuts)."""
    lo = [spec["pos"][i] for i in range(3)]
    hi = [spec["pos"][i] + spec["size"][i] for i in range(3)]
    if sign > 0:
        hi[axis] += d
    else:
        lo[axis] -= d
    dims = [hi[i] - lo[i] for i in range(3)]
    return dims[0] * dims[1] * dims[2], tuple(lo + hi)


def fillet_volume_delta(length: float, radius: float) -> float:
    """Volume removed by a constant-radius round on a straight 90-degree edge."""
    return -(1.0 - math.pi / 4.0) * radius * radius * length


def chamfer_volume_delta(length: float, distance: float) -> float:
    return -0.5 * distance * distance * length


def hole_volume_delta(diameter: float, depth: float) -> float:
    return -math.pi * (diameter / 2.0) ** 2 * depth


def solid_entry(volume: float, bbox) -> dict:
    return {"vol": float(volume), "bbox": tuple(float(x) for x in bbox)}


def entries_match(actual: dict, expected: dict, tol_rel=TOL_VOL_REL, tol_abs=TOL_VOL_ABS, tol_bbox=TOL_BBOX) -> bool:
    if abs(actual["vol"] - expected["vol"]) > max(tol_abs, tol_rel * abs(expected["vol"])):
        return False
    return all(abs(a - b) <= tol_bbox for a, b in zip(actual["bbox"], expected["bbox"]))


def match_solids(actual: list, expected: list, **tol) -> tuple:
    """Multiset comparison of visible solids. -> (ok, unmatched_actual, unmatched_expected)."""
    left = list(actual)
    missing = []
    for want in expected:
        for i, have in enumerate(left):
            if entries_match(have, want, **tol):
                del left[i]
                break
        else:
            missing.append(want)
    return (not left and not missing), left, missing


def replace_target(before: list, target_index: int, new_entries: list) -> list:
    """The expected visible solids after the target entry is replaced (or removed) and others are added."""
    return [e for i, e in enumerate(before) if i != target_index] + list(new_entries)


# --------------------------------------------------------------------------------------
# Journal and record (pure).


def journal_append(path: Path, event: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(event, sort_keys=True) + "\n"
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())


def journal_read(path: Path) -> list:
    events = []
    if not path.is_file():
        return events
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except ValueError:
                events.append({"ev": "corrupt", "text": line[:200]})
    return events


def settle_dangling(path: Path, note: str) -> list:
    """Turn every ``start`` without an ``end`` into a ``crash`` end. Returns the indices closed."""
    events = journal_read(path)
    ended = {e["index"] for e in events if e.get("ev") == "end"}
    closed = []
    for e in events:
        if e.get("ev") == "start" and e["index"] not in ended:
            journal_append(path, {"ev": "end", "index": e["index"], "outcome": "crash", "class": e.get("class"),
                                  "task": e.get("task"), "model_changing": e.get("model_changing", False),
                                  "committed": False, "checks": [], "error": note, "route": {}, "ms": {}})
            ended.add(e["index"])
            closed.append(e["index"])
    return closed


def next_index(events: list) -> int:
    seen = [e["index"] for e in events if e.get("ev") in ("start", "end")]
    return max(seen) + 1 if seen else 0


def _judged(e: dict) -> dict:
    """*e*, with an "invalid" action whose oracle had already failed counted as "fail" (BUG-1494): a later step
    that could not run does not erase a failed check."""
    if e.get("outcome") == "invalid" and any(not c.get("ok", True) for c in e.get("checks", ())):
        return dict(e, outcome="fail")
    return e


def completed_model_changing(events: list) -> int:
    return sum(1 for e in map(_judged, events) if e.get("ev") == "end" and e.get("model_changing")
               and e.get("committed") and e.get("outcome") in ("pass", "fail"))


def _percentile(values, p):
    if not values:
        return None
    values = sorted(values)
    k = max(0, min(len(values) - 1, int(math.ceil(p / 100.0 * len(values))) - 1))
    return values[k]


def build_record(events: list, config: dict, environment: dict, finished: bool) -> dict:
    ends = [_judged(e) for e in events if e.get("ev") == "end"]
    totals = {k: 0 for k in OUTCOMES}
    for e in ends:
        totals[e.get("outcome", "fail")] = totals.get(e.get("outcome", "fail"), 0) + 1
    by_class, by_task, routes, timing = {}, {}, {}, {}
    for e in ends:
        c = by_class.setdefault(e.get("class", "?"), {k: 0 for k in OUTCOMES})
        c[e.get("outcome", "fail")] += 1
        t = by_task.setdefault(e.get("task", "?"), {k: 0 for k in OUTCOMES})
        t[e.get("outcome", "fail")] += 1
        for key, value in (e.get("route") or {}).items():
            routes.setdefault(key, {}).setdefault(str(value), 0)
            routes[key][str(value)] += 1
        for key, value in (e.get("ms") or {}).items():
            timing.setdefault(key, []).append(value)
    perf = {k: {"n": len(v), "median": statistics.median(v), "p95": _percentile(v, 95), "max": max(v)}
            for k, v in timing.items() if v}
    failures = [{"index": e["index"], "class": e.get("class"), "outcome": e.get("outcome"),
                 "failed_checks": [c["name"] + (": " + c.get("detail", "") if c.get("detail") else "")
                                   for c in e.get("checks", []) if not c.get("ok")],
                 "error": (e.get("error") or "")[-400:], "screenshot": e.get("screenshot", "")}
                for e in ends if e.get("outcome") in ("fail", "crash", "timeout")]
    invalid = [{"index": e["index"], "class": e.get("class"), "reason": (e.get("error") or "")[:200]}
               for e in ends if e.get("outcome") == "invalid"]
    assertions = sum(len(e.get("checks", [])) for e in ends)
    done = completed_model_changing(events)
    target = int(config.get("actions", 0))
    judged = totals["pass"] + totals["fail"] + totals["expected-negative"] + totals["crash"] + totals["timeout"]
    invalid_fraction = totals["invalid"] / float(max(1, judged + totals["invalid"]))
    reasons = []
    if not ends:
        reasons.append("no action ended (0/0 is not a pass)")
    if assertions == 0:
        reasons.append("no assertions were evaluated")
    if done < target:
        reasons.append("only %d of %d model-changing actions completed" % (done, target))
    if totals["fail"] or totals["crash"] or totals["timeout"]:
        reasons.append("%d fail, %d crash, %d timeout" % (totals["fail"], totals["crash"], totals["timeout"]))
    if invalid_fraction > float(config.get("max_invalid_fraction", 0.25)):
        reasons.append("invalid injections %.0f%% exceed the cap" % (100 * invalid_fraction))
    if not finished:
        reasons.append("the run did not finish: partial record")
    return {
        "format": FORMAT, "harness_version": HARNESS_VERSION, "finished": bool(finished),
        "verdict": "green" if not reasons else "not-green", "verdict_reasons": reasons,
        "config": config, "environment": environment,
        "input_route": "real input (QTest mouse and key events on canvas, ribbon, options panel); scene setup through the "
                       "facade (CAD.PRIMITIVE.CREATE); undo and redo by Ctrl+Z / Ctrl+Y or ribbon buttons",
        "totals": totals, "actions_ended": len(ends), "assertions": assertions,
        "completed_model_changing": done, "target_model_changing": target,
        "meets_minimum": done >= target and target >= 1000,
        "invalid_fraction": round(invalid_fraction, 4),
        "by_class": by_class, "by_task": by_task, "routes": routes, "performance_ms": perf,
        "failures": failures, "invalid": invalid,
        "tasks_without_driver": sorted(set(TASKS) - {v[0] for v in ACTION_CLASSES.values()}),
        "tolerances": {"volume_relative": TOL_VOL_REL, "volume_absolute_mm3": TOL_VOL_ABS, "bbox_mm": TOL_BBOX},
        "written_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def write_record(out: Path, config: dict, environment: dict, finished: bool) -> dict:
    record = build_record(journal_read(out / "journal.jsonl"), config, environment, finished)
    tmp = out / "record.json.tmp"
    tmp.write_text(json.dumps(record, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, out / "record.json")
    return record


def config_from_env(env=None) -> dict:
    env = os.environ if env is None else env
    here = Path(__file__).resolve() if "__file__" in globals() else Path.cwd()
    root = here.parents[4] if len(here.parents) > 4 else Path.cwd()
    out = env.get(ENV + "OUT") or str(root / "build" / "release" / "critical-campaign")
    only = [s for s in env.get(ENV + "ONLY", "").split(",") if s]
    return {
        "seed": int(env.get(ENV + "SEED", DEFAULT_SEED)), "actions": int(env.get(ENV + "ACTIONS", DEFAULT_ACTIONS)),
        "out": out, "only": only, "session_seconds": float(env.get(ENV + "SESSION_SECONDS", 600)),
        "max_invalid_fraction": float(env.get(ENV + "MAX_INVALID_FRACTION", 0.25)),
        "action_timeout_s": float(env.get(ENV + "ACTION_TIMEOUT", 60)),
        "candidate": env.get(ENV + "CANDIDATE", ""), "hard_cap_factor": 2.0,
        "replay": [int(s) for s in env.get(ENV + "REPLAY", "").split(",") if s],
        "repeat": max(1, int(env.get(ENV + "REPEAT", 1))),
    }


# --------------------------------------------------------------------------------------
# Launcher (CPython).


def _gui_evidence_path() -> Path:
    return Path(__file__).resolve().with_name("gui_evidence.py")


def launch(args) -> int:
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    config = config_from_env({})
    config.update({"seed": args.seed, "actions": args.actions, "out": str(out), "only": args.only or [],
                   "session_seconds": args.session_seconds, "max_invalid_fraction": args.max_invalid_fraction,
                   "candidate": args.candidate or ""})
    if getattr(args, "replay", None):
        return launch_replay(args, out)
    journal = out / "journal.jsonl"
    cap = int(args.actions * config["hard_cap_factor"]) + 20
    stalled = 0
    chunk = 0
    while True:
        settle_dangling(journal, "session ended during the action (process died or timed out)")
        events = journal_read(journal)
        if completed_model_changing(events) >= args.actions or next_index(events) >= cap:
            break
        before = len([e for e in events if e.get("ev") == "end"])
        chunk += 1
        env = dict(os.environ)
        env.setdefault("FOAMCAD_STALL_NATIVE", "1")  # BUG-1741: a hang leaves a native-thread stack file, not only a timeout
        env.update({ENV + "SEED": str(args.seed), ENV + "ACTIONS": str(args.actions), ENV + "OUT": str(out),
                    ENV + "SESSION_SECONDS": str(args.session_seconds),
                    ENV + "MAX_INVALID_FRACTION": str(args.max_invalid_fraction),
                    ENV + "ONLY": ",".join(args.only or []), ENV + "CANDIDATE": args.candidate or ""})
        cmd = [sys.executable, str(_gui_evidence_path()), "--script", str(Path(__file__).resolve()),
               "--timeout", str(int(args.session_seconds + 300)), "--json", str(out / ("session-%02d.json" % chunk))]
        if args.skip_build_check:
            cmd.append("--skip-build-check")
        print("campaign: GUI session %d (completed %d of %d)" % (chunk, completed_model_changing(events), args.actions),
              flush=True)
        with open(out / ("session-%02d.txt" % chunk), "w", encoding="utf-8") as log:
            subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, env=env, timeout=args.session_seconds + 600 + 1800)  # the GUI.lock wait counts
        after = len([e for e in journal_read(journal) if e.get("ev") == "end"])
        stalled = stalled + 1 if after <= before else 0
        if stalled >= 2 or chunk >= args.max_sessions:
            print("campaign: no progress in two sessions or session cap reached; stopping", flush=True)
            break
    settle_dangling(journal, "session ended during the action (process died or timed out)")
    env_record = json.loads((out / "environment.json").read_text()) if (out / "environment.json").is_file() else {}
    record = write_record(out, config, env_record, finished=True)
    print(json.dumps({k: record[k] for k in ("verdict", "verdict_reasons", "totals", "completed_model_changing",
                                             "target_model_changing", "invalid_fraction")}, indent=1))
    return 0 if record["verdict"] == "green" else 1


def launch_replay(args, out) -> int:
    """BUG-1680: replay chosen action indices (``--replay 504 735 --repeat 20``) in ONE bounded GUI session.

    The indices are replayed through the same ``plan_action``/``run_action`` as the campaign, but alone: no
    journal resume and no record. Every attempt is one ``replay.jsonl`` line written *before* the action runs
    (``ev: start``) and after (``ev: end``), so a hang leaves a dangling start, and the stall monitor's native
    watcher (FOAMCAD_STALL_NATIVE, default on here) leaves the native stacks of the stuck process.
    """
    env = dict(os.environ)
    env.setdefault("FOAMCAD_STALL_NATIVE", "1")
    env.update({ENV + "SEED": str(args.seed), ENV + "OUT": str(out), ENV + "SESSION_SECONDS": str(args.session_seconds),
                ENV + "REPLAY": ",".join(str(i) for i in args.replay), ENV + "REPEAT": str(args.repeat),
                ENV + "ONLY": ",".join(args.only or [])})
    env.setdefault("FOAMCAD_GUI_STALL_LOG", str(out / "replay-stall"))
    cmd = [sys.executable, str(_gui_evidence_path()), "--script", str(Path(__file__).resolve()),
           "--timeout", str(int(args.session_seconds + 300)), "--json", str(out / "replay-session.json")]
    if args.skip_build_check:
        cmd.append("--skip-build-check")
    with open(out / "replay-session.txt", "w", encoding="utf-8") as log:
        proc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, env=env, timeout=args.session_seconds + 600 + 1800)  # the GUI.lock wait (up to 30 min) counts
    events = [json.loads(line) for line in (out / "replay.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]         if (out / "replay.jsonl").is_file() else []
    starts = [e for e in events if e.get("ev") == "start"]
    ends = [e for e in events if e.get("ev") == "end"]
    outcomes = {}
    for e in ends:
        outcomes[e.get("outcome")] = outcomes.get(e.get("outcome"), 0) + 1
    dangling = len(starts) - len(ends)
    print(json.dumps({"session_rc": proc.returncode, "attempts_started": len(starts), "attempts_ended": len(ends),
                      "dangling": dangling, "outcomes": outcomes}, indent=1))
    return 0 if dangling == 0 and proc.returncode == 0 else 1


# --------------------------------------------------------------------------------------
# In-GUI driver. Everything below needs a live FoamCAD GUI session.


class Invalid(Exception):
    """The injection missed its stage; not a product verdict."""


class Rec:
    def __init__(self, plan):
        self.data = {"ev": "end", "index": plan["index"], "class": plan["class"], "task": plan["task"],
                     "model_changing": plan["model_changing"], "seed": plan["seed"], "committed": False,
                     "route": {"commit": plan["commit_route"], "undo": plan["undo_route"],
                                "settle": "settled" if plan["settle"] else "rapid"},
                     "checks": [], "ms": {}, "outcome": "pass", "error": "", "options": []}

    def check(self, name, ok, detail=""):
        self.data["checks"].append({"name": name, "ok": bool(ok), "detail": str(detail)[:300]})
        return bool(ok)

    def fail_count(self):
        return sum(1 for c in self.data["checks"] if not c["ok"])


def checkbox_click_point(width, height):
    """Where to click a QCheckBox: on its indicator (about 10 px from the left edge, vertically centred), never the centre."""
    return (min(10, max(0, width // 2)), height // 2)


def foreground():
    """The program and window title in front (Windows), for the note that ours could not come forward."""
    import ctypes
    from ctypes import wintypes
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    user32.GetForegroundWindow.restype = kernel32.OpenProcess.restype = ctypes.c_void_p
    window, pid = ctypes.c_void_p(user32.GetForegroundWindow()), wintypes.DWORD()
    user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
    title, path, size = ctypes.create_unicode_buffer(200), ctypes.create_unicode_buffer(400), wintypes.DWORD(400)
    user32.GetWindowTextW(window, title, 200)
    process = ctypes.c_void_p(kernel32.OpenProcess(0x1000, False, pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    kernel32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size))
    kernel32.CloseHandle(process)
    return "pid %d %s %r" % (pid.value, path.value.rsplit("\\", 1)[-1] or "?", title.value)


class Session:
    """Real-input helpers and the scene. One per GUI session."""

    def __init__(self, config):
        import FoamApp
        import FoamGui
        from PySide6 import QtCore, QtGui, QtTest, QtWidgets
        self.FoamApp, self.Gui = FoamApp, FoamGui
        self.QtCore, self.QtGui, self.QtTest, self.QtWidgets = QtCore, QtGui, QtTest, QtWidgets
        self.Q = QtCore.Qt
        self.app = QtWidgets.QApplication.instance()
        self.window = FoamGui.getMainWindow()
        self.config = config
        try:
            import Gui.commands  # noqa: F401 - already imported by the workbench
        except ImportError:
            module = Path(__file__).resolve().parents[1]
            sys.path.insert(0, str(module))
        from Gui.commands import invoke, session
        from Gui.history_observer import install as install_history
        # BUG-2421: a routed command's result, once it ended. Imported as a top-level module, like
        # the checks do: inside FoamCAD `Test` is the stock test package, not this Test folder
        # (BUG-3036).
        test_dir = str(Path(__file__).resolve().parents[1] / "Test")
        if test_dir not in sys.path:
            sys.path.insert(0, test_dir)
        from job_wait import resolve
        from foamcad.facade import Quantity
        self.resolve = resolve
        self.invoke, self.session_fn, self.install_history, self.Quantity = invoke, session, install_history, Quantity
        self.doc = None
        self.view = None
        self.canvas = None
        self.pool = []
        self.scene_no = 0
        self.fixture_log = []
        self.ribbon_unusable = []
        self.undo_noop = None  # BUG-1593: the keyboard/window state captured when a Ctrl+Z changed nothing

    # ---- plumbing
    def pump(self, n=15):
        for _ in range(n):
            self.app.processEvents()

    def wait(self, ms=150):
        self.QtTest.QTest.qWait(ms)
        self.pump(3)

    def wait_for(self, cond, timeout=5.0, step=40):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if cond():
                return True
            self.wait(step)
        return bool(cond())

    def mm(self, v):
        return self.Quantity(float(v), "mm")

    # ---- scene
    def new_scene(self, index):
        """Fresh document with six disjoint boxes; the previous document is closed (a lifecycle step of its own)."""
        if self.doc is not None:
            try:
                self.Gui.Selection.clearSelection()
                self.FoamApp.closeDocument(self.doc.Name)
            except Exception:  # noqa: BLE001 - already gone
                pass
        self.scene_no += 1
        rng = random.Random(action_seed(self.config["seed"], index, "scene"))
        name = "Campaign%d" % self.scene_no
        self.doc = self.FoamApp.newDocument(name)
        self.FoamApp.setActiveDocument(self.doc.Name)
        self.Gui.setActiveDocument(self.doc.Name)
        self.view = self.Gui.activeDocument().activeView()
        self.view.viewAxonometric()
        self.session_fn(self.doc)
        self.install_history().reconcile(self.doc, "campaign scene")
        self.pool = []
        specs = []
        for gx in range(3):
            for gy in range(2):
                size = rng.sample(range(18, 41), 3)
                pos = (100 + 80 * gx, 80 * gy, 0)
                spec = {"size": tuple(size), "pos": pos}
                r = self.resolve(self.invoke("CAD.PRIMITIVE.CREATE", kind="box", length=self.mm(size[0]),
                                             width=self.mm(size[1]), height=self.mm(size[2]),
                                             position=tuple(self.mm(v) for v in pos)))
                spec["name"] = r.created[0].identifier
                self.pool.append(spec)
                specs.append({"size": size, "pos": pos})
        self.fixture_log.append(specs)
        self.fit()
        self.canvas = self.find_canvas()
        self.install_history().reconcile(self.doc, "campaign scene")
        return self.doc

    def fit(self):
        self.view.fitAll()
        self.wait(200)

    def find_canvas(self):
        for w in self.window.findChildren(self.QtWidgets.QWidget):
            if w.isVisible() and (w.inherits("QOpenGLWidget") or w.inherits("QGLWidget")):
                p = w.parentWidget()
                while p is not None and not p.inherits("Gui::View3DInventorViewer"):
                    p = p.parentWidget()
                if p is not None:
                    return w
        raise Invalid("no 3D canvas")

    def ensure_scene(self, index, need_pristine=1):
        alive = self.doc is not None and self.doc.Name in self.FoamApp.listDocuments()
        crowded = alive and len(self.doc.Objects) > 40
        if not alive or len(self.pool) < need_pristine or crowded:
            self.new_scene(index)

    def take_box(self, rng):
        spec = self.pool[rng.randrange(len(self.pool))]
        return spec

    def retire(self, spec):
        if spec in self.pool:
            self.pool.remove(spec)

    # ---- snapshot / oracle
    def snapshot(self):
        solids = []
        names = []
        for o in self.doc.Objects:
            names.append(o.Name)
            sh = getattr(o, "Shape", None)
            if sh is None or sh.isNull() or not sh.Solids:
                continue
            try:
                if o.getParentGeoFeatureGroup() is not None:
                    continue  # a feature inside a Body: the Body itself carries the same solid
            except Exception:  # noqa: BLE001
                pass
            try:
                visible = bool(o.ViewObject.Visibility)
            except Exception:  # noqa: BLE001
                visible = True
            if not visible:
                continue
            bb = sh.BoundBox
            e = solid_entry(sh.Volume, (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax))
            e.update({"name": o.Name, "valid": bool(sh.isValid()), "solids": len(sh.Solids)})
            solids.append(e)
        return {"undo": self.doc.UndoCount, "redo": self.doc.RedoCount, "names": sorted(names), "solids": solids}

    # ---- canvas geometry
    def to_qt(self, point):
        cx, cy = self.view.getPointOnScreen(point)
        h = self.view.getSize()[1]
        r = self.canvas.devicePixelRatioF()
        return self.QtCore.QPoint(int(round(cx / r)), int(round((h - cy - 1) / r)))

    def pick(self, qpoint, radius=4.0):
        r = self.canvas.devicePixelRatioF()
        h = self.view.getSize()[1]
        return self.view.getObjectInfo((int(qpoint.x() * r), int(h - qpoint.y() * r - 1)), radius)

    def visible_faces(self, name):
        """[(face number, QPoint, face)] for faces whose centre pick resolves to that very face."""
        shape = self.doc.getObject(name).Shape
        out = []
        for i, f in enumerate(shape.Faces, 1):
            found = self._pickable_point(name, "Face%d" % i, f)
            if found is not None:
                out.append((i, found, f))
        return out

    def _pickable_point(self, name, component, face):
        """The centre of the face if a pick there resolves to it, else the first sampled point that does."""
        u0, u1, v0, v1 = face.ParameterRange
        samples = [face.CenterOfMass]
        for fu, fv in ((0.5, 0.5), (0.3, 0.3), (0.7, 0.3), (0.3, 0.7), (0.7, 0.7), (0.5, 0.2), (0.5, 0.8), (0.2, 0.5), (0.8, 0.5)):
            try:
                samples.append(face.valueAt(u0 + fu * (u1 - u0), v0 + fv * (v1 - v0)))
            except Exception:  # noqa: BLE001
                continue
        for p in samples:
            pt = self.to_qt(p)
            info = self.pick(pt)
            if info and info.get("Object") == name and info.get("Component") == component:
                return pt
        return None

    def pick_diagnostics(self):
        """Why a pick may have failed: view size, canvas, first projected point and what a pick there returns."""
        try:
            name = self.pool[0]["name"] if self.pool else self.doc.Objects[0].Name
            e = self.doc.getObject(name).Shape.Edges[0]
            pt = self.to_qt(e.CenterOfMass)
            return "view %s canvas %s dpr %s objects %d first edge at %s pick %s" % (
                self.view.getSize(), (self.canvas.width(), self.canvas.height()), self.canvas.devicePixelRatioF(),
                len(self.doc.Objects), (pt.x(), pt.y()), self.pick(pt))
        except Exception as exc:  # noqa: BLE001
            return "diagnostics failed: %r" % (exc,)

    def visible_edges(self, name):
        shape = self.doc.getObject(name).Shape
        out = []
        for i, e in enumerate(shape.Edges, 1):
            a, b = e.FirstParameter, e.LastParameter
            for f in (0.5, 0.35, 0.65, 0.2, 0.8):
                pt = self.to_qt(e.valueAt(a + f * (b - a)))
                info = self.pick(pt)
                if info and info.get("Object") == name and info.get("Component") == "Edge%d" % i:
                    out.append((i, pt, e))
                    break
        return out

    def selection(self):
        out = []
        for e in self.Gui.Selection.getSelectionEx("", 0):
            for sub in (e.SubElementNames or [""]):
                tail = sub.rsplit(".", 1)[-1] if sub else ""
                out.append((e.Object.Name, tail))
        return out

    def click_canvas(self, qpoint, ctrl=False):
        mods = self.Q.ControlModifier if ctrl else self.Q.NoModifier
        self.QtTest.QTest.mouseClick(self.canvas, self.Q.LeftButton, mods, qpoint)
        self.pump(25)

    def select_by_click(self, targets):
        """Real clicks; the selection must then be exactly *targets* [(object, 'FaceN')], else the injection is invalid."""
        self.Gui.Selection.clearSelection()
        self.pump(10)
        for n, (name, sub, qpoint) in enumerate(targets):
            self.click_canvas(qpoint, ctrl=n > 0)
        got = self.selection()
        want = [(name, sub) for name, sub, _ in targets]
        if sorted(got) != sorted(want):
            raise Invalid("click selected %s, wanted %s" % (got, want))

    # ---- ribbon and panel
    def ribbon_button(self, action, timeout=0.0):
        def find():
            for w in self.window.findChildren(self.QtWidgets.QToolButton, "FoamCADRibbon_" + action):
                if w.isVisible() and w.isEnabled():
                    return w
            return None
        w = find()
        if w is None:
            tabs = self.window.findChild(self.QtWidgets.QTabWidget, "FoamCADRibbonTabs")
            if tabs is not None:
                for i in range(tabs.count()):
                    if tabs.tabText(i) == "Design":
                        bar = tabs.tabBar()
                        self.QtTest.QTest.mouseClick(bar, self.Q.LeftButton, self.Q.NoModifier, bar.tabRect(i).center())
                        self.wait(150)
            w = find()
        if w is None and timeout:
            self.wait_for(lambda: find() is not None, timeout)
            w = find()
        if w is None:
            raise Invalid("ribbon button %s is not visible and enabled" % action)
        return w

    def click_ribbon(self, action):
        self.QtTest.QTest.mouseClick(self.ribbon_button(action), self.Q.LeftButton)
        self.wait(250)

    def dock(self):
        return self.window.findChild(self.QtWidgets.QDockWidget, "FoamCADOptions")

    def wait_dock(self, timeout=4.0):
        if not self.wait_for(lambda: self.dock() is not None and self.dock().isVisible(), timeout):
            raise Invalid("options panel did not open")
        return self.dock()

    def field(self, dock, name):
        pair = dock._foamcad_fields.get(name)
        if pair is None:
            raise Invalid("panel has no field %s (has %s)" % (name, sorted(dock._foamcad_fields)))
        w = pair[0]
        if not w.isVisible() or not w.isEnabled():
            raise Invalid("field %s is not visible/enabled" % name)
        return w

    def type_spin(self, w, value):
        le = w.lineEdit()
        self.QtTest.QTest.mouseDClick(le, self.Q.LeftButton, self.Q.NoModifier, le.rect().center())
        self.QtTest.QTest.keyClick(le, self.Q.Key_A, self.Q.ControlModifier)
        self.QtTest.QTest.keyClicks(le, ("%g" % value) if not isinstance(value, str) else value)
        return le

    def commit_edit(self, le):
        try:
            self.QtTest.QTest.keyClick(le, self.Q.Key_Tab)
        except RuntimeError:
            pass  # the panel rebuilt under the edit; commit() records it
        self.pump(10)

    def set_combo(self, w, text):
        items = [w.itemText(i) for i in range(w.count())]
        if text not in items:
            raise Invalid("combo has no item %r (has %s)" % (text, items))
        w.setFocus(self.Q.TabFocusReason)  # API focus; the selection itself is by real Down/Up keys
        self.pump(5)
        want = items.index(text)
        guard = 0
        while w.currentIndex() != want and guard < 12:
            self.QtTest.QTest.keyClick(w, self.Q.Key_Down if want > w.currentIndex() else self.Q.Key_Up)
            self.pump(5)
            guard += 1
        if w.currentText() != text:
            raise Invalid("combo stayed on %r, wanted %r" % (w.currentText(), text))

    def set_check(self, w, state):
        if w.isChecked() != state:
            # BUG-1552: the centre of a wide checkbox is empty space; click the indicator.
            x, y = checkbox_click_point(w.width(), w.height())
            self.QtTest.QTest.mouseClick(w, self.Q.LeftButton, self.Q.NoModifier, self.QtCore.QPoint(x, y))
            self.pump(5)

    def close_panel(self):
        d = self.dock()
        if d is not None:
            try:
                d._foamcad_close()
            except Exception:  # noqa: BLE001
                pass
            self.pump(15)
        self.Gui.Selection.clearSelection()

    def press_esc(self):
        d = self.dock()
        target = d._foamcad_apply_button if d is not None else self.canvas
        self.QtTest.QTest.keyClick(target, self.Q.Key_Escape)
        self.wait(250)

    def commit(self, route, le, rec):
        """Commit the open panel by real input. *le* is the line edit that was just typed into (or None)."""
        d = self.dock()
        button = d._foamcad_apply_button
        rec.data["route"]["keep_open"] = keep_open(d)
        t0 = time.time()
        if le is not None:
            try:
                le.objectName()
            except RuntimeError:
                rec.data["route"]["panel_rebuilt_under_edit"] = True
                le = None
        if le is None and route in ("enter", "double"):
            rec.data["route"]["commit_fallback"] = "%s with no text field focused -> ctrl_enter" % route
            route = "ctrl_enter"
        if route == "done":
            if le is not None:
                self.commit_edit(le)
            self.QtTest.QTest.mouseClick(button, self.Q.LeftButton)
        elif route == "ctrl_enter":
            if le is not None:
                self.commit_edit(le)
            self.QtTest.QTest.keyClick(le or button, self.Q.Key_Return, self.Q.ControlModifier)
        elif route == "enter":
            self.QtTest.QTest.keyClick(le or button, self.Q.Key_Return)
        else:  # double: Enter, then Done on the same button object (a double commit must not make two steps)
            self.QtTest.QTest.keyClick(le or button, self.Q.Key_Return, self.Q.ControlModifier)
            try:
                self.QtTest.QTest.mouseClick(button, self.Q.LeftButton)
                rec.data["route"]["double_second_click"] = "delivered"
            except RuntimeError:
                rec.data["route"]["double_second_click"] = "button already destroyed"
        rec.data["ms"]["commit_input"] = round((time.time() - t0) * 1000.0, 1)

    def await_commit(self, before, timeout=10.0):
        t0 = time.time()
        ok = self.wait_for(lambda: self.doc.UndoCount != before["undo"], timeout)
        self.wait(250)
        return ok, round((time.time() - t0) * 1000.0, 1)

    def action_enabled(self, name):
        for a in self.window.findChildren(self.QtGui.QAction):
            if a.objectName() == name:
                return a.isEnabled()
        return None

    def ribbon_usable(self, action):
        """True when the ribbon button is visible and enabled within 3 s. False is recorded, then the shortcut is used."""
        try:
            self.ribbon_button(action, timeout=3.0)
            return True
        except Invalid:
            self.ribbon_unusable.append(action)
            return False

    def front(self):
        """Make the main window Qt's active window, as a user clicks into it (W7-X32b/X38); an application that is not
        active hears no shortcut. Windows refuses the activation while another process holds the foreground, so it is
        asked again each second for up to 30 s."""
        app = self.QtWidgets.QApplication
        if app.activeWindow() is self.window:
            return True
        end, asked = time.time() + 30.0, 0.0
        while time.time() < end and app.activeWindow() is not self.window:
            if time.time() - asked > 1.0:  # isActiveWindow() stays True while the application is inactive
                self.window.raise_()
                self.window.activateWindow()
                asked = time.time()
            self.wait(50)
        self.wait(300)
        if app.activeWindow() is not self.window:
            print("NOTE the main window could not be made active in 30 s (foreground: %s)" % foreground(), flush=True)
        return app.activeWindow() is self.window

    def key_ready(self):
        """Give the canvas the keyboard before a key that is a shortcut."""
        if self.QtWidgets.QApplication.activeModalWidget() is None:
            self.front()
        self.canvas.setFocus(self.Q.OtherFocusReason)

    def undo(self, route):
        if not self.wait_for(lambda: self.action_enabled("Std_Undo") is not False, 3.0):
            raise Invalid("Std_Undo never became enabled")
        before = self.doc.UndoCount
        if route == "ribbon" and not self.ribbon_usable("Std_Undo"):
            route = "ctrl_z"
        if route == "ribbon":
            self.QtTest.QTest.mouseClick(self.ribbon_button("Std_Undo"), self.Q.LeftButton)
        else:
            self.key_ready()
            self.QtTest.QTest.keyClick(self.canvas, self.Q.Key_Z, self.Q.ControlModifier)
        t0 = time.time()
        if not self.wait_for(lambda: self.doc.UndoCount != before, 5.0):
            self.undo_noop = dict(self.focus_state(), route=route)
            print("UNDO_NOOP %s" % self.undo_noop, flush=True)
        self.wait(300)
        return round((time.time() - t0) * 1000.0, 1)

    def focus_state(self):
        """Who has the keyboard: the evidence BUG-1593 lacked when a Ctrl+Z changed nothing."""
        app = self.QtWidgets.QApplication

        def name(widget):
            if widget is None:
                return None
            try:
                return "%s/%s" % (widget.metaObject().className(), widget.objectName())
            except RuntimeError:
                return "deleted"
        tops = []
        for top in app.topLevelWidgets():
            try:
                if top.isVisible():
                    tops.append(name(top))
            except RuntimeError:
                pass
        return {"active_window": name(app.activeWindow()), "focus": name(app.focusWidget()),
                "popup": name(app.activePopupWidget()), "modal": name(app.activeModalWidget()),
                "app_state": int(app.applicationState().value) if hasattr(app.applicationState(), "value")
                else str(app.applicationState()),
                "undo_enabled": self.action_enabled("Std_Undo"), "visible_top_levels": tops[:12]}

    def redo(self, route):
        if not self.wait_for(lambda: self.action_enabled("Std_Redo") is True, 4.0):
            raise Invalid("Std_Redo never became enabled")
        before = self.doc.RedoCount
        if route == "ribbon" and not self.ribbon_usable("Std_Redo"):
            route = "ctrl_y"
        if route == "ribbon":
            self.QtTest.QTest.mouseClick(self.ribbon_button("Std_Redo"), self.Q.LeftButton)
        else:
            self.key_ready()
            self.QtTest.QTest.keyClick(self.canvas, self.Q.Key_Y, self.Q.ControlModifier)
        t0 = time.time()
        self.wait_for(lambda: self.doc.RedoCount != before, 5.0)
        self.wait(300)
        return round((time.time() - t0) * 1000.0, 1)

    def screenshot(self, out, name):
        try:
            path = out / "shots" / (name + ".png")
            path.parent.mkdir(parents=True, exist_ok=True)
            self.view.saveImage(str(path), 800, 600, "Current")
            return str(path)
        except Exception:  # noqa: BLE001
            return ""


# ---- shared oracle steps -------------------------------------------------------------


def keep_open(dock) -> bool:
    """Whether the open form's "Keep tool open" box is ticked (PLAN-027 D14: the default of every tool)."""
    return bool(dock._foamcad_keep_open())


def verify_commit(ses, rec, plan, before, expected_solids, tool_label):
    """Exactly one undo step, expected visible solids, then the undo/redo cycle."""
    ok, ms = ses.await_commit(before)
    rec.data["ms"]["commit"] = ms
    note = ""
    if not ok:
        d = ses.dock()
        try:
            note = "; panel %s, status %r" % ("open" if d is not None and d.isVisible() else "closed", d._foamcad_status.text()[:120])
        except Exception:  # noqa: BLE001
            note = "; panel gone"
    if not rec.check("%s: commit produced an undo step within 10 s" % tool_label, ok,
                     "undo %d -> %d%s" % (before["undo"], ses.doc.UndoCount, note)):
        return
    rec.data["committed"] = True
    after = ses.snapshot()
    rec.check("%s: exactly one undo step added" % tool_label, after["undo"] == before["undo"] + 1,
              "undo %d -> %d" % (before["undo"], after["undo"]))
    good, extra, missing = match_solids(after["solids"], expected_solids)
    rec.check("%s: visible model equals the expected solids (target changed, nothing else)" % tool_label, good,
              "unexpected %s; missing %s" % ([(round(e["vol"], 3), e["name"]) for e in extra],
                                              [round(m["vol"], 3) for m in missing]))
    rec.check("%s: every visible solid is valid" % tool_label, all(e["valid"] and e["solids"] == 1 for e in after["solids"]))
    # BUG-1740: poll up to 3 s instead of one fixed 250 ms wait
    # BUG-4163 (PLAN-027 D14): the panel follows "Keep tool open" as it stood at the commit. Ticked (the default of
    # every tool): the tool stays armed with its panel; unticked: the panel closes.
    keep = rec.data["route"].get("keep_open", True)
    open_now = lambda: ses.dock() is not None and ses.dock().isVisible()  # noqa: E731
    ses.wait_for(lambda: open_now() == keep, 3.0)
    ses.wait(400)  # the state must hold: a kept tool re-opens one event-loop turn after the commit
    rec.check("%s: panel follows Keep tool open after commit (%s)"
              % (tool_label, "ticked: the tool stays open" if keep else "unticked: the panel closes"),
              open_now() == keep, "panel %s" % ("open" if open_now() else "closed"))
    ses.close_panel()
    # undo
    rec.data["ms"]["undo"] = ses.undo(plan["undo_route"])
    if ses.undo_noop:
        rec.data["route"]["undo_noop_focus"], ses.undo_noop = ses.undo_noop, None
    undone = ses.snapshot()
    rec.check("%s: undo restores the previous solids" % tool_label,
              match_solids(undone["solids"], before["solids"], tol_rel=1e-9, tol_abs=1e-6, tol_bbox=1e-6)[0])
    rec.check("%s: undo restores the object list" % tool_label, undone["names"] == before["names"],
              "%s vs %s" % (undone["names"], before["names"]))
    rec.check("%s: undo counters back (undo %d, redo 1)" % (tool_label, before["undo"]),
              undone["undo"] == before["undo"] and undone["redo"] == 1, "undo %d redo %d" % (undone["undo"], undone["redo"]))
    # redo
    rec.data["ms"]["redo"] = ses.redo(plan["undo_route"])
    redone = ses.snapshot()
    rec.check("%s: redo restores the committed solids" % tool_label,
              match_solids(redone["solids"], after["solids"], tol_rel=1e-9, tol_abs=1e-6, tol_bbox=1e-6)[0])
    rec.check("%s: ribbon Undo/Redo buttons were usable when the route chose them" % tool_label, not ses.ribbon_unusable,
              "not visible/enabled within 3 s while the QAction was enabled: %s" % ses.ribbon_unusable)
    ses.ribbon_unusable = []
    rec.check("%s: redo counters" % tool_label, redone["undo"] == before["undo"] + 1 and redone["redo"] == 0,
              "undo %d redo %d" % (redone["undo"], redone["redo"]))


def open_tool(ses, rec, action, tool_id):
    t0 = time.time()
    ses.click_ribbon(action)
    d = ses.wait_dock()
    rec.data["ms"]["open_panel"] = round((time.time() - t0) * 1000.0, 1)
    rec.data["route"]["panel_tool_id"] = str(getattr(d, "_foamcad_tool_id", None))
    rec.check("%s opens its options panel" % action, d.isVisible() and bool(d._foamcad_fields or tool_id == "Pull"),
              "panel visible=%s fields=%s" % (d.isVisible(), sorted(d._foamcad_fields)))
    return d


def spin_holds(w, value) -> bool:
    try:
        return abs(w.value() - value) < 0.051
    except RuntimeError:
        return False


def fill_and_commit(ses, rec, plan, d, fields, last_spin=None):
    """fields: [(name, kind, value)]; the last 'spin' is left in edit mode so Enter/Ctrl+Enter can commit from it."""
    le = None
    typed = []
    for name, kind, value in fields:
        w = ses.field(d, name)
        rec.data["options"].append(name)
        if kind == "spin":
            if le is not None:
                ses.commit_edit(le)
            le = ses.type_spin(w, value)
            ses.wait(120)
            if not spin_holds(w, value):
                # the panel was rebuilt under the keystrokes: the typed value is lost. That is the defect under test;
                # retype once into the live panel so the rest of the action is still judged.
                rec.check("typed %s=%g survived the first keystrokes (panel not rebuilt under the edit)" % (name, value), False,
                          "widget destroyed or value changed; a user's digits are dropped")
                rec.data["route"]["retyped_after_rebuild"] = True
                d = ses.wait_dock()
                w = ses.field(d, name)
                le = ses.type_spin(w, value)
                ses.wait(120)
            typed.append((name, w, value))
        elif kind == "combo":
            if le is not None:
                ses.commit_edit(le)
                le = None
            ses.set_combo(w, value)
        elif kind == "check":
            ses.set_check(w, bool(value))
    if plan["settle"]:
        ses.wait(350)
    for name, w, value in typed:
        rec.check("typed %s=%g held until commit" % (name, value), spin_holds(w, value),
                  "widget destroyed or value changed")
    ses.commit(plan["commit_route"], le, rec)


def pick_face(ses, rng, spec, normal_axis=None, prefer_axes=(2, 1, 0)):
    """A pickable face of the pristine box: (face number, QPoint, axis, sign, face)."""
    options = []
    for i, pt, f in ses.visible_faces(spec["name"]):
        n = f.normalAt(0, 0)
        axis = max(range(3), key=lambda k: abs((n.x, n.y, n.z)[k]))
        sign = 1 if (n.x, n.y, n.z)[axis] > 0 else -1
        if normal_axis is None or axis == normal_axis:
            options.append((i, pt, axis, sign, f))
    if not options:
        raise Invalid("no pickable face on %s" % spec["name"])
    return options[rng.randrange(len(options))]


def box_before(ses, before, spec):
    for i, e in enumerate(before["solids"]):
        if e["name"] == spec["name"]:
            return i
    raise Invalid("target body %s is not visible in the model" % spec["name"])


# ---- action classes ------------------------------------------------------------------


def a_pull(ses, rec, plan, rng, new_body=False, armed=False):
    spec = ses.take_box(rng)
    i, pt, axis, sign, face = pick_face(ses, rng, spec)
    dim = spec["size"][axis]
    d = round(rng.uniform(2, 15), 1) if (new_body or rng.random() < 0.6) else -round(rng.uniform(1, dim * 0.6), 1)
    before = ses.snapshot()
    ti = box_before(ses, before, spec)
    vol, bbox = pull_box(spec, axis, sign, d)
    if new_body:
        # the pulled prism is a separate body; the original is unchanged
        a = face.Area
        lo = list(spec["pos"][k] for k in range(3))
        hi = [spec["pos"][k] + spec["size"][k] for k in range(3)]
        if sign > 0:
            lo[axis], hi[axis] = hi[axis], hi[axis] + d
        else:
            lo[axis], hi[axis] = lo[axis] - d, lo[axis]
        prism = solid_entry(a * abs(d), lo + hi)
        expected = list(before["solids"]) + [prism]
    else:
        expected = replace_target(before["solids"], ti, [solid_entry(vol, bbox)])
    if armed:
        ses.Gui.Selection.clearSelection()
        ses.pump(10)
        width = ses.canvas.width()
        d_panel = open_tool(ses, rec, "FoamCAD_Pull", "Pull")
        rec.data["route"]["armed_fields_at_arm"] = len(d_panel._foamcad_fields)
        # BUG-4163 (as BUG-4161): arming opens the options dock, which narrows the view, so the point mapped
        # before the ribbon click is no longer on the face. Map the face again.
        ses.wait(300)
        rec.data["route"]["canvas_width_at_arm"] = [width, ses.canvas.width()]
        pt = ses._pickable_point(spec["name"], "Face%d" % i, face)
        if pt is None:
            raise Invalid("face %s.Face%d is not pickable once the tool is armed" % (spec["name"], i))
        ses.QtTest.QTest.mouseMove(ses.canvas, pt)
        ses.wait(150)
        ses.click_canvas(pt)
        got = ses.selection()
        if not got:
            rec.data["route"]["armed_first_click_selected_nothing"] = True
            ses.click_canvas(pt)
            got = ses.selection()
        if got != [(spec["name"], "Face%d" % i)]:
            raise Invalid("armed pick selected %s" % got)
        d_panel = ses.wait_dock()
        ses.wait(500)
        d_panel = ses.wait_dock()
        rec.data["route"]["select"] = "armed (tool first, then pick)"
    else:
        ses.select_by_click([(spec["name"], "Face%d" % i, pt)])
        d_panel = open_tool(ses, rec, "FoamCAD_Pull", "Pull")
        rec.data["route"]["select"] = "click then tool"
    fields = [("distance", "spin", d)]
    if new_body:
        fields.insert(0, ("result_policy", "combo", "New body"))
    fill_and_commit(ses, rec, plan, d_panel, fields)
    verify_commit(ses, rec, plan, before, expected, "Pull")
    ses.retire(spec)


def a_edge_tool(ses, rec, plan, rng, mode):
    spec = ses.take_box(rng)
    edges = ses.visible_edges(spec["name"])
    if not edges:
        raise Invalid("no pickable edge on %s" % spec["name"])
    i, pt, edge = edges[rng.randrange(len(edges))]
    length = edge.Length
    limit = min(spec["size"]) / 2.5
    r = round(rng.uniform(1.0, limit), 1)
    before = ses.snapshot()
    ti = box_before(ses, before, spec)
    e0 = before["solids"][ti]
    delta = chamfer_volume_delta(length, r) if mode == "Chamfer" else fillet_volume_delta(length, r)
    expected = replace_target(before["solids"], ti, [solid_entry(e0["vol"] + delta, e0["bbox"])])
    ses.select_by_click([(spec["name"], "Edge%d" % i, pt)])
    d = open_tool(ses, rec, "FoamCAD_Pull", "Pull")
    fields = [("distance", "spin", r)]
    if mode == "Chamfer":
        fields.insert(0, ("mode", "combo", "Chamfer"))
    fill_and_commit(ses, rec, plan, d, fields)
    verify_commit(ses, rec, plan, before, expected, "Pull " + mode.lower())
    ses.retire(spec)


def a_fillet(ses, rec, plan, rng):
    spec = ses.take_box(rng)
    edges = ses.visible_edges(spec["name"])
    if not edges:
        raise Invalid("no pickable edge")
    chosen = [edges[rng.randrange(len(edges))]]
    if rng.random() < 0.4:
        # a second, parallel, non-touching edge
        first = chosen[0][2]
        d0 = first.Vertexes[1].Point - first.Vertexes[0].Point
        for i, pt, e in edges:
            d1 = e.Vertexes[1].Point - e.Vertexes[0].Point
            touching = any((v.Point - w.Point).Length < 1e-6 for v in e.Vertexes for w in first.Vertexes)
            if e is not first and not touching and abs(abs(d0.normalize().dot(d1.normalize())) - 1.0) < 1e-6:
                chosen.append((i, pt, e))
                break
    r = round(rng.uniform(1.0, min(spec["size"]) / 3.0), 1)
    before = ses.snapshot()
    ti = box_before(ses, before, spec)
    e0 = before["solids"][ti]
    delta = sum(fillet_volume_delta(e.Length, r) for _, _, e in chosen)
    expected = replace_target(before["solids"], ti, [solid_entry(e0["vol"] + delta, e0["bbox"])])
    ses.select_by_click([(spec["name"], "Edge%d" % i, pt) for i, pt, _ in chosen])
    rec.data["route"]["edges"] = len(chosen)
    rec.data["scene"] = {"box": spec["size"], "edge_numbers": [i for i, _, _ in chosen],
                         "edge_lengths": [round(e.Length, 3) for _, _, e in chosen], "radius": r}
    d = open_tool(ses, rec, "FoamCAD_Fillet", "Fillet")
    fill_and_commit(ses, rec, plan, d, [("radius", "spin", r)])
    verify_commit(ses, rec, plan, before, expected, "Fillet")
    ses.retire(spec)


def a_move_or_offset(ses, rec, plan, rng, action, tool_id, label):
    spec = ses.take_box(rng)
    i, pt, axis, sign, face = pick_face(ses, rng, spec)
    d = round(rng.uniform(2, 12), 1)
    before = ses.snapshot()
    ti = box_before(ses, before, spec)
    vol, bbox = pull_box(spec, axis, sign, d)
    expected = replace_target(before["solids"], ti, [solid_entry(vol, bbox)])
    ses.select_by_click([(spec["name"], "Face%d" % i, pt)])
    dock = open_tool(ses, rec, action, tool_id)
    fill_and_commit(ses, rec, plan, dock, [("distance", "spin", d)])
    verify_commit(ses, rec, plan, before, expected, label)
    ses.retire(spec)


def a_hole(ses, rec, plan, rng):
    spec = ses.take_box(rng)
    i, pt, axis, sign, face = pick_face(ses, rng, spec)
    thickness = spec["size"][axis]
    others = [spec["size"][k] for k in range(3) if k != axis]
    dia = round(rng.uniform(3, min(others) * 0.6), 1)
    before = ses.snapshot()
    ti = box_before(ses, before, spec)
    e0 = before["solids"][ti]
    expected = replace_target(before["solids"], ti, [solid_entry(e0["vol"] + hole_volume_delta(dia, thickness), e0["bbox"])])
    ses.select_by_click([(spec["name"], "Face%d" % i, pt)])
    d = open_tool(ses, rec, "FoamCAD_Hole", "Hole")
    fill_and_commit(ses, rec, plan, d, [("diameter", "spin", dia)])
    verify_commit(ses, rec, plan, before, expected, "Hole")
    ses.retire(spec)


def a_create_box(ses, rec, plan, rng):
    l, w, h = (round(rng.uniform(5, 30), 1) for _ in range(3))
    before = ses.snapshot()
    expected = list(before["solids"]) + [solid_entry(l * w * h, (0, 0, 0, l, w, h))]
    ses.Gui.Selection.clearSelection()
    d = open_tool(ses, rec, "FoamCAD_CreateBox", "Box")
    fields = [("length", "spin", l), ("width", "spin", w), ("height", "spin", h)]
    fill_and_commit(ses, rec, plan, d, fields)
    verify_commit(ses, rec, plan, before, expected, "Create box")


def a_combine(ses, rec, plan, rng):
    import Part
    op = rng.choice(["Merge", "Subtract", "Intersect"])
    size_a = rng.sample(range(20, 36), 3)
    size_b = rng.sample(range(20, 36), 3)
    base = ses.doc and 80 * (1 + rng.randrange(3))
    pa = (100, 300 + 0 * base, 0)
    pb = (100 + size_a[0] // 2, 300 + size_a[1] // 3, size_a[2] // 3)
    names = []
    for size, pos in ((size_a, pa), (size_b, pb)):
        r = ses.resolve(ses.invoke("CAD.PRIMITIVE.CREATE", kind="box", length=ses.mm(size[0]), width=ses.mm(size[1]),
                                   height=ses.mm(size[2]), position=tuple(ses.mm(v) for v in pos)))
        names.append(r.created[0].identifier)
    ses.install_history().reconcile(ses.doc, "campaign combine setup")
    ses.fit()
    shapes = [ses.doc.getObject(n).Shape.copy() for n in names]
    if op == "Merge":
        res = shapes[0].fuse(shapes[1])
    elif op == "Subtract":
        res = shapes[0].cut(shapes[1])
    else:
        res = shapes[0].common(shapes[1])
    res = res.removeSplitter()
    bb = res.BoundBox
    before = ses.snapshot()
    keep = [e for e in before["solids"] if e["name"] not in names]
    expected = keep + [solid_entry(res.Volume, (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax))]
    targets = []
    for n in names:
        faces = ses.visible_faces(n)
        if not faces:
            raise Invalid("no pickable face on %s (occluded)" % n)
        i, pt, _ = faces[rng.randrange(len(faces))]
        targets.append((n, "Face%d" % i, pt))
    ses.select_by_click(targets)
    d = open_tool(ses, rec, "FoamCAD_DirectCombineMerge", "Combine")
    fields = []
    if op != "Merge":
        fields.append(("operation", "combo", op))
    rec.data["route"]["combine"] = op
    if fields:
        for name, kind, value in fields:
            ses.set_combo(ses.field(d, name), value)
            rec.data["options"].append(name)
    ses.commit(plan["commit_route"], None, rec)
    verify_commit(ses, rec, plan, before, expected, "Combine " + op.lower())


def negative_dual(ses, rec, plan, before, label):
    """Refusal (nothing changed, no undo step, a message) or exactly one valid step that undoes cleanly."""
    ses.wait(600)
    after = ses.snapshot()
    unchanged = after["undo"] == before["undo"] and match_solids(after["solids"], before["solids"], tol_rel=1e-9,
                                                                tol_abs=1e-6, tol_bbox=1e-6)[0]
    d = ses.dock()
    message = ""
    if d is not None:
        try:
            message = d._foamcad_status.text()
        except Exception:  # noqa: BLE001
            message = ""
    if unchanged:
        rec.data["route"]["negative"] = "refused"
        rec.data["outcome"] = "expected-negative"
        rec.check("%s: refusal leaves the model and history untouched" % label, True)
        rec.check("%s: the refusal is explained to the user (panel status %r)" % (label, message[:80]), bool(message.strip()),
                  "silent refusal: no panel status text")
    else:
        rec.data["route"]["negative"] = "committed"
        rec.data["committed"] = True
        rec.check("%s: a commit adds exactly one undo step" % label, after["undo"] == before["undo"] + 1,
                  "undo %d -> %d" % (before["undo"], after["undo"]))
        rec.check("%s: committed solids are valid, single and non-empty" % label,
                  all(e["valid"] and e["solids"] == 1 and e["vol"] > 0 for e in after["solids"]), str(after["solids"])[:200])
        ses.close_panel()
        rec.data["ms"]["undo"] = ses.undo(plan["undo_route"])
        if ses.undo_noop:
            rec.data["route"]["undo_noop_focus"], ses.undo_noop = ses.undo_noop, None
        undone = ses.snapshot()
        rec.check("%s: undo restores the previous model" % label,
                  match_solids(undone["solids"], before["solids"], tol_rel=1e-9, tol_abs=1e-6, tol_bbox=1e-6)[0]
                  and undone["names"] == before["names"] and undone["undo"] == before["undo"])
        rec.data["ms"]["redo"] = ses.redo(plan["undo_route"])
    ses.close_panel()


def a_cancel_pull(ses, rec, plan, rng):
    spec = ses.take_box(rng)
    i, pt, axis, sign, face = pick_face(ses, rng, spec)
    before = ses.snapshot()
    ses.select_by_click([(spec["name"], "Face%d" % i, pt)])
    d = open_tool(ses, rec, "FoamCAD_Pull", "Pull")
    le = ses.type_spin(ses.field(d, "distance"), round(rng.uniform(2, 12), 1))
    ses.commit_edit(le)
    ses.wait(400 if plan["settle"] else 40)
    ses.press_esc()
    after = ses.snapshot()
    rec.check("Esc: model unchanged", match_solids(after["solids"], before["solids"], tol_rel=1e-9, tol_abs=1e-6, tol_bbox=1e-6)[0])
    rec.check("Esc: no undo step added", after["undo"] == before["undo"], "undo %d -> %d" % (before["undo"], after["undo"]))
    rec.check("Esc: object list unchanged (no preview leftovers)", after["names"] == before["names"],
              "%s vs %s" % (after["names"], before["names"]))
    rec.check("Esc: panel closed", ses.dock() is None or not ses.dock().isVisible())
    rec.data["outcome"] = "expected-negative"
    ses.close_panel()


def a_neg_pull(ses, rec, plan, rng):
    spec = ses.take_box(rng)
    i, pt, axis, sign, face = pick_face(ses, rng, spec)
    before = ses.snapshot()
    ses.select_by_click([(spec["name"], "Face%d" % i, pt)])
    d = open_tool(ses, rec, "FoamCAD_Pull", "Pull")
    fill_and_commit(ses, rec, plan, d, [("distance", "spin", -float(spec["size"][axis] + rng.randrange(5, 40)))])
    negative_dual(ses, rec, plan, before, "Pull deeper than the body")


def a_neg_fillet(ses, rec, plan, rng):
    spec = ses.take_box(rng)
    edges = ses.visible_edges(spec["name"])
    if not edges:
        raise Invalid("no pickable edge")
    i, pt, edge = edges[rng.randrange(len(edges))]
    before = ses.snapshot()
    ses.select_by_click([(spec["name"], "Edge%d" % i, pt)])
    d = open_tool(ses, rec, "FoamCAD_Fillet", "Fillet")
    fill_and_commit(ses, rec, plan, d, [("radius", "spin", float(max(spec["size"]) * 2 + rng.randrange(1, 30)))])
    negative_dual(ses, rec, plan, before, "Fillet radius larger than the body")


def a_arm_esc(ses, rec, plan, rng):
    before = ses.snapshot()
    ses.Gui.Selection.clearSelection()
    ses.pump(10)
    ses.click_ribbon("FoamCAD_Pull")
    d = ses.wait_dock()
    rec.data["route"]["armed_fields_at_arm"] = len(d._foamcad_fields)
    ses.press_esc()
    after = ses.snapshot()
    rec.check("Arm then Esc: model unchanged", match_solids(after["solids"], before["solids"], tol_rel=1e-9, tol_abs=1e-6, tol_bbox=1e-6)[0])
    rec.check("Arm then Esc: no undo step", after["undo"] == before["undo"])
    rec.check("Arm then Esc: panel closed", ses.dock() is None or not ses.dock().isVisible())
    rec.data["outcome"] = "expected-negative"
    ses.close_panel()


ACTIONS = {
    "PULL_FACE": lambda s, r, p, g: a_pull(s, r, p, g),
    "PULL_NEW_BODY": lambda s, r, p, g: a_pull(s, r, p, g, new_body=True),
    "ARMED_PULL": lambda s, r, p, g: a_pull(s, r, p, g, armed=True),
    "ROUND_EDGE": lambda s, r, p, g: a_edge_tool(s, r, p, g, "Edge round"),
    "CHAMFER_EDGE": lambda s, r, p, g: a_edge_tool(s, r, p, g, "Chamfer"),
    "FILLET_EDGES": a_fillet,
    "MOVE_FACE": lambda s, r, p, g: a_move_or_offset(s, r, p, g, "FoamCAD_MoveFace", "Move", "Move face"),
    "OFFSET_FACE": lambda s, r, p, g: a_move_or_offset(s, r, p, g, "FoamCAD_OffsetFace", "Offset", "Offset face"),
    "HOLE_THROUGH": a_hole,
    "COMBINE": a_combine,
    "CREATE_BOX": a_create_box,
    "CANCEL_PULL": a_cancel_pull,
    "NEG_PULL_TOO_DEEP": a_neg_pull,
    "NEG_FILLET_TOO_LARGE": a_neg_fillet,
    "ARM_THEN_ESC": a_arm_esc,
}


def run_action(ses, plan, out):
    rec = Rec(plan)
    rng = random.Random(plan["seed"])
    t0 = time.time()
    try:
        ses.ensure_scene(plan["index"], need_pristine=1)
        ses.close_panel()
        ses.pump(10)
        try:
            ACTIONS[plan["class"]](ses, rec, plan, rng)
        except Invalid as first:
            if not str(first).startswith("no pickable") or rec.data["checks"]:
                raise
            # nothing was done to the model yet: rebuild the fixture once (document, view, camera) and try again
            rec.data["route"]["scene_rebuilt_after"] = str(first)[:120] + " | " + ses.pick_diagnostics()
            ses.new_scene(plan["index"])
            rng = random.Random(plan["seed"])
            ACTIONS[plan["class"]](ses, rec, plan, rng)
        if rec.fail_count():
            rec.data["outcome"] = "fail"
        elif not rec.data["checks"]:
            rec.data["outcome"] = "fail"
            rec.data["error"] = "no assertions evaluated"
    except Invalid as exc:
        rec.data["outcome"] = "fail" if rec.fail_count() else "invalid"  # BUG-1494: a failed check stays failed
        rec.data["error"] = str(exc)
    except Exception:  # noqa: BLE001 - an unexpected exception is a verdict, not a crash of the campaign
        rec.data["outcome"] = "fail"
        rec.data["error"] = traceback.format_exc()[-1500:]
        rec.check("action completed without an exception", False, rec.data["error"][-200:])
    rec.data["ms"]["total"] = round((time.time() - t0) * 1000.0, 1)
    if rec.data["outcome"] in ("fail",):
        rec.data["screenshot"] = ses.screenshot(out, "fail-%05d" % plan["index"])
    try:
        ses.close_panel()
    except Exception:  # noqa: BLE001
        pass
    return rec.data


# ---- environment ---------------------------------------------------------------------


def capture_environment(ses, config) -> dict:
    env = {"platform": platform.platform(), "python": sys.version.split()[0], "machine": platform.machine()}
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
        env["cpu"] = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    except Exception:  # noqa: BLE001
        env["cpu"] = platform.processor()
    env["logical_cpus"] = os.cpu_count()
    try:
        import ctypes

        class MemStatus(ctypes.Structure):
            _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                        ("avail", ctypes.c_ulonglong), ("tpf", ctypes.c_ulonglong), ("apf", ctypes.c_ulonglong),
                        ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ext", ctypes.c_ulonglong)]
        m = MemStatus()
        m.l = ctypes.sizeof(MemStatus)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        env["ram_total_gb"] = round(m.total / 2 ** 30, 1)
        env["ram_free_gb_at_start"] = round(m.avail / 2 ** 30, 1)
    except Exception:  # noqa: BLE001
        pass
    try:
        ctx = ses.QtGui.QOpenGLContext()
        ctx.create()
        surf = ses.QtGui.QOffscreenSurface()
        surf.create()
        ctx.makeCurrent(surf)
        f = ctx.functions()
        env["gl_renderer"] = str(f.glGetString(0x1F01))
        env["gl_vendor"] = str(f.glGetString(0x1F00))
        env["gl_version"] = str(f.glGetString(0x1F02))
        env["gl_note"] = "read from an offscreen context created in the FoamCAD process"
    except Exception as exc:  # noqa: BLE001
        env["gl_renderer"] = "unavailable: %r" % (exc,)
    try:
        env["window_size"] = [ses.window.width(), ses.window.height()]
        env["device_pixel_ratio"] = ses.window.devicePixelRatioF()
        env["product_version"] = ".".join(ses.FoamApp.Version()[0:3])
        env["build_revision"] = ses.FoamApp.ConfigGet("BuildRevision")
        env["qt"] = ses.QtCore.qVersion()
    except Exception:  # noqa: BLE001
        pass
    cand = config.get("candidate") or ""
    paths = [Path(cand)] if cand else sorted(Path("N:/FoamCAD/Plan/artifacts").glob("plan015-W1-*/candidate.json"))
    for p in paths:
        try:
            data = json.loads(Path(p).read_text(encoding="utf-8"))
            env["candidate"] = {k: data.get(k) for k in ("candidate", "source_sha", "branch", "tracked_diff_sha256",
                                                          "tracked_diff_bytes", "foamcad_exe_sha256", "module_manifest_sha256")}
            break
        except Exception:  # noqa: BLE001
            continue
    try:
        src = Path(__file__).resolve().parents[4]
        head = subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=30).stdout.strip()
        diff = subprocess.run(["git", "-C", str(src), "diff", "HEAD"], capture_output=True, timeout=60).stdout
        env["git_head"] = head
        env["tracked_diff_sha256_now"] = hashlib.sha256(diff).hexdigest()
        env["tracked_diff_bytes_now"] = len(diff)
    except Exception:  # noqa: BLE001
        pass
    cinfo = env.get("candidate") or {}
    if cinfo and env.get("git_head"):
        env["tree_matches_candidate"] = bool(env["git_head"].startswith((cinfo.get("source_sha") or "?")[:10])
                                              and env.get("tracked_diff_sha256_now") == cinfo.get("tracked_diff_sha256"))
        if not env["tree_matches_candidate"]:
            env["tree_note"] = ("the working tree is not the frozen candidate: HEAD and/or the tracked diff differ; the "
                                "record describes the tree under test, not ceb4993d73")
    try:
        src_file = Path(__file__).resolve()
        env["harness_sha256"] = hashlib.sha256(src_file.read_bytes()).hexdigest()
    except Exception:  # noqa: BLE001
        pass
    env["fixtures"] = ("procedural boxes made through CAD.PRIMITIVE.CREATE by the harness; no external files, no usage "
                       "rights involved; fixture_hash is the sha256 of the scene specifications used")
    return env


def replay_gui(ses, config, out):
    """In-GUI half of ``launch_replay``: each attempt is journalled before and after it runs."""
    path = out / "replay.jsonl"
    deadline = time.time() + config["session_seconds"]
    for attempt in range(config["repeat"]):
        for index in config["replay"]:
            if time.time() > deadline:
                print("replay: session budget reached at attempt %d" % attempt, flush=True)
                return
            plan = plan_action(config["seed"], index, None)
            journal_append(path, {"ev": "start", "index": index, "attempt": attempt, "class": plan["class"], "t": time.time()})
            result = run_action(ses, plan, out)
            result["attempt"] = attempt
            journal_append(path, result)
            print("[%s] replay #%d attempt %d %s outcome=%s ms=%s" % (
                "PASS" if result["outcome"] in ("pass", "expected-negative") else "INFO", index, attempt, plan["class"],
                result["outcome"], result.get("ms", {}).get("total")), flush=True)
    print("replay: finished %d attempts" % (config["repeat"] * len(config["replay"])), flush=True)


def gui_main():
    config = config_from_env()
    out = Path(config["out"])
    out.mkdir(parents=True, exist_ok=True)
    journal = out / "journal.jsonl"
    settle_dangling(journal, "a previous session ended during the action (process died, hung or was stopped)")
    ses = Session(config)
    environment = capture_environment(ses, config)
    (out / "environment.json").write_text(json.dumps(environment, indent=1), encoding="utf-8")
    if config["replay"]:
        return replay_gui(ses, config, out)
    events = journal_read(journal)
    index = next_index(events)
    target = config["actions"]
    cap = int(target * config["hard_cap_factor"]) + 20
    deadline = time.time() + config["session_seconds"]
    only = set(config["only"]) or None
    started_completed = completed_model_changing(events)
    print("campaign: seed %s, target %d model-changing actions, resuming at index %d with %d completed"
          % (config["seed"], target, index, started_completed), flush=True)
    finished = True
    while completed_model_changing(journal_read(journal)) < target and index < cap:
        if time.time() > deadline:
            finished = False
            print("campaign: session budget reached at index %d; the launcher resumes" % index, flush=True)
            break
        plan = plan_action(config["seed"], index, only)
        journal_append(journal, {"ev": "start", "index": index, "class": plan["class"], "task": plan["task"],
                                 "model_changing": plan["model_changing"], "t": time.time()})
        result = run_action(ses, plan, out)
        journal_append(journal, result)
        tag = {"pass": "PASS", "expected-negative": "PASS", "fail": "FAIL", "crash": "FAIL", "timeout": "FAIL"}.get(
            result["outcome"], "INVALID")
        failed = [c["name"] for c in result["checks"] if not c["ok"]]
        print("[%s] #%d %s (%s) outcome=%s%s" % (tag, index, plan["class"], plan["task"], result["outcome"],
                                                  (" -- " + "; ".join(failed)[:300]) if failed else
                                                  (" -- " + result["error"][:200] if result["outcome"] == "invalid" else "")),
              flush=True)
        index += 1
    if ses.doc is not None:
        try:
            ses.FoamApp.closeDocument(ses.doc.Name)
        except Exception:  # noqa: BLE001
            pass
    environment["fixture_hash"] = hashlib.sha256(json.dumps(ses.fixture_log, sort_keys=True).encode()).hexdigest()
    (out / "environment.json").write_text(json.dumps(environment, indent=1), encoding="utf-8")
    final = completed_model_changing(journal_read(journal)) >= target or index >= cap
    record = write_record(out, config, environment, finished=final and finished)
    print("campaign record: %s" % json.dumps({k: record[k] for k in ("verdict", "totals", "completed_model_changing",
                                                                     "target_model_changing", "invalid_fraction",
                                                                     "assertions")}), flush=True)
    for reason in record["verdict_reasons"]:
        print("campaign: not green: %s" % reason, flush=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--actions", type=int, default=DEFAULT_ACTIONS,
                        help="completed model-changing actions to reach (1000 is the PLAN-015 12.3 minimum)")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--out", default="")
    parser.add_argument("--only", nargs="*", help="restrict to these action classes (debugging; not a campaign)")
    parser.add_argument("--session-seconds", type=float, default=900, help="budget of one GUI session before it stops cleanly")
    parser.add_argument("--max-sessions", type=int, default=60)
    parser.add_argument("--max-invalid-fraction", type=float, default=0.25)
    parser.add_argument("--candidate", default="", help="path of candidate.json to record")
    parser.add_argument("--skip-build-check", action="store_true", help="pass --skip-build-check to gui_evidence.py")
    parser.add_argument("--plan", type=int, default=0, help="print the first N planned actions and exit")
    parser.add_argument("--replay", type=int, nargs="*", help="BUG-1680: replay these action indices alone (see launch_replay)")
    parser.add_argument("--repeat", type=int, default=1, help="with --replay: attempts per index")
    args = parser.parse_args(argv)
    if args.plan:
        for i in range(args.plan):
            p = plan_action(args.seed, i, set(args.only or []) or None)
            print(json.dumps(p))
        return 0
    if not args.out:
        args.out = str(Path(__file__).resolve().parents[4] / "build" / "release" / "critical-campaign")
    return launch(args)


_IN_GUI = bool(os.environ.get("FOAMCAD_GUI_SESSION_JSON"))
if _IN_GUI and __name__ in ("critical_campaign", "__main__"):
    try:
        gui_main()
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001
        traceback.print_exc()
        print("[FAIL] critical campaign driver raised", flush=True)
elif __name__ == "__main__":
    raise SystemExit(main())
