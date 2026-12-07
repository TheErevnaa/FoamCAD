# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native stacks of every thread of another process, and an out-of-process hang watcher (BUG-1750 class).

Why a separate process. ``faulthandler.dump_traceback_later`` (the old ``FOAMCAD_STALL_NATIVE`` watchdog)
walks Python frames from a C thread without the GIL; when the GUI stall was only slow and not a real hang
another Python thread was running and the walk faulted inside CPython (crash dump 2026-10-24 07:11,
BUG-1751). A watcher process reads nothing of the target's Python state: it suspends each thread, walks
the native stack with dbghelp (export symbols) and resumes it, so it cannot corrupt the target and it
still works when the target holds the GIL or a Qt mutex forever.

    python native_stacks.py PID                                  # one dump to stdout
    python native_stacks.py --watch PID BEATFILE OUTFILE HANG_S [--dump-dir DIR] [--ask] [--quiet]
                            [--restart-flag FILE] [--keep N]    # dump once per episode when BEATFILE is
                                                                  # older than HANG_S; exits with PID

PLAN-019 P8 containment: with ``--dump-dir`` each hang episode also writes ``hang-<pid>-<time>.dmp``
(``MiniDumpWriteDump``, the flags of src/Main/MainGui.cpp) and ``hang-<pid>-<time>.txt`` (the stacks), keeping the
newest ``--keep`` (default 5). With ``--ask`` (ignored under ``--quiet``, which evidence runs pass) it then shows a
native ``MessageBoxW``: keep waiting, or close and restart. Nothing is terminated without the user's click.

BUG-2637 (machine or GUI): with ``--machine-out FILE`` the watcher appends one JSON line a second (``WatchMeter``):
its own sleep and read times past their due time and a system sample (CPU %, commit, available memory, and per
physical disk the queue, busy % and ms per transfer). A machine stall starves this process too, so its late
wake-ups name a block that was not the GUI's (Test/gui_block_by_tool_check.py turns such a row into INCONCLUSIVE,
never PASS).

BUG-2570/2585 (Python stacks of a block): with ``--py-after S --py-out FILE`` each episode in which BEATFILE is older
than S seconds (default 2, below the hang) also reads every thread's *Python* stack of the target from outside it
(``python_stacks``: CPython 3.14's ``_remote_debugging``, ReadProcessMemory only; ``--gui-thread ID`` marks the GUI
thread), appends it as one JSON line to FILE
(``Gui/stall_monitor.py`` puts it in the stall record) and as text to ``<dump-dir>/fault.log``. BUG-2600: the
watcher builds its reader (``make_unwinder``) once, while the target is beating, and reuses it for every episode.

Windows, x64, ctypes + dbghelp only; no FoamCAD or Qt import, so the interpreter that runs it can be any
CPython. ``Gui/stall_monitor.py`` starts the watcher and touches BEATFILE every 250 ms from the GUI thread.
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import time
from ctypes import wintypes as W


class _Ctx(ctypes.Structure):  # AMD64 CONTEXT, 1232 bytes; ContextFlags@0x30 Rsp@0x98 Rbp@0xA0 Rip@0xF8
    _pack_ = 16
    _fields_ = [("raw", ctypes.c_ubyte * 1232)]

    def u64(self, off):
        return ctypes.c_uint64.from_buffer(self, off).value

    def set_flags(self, value):
        ctypes.c_uint32.from_buffer(self, 0x30).value = value


class _Addr(ctypes.Structure):
    _fields_ = [("Offset", ctypes.c_uint64), ("Segment", ctypes.c_uint16), ("Mode", ctypes.c_int)]


class _Frame(ctypes.Structure):
    _fields_ = [("AddrPC", _Addr), ("AddrReturn", _Addr), ("AddrFrame", _Addr), ("AddrStack", _Addr),
                ("AddrBStore", _Addr), ("FuncTableEntry", ctypes.c_void_p), ("Params", ctypes.c_uint64 * 4),
                ("Far", W.BOOL), ("Virtual", W.BOOL), ("Reserved", ctypes.c_uint64 * 3),
                ("KdHelp", ctypes.c_byte * (8 * 8 + 8 + 8 + 4 * 4 + 8 * 3 + 8 * 4))]


class _Sym(ctypes.Structure):
    _fields_ = [("SizeOfStruct", W.ULONG), ("TypeIndex", W.ULONG), ("Reserved", ctypes.c_uint64 * 2),
                ("Index", W.ULONG), ("Size", W.ULONG), ("ModBase", ctypes.c_uint64), ("Flags", W.ULONG),
                ("Value", ctypes.c_uint64), ("Address", ctypes.c_uint64), ("Register", W.ULONG),
                ("Scope", W.ULONG), ("Tag", W.ULONG), ("NameLen", W.ULONG), ("MaxNameLen", W.ULONG),
                ("Name", ctypes.c_char * 512)]


class _ThreadEntry(ctypes.Structure):
    _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ThreadID", W.DWORD),
                ("th32OwnerProcessID", W.DWORD), ("tpBasePri", W.LONG), ("tpDeltaPri", W.LONG),
                ("dwFlags", W.DWORD)]


