# SPDX-License-Identifier: LGPL-2.1-or-later
"""Cap OCCT's parallel worker pool (BUG-315).

FoamCAD runs every Boolean (cut, common, fuse, section, general fuse) with ``SetRunParallel(true)``, so OCCT
fans each one out over one worker per logical processor. On Windows every worker thread leaves free heap memory
behind in its own heap slot, so the private bytes of a long modelling session climb to a plateau that grows
with the core count (about 66 MB at 1 core, 78 at 4, 88 at 8, 100 at 32 for a loop of Thicken band cuts) and
stay there. It is not a leak: the plateau is reached and held. But a long MCP session pays it for nothing,
because the Booleans FoamCAD runs are small and do not speed up with 32 workers (200-face skin Thicken: 5.5 s
with the default pool, 5.0 s with 4 workers, 4.2 s with 2).

``cap_occt_threads`` limits OCCT's default thread pool to a few workers and makes the parallel loops use it.
It is called once when the MCP server opens its document. ``FOAMCAD_OCCT_THREADS`` overrides the count; ``0``
leaves OCCT alone. Windows only (the OCCT symbols are looked up by their MSVC names); elsewhere, and whenever a
symbol is missing, it does nothing and returns ``None``.
"""

from __future__ import annotations

import contextlib
import os
import threading

from ..compute import budget

ENV = "FOAMCAD_OCCT_THREADS"
#: The worker count `cap_occt_threads` applied in this process (``None``: OCCT keeps its own pool).
_APPLIED = None

#: OCCT 8 IGES reading and writing is not thread-safe (PLAN-017 lane 1.7): its translator shares process-wide
#: state, so two IGES reads/writes at once corrupt each other. Every IGES read/write goes through `iges_guard`.
#: Reentrant: an import that reads the same file twice (structure + names) stays on one thread.
_IGES_LOCK = threading.RLock()

#: The mangled names below are identical in OCCT 7.8 and 8.0.1 `TKernel.dll` (checked with dumpbin /exports on
#: both pixi envs); OCCT 8 kept `TKernel` as the toolkit name, so no per-version branch is needed.
_DEFAULT_POOL = "?DefaultPool@OSD_ThreadPool@@SAAEBV?$handle@VOSD_ThreadPool@@@opencascade@@H@Z"
_POOL_INIT = "?Init@OSD_ThreadPool@@QEAAXH@Z"
_USE_OCCT_THREADS = "?SetUseOcctThreads@OSD_Parallel@@SAX_N@Z"


def _read_core_budget_preference() -> int:
    import FoamApp  # noqa: PLC0415 - kernel only; the budget module itself must not import it

    return FoamApp.ParamGet(budget.PREF_GROUP).GetInt(budget.PREF_KEY, 0)


budget.set_preference_reader(_read_core_budget_preference)


def requested_threads(count=None) -> int:
    """The worker count asked for: the argument, else the environment, else the core budget. 0 means "leave alone"."""
    if count is None:
        text = os.environ.get(ENV, "").strip()
        try:
            count = int(text) if text else budget.core_budget()
        except ValueError:
            count = budget.core_budget()
    return max(int(count), 0)


def cap_occt_threads(count=None):
    """Limit OCCT's parallel pool to ``count`` workers (default: the core budget); returns the number applied or ``None``."""
    wanted = requested_threads(count)
    if wanted == 0 or os.name != "nt":
        return None
    workers = max(1, min(wanted, os.cpu_count() or wanted))
    try:
        import ctypes
        kernel = ctypes.CDLL("TKernel.dll")
        pool = getattr(kernel, _DEFAULT_POOL)
        pool.argtypes, pool.restype = [ctypes.c_int], ctypes.c_void_p
        init = getattr(kernel, _POOL_INIT)
        init.argtypes, init.restype = [ctypes.c_void_p, ctypes.c_int], None
        use_occt = getattr(kernel, _USE_OCCT_THREADS)
        use_occt.argtypes, use_occt.restype = [ctypes.c_bool], None
    except (OSError, AttributeError):
        return None
    handle = pool(workers)                          # opencascade::handle<OSD_ThreadPool>&: first word is the object
    entity = ctypes.c_void_p.from_address(handle).value
    if not entity:
        return None
    init(entity, workers)                           # resizes a pool created earlier with another count
    use_occt(True)                                  # parallel loops use that pool rather than TBB's own workers
    global _APPLIED
    _APPLIED = workers
    return workers


def cap_for_task(share: int):
    """BUG-4774: a pool worker takes the share of the core budget its task came with; the documented override wins."""
    return cap_occt_threads(None if os.environ.get(ENV, "").strip() else share)


def _kernel_default() -> int:
    """The pool the kernel sizes for itself when nothing was applied here (`FCBRepAlgoAPIHelper::boundThreadPool`)."""
    try:
        wanted = int(os.environ.get(ENV, "").strip() or 0)
    except ValueError:
        wanted = 0
    return wanted if wanted > 0 else max(2, min(os.cpu_count() or 4, 8))


def worker_count() -> int:
    """How many threads one OCCT parallel loop fans out over: the capped pool, else the kernel's own (BUG-4775: not
    one per logical processor, a count `load_limited` then "restored" although it had never been in use)."""
    return max(_APPLIED or _kernel_default(), 1)


def iges_guard(path):
    """A lock to hold around reading or writing ``path`` when it is an IGES file, else a no-op context."""
    if str(path).lower().endswith((".iges", ".igs")):
        return _IGES_LOCK
    return contextlib.nullcontext()


