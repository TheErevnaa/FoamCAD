"""BUG-2298: a multi-step workflow run folds into ONE undo step (`undo_group`)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foamcad.agent import JobManager, JobStep  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Facade  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


class _Doc:
    Name = "doc"
    Objects = []
    UndoMode = 1

    def __init__(self):
        self.calls = []

    def openTransaction(self, label):
        self.calls.append(("open", label))

    def commitTransaction(self):
        self.calls.append(("commit",))

    def abortTransaction(self):
        self.calls.append(("abort",))

    def undo(self):
        self.calls.append(("undo",))


class TestUndoGroup(unittest.TestCase):
    def setUp(self):
        self.doc = _Doc()
        self.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal(),
                             document=self.doc)
        register_naming(self.facade)

    def steps(self, bad=False):
        return [JobStep("SEM.SURFACE.CREATE", {"name": "Inlet", "role": "inlet"}),
                JobStep("SEM.SURFACE.CREATE", {"name": "Bad" if bad else "Outlet",
                                               "role": "not_a_role" if bad else "outlet"})]

    def kinds(self):
        return [c[0] for c in self.doc.calls]

    def test_ungrouped_run_opens_one_transaction_per_step(self):
        JobManager(self.facade).run(self.steps())
        self.assertEqual(self.kinds().count("open"), 2)

    def test_grouped_run_is_one_transaction(self):
        result = JobManager(self.facade).run(self.steps(), undo_group=True)
        self.assertTrue(result.ok)
        self.assertEqual(self.kinds().count("open"), 1)
        self.assertEqual(self.kinds().count("commit"), 1)
        self.assertNotIn("abort", self.kinds())

    def test_failed_grouped_run_aborts_the_whole_group(self):
        head = self.facade._graph.head
        result = JobManager(self.facade).run(self.steps(bad=True), undo_group=True)
        self.assertFalse(result.ok)
        self.assertTrue(result.rolled_back)
        self.assertEqual(self.facade._graph.head, head)
        self.assertEqual(self.kinds().count("commit"), 0)
        self.assertNotIn("undo", self.kinds())
        self.assertGreaterEqual(self.kinds().count("abort"), 1)

    def test_group_closes_after_run(self):
        JobManager(self.facade).run(self.steps(), undo_group=True)
        self.assertFalse(getattr(self.facade, "_group_open", False))


if __name__ == "__main__":
    unittest.main()
