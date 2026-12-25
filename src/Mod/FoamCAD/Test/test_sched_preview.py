# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P5 scheduler side of the preview lane: the "preview" task kind, with fakes (plain CPython, no FoamApp)."""
import json
import os
import sys
import types
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from foamcad.facade import Actor, Command, CommandResult, Source  # noqa: E402
from foamcad.facade import result_codec as rc  # noqa: E402
from foamcad.facade.envelope import ExecutionMode, LifecycleState  # noqa: E402
from foamcad.replica import task_preview  # noqa: E402
from foamcad.semantic.ids import new_revision_id  # noqa: E402
from foamcad.replica.messages import TaskReport, TaskRequest  # noqa: E402
from foamcad.sched import executors  # noqa: E402
from foamcad.sched.scheduler import ExecutorReport, Scheduler  # noqa: E402
from foamcad.sched.tasks import Priority  # noqa: E402


_REV = new_revision_id()


def _command(op="DIRECT.PULL.PLANAR", **params):
    return Command(command_id=op, actor=Actor.USER, source=Source.GUI, expected_revision=_REV,
                   idempotency_key="k-" + op + str(sorted(params.items())), params=params)


class _Journal:
    def find_by_idempotency(self, *_a):
        return None


class _Facade:
    """Records every way a command could change the master: the preview must use none of them."""

    def __init__(self):
        self.journal, self.head, self.document, self.scheduler = _Journal(), "r1", types.SimpleNamespace(Name="D"), None
        self.executed, self.adopted = [], []

    def execute(self, command):
        self.executed.append(command)

    def adopt_remote(self, *a, **k):
        self.adopted.append(a)

    def footprint(self, command):
        from foamcad.facade.footprint import Footprint
        return Footprint(whole_document=True, whole_write=True)


class _Executor:
    capacity = 2

    def __init__(self):
        self.started, self.cancelled, self.discarded = [], [], []

    def bind(self, scheduler):
        self.scheduler = scheduler

    def start(self, task, threads):
        self.started.append(task)

    def cancel(self, task):
        self.cancelled.append(task)

    def shutdown(self):
        pass

    def discard(self, *a):
        self.discarded.append(a)

    def settled(self, *a):
        self.discarded.append(a)


class _SlotExecutor(_Executor):
    """One worker that a preview holds until it reports (like a warmed preview slot)."""
    capacity = 1

    def __init__(self):
        super().__init__()
        self.held = False

    def can_start(self, task):
        return not self.held

    def start(self, task, threads):
        super().start(task, threads)
        self.held = True

    def cancel(self, task):
        super().cancel(task)
        self.held = False


def _done(scope=("Box",)):
    result = CommandResult(status=LifecycleState.PLANNED, command_id="DIRECT.PULL.PLANAR", message="Preview")
    return ExecutorReport("done", rc.encode_result(result), {"scope": list(scope) if scope else None}, False, None,
                          {"worker_s": 0.01})


