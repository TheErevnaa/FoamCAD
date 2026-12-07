# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4547 (plain CPython): closing a document writes no spool file on the caller's thread (the GUI thread).

B392 run4: App.closeDocument -> job_host -> `WorkerPool.close_lane` -> send -> spool write held the GUI thread 6.79 s on
a contended disk. BUG-4537's sender thread now writes every pool request file; here the disk is stuck and
`close_lane` for every worker must still return at once, the files landing once the disk frees."""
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


class CloseLaneOffGui(unittest.TestCase):
    def test_close_lane_returns_while_the_disk_is_stuck(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        pool = wp.WorkerPool(tmp.name, sys.executable, Path(tmp.name), {}, 2, memory_bytes=1 << 30,
                             enforce_os_limits=False)
        self.addCleanup(setattr, pool, "closed", True)
        for slot in pool.slots.values():
            slot.alive = slot.ready = True
            slot.transport = wp.LaneTransport(Path(tmp.name) / slot.name)
        disk, written, real = threading.Event(), [], spool.write
        caller = threading.current_thread()

        def stuck(directory, prefix, n, header, payload=None, shared=False):
            self.assertIsNot(threading.current_thread(), caller)     # never on the closing thread
            disk.wait(10.0)
            written.append((Path(directory).name, header.get("kind"), header.get("lane")))
            return real(directory, prefix, n, header, payload, shared)

        with mock.patch.object(spool, "write", stuck):
            t0 = time.perf_counter()
            pool.close_lane("docA")
            took_ms = (time.perf_counter() - t0) * 1000.0
            self.assertLess(took_ms, 50.0, "close_lane waited %.1f ms for the disk" % took_ms)
            disk.set()
            deadline = time.monotonic() + 5.0
            while len(written) < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
        self.assertEqual(sorted(written), [("p0", "close_lane", "docA"), ("p1", "close_lane", "docA")])


if __name__ == "__main__":
    unittest.main()
