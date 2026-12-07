#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P9: run the T3/T4/T5/T6 measurement scripts under FoamCADCmd and collect their JSON.

    python Distribution/qual_run.py --smoke --out <dir>                 # minutes; verdicts are informational
    python Distribution/qual_run.py --out <dir> --only t3,t6            # full sizes (QUAL_HOLES etc. apply)

The scripts run from the tree this file is in (src or the build copy), so a run from ``src`` needs no rebuild but also
proves nothing about the build; run the build copy for evidence. Exit code 0 only when every selected script ran and
reported no failed check; a script that crashed or wrote no result counts as NOT RUN (never as a pass).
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
sys.path.insert(0, str(HERE))
from run_checks import build_env, find_foamcadcmd, find_pixi_env, repo_root  # noqa: E402

SCRIPTS = {"t3": "qual_t3_independent.py", "t4": "qual_t4_cores.py", "t5": "qual_t5_overhead.py",
           "t6": "qual_t6_cancel.py"}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--only", default="t3,t4,t5,t6")
    parser.add_argument("--timeout", type=int, default=3600)
    args = parser.parse_args(argv)
    root = repo_root(HERE)
    exe = find_foamcadcmd(root) if root else None
    if exe is None:
        print("ERROR: FoamCADCmd.exe not found (FOAMCAD_CMD_EXE)", file=sys.stderr)
        return 2
    env = build_env(find_pixi_env(root), exe)
    env.pop("FOAMCAD_SHARED_LOCK", None)
    env.pop("FOAMCAD_EXECUTION", None)
    env["QUAL_SMOKE"] = "1" if args.smoke else ""
    env["QUAL_BUDGET"] = env.get("QUAL_BUDGET") or "8"
    args.out.mkdir(parents=True, exist_ok=True)
    summary, bad = {}, 0
    for key in [k.strip() for k in args.only.split(",") if k.strip()]:
        script = HERE / SCRIPTS[key]
        result_json = args.out / (script.stem + ".json")
        result_json.unlink(missing_ok=True)
        env["QUAL_OUT"] = str(result_json)
        began = time.time()
        try:
            done = subprocess.run([str(exe), str(script)], env=env, cwd=str(root), capture_output=True, text=True,
                                  timeout=args.timeout)
            console, code = (done.stdout or "") + (done.stderr or ""), done.returncode
        except subprocess.TimeoutExpired as exc:
            console, code = ((exc.stdout or b"").decode("utf-8", "replace") if isinstance(exc.stdout, bytes)
                             else (exc.stdout or "")), None
        (args.out / (script.stem + ".console.txt")).write_text(console, encoding="utf-8")
        data = None
        if result_json.is_file():
            try:
                data = json.loads(result_json.read_text(encoding="utf-8"))
            except ValueError:
                data = None
        if data is None:
            status = "NOT RUN (rc=%s, no result file)" % code
            bad += 1
        else:
            status = "failed checks: %d" % data.get("failed", -1) if data.get("failed") else "ok"
            bad += int(bool(data.get("failed")))
        summary[key] = {"status": status, "seconds": round(time.time() - began, 1), "result": str(result_json)}
        print("%s: %s (%.0f s)" % (script.name, status, time.time() - began), flush=True)
        for line in console.splitlines():
            if "[INFO]" in line or "[PASS]" in line or "[FAIL]" in line:
                print(line)
    (args.out / "qual_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
