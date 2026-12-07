# SPDX-License-Identifier: LGPL-2.1-or-later
"""Milestone C: an offloaded operation run by an agent (MCP / session pipe) does not hold the GUI thread.

A fake submitter stands in for the GUI host's `offload_submitter`, so the session logic -- the wait
off the owner thread, wait=false and its status, cancel, stale / crash mapping, the receipt journal and
an idempotent retry after the client dropped -- is tested without a worker process. The real worker
path is covered by `async_mcp_gui_check.py` through `Distribution/gui_evidence.py`.
"""
import json
import os
import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.agent.errors import CadApiError  # noqa: E402
from foamcad.agent.protocol import ApiRequest  # noqa: E402
from foamcad.agent.session import SessionService  # noqa: E402
from foamcad.offload.states import JobOutcome, JobRecord, JobState  # noqa: E402

CUT = "CAD.BOOLEAN.CUT"


class Facade:
    def __init__(self):
        self.head = "r0"
        self.document = SimpleNamespace(Name="Doc")
        self.executed = []

    def result(self, created=("Cut",)):
        return SimpleNamespace(status=SimpleNamespace(value="COMMITTED"), succeeded=True, message="ok",
                               warnings=[], created=[SimpleNamespace(identifier=c, kind="solid") for c in created],
                               modified=[], deleted=[])

    def commit(self):
        self.head = f"r{int(self.head[1:]) + 1}"

    def execute(self, command):
        self.executed.append(command)
        self.commit()
        return self.result()


class Recorder:
    def __init__(self):
        self.calls = []

    def before(self, revision):
        self.calls.append(("before", revision))

    def record(self, operation_id, params, **kw):
        self.calls.append(("record", operation_id, kw["created"], kw["before_revision"], kw["after_revision"]))

    def remember(self, *args):
        pass


class Owner:
    """A stand-in for the Qt GUI thread: one thread that runs what is dispatched to it."""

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


class FakeOffload:
    """The host side: hands out JobRecords and finishes them when a test says the worker is done."""

    def __init__(self, facade, owner):
        self.facade, self.owner = facade, owner
        self.submitted, self.cancelled = [], []
        self.count = 0
        self.refuse = False
        self.raise_error = None
        self.submit_thread = None

    def submit(self, command):
        self.submit_thread = threading.current_thread()
        if self.raise_error:
            raise self.raise_error
        if self.refuse:
            return None
        self.count += 1
        job = JobRecord(f"job-{self.count}", command.command_id, str(command.expected_revision), "uid", {})
        job.state = JobState.RUNNING
        self.submitted.append((job, command))
        return job

    def cancel(self, job_id):
        self.cancelled.append(job_id)
        job = next(j for j, _ in self.submitted if j.job_id == job_id)
        self.finish(job, JobOutcome.CANCELLED, "cancelled; nothing was applied")

    def finish(self, job, outcome, detail="", commit=False):
        """What OffloadService._end does on the owner thread."""
        def end():
            if commit:
                self.facade.commit()
                job.result = self.facade.result()
                job.command_status = "COMMITTED"
            job.outcome, job.state, job.detail = outcome, JobState.FINISHED, detail
            job.done.set()

        self.owner.call(end)

    def wait_submitted(self, n=1, timeout=5.0):
        end = time.monotonic() + timeout
        while len(self.submitted) < n and time.monotonic() < end:
            time.sleep(0.005)
        assert len(self.submitted) >= n, "nothing was submitted"
        return self.submitted[n - 1][0]


def request(request_id="req-1", op=CUT, mode="execute", expected="r0", params=None):
    return ApiRequest(operation_id=op, params=params or {"base": "A", "tools": ["B"]}, expected_revision=expected,
                      request_id=request_id, mode=mode)


class Harness(unittest.TestCase):
    journal = False

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.facade = Facade()
        self.owner = Owner()
        self.addCleanup(self.owner.stop)
        self.offload = FakeOffload(self.facade, self.owner)
        path = Path(self.dir.name) / "receipts.jsonl" if self.journal else None
        self.service = SessionService(self.facade, owner_mode="headless", receipt_journal_path=path)
        self.addCleanup(self.service.close)
        self.service.set_owner_dispatcher(self.owner.call)
        self.service.offload_submitter = self.offload.submit
        self.service.offload_canceller = self.offload.cancel
        self.recorder = self.service.recorder = Recorder()

    def in_thread(self, fn):
        box, done = [], threading.Event()

        def run():
            try:
                box.append(fn())
            except BaseException as exc:  # noqa: BLE001
                box.append(exc)
            done.set()
        threading.Thread(target=run, daemon=True).start()
        return box, done


