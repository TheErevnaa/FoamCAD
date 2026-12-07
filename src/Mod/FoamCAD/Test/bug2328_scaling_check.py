# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2328 native check (FoamCADCmd): per-command cost must not grow with the document.

FoamScan's scaling workload (bench/results/P4-step4-20261110/foamcad_scaling/scaling.py) in process, through
WorkflowService.put/run as the headless MCP server builds it, with no checkpoint folder (a per-step checkpoint
saves the whole document, which is a separate cost). Bar: the mean block cost of the last quarter is at most
RATIO_MAX x the first quarter, for SKETCHES sketch blocks (9 commands each) and PARAMS parameter blocks.
BUG-4517: wall-clock means also measured how busy the machine was at each end of the run (2.06 under
``run_checks --jobs 4``, a pass alone), and so did CPU work alone (param 2.14 at merge 27: a busy spell slows the
same commands in cycles too). The cost of a quarter is now its mean block CPU work (``_native.cpu_cost``) over the
median cost of a fixed reference loop timed beside each command in that quarter (clock and SMT changes cancel), and
the workload runs REPS times, each in a fresh FoamCADCmd started cold like a single run, with each quarter judged at
its lowest over the runs (a load spell in one run's quarter does not reach the verdict; growth in the code is in every
run). Same statistic (means), same bar. Per-run CPU and wall ratios are printed.
BUG-4528 (lead decision 2026-12-04): judged warm. Each run first builds WARM blocks of both workloads in a throwaway
document, so the first timed block no longer carries the one-off cost of the first sketch (about 10 blocks' worth,
which held the sketch first quarter up and hid a 2.2x growth).
Run:  FoamCADCmd Test/bug2328_scaling_check.py      (SKETCHES=60 PARAMS=150 REPS=1 for a quick pass)
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _native

import FoamApp  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.agent.workflow import WorkflowService  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Facade  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from _native import (cpu_cost, load_normalised_quarters, min_of_runs_growth, quarter_growth,  # noqa: E402
                     reference_work)

SKETCHES = int(os.environ.get("SKETCHES", "150"))
PARAMS = int(os.environ.get("PARAMS", "400"))
RATIO_MAX = float(os.environ.get("RATIO_MAX", "2.0"))
REPS = int(os.environ.get("REPS", "3"))
WARM = int(os.environ.get("WARM", "3"))  # BUG-4528: untimed blocks of each workload before the timed ones
RUN_OUT = os.environ.get("BUG2328_RUN_OUT")  # set for one run in a child process: write its block costs here
failures = []


def check(ok, label):
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}", flush=True)
    if not ok:
        failures.append(label)


def q(v):
    return {"$type": "quantity", "value": round(float(v), 6), "unit": "mm"}


def step(cid, params, sid):
    return {"command_id": cid, "schema_version": 1, "params": params, "step_id": sid}


def blocks(n, kind):
    out = [step("PARAM.REGISTER", {"name": "a", "dimension": "length", "unit": "mm", "value": q(10),
                                   "minimum": q(1), "maximum": q(100)}, "P_a")]
    for i in range(n):
        out.append(step("PARAM.REGISTER", {"name": f"d{i}", "dimension": "length", "unit": "mm",
                                           "value": q(10 + i * 0.01), "formula": f"(a + {i * 0.01:g} mm)"}, f"P_d{i}"))
        if kind == "param":
            continue
        sk = f"S{i}"
        out += [step("CAD.SKETCH.CREATE", {"name": sk, "plane": "XY", "position": [q(0), q(0), q(i)]}, sk),
                step("CAD.SKETCH.GEOMETRY.CREATE", {"sketch": sk, "geometry": "circle", "center": [q(0), q(0)],
                                                    "radius": q(5)}, sk + "_g0"),
                step("CAD.SKETCH.CONSTRAINT.ADD", {"sketch": sk, "constraint": "distance_x", "geometry": 0, "point": 3,
                                                   "value": q(0)}, sk + "_k1"),
                step("CAD.SKETCH.CONSTRAINT.ADD", {"sketch": sk, "constraint": "distance_y", "geometry": 0, "point": 3,
                                                   "value": q(0)}, sk + "_k2"),
                step("CAD.SKETCH.CONSTRAINT.ADD", {"sketch": sk, "constraint": "diameter", "geometry": 0,
                                                   "value": q(10), "name": "dia"}, sk + "_k3"),
                step("PARAM.BIND.SKETCH", {"parameter": f"d{i}", "object": sk, "constraint": "dia"}, f"B_d{i}"),
                step("PARAM.REGISTER", {"name": f"z{i}", "dimension": "length", "unit": "mm", "value": q(i),
                                        "formula": f"(a * 0 + {i} mm)"}, f"P_z{i}"),
                step("PARAM.BIND.PROPERTY", {"parameter": f"z{i}", "object": sk, "property": "Placement.Base.z"},
                     f"B_z{i}")]
    return out


