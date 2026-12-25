# SPDX-License-Identifier: LGPL-2.1-or-later
"""Focused tests for session receipts and CAD owner-thread dispatch."""

from types import SimpleNamespace
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _interpreter import python_interpreter

from foamcad.agent.errors import CadApiError, ErrorCode
from foamcad.agent.protocol import ApiRequest
from foamcad.agent.session import (
    MAX_FRAME_BYTES,
    FrameError,
    SessionService,
    SessionServer,
    _encode_frame,
    _recv_json,
    _send_json,
)
from foamcad.agent.protocol import ApiResponse
from foamcad.agent.receipt_journal import (
    ReceiptJournal,
    ReceiptJournalCorruptionError,
    ReceiptJournalInUseError,
)


class _Facade:
    def __init__(self):
        self.document = SimpleNamespace(Name="Doc")
        self.head = "r0"
        self.calls = 0

    def execute(self, command):
        self.calls += 1
        return SimpleNamespace(
            status=SimpleNamespace(value="COMMITTED"),
            succeeded=True,
            message="ok",
            warnings=[],
            created=[],
            modified=[],
            deleted=[],
        )


class _Connection:
    def __init__(self, incoming=()):
        self.incoming = list(incoming)
        self.sent = []
        self.closed = False

    def recv_bytes(self, maxlength=None):
        if not self.incoming:
            raise EOFError
        value = self.incoming.pop(0)
        if maxlength is not None and len(value) > maxlength:
            raise OSError("message too large")
        return value

    def send_bytes(self, value):
        self.sent.append(value)

    def close(self):
        self.closed = True