class BlockingWaitTests(Harness):
    journal = True

    def test_wait_returns_the_committed_response_with_receipt_recorder_and_event(self):
        box, done = self.in_thread(lambda: self.service.execute_command(request()))
        job = self.offload.wait_submitted()
        self.assertFalse(done.wait(0.15), "the caller must still be waiting for the worker")
        self.offload.finish(job, JobOutcome.COMMITTED, "ok", commit=True)
        self.assertTrue(done.wait(5))
        response = box[0]
        self.assertEqual((response.status, response.ok, response.operation_id), ("COMMITTED", True, CUT))
        self.assertEqual((response.before_revision, response.after_revision), ("r0", "r1"))
        self.assertEqual(response.created, [{"identifier": "Cut", "kind": "solid"}])
        self.assertEqual(response.receipt_id, "req-1")
        self.assertIn("offload_s", response.timings)
        self.assertEqual(self.recorder.calls, [("before", "r0"), ("record", CUT, ["Cut"], "r0", "r1")])
        self.assertEqual(self.facade.executed, [], "the offloaded command must not also run in-process")
        # the command handed to the worker path is the agent's, keyed by the request id
        command = self.offload.submitted[0][1]
        self.assertEqual((command.actor.value, command.idempotency_key, str(command.expected_revision)),
                         ("agent", "req-1", "r0"))
        self.assertIn("req-1", self.service._receipt_journal.receipts)
        self.assertEqual(self.service._receipt_journal.inflight, {})
        types = [e["event_type"] for e in self.service.get_events()]
        self.assertEqual(types[-2:], ["OPERATION_OFFLOAD", "OPERATION_COMMIT"])
        self.assertEqual(self.service.status()["busy"], False)

    def test_replay_after_the_job_returns_the_same_response_without_a_second_job(self):
        box, done = self.in_thread(lambda: self.service.execute_command(request()))
        self.offload.finish(self.offload.wait_submitted(), JobOutcome.COMMITTED, commit=True)
        done.wait(5)
        again = self.service.execute_command(request())
        self.assertEqual(again.to_dict()["after_revision"], box[0].after_revision)
        self.assertEqual(self.offload.count, 1)

    def test_submitter_declining_runs_the_command_in_process_as_before(self):
        self.offload.refuse = True
        response = self.service.execute_command(request())
        self.assertEqual((response.status, response.after_revision), ("COMMITTED", "r1"))
        self.assertEqual(len(self.facade.executed), 1)
        self.assertEqual(self.offload.count, 0)

    def test_a_submitter_that_raises_never_fails_the_request(self):
        self.offload.raise_error = RuntimeError("launcher gone")
        response = self.service.execute_command(request())
        self.assertTrue(response.ok)
        self.assertEqual(len(self.facade.executed), 1)

    def test_only_execute_mode_is_offloaded(self):
        response = self.service.execute_command(request(mode="dry_run"))
        self.assertIsNone(self.offload.submit_thread)
        self.assertEqual(len(self.facade.executed), 1)
        self.assertEqual(response.status, "COMMITTED")  # the fake facade does not distinguish

    def test_stale_expected_revision_is_refused_before_a_job_exists(self):
        response = self.service.execute_command(request(expected="r9"))
        self.assertFalse(response.ok)
        self.assertEqual(response.errors[0]["code"], "STALE_REVISION")
        self.assertEqual(self.offload.count, 0)
        self.assertEqual(self.service.status()["busy"], False)


class GuiThreadStaysFreeTests(Harness):
    def test_the_owner_thread_serves_other_calls_while_a_caller_waits_for_the_worker(self):
        box, done = self.in_thread(lambda: self.service.execute_command(request()))
        job = self.offload.wait_submitted()
        self.assertIs(self.offload.submit_thread, self.owner.thread, "submission belongs on the owner thread")
        started = time.monotonic()
        for _ in range(20):  # a GUI that is not blocked answers every dispatched call at once
            self.assertEqual(self.owner.call(lambda: threading.current_thread().name), "fake-gui")
        self.assertLess(time.monotonic() - started, 1.0)
        status = self.service.status()  # a read dispatched to the owner thread while the job runs
        self.assertTrue(status["busy"])
        self.assertEqual(status["offload_jobs"], [job.job_id])
        self.assertFalse(done.is_set())
        self.offload.finish(job, JobOutcome.COMMITTED, commit=True)
        self.assertTrue(done.wait(5))
        # the waiting happened on the caller's thread, not the owner's
        self.assertEqual(self.owner.thread.name, "fake-gui")

    def test_a_second_mutation_is_busy_while_the_first_computes(self):
        _box, _done = self.in_thread(lambda: self.service.execute_command(request()))
        job = self.offload.wait_submitted()
        with self.assertRaises(CadApiError) as busy:  # raised, as for a busy sync request; the server replies it
            self.service.execute_command(request("req-2", params={"base": "C", "tools": ["D"]}))
        self.assertEqual((busy.exception.code.value, busy.exception.retryable), ("BUSY_DOCUMENT", True))
        self.offload.finish(job, JobOutcome.COMMITTED, commit=True)
        end = time.monotonic() + 5
        while self.service.status()["busy"] and time.monotonic() < end:
            time.sleep(0.01)
        self.offload.refuse = True  # the fake would offload anything; this one runs in-process
        self.assertEqual(self.service.execute_command(request("req-3", op="CAD.PAD", expected="r1")).status, "COMMITTED")