def scenario(kind, n):
    """One run of the workload: per-block CPU cost, wall time and reference cost, and whether every step committed."""
    doc = FoamApp.newDocument(f"bug2328_{kind}")
    facade = Facade(graph=RevisionGraph(root_actor="agent"), journal=OperationJournal(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), document=doc)
    register_families(facade)
    service = WorkflowService(facade, None)
    steps = blocks(n, kind)
    times, costs, refs = [], [], []
    execute = facade.execute

    def timed(command, *a, **k):
        reference_work()  # warm, so the timed pass does not pay for what the last command evicted
        r = cpu_cost()
        reference_work()
        refs.append(cpu_cost() - r)
        t, c = time.perf_counter(), cpu_cost()
        try:
            return execute(command, *a, **k)
        finally:
            costs.append(cpu_cost() - c)
            times.append(time.perf_counter() - t)
    facade.execute = timed
    service.put(kind, steps, str(facade.head))
    t0 = time.perf_counter()
    result = service.run(kind, str(facade.head))
    wall = time.perf_counter() - t0
    per = (len(steps) - 1) // n

    def per_block(values):
        return [sum(values[1 + b * per: 1 + (b + 1) * per]) for b in range(n)]
    FoamApp.closeDocument(doc.Name)
    return {"ok": bool(result.get("ok")), "steps": len(steps), "wall_s": wall, "cost": per_block(costs),
            "time": per_block(times), "ref": per_block(refs)}


def run_once(out):
    for kind in ("sketch", "param"):
        if WARM:
            scenario(kind, WARM)  # BUG-4528: judged warm
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"sketch": scenario("sketch", SKETCHES), "param": scenario("param", PARAMS)}, f)


def run_all():
    runs = []
    with tempfile.TemporaryDirectory(prefix="bug2328-") as tmp:
        for i in range(REPS):
            out = os.path.join(tmp, f"run{i}.json")
            proc = subprocess.run([sys.executable, str(Path(__file__).resolve())], capture_output=True, text=True,
                                  env={**os.environ, "BUG2328_RUN_OUT": out}, timeout=600)
            ok = proc.returncode == 0 and os.path.isfile(out)
            check(ok, f"run {i + 1} of {REPS} in a fresh FoamCADCmd (rc {proc.returncode})")
            if not ok:
                print((proc.stdout + proc.stderr)[-3000:], flush=True)
                return
            with open(out, encoding="utf-8") as f:
                runs.append(json.load(f))
    for kind in ("sketch", "param"):
        rs = [r[kind] for r in runs]
        seconds = ", ".join(f"{r['wall_s']:.1f}" for r in rs)
        check(all(r["ok"] for r in rs), f"[{kind}] {rs[0]['steps']} steps committed in every run ({seconds} s)")
        first, last, ratio = min_of_runs_growth([load_normalised_quarters(r["cost"], r["ref"]) for r in rs])
        cpu = ", ".join(f"{quarter_growth(r['cost'])[2]:.2f}" for r in rs)
        wall = ", ".join(f"{quarter_growth(r['time'])[2]:.2f}" for r in rs)
        check(ratio <= RATIO_MAX, f"[{kind}] block cost in reference loops, lowest of {REPS} runs per quarter: first "
              f"quarter {first:.1f}, last quarter {last:.1f} (ratio {ratio:.2f}, bar {RATIO_MAX}); per run CPU ratio "
              f"{cpu}, wall ratio {wall}")


if RUN_OUT:
    run_once(RUN_OUT)
    sys.exit(0)
run_all()
print(f"BUG2328 {'FAIL' if failures else 'PASS'}", flush=True)
sys.exit(1 if failures else 0)