class TestSessionService(unittest.TestCase):
    def test_durable_receipts_are_opt_in_or_follow_checkpoint_storage(self):
        self.assertIsNone(SessionService(_Facade())._receipt_journal)
        with tempfile.TemporaryDirectory() as directory:
            service = SessionService(
                _Facade(), session_id="session-a", checkpoints_dir=directory
            )
            self.assertEqual(
                service._receipt_journal.path,
                Path(directory).resolve() / "session-a.receipts.jsonl",
            )
            service.close()

    def test_server_execution_exception_is_a_standard_response(self):
        service = SessionService(_Facade())
        server = SessionServer(service)
        server._running = True
        connection = _Connection([
            _encode_frame({"type": "auth", "token": server.auth_token}),
            _encode_frame({'type': 'execute', 'request': {'operation_id': 'CAD.TEST'}}),
        ])
        with patch.object(service, 'execute_command', side_effect=CadApiError(ErrorCode.INVALID_INPUT, 'bad request')):
            server._handle_client(connection)
        response = ApiResponse(**__import__('json').loads(connection.sent[1]))
        self.assertFalse(response.ok)
        self.assertEqual(response.errors[0]['code'], ErrorCode.INVALID_INPUT.value)

    def test_json_frame_round_trip_and_transport_uses_bytes(self):
        connection = _Connection()
        message = {"type": "status", "value": "✓"}
        _send_json(connection, message)
        connection.incoming.append(connection.sent.pop())
        self.assertEqual(_recv_json(connection), message)
        self.assertFalse(hasattr(connection, "send"))

    def test_malformed_and_oversize_frames_are_rejected(self):
        with self.assertRaises(FrameError):
            _recv_json(_Connection([b"not-json"]))
        with self.assertRaises(FrameError):
            _encode_frame({"value": "x" * MAX_FRAME_BYTES})

    def test_replies_may_exceed_the_request_bound(self):
        # BUG-041: document_inspect of a 450-object model is over 1 MiB; the
        # request bound must not cap what the server can answer.
        from foamcad.agent.session import MAX_REPLY_BYTES, _reply
        big = {"ok": True, "result": "x" * (2 * MAX_FRAME_BYTES)}
        connection = _Connection()
        _reply(connection, big)
        raw = connection.sent.pop()
        self.assertEqual(_recv_json(_Connection([raw]), MAX_REPLY_BYTES), big)
        with self.assertRaises(FrameError):
            _recv_json(_Connection([raw]))  # a request that large is still refused

    def test_server_rejects_bad_auth_before_commands(self):
        service = SessionService(_Facade())
        server = SessionServer(service, auth_token="correct")
        server._running = True
        connection = _Connection([_encode_frame({"type": "auth", "token": "wrong"})])
        server._handle_client(connection)
        self.assertFalse(__import__('json').loads(connection.sent[0])["ok"])
        self.assertEqual(len(connection.sent), 1)

    def test_server_rejects_invalid_client_limits(self):
        service = SessionService(_Facade())
        with self.assertRaises(ValueError):
            SessionServer(service, max_clients=0)
        with self.assertRaises(ValueError):
            SessionServer(service, idle_timeout=0)

    def test_server_idle_timeout_closes_real_polling_connection(self):
        service = SessionService(_Facade())
        server = SessionServer(service, idle_timeout=0.01)
        server._running = True
        connection = SimpleNamespace(
            poll=lambda timeout: False,
            close=lambda: setattr(connection, "closed", True),
            closed=False,
        )
        server._handle_client(connection)
        self.assertTrue(connection.closed)

    def test_idle_reply_is_marked_and_a_client_that_raced_it_resends(self):
        # ISSUE-28: a send landing between the server's idle error frame and
        # its close used to read that frame as the reply to the message.
        from foamcad.agent.session import SessionClient, _encode_frame
        service = SessionService(_Facade())
        server = SessionServer(service, auth_token="t", idle_timeout=0.01)
        server._running = True
        polls = iter([True, False])
        connection = _Connection([_encode_frame({"type": "auth", "token": "t"})])
        connection.poll = lambda timeout: next(polls)
        server._handle_client(connection)
        idle = json.loads(connection.sent[-1])
        self.assertTrue(idle["idle_closed"])
        self.assertTrue(connection.closed)

        client = SessionClient.__new__(SessionClient)
        client.auth_token = "t"
        first = _Connection([_encode_frame(idle)])
        second = _Connection([_encode_frame({"ok": True, "result": "fresh"})])
        connections = iter([second])
        client._conn = first

        def connect(token):
            client._conn = next(connections)

        client._connect = connect
        self.assertEqual(client._request({"type": "status"}), {"ok": True, "result": "fresh"})
        self.assertEqual(len(first.sent), 1)
        self.assertEqual([json.loads(m) for m in second.sent], [{"type": "status"}])

    @unittest.skipUnless(sys.platform == "win32", "named pipes")
    def test_client_reconnects_after_the_server_drops_it_for_idleness(self):
        # An attached MCP server can sit idle longer than idle_timeout while
        # the model thinks; its next call must still reach the session.
        from foamcad.agent.session import SessionClient
        import time
        with tempfile.TemporaryDirectory() as folder, \
                patch("foamcad.agent.session._get_discovery_dir", return_value=Path(folder)):
            server = SessionServer(SessionService(_Facade()), idle_timeout=0.2)
            server.start()
            try:
                client = SessionClient(server.service.session_id)
                self.assertTrue(client.status()["ok"])
                time.sleep(0.6)
                self.assertTrue(client.status()["ok"])
                client.close()
            finally:
                server.stop()

    def test_invalid_context_never_reaches_cad(self):
        for fields in ({'mode': 'typo'}, {'session_id': 'other'},
                       {'document_id': 'other'}, {'api_version': 'unknown'}):
            facade = _Facade()
            service = SessionService(facade)
            response = service.execute_command(ApiRequest(operation_id='CAD.TEST', **fields))
            self.assertFalse(response.ok)
            self.assertEqual(facade.calls, 0)

    def test_reply_carries_artifacts_and_blocking_findings(self):
        """BUG-023: the MCP reply dropped both; REQUIRES_REVIEW said nothing."""
        from foamcad.facade.envelope import OperationArtifact
        from foamcad.semantic.validate import Finding, Severity

        facade = _Facade()
        facade.execute = lambda command: SimpleNamespace(
            status=SimpleNamespace(value="REQUIRES_REVIEW"), succeeded=False,
            message="1 blocking finding(s); revision requires review",
            warnings=[], created=[], modified=[], deleted=[],
            artifacts=[OperationArtifact(kind="measure", payload={"area": 12.5})],
            findings=[Finding("F1", Severity.BLOCKING, "Doc#Fluid", "export name 'fluid' is used twice"),
                      Finding("F2", Severity.WARNING, "Doc#Wall", "not blocking")],
        )
        response = SessionService(facade).execute_command(ApiRequest(operation_id="CAD.TEST"))
        self.assertEqual(response.artifacts, [{"kind": "measure", "path": "", "payload": {"area": 12.5}}])
        findings = [e for e in response.errors if e["code"] == "FINDING"]
        self.assertEqual([f["message"] for f in findings], ["export name 'fluid' is used twice"])
        json.dumps(response.to_dict())

    def test_a_revision_in_review_is_not_reported_as_invalid_geometry(self):
        """BUG-020: an open review came back as INVALID_GEOMETRY."""
        facade = _Facade()
        facade.execute = lambda command: SimpleNamespace(
            status=SimpleNamespace(value="REQUIRES_REVIEW"), succeeded=False,
            message="1 blocking finding(s); revision requires review; all of them pre-date this command",
            warnings=[], created=[], modified=[], deleted=[], artifacts=[], findings=[],
        )
        response = SessionService(facade).execute_command(ApiRequest(operation_id="CAD.TEST"))
        self.assertEqual(response.errors[0]["code"], "SEMANTIC_REVIEW_PENDING")
        self.assertIn("pre-date", response.errors[0]["message"])

    def test_a_missing_object_or_refused_parameter_is_not_invalid_geometry(self):
        """BUG-055: every rollback came back as INVALID_GEOMETRY."""
        for message, code in (("CAD.X: no object named 'P' in document 'D'", "MISSING_REFERENCE"),
                              ("CAD.X does not accept parameter(s) ['q']; accepted: []", "INVALID_INPUT"),
                              ("CAD.X: P produced an invalid shape", "INVALID_GEOMETRY")):
            facade = _Facade()
            facade.execute = lambda command, message=message: SimpleNamespace(
                status=SimpleNamespace(value="ROLLED_BACK"), succeeded=False, message=message,
                warnings=[], created=[], modified=[], deleted=[], artifacts=[], findings=[])
            response = SessionService(facade).execute_command(ApiRequest(operation_id="CAD.TEST"))
            self.assertEqual(response.errors[0]["code"], code, message)

    def test_revision_read_includes_pending_native_edit(self):
        """BUG-105: after a native edit the next request was refused once as stale."""
        facade = _Facade()
        pending = ["r1"]  # a native edit the host has not journaled yet

        def reconcile():
            if pending:
                facade.head = pending.pop()

        service = SessionService(facade)
        # Like the live GUI: the request reconciles native edits before it runs.
        service.set_owner_dispatcher(lambda callback: (reconcile(), callback())[1])
        stale = str(facade.head)
        service.native_reconciler = reconcile
        revision = service.revision
        self.assertEqual(revision, "r1")
        response = service.execute_command(ApiRequest(operation_id="CAD.TEST", expected_revision=revision))
        self.assertTrue(response.ok, response.errors)
        # A client still holding the revision from before the edit is refused.
        pending.append("r2")
        response = service.execute_command(ApiRequest(operation_id="CAD.TEST", expected_revision="r1"))
        self.assertFalse(response.ok)
        self.assertEqual(response.errors[0]["code"], ErrorCode.STALE_REVISION.value)
        response = service.execute_command(ApiRequest(operation_id="CAD.TEST", expected_revision=stale))
        self.assertEqual(response.errors[0]["code"], ErrorCode.STALE_REVISION.value)
        self.assertEqual(facade.calls, 1)

    def test_receipt_fingerprint_includes_request_context(self):
        facade = _Facade()
        service = SessionService(facade, session_id="session-a")
        request = ApiRequest(
            operation_id="CAD.TEST",
            params={"value": 1},
            expected_revision="r0",
            request_id="request-a",
            session_id="session-a",
            document_id="Doc",
            mode="execute",
        )
        first = service.execute_command(request)
        self.assertTrue(first.ok)
        self.assertEqual(facade.calls, 1)

        for changed in (
            {"mode": "dry_run"},
            {"expected_revision": "r1"},
            {"session_id": "session-b"},
            {"document_id": "OtherDoc"},
        ):
            replay = ApiRequest(
                operation_id=request.operation_id,
                params=request.params,
                expected_revision=changed.get(
                    "expected_revision", request.expected_revision
                ),
                request_id=request.request_id,
                session_id=changed.get("session_id", request.session_id),
                document_id=changed.get("document_id", request.document_id),
                mode=changed.get("mode", request.mode),
            )
            with self.assertRaises(CadApiError) as context:
                service.execute_command(replay)
            self.assertEqual(context.exception.code, ErrorCode.INVALID_INPUT)

        self.assertEqual(facade.calls, 1)

    def test_events_and_receipts_stay_bounded(self):
        # BUG-202: one event and one receipt per request must not accumulate forever.
        import foamcad.agent.session as session_module

        with patch.object(session_module, "MAX_EVENTS", 16, create=True), \
                patch.object(session_module, "MAX_RECEIPTS", 8, create=True):
            facade = _Facade()
            service = SessionService(facade, session_id="session-a")
            requests = [
                ApiRequest(operation_id="CAD.TEST", request_id=f"request-{i}",
                           session_id="session-a", document_id="Doc")
                for i in range(100)
            ]
            for request in requests:
                self.assertTrue(service.execute_command(request).ok)
            self.assertEqual(facade.calls, 100)
            self.assertLessEqual(len(service._receipts), 8)
            self.assertLessEqual(len(service._events), 16)

            # The newest request_id still replays without a CAD call.
            self.assertTrue(service.execute_command(requests[-1]).ok)
            self.assertEqual(facade.calls, 100)

            # A caller that kept up sees every new event and no gap.
            latest = service.get_events()[-1]["seq"]
            service.execute_command(ApiRequest(
                operation_id="CAD.TEST", request_id="request-new",
                session_id="session-a", document_id="Doc"))
            current = service.events_since(latest)
            self.assertFalse(current["gap"])
            self.assertEqual([e["seq"] for e in current["events"]],
                             list(range(latest + 1, service._seq + 1)))

            # A caller far behind is told events were dropped, over IPC too.
            self.assertTrue(service.events_since(0)["gap"])
            server = SessionServer(service)
            server._running = True
            connection = _Connection([
                _encode_frame({"type": "auth", "token": server.auth_token}),
                _encode_frame({"type": "events", "since_seq": 0}),
            ])
            server._handle_client(connection)
            reply = json.loads(connection.sent[1])
            self.assertTrue(reply["ok"])
            self.assertTrue(reply["gap"])
            self.assertEqual(reply["events"][0]["seq"], reply["oldest_seq"])

    def test_committed_receipt_replays_after_restart_without_cad_call(self):
        with tempfile.TemporaryDirectory() as directory:
            journal = Path(directory) / "receipts.jsonl"
            first_facade = _Facade()
            first_service = SessionService(
                first_facade,
                session_id="session-a",
                receipt_journal_path=journal,
            )
            request = ApiRequest(
                operation_id="CAD.TEST",
                params={"value": 1},
                expected_revision="r0",
                request_id="request-a",
                session_id="session-a",
                document_id="Doc",
            )
            first = first_service.execute_command(request)
            self.assertTrue(first.ok)
            self.assertEqual(first_facade.calls, 1)
            first_service.close()

            restarted_facade = _Facade()
            restarted = SessionService(
                restarted_facade,
                session_id="session-a",
                receipt_journal_path=journal,
            )
            replay = restarted.execute_command(request)
            self.assertEqual(replay.to_dict(), first.to_dict())
            self.assertEqual(restarted_facade.calls, 0)
            restarted.close()

    def test_crash_after_prepare_is_unresolved_and_never_replayed(self):
        class _CrashFacade(_Facade):
            def execute(self, command):
                self.calls += 1
                raise SystemExit("simulated process death")

        with tempfile.TemporaryDirectory() as directory:
            journal = Path(directory) / "receipts.jsonl"
            request = ApiRequest(
                operation_id="CAD.TEST",
                request_id="request-a",
                session_id="session-a",
                document_id="Doc",
            )
            crashing = _CrashFacade()
            service = SessionService(
                crashing,
                session_id="session-a",
                receipt_journal_path=journal,
            )
            with self.assertRaises(SystemExit):
                service.execute_command(request)
            self.assertEqual(crashing.calls, 1)
            service.close()

            restarted_facade = _Facade()
            restarted = SessionService(
                restarted_facade,
                session_id="session-a",
                receipt_journal_path=journal,
            )
            with self.assertRaises(CadApiError) as unresolved:
                restarted.execute_command(request)
            self.assertEqual(unresolved.exception.code, ErrorCode.INTERNAL_FAILURE)
            self.assertFalse(unresolved.exception.retryable)
            self.assertEqual(
                unresolved.exception.details,
                {"request_id": "request-a", "state": "in_flight"},
            )
            self.assertEqual(restarted_facade.calls, 0)
            restarted.close()

    def test_durable_replay_rejects_changed_session_document_and_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            journal = Path(directory) / "receipts.jsonl"
            original = ApiRequest(
                operation_id="CAD.TEST",
                request_id="request-a",
                session_id="session-a",
                document_id="Doc",
                mode="execute",
            )
            service = SessionService(
                _Facade(), session_id="session-a", receipt_journal_path=journal
            )
            self.assertTrue(service.execute_command(original).ok)
            service.close()

            for changed in (
                {"session_id": "session-b"},
                {"document_id": "OtherDoc"},
                {"mode": "dry_run"},
            ):
                restarted_facade = _Facade()
                restarted = SessionService(
                    restarted_facade,
                    session_id="session-a",
                    receipt_journal_path=journal,
                )
                replay = ApiRequest(
                    operation_id=original.operation_id,
                    request_id=original.request_id,
                    session_id=changed.get("session_id", original.session_id),
                    document_id=changed.get("document_id", original.document_id),
                    mode=changed.get("mode", original.mode),
                )
                with self.assertRaises(CadApiError) as mismatch:
                    restarted.execute_command(replay)
                self.assertEqual(mismatch.exception.code, ErrorCode.INVALID_INPUT)
                self.assertEqual(restarted_facade.calls, 0)
                restarted.close()

    def test_commit_failure_does_not_publish_process_local_success(self):
        with tempfile.TemporaryDirectory() as directory:
            facade = _Facade()
            service = SessionService(
                facade,
                session_id="session-a",
                receipt_journal_path=Path(directory) / "receipts.jsonl",
            )
            request = ApiRequest(
                operation_id="CAD.TEST",
                request_id="request-a",
                session_id="session-a",
                document_id="Doc",
            )
            with patch.object(
                service._receipt_journal, "commit", side_effect=OSError("disk full")
            ):
                failed = service.execute_command(request)
            self.assertFalse(failed.ok)
            self.assertEqual(failed.errors[0]["code"], ErrorCode.INTERNAL_FAILURE.value)
            self.assertEqual(facade.calls, 1)
            self.assertNotIn("request-a", service._receipts)

            with self.assertRaises(CadApiError) as unresolved:
                service.execute_command(request)
            self.assertEqual(unresolved.exception.details["state"], "in_flight")
            self.assertEqual(facade.calls, 1)
            service.close()

    def test_complete_commit_is_recovered_after_its_fsync_reports_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            journal = Path(directory) / "receipts.jsonl"
            facade = _Facade()
            service = SessionService(
                facade, session_id="session-a", receipt_journal_path=journal
            )
            request = ApiRequest(
                operation_id="CAD.TEST",
                request_id="request-a",
                session_id="session-a",
                document_id="Doc",
            )
            fsync_calls = [0]

            def fail_commit_fsync(_file_descriptor):
                fsync_calls[0] += 1
                if fsync_calls[0] == 2:
                    raise OSError("commit fsync acknowledgement failed")

            with patch(
                "foamcad.agent.receipt_journal.os.fsync",
                side_effect=fail_commit_fsync,
            ):
                failed = service.execute_command(request)
            self.assertFalse(failed.ok)
            self.assertEqual(facade.calls, 1)
            self.assertIn("request-a", service._receipt_journal.inflight)
            self.assertNotIn("request-a", service._receipt_journal.receipts)

            with self.assertRaises(CadApiError):
                service.execute_command(request)
            self.assertEqual(facade.calls, 1)
            service.close()

            restarted_facade = _Facade()
            restarted = SessionService(
                restarted_facade,
                session_id="session-a",
                receipt_journal_path=journal,
            )
            replay = restarted.execute_command(request)
            self.assertTrue(replay.ok)
            self.assertEqual(restarted_facade.calls, 0)
            restarted.close()

    def test_append_failure_poisons_journal_before_another_request(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipts.jsonl"
            facade = _Facade()
            service = SessionService(
                facade, session_id="session-a", receipt_journal_path=path
            )
            first = ApiRequest(
                operation_id="CAD.TEST",
                request_id="request-a",
                session_id="session-a",
                document_id="Doc",
            )
            with patch(
                "foamcad.agent.receipt_journal.os.fsync",
                side_effect=OSError("simulated fsync failure"),
            ):
                failed = service.execute_command(first)
            self.assertFalse(failed.ok)
            self.assertEqual(facade.calls, 0)

            second = ApiRequest(
                operation_id="CAD.TEST",
                request_id="request-b",
                session_id="session-a",
                document_id="Doc",
            )
            refused = service.execute_command(second)
            self.assertFalse(refused.ok)
            self.assertIn("earlier write failure", refused.message)
            self.assertEqual(facade.calls, 0)
            service.close()

            reopened = ReceiptJournal(path)
            self.assertIn("request-a", reopened.inflight)
            self.assertNotIn("request-b", reopened.inflight)
            reopened.close()

    def test_beside_a_dialog_only_what_runs_at_once_is_refused(self):
        """PLAN-038 F-29-1: a command for the queue waits there, a read is free, a copy's commands are refused too."""
        def dialog():
            raise CadApiError(ErrorCode.BUSY_DOCUMENT, "a dialog is open in the GUI (Pad)", retryable=True)

        def run(operation, kind=None, mode="execute"):
            facade = _Facade()
            service = SessionService(facade)
            service.refuse_beside_dialog = dialog
            if kind is not None:
                facade.scheduler = SimpleNamespace(classify=lambda command: kind)
                facade.submit = lambda command: SimpleNamespace(done=True, result=facade.execute(command))
            response = service.execute_command(ApiRequest(operation, {}, mode=mode))
            return facade.calls, response.errors[0]["code"] if response.errors else ""

        refused = (0, "BUSY_DOCUMENT")
        with patch.dict("os.environ", {"FOAMCAD_EXECUTION": ""}):
            self.assertEqual(run("CAD.OBJECT.RENAME"), refused)
            self.assertEqual(run("CAD.OBJECT.RENAME", "instant"), refused)
            self.assertEqual(run("DOC.HISTORY.UNDO", "pinned"), refused)
            self.assertEqual(run("DOC.SAVE", "pinned"), refused)
            self.assertEqual(run("CAD.PRIMITIVE.CREATE", "routed"), (1, ""))
            self.assertEqual(run("CAD.CAMERA.GET", "instant"), (1, ""))
        service = SessionService(_Facade())
        service.refuse_beside_dialog = dialog
        with self.assertRaises(CadApiError):
            service.workflow_call("put", {})
        with self.assertRaises(CadApiError):
            service.render_outline({"values": {"a": 1}})

    def test_live_gui_without_dispatcher_refuses_mutation(self):
        facade = _Facade()
        service = SessionService(facade, owner_mode="live_gui")
        response = service.execute_command(ApiRequest(operation_id="CAD.TEST"))
        self.assertFalse(response.ok)
        self.assertEqual(response.errors[0]["code"], ErrorCode.INTERNAL_FAILURE.value)
        self.assertTrue(response.errors[0]["retryable"])
        self.assertEqual(facade.calls, 0)

    def test_live_gui_status_requires_and_uses_dispatcher(self):
        service = SessionService(_Facade(), owner_mode="live_gui")
        with self.assertRaises(CadApiError) as missing:
            service.status()
        self.assertEqual(missing.exception.code, ErrorCode.INTERNAL_FAILURE)

        calls = []

        def dispatch(callback):
            calls.append(callback)
            return callback()

        service.set_owner_dispatcher(dispatch)
        status = service.status()
        self.assertEqual(status["session_id"], service.session_id)
        self.assertEqual(status["revision"], "r0")
        self.assertEqual(len(calls), 1)

    def test_live_gui_reads_require_and_use_dispatcher(self):
        facade = _Facade()
        service = SessionService(facade, owner_mode="live_gui")
        with patch("foamcad.agent.session.inspect_document", return_value={"document": "Doc"}) as inspect:
            with self.assertRaises(CadApiError) as missing:
                service.inspect()
            self.assertEqual(missing.exception.code, ErrorCode.INTERNAL_FAILURE)

            calls = []

            def dispatch(callback):
                calls.append(callback)
                return callback()

            service.set_owner_dispatcher(dispatch)
            self.assertEqual(service.inspect(), {"document": "Doc"})
            self.assertEqual(len(calls), 1)
            inspect.assert_called_once()

        with patch("foamcad.agent.session.resolve_reference", return_value={"reference": "Face1"}) as resolve:
            result = service.resolve({"body": "Body", "type": "face"})
            self.assertEqual(result, {"reference": "Face1"})
            self.assertEqual(len(calls), 2)
            resolve.assert_called_once()

    def test_headless_reads_remain_direct_without_dispatcher(self):
        service = SessionService(_Facade())
        with patch("foamcad.agent.session.inspect_document", return_value={"ok": True}):
            self.assertEqual(service.inspect(), {"ok": True})


class TestReceiptJournal(unittest.TestCase):
    def test_only_one_process_can_own_a_journal(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipts.jsonl"
            child_code = "\n".join(
                (
                    "import sys",
                    "sys.path.insert(0, sys.argv[2])",
                    "from foamcad.agent.receipt_journal import ReceiptJournal",
                    "journal = ReceiptJournal(sys.argv[1])",
                    "print('READY', flush=True)",
                    "sys.stdin.readline()",
                    "journal.close()",
                )
            )
            child = subprocess.Popen(
                [python_interpreter(), "-c", child_code, str(path),
                 str(Path(__file__).resolve().parents[1])],
                cwd=Path(__file__).resolve().parents[1],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                self.assertEqual(child.stdout.readline().strip(), "READY")
                with self.assertRaises(ReceiptJournalInUseError):
                    ReceiptJournal(path)
            finally:
                if child.poll() is None:
                    try:
                        child.stdin.write("\n")
                        child.stdin.flush()
                    except OSError:
                        child.terminate()
                _, stderr = child.communicate(timeout=5)
            self.assertEqual(child.returncode, 0, stderr)

            replacement = ReceiptJournal(path)
            replacement.close()

    def test_unterminated_torn_tail_preserves_complete_records(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipts.jsonl"
            journal = ReceiptJournal(path)
            journal.prepare("one", "fingerprint", "CAD.TEST")
            journal.commit("one", "fingerprint", {"ok": True})
            with path.open("ab") as stream:
                stream.write(b'{"kind":"prepared","request_id":"torn"')
            journal.close()

            loaded = ReceiptJournal(path)
            self.assertIn("one", loaded.receipts)
            self.assertNotIn("torn", loaded.inflight)
            loaded.prepare("two", "fingerprint-two", "CAD.TEST")
            loaded.commit("two", "fingerprint-two", {"ok": True})
            loaded.close()
            reloaded = ReceiptJournal(path)
            self.assertEqual(set(reloaded.receipts), {"one", "two"})
            reloaded.close()

    def test_torn_commit_leaves_prepared_request_unresolved(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipts.jsonl"
            journal = ReceiptJournal(path)
            journal.prepare("one", "fingerprint", "CAD.TEST")
            with path.open("ab") as stream:
                stream.write(
                    b'{"fingerprint":"fingerprint","kind":"committed",'
                    b'"request_id":"one"'
                )
            journal.close()

            loaded = ReceiptJournal(path)
            self.assertIn("one", loaded.inflight)
            self.assertNotIn("one", loaded.receipts)
            loaded.close()

    def test_complete_malformed_record_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipts.jsonl"
            path.write_bytes(b'{"kind":"prepared" broken}\n')
            with self.assertRaises(ReceiptJournalCorruptionError):
                ReceiptJournal(path)

    def test_invalid_state_transition_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipts.jsonl"
            record = {
                "kind": "committed",
                "request_id": "one",
                "fingerprint": "fingerprint",
                "response": {"ok": True},
            }
            path.write_text(json.dumps(record) + "\n", encoding="utf-8")
            with self.assertRaises(ReceiptJournalCorruptionError):
                ReceiptJournal(path)


class TestReceiptJournalRetention(unittest.TestCase):
    """BUG-212: committed receipts are capped in memory and on disk."""

    CAP = 8

    @staticmethod
    def _commit(journal, request_id):
        journal.prepare(request_id, "fp-" + request_id, "CAD.TEST")
        journal.commit(request_id, "fp-" + request_id, {"id": request_id})

    @staticmethod
    def _lines(path):
        return path.read_bytes().count(b"\n")

    def test_memory_and_file_stay_bounded_after_many_commits(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipts.jsonl"
            journal = ReceiptJournal(path, max_receipts=self.CAP)
            peak_lines = 0
            for index in range(50 * self.CAP):
                self._commit(journal, f"r{index}")
                self.assertLessEqual(len(journal.receipts), self.CAP)
                peak_lines = max(peak_lines, self._lines(path))
            # Two lines per commit, compacted after 2 * CAP commits.
            self.assertLessEqual(peak_lines, 2 * (2 * self.CAP + 1))
            self.assertEqual(
                list(journal.receipts),
                [f"r{index}" for index in range(49 * self.CAP, 50 * self.CAP)],
            )
            self.assertIsNone(journal.last_compaction_error)
            self.assertFalse(journal._compact_path.exists())
            # A request_id older than the cap is treated as new.
            self._commit(journal, "r0")
            self.assertIn("r0", journal.receipts)
            journal.close()

    def test_inflight_prepares_are_never_evicted(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipts.jsonl"
            journal = ReceiptJournal(path, max_receipts=self.CAP)
            journal.prepare("stuck-a", "fp-a", "CAD.TEST")
            for index in range(10 * self.CAP):
                self._commit(journal, f"r{index}")
            journal.prepare("stuck-b", "fp-b", "CAD.TEST")
            for index in range(10 * self.CAP, 20 * self.CAP):
                self._commit(journal, f"r{index}")
            self.assertEqual(set(journal.inflight), {"stuck-a", "stuck-b"})
            journal.close()

            reloaded = ReceiptJournal(path, max_receipts=self.CAP)
            self.assertEqual(set(reloaded.inflight), {"stuck-a", "stuck-b"})
            self.assertEqual(reloaded.inflight["stuck-a"]["fingerprint"], "fp-a")
            with self.assertRaises(ValueError):
                reloaded.prepare("stuck-a", "fp-a", "CAD.TEST")
            reloaded.commit("stuck-a", "fp-a", {"ok": True})
            self.assertIn("stuck-a", reloaded.receipts)
            reloaded.close()

    def test_reload_after_compaction_gives_same_receipts(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipts.jsonl"
            journal = ReceiptJournal(path, max_receipts=self.CAP)
            for index in range(5 * self.CAP + 3):
                self._commit(journal, f"r{index}")
            expected = dict(journal.receipts)
            journal.close()

            reloaded = ReceiptJournal(path, max_receipts=self.CAP)
            self.assertEqual(list(reloaded.receipts), list(expected))
            self.assertEqual(reloaded.receipts, expected)
            self.assertEqual(reloaded.inflight, {})
            reloaded.close()

    def test_unbounded_legacy_journal_is_compacted_on_open(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipts.jsonl"
            journal = ReceiptJournal(path, max_receipts=1000)
            for index in range(10 * self.CAP):
                self._commit(journal, f"r{index}")
            journal.close()
            self.assertEqual(self._lines(path), 20 * self.CAP)

            reopened = ReceiptJournal(path, max_receipts=self.CAP)
            self.assertEqual(
                list(reopened.receipts),
                [f"r{index}" for index in range(9 * self.CAP, 10 * self.CAP)],
            )
            self.assertEqual(self._lines(path), 2 * self.CAP)
            reopened.close()

    def test_reprepare_of_evicted_request_replays_under_larger_cap(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipts.jsonl"
            journal = ReceiptJournal(path, max_receipts=2)
            self._commit(journal, "old")
            self._commit(journal, "a")
            self._commit(journal, "b")
            self.assertNotIn("old", journal.receipts)
            journal.prepare("old", "fp-new", "CAD.TEST")
            journal.close()

            reopened = ReceiptJournal(path, max_receipts=100)
            self.assertEqual(reopened.inflight["old"]["fingerprint"], "fp-new")
            self.assertNotIn("old", reopened.receipts)
            reopened.close()

    def test_crash_between_temp_write_and_replace_leaves_valid_journal(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipts.jsonl"
            journal = ReceiptJournal(path, max_receipts=self.CAP)
            journal.prepare("stuck", "fp-stuck", "CAD.TEST")
            for index in range(2 * self.CAP):
                self._commit(journal, f"r{index}")
            before = path.read_bytes()
            # The next commit crosses the threshold; the "crash" is replace failing
            # after the temp file was written and fsynced.
            with patch(
                "foamcad.agent.receipt_journal.os.replace",
                side_effect=OSError("crash before replace"),
            ):
                self._commit(journal, "trigger")
            self.assertIsInstance(journal.last_compaction_error, OSError)
            self.assertTrue(path.read_bytes().startswith(before))
            self.assertIn("trigger", journal.receipts)
            expected = dict(journal.receipts)
            journal.close()
            # Simulate the temp file a real crash would leave behind.
            stale = path.with_name(path.name + ".compact")
            stale.write_bytes(b'{"kind":"prepared","request_id":"garbage"')

            reloaded = ReceiptJournal(path, max_receipts=self.CAP)
            self.assertFalse(stale.exists())
            self.assertEqual(reloaded.receipts, expected)
            self.assertEqual(set(reloaded.inflight), {"stuck"})
            # Reopen already compacted the over-threshold journal.
            self.assertEqual(self._lines(path), 2 * self.CAP + 1)
            reloaded.close()

    def test_torn_tail_after_compaction_is_truncated(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipts.jsonl"
            journal = ReceiptJournal(path, max_receipts=self.CAP)
            for index in range(3 * self.CAP):
                self._commit(journal, f"r{index}")
            journal.prepare("pending", "fp-pending", "CAD.TEST")
            expected = dict(journal.receipts)
            with path.open("ab") as stream:
                stream.write(b'{"fingerprint":"fp-pending","kind":"committed"')
            journal.close()

            loaded = ReceiptJournal(path, max_receipts=self.CAP)
            self.assertEqual(loaded.receipts, expected)
            self.assertIn("pending", loaded.inflight)
            self.assertTrue(path.read_bytes().endswith(b"\n"))
            loaded.close()


if __name__ == "__main__":
    unittest.main()
