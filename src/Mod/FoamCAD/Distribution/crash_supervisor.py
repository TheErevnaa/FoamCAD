# SPDX-License-Identifier: LGPL-2.1-or-later
"""Out-of-process crash-dump guarantee for harness runs (BUG-1632).

``MainGui.cpp`` writes ``crash-<pid>-<time>.dmp`` from an unhandled-exception
filter, a vectored heap handler and abort / terminate / invalid-parameter
handlers. A *fail-fast* (``__fastfail``: a ``/GS`` cookie failure, a segment-heap
metadata check, ``abort()`` after the handlers were replaced) ends the process
with ``0xC0000409`` straight from the kernel transition: no in-process handler
can run, by design. A debugger still receives the exception, so a session that
must not die without evidence attaches this supervisor to the process::

    from crash_supervisor import attach
    watch = attach(proc.pid, dump_folder)      # right after Popen
    ...
    dumps = watch.finish()                     # [Path, ...]

``attach`` uses ``DebugActiveProcess`` on a worker thread; the process keeps
running normally (kill-on-exit off). Every first-chance exception is passed back
as unhandled at once; only a fatal one (fail-fast 0xC0000409, heap corruption
0xC0000374, 0xC0000602, or any second-chance NT error) is dumped with a
``MiniDumpWriteDump`` that carries the faulting thread's exception record and
context, so ``crash_dump_evidence.py --read`` walks the stack as for an
in-process dump. Windows only; no effect (``attach`` returns an inert watch)
elsewhere.

Run ``python Distribution/crash_supervisor.py --selftest`` to prove it: a child
interpreter calls ``abort()`` through the UCRT (a fail-fast) and the supervisor
must produce a dump whose exception code is 0xC0000409.
"""

from __future__ import annotations

import os
import struct
import sys
import threading
import time
from pathlib import Path

FATAL_CODES = {0xC0000409, 0xC0000374, 0xC0000602}
DBG_CONTINUE = 0x00010002
DBG_EXCEPTION_NOT_HANDLED = 0x80010001
EXCEPTION_DEBUG_EVENT, CREATE_PROCESS_DEBUG_EVENT, EXIT_PROCESS_DEBUG_EVENT, LOAD_DLL_DEBUG_EVENT = 1, 3, 5, 6
BREAKPOINT = 0x80000003
CONTEXT_ALL_AMD64 = 0x10001F
#: DataSegs | HandleData | UnloadedModules | IndirectlyReferencedMemory | FullMemoryInfo | ThreadInfo
DUMP_TYPE = 0x1 | 0x4 | 0x20 | 0x40 | 0x800 | 0x1000
PROCESS_ALL_ACCESS = 0x1FFFFF
THREAD_ALL_ACCESS = 0x1FFFFF
MEM_COMMIT_RESERVE = 0x3000
PAGE_READWRITE = 0x04


def is_fatal(code: int, first_chance: bool) -> bool:
    """A debug exception worth a dump: a fail-fast class code, or any unhandled NT error."""
    code &= 0xFFFFFFFF
    return code in FATAL_CODES or (not first_chance and (code & 0xC0000000) == 0xC0000000)


class Watch:
    """The result handle of :func:`attach`."""

    def __init__(self, pid: int, folder: Path):
        self.pid, self.folder = pid, Path(folder)
        self.dumps: list[Path] = []
        self.error = ""
        self.attached = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def finish(self, timeout: float = 30.0) -> list[Path]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
        return list(self.dumps)


def attach(pid: int, folder, wait_attached: float = 10.0) -> Watch:
    watch = Watch(pid, Path(folder))
    if os.name != "nt":
        return watch
    watch.folder.mkdir(parents=True, exist_ok=True)
    watch._thread = threading.Thread(target=_loop, args=(watch,), name=f"crash-supervisor-{pid}", daemon=True)
    watch._thread.start()
    watch.attached.wait(wait_attached)
    return watch


