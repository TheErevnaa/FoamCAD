# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 section 4.1: the instant-operation census.

Executes every facade operation we have valid parameters for, inline through
the facade, at least MIN_N times on small fixtures, and writes
``Resources/instant-ops.json``::

    {"ops": {op_id: {p50_ms, p99_ms, max_ms, n, instant, sys_cpu_pct, ...}},
     "unmeasured": {op_id: reason}, "meta": {...}}

An operation is *instant* (applied directly on the GUI thread) only if it was
measured at least MIN_N times and its p99 is <= INSTANT_MS. A sample is the
wall time of one top-level ``Facade.execute`` that committed; refused or
cancelled calls are not samples, and the children of a CAD.BATCH are not timed
separately. The first repetition of every recipe or check is a warm-up and is
dropped when enough later samples exist (``includes_cold`` says otherwise).

Where the valid parameters come from (no parameter is invented here):

* ``foamcad.agent.examples`` recipes (one per surfacing operation, the
  qualification, surfacing and direct-manipulation corpora), plus three tiny
  recipes for the instant edits PLAN-019 names;
* HARVEST_CHECKS: existing headless ``Test/*_check.py`` scripts, executed
  repeatedly in one process with ``Facade.execute`` timed, so every operation
  they already drive with valid parameters on their own fixtures is sampled.

Usage (plain CPython; it launches FoamCADCmd itself, sequentially, so
timings are not disturbed by our own parallelism)::

    python Distribution/op_census.py [--reps 20] [--budget 150] [--timeout 900]
        [--out Resources/instant-ops.json] [--raw raw.json] [--work DIR]
        [--only check_stem,...] [--no-checks]

Inside FoamCADCmd the same file is a worker, selected by FOAMCAD_CENSUS_MODE
(``recipes`` or ``harvest``); FoamCADCmd runs a script as a module named after
the file, not ``__main__``, so the worker entry point is called at module level.
"""

from __future__ import annotations

import ctypes
import json
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

INSTANT_MS = 5.0
NEAR_MISS_MS = (5.0, 20.0)
MIN_N = 20

_MODULE = Path(__file__).resolve().parents[1]

#: Operations whose instant flag is set by hand, whatever the timing says: op -> (instant, reason).  The timing of a
#: headless check can be fast for work that is not (the aligned section's rotated pieces come from TechDraw's HLR
#: worker thread, so its cost is not in the measured turn).  A regenerated census keeps these.
INSTANT_OVERRIDES = {
    "DRAWING.NEW_SHEET": (True, "a page and its template, no geometry: routed, it waited minutes behind busy workers (BUG-3643)"),
    "DRAWING.VIEW.AUXILIARY": (False, "builds a TechDraw view whose HLR runs asynchronously in the GUI (PLAN-019 P7-DRW)"),
    # BUG-2577: the census fixtures are a few edges; on a picked body the cost grows with its size (pavilion: 177 s
    # analysing every edge, 5.9 s tessellating every face) and an instant op runs on the GUI thread.
    "CAD.CURVE.ANALYZE": (False, "analyses every edge of a picked body; cost grows with the body (BUG-2577)"),
    # BUG-2653: Curvature Map sends its view mesh (CAD.CURVATURE with vertices): ~2 min on the pavilion; the grid
    # report reads samples^2 points on every face.
    "CAD.CURVATURE": (False, "reads every face, or every view-mesh vertex (Curvature Map), of a picked body; cost "
                             "grows with the body (BUG-2653)"),
    "CAD.DATUM.MEAN_PLANE": (False, "tessellates every face of a picked body; cost grows with the body (BUG-2577)"),
}

#: Headless checks that between them drive almost every registered operation
#: with valid parameters (greedy cover of the operation ids named in Test/).
HARVEST_CHECKS = """
rg5_parity_check assembly_d3_native_check e2_native_check drawing_ext_native_check sketch_edit_native_check
assembly_tools_native_check fc8_parametric_check q06_layout_check cfd_solver_prep_check w2_m1r_export_undo_check
surface_b3_native_check q04_rollback_check datum_analysis_native_check fc9_publish_check w4_n925_cfd_journey_check
prep_cfd_a6_check q12_assembly_drawing_check q15_pack_and_go_check export_limits_check d7_sketch_native_check
q20_scale_check surface_deform_native_check sketch_dxf_a1_native_check context_edit_check
assembly_operations_native_check assembly_contract_native_check cfd_cuts_check prep_d1_check
facade_tolerance_native_check solid_e3_check q14_identity_check w4_n926_reimport_check infra_dispatch_native_check
direct_corpus_check import_record_roundtrip_check wall_thickness_check merge_headless_move_check b1_splitline_check
face_visibility_check extraction_workflow_native_check cfd_enclosure_check direct_structure_corpus_check b1_rib_check
rg7_nurbs_check a7_draft_check assembly_joint_repair_native_check loft_section_batch_replace_native_check
b1_wrap_check w4_diag_sample_check a7_pattern_check drafting_native_check w4_h7_occurrence_config_check
solid_a2_check assembly_config_native_check assembly_mates_native_check w4_h11_exchange_check q18_wrap_check
w3_history_scenarios_check cfd_corpus_check
""".split()

#: Checks whose single repetition is long: their soft budget (s) is larger so the 20 samples still arrive.
CHECK_BUDGET = {"rg5_parity_check": 1000}


# --------------------------------------------------------------------------- shared helpers

def _percentile(sorted_values, q):
    if not sorted_values:
        return float("nan")
    k = (len(sorted_values) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo)


def _sys_cpu_sampler():
    """System-wide CPU busy % since the previous call (GetSystemTimes; psutil is not in the pixi env)."""
    class FILETIME(ctypes.Structure):
        _fields_ = [("lo", ctypes.c_uint32), ("hi", ctypes.c_uint32)]

    def now():
        idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
        ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
        return tuple((f.hi << 32) | f.lo for f in (idle, kernel, user))

    state = {"last": now()}

    def pct():
        cur = now()
        di, dk, du = (c - last for c, last in zip(cur, state["last"]))
        state["last"] = cur
        total = dk + du  # kernel time includes idle
        return round(100.0 * (total - di) / total, 1) if total else 0.0
    return pct


# --------------------------------------------------------------------------- worker (inside FoamCADCmd)

class _Recorder:
    """Times top-level Facade.execute calls; survives a check that reloads foamcad."""

    def __init__(self):
        self.rep = 0
        self.cpu = 0.0
        self.samples = {}    # op -> [[ms, rep]]
        self.attempts = {}   # op -> [message]
        self._depth = 0

    def install(self):
        import importlib
        dispatch = importlib.import_module("foamcad.facade.dispatch")
        self._patch(dispatch)
        if not getattr(sys, "_census_finder", False):
            sys._census_finder = True
            sys.meta_path.insert(0, _ReloadPatcher(self))

    def _patch(self, dispatch):
        cls = dispatch.Facade
        if getattr(cls.execute, "_census", False):
            return
        real, rec = cls.execute, self

        def timed(self, command):
            top = rec._depth == 0
            rec._depth += 1
            t0 = time.perf_counter()
            try:
                result = real(self, command)
            finally:
                rec._depth -= 1
            ms = (time.perf_counter() - t0) * 1000.0
            if top:
                status = getattr(getattr(result, "status", None), "value", str(getattr(result, "status", "")))
                if status == "COMMITTED":
                    rec.samples.setdefault(command.command_id, []).append([round(ms, 4), rec.rep])
                else:
                    rec.attempts.setdefault(command.command_id, []).append(
                        f"{status}: {(getattr(result, 'message', '') or '')[:160]}")
            return result
        timed._census = True
        cls.execute = timed


class _ReloadPatcher:
    """Meta-path finder: patches Facade.execute again when a check purges foamcad.* from sys.modules and reimports it."""

    def __init__(self, recorder):
        self.recorder = recorder
        self.busy = False

    def find_spec(self, name, path, target=None):
        if name != "foamcad.facade.dispatch" or self.busy:
            return None
        import importlib.machinery
        self.busy = True
        try:
            spec = importlib.machinery.PathFinder.find_spec(name, path)
        finally:
            self.busy = False
        if spec is None or spec.loader is None:
            return None
        loader, recorder = spec.loader, self.recorder
        original = loader.exec_module

        def exec_module(module):
            original(module)
            recorder._patch(module)
        loader.exec_module = exec_module
        return spec


def _make_env():
    import FoamApp
    from foamcad.facade import Facade
    from foamcad.capability import CapabilityRegistry
    from foamcad.revision import RevisionGraph, OperationJournal
    from foamcad.semantic import RegionTable
    from foamcad.agent.discovery import register_families
    doc = FoamApp.newDocument("census")
    facade = Facade(graph=RevisionGraph(root_actor="agent"), journal=OperationJournal(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), document=doc)
    register_families(facade)
    return doc, facade


def _png(path, width=40, height=20):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    raw = b"".join(b"\x00" + b"\x20\x40\x80" * width for _ in range(height))
    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                           + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return str(path)


def _recipes(scratch):
    from foamcad.agent import examples
    from foamcad.agent.job import JobStep
    from foamcad.agent.codec import OutputRef
    out = {}
    out.update(examples.operation_examples(_png(Path(scratch) / "blueprint.png")))
    for source in ("corpus", "qualification_corpus", "surfacing_corpus", "direct_manipulation_corpus"):
        try:
            for name, steps in getattr(examples, source)().items():
                out[f"{source}:{name}"] = steps
        except Exception as exc:  # noqa: BLE001 - a broken corpus is a reason, not a crash
            out[f"{source}:__error__"] = exc
    # The instant edits PLAN-019 4.1 names (rename, visibility, colour).
    blk = examples.box("Blk", (20, 20, 20))
    out["extra:rename"] = [blk, JobStep("CAD.OBJECT.RENAME", {"object": OutputRef("Blk"), "label": "Renamed"}, step_id="rn")]
    out["extra:visibility"] = [blk, JobStep("CAD.VISIBILITY.SET", {"objects": [OutputRef("Blk")], "visible": False}, step_id="vis")]
    out["extra:appearance"] = [blk, JobStep("CAD.APPEARANCE.SET", {"objects": [OutputRef("Blk")], "color": "#cc3333"}, step_id="app")]
    blk2 = examples.box("Blk2", (20, 20, 20))
    scr = Path(scratch)
    ref = OutputRef("Blk")

    def one(name, op, **params):
        out["extra:" + name] = [blk, JobStep(op, params, step_id="x")]
    one("component", "CAD.COMPONENT.CREATE", label="Comp")
    for ext, op in (("obj", "DOC.EXPORT.OBJ"), ("ply", "DOC.EXPORT.PLY"), ("3mf", "DOC.EXPORT.3MF")):
        one("export_" + ext, op, path=str(scr / ("x." + ext)), overwrite=True)
    one("save", "DOC.SAVE", overwrite=True)
    one("simplify", "PREP.SIMPLIFY", target=ref)
    one("remove_extra_edges", "PREP.REMOVE_EXTRA_EDGES", target=ref)
    one("fix_inexact_edges", "PREP.FIX_INEXACT_EDGES", target=ref)
    out["extra:clearance"] = [blk, blk2, JobStep("CAD.CLEARANCE", {"targets": [ref, OutputRef("Blk2")]}, step_id="x")]
    return out


def _write(path, payload):
    Path(path).write_text(json.dumps(payload), encoding="utf-8")


def _worker_recipes(reps, only, out):
    import FoamApp
    from foamcad.agent.job import JobManager
    rec, cpu_pct = _Recorder(), _sys_cpu_sampler()
    rec.install()
    recipes = _recipes(tempfile.mkdtemp(prefix="census-"))
    log, rep_cpu = {}, {}
    for name, steps in recipes.items():
        if only and not any(o in name for o in only):
            continue
        if isinstance(steps, Exception):
            log[name] = f"corpus unavailable: {steps!r}"
            continue
        ok, err = 0, ""
        for rep in range(reps + 1):  # rep 0 is the warm-up
            rec.rep, doc = rep, None
            try:
                doc, facade = _make_env()
                cpu_pct()
                result = JobManager(facade).run(steps, job_id=f"census-{rep}")
                rep_cpu.setdefault(name, []).append(cpu_pct())
                ok += int(result.ok)
                if not result.ok:
                    err = next((f"{s.command_id}: {s.message[:160]}" for s in result.steps if s.status != "committed"
                                and not s.committed), "job failed")
            except Exception as exc:  # noqa: BLE001
                err = f"{type(exc).__name__}: {str(exc)[:160]}"
            finally:
                if doc is not None:
                    try:
                        FoamApp.closeDocument(doc.Name)
                    except Exception:  # noqa: BLE001
                        pass
        log[name] = {"ok_runs": ok, "of": reps + 1, "error": err, "mean_sys_cpu_pct": round(sum(rep_cpu.get(name, [0])) / max(1, len(rep_cpu.get(name, []))), 1)}
        print(f"[census] {name}: {ok}/{reps + 1} {err}", flush=True)
    doc, facade = _make_env()
    registered = sorted(facade._handlers)
    FoamApp.closeDocument(doc.Name)
    mean_cpu = sum(v["mean_sys_cpu_pct"] for v in log.values() if isinstance(v, dict)) / max(1, len(log))
    _write(out, {"source": "recipes", "samples": rec.samples, "attempts": rec.attempts, "log": log,
                 "registered": registered, "sys_cpu_pct": round(mean_cpu, 1)})


def _worker_harvest(target, reps, budget, need, out):
    import FoamApp
    import runpy
    target = Path(target).resolve()
    stem = target.stem
    rec, cpu_pct = _Recorder(), _sys_cpu_sampler()
    sys.path.insert(0, str(target.parent))
    source = target.read_text(encoding="utf-8", errors="replace")
    out_vars = set(re.findall(r"FOAMCAD_[A-Z0-9_]*_OUT\b", source))
    started, durations, errors, cpus = time.time(), [], [], []

    def payload():
        return {"source": "check:" + stem, "samples": rec.samples, "attempts": rec.attempts, "reps_run": len(durations),
                "rep_seconds": durations, "errors": errors[:5], "sys_cpu_pct": round(sum(cpus) / max(1, len(cpus)), 1)}

    for rep in range(reps + 1):  # rep 0 is the warm-up
        rec.rep = rep
        work = tempfile.mkdtemp(prefix="census-check-")
        for name in out_vars:
            os.environ[name] = work
        os.environ["FOAMCAD_CHECK_OUTPUT"] = work
        sys.argv[:] = [str(target), work]
        before = set(FoamApp.listDocuments())
        rec.install()
        cpu_pct()
        t0 = time.time()
        try:
            with open(os.devnull, "w") as sink:  # the checks are chatty; we only need their timings
                real_stdout, sys.stdout = sys.stdout, sink
                try:
                    runpy.run_path(str(target), run_name=stem)
                finally:
                    sys.stdout = real_stdout
        except SystemExit:
            pass
        except BaseException as exc:  # noqa: BLE001 - a check that dies still gave us its timings so far
            errors.append(f"rep {rep}: {type(exc).__name__}: {str(exc)[:200]}")
        durations.append(round(time.time() - t0, 2))
        cpus.append(cpu_pct())
        for name in set(FoamApp.listDocuments()) - before:
            try:
                FoamApp.closeDocument(name)
            except Exception:  # noqa: BLE001
                pass
        _write(out, payload())  # incremental: a driver timeout keeps what was measured
        seen = [op for op in rec.samples if op in need]
        warm = {op: sum(1 for _ms, r in rec.samples[op] if r > 0) for op in seen}
        if rep >= 1 and all(count >= MIN_N for count in warm.values()):
            break
        if time.time() - started + max(durations) > budget:
            break
    print(f"[census] check {stem}: {len(durations)} rep(s), {len(rec.samples)} ops, errors={len(errors)}", flush=True)


def _run_worker():
    mode = os.environ["FOAMCAD_CENSUS_MODE"]
    out = os.environ["FOAMCAD_CENSUS_WORKER_OUT"]
    reps = int(os.environ.get("FOAMCAD_CENSUS_REPS", MIN_N))
    try:
        if mode == "recipes":
            _worker_recipes(reps, [o for o in os.environ.get("FOAMCAD_CENSUS_ONLY", "").split(",") if o], out)
        else:
            _worker_harvest(os.environ["FOAMCAD_CENSUS_TARGET"], reps, float(os.environ.get("FOAMCAD_CENSUS_BUDGET", 150)),
                            set(filter(None, os.environ.get("FOAMCAD_CENSUS_NEED", "").split(","))), out)
    except BaseException as exc:  # noqa: BLE001
        print(f"[census] worker {mode} failed: {type(exc).__name__}: {exc}", flush=True)


# --------------------------------------------------------------------------- driver (plain CPython)

def _aggregate(pools, registered):
    """pools: op -> list of (ms, rep, sys_cpu, source). Returns (ops, unmeasured-without-reasons)."""
    ops, short = {}, {}
    for op in registered:
        rows = pools.get(op, [])
        warm = [r for r in rows if r[1] > 0]
        use, cold = (warm, False) if len(warm) >= MIN_N else (rows, True)
        values = sorted(r[0] for r in use)
        if not values:
            continue
        entry = {"p50_ms": round(_percentile(values, .5), 3), "p99_ms": round(_percentile(values, .99), 3),
                 "max_ms": round(values[-1], 3), "n": len(values),
                 "sys_cpu_pct": round(sum(r[2] for r in use) / len(use), 1),
                 "sources": sorted({r[3] for r in use})[:6], "includes_cold": cold}
        entry["instant"] = len(values) >= MIN_N and entry["p99_ms"] <= INSTANT_MS
        if op in INSTANT_OVERRIDES:
            entry["instant"], entry["instant_override"] = INSTANT_OVERRIDES[op]
        if len(values) < MIN_N:
            entry["partial"] = True
            short[op] = len(values)
        ops[op] = entry
    return ops, short


def _find_cmd():
    cmd = _MODULE.parents[2] / "build" / "release" / "bin" / "FoamCADCmd.exe"
    if not cmd.is_file():
        raise SystemExit(f"FoamCADCmd.exe not found at {cmd}")
    return cmd


def _launch(cmd, env_extra, timeout, log_path):
    env = dict(os.environ, **env_extra)
    t0 = time.time()
    with open(log_path, "w", encoding="utf-8", errors="replace") as log:
        proc = subprocess.Popen([str(cmd), str(Path(__file__).resolve())], env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            proc.wait(timeout=timeout)
            return "ok" if proc.returncode == 0 else f"exit {proc.returncode}", time.time() - t0
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            return "timeout", time.time() - t0


def _driver(argv):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reps", type=int, default=MIN_N, help="timed repetitions per recipe/check (after one warm-up)")
    parser.add_argument("--budget", type=float, default=300, help="soft seconds per check (no further repetition past it)")
    parser.add_argument("--timeout", type=float, default=1800, help="hard seconds per FoamCADCmd run")
    parser.add_argument("--out", type=Path, default=_MODULE / "Resources" / "instant-ops.json")
    parser.add_argument("--raw", type=Path, help="write per-source logs here")
    parser.add_argument("--work", type=Path, default=Path(tempfile.mkdtemp(prefix="census-work-")))
    parser.add_argument("--only", default="", help="comma list of check stems (default: all HARVEST_CHECKS)")
    parser.add_argument("--no-checks", action="store_true", help="recipes only")
    parser.add_argument("--reuse", type=Path, help="absorb the per-source samples of an earlier --work dir first, "
                        "skipping the standard recipes; --only then re-runs just those checks, --extras the extra recipes")
    parser.add_argument("--extras", action="store_true", help="run only the 'extra:' recipes (with --reuse)")
    args = parser.parse_args(argv)
    cmd = _find_cmd()
    args.work.mkdir(parents=True, exist_ok=True)
    t_start = time.time()
    pools, attempts, sources, registered = {}, {}, {}, []

    def absorb(path, tag):
        if not Path(path).is_file():
            return None
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        for op, rows in data.get("samples", {}).items():
            pools.setdefault(op, []).extend((ms, rep, data.get("sys_cpu_pct", 0.0), tag) for ms, rep in rows)
        for op, msgs in data.get("attempts", {}).items():
            attempts.setdefault(op, []).extend(msgs[:2])
        return data

    rerun = set(filter(None, args.only.split(","))) | ({"extras"} if args.extras else set())
    if args.reuse:
        for f in sorted(args.reuse.glob("*.json")):
            tag = f.stem
            if tag in rerun:
                continue
            data = absorb(f, tag)
            if tag == "recipes" and data:
                registered = data["registered"]
            sources[tag] = {"status": "reused from " + str(args.reuse)}
        if args.extras:
            out = args.work / "extras.json"
            print("[census] extra recipes ...", flush=True)
            status, secs = _launch(cmd, {"FOAMCAD_CENSUS_MODE": "recipes", "FOAMCAD_CENSUS_WORKER_OUT": str(out),
                                         "FOAMCAD_CENSUS_REPS": str(args.reps), "FOAMCAD_CENSUS_ONLY": "extra:"},
                                   args.timeout, args.work / "extras.log")
            data = absorb(out, "extras")
            sources["extras"] = {"status": status, "seconds": round(secs, 1), "log": data.get("log") if data else None}
    else:
        print("[census] recipes ...", flush=True)
        out = args.work / "recipes.json"
        status, secs = _launch(cmd, {"FOAMCAD_CENSUS_MODE": "recipes", "FOAMCAD_CENSUS_WORKER_OUT": str(out),
                                     "FOAMCAD_CENSUS_REPS": str(args.reps)}, args.timeout, args.work / "recipes.log")
        data = absorb(out, "recipes")
        sources["recipes"] = {"status": status, "seconds": round(secs, 1), "log": data.get("log") if data else None}
        registered = data["registered"] if data else []
    if not registered:
        raise SystemExit("no registered-operation list (recipes worker failed?); see " + str(args.work / "recipes.log"))

    if not args.no_checks and not (args.reuse and not args.only):
        stems = [s for s in (args.only.split(",") if args.only else HARVEST_CHECKS) if s]
        for stem in stems:
            target = cmd.parents[1] / "Mod" / "FoamCAD" / "Test" / (stem + ".py")  # the build tree is what runs
            if not target.is_file():
                target = _MODULE / "Test" / (stem + ".py")
            if not target.is_file():
                sources[stem] = {"status": "missing"}
                continue
            text = target.read_text(encoding="utf-8", errors="replace")
            _, short = _aggregate(pools, registered)
            need = {op for op in registered if (op not in pools or op in short or
                                                 sum(1 for r in pools[op] if r[1] > 0) < MIN_N)
                    and (f'"{op}"' in text or f"'{op}'" in text)}
            if not need:
                sources[stem] = {"status": "skipped (nothing still needed)"}
                continue
            out = args.work / f"{stem}.json"
            print(f"[census] check {stem} (needs {len(need)} ops) ...", flush=True)
            status, secs = _launch(cmd, {"FOAMCAD_CENSUS_MODE": "harvest", "FOAMCAD_CENSUS_WORKER_OUT": str(out),
                                         "FOAMCAD_CENSUS_TARGET": str(target), "FOAMCAD_CENSUS_REPS": str(args.reps),
                                         "FOAMCAD_CENSUS_BUDGET": str(CHECK_BUDGET.get(stem, args.budget)),
                                         "FOAMCAD_CENSUS_NEED": ",".join(sorted(need))}, args.timeout,
                                   args.work / f"{stem}.log")
            data = absorb(out, stem)
            sources[stem] = {"status": status, "seconds": round(secs, 1),
                             "reps_run": data.get("reps_run") if data else None,
                             "errors": data.get("errors") if data else None,
                             "ops_sampled": len(data.get("samples", {})) if data else 0}
            print(f"[census]   -> {sources[stem]}", flush=True)

    ops, short = _aggregate(pools, registered)
    unmeasured = {}
    for op in registered:
        if op in short:
            unmeasured[op] = f"only {short[op]} committed sample(s) (< {MIN_N}) from the recipes and checks available"
        elif op not in ops:
            tried = attempts.get(op)
            unmeasured[op] = (f"driven by a recipe or check but never committed: {tried[0]}" if tried else
                              "no recipe or headless check in the corpora builds valid parameters for it")
    payload = {"meta": {"instant_ms": INSTANT_MS, "near_miss_ms": list(NEAR_MISS_MS), "min_n": MIN_N, "reps": args.reps,
                        "generated": time.strftime("%Y-%m-%d %H:%M:%S"), "registered": len(registered),
                        "measured": sum(1 for o in ops.values() if not o.get("partial")),
                        "instant": sum(1 for o in ops.values() if o["instant"]),
                        "seconds": round(time.time() - t_start, 1)},
               "ops": dict(sorted(ops.items())), "unmeasured": dict(sorted(unmeasured.items()))}
    args.out.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    if args.raw:
        args.raw.write_text(json.dumps({"sources": sources, "failed_attempts": attempts}, indent=1), encoding="utf-8")
    print(f"[census] registered={len(registered)} measured={payload['meta']['measured']} "
          f"unmeasured={len(unmeasured)} instant={payload['meta']['instant']} -> {args.out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(_driver(sys.argv[1:]))
elif os.environ.get("FOAMCAD_CENSUS_MODE"):
    # FoamCADCmd runs a script as a module named after the file: call the worker here.
    _run_worker()
