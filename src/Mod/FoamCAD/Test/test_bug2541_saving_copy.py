# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2541: a routed task submitted while the document has a save-copy session open waits in the queue (its start
would export a change set, which the document refuses then) and starts once the session has closed; it is never
finished CRASHED. Fakes only; plain CPython."""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from foamcad.facade.footprint import Footprint  # noqa: E402
from foamcad.sched.scheduler import Scheduler  # noqa: E402
from test_sched_preview import _Executor, _Journal, _command  # noqa: E402


class _Document:
    Name = "D"

    def __init__(self):
        self.saving = False

    def isSavingCopy(self):  # noqa: N802 - FoamApp.Document's name
        return self.saving


class _ExportingExecutor(_Executor):
    """start() exports from the document as PoolExecutor does, and fails the same way during a save copy."""

    def __init__(self, document):
        super().__init__()
        self.document = document

    def start(self, task, threads):
        if self.document.saving:
            raise RuntimeError("exportChangeSet: the document is being saved or written")
        super().start(task, threads)


class _Facade:
    def __init__(self, document):
        self.journal, self.head, self.document, self.scheduler = _Journal(), "r1", document, None

    def footprint(self, command):
        return Footprint(writes=frozenset({command.params["obj"]}))


class SavingCopyTests(unittest.TestCase):
    def test_a_task_waits_out_a_save_copy_session_and_then_starts(self):
        document = _Document()
        executor = _ExportingExecutor(document)
        deferred = []
        sched = Scheduler(_Facade(document), executor, defer=lambda seconds, fn: deferred.append(fn))
        document.saving = True
        receipt = sched.submit(_command(op="CAD.MEASURE", obj="A"))
        self.assertEqual((receipt.state, receipt.outcome, executor.started), ("queued", None, []))
        self.assertEqual(len(deferred), 1, "one re-admit is scheduled, not one per look")
        deferred.pop()()                      # the session is still open: it looks again later
        self.assertEqual((receipt.state, len(deferred)), ("queued", 1))
        document.saving = False
        deferred.pop()()
        self.assertEqual((receipt.state, len(executor.started)), ("running", 1))
        self.assertIsNone(receipt.outcome)

    def test_a_waiting_task_hurries_the_workers_copy(self):
        """BUG-4773: the open session was the warmer's copy, held for the display, and the command waited a minute."""
        document = _Document()
        executor = _ExportingExecutor(document)
        hurried = []
        executor.hurry_priming = lambda task: bool(hurried.append(task.command.command_id))
        sched = Scheduler(_Facade(document), executor, defer=lambda seconds, fn: None)
        document.saving = True
        receipt = sched.submit(_command(op="CAD.MEASURE", obj="A"))
        self.assertEqual((receipt.state, hurried), ("queued", ["CAD.MEASURE"]))

    def test_no_session_starts_at_once(self):
        document = _Document()
        executor = _ExportingExecutor(document)
        sched = Scheduler(_Facade(document), executor, defer=lambda seconds, fn: None)
        receipt = sched.submit(_command(op="CAD.MEASURE", obj="A"))
        self.assertEqual((receipt.state, len(executor.started)), ("running", 1))



class _ApplyingExecutor(_Executor):
    """BUG-4512: start() is refused although no save-copy session is open (the document is applying a change set:
    `exportChangeSet` refuses that too), `refusals` times, then starts; or fails with another error."""

    def __init__(self, refusals, error="exportChangeSet: the document is being saved or written"):
        super().__init__()
        self.refusals, self.error, self.tries = refusals, error, 0

    def start(self, task, threads):
        self.tries += 1
        if self.refusals:
            self.refusals -= 1
            raise RuntimeError(self.error)
        super().start(task, threads)