class _ModuleInfo(ctypes.Structure):
    _fields_ = [("SizeOfStruct", W.DWORD), ("BaseOfImage", ctypes.c_uint64), ("ImageSize", W.DWORD),
                ("TimeDateStamp", W.DWORD), ("CheckSum", W.DWORD), ("NumSyms", W.DWORD), ("SymType", ctypes.c_int),
                ("ModuleName", ctypes.c_char * 32), ("ImageName", ctypes.c_char * 256),
                ("LoadedImageName", ctypes.c_char * 256)]


def _libs():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kits = r"C:\Program Files (x86)\Windows Kits\10\Debuggers\x64\dbghelp.dll"
    dbg = ctypes.WinDLL(kits if os.path.exists(kits) else "dbghelp.dll")
    for name in ("OpenProcess", "OpenThread", "CreateToolhelp32Snapshot"):
        getattr(k32, name).restype = W.HANDLE
    k32.SuspendThread.argtypes = [W.HANDLE]
    k32.ResumeThread.argtypes = [W.HANDLE]
    for name, res in (("SymFunctionTableAccess64", ctypes.c_void_p), ("SymGetModuleBase64", ctypes.c_uint64)):
        getattr(dbg, name).restype = res
        getattr(dbg, name).argtypes = [W.HANDLE, ctypes.c_uint64]
    return k32, dbg


def dump(pid: int, write, only=None) -> int:
    """Write one ``--- thread <tid>`` block per thread of ``pid`` through ``write(line)``; returns the thread count.
    ``only``: the thread ids to walk; the others are skipped (BUG-4459: the GUI thread alone)."""
    k32, dbg = _libs()
    process = k32.OpenProcess(0x1F0FFF, False, pid)
    if not process:
        write("cannot open process %d" % pid)
        return 0
    dbg.SymSetOptions(0x4 | 0x2)  # deferred loads, undecorated names
    dbg.SymInitialize(process, None, True)

    def name(addr):
        sym = _Sym()
        sym.SizeOfStruct = 88
        sym.MaxNameLen = 512
        disp = ctypes.c_uint64()
        info = _ModuleInfo()
        info.SizeOfStruct = ctypes.sizeof(_ModuleInfo)
        module = info.ModuleName.decode() if dbg.SymGetModuleInfo64(process, ctypes.c_uint64(addr), ctypes.byref(info)) else "?"
        if dbg.SymFromAddr(process, ctypes.c_uint64(addr), ctypes.byref(disp), ctypes.byref(sym)):
            return "%s!%s+0x%x" % (module, sym.Name.decode(errors="replace"), disp.value)
        return "%s!0x%x" % (module, addr)

    snapshot = k32.CreateToolhelp32Snapshot(4, 0)
    entry = _ThreadEntry()
    entry.dwSize = ctypes.sizeof(_ThreadEntry)
    tids = []
    ok = k32.Thread32First(snapshot, ctypes.byref(entry))
    while ok:
        if entry.th32OwnerProcessID == pid and (only is None or entry.th32ThreadID in only):
            tids.append(entry.th32ThreadID)
        ok = k32.Thread32Next(snapshot, ctypes.byref(entry))
    k32.CloseHandle(snapshot)
    for tid in tids:
        thread = k32.OpenThread(0x1F03FF, False, tid)
        if not thread:
            write("--- thread %d (cannot open)" % tid)
            continue
        k32.SuspendThread(thread)
        try:
            ctx = _Ctx()
            ctx.set_flags(0x10000B)
            write("--- thread %d" % tid)
            if k32.GetThreadContext(thread, ctypes.byref(ctx)):
                frame = _Frame()
                frame.AddrPC.Offset, frame.AddrPC.Mode = ctx.u64(0xF8), 3
                frame.AddrFrame.Offset, frame.AddrFrame.Mode = ctx.u64(0xA0), 3
                frame.AddrStack.Offset, frame.AddrStack.Mode = ctx.u64(0x98), 3
                for _ in range(48):
                    if not dbg.StackWalk64(0x8664, process, thread, ctypes.byref(frame), ctypes.byref(ctx), None,
                                           dbg.SymFunctionTableAccess64, dbg.SymGetModuleBase64, None):
                        break
                    if frame.AddrPC.Offset == 0:
                        break
                    write("    " + name(frame.AddrPC.Offset))
        finally:
            k32.ResumeThread(thread)
            k32.CloseHandle(thread)
    dbg.SymCleanup(process)
    k32.CloseHandle(process)
    return len(tids)


#: MiniDumpWithIndirectlyReferencedMemory | WithThreadInfo | WithHandleData | WithUnloadedModules (MainGui.cpp:408-410)
DUMP_TYPE = 0x40 | 0x1000 | 0x4 | 0x20
DEFAULT_KEEP = 5
#: BUG-4470: ``BEATFILE + HARNESS_SUFFIX`` holds {"until": wall time, "label": ...} while a check does its own
#: deliberate GUI-thread work (Gui/stall_monitor.harness_block); the beat's age is not judged until then.
HARNESS_SUFFIX = ".harness"
PY_POLL_S = 0.2
#: BUG-2637: one ``--machine-out`` line per MACHINE_S; a watcher wait or read this much over its due time is a span
MACHINE_S = 1.0
STARVED_MS = 100.0
MACHINE_MAX_BYTES = 8 << 20


