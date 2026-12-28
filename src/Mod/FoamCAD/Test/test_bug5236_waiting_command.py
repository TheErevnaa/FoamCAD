# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5236: a command that waits for an earlier one on the same objects says which one it waits for.

A Delete behind a Pull that never ended showed nothing at all (owner's recording, 2026-12-28). Fakes only."""
import ast
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from foamcad.sched.scheduler import Scheduler  # noqa: E402
from test_sched_preview import _Executor, _command  # noqa: E402
from test_sched_queued_cancel import _Facade  # noqa: E402

_JOB_HOST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Gui", "job_host.py")


def _waiting_text(sched):
    """`job_host.waiting_text` on *sched*, without the Qt imports of its module."""
    with open(_JOB_HOST, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    body = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "waiting_text"]
    names = {"tr": str, "_jobs_of": lambda _doc: sched.jobs(), "_plain": str, "_step_name": lambda c: c.command_id}
    exec(compile(ast.Module(body, []), _JOB_HOST, "exec"), names)  # noqa: S102 - our own source
    return lambda receipt: names["waiting_text"]("Doc", receipt)


class WaitingCommandTests(unittest.TestCase):
    def setUp(self):
        self.executor = _Executor()
        self.executor.capacity = 2
        self.sched = Scheduler(_Facade(), self.executor)
        self.text = _waiting_text(self.sched)

    def test_the_command_ahead_on_the_same_object_is_named(self):
        first = self.sched.submit(_command(obj="a"))
        second = self.sched.submit(_command(obj="a"))
        self.assertEqual((first.state, second.state), ("running", "queued"))
        self.assertIn("has been running for 0 s", self.text(second))
        self.assertIn(first.command_id, self.text(second))

    def test_nothing_is_said_for_a_running_command(self):
        first = self.sched.submit(_command(obj="a"))
        self.assertEqual(self.text(first), "")

    def test_it_runs_when_the_command_ahead_is_cancelled(self):
        first = self.sched.submit(_command(obj="a"))
        second = self.sched.submit(_command(obj="a"))
        first.cancel()
        self.assertEqual((second.state, self.text(second)), ("running", ""))


if __name__ == "__main__":
    unittest.main()
