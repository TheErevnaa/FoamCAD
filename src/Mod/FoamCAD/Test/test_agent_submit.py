# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P3 L5: an agent request runs through ``facade.submit`` receipts when a scheduler is attached.

A fake facade hands out real `Receipt`s that a test finishes by hand, so the session logic (PENDING and
job_status over a receipt, cancel, wait=false, inline flag, the workflow step runner) is tested without a
worker process. The legacy ``offload_submitter`` path stays covered by ``test_async_mcp``.
"""
import os
import queue
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.agent.errors import CadApiError  # noqa: E402
from foamcad.agent.job import JobError, scheduled_step_runner  # noqa: E402
from foamcad.agent.protocol import ApiRequest  # noqa: E402
from foamcad.agent.session import SessionService  # noqa: E402
from foamcad.sched import tasks  # noqa: E402

CUT = "CAD.BOOLEAN.CUT"


def result(created=("Cut",)):
    return SimpleNamespace(status=SimpleNamespace(value="COMMITTED"), succeeded=True, message="ok", warnings=[],
                           created=[SimpleNamespace(identifier=c, kind="solid") for c in created],
                           modified=[], deleted=[])


class Owner:
    """A stand-in for the Qt GUI thread."""

    def __init__(self):
        self.jobs = queue.Queue()
        self.thread = threading.Thread(target=self._loop, daemon=True, name="fake-gui")
        self.thread.start()

    def _loop(self):
        while True:
            fn, box, done = self.jobs.get()
            if fn is None:
                return
            try:
                box.append(fn())
            except BaseException as exc:  # noqa: BLE001
                box.append(exc)
            done.set()

    def call(self, fn):
        box, done = [], threading.Event()
        self.jobs.put((fn, box, done))
        done.wait()
        if isinstance(box[0], BaseException):
            raise box[0]
        return box[0]

    def stop(self):
        self.jobs.put((None, None, None))


class Facade:
    """submit() queues a Receipt the test finishes; `instant` finishes it inside submit."""

    def __init__(self, owner):
        self.owner = owner
        self.head = "r0"
        self.document = SimpleNamespace(Name="Doc")
        self.scheduler = object()
        self.submitted = []
        self.executed = []
        self.instant = False

    def execute(self, command):
        self.executed.append(command)
        self.head = f"r{int(self.head[1:]) + 1}"
        return result()

    def submit(self, command, then=None, **options):
        assert threading.current_thread() is self.owner.thread, "submit belongs on the owner thread"
        receipt = tasks.Receipt(command)
        receipt.cancel_hook = lambda r: r._finish(tasks.CANCELLED, None, "cancelled while running")
        self.submitted.append(receipt)
        if self.instant:
            self._commit(receipt)
        return receipt

    def _commit(self, receipt):
        self.head = f"r{int(self.head[1:]) + 1}"
        receipt._finish(tasks.COMMITTED, result(), "")

    def finish(self, receipt):
        self.owner.call(lambda: self._commit(receipt))


def request(request_id="req-1", op=CUT, mode="execute", expected="r0"):
    return ApiRequest(operation_id=op, params={"base": "A"}, expected_revision=expected,
                      request_id=request_id, mode=mode)


class Harness(unittest.TestCase):
    def setUp(self):
        self.owner = Owner()
        self.addCleanup(self.owner.stop)
        self.facade = Facade(self.owner)
        self.service = SessionService(self.facade, owner_mode="headless")
        self.addCleanup(self.service.close)
        self.service.set_owner_dispatcher(self.owner.call)

    def in_thread(self, fn):
        box, done = [], threading.Event()

        def run():
            box.append(fn())
            done.set()
        threading.Thread(target=run, daemon=True).start()
        return box, done

    def wait_submitted(self, n=1):
        end = time.monotonic() + 5
        while len(self.facade.submitted) < n and time.monotonic() < end:
            time.sleep(0.005)
        self.assertGreaterEqual(len(self.facade.submitted), n)
        return self.facade.submitted[n - 1]


class SubmitPathTests(Harness):
    def test_wait_true_blocks_the_caller_not_the_owner_until_the_receipt_commits(self):
        box, done = self.in_thread(lambda: self.service.execute_command(request()))
        receipt = self.wait_submitted()
        self.assertFalse(done.wait(0.15))
        self.assertEqual(self.owner.call(lambda: threading.current_thread().name), "fake-gui")
        self.assertEqual(self.facade.executed, [], "the command must not also run through execute")
        self.facade.finish(receipt)
        self.assertTrue(done.wait(5))
        self.assertEqual((box[0].status, box[0].ok, box[0].after_revision), ("COMMITTED", True, "r1"))
        self.assertEqual(self.service.status()["busy"], False)

    def test_wait_false_gives_pending_then_status_follows_the_receipt(self):
        pending = self.service.execute_command(request(), wait=False)
        self.assertEqual((pending.status, pending.ok), ("PENDING", True))
        receipt = self.wait_submitted()
        job_id = pending.artifacts[0]["payload"]["job_id"]
        self.assertEqual(job_id, receipt.task_id)
        running = self.service.job_status(job_id=job_id)
        self.assertEqual((running["job"]["state"], running["finalized"]), ("queued", False))
        self.facade.finish(receipt)
        end = time.monotonic() + 5
        while not self.service.job_status(job_id=job_id)["finalized"] and time.monotonic() < end:
            time.sleep(0.01)
        done = self.service.job_status(job_id=job_id)
        self.assertEqual((done["job"]["state"], done["job"]["outcome"]), ("finished", "committed"))
        self.assertEqual(done["response"]["status"], "COMMITTED")

    def test_wait_true_on_the_owner_thread_answers_pending_instead_of_blocking_it(self):
        # BUG-3528: the receipt finishes on the owner thread, so a wait there would never end.
        call = self.owner.call
        self.service.set_owner_dispatcher(
            lambda fn: fn() if threading.current_thread() is self.owner.thread else call(fn))
        pending = call(lambda: self.service.execute_command(request()))
        self.assertEqual((pending.status, pending.ok), ("PENDING", True))
        receipt = self.wait_submitted()
        job_id = pending.artifacts[0]["payload"]["job_id"]
        self.facade.finish(receipt)
        end = time.monotonic() + 5
        while not self.service.job_status(job_id=job_id)["finalized"] and time.monotonic() < end:
            time.sleep(0.01)
        self.assertEqual(self.service.job_status(job_id=job_id)["response"]["status"], "COMMITTED")

    def test_cancel_job_cancels_the_receipt_and_the_caller_gets_cancelled(self):
        box, done = self.in_thread(lambda: self.service.execute_command(request()))
        receipt = self.wait_submitted()
        answer = self.service.cancel_job(job_id=receipt.task_id)
        self.assertEqual((answer["cancel_requested"], answer["outcome"]), (True, "cancelled"))
        self.assertTrue(done.wait(5))
        self.assertEqual((box[0].status, box[0].ok), ("CANCELLED", False))
        self.assertEqual(box[0].errors[0]["code"], "CANCELLATION_COMPLETE")
        self.assertEqual(box[0].after_revision, "r0")

    def test_instant_op_completes_without_a_job(self):
        self.facade.instant = True
        response = self.service.execute_command(request())
        self.assertEqual((response.status, response.after_revision), ("COMMITTED", "r1"))
        self.assertEqual(self.service.job_status()["jobs"], [])

    def test_a_second_request_while_busy_is_refused(self):
        _box, _done = self.in_thread(lambda: self.service.execute_command(request()))
        receipt = self.wait_submitted()
        with self.assertRaises(CadApiError):
            self.service.execute_command(request("req-2"))
        self.facade.finish(receipt)

    def test_inline_flag_runs_the_command_through_execute(self):
        with mock.patch.dict(os.environ, {"FOAMCAD_EXECUTION": "inline"}):
            response = self.service.execute_command(request())
        self.assertEqual((response.status, len(self.facade.executed), len(self.facade.submitted)),
                         ("COMMITTED", 1, 0))

    def test_no_scheduler_runs_the_command_through_execute(self):
        self.facade.scheduler = None
        response = self.service.execute_command(request())
        self.assertEqual((response.status, len(self.facade.executed), len(self.facade.submitted)),
                         ("COMMITTED", 1, 0))


class StepRunnerTests(Harness):
    def _command(self):
        from foamcad.facade.envelope import Actor, Command, ExecutionMode, Source
        return Command(command_id=CUT, actor=Actor.AGENT, source=Source.API, expected_revision="r0",
                       idempotency_key="k", params={}, mode=ExecutionMode.EXECUTE)

    def test_runner_submits_on_the_owner_and_waits_on_its_own_thread(self):
        runner = scheduled_step_runner(self.facade, self.owner.call, timeout=5)
        box, done = self.in_thread(lambda: runner(self._command()))
        receipt = self.wait_submitted()
        self.assertFalse(done.wait(0.1))
        self.facade.finish(receipt)
        self.assertTrue(done.wait(5))
        self.assertEqual(box[0].status.value, "COMMITTED")
        self.assertEqual(self.facade.executed, [])

    def test_runner_falls_back_to_execute_without_a_scheduler(self):
        runner = scheduled_step_runner(self.facade, self.owner.call)
        self.facade.scheduler = None
        self.assertEqual(runner(self._command()).status.value, "COMMITTED")
        self.assertEqual((len(self.facade.executed), len(self.facade.submitted)), (1, 0))

    def test_runner_falls_back_to_execute_inline(self):
        runner = scheduled_step_runner(self.facade, self.owner.call)
        with mock.patch.dict(os.environ, {"FOAMCAD_EXECUTION": "inline"}):
            runner(self._command())
        self.assertEqual((len(self.facade.executed), len(self.facade.submitted)), (1, 0))

    def test_runner_timeout_cancels_and_raises(self):
        runner = scheduled_step_runner(self.facade, self.owner.call, timeout=0.05)
        with self.assertRaises(JobError):
            runner(self._command())
        self.assertEqual(self.facade.submitted[0].outcome, "cancelled")


if __name__ == "__main__":
    unittest.main()
