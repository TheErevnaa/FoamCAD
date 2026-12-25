# SPDX-License-Identifier: LGPL-2.1-or-later
"""GUI-thread stall monitor (responsive-execution plan, milestone A).

Logs every interval in which the Qt GUI thread did not service its event loop
for longer than a threshold (default 100 ms), with the Python stack of the
blocked thread.

Why it is built this way. The measurement is a heartbeat ``QTimer`` on the GUI
thread: its lateness is the stall, and it needs no other thread, so a native call
holding the GIL (an OCCT Boolean, a tessellation) cannot hide it. The stack comes
from a small Python watcher thread that samples the GUI thread's frame
(``sys._current_frames``) once per stall episode. If native code holds the GIL for
the whole block, the watcher only runs when the call returns, so the stack is the
Python frame that made the call (or the line just after it), not a native frame.
That is enough to name the offender, and unlike ``faulthandler.dump_traceback_later``
re-armed every tick it cannot crash the process: that variant killed the GUI
(access violation) during a long offloaded job with many live threads.

Stage attribution (PLAN-015 W3, N9-19). A stall says *that* the GUI thread was
blocked and, at best, the Python frame that made the call. Latency work also needs
*which pipeline stage and which owner* spent the time: input -> resolve ->
serialize -> queue -> compute -> transfer -> reconcile -> commit -> tessellate ->
display. Product code wraps a stage in
``with stall_monitor.stage("serialize", "preview_jobs._save_scoped"):`` (a shared
no-op when no monitor runs). Every stall event then carries the stages whose
exclusive time overlaps it, and ``breakdown(t0, t1)`` gives the same answer for
any window (a scenario, a budget miss). Worker-side time
(``record(..., off_gui=True)``) is kept but never counted as GUI blocking.

Hang capture (BUG-1536). A stall that lasts ``hang_ms`` (default 20 s) writes one
``kind: "hang"`` record per episode with every thread's Python stack and the open
stages, from the watcher thread. If native code holds the GIL the watcher cannot
run (FoamCAD's C++ calls such as ``newDocument`` do hold it: the record is then written only
after the call returns, flagged ``watcher_starved_ms``, and its GUI stack is the one after the
hang), so FOAMCAD_STALL_NATIVE=1 starts ``Gui/native_stacks.py --watch`` as a separate process:
the GUI tick touches ``<log>.beat`` once a second and, when it is older than ``hang_ms``, the
watcher writes the *native* stack of every thread to ``<log>.native.txt`` without touching the
target's Python state. FOAMCAD_STALL_NATIVE=faulthandler keeps the old in-process
``NativeHangWatchdog`` (faulthandler's C watchdog, Python stacks, re-armed once a second): it
can fault inside CPython when another Python thread runs while it dumps (BUG-1751, crash dump
2026-10-24 07:11), so it is for a hang that holds the GIL only. The stall stacks themselves are
one atomic ``faulthandler.dump_traceback``, but see below.

No in-process Python stacks by default (BUG-1751/1632). Every way of reading another thread's frames
(``sys._current_frames``, ``traceback.walk_stack``, faulthandler's watchdog and ``dump_traceback``) walks
the thread list of the interpreter, and in this process that walk faults: four crash dumps, the last one
(2026-10-24 22:15, ``PYTHONMALLOC=debug`` run of the assembly check) inside ``dump_frame`` called from
``snapshot_thread_stack`` on the watcher thread. A stall record therefore carries the stage breadcrumbs
(``stage``/``record``) and the open stages, and a hang the out-of-process native stacks;
``FOAMCAD_STALL_STACKS=1`` turns the in-process sampler back on for a session that can afford a crash.

Not covered: a stall that began and ended between two ticks while the thread
was inside ``processEvents`` is not a stall (the loop was being serviced); a
stack is the Python stack only, not native frames.

Python stacks of a block from outside the process (BUG-2570/2585). The watcher process above also reads every
thread's Python stack once per episode in which the beat is ``FOAMCAD_PY_STACK_S`` (default 2 s; 0 turns it off)
old, with CPython's ``_remote_debugging`` (ReadProcessMemory: nothing runs in this process, so none of the faults
above apply, and a thread holding the GIL in native code is read as well). It writes them to
``<base>.pystacks.jsonl`` and ``<Diagnostics>/fault.log``; the beat is touched every ``BEAT_S`` (250 ms) so the
age is close to the block. When the tick ends a stall of at least that length, ``remote_stack`` takes the record
written during it: the GUI thread's stack goes in the event's ``stack`` (so ``classify_origin`` reads it) and every
thread's in ``threads``. The cost in this process is one ``os.utime`` every 250 ms and a file read per such stall.

``StallMonitor.observe`` holds all the logic and takes the clock as an argument,
so it is unit-testable without Qt.
"""

from __future__ import annotations

import faulthandler
import json
import os
import re
import sys
import threading
import time
from collections import deque

DEFAULT_THRESHOLD_MS = 100.0
DEFAULT_INTERVAL_MS = 20
DEFAULT_HANG_MS = 20000.0


def _parse_fault_dump(text: str) -> dict[int, str]:
    """``faulthandler.dump_traceback`` text -> {thread ident: traceback-style stack, oldest call first}."""
    stacks: dict[int, str] = {}
    for block in text.split("\n\n"):
        lines = [line for line in block.splitlines() if line.strip()]
        if not lines or "(most recent call first)" not in lines[0]:
            continue
        try:
            ident = int(lines[0].split("0x", 1)[1].split()[0].rstrip(":"), 16)
        except (IndexError, ValueError):
            continue
        frames = []
        for line in lines[1:]:
            line = line.strip()
            if line.startswith("File "):
                frames.append("  " + line.replace(" in ", ", in ", 1))
            else:
                frames.append("  " + line)
        stacks[ident] = "\n".join(reversed(frames)) + "\n"
    return stacks


def snapshot_thread_stack(ident: int | None, all_threads: bool = False):
    """The Python stack of thread ``ident`` (or every thread: {ident: stack}) as one atomic snapshot.

    BUG-1751/1632: the 2026-10-24 crash dumps all faulted inside the monitor's own sampling --
    ``sys._current_frames()`` followed by ``traceback.format_stack(frame)`` walks another thread's live
    frames in Python code that gives up the GIL between steps (``linecache`` file reads, the 5 ms switch
    interval), and the other thread keeps popping the frames being walked. ``faulthandler.dump_traceback``
    does the same walk in one C call that never releases the GIL, so the frames cannot change under it.
    Returns None when the dump is unavailable. Never raises.
    """
    import faulthandler  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    try:
        with tempfile.TemporaryFile("w+", encoding="utf-8") as handle:
            faulthandler.dump_traceback(file=handle, all_threads=True)
            handle.flush()
            handle.seek(0)
            stacks = _parse_fault_dump(handle.read())
    except Exception:  # noqa: BLE001 - a diagnostic must never break the monitored process
        return None
    if all_threads:
        return stacks
    return stacks.get(ident) if ident is not None else None


