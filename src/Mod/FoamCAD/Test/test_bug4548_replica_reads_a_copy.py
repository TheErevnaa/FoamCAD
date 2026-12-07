# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4548 (plain CPython): a replica worker is seeded from a private copy of the document's file, never from the
user's file. B392 run3: right after App.openDocument the pool seeded its workers from the just opened file (digest,
then openDocument in the worker process); that open handle made the core's write test (``FileInfo::isWritable``, an
open with no sharing) refuse the document's first save() as "read-only". The copy is made by the digest thread in the
same read, and removed on re-arm and on close."""
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.dirname(_HERE), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from foamcad.replica import ReplicaMaster, ReplicaWorker, master as master_mod  # noqa: E402
from replica_fakes import FakeApi, FakeDoc  # noqa: E402


class _Recording(FakeApi):
    def __init__(self):
        super().__init__()
        self.paths = []

    def open_snapshot(self, path, name):
        self.paths.append(path)
        return super().open_snapshot(path, name)


class ReplicaSeedCopy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.api = _Recording()
        self.doc = FakeDoc()
        self.doc.FileName = os.path.join(self.tmp.name, "doc.json")
        self.api.save_snapshot(self.doc, self.doc.FileName)
        self.master = ReplicaMaster(self.doc, self.api, verify=False)
        self.addCleanup(self.master.close)

    def _seed(self):
        self.master.arm_file_base()
        self.master._file_job.wait(5)
        self.master.attach_nowait("a")
        plan = self.master.plan_sync("a", allow_snapshot=False)
        worker = ReplicaWorker(self.api)
        for msg in plan.messages:
            worker.handle(msg)
        return plan

    def test_the_worker_never_opens_the_users_file(self):
        plan = self._seed()
        user = os.path.normcase(self.doc.FileName)
        self.assertEqual(len(self.api.paths), 1)
        copy = self.api.paths[0]
        self.assertNotEqual(os.path.normcase(copy), user)
        self.assertEqual(os.path.dirname(copy), self.master.snapshot_dir)
        self.assertEqual(plan.messages[0].sha256, hashlib.sha256(Path(self.doc.FileName).read_bytes()).hexdigest())

    def test_the_users_file_is_free_to_write_while_the_copy_is_held(self):
        self._seed()
        with open(self.api.paths[0], "rb"):        # the worker still reading its seed
            os.replace(self._sibling(), self.doc.FileName)   # a save's rename over the user's file succeeds

    def _sibling(self):
        path = self.doc.FileName + ".tmp"
        Path(path).write_bytes(b"saved")
        return path

    def test_copies_are_removed_on_rearm_and_close(self):
        self._seed()
        first = self.api.paths[0]
        self.master.arm_file_base()
        self.assertFalse(os.path.exists(first))
        self.master._file_job.wait(5)
        second = self.master._file_job.copy
        self.assertTrue(os.path.isfile(second))
        self.master.close()
        self.assertFalse(os.path.exists(second))

    def test_a_stopped_copy_leaves_nothing(self):
        import threading
        stop = threading.Event()
        stop.set()
        dest = os.path.join(self.tmp.name, "c.json")
        self.assertIsNone(master_mod.copy_with_digest(self.doc.FileName, dest, stop))
        self.assertFalse(os.path.exists(dest))


if __name__ == "__main__":
    unittest.main()
