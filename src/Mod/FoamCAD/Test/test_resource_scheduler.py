# SPDX-License-Identifier: LGPL-2.1-or-later
"""Cross-process admission, cancellation and stale-host recovery."""
import multiprocessing as mp
from dataclasses import replace
import os
import tempfile
import time
import unittest
import sqlite3
import sys
import threading
from pathlib import Path
from unittest.mock import patch

from Host.resource_scheduler import (QueueCancelled, ResourceBudget,
                                     ResourceScheduler)
from Host.protocol import ResourceLimits, WorkerRequest, WorkerState
from Host.supervisor import Cancellation, WorkerSupervisor
from Host.preview_pool import ContainedPreviewRunner

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_worker_host import JobManagerCase, WRITE_OUTPUT
from test_build_runner import request as build_request
from Host.build_runner import BuildRunnerError, execute as execute_build

MIB = 1024**2
# BUG-2615: how long a test waits for something it started (a spawned interpreter, a build chain of
# three interpreters, a thread reaching the queue) before calling it a failure. Under machine load a
# spawned child took more than the 10 s these waits used to allow, so a healthy run failed. Every
# wait below still ends the moment its condition holds; only a broken run waits this long.
STARTUP_S = 120


def _diagnostics(scheduler):
    """The scheduler's diagnostics once its store answers (it says "unavailable" while a writer holds
    the lock past its 0.2 s read timeout, which a loaded machine can do)."""
    deadline = time.monotonic() + STARTUP_S
    state = scheduler.diagnostics()
    while state.get("status") == "unavailable" and time.monotonic() < deadline:
        time.sleep(.05)
        state = scheduler.diagnostics()
    return state


class _Cancel:
    def __init__(self, event):
        self.event = event

    @property
    def requested(self):
        return self.event.is_set()


class _Deadline:
    """A cancellation that is requested once ``seconds`` have passed: a wait that should end fails, not hangs."""

    def __init__(self, seconds):
        self.at = time.monotonic() + seconds

    @property
    def requested(self):
        return time.monotonic() > self.at


def _hold(path, ready, release, size, crash=False):
    scheduler = ResourceScheduler(path)
    reservation = scheduler.acquire(memory_bytes=size)
    ready.set()
    if crash:
        os._exit(0)
    release.wait(STARTUP_S)
    reservation.release()


def _wait(path, cancel, result, size):
    scheduler = ResourceScheduler(path)
    try:
        with scheduler.acquire(memory_bytes=size, cancellation=_Cancel(cancel)) as lease:
            result.put(("admitted", lease.waited_seconds))
    except QueueCancelled:
        result.put(("cancelled", 0))


def _initialise(path, result):
    try:
        scheduler = ResourceScheduler(path)
        result.put(scheduler.budget().worker_slots)
    except Exception as exc:
        result.put(type(exc).__name__ + ": " + str(exc))


def _crash_build_host(root, scheduler_path):
    root = Path(root)
    # BUG-2723: both write their pid, so the test can wait for the tree to end instead of guessing how long the
    # kernel takes to end it. 'started' appears complete (renamed into place), and both outlive every wait of the
    # test unless they are killed: a child on a 2 s fuse wrote its 'survived' marker under load before the kernel
    # had ended it (1 of 30 runs), which says nothing about whether it was killed.
    child = ("import os, time; from pathlib import Path; "
             "Path('started.tmp').write_text(str(os.getpid())); os.replace('started.tmp', 'started'); "
             "time.sleep(600)")
    parent = ("import os,subprocess,sys,time; from pathlib import Path; "
              "Path('parent').write_text(str(os.getpid())); "
              f"subprocess.Popen([sys.executable,'-c',{child!r}]); "
              "time.sleep(600)")
    # The command's own 30 s timeout must not end the tree before the child has started: under load two
    # interpreter start-ups took longer than that, and 'started' never appeared (seen while proving BUG-2723).
    command = build_request((sys.executable, "-c", parent))
    command = replace(command, commands=(replace(command.commands[0], timeout_seconds=900),))
    execute_build(command, root,
                  host_id="host-1", root_id="root-1", image_id="image-1",
                  executable_roots=(Path(sys.executable).resolve().parent,),
                  source_revision="abcdef0", source_clean=True,
                  resource_scheduler=ResourceScheduler(scheduler_path))


