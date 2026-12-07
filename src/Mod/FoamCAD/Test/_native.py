# SPDX-License-Identifier: LGPL-2.1-or-later
"""Decide whether the *native* FoamCAD runtime is present.

``import FoamApp`` succeeding is not the question a native test means to ask.
Several GUI test modules here install a hand-built stub into
``sys.modules['FoamApp']`` so the Gui packages import under plain CPython, and a
stub installed by one module stays there for every module loaded after it in the
same process. Under ``unittest discover`` that is the common case, not the edge
case: alphabetical order loads ``test_document_commands`` -- a stub installer --
before every ``*_native`` module.

A guard written as ``skipIf(FoamCAD is None)`` therefore does not fire, and the
suite runs geometry tests against a namespace with no ``newDocument``, no
``Part`` and no ``Sketcher``. The result is dozens of errors that look like a
broken product and are really one leaked fixture -- the worst kind of instrument
fault, because it is indistinguishable from the thing it is meant to measure.

So ask for the runtime itself. ``getHomePath`` and ``newDocument`` are defined by
the real binary module and by none of the stubs in this directory.
"""
import sys


def native_foamcad():
    """Return the native FoamCAD module, or ``None`` if only a stub is loaded."""
    try:
        import FoamApp
    except ImportError:
        return None
    if not all(hasattr(FoamApp, name) for name in ("getHomePath", "newDocument")):
        return None
    return FoamApp


def native_reason() -> str:
    """Why a native test was skipped, distinguishing absent from stubbed."""
    # BUG-239: the stub is not the cause -- a plain CPython has no native
    # FoamCAD either way -- so the reason says what to do instead.
    if "FoamApp" in sys.modules and native_foamcad() is None:
        return ("requires the native FoamCAD runtime (run under FoamCADCmd); this "
                "CPython process has only a test stub of FoamCAD")
    return "requires the native FoamCAD runtime (run under FoamCADCmd)"


def native_python():
    """A CPython command and environment that import this process's native FoamCAD.

    Under FoamCADCmd ``sys.executable`` is FoamCADCmd.exe, which rejects
    ``-c CODE`` arguments; and a bare CPython finds FoamCAD only with the
    build's bin folder on its path (BUG-239). Both come from the runtime in
    use, not from a fixed ``<repo>/build/release`` layout.
    """
    import os
    from _interpreter import python_interpreter
    foamcad = native_foamcad()
    environment = dict(os.environ)
    if foamcad is not None:
        binary = os.path.join(foamcad.getHomePath(), "bin")
        environment["PYTHONPATH"] = os.pathsep.join(
            [binary] + ([environment["PYTHONPATH"]] if environment.get("PYTHONPATH") else []))
    return python_interpreter(), environment


def use_module_tree(root):
    """Make this process import ``foamcad`` from *root* (a source tree), and prove it (BUG-2359).

    FoamCADCmd has imported some 80 ``foamcad`` modules from the build before a check runs, and a submodule is
    found through its package's ``__path__``: ``sys.path.insert(0, src)`` alone still runs the build's code, and
    deleting only some entries mixes the two trees, so a before/after comparison can compare the build with
    itself. Drop every ``foamcad`` entry, put *root* first, import the package and check where it came from.
    """
    import importlib
    import os
    root = os.path.normcase(os.path.abspath(str(root)))
    for name in [n for n in sys.modules if n == "foamcad" or n.startswith("foamcad.")]:
        del sys.modules[name]  # test-hygiene-ok: a FoamCADCmd check's own process; the unit test patches sys.modules
    sys.path[:] = [root] + [p for p in sys.path if os.path.normcase(os.path.abspath(p or os.curdir)) != root]
    importlib.invalidate_caches()
    package = importlib.import_module("foamcad")
    where = os.path.normcase(os.path.abspath(package.__file__))
    if os.path.commonpath([where, root]) != root:
        raise RuntimeError("foamcad came from %s, not from %s" % (package.__file__, root))
    return package