class _MemStatus(ctypes.Structure):
    _fields_ = [("dwLength", W.DWORD), ("dwMemoryLoad", W.DWORD), ("ullTotalPhys", ctypes.c_uint64),
                ("ullAvailPhys", ctypes.c_uint64), ("ullTotalPageFile", ctypes.c_uint64),
                ("ullAvailPageFile", ctypes.c_uint64), ("ullTotalVirtual", ctypes.c_uint64),
                ("ullAvailVirtual", ctypes.c_uint64), ("ullAvailExtendedVirtual", ctypes.c_uint64)]


class _PdhValue(ctypes.Structure):  # PDH_FMT_COUNTERVALUE with PDH_FMT_DOUBLE
    _fields_ = [("CStatus", W.DWORD), ("doubleValue", ctypes.c_double)]


class _PdhItem(ctypes.Structure):  # PDH_FMT_COUNTERVALUE_ITEM_W
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", _PdhValue)]


class MachineSampler:
    """BUG-2637: the machine around the watcher, read from outside the GUI process. ``sample()`` returns system CPU %
    since the last sample (``GetSystemTimes``), commit, commit limit and available physical memory in MB
    (``GlobalMemoryStatusEx``), and, over the physical disks (PDH ``PhysicalDisk(*)``), the longest queue, the
    busiest disk's busy % and the slowest disk's mean ms per transfer since the last sample (None where a counter is
    unavailable). Under a millisecond per call; never raises.

    The disk is per disk, not ``_Total``: the 2570/2585 blocks were the GUI thread in a file call on the D: hard disk
    (NtClose / NtWriteFile for 5-21 s) while the system disk was idle, which a total averages away."""

    _DISK = {"disk_queue": r"\PhysicalDisk(*)\Current Disk Queue Length", "idle": r"\PhysicalDisk(*)\% Idle Time",
             "disk_ms": r"\PhysicalDisk(*)\Avg. Disk sec/Transfer"}

    def __init__(self):
        self._k32 = ctypes.WinDLL("kernel32")
        self._times = self._cpu_times()
        self._query, self._counters = None, {}
        try:
            pdh = ctypes.WinDLL("pdh")
            pdh.PdhGetFormattedCounterArrayW.argtypes = [W.HANDLE, W.DWORD, ctypes.POINTER(W.DWORD),
                                                          ctypes.POINTER(W.DWORD), ctypes.c_void_p]
            query = W.HANDLE()
            if pdh.PdhOpenQueryW(None, None, ctypes.byref(query)) == 0:
                for key, path in self._DISK.items():
                    counter = W.HANDLE()
                    if pdh.PdhAddEnglishCounterW(query, path, None, ctypes.byref(counter)) == 0:
                        self._counters[key] = counter
                self._pdh, self._query = pdh, query
                pdh.PdhCollectQueryData(query)
        except (OSError, AttributeError):
            self._query = None

    def _cpu_times(self):
        idle, kernel, user = (ctypes.c_uint64(), ctypes.c_uint64(), ctypes.c_uint64())
        if not self._k32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        return idle.value, kernel.value + user.value  # kernel time includes the idle time

    def _per_disk(self, key):
        """{disk instance: value} of one counter, ``_Total`` left out."""
        counter = self._counters.get(key)
        if counter is None:
            return {}
        size, count = W.DWORD(0), W.DWORD(0)
        self._pdh.PdhGetFormattedCounterArrayW(counter, 0x200, ctypes.byref(size), ctypes.byref(count), None)
        if not size.value:
            return {}
        buffer = ctypes.create_string_buffer(size.value)
        if self._pdh.PdhGetFormattedCounterArrayW(counter, 0x200, ctypes.byref(size), ctypes.byref(count),
                                                  buffer) != 0:
            return {}
        items = ctypes.cast(buffer, ctypes.POINTER(_PdhItem))
        return {items[i].szName: items[i].FmtValue.doubleValue for i in range(count.value)
                if items[i].szName != "_Total" and items[i].FmtValue.CStatus in (0, 1)}

    def sample(self) -> dict:
        out = {"cpu_pct": None, "avail_mb": None, "commit_mb": None, "commit_limit_mb": None,
               "disk_queue": None, "disk_busy_pct": None, "disk_ms": None}
        try:
            times = self._cpu_times()
            if times and self._times and times[1] > self._times[1]:
                out["cpu_pct"] = round(100.0 * (1.0 - (times[0] - self._times[0]) / (times[1] - self._times[1])), 1)
            self._times = times or self._times
            mem = _MemStatus()
            mem.dwLength = ctypes.sizeof(mem)
            if self._k32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                mb = 1024.0 * 1024.0
                out.update(avail_mb=round(mem.ullAvailPhys / mb), commit_limit_mb=round(mem.ullTotalPageFile / mb),
                           commit_mb=round((mem.ullTotalPageFile - mem.ullAvailPageFile) / mb))
            if self._query is not None and self._pdh.PdhCollectQueryData(self._query) == 0:
                queue, idle, ms = self._per_disk("disk_queue"), self._per_disk("idle"), self._per_disk("disk_ms")
                if queue:
                    out["disk_queue"] = round(max(queue.values()), 1)
                if idle:
                    out["disk_busy_pct"] = round(max(0.0, 100.0 - min(idle.values())), 1)
                if ms:
                    out["disk_ms"] = round(1000.0 * max(ms.values()), 1)
        except (OSError, AttributeError, ValueError):
            pass
        return out


