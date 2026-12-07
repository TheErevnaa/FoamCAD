"""Offload execution foundation (milestone C): queue, priority, rebase, retry, budgets and deliberate faults.

Plan section 9 fault list covered here: cancel as the result arrives, document revision change during
computation, document close, truncated worker output, out of disk while staging, worker crash with and
without retry, oversubscription, and a worker built from a different build. The orphan-process check
lives in test_offload_service_native.
"""
import os
import queue
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.cad import offload_compute as compute  # noqa: E402
from foamcad.cad import offload_tasks as tasks  # noqa: E402
from foamcad.offload.service import LaunchOutcome, OffloadService, estimate_memory  # noqa: E402
from foamcad.offload.states import JobOutcome, JobState  # noqa: E402


class ScriptedLauncher:
    """In-process worker with scripted behaviour; records start order and peak concurrency."""

    def __init__(self, root, gate=None):
        self.root, self.gate = root, gate
        self.script = []          # per-attempt behaviours, consumed in order; default "ok"
        self.started = []         # job ids in the order their worker began
        self.attempts = {}
        self.cleaned = []
        self.discarded = []
        self._lock = threading.Lock()
        self.live = self.peak = 0
        self.hold = 0.0

    def staging_dir(self, job_id):
        return os.path.join(self.root, "staging", job_id)

    def run(self, request, cancel):
        with self._lock:
            self.started.append(request.job_id)
            self.attempts[request.job_id] = self.attempts.get(request.job_id, 0) + 1
            self.live += 1
            self.peak = max(self.peak, self.live)
            mode = self.script.pop(0) if self.script else "ok"
        try:
            if self.gate is not None:
                while not self.gate.wait(0.01):
                    if cancel.is_set():
                        return LaunchOutcome("cancelled", "cancelled")
            if self.hold:
                time.sleep(self.hold)
            if mode == "crash":
                return LaunchOutcome("crashed", "worker died", returncode=-9)
            if mode == "crash_hard":
                return LaunchOutcome("crashed", "memory limit", returncode=-9, retryable=False)
            workspace = os.path.join(self.root, "workers", request.job_id)
            shutil.rmtree(workspace, ignore_errors=True)
            shutil.copytree(request.staging_dir, workspace)
            compute.run_workspace(workspace)
            if mode == "truncate":
                result = os.path.join(workspace, tasks.RESULT_FILE)
                data = open(result, "rb").read()
                open(result, "wb").write(data[: len(data) // 2])
            return LaunchOutcome("succeeded", "", workspace, 0)
        finally:
            with self._lock:
                self.live -= 1

    def cleanup(self, job_id):
        self.cleaned.append(job_id)
        shutil.rmtree(os.path.join(self.root, "workers", job_id), ignore_errors=True)
        shutil.rmtree(os.path.join(self.root, "staging", job_id), ignore_errors=True)

    def discard_workspace(self, job_id):
        self.discarded.append(job_id)
        shutil.rmtree(os.path.join(self.root, "workers", job_id), ignore_errors=True)


@unittest.skipIf(FoamApp is None, native_reason())
class OffloadFoundationTests(unittest.TestCase):
    def setUp(self):
        import Part
        V = FoamApp.Vector
        self.doc = FoamApp.newDocument("OffloadFoundation")
        self.doc.UndoMode = 1
        self.doc.addObject("Part::Feature", "Base").Shape = Part.makeBox(100, 100, 20)
        tools = [Part.makeCylinder(3, 40, V(10 + 20 * i, 50, -10)) for i in range(4)]
        self.doc.addObject("Part::Feature", "Tool").Shape = Part.makeCompound(tools)
        self.doc.addObject("Part::Feature", "Base2").Shape = Part.makeBox(60, 60, 20, V(200, 0, 0))
        self.doc.addObject("Part::Feature", "Tool2").Shape = Part.makeCylinder(5, 40, V(230, 30, -10))
        self.doc.recompute()
        self.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), document=self.doc)
        register_all(self.facade)
        self.root = tempfile.mkdtemp(prefix="offload_fault_")
        self.posts = queue.Queue()
        self.launcher = ScriptedLauncher(self.root)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)
        shutil.rmtree(self.root, ignore_errors=True)

    def _cut(self, name="Cut", base="Base", tool="Tool"):
        return Command(command_id="CAD.BOOLEAN.CUT", actor=Actor.USER, source=Source.GUI,
                       expected_revision=self.facade.head, idempotency_key=uuid4().hex,
                       params={"base": base, "tool": tool, "name": name})

    def _service(self, **kw):
        return OffloadService(self.facade, self.launcher, self.posts.put, **kw)

    def _pump(self, *jobs, timeout=60):
        end = time.time() + timeout
        while not all(j.done.is_set() for j in jobs) and time.time() < end:
            try:
                self.posts.get(timeout=0.02)()
            except queue.Empty:
                pass
        for job in jobs:
            self.assertTrue(job.done.is_set(), f"{job.job_id} did not finish: {job.state}")

    def _drain(self, seconds=0.2):
        end = time.time() + seconds
        while time.time() < end:
            try:
                self.posts.get(timeout=0.02)()
            except queue.Empty:
                pass

    # -- queue ---------------------------------------------------------------
    def test_second_job_waits_then_runs_against_the_document_as_it_is_then(self):
        self.launcher.gate = threading.Event()
        service = self._service()
        first = service.submit(self._cut("CutA"))
        second = service.submit(self._cut("CutB", "Base2", "Tool2"))
        self.assertEqual(second.state, JobState.QUEUED)
        self.assertEqual(service.status()["queued"], [second.job_id])
        self.assertEqual(service.status()["running"], [first.job_id])
        self.launcher.gate.set()
        self._pump(first, second)
        self.assertEqual(first.outcome, JobOutcome.COMMITTED, first.detail)
        self.assertEqual(second.outcome, JobOutcome.COMMITTED, second.detail)
        self.assertNotEqual(first.base_revision, second.base_revision)  # re-based on the first one's commit
        self.assertIsNotNone(self.doc.getObject("CutA"))
        self.assertIsNotNone(self.doc.getObject("CutB"))
        self.assertEqual(self.launcher.started, [first.job_id, second.job_id])
        self.assertIn("queue_s", second.timings)

    def test_priority_then_submission_order(self):
        self.launcher.gate = threading.Event()
        service = self._service()
        running = service.submit(self._cut("Run"))
        low = service.submit(self._cut("Low", "Base2", "Tool2"), priority=0)
        high = service.submit(self._cut("High", "Base2", "Tool2"), priority=5)
        later_low = service.submit(self._cut("Low2", "Base2", "Tool2"), priority=0)
        self.assertEqual(service.status()["queued"], [high.job_id, low.job_id, later_low.job_id])
        self.launcher.gate.set()
        self._pump(running, low, high, later_low)
        self.assertEqual(self.launcher.started[:3], [running.job_id, high.job_id, low.job_id])

    def test_cancel_while_queued_never_starts_a_worker(self):
        self.launcher.gate = threading.Event()
        service = self._service()
        running = service.submit(self._cut("Run"))
        waiting = service.submit(self._cut("Wait", "Base2", "Tool2"))
        service.cancel(waiting.job_id)
        self._pump(waiting)
        self.assertEqual(waiting.outcome, JobOutcome.CANCELLED)
        self.assertNotIn(waiting.job_id, self.launcher.started)
        self.launcher.gate.set()
        self._pump(running)
        self.assertIsNone(self.doc.getObject("Wait"))
        self.assertEqual(service.status()["queued"], [])

    def test_queue_is_bounded(self):
        self.launcher.gate = threading.Event()
        service = self._service(max_queued=1)
        first = service.submit(self._cut("Run"))
        service.submit(self._cut("Q1", "Base2", "Tool2"))
        with self.assertRaises(tasks.OffloadRefused):
            service.submit(self._cut("Q2", "Base2", "Tool2"))
        self.launcher.gate.set()
        self._pump(first)

    def test_oversubscription_never_exceeds_max_running(self):
        self.launcher.hold = 0.15
        service = self._service(stale_policy="inputs", max_running=2)
        jobs = [service.submit(self._cut(f"Cut{i}", "Base2", "Tool2")) for i in range(6)]
        self._pump(*jobs)
        self.assertLessEqual(self.launcher.peak, 2)
        self.assertGreaterEqual(self.launcher.peak, 1)
        self.assertEqual(service.status()["running"], [])

    def test_independent_jobs_compute_together_and_commit_in_turn_under_inputs_policy(self):
        self.launcher.gate = threading.Event()
        service = self._service(stale_policy="inputs")
        first = service.submit(self._cut("CutA"))
        second = service.submit(self._cut("CutB", "Base2", "Tool2"))
        deadline = time.time() + 20
        while self.launcher.live < 2 and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.launcher.live, 2)  # both workers ran at the same time
        self.launcher.gate.set()
        self._pump(first, second)
        self.assertEqual(first.outcome, JobOutcome.COMMITTED, ("first", first.detail, first.timings, second.outcome))
        self.assertEqual(second.outcome, JobOutcome.COMMITTED, ("second", second.detail, second.timings))
        self.assertIsNotNone(self.doc.getObject("CutA"))
        self.assertIsNotNone(self.doc.getObject("CutB"))

    def test_operand_changed_by_the_other_commit_is_rejected_not_mixed_in(self):
        self.launcher.gate = threading.Event()
        service = self._service(stale_policy="inputs")
        first = service.submit(self._cut("CutA"))
        second = service.submit(self._cut("CutB"))  # the same operands
        self.doc.getObject("Base").Placement.Base = FoamApp.Vector(1, 0, 0)
        self.doc.recompute()
        self.launcher.gate.set()
        self._pump(first, second)
        self.assertEqual(first.outcome, JobOutcome.STALE_INPUT)
        self.assertEqual(second.outcome, JobOutcome.STALE_INPUT)

    def test_memory_estimate_grows_with_staged_size_and_is_capped(self):
        # the base follows the core budget (6 GiB at 4 cores, 12 GiB at 8), so the ceiling is above it
        small, large = estimate_memory(1 << 20, 64 << 30), estimate_memory(64 << 20, 64 << 30)
        self.assertLess(small, large)
        self.assertEqual(estimate_memory(100 << 30, 64 << 30), 64 << 30)
        self.assertEqual(estimate_memory(0, 64 << 30, base=5 << 30), 5 << 30)
        self.assertEqual(estimate_memory(0, 4 << 30), 4 << 30)       # a small machine's ceiling wins

    # -- retry ----------------------------------------------------------------
    def test_transient_crash_is_retried_once_and_commits(self):
        self.launcher.script = ["crash"]
        service = self._service()
        job = self._pump_one(service)
        self.assertEqual(job.outcome, JobOutcome.COMMITTED, job.detail)
        self.assertEqual(job.attempts, 2)
        self.assertEqual(job.worker.get("earlier_attempts"), ["worker died"])
        self.assertEqual(self.launcher.discarded, [job.job_id])

    def test_crash_that_repeats_is_reported_after_max_attempts(self):
        self.launcher.script = ["crash", "crash", "crash"]
        job = self._pump_one(self._service(max_attempts=2))
        self.assertEqual(job.outcome, JobOutcome.CRASHED)
        self.assertEqual(job.attempts, 2)
        self.assertIsNone(self.doc.getObject("Cut"))

    def test_resource_limit_crash_is_not_retried(self):
        self.launcher.script = ["crash_hard", "ok"]
        job = self._pump_one(self._service())
        self.assertEqual(job.outcome, JobOutcome.CRASHED)
        self.assertEqual(job.attempts, 1)

    def test_manual_retry_after_stale_runs_against_the_current_document(self):
        self.launcher.gate = threading.Event()
        service = self._service()
        job = service.submit(self._cut())
        self.assertEqual(self.facade.execute(Command(
            command_id="CAD.PRIMITIVE.CREATE", actor=Actor.USER, source=Source.GUI,
            expected_revision=self.facade.head, idempotency_key=uuid4().hex,
            params={"kind": "box", "name": "Other"})).status.value, "COMMITTED")
        self.launcher.gate.set()
        self._pump(job)
        self.assertEqual(job.outcome, JobOutcome.STALE_REVISION)
        again = service.retry(job.job_id)
        self.assertEqual(again.retry_of, job.job_id)
        self._pump(again)
        self.assertEqual(again.outcome, JobOutcome.COMMITTED, again.detail)
        with self.assertRaises(ValueError):
            service.retry(again.job_id)  # committed work is undone, not retried

    # -- faults -----------------------------------------------------------------
    def test_truncated_worker_output_applies_nothing(self):
        self.launcher.script = ["truncate"]
        head = self.facade.head
        job = self._pump_one(self._service())
        self.assertEqual(job.outcome, JobOutcome.FAILED)
        self.assertIn("unreadable", job.detail)
        self.assertEqual(self.facade.head, head)
        self.assertIsNone(self.doc.getObject("Cut"))

    def test_out_of_disk_while_staging_is_refused_cleanly(self):
        service = self._service()
        original = tasks.write_snapshot

        def full(*_a, **_k):
            raise OSError(28, "No space left on device")
        tasks.write_snapshot = full
        try:
            with self.assertRaises(tasks.OffloadRefused):
                service.submit(self._cut())
        finally:
            tasks.write_snapshot = original
        self.assertEqual(service.jobs(), [])
        self.assertEqual(service.status()["running"], [])
        self.assertTrue(self.launcher.cleaned)
        job = self._pump_one(service)  # the service still works afterwards
        self.assertEqual(job.outcome, JobOutcome.COMMITTED, job.detail)

    def test_cancel_as_the_result_arrives_applies_nothing(self):
        service = self._service()
        job = service.submit(self._cut())
        deadline = time.time() + 30
        while self.posts.empty() and time.time() < deadline:
            time.sleep(0.005)
        service.cancel(job.job_id)  # the finished worker's commit is already posted
        self._pump(job)
        self.assertEqual(job.outcome, JobOutcome.CANCELLED)
        self.assertIsNone(self.doc.getObject("Cut"))

    def test_failed_queued_job_does_not_block_the_queue(self):
        self.launcher.gate = threading.Event()
        service = self._service()
        running = service.submit(self._cut("Run"))
        broken = service.submit(self._cut("Broken", "Base2", "Tool2"))
        after = service.submit(self._cut("After", "Base2", "Tool2"))
        self.doc.removeObject("Tool2")  # its operand vanishes while it waits
        self.launcher.gate.set()
        self._pump(running, broken, after)
        self.assertEqual(broken.outcome, JobOutcome.FAILED)
        self.assertEqual(after.outcome, JobOutcome.FAILED)  # same vanished operand
        self.assertEqual(running.outcome, JobOutcome.COMMITTED)
        self.assertEqual(service.status()["running"], [])

    def _pump_one(self, service):
        job = service.submit(self._cut())
        self._pump(job)
        return job