class WaitFalseTests(Harness):
    def test_pending_response_names_the_job_and_status_follows_it_to_the_end(self):
        pending = self.service.execute_command(request(), wait=False)
        self.assertEqual((pending.status, pending.ok, pending.receipt_id), ("PENDING", True, "req-1"))
        payload = pending.artifacts[0]["payload"]
        job = self.offload.wait_submitted()
        self.assertEqual(payload["job_id"], job.job_id)
        running = self.service.job_status(job_id=job.job_id)
        self.assertEqual((running["job"]["state"], running["job"]["outcome"], running["finalized"]),
                         ("running", None, False))
        self.assertNotIn("response", running)
        self.assertEqual(self.service.job_status(request_id="req-1")["job"]["job_id"], job.job_id)
        self.assertEqual([j["job"]["job_id"] for j in self.service.job_status()["jobs"]], [job.job_id])
        self.offload.finish(job, JobOutcome.COMMITTED, "ok", commit=True)
        self._until_finalized(job.job_id)
        done = self.service.job_status(job_id=job.job_id)
        self.assertEqual((done["job"]["state"], done["job"]["outcome"]), ("finished", "committed"))
        self.assertEqual(done["response"]["status"], "COMMITTED")
        self.assertEqual(done["response"]["after_revision"], "r1")
        self.assertEqual(self.recorder.calls[-1][0], "record")
        replay = self.service.execute_command(request(), wait=False)
        self.assertEqual((replay.status, replay.after_revision), ("COMMITTED", "r1"))
        self.assertEqual(self.offload.count, 1)

    def _until_finalized(self, job_id):
        end = time.monotonic() + 5
        while not self.service.job_status(job_id=job_id)["finalized"] and time.monotonic() < end:
            time.sleep(0.01)

    def test_unknown_job_is_a_missing_reference(self):
        with self.assertRaises(CadApiError) as caught:
            self.service.job_status(job_id="job-nope")
        self.assertEqual(caught.exception.code.value, "MISSING_REFERENCE")
        with self.assertRaises(CadApiError):
            self.service.cancel_job(job_id="job-nope")

    def test_a_wait_true_caller_that_attaches_later_gets_the_final_response(self):
        pending = self.service.execute_command(request(), wait=False)
        box, done = self.in_thread(lambda: self.service.execute_command(request()))
        self.assertFalse(done.wait(0.1))
        self.offload.finish(self.offload.wait_submitted(), JobOutcome.COMMITTED, commit=True)
        self.assertTrue(done.wait(5))
        self.assertEqual(box[0].status, "COMMITTED")
        self.assertEqual(pending.status, "PENDING")
        self.assertEqual(self.offload.count, 1)