# --------------------------------------------------------------------------- BUG-1594: busy machine
def threads_for_load(busy, budget: int) -> int:
    """Worker count for a long Boolean/offset given the machine's busy fraction (0..1, ``None`` = unknown).

    OCCT parallel loops hand equal slices to every worker and wait for the slowest; on a machine that other
    processes keep busy, the slice on a descheduled core stalls the whole loop (the outward Porsche wheel-arch
    shell took 910 s under load against 110 s idle, BUG-1594). A busy machine gets few workers: they then
    share cores with the other load instead of queueing behind it.
    """
    budget = max(int(budget), 1)
    if busy is None or busy < 0.5:
        return budget
    if busy < 0.8:
        return max(2, budget // 2)
    return 2 if budget > 2 else budget


def busy_fraction(window_s: float = 0.15):
    """Share of CPU time the whole machine spent busy over *window_s*; ``None`` where it cannot be read."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        import time
        from ctypes import wintypes

        class _FT(ctypes.Structure):
            _fields_ = [("lo", wintypes.DWORD), ("hi", wintypes.DWORD)]

        def sample():
            idle, kernel, user = _FT(), _FT(), _FT()
            if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                return None
            value = lambda t: (t.hi << 32) | t.lo  # noqa: E731
            return value(idle), value(kernel) + value(user)  # kernel time includes idle

        first = sample()
        time.sleep(window_s)
        second = sample()
        if first is None or second is None or second[1] <= first[1]:
            return None
        return 1.0 - (second[0] - first[0]) / (second[1] - first[1])
    except Exception:  # noqa: BLE001 - a load reading must never fail a modelling operation
        return None


@contextlib.contextmanager
def load_limited(busy=None):
    """Run a long OCCT operation with a worker count suited to the machine's current load; restore the pool after."""
    budget = worker_count()
    reading = busy_fraction() if busy is None else busy
    wanted = threads_for_load(reading, budget)
    previous = _APPLIED
    applied = cap_occt_threads(wanted) if wanted < budget else None
    try:
        yield applied
    finally:
        if applied is not None:
            cap_occt_threads(previous or budget)


# --------------------------------------------------------------------------- BUG-4343: a bounded offset
#: Seconds one whole-body offset (Part::Offset) or thick solid (Part::Thickness) may run before the kernel stops it.
#: The drone's fuselage body (PullResult, 49 faces) ran the closed-shell offset over 9 minutes for no result
#: (Join=Intersection, healed or not). A rung stopped here is a failed rung with the reason in words.
KERNEL_DEADLINE_S = 60.0
#: What the kernel's error says when the deadline stopped it (`Part.setKernelDeadline`).
STOPPED_TEXT = "stopped at its time budget"
#: BUG-5121: OCCT can offset some faces for good without asking for the deadline (the side of an imported cone). A
#: background worker ends itself when one offset or thick solid ran this long; the master knows it by the exit code.
KERNEL_STOP_S = 120.0
KERNEL_STOP_EXIT = 86  # Part::KernelStop::exitCode


def stop_with_the_kernel() -> None:
    """For a worker process at its start (`Host/worker_pool_entry.py`)."""
    import Part  # noqa: PLC0415

    if hasattr(Part, "setKernelStop"):
        Part.setKernelStop(KERNEL_STOP_S)


def kernel_stop_detail() -> str:
    """Why a worker that ended itself gave no result (BUG-5121)."""
    return (f"The geometry kernel found no answer for a wall or an offset within {KERNEL_STOP_S:g} s, so it was stopped "
            f"and its result was not applied. Try another thickness or distance, or other faces.")


@contextlib.contextmanager
def kernel_deadline(seconds: float | None = None):
    """Bound the whole-body offsets and thick solids run inside the block (`Part.setKernelDeadline`); yields whether
    the kernel has the deadline (a build without it runs them unbounded, as before)."""
    try:
        import Part  # noqa: PLC0415
    except ImportError:
        Part = None
    setter = getattr(Part, "setKernelDeadline", None)
    if setter is None:
        yield False
        return
    setter(float(KERNEL_DEADLINE_S if seconds is None else seconds))
    try:
        yield True
    finally:
        setter(0.0)


def side_by_side(*calls) -> list:
    """The results of ``calls``, run on threads at the same time (at most the core budget at once); the first
    exception of a call, in order, is raised here. For Part calls that release the GIL (integrals, isValid).
    BUG-3762: the 2172-face VentSmall's one-time repair measured two whole-body volumes and 4344 face areas one
    after another (11 s of its 34 s). Two calls on the same shape still run one after the other: see `apart`."""
    if len(calls) < 2:
        return [call() for call in calls]
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

    with ThreadPoolExecutor(max_workers=max(1, min(len(calls), budget.core_budget()))) as pool:
        futures = [pool.submit(call) for call in calls]
        return [future.result() for future in futures]


def apart(shape):
    """``shape`` as a copy of its topology that shares its geometry (``copy(False)``: 0.13 s on the 2172-face
    VentSmall), for a GIL-free Part call that runs beside another on ``shape`` itself. BUG-3762 (lane D run 7): Part
    holds a lock per TShape for the length of each such call, so the heal's volume and the validity test of the
    same healed body ran one after the other inside `side_by_side` (5.8 s on ERE-3; 3.3 s with one on a copy)."""
    return shape.copy(False)


def stopped_by_deadline(error) -> bool:
    """Whether a kernel error (exception or text) is the deadline's stop."""
    return STOPPED_TEXT in str(error)
