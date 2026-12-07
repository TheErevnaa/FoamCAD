# SPDX-License-Identifier: LGPL-2.1-or-later
"""Exit when the process that started this one is gone (PLAN-019 BUG-2235).

A pool worker serves until a shutdown request or its idle timeout, so a worker whose GUI crashed or was killed
stayed alive, held `bin/FoamCADCmd.exe` and blocked the next build. The pool sets ``FOAMCAD_PARENT_PID`` and the
worker entry starts `watch_parent`, a daemon thread that polls the parent and calls `on_gone` (default
`os._exit(0)`) once it ends. On Windows the parent is held by a handle opened at start-up
(OpenProcess + WaitForSingleObject), so a reused process id cannot be mistaken for it. The Job Object that the
supervisor assigns at spawn (KILL_ON_JOB_CLOSE) is the first line of defence; this covers a worker that was not
contained (no OS limits, a failed assignment) or is stuck in native code the job did not reach.
"""
from __future__ import annotations

import os
import threading
import time

ENV = "FOAMCAD_PARENT_PID"
#: Seconds between two checks. A dead parent is noticed within this long.
POLL_SECONDS = 1.0

_SYNCHRONIZE = 0x00100000
_WAIT_OBJECT_0 = 0


class ParentHandle:
    """The parent process, held open so that waiting on it is not fooled by pid reuse."""

    def __init__(self, pid: int):
        self.pid = int(pid)
        self._handle = None
        self._kernel32 = None
        if os.name == "nt":
            import ctypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            kernel32.WaitForSingleObject.restype = ctypes.c_uint32
            kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            self._kernel32 = kernel32
            self._handle = kernel32.OpenProcess(_SYNCHRONIZE, 0, self.pid)  # None: the process is already gone

    def gone(self) -> bool:
        """True once the parent has ended."""
        if os.name == "nt":
            if not self._handle:
                return True
            return self._kernel32.WaitForSingleObject(self._handle, 0) == _WAIT_OBJECT_0
        try:
            os.kill(self.pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        return False

    def close(self) -> None:
        if self._handle:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None


def parent_pid_from_environment(environ=None) -> int | None:
    value = (os.environ if environ is None else environ).get(ENV, "")
    try:
        pid = int(value)
    except ValueError:
        return None
    return pid if pid > 0 else None


def watch_parent(pid: int, on_gone=None, *, poll: float = POLL_SECONDS) -> threading.Thread:
    """Start a daemon thread that calls `on_gone()` (default: exit this process at once) when `pid` ends."""
    handle = ParentHandle(pid)

    def default_exit():
        os._exit(0)

    callback = on_gone or default_exit

    def loop():
        while not handle.gone():
            time.sleep(poll)
        handle.close()
        callback()

    thread = threading.Thread(target=loop, name="FoamCAD-parent-watch", daemon=True)
    thread.start()
    return thread
