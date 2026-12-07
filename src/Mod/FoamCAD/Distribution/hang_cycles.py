#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 T9: the open/close hang-cycle gate, run as resumable chunks (BUG-1750 / BUG-1761).

Each model runs N cycles of ``Test/w3_bf_open_hang_gui_check.py`` (open, spin, close), split into chunks. Every chunk is a
fresh ``gui_evidence.py`` session (so one hang costs one chunk, and the GUI lock is released between chunks for other
lanes). Each chunk ends in exactly one of:

* ``passed``  - the session record is ok and the check completed every cycle of the chunk;
* ``hung``    - the GUI stopped answering: the session timed out and either the native watcher wrote stacks or the
                progress log went silent for ``SILENT_S`` seconds before the end. Its native stack paths are recorded;
* ``failed``  - the session ended on its own without all cycles (exception, crash): a defect, not a hang;
* ``not_run`` - nothing was learned: the GUI lock wait timed out, the build was refused as stale, the binary was
                missing, or the session timed out while still making progress. **Never counted as passed.**

Progress lives in a JSON file written after every chunk; ``--resume`` skips ``passed``/``hung``/``failed`` chunks and
runs the rest. The summary (``summary.json`` and ``summary.txt`` beside it) lists cycles completed per model and the
hangs with their stack files.

    python Distribution/hang_cycles.py --workdir D:/.../CYC/run1 --plan small=10000,boxes400=2000,real=300
    python Distribution/hang_cycles.py --workdir ... --resume
    python Distribution/hang_cycles.py --workdir ... --plan small=200 --chunk 100        # a short validation run
    python Distribution/hang_cycles.py --workdir ... --smoke                              # 2 chunks x 10 cycles (minutes)

The gate is "complete" only when every chunk of the plan is ``passed``; anything else (a pending, ``not_run`` or ``failed``
chunk, or a hang) leaves it incomplete / "HANG FOUND" and the exit code non-zero. A ``not_run`` chunk is retried by
``--resume`` and is never counted as cycles done. A ``--smoke`` plan is recorded as such in the summary and is not T9
evidence. Each session runs in an isolated profile (gui_evidence.py, BUG-2238), so 10,000 cycles leave no recovery
checkpoints in the real user profile.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
MOD = HERE.parent
CHECK = "Test/w3_bf_open_hang_gui_check.py"
CHUNK_CYCLES = 1000
SILENT_S = 90.0          # progress log untouched this long before the end of a timed-out session = stalled
FINAL = ("passed", "hung", "failed")
#: model -> (FOAMCAD_W3BF_MODEL value, generous seconds-per-cycle budget used for the session timeout)
MODELS = {"small": ("small", 4.0), "boxes400": ("boxes400", 8.0), "real": ("real", 16.0)}
DEFAULT_PLAN = "small=10000,boxes400=2000,real=300"


def parse_plan(text: str) -> list[tuple[str, int]]:
    plan = []
    for item in text.split(","):
        name, _, count = item.partition("=")
        name = name.strip()
        if name not in MODELS or not count.strip().isdigit() or int(count) < 1:
            raise ValueError("bad plan item %r (models: %s)" % (item, ", ".join(MODELS)))
        plan.append((name, int(count)))
    return plan


def make_chunks(plan: list[tuple[str, int]], size: int) -> list[dict]:
    chunks = []
    for model, total in plan:
        done, index = 0, 0
        while done < total:
            cycles = min(size, total - done)
            chunks.append({"id": "%s-%03d" % (model, index), "model": model, "cycles": cycles, "status": "pending",
                           "completed": 0})
            done += cycles
            index += 1
    return chunks


def _last_cycle_line(lines: list[str]) -> str:
    return lines[-1].strip() if lines else ""


