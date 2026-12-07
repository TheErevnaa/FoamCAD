# SPDX-License-Identifier: LGPL-2.1-or-later
"""W4 H-9, BUG-1675: working set around open/close cycles of the saved 10,000-occurrence fixture (headless FoamCADCmd).

Classifies the residual after close: if it grows with every cycle it is the product; if the first cycle takes it and
later cycles stay flat it is allocator/driver retention. W4H9_OUT is a json path.

What is compared (W7-X22): the level each later cycle reaches against the level of the first open, on private
(committed) bytes. A leak keeps what a closed document held, so the next open lands that much higher; retention
that the next open reuses keeps every level on the first one. The residual right after a close is printed but not
compared: how much of it is handed back, and when, varies from cycle to cycle (closed residuals of 368, 196, 211 and
369 MB in one run, the open levels 368-370 MB). Compared pairwise it once read as -92.7 then +93.3 MB of "growth".
Uses the Q20 fixture (FOAMCAD_Q20_DIR, as w3_scale_solve_check). When it is missing (a fresh machine, or a
run_checks --jobs worker, whose temp dir is its own) it is written first by q20_scale_fixture.write_fixtures in a
child FoamCADCmd, so building the 10,000 occurrences does not count in this process's baseline.
"""
from __future__ import annotations

import gc
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402

import q20_scale_fixture as fixture  # noqa: E402


#: Set in the child FoamCADCmd that writes the fixture (see `write_fixture`): the folder to write it into.
_WRITE_ENV = "W4H9_WRITE_FIXTURE_DIR"


def write_fixture(total: int, path: Path) -> str:
    """Write the missing fixture in a child FoamCADCmd; "" when it now exists, else why not."""
    cmd = os.path.join(FoamApp.getHomePath(), "bin", "FoamCADCmd.exe")
    env = {**os.environ, _WRITE_ENV: str(path.parent), "W3S_SOLVE_SIZE": str(total)}
    print("[INFO] fixture %s missing: writing it (%d occurrences) in a child FoamCADCmd" % (path, total), flush=True)
    try:
        done = subprocess.run([cmd, str(Path(__file__).resolve())], env=env, capture_output=True, text=True,
                              timeout=int(os.environ.get("W4H9_WRITE_TIMEOUT", "900")))
    except subprocess.TimeoutExpired as exc:
        return "the child writing it ran past %s s" % exc.timeout
    for line in done.stdout.splitlines():
        if line.startswith("W4H9 FIXTURE "):
            print("[INFO] " + line, flush=True)
    return "" if path.is_file() else "the child wrote no file (exit %s): %s" % (done.returncode,
                                                                              (done.stderr or done.stdout)[-400:])


def main() -> int:
    total = int(os.environ.get("W3S_SOLVE_SIZE", "10000"))
    if os.environ.get(_WRITE_ENV):  # the child of `write_fixture`
        info = fixture.write_fixtures(total, Path(os.environ[_WRITE_ENV]))
        print("W4H9 FIXTURE %s" % json.dumps({k: info[k] for k in ("exact_file", "exact_bytes", "save_exact_s")
                                                if k in info}), flush=True)
        return 0
    path = fixture.fixture_path(total, "exact")
    if not path.is_file():
        why = write_fixture(total, path)
        if why:
            print("[FAIL] fixture %s missing and could not be written: %s" % (path, why))
            return 1
    rows = [{"step": "baseline", **fixture.process_memory_mb()}]
    for cycle in (1, 2, 3, 4):
        doc = FoamApp.openDocument(str(path))
        rows.append({"step": "open %d" % cycle, **fixture.process_memory_mb()})
        FoamApp.closeDocument(doc.Name)
        del doc
        gc.collect()
        rows.append({"step": "closed %d" % cycle, **fixture.process_memory_mb()})
    for row in rows:
        print("MEM %s" % json.dumps(row), flush=True)
    closed = [r["private_mb"] for r in rows if r["step"].startswith("closed")]
    first_open = rows[1]["private_mb"]
    growth = [round(r["private_mb"] - first_open, 1) for r in rows[3:]]   # open 2, closed 2, ... closed 4
    print("RESIDUAL after close (private bytes): %s MB over baseline %s (residuals %s); each later level over the "
          "first open (%s MB): %s" % (round(closed[0] - rows[0]["private_mb"], 1), rows[0]["private_mb"], closed,
                                      first_open, growth), flush=True)
    out = os.environ.get("W4H9_OUT")
    if out:
        Path(out).write_text(json.dumps({"rows": rows, "growth": growth}, indent=1), encoding="utf-8")
    footprint = first_open - rows[0]["private_mb"]    # what the first open took
    flat = all(g < 0.15 * max(1.0, footprint) + 5 for g in growth)
    print("[%s] later open/close cycles add no more than ~15%% of the first open's %.1f MB (growth over the first "
          "open %s)" % ("PASS" if flat else "FAIL", footprint, growth), flush=True)
    return 0 if flat else 1


if __name__ in ("__main__", "w4_h9_memory_check"):
    sys.exit(main())
