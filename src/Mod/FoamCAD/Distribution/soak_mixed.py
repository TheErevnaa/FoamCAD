#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 T10: the mixed-operation soak (default 8 hours), host side.

    python Distribution/soak_mixed.py --smoke --workdir <dir>                    # ~3 min, headless (FoamCADCmd)
    python Distribution/soak_mixed.py --smoke --gui --workdir <dir>              # ~3 min inside the real GUI
    python Distribution/soak_mixed.py --hours 8 --gui --workdir <dir>            # the T10 run (holds GUI.lock 8 h)

Runs ``soak_mixed_body.py`` (see its docstring for the load mix and the pass criteria) with the soak's own TEMP folder
(``<workdir>/tmp``), so any staging folder a pool or replica leaves behind is visible there. With ``--gui`` the body runs
inside the application through gui_evidence.py (isolated profile, GUI lock), and the private-bytes criterion is that of
the GUI process; headless it is that of the FoamCADCmd master. After the process has exited this runner adds its own
checks: nothing left in ``<workdir>/tmp`` and no FoamCAD* process that appeared during the run and whose parent is gone.

Outcome: ``summary.json`` / ``summary.txt`` in the workdir. Exit 0 only when the body wrote its result, every check in it
passed and the host checks passed; a run that produced no result is NOT RUN (exit 2), never a pass. A smoke run is
labelled ``smoke`` and is not T10 evidence.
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
BODY = HERE / "soak_mixed_body.py"


