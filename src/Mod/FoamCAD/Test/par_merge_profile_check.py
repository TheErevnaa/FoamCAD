# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2240/2244: where the master's serial merge goes. Run: FoamCADCmd.exe Test/par_merge_profile_check.py

Wraps `ReplicaMaster.apply_result`, `merge_task_result`, `settle_message` and `root_digest` with cumulative timers (and one
cProfile of the first `apply_result` of each run) and then runs `par_recompute_scaling_check.py` unchanged with
PAR_BODIES=4 PAR_WORKERS=4 (override via the same env). The summary prints each merge step's share of the parallel wall
time, so the serial merge (about 15-20 % of compute) can be attacked by the part that dominates.
Output: PAR_MERGE_OUT (json, default next to PAR_OUT) and stdout.
"""
import cProfile
import io
import json
import os
import pstats
import runpy
import sys
import time

os.environ.setdefault("PAR_BODIES", "4")
os.environ.setdefault("PAR_WORKERS", "4")
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ.get("PAR_SRC", os.path.dirname(HERE))
sys.path.insert(0, SRC)
for _name in tuple(sys.modules):  # BUG-2240: time the SRC foamcad the scaling check keeps, not a startup copy
    if _name == "foamcad" or _name.startswith("foamcad."):
        del sys.modules[_name]
from foamcad.replica.master import ReplicaMaster  # noqa: E402

TOTALS, PROFILES = {}, []


def timed(name):
    original = getattr(ReplicaMaster, name)

    def wrapper(self, *a, **k):
        started = time.perf_counter()
        profiler = cProfile.Profile() if name == "apply_result" and len(PROFILES) < 1 else None
        try:
            if profiler:
                profiler.enable()
            return original(self, *a, **k)
        finally:
            if profiler:
                profiler.disable()
                PROFILES.append(profiler)
            cell = TOTALS.setdefault(name, [0, 0.0])
            cell[0] += 1
            cell[1] += time.perf_counter() - started

    setattr(ReplicaMaster, name, wrapper)


for _name in ("apply_result", "merge_task_result", "settle_message", "root_digest"):
    timed(_name)

try:
    runpy.run_path(os.path.join(HERE, "par_recompute_scaling_check.py"), run_name="par_recompute_scaling_check")
finally:
    summary = {k: {"calls": v[0], "seconds": round(v[1], 4)} for k, v in TOTALS.items()}
    print("MERGE TIMERS", json.dumps(summary), flush=True)
    for profiler in PROFILES:
        buffer = io.StringIO()
        pstats.Stats(profiler, stream=buffer).sort_stats("cumulative").print_stats(18)
        print(buffer.getvalue(), flush=True)
    out = os.environ.get("PAR_MERGE_OUT")
    if out:
        with open(out, "w", encoding="utf-8") as handle:
            json.dump(summary, handle, indent=1)
