# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2457: a worker report that arrives after the document closed never reaches code that reads the document.

Closing a document while a short preview runs cancels it as "abandoned" (left to finish, answer dropped): the task
stayed in `_running`, and the worker's late report went through `on_report` -> `_named_for_master`, which read
`facade.document.Name` of the deleted document ("ReferenceError: Cannot access attribute 'Name' of deleted
object", live on build 2). Plain CPython with fakes.
"""
import gc
import os
import sys
import types
import unittest
import weakref
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from foamcad.facade import Actor, Command, Source  # noqa: E402
from foamcad.semantic.ids import new_revision_id  # noqa: E402
from foamcad.sched import scheduler as scheduler_mod  # noqa: E402
from foamcad.sched.scheduler import ExecutorReport, Scheduler  # noqa: E402


class _Deleted:
    """A FoamApp document wrapper after closeDocument: every attribute read raises."""

    def __init__(self):
        self.closed = False

    @property
    def Name(self):  # noqa: N802 - FoamApp spelling
        if self.closed:
            raise ReferenceError("Cannot access attribute 'Name' of deleted object")
        return "D"


class _Journal:
    def find_by_idempotency(self, *_a):
        return None


class _Facade:
    def __init__(self):
        self.journal, self.head, self.document, self.scheduler = _Journal(), "r1", _Deleted(), None
        self.adopted = []

    def adopt_remote(self, *a, **k):
        self.adopted.append(a)

    def footprint(self, command):
        from foamcad.facade.footprint import Footprint
        return Footprint(object_names=("Box",), writes=("Box",))


class _Executor:
    capacity = 2

    def __init__(self):
        self.cancelled = []

    def bind(self, scheduler):
        self.scheduler = scheduler

    def start(self, task, threads):
        pass

    def cancel(self, task):
        self.cancelled.append(task)

    def shutdown(self):
        pass


def _command(op="DIRECT.PULL.PLANAR"):
    return Command(command_id=op, actor=Actor.USER, source=Source.GUI, expected_revision=new_revision_id(),
                   idempotency_key="k-" + op, params={})


def _late_report():
    return ExecutorReport(kind="done", result=None, outcome={"doc_name": "Replica"}, detail="in Replica")


class ClosedDocumentReport(unittest.TestCase):
    def setUp(self):
        self.facade, self.executor = _Facade(), _Executor()
        self.scheduler = Scheduler(self.facade, self.executor, instant=lambda _c: False)
        self.answers = []

    def _close(self):
        self.scheduler.document_closed()
        self.facade.document.closed = True

    def test_short_preview_running_at_close_leaves_running_and_its_report_is_dropped(self):
        receipt = self.scheduler.submit_preview(_command(), then=lambda *a: self.answers.append(a))
        task = self.scheduler._running[0]
        self._close()                                   # a short preview: cancel() abandons it
        self.assertEqual(self.scheduler._running, [])
        self.assertIn(task, self.executor.cancelled)
        self.scheduler.on_report(task.task_id, _late_report())   # must not read the deleted document
        self.assertTrue(receipt.done)

    def test_preview_abandoned_before_close_then_reporting_after_close(self):
        receipt = self.scheduler.submit_preview(_command(), then=lambda *a: self.answers.append(a))
        task = self.scheduler._running[0]
        receipt.cancel()                                # Esc: abandoned, kept running for its worker slot
        self.assertIn(task, self.scheduler._running)
        self._close()
        self.assertEqual(self.scheduler._running, [])
        self.scheduler.on_report(task.task_id, _late_report())

    def test_report_for_a_task_still_running_at_close_is_not_adopted(self):
        self.scheduler.submit(_command())
        task = self.scheduler._running[0]
        self.scheduler._closing = True                  # a report already queued when the close began
        self.facade.document.closed = True
        self.scheduler.on_report(task.task_id, _late_report())
        self.assertEqual(self.facade.adopted, [])

    def test_a_late_answer_does_not_keep_the_closed_history(self):
        """BUG-5052: a worker's answer queued for the GUI thread held the scheduler, and with it the session."""
        self.scheduler.submit(_command())
        task, scheduler = self.scheduler._running[0], self.scheduler
        queue = [lambda: scheduler.on_report(task.task_id, _late_report())]
        self._close()
        self.scheduler.shutdown()
        self.scheduler.shutdown()                       # a second time changes nothing
        history = weakref.ref(self.facade)
        self.facade = None
        gc.collect()
        self.assertIsNone(history(), "the queued answer keeps the closed document's session")
        queue[0]()


class AbandonedPreviewDeadline(unittest.TestCase):
    """An abandoned preview is reaped at `preview_kill_after_s` with no further submit or report (fake clock)."""

    def setUp(self):
        self.now = [100.0]
        fake = types.SimpleNamespace(monotonic=lambda: self.now[0], perf_counter=scheduler_mod.time.perf_counter)
        p = patch.object(scheduler_mod, "time", fake)
        p.start()
        self.addCleanup(p.stop)
        self.deferred = []      # (due time, fn)
        self.facade, self.executor = _Facade(), _Executor()
        self.executor.capacity = 1                      # one preview worker: an abandoned job blocks the next one
        self.scheduler = Scheduler(self.facade, self.executor, instant=lambda _c: False,
                                   defer=lambda s, fn: self.deferred.append((self.now[0] + s, fn)))
        self.answers = []

    def _advance(self, to):
        self.now[0] = 100.0 + to
        for due, fn in [d for d in self.deferred if d[0] <= self.now[0]]:
            self.deferred.remove((due, fn))
            fn()

    def _abandon_at(self, at):
        receipt = self.scheduler.submit_preview(_command(), then=lambda *a: self.answers.append(("A",) + a))
        task = self.scheduler._running[0]
        self._advance(at)
        receipt.cancel()
        self.assertTrue(task.extra.get("abandoned"))
        return task

    def test_abandoned_at_0_3_is_killed_at_1_0_and_frees_its_slot(self):
        task = self._abandon_at(0.3)
        self._advance(0.99)
        self.assertIn(task, self.scheduler._running)
        self._advance(1.0)
        self.assertEqual(self.scheduler._running, [])
        self.assertEqual(self.executor.cancelled, [task])

    def test_queued_preview_starts_at_the_deadline_and_the_late_report_changes_nothing(self):
        old = self._abandon_at(0.3)
        self.scheduler.submit_preview(_command("DIRECT.MOVE.FACE"), then=lambda *a: self.answers.append(("B",) + a))
        self.assertEqual(len(self.scheduler._queue), 1)  # the abandoned job holds the only worker
        self._advance(1.0)
        self.assertEqual(self.scheduler._queue, [])
        new = self.scheduler._running[0]
        self.assertIsNot(new, old)
        answers = list(self.answers)
        self.scheduler.on_report(old.task_id, _late_report())   # the reaped job reports at last
        self.assertEqual(self.scheduler._running, [new])
        self.assertEqual(self.answers, answers)

    def test_after_document_closed_the_deadline_delivers_nothing(self):
        old = self._abandon_at(0.3)
        self.scheduler.submit_preview(_command("DIRECT.MOVE.FACE"), then=lambda *a: self.answers.append(("B",) + a))
        answers = list(self.answers)
        self.scheduler.document_closed()
        self.facade.document.closed = True
        self._advance(1.0)
        self.scheduler.on_report(old.task_id, _late_report())
        self.assertEqual(self.scheduler._running, [])
        self.assertEqual(self.answers, answers)


if __name__ == "__main__":
    unittest.main()