#: BUG-2240/2266: the reference ratio of `parallel_load` read 1.01x and 1.04x while other lanes' GUI sessions and
#: sweeps were running: it is sampled after the measurement, and it is a ratio of a run in N processes to one in a
#: single process, so load that leaves N free cores reads as no load at all while it still slows the master/worker
#: hand-offs being timed. A parallel timing gate instead reads the CPU time the OTHER processes took during each
#: timed window and is judged only when the cores it needed were really free.
def physical_cores():
    """Physical core count (SMT siblings counted once), or None when Windows cannot say."""
    import ctypes
    try:
        kernel32 = ctypes.WinDLL("kernel32")
        size = ctypes.c_ulong(0)
        kernel32.GetLogicalProcessorInformation(None, ctypes.byref(size))
        buffer = ctypes.create_string_buffer(size.value)
        if not size.value or not kernel32.GetLogicalProcessorInformation(buffer, ctypes.byref(size)):
            return None
    except (AttributeError, OSError):
        return None
    entry = 32 if ctypes.sizeof(ctypes.c_void_p) == 8 else 24  # SYSTEM_LOGICAL_PROCESSOR_INFORMATION
    offset = ctypes.sizeof(ctypes.c_void_p)  # Relationship follows the ULONG_PTR ProcessorMask
    cores = sum(1 for i in range(0, size.value - entry + 1, entry)
                if int.from_bytes(buffer.raw[i + offset:i + offset + 4], "little") == 0)  # RelationProcessorCore
    return cores or None


def cpu_snapshot(processes=()):
    """(all-CPU time, busy time, own busy time) in seconds, or None off Windows.

    All-CPU and busy time are summed over every logical processor (GetSystemTimes); own time is this process plus
    *processes* (``subprocess.Popen`` objects), so the difference of two snapshots separates other processes' load.
    """
    import ctypes
    try:
        kernel32 = ctypes.WinDLL("kernel32")
    except (AttributeError, OSError):
        return None
    idle, kernel, user = ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
    if not kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        return None
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    handles = [kernel32.GetCurrentProcess()] + [int(p._handle) for p in processes if p.poll() is None]
    own = 0
    for handle in handles:
        times = [ctypes.c_ulonglong() for _ in range(4)]
        if not kernel32.GetProcessTimes(ctypes.c_void_p(handle), *[ctypes.byref(t) for t in times]):
            return None
        own += times[2].value + times[3].value
    total = kernel.value + user.value  # kernel time includes idle time
    return total / 1e7, (total - idle.value) / 1e7, own / 1e7


def other_busy_cpus(before, after, logical=None):
    """Logical CPUs other processes kept busy on average between two `cpu_snapshot`s, or None."""
    import os
    if before is None or after is None or after[0] <= before[0]:
        return None
    logical = logical or os.cpu_count() or 1
    other = max(0.0, (after[1] - before[1]) - (after[2] - before[2]))
    return logical * other / (after[0] - before[0])


def free_cores_verdict(busy_samples, needed, cores=None):
    """(judged, reason) for a parallel timing gate that needs *needed* processes on their own cores.

    *busy_samples* are `other_busy_cpus` readings of the timed windows. Other processes busy on B logical CPUs can
    occupy B physical cores at most, so the gate is judged only when every window left
    ``cores - max(B) >= needed`` physical cores free; otherwise it is a SKIP with this reason, never a loosened bar.
    """
    import math
    cores = cores or physical_cores()
    if cores is None:
        return False, "the physical core count cannot be read"
    if not busy_samples or any(b is None for b in busy_samples):
        return False, "the CPU time of other processes cannot be read for every timed window"
    worst = max(busy_samples)
    free = cores - math.ceil(worst - 1e-9)
    if free < needed:
        return False, ("other processes kept up to %.1f logical CPUs busy during the timed runs: %d of %d physical "
                       "cores were surely free, %d needed" % (worst, max(free, 0), cores, needed))
    return True, "other processes busy on at most %.1f logical CPUs; %d of %d cores free, %d needed" % (
        worst, free, cores, needed)


#: BUG-4137: how much slower the reference workload may run in the gate's process count than alone, measured in
#: the same run, before a parallel timing gate is still judged at its frozen bar. Free physical cores are not
#: enough: with 9-11 of 16 cores free the 4-worker gate read 1.50-1.91x on every build, because the scheduler puts
#: workers on the SMT siblings of busy cores and the all-core clock drops; the reference runs into both.
CONTENTION_LIMIT = 1.15

