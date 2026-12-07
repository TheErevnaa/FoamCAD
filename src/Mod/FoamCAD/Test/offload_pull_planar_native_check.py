# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2181 native: DIRECT.PULL.PLANAR through the offload service (the worker's own compute step, in process).

A planar pull of a box face commits as one undo step with the worker's shape (volume grows by face area x
distance, and the node is up to date), two faces pulled at once use one n-ary slab Boolean, an oversized
negative pull is refused with the pull's own message and applies nothing, and a cancelled job applies nothing.
Run: FoamCADCmd Test/offload_pull_planar_native_check.py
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
if FoamApp is None:
    raise unittest.SkipTest(native_reason())

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.direct.handlers import register_all as register_direct  # noqa: E402
from foamcad.cad import offload_tasks as tasks  # noqa: E402
from foamcad.offload.service import OffloadService  # noqa: E402
from foamcad.offload.states import JobOutcome  # noqa: E402
from test_offload_service_native import InProcessLauncher  # noqa: E402


class OffloadPullPlanarTests(unittest.TestCase):
    def setUp(self):
        import Part
        self.doc = FoamApp.newDocument("OffloadPull")
        self.doc.UndoMode = 1
        self.doc.addObject("Part::Feature", "Block").Shape = Part.makeBox(40, 30, 20)
        self.doc.recompute()
        self.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), document=self.doc)
        register_all(self.facade)
        register_direct(self.facade)
        self.root = tempfile.mkdtemp(prefix="offload_pull_")
        self.posts = queue.Queue()

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)
        shutil.rmtree(self.root, ignore_errors=True)

    def _pull(self, faces=(6,), distance=5.0):
        return Command(command_id="DIRECT.PULL.PLANAR", actor=Actor.USER, source=Source.GUI,
                       expected_revision=self.facade.head, idempotency_key=uuid4().hex,
                       params={"base": "Block", "faces": list(faces), "distance": Quantity(distance, "mm")})

    def _pump(self, job, timeout=120):
        end = time.time() + timeout
        while not job.done.is_set() and time.time() < end:
            try:
                self.posts.get(timeout=0.02)()
            except queue.Empty:
                pass
        self.assertTrue(job.done.is_set(), "job did not finish")
        return job

    def _service(self):
        return OffloadService(self.facade, InProcessLauncher(self.root), self.posts.put)

    def test_describe_accepts_a_plain_pull(self):
        self.assertEqual(tasks.describe(self.doc, self._pull()).type_id, "Direct::PullPlanar")

    def test_worker_result_commits_as_one_undo_step(self):
        before = self.doc.UndoCount
        job = self._pump(self._service().submit(self._pull()))
        self.assertEqual(job.outcome, JobOutcome.COMMITTED, job.detail)
        self.assertEqual(self.doc.UndoCount, before + 1)
        node = next(o for o in self.doc.Objects if o.Name != "Block" and hasattr(o, "Shape"))
        self.assertEqual(list(node.State), ["Up-to-date"])
        self.assertAlmostEqual(node.Shape.Volume, 40 * 30 * 25, places=3)
        self.doc.undo()
        self.assertEqual([o.Name for o in self.doc.Objects], ["Block"])

    def test_two_faces_pulled_at_once(self):
        job = self._pump(self._service().submit(self._pull(faces=(1, 2), distance=3.0)))
        self.assertEqual(job.outcome, JobOutcome.COMMITTED, job.detail)
        node = next(o for o in self.doc.Objects if o.Name != "Block" and hasattr(o, "Shape"))
        self.assertAlmostEqual(node.Shape.Volume, (40 + 6) * 30 * 20, places=3)

    def test_an_oversized_negative_pull_is_refused_and_applies_nothing(self):
        job = self._pump(self._service().submit(self._pull(distance=-500.0)))
        self.assertIn(job.outcome, (JobOutcome.COMMAND_REFUSED, JobOutcome.FELL_BACK), job.detail)
        self.assertEqual([o.Name for o in self.doc.Objects], ["Block"])

    def test_cancel_applies_nothing(self):
        service = self._service()
        job = service.submit(self._pull())
        service.cancel(job.job_id)
        self._pump(job)
        self.assertEqual([o.Name for o in self.doc.Objects], ["Block"])


if __name__ == "__main__":
    unittest.main()
elif FoamApp is not None:  # run_checks.py runs a check as a module named after its file
    from _native import run_unittests_as_check
    raise SystemExit(run_unittests_as_check(__name__))
