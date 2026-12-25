# SPDX-License-Identifier: LGPL-2.1-or-later
"""The core budget (PLAN-019 section 4.5, decision D1) and the memory cap that goes with it.

One setting says how many cores FoamCAD may compute on. Every place that picks a thread or process count
asks :func:`core_budget`; :func:`threads_for` divides it among concurrent tasks and :func:`share_beside` gives a task
of the worker pool its part. Pure Python, no kernel import, so it is usable by the GUI process, the workers and the
tests.

Resolution order: ``FOAMCAD_CORE_BUDGET`` (the launcher passes it to workers so they agree with the GUI),
then the ``CoreBudget`` preference (Preferences > FoamCAD > Performance; ``0`` = automatic), then the default
``clamp(logical cores - 2, 4, 8)``. An explicit value is held to ``4 .. max(8, logical cores)``.
"""

from __future__ import annotations

import os

ENV = "FOAMCAD_CORE_BUDGET"
PREF_GROUP = "User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance"
PREF_KEY = "CoreBudget"
MIN_BUDGET = 4
DEFAULT_MAX = 8
RESERVED_CORES = 2          # left to the GUI and the operating system

GIB = 1024 ** 3
#: Memory a worker may use per budgeted core: the ring perforation Boolean needs ~12 GiB at 8 cores (BUG-371).
MEMORY_PER_CORE = 3 * GIB // 2
MEMORY_FLOOR = 4 * GIB
#: Share of physical memory all workers together may reserve, and the share one worker may reach.
POOL_FRACTION = 0.75
WORKER_FRACTION = 0.6
PER_STAGED_BYTE = 200       # BREP in memory plus intermediates, per staged input byte


def logical_cores() -> int:
    return max(os.cpu_count() or 1, 1)


def default_budget(logical: int | None = None) -> int:
    """``clamp(logical - 2, 4, 8)``: 4 on a 6-thread laptop, 8 on a 32-thread workstation."""
    logical = logical_cores() if logical is None else max(int(logical), 1)
    return max(MIN_BUDGET, min(DEFAULT_MAX, logical - RESERVED_CORES))


def clamp_budget(value: int, logical: int | None = None) -> int:
    """An explicit setting, held to ``4 .. max(8, logical cores)``."""
    logical = logical_cores() if logical is None else max(int(logical), 1)
    return max(MIN_BUDGET, min(int(value), max(DEFAULT_MAX, logical)))


#: Reads the ``CoreBudget`` preference. Registered by `foamcad.cad.occt_threads` (which may import the kernel);
#: this module stays kernel-free for the layering rule, so without a reader the preference counts as automatic.
_PREFERENCE_READER = [None]


def set_preference_reader(reader) -> None:
    _PREFERENCE_READER[0] = reader


def _preference() -> int:
    reader = _PREFERENCE_READER[0]
    try:
        return int(reader()) if reader is not None else 0
    except Exception:  # noqa: BLE001 - an unreadable parameter store: automatic
        return 0


def core_budget(logical: int | None = None) -> int:
    """How many cores compute may use right now."""
    text = os.environ.get(ENV, "").strip()
    try:
        explicit = int(text) if text else 0
    except ValueError:
        explicit = 0
    if explicit <= 0:
        explicit = _preference()
    if explicit > 0:
        return clamp_budget(explicit, logical)
    return default_budget(logical)


def threads_for(running_tasks: int = 1, budget: int | None = None) -> int:
    """OCCT threads for one of ``running_tasks`` concurrent tasks: the budget divided among them, at least 1."""
    total = core_budget() if budget is None else max(int(budget), 1)
    return max(1, total // max(1, int(running_tasks)))


def share_beside(given: int, budget: int | None = None) -> int:
    """OCCT threads for a worker task that starts while the pool's running tasks hold ``given`` threads (BUG-4808).

    A task keeps the threads it started with, so it takes half of what is left, 4 at least, and the next one finds the
    other half. A Boolean gains nothing measurable from more than 4 (900 holes: 3.6 s on 1 thread, 2.6 s on 2, 2.0 s
    on 4, 1.6 and 2.3 s on 8; ERE-3, a shared machine, 2026-12-23). The shares stay within the budget; once it is
    given away a task still gets one thread.
    """
    total = core_budget() if budget is None else max(int(budget), 1)
    left = total - max(int(given), 0)
    return max(1, min(left, max(MIN_BUDGET, left // 2)))


def physical_memory() -> int:
    """Installed physical memory in bytes (8 GiB when it cannot be read)."""
    physical = 8 * GIB
    if os.name == "nt":
        try:
            import ctypes  # noqa: PLC0415

            class MemoryStatus(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                            ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                            ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                            ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                            ("ullAvailExtendedVirtual", ctypes.c_uint64)]
            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(status)
            if ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(status)):
                physical = int(status.ullTotalPhys)
        except Exception:  # noqa: BLE001
            pass
    else:
        try:
            physical = int(os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"))
        except (AttributeError, OSError, ValueError):
            pass
    return physical


def memory_pool(physical: int | None = None) -> int:
    """Bytes all workers together may reserve (the admission budget)."""
    physical = physical_memory() if physical is None else int(physical)
    return max(MEMORY_FLOOR, int(physical * POOL_FRACTION))


def worker_memory_ceiling(running_tasks: int = 1, physical: int | None = None) -> int:
    """The most one worker may be given when ``running_tasks`` run together: a share of physical memory."""
    physical = physical_memory() if physical is None else int(physical)
    return max(2 * GIB, int(physical * WORKER_FRACTION) // max(1, int(running_tasks)))


def memory_base(budget: int | None = None) -> int:
    """Memory every worker may use before the staged operands are counted: ``max(4 GiB, 1.5 GiB x budget)``."""
    total = core_budget() if budget is None else max(int(budget), 1)
    return max(MEMORY_FLOOR, MEMORY_PER_CORE * total)


def pool_workers(budget: int | None = None, most: int = 4) -> int:
    """Resident workers of the application pool: at least two, one per two budgeted cores, at most ``most``."""
    total = core_budget() if budget is None else int(budget)
    return max(2, min(int(most), total // 2))


def setting_for_more_memory(limit: int, *, physical: int | None = None, logical: int | None = None,
                            most: int = 4) -> tuple[int, int] | None:
    """BUG-4776: the core setting that gives a pool worker the most memory, as ``(cores, bytes per worker)``; None when
    no setting gives it more than ``limit``. More cores raise the cap of one worker but also start more workers on the
    same memory, so the better setting is the lower one on a small computer and the higher one on a large one."""
    logical = logical_cores() if logical is None else logical
    best = max(range(MIN_BUDGET, max(DEFAULT_MAX, logical) + 1),
               key=lambda n: (worker_memory_cap(budget=n, running_tasks=pool_workers(n, most), physical=physical), -n))
    cap = worker_memory_cap(budget=best, running_tasks=pool_workers(best, most), physical=physical)
    return (best, cap) if cap > 1.05 * limit else None


def worker_memory_cap(staged_bytes: int = 0, *, budget: int | None = None, running_tasks: int = 1,
                      physical: int | None = None) -> int:
    """Memory cap for one worker: ``max(4 GiB, 1.5 GiB x budget) + 200 x staged bytes``, never above the ceiling.

    8 cores give a 12 GiB base (the ring perforation needs it); 4 cores give 6 GiB. A small machine is held
    to :func:`worker_memory_ceiling`, so the cap never exceeds what the machine can back.
    """
    ceiling = worker_memory_ceiling(running_tasks, physical)
    return int(min(ceiling, memory_base(budget) + PER_STAGED_BYTE * max(int(staged_bytes), 0)))