def _reap(process):
    if getattr(process, "_popen", None) is None:  # never started (BUG-4530: its start may have timed out)
        return
    if process.is_alive():
        process.terminate()
    process.join(10)


def _start_bounded(process, seconds=STARTUP_S):
    """process.start(), failing the test if it has not returned within `seconds`.

    BUG-4530: during a burst of 0xC0000142 process-start failures a full unit run hung for good inside
    _winapi.CreateProcess (multiprocessing spawn), which has no timeout of its own. start() runs on a daemon
    thread, so a start that never returns fails this test and cannot keep the interpreter from exiting."""
    failure = []

    def start():
        try:
            process.start()
        except BaseException as exc:  # noqa: BLE001 - re-raised on the test's thread below
            failure.append(exc)

    starter = threading.Thread(target=start, name="start " + process.name, daemon=True)
    starter.start()
    starter.join(seconds)
    if starter.is_alive():
        raise AssertionError("starting child process %s did not return in %.0f s (stuck process start)"
                             % (process.name, seconds))
    if failure:
        raise failure[0]


def _started(case, process):
    """Start a child that cannot outlive its test: daemon, and terminated and joined in cleanup even when an
    assertion fails first (a stray holder kept a failed unittest run from exiting)."""
    process.daemon = True
    case.addCleanup(_reap, process)
    _start_bounded(process)
    getattr(case, "children", []).append((process, time.monotonic()))
    return process


def _end_strays(pids):
    """End the processes of `pids` that are still running (a failed test must not leave its build tree behind,
    holding the temporary directory)."""
    for pid in pids:
        if not _process_ended(pid, 0):
            try:
                os.kill(pid, 9)
            except OSError:
                pass
            _process_ended(pid, 10)


def _process_ended(pid, timeout_s):
    """True when process ``pid`` has ended within ``timeout_s`` (waits on its handle; no signal is sent)."""
    if os.name != "nt":
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            time.sleep(.02)
        return False
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return True  # no such process any more
    try:
        return kernel32.WaitForSingleObject(handle, int(timeout_s * 1000)) == 0  # WAIT_OBJECT_0
    finally:
        kernel32.CloseHandle(handle)


class ResourceSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "admission.sqlite3"
        self.scheduler = ResourceScheduler(self.path,
                                           initial_budget=ResourceBudget(1, 256 * MIB))
        self.ctx = mp.get_context("spawn")
        self.children = []
        self.queue_note = ""

    def _start_holder(self, *, crash=False):
        ready, release = self.ctx.Event(), self.ctx.Event()
        process = self.ctx.Process(target=_hold,
                                   args=(self.path, ready, release, 192 * MIB, crash))
        _started(self, process)
        self.assertTrue(ready.wait(STARTUP_S), "holder never acquired the global slot")
        return process, release

    def _queued(self):
        began = time.monotonic()
        deadline = began + STARTUP_S
        while time.monotonic() < deadline:
            state = _diagnostics(self.scheduler)
            if state.get("queued_workers"):
                return True
            time.sleep(.05)
        now = time.monotonic()
        self.queue_note = "not queued after %.2fs; diagnostics=%r; children=%s" % (
            now - began, state, [(p.name, p.is_alive(), p.exitcode, round(now - t, 2)) for p, t in self.children])
        return False

    def test_separate_hosts_share_worker_and_reserved_memory_caps(self):
        holder, release = self._start_holder()
        cancel, result = self.ctx.Event(), self.ctx.Queue()
        waiter = self.ctx.Process(target=_wait,
                                  args=(self.path, cancel, result, 128 * MIB))
        _started(self, waiter)
        try:
            self.assertTrue(self._queued(), self.queue_note)
            state = _diagnostics(self.scheduler)
            self.assertEqual((state["active_workers"], state["queued_workers"]), (1, 1))
            self.assertEqual(state["reserved_memory_bytes"], 192 * MIB)
            self.assertEqual(state["reserved_slots"], 1)
            release.set()
            self.assertEqual(result.get(timeout=STARTUP_S)[0], "admitted")
        finally:
            release.set()
            holder.join(STARTUP_S)
            waiter.join(STARTUP_S)
        self.assertEqual(_diagnostics(self.scheduler)["active_workers"], 0)

    def test_queued_cancellation_does_not_launch_worker(self):
        holder, release = self._start_holder()
        cancel, result = self.ctx.Event(), self.ctx.Queue()
        waiter = self.ctx.Process(target=_wait,
                                  args=(self.path, cancel, result, 128 * MIB))
        _started(self, waiter)
        try:
            self.assertTrue(self._queued(), self.queue_note)
            cancel.set()
            self.assertEqual(result.get(timeout=STARTUP_S)[0], "cancelled")
            waiter.join(STARTUP_S)
            self.assertEqual(_diagnostics(self.scheduler)["queued_workers"], 0)
        finally:
            release.set()
            holder.join(STARTUP_S)

    def test_crashed_host_reservation_is_reaped(self):
        holder, release = self._start_holder(crash=True)
        holder.join(STARTUP_S)
        self.assertEqual(holder.exitcode, 0)
        with self.scheduler.acquire(memory_bytes=128 * MIB) as lease:
            self.assertLess(lease.waited_seconds, 3)
            self.assertEqual(_diagnostics(self.scheduler)["active_workers"], 1)
        self.assertEqual(_diagnostics(self.scheduler)["active_workers"], 0)

    def test_budget_persists_and_cannot_multiply_across_clients(self):
        second = ResourceScheduler(self.path, initial_budget=ResourceBudget(8, 8 * 1024**3))
        self.assertEqual(second.budget(), ResourceBudget(1, 256 * MIB))
        with self.assertRaisesRegex(Exception, "exceeds"):
            second.acquire(memory_bytes=300 * MIB)

    def test_concurrent_first_open_serializes_schema_creation(self):
        path = Path(self.temp.name) / "new-shared.sqlite3"
        result = self.ctx.Queue()
        hosts = [self.ctx.Process(target=_initialise, args=(path, result))
                 for _ in range(3)]
        for host in hosts:
            _started(self, host)
        values = [result.get(timeout=STARTUP_S) for _ in hosts]
        for host in hosts:
            host.join(STARTUP_S)
            self.assertEqual(host.exitcode, 0)
        self.assertEqual(len(set(values)), 1)
        self.assertIsInstance(values[0], int)

    def test_budget_shrink_refuses_live_reservations(self):
        with self.scheduler.acquire(memory_bytes=192 * MIB):
            with self.assertRaisesRegex(Exception, "active reservations"):
                self.scheduler.configure(ResourceBudget(1, 128 * MIB))
            self.assertEqual(self.scheduler.budget().memory_bytes, 256 * MIB)
        self.scheduler.configure(ResourceBudget(1, 128 * MIB))
        self.assertEqual(self.scheduler.budget().memory_bytes, 128 * MIB)

    def test_budget_raise_cannot_bypass_exclusive_build(self):
        with self.scheduler.acquire_exclusive():
            with self.assertRaisesRegex(Exception, "active reservations"):
                self.scheduler.configure(ResourceBudget(2, 512 * MIB))
            state = _diagnostics(self.scheduler)
            self.assertEqual(state["reserved_slots"], state["budget"]["worker_slots"])
            self.assertEqual(state["reserved_memory_bytes"], state["budget"]["memory_bytes"])

    def test_unknown_owner_identity_keeps_reservation_fail_closed(self):
        with self.scheduler.acquire(memory_bytes=192 * MIB) as lease:
            with patch("Host.resource_scheduler._owner_alive", return_value=None):
                with self.scheduler._connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    self.scheduler._clean_stale(db)
                    count = db.execute("SELECT COUNT(*) FROM tickets WHERE token=?",
                                       (lease.token,)).fetchone()[0]
            self.assertEqual(count, 1)

    def test_supervisor_cancels_queued_worker_before_launch(self):
        supervisor = WorkerSupervisor(
            Path(self.temp.name) / "workers", allowed_executables=(Path(sys.executable),),
            base_environment=os.environ, resource_scheduler=self.scheduler)
        request = WorkerRequest("queue-cancel", "queue-cancel",
                                (sys.executable, "-c", "pass"), "queue-cancel",
                                (), (), ResourceLimits(5, 5, 128 * MIB, 1024))
        cancellation = Cancellation()
        outcome = []
        with self.scheduler.acquire(memory_bytes=192 * MIB):
            thread = threading.Thread(daemon=True, target=lambda: outcome.append(supervisor.run(
                request, source_root=Path(self.temp.name), cancellation=cancellation)))
            thread.start()
            self.assertTrue(self._queued(), self.queue_note)
            cancellation.cancel()
            thread.join(STARTUP_S)
        self.assertFalse(thread.is_alive())
        self.assertEqual(outcome[0].state, WorkerState.CANCELLED)
        self.assertFalse((Path(self.temp.name) / "workers" / "queue-cancel").exists())

    def test_a_busy_store_delays_an_admission_it_does_not_refuse(self):
        """BUG-316: another process holding the shared store for a couple of seconds (a commit on a
        loaded disk) made the budget read give up after 0.2 s, and a preview child that could not be
        admitted showed 'Background preview did not complete'. An admission waits for the store."""
        held = threading.Event()

        def hold():
            db = sqlite3.connect(str(self.path), isolation_level=None)
            db.execute("BEGIN EXCLUSIVE")
            held.set()
            time.sleep(2.0)
            db.execute("COMMIT")
            db.close()

        thread = threading.Thread(daemon=True, target=hold)
        thread.start()
        try:
            self.assertTrue(held.wait(STARTUP_S))
            reservation = self.scheduler.acquire(memory_bytes=64 * MIB)
        finally:
            thread.join(STARTUP_S)
        reservation.release()

    def test_supervisor_refuses_store_failure_without_launch(self):
        class BrokenScheduler:
            def acquire(self, **_):
                raise sqlite3.OperationalError("database unavailable")

        supervisor = WorkerSupervisor(
            Path(self.temp.name) / "workers", allowed_executables=(Path(sys.executable),),
            resource_scheduler=BrokenScheduler())
        request = WorkerRequest("store-failure", "store-failure",
                                (sys.executable, "-c", "pass"), "store-failure",
                                (), (), ResourceLimits(5, 5, 128 * MIB, 1024))
        result = supervisor.run(request, source_root=Path(self.temp.name))
        self.assertEqual(result.state, WorkerState.PROTOCOL_ERROR)
        self.assertIn("shared resource admission unavailable", result.detail)
        self.assertFalse((Path(self.temp.name) / "workers" / "store-failure").exists())

    def test_interactive_preview_has_priority_over_waiting_batch(self):
        order = []
        reservation = self.scheduler.acquire(memory_bytes=192 * MIB)
        try:
            def request(name, priority):
                with self.scheduler.acquire(memory_bytes=128 * MIB,
                                            priority=priority):
                    order.append(name)

            batch = threading.Thread(daemon=True, target=request, args=("batch", 10))
            preview = threading.Thread(daemon=True, target=request, args=("preview", 0))
            batch.start()
            self.assertTrue(self._queued(), self.queue_note)
            preview.start()
            # D1 (open-190): the preview does not queue behind batch reservations at all
            preview.join(STARTUP_S)
            self.assertEqual(order, ["preview"])
            self.assertEqual(_diagnostics(self.scheduler)["queued_workers"], 1)
        finally:
            reservation.release()
        batch.join(STARTUP_S)
        preview.join(STARTUP_S)
        self.assertEqual(order, ["preview", "batch"])

    def test_d1_interactive_preview_is_not_held_by_batch_reservations(self):
        # D1 (open-190): a 20 mm box cap waited 81.6 s ("admission wait_ms 81587, reserved_memory 16.2 of 17.2 GB,
        # active_workers 2") while two offload jobs held the shared memory budget
        scheduler = ResourceScheduler(Path(self.temp.name) / "d1.sqlite3",
                                      initial_budget=ResourceBudget(4, 1024 * MIB), poll_seconds=.01)
        offloads = [scheduler.acquire(memory_bytes=480 * MIB, priority=1) for _ in range(2)]
        try:
            began = time.monotonic()
            give_up = threading.Event()
            timer = threading.Timer(10.0, give_up.set)  # the old admission queued it until an offload ended
            timer.start()
            self.addCleanup(timer.cancel)
            with scheduler.acquire(memory_bytes=128 * MIB, priority=0, cancellation=_Cancel(give_up)) as preview:
                self.assertLess(preview.waited_seconds, 1.0, "the preview waited for the offload reservations")
                self.assertLess(time.monotonic() - began, 1.0)
            # interactive work stays bounded by the budget among itself
            held = scheduler.acquire(memory_bytes=1000 * MIB, priority=0)
            stop = threading.Event()
            cancel = _Cancel(stop)
            done = []

            def second():
                try:
                    scheduler.acquire(memory_bytes=128 * MIB, priority=0, cancellation=cancel).release()
                    done.append("admitted")
                except QueueCancelled:
                    done.append("cancelled")
            waiter = threading.Thread(daemon=True, target=second)
            waiter.start()
            time.sleep(.2)
            stop.set()
            waiter.join(STARTUP_S)
            held.release()
            self.assertEqual(done, ["cancelled"])
            # batch work still counts the interactive reservations
            with scheduler.acquire(memory_bytes=128 * MIB, priority=0):
                self.assertEqual(_diagnostics(scheduler)["reserved_memory_bytes"], 1088 * MIB)
        finally:
            for reservation in offloads:
                reservation.release()

    def test_d1_interactive_preview_still_waits_for_an_exclusive_build(self):
        scheduler = ResourceScheduler(Path(self.temp.name) / "d1x.sqlite3",
                                      initial_budget=ResourceBudget(2, 1024 * MIB), poll_seconds=.01)
        build = scheduler.acquire_exclusive()
        stop = threading.Event()
        cancel = _Cancel(stop)
        done = []

        def preview():
            try:
                scheduler.acquire(memory_bytes=128 * MIB, priority=0, cancellation=cancel).release()
                done.append("admitted")
            except QueueCancelled:
                done.append("cancelled")
        waiter = threading.Thread(daemon=True, target=preview)
        waiter.start()
        time.sleep(.2)
        stop.set()
        waiter.join(STARTUP_S)
        build.release()
        self.assertEqual(done, ["cancelled"])

    def test_large_old_request_blocks_small_backfill_until_capacity_drains(self):
        order = []
        reservation = self.scheduler.acquire(memory_bytes=128 * MIB)
        try:
            def request(name, size):
                with self.scheduler.acquire(memory_bytes=size):
                    order.append(name)
                    time.sleep(.05)

            large = threading.Thread(daemon=True, target=request, args=("large", 192 * MIB))
            small = threading.Thread(daemon=True, target=request, args=("small", 64 * MIB))
            large.start()
            self.assertTrue(self._queued(), self.queue_note)
            small.start()
            deadline = time.monotonic() + STARTUP_S
            while time.monotonic() < deadline and _diagnostics(self.scheduler)["queued_workers"] < 2:
                time.sleep(.02)
            self.assertEqual(_diagnostics(self.scheduler)["queued_workers"], 2)
            time.sleep(.15)
            self.assertEqual(order, [], "small work must not starve the older large request")
        finally:
            reservation.release()
        large.join(STARTUP_S)
        small.join(STARTUP_S)
        self.assertEqual(order, ["large", "small"])

    def test_preview_runner_requests_interactive_priority(self):
        source = Path(self.temp.name) / "source"
        source.mkdir()
        (source / "snapshot.FCStd").write_bytes(b"fixture")
        (source / "preview.json").write_text("{}", encoding="utf-8")
        runner = ContainedPreviewRunner(Path(self.temp.name) / "preview",
                                        Path(sys.executable), Path(self.temp.name))
        seen = []

        class _Supervisor:
            def __init__(self, *args, **kwargs):
                seen.append(kwargs)

        with patch("Host.preview_pool.WorkerSupervisor", _Supervisor), patch.object(
                runner, "_collect", return_value={"status": "PLANNED"}):
            result = runner({"source": str(source)}, Cancellation())
        self.assertEqual(result["status"], "PLANNED")
        self.assertEqual(seen[0]["admission_priority"], 0)


