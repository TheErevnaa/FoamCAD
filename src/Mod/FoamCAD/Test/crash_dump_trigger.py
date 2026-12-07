# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-100: deliberately crash FoamCAD.exe so its minidump capture can be checked.

TEST ONLY. Run as a macro by a FoamCAD.exe the caller launched itself, with
FOAMCAD_USER_HOME pointing at a throw-away profile:

    FOAMCAD_CRASH_MODE=av|heap|abort|terminate|heaplock FOAMCAD_USER_HOME=<tmp> FoamCAD.exe crash_dump_trigger.py

Not named *_check.py on purpose: run_checks.py must not run it under FoamCADCmd.

``av``   -- an unhandled access violation: strlen(NULL) on a fresh native
            thread, which has no SEH translator or try frame to catch it, so
            it reaches the unhandled-exception filter.
``heap`` -- a real double free on a private heap; ntdll reports
            STATUS_HEAP_CORRUPTION (0xC0000374) and fails fast, which only the
            vectored handler sees.

``heaplock``  -- an access violation on a thread that owns the process heap lock, like a fault inside
                 malloc (BUG-2070): the dump must still be written although the writer cannot allocate.
``abort``     -- ucrtbase abort(): the CRT raises SIGABRT, then fails fast with 0xC0000409 (BUG-1632).
``terminate`` -- std::terminate(): the handler FoamCAD.exe installed runs, then abort() (BUG-1632).

The process dies; the result is the crash-<pid>-*.dmp and the fault.log line
in <FOAMCAD_USER_HOME>/.../Diagnostics, read by the caller
(Distribution/crash_dump_evidence.py).
"""

import ctypes
import os
import time
from ctypes import wintypes

MODE = os.environ.get("FOAMCAD_CRASH_MODE", "")

if MODE in ("av", "heap", "abort", "terminate", "heaplock"):
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    # No WER dialog for this process only, so the crashed GUI exits by itself.
    kernel32.SetErrorMode(0x0001 | 0x0002)  # SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX
    if MODE in ("av", "heaplock"):
        kernel32.CreateThread.restype = wintypes.HANDLE
        kernel32.CreateThread.argtypes = (ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
                                          ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p)
        entry = ctypes.cast(ctypes.CDLL("ucrtbase").strlen, ctypes.c_void_p).value
        if MODE == "heaplock":
            # BUG-2070: a fault inside malloc happens on a thread that owns the process heap lock, and
            # MiniDumpWriteDump (RtlAllocateHeap) then waits for that lock forever. Reproduce it with a
            # native thread (x64 stub) that takes the lock with HeapLock and then reads address 0.
            kernel32.GetProcessHeap.restype = ctypes.c_void_p
            kernel32.GetProcAddress.restype = ctypes.c_void_p
            kernel32.GetProcAddress.argtypes = (wintypes.HMODULE, ctypes.c_char_p)
            kernel32.GetModuleHandleW.restype = wintypes.HMODULE
            kernel32.VirtualAlloc.restype = ctypes.c_void_p
            kernel32.VirtualAlloc.argtypes = (ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD)
            lock = kernel32.GetProcAddress(kernel32.GetModuleHandleW("kernel32.dll"), b"HeapLock")
            stub = (bytes.fromhex("4883EC28" "48B8") + lock.to_bytes(8, "little")
                    + bytes.fromhex("48B9") + kernel32.GetProcessHeap().to_bytes(8, "little")
                    + bytes.fromhex("FFD0" "4883C428" "31C0" "8B00"))
                    # sub rsp,28h; call HeapLock(heap); add rsp,28h; xor eax,eax; mov eax,[rax]. The stub has no
                    # unwind info, so it must fault as a leaf (RSP at the return address) or dispatch cannot unwind.
            entry = kernel32.VirtualAlloc(None, 4096, 0x3000, 0x40)  # commit|reserve, execute+read+write
            ctypes.memmove(entry, stub, len(stub))
        kernel32.CreateThread(None, 0, entry, None, 0, None)
        time.sleep(30)
    elif MODE == "abort":
        ctypes.CDLL("ucrtbase").abort()
        time.sleep(30)
    elif MODE == "terminate":
        ctypes.CDLL("ucrtbase").terminate()  # vcruntime140 does not export std::terminate; ucrtbase does
        time.sleep(30)
    else:
        kernel32.HeapCreate.restype = wintypes.HANDLE
        kernel32.HeapCreate.argtypes = (wintypes.DWORD, ctypes.c_size_t, ctypes.c_size_t)
        kernel32.HeapAlloc.restype = ctypes.c_void_p
        kernel32.HeapAlloc.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.c_size_t)
        kernel32.HeapFree.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p)
        heap = kernel32.HeapCreate(0, 0, 0)
        block = kernel32.HeapAlloc(heap, 0, 64)
        kernel32.HeapFree(heap, 0, block)
        kernel32.HeapFree(heap, 0, block)
        time.sleep(30)
