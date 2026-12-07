# SPDX-License-Identifier: LGPL-2.1-or-later
"""Operating-system resource containment for worker processes (§15.7, §21.1).

§15.7 requires the job manager to provide resource limits, and §21.1 repeats
it. A polling loop that notices a runaway after the fact is not a limit: by
the time a 90-second poll sees 60 GiB of resident memory the machine has
already paged itself to a standstill. The limit has to be one the kernel
refuses to exceed.

Two real mechanisms, one interface:

  * **Windows** -- a Job Object with ``ProcessMemoryLimit``,
    ``ActiveProcessLimit`` and ``PerJobUserTimeLimit``, created before the
    worker and assigned to it while it is still suspended, so the worker
    cannot execute a single instruction outside its container. The job also
    carries ``KILL_ON_JOB_CLOSE``, which is what makes a crashed *supervisor*
    safe: the kernel reaps the whole tree when the last handle closes, so an
    orphaned FoamCADCmd cannot outlive the manager that spawned it.
  * **POSIX** -- ``setrlimit`` for address space, CPU seconds, file size,
    process count and core dumps, applied in the child between ``fork`` and
    ``exec`` where the child cannot yet run worker code, plus ``setsid`` so
    the whole tree can be signalled as one group.

Where neither is available the guard degrades to :class:`NullGuard` and says
so through ``supported``; the supervisor keeps its wall-clock timeout, which
is enforced from the outside and needs no kernel cooperation. Nothing here
pretends to a containment it did not get.
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from dataclasses import dataclass
from typing import Any

from .protocol import ResourceLimits

_WINDOWS = os.name == "nt"

# -- Win32 constants ---------------------------------------------------------
_JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
_JOB_OBJECT_LIMIT_JOB_TIME = 0x00000004
_JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
_JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
_JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400
_JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x00000800
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000

_JOB_EXTENDED_LIMIT_INFORMATION = 9
_JOB_BASIC_ACCOUNTING_INFORMATION = 1

_CREATE_SUSPENDED = 0x00000004
_CREATE_NEW_PROCESS_GROUP = 0x00000200
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000
_CREATE_NO_WINDOW = 0x08000000
_DETACHED_PROCESS = 0x00000008

_THREAD_SUSPEND_RESUME = 0x0002
_TH32CS_SNAPTHREAD = 0x00000004


class LimitError(RuntimeError):
    """A requested containment could not be established."""


@dataclass(frozen=True)
class ResourceUsage:
    """What the kernel says the contained tree consumed."""

    supported: bool = False
    cpu_seconds: float = 0.0
    peak_memory_bytes: int = 0
    active_processes: int = 0
    total_processes: int = 0

    def to_dict(self) -> dict:
        return {
            "supported": self.supported,
            "cpu_seconds": round(self.cpu_seconds, 6),
            "peak_memory_bytes": self.peak_memory_bytes,
            "active_processes": self.active_processes,
            "total_processes": self.total_processes,
        }


class ResourceGuard:
    """Base guard: no containment beyond what the supervisor does itself."""

    mechanism = "none"
    supported = False

    def popen_kwargs(self) -> dict:
        """Extra keyword arguments the supervisor must pass to ``Popen``."""
        return {}

    def attach(self, process: Any) -> None:
        """Bind a freshly created process to the container and let it run."""

    def usage(self) -> ResourceUsage:
        return ResourceUsage()

    def violation(self) -> str:
        """A non-empty reason when the kernel enforced a limit, else ``""``."""
        return ""

    def terminate(self) -> None:
        """Kill everything inside the container."""

    def close(self) -> None:
        """Release handles. Must be safe to call twice."""

    def to_dict(self) -> dict:
        return {"mechanism": self.mechanism, "supported": self.supported}


class NullGuard(ResourceGuard):
    """Explicit 'no kernel containment here' marker, with a recorded reason."""

    def __init__(self, reason: str = "no OS containment mechanism available"):
        self.reason = reason

    def to_dict(self) -> dict:
        return super().to_dict() | {"reason": self.reason}


# ---------------------------------------------------------------------------
# Windows
# ---------------------------------------------------------------------------

if _WINDOWS:  # pragma: no branch - platform selection

    _SIZE_T = ctypes.c_size_t
    _ULONG_PTR = ctypes.c_size_t

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", ctypes.c_uint32),
            ("MinimumWorkingSetSize", _SIZE_T),
            ("MaximumWorkingSetSize", _SIZE_T),
            ("ActiveProcessLimit", ctypes.c_uint32),
            ("Affinity", _ULONG_PTR),
            ("PriorityClass", ctypes.c_uint32),
            ("SchedulingClass", ctypes.c_uint32),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", _SIZE_T),
            ("JobMemoryLimit", _SIZE_T),
            ("PeakProcessMemoryUsed", _SIZE_T),
            ("PeakJobMemoryUsed", _SIZE_T),
        ]

    class _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("TotalUserTime", ctypes.c_longlong),
            ("TotalKernelTime", ctypes.c_longlong),
            ("ThisPeriodTotalUserTime", ctypes.c_longlong),
            ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
            ("TotalPageFaultCount", ctypes.c_uint32),
            ("TotalProcesses", ctypes.c_uint32),
            ("ActiveProcesses", ctypes.c_uint32),
            ("TotalTerminatedProcesses", ctypes.c_uint32),
        ]

    class _THREADENTRY32(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.c_uint32),
            ("cntUsage", ctypes.c_uint32),
            ("th32ThreadID", ctypes.c_uint32),
            ("th32OwnerProcessID", ctypes.c_uint32),
            ("tpBasePri", ctypes.c_long),
            ("tpDeltaPri", ctypes.c_long),
            ("dwFlags", ctypes.c_uint32),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    def _check(result, function, arguments):  # noqa: ANN001 - ctypes errcheck
        if not result:
            raise ctypes.WinError(ctypes.get_last_error())
        return result

    _kernel32.CreateJobObjectW.restype = ctypes.c_void_p
    _kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    _kernel32.CreateJobObjectW.errcheck = _check
    _kernel32.SetInformationJobObject.restype = ctypes.c_int
    _kernel32.SetInformationJobObject.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32
    ]
    _kernel32.QueryInformationJobObject.restype = ctypes.c_int
    _kernel32.QueryInformationJobObject.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    _kernel32.AssignProcessToJobObject.restype = ctypes.c_int
    _kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    _kernel32.TerminateJobObject.restype = ctypes.c_int
    _kernel32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    _kernel32.CloseHandle.restype = ctypes.c_int
    _kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    _kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    _kernel32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    _kernel32.Thread32First.restype = ctypes.c_int
    _kernel32.Thread32First.argtypes = [ctypes.c_void_p, ctypes.POINTER(_THREADENTRY32)]
    _kernel32.Thread32Next.restype = ctypes.c_int
    _kernel32.Thread32Next.argtypes = [ctypes.c_void_p, ctypes.POINTER(_THREADENTRY32)]
    # A snapshot traversal is a sequence of tiny, nonblocking reads. WinDLL
    # releases/reacquires the GIL for every entry; in an embedded Qt session
    # thousands of entries can each wait behind GUI Python callbacks. On the
    # supported 64-bit Windows build retain the GIL for these individual reads
    # (the Python loop still yields normally). Do not use this for waits/I/O.
    _thread_snapshot = (ctypes.PyDLL('kernel32', use_last_error=True)
                        if ctypes.sizeof(ctypes.c_void_p) == 8 else _kernel32)
    for _name in ('Thread32First', 'Thread32Next'):
        _function = getattr(_thread_snapshot, _name)
        _function.restype = ctypes.c_int
        _function.argtypes = [ctypes.c_void_p, ctypes.POINTER(_THREADENTRY32)]
    _kernel32.OpenThread.restype = ctypes.c_void_p
    _kernel32.OpenThread.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    _kernel32.ResumeThread.restype = ctypes.c_uint32
    _kernel32.ResumeThread.argtypes = [ctypes.c_void_p]

    _INVALID_HANDLE = ctypes.c_void_p(-1).value

    def _resume_process(pid: int) -> None:
        """Resume the single thread of a process created ``CREATE_SUSPENDED``."""
        snapshot = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPTHREAD, 0)
        if not snapshot or snapshot == _INVALID_HANDLE:
            raise LimitError("could not snapshot threads to resume the worker")
        try:
            entry = _THREADENTRY32()
            entry.dwSize = ctypes.sizeof(_THREADENTRY32)
            deadline = time.monotonic()+5.0
            more = _thread_snapshot.Thread32First(snapshot, ctypes.byref(entry))
            while more:
                if time.monotonic() > deadline:
                    raise LimitError('Timed out finding the suspended worker thread')
                if entry.th32OwnerProcessID == pid:
                    thread = _kernel32.OpenThread(
                        _THREAD_SUSPEND_RESUME, False, entry.th32ThreadID
                    )
                    if thread:
                        try:
                            if _kernel32.ResumeThread(thread) != 0xFFFFFFFF:
                                return  # CREATE_SUSPENDED has one initial thread.
                        finally:
                            _kernel32.CloseHandle(thread)
                entry = _THREADENTRY32()
                entry.dwSize = ctypes.sizeof(_THREADENTRY32)
                more = _thread_snapshot.Thread32Next(snapshot, ctypes.byref(entry))
            raise LimitError(f"no thread of process {pid} could be resumed")
        finally:
            _kernel32.CloseHandle(snapshot)

    class WindowsJobGuard(ResourceGuard):
        """A Windows Job Object sized from :class:`ResourceLimits`."""

        mechanism = "windows-job-object"

        def __init__(self, limits: ResourceLimits):
            self.limits = limits
            self.supported = True
            self._handle = _kernel32.CreateJobObjectW(None, None)
            self._closed = False
            self._terminated = False
            try:
                self._apply()
            except Exception:
                self.close()
                raise

        def _apply(self) -> None:
            info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            basic = info.BasicLimitInformation
            basic.LimitFlags = (
                _JOB_OBJECT_LIMIT_PROCESS_MEMORY
                | _JOB_OBJECT_LIMIT_JOB_MEMORY
                | _JOB_OBJECT_LIMIT_ACTIVE_PROCESS
                | _JOB_OBJECT_LIMIT_JOB_TIME
                | _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                | _JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION
            )
            basic.ActiveProcessLimit = int(self.limits.process_count)
            # 100 ns units, and the job clock counts every process in the job.
            basic.PerJobUserTimeLimit = int(self.limits.cpu_seconds * 10_000_000)
            info.BasicLimitInformation = basic
            info.ProcessMemoryLimit = int(self.limits.memory_bytes)
            info.JobMemoryLimit = int(self.limits.memory_bytes)
            ok = _kernel32.SetInformationJobObject(
                self._handle,
                _JOB_EXTENDED_LIMIT_INFORMATION,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if not ok:
                raise LimitError(
                    f"SetInformationJobObject failed: {ctypes.WinError(ctypes.get_last_error())}"
                )

        def popen_kwargs(self) -> dict:
            # Suspended, so assignment happens before the first instruction.
            # A new process group so CTRL_BREAK reaches the tree if the job
            # object is ever unavailable. DETACHED_PROCESS rather than
            # CREATE_NO_WINDOW: the latter still allocates a console, and the
            # ``conhost.exe`` that comes with it lands inside the job and is
            # counted against ``ActiveProcessLimit`` -- a worker would be
            # accused of spawning a child it never asked for. A worker's
            # stdout and stderr are pipes; it has no use for a console.
            # Breakaway is explicitly NOT granted: it may not leave its job.
            return {
                "creationflags": (
                    _CREATE_SUSPENDED | _CREATE_NEW_PROCESS_GROUP | _DETACHED_PROCESS
                )
            }

        def attach(self, process: Any) -> None:
            handle = int(process._handle)  # noqa: SLF001 - the documented Popen handle
            if not _kernel32.AssignProcessToJobObject(self._handle, ctypes.c_void_p(handle)):
                error = ctypes.WinError(ctypes.get_last_error())
                # Leave the worker suspended and kill it: running it outside
                # its container would be worse than failing the job.
                try:
                    process.kill()
                except OSError:
                    pass
                raise LimitError(f"AssignProcessToJobObject failed: {error}")
            _resume_process(process.pid)

        def _extended(self) -> "_JOBOBJECT_EXTENDED_LIMIT_INFORMATION | None":
            info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            returned = ctypes.c_uint32(0)
            ok = _kernel32.QueryInformationJobObject(
                self._handle, _JOB_EXTENDED_LIMIT_INFORMATION,
                ctypes.byref(info), ctypes.sizeof(info), ctypes.byref(returned),
            )
            return info if ok else None

        def usage(self) -> ResourceUsage:
            if self._closed:
                return ResourceUsage()
            accounting = _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
            returned = ctypes.c_uint32(0)
            ok = _kernel32.QueryInformationJobObject(
                self._handle, _JOB_BASIC_ACCOUNTING_INFORMATION,
                ctypes.byref(accounting), ctypes.sizeof(accounting), ctypes.byref(returned),
            )
            extended = self._extended()
            if not ok or extended is None:
                return ResourceUsage(supported=True)
            cpu = (accounting.TotalUserTime + accounting.TotalKernelTime) / 10_000_000
            return ResourceUsage(
                supported=True,
                cpu_seconds=cpu,
                peak_memory_bytes=int(extended.PeakJobMemoryUsed),
                active_processes=int(accounting.ActiveProcesses),
                total_processes=int(accounting.TotalProcesses),
            )

        def violation(self) -> str:
            if self._closed:
                return ""
            usage = self.usage()
            if usage.peak_memory_bytes >= self.limits.memory_bytes:
                return "job-object memory limit reached"
            if usage.cpu_seconds >= self.limits.cpu_seconds:
                return "job-object CPU-time limit reached"
            return ""

        def terminate(self) -> None:
            if not self._closed and self._handle:
                self._terminated = True
                _kernel32.TerminateJobObject(self._handle, 1)

        def close(self) -> None:
            if not self._closed and self._handle:
                _kernel32.CloseHandle(ctypes.c_void_p(self._handle))
            self._closed = True
            self._handle = None

        def to_dict(self) -> dict:
            return super().to_dict() | {
                "process_memory_limit": int(self.limits.memory_bytes),
                "active_process_limit": int(self.limits.process_count),
                "job_cpu_seconds": float(self.limits.cpu_seconds),
                "kill_on_job_close": True,
            }


# ---------------------------------------------------------------------------
# POSIX
# ---------------------------------------------------------------------------


def rlimit_plan(limits: ResourceLimits, resource_module: Any) -> tuple[tuple[int, int], ...]:
    """The ``(which, value)`` pairs a POSIX guard applies between fork and exec.

    Split out of the ``preexec_fn`` deliberately. Everything inside that
    callback runs after ``fork`` in a single-threaded child, where a failure is
    invisible, unloggable and untestable -- so the part that *decides* the
    limits is a pure function of the request and the platform's constants, and
    only the two syscalls are left on the other side of the fork. It takes the
    module rather than importing one so the plan can be checked on a host that
    has no ``resource`` module at all, which is the host this is developed on.
    """
    if not isinstance(limits, ResourceLimits):
        raise LimitError("resource limits are required to plan rlimits")
    pairs: list[tuple[int, int]] = []
    for name, value in (
        # +1 second: RLIMIT_CPU fires SIGXCPU at the soft limit, and a worker
        # that is exactly at its accounted budget should be killed by the
        # supervisor's own CPU check with a reason attached, not by a signal
        # with none.
        ("RLIMIT_CPU", int(limits.cpu_seconds) + 1),
        ("RLIMIT_AS", int(limits.memory_bytes)),
        ("RLIMIT_DATA", int(limits.memory_bytes)),
        # File size is bounded well above the output quota: the quota is the
        # policy, and this is only the backstop that stops a single runaway
        # write from filling the volume before the quota is ever evaluated.
        ("RLIMIT_FSIZE", max(int(limits.output_bytes) * 64, 1 << 26)),
        # No core dumps: a worker's address space may hold customer geometry,
        # and §21.2 keeps geometry local and unshared. A multi-gigabyte core
        # file written into the workspace is also its own denial of service.
        ("RLIMIT_CORE", 0),
        ("RLIMIT_NPROC", int(limits.process_count)),
    ):
        which = getattr(resource_module, name, None)
        if which is not None:
            pairs.append((int(which), value))
    return tuple(pairs)


def clamp_rlimit(value: int, hard: int, infinity: int) -> int:
    """Never *raise* a limit: an unprivileged process cannot, and trying fails.

    ``setrlimit`` refuses to increase a hard limit without ``CAP_SYS_RESOURCE``,
    and the call raising means *none* of the limits after it in the list get
    applied. Clamping to the inherited ceiling keeps the containment that is
    achievable instead of losing all of it to one impossible request.
    """
    if hard == infinity:
        return int(value)
    return min(int(value), int(hard))


class PosixRlimitGuard(ResourceGuard):
    """``setrlimit`` applied between ``fork`` and ``exec``."""

    mechanism = "posix-rlimit"

    def __init__(self, limits: ResourceLimits, resource_module: Any = None):
        if resource_module is None:
            import resource  # noqa: PLC0415 - POSIX only

            resource_module = resource
        self._resource = resource_module
        self.limits = limits
        self.supported = True
        self._pid: int | None = None

    def plan(self) -> tuple[tuple[int, int], ...]:
        return rlimit_plan(self.limits, self._resource)

    def _apply_in_child(self) -> None:
        resource = self._resource
        # New session, so the whole tree can be signalled as one group even
        # when the container itself is unavailable.
        setsid = getattr(os, "setsid", None)
        if setsid is not None:
            setsid()
        for which, value in self.plan():
            try:
                _soft, hard = resource.getrlimit(which)
                ceiling = clamp_rlimit(value, hard, resource.RLIM_INFINITY)
                resource.setrlimit(which, (ceiling, ceiling))
            except (ValueError, OSError):
                # One refused limit must not cost the rest of them.
                continue

    def popen_kwargs(self) -> dict:
        return {"preexec_fn": self._apply_in_child}

    def attach(self, process: Any) -> None:
        self._pid = process.pid

    def usage(self) -> ResourceUsage:
        if self._pid is None:
            return ResourceUsage(supported=True)
        try:
            import psutil  # noqa: PLC0415

            root = psutil.Process(self._pid)
            family = [root, *root.children(recursive=True)]
            cpu = sum(sum(item.cpu_times()[:2]) for item in family)
            memory = sum(item.memory_info().rss for item in family)
            return ResourceUsage(True, cpu, memory, len(family), len(family))
        except Exception:  # noqa: BLE001 - accounting is best effort off Windows
            return ResourceUsage(supported=True)

    def terminate(self) -> None:  # pragma: no cover - POSIX path
        if self._pid is None:
            return
        import signal  # noqa: PLC0415

        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(self._pid, sig)
            except OSError:
                return

    def to_dict(self) -> dict:
        return super().to_dict() | {
            "address_space_bytes": int(self.limits.memory_bytes),
            "cpu_seconds": float(self.limits.cpu_seconds),
            "process_count": int(self.limits.process_count),
        }


def create_guard(limits: ResourceLimits, *, allow_null: bool = True) -> ResourceGuard:
    """Return the strongest guard this platform can actually provide.

    ``allow_null=False`` makes the absence of kernel containment an error,
    which is what a certified unattended job wants: §21.1's "apply operation
    timeouts and resource limits" is not satisfied by a best effort.
    """
    if not isinstance(limits, ResourceLimits):
        raise LimitError("resource limits are required to build a guard")
    if _WINDOWS:
        try:
            return WindowsJobGuard(limits)
        except Exception as exc:  # noqa: BLE001 - degrade explicitly, never silently
            if not allow_null:
                raise LimitError(f"Windows Job Object unavailable: {exc}") from exc
            return NullGuard(f"Windows Job Object unavailable: {exc}")
    if sys.platform != "win32":
        try:
            return PosixRlimitGuard(limits)
        except Exception as exc:  # noqa: BLE001
            if not allow_null:
                raise LimitError(f"POSIX rlimits unavailable: {exc}") from exc
            return NullGuard(f"POSIX rlimits unavailable: {exc}")
    if not allow_null:
        raise LimitError("no OS containment mechanism on this platform")
    return NullGuard()