#: The pipeline stages, in order.
STAGES = ("input", "resolve", "serialize", "queue", "compute", "transfer", "reconcile", "commit",
          "tessellate", "display")
_MAX_SPANS = 50000
#: open-190 L-2: the newest events keep their full stacks; older ones keep a summary (the log file has them all).
_FULL_EVENTS = 64
_SUMMARY_STACK_CHARS = 600
#: BUG-4507: the newest events kept at all; older ones count in the totals only
_KEPT_EVENTS = 1000


class EventLog:
    """The stall events, bounded (BUG-4507: the list kept every event of a session, a few hundred survivors per
    soak interleaved with the airliner's churn). ``len()`` and indices keep the absolute numbering, so a check that
    marks ``len(monitor.events)`` and reads ``monitor.events[mark:]`` sees the same events as before; an event older
    than the last ``keep`` is dropped, and the monitor's totals still count it."""

    def __init__(self, keep: int = _KEPT_EVENTS):
        self._kept: deque = deque(maxlen=keep)
        self.dropped = 0

    def append(self, event: dict) -> None:
        if len(self._kept) == self._kept.maxlen:
            self.dropped += 1
        self._kept.append(event)

    def __len__(self) -> int:
        return self.dropped + len(self._kept)

    def __iter__(self):
        return iter(self._kept)

    def __getitem__(self, index):
        if isinstance(index, slice):
            start, stop, step = index.indices(len(self))
            return list(self._kept)[max(start - self.dropped, 0):max(stop - self.dropped, 0):step]
        absolute = index + len(self) if index < 0 else index
        if not self.dropped <= absolute < len(self):
            raise IndexError("stall event %d is not kept (BUG-4507: the last %d are)" % (index, self._kept.maxlen))
        return self._kept[absolute - self.dropped]


class NativeHangWatchdog:
    """faulthandler's C-level watchdog: dumps all Python stacks if not re-armed within ``timeout_s``.

    It runs without the GIL, so it still fires when native code (an OCCT call, ``newDocument``) holds
    it. ``arm`` cancels and re-arms; call it at a low rate, not on every heartbeat.
    """

    def __init__(self, path: str, timeout_s: float = DEFAULT_HANG_MS / 1000.0):
        self.path = path
        self.timeout_s = float(timeout_s)
        self._file = open(path, "a", encoding="utf-8")

    def arm(self) -> None:
        faulthandler.dump_traceback_later(self.timeout_s, repeat=False, file=self._file, exit=False)

    def close(self) -> None:
        faulthandler.cancel_dump_traceback_later()
        try:
            self._file.close()
        except OSError:
            pass


class _NoStage:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


_NO_STAGE = _NoStage()


class _Stage:
    __slots__ = ("monitor",)

    def __init__(self, monitor, name, owner, detail):
        self.monitor = monitor
        monitor.begin(name, owner, detail)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.monitor.end()
        return False



def native_base(log_path: str = "") -> str:
    """Base path of the native-watcher files. BUG-2075: without a log path it is per process, because
    concurrent sessions appended to one shared %TEMP%/foamcad-stall.native.txt and mixed their stacks."""
    return log_path or os.path.join(os.environ.get("TEMP", "."), "foamcad-stall-%d" % os.getpid())


#: PLAN-019 P8: a GUI thread silent for this long is a hang (dump), not a stall.
HANG_DUMP_S = 5.0
#: BUG-4411 / Q-A7: until the GUI's first beat (the start-up span, ~4.4 s of CPU work) a dump only at this age.
HANG_START_S = 20.0
#: D2 (ADR hang-box threshold, option 1; BUG-3851): only a GUI thread silent this long gets the "not responding"
#: question. A worker job never does: the GUI thread keeps beating and the job bar shows the job with Cancel.
HANG_ASK_S = 30.0
#: D2 (BUG-3756/3757): an exact preview running this long is listed in the job bar, with the same Cancel.
PREVIEW_JOB_S = 3.0
#: BUG-2570/2585: a block this long gets every thread's Python stack (out of process); the beat period.
PY_STACK_S = 2.0
#: BUG-4470: the harness file beside the beat (Gui/native_stacks.HARNESS_SUFFIX; that module imports nothing of ours).
HARNESS_SUFFIX = ".harness"
#: the longest a harness block silences the hang watcher (a check that dies inside one cannot hide a later hang).
HARNESS_MAX_S = 900.0
BEAT_S = 0.25
_EVIDENCE_ENV = ("FOAMCAD_GUI_SESSION_JSON", "FOAMCAD_GUI_RUN_TOKEN", "FOAMCAD_GUI_BOOTSTRAP", "FOAMCAD_EVIDENCE")
# the one out-of-process watcher of this process: {"proc": Popen|None, "beat": path|None, "owner": StallMonitor|None}
_SHARED: dict = {"proc": None, "beat": None, "owner": None, "timer": None, "note": "", "py_out": None,
                 "machine_out": None}


def thread_cpu_clock():
    """W7-X30b: a function giving the calling thread's CPU time in ms (call it on one thread only), or None.

    A stall's own CPU time tells real work (the GUI thread busy for the whole turn) from load (the thread runnable but
    not scheduled, or waiting in a driver). On Windows it is ``QueryThreadCycleTime`` over the processor's rated clock:
    ``time.thread_time`` (GetThreadTimes) counts in 15.6 ms quanta, as coarse as the turns it would measure."""
    if sys.platform != "win32":
        return lambda: time.thread_time() * 1000.0
    try:
        import ctypes  # noqa: PLC0415
        import winreg  # noqa: PLC0415

        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
        mhz = float(winreg.QueryValueEx(key, "~MHz")[0])
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentThread.restype = ctypes.c_void_p
        kernel32.QueryThreadCycleTime.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulonglong)]
        thread, cycles = kernel32.GetCurrentThread(), ctypes.c_ulonglong()
        if mhz <= 0 or not kernel32.QueryThreadCycleTime(thread, ctypes.byref(cycles)):
            return None
    except (OSError, ValueError, AttributeError):
        return None

    def clock():
        kernel32.QueryThreadCycleTime(thread, ctypes.byref(cycles))
        return cycles.value / (mhz * 1000.0)

    return clock


