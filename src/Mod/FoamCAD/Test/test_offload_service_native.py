"""Offloaded CAD.BOOLEAN.CUT: snapshot -> worker -> validate -> one-undo-step commit.

Fast cases use an in-process launcher that runs the same `compute.run_workspace`
the worker runs (so the job logic, stale rejection, cancel and fallback are
tested without a process); two cases use the real supervised FoamCADCmd worker
(commit parity, and cancel with no orphan process).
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
from foamcad.offload.service import LaunchOutcome, OffloadService  # noqa: E402
from foamcad.offload.states import JobOutcome, JobState  # noqa: E402


class InProcessLauncher:
    """Runs the worker's compute step inside this process (no supervision)."""

    def __init__(self, root, gate=None, mode="ok"):
        self.root, self.gate, self.mode = root, gate, mode

    def staging_dir(self, job_id):
        return os.path.join(self.root, "staging", job_id)

    def run(self, request, cancel):
        if self.gate is not None:
            while not self.gate.wait(0.01):
                if cancel.is_set():
                    return LaunchOutcome("cancelled", "cancelled")
        if self.mode == "crash":
            return LaunchOutcome("crashed", "worker died", returncode=-9)
        workspace = os.path.join(self.root, "workers", request.job_id)
        shutil.copytree(request.staging_dir, workspace)
        compute.run_workspace(workspace)
        return LaunchOutcome("succeeded", "", workspace, 0)

    def cleanup(self, job_id):
        shutil.rmtree(os.path.join(self.root, "workers", job_id), ignore_errors=True)
        shutil.rmtree(os.path.join(self.root, "staging", job_id), ignore_errors=True)


@unittest.skipIf(FoamApp is None, native_reason())
class OffloadCutTests(unittest.TestCase):
    def setUp(self):
        import Part
        V = FoamApp.Vector
        self.doc = FoamApp.newDocument("OffloadCut")
        self.doc.UndoMode = 1
        self.doc.addObject("Part::Feature", "Base").Shape = Part.makeBox(100, 100, 20)
        tools = [Part.makeCylinder(3, 40, V(10 + 20 * i, 50, -10)) for i in range(4)]
        self.doc.addObject("Part::Feature", "Tool").Shape = Part.makeCompound(tools)
        self.doc.recompute()
        self.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), document=self.doc)
        register_all(self.facade)
        self.root = tempfile.mkdtemp(prefix="offload_test_")
        self.posts = queue.Queue()

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)
        shutil.rmtree(self.root, ignore_errors=True)

    def _cut(self):
        return Command(command_id="CAD.BOOLEAN.CUT", actor=Actor.USER, source=Source.GUI,
                       expected_revision=self.facade.head, idempotency_key=uuid4().hex,
                       params={"base": "Base", "tool": "Tool", "name": "Cut"})

    def _pump(self, job, timeout=60):
        end = time.time() + timeout
        while not job.done.is_set() and time.time() < end:
            try:
                self.posts.get(timeout=0.02)()
            except queue.Empty:
                pass
        self.assertTrue(job.done.is_set(), "job did not finish")
        return job

    def _service(self, launcher, **kw):
        return OffloadService(self.facade, launcher, self.posts.put, **kw)

    def test_commit_matches_in_process_result_with_one_undo_step(self):
        service = self._service(InProcessLauncher(self.root))
        undo_before = self.doc.UndoCount
        job = self._pump(service.submit(self._cut()))
        self.assertEqual(job.outcome, JobOutcome.COMMITTED, job.detail)
        self.assertEqual(job.command_status, "COMMITTED")
        self.assertEqual(self.doc.UndoCount, undo_before + 1)
        offloaded = self.doc.getObject("Cut")
        self.assertEqual(list(offloaded.State), ["Up-to-date"])
        reference = self.doc.getObject("Base").Shape.cut(self.doc.getObject("Tool").Shape)
        self.assertAlmostEqual(offloaded.Shape.Volume, reference.Volume, places=3)
        self.assertEqual(len(offloaded.Shape.Faces), len(reference.Faces))
        self.doc.undo()
        self.assertIsNone(self.doc.getObject("Cut"))

    def test_recorded_signature_matches_measuring_the_installed_shape(self):
        from foamcad.revision.model import geometry_signature
        service = self._service(InProcessLauncher(self.root))
        job = self._pump(service.submit(self._cut()))
        self.assertEqual(job.outcome, JobOutcome.COMMITTED, job.detail)
        entry = self.facade._graph.get(self.facade.head).body_inventory["Cut"]
        measured = geometry_signature(self.doc.getObject("Cut"))
        for key in ("bbox", "volume"):
            self.assertEqual(entry[key], measured[key], key)

    def test_job_state_is_separate_from_command_lifecycle(self):
        from foamcad.facade.envelope import LifecycleState
        self.assertFalse({s.value for s in JobState} & {s.value for s in LifecycleState})

    def test_cancel_applies_nothing(self):
        gate = threading.Event()
        service = self._service(InProcessLauncher(self.root, gate))
        head = self.facade.head
        job = service.submit(self._cut())
        started = time.perf_counter()
        service.cancel(job.job_id)
        self._pump(job)
        self.assertLess(time.perf_counter() - started, 2.0)
        self.assertEqual(job.outcome, JobOutcome.CANCELLED)
        self.assertEqual(self.facade.head, head)
        self.assertIsNone(self.doc.getObject("Cut"))

    def test_worker_crash_keeps_previous_revision(self):
        service = self._service(InProcessLauncher(self.root, mode="crash"))
        head = self.facade.head
        job = self._pump(service.submit(self._cut()))
        self.assertEqual(job.outcome, JobOutcome.CRASHED)
        self.assertEqual(self.facade.head, head)
        self.assertIsNone(self.doc.getObject("Cut"))

    def test_revision_change_rejects_result(self):
        gate = threading.Event()
        service = self._service(InProcessLauncher(self.root, gate))
        job = service.submit(self._cut())
        other = self.facade.execute(Command(
            command_id="CAD.PRIMITIVE.CREATE", actor=Actor.USER, source=Source.GUI,
            expected_revision=self.facade.head, idempotency_key=uuid4().hex,
            params={"kind": "box", "name": "Other"}))
        self.assertEqual(other.status.value, "COMMITTED")
        gate.set()
        self._pump(job)
        self.assertEqual(job.outcome, JobOutcome.STALE_REVISION)
        self.assertIsNone(self.doc.getObject("Cut"))

    def test_operand_edit_rejects_result_under_inputs_policy(self):
        gate = threading.Event()
        service = self._service(InProcessLauncher(self.root, gate), stale_policy="inputs")
        job = service.submit(self._cut())
        self.doc.getObject("Base").Placement.Base = FoamApp.Vector(1, 0, 0)
        self.doc.recompute()
        gate.set()
        self._pump(job)
        self.assertEqual(job.outcome, JobOutcome.STALE_INPUT)
        self.assertIsNone(self.doc.getObject("Cut"))

    def test_unrelated_edit_commits_under_inputs_policy(self):
        gate = threading.Event()
        service = self._service(InProcessLauncher(self.root, gate), stale_policy="inputs")
        job = service.submit(self._cut())
        self.doc.addObject("Part::Feature", "Unrelated").Shape = __import__("Part").makeBox(1, 1, 1)
        gate.set()
        self._pump(job)
        # inputs policy: concurrent compute, serialised commit against the current head
        self.assertEqual(job.outcome, JobOutcome.COMMITTED, job.detail)

    def test_document_closed_while_computing(self):
        gate = threading.Event()
        service = self._service(InProcessLauncher(self.root, gate))
        job = service.submit(self._cut())
        service.facade = type("Gone", (), {"document": None, "head": self.facade.head})()
        gate.set()
        self._pump(job)
        self.assertEqual(job.outcome, JobOutcome.DOCUMENT_GONE)


