# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P6-HIST H4/H5: parallel recompute of independent bodies, parity and scaling.

Run: FoamCADCmd.exe Test/par_recompute_scaling_check.py     (module name, not __main__; headless, no GUI)
Env: PAR_SRC (module root, default this tree), PAR_OUT (json), PAR_WORKERS (max workers, default 8),
     PAR_BODIES (strong-scaling body count, default 16), PAR_HOLES (holes per side of each body's tool, default 16),
     PAR_REPS (timed repetitions, default 3).

Fixture: a Spreadsheet `Params` drives the box length of N bodies, each Box + a tool of HOLES x HOLES cylinders
(a Part::Feature compound) + Part::Cut. Editing one cell touches the sheet; the sheet is a hub (the prefix, serial), the
N bodies are independent branches. Worker processes are real `FoamCADCmd` replicas on a directory spool, each with its
OCCT pool capped to 1 thread, so the numbers show process parallelism, not OCCT internal threads.

Checks: parity of every body against a serial recompute of an identically built document (volume 1e-9 relative, face and
edge counts, element names; and in the same document the full element maps with hasher ids read as text and the
geometry of every face, edge and vertex by index, BUG-4511), the fallback path (a replica that needs a snapshot), and
scaling (weak: K bodies on K workers against one body, the K=4 gate against one body computed K at once by the
workers, BUG-4635; strong: N bodies on 1..K workers).
"""
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time

import FoamApp
import Part

SRC = os.environ.get("PAR_SRC", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _name in tuple(sys.modules):
    # BUG-2240: only a foamcad from another root is dropped; par_merge_profile_check's timers wrap the SRC one
    _file = getattr(sys.modules[_name], "__file__", None) or ""
    if (_name == "foamcad" or _name.startswith("foamcad.")) and not os.path.normcase(
            os.path.abspath(_file)).startswith(os.path.normcase(os.path.abspath(SRC)) + os.sep):
        del sys.modules[_name]
sys.path.insert(0, SRC)
from foamcad.cad.occt_threads import cap_occt_threads  # noqa: E402
from foamcad.replica import digest, par_recompute, spool  # noqa: E402
from foamcad.replica.changeset_api import FoamAppApi  # noqa: E402
from foamcad.replica.master import ReplicaMaster  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _native import (contention_verdict, cpu_snapshot, free_cores_verdict, other_busy_cpus,  # noqa: E402
                     physical_cores, reference_detail)  # BUG-2390, BUG-2240/2266, BUG-4137, BUG-4451, BUG-4493

OUT = os.environ.get("PAR_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-par_recompute_scaling_check-scaling.json"))
KMAX = int(os.environ.get("PAR_WORKERS", "8"))
STRONG_N = int(os.environ.get("PAR_BODIES", "16"))
HOLES = int(os.environ.get("PAR_HOLES", "16"))
REPS = int(os.environ.get("PAR_REPS", "3"))
SIDE = HOLES * 10 + 10
# BUG-2391: the workers run the same build as this process (run_checks starts it from FOAMCAD_BUILD_DIR), not a
# fixed build/release that may be another build or one being rebuilt.
EXE = os.environ.get("PAR_EXE") or os.path.join(FoamApp.getHomePath(), "bin", "FoamCADCmd.exe")
ENTRY = os.path.join(SRC, "Test", "par_recompute_worker_entry.py")

passed = failed = 0
result = {"holes": HOLES, "side": SIDE, "kmax": KMAX, "cpu_count": os.cpu_count(), "parity": [], "weak": [], "strong": [],
          "notes": []}


def check(label, ok, detail=""):
    global passed, failed
    passed += int(bool(ok))
    failed += int(not ok)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)


def timing_gate(label, measured, bar, windows, loads):
    """A parallel timing gate at its frozen *bar*, judged only when the timed windows had their cores.

    BUG-2240/2266: *windows* are (other processes' busy logical CPUs, processes needed) per timed run. When other
    load left fewer free cores than a run needed, the time says nothing about the product: SKIP, with the reason.
    BUG-4137: free cores are not enough (SMT siblings of busy cores, the all-core clock), so *loads* are
    `reference_load` readings taken right before and after the timed runs; past CONTENTION_LIMIT it is a SKIP too.
    BUG-4451: unless other processes were quiet during those readings: then the slowdown is the machine's own
    (all-core clock, SMT) and the gate is judged at the same bar."""
    reasons = []
    ratios, others = reference_readings(loads)
    judged, reason = contention_verdict(ratios, others=others)  # BUG-4473: by keyword; the 2nd positional is `limit`
    reasons.append(reason)
    if not judged:
        result.setdefault("skipped", []).append({"gate": label, "reason": reason, "loads": loads})
        print("[SKIP] %s -- %.2fx not judged: %s" % (label, measured, reason), flush=True)
        return
    for needed in sorted({need for _busy, need in windows}):
        judged, reason = free_cores_verdict([busy for busy, need in windows if need == needed], needed)
        reasons.append(reason)
        if not judged:
            result.setdefault("skipped", []).append({"gate": label, "reason": reason})
            print("[SKIP] %s -- %.2fx not judged: %s" % (label, measured, reason), flush=True)
            return
    check(label, measured <= bar, "%.2fx (%s)" % (measured, "; ".join(reasons)))


def reference_load(count):
    """BUG-4137: how many times slower the reference workload runs in *count* concurrent FoamCADCmd processes than
    alone, now, with the CPU other processes took meanwhile (`reference_detail`; None when it cannot be timed).
    The product takes no part in it."""
    workdir = tempfile.mkdtemp(prefix="reference-", dir=root)
    try:
        return reference_detail(EXE, count, workdir)
    except Exception as exc:  # noqa: BLE001 - "could not be timed" makes the gate a SKIP
        result["notes"].append("reference load with %d processes not timed: %r" % (count, exc))
        return None


def reference_readings(loads):
    """(ratios, other processes' busy logical CPUs) of `reference_load` readings, for `contention_verdict`."""
    ratios = [None if load is None else load["ratio"] for load in loads]
    others = [None if load is None or None in load["other_cpus"] else max(load["other_cpus"]) for load in loads]
    return ratios, others


def windowed(windows, needed, processes, fn):
    """Run *fn* and record the CPU other processes took meanwhile (BUG-2240/2266)."""
    before = cpu_snapshot(processes)
    value = fn()
    windows.append((other_busy_cpus(before, cpu_snapshot(processes)), needed))
    return value


# -- fixture ---------------------------------------------------------------------------------------------------------
def build(name, n):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 0
    sheet = doc.addObject("Spreadsheet::Sheet", "Params")
    sheet.set("A1", str(SIDE))
    sheet.setAlias("A1", "w")
    doc.recompute()
    grid = [Part.makeCylinder(3, 40, FoamApp.Vector(10 + 10 * i, 10 + 10 * j, -10))
            for i in range(HOLES) for j in range(HOLES)]
    tool_shape = Part.makeCompound(grid)
    for i in range(n):
        offset = FoamApp.Vector(i * (SIDE + 30), 0, 0)
        box = doc.addObject("Part::Box", "Box%02d" % i)
        box.setExpression("Length", "Params.w + %d" % (i % 3))
        box.Width, box.Height = SIDE, 20
        box.Placement.Base = offset
        tool = doc.addObject("Part::Feature", "Tool%02d" % i)
        tool.Shape = tool_shape.copy()
        tool.Placement.Base = offset
        cut = doc.addObject("Part::Cut", "Cut%02d" % i)
        cut.Base, cut.Tool = box, tool
    doc.recompute()
    return doc


def edit(doc, rep):
    doc.getObject("Params").set("A1", str(SIDE + 7 * (rep + 1)))


_HASHER_ID = re.compile(r"G\d*#[0-9a-f]*")        # StringHasher id of a mapped name ("G2#85")
_DISAMBIGUATOR = re.compile(r":[0-9a-z]+(?=,[VEF])")  # trailing ":a" / ":10" that numbers names with equal text


def signature(doc):
    out = {}
    for obj in doc.Objects:
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull() or obj.TypeId == "Spreadsheet::Sheet":
            continue
        try:
            names = sorted(_DISAMBIGUATOR.sub(":*", _HASHER_ID.sub("G#", key)) for key in shape.ElementMap.keys())
        except Exception:  # noqa: BLE001
            names = []
        out[obj.Name] = {"volume": shape.Volume, "faces": len(shape.Faces), "edges": len(shape.Edges),
                         "names": names, "state": list(obj.State)}
    return out


def compare(a, b, names=True):
    """Differences between two signatures (empty = parity)."""
    problems = []
    if set(a) != set(b):
        problems.append("objects differ: %s" % sorted(set(a) ^ set(b))[:5])
    for name in sorted(set(a) & set(b)):
        x, y = a[name], b[name]
        scale = max(abs(x["volume"]), abs(y["volume"]), 1e-12)
        if abs(x["volume"] - y["volume"]) / scale > 1e-9:
            problems.append("%s volume %r vs %r" % (name, x["volume"], y["volume"]))
        for key in ("faces", "edges") + (("names",) if names else ()):
            if x[key] != y[key]:
                extra = ""
                if key == "names":
                    extra = " only serial %s only parallel %s (%d vs %d)" % (
                        sorted(set(x[key]) - set(y[key]))[:2], sorted(set(y[key]) - set(x[key]))[:2], len(x[key]), len(y[key]))
                problems.append("%s %s differ%s" % (name, key, extra))
        if "Touched" in x["state"] or "Touched" in y["state"] or "Invalid" in x["state"] + y["state"]:
            problems.append("%s state %s vs %s" % (name, x["state"], y["state"]))
    return problems


_STRING_ID = re.compile(r"#([0-9a-f]+)")   # a StringHasher id inside a mapped name ("#85")
# The length of the postfix a tag closes (";:Hcc:b,V"): it counts the printed digits of the ids in that postfix.
_TAG_POSTFIX_LENGTH = re.compile(r"(;:H-?[0-9a-f]*):[0-9a-f]+(?=,)")


def naming_signature(doc):
    """BUG-4511: per shape, the full element map (every mapped name, with each StringHasher id replaced by the text
    it stands for, and the element it names) and the geometry of every face, edge and vertex by index. The replica's
    hasher numbers its strings in its own order, so ids are compared by their text, and the postfix lengths the tags
    record (which count the id digits) are not compared; every other character of every name is."""
    out = {}
    for obj in doc.Objects:
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull() or obj.TypeId == "Spreadsheet::Sheet":
            continue
        table = dict(shape.Hasher.Table) if shape.Hasher is not None else {}

        def text(name, depth=0, table=table):
            def sub(match):
                value = table.get(int(match.group(1), 16))
                return match.group(0) if value is None or depth > 8 else "{%s}" % text(value, depth + 1)
            return _STRING_ID.sub(sub, _TAG_POSTFIX_LENGTH.sub(r"\1:*", name))

        out[obj.Name] = {
            "map": sorted((text(mapped), indexed) for mapped, indexed in shape.ElementMap.items()),
            "faces": [(f.Area,) + tuple(f.CenterOfMass) for f in shape.Faces],
            "edges": [(e.Length,) + tuple(e.CenterOfMass) for e in shape.Edges],
            "vertexes": [(v.X, v.Y, v.Z) for v in shape.Vertexes]}
    return out


def compare_naming(serial, parallel):
    """Differences between two naming signatures (empty = the same names, naming the same elements)."""
    problems = []
    for name in sorted(set(serial) | set(parallel)):
        if name not in serial or name not in parallel:
            problems.append("%s only in the %s result" % (name, "serial" if name in serial else "parallel"))
            continue
        x, y = serial[name], parallel[name]
        if x["map"] != y["map"]:
            sx, sy = set(x["map"]), set(y["map"])
            problems.append("%s element map differs: only serial %s only parallel %s (%d vs %d items)" % (
                name, sorted(sx - sy)[:1], sorted(sy - sx)[:1], len(x["map"]), len(y["map"])))
        for key in ("faces", "edges", "vertexes"):
            a, b = x[key], y[key]
            close = len(a) == len(b) and all(
                abs(u - v) <= 1e-9 * max(1.0, abs(u), abs(v)) for p, q in zip(a, b) for u, v in zip(p, q))
            if not close:
                problems.append("%s %s differ by index (%d vs %d)" % (name, key, len(a), len(b)))
    return problems


# -- workers ---------------------------------------------------------------------------------------------------------
class Pool:
    def __init__(self, count, root):
        self.procs, self.transports, self.names = [], {}, []
        env = dict(os.environ, FOAMCAD_OFFLOAD_OCCT_THREADS="1", PAR_SRC=SRC)
        for i in range(count):
            slot = os.path.join(root, "w%d" % i)
            os.makedirs(os.path.join(slot, "tmp"))
            self.procs.append(subprocess.Popen([EXE, ENTRY], cwd=slot, env=env, stdout=subprocess.DEVNULL,
                                               stderr=open(os.path.join(slot, "err.txt"), "wb")))
            self.names.append("w%d" % i)
            self.transports["w%d" % i] = spool.SpoolTransport(os.path.join(slot, "tmp"), timeout=300.0, shared=True)
        deadline = time.monotonic() + 180
        for i in range(count):
            ready = os.path.join(root, "w%d" % i, "tmp", "ready")
            while not os.path.exists(ready):
                if time.monotonic() > deadline or self.procs[i].poll() is not None:
                    raise RuntimeError("worker w%d did not start (see err.txt in %s)" % (i, os.path.join(root, "w%d" % i)))
                time.sleep(0.05)

    def close(self):
        for t in self.transports.values():
            try:
                t.shutdown()
            except Exception:  # noqa: BLE001
                pass
        for p in self.procs:
            try:
                p.wait(timeout=30)
            except Exception:  # noqa: BLE001 - our own child; nothing else is touched
                p.terminate()


def attach(doc, pool, k):
    master = ReplicaMaster(doc, FoamAppApi(FoamApp), verify=False)
    for name in pool.names[:k]:
        master.attach(name, pool.transports[name])
    return master


def serial_time(doc, rep):
    edit(doc, rep)
    t = time.perf_counter()
    count = doc.recompute()
    return time.perf_counter() - t, count


def one_body_runs(windows):
    """BUG-2240: REPS timed one-body serial runs after an untimed one, for the baseline of the K=4 gate taken next to
    the K=4 runs. The first one-body runs of a fresh process on a cold machine are not that baseline: on idle ERE-3
    they read 0.477, 0.545, 0.711 s (rising as the clock boost is spent) against 0.665 s for the same body in the
    weak K=1 runs a minute later: the K=4 runs were divided by a median 1.22x faster than the body beside them."""
    serial_time(one, 0)
    return [windowed(windows, 1, (), lambda r=r: serial_time(one, r)[0]) for r in range(1, REPS + 1)]


def hostable_k(ks, cores):
    """BUG-4493: the largest K of *ks* (4 or more) whose K workers and this process fit on *cores* physical cores with
    two left for the rest of the machine (desktop, owner load); None when none does. K=8 needs 11: on an 8-core
    machine its gate could only ever SKIP (9 needed while the owner keeps 1-2 cores busy), so the top gate is at K=4."""
    fit = [k for k in ks if k >= 4 and cores and k + 1 + 2 <= cores]
    return fit[-1] if fit else None


def parallel_time(doc, master, slots, rep):
    edit(doc, rep)
    t = time.perf_counter()
    res = par_recompute.recompute_parallel(doc, master, slots)
    return time.perf_counter() - t, res


# -- run -------------------------------------------------------------------------------------------------------------
root = tempfile.mkdtemp(prefix="par-recompute-")
pool = Pool(KMAX, root)
try:
    # 0. unit of work: one body, serial, OCCT capped to 1 thread like the workers
    cap_occt_threads(1)
    one = build("OneBody", 1)
    one_windows = []
    serial_one = [windowed(one_windows, 1, (), lambda r=r: serial_time(one, r)[0]) for r in range(REPS)]
    t1 = statistics.median(serial_one)
    result["one_body_serial_s"] = serial_one
    print("one body, serial, 1 OCCT thread: %s s" % [round(x, 3) for x in serial_one], flush=True)

    # 1. parity on the strong-scaling size, with the largest worker count
    ref, par = build("ParityRef", STRONG_N), build("ParityPar", STRONG_N)
    master = attach(par, pool, KMAX)
    for rep in range(2):
        s_time, _ = serial_time(ref, rep)
        p_time, res = parallel_time(par, master, pool.names[:KMAX], rep)
        sig_par = signature(par)
        problems = compare(signature(ref), sig_par, names=False)   # a second document: geometry only
        check("parity rep %d: %d bodies on %d workers equal the serial recompute (volume, faces, edges)" % (
            rep, STRONG_N, KMAX), not problems, "; ".join(problems[:4]))
        # Mapped element names embed document-specific tags and hasher positions, so they are compared the way the
        # replica protocol does (P2 canon: normalised element-map text hashed with the shape signature) and in the
        # SAME document: touch everything and recompute serially there.
        naming_par = naming_signature(par)   # BUG-4511: before the serial recompute replaces the shapes
        canon_par = digest.document_digests(par)
        for obj in par.Objects:
            obj.touch()
        par.recompute()
        canon_ser = digest.document_digests(par)
        differing = digest.differing(canon_par, canon_ser)
        raw = compare(sig_par, signature(par))
        check("parity rep %d: volume, faces, edges and element names equal a serial recompute in the same document"
              % rep, not raw, "; ".join(raw[:3]))
        # The P2 canon digest hashes the element-map text with its StringHasher ids ("#c5"), which a replica allocates
        # in its own order: a different id for the same name. Reported, not gated; the names above ignore the id.
        result.setdefault("canon_digest_differences", []).append({"rep": rep, "objects": len(differing), "of": len(canon_par)})
        naming = compare_naming(naming_signature(par), naming_par)
        check("parity rep %d: every element map (names with hasher ids read as text, and the element each names) "
              "and every face, edge and vertex by index equal a serial recompute in the same document" % rep,
              not naming, "; ".join(naming[:3]))
        problems += raw + naming
        check("parity rep %d: mode parallel, nothing fell back" % rep, res.mode == "parallel" and not res.fallback,
              "mode %s fallback %s" % (res.mode, res.fallback[:2]))
        result["parity"].append({"rep": rep, "problems": problems, "serial_s": s_time, "parallel_s": p_time,
                                 "mode": res.mode, "on_workers": len(res.on_workers), "fallback": res.fallback,
                                 "timings": res.timings, "plan": {"prefix": res.plan.prefix,
                                                                 "components": len(res.plan.parallel)}})
        print("rep %d serial %.3f s parallel %.3f s %s" % (rep, s_time, p_time,
                                                            {k: round(v, 3) for k, v in res.timings.items()}), flush=True)
    check("the prefix is the sheet and each body is its own branch",
          res.plan.prefix == ["Params"] and len(res.plan.parallel) == STRONG_N and not res.plan.serial)
    # a replica the master has to re-snapshot still gives the serial result
    master.replicas[pool.names[0]].acked_seq = None
    _, res = parallel_time(par, master, pool.names[:KMAX], 5)
    serial_time(ref, 5)
    check("a replica that needs a snapshot still gives the serial result",
          not compare(signature(ref), signature(par), names=False), "fallback %s" % (res.fallback[:1],))
    FoamApp.closeDocument(ref.Name)
    FoamApp.closeDocument(par.Name)

    # 2. weak scaling: K bodies on K workers against one body
    near_windows = []
    for k in [x for x in (1, 2, 4, 8, 16) if x <= KMAX]:
        doc = build("Weak%d" % k, k)
        master = attach(doc, pool, k)
        times, windows, bodies = [], [], []
        loads = [reference_load(k)] if k == 4 else []
        near = one_body_runs(near_windows) if k == 4 else []   # BUG-2240: the baseline just before the K=4 runs ...
        for rep in range(REPS + 1):
            if rep:  # the first run warms the replicas
                dt, res = windowed(windows, k + 1, pool.procs[:k], lambda rep=rep: parallel_time(doc, master, pool.names[:k], rep))
                times.append(dt)
                bodies += [w["recompute_s"] for w in res.workers if "recompute_s" in w]   # BUG-4635
            else:
                dt, res = parallel_time(doc, master, pool.names[:k], rep)
        if k == 4:
            for slot in pool.names[:k]:   # ... and just after them, once the replicas took the last settle
                par_recompute.resolve_pending(master, slot)
            near += one_body_runs(near_windows)
            loads.append(reference_load(k))
        tk = statistics.median(times)
        base = statistics.median(near) if near else t1
        row = {"k": k, "windows": windows, "loads": loads, "bodies": k, "parallel_s": times, "median_s": tk, "ratio_to_one_body": tk / base,
               "mode": res.mode, "one_body_s": base, "one_body_near_s": near, "ratio_to_first_one_body": tk / t1,
               "timings": {a: round(b, 4) for a, b in res.timings.items()}}
        if bodies:
            # BUG-4635: one body as the workers computed it, K at once (the machine's all-core clock and shared cache)
            row.update(worker_body_s=[round(x, 4) for x in bodies], worker_body_median_s=statistics.median(bodies),
                       ratio_to_concurrent_body=tk / statistics.median(bodies))
        result["weak"].append(row)
        ratios, others = reference_readings(loads)
        print("weak K=%d: %.3f s, %.2fx one body (%.3f s%s) %s; other processes busy on %s logical CPUs; reference "
              "load %s (other processes busy on %s logical CPUs meanwhile)" % (
                  k, tk, tk / base, base, ", timed beside these runs: %s; %.2fx the first one-body runs" % (
                      [round(x, 3) for x in near], tk / t1) if near else "", row["timings"], [None if b is None else round(b, 1) for b, _n in windows],
                  [None if x is None else round(x, 2) for x in ratios],
                  [None if x is None else round(x, 1) for x in others]), flush=True)
        if bodies:
            print("weak K=%d: one body on a worker, %d at once: median %.3f s (%.3f-%.3f); %.2fx that" % (
                k, k, row["worker_body_median_s"], min(bodies), max(bodies), row["ratio_to_concurrent_body"]),
                flush=True)
        FoamApp.closeDocument(doc.Name)
    row4 = next((r for r in result["weak"] if r["k"] == 4), None)
    if row4:
        # BUG-2390, BUG-2240/2266: the gate was set on a quiet machine; it is judged only when the one-body runs and
        # the 4-worker runs had their cores to themselves.
        # BUG-4635/4700: against one body computed at the same concurrency (the workers' own recompute time in these
        # runs), not the one-body run alone in this process. On idle ERE-3 (2026-12-16) a worker took 0.61-0.92 s for
        # the body that takes 0.47-0.55 s alone, while dispatch, transport, export and merge added 0.05-0.1 s: four
        # processes at once run this CPU at its all-core clock with a shared cache, so the K=4 time over the lone body
        # was 1.70-1.71x with no product overhead to remove. Strong K=1 (16 bodies on one worker) equals the serial
        # recompute, so a worker is not slower by itself. The lone-body ratio is printed above and kept in the json.
        if "ratio_to_concurrent_body" in row4:
            timing_gate("4 independent bodies on 4 workers <= 1.5x one body computed 4 at once",
                        row4["ratio_to_concurrent_body"], 1.5, near_windows + row4.pop("windows"), row4["loads"])
        else:
            timing_gate("4 independent bodies on 4 workers <= 1.5x one body", row4["ratio_to_one_body"], 1.5,
                        near_windows + row4.pop("windows"), row4["loads"])

    # 3. strong scaling: STRONG_N bodies on 1..K workers, against the serial recompute
    ref = build("StrongRef", STRONG_N)
    strong_serial_windows = []
    serial_s = [windowed(strong_serial_windows, 1, (), lambda r=r: serial_time(ref, r)[0]) for r in range(REPS)]
    ts = statistics.median(serial_s)
    result["strong_serial_s"] = serial_s
    doc = build("Strong", STRONG_N)
    strong_ks = [x for x in (1, 2, 4, 8, 16) if x <= KMAX]
    cores = physical_cores()
    top_k = hostable_k(strong_ks, cores)
    gated = sorted({k for k in (4, top_k) if k in strong_ks})   # BUG-4493: K=4 always, and the largest hostable K
    for k in strong_ks:
        master = attach(doc, pool, k)
        times, windows = [], []
        loads = [reference_load(k)] if k in gated else []
        for rep in range(REPS + 1):
            if rep:
                dt, res = windowed(windows, k + 1, pool.procs[:k],
                                   lambda rep=rep: parallel_time(doc, master, pool.names[:k], rep + 10 * k))
                times.append(dt)
            else:
                dt, res = parallel_time(doc, master, pool.names[:k], rep + 10 * k)
        if k in gated:
            loads.append(reference_load(k))
        tk = statistics.median(times)
        speedup = ts / tk
        row = {"k": k, "windows": windows, "loads": loads, "bodies": STRONG_N, "parallel_s": times, "median_s": tk, "speedup": speedup,
               "efficiency": speedup / min(k, STRONG_N), "mode": res.mode,
               "timings": {a: round(b, 4) for a, b in res.timings.items()}}
        result["strong"].append(row)
        print("strong K=%d: %.3f s, speedup %.2fx, efficiency %.2f (serial %.3f s)" % (
            k, tk, speedup, row["efficiency"], ts), flush=True)
    for top in [row for row in result["strong"] if row["k"] in gated]:
        # BUG-2390: efficiency is a time ratio (1 / efficiency is the time over the ideal), judged at the parallel
        # load measured now for the same process count.
        # BUG-2240/2266: 1 / efficiency is the time over the ideal; judged only when the serial runs and the K-worker
        # runs had their cores (the same frozen 0.6 bar).
        # BUG-4493: at K=4 (the merge-profile check's gate, now in this one too) and at the largest K the machine can
        # host, the same frozen bar at each.
        timing_gate("efficiency >= 0.6 x min(K, N) at K=%d (time over ideal <= %.2fx)" % (top["k"], 1 / 0.6),
                    1 / max(top["efficiency"], 1e-9), 1 / 0.6, strong_serial_windows + top["windows"], top["loads"])
    for k in [k for k in strong_ks if k > max(gated, default=0)]:
        note = ("efficiency at K=%d printed, not gated: %d workers + this process + 2 for the machine need %d physical "
                "cores, %s here (BUG-4493)" % (k, k, k + 3, cores))
        result["notes"].append(note)
        print("[NOTE] " + note, flush=True)
finally:
    pool.close()
    result.update({"passed": passed, "failed": failed})
    json.dump(result, open(OUT, "w"), indent=1)
    print("par_recompute_scaling_check: %d passed, %d failed" % (passed, failed), flush=True)

if failed:  # BUG-2390: the exit code carries the verdict too; it returned 0 beside a [FAIL] marker
    sys.exit(1)
