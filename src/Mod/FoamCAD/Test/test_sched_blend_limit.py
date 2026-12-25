# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4133: a routed or preview blend still running at its run limit is stopped (worker killed) and refused in plain
words; other commands and finished blends are left alone (plain CPython, fakes)."""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from foamcad.facade import Actor, Command, Quantity, Source  # noqa: E402
from foamcad.semantic.ids import new_revision_id  # noqa: E402
from foamcad.sched import scheduler as S  # noqa: E402
from foamcad.sched.scheduler import ExecutorReport, Scheduler  # noqa: E402

_REV = new_revision_id()


def _command(op, **params):
    return Command(command_id=op, actor=Actor.USER, source=Source.GUI, expected_revision=_REV,
                   idempotency_key="k-%s-%s" % (op, sorted(params.items())), params=params)


class _Journal:
    def find_by_idempotency(self, *_a):
        return None


class _Doc:
    Name = "D"

    def getObject(self, name):
        if name != "ShellSmall":
            return None
        return types.SimpleNamespace(Shape=types.SimpleNamespace(countElement=lambda kind: 10))


class _Facade:
    def __init__(self):
        self.journal, self.head, self.document, self.scheduler = _Journal(), "r1", _Doc(), None

    def footprint(self, command):
        from foamcad.facade.footprint import Footprint
        return Footprint(whole_document=True, whole_write=True)


class _Executor:
    capacity = 2

    def __init__(self):
        self.started, self.cancelled = [], []

    def bind(self, scheduler):
        self.scheduler = scheduler

    def start(self, task, threads):
        self.started.append(task)

    def cancel(self, task):
        self.cancelled.append(task)


class BlendRunLimitTest(unittest.TestCase):
    def setUp(self):
        self.deferred = []
        self.executor = _Executor()
        self.sched = Scheduler(_Facade(), self.executor, defer=lambda s, fn: self.deferred.append((s, fn)))

    def test_the_limit_grows_with_the_base(self):
        fillet = _command("CAD.FILLET", base="ShellSmall", edges=[8], radius=Quantity(0.05, "mm"))
        self.assertAlmostEqual(self.sched.run_limit_s(fillet), S.BLEND_LIMIT_BASE_S + 10 * S.BLEND_LIMIT_PER_FACE_S)
        self.assertIsNone(self.sched.run_limit_s(_command("CAD.BOOLEAN.CUT", base="ShellSmall", tool="X")))

    def test_a_blend_running_at_its_limit_is_stopped_and_refused(self):
        receipt = self.sched.submit(_command("CAD.FILLET", base="ShellSmall", edges=[8], radius=Quantity(0.05, "mm")))
        self.assertEqual(len(self.deferred), 1)
        seconds, fire = self.deferred[0]
        self.assertGreater(seconds, 0)
        fire()
        self.assertTrue(receipt.done)
        self.assertEqual(receipt.outcome, "failed")
        self.assertEqual(len(self.executor.cancelled), 1)  # its worker is killed
        text = receipt.result.message
        self.assertIn("fillet on 1 edge at 0.05 mm did not finish within 11 s", text)
        self.assertIn("nothing was changed", text)
        self.assertNotIn("CAD.", text)

    def test_a_blend_that_reported_is_left_alone(self):
        receipt = self.sched.submit(_command("CAD.FILLET", base="ShellSmall", edges=[8], radius=Quantity(1, "mm")))
        task = self.executor.started[0]
        self.sched.on_report(task.task_id, ExecutorReport(kind="error", detail="refused"))
        self.assertTrue(receipt.done)
        outcome = receipt.outcome
        self.deferred[0][1]()
        self.assertEqual((receipt.outcome, self.executor.cancelled), (outcome, []))

    def test_a_blend_preview_is_stopped_with_a_failed_result(self):
        seen = []
        self.sched.submit_preview(_command("CAD.FILLET", base="ShellSmall", edges=[8], radius="0.05 mm"),
                                  then=lambda result, scope: seen.append(result))
        self.deferred[0][1]()
        self.assertEqual(len(seen), 1)
        self.assertIn("did not finish within", seen[0].message)
        self.assertEqual(len(self.executor.cancelled), 1)

    def test_the_timer_stops_only_the_run_it_was_set_for(self):
        """BUG-4813: the limit of a first run ended the second one, which had only just started."""
        receipt = self.sched.submit(_command("CAD.FILLET", base="ShellSmall", edges=[8], radius=Quantity(1, "mm")))
        task = self.executor.started[0]
        self.sched.on_report(task.task_id, ExecutorReport(kind="resync"))
        self.assertEqual((len(self.executor.started), len(self.deferred)), (2, 2))   # it runs again with its own limit
        self.deferred[0][1]()
        self.assertFalse(receipt.done)
        self.assertEqual(self.executor.cancelled, [])
        self.deferred[1][1]()
        self.assertTrue(receipt.done)
        self.assertEqual(len(self.executor.cancelled), 1)

    def test_a_finished_blend_waiting_for_the_document_is_not_stopped(self):
        """BUG-4813: the worker has reported; its result waits for a busy document past the limit."""
        receipt = self.sched.submit(_command("CAD.FILLET", base="ShellSmall", edges=[8], radius=Quantity(1, "mm")))
        task = self.executor.started[0]
        self.sched._document_busy = lambda: True
        self.sched.on_report(task.task_id, ExecutorReport(kind="done"))
        self.assertEqual(self.sched._running, [task])
        self.deferred[0][1]()
        self.assertFalse(receipt.done)
        self.assertEqual(self.executor.cancelled, [])

    def test_a_fillet_the_rolling_ball_takes_gets_its_time_once(self):
        """BUG-5050: the propeller's root (OCCT refuses it, the ball needs 40 s) was stopped at 12 s."""
        from unittest import mock

        with mock.patch("foamcad.cad.rolling_fillet.time_limit_s", return_value=70.0) as asked:
            receipt = self.sched.submit(_command("CAD.FILLET", base="ShellSmall", edges=[8], radius=Quantity(0.6, "mm")))
            asked.assert_not_called()  # an ordinary fillet pays nothing for it
            self.deferred[0][1]()
            self.assertFalse(receipt.done)
            self.assertEqual(self.executor.cancelled, [])
            self.assertEqual(self.deferred[1][0], 70.0)
            self.deferred[1][1]()
        self.assertTrue(receipt.done)
        self.assertEqual((len(self.executor.cancelled), len(self.deferred)), (1, 2))
        self.assertIn("did not finish within 81 s", receipt.result.message)

    def test_other_commands_get_no_limit(self):
        self.sched.submit(_command("CAD.BOOLEAN.CUT", base="ShellSmall", tool="X"))
        self.assertEqual(self.deferred, [])


if __name__ == "__main__":
    unittest.main()
