# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4774 / BUG-4775: "Cores used for computing" decides the threads a pool worker computes on (FoamCADCmd).

A heavy cut (900 holes) runs on a real worker with the setting at 4 and at 16; the worker's threads are counted from
outside while it computes. A task alone takes half of the setting, 4 at least (`share_beside`, BUG-4808), so 4 and 8
give the same number and 16 gives four more. The seconds are printed for the record only: the machine is shared, so they are rough.
"""
import ctypes
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from changeset_canon import check, finish  # noqa: E402
from sched_pool_support import Rig  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.compute.budget import clamp_budget, share_beside  # noqa: E402


class _Entry(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("thread", wintypes.DWORD),
                ("owner", wintypes.DWORD), ("base", wintypes.LONG), ("delta", wintypes.LONG), ("flags", wintypes.DWORD)]


KERNEL = ctypes.WinDLL("kernel32")
KERNEL.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
KERNEL.OpenProcess.restype = wintypes.HANDLE
KERNEL.CloseHandle.argtypes = [wintypes.HANDLE]
KERNEL.Thread32First.argtypes = KERNEL.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Entry)]


def threads(pid):
    """How many threads process `pid` has."""
    snap, entry, n = KERNEL.CreateToolhelp32Snapshot(4, 0), _Entry(), 0
    entry.size = ctypes.sizeof(entry)
    more = KERNEL.Thread32First(snap, ctypes.byref(entry))
    while more:
        n += entry.owner == pid
        more = KERNEL.Thread32Next(snap, ctypes.byref(entry))
    KERNEL.CloseHandle(snap)
    return n


def cpu(pid):
    """CPU seconds process `pid` has used."""
    handle = KERNEL.OpenProcess(0x1000, False, pid)
    t = [wintypes.FILETIME() for _ in range(4)]
    KERNEL.GetProcessTimes(wintypes.HANDLE(handle), *[ctypes.byref(x) for x in t])
    KERNEL.CloseHandle(handle)
    return sum((x.dwHighDateTime << 32) + x.dwLowDateTime for x in t[2:]) / 1e7


def measure(setting, what):
    """(threads added in the worker by the work, seconds, cores used on average) with the setting at `setting`."""
    os.environ["FOAMCAD_CORE_BUDGET"] = str(setting)
    rig = Rig(workers=1)
    try:
        rig.doc.addObject("Part::Box", "Plate")
        rig.doc.Plate.Length = rig.doc.Plate.Width = 1200
        holes = rig.doc.addObject("Part::Feature", "Holes")
        holes.Shape = Part.makeCompound([Part.makeCylinder(4, 40, FoamApp.Vector(20 + 38 * i, 20 + 38 * j, -10))
                                         for i in range(30) for j in range(30)])
        rig.doc.recompute()
        warm = rig.sched.submit(rig.box("Warm"))
        rig.pump(lambda: warm.done)
        pid = rig.pool.slots["p0"].pid
        landed = []
        used, began = cpu(pid), time.perf_counter()
        if what == "preview":
            rig.sched.submit_preview(rig.cmd("CAD.BOOLEAN.CUT", base="Plate", tool="Holes"),
                                     then=lambda result, scope: landed.append(result))
            ok = rig.pump(lambda: bool(landed), 300)
            text = landed and landed[0] is not None and landed[0].status.value
        else:
            receipt = rig.sched.submit(rig.cmd("CAD.BOOLEAN.CUT", base="Plate", tool="Holes", name="Cut"))
            ok = rig.pump(lambda: receipt.done, 300)
            text = "%s %s" % (receipt.outcome, receipt.detail)
        wall = time.perf_counter() - began
        count, cores = threads(pid), (cpu(pid) - used) / wall
        print("NOTE setting %d, %s: %s; %d threads in the worker, %.2f s, %.2f cores on average"
              % (setting, what, text, count, wall, cores), flush=True)
        check(ok, "the %s of 900 holes finished with the setting at %d" % (what, setting))
        return count
    finally:
        rig.close()
        FoamApp.closeDocument(rig.doc.Name)


print("NOTE %d logical processors" % os.cpu_count(), flush=True)
for kind in ("cut", "preview"):
    low, high = measure(4, kind), measure(16, kind)
    more = share_beside(0, clamp_budget(16)) - share_beside(0, clamp_budget(4))   # 4; 0 on a computer with 8 cores
    check(high - low == more, "%s: a worker at 16 cores has %d threads more than one at 4 (%d, %d)"
          % (kind, more, high, low))
finish("bug4774_worker_threads_check")