class PreviewTaskTests(unittest.TestCase):
    def setUp(self):
        self.facade, self.executor = _Facade(), _Executor()
        self.sched = Scheduler(self.facade, self.executor)
        self.landed = []

    def then(self, result, scope):
        self.landed.append((result, scope))

    def preview(self, **params):
        return self.sched.submit_preview(_command(**params), then=self.then)

    def test_runs_as_a_preview_task_at_preview_priority_without_touching_the_master(self):
        receipt = self.preview(distance=5)
        (task,) = self.executor.started
        self.assertEqual((task.kind, task.priority), ("preview", Priority.PREVIEW))
        self.assertTrue(task.footprint is not None and not task.footprint.mutates)
        self.sched.on_report(task.task_id, _done())
        (result, scope), = self.landed
        self.assertEqual(result.status, LifecycleState.PLANNED)
        self.assertEqual(scope, ["Box"])
        self.assertEqual((receipt.state, receipt.outcome), ("done", "PLANNED"))
        # no execute, no adopt, no revision stamp, no history entry, no replica settle/discard
        self.assertEqual((self.facade.executed, self.facade.adopted, self.executor.discarded), ([], [], []))
        self.assertEqual(task.command.expected_revision, _REV)   # not re-stamped at dispatch
        self.assertEqual(self.sched.history, [])

    def test_a_preview_is_not_a_job(self):
        notified = []
        self.sched.listeners.append(lambda: notified.append(1))
        self.preview()
        self.assertEqual((self.sched.jobs(), self.sched.counts(), self.sched.idle(), self.sched.busy_objects()),
                         ([], (0, 0), True, set()))
        self.sched.on_report(self.executor.started[0].task_id, _done())
        self.assertEqual(notified, [])

    def test_a_preview_takes_a_worker_slot_and_goes_before_queued_commands(self):
        a, b = self.preview(distance=1), self.preview(distance=2)
        c = self.preview(distance=3)                      # capacity 2: the third waits
        self.assertEqual(len(self.executor.started), 2)
        self.sched.on_report(self.executor.started[0].task_id, _done())
        self.assertEqual(len(self.executor.started), 3)
        self.assertEqual((a.state, b.state, c.state), ("done", "running", "running"))

    def test_cancel_a_queued_preview_calls_then_with_none_and_never_starts_it(self):
        self.preview(distance=1)
        self.preview(distance=2)
        waiting = self.preview(distance=3)
        waiting.cancel()
        waiting.cancel()                                  # idempotent
        self.assertEqual(self.landed, [(None, None)])
        self.assertEqual((waiting.outcome, len(self.executor.started)), ("cancelled", 2))

    def test_cancel_a_running_preview_does_not_kill_the_worker_and_drops_its_answer(self):
        receipt = self.preview(distance=1)
        task = self.executor.started[0]
        receipt.cancel()
        receipt.cancel()
        self.assertEqual(self.landed, [(None, None)])
        self.assertEqual((receipt.outcome, self.executor.cancelled), ("cancelled", []))
        self.sched.on_report(task.task_id, _done())       # the late answer
        self.assertEqual(self.landed, [(None, None)])     # then() is not called twice, nothing is shown
        self.assertEqual(self.sched._running, [])

    def test_cancelling_a_long_running_preview_kills_its_worker(self):
        self.sched.preview_kill_after_s = 0.0             # "running longer than the threshold"
        receipt = self.preview(distance=1)
        task = self.executor.started[0]
        receipt.cancel()
        self.assertEqual((receipt.outcome, self.executor.cancelled), ("cancelled", [task]))
        self.assertEqual((self.landed, self.sched._running), ([(None, None)], []))
        self.preview(distance=2)                          # the slot is free again at once
        self.assertEqual(len(self.executor.started), 2)

    def test_a_waiting_preview_kills_an_abandoned_one_that_ran_long(self):
        one_slot = _SlotExecutor()
        sched = Scheduler(_Facade(), one_slot)
        first = sched.submit_preview(_command(distance=1), then=self.then)
        first.cancel()                                    # short so far: abandoned, still holding the worker
        self.assertEqual((one_slot.cancelled, sched.counts()), ([], (0, 0)))
        second = sched.submit_preview(_command(distance=2), then=self.then)
        self.assertEqual((second.state, len(one_slot.started)), ("queued", 1))   # waits for the busy worker
        sched.preview_kill_after_s = 0.0                  # now it has "run long"
        third = sched.submit_preview(_command(distance=3), then=self.then)
        self.assertEqual(one_slot.cancelled, [one_slot.started[0]])
        self.assertEqual(len(one_slot.started), 2)        # the older waiting preview took the freed worker
        self.assertEqual((second.state, third.state), ("running", "queued"))

    def test_the_abandoned_preview_keeps_its_slot_until_it_reports(self):
        first, second = self.preview(distance=1), self.preview(distance=2)
        first.cancel()
        third = self.preview(distance=3)
        self.assertEqual((third.state, len(self.executor.started)), ("queued", 2))
        self.sched.on_report(self.executor.started[0].task_id, _done())
        self.assertEqual((third.state, len(self.executor.started)), ("running", 3))
        self.assertEqual(second.state, "running")

    def test_a_failed_worker_gives_a_failed_result_not_silence(self):
        receipt = self.preview(distance=1)
        self.sched.on_report(self.executor.started[0].task_id, ExecutorReport("error", detail="boom"))
        (result, scope), = self.landed
        self.assertEqual((result.status, scope, receipt.outcome), (LifecycleState.FAILED, None, "failed"))
        self.assertIn("boom", result.message)

    def test_a_resync_answer_retries_the_preview(self):
        receipt = self.preview(distance=1)
        self.sched.on_report(self.executor.started[0].task_id, ExecutorReport("resync"))
        self.assertEqual(len(self.executor.started), 2)
        self.sched.on_report(self.executor.started[1].task_id, _done())
        self.assertEqual((receipt.outcome, len(self.landed)), ("PLANNED", 1))

    def test_closing_the_document_cancels_previews_without_calling_back(self):
        self.preview(distance=1)
        self.preview(distance=2)
        self.sched.document_closed()
        self.assertEqual(self.landed, [])

    def test_shutdown_with_a_preview_in_flight_is_clean(self):
        receipt = self.preview(distance=1)
        self.sched.shutdown()
        self.assertTrue(receipt.done)