class JobManagerAdmissionTests(JobManagerCase):
    def test_jobmanager_waits_for_shared_capacity_and_reports_it(self):
        scheduler = ResourceScheduler(self.root / "global-admission.sqlite3",
                                      initial_budget=ResourceBudget(1, 1024 * MIB))
        self.supervisor.resource_scheduler = scheduler
        self.manager.submit(self.spec(code=WRITE_OUTPUT))
        outcomes = []
        finished = threading.Event()  # open-190 M-2: the job's end, waited on (a fixed join timed out under load)

        def run():
            try:
                outcomes.append(self.manager.run_job("job-1"))
            finally:
                finished.set()

        with scheduler.acquire(memory_bytes=700 * MIB):
            thread = threading.Thread(daemon=True, target=run)
            thread.start()
            deadline = time.monotonic() + STARTUP_S
            while time.monotonic() < deadline and not _diagnostics(scheduler)["queued_workers"]:
                time.sleep(.05)
            self.assertEqual(_diagnostics(scheduler)["queued_workers"], 1)
            self.assertEqual(self.manager.status()["resource_admission"]["reserved_slots"], 1)
        self.assertTrue(finished.wait(STARTUP_S), "run_job did not return within %d s" % STARTUP_S)
        thread.join(STARTUP_S)
        self.assertTrue(outcomes[0].ok, outcomes[0].detail)
        self.assertEqual(_diagnostics(scheduler)["active_workers"], 0)