def classify(*, returncode, console: str, session: dict | None, record: dict | None, expected: int,
             native_files: list[str], log_silent_s: float | None) -> tuple[str, str]:
    """(status, reason) for one finished chunk. Pure, so it is unit-tested without a GUI."""
    run = (session or {}).get("run", {})
    timed_out = bool(run.get("timed_out"))
    completed = int((record or {}).get("completed", 0))
    if timed_out:
        if native_files:
            return "hung", "session timed out and the native watcher wrote stacks (%d of %d cycles done)" % (completed, expected)
        if log_silent_s is not None and log_silent_s >= SILENT_S:
            return "hung", "session timed out; the progress log was silent for %.0f s (%d of %d cycles done)" % (
                log_silent_s, completed, expected)
        return "not_run", "session timed out while still making progress; no hang shown (%d of %d cycles)" % (completed, expected)
    if session is None:
        text = console or ""
        if "LockTimeout" in text or "timed out waiting" in text.lower() or "held by" in text.lower() or returncode == 2:
            return "not_run", "no session: the GUI lock wait timed out or the runner refused to start (rc=%s)" % returncode
        return "not_run", "no session record (rc=%s)" % returncode
    if run.get("ok") and completed == expected:
        return "passed", "%d cycles returned" % completed
    reason = run.get("reason") or "session not ok"
    return "failed", "%s (%d of %d cycles done)" % (reason, completed, expected)


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def run_chunk(chunk: dict, workdir: Path, args) -> dict:
    cdir = workdir / chunk["id"]
    cdir.mkdir(parents=True, exist_ok=True)
    session_json, record_json = cdir / "session.json", cdir / "record.json"
    progress_log, console = cdir / "progress.log", cdir / "console.txt"
    stall_log = cdir / "stall.log"
    for stale in (session_json, record_json, progress_log, stall_log):
        stale.unlink(missing_ok=True)
    for stale in cdir.glob("stall.log.*"):
        stale.unlink(missing_ok=True)
    model, per_cycle = MODELS[chunk["model"]]
    timeout = int(chunk["cycles"] * per_cycle * args.timeout_factor + 300)
    env = dict(os.environ)
    env.update({
        "FOAMCAD_W3BF_CFG": "cycles-" + chunk["id"], "FOAMCAD_W3BF_MODEL": model,
        "FOAMCAD_W3BF_N": str(chunk["cycles"]), "FOAMCAD_W3BF_PROGRESS": str(progress_log),
        "FOAMCAD_W3BF_OUT": str(record_json), "FOAMCAD_STALL_NATIVE": "1", "FOAMCAD_GUI_STALL_LOG": str(stall_log),
    })
    command = [sys.executable, "-u", str(HERE / "gui_evidence.py"), "--script", CHECK, "--timeout", str(timeout),
               "--json", str(session_json)]
    if args.skip_build_check:
        command.append("--skip-build-check")
    chunk["started"] = time.strftime("%Y-%m-%d %H:%M:%S")
    began = time.time()
    with open(console, "w", encoding="utf-8") as out:
        done = subprocess.run(command, cwd=str(MOD), env=env, stdout=out, stderr=subprocess.STDOUT)
    ended = time.time()
    chunk["elapsed_s"] = round(ended - began, 1)
    chunk["returncode"] = done.returncode
    session = _read_json(session_json)
    record = _read_json(record_json)
    native = [str(p) for p in sorted(cdir.glob("stall.log*native*")) if p.is_file() and p.stat().st_size > 0]
    silent = None
    if progress_log.is_file():
        silent = ended - progress_log.stat().st_mtime
    status, reason = classify(returncode=done.returncode, console=console.read_text(encoding="utf-8", errors="replace"),
                              session=session, record=record, expected=chunk["cycles"], native_files=native,
                              log_silent_s=silent)
    chunk.update(status=status, reason=reason, completed=int((record or {}).get("completed", 0)),
                 native_stacks=native, dir=str(cdir), progress_log=str(progress_log),
                 finished=time.strftime("%Y-%m-%d %H:%M:%S"))
    if status == "hung" and progress_log.is_file():
        tail = progress_log.read_text(encoding="utf-8", errors="replace").splitlines()[-1:]
        chunk["last_progress_line"] = _last_cycle_line(tail)
    if status == "passed" and not record:
        chunk["completed"] = chunk["cycles"]
    return chunk