class RequestTests(unittest.TestCase):
    def test_the_request_is_marked_preview_and_reserves_no_ids(self):
        reserved = []
        doc = types.SimpleNamespace(Name="D", reserveObjectIds=lambda n: reserved.append(n) or 99)
        facade = types.SimpleNamespace(document=doc)
        api = types.SimpleNamespace(doc_uuid=lambda d: "u")
        base = executors.ExecutorBase(api)
        base.scheduler = types.SimpleNamespace(facade=facade, _stamped=lambda task: task.command)
        original = executors.state_mirror.export_state
        executors.state_mirror.export_state = lambda f: {"head": "r1"}
        try:
            plan = types.SimpleNamespace(to_seq=7)
            preview = types.SimpleNamespace(kind="preview", task_id="t1", command=_command(distance=1))
            req = base.make_request(preview, plan, 4)
            self.assertEqual((req.body["task"], req.id_base, reserved), ("preview", 0, []))
            routed = types.SimpleNamespace(kind="routed", task_id="t2", command=_command(distance=1))
            req = base.make_request(routed, plan, 4)
            self.assertNotIn("task", req.body)
            self.assertEqual((req.id_base, reserved), (99, [executors.ID_BLOCK]))
        finally:
            executors.state_mirror.export_state = original
        json.dumps(req.body)    # the request body is plain JSON


class PoolSlotTests(unittest.TestCase):
    """PoolExecutor's slot choice for previews, on a fake pool (no processes)."""

    def executor(self, usable=("p0", "p1", "p2"), busy=()):
        from foamcad.sched.pool_executor import PoolExecutor
        ex = object.__new__(PoolExecutor)
        slots = {n: types.SimpleNamespace(ready=True, generation=1) for n in usable}
        ex.pool = types.SimpleNamespace(usable=lambda: list(usable), slots=slots)
        ex.busy, ex.preview_slots = {n: "t" for n in busy}, []
        return ex

    PREVIEW = types.SimpleNamespace(kind="preview")
    ROUTED = types.SimpleNamespace(kind="routed")

    def test_a_first_preview_takes_any_free_slot_and_later_ones_stay_on_it(self):
        ex = self.executor()
        self.assertEqual(ex._free_slot(self.PREVIEW), "p0")
        ex.preview_slots = ["p1"]
        self.assertEqual(ex._free_slot(self.PREVIEW), "p1")

    def test_a_preview_waits_for_its_warmed_slot_instead_of_snapshotting_another(self):
        ex = self.executor(busy=("p1",))
        ex.preview_slots = ["p1"]
        self.assertFalse(ex.can_start(self.PREVIEW))
        self.assertIsNone(ex._free_slot(self.PREVIEW))
        self.assertTrue(ex.can_start(self.ROUTED))      # compute tasks are not held back by it

    def test_a_dead_warmed_slot_is_replaced_by_a_fresh_one(self):
        ex = self.executor(usable=("p0", "p2"))
        ex.preview_slots = ["p1"]
        self.assertTrue(ex.can_start(self.PREVIEW))
        self.assertEqual(ex._free_slot(self.PREVIEW), "p0")


