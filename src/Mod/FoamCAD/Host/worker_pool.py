# SPDX-License-Identifier: LGPL-2.1-or-later
"""A fixed pool of warm scheduler workers, one `FoamCADCmd` replica each (PLAN-019 wave P3).

Each worker is a supervised child (`WorkerSupervisor`: job object, memory/CPU/wall limits, kill on cancel) running
`Host/worker_pool_entry.py`. Messages travel through a directory spool in the child's ``tmp/``
(`foamcad.replica.spool`); one reader thread sleeps until a file in the pool's folder changes, takes every reply that has come and calls
the callback given to `send`, on the reader thread: the caller posts to its own thread. Nothing here touches a
document. A worker that exits (crash, memory kill, `kill`) fails every callback still waiting with `WorkerGone`
and is replaced by a fresh one under the same slot name; the caller marks that slot's replica as needing a
snapshot. A slot that dies three times within seconds of starting is left empty (`Slot.disabled`) rather than
respawned forever.
"""
import os
import threading
import time
import uuid
from collections import deque
from pathlib import Path

from foamcad.cad.occt_threads import KERNEL_STOP_EXIT, kernel_stop_detail
from foamcad.compute import budget
from foamcad.replica import messages, spool
from foamcad.replica.spool import SpoolTransport

from .preview_pool import remove_private_directory
from .protocol import ResourceLimits, WorkerRequest
from .resource_scheduler import ResourceBudget, ResourceScheduler
from .supervisor import Cancellation, WorkerSupervisor

#: Environment variable that tells a worker which process to outlive-check (see `foamcad.sched.parent_watch`).
PARENT_ENV = "FOAMCAD_PARENT_PID"

#: A worker that dies sooner than this after starting counts toward the respawn limit.
FAST_DEATH_SECONDS = 5.0
MAX_FAST_DEATHS = 3
IDLE_POLL = 0.02
HOT_POLL = 0.001
#: BUG-4503: the reader polls every HOT_POLL only this long after the last send or reply; then it waits a tenth of the
#: quiet time, at most IDLE_POLL. A 2 s task was polled ~650 times a second, each poll a few file probes holding the
#: GIL the GUI thread needs; a reply now waits at most a tenth of its task's time (20 ms at most) to be seen.
#: BUG-4732: only where the OS cannot say that a file has come. On Windows `Event.wait(0.001)` returns after 15.6 ms
#: (the system clock's tick), so each reply was seen up to that much late: half of a small command's round trip.
HOT_WINDOW = 0.02
BACKOFF = 0.1
#: BUG-2483: the reader's longest sleep when nothing is pending and every worker is ready (`wake` ends it at once).
IDLE_WAIT = 1.0
#: BUG-2636: the reader thread holds the GIL while it reads a reply and runs its callback; a reply whose `poll` or
#: callback takes longer than this is recorded in `WorkerPool.reader_holds` (the latest `READER_HOLDS_KEPT`).
READER_HOLD_MS = 20.0
READER_HOLDS_KEPT = 64
#: BUG-2483: how often a resident worker's supervisor checks its process and limits (was 10 ms: 100 wake-ups a
#: second per worker in the GUI process). A kill wakes it at once (`Cancellation.wait`); a crash is seen within this.
SUPERVISE_SECONDS = 0.25
#: BUG-2525: the step once the worker has been idle for a while (`supervisor.next_poll_seconds`).
SUPERVISE_IDLE_SECONDS = 2.0

#: BUG-2248: an application pool's private directory is ``<temp>/foamcad-sched-<owner pid>-<random>``.
ROOT_PREFIX = "foamcad-sched-"
#: A directory being deleted by a sweep (renamed first, so a half-deleted one is finished by the next sweep).
DEAD_PREFIX = ROOT_PREFIX + "dead-"
#: A directory from before the owner pid was in its name is swept only when this old (seconds since last change).
LEGACY_MIN_AGE = 3600.0


def memory_limit_detail(limit: int, peak: int, **machine) -> str:
    """BUG-4776: the refusal when a pool worker hits its memory cap. The offload worker's text says to raise the core
    budget; here that starts more workers on the same memory, so the setting that really gives more is named, if any."""
    better = budget.setting_for_more_memory(limit, **machine)
    advice = ("Set Cores used for computing to %d in Preferences > FoamCAD > Performance and restart (each worker then "
              "gets %.1f GiB), or split" % (better[0], better[1] / budget.GIB)) if better else "Split"
    return (f"Memory limit: the background worker reached its {limit / budget.GIB:.1f} GiB share of the memory "
            f"(peak {peak / budget.GIB:.1f} GiB), so the operation was not run and the model is unchanged. "
            f"{advice} the operation into smaller parts.")


