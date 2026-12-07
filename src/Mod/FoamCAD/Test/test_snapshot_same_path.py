# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2214: two snapshots at the same seq must not leave the replica with a closed document. Plain CPython."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from replica_fakes import FakeApi, FakeDoc  # noqa: E402
from foamcad.replica import LoopbackTransport, ReplicaMaster, ReplicaWorker  # noqa: E402


class SnapshotSamePathTests(unittest.TestCase):
    def _pair(self):
        api = FakeApi()
        master = ReplicaMaster(FakeDoc(), api, verify=True)
        worker = ReplicaWorker(api, verify_digest=True)
        return api, master, worker

    def test_master_snapshot_paths_are_unique_at_one_seq(self):
        api, master, worker = self._pair()
        seen = []
        orig = api.save_snapshot
        api.save_snapshot = lambda doc, path: (seen.append(path), orig(doc, path))[1]
        master.attach("w", LoopbackTransport(worker))
        master.replicas["w"].acked_seq = None
        master.sync("w")
        self.assertEqual(len(seen), 2)
        self.assertEqual(len(set(seen)), 2)

    def test_worker_keeps_the_document_when_open_returns_the_open_one(self):
        api, master, worker = self._pair()
        master.attach("w", LoopbackTransport(worker))
        live = worker.doc
        api.open_snapshot = lambda path, name: live      # FoamApp behaviour for an already-open path
        master.replicas["w"].acked_seq = None
        master.sync("w")
        self.assertNotIn(live, api.closed)


if __name__ == "__main__":
    unittest.main()