def evidence_context() -> bool:
    """True in a gui_evidence / FOAMCAD_EVIDENCE run, where the watcher must never show a message box."""
    return any(os.environ.get(name) for name in _EVIDENCE_ENV)


def native_enabled() -> bool:
    """The out-of-process hang watcher always runs; FOAMCAD_STALL_NATIVE=0 opts out."""
    return os.environ.get("FOAMCAD_STALL_NATIVE", "") != "0"


def hang_dump_s() -> float:
    try:
        return float(os.environ.get("FOAMCAD_HANG_DUMP_S", "") or HANG_DUMP_S)
    except ValueError:
        return HANG_DUMP_S


def hang_ask_s() -> float:
    try:
        return float(os.environ.get("FOAMCAD_HANG_ASK_S", "") or HANG_ASK_S)
    except ValueError:
        return HANG_ASK_S


def py_stack_s() -> float:
    """Seconds of block before the watcher reads the Python stacks; 0 turns it off (FOAMCAD_PY_STACK_S)."""
    try:
        return max(0.0, float(os.environ.get("FOAMCAD_PY_STACK_S", "") or PY_STACK_S))
    except ValueError:
        return PY_STACK_S


def python_stacks_path(out: str) -> str:
    """The watcher's Python-stack records beside its native stacks file ``<base>.native.txt``."""
    return (out[:-len(".native.txt")] if out.endswith(".native.txt") else out) + ".pystacks.jsonl"


def machine_samples_path(out: str) -> str:
    """BUG-2637: the watcher's own timing and machine samples beside ``<base>.native.txt``."""
    return (out[:-len(".native.txt")] if out.endswith(".native.txt") else out) + ".machine.jsonl"


#: BUG-2637: a GUI turn over the bar is the machine's, not the GUI's, when the out-of-process watcher was itself
#: starved over it (a wait, a read of the target, or its one-block read of the product's disk, ``DiskProbe``,
#: WATCH_LATE_MS past its due time; normal: 5-10 ms, the disk read 0.5-40 ms), or a sample over it shows the
#: machine saturated: system CPU at CPU_BUSY_PCT, available memory under AVAIL_MIN_MB, commit at COMMIT_FULL of the
#: limit, a disk queue of DISK_QUEUE_MAX, or a disk taking DISK_MS_MAX per transfer on average (normal: under 20 ms;
#: the 2570/2585 blocks were the GUI thread in NtClose / NtWriteFile on D: for 5-21 s). A turn with no watcher sample
#: over it stays the GUI's.
WATCH_LATE_MS = 1000.0
CPU_BUSY_PCT = 95.0
AVAIL_MIN_MB = 1024.0
COMMIT_FULL = 0.95
DISK_QUEUE_MAX = 10.0
DISK_MS_MAX = 500.0
#: BUG-2637 (G2 c5a, SectionPanel 2506 ms): the GUI thread sampled in file I/O (an import's loader, an open, read,
#: stat or close) while the disk is IO_DISK_BUSY_PCT busy and the watcher was starved IO_STARVED_MS is the disk's
#: turn, though the watcher was under WATCH_LATE_MS (296.9 / 806.4 ms there). Any other GUI stack stays the GUI's.
IO_STARVED_MS = 250.0
IO_DISK_BUSY_PCT = 95.0
_IO_FUNCS = frozenset(("open", "read", "readinto", "readline", "readlines", "stat", "lstat", "close", "get_data",
                       "path_stats"))


def io_frame(frames):
    """The innermost frame of a sampled stack ([[file, line, function], ...], oldest call first) when it is file I/O:
    the import system's file loader and finder (``importlib._bootstrap_external``), its module lock wait, or an
    open / read / stat / close function; else None. Pure."""
    if not frames:
        return None
    path, _line, func = (list(frames[-1]) + [None, None, None])[:3]
    path, func = str(path or ""), str(func or "")
    if ("importlib._bootstrap_external" in path or func == "_ModuleLock.acquire"
            or func.rsplit(".", 1)[-1] in _IO_FUNCS):
        return "%s %s" % (path.replace("\\", "/").rsplit("/", 1)[-1], func)
    return None


def read_machine_samples(path, start_wall: float, end_wall: float, kinds=("machine",), tail=1 << 20) -> list:
    """The watcher records of ``kinds`` in ``path`` (JSON lines) whose span [from, at] overlaps [start, end] (epoch s);
    a ``python_stacks`` record has no ``from``: its read is [at - read_ms, at]. Never raises."""
    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            handle.seek(max(0, handle.tell() - tail))
            text = handle.read().decode("utf-8", "replace")
    except (OSError, TypeError):
        return []
    out = []
    for line in text.splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict) or rec.get("kind") not in kinds or not isinstance(rec.get("at"), (int, float)):
            continue
        began = rec.get("from", rec["at"] - (rec.get("read_ms") or 0.0) / 1000.0)
        if began <= end_wall and rec["at"] >= start_wall:
            out.append(rec)
    return out