def process_use(pid) -> tuple[float, int]:
    """(CPU seconds, committed bytes) of a running process; (0.0, 0) when it cannot be read."""
    if os.name != "nt" or not pid:
        return 0.0, 0
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in ("peak_ws", "ws", "a", "b", "c", "d", "committed", "peak")]

    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    handle = kernel.OpenProcess(0x1000, False, int(pid))      # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return 0.0, 0
    try:
        counters, times = Counters(cb=ctypes.sizeof(Counters)), [wintypes.FILETIME() for _ in range(4)]
        kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
        kernel.GetProcessTimes(handle, *[ctypes.byref(t) for t in times])
        cpu = sum((t.dwHighDateTime << 32) + t.dwLowDateTime for t in times[2:]) / 1e7
        return cpu, int(counters.committed)
    finally:
        kernel.CloseHandle(handle)


def _poll_delay(quiet: float) -> float:
    """BUG-4503: the reader's sleep while replies are awaited, ``quiet`` seconds after the last send or reply."""
    return HOT_POLL if quiet < HOT_WINDOW else min(IDLE_POLL, quiet * BACKOFF)


def root_prefix(pid=None) -> str:
    """The `mkdtemp` prefix of this process's pool directory: it names the owner so a later start can sweep it."""
    return "%s%d-" % (ROOT_PREFIX, os.getpid() if pid is None else int(pid))


def _owner_pid(name):
    """The owner pid in a ``foamcad-sched-<pid>-<random>`` name, or None for an older (legacy) name."""
    head, sep, _rest = name[len(ROOT_PREFIX):].partition("-")
    return int(head) if sep and head.isdigit() else None


def sweep_stale_roots(temp_dir, *, alive=None, now=None, legacy_min_age=LEGACY_MIN_AGE) -> dict:
    """BUG-2248: remove the ``foamcad-sched-*`` directories a previous FoamCAD left in *temp_dir*.

    A directory is removed only when its owner is gone: the pid in its name is not a running process (*alive*,
    default `jobstore._process_alive`; a reused pid reads as alive, which only keeps the folder), or, for a legacy
    name with no pid, it has not changed for *legacy_min_age* seconds. Ours (this pid) is never touched. Before
    deleting, the directory is renamed to ``foamcad-sched-dead-*``: Windows refuses that while any file in it is
    open, so a folder still in use is left alone. Returns ``{"removed": n, "kept": n, "busy": n}``."""
    import shutil  # noqa: PLC0415

    if alive is None:
        from .jobstore import _process_alive as alive  # noqa: PLC0415
    now = time.time() if now is None else now
    counts = {"removed": 0, "kept": 0, "busy": 0}
    try:
        names = [n for n in os.listdir(temp_dir) if n.startswith(ROOT_PREFIX)]
    except OSError:
        return counts
    for name in names:
        path = Path(temp_dir) / name
        try:
            if path.is_symlink() or not path.is_dir():
                counts["kept"] += 1
                continue
            if not name.startswith(DEAD_PREFIX):
                pid = _owner_pid(name)
                if pid is not None:
                    stale = pid != os.getpid() and not alive(pid)
                else:
                    stale = now - path.stat().st_mtime >= legacy_min_age
                if not stale:
                    counts["kept"] += 1
                    continue
                doomed = path.with_name(DEAD_PREFIX + uuid.uuid4().hex[:12])
                os.rename(path, doomed)
                path = doomed
        except OSError:
            counts["busy"] += 1
            continue
        shutil.rmtree(path, ignore_errors=True)
        counts["busy" if path.exists() else "removed"] += 1
    return counts


class LaneTransport(SpoolTransport):
    """`SpoolTransport` whose requests may name a document lane (2D.2a): one worker holds a replica per document and
    the worker side (`foamcad.sched.worker_facade.LaneWorker`) picks the replica by the header's ``lane``."""

    def __init__(self, directory, key: str = ""):
        super().__init__(directory)
        self.key = key

    def send(self, msg, lane=None) -> int:
        if lane is None:
            return super().send(msg)
        n, write = self.prepare(msg, lane)
        write()
        return n

    def prepare(self, msg, lane=None):
        """BUG-4537: (n, write) for request `msg`: the number is taken and the message encoded now, on the caller's
        thread; `write()` puts the files in the spool and may block on the disk, so `WorkerPool` runs it on its
        sender thread. Writes must run in request order (the worker reads n, n+1, ...)."""
        header, payload = (dict(msg), None) if isinstance(msg, dict) else messages.to_wire(msg)
        if lane is not None:
            header["lane"] = lane
        n = self._n
        self._n += 1

        def write():
            block = spool.write(self.directory, "req", n, header, payload, shared=self.key)
            if block is not None:       # BUG-4732: kept until the reply, which may have been taken by now
                self._blocks[n] = block
                if self._taken >= n:
                    self._blocks.pop(n, block).close()
        return n, write


