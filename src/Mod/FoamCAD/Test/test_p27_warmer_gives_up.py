"""BUG-3757: a worker copy that never verifies was re-made on every warmer turn (4 a second), so the workers opened
the model for ever at full CPU and no preview got a free core. The warmer now stops until the document changes."""
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_app_pool_lanes import Later, executor  # noqa: E402


class WarmerGivesUp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.later = Later()
        self.ex = executor(self.tmp.name)
        self.ex.master.seq = lambda: self.ex.master.api.seqno
        self.ex.master.note_ack = lambda name, plan, reply: self.answer(name, reply)
        self.plan = types.SimpleNamespace(cleanup=None)

    def answer(self, name, reply):
        if not reply:
            self.ex.master.replicas[name].acked_seq = None
        return bool(reply)

    def turns(self, n, reply):
        made = []
        for _ in range(n):
            done = self.ex.keep_warm(self.later, 1)
            self.later.run()
            made.append(done)
            for name in [x for x in self.ex.pool.slots if self.ex._holding(x)]:
                self.ex._ack(name, self.plan, reply)
        return made

    def test_refused_copies_stop_after_three_until_the_document_changes(self):
        made = self.turns(20, None)
        self.assertEqual(made[:3], ["sliced"] * 3)
        self.assertEqual(set(made[3:]), {"gave up"})
        self.ex.master.api.seqno += 1                # an edit: one more try, not a loop
        self.assertEqual(self.turns(5, None), ["sliced"] + ["gave up"] * 4)

    def test_a_copy_that_lands_starts_the_count_again(self):
        self.turns(2, None)
        self.turns(1, "ok")
        self.assertEqual(self.ex.sync_failures, 0)
        self.assertEqual(self.ex.keep_warm(self.later, 1), "warm")

    def test_a_worker_that_dies_counts_too(self):
        made = self.turns(6, RuntimeError("gone"))
        self.assertEqual(made.count("sliced"), 3)


if __name__ == "__main__":
    unittest.main()
