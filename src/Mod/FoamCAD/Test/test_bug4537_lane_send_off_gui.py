# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4537: a pool send never makes its caller (the GUI thread) wait for the disk.

On ERE-3 the GUI thread waited 10.5 s inside `LaneTransport.send` -> `spool.write` -> `Path.write_bytes` while
another FoamCAD tree was being copied onto the same disk. `WorkerPool.send` now takes the request number and encodes
the message on the caller's thread and leaves the file writes to one sender thread, in request order. Here the spool
write is made to block: `send` must return at once, the requests must land in order once the disk frees, and a
failed write must reach that request's callback.
"""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from Host import worker_pool as wp  # noqa: E402
from foamcad.replica import spool  # noqa: E402


class LaneSendOffGui(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pool = wp.WorkerPool(self.tmp.name, sys.executable, Path(self.tmp.name), {}, 1,
                                  memory_bytes=1 << 30, enforce_os_limits=False)
        self.addCleanup(setattr, self.pool, "closed", True)
        self.slot = self.pool.slots["p0"]
        self.slot.alive = self.slot.ready = True
        self.slot.transport = wp.LaneTransport(Path(self.tmp.name) / "spool")

    def test_send_returns_while_the_disk_is_stuck_and_requests_land_in_order(self):
        disk = threading.Event()
        written = []
        real = spool.write

        def stuck(directory, prefix, n, header, payload=None, shared=False):
            disk.wait(10.0)
            written.append(n)
            return real(directory, prefix, n, header, payload, shared)

        with mock.patch.object(spool, "write", stuck):
            t0 = time.perf_counter()
            for i in range(3):
                self.pool.send("p0", {"kind": "ping", "i": i}, None, "doc1")
            took_ms = (time.perf_counter() - t0) * 1000.0
            self.assertLess(took_ms, 50.0, "send waited %.1f ms for the disk" % took_ms)
            self.assertEqual(sorted(self.slot.pending), [0, 1, 2])
            disk.set()
            deadline = time.monotonic() + 5.0
            while len(written) < 3 and time.monotonic() < deadline:
                time.sleep(0.01)
        self.assertEqual(written, [0, 1, 2])
        for n in range(3):
            header, _payload = spool.read(self.slot.transport.directory, "req", n)
            self.assertEqual((header["i"], header["lane"]), (n, "doc1"))

    def test_a_failed_write_is_that_requests_answer(self):
        got = []
        done = threading.Event()

        def callback(value):
            got.append(value)
            done.set()

        with mock.patch.object(spool, "write", side_effect=OSError("disk gone")):
            self.pool.send("p0", {"kind": "ping"}, callback, "doc1")
            self.assertTrue(done.wait(5.0))
        self.assertIsInstance(got[0], OSError)
        self.assertNotIn(0, self.slot.pending)

    def test_a_failed_write_of_a_replaced_worker_leaves_the_new_one_alone(self):
        gate = threading.Event()

        def failing(*_args, **_kwargs):
            gate.wait(5.0)
            raise OSError("old directory removed")

        with mock.patch.object(spool, "write", failing):
            self.pool.send("p0", {"kind": "ping"}, lambda _v: self.fail("old callback"), "doc1")
            with self.pool.lock:          # the worker was replaced before its write ran: numbers start again
                self.slot.generation += 1
                self.slot.pending = {0: "new incarnation"}
            gate.set()
            deadline = time.monotonic() + 2.0
            while self.pool._writes and time.monotonic() < deadline:
                time.sleep(0.01)
            time.sleep(0.05)
        self.assertEqual(self.slot.pending, {0: "new incarnation"})


if __name__ == "__main__":
    unittest.main()