class DiskProbe:
    """BUG-2637: once a ``MACHINE_S``, from a thread of the watcher, opens ``path`` (the target's executable, on the
    disk the product and its modules load from), reads one 4 KB block past the file cache (FILE_FLAG_NO_BUFFERING, a
    different block each time) and closes it, timing the three calls. The 2570/2585/2636 blocks were the GUI thread in
    NtClose / NtWriteFile / NtCreateSection on the D: disk for 3.5-21 s while the CPU was free and the disk's mean ms
    per transfer stayed low; this read waits on the same disk, so it is starved with the GUI. A thread, so a stalled
    probe never delays the hang watch. ``take()`` returns the finished probes and the one still in flight."""

    def __init__(self, path, clock=time.time, period=MACHINE_S):
        import threading  # noqa: PLC0415

        self.path, self.clock, self.period = path, clock, period
        self._done, self._began, self._lock = [], None, threading.Lock()
        self._thread = threading.Thread(target=self._run, name="disk-probe", daemon=True)
        self._thread.start()

    def read_once(self, block):
        k32 = ctypes.WinDLL("kernel32")
        k32.CreateFileW.restype = W.HANDLE
        k32.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
        k32.SetFilePointerEx.argtypes = [W.HANDLE, ctypes.c_int64, ctypes.c_void_p, W.DWORD]
        k32.ReadFile.argtypes = [W.HANDLE, ctypes.c_void_p, W.DWORD, ctypes.POINTER(W.DWORD), ctypes.c_void_p]
        k32.CloseHandle.argtypes = [W.HANDLE]
        k32.VirtualAlloc.restype = ctypes.c_void_p
        k32.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, W.DWORD, W.DWORD]
        k32.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, W.DWORD]
        # GENERIC_READ, share read/write/delete, OPEN_EXISTING, FILE_FLAG_NO_BUFFERING
        handle = k32.CreateFileW(self.path, 0x80000000, 7, None, 3, 0x20000000, None)
        if handle in (None, ctypes.c_void_p(-1).value):
            return False
        try:
            size = os.path.getsize(self.path)
            buffer = k32.VirtualAlloc(None, 4096, 0x3000, 0x04)  # sector-aligned
            k32.SetFilePointerEx(handle, (block * 4096) % max(4096, size - size % 4096), None, 0)
            got = W.DWORD(0)
            ok = bool(k32.ReadFile(handle, buffer, 4096, ctypes.byref(got), None))
            k32.VirtualFree(buffer, 0, 0x8000)
            return ok
        finally:
            k32.CloseHandle(handle)

    def _run(self):
        block = 0
        while True:
            began = self.clock()
            with self._lock:
                self._began = began
            try:
                self.read_once(block)
            except (OSError, ValueError, AttributeError):
                pass
            ended = self.clock()
            with self._lock:
                self._began = None
                self._done.append((began, ended))
            block += 7919
            time.sleep(max(0.05, self.period - (ended - began)))

    def take(self):
        """([(began, ended), ...] finished since the last call, the in-flight probe's start or None)."""
        with self._lock:
            done, self._done = self._done, []
            return done, self._began


class WatchMeter:
    """BUG-2637: the watcher's own timing, written with a ``MachineSampler`` sample as one JSON line per ``MACHINE_S``
    to ``path``: {"kind": "machine", "pid", "from", "at" (epoch s), "polls", "late_ms" (the longest wait or read over
    its due time), "starved": [[from, to, ms], ...] (each one over STARVED_MS), "probe_ms" (the slowest ``DiskProbe``
    read, or one still in flight), and the sample}. A watcher that was starved itself writes its line as soon as it
    runs again. Past MACHINE_MAX_BYTES the file is moved to ``.old``."""

    def __init__(self, path, pid, sampler=None, clock=time.time, probe=None):
        self.path, self.pid, self.clock, self.probe = path, pid, clock, probe
        self.sampler = sampler or MachineSampler()
        self.last = None
        self._reset(clock())

    def _reset(self, now):
        self.since, self.polls, self.late_ms, self.starved = now, 0, 0.0, []

    def note(self, began, due_s, ended=None):
        """One wait or read that began at ``began`` (epoch s) and was due to take ``due_s``; returns the ms late."""
        ended = self.clock() if ended is None else ended
        late = max(0.0, (ended - began - due_s) * 1000.0)
        self.polls += 1
        self.late_ms = max(self.late_ms, late)
        if late >= STARVED_MS and len(self.starved) < 20:
            self.starved.append([round(began, 3), round(ended, 3), round(late, 1)])
        return late

    def flush(self, force=False):
        now = self.clock()
        if not force and now - self.since < MACHINE_S and self.late_ms < 1000.0:
            return None
        probe_ms = None
        if self.probe is not None:
            done, began = self.probe.take()
            spans = list(done) + ([(began, now)] if began is not None else [])   # a probe still waiting counts so far
            for start, end in spans:
                probe_ms = max(probe_ms or 0.0, (end - start) * 1000.0)
                self.note(start, 0.0, end)
                self.polls -= 1   # a probe is not a poll
        record = {"kind": "machine", "pid": self.pid, "from": round(self.since, 3), "at": round(now, 3),
                  "polls": self.polls, "late_ms": round(self.late_ms, 1), "starved": self.starved,
                  "probe_ms": None if probe_ms is None else round(probe_ms, 1)}
        record.update(self.sampler.sample())
        try:
            if os.path.getsize(self.path) > MACHINE_MAX_BYTES:
                os.replace(self.path, self.path + ".old")
        except OSError:
            pass
        try:
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
        except OSError:
            pass
        self.last = record
        self._reset(now)
        return record


