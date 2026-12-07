# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2219 (a) native: a routed result merged through the staged apply (shape files decoded by `prepare` before the
commit step) leaves the master identical to the worker's replica, and the commit step took the decoded shapes.

The oracle is the loopback executor's own settle check (verify=True): after the merge the replica adopts the
master's seq only when every object digest agrees, so `acked_seq` set = master and replica are identical. On a build
whose `Part.prefetchBrep` has no `binary` argument (build 2) `prepare` queues nothing and the first test fails by
design: it passes on a build carrying the PropertyTopoShape change.

Run: FoamCADCmd Test/test_changeset_staged_apply_native.py  (or python -m unittest in the native env)
"""
import sys
import time
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
if FoamApp is None:
    def setUpModule():  # a SkipTest raised at import escapes `python -m unittest Test.test_changeset_staged_apply_native`
        raise unittest.SkipTest(native_reason())
else:

    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
    from foamcad.facade.envelope import Quantity  # noqa: E402
    from foamcad.replica.changeset_api import FoamAppApi  # noqa: E402
    from foamcad.revision import RevisionGraph  # noqa: E402
    from foamcad.sched import state_mirror  # noqa: E402
    from foamcad.sched.executors import LoopbackExecutor  # noqa: E402
    from foamcad.sched.scheduler import Scheduler  # noqa: E402
    from foamcad.semantic import RegionTable  # noqa: E402

    MM = lambda v: Quantity(float(v), "mm")  # noqa: E731


class StagedApplyNativeTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument("Staged%s" % uuid4().hex[:4])
        self.doc.UndoMode = 1
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        for family in state_mirror.families():
            family.register_all(self.facade)
        self.api = FoamAppApi(FoamApp)
        self.prepared = []
        real = self.api.prepare
        self.api.prepare = lambda data, key: self.prepared.append(real(data, key)) or self.prepared[-1]
        self.queue = []
        self.executor = LoopbackExecutor(self.api, workers=1, verify=True)
        self.facade.scheduler = Scheduler(self.facade, self.executor, post=self.queue.append)

    def tearDown(self):
        self.executor.shutdown()
        FoamApp.closeDocument(self.doc.Name)

    def _run(self, op, params):
        receipt = self.facade.submit(Command(op, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params))
        deadline = time.monotonic() + 120
        while (not receipt.done or self.queue) and time.monotonic() < deadline:
            while self.queue:
                self.queue.pop(0)()
            time.sleep(0.005)
        self.assertEqual(str(receipt.outcome).upper(), "COMMITTED", "%s: %s" % (op, receipt.detail))

    def test_merged_shapes_come_from_the_prepare_step_and_match_the_replica(self):
        self._run("CAD.PRIMITIVE.CREATE", dict(kind="box", name="Plate", length=MM(100), width=MM(50), height=MM(20)))
        self._run("CAD.PRIMITIVE.CREATE", dict(kind="cylinder", name="Rod", radius=MM(5), height=MM(40)))
        self.assertTrue(self.prepared and all(n >= 1 for n in self.prepared),
                        "prepare queued no shape file (%r): this build has no Part.prefetchBrep(bytes, binary)"
                        % self.prepared)
        self.assertEqual(self.api._prepared, {}, "the commit step left prepared shapes behind")
        replica = self.executor.master.replicas["w0"]
        self.assertIsNotNone(replica.acked_seq, "the replica's digests differ from the master after the merge")
        self.assertAlmostEqual(self.doc.getObject("Rod").Shape.Volume, 3.141592653589793 * 25 * 40, places=3)


if __name__ == "__main__":
    unittest.main()
