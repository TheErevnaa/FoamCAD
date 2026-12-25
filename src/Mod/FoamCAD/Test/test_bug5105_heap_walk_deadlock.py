# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5105: no other Python thread runs while `_heapblocks.heaps()` holds a heap's lock.

One that ran would wait in malloc for the locked heap and keep the GIL, and the walk would wait for the GIL: both
stood still for good. A process in that state cannot even end itself, so the heap here is a stand-in that locks
nothing, and the test looks at whether the other thread got a turn between lock and unlock.
"""
import sys
import threading
import time
import unittest
from unittest import mock

import _heapblocks


class Heap:
    """One heap whose walk takes 0.3 s of Python code, many switch intervals."""

    def __init__(self, turns):
        self.turns, self.during = turns, None

    def GetProcessHeaps(self, _size, _handles):  # noqa: N802
        return 1

    def HeapLock(self, _heap):  # noqa: N802
        self.before, self.end = self.turns[0], time.perf_counter() + 0.3
        return 1

    def HeapWalk(self, _heap, _entry):  # noqa: N802
        return time.perf_counter() < self.end

    def HeapUnlock(self, _heap):  # noqa: N802
        self.during = self.turns[0] - self.before


@unittest.skipUnless(sys.platform == "win32", "the Windows process heap")
class HeapWalkBesideThreads(unittest.TestCase):
    def test_no_other_thread_runs_during_the_walk(self):
        turns, stop = [0], threading.Event()

        def other():
            while not stop.is_set():
                turns[0] += 1

        thread, heap, interval = threading.Thread(target=other), Heap(turns), sys.getswitchinterval()
        thread.start()
        try:
            with mock.patch.object(_heapblocks, "k", heap):
                _heapblocks.heaps()
        finally:
            stop.set()
            thread.join()
        self.assertGreater(turns[0], 0)
        self.assertEqual(heap.during, 0)
        self.assertEqual(sys.getswitchinterval(), interval)


if __name__ == "__main__":
    unittest.main()