def write_minidump(pid: int, path: str) -> bool:
    """``MiniDumpWriteDump`` of ``pid`` into ``path`` (PROCESS_QUERY_INFORMATION | PROCESS_VM_READ is enough)."""
    k32, dbg = _libs()
    process = k32.OpenProcess(0x0410, False, pid)
    if not process:
        return False
    k32.CreateFileW.restype = W.HANDLE
    k32.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
    k32.CloseHandle.argtypes = [W.HANDLE]
    dbg.MiniDumpWriteDump.restype = W.BOOL
    dbg.MiniDumpWriteDump.argtypes = [W.HANDLE, W.DWORD, W.HANDLE, W.DWORD, ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_void_p]
    handle = k32.CreateFileW(path, 0x40000000, 1, None, 2, 0x80, None)  # GENERIC_WRITE, share read, CREATE_ALWAYS
    if handle in (None, ctypes.c_void_p(-1).value):
        k32.CloseHandle(process)
        return False
    try:
        ok = bool(dbg.MiniDumpWriteDump(process, pid, handle, DUMP_TYPE, None, None, None))
    finally:
        k32.CloseHandle(handle)
        k32.CloseHandle(process)
    if not ok:
        try:
            os.remove(path)
        except OSError:
            pass
    return ok


def prune(dump_dir: str, keep: int = DEFAULT_KEEP) -> list:
    """Delete all but the newest ``keep`` ``hang-*.dmp`` (and their ``.txt``); returns the removed paths."""
    removed = []
    try:
        dumps = sorted((os.path.join(dump_dir, n) for n in os.listdir(dump_dir)
                        if n.startswith("hang-") and n.endswith(".dmp")), key=os.path.getmtime, reverse=True)
    except OSError:
        return removed
    for path in dumps[max(0, keep):]:
        for victim in (path, path[:-4] + ".txt"):
            try:
                os.remove(victim)
                removed.append(victim)
            except OSError:
                pass
    return removed


def image_path(pid: int) -> str:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = W.HANDLE
    process = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return ""
    buf = ctypes.create_unicode_buffer(1024)
    size = W.DWORD(1024)
    ok = k32.QueryFullProcessImageNameW(ctypes.c_void_p(process), 0, buf, ctypes.byref(size))
    k32.CloseHandle(ctypes.c_void_p(process))
    return buf.value if ok else ""


_BOX_TITLE = "FoamCAD is not responding"


def box_title(pid: int) -> str:
    """BUG-3591: one title per watched process. With several FoamCAD windows hung at once (14:53 on 2026-11-23: four
    windows lost, four bare restarts in one second) their boxes stacked at one place under one title, so a Yes meant
    for one window ended another, and ``close_box`` of a recovered window dismissed a different window's box."""
    return "%s (process %d)" % (_BOX_TITLE, pid)


def box_text(pid: int, age: float, files=()) -> str:
    """The question, naming the process and the saved files it has open (BUG-3591)."""
    names = ", ".join(os.path.basename(name) for name in files) or "no saved document"
    return ("FoamCAD process %d (%s) has not responded for %d seconds.\n\n"
            "No: keep waiting.\n"
            "Yes: close this FoamCAD process now and restart it with the same files; unsaved work is offered from "
            "the last recovery checkpoint.\n\n"
            "A diagnostic dump was saved to the Diagnostics folder. Nothing is closed unless you choose Yes."
            % (pid, names, int(age)))


def ask_user(pid: int, age: float, files=()) -> bool:
    """Blocking native message box; True when the user chose to close and restart. ``close_box`` dismisses it
    (as keep waiting) when the target recovers."""
    # MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_SETFOREGROUND | MB_TOPMOST
    return ctypes.windll.user32.MessageBoxW(None, box_text(pid, age, files), box_title(pid),
                                            0x4 | 0x30 | 0x100 | 0x10000 | 0x40000) == 6


def close_box(pid: int) -> None:
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, box_title(pid))
    if hwnd:
        user32.PostMessageW(hwnd, 0x111, 7, 0)  # WM_COMMAND IDNO


