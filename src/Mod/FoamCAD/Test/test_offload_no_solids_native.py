"""BUG-370 / BUG-2346: an offloaded Boolean whose result has no solids is refused with the worker's reason.

The worker reports ``error_kind == "no_solids"``. Before BUG-2346 the service then reran the stock handler on the
owner (GUI) thread; now the job ends COMMAND_REFUSED with the worker's text and nothing is recomputed or applied.
"""
import queue
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.offload.service import OffloadService  # noqa: E402
from foamcad.offload.states import JobOutcome  # noqa: E402
from test_offload_ops_native import _command, _fixture  # noqa: E402
from test_offload_service_native import InProcessLauncher  # noqa: E402


@unittest.skipIf(FoamApp is None, native_reason())
class OffloadNoSolidsTests(unittest.TestCase):
    def setUp(self):
        self.doc, self.facade = _fixture("OffloadNoSolids")
        self.ref_doc, self.ref_facade = _fixture("OffloadNoSolidsRef")
        self.root = tempfile.mkdtemp(prefix="offload_nosolids_")
        self.posts = queue.Queue()

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)
        FoamApp.closeDocument(self.ref_doc.Name)
        shutil.rmtree(self.root, ignore_errors=True)

    def test_common_of_disjoint_bodies_is_the_stock_refusal(self):
        params = {"base": "Base", "tool": "Far", "name": "R"}
        reference = self.ref_facade.execute(_command(self.ref_facade, "CAD.BOOLEAN.COMMON", **params))
        self.assertNotEqual(reference.status.value, "COMMITTED", "fixture must not intersect")
        service = OffloadService(self.facade, InProcessLauncher(self.root), self.posts.put)
        job = service.submit(_command(self.facade, "CAD.BOOLEAN.COMMON", **params))
        end = time.time() + 60
        while not job.done.is_set() and time.time() < end:
            try:
                self.posts.get(timeout=0.02)()
            except queue.Empty:
                pass
        self.assertTrue(job.done.is_set(), "job did not finish")
        self.assertEqual(job.outcome, JobOutcome.COMMAND_REFUSED, job.detail)
        self.assertIn("not usable", job.detail)
        self.assertIsNone(job.result, "nothing was recomputed in-process")
        self.assertIsNone(self.doc.getObject("R"), "nothing applied")


if __name__ == "__main__":
    unittest.main()
