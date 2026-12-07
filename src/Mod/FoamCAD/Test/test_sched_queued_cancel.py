# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2246: cancelling a queued op resolves it at once and never touches the executor (no dispatch, no kill).
Fakes only; plain CPython. The native counterpart is Distribution/qual_t6_cancel.py (queued section)."""
import os
import sys
import time
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from foamcad.facade.footprint import Footprint  # noqa: E402
from foamcad.sched.scheduler import Scheduler  # noqa: E402
from test_sched_preview import _Executor, _Journal, _command  # noqa: E402


class _Facade:
    def __init__(self):
        self.journal, self.head, self.document, self.scheduler = _Journal(), "r1", types.SimpleNamespace(Name="D"), None

    def footprint(self, command):
        return Footprint(writes=frozenset({command.params["obj"]}))


class QueuedCancelTests(unittest.TestCase):
    def test_queued_cancels_are_synchronous_and_never_dispatch(self):
        executor = _Executor()
        executor.capacity = 2
        sched = Scheduler(_Facade(), executor)
        running = [sched.submit(_command(obj="r%d" % i)) for i in range(2)]
        queued = [sched.submit(_command(obj="q%d" % i)) for i in range(4)]
        self.assertEqual([r.state for r in running], ["running"] * 2)
        self.assertEqual(len(executor.started), 2)
        t0 = time.perf_counter()
        for q in queued:
            q.cancel()
        self.assertLess(time.perf_counter() - t0, 0.1)
        self.assertEqual([q.outcome for q in queued], ["cancelled"] * 4)
        self.assertEqual((len(executor.started), executor.cancelled), (2, []))   # nothing dispatched or killed

    def test_cancel_all_does_not_start_queued_tasks_while_stopping_running_ones(self):
        executor = _Executor()
        executor.capacity = 1
        sched = Scheduler(_Facade(), executor)
        sched.submit(_command(obj="r"))
        queued = [sched.submit(_command(obj="q%d" % i)) for i in range(3)]
        sched.cancel_all("test")
        self.assertEqual(len(executor.started), 1)
        self.assertEqual([q.outcome for q in queued], ["cancelled"] * 3)


if __name__ == "__main__":
    unittest.main()
