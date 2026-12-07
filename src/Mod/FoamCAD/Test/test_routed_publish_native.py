# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2464 native: publish operations routed to a worker after routed region edits, with the incremental head-state
check on (FOAMCAD_VERIFY_INCREMENTAL=1, run_checks' default).

A routed SEM.* result names its members for the worker's replica document and is renamed to the master's on adopt
(BUG-2216). The memoised head-state piece was keyed without `document_name` (compare=False), so it kept the replica's
name; the verifying encode at the next dispatch raised HeadStateMismatch inside `executor.start`, and every PUB.* task
ended "could not start the worker task" (outcome crashed). Without the check the replica name was shipped silently.

Run: FoamCADCmd Test/test_routed_publish_native.py  (or python -m unittest in the native env)
"""
import os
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
    def setUpModule():  # a SkipTest raised at import escapes `python -m unittest Test.test_routed_publish_native`
        raise unittest.SkipTest(native_reason())
else:

    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
    from foamcad.facade.envelope import Quantity  # noqa: E402
    from foamcad.replica.changeset_api import FoamAppApi  # noqa: E402
    from foamcad.revision import RevisionGraph  # noqa: E402
    from foamcad.sched import Priority, state_mirror  # noqa: E402
    from foamcad.sched.executors import LoopbackExecutor  # noqa: E402
    from foamcad.sched.scheduler import Scheduler  # noqa: E402
    from foamcad.semantic import RegionTable  # noqa: E402

    MM = lambda v: Quantity(float(v), "mm")  # noqa: E731


class RoutedPublishTests(unittest.TestCase):
    def setUp(self):
        self._verify = os.environ.get("FOAMCAD_VERIFY_INCREMENTAL")
        os.environ["FOAMCAD_VERIFY_INCREMENTAL"] = "1"
        self.doc = FoamApp.newDocument("RoutedPub%s" % uuid4().hex[:4])
        self.doc.UndoMode = 1
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        for family in state_mirror.families():
            family.register_all(self.facade)
        self.queue = []
        self.executor = LoopbackExecutor(FoamAppApi(FoamApp), workers=2, verify=True)
        self.facade.scheduler = Scheduler(self.facade, self.executor, post=self.queue.append)
        self.out = tempfile.mkdtemp(prefix="foamcad_bug2464_")

    def tearDown(self):
        self.executor.shutdown()
        FoamApp.closeDocument(self.doc.Name)
        if self._verify is None:
            os.environ.pop("FOAMCAD_VERIFY_INCREMENTAL", None)
        else:
            os.environ["FOAMCAD_VERIFY_INCREMENTAL"] = self._verify

    def _run(self, op, params, priority=None):
        options = {} if priority is None else {"priority": priority}
        receipt = self.facade.submit(Command(op, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params),
                                     **options)
        deadline = time.monotonic() + 120
        while not receipt.done and time.monotonic() < deadline:
            while self.queue:
                self.queue.pop(0)()
            time.sleep(0.005)
        while self.queue:
            self.queue.pop(0)()
        self.assertTrue(receipt.done, op)
        self.assertEqual(str(receipt.outcome).upper(), "COMMITTED", "%s: %s %s" % (
            op, receipt.detail, getattr(receipt.result, "message", "")))
        return receipt

    def test_publish_after_routed_region_edits_reaches_the_worker(self):
        self._run("CAD.PRIMITIVE.CREATE", dict(kind="box", name="Plate", length=MM(100), width=MM(50), height=MM(20)))
        self._run("SEM.SURFACE.CREATE", dict(name="Inlet", role="inlet", members=["Plate.Face1"]))
        self._run("SEM.SURFACE.CREATE", dict(name="Housing wall", role="wall",
                                             members=["Plate.Face%d" % i for i in range(2, 7)]))
        self._run("SEM.VOLUME.CREATE", dict(name="Air", role="fluid_volume", members=["Plate"]))
        routed = len(self.executor.sync_log)
        self._run("PUB.VALIDATE_PACKAGE", {}, Priority.USER)
        self._run("PUB.GENERATE_EXACT", dict(output_dir=os.path.join(self.out, "exact")), Priority.BACKGROUND)
        self.assertEqual(len(self.executor.sync_log), routed + 2, "the publish operations were not routed")
        self.assertTrue(os.path.isfile(os.path.join(self.out, "exact", "geometry.step")))
        names = {ref.document_name for m in self.facade._regions.memberships.values() for ref in m.members}
        self.assertEqual(names - {"", self.doc.Name}, set(), "a member still names the worker's replica")


if __name__ == "__main__":
    unittest.main()
