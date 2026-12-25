# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4732, BUG-4733: a small message between the window and a pool worker does not wait for the clock tick or the
virus scan. The pool's reader sleeps in the OS until a reply's file is there (`Event.wait(0.001)` took 15.6 ms), and a
message up to `spool.MESSAGE_LIMIT` travels in shared memory named by a key the worker gives with `ready`; its file is
empty. Here: every size comes back as sent, a block is freed once its reader has the message, a writer that is gone is
an answer and no hang, two workers never read each other's messages, and the reader neither misses a reply nor spins."""
import os
import statistics
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from Host import worker_pool as wp  # noqa: E402
from foamcad.replica import spool  # noqa: E402
from foamcad.replica.errors import TransportError  # noqa: E402
from foamcad.sched.worker_facade import LaneWorker, serve_lanes  # noqa: E402


class _Echo(LaneWorker):
    """Answers each request with a `bye` header (the one kind `poll` hands back as it is) and the request's payload."""

    def __init__(self):
        super().__init__(None)

    def handle_wire(self, header, payload):
        time.sleep(header.get("delay", 0.0))
        return {"kind": "bye", "i": header.get("i"), "size": -1 if payload is None else len(payload)}, payload


@unittest.skipUnless(spool.SHARED_MEMORY, "messages in shared memory are Windows only")
class MessageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir, self.key = self.tmp.name, spool.new_key()

    def test_every_size_comes_back_as_sent(self):
        for n, payload in enumerate((None, b"", b"x", os.urandom(5000), os.urandom(spool.MESSAGE_LIMIT - 200),
                                     os.urandom(spool.MESSAGE_LIMIT), os.urandom(3 * spool.MESSAGE_LIMIT))):
            header = {"kind": "x", "text": "Größe €", "n": n}
            block = spool.write(self.dir, "req", n, header, payload, shared=self.key)
            small = len(payload or b"") < spool.MESSAGE_LIMIT
            self.assertEqual(block is not None, small, n)          # a large one goes in files, as before
            self.assertEqual(os.path.getsize(os.path.join(self.dir, "req-%08d.json" % n)) == 0, small)
            self.assertEqual(spool.read(self.dir, "req", n, self.key), (header, payload))
            if block is not None:
                block.close()
        self.assertIsNone(spool.read(self.dir, "req", 99, self.key))

    def test_without_a_key_nothing_changes(self):
        self.assertIsNone(spool.write(self.dir, "req", 0, {"kind": "x"}, b"file", shared=""))
        self.assertEqual(spool.read(self.dir, "req", 0, ""), ({"kind": "x"}, b"file"))

    def test_a_writer_that_is_gone_is_an_error_not_an_empty_message(self):
        spool.write(self.dir, "rep", 0, {"kind": "x"}, b"abc", shared=self.key).close()
        with self.assertRaises(TransportError):
            spool.read(self.dir, "rep", 0, self.key)

    def test_two_folders_with_the_same_numbers_keep_their_messages_apart(self):
        other, key = os.path.join(self.dir, "b"), spool.new_key()
        os.mkdir(other)
        one = spool.write(self.dir, "req", 0, {"kind": "one"}, b"1", shared=self.key)
        two = spool.write(other, "req", 0, {"kind": "two"}, b"2", shared=key)
        self.assertEqual(spool.read(self.dir, "req", 0, self.key), ({"kind": "one"}, b"1"))
        self.assertEqual(spool.read(other, "req", 0, key), ({"kind": "two"}, b"2"))
        one.close()
        two.close()

    def test_a_request_block_stored_after_its_reply_was_taken_is_freed(self):
        transport = wp.LaneTransport(self.dir, self.key)
        n, write = transport.prepare({"kind": "ping"})
        transport._taken = n               # the reader was faster than the sender thread's next line
        write()
        self.assertEqual(transport._blocks, {})


@unittest.skipUnless(spool.SHARED_MEMORY, "messages in shared memory are Windows only")
class PoolRoundTripTests(unittest.TestCase):
    """The pool's real sender and reader threads against `serve_lanes` on a thread of this process."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pool = wp.WorkerPool(self.tmp.name, sys.executable, Path(self.tmp.name), {}, 1, memory_bytes=1 << 30,
                                  enforce_os_limits=False)
        self.slot = self.pool.slots["p0"]
        self.slot.alive, self.slot.token = True, "pw-p0-test"
        self.folder = Path(self.tmp.name) / self.slot.token / "tmp"
        self.pool._spawn = lambda slot: None
        self.pool.start()
        self.folder.mkdir(parents=True)
        key = spool.new_key()
        self.server = threading.Thread(target=serve_lanes, args=(_Echo(), self.folder), kwargs={"key": key})
        self.server.start()
        (self.folder / "ready.tmp").write_text(key, encoding="utf-8")
        os.replace(self.folder / "ready.tmp", self.folder / "ready")
        self.addCleanup(self._stop)
        self.assertTrue(self.pool.wait_ready(10))

    def _stop(self):
        spool.write(self.folder, "req", self.slot.transport._n, dict(spool.SHUTDOWN))
        self.server.join(10)
        self.pool.closed = True
        self.pool.wake.set()
        self.pool._reader.join(10)
        self.assertFalse(self.server.is_alive() or self.pool._reader.is_alive())

    def ask(self, **header):
        done, got = threading.Event(), []
        started = time.perf_counter()
        self.pool.send("p0", dict(header, kind="ping"), lambda reply: (got.append(reply), done.set()))
        self.assertTrue(done.wait(20), "no reply")
        return got[0], (time.perf_counter() - started) * 1000.0

    def test_two_thousand_small_requests_all_answered_in_order_and_freed(self):
        got, done = [], threading.Event()
        for i in range(2000):
            self.pool.send("p0", {"kind": "ping", "i": i}, lambda r: (got.append(r["i"]), len(got) == 2000 and done.set()))
        self.assertTrue(done.wait(60), "%d of 2000 answered" % len(got))
        self.assertEqual(got, list(range(2000)))
        self.assertEqual((self.slot.pending, self.slot.transport._blocks), ({}, {}))

    def test_a_reply_is_seen_within_a_few_ms(self):
        took = [self.ask(i=i)[1] for i in range(40)]
        self.assertLess(statistics.median(took), 12.0, took)      # 16-31 ms when the reader slept a clock tick

    def test_the_reader_sleeps_while_a_long_task_runs(self):
        looks, real = [], self.slot.transport.poll
        self.slot.transport.poll = lambda n: (looks.append(n), real(n))[1]
        _reply, took = self.ask(delay=1.5)
        self.assertLess(len(looks), 100)                          # 1,500 at one look a millisecond
        self.assertLess(took, 1700.0)


if __name__ == "__main__":
    unittest.main()
