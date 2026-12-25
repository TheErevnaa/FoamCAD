# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2597: a worker result that arrives while the document is busy waits for it; the committed command survives.

Live on build 8: Cut then an immediate Paste on the pavilion. The job host warmer was writing worker copies of the
never-saved pavilion in slices (a save-copy session each, one after another), every adoption of the worker's CAD.DELETE was refused ("applyChangeSet: the document is busy"),
each refusal counted as a rebase and re-ran the worker, and after `max_rebases` the delete failed STALE: the original
body stayed next to the pasted copy and the Cut left no undo step. A busy document is not a model change: the result
is kept and offered again when the document is free, without a rebase. Fakes only; plain CPython.
"""
import os
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from foamcad.facade.footprint import Footprint  # noqa: E402
from foamcad.replica.errors import ChangeSetConflict  # noqa: E402
from foamcad.sched import scheduler as scheduler_mod  # noqa: E402
from foamcad.sched.scheduler import ExecutorReport, Scheduler  # noqa: E402
from test_sched_preview import _Executor, _Journal, _command  # noqa: E402


class _Document:
    Name = "D"

    def __init__(self):
        self.saving = False
        self.ApplyingChangeSet = self.Recomputing = self.Transacting = self.Restoring = False

    def isSavingCopy(self):  # noqa: N802 - FoamApp.Document's name
        return self.saving


class _Facade:
    """adopt_remote refuses exactly as Document::applyChangeSet does while the document is busy."""

    def __init__(self, document, check_busy=True):
        self.journal, self.head, self.document, self.scheduler = _Journal(), "r1", document, None
        self.check_busy = check_busy
        self.adopted = []

    def footprint(self, command):
        return Footprint(writes=frozenset({"Body"}))

    def adopt_remote(self, command, result, outcome, merge=None):
        if self.document.saving:
            raise ChangeSetConflict("applyChangeSet: the document is busy")
        self.adopted.append(command.command_id)
        return types.SimpleNamespace(status=types.SimpleNamespace(value="COMMITTED"), timings={})


def _done():
    return ExecutorReport(kind="done", result={}, outcome={"doc_name": "D"})


class BusyAdoptTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(scheduler_mod, "decode_result", lambda encoded: encoded)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.document = _Document()
        self.executor = _Executor()
        self.deferred = []
        self.facade = _Facade(self.document)
        self.sched = Scheduler(self.facade, self.executor,
                               defer=lambda seconds, fn: self.deferred.append((seconds, fn)))
        self.receipt = self.sched.submit(_command(op="CAD.DELETE", obj="Body"))
        self.task = self.executor.started[-1]

    def test_a_result_that_lands_during_a_save_copy_waits_and_then_commits(self):
        self.document.saving = True              # the Paste's sliced checkpoint is open
        self.sched.on_report(self.task.task_id, _done())
        self.assertEqual((self.receipt.state, self.facade.adopted, len(self.executor.started)),
                         ("running", [], 1), "kept, not adopted, not re-run")
        self.assertEqual(self.task.rebases, 0)
        self.deferred.pop()[1]()                 # still busy: it looks again later
        self.assertEqual((self.receipt.state, len(self.deferred)), ("running", 1))
        self.document.saving = False
        self.deferred.pop()[1]()
        self.assertEqual((self.receipt.outcome, self.facade.adopted), ("COMMITTED", ["CAD.DELETE"]))
        self.assertEqual((self.task.rebases, len(self.executor.started)), (0, 1), "one worker run, no rebase")

    def test_a_busy_refusal_from_apply_is_held_too(self):
        # the document turned busy between the check and the apply: the refusal itself is held, not rebased
        self.sched._document_busy = lambda: False
        self.document.saving = True
        self.sched.on_report(self.task.task_id, _done())
        self.assertEqual((self.receipt.state, self.task.rebases, len(self.deferred)), ("running", 0, 1))
        self.document.saving = False
        self.deferred.pop()[1]()
        self.assertEqual(self.receipt.outcome, "COMMITTED")

    def test_cancel_while_held_ends_it_and_the_late_look_does_nothing(self):
        self.document.saving = True
        self.sched.on_report(self.task.task_id, _done())
        self.receipt.cancel()
        self.assertEqual(self.receipt.outcome, "cancelled")
        self.document.saving = False
        self.deferred.pop()[1]()
        self.assertEqual(self.facade.adopted, [])

    def test_after_the_wait_limit_the_old_path_runs(self):
        self.sched.busy_wait_s = 0.0
        self.document.saving = True
        self.sched.on_report(self.task.task_id, _done())
        self.assertEqual(self.task.rebases, 1, "a document busy past the limit is rebased as before")

    def test_a_real_conflict_is_still_a_rebase(self):
        def conflict(*_a, **_k):
            raise ChangeSetConflict("applyChangeSet: Body was changed")
        self.facade.adopt_remote = conflict
        self.sched.on_report(self.task.task_id, _done())
        self.assertEqual((self.task.rebases, self.deferred), (1, []))

    def test_a_replica_copy_in_flight_yields_and_the_result_commits_at_once(self):
        # the warmer's priming snapshot is the open save-copy session: it is ended, the user's command goes first
        def yield_priming(reason):
            self.document.saving = False
            yielded.append(reason)
            return 1
        yielded = []
        self.executor.yield_priming = yield_priming
        self.document.saving = True
        self.sched.on_report(self.task.task_id, _done())
        self.assertEqual((self.receipt.outcome, self.facade.adopted, self.deferred), ("COMMITTED", ["CAD.DELETE"], []))
        self.assertEqual((len(yielded), self.task.rebases), (1, 0))

    def test_another_session_is_not_ended_and_the_result_waits(self):
        self.executor.yield_priming = lambda reason: 0      # no copy in flight: an autosave or a save holds it
        self.document.saving = True
        self.sched.on_report(self.task.task_id, _done())
        self.assertEqual((self.receipt.state, len(self.deferred)), ("running", 1))

    def test_without_an_owner_loop_nothing_is_held(self):
        sched = Scheduler(_Facade(self.document), _Executor(), defer=None)
        receipt = sched.submit(_command(op="CAD.DELETE", obj="Body"))
        task = sched.executor.started[-1]
        self.document.saving = True
        sched.on_report(task.task_id, _done())
        self.assertEqual((task.rebases, receipt.state), (1, "queued"))


class YieldPrimingTests(unittest.TestCase):
    """`PoolExecutor.yield_priming` ends the warmer's copy in flight without counting a failure."""

    def test_a_copy_in_flight_is_ended_its_file_removed_and_the_warmer_may_start_again(self):
        import tempfile
        from test_prime_preview import Later, executor
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        later = Later()
        ex = executor(tmp.name)
        self.assertEqual(ex.prime_slot(later), "sliced")
        later.queue.pop(0)()                                  # one slice written
        self.assertEqual(ex.yield_priming("a worker result is waiting"), 1)
        self.assertEqual((ex.priming, ex.master.api.aborted), ({}, ["a worker result is waiting"]))
        self.assertEqual(getattr(ex, "prime_failures", 0), 0, "a yielded copy is not a failure")
        later.run()                                           # the late slice does nothing
        self.assertEqual((ex.pool.sent, os.listdir(tmp.name)), ([], []))
        self.assertEqual(ex.prime_slot(later), "sliced", "the copy starts again later")
        self.assertEqual(ex.yield_priming("again"), 1)
        self.assertEqual(ex.yield_priming("nothing left"), 0)