class CancelTests(Harness):
    def test_cancel_job_terminates_the_worker_and_the_waiting_caller_gets_cancelled(self):
        box, done = self.in_thread(lambda: self.service.execute_command(request()))
        job = self.offload.wait_submitted()
        answer = self.service.cancel_job(job_id=job.job_id)
        self.assertEqual(self.offload.cancelled, [job.job_id])
        self.assertEqual((answer["cancel_requested"], answer["outcome"]), (True, "cancelled"))
        self.assertTrue(done.wait(5))
        response = box[0]
        self.assertEqual((response.status, response.ok), ("CANCELLED", False))
        self.assertEqual(response.errors[0]["code"], "CANCELLATION_COMPLETE")
        self.assertEqual((response.before_revision, response.after_revision), ("r0", "r0"))
        self.assertEqual(self.facade.head, "r0")
        self.assertNotIn("record", [c[0] for c in self.recorder.calls])
        self.assertEqual(self.service.status()["busy"], False)

    def test_cancel_by_request_id_is_what_notifications_cancelled_sends(self):
        box, done = self.in_thread(lambda: self.service.execute_command(request("req-c")))
        self.offload.wait_submitted()
        answer = self.service.cancel("req-c")
        self.assertEqual((answer["in_flight"], answer["cancel_requested"]), (True, True))
        self.assertTrue(done.wait(5))
        self.assertEqual(box[0].errors[0]["code"], "CANCELLATION_COMPLETE")

    def test_cancelling_a_finished_job_changes_nothing(self):
        _box, done = self.in_thread(lambda: self.service.execute_command(request()))
        job = self.offload.wait_submitted()
        self.offload.finish(job, JobOutcome.COMMITTED, commit=True)
        done.wait(5)
        answer = self.service.cancel_job(job_id=job.job_id)
        self.assertEqual((answer["cancel_requested"], answer["outcome"]), (False, "committed"))
        self.assertEqual(self.offload.cancelled, [])
        self.assertEqual(self.facade.head, "r1")


class OutcomeMappingTests(Harness):
    def run_outcome(self, outcome, detail=""):
        box, done = self.in_thread(lambda: self.service.execute_command(request()))
        self.offload.finish(self.offload.wait_submitted(), outcome, detail)
        self.assertTrue(done.wait(5))
        self.assertEqual(self.facade.head, "r0", "a job that did not commit must leave the revision alone")
        self.assertEqual(self.service.status()["busy"], False)
        return box[0]

    def test_stale_revision_and_stale_input_map_to_stale_revision(self):
        for outcome in (JobOutcome.STALE_REVISION, JobOutcome.STALE_INPUT):
            with self.subTest(outcome=outcome):
                self.setUp()
                response = self.run_outcome(outcome, "the document changed while computing")
                error = response.errors[0]
                self.assertEqual((response.ok, error["code"], error["retryable"]), (False, "STALE_REVISION", False))
                self.assertEqual(error["details"]["outcome"], outcome.value)

    def test_crashed_failed_and_timed_out_are_retryable_internal_failures(self):
        for outcome in (JobOutcome.CRASHED, JobOutcome.FAILED, JobOutcome.TIMED_OUT):
            with self.subTest(outcome=outcome):
                self.setUp()
                error = self.run_outcome(outcome, "worker died").errors[0]
                self.assertEqual((error["code"], error["retryable"]), ("INTERNAL_FAILURE", True))
                self.assertIn("worker died", error["message"])

    def test_document_gone_and_a_refusal_without_a_result_are_not_retryable(self):
        for outcome in (JobOutcome.DOCUMENT_GONE, JobOutcome.COMMAND_REFUSED):
            with self.subTest(outcome=outcome):
                self.setUp()
                error = self.run_outcome(outcome).errors[0]
                self.assertEqual((error["code"], error["retryable"]), ("INTERNAL_FAILURE", False))

    def test_a_commit_the_facade_refused_reports_its_result(self):
        box, done = self.in_thread(lambda: self.service.execute_command(request()))
        job = self.offload.wait_submitted()

        def refuse():
            job.result = SimpleNamespace(status=SimpleNamespace(value="ROLLED_BACK"), succeeded=False,
                                         message="validation failed", warnings=[], created=[], modified=[],
                                         deleted=[], error_code="")
            job.outcome, job.state = JobOutcome.COMMAND_REFUSED, JobState.FINISHED
            job.done.set()
        self.owner.call(refuse)
        self.assertTrue(done.wait(5))
        self.assertEqual((box[0].status, box[0].ok, box[0].errors[0]["code"]),
                         ("ROLLED_BACK", False, "INVALID_GEOMETRY"))


class RetryAfterDisconnectTests(Harness):
    journal = True

    def test_the_same_request_id_after_a_dropped_client_joins_the_running_job(self):
        _lost, _lost_done = self.in_thread(lambda: self.service.execute_command(request()))  # client 1, gone
        job = self.offload.wait_submitted()
        box, done = self.in_thread(lambda: self.service.execute_command(request()))          # client 2 retries
        self.assertFalse(done.wait(0.2), "the retry waits for the same job, not BUSY / unresolved in-flight")
        self.assertEqual(self.offload.count, 1)
        self.offload.finish(job, JobOutcome.COMMITTED, commit=True)
        self.assertTrue(done.wait(5))
        self.assertEqual((box[0].status, box[0].ok, box[0].after_revision), ("COMMITTED", True, "r1"))
        self.assertEqual(self.facade.head, "r1", "committed exactly once")
        self.assertEqual(self.offload.count, 1)
        self.assertEqual(len([c for c in self.recorder.calls if c[0] == "record"]), 1)

    def test_the_same_request_id_with_other_parameters_is_refused(self):
        self.service.execute_command(request(), wait=False)
        with self.assertRaises(CadApiError) as other:
            self.service.execute_command(request(params={"base": "X", "tools": ["Y"]}), wait=False)
        self.assertEqual(other.exception.code.value, "INVALID_INPUT")
        self.assertEqual(self.offload.count, 1)