def classify_turn(start_wall: float, end_wall: float, samples) -> dict:
    """``gui`` or ``machine`` for a GUI turn over the bar from ``start_wall`` to ``end_wall`` (epoch s), from the
    watcher's records (``read_machine_samples``: ``machine`` lines and ``python_stacks`` reads). Returns {"class",
    "reasons", "watch": the evidence: samples, the watcher's longest late ms over the turn, its longest Python-stack
    read ms, CPU % max, available MB min, commit / limit MB at the fullest, disk queue, busy % and ms per transfer
    max}. Pure."""
    over = []
    for rec in samples or ():
        began = rec.get("from", rec.get("at", 0.0) - (rec.get("read_ms") or 0.0) / 1000.0)
        if began <= end_wall and rec.get("at", 0.0) >= start_wall:
            over.append(rec)
    machine = [r for r in over if r.get("kind", "machine") == "machine"]
    reads = [r for r in over if r.get("kind") == "python_stacks"]
    # a starved span counts where it overlaps the turn; a record without spans counts by its longest late wait
    late = [s[2] for r in machine for s in (r.get("starved") or ()) if s[0] <= end_wall and s[1] >= start_wall]
    late += [r.get("late_ms") or 0.0 for r in machine if not r.get("starved")]
    starved = max(late) if late else None   # the watcher's own wait, without its Python-stack reads
    late += [r.get("read_ms") or 0.0 for r in reads]

    def most(key, rows, low=False):
        values = [r[key] for r in rows if isinstance(r.get(key), (int, float))]
        return (min(values) if low else max(values)) if values else None

    commit = max(((r["commit_mb"], r["commit_limit_mb"]) for r in machine
                  if r.get("commit_mb") and r.get("commit_limit_mb")), key=lambda c: c[0] / c[1], default=None)
    watch = {"samples": len(machine), "late_ms": max(late) if late else None, "probe_ms": most("probe_ms", machine),
             "py_read_ms": most("read_ms", reads), "cpu_pct": most("cpu_pct", machine),
             "avail_mb": most("avail_mb", machine, low=True), "commit_mb": commit[0] if commit else None,
             "commit_limit_mb": commit[1] if commit else None, "disk_queue": most("disk_queue", machine),
             "disk_busy_pct": most("disk_busy_pct", machine), "disk_ms": most("disk_ms", machine)}
    reasons = []
    if not machine and not reads:
        return {"class": "gui", "reasons": ["no watcher sample over the turn"], "watch": watch}
    if watch["late_ms"] is not None and watch["late_ms"] > WATCH_LATE_MS:
        reasons.append("watcher %.0f ms late (bar %.0f)" % (watch["late_ms"], WATCH_LATE_MS))
    if watch["cpu_pct"] is not None and watch["cpu_pct"] >= CPU_BUSY_PCT:
        reasons.append("system CPU %.0f %%" % watch["cpu_pct"])
    if watch["avail_mb"] is not None and watch["avail_mb"] < AVAIL_MIN_MB:
        reasons.append("available memory %.0f MB" % watch["avail_mb"])
    if commit and commit[0] >= COMMIT_FULL * commit[1]:
        reasons.append("commit %.0f of %.0f MB" % commit)
    if watch["disk_queue"] is not None and watch["disk_queue"] >= DISK_QUEUE_MAX:
        reasons.append("disk queue %.1f" % watch["disk_queue"])
    if watch["disk_ms"] is not None and watch["disk_ms"] >= DISK_MS_MAX:
        reasons.append("disk %.0f ms per transfer" % watch["disk_ms"])
    io = next((f for f in (io_frame((r.get("threads") or {}).get(str(r.get("gui")))) for r in reads) if f), None)
    if (io and watch["disk_busy_pct"] is not None and watch["disk_busy_pct"] >= IO_DISK_BUSY_PCT
            and starved is not None and starved >= IO_STARVED_MS):
        watch["gui_io_frame"] = io
        reasons.append("GUI thread in file I/O (%s), disk %.0f %% busy, watcher starved %.0f ms"
                       % (io, watch["disk_busy_pct"], starved))
    return {"class": "machine" if reasons else "gui", "reasons": reasons, "watch": watch}


def row_verdict(turns, limit_ms: float) -> str:
    """BUG-2637: PASS when no turn is over ``limit_ms``; FAIL when one over it is the GUI's; INCONCLUSIVE (rerun,
    never PASS) when every turn over it is the machine's. ``turns``: [{"ms", "class"}, ...]."""
    over = [t for t in turns if (t.get("ms") or 0.0) > limit_ms]
    if not over:
        return "PASS"
    return "FAIL" if any(t.get("class") != "machine" for t in over) else "INCONCLUSIVE"


def remote_stack(path, gui_ident, start_wall: float, end_wall: float, names=None):
    """(the GUI thread's stack, {thread: stack}) from the watcher's newest record written in [start, end], or ("", {}).

    The stacks are traceback-style text, oldest call first. ``gui_ident`` is ``threading.get_ident()`` of the GUI
    thread (the OS thread id on Windows, as the watcher reports it); the id the record was told stands in for it.
    """
    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            handle.seek(max(0, handle.tell() - 262144))
            tail = handle.read().decode("utf-8", "replace")
    except (OSError, TypeError):
        return "", {}
    for line in reversed(tail.splitlines()):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        at = rec.get("at", 0.0)
        if at > end_wall + 0.5:
            continue
        if at < start_wall - 0.5:
            break
        threads = rec.get("threads") or {}

        def text(frames):
            return "".join('  File "%s", line %s, in %s\n' % (p, n, f) for p, n, f in frames)

        gui = threads.get(str(gui_ident)) or threads.get(str(rec.get("gui")))
        names = names or {}
        return text(gui or []), {names.get(k, k): text(v) for k, v in threads.items()}
    return "", {}


def diagnostics_dir() -> str:
    """The folder FoamCAD.exe writes fault.log and crash dumps to; hang dumps go there too."""
    try:
        import FoamApp  # noqa: PLC0415

        return os.path.join(FoamApp.getUserAppDataDir(), "Diagnostics")
    except Exception:  # noqa: BLE001 - headless / unit tests
        return os.path.join(os.environ.get("TEMP", "."), "FoamCAD-Diagnostics")


def restart_flag_path() -> str:
    """Written by the watcher when the user chose "close and restart"; consumed by Gui/recovery_dialog.py."""
    return os.path.join(diagnostics_dir(), "restart-recovery.flag")


def native_watcher_command(python: str, script: str, pid: int, beat: str, out: str, hang_s: float,
                           evidence: bool | None = None, gui_thread: int | None = None) -> list:
    """The ``native_stacks.py --watch`` command line of the product: dump directory and restart flag always,
    the question (``--ask``) only outside evidence runs (``--quiet`` inside them)."""
    quiet = evidence_context() if evidence is None else evidence
    return [python, "-I", script, "--watch", str(pid), beat, out, str(hang_s), "--dump-dir", diagnostics_dir(),
            "--restart-flag", restart_flag_path(), "--keep", os.environ.get("FOAMCAD_HANG_KEEP", "5"),
            "--py-after", str(py_stack_s()), "--py-out", python_stacks_path(out),
            "--machine-out", machine_samples_path(out), "--ask-after", str(hang_ask_s()),
            "--start-hang-after", str(HANG_START_S), "--quiet" if quiet else "--ask"] + (["--gui-thread", str(gui_thread)] if gui_thread is not None else [])


