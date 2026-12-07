# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2187 native: CAD.FILLET through the offload service (the worker's own compute step, in process).

A constant-radius fillet of explicit box edges: the worker result is installed as one undo step and matches the
in-process fillet; a seam edge of a cylinder is refused before any worker starts (OffloadRefused, so the
service falls back to the in-process handler, which refuses it); an unsupported option stays in process.
Run: FoamCADCmd Test/test_offload_fillet_native.py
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
    def setUpModule():  # a SkipTest raised at import escapes `python -m unittest Test.test_offload_fillet_native`
        raise unittest.SkipTest(native_reason())
else:

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from foamcad.facade import Facade, Command, Actor, Source  # noqa: E402
    from foamcad.facade.envelope import Quantity  # noqa: E402
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.revision import RevisionGraph  # noqa: E402
    from foamcad.semantic import RegionTable  # noqa: E402
    from foamcad.cad.handlers import register_all  # noqa: E402
    from foamcad.cad import offload_tasks as tasks  # noqa: E402
    from foamcad.offload.service import OffloadService  # noqa: E402
    from foamcad.offload.states import JobOutcome  # noqa: E402
    from test_offload_service_native import InProcessLauncher  # noqa: E402


class OffloadFilletTests(unittest.TestCase):
    def setUp(self):
        import Part
        self.doc = FoamApp.newDocument("OffloadFillet")
        self.doc.UndoMode = 1
        self.doc.addObject("Part::Feature", "Block").Shape = Part.makeBox(40, 30, 20)
        self.doc.addObject("Part::Feature", "Drum").Shape = Part.makeCylinder(10, 30)
        self.doc.recompute()
        self.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), document=self.doc)
        register_all(self.facade)
        self.root = tempfile.mkdtemp(prefix="offload_fillet_")
        self.posts = queue.Queue()

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)
        shutil.rmtree(self.root, ignore_errors=True)

    def _fillet(self, base="Block", edges=(1, 3), radius=2.0, **extra):
        params = {"base": base, "edges": list(edges), "radius": Quantity(radius, "mm"), "name": "Rounded"}
        params.update(extra)
        return Command(command_id="CAD.FILLET", actor=Actor.USER, source=Source.GUI,
                       expected_revision=self.facade.head, idempotency_key=uuid4().hex, params=params)

    def _pump(self, job, timeout=120):
        end = time.time() + timeout
        while not job.done.is_set() and time.time() < end:
            try:
                self.posts.get(timeout=0.02)()
            except queue.Empty:
                pass
        self.assertTrue(job.done.is_set(), "job did not finish")
        return job

    def test_describe_accepts_box_edges_and_refuses_the_rest(self):
        task = tasks.describe(self.doc, self._fillet())
        self.assertEqual(task.type_id, "Part::Fillet")
        with self.assertRaises(tasks.OffloadRefused):
            tasks.describe(self.doc, self._fillet(setback=1.0))
        seam = next(i for i, e in enumerate(self.doc.getObject("Drum").Shape.Edges, 1)
                    if any(e.isSeam(f) for f in self.doc.getObject("Drum").Shape.Faces))
        with self.assertRaises(tasks.OffloadRefused):
            tasks.describe(self.doc, self._fillet(base="Drum", edges=(seam,)))

    def test_worker_result_commits_as_one_undo_step_and_matches_in_process(self):
        service = OffloadService(self.facade, InProcessLauncher(self.root), self.posts.put)
        before = self.doc.UndoCount
        job = self._pump(service.submit(self._fillet()))
        self.assertEqual(job.outcome, JobOutcome.COMMITTED, job.detail)
        self.assertEqual(self.doc.UndoCount, before + 1)
        rounded = self.doc.getObject("Rounded")
        self.assertEqual(list(rounded.State), ["Up-to-date"])
        reference = self.doc.getObject("Block").Shape.makeFillet(2.0, [self.doc.getObject("Block").Shape.Edges[i - 1] for i in (1, 3)])
        self.assertAlmostEqual(rounded.Shape.Volume, reference.Volume, places=3)
        self.assertEqual(len(rounded.Shape.Faces), len(reference.Faces))
        self.doc.undo()
        self.assertIsNone(self.doc.getObject("Rounded"))


if __name__ == "__main__":
    unittest.main()