class TransportTests(unittest.TestCase):
    """The session pipe and the MCP tools (the pipe is a Windows named pipe)."""

    @unittest.skipUnless(os.name == "nt", "the session transport is a Windows named pipe")
    def test_wait_false_status_and_cancel_over_the_pipe_and_mcp(self):
        from foamcad.agent.mcp import Server
        from foamcad.agent.session import SessionClient, SessionServer
        facade, owner = Facade(), Owner()
        self.addCleanup(owner.stop)
        offload = FakeOffload(facade, owner)
        service = SessionService(facade, owner_mode="headless")
        service.set_owner_dispatcher(owner.call)
        service.offload_submitter, service.offload_canceller = offload.submit, offload.cancel
        live = SessionServer(service)
        live.start()
        self.addCleanup(live.stop)
        client = SessionClient(service.session_id)
        self.addCleanup(client.close)

        pending = client.execute(request("pipe-1"), wait=False)
        self.assertEqual(pending.status, "PENDING")
        job_id = pending.artifacts[0]["payload"]["job_id"]
        self.assertEqual(client.job_status(job_id=job_id)["job"]["state"], "running")
        self.assertEqual(client.status()["offload_jobs"], [job_id])
        answer = client.cancel_job(request_id="pipe-1")
        self.assertEqual(answer["outcome"], "cancelled")
        end = time.monotonic() + 5
        while not client.job_status(job_id=job_id)["finalized"] and time.monotonic() < end:
            time.sleep(0.01)
        final = client.job_status(job_id=job_id)["response"]
        self.assertEqual(final["errors"][0]["code"], "CANCELLATION_COMPLETE")
        with self.assertRaises(CadApiError):
            client.job_status(job_id="job-nope")

        # the same over MCP
        target = Server(None)
        target.initialized = True

        def tool(name, arguments=None):
            reply = target.dispatch({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                                     "params": {"name": name, "arguments": arguments or {}}})
            return reply["result"] if "result" in reply else reply

        self.assertTrue(tool("session_job_status")["isError"], "needs an attached session")
        self.assertFalse(tool("session_attach", {"session_id": service.session_id})["isError"])
        started = tool("session_execute", {"operation_id": CUT, "expected_revision": "r0", "request_id": "mcp-1",
                                           "params": {"base": "A", "tools": ["B"]}, "wait": False})
        self.assertFalse(started["isError"], started)
        value = started["structuredContent"]
        self.assertEqual(value["status"], "PENDING")
        mcp_job = value["artifacts"][0]["payload"]["job_id"]
        status = tool("session_job_status", {"job_id": mcp_job})["structuredContent"]
        self.assertEqual(status["job"]["state"], "running")
        self.assertTrue(tool("session_cancel", {})["isError"], "session_cancel needs an id")
        cancelled = tool("session_cancel", {"job_id": mcp_job})["structuredContent"]
        self.assertEqual((cancelled["cancel_requested"], cancelled["outcome"]), (True, "cancelled"))
        # a blocking call over MCP while another thread finishes the job
        box, done = [], threading.Event()

        def blocking():
            box.append(tool("session_execute", {"operation_id": CUT, "expected_revision": "r0",
                                                "request_id": "mcp-2", "params": {"base": "A", "tools": ["B"]}}))
            done.set()
        threading.Thread(target=blocking, daemon=True).start()
        offload.finish(offload.wait_submitted(3), JobOutcome.COMMITTED, commit=True)
        self.assertTrue(done.wait(5))
        self.assertEqual(box[0]["structuredContent"]["status"], "COMMITTED")

    def test_tools_are_listed_with_optional_ids(self):
        from foamcad.agent.mcp import TOOLS
        rows = {row[0]: row for row in TOOLS}
        for name in ("session_job_status", "session_cancel"):
            self.assertEqual(rows[name][3], ())
            self.assertEqual(set(rows[name][2]), {"job_id", "request_id"})
        self.assertEqual(rows["session_execute"][2]["wait"]["type"], "boolean")
        self.assertNotIn("wait", rows["session_execute"][3])


if __name__ == "__main__":
    unittest.main()