#: BUG-4451: share of the logical CPUs other processes may keep busy during the reference runs for a reference
#: slowdown past CONTENTION_LIMIT to count as the machine's own. On idle ERE-3 (8C/16T laptop part, about 1.3
#: logical CPUs of owner load) 4 reference processes ran 1.18-1.21x slower than one: the all-core clock is lower
#: than the one-core boost, with no other load to contend. The BUG-4137 contention had 5-9 logical CPUs busy.
QUIET_SHARE = 0.15


def quiet_cpus(logical=None):
    """Logical CPUs other processes may keep busy while the reference still counts as quiet (BUG-4451)."""
    import os
    return max(1.0, QUIET_SHARE * (logical or os.cpu_count() or 1))


def contention_verdict(loads, limit=CONTENTION_LIMIT, others=None, quiet=None):
    """(judged, reason) for a parallel timing gate, from `parallel_load` readings taken around its timed runs.

    The gate is judged at its own bar only when every reading is at most *limit*; otherwise it is a SKIP with this
    reason, never a loosened bar. The product under test takes no part in the reference, so a slower product
    still fails on a quiet machine.

    BUG-4451: *others* are the logical CPUs other processes kept busy during each reading (`reference_detail`).
    When every one is at most *quiet* (`quiet_cpus()`), a slower reference is the machine's own cost of running
    that many processes (all-core clock, SMT), which the product pays alike: the gate is judged at the SAME frozen
    bar, and the reason says so. Without those readings the old rule stands."""
    if not loads or any(load is None for load in loads):
        return False, "the reference workload could not be timed around the gate's runs"
    worst = max(loads)
    if worst <= limit:
        return True, "the reference workload ran at most %.2fx slower together than alone (limit %.2fx)" % (
            worst, limit)
    quiet = quiet_cpus() if quiet is None else quiet
    if others and len(others) == len(loads) and all(other is not None for other in others):
        busiest = max(others)
        if busiest <= quiet:
            return True, ("the reference workload ran %.2fx slower in the gate's process count than alone while "
                          "other processes kept at most %.1f logical CPUs busy (quiet: <= %.1f): the machine's own "
                          "multi-process cost (all-core clock, SMT), judged at the frozen bar" % (
                              worst, busiest, quiet))
        return False, ("the reference workload ran %.2fx slower in the gate's process count than alone (limit "
                       "%.2fx) while other processes kept up to %.1f logical CPUs busy (quiet: <= %.1f): other "
                       "load contends for the cores" % (worst, limit, busiest, quiet))
    return False, ("the reference workload ran %.2fx slower in the gate's process count than alone (limit "
                   "%.2fx): other load contends for the cores" % (worst, limit))


#: BUG-2390: a timing gate divides out the machine load measured in the same run, up to this factor. Past it the
#: verdict is "inconclusive": reported as a failure to decide, never as a pass.
LOAD_CAP = 4.0


def timing_verdict(measured, ceiling, load):
    """"pass", "fail" or "inconclusive" for a time-like *measured* value against a *ceiling* set on a quiet
    machine, when a reference workload measured in the same run ran *load* times slower than on that machine.

    Other processes slow the reference and the product alike, so the ceiling is loosened by exactly the measured
    load (never tightened below the frozen value, never past LOAD_CAP). A slower product does not slow the
    reference, so it still fails: a real slowdown never becomes a pass.
    """
    load = max(1.0, float(load))
    if measured <= ceiling * min(load, LOAD_CAP):
        return "pass"
    if load > LOAD_CAP and measured <= ceiling * load:
        return "inconclusive"
    return "fail"


