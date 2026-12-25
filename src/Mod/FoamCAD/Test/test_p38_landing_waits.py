# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-17-4: a worker result that would open a transaction waits while a dialog of the user is open.

The scheduler asks `edit_hold(again)`: True keeps the result until the host calls `again`. Fakes only; plain CPython.
"""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from foamcad.sched import scheduler as scheduler_mod  # noqa: E402
from foamcad.sched.scheduler import ExecutorReport, Scheduler  # noqa: E402
from test_bug2597_busy_adopt import _Document, _Facade  # noqa: E402
from test_sched_preview import _Executor, _command  # noqa: E402


class LandingWaitsTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(scheduler_mod, "decode_result", lambda encoded: encoded)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.executor, self.facade = _Executor(), _Facade(_Document())
        self.executor.parked = lambda task: self.parked.append(task.task_id)
        self.dialog, self.parked, self.waiting = True, [], []
        self.sched = Scheduler(self.facade, self.executor, defer=lambda seconds, fn: None)

        def hold(again):
            if self.dialog:
                self.waiting.append(again)
            return self.dialog
        self.sched.edit_hold = hold

    def submit(self, obj="Body"):
        receipt = self.sched.submit(_command(op="CAD.DELETE", obj=obj))
        return receipt, self.executor.started[-1]

    def report(self, task, child=True):
        self.sched.on_report(task.task_id, ExecutorReport(
            kind="done", result={}, outcome={"doc_name": "D", **({"child": {}} if child else {})}))

    def test_a_result_waits_for_the_dialog_and_then_commits(self):
        receipt, task = self.submit()
        self.report(task)
        self.assertEqual((receipt.state, self.facade.adopted, self.parked), ("running", [], [task.task_id]))
        self.assertTrue(task.extra["edit_hold"], "the job list reads it")
        self.waiting.pop()()
        self.assertEqual((self.facade.adopted, len(self.waiting)), ([], 1), "still open: it waits on, without a limit")
        self.dialog = False
        self.waiting.pop()()
        self.assertEqual((receipt.outcome, self.facade.adopted), ("COMMITTED", ["CAD.DELETE"]))
        self.assertEqual((task.rebases, len(self.executor.started)), (0, 1), "one worker run")

    def test_a_result_without_a_revision_opens_no_transaction_and_does_not_wait(self):
        receipt, task = self.submit()
        self.report(task, child=False)
        self.assertEqual((receipt.outcome, self.waiting), ("COMMITTED", []))

    def test_waiting_results_leave_the_workers_to_the_next_commands(self):
        from foamcad.facade.footprint import Footprint
        self.facade.footprint = lambda command: Footprint(writes=frozenset({command.params["obj"]}))
        for index in range(self.executor.capacity):
            self.report(self.submit("Body%d" % index)[1])
        started = len(self.executor.started)
        self.submit("Next")
        self.assertEqual(len(self.executor.started), started + 1)

    def test_cancel_while_it_waits(self):
        receipt, task = self.submit()
        self.report(task)
        receipt.cancel()
        self.dialog = False
        self.waiting.pop()()
        self.assertEqual((receipt.outcome, self.facade.adopted), ("cancelled", []))

    def test_a_command_of_this_process_waits_in_the_queue(self):
        self.sched.classify = lambda command: "pinned"
        ran = []
        self.facade.execute = lambda command: ran.append(command.command_id) or self.facade.adopt_remote(
            command, None, None)
        receipt = self.sched.submit(_command(op="CAD.DELETE", obj="Body"))
        self.assertEqual((receipt.state, ran, len(self.waiting)), ("queued", [], 1))
        self.dialog = False
        self.waiting.pop()()
        self.assertEqual((receipt.outcome, ran), ("COMMITTED", ["CAD.DELETE"]))


if __name__ == "__main__":
    unittest.main()