def foamcad_processes():
    """{pid: (ppid, name)} of every FoamCAD* process (no qual_common import: that module reads QUAL_* at import)."""
    import qual_common
    return {pid: v for pid, v in qual_common.processes().items() if v[1].lower().startswith("foamcad")}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--hours", type=float, default=0.0)
    parser.add_argument("--minutes", type=float, default=0.0)
    parser.add_argument("--smoke", action="store_true", help="3 minutes unless --minutes/--hours is given")
    parser.add_argument("--gui", action="store_true", help="run inside the application (gui_evidence.py)")
    parser.add_argument("--sample-s", type=float, default=0.0)
    parser.add_argument("--holes", type=int, default=12)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--skip-build-check", action="store_true", help="passed to gui_evidence.py (--gui only)")
    parser.add_argument("--mem-limit-mb", type=int, default=50)
    args = parser.parse_args(argv)

    seconds = args.hours * 3600 + args.minutes * 60
    if not seconds:
        seconds = 180.0 if args.smoke else 8 * 3600.0
    sample_s = args.sample_s or (15.0 if seconds <= 900 else 120.0)
    work = args.workdir.resolve()
    work.mkdir(parents=True, exist_ok=True)
    tmp = work / "tmp"
    if tmp.exists():
        print("ERROR: %s already exists; use a fresh workdir (a previous soak's leftovers must stay visible)" % tmp,
              file=sys.stderr)
        return 2
    tmp.mkdir()
    result_json = work / "soak_result.json"
    result_json.unlink(missing_ok=True)

    from run_checks import build_env, find_foamcadcmd, find_pixi_env, repo_root
    root = repo_root(HERE)
    exe = find_foamcadcmd(root) if root else None
    if exe is None and not args.gui:
        print("ERROR: FoamCADCmd.exe not found (FOAMCAD_CMD_EXE)", file=sys.stderr)
        return 2
    env = build_env(find_pixi_env(root), exe) if exe is not None else dict(os.environ)
    for name in ("FOAMCAD_SHARED_LOCK", "FOAMCAD_EXECUTION"):
        env.pop(name, None)
    env.update(TEMP=str(tmp), TMP=str(tmp), SOAK_TEMP=str(tmp), SOAK_SECONDS=str(int(seconds)), SOAK_OUT=str(result_json),
               QUAL_OUT=str(result_json), SOAK_SAMPLE_S=str(sample_s), SOAK_HOLES=str(args.holes),
               SOAK_SEED=str(args.seed), SOAK_MEM_LIMIT_MB=str(args.mem_limit_mb), QUAL_SMOKE="1" if args.smoke else "")
    before = foamcad_processes()
    began = time.time()
    console = work / "console.txt"
    print("[%s] soak start: %s, %.0f s, workdir %s" % (time.strftime("%H:%M:%S"), "GUI" if args.gui else "headless",
                                                       seconds, work), flush=True)
    if args.gui:
        command = [sys.executable, "-u", str(HERE / "gui_evidence.py"), "--script", str(BODY), "--timeout",
                   str(int(seconds + 3600)), "--json", str(work / "gui_session.json")]
        if args.skip_build_check:
            command.append("--skip-build-check")
    else:
        command = [str(exe), str(BODY)]
    with open(console, "w", encoding="utf-8") as out:
        try:
            done = subprocess.run(command, env=env, cwd=str(root or HERE), stdout=out, stderr=subprocess.STDOUT,
                                  timeout=seconds + 3900)
            code = done.returncode
        except subprocess.TimeoutExpired:
            code = None
    ended = time.time()

    body = None
    if result_json.is_file():
        try:
            body = json.loads(result_json.read_text(encoding="utf-8"))
        except ValueError:
            body = None
    time.sleep(2.0)
    leftover = sorted(p.name for p in tmp.iterdir() if not p.name.startswith(("FoamCAD", "foamcad-gui-", "foamcad-stall-")))
    after = foamcad_processes()
    table = {pid: v for pid, v in __import__("qual_common").processes().items()}
    orphans = {pid: v[1] for pid, v in after.items() if pid not in before and v[0] not in table}
    checks = []
    if body is None:
        status = "NOT RUN"
        checks.append(("the body wrote a result", False, "no result at %s (rc=%s)" % (result_json, code)))
    else:
        status = "RAN"
        checks.append(("the body's own checks all passed", not body.get("failed"), "%s failed" % body.get("failed")))
        checks.append(("the soak ran for the requested time", body.get("seconds", 0) >= seconds - 5,
                       "%.0f of %.0f s" % (body.get("seconds", 0), seconds)))
    if args.gui:
        # the GUI session ends with TerminateProcess (gui_evidence.py), so nothing runs at exit: what is left here is
        # reported, and the body's own check (after the last document closed, inside the live process) decides
        checks.append(("staging folders after exit are listed (GUI: informational, the body's check decides)", True,
                       str(leftover[:10])))
    else:
        checks.append(("no staging folder left in the soak TEMP after exit", not leftover, str(leftover[:10])))
    checks.append(("no orphaned FoamCAD process from the run", not orphans, str(orphans)))
    ok = body is not None and all(c[1] for c in checks)
    summary = {"status": status, "ok": ok, "smoke": bool(args.smoke), "mode": "gui" if args.gui else "headless",
               "requested_s": seconds, "elapsed_s": round(ended - began, 1), "returncode": code,
               "checks": [{"label": a, "ok": b, "detail": c} for a, b, c in checks], "tmp_leftover": leftover,
               "orphans": orphans, "body": body}
    (work / "summary.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    lines = ["soak_mixed %s%s: %s (%s, %.0f s)" % ("SMOKE " if args.smoke else "", summary["mode"],
                                                  "PASS" if ok else ("NOT RUN" if body is None else "FAIL"),
                                                  status, ended - began)]
    for a, b, c in checks:
        lines.append("  [%s] %s  %s" % ("PASS" if b else "FAIL", a, c if not b else ""))
    if body:
        lines.append("  tally %s" % body.get("tally"))
        lines.append("  documents %s, private growth %s MB" % (body.get("documents"), body.get("growth_mb")))
        for c in body.get("checks", []):
            lines.append("  body [%s] %s" % ("PASS" if c["ok"] else "FAIL", c["label"]))
    (work / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines), flush=True)
    return 0 if ok else (2 if body is None else 1)


if __name__ == "__main__":
    raise SystemExit(main())