class CheckpointYieldsTests(unittest.TestCase):
    """A recovery checkpoint ends the warmer's copy in flight before it opens its own save-copy session (r2349 on
    build 8: every pavilion checkpoint failed with "A save-copy session is already open for this document")."""

    def test_job_host_ends_the_copies_of_every_document(self):
        """BUG-4773: the core has one save-copy session for the program ("Another document has a save-copy session
        open"), so a copy of any document stands in the way; this test asked for the named document only before."""
        from _module_stubs import ModuleStubs
        stubs = ModuleStubs({})
        for name in ("FoamApp", "FoamGui"):
            if name not in sys.modules:
                stubs.stubs[name] = types.ModuleType(name)
        with stubs:
            from Gui import job_host
        ended = []
        executor = types.SimpleNamespace(yield_priming=lambda reason: ended.append(reason) or 1)
        entry = types.SimpleNamespace(scheduler=types.SimpleNamespace(executor=executor))
        with patch.object(job_host, "_HOST", [types.SimpleNamespace(entries={"Pav": entry})]):
            self.assertEqual(job_host.yield_priming("Pav", "a recovery checkpoint is starting"), 1)
            self.assertEqual(job_host.yield_priming("Other", "a save is starting"), 1)
        with patch.object(job_host, "_HOST", [None]):
            self.assertEqual(job_host.yield_priming("Pav", "x"), 0, "no job host yet: nothing to end")
        self.assertEqual(ended, ["a recovery checkpoint is starting", "a save is starting"])

    def test_the_sliced_checkpoint_asks_before_it_begins(self):
        from _module_stubs import ModuleStubs
        stubs = ModuleStubs({})
        for name in ("FoamApp", "FoamGui"):
            if name not in sys.modules:
                stubs.stubs[name] = types.ModuleType(name)
        order = []

        class _Store:
            def begin_sliced(self, document, on_done):
                order.append("begin")
                return object()
        with stubs:     # the stand-ins stay while autosave imports job_host at the call
            from Gui import autosave, job_host
            with patch.object(job_host, "yield_priming", lambda name, reason: order.append(("yield", name))), \
                    patch.object(autosave, "_single_shot", lambda ms, fn: None), \
                    patch.object(autosave, "_slice_gap_ms", lambda: 25), \
                    patch.object(autosave, "_JOB", [None]), patch.object(autosave, "_TRACKER", [None]):
                autosave._begin_sliced(_Store(), object(), "Pav", lambda *a: None)
        self.assertEqual(order, [("yield", "Pav"), "begin"])


if __name__ == "__main__":
    unittest.main()
