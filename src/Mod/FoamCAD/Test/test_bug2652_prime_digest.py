# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2652, plain CPython: a finished priming snapshot is read and hashed off the owner (GUI) thread.

`PoolExecutor._primed` ran on the GUI thread and `ReplicaMaster.plan_from_snapshot_file` read and SHA-256'd the
whole snapshot there: on the pavilion, under a busy disk, an 873 ms GUI turn (PERF r10 a2). Now a thread reads it,
the slot stays in `priming` (held: nothing dispatches to it) until the plan is posted back and sent on the owner
thread. Uses the BUG-2256 executor fakes (Test/test_prime_preview.py).
"""
import hashlib
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from test_prime_preview import ROUTED, Later, executor  # noqa: E402

from foamcad.replica import master as master_mod  # noqa: E402
from foamcad.sched.pool_executor import PoolExecutor  # noqa: E402


class PrimeDigestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.later = Later()
        self.ex = ex = executor(self.tmp.name)
        self.posted = []
        ex.scheduler.post = self.posted.append
        ex.off_thread = ex._run_off_thread           # as PoolExecutor.__init__ sets it
        self.readers = []
        real = master_mod.snapshot_digest

        def digest(path):
            self.readers.append(threading.get_ident())
            return real(path)

        master_mod.snapshot_digest = digest
        self.addCleanup(setattr, master_mod, "snapshot_digest", real)

    def drain(self, timeout=5.0):
        """Run what the reader thread posts back, on this (the owner) thread."""
        for thread in [t for t in threading.enumerate() if t.name == "foamcad-prime-digest"]:
            thread.join(timeout)
        while self.posted:
            self.posted.pop(0)()

    def test_the_snapshot_is_read_off_the_owner_thread_and_the_slot_stays_held(self):
        ex = self.ex
        self.assertEqual(ex.prime_slot(self.later), "sliced")
        self.later.run()                                  # the slices finish; _primed runs on the owner thread
        self.assertEqual(ex.pool.sent, [])                # no plan yet: the file is being read elsewhere
        self.assertIn("p0", ex.priming)                   # still held, so nothing dispatches to the slot
        self.assertFalse(ex.can_start(ROUTED))
        self.drain()
        self.assertEqual(len(self.readers), 1)
        self.assertNotEqual(self.readers[0], threading.get_ident(), "the snapshot was read on the owner thread")
        self.assertEqual(ex.priming, {})
        self.assertEqual(len(ex.pool.sent), 1)
        self.assertEqual(ex.master.sha256, hashlib.sha256(b"FCStd").hexdigest())
        self.assertEqual(ex.master.replicas["p0"].acked_seq, 4)

    def test_a_copy_yielded_while_it_is_read_is_not_sent_and_its_file_goes(self):
        ex = self.ex
        ex.prime_slot(self.later)
        self.later.run()
        ex.yield_priming("a user command")
        self.drain()
        self.assertEqual(ex.pool.sent, [])
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_a_slot_replaced_while_it_is_read_does_not_get_the_copy(self):
        ex = self.ex
        ex.prime_slot(self.later)
        self.later.run()
        ex.pool.slots["p0"].generation = 2
        self.drain()
        self.assertEqual((ex.pool.sent, ex.priming), ([], {}))
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_the_executor_reads_off_thread_by_default(self):
        ex = object.__new__(PoolExecutor)
        pool = type("Pool", (), {"size": 1})()
        PoolExecutor.__init__(ex, object(), pool)
        self.assertEqual(ex.off_thread.__func__, PoolExecutor._run_off_thread)

    def test_the_master_takes_the_digest_it_is_given(self):
        path = os.path.join(self.tmp.name, "s.FCStd")
        with open(path, "wb") as handle:
            handle.write(b"x" * 10)
        self.assertEqual(master_mod.snapshot_digest(path), hashlib.sha256(b"x" * 10).hexdigest())
        self.readers.clear()
        fake = type("M", (), {"root_digest": lambda self: "r", "companions": []})()
        plan = master_mod.ReplicaMaster.plan_from_snapshot_file(fake, "p0", path, 3, sha256="abc")
        self.assertEqual((plan.messages[0].sha256, self.readers), ("abc", []))   # not read again


if __name__ == "__main__":
    unittest.main()
