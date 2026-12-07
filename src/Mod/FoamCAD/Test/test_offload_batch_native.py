"""Staged CAD.BATCH: independent Boolean steps computed by workers, one atomic batch commit.

The batch is run twice on identical documents -- in-process, and through `OffloadService.submit_batch`
-- and compared. Fault cases fail, crash or cancel a child, or change an operand mid-batch.
"""
import queue
import shutil
import sys
import tempfile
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
from foamcad.cad import offload_batch  # noqa: E402
from foamcad.cad import offload_tasks as tasks  # noqa: E402
from foamcad.offload.service import OffloadService, LaunchOutcome  # noqa: E402
from foamcad.offload.states import JobOutcome  # noqa: E402
from test_offload_service_native import InProcessLauncher  # noqa: E402


def _fixture(name):
    import Part
    V = FoamApp.Vector
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    doc.addObject("Part::Feature", "Base").Shape = Part.makeBox(100, 100, 20)
    doc.addObject("Part::Feature", "Tool").Shape = Part.makeCompound(
        [Part.makeCylinder(3, 40, V(10 + 20 * i, 50, -10)) for i in range(4)])
    doc.addObject("Part::Feature", "T2").Shape = Part.makeBox(30, 30, 30, V(90, 90, 5))
    doc.addObject("Part::Feature", "Plate2").Shape = Part.makeBox(80, 80, 10, V(200, 0, 0))
    doc.addObject("Part::Feature", "Tool2").Shape = Part.makeCylinder(5, 30, V(240, 40, -5))
    doc.recompute()
    facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), document=doc)
    register_all(facade)
    return doc, facade


def _batch(facade, steps):
    return Command(command_id="CAD.BATCH", actor=Actor.USER, source=Source.GUI,
                   expected_revision=facade.head, idempotency_key=uuid4().hex, params={"steps": steps})


STEPS = [
    {"id": "a", "operation": "CAD.BOOLEAN.CUT", "params": {"base": "Base", "tool": "Tool", "name": "CutA"}},
    {"id": "b", "operation": "CAD.BOOLEAN.CUT", "params": {"base": "Plate2", "tool": "Tool2", "name": "CutB"}},
    {"id": "c", "operation": "CAD.BOOLEAN.FUSE", "params": {"base": "Base", "tool": "T2", "name": "FuseC"}},
]


class _Failing(InProcessLauncher):
    """Fails (or crashes) the worker for chosen operand sets; the others compute normally."""

    def __init__(self, root, fail_bases=(), mode="failed"):
        super().__init__(root)
        self.fail_bases, self.mode_for_fail = set(fail_bases), mode

    def run(self, request, cancel):
        import json
        import os
        with open(os.path.join(request.staging_dir, tasks.TASK_FILE), encoding="utf-8") as handle:
            base = json.load(handle).get("base")
        if base in self.fail_bases:
            return LaunchOutcome(self.mode_for_fail, "injected", retryable=False)
        return super().run(request, cancel)