def summarize(state: dict) -> dict:
    models: dict[str, dict] = {}
    for chunk in state["chunks"]:
        m = models.setdefault(chunk["model"], {"planned": 0, "completed": 0, "completed_in_passed_chunks": 0,
                                               "passed": 0, "hung": 0, "failed": 0, "not_run": 0, "pending": 0,
                                               "elapsed_s": 0.0, "hangs": []})
        m["planned"] += chunk["cycles"]
        m["completed"] += chunk.get("completed", 0)
        m[chunk["status"]] += 1
        if chunk["status"] == "passed":
            m["completed_in_passed_chunks"] += chunk["cycles"]
        if chunk["status"] in ("passed", "hung", "failed"):
            m["elapsed_s"] += chunk.get("elapsed_s", 0.0)
        if chunk["status"] == "hung":
            m["hangs"].append({"chunk": chunk["id"], "cycles_done": chunk.get("completed", 0),
                               "last_progress_line": chunk.get("last_progress_line", ""),
                               "native_stacks": chunk.get("native_stacks", []), "reason": chunk["reason"]})
    for m in models.values():
        m["seconds_per_cycle"] = round(m["elapsed_s"] / m["completed"], 2) if m["completed"] else None
        m["elapsed_s"] = round(m["elapsed_s"], 1)
    finished = all(c["status"] in FINAL for c in state["chunks"])
    gate = "complete" if finished and all(c["status"] == "passed" for c in state["chunks"]) else (
        "HANG FOUND" if any(c["status"] == "hung" for c in state["chunks"]) else "incomplete")
    return {"gate": gate, "smoke": bool(state.get("smoke")), "models": models, "plan": state["plan"],
            "chunk_size": state["chunk_size"]}


def write_state(workdir: Path, state: dict) -> None:
    tmp = workdir / "progress.json.tmp"
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    os.replace(tmp, workdir / "progress.json")
    summary = summarize(state)
    (workdir / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    lines = ["hang_cycles summary: %s%s" % (summary["gate"], " (SMOKE: not T9 evidence)" if summary["smoke"] else "")]
    for name, m in summary["models"].items():
        lines.append("%-9s planned %5d  completed %5d  chunks passed/hung/failed/not_run/pending %d/%d/%d/%d/%d  "
                     "%.2f s/cycle" % (name, m["planned"], m["completed"], m["passed"], m["hung"], m["failed"],
                                       m["not_run"], m["pending"], m["seconds_per_cycle"] or 0.0))
        for hang in m["hangs"]:
            lines.append("   HANG %s after %d cycles; last line %r" % (hang["chunk"], hang["cycles_done"],
                                                                      hang["last_progress_line"]))
            lines.extend("      stacks: %s" % path for path in hang["native_stacks"])
    (workdir / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workdir", required=True, type=Path, help="progress.json, summary and per-chunk files go here")
    parser.add_argument("--plan", default=None, help="model=cycles list (default %s); models: %s" % (
        DEFAULT_PLAN, ", ".join(MODELS)))
    parser.add_argument("--chunk", type=int, default=CHUNK_CYCLES, help="cycles per gui_evidence session")
    parser.add_argument("--resume", action="store_true", help="continue from workdir/progress.json")
    parser.add_argument("--max-chunks", type=int, default=0, help="stop after this many chunks (0 = all)")
    parser.add_argument("--timeout-factor", type=float, default=1.0, help="scale the per-session timeout")
    parser.add_argument("--skip-build-check", action="store_true")
    parser.add_argument("--smoke", action="store_true", help="short validation plan (small=20 in chunks of 10) unless --plan is given")
    args = parser.parse_args(argv)
    if args.smoke:
        args.plan = args.plan or "small=20"
        if args.chunk == CHUNK_CYCLES:
            args.chunk = 10
    workdir = args.workdir
    workdir.mkdir(parents=True, exist_ok=True)
    state = _read_json(workdir / "progress.json") if args.resume else None
    if state is None:
        if args.resume:
            print("no progress.json in %s; starting fresh" % workdir)
        plan = parse_plan(args.plan or DEFAULT_PLAN)
        state = {"plan": plan, "chunk_size": args.chunk, "smoke": bool(args.smoke), "chunks": make_chunks(plan, args.chunk)}
    elif args.plan:
        print("--plan ignored on --resume (the saved plan is used)")
    write_state(workdir, state)
    ran = 0
    for chunk in state["chunks"]:
        if chunk["status"] in FINAL:
            continue
        if args.max_chunks and ran >= args.max_chunks:
            break
        print("[%s] chunk %s: %d cycles of %s" % (time.strftime("%H:%M:%S"), chunk["id"], chunk["cycles"],
                                                  chunk["model"]), flush=True)
        run_chunk(chunk, workdir, args)
        ran += 1
        write_state(workdir, state)
        print("   -> %s: %s (%.0f s)" % (chunk["status"], chunk["reason"], chunk.get("elapsed_s", 0)), flush=True)
    summary = summarize(state)
    print((workdir / "summary.txt").read_text(encoding="utf-8"), flush=True)
    return 0 if summary["gate"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
