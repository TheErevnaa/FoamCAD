# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2185 / BUG-2186 gate: read the result of the pavilion GUI run and refuse a long GUI block.

Plain CPython, no FoamCAD needed. First produce the run (GUI, native; see the register rows):

    STACKS=1 bash Plan/artifacts/commit-redo-gui-20261109/run_cut.sh <outdir>

then:  python Test/commit_redo_gate_check.py <outdir>   (exit code 1 on a failed bar)

Bars (seconds of GUI-thread block): the offloaded Boolean's commit (stall blocks labelled boolean_cut or
boolean_cut:settle) and the undo / redo phases and their settle pumps each stay under BLOCK_MAX_S; the Boolean
phase as a whole under PHASE_MAX_S. A failing run prints the longest stall's stack, which names the GUI work
that is still on the thread.
"""
import glob
import json
import os
import sys

BLOCK_MAX_S = float(os.environ.get("BLOCK_MAX_S", "2.0"))
PHASE_MAX_S = float(os.environ.get("PHASE_MAX_S", "8.0"))
GATED = ("boolean_cut", "undo_1_primitive", "undo_3_boolean", "redo_1_boolean", "redo_2_fillet")


def main(out):
    failures = []
    driver = sorted(glob.glob(os.path.join(out, "*.driver.json")))
    stalls = sorted(glob.glob(os.path.join(out, "*.stall.jsonl")))
    if not driver or not stalls:
        print("no *.driver.json / *.stall.jsonl in", out)
        return 2
    phases = {p["name"]: p for p in json.load(open(driver[0], encoding="utf-8"))["phases"]}
    blocks = [json.loads(line) for line in open(stalls[0], encoding="utf-8") if line.strip()]
    for name in GATED:
        phase = phases.get(name)
        if phase is None:
            failures.append("phase %s missing" % name)
            continue
        settle = phases.get(name + ":settle", {})
        label_blocks = [b for b in blocks if str(b.get("label", "")).endswith((":" + name, ":" + name + ":settle"))]
        worst = max(label_blocks, key=lambda b: b["blocked_ms"], default=None)
        worst_s = (worst["blocked_ms"] / 1000.0) if worst else 0.0
        total = phase.get("sync_s", 0.0) if name == "boolean_cut" else 0.0
        ok = worst_s <= BLOCK_MAX_S and total <= PHASE_MAX_S
        print("[%s] %-18s longest GUI block %.2f s (bar %.1f)%s" % (
            "PASS" if ok else "FAIL", name, worst_s, BLOCK_MAX_S,
            ", phase %.1f s (bar %.1f)" % (total, PHASE_MAX_S) if name == "boolean_cut" else ""))
        if not ok:
            failures.append(name)
            if worst and worst.get("stack"):
                print("    stack of the longest block:\n" + worst["stack"][:3000])
        _ = settle
    print("RESULT:", "OK" if not failures else "FAILED " + ", ".join(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