class _Api:
    def __init__(self, seq=7):
        self._seq, self.adopted = seq, []

    def doc_uuid(self, doc):
        return "u"

    def seq(self, doc):
        return self._seq

    def adopt_seq(self, doc, seq):
        self.adopted.append(seq)
        self._seq = seq


class WorkerSideTests(unittest.TestCase):
    def setUp(self):
        import foamcad.facade.preview as fp
        from foamcad.sched import state_mirror
        self.fp, self.sm = fp, state_mirror
        self.saved = (fp.geometry_preview, state_mirror.build_facade)
        self.calls = []
        state_mirror.build_facade = lambda state, doc, register=None: types.SimpleNamespace(document=doc)
        self.doc = types.SimpleNamespace(Name="Replica")
        from foamcad.facade.result_codec import encode_command
        self.req = TaskRequest("t1", "u", 7, {"task": "preview", "state": {}, "doc_name": "Master",
                                              "command": encode_command(_command(base="Master#Box.Face1"))})

    def tearDown(self):
        self.fp.geometry_preview, self.sm.build_facade = self.saved

    def fake_preview(self, mutate_seq=False, fail=False):
        def run(facade, command, **kw):
            self.calls.append((command, kw))
            if mutate_seq:
                self.api._seq += 1
            if fail:
                raise RuntimeError("no staged doc")
            return CommandResult(status=LifecycleState.PLANNED, command_id=command.command_id, message="Preview")
        self.fp.geometry_preview = run

    def test_geometry_preview_replaces_execute_and_the_report_has_no_change_set(self):
        self.api = _Api()
        self.fake_preview()
        report = task_preview.handle_task(self.api, self.doc, self.req)
        self.assertEqual((report.status, report.committed, report.changeset, report.base_seq), ("done", False, b"", 7))
        self.assertEqual(rc.decode_result(report.report["result"]).status, LifecycleState.PLANNED)
        command, _kw = self.calls[0]
        self.assertEqual(command.params["base"], "Replica#Box.Face1")   # parameters rebound onto the replica
        self.assertEqual(self.api.adopted, [])

    def test_a_preview_that_moved_the_seq_puts_it_back(self):
        self.api = _Api()
        self.fake_preview(mutate_seq=True)
        report = task_preview.handle_task(self.api, self.doc, self.req)
        self.assertEqual((report.status, self.api.seq(None), self.api.adopted), ("done", 7, [7]))

    def test_an_exception_is_an_error_report(self):
        self.api = _Api()
        self.fake_preview(fail=True)
        report = task_preview.handle_task(self.api, self.doc, self.req)
        self.assertEqual(report.status, "error")
        self.assertIn("no staged doc", report.report["error"])

    def test_task_worker_dispatches_the_preview_kind(self):
        from foamcad.sched.worker_facade import TaskWorker
        self.api = _Api()
        self.fake_preview()
        worker = TaskWorker(self.api, verify_digest=False)
        worker.replica.doc = self.doc
        report = worker.handle(self.req)
        self.assertEqual((report.status, worker.dirty, worker.tasks_run), ("done", False, 0))
        stale = TaskRequest("t2", "u", 6, self.req.body)
        self.assertEqual(worker.handle(stale).status, "resync")     # a replica not at base_seq is not previewed

    def test_the_preview_delay_hook_sleeps_only_when_set(self):
        """BUG-2454: FOAMCAD_PREVIEW_DELAY_S makes a worker preview slow for the live supersede check."""
        from foamcad.sched import worker_facade
        self.api = _Api()
        self.fake_preview()
        worker = worker_facade.TaskWorker(self.api, verify_digest=False)
        worker.replica.doc = self.doc
        slept, saved_sleep = [], worker_facade.time.sleep
        saved_env = os.environ.pop("FOAMCAD_PREVIEW_DELAY_S", None)
        worker_facade.time.sleep = slept.append
        try:
            self.assertEqual(worker.handle(self.req).status, "done")
            self.assertEqual(slept, [])                                 # unset: no delay
            os.environ["FOAMCAD_PREVIEW_DELAY_S"] = "8"
            self.assertEqual(worker.handle(self.req).status, "done")
            self.assertEqual(slept, [8.0])
        finally:
            worker_facade.time.sleep = saved_sleep
            os.environ.pop("FOAMCAD_PREVIEW_DELAY_S", None)
            if saved_env is not None:
                os.environ["FOAMCAD_PREVIEW_DELAY_S"] = saved_env