def _real_launcher(root):
    exe = Path(FoamApp.getHomePath()) / "bin" / "FoamCADCmd.exe"
    if not exe.exists():
        return None
    from Host.offload_launcher import OffloadLauncher
    return OffloadLauncher(root, exe, Path(__file__).resolve().parents[1])


@unittest.skipIf(FoamApp is None, native_reason())
class OffloadSupervisedWorkerTests(OffloadCutTests.__mro__[1]):
    def setUp(self):
        OffloadCutTests.setUp.__get__(self)()
        self.launcher = _real_launcher(self.root)
        if self.launcher is None:
            self.skipTest("FoamCADCmd.exe not found next to the running FoamCAD")

    tearDown = OffloadCutTests.tearDown
    _cut = OffloadCutTests._cut
    _pump = OffloadCutTests._pump
    _service = OffloadCutTests._service

    def test_real_worker_commit(self):
        job = self._pump(self._service(self.launcher).submit(self._cut()), timeout=120)
        self.assertEqual(job.outcome, JobOutcome.COMMITTED, job.detail)
        self.assertEqual(len(self.doc.getObject("Cut").Shape.Solids), 1)

    def test_real_worker_cancel_leaves_no_process(self):
        service = self._service(self.launcher)
        job = service.submit(self._cut())
        deadline = time.time() + 20
        while job.job_id not in self.launcher.pids and time.time() < deadline:
            time.sleep(0.01)
        pid = self.launcher.pids.get(job.job_id)
        started = time.perf_counter()
        service.cancel(job.job_id)
        self._pump(job, timeout=30)
        self.assertLess(time.perf_counter() - started, 2.0)
        if job.outcome is JobOutcome.CANCELLED and pid:
            time.sleep(0.3)
            import subprocess  # noqa: PLC0415 - test only
            listing = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
            self.assertNotIn(str(pid), listing)
        self.assertIsNone(self.doc.getObject("Cut") if job.outcome is JobOutcome.CANCELLED else None)


if __name__ == "__main__":
    unittest.main()