class WritingAtStartTests(unittest.TestCase):
    """BUG-4512: Cut's CAD.DELETE finished CRASHED ("could not start the worker task: ... being saved or written")
    when its start found the document writing, so the delete was lost; it now waits and starts once."""

    def _scheduler(self, executor):
        deferred = []
        sched = Scheduler(_Facade(_Document()), executor, defer=lambda seconds, fn: deferred.append(fn))
        return sched, deferred

    def test_a_start_refused_while_writing_waits_and_then_starts_once(self):
        executor = _ApplyingExecutor(refusals=1)
        sched, deferred = self._scheduler(executor)
        receipt = sched.submit(_command(op="CAD.DELETE", obj="A"))
        self.assertEqual((receipt.state, receipt.outcome, executor.started), ("queued", None, []))
        self.assertEqual(len(deferred), 1, "one look-again is scheduled")
        other = sched.submit(_command(op="CAD.MEASURE", obj="B"))   # an admit before the look-again: still waits
        self.assertEqual((receipt.state, other.state, executor.tries), ("queued", "running", 2))
        executor.refusals = 1
        deferred.pop()()                      # still writing: it looks again later
        self.assertEqual((receipt.state, len(deferred), executor.tries), ("queued", 1, 3))
        deferred.pop()()
        self.assertEqual((receipt.state, receipt.outcome), ("running", None))
        self.assertEqual([t.command.command_id for t in executor.started], ["CAD.MEASURE", "CAD.DELETE"])
        self.assertEqual(deferred, [], "nothing left to look at")

    def test_another_start_error_still_crashes(self):
        executor = _ApplyingExecutor(refusals=1, error="no worker")
        sched, deferred = self._scheduler(executor)
        receipt = sched.submit(_command(op="CAD.DELETE", obj="A"))
        self.assertEqual(receipt.state, "done")
        self.assertIn("no worker", receipt.detail)
        self.assertEqual(deferred, [])

    def test_still_writing_after_busy_wait_crashes(self):
        executor = _ApplyingExecutor(refusals=5)
        sched, deferred = self._scheduler(executor)
        sched.busy_wait_s = 0.0
        receipt = sched.submit(_command(op="CAD.DELETE", obj="A"))
        self.assertEqual((receipt.state, str(receipt.outcome).lower()), ("done", "crashed"))


class _DispatchingExecutor(_Executor):
    """BUG-4512 (lane D run 7): start() takes the slot and returns (the asynchronous dispatch of
    `PoolExecutor.start`); its sync then fails in `_dispatch_done`, which reports it to the scheduler."""

    def start(self, task, threads):
        self.started.append(task)


class WritingAtDispatchTests(unittest.TestCase):
    """BUG-4512 (lane D run 7): R31 part A lost 1 delete in 10 on ERE-3: CAD.DELETE's start took the asynchronous
    dispatch, whose sync after the export found the document writing; `_dispatch_done` reported it crashed, so the
    refused-start wait never saw it and the Paste ran after a delete that never happened."""

    REFUSED = "could not start the worker task: RuntimeError: exportChangeSet: the document is being saved or written"

    def _run(self, detail, busy_wait_s=120.0):
        from foamcad.sched.scheduler import ExecutorReport
        executor = _DispatchingExecutor()
        deferred = []
        sched = Scheduler(_Facade(_Document()), executor, defer=lambda seconds, fn: deferred.append(fn))
        sched.busy_wait_s = busy_wait_s
        receipt = sched.submit(_command(op="CAD.DELETE", obj="A"))
        task = executor.started[0]
        sched.on_report(task.task_id, ExecutorReport("crashed", detail=detail, worker="p0"))
        return sched, executor, deferred, receipt

    def test_a_dispatch_sync_refused_while_writing_waits_and_starts_again(self):
        _sched, executor, deferred, receipt = self._run(self.REFUSED)
        self.assertEqual((receipt.state, receipt.outcome), ("queued", None))
        self.assertEqual(len(deferred), 1)
        deferred.pop()()
        self.assertEqual((receipt.state, len(executor.started)), ("running", 2))

    def test_another_dispatch_failure_still_crashes(self):
        _sched, _executor, deferred, receipt = self._run("could not start the worker task: OSError: spool full")
        self.assertEqual((receipt.state, str(receipt.outcome).lower()), ("done", "crashed"))
        self.assertEqual(deferred, [])

    def test_a_worker_crash_quoting_the_refusal_is_not_waited(self):
        _sched, _executor, deferred, receipt = self._run("worker died: exportChangeSet: the document is being saved "
                                                         "or written")
        self.assertEqual((receipt.state, str(receipt.outcome).lower()), ("done", "crashed"))

    def test_still_writing_after_busy_wait_crashes(self):
        _sched, _executor, _deferred, receipt = self._run(self.REFUSED, busy_wait_s=0.0)
        self.assertEqual((receipt.state, str(receipt.outcome).lower()), ("done", "crashed"))

    def test_the_executor_reports_with_the_scheduler_prefix(self):
        from foamcad.sched import pool_executor, scheduler
        self.assertIs(pool_executor.START_FAILED, scheduler.START_FAILED)
        self.assertTrue(self.REFUSED.startswith(scheduler.START_FAILED))


if __name__ == "__main__":
    unittest.main()