def _launch_native_watcher(base: str, gui_thread: int | None = None):
    """Start the watcher process; returns (proc, beat_file, note). ``gui_thread`` when not called on that thread."""
    import subprocess  # noqa: PLC0415

    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "native_stacks.py")
    candidates = [os.path.join(sys.exec_prefix, "python.exe"), os.path.join(os.path.dirname(sys.executable), "python.exe")]
    python = next((c for c in candidates if os.path.isfile(c)), None)
    if python is None or not os.path.isfile(script):
        return None, None, "native watcher unavailable: no python.exe beside %s" % sys.exec_prefix
    beat = base + ".beat"
    try:
        os.makedirs(os.path.dirname(os.path.abspath(beat)), exist_ok=True)
        if not os.path.exists(beat):  # BUG-4908: start_watchdog wrote it; its age counts from there
            with open(beat, "w", encoding="utf-8") as handle:
                handle.write(str(os.getpid()))
        proc = subprocess.Popen(
            native_watcher_command(python, script, os.getpid(), beat, base + ".native.txt", hang_dump_s(),
                                   gui_thread=gui_thread or threading.get_ident()),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:
        return None, None, "native watcher failed to start: %s" % exc
    _SHARED["py_out"] = python_stacks_path(base + ".native.txt") if py_stack_s() else None
    _SHARED["machine_out"] = machine_samples_path(base + ".native.txt")
    return proc, beat, ""


#: BUG-4908: a start-up not usable after this long gets its hang watcher anyway, well before HANG_START_S.
LATE_LAUNCH_S = 8.0


def _launch_when_usable(base: str, gui_thread: int):
    """BUG-4908: the watcher is a Python process of its own, so it starts once the window can be used. A start-up
    that hangs never gets there: a thread launches it after ``LATE_LAUNCH_S``, and the beat file's age still counts
    from the start. (Not covered: a hang inside native code that holds the GIL during start-up.)"""
    from .startup_turns import when_usable  # noqa: PLC0415

    lock, beat = threading.Lock(), base + ".beat"

    def launch():
        with lock:
            if _SHARED["beat"] != beat or _SHARED["proc"] is not None or _SHARED["note"]:
                return  # stopped meanwhile, launched, or failed to launch
            proc, _beat, note = _launch_native_watcher(base, gui_thread)
            _SHARED.update(proc=proc, note=note)

    late = threading.Timer(LATE_LAUNCH_S, launch)
    late.daemon = True
    late.start()

    def usable():
        late.cancel()
        launch()

    when_usable(usable)
    return late


def write_open_documents(beat: str, written):
    """BUG-3851: keep ``<beat>.docs`` listing the saved files that are open, for the restart after a hang. Written only
    when the list changed from ``written``; returns the list."""
    import json  # noqa: PLC0415

    import FoamApp  # noqa: PLC0415

    files = sorted({doc.FileName for doc in FoamApp.listDocuments().values() if doc.FileName and not doc.Temporary})
    if files != written:
        with open(beat + ".docs", "w", encoding="utf-8") as handle:
            json.dump(files, handle)
    return files


def start_watchdog():
    """Product start (InitGui): the GUI-thread heartbeat now, and the out-of-process watcher that reads it once the
    window can be used (BUG-4908). Cheap: no 20 ms timer. Returns the beat file, or None when opted out."""
    if not native_enabled() or _SHARED["beat"]:
        return _SHARED["beat"]
    from PySide6 import QtCore  # noqa: PLC0415 - GUI host only

    base = native_base("")
    beat = base + ".beat"
    try:
        os.makedirs(os.path.dirname(os.path.abspath(beat)), exist_ok=True)
        with open(beat, "w", encoding="utf-8") as handle:
            handle.write(str(os.getpid()))
    except OSError as exc:
        _SHARED.update(proc=None, beat=None, owner=None, note="native watcher failed to start: %s" % exc)
        return None
    _SHARED.update(proc=None, beat=beat, owner=None, note="")
    _SHARED["late"] = _launch_when_usable(base, threading.get_ident())
    timer = QtCore.QTimer()
    timer.setTimerType(QtCore.Qt.CoarseTimer)  # BUG-1750/1761: no WINMM timer thread posting into the GUI queue
    timer.setInterval(int(BEAT_S * 1000))  # BUG-2570/2585: the beat's age is the block within 250 ms

    docs = [None]
    seen = [object()]  # BUG-2525: the activity count the open-documents list was last read at
    try:
        from .idle_gate import generation  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat module path
        from idle_gate import generation  # type: ignore[no-redef]

    def beat_now():
        try:
            os.utime(beat, None)
            # the list changes only with a document event (activity); no gate (None): read it every beat
            now = generation()
            if now is None or now != seen[0]:
                seen[0] = now
                docs[0] = write_open_documents(beat, docs[0])
        except OSError:
            pass

    timer.timeout.connect(beat_now)
    timer.start()
    _SHARED["timer"] = timer
    return beat


class harness_block:  # noqa: N801 - used as a context manager, like `stage`
    """BUG-4470: a check's own deliberate GUI-thread work (changeset_canon's Shape.Area comparison after a save) is
    harness time, not a product stall: the out-of-process watcher skips the hang dump while it runs (the beat's
    harness file, bounded by ``max_s``), the in-process monitor records it in a stage owned by ``harness:<label>``
    (origin ``harness``, exempt) and writes no hang record for it. The beat is touched on the way out so the watcher
    never reads the stale beat of the block after the file is gone."""

    def __init__(self, label: str, max_s: float = HARNESS_MAX_S, clock=time.time):
        self.label = label
        self.max_s = float(max_s)
        self.clock = clock
        self.beat = _SHARED["beat"]
        self.marker = (self.beat + HARNESS_SUFFIX) if self.beat else ""
        self._stage = None

    def __enter__(self):
        if self.marker:
            try:
                with open(self.marker, "w", encoding="utf-8") as handle:
                    json.dump({"until": self.clock() + self.max_s, "label": self.label}, handle)
            except OSError:
                pass
        self._stage = stage("harness", "harness:" + self.label)
        self._stage.__enter__()
        return self

    def __exit__(self, *exc):
        self._stage.__exit__(*exc)
        if self.marker:
            try:
                os.utime(self.beat, None)
            except OSError:
                pass
            try:
                os.remove(self.marker)
            except OSError:
                pass
        return False


def stop_watchdog() -> None:
    timer, beat, late = _SHARED["timer"], _SHARED["beat"], _SHARED.get("late")
    _SHARED["beat"] = None  # BUG-4908: a launch still waiting is off
    if late is not None:
        late.cancel()
    proc = _SHARED["proc"]
    if timer is not None:
        timer.stop()
    if proc is not None:
        try:
            proc.terminate()
        except OSError:
            pass
    if beat:
        try:
            os.remove(beat)
        except OSError:
            pass
    _SHARED.update(proc=None, beat=None, owner=None, timer=None, note="", py_out=None)


# PLAN-019 P7 (D5): who started a GUI-thread block. The Python console and macros run on the GUI thread by design;
# the gate reports them as exempt and never drops them. Frame signatures captured from a real session
# (Plan/artifacts/multicore-20261106/P7/GATE/origin_stacks.json): the interactive console compiles its input as
# ``File "<input>"``; a macro is a frame whose file ends in ``.FCMacro``. Both need the in-process stack sampler
# (FOAMCAD_STALL_STACKS=1, off by default for BUG-1751); without a stack the origin comes from an open stage
# owner (``native:<command>``, ``facade``) and is otherwise ``unknown``.
_FRAME_RE = re.compile(r'File "([^"]*)", line (\d+),? in (\S+)')
_CONSOLE_FILES = ("<input>",)
EXEMPT_ORIGINS = ("console", "macro", "harness")  # D5: reported, never gated; BUG-4470: a check's own work
SAMPLES_PER_STALL = 3  # BUG-3220: stack reads per block while they name no origin


def classify_origin(stack: str = "", stages=()) -> str:
    """``macro:<file>`` | ``console`` | ``native:<command>`` | ``facade`` | ``unknown`` for one stall event."""
    frames = _FRAME_RE.findall(stack or "")
    for path, _line, _name in frames:
        if path.lower().endswith(".fcmacro"):
            return "macro:" + re.split(r"[\\/]", path)[-1]
    if any(path in _CONSOLE_FILES for path, _line, _name in frames):
        return "console"
    owners = [str(s.get("owner", "")) for s in stages]
    for owner in owners:
        if owner.startswith(("native:", "harness:")):   # BUG-4470: a check's own work names itself
            return owner
    if any(o == "facade" or o.startswith(("facade:", "commands.invoke")) for o in owners) or any(
            path.replace("\\", "/").endswith("Gui/commands.py") and name == "invoke" for path, _line, name in frames):
        return "facade"
    return "unknown"


def origin_class(origin: str) -> str:
    """``macro:foo.FCMacro`` -> ``macro``; the part before the first colon."""
    return origin.split(":", 1)[0]


class StallMonitor:
    def __init__(self, threshold_ms: float = DEFAULT_THRESHOLD_MS, interval_ms: int = DEFAULT_INTERVAL_MS,
                 log_path: str | None = None, clock=time.perf_counter, hang_ms: float = DEFAULT_HANG_MS,
                 stacks: bool | None = None):
        # BUG-1751/1632: reading another thread's Python frames faults inside CPython in this process (see the
        # module docstring), so the in-process stack sampler is opt-in (FOAMCAD_STALL_STACKS=1).
        self.stacks = os.environ.get("FOAMCAD_STALL_STACKS", "") == "1" if stacks is None else bool(stacks)
        self.threshold_ms = float(threshold_ms)
        self.interval_ms = int(interval_ms)
        self.log_path = log_path
        self.events = EventLog()
        self._totals = {"stalls": 0, "max_ms": 0.0, "total_ms": 0.0, "unattributed": 0, "by_origin": {}}
        self.ticks = 0
        self._last = None
        self._timer = None
        self._watcher = None
        self._stop = threading.Event()
        self._gui_ident = None
        self._beat = 0.0
        self._sampled = 0  # stack reads in this block (BUG-3220)
        self._pending = (None, "")  # (the beat the sample followed, the stack)
        self.label = ""
        self._clock = clock
        self.hang_ms = float(hang_ms)
        self.hangs: list[dict] = []
        self.hang_path: str | None = None
        self._hang_logged = False
        self.spans: deque = deque(maxlen=_MAX_SPANS)
        self._open: dict[int, list[list]] = {}
        self.native: NativeHangWatchdog | None = None
        self._native_armed = 0.0
        self._beat_touched = 0.0
        self._watch_prev = None
        self.watcher_starved_ms = 0.0
        self._beat_file: str | None = None
        self._native_proc = None
        self.native_note = ""
        self._cpu = None  # W7-X30b: the GUI thread's CPU clock (ms), set by start()
        self._last_cpu = None

    # -- stages ----------------------------------------------------------
    def begin(self, name: str, owner: str = "", detail: str = "") -> None:
        # [stage, owner, detail, t0, time spent in nested stages]
        self._open.setdefault(threading.get_ident(), []).append([name, owner, detail, self._clock(), 0.0])

    def end(self) -> dict | None:
        stack = self._open.get(threading.get_ident())
        if not stack:
            return None
        name, owner, detail, t0, child = stack.pop()
        t1 = self._clock()
        dur = max(0.0, t1 - t0)
        if stack:
            stack[-1][4] += dur
        span = {"stage": name, "owner": owner, "detail": detail, "t0": t0, "t1": t1,
                "dur_ms": round(dur * 1000.0, 3), "excl_ms": round(max(0.0, dur - child) * 1000.0, 3),
                "off_gui": False, "thread": threading.current_thread().name}
        self.spans.append(span)
        return span

    def record(self, name: str, owner: str, ms: float, detail: str = "", off_gui: bool = False) -> None:
        t1 = self._clock()
        self.spans.append({"stage": name, "owner": owner, "detail": detail, "t0": t1 - ms / 1000.0, "t1": t1,
                           "dur_ms": round(ms, 3), "excl_ms": round(ms, 3), "off_gui": bool(off_gui),
                           "thread": threading.current_thread().name})

    def _open_spans(self, now: float) -> list[dict]:
        rows = []
        for ident, stack in list(self._open.items()):
            for name, owner, detail, t0, child in list(stack):
                dur = max(0.0, now - t0)
                rows.append({"stage": name, "owner": owner, "detail": detail, "t0": t0, "t1": now,
                             "dur_ms": round(dur * 1000.0, 3),
                             "excl_ms": round(max(0.0, dur - child) * 1000.0, 3),
                             "off_gui": False, "thread": str(ident), "open": True})
        return rows

    def breakdown(self, t0: float, t1: float) -> list[dict]:
        """Exclusive time per (stage, owner) inside [t0, t1], largest first. Open stages count up to ``t1``."""
        totals: dict[tuple, dict] = {}
        for span in list(self.spans) + self._open_spans(t1):
            lo, hi = max(span["t0"], t0), min(span["t1"], t1)
            width = span["t1"] - span["t0"]
            if width <= 0:  # below the clock's resolution: counted whole, if it started inside the window
                if not t0 <= span["t0"] <= t1:
                    continue
                ms = span["excl_ms"]
            elif hi <= lo:
                continue
            else:
                ms = span["excl_ms"] * (hi - lo) / width
            row = totals.setdefault((span["stage"], span["owner"]),
                                    {"stage": span["stage"], "owner": span["owner"], "detail": span["detail"],
                                     "ms": 0.0, "off_gui": span["off_gui"]})
            row["ms"] += ms
        rows = sorted(totals.values(), key=lambda r: -r["ms"])
        for row in rows:
            row["ms"] = round(row["ms"], 1)
        return rows

    def _stage_totals(self) -> dict:
        out: dict[str, dict] = {}
        for span in list(self.spans):
            row = out.setdefault(span["stage"], {"count": 0, "total_ms": 0.0, "max_ms": 0.0, "off_gui_ms": 0.0})
            row["count"] += 1
            row["total_ms"] = round(row["total_ms"] + span["excl_ms"], 1)
            row["max_ms"] = max(row["max_ms"], span["excl_ms"])
            if span["off_gui"]:
                row["off_gui_ms"] = round(row["off_gui_ms"] + span["excl_ms"], 1)
        return out

    # -- hangs -----------------------------------------------------------
    def check_hang(self, now: float) -> dict | None:
        """From the watcher: once per episode, record every thread's stack when the beat is ``hang_ms`` late."""
        if self._hang_logged or (now - self._beat) * 1000.0 < self.hang_ms:
            return None
        if any(str(s.get("owner", "")).startswith("harness:") for s in self._open_spans(now)):
            return None     # BUG-4470: the check's own deliberate block (harness_block), not a product hang
        self._hang_logged = True
        names = {t.ident: t.name for t in threading.enumerate()}
        stacks = (snapshot_thread_stack(self._gui_ident, all_threads=True) or {}) if self.stacks else {}
        record = {"kind": "hang", "at_s": round(self._beat, 3), "blocked_ms": round((now - self._beat) * 1000.0, 1),
                  "label": self.label, "watcher_starved_ms": round(self.watcher_starved_ms, 1),
                  "gui_stack": stacks.get(self._gui_ident, ""),
                  "threads": {names.get(i, str(i)): text for i, text in stacks.items()},
                  "open_stages": [{k: s[k] for k in ("stage", "owner", "detail", "dur_ms")}
                                  for s in self._open_spans(now)]}
        self.hangs.append(record)
        self._write(record)
        return record

    def _write(self, event: dict) -> None:
        # A hang may end the process before any session record is written, so a hang always has a file.
        path = self.log_path or (self.hang_path if event.get("kind") == "hang" else None)
        if path:
            try:
                with open(path, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps(event) + "\n")
            except OSError:
                pass

    # -- pure logic ------------------------------------------------------
    def observe(self, now: float, stack: str = "", threads: dict | None = None,
                cpu_ms: float | None = None) -> dict | None:
        """Record a heartbeat at monotonic time `now`; return the stall event, if one ended here. ``threads``
        (every thread's stack, BUG-2570/2585) goes in the event when given. ``cpu_ms`` is the GUI thread's CPU clock
        (``thread_cpu_clock``) at the beat; with it an event carries ``cpu_ms``, the thread's CPU time over the whole gap
        (the block plus one interval; W7-X30b: about the gap for real work, far less for a turn lost to load or a driver
        wait)."""
        self.ticks += 1
        self._beat, self._hang_logged = now, False
        event = None
        last_cpu, self._last_cpu = self._last_cpu, cpu_ms
        if self._last is not None:
            gap_ms = (now - self._last) * 1000.0
            if gap_ms - self.interval_ms > self.threshold_ms:
                stages = [{"stage": r["stage"], "owner": r["owner"], "detail": r["detail"], "overlap_ms": r["ms"]}
                          for r in self.breakdown(self._last, now) if not r["off_gui"] and r["ms"] > 0.0]
                # open-190 G-N5: a stage with no time in the block (a sub-millisecond hook) does not explain it
                event = {"at_s": round(self._last, 3), "blocked_ms": round(gap_ms - self.interval_ms, 1),
                         "label": self.label, "stack": stack.strip(), "stages": stages,
                         "attributed": bool(stages), "origin": classify_origin(stack, stages)}
                if threads:
                    event["threads"] = threads
                if cpu_ms is not None and last_cpu is not None:
                    event["cpu_ms"] = round(max(0.0, cpu_ms - last_cpu), 1)
                self.events.append(event)
                self._count(event)
                self._write(event)
                if len(self.events) > _FULL_EVENTS:  # open-190 L-2: the list was unbounded; indices stay stable
                    old = self.events[-_FULL_EVENTS - 1]
                    old.pop("threads", None)
                    old["stack"] = old["stack"][-_SUMMARY_STACK_CHARS:]
        self._last = now
        return event

    def _count(self, event: dict) -> None:
        """Running totals, so the summary still counts the events the bounded log dropped (BUG-4507)."""
        totals, ms = self._totals, event["blocked_ms"]
        totals["stalls"] += 1
        totals["max_ms"] = max(totals["max_ms"], ms)
        totals["total_ms"] += ms
        totals["unattributed"] += 0 if event.get("attributed") else 1
        row = totals["by_origin"].setdefault(event.get("origin", "unknown"), {"count": 0, "max_ms": 0.0, "total_ms": 0.0})
        row["count"] += 1
        row["max_ms"] = max(row["max_ms"], ms)
        row["total_ms"] = round(row["total_ms"] + ms, 1)

    def _origin_totals(self) -> dict:
        return {origin: dict(row) for origin, row in self._totals["by_origin"].items()}

    def summary(self) -> dict:
        totals = self._totals
        return {"threshold_ms": self.threshold_ms, "ticks": self.ticks, "stalls": totals["stalls"],
                "max_ms": totals["max_ms"], "total_ms": round(totals["total_ms"], 1),
                "unattributed": totals["unattributed"],
                "stages": self._stage_totals(), "by_origin": self._origin_totals(), "hangs": len(self.hangs), "hang_log": self.log_path or self.hang_path,
                "hang_records": self.hangs,
                "events": list(self.events), "events_dropped": self.events.dropped}

    # -- Qt wiring -------------------------------------------------------
    def _tick(self) -> None:
        now = self._clock()
        cpu = self._cpu() if self._cpu is not None else None  # W7-X30b: read with the beat
        beat, stack = self._pending
        self._pending = (None, "")
        self._sampled = 0
        # A sample taken after an earlier beat is not this stall's stack.
        stack = stack if beat == self._last else ""
        threads = None
        limit = py_stack_s()
        if not stack and limit and self._last is not None and _SHARED["py_out"] and now - self._last >= limit:
            # BUG-2570/2585: the watcher process read every thread's Python stack during this block
            end = time.time()
            names = {t.ident: t.name for t in threading.enumerate()}
            stack, threads = remote_stack(_SHARED["py_out"], self._gui_ident, end - (now - self._last), end,
                                          {str(k): "%s (%s)" % (v, k) for k, v in names.items()})
        self.observe(now, stack, threads, cpu)
        if self._beat_file and now - self._beat_touched >= BEAT_S:
            self._beat_touched = now
            try:
                os.utime(self._beat_file, None)
            except OSError:
                pass
        if now - self._native_armed > 1.0 and self.native is not None:
            self._native_armed = now
            self.native.arm()

    def _watch(self) -> None:
        while not self._stop.wait(0.025):
            now = self._clock()
            self.watcher_starved_ms = max(0.0, (now - (self._watch_prev or now)) * 1000.0 - 25.0)
            self._watch_prev = now
            self._sample(now)
            self.check_hang(now)

    def _sample(self, now: float) -> None:
        """Read the GUI thread's stack once the block is past half the threshold, so a stall just over it still has
        a stack to show. BUG-3220: a stack that names no origin (a macro block sampled in the doCommand before the
        macro's frame) is read again at each further interval, up to SAMPLES_PER_STALL reads."""
        late = (self.interval_ms + self.threshold_ms * 0.5) / 1000.0
        beat = self._beat
        if self._sampled >= SAMPLES_PER_STALL or now - beat <= late * (self._sampled + 1):
            return
        text = snapshot_thread_stack(self._gui_ident) if self.stacks else None
        if text and beat == self._beat and (self._pending[0] != beat or classify_origin(self._pending[1]) == "unknown"):
            self._pending = (beat, text)
        named = bool(text) and classify_origin(text) != "unknown"
        self._sampled = self._sampled + 1 if text and not named else SAMPLES_PER_STALL

    def start(self) -> "StallMonitor":
        from PySide6 import QtCore  # noqa: PLC0415 - GUI host only

        self._gui_ident = threading.get_ident()
        self._timer = QtCore.QTimer()
        # BUG-1750/1761/1762: a Precise timer of 20 ms runs on a WINMM timer thread that posts into the GUI
        # thread's event queue; both native hang dumps (loop-full-hang-native.txt, loop-fix1-hang-native.txt)
        # have that thread and the GUI thread waiting in QBasicMutex::lockInternal under postEvent with no holder.
        # A Coarse timer (within 5 % of 20 ms) has no such thread. FOAMCAD_STALL_TIMER=precise restores the old type.
        precise = os.environ.get("FOAMCAD_STALL_TIMER", "") == "precise"
        self._timer.setTimerType(QtCore.Qt.PreciseTimer if precise else QtCore.Qt.CoarseTimer)
        self._timer.setInterval(self.interval_ms)
        self._timer.timeout.connect(self._tick)
        self._last = self._beat = self._clock()
        self._cpu = thread_cpu_clock()  # on the GUI thread: the clock reads the calling thread
        self._last_cpu = self._cpu() if self._cpu is not None else None
        self._timer.start()
        if not self.log_path:
            import tempfile  # noqa: PLC0415

            self.hang_path = os.path.join(tempfile.gettempdir(), "foamcad-hang-%d.jsonl" % os.getpid())
        self._watcher = threading.Thread(target=self._watch, name="FoamCAD-stall-watch", daemon=True)
        self._watcher.start()
        mode = os.environ.get("FOAMCAD_STALL_NATIVE", "")
        if mode != "0":  # PLAN-019 P8: the out-of-process watcher is on by default
            base = native_base(self.log_path)
            if mode == "faulthandler":
                # the in-process watchdog: Python stacks of every thread, but it can fault inside CPython
                # while another Python thread runs (BUG-1751); kept for a hang that holds the GIL.
                try:
                    self.native = NativeHangWatchdog(base + ".native.txt", self.hang_ms / 1000.0)
                    self.native.arm()
                except OSError:
                    self.native = None
            else:
                self._start_native_watcher(base)
        return self

    def _start_native_watcher(self, base: str) -> None:
        """BUG-1751: native stacks of every thread from a separate process (Gui/native_stacks.py). One watcher per
        process: an already running one (``start_watchdog``) is reused and stays up after ``stop``."""
        if _SHARED["beat"]:
            self._beat_file = _SHARED["beat"]
            return
        self._native_proc, self._beat_file, self.native_note = _launch_native_watcher(base)
        if self._beat_file:
            _SHARED.update(proc=self._native_proc, beat=self._beat_file, owner=self)

    def stop(self) -> dict:
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        if self.native is not None:
            self.native.close()
            self.native = None
        if self._native_proc is not None and _SHARED["owner"] is self:
            stop_watchdog()
        self._native_proc, self._beat_file = None, None
        self._stop.set()
        if self._watcher is not None:
            self._watcher.join(1.0)
            self._watcher = None
        return self.summary()


_ACTIVE: StallMonitor | None = None


def stage(name: str, owner: str = "", detail: str = ""):
    """Context manager: time ``name`` against the active monitor; a no-op without one."""
    monitor = _ACTIVE
    return _NO_STAGE if monitor is None else _Stage(monitor, name, owner, detail)


def record(name: str, owner: str, ms: float, detail: str = "", off_gui: bool = False) -> None:
    """Record time measured elsewhere (a worker's compute_ms) against the active monitor."""
    monitor = _ACTIVE
    if monitor is not None and ms is not None:
        monitor.record(name, owner, float(ms), detail, off_gui)


def start(threshold_ms: float = DEFAULT_THRESHOLD_MS, log_path: str | None = None) -> StallMonitor:
    global _ACTIVE
    if _ACTIVE is None:
        _ACTIVE = StallMonitor(threshold_ms, log_path=log_path).start()
    return _ACTIVE


def active() -> StallMonitor | None:
    return _ACTIVE


def stop() -> dict:
    global _ACTIVE
    monitor, _ACTIVE = _ACTIVE, None
    return monitor.stop() if monitor is not None else {}
