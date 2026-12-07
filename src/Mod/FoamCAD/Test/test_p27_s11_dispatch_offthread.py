# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 step 11 lane A run 13: BUG-3282, a task dispatch writes its sync's change set off the GUI thread.

About 1 rep in 5 of the pavilion cut/paste probe had a ~1.2 s GUI turn 150 ms after the Paste landed: the paste's
recompute (DOC.RECOMPUTE) was dispatched, and `PoolExecutor.start` -> `_sync_slot` -> `ReplicaMaster.plan_sync`
exported the delta (the new 2172-face shape's BREP and the deflate) on the GUI thread. BUG-3299 had moved that
export to a C++ thread for the warmer only. Now `start` plans with `begin_plan`: the slot is busy with the task, and
the plan and then the request go out when the export lands (`_dispatch_done`). Plain CPython on the BUG-3299 fakes.
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.replica import ReplicaMaster  # noqa: E402
from foamcad.sched.pool_executor import PoolExecutor  # noqa: E402
from replica_fakes import FakeDoc  # noqa: E402
from test_w7x30_offload_export import AsyncApi, _Pool, _edit  # noqa: E402


class _KillPool(_Pool):
    def __init__(self, names):
        super().__init__(names)
        self.killed = []

    def kill(self, name):
        self.killed.append(name)


def _task(task_id="t1", kind="routed"):
    return types.SimpleNamespace(task_id=task_id, kind=kind, command=types.SimpleNamespace(command_id="DOC.RECOMPUTE"))


class DispatchOffThreadTests(unittest.TestCase):
    def setUp(self):
        self.api = AsyncApi()
        self.doc = FakeDoc()
        _edit(self.doc, 10, seed=3)
        ex = PoolExecutor.__new__(PoolExecutor)
        ex.pool = _KillPool(("p0",))
        ex.busy, ex.preview_slots, ex.claimed, ex.priming, ex.deferred = {}, [], {}, {}, {}
        ex.seen, ex.file_synced, ex.sync_log, ex.verify, ex.killed = {"p0": 1}, set(), [], False, []
        ex.master = ReplicaMaster(self.doc, self.api, verify=False)
        ex.master.attach_nowait("p0")
        ex.master.replicas["p0"].acked_seq = self.doc.seq            # p0 holds a copy at this revision
        self.waiting, self.reports, self.admits = [], [], []
        ex.off_thread = lambda work, then: self.waiting.append((work, then))
        ex.scheduler = types.SimpleNamespace(post=lambda fn: self.admits.append(fn), _admit=lambda: None,
                                             on_report=lambda tid, report: self.reports.append((tid, report)))
        ex.make_request = lambda task, plan, threads: ("request", task.task_id, plan.to_seq)
        self.ex = ex

    def _land(self, done=True):
        if done:
            self.api.release_all()
        for work, then in self.waiting:
            then(work() if done else False)
        self.waiting.clear()

    def kinds(self):
        return [m[0] if isinstance(m, tuple) else type(m).__name__ for _n, m in self.ex.pool.sent]

    def test_the_delta_and_then_the_request_go_out_when_the_export_lands(self):
        _edit(self.doc, 3)                                              # the Paste
        task = _task()
        self.ex.start(task, 1)
        self.assertEqual(self.ex.pool.sent, [])                         # nothing written on the dispatch turn
        self.assertEqual(len(self.api.jobs), 1)
        self.assertEqual(self.ex.busy, {"p0": "t1"})                    # the slot is the task's meanwhile
        self.assertEqual(task.handle, "p0")
        self._land()
        self.assertEqual(self.kinds(), ["ChangeSetMsg", "request"])
        self.assertEqual(self.ex.pool.sent[-1][1], ("request", "t1", self.doc.seq))
        self.assertEqual(self.ex.master.replicas["p0"].acked_seq, self.doc.seq)
        self.assertEqual(self.ex.dispatching, {})

    def test_a_current_replica_gets_the_request_at_once(self):
        task = _task()
        self.ex.start(task, 1)
        self.assertEqual(self.kinds(), ["request"])
        self.assertEqual((self.api.jobs, self.waiting), ([], []))

    def test_a_task_cancelled_while_its_sync_is_written_frees_the_slot_without_a_kill(self):
        _edit(self.doc, 3)
        task = _task()
        self.ex.start(task, 1)
        self.ex.cancel(task)
        self.assertEqual((self.ex.busy, self.ex.pool.killed, self.ex.dispatching), ({}, [], {}))
        self.assertTrue(self.admits)                                    # a waiting task can take the worker
        self._land()
        self.assertEqual(self.ex.pool.sent, [])                         # nothing goes out for it
        self.assertIsNotNone(self.ex.master._export_memo)               # the export is kept for the next sync

    def test_an_export_given_up_syncs_as_before_and_the_request_follows(self):
        _edit(self.doc, 3)
        self.ex.start(_task(), 1)
        self._land(done=False)
        self.assertTrue(self.api.jobs[0].discarded)
        self.assertEqual(self.kinds(), ["ChangeSetMsg", "request"])     # the synchronous `_sync_slot` path
        self.assertEqual(self.ex.master.replicas["p0"].acked_seq, self.doc.seq)

    def test_a_worker_replaced_meanwhile_is_synced_again_not_sent_the_stale_delta(self):
        _edit(self.doc, 3)
        self.ex.start(_task(), 1)
        self.ex.master.replicas["p0"].acked_seq = None                 # a resync answer came in meanwhile
        sent = []
        self.ex._sync_slot = lambda name, allow_snapshot=True: sent.append(name) or types.SimpleNamespace(to_seq=9)
        self._land()
        self.assertEqual(sent, ["p0"])
        self.assertEqual(self.kinds(), ["request"])

    def test_a_dispatch_that_fails_after_the_export_is_a_crashed_task(self):
        _edit(self.doc, 3)
        self.ex.start(_task(), 1)

        def refuse(task, plan, threads):
            raise OSError("spool full")
        self.ex.make_request = refuse
        self._land()
        (tid, report), = self.reports
        self.assertEqual((tid, report.kind, report.retriable), ("t1", "crashed", False))
        self.assertIn("spool full", report.detail)
        self.assertEqual(self.ex.busy, {})

    def test_a_deferred_settle_is_still_synced_on_dispatch(self):
        """A merge's deferred settle keeps the synchronous path (its own export is the warmer's `begin_settle`)."""
        from foamcad.replica import messages
        base = self.doc.seq
        result = messages.TaskResult.make(base, b"{}", 0, 0)
        _edit(self.doc, 3)
        self.ex.deferred["p0"] = (result, base + 1, self.doc.seq)
        self.ex.master.replicas["p0"].acked_seq = None
        self.ex.start(_task(), 1)
        self.assertEqual(self.waiting, [])
        self.assertEqual(self.kinds()[-1], "request")

    def test_a_sync_refused_while_writing_reaches_the_scheduler_as_a_start_failure_and_is_waited_out(self):
        """BUG-4512 (lane D run 7), the race forced: the export was given up, and the synchronous sync that follows
        found the document writing (a landing being applied). The report carries the start-failure prefix, the slot
        is free, and a real scheduler queues the task again instead of finishing it CRASHED (Cut's delete lost)."""
        from foamcad.sched.scheduler import START_FAILED, Scheduler
        from test_bug2541_saving_copy import _DispatchingExecutor, _Document, _Facade
        from test_sched_preview import _command

        def writing(name, allow_snapshot=True):
            raise RuntimeError("exportChangeSet: the document is being saved or written")
        _edit(self.doc, 3)
        self.ex.start(_task(), 1)
        self.ex._sync_slot = writing
        self._land(done=False)
        (tid, report), = self.reports
        self.assertEqual((report.kind, report.retriable), ("crashed", False))
        self.assertTrue(report.detail.startswith(START_FAILED + "RuntimeError: exportChangeSet: the document is being"))
        self.assertEqual(self.ex.busy, {})

        executor, deferred = _DispatchingExecutor(), []
        started = executor.started
        sched = Scheduler(_Facade(_Document()), executor, defer=lambda seconds, fn: deferred.append(fn))
        receipt = sched.submit(_command(op="CAD.DELETE", obj="A"))
        sched.on_report(started[0].task_id, report)
        self.assertEqual((receipt.state, receipt.outcome), ("queued", None))
        deferred.pop()()
        self.assertEqual((receipt.state, len(started)), ("running", 2))


if __name__ == "__main__":
    unittest.main()
