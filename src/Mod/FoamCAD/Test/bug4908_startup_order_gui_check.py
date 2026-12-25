# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4908 guard (GUI): no worker process and no watcher process is created before the main window can be used.

Reads the creation times Windows keeps for this process's children, so it does not depend on who starts them, and
compares them with the time the start-up gate opened. Then: all of them did start, and the pages are complete."""
import ctypes
import time
from ctypes import wintypes

import FoamApp
import FoamGui

FAILED = []


def check(name, ok, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", name, " -- %s" % detail if detail else ""), flush=True)
    if not ok:
        FAILED.append(name)


class Entry(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
                ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                ("parent", wintypes.DWORD), ("priority", ctypes.c_long), ("flags", wintypes.DWORD),
                ("name", ctypes.c_wchar * 260)]


def children():
    """[(created, seconds since 1970; executable name)] of this process's living children."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = k.OpenProcess.restype = wintypes.HANDLE
    for f in (k.Process32FirstW, k.Process32NextW):
        f.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    me, found = k.GetCurrentProcessId(), []
    snap = k.CreateToolhelp32Snapshot(2, 0)
    entry = Entry(size=ctypes.sizeof(Entry))
    more = k.Process32FirstW(snap, ctypes.byref(entry))
    while more:
        if entry.parent == me:
            handle = k.OpenProcess(0x1000, False, entry.pid)
            if handle:
                times = [wintypes.FILETIME() for _ in range(4)]
                if k.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
                    created = ((times[0].dwHighDateTime << 32) + times[0].dwLowDateTime) / 1e7 - 11644473600.0
                    found.append((created, entry.name))
                k.CloseHandle(handle)
        more = k.Process32NextW(snap, ctypes.byref(entry))
    k.CloseHandle(snap)
    return sorted(found)


def main():
    from Gui import job_host, ribbon, startup_turns

    usable = getattr(startup_turns, "USABLE", {})
    print("gate:", usable, flush=True)
    helpers = [(at, name) for at, name in children() if name.lower() in ("foamcadcmd.exe", "python.exe")]
    since = usable.get("usable") or time.time()
    print("children (s after the gate opened, or before now):", [(round(at - since, 2), n) for at, n in helpers],
          flush=True)
    check("the start-up gate opened after the window was shown", bool(usable) and usable["shown"] is not None
          and usable["usable"] - usable["shown"] >= 0.4, usable.get("reason", "no gate"))
    early = [n for at, n in helpers if not usable or at < since - 0.05]
    check("no worker and no watcher process before the window could be used", not early, early)
    check("the hang watcher runs", any(n.lower() == "python.exe" for _at, n in helpers))
    pool = job_host.host().pool
    check("the worker pool runs", pool is not None and len(pool.usable()) >= 2)
    from Gui import bim_adapter
    missing = bim_adapter.missing_commands()
    check("the BIM tab's stock commands are registered", not missing, missing)
    tabs = ribbon._SHELL[0]._foamcad_tabs
    check("every ribbon page is built", not ribbon.pending_pages(tabs))


try:
    main()
except Exception as exc:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    check("the check ran", False, repr(exc))
print("RESULT: %s" % ("FAIL" if FAILED else "PASS"), flush=True)