def cpu_cost():
    """CPU work this process has done so far, as a count whose ratios compare work (BUG-4517).

    A growth gate that compares wall-clock times from the start and the end of one run also measures how busy the
    machine was at each end: in the full ``run_checks --jobs 4`` run, the BUG-2328 sketch ratio read 2.06 (bar 2.0)
    and passed alone. Time the process spends waiting for a core is not counted here. On Windows this is
    QueryProcessCycleTime (every thread, user and kernel mode); GetProcessTimes, like ``time.process_time``, only
    advances in 15.6 ms clock ticks, coarser than one command. Elsewhere it is ``time.process_time_ns``.
    """
    import time
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32")
    except (AttributeError, OSError):
        return time.process_time_ns()
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    cycles = ctypes.c_ulonglong()
    if not kernel32.QueryProcessCycleTime(ctypes.c_void_p(kernel32.GetCurrentProcess()), ctypes.byref(cycles)):
        return time.process_time_ns()
    return cycles.value


def quarter_growth(blocks):
    """(first, last, ratio): the mean cost of the first and of the last quarter of *blocks*, and last / first.

    Means, not medians, so a block that turns expensive only now and then still counts (BUG-4517)."""
    quarter = max(1, len(blocks) // 4)
    first = sum(blocks[:quarter]) / quarter
    last = sum(blocks[-quarter:]) / quarter
    return first, last, (last / first if first > 0 else float("inf"))


def reference_work():
    """A fixed piece of compute-bound interpreter work, about 0.1 ms, with a tiny memory footprint (BUG-4517).

    Timed beside each command of a growth gate, its cost moves with the core's clock and with a busy SMT sibling, but
    not with the document: it touches no model state and creates no objects the garbage collector tracks."""
    acc = 1
    for i in range(1500):
        acc = (acc * 1103515245 + i) & 0xFFFFFFFF
    return acc


def load_normalised_quarters(blocks, refs):
    """(first, last): the mean block cost of the first and of the last quarter, each divided by the median cost of
    the reference work timed beside the blocks of that quarter (*refs*, one per block). On a steady machine the
    reference cost is the same in both quarters and last / first is quarter_growth's ratio (BUG-4517)."""
    import statistics
    quarter = max(1, len(blocks) // 4)
    first = sum(blocks[:quarter]) / quarter / statistics.median(refs[:quarter])
    last = sum(blocks[-quarter:]) / quarter / statistics.median(refs[-quarter:])
    return first, last


def min_of_runs_growth(runs):
    """(first, last, ratio) over several runs of one growth workload, each run a (first, last) pair from
    load_normalised_quarters: each quarter's cost is its lowest over the runs (BUG-4517). A load spell that inflates
    one run's quarter does not reach the verdict; growth in the code is in every run and does."""
    first = min(run[0] for run in runs)
    last = min(run[1] for run in runs)
    return first, last, (last / first if first > 0 else float("inf"))


def reference_seconds(reps=5):
    """Median time of a fixed single-threaded OCCT + Python workload, in seconds, under FoamCADCmd (BUG-2390).

    Its ratio to the same workload's time on a quiet machine is the load factor a timing gate divides out."""
    import statistics
    import time
    import FoamApp
    import Part
    times = []
    for _ in range(reps):
        start = time.perf_counter()
        for i in range(120):
            Part.makeBox(10 + i, 10, 10).cut(Part.makeCylinder(3, 20, FoamApp.Vector(5, 5, -5))).Volume
        times.append(time.perf_counter() - start)
    return statistics.median(times)


_REFERENCE_SCRIPT = """\
import os, sys, time
sys.path.insert(0, %(test)r)
from _native import reference_seconds
reference_seconds(1)  # the first OCCT calls load libraries; not timed
open("ready", "w").close()
while not os.path.exists(%(go)r):
    time.sleep(0.005)
with open("result.tmp", "w") as handle:
    handle.write(repr(reference_seconds(3)))
os.replace("result.tmp", "result")
deadline = time.monotonic() + 600  # BUG-4451: stay until the parent has read the CPU times, so ours count as ours
while not os.path.exists(%(done)r) and time.monotonic() < deadline:
    time.sleep(0.005)
"""


def reference_detail(exe, count, workdir, timeout=300):
    """The reference workload alone and in *count* concurrent FoamCADCmd processes (BUG-2390, BUG-4451):
    ``{"ratio": together / alone (>= 1.0), "alone_s", "together_s", "other_cpus": [alone, together]}``, where
    *other_cpus* are the logical CPUs OTHER processes kept busy during each timed window (None off Windows).
    The product under test takes no part in it."""
    import os
    import statistics
    import subprocess
    import time

    def run(n, tag):
        go, done = os.path.join(workdir, tag + "-go"), os.path.join(workdir, tag + "-done")
        slots, procs = [], []
        try:
            for i in range(n):
                slot = os.path.join(workdir, "%s-%d" % (tag, i))
                os.makedirs(slot)
                script = os.path.join(slot, "reference.py")
                with open(script, "w", encoding="utf-8") as handle:
                    handle.write(_REFERENCE_SCRIPT % {"test": os.path.dirname(os.path.abspath(__file__)), "go": go,
                                                      "done": done})
                procs.append(subprocess.Popen([str(exe), script], cwd=slot, stdout=subprocess.DEVNULL,
                                              stderr=subprocess.DEVNULL))
                slots.append(slot)
            deadline = time.monotonic() + timeout
            while not all(os.path.exists(os.path.join(slot, "ready")) for slot in slots):
                if time.monotonic() > deadline or any(p.poll() is not None for p in procs):
                    raise RuntimeError("reference process did not start (%s)" % workdir)
                time.sleep(0.01)
            before = cpu_snapshot(procs)
            open(go, "w").close()  # all start the timed workload together
            while not all(os.path.exists(os.path.join(slot, "result")) for slot in slots):
                if time.monotonic() > deadline or any(p.poll() is not None for p in procs):
                    raise RuntimeError("reference process did not finish (%s)" % workdir)
                time.sleep(0.01)
            other = other_busy_cpus(before, cpu_snapshot(procs))
            open(done, "w").close()
            for proc in procs:
                proc.wait(timeout=timeout)
            return [float(open(os.path.join(slot, "result"), encoding="utf-8").read()) for slot in slots], other
        finally:
            for proc in procs:
                if proc.poll() is None:
                    proc.kill()  # our own child only

    alone, other_alone = run(1, "alone")
    together, other_together = run(count, "together")
    together = statistics.median(together)
    return {"ratio": max(1.0, together / alone[0]), "alone_s": alone[0], "together_s": together,
            "other_cpus": [other_alone, other_together]}


def parallel_load(exe, count, workdir, timeout=300):
    """How many times slower the reference workload runs in *count* concurrent FoamCADCmd processes than in one
    (>= 1.0; BUG-2390). Other load on the cores raises it; the product under test takes no part in it."""
    return reference_detail(exe, count, workdir, timeout)["ratio"]


def check_output_root(prefix="foamcad-check-"):
    """The folder a check writes its output under (BUG-3289).

    run_checks.py hands a check its output folder as ``sys.argv[1]``, and a person may pass one. Plain
    ``FoamCADCmd x_check.py`` passes the script itself there, and ``python x_check.py`` passes nothing: both get a new
    temporary folder instead of a folder named after the script.
    """
    import tempfile
    from pathlib import Path
    given = sys.argv[1] if len(sys.argv) > 1 else ""
    if given and not given.lower().endswith(".py"):
        return Path(given).resolve()
    return Path(tempfile.mkdtemp(prefix=prefix))


def run_unittests_as_check(module_name):
    """Run a module's unittest cases as a runtime check: one ``[PASS]``/``[FAIL]`` line per test, exit code 1 on a failure.

    run_checks.py runs a check as a module named after its file (never ``__main__``), so a bare
    ``unittest.main()`` under ``if __name__ == "__main__"`` never fires and the check scores 0 pass / 0 fail.
    """
    import unittest
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[module_name])
    tests = list(_iter_tests(suite))  # before the run: a TestSuite drops its tests as it runs them
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=0).run(suite)
    bad = {t.id() for t, _ in result.failures + result.errors}
    skipped = {t.id() for t, _ in result.skipped}
    for test in tests:
        if test.id() in skipped:
            continue
        print("[%s] %s" % ("FAIL" if test.id() in bad else "PASS", test.id()))
    print("RESULT: %s" % ("PASS" if result.wasSuccessful() else "FAIL"))
    return 0 if result.wasSuccessful() else 1


def _iter_tests(suite):
    import unittest
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _iter_tests(item)
        else:
            yield item