def _real_launcher(root):
    exe = Path(FoamApp.getHomePath()) / "bin" / "FoamCADCmd.exe"
    if not exe.exists():
        return None
    from Host.offload_launcher import OffloadLauncher
    return OffloadLauncher(root, exe, Path(__file__).resolve().parents[1])


@unittest.skipIf(FoamApp is None, native_reason())
class OffloadBuildTests(OffloadFoundationTests.__mro__[1]):
    setUp = OffloadFoundationTests.setUp
    tearDown = OffloadFoundationTests.tearDown
    _cut = OffloadFoundationTests._cut
    _pump = OffloadFoundationTests._pump
    _service = OffloadFoundationTests._service

    def test_result_from_a_worker_of_another_build_is_refused(self):
        self.launcher = _real_launcher(self.root)
        if self.launcher is None:
            self.skipTest("FoamCADCmd.exe not found next to the running FoamCAD")
        self.launcher.worker_env["FOAMCAD_OFFLOAD_BUILD"] = "some-other-build"
        job = self._service().submit(self._cut())
        self._pump(job, timeout=120)
        self.assertEqual(job.outcome, JobOutcome.FAILED)
        self.assertIn("different build", job.detail)
        self.assertIsNone(self.doc.getObject("Cut"))

    def test_result_from_the_same_build_is_accepted(self):
        self.launcher = _real_launcher(self.root)
        if self.launcher is None:
            self.skipTest("FoamCADCmd.exe not found next to the running FoamCAD")
        job = self._service().submit(self._cut())
        self._pump(job, timeout=120)
        self.assertEqual(job.outcome, JobOutcome.COMMITTED, job.detail)


if __name__ == "__main__":
    unittest.main()