def open_documents(beat: str) -> list:
    """BUG-3851: the saved files the hung session had open (``stall_monitor`` keeps ``<beat>.docs`` up to date)."""
    try:
        with open(beat + ".docs", encoding="utf-8") as handle:
            return [name for name in json.load(handle) if os.path.isfile(name)]
    except (OSError, ValueError):
        return []


def restart_target(pid: int, flag, files=(), process=None) -> None:
    """The user chose to restart: leave the force-offer flag, end the hung process, start a new one on ``files``.
    ``process`` is the handle the watcher held since it started (``_hold``): it ends that process, never another
    one that reused the pid number (BUG-3591)."""
    import subprocess

    exe = image_path(pid)
    if flag:
        try:
            with open(flag, "w", encoding="utf-8") as handle:
                handle.write("%s %d" % (time.time(), pid))  # BUG-4129: the hung window's checkpoints are offered
        except OSError:
            pass
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    own = process is None
    if own:
        process = _hold(pid)
    if process:
        k32.TerminateProcess(ctypes.c_void_p(process), 1)
        k32.WaitForSingleObject(ctypes.c_void_p(process), 15000)
        if own:
            k32.CloseHandle(ctypes.c_void_p(process))
    if exe:
        subprocess.Popen([exe, *files], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True, creationflags=0x8 | 0x200)  # DETACHED_PROCESS | NEW_PROCESS_GROUP


def _hold(pid: int):
    """A SYNCHRONIZE | PROCESS_TERMINATE handle on ``pid``, or None. Held for the whole watch, it keeps naming the
    watched process after it exits: Windows reuses pid numbers (pid 67108 was a watcher at 19:33 on 2026-11-23 and a
    FoamCAD window at 19:41), and a watcher that reopened by number could ask about, and end, a stranger (BUG-3591)."""
    k32 = ctypes.WinDLL("kernel32")
    k32.OpenProcess.restype = W.HANDLE
    return k32.OpenProcess(0x100001, False, pid) or None


def _alive(pid: int, process=None) -> bool:
    k32 = ctypes.WinDLL("kernel32")
    if process:
        return k32.WaitForSingleObject(ctypes.c_void_p(process), 0) == 0x102
    k32.OpenProcess.restype = W.HANDLE
    handle = k32.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    state = k32.WaitForSingleObject(ctypes.c_void_p(handle), 0)
    k32.CloseHandle(ctypes.c_void_p(handle))
    return state == 0x102  # WAIT_TIMEOUT: still running


def make_unwinder(pid: int):
    """A ``_remote_debugging.RemoteUnwinder`` for every thread of ``pid``, or None. Never raises.

    BUG-2600: building one maps the target's python3xx.dll file (``CreateFileMapping``) to find its ``PyRuntime``
    section, and that ``NtCreateSection`` blocked for 14-36 s on this machine's disk, holding the reader's GIL;
    the reads after it are ReadProcessMemory only. So the watcher builds one while the target is beating and reuses
    it: 0 of about 6400 reused reads took over 1 s against a child where 3 of 6 runs of a fresh unwinder per read
    blocked for 11-36 s (Plan/artifacts/plan-021-20261111/MCP/b2600/py_read_hang_repro.log).
    """
    try:
        import _remote_debugging  # noqa: PLC0415 - CPython 3.14+

        return _remote_debugging.RemoteUnwinder(pid, all_threads=True)
    except Exception:  # noqa: BLE001 - ImportError, a process that is gone, a module list read mid-change
        return None


def python_stacks(pid: int, unwinder=None) -> dict:
    """Every thread's Python stack of process ``pid``, read from outside it (BUG-2570/2585).

    ``_remote_debugging.RemoteUnwinder`` (CPython 3.14) copies the target's interpreter state with
    ReadProcessMemory: nothing runs in the target and none of its Python state is touched, so unlike the in-process
    readers (``sys._current_frames``, faulthandler; BUG-1751/1632) it cannot fault there, and it also reads a thread
    that holds the GIL in native code. Returns ``{"threads": {id: [[file, line, function], ...]}}``, oldest call
    first, or ``{"error": text}``. Never raises. ``unwinder`` (``make_unwinder``) is reused instead of building one
    per read (BUG-2600).
    """
    try:
        import _remote_debugging  # noqa: PLC0415 - CPython 3.14+
    except ImportError as exc:
        return {"error": "no _remote_debugging in this Python: %s" % exc}
    error = ""
    for _attempt in range(3):  # a read can race a frame push in the running target: read again
        try:
            every = (unwinder or _remote_debugging.RemoteUnwinder(pid, all_threads=True)).get_stack_trace()
        except Exception as exc:  # noqa: BLE001 - a diagnostic never stops the watcher
            error = "%s: %s" % (type(exc).__name__, exc)
            continue
        return {"threads": {str(t.thread_id): [[f.filename, f.lineno, f.funcname] for f in reversed(t.frame_info)]
                            for t in every}}
    return {"error": error}


def format_python_stack(frames) -> str:
    """Traceback-style text, oldest call first: the form ``Gui/stall_monitor.classify_origin`` reads."""
    return "".join('  File "%s", line %s, in %s\n' % (path, line, name) for path, line, name in frames)


