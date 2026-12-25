# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-35-1: an undo or redo that waits for the commands in flight keeps its place in the queue, and an undo
sent past the queue is refused while a command runs. Fakes only; plain CPython."""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from foamcad.facade import history  # noqa: E402
from foamcad.sched.scheduler import Scheduler  # noqa: E402
from test_sched_preview import _Executor, _command  # noqa: E402
from test_sched_queued_cancel import _Facade  # noqa: E402


class UndoStepTests(unittest.TestCase):
    def setUp(self):
        self.executor = _Executor()
        self.executor.capacity = 2
        self.sched = Scheduler(_Facade(), self.executor)
        self.taken = []

    def step(self):
        return self.sched.submit_step(_command(obj="step"), self.taken.append)

    def test_it_waits_for_what_runs_and_later_commands_wait_for_it(self):
        first = self.sched.submit(_command(obj="a"))
        step = self.step()
        later = self.sched.submit(_command(obj="b"))
        self.assertEqual((self.taken, step.state, later.state), ([], "queued", "queued"))
        first.cancel()                      # it ended without landing
        self.assertEqual((len(self.taken), step.state, later.state), (1, "running", "queued"))
        self.taken[0]()                     # the step is done
        self.assertEqual((step.outcome, later.state), ("committed", "running"))

    def test_two_steps_run_one_after_the_other(self):
        first = self.sched.submit(_command(obj="a"))
        steps = [self.step(), self.step()]
        first.cancel()
        self.assertEqual((len(self.taken), [s.state for s in steps]), (1, ["running", "queued"]))
        self.taken[0]()
        self.assertEqual((len(self.taken), [s.state for s in steps]), (2, ["done", "running"]))

    def test_a_cancelled_step_lets_the_next_command_run(self):
        first = self.sched.submit(_command(obj="a"))
        step = self.step()
        later = self.sched.submit(_command(obj="a"))
        step.cancel()
        first.cancel()
        self.assertEqual((self.taken, later.state), ([], "running"))

    def test_with_nothing_in_flight_it_runs_at_once(self):
        self.step()
        self.assertEqual(len(self.taken), 1)


class PastTheQueueTests(unittest.TestCase):
    def test_refused_beside_a_running_command_only(self):
        undo = types.SimpleNamespace(command_id=history.UNDO, idempotency_key="u")
        other = types.SimpleNamespace(command_id="CAD.FILLET", idempotency_key="f")

        def facade(*tasks):
            return types.SimpleNamespace(scheduler=types.SimpleNamespace(
                _running=[types.SimpleNamespace(kind=kind, command=command) for kind, command in tasks]))
        history._refuse_beside_running(facade(), undo)
        history._refuse_beside_running(types.SimpleNamespace(scheduler=None), undo)
        history._refuse_beside_running(facade(("pinned", undo)), undo)      # the queue runs it
        history._refuse_beside_running(facade(("preview", other)), undo)
        with self.assertRaises(history._Refused) as raised:
            history._refuse_beside_running(facade(("routed", other)), undo)
        self.assertIn("CAD.FILLET is still running", str(raised.exception))

    def test_own_step_ends_with_its_block(self):
        with self.assertRaises(ValueError):
            with history.own_step():
                self.assertTrue(history.OWN_STEP[0])
                raise ValueError
        self.assertFalse(history.OWN_STEP[0])


if __name__ == "__main__":
    unittest.main()