class BuildAdmissionTests(unittest.TestCase):
    def test_host_build_excludes_cad_worker_until_command_exits(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "work").mkdir()
            scheduler = ResourceScheduler(root / "admission.sqlite3",
                                          initial_budget=ResourceBudget(2, 1024 * MIB))
            command = build_request((sys.executable, "-c",
                                     "import time; time.sleep(3.0)"))  # BUG-2615: room for the CAD waiter to queue under load
            results = []

            def build():
                results.append(execute_build(
                    command, root, host_id="host-1", root_id="root-1", image_id="image-1",
                    executable_roots=(Path(sys.executable).resolve().parent,),
                    source_revision="abcdef0", source_clean=True,
                    resource_scheduler=scheduler))

            thread = threading.Thread(daemon=True, target=build)
            thread.start()
            deadline = time.monotonic() + STARTUP_S
            while time.monotonic() < deadline and _diagnostics(scheduler)["active_workers"] == 0:
                time.sleep(.02)
            state = _diagnostics(scheduler)
            self.assertEqual(state["reserved_slots"], 2)
            self.assertEqual(state["reserved_memory_bytes"], 1024 * MIB)
            cad = []

            def worker():
                with scheduler.acquire(memory_bytes=128 * MIB):
                    cad.append(time.monotonic())

            waiter = threading.Thread(daemon=True, target=worker)
            waiter.start()
            while time.monotonic() < deadline and not _diagnostics(scheduler)["queued_workers"]:
                time.sleep(.02)
            self.assertEqual(_diagnostics(scheduler)["queued_workers"], 1)
            self.assertEqual(cad, [])
            thread.join(STARTUP_S)
            waiter.join(STARTUP_S)
            self.assertFalse(thread.is_alive())
            self.assertFalse(waiter.is_alive())
            self.assertEqual(len(results), 1)
            self.assertEqual(len(cad), 1)

    def test_cancelled_build_releases_exclusive_reservation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "work").mkdir()
            scheduler = ResourceScheduler(root / "admission.sqlite3",
                                          initial_budget=ResourceBudget(2, 1024 * MIB))
            command = build_request((sys.executable, "-c",
                                     "import time; time.sleep(5)"))
            cancellation = Cancellation()
            errors = []

            def build():
                try:
                    execute_build(command, root, host_id="host-1", root_id="root-1",
                                  image_id="image-1",
                                  executable_roots=(Path(sys.executable).resolve().parent,),
                                  source_revision="abcdef0", source_clean=True,
                                  resource_scheduler=scheduler, cancellation=cancellation)
                except BuildRunnerError as exc:
                    errors.append(str(exc))

            thread = threading.Thread(daemon=True, target=build)
            thread.start()
            deadline = time.monotonic() + STARTUP_S
            while time.monotonic() < deadline and _diagnostics(scheduler)["active_workers"] == 0:
                time.sleep(.02)
            self.assertEqual(_diagnostics(scheduler)["reserved_slots"], 2)
            cancellation.cancel()
            thread.join(STARTUP_S)
            self.assertFalse(thread.is_alive())
            self.assertIn("cancelled", errors[0])
            self.assertEqual(_diagnostics(scheduler)["active_workers"], 0)

    @unittest.skipUnless(os.name == "nt", "Windows taskkill tree contract")
    def test_cancelled_build_terminates_compiler_child_before_release(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            work = root / "work"
            work.mkdir()
            scheduler = ResourceScheduler(root / "admission.sqlite3",
                                          initial_budget=ResourceBudget(2, 1024 * MIB))
            # The child writes its pid; 'survived' would only appear if the cancel left it alive.
            child = ("import os, time; from pathlib import Path; "
                     "Path('started').write_text(str(os.getpid())); time.sleep(2); "
                     "Path('survived').write_text('bad')")
            # BUG-217 / BUG-2554: the grandchild interpreter's start-up alone was measured at 0.1-5.5 s
            # (up to about 20 s inside a loaded unit run) before its first statement, while the scheduler
            # admitted the build and started the parent in 0.14 s. So no guess at a start-up time: the parent
            # outlives the child until the cancel ends it, under a command timeout that never fires first.
            parent = ("import subprocess,sys,time; "
                      f"subprocess.Popen([sys.executable,'-c',{child!r}]); "
                      "time.sleep(600)")
            command = build_request((sys.executable, "-c", parent))
            command = replace(command, commands=(replace(command.commands[0], timeout_seconds=900),))
            cancellation = Cancellation()
            errors = []

            def build():
                try:
                    execute_build(command, root, host_id="host-1", root_id="root-1",
                                  image_id="image-1",
                                  executable_roots=(Path(sys.executable).resolve().parent,),
                                  source_revision="abcdef0", source_clean=True,
                                  resource_scheduler=scheduler, cancellation=cancellation)
                except BaseException as exc:  # noqa: BLE001 - reported by the assertions below
                    errors.append("%s: %s" % (type(exc).__name__, exc))

            thread = threading.Thread(daemon=True, target=build)
            thread.start()
            try:
                # Wait on the child's own file, or on the build ending early, with a bounded deadline.
                began = time.monotonic()
                while (time.monotonic() - began < 120 and thread.is_alive()
                       and not (work / "started").exists()):
                    time.sleep(.02)
                self.assertTrue((work / "started").exists(),
                                "the child did not start in %.1f s (build alive %s, errors %s)"
                                % (time.monotonic() - began, thread.is_alive(), errors))
                self.assertTrue(thread.is_alive(), "the build ended before it was cancelled: %s" % errors)
            finally:
                # Always cancel and join, so a failure above is reported as itself and not as the temporary
                # directory still being in use by a live build (WinError 32).
                cancellation.cancel()
                thread.join(30)
            self.assertFalse(thread.is_alive())
            self.assertIn("cancelled", errors[0])
            self.assertEqual(_diagnostics(scheduler)["active_workers"], 0)
            # The child is gone once the build has returned: waiting on its process handle (bounded) shows it
            # ended, after which it can never write 'survived'.
            pid = int((work / "started").read_text())
            self.assertTrue(_process_ended(pid, 10.0), "the compiler child %d outlived the cancel" % pid)
            self.assertFalse((work / "survived").exists())

    @unittest.skipUnless(os.name == "nt", "Windows Job Object crash contract")
    def test_crashed_build_host_kills_grandchild_and_reaps_reservation(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)  # registered first, so it runs after the build tree has been ended
        root = Path(temporary.name)
        work = root / "work"
        work.mkdir()
        path = root / "admission.sqlite3"
        scheduler = ResourceScheduler(path,
                                      initial_budget=ResourceBudget(2, 1024 * MIB))
        host = mp.get_context("spawn").Process(target=_crash_build_host,
                                               args=(root, path))
        _started(self, host)
        deadline = time.monotonic() + STARTUP_S
        while time.monotonic() < deadline and not (work / "started").exists():
            time.sleep(.02)
        self.assertTrue((work / "started").exists())
        tree = {name: int((work / name).read_text()) for name in ("parent", "started")}
        self.addCleanup(_end_strays, list(tree.values()))
        host.kill()
        host.join(STARTUP_S)
        self.assertFalse(host.is_alive())
        # The dead host's exclusive build reservation blocks this request until it is reaped, for ever if it is
        # not; so being admitted is the proof. (A 2 s bound on the wait failed under load: 2.07 s and 2.35 s.)
        with scheduler.acquire(memory_bytes=128 * MIB, cancellation=_Deadline(STARTUP_S)):
            pass
        # BUG-2723: the host's death closes its Job Object and the kernel then ends the build tree, some time
        # after the host itself is gone (20 ms idle, seconds on a loaded machine). A fixed 2.2 s sleep was both
        # the proof and the wait: under load the tree still had `work` as its directory when the temporary
        # directory was removed (WinError 32). So wait on the two processes themselves, bounded: each sleeps
        # 600 s unless it is killed.
        for name, pid in tree.items():
            self.assertTrue(_process_ended(pid, STARTUP_S),
                            "the build's %s process %d outlived its crashed host" % (
                                "compiler child" if name == "started" else "command", pid))


if __name__ == "__main__":
    unittest.main()