def _loop(watch: Watch) -> None:  # pragma: no cover - needs a live debuggee
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenThread.restype = wintypes.HANDLE
    k32.VirtualAllocEx.restype = ctypes.c_void_p
    k32.VirtualAllocEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
    k32.WriteProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                       ctypes.c_void_p]
    k32.GetThreadContext.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.WaitForDebugEvent.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    k32.ContinueDebugEvent.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    pid = watch.pid
    process = k32.OpenProcess(PROCESS_ALL_ACCESS, False, pid)
    if not process:
        watch.error = f"OpenProcess failed ({ctypes.get_last_error()})"
        watch.attached.set()
        return
    if not k32.DebugActiveProcess(pid):
        watch.error = f"DebugActiveProcess failed ({ctypes.get_last_error()})"
        watch.attached.set()
        k32.CloseHandle(process)
        return
    k32.DebugSetProcessKillOnExit(False)
    watch.attached.set()

    event = (ctypes.c_ubyte * 192)()  # DEBUG_EVENT: 3 DWORDs, 4 bytes padding, a 160-byte union (x64)
    dumped = False
    try:
        while not watch._stop.is_set():
            if not k32.WaitForDebugEvent(ctypes.addressof(event), 250):
                if k32.WaitForSingleObject(process, 0) == 0:
                    break
                continue
            raw = bytes(event)
            kind, event_pid, tid = struct.unpack_from("<III", raw, 0)
            status = DBG_CONTINUE
            if kind in (CREATE_PROCESS_DEBUG_EVENT, LOAD_DLL_DEBUG_EVENT):
                handle = struct.unpack_from("<Q", raw, 16)[0]  # union starts at offset 16 (x64); hFile first
                if handle and handle != 0xFFFFFFFFFFFFFFFF:
                    k32.CloseHandle(handle)
            elif kind == EXCEPTION_DEBUG_EVENT:
                # EXCEPTION_RECORD at 16 (union is 8-aligned): code, flags, next, address, nparams, info[15]
                code, flags = struct.unpack_from("<II", raw, 16)
                first_chance = struct.unpack_from("<I", raw, 16 + 152)[0] != 0
                status = DBG_CONTINUE if code == BREAKPOINT else DBG_EXCEPTION_NOT_HANDLED
                if not dumped and code != BREAKPOINT and is_fatal(code, first_chance):
                    dumped = True
                    try:
                        _dump(k32, wintypes, process, pid, tid, raw[16:16 + 152], watch)
                    except Exception as exc:  # noqa: BLE001 - never lose the process over a dump failure
                        watch.error = f"dump failed: {exc!r}"
            k32.ContinueDebugEvent(event_pid, tid, status)
            if kind == EXIT_PROCESS_DEBUG_EVENT:
                break
    finally:
        k32.DebugActiveProcessStop(pid)
        k32.CloseHandle(process)


def _dump(k32, wintypes, process, pid, tid, record: bytes, watch: Watch) -> None:  # pragma: no cover
    import ctypes
    import msvcrt

    thread = k32.OpenThread(THREAD_ALL_ACCESS, False, tid)
    raw = ctypes.create_string_buffer(1232 + 16)
    address = (ctypes.addressof(raw) + 15) & ~15
    struct.pack_into("<I", raw, address - ctypes.addressof(raw) + 48, CONTEXT_ALL_AMD64)
    if not thread or not k32.GetThreadContext(thread, ctypes.c_void_p(address)):
        raise OSError("GetThreadContext failed")
    context = ctypes.string_at(address, 1232)
    # EXCEPTION_POINTERS { record*, context* } + record + context, copied into the debuggee.
    block = k32.VirtualAllocEx(process, None, 4096, MEM_COMMIT_RESERVE, PAGE_READWRITE)
    if not block:
        raise OSError("VirtualAllocEx failed")
    record_at, context_at = block + 16, block + 176  # record is 152 bytes; CONTEXT needs 16-byte alignment
    payload = struct.pack("<QQ", record_at, context_at) + record.ljust(160, b"\0")[:160] + context
    if not k32.WriteProcessMemory(process, block, payload, len(payload), None):
        raise OSError("WriteProcessMemory failed")

    class ExceptionInformation(ctypes.Structure):
        _pack_ = 4
        _fields_ = [("ThreadId", wintypes.DWORD), ("ExceptionPointers", ctypes.c_void_p),
                    ("ClientPointers", wintypes.BOOL)]

    info = ExceptionInformation(tid, block, True)
    path = watch.folder / f"crash-{pid}-{time.strftime('%Y%m%d-%H%M%S')}-supervisor.dmp"
    dbghelp = ctypes.WinDLL("dbghelp")
    with open(path, "wb") as handle:
        ok = dbghelp.MiniDumpWriteDump(process, pid, msvcrt.get_osfhandle(handle.fileno()), DUMP_TYPE,
                                       ctypes.byref(info), None, None)
    if not ok:
        raise OSError(f"MiniDumpWriteDump failed ({ctypes.get_last_error()})")
    k32.CloseHandle(thread)
    watch.dumps.append(path)


def selftest(folder: Path) -> int:  # pragma: no cover - runs a child process
    import subprocess

    child = subprocess.Popen([sys.executable, "-c",
                              "import time,ctypes;time.sleep(2);ctypes.CDLL('ucrtbase').abort()"])
    watch = attach(child.pid, folder)
    code = child.wait(60)
    dumps = watch.finish()
    print(f"child exit {code & 0xFFFFFFFF:#x}; dumps {[str(d) for d in dumps]}; error {watch.error!r}")
    if not dumps:
        return 1
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from crash_dump_evidence import Minidump

    exception = Minidump(dumps[0]).exception
    print("dump exception code:", hex(exception["code"]) if exception else None)
    return 0 if exception and exception["code"] == 0xC0000409 else 1


if __name__ == "__main__":  # pragma: no cover
    import tempfile

    if "--selftest" in sys.argv:
        raise SystemExit(selftest(Path(tempfile.mkdtemp(prefix="crash-supervisor-"))))
    print(__doc__)