class WorkerGone(Exception):
    """The worker process ended before answering. `memory` is True when the host killed it for its memory cap,
    `stopped` when it ended itself because the kernel did not come back (BUG-5121): neither is worth another try."""

    def __init__(self, detail, *, memory=False, stopped=False):
        super().__init__(detail)
        self.detail = detail
        self.memory = memory
        self.stopped = stopped


class Slot:
    def __init__(self, name):
        self.name = name
        self.incarnation = 0
        self.token = ""
        self.cancellation = None
        self.capture = {}
        self.started = 0.0
        self.alive = False
        self.ready = False
        self.disabled = False
        self.fast_deaths = 0
        self.transport = None
        self.outbox = []          # (msg, callback, lane) written once the worker has announced `ready`
        self.killed = False       # `kill` ran and the process has not been reaped yet: it must not be sent work
        self.after_kill = []      # (msg, callback, lane) sent in that window; they go to the replacement worker
        self.pending = {}         # request number -> callback
        self.pid = None
        self.generation = 0       # bumped on every (re)spawn; callers compare it to notice a replacement


class WorkerPool:
    #: BUG-4809: a worker that used half of its 24 h of wall or processor time, or holds half of its memory cap, is
    #: replaced between tasks, so no edit is stopped by a limit the worker's earlier work used up. A large model fills
    #: a new worker again: memory is looked at only once the worker is this old.
    WORN_SECONDS = 43200.0
    WORN_MEMORY = 0.5
    WORN_MEMORY_AGE = 1800.0

    def __init__(self, root, executable, module_path, environment, size, *, memory_bytes=None, occt_threads=None,
                 enforce_os_limits=True, on_exit=None, extra_env=None):
        self.size = int(size)
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.executable = Path(executable)
        self.module_path = Path(module_path)
        self.environment = dict(environment)
        # A resident worker holds its memory cap for its whole life. It is admitted against a private budget (one
        # slot and one cap per worker, sized from `compute.budget`), not the shared one the offload and preview
        # jobs wait on: the pool must neither starve them nor wait for them. The cap itself is still enforced.
        self.memory_bytes = int(memory_bytes or budget.worker_memory_cap(running_tasks=self.size))
        self.resource = ResourceScheduler(self.root / "budget.sqlite",
                                          initial_budget=ResourceBudget(self.size, self.memory_bytes * self.size))
        self.occt_threads = occt_threads
        self.enforce_os_limits = enforce_os_limits
        self.on_exit = on_exit
        self.extra_env = dict(extra_env or {})
        self.slots = {f"p{i}": Slot(f"p{i}") for i in range(self.size)}
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.activity = time.monotonic()  # BUG-4503: the last send or reply (`_poll_delay`)
        self.closed = False
        self.events = []
        self.reader_holds = deque(maxlen=READER_HOLDS_KEPT)   # BUG-2636: (slot, n, bytes, poll ms, callback ms)
        self._reader = None
        #: BUG-4537: request files are written by one sender thread, in order, never by the caller (the GUI thread
        #: waited 10.5 s in a spool write while another tree was being copied onto the same disk).
        self._writes = deque()
        self._writes_ready = threading.Event()
        self._sender = None
        #: 2D.2a: an application pool is shared by every document (`lane`); a slot runs one task at a time whichever
        #: document it is for, so the busy and claimed records are the pool's, shared by every lane's executor.
        self.busy = {}
        self.claimed = {}
        self.shares = {}    # slot name -> threads of its task (BUG-4808)

    def lane(self, name):
        """The view of this pool that one document's executor uses (`PoolLane`)."""
        return PoolLane(self, name)

    # -- lifecycle -----------------------------------------------------------------------------------------
    def start(self):
        """Spawn every slot's worker (non-blocking) and start the reader."""
        if self._reader is None:
            self._reader = threading.Thread(target=self._read_loop, name="FoamCAD-worker-reader", daemon=True)
            self._reader.start()
        for slot in self.slots.values():
            self._spawn(slot)

    def _limits(self):
        return ResourceLimits(wall_seconds=86400.0, cpu_seconds=86400.0, memory_bytes=self.memory_bytes,
                              output_bytes=64 * 1024 ** 2)

    def _spawn(self, slot):
        with self.lock:
            if self.closed or slot.disabled:
                return
            slot.incarnation += 1
            slot.generation += 1
            slot.token = f"pw-{slot.name}-{uuid.uuid4().hex[:10]}"
            slot.cancellation = Cancellation()
            slot.capture = {}
            slot.started = time.monotonic()
            slot.alive, slot.ready, slot.transport, slot.pid = True, False, None, None
            slot.killed = False
            token, cancellation, capture, generation = slot.token, slot.cancellation, slot.capture, slot.generation
        env = {"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", budget.ENV: str(budget.core_budget()),
               PARENT_ENV: str(os.getpid())}  # BUG-2235: the worker exits when this process is gone
        if self.occt_threads:
            env["FOAMCAD_OFFLOAD_OCCT_THREADS"] = str(self.occt_threads)
        env.update(self.extra_env)
        limits = self._limits()
        supervisor = WorkerSupervisor(self.root, allowed_executables=(self.executable,),
                                      base_environment=self.environment,
                                      require_os_limits=bool(self.enforce_os_limits),
                                      enforce_os_limits=self.enforce_os_limits, admission_priority=0,
                                      poll_seconds=SUPERVISE_SECONDS, resource_scheduler=self.resource,
                                      idle_poll_seconds=SUPERVISE_IDLE_SECONDS)
        request = WorkerRequest(token, "scheduler-worker",
                                (str(self.executable), str(self.module_path / "Host" / "worker_pool_entry.py")),
                                token, (), (), limits, environment=env)

        def on_event(event):
            if event.event == "started":
                slot.pid = event.payload.get("pid")

        def run():
            outcome, error = None, None
            try:
                outcome = supervisor.run(request, source_root=self.root, cancellation=cancellation,
                                         capture=capture, on_event=on_event)
            except Exception as exc:  # noqa: BLE001
                error = exc
            self._ended(slot, generation, token, outcome, error, capture, limits.memory_bytes)

        threading.Thread(target=run, name="FoamCAD-worker-" + slot.name, daemon=True).start()
        self.wake.set()     # BUG-2483: the reader watches for this worker's `ready` again

    def _ended(self, slot, generation, token, outcome, error, capture, limit):
        detail, memory, stopped = "", False, False
        if error is not None:
            detail = f"{type(error).__name__}: {error}"
        elif outcome is not None:
            detail = f"{getattr(outcome.state, 'value', outcome.state)}: {outcome.detail or ''}".strip()
            peak = int(capture.get("usage", {}).get("peak_memory_bytes", 0) or 0)
            if "memory" in (outcome.detail or ""):
                memory, detail = True, memory_limit_detail(limit, max(peak, limit))
            elif outcome.returncode == KERNEL_STOP_EXIT:
                stopped, detail = True, kernel_stop_detail()
            elif outcome.returncode not in (0, None):
                detail += f" (exit code {outcome.returncode}) {capture.get('stderr_text', '')[-400:]}"
        with self.lock:
            stale = slot.generation != generation
            if not stale:
                slot.alive, slot.ready = False, False
                gone = list(slot.pending.values()) + [cb for _m, cb, _l in slot.outbox]
                # BUG-2245: work sent after the kill was never written to the dying process: it moves to the next
                slot.pending, slot.outbox = {}, list(slot.after_kill)
                slot.after_kill = []
                fast = time.monotonic() - slot.started < FAST_DEATH_SECONDS
                slot.fast_deaths = slot.fast_deaths + 1 if fast else 0
                if slot.fast_deaths >= MAX_FAST_DEATHS:
                    slot.disabled = True
                if slot.disabled or self.closed:    # nothing will replace it: the carried work fails now
                    gone += [cb for _m, cb, _l in slot.outbox]
                    slot.outbox = []
            else:
                gone = []
            self.events.append({"event": "exit", "slot": slot.name, "detail": detail, "memory": memory,
                                "stale": stale})
        try:
            remove_private_directory(self.root / token, self.root)
        except (OSError, ValueError):
            pass
        for callback in gone:
            if callback is not None:
                callback(WorkerGone(detail or "the worker process ended", memory=memory, stopped=stopped))
        if stale:
            return
        if self.on_exit is not None:
            self.on_exit(slot.name, detail, memory)
        if not self.closed and not slot.disabled:
            self._spawn(slot)

    # -- messages ------------------------------------------------------------------------------------------
    def send(self, name, msg, callback, lane=None):
        """Queue `msg` for worker `name` (for document `lane`, None: the worker's single replica); `callback(reply)`
        (or `callback(WorkerGone)`) runs on the reader thread."""
        with self.lock:
            slot = self.slots[name]
            if not slot.alive:
                dead = True
            else:
                dead = False
                if slot.killed:
                    slot.after_kill.append((msg, callback, lane))
                elif slot.transport is None:
                    slot.outbox.append((msg, callback, lane))
                else:
                    self._write(slot, msg, callback, lane)
        if dead and callback is not None:
            callback(WorkerGone("the worker is not running"))
        self.activity = time.monotonic()
        self.wake.set()

    def _write(self, slot, msg, callback, lane=None):
        """Register `callback` for the next request and queue its files for the sender thread (call under `lock`)."""
        n, write = slot.transport.prepare(msg, lane)
        slot.pending[n] = callback
        self._writes.append((slot, slot.generation, n, write))
        if self._sender is None:
            self._sender = threading.Thread(target=self._send_loop, name="FoamCAD-worker-sender", daemon=True)
            self._sender.start()
        self._writes_ready.set()

    def _send_loop(self):
        """BUG-4537: write queued requests in order; a failed write is that request's answer."""
        while True:
            self._writes_ready.wait()
            self._writes_ready.clear()
            while self._writes:
                slot, generation, n, write = self._writes.popleft()
                try:
                    write()
                except Exception as exc:  # noqa: BLE001
                    with self.lock:     # a replaced worker's numbers start again: only this incarnation's
                        callback = slot.pending.pop(n, None) if slot.generation == generation else None
                    if callback is not None:
                        callback(exc)
                self.activity = time.monotonic()
                self.wake.set()

    def close_lane(self, lane):
        """A document closed: every worker drops its replica of it (no reply is awaited)."""
        for name, slot in self.slots.items():
            if slot.alive and not self.closed:
                self.send(name, {"kind": "close_lane"}, None, lane)

    def kill(self, name):
        """Cancel = kill the worker. Callbacks still waiting get `WorkerGone`; a fresh worker replaces it."""
        with self.lock:
            slot = self.slots[name]
            cancellation = slot.cancellation
            slot.fast_deaths = 0
            slot.killed = slot.alive
        if cancellation is not None:
            cancellation.cancel()

    def replace_worn(self, held=()):
        """BUG-4809: replace one worn worker that has nothing to do and is not in `held`, while another one is ready to
        take work. Returns its name, or None. The next copy of a document goes to the new process as after a crash."""
        with self.lock:
            ready = [s for s in self.slots.values() if s.alive and s.ready and not s.killed]
            if len(ready) < 2 or self.closed:
                return None
            for slot in ready:
                age = time.monotonic() - slot.started
                if (age < min(self.WORN_MEMORY_AGE, self.WORN_SECONDS) or slot.name in self.busy
                        or slot.name in self.claimed or slot.name in held or slot.pending or slot.outbox):
                    continue
                cpu, committed = process_use(slot.pid)
                if (age >= self.WORN_SECONDS or cpu >= self.WORN_SECONDS
                        or committed >= self.WORN_MEMORY * self.memory_bytes):
                    self.events.append({"event": "worn", "slot": slot.name, "age_s": round(age), "cpu_s": round(cpu),
                                        "committed": committed})
                    self.kill(slot.name)
                    return slot.name
        return None

    def ready(self, name):
        return self.slots[name].ready

    def alive(self, name):
        slot = self.slots[name]
        return slot.alive and not slot.disabled

    def usable(self):
        return [n for n, s in self.slots.items() if s.alive and not s.disabled]

    def wait_ready(self, timeout=120.0, count=None):
        """Block (tests, start-up checks) until `count` workers (default all enabled) announced `ready`."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            enabled = [s for s in self.slots.values() if not s.disabled]
            want = len(enabled) if count is None else count
            if sum(1 for s in enabled if s.ready and not s.killed) >= want and want > 0:   # BUG-2267: a killed worker not yet reaped is not ready
                return True
            time.sleep(0.02)
        return False

    def error_text(self, name):
        slot = self.slots[name]
        try:
            return (self.root / slot.token / "tmp" / "error.txt").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    # -- reader --------------------------------------------------------------------------------------------
    def _read_loop(self):
        files = spool.DirectoryWaiter(self.root, subtree=True)   # BUG-4732
        while not self.closed:
            busy = starting = False
            for slot in list(self.slots.values()):
                if not slot.alive:
                    continue
                if slot.transport is None:
                    tmp = self.root / slot.token / "tmp"
                    try:
                        key = (tmp / "ready").read_text(encoding="utf-8")     # BUG-4732: `spool.new_key`
                    except OSError:     # not there yet, or held for a moment by the scan
                        key = None
                    if key is not None:
                        with self.lock:
                            if slot.alive and slot.transport is None:
                                slot.transport = LaneTransport(tmp, key)
                                slot.ready = True
                                for msg, callback, lane in slot.outbox:
                                    self._write(slot, msg, callback, lane)
                                slot.outbox = []
                    else:
                        busy = busy or bool(slot.outbox)
                        starting = True
                        continue
                for n in sorted(slot.pending):
                    busy = True
                    t0 = time.perf_counter()
                    try:
                        reply = slot.transport.poll(n)
                    except Exception as exc:  # noqa: BLE001 - a protocol error is that request's answer
                        reply = exc
                    if reply is None:
                        break
                    t1 = time.perf_counter()
                    self.activity = time.monotonic()
                    with self.lock:
                        callback = slot.pending.pop(n, None)
                    if callback is not None:
                        callback(reply)
                    t2 = time.perf_counter()
                    if max(t1 - t0, t2 - t1) * 1000.0 > READER_HOLD_MS:
                        self.reader_holds.append((slot.name, n, getattr(slot.transport, "last_reply_bytes", 0),
                                                  round((t1 - t0) * 1000.0, 1), round((t2 - t1) * 1000.0, 1)))
            if busy and files.os_wait:   # BUG-4732: a reply's rename ends the wait; so do the pool's other files
                files.wait(IDLE_POLL)
                time.sleep(HOT_POLL)     # one look for all the files of a message, and never a look per file
            elif busy:  # BUG-4503: hot right after a send or reply, then backing off; a send ends the wait
                if self.wake.wait(_poll_delay(time.monotonic() - self.activity)):
                    self.wake.clear()
            else:   # BUG-2483: nothing in flight and nobody starting: sleep until `send`, `_spawn` or `close`
                self.wake.wait(IDLE_POLL if starting else IDLE_WAIT)
                self.wake.clear()
        files.close()

    def close(self, wait=True, timeout=30.0):
        with self.lock:
            self.closed = True
            slots = list(self.slots.values())
        for slot in slots:
            if slot.cancellation is not None:
                slot.cancellation.cancel()
        self.wake.set()
        if wait:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline and any(s.alive for s in slots):
                time.sleep(0.02)

    def discard_root(self, timeout=120.0, *, wait=False):
        """BUG-2248: delete this pool's private directory once its workers are gone (after `close`).

        The caller owns the directory (a `mkdtemp` per document). It is removed on a daemon thread, retrying while a
        worker or the budget database still holds a file open; returns that thread (or None when already gone)."""
        import shutil  # noqa: PLC0415

        root, slots = self.root, list(self.slots.values())

        def finish():
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if not any(s.alive for s in slots):
                    shutil.rmtree(root, ignore_errors=True)
                    if not root.exists():
                        return
                time.sleep(0.2)

        if not root.exists():
            return None
        thread = threading.Thread(target=finish, name="FoamCAD-pool-root-cleanup", daemon=True)
        thread.start()
        if wait:
            thread.join(timeout)
        return thread


class PoolLane:
    """One document's view of the application pool (2D.2a), duck-typed as the pool `PoolExecutor` drives: the same
    slots, busy and claimed records, but every message goes to that document's replica in each worker, and closing
    the lane drops those replicas instead of stopping the workers."""

    def __init__(self, pool, name):
        self.pool, self.name = pool, name
        self.size, self.slots = pool.size, pool.slots
        self.busy, self.claimed, self.shares = pool.busy, pool.claimed, pool.shares

    def send(self, name, msg, callback):
        self.pool.send(name, msg, callback, self.name)

    def kill(self, name):
        self.pool.kill(name)

    def ready(self, name):
        return self.pool.ready(name)

    def usable(self):
        return self.pool.usable()

    def error_text(self, name):
        return self.pool.error_text(name)

    def close(self, wait=False, timeout=0.0):
        self.pool.close_lane(self.name)

    def discard_root(self, *_args, **_kwargs):
        return None    # the directory is the application pool's