class PreviewOnlyCommandTests(unittest.TestCase):
    """BUG-4778: a PREVIEW_ONLY command that is measured on a copy runs in a worker, not on the window's thread."""

    def setUp(self):
        self.facade, self.executor = _Facade(), _Executor()
        self.sched = Scheduler(self.facade, self.executor)

    def preview(self, op="DOC.REIMPORT.STEP", **params):
        return replace(_command(op, **params), mode=ExecutionMode.PREVIEW_ONLY)

    def test_it_runs_in_a_worker_and_adopts_nothing(self):
        receipt = self.sched.submit(self.preview(target="Part", path="a.step"))
        self.assertFalse(receipt.done)
        self.assertEqual((len(self.executor.started), self.facade.executed), (1, []))
        result = CommandResult(status=LifecycleState.CANCELLED, command_id="DOC.REIMPORT.STEP", message="preview_only")
        self.sched.on_report(self.executor.started[0].task_id,
                             ExecutorReport("done", rc.encode_result(result), {}, False, None, {}))
        self.assertTrue(receipt.done)
        self.assertEqual(receipt.result.message, "preview_only")
        self.assertEqual(self.facade.adopted, [])               # no journal entry, no undo step
        self.assertEqual(len(self.executor.discarded), 1)       # its worker is free again (`settled`)

    def test_it_writes_nothing_and_waits_for_an_earlier_edit(self):
        self.sched.submit(_command("DIRECT.PULL.PLANAR", base="Box"))
        waiting = self.sched.submit(self.preview(target="Part"))
        self.assertEqual((len(self.executor.started), waiting.state), (1, "queued"))
        footprint = self.sched._queue[0].footprint
        self.assertFalse(footprint.mutates)

    def test_a_preview_the_facade_answers_at_once_stays_inline(self):
        self.assertEqual(self.sched.classify(self.preview("CAD.APPEARANCE.SET", target="Box")), "instant")


class ScopeTests(unittest.TestCase):
    def test_whole_document_tools_have_no_scope(self):
        self.assertIsNone(task_preview.compute_scope(types.SimpleNamespace(getObject=lambda n: None),
                                                     "CFD.ENCLOSURE.BOX", {"base": "Box"}))

    def test_through_all_and_unknown_names_have_no_scope(self):
        doc = types.SimpleNamespace(getObject=lambda n: object() if n == "Box" else None)
        self.assertIsNone(task_preview.compute_scope(doc, "DIRECT.PULL.PLANAR", {"base": "Box", "through_all": True}))
        self.assertIsNone(task_preview.compute_scope(doc, "DIRECT.PULL.PLANAR", {"distance": 3}))


if __name__ == "__main__":
    unittest.main()