@unittest.skipIf(FoamApp is None, native_reason())
class StagedBatchTests(unittest.TestCase):
    def setUp(self):
        self.doc, self.facade = _fixture("StagedBatch" + uuid4().hex[:6])
        self.ref_doc, self.ref_facade = _fixture("StagedBatchRef" + uuid4().hex[:6])
        self.root = tempfile.mkdtemp(prefix="foamcad-batch-")
        self.posts = queue.Queue()

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)
        FoamApp.closeDocument(self.ref_doc.Name)
        shutil.rmtree(self.root, ignore_errors=True)

    def _pump(self, job, timeout=90):
        end = time.time() + timeout
        while not job.done.is_set() and time.time() < end:
            try:
                self.posts.get(timeout=0.02)()
            except queue.Empty:
                pass
        self.assertTrue(job.done.is_set(), "batch did not finish")
        return job

    def _service(self, launcher=None, **kw):
        return OffloadService(self.facade, launcher or InProcessLauncher(self.root), self.posts.put, **kw)

    @staticmethod
    def _volumes(doc, names):
        return {n: (round(doc.getObject(n).Shape.Volume, 6), len(doc.getObject(n).Shape.Faces)) for n in names}

    def test_plan_stages_independent_steps_only(self):
        chained = STEPS + [{"id": "d", "operation": "CAD.BOOLEAN.CUT",
                            "params": {"base": "CutA", "tool": "T2", "name": "Chain"}}]
        planned = offload_batch.plan_batch(self.doc, _batch(self.facade, chained), self.facade)
        self.assertEqual([c.step_id for c in planned], ["a", "b", "c"], "a step on an earlier output is not staged")

    def test_plan_refuses_a_batch_with_nothing_to_stage(self):
        steps = [{"id": "x", "operation": "CAD.BOOLEAN.CUT", "params": {"base": "Base", "tool": "Missing"}}]
        with self.assertRaises(tasks.OffloadRefused):
            offload_batch.plan_batch(self.doc, _batch(self.facade, steps), self.facade)

    def test_parity_one_revision_one_undo_step(self):
        reference = self.ref_facade.execute(_batch(self.ref_facade, STEPS))
        self.assertEqual(reference.status.value, "COMMITTED", reference.message)
        undo_before, head_before = self.doc.UndoCount, self.facade.head
        job = self._pump(self._service().submit_batch(_batch(self.facade, STEPS)))
        self.assertEqual(job.outcome, JobOutcome.COMMITTED, job.detail)
        self.assertEqual(job.command_status, "COMMITTED")
        self.assertEqual(self.doc.UndoCount - undo_before, 1, "one undo step for the whole batch")
        self.assertNotEqual(self.facade.head, head_before)
        self.assertEqual(job.worker["staged_steps"], ["a", "b", "c"])
        self.assertEqual(job.worker["installed_steps"], ["a", "b", "c"], "every staged result was installed")
        names = ["CutA", "CutB", "FuseC"]
        self.assertEqual(self._volumes(self.doc, names), self._volumes(self.ref_doc, names))
        self.doc.undo()
        for name in names:
            self.assertIsNone(self.doc.getObject(name))

    def test_children_are_ordinary_jobs(self):
        service = self._service()
        job = self._pump(service.submit_batch(_batch(self.facade, STEPS)))
        self.assertEqual(len(job.children), 3)
        children = [service.get(child_id) for child_id in job.children]
        self.assertEqual([c.step for c in children], ["a", "b", "c"])
        self.assertTrue(all(c.parent == job.job_id and c.outcome is JobOutcome.COMPUTED for c in children))

    def test_failed_child_refuses_the_batch(self):
        # BUG-2346: a step whose worker failed is not recomputed on the owner thread; the batch ends with its reason
        launcher = _Failing(self.root, fail_bases={"Plate2"})
        undo_before, head_before = self.doc.UndoCount, self.facade.head
        job = self._pump(self._service(launcher).submit_batch(_batch(self.facade, STEPS)))
        self.assertEqual(job.outcome, JobOutcome.COMMAND_REFUSED, job.detail)
        self.assertIn("'b'", job.detail)
        self.assertEqual(self.doc.UndoCount, undo_before)
        self.assertEqual(self.facade.head, head_before)
        self.assertIsNone(self.doc.getObject("CutB"))

    def test_every_child_failing_refuses_the_batch(self):
        launcher = _Failing(self.root, fail_bases={"Base", "Plate2"})
        undo_before = self.doc.UndoCount
        job = self._pump(self._service(launcher).submit_batch(_batch(self.facade, STEPS)))
        self.assertEqual(job.outcome, JobOutcome.COMMAND_REFUSED, job.detail)
        self.assertEqual(self.doc.UndoCount, undo_before)
        self.assertIsNone(self.doc.getObject("CutB"))

    def test_batch_rolls_back_wholly_when_a_later_step_fails(self):
        steps = STEPS + [{"id": "z", "operation": "CAD.BOOLEAN.CUT",
                          "params": {"base": "CutA", "tool": "NoSuchTool", "name": "Bad"}}]
        undo_before, head_before = self.doc.UndoCount, self.facade.head
        job = self._pump(self._service().submit_batch(_batch(self.facade, steps)))
        self.assertEqual(job.outcome, JobOutcome.COMMAND_REFUSED, job.detail)
        self.assertEqual(self.doc.UndoCount, undo_before)
        self.assertEqual(self.facade.head, head_before)
        for name in ("CutA", "CutB", "FuseC", "Bad"):
            self.assertIsNone(self.doc.getObject(name), name)

    def test_cancel_stops_children_and_applies_nothing(self):
        import threading
        gate = threading.Event()
        service = self._service(InProcessLauncher(self.root, gate=gate))
        job = service.submit_batch(_batch(self.facade, STEPS))
        undo_before = self.doc.UndoCount
        service.cancel(job.job_id)
        self._pump(job)
        self.assertEqual(job.outcome, JobOutcome.CANCELLED)
        self.assertEqual(self.doc.UndoCount, undo_before)
        self.assertIsNone(self.doc.getObject("CutA"))
        self.assertEqual(service.status()["running"], [])
        self.assertEqual(service.status()["queued"], [])

    def test_document_edit_during_compute_discards_under_revision_policy(self):
        import threading
        gate = threading.Event()
        service = self._service(InProcessLauncher(self.root, gate=gate))
        job = service.submit_batch(_batch(self.facade, STEPS))
        # BUG-3725: a cut by a disjoint tool (Tool2 is far from T2) is refused, so the edit cuts a tool through T2
        import Part
        self.doc.addObject("Part::Feature", "Tool3").Shape = Part.makeCylinder(5, 40, FoamApp.Vector(105, 105, 0))
        edit = Command(command_id="CAD.BOOLEAN.CUT", actor=Actor.USER, source=Source.GUI,
                       expected_revision=self.facade.head, idempotency_key=uuid4().hex,
                       params={"base": "T2", "tool": "Tool3", "name": "Other"})
        self.assertEqual(self.facade.execute(edit).status.value, "COMMITTED")
        gate.set()
        self._pump(job)
        self.assertEqual(job.outcome, JobOutcome.STALE_REVISION, job.detail)
        self.assertIsNone(self.doc.getObject("CutA"))

    def test_operand_changed_by_an_earlier_step_is_computed_in_process(self):
        # Step "mv" replaces Base's shape before "a" would read it; "a" is not staged at all.
        steps = [{"id": "mv", "operation": "CAD.BOOLEAN.CUT",
                  "params": {"base": "Base", "tool": "T2", "name": "Base"}}] + STEPS[1:2]
        planned = offload_batch.plan_batch(self.doc, _batch(self.facade, steps), self.facade)
        self.assertEqual([c.step_id for c in planned][-1], "b")

    def test_a_changed_operand_is_refused_at_install(self):
        import Part
        service = self._service()
        job = service.submit_batch(_batch(self.facade, STEPS[:1]))
        record = service._batches[job.job_id]
        end = time.time() + 60
        while record["pending"] and job.state.value != "finished" and time.time() < end:
            try:
                self.posts.get(timeout=0.02)()
            except queue.Empty:
                pass
        self.assertTrue(job.done.is_set())
        # Rebuild a StagedSet the way the service does, then move an operand and ask for the result.
        staged = record["staged"]
        self.assertIn("a", staged)
        self.assertIs(staged.take("a", self.doc) is not None, True)
        self.doc.getObject("Base").Shape = Part.makeBox(100, 100, 21)
        self.assertIsNone(staged.take("a", self.doc), "operand changed: the result must not be used")
        self.assertIsNone(staged.take("nope", self.doc))


if __name__ == "__main__":
    unittest.main()