def unattributed(frames) -> bool:
    """True when a Python stack names no file and no function: none at all, or only the ``<module>`` of code run
    from a string (``File "<string>", line 0, in <module>``: C++ ran ``runString`` and works under it, BUG-4459)."""
    return all(name == "<module>" and str(path).startswith("<") for path, _line, name in frames or ())


def _python_episode(pid, py_out, age, dump_dir, final=True, gui_thread=None, unwinder=None, started=True):
    """One JSON line of every thread's Python stack in ``py_out`` and a text block in ``<dump_dir>/fault.log``;
    ``gui_thread`` (the id the GUI thread reported at launch) is marked. A failed read writes nothing and returns
    None unless ``final``; returns the record. ``unwinder``: see ``python_stacks``.

    BUG-4459: when the GUI thread's Python stack names nothing (``unattributed``) its native stack is walked too
    (``gui_native``), so a block in C++ names its frames at about 2 s, not only past the hang dump; ``started``
    False (the GUI has not beaten yet) marks the block as part of the start-up span."""
    t0 = time.perf_counter()
    stacks = python_stacks(pid, unwinder)
    if "error" in stacks and not final:
        return None
    record = {"kind": "python_stacks", "pid": pid, "at": time.time(), "beat_age_s": round(age, 3),
              "read_ms": round((time.perf_counter() - t0) * 1000.0, 2), "gui": gui_thread, "started": started}
    record.update(stacks)
    gui_frames = (stacks.get("threads") or {}).get(gui_thread)
    if gui_thread and gui_frames is not None and unattributed(gui_frames):
        t1, native = time.perf_counter(), []
        try:
            dump(pid, native.append, only={int(gui_thread)})
        except (OSError, ValueError, AttributeError) as exc:  # a diagnostic never stops the watcher
            native.append("native stack unavailable: %s" % exc)
        record["gui_native"] = [line.strip() for line in native if not line.startswith("--- thread")]
        record["native_ms"] = round((time.perf_counter() - t1) * 1000.0, 2)
    try:
        with open(py_out, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
    except OSError:
        pass
    if dump_dir:
        lines = ["=== %s pid %d: GUI thread blocked %.1f s%s; Python stacks of every thread"
                 % (time.strftime("%Y-%m-%d %H:%M:%S"), pid, age,
                    "" if started else " before its first beat (start-up)")]
        if "error" in stacks:
            lines.append("    unavailable: " + stacks["error"])
        for ident, frames in (stacks.get("threads") or {}).items():
            lines.append("--- thread %s%s" % (ident, " (GUI thread)" if ident == gui_thread else ""))
            lines.append(format_python_stack(frames).rstrip("\n"))
            if ident == gui_thread and "gui_native" in record:
                lines.append("  native stack of the GUI thread (its Python stack names no frame), newest first:")
                lines.extend("    " + line for line in record["gui_native"])
        try:
            os.makedirs(dump_dir, exist_ok=True)
            with open(os.path.join(dump_dir, "fault.log"), "a", encoding="utf-8") as handle:
                handle.write("\n".join(lines) + "\n")
        except OSError:
            pass
    return record


def _episode(pid, out, age, dump_dir, keep):
    """Native stacks into ``out`` and, with ``dump_dir``, the minidump and stacks beside it; returns the dump path."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    lines = ["=== native stacks of pid %d at %s, beat %.1f s old" % (pid, time.strftime("%H:%M:%S"), age)]
    dump(pid, lines.append)
    lines.append("=== end")
    episode = "\n".join(lines) + "\n"
    with open(out, "a", encoding="utf-8") as handle:
        handle.write(episode)
    if not dump_dir:
        return None
    os.makedirs(dump_dir, exist_ok=True)
    base = os.path.join(dump_dir, "hang-%d-%s" % (pid, stamp))
    try:
        # BUG-4109: only this episode. ``out`` is named by the pid or the log path, so it also holds older episodes
        # (an earlier process with the same pid, an earlier session); copying its tail read their stacks as this hang's.
        with open(base + ".txt", "w", encoding="utf-8") as dst:
            dst.write(episode[-200000:])
    except OSError:
        pass
    path = base + ".dmp" if write_minidump(pid, base + ".dmp") else None
    prune(dump_dir, keep)
    return path


def harness_paused(beat: str, now: float) -> bool:
    """BUG-4470: a check's own GUI-thread work (a changeset_canon comparison, 95 s on the pavilion) is not a product
    hang: True while the beat's harness file names a deadline still ahead. A missing or unreadable file is no pause,
    and the deadline bounds a harness that never removes its file."""
    try:
        with open(beat + HARNESS_SUFFIX, encoding="utf-8") as handle:
            until = float(json.load(handle).get("until", 0.0))
    except (OSError, ValueError, TypeError, AttributeError):
        return False
    return now < until


def hang_limit(hang_s: float, start_hang_s: float, started: bool) -> float:
    """BUG-4411 / Q-A7: the beat's age that is a hang. Until the GUI's first beat the start-up span (InitGui to the
    first event turn, ~4.4 s of CPU work, about twice that on a loaded machine) is not a hang below ``start_hang_s``."""
    return hang_s if started else max(hang_s, start_hang_s)


def watch(pid: int, beat: str, out: str, hang_s: float, dump_dir=None, ask: bool = False,
          restart_flag=None, keep: int = DEFAULT_KEEP, py_after: float = 0.0, py_out=None, gui_thread=None,
          machine_out=None, ask_after: float = 0.0, start_hang_s: float = 0.0) -> int:
    """Once per episode in which ``beat`` is older than ``hang_s`` (``start_hang_s`` until its first touch, BUG-4411):
    native stacks and a minidump, and (``ask``) once it
    is also older than ``ask_after`` the keep-waiting / restart question (D2, BUG-3851); with ``py_out``, once per
    episode older than ``py_after``: every thread's Python stack; with ``machine_out``, the watcher's own wait and read times and a machine sample (``WatchMeter``,
    BUG-2637). Exits with ``pid``."""
    import threading

    dumped = py_done = asked = started = False
    born = None  # the beat file's mtime as the launcher wrote it; the GUI's first beat changes it
    py_tries = 0
    python = bool(py_out) and py_after > 0
    unwinder = None  # BUG-2600: built while the target beats, reused by every episode
    box = None  # (thread, [answer]) while the question is on screen
    probe = image_path(pid) if machine_out else ""
    meter = WatchMeter(machine_out, pid, probe=DiskProbe(probe) if probe else None) if machine_out else None
    last = time.time()
    target = _hold(pid)  # BUG-3591: this process, even after its pid number is reused (the watcher exits with it)
    while _alive(pid, target):
        # BUG-2570/2585: 0.2 s polls with the 0.25 s beat catch a block at about py_after + 0.45 s at the latest
        pause = PY_POLL_S if python else 0.5 if box else 1.0
        if meter is not None:
            meter.flush()
            began = time.time()
        time.sleep(pause)
        now = time.time()
        slept, last = now - last, now
        if meter is not None:
            meter.note(began, pause, now)   # BUG-2637: a sleep that ends late is a watcher the machine starved
        try:
            mtime = os.path.getmtime(beat)
        except OSError:
            continue
        finally:
            if meter is not None:
                meter.note(now, 0.0)   # the beat file's stat: the watcher's own read
        age = now - mtime
        if harness_paused(beat, now):
            age = 0.0   # BUG-4470: the check's own deliberate block, marked by Gui/stall_monitor.harness_block
        born = mtime if born is None else born
        started = started or mtime != born
        limit = hang_limit(hang_s, start_hang_s, started)
        if slept > 5.0 and age >= limit:  # this process was suspended too (sleep/hibernate): not a hang
            try:
                os.utime(beat, None)
            except OSError:
                pass
            born = None  # the watcher's own touch is not the GUI's first beat
            continue
        if python:
            if age < py_after:
                py_done, py_tries = False, 0
                if unwinder is None:
                    unwinder = make_unwinder(pid)
            elif not py_done:
                # a failed read (it can race the target's module list) is tried again at the next poll, three times
                py_tries += 1
                read_at = time.time()
                record = _python_episode(pid, py_out, age, dump_dir, py_tries >= 3, gui_thread, unwinder,
                                         started=started)
                if meter is not None:
                    meter.note(read_at, 0.0)
                py_done = record is not None
                if record is not None and "error" in record:
                    unwinder = None  # rebuilt at the next poll the target beats in, not inside this block
        if age < limit:
            dumped = asked = False
            if box is not None:
                close_box(pid)
        else:
            if not dumped:
                dumped = True
                _episode(pid, out, age, dump_dir, keep)
            if ask and not asked and age >= ask_after:
                asked = True
                answer = []
                files = open_documents(beat)
                thread = threading.Thread(target=lambda: answer.append(ask_user(pid, age, files)), daemon=True)
                thread.start()
                box = (thread, answer)
        if box is not None and not box[0].is_alive():
            if box[1] and box[1][0]:
                restart_target(pid, restart_flag, open_documents(beat), target)
                return 0
            box = None
    return 0


def _main(argv) -> int:
    flags = {"--dump-dir": None, "--restart-flag": None, "--keep": str(DEFAULT_KEEP), "--py-after": "0",
             "--py-out": None, "--gui-thread": None, "--machine-out": None, "--ask-after": "0",
             "--start-hang-after": "0"}
    rest, ask, quiet, i = [], False, False, 1
    while i < len(argv):
        if argv[i] in flags:
            flags[argv[i]] = argv[i + 1]
            i += 2
        else:
            ask, quiet = ask or argv[i] == "--ask", quiet or argv[i] == "--quiet"
            if argv[i] not in ("--ask", "--quiet"):
                rest.append(argv[i])
            i += 1
    return watch(int(rest[1]), rest[2], rest[3], float(rest[4]), flags["--dump-dir"], ask and not quiet,
                 flags["--restart-flag"], int(flags["--keep"]), float(flags["--py-after"]), flags["--py-out"],
                 flags["--gui-thread"], flags["--machine-out"], float(flags["--ask-after"]),
                 float(flags["--start-hang-after"]))


if __name__ == "__main__":
    if len(sys.argv) >= 6 and sys.argv[1] == "--watch":
        sys.exit(_main(sys.argv))
    dump(int(sys.argv[1]), print)
