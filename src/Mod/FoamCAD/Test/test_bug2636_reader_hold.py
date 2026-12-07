# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2636: the worker-pool reader thread must not hold the GIL long enough to stall the GUI thread.

The reader (`WorkerPool._read_loop`) runs in the GUI process: it reads each reply (`SpoolTransport.poll`: the JSON
header, the payload, its sha256) and runs the reply's callback, both under the GIL. A large reply -- a 2172-warning
report in the header and an 8 MB change set -- is read here by the real loop while this thread ticks every 0.5 ms;
the longest gap between ticks is the longest the reader kept this thread from running. It stays under 50 ms, and a
reply whose poll or callback takes longer than `READER_HOLD_MS` is recorded in `reader_holds`.
"""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from Host import worker_pool as wp  # noqa: E402
from foamcad.replica import messages, spool  # noqa: E402

HOLD_BAR_MS = 50.0
WARNINGS = ["blocking: Face%d of Pavilion is in no published region" % n for n in range(1, 2173)]


def _big_report():
    report = {"command_id": "SEM.VALIDATE", "status": "SUCCEEDED", "warnings": WARNINGS,
              "artifacts": [{"kind": "region_issues", "payload": {"faces": ["Pavilion.Face%d" % n
                                                                            for n in range(1, 2173)]}}]}
    changeset = os.urandom(8 << 20)
    return messages.TaskReport(task_id="t1", status="done", base_seq=3, committed=True, report=report,
                               changeset=changeset, changeset_sha256=messages._sha(changeset))


class ReaderHold(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pool = wp.WorkerPool(self.tmp.name, sys.executable, Path(self.tmp.name), {}, 1,
                                  memory_bytes=1 << 30, enforce_os_limits=False)
        self.addCleanup(setattr, self.pool, "closed", True)
        self.slot = self.pool.slots["p0"]
        self.slot.alive = self.slot.ready = True
        self.slot.transport = wp.LaneTransport(Path(self.tmp.name) / "spool")

    def _serve(self, reply, callback):
        """Request 0 is pending with `callback`; `reply` is put in the spool; the real reader loop answers it."""
        got = threading.Event()

        def done(value):
            callback(value)
            got.set()

        self.slot.pending[0] = done
        reader = threading.Thread(target=self.pool._read_loop, daemon=True)
        reader.start()
        time.sleep(0.05)                                   # the reader is polling (hot: something is pending)
        header, payload = messages.to_wire(reply)
        spool.write(self.slot.transport.directory, "rep", 0, header, payload)
        ticks = [time.perf_counter()]
        while not got.is_set() and ticks[-1] - ticks[0] < 20.0:
            time.sleep(0.0005)
            ticks.append(time.perf_counter())
        self.pool.closed = True
        reader.join(5.0)
        self.assertTrue(got.is_set(), "the reply never reached its callback")
        return max(b - a for a, b in zip(ticks, ticks[1:])) * 1000.0

    def test_a_large_reply_keeps_the_gil_hold_bounded(self):
        replies = []
        sent = _big_report()
        longest = self._serve(sent, replies.append)
        self.assertEqual(replies, [sent])                  # read whole and unchanged
        self.assertLess(longest, HOLD_BAR_MS, "the reader kept this thread waiting %.1f ms" % longest)
        self.assertGreater(self.slot.transport.last_reply_bytes, 8 << 20)

    def test_a_slow_callback_is_recorded(self):
        self._serve(messages.TaskReport(task_id="t2", status="done"), lambda _reply: time.sleep(0.03))
        self.assertEqual(len(self.pool.reader_holds), 1)
        name, n, size, poll_ms, callback_ms = self.pool.reader_holds[0]
        self.assertEqual((name, n), ("p0", 0))
        self.assertGreater(size, 0)
        self.assertGreaterEqual(callback_ms, wp.READER_HOLD_MS)


if __name__ == "__main__":
    unittest.main()
