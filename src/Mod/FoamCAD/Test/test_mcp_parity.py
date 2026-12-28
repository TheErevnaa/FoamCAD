# SPDX-License-Identifier: LGPL-2.1-or-later
"""MCP surface parity and input safety (IE-01, IE-02, IE-03, IE-04).

The MCP server, the Worker and the GUI must bind the same Facade families, and
every operation the capability matrix marks agent-exposable must be reachable
over MCP. Arguments are validated against the schema tools/list advertises, and
NaN/Infinity never reach a handler.
"""
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _interpreter import python_interpreter
from foamcad.agent.discovery import FACADE_FAMILIES, register_families
from foamcad.agent.job import JobStep
from foamcad.agent.mcp import TOOLS, Server, serve
from foamcad.agent.workflow import WorkflowService
from foamcad.capability import CapabilityRegistry
from foamcad.facade import Facade, Quantity
from foamcad.revision import OperationJournal, RevisionGraph
from foamcad.semantic import RegionTable

from _layout import build_bin
FOAMCAD_BIN = build_bin()  # BUG-239: FOAMCAD_BUILD_DIR names a build elsewhere
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}


def server():
    facade = Facade(graph=RevisionGraph(root_actor="agent"), journal=OperationJournal(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), document=None)
    register_families(facade)
    result = Server(WorkflowService(facade, None))
    result.dispatch(INIT)
    return result


def call(target, name, arguments=None, request_id=2):
    params = {"name": name} if arguments is None else {"name": name, "arguments": arguments}
    return target.dispatch({"jsonrpc": "2.0", "id": request_id, "method": "tools/call", "params": params})


class FamilyParityTests(unittest.TestCase):
    def test_gui_worker_and_mcp_bind_the_same_families(self):
        gui = set(re.findall(r"from foamcad\.(\w+) import register_all as register_\w+",
                             (MODULE / "Gui" / "commands.py").read_text(encoding="utf-8")))
        self.assertEqual(gui, set(FACADE_FAMILIES))
        worker = (MODULE / "Host" / "worker_entry.py").read_text(encoding="utf-8")
        self.assertIn("for module in FACADE_FAMILIES:", worker)
        mcp = (MODULE / "foamcad" / "agent" / "mcp.py").read_text(encoding="utf-8")
        self.assertIn("register_families(facade)", mcp)

    def test_every_agent_exposable_operation_is_available_over_mcp(self):
        target = server()
        reply = call(target, "capabilities", {})
        rows = {row["operation_id"]: row for row in reply["result"]["structuredContent"]["operations"]}
        excluded = ("MESH.", "SOLVER.", "CFD.MESH.", "PHYSICS.")
        exposable = [c.operation_id for c in CapabilityRegistry.from_csv()
                     if c.has_facade_command and c.is_automation_safe and not c.operation_id.startswith(excluded)]
        self.assertTrue(any(op.startswith("CFD.") for op in exposable))
        self.assertTrue(any(op.startswith("PUB.") for op in exposable))
        self.assertTrue(any(op.startswith("QUERY.") for op in exposable))
        missing = [op for op in exposable if not rows[op]["available"]]
        self.assertEqual(missing, [], [rows[op]["reason"] for op in missing])

    def test_query_tool_answers_a_read_model(self):
        reply = call(server(), "query", {"query_id": "QUERY.CAPABILITIES"})
        self.assertFalse(reply["result"]["isError"], reply)
        self.assertEqual(reply["result"]["structuredContent"]["status"], "ANSWERED")


class SchemaTests(unittest.TestCase):
    def test_optional_arguments_are_not_required(self):
        target = server()
        tools = {t["name"]: t["inputSchema"] for t in target.dispatch({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]}
        self.assertEqual(tools["capabilities"]["required"], [])
        self.assertEqual(tools["reference_resolve"]["required"], ["body"])
        # milestone C: background jobs are addressed by job_id or request_id, either optional
        for name in ("session_job_status", "session_cancel"):
            self.assertEqual(tools[name]["required"], [])
        self.assertEqual(tools["session_execute"]["properties"]["wait"]["type"], "boolean")
        self.assertNotIn("wait", tools["session_execute"]["required"])
        self.assertEqual(tools["workflow_put"]["properties"]["steps"]["items"]["required"], ["command_id", "schema_version", "params"])
        for schema in tools.values():
            self.assertLessEqual(set(schema["required"]), set(schema["properties"]))
        filtered = call(target, "capabilities", {"family": "cfd_domain", "automation_safe_only": True})
        self.assertFalse(filtered["result"]["isError"], filtered)
        operations = filtered["result"]["structuredContent"]["operations"]
        self.assertTrue(operations)
        self.assertTrue(all(op["family"] == "cfd_domain" for op in operations))

    def test_capabilities_search_finds_operations_by_everyday_words(self):
        target = server()

        def found(**arguments):
            value = call(target, "capabilities", arguments)["result"]["structuredContent"]
            return [op["operation_id"] for op in value["operations"]], value

        for words in ("house", "HOUSES", "hip roof", "building", "gable", "verandah", "a pitched roof for the house"):
            self.assertIn("CAD.BIM.ROOF", found(search=words)[0], words)
        self.assertEqual(found(search="hip roof")[0], ["CAD.BIM.ROOF"])
        self.assertIn("CAD.BIM.WALL", found(search="wall")[0])
        self.assertIn("CFD.ENCLOSURE.BOX", found(search="wind tunnel")[0])
        self.assertIn("QUERY.GEOMETRY_PROPERTIES", found(search="measured properties")[0])  # a read model's summary
        every = found()[0]
        self.assertEqual(found(search="  ")[0], every)
        self.assertNotIn("hint", found(search="house")[1])
        # with the other arguments
        both, value = found(search="house", family="cad_modelling", automation_safe_only=True, compact=True)
        self.assertIn("CAD.BIM.ROOF", both)
        self.assertEqual(set(value["operations"][0]), {"operation_id", "available", "summary"})
        self.assertEqual(value["summary"]["total"], len(both))
        self.assertEqual(found(search="house", family="cfd_domain")[0], [])
        for words in ("zeppelin", "hip zeppelin", "!!"):
            none, value = found(search=words)
            self.assertEqual(none, [], words)
            self.assertIn("workflow_examples", value["hint"])
        self.assertEqual(call(target, "capabilities", {"search": 1})["error"]["code"], -32602)

    def test_every_everyday_word_belongs_to_an_operation(self):
        from foamcad.agent.discovery import EVERYDAY_WORDS
        ids = [c.operation_id for c in CapabilityRegistry.from_csv()]
        for start in EVERYDAY_WORDS:
            self.assertTrue(any(i == start or (start.endswith(".") and i.startswith(start)) for i in ids), start)

    def test_missing_required_unknown_and_wrong_type_are_rejected(self):
        target = server()
        self.assertEqual(call(target, "reference_resolve", {"type": "face"})["error"]["code"], -32602)
        self.assertEqual(call(target, "capabilities", {"bogus": 1})["error"]["code"], -32602)
        self.assertEqual(call(target, "capabilities", {"automation_safe_only": "yes"})["error"]["code"], -32602)
        self.assertEqual(call(target, "reference_resolve", {"body": "B", "radius": True})["error"]["code"], -32602)

    def test_operation_resources_expose_parameters(self):
        target = server()
        listed = target.dispatch({"jsonrpc": "2.0", "id": 2, "method": "resources/list"})["result"]["resources"]
        uris = {r["uri"] for r in listed}
        for op in ("CAD.PAD", "CFD.ENCLOSURE.BOX", "PUB.GENERATE_MANIFEST", "QUERY.CAPABILITIES"):
            self.assertIn("foamcad://operations/" + op, uris)
        read = target.dispatch({"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": "foamcad://operations/CAD.PAD"}})
        value = json.loads(read["result"]["contents"][0]["text"])
        # P1: required = what the handler refuses to run without (param_spec).
        # `length` is conditional: only the Part::Extrusion path needs it.
        self.assertEqual(value["parameters"]["required"], ["profile"])
        self.assertIn("length", value["parameters"]["optional"])
        self.assertIn("taper", value["parameters"]["optional"])
        box = json.loads(target.dispatch({"jsonrpc": "2.0", "id": 4, "method": "resources/read",
                                          "params": {"uri": "foamcad://operations/CFD.ENCLOSURE.BOX"}})["result"]["contents"][0]["text"])
        self.assertIn("margins", box["parameters"]["optional"])
        # IE-03: the schema is params.DECLARED, the key set the Facade enforces.
        from foamcad.facade.params import DECLARED
        for op in sorted(DECLARED):
            resource = json.loads(target.dispatch({"jsonrpc": "2.0", "id": 6, "method": "resources/read",
                                                   "params": {"uri": "foamcad://operations/" + op}})["result"]["contents"][0]["text"])
            schema = resource["parameters"]["input_schema"]
            self.assertEqual(set(schema["properties"]), set(DECLARED[op]), op)
            self.assertFalse(schema["additionalProperties"], op)
        missing = target.dispatch({"jsonrpc": "2.0", "id": 5, "method": "resources/read", "params": {"uri": "foamcad://operations/NOPE"}})
        self.assertIn("error", missing)


class _RecordingFacade:
    """The live GUI facade's shape as SessionService sees it; records commands."""

    def __init__(self):
        from types import SimpleNamespace
        self.document = SimpleNamespace(Name="LiveDoc")
        self.head = "r0"
        self.commands = []

    def execute(self, command):
        from types import SimpleNamespace
        self.commands.append(command)
        self.head = f"r{len(self.commands)}"
        return SimpleNamespace(status=SimpleNamespace(value="COMMITTED"), succeeded=True, message="ok",
                               warnings=[], created=[], modified=[], deleted=[])


@unittest.skipUnless(os.name == "nt", "the session transport is a Windows named pipe")
class LiveSessionBridgeTests(unittest.TestCase):
    """IE-04: MCP attaches to a live session and runs Facade commands in it."""

    def test_attach_execute_and_detach_over_the_session_pipe(self):
        from foamcad.agent.session import SessionServer, SessionService
        facade = _RecordingFacade()
        live = SessionServer(SessionService(facade, owner_mode="headless"))
        live.start()
        self.addCleanup(live.stop)
        target = server()
        self.assertEqual(call(target, "session_execute", {"operation_id": "CAD.PAD", "expected_revision": "r0"})
                         ["result"]["isError"], True)
        unknown = call(target, "session_attach", {"session_id": "no-such-session"})["result"]
        self.assertEqual(unknown["structuredContent"]["code"], "MISSING_REFERENCE", unknown)  # BUG-176
        attached = call(target, "session_attach", {"session_id": live.service.session_id})["result"]
        self.assertFalse(attached["isError"], attached)
        unknown = call(target, "session_attach", {"session_id": "no-such-session"})["result"]
        self.assertEqual(unknown["structuredContent"]["code"], "MISSING_REFERENCE", unknown)
        self.assertTrue(call(target, "session_status")["result"]["structuredContent"]["attached"],
                        "BUG-176: a refused attach keeps the current session")
        self.assertEqual(attached["structuredContent"]["revision"], "r0")
        reply = call(target, "session_execute", {"operation_id": "CAD.PAD", "expected_revision": "r0",
                                                 "params": {"length": {"$type": "quantity", "value": 5.0, "unit": "mm"}}})
        value = reply["result"]["structuredContent"]
        self.assertTrue(value["ok"], value)
        self.assertEqual((value["before_revision"], value["after_revision"]), ("r0", "r1"))
        command = facade.commands[0]
        self.assertEqual((command.command_id, command.actor.value, command.params["length"].value),
                         ("CAD.PAD", "agent", 5.0))
        stale = call(target, "session_execute", {"operation_id": "CAD.PAD", "expected_revision": "r0"})
        self.assertFalse(stale["result"]["structuredContent"]["ok"])
        self.assertEqual(len(facade.commands), 1)
        self.assertTrue(call(target, "session_status")["result"]["structuredContent"]["attached"])
        call(target, "session_detach")
        self.assertNotIn("attached", call(target, "session_status")["result"]["structuredContent"])

    def test_session_execute_refuses_wrong_typed_params_before_the_handler(self):
        """MCP P1: a wire value of the wrong type for the operation's input_schema
        is refused INVALID_INPUT by the Facade's spec check; the handler never runs."""
        from foamcad.agent.session import SessionServer, SessionService
        facade = Facade(graph=RevisionGraph(root_actor="user"), journal=OperationJournal(), regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(), document=None)
        calls = []
        facade.register("CAD.FILLET", lambda ctx: calls.append(dict(ctx.command.params)))
        live = SessionServer(SessionService(facade, owner_mode="headless"))
        live.start()
        self.addCleanup(live.stop)
        target = server()
        attached = call(target, "session_attach", {"session_id": live.service.session_id})["result"]
        self.assertFalse(attached["isError"], attached)
        mm = {"$type": "quantity", "value": 1.0, "unit": "mm"}
        for params, needle in (
                ({"base": "Box", "edges": [1], "radius": True}, "radius must be a length Quantity"),
                ({"base": mm, "edges": [1], "radius": mm}, "base must be an object name"),
                ({"base": "Box", "edges": [{"a": 1}], "radius": mm}, "edges must be a list of 1-based integer indices"),
                ({"base": "Box", "edges": [1], "radius": mm, "name": ["x"]}, "name must be a string"),
                ({"base": "Box", "edges": [1]}, "CAD.FILLET needs one of radius / width / rows / full_round")):
            reply = call(target, "session_execute", {"operation_id": "CAD.FILLET", "params": params,
                                                     "expected_revision": str(facade.head)})
            value = reply["result"]["structuredContent"]
            self.assertFalse(value["ok"], value)
            self.assertEqual(value["errors"][0]["code"], "INVALID_INPUT", value)
            self.assertIn(needle, value["errors"][0]["message"])
        self.assertEqual(calls, [])
        reply = call(target, "session_execute", {"operation_id": "CAD.FILLET", "expected_revision": str(facade.head),
                                                 "params": {"base": "Box", "edges": [1, 2], "radius": mm}})
        self.assertTrue(reply["result"]["structuredContent"]["ok"], reply)
        self.assertEqual(len(calls), 1)

    def test_notifications_cancelled_stops_the_running_session_execute(self):
        """Plan 4.1 / Gate P0: a cancel reaches a call the main loop is blocked on."""
        import threading
        from types import SimpleNamespace
        from foamcad.agent.session import SessionServer, SessionService
        started, seen = threading.Event(), []

        class _SlowFacade(_RecordingFacade):
            def execute(self, command):
                started.set()
                token = command.cancellation_token
                for _ in range(200):  # a long batch checking between children
                    if token.is_cancelled:
                        seen.append(command.idempotency_key)
                        return SimpleNamespace(status=SimpleNamespace(value="CANCELLED"), succeeded=False,
                                               message="cancelled", warnings=[], created=[], modified=[],
                                               deleted=[])
                    threading.Event().wait(0.05)
                return super().execute(command)

        facade = _SlowFacade()
        live = SessionServer(SessionService(facade, owner_mode="headless"))
        live.start()
        self.addCleanup(live.stop)
        self.assertEqual(live.service.cancel("idle"), {"request_id": "idle", "in_flight": False,
                                                       "cancel_requested": False})
        service = WorkflowService(server().service.facade, None)
        service.attach_session = live.service.session_id

        def lines():
            yield json.dumps(INIT) + "\n"
            yield json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {
                "name": "session_execute", "arguments": {"operation_id": "CAD.BATCH", "request_id": "slow-1",
                                                         "expected_revision": "r0"}}}) + "\n"
            self.assertTrue(started.wait(10))
            yield json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled",
                              "params": {"requestId": 8, "reason": "not this call"}}) + "\n"
            yield json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled",
                              "params": {"requestId": 7, "reason": "user stop"}}) + "\n"

        output = io.StringIO()
        serve(service, lines(), output)
        replies = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 7], "a notification gets no reply")
        value = replies[1]["result"]["structuredContent"]
        self.assertEqual((value["ok"], value["status"], value["errors"][0]["code"]),
                         (False, "CANCELLED", "CANCELLATION_COMPLETE"), value)
        self.assertEqual(seen, ["slow-1"])
        self.assertEqual(facade.commands, [])
        self.assertEqual(live.service.cancel("slow-1")["in_flight"], False, "cleared once it answered")

    def test_a_starting_session_is_attached_on_the_first_tool_call(self):
        """BUG-125: the handshake does not wait for FoamCAD; the first tool call does."""
        import threading
        import time
        from foamcad.agent.mcp import _process_running
        from foamcad.agent.session import SessionServer, SessionService
        facade = _RecordingFacade()
        live = SessionServer(SessionService(facade, owner_mode="headless"))
        target = server()
        target.pending = (live.service.session_id, time.monotonic() + 30, os.getpid())
        self.assertIn("tools", target.dispatch({"jsonrpc": "2.0", "id": 9, "method": "tools/list", "params": {}})["result"])
        publisher = threading.Timer(0.5, live.start)
        publisher.start()
        self.addCleanup(live.stop)
        self.addCleanup(publisher.join)
        status = call(target, "session_status")["result"]
        self.assertFalse(status["isError"], status)
        self.assertTrue(status["structuredContent"]["attached"])
        self.assertIsNone(target.pending)

        late = server()
        late.pending = ("never-published", time.monotonic() - 1, None)
        reply = call(late, "session_status")["result"]["structuredContent"]
        # BUG-2347: past the wait it is said once and dropped, so later calls are not locked out.
        self.assertEqual((reply["code"], reply["retryable"]), ("MISSING_REFERENCE", False))
        self.assertIsNone(late.pending)

        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        self.assertFalse(_process_running(gone.pid))
        self.assertTrue(_process_running(os.getpid()))
        exited = server()
        exited.pending = ("never-published", time.monotonic() + 30, gone.pid)
        reply = call(exited, "session_status")["result"]["structuredContent"]
        self.assertEqual(reply["code"], "INTERNAL_FAILURE")
        self.assertIn("exited before publishing", reply["message"])
        self.assertIsNone(exited.pending)

    def test_session_list_hides_tokens_and_app_quit_discards_through_the_app_endpoint(self):
        # BUG-072: session_list returned every session's auth token; it now names
        # the owning process instead. app_quit closes that window without saving.
        from unittest import mock
        from foamcad.agent.app_endpoint import AppEndpoint, AppEndpointServer
        from foamcad.agent.session import SessionServer, SessionService
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"LOCALAPPDATA": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        live = SessionServer(SessionService(_RecordingFacade(), owner_mode="headless"))
        live.start()
        self.addCleanup(live.stop)
        target = server()
        listed = call(target, "session_list")["result"]["structuredContent"]["sessions"]
        self.assertEqual([s["session_id"] for s in listed], [live.service.session_id])
        self.assertNotIn("auth_token", listed[0])
        self.assertEqual(listed[0]["pid"], os.getpid())
        self.assertEqual(call(target, "app_quit", {"discard_unsaved": False})["result"]["structuredContent"]["code"],
                         "INVALID_INPUT")
        self.assertEqual(call(target, "app_quit", {"discard_unsaved": True})["result"]["structuredContent"]["code"],
                         "INVALID_INPUT")  # not attached and no pid
        call(target, "session_attach", {"session_id": live.service.session_id})
        self.assertEqual(call(target, "app_quit", {"discard_unsaved": True})["result"]["structuredContent"]["code"],
                         "MISSING_REFERENCE")  # no app endpoint in this process
        quits = []
        host = mock.Mock(documents=lambda: [{"document": "LiveDoc"}], quit=lambda: quits.append(1))
        app = AppEndpointServer(AppEndpoint(host))
        app.start()
        self.addCleanup(app.stop)
        reply = call(target, "app_quit", {"discard_unsaved": True})["result"]
        self.assertFalse(reply["isError"], reply)
        self.assertEqual(reply["structuredContent"], {"quitting": True, "pid": os.getpid(), "discarded": ["LiveDoc"]})
        self.assertEqual(quits, [1])
        self.assertNotIn("attached", call(target, "session_status")["result"]["structuredContent"])

    def test_document_create_save_close_go_through_the_app_endpoint(self):
        # ISSUE-31: named create, save (to a path) and close (save or discard) over MCP.
        from unittest import mock
        from foamcad.agent.app_endpoint import AppEndpoint, AppEndpointServer
        from foamcad.agent.session import SessionServer, SessionService
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"LOCALAPPDATA": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        live = SessionServer(SessionService(_RecordingFacade(), owner_mode="headless"))
        live.start()
        self.addCleanup(live.stop)
        target = server()
        self.assertEqual(call(target, "document_save", {})["result"]["structuredContent"]["code"],
                         "UNSUPPORTED_OPERATION")  # not attached, no document (BUG-2826: says why)
        docs, calls = {live.service.document_id: ""}, []

        def save_document(n, p):
            calls.append(("save", n, p))
            docs[n] = p or docs[n]
            Path(docs[n]).write_bytes(b"FCStd")
            return docs[n]
        host = mock.Mock(
            documents=lambda: [{"document": n, "file_path": f, "active": False, "session_id": ""} for n, f in docs.items()],
            start_session=lambda n: "sid-" + n,
            new_document=lambda name=None: (docs.__setitem__(name, ""), name)[1],
            save_document=save_document, revision=lambda n: "rev-" + n,
            open_document=lambda p: (calls.append(("open", p)), docs.__setitem__("Reopened", p), "Reopened")[2],
            close_document=lambda n: (calls.append(("close", n)), docs.pop(n)))
        app = AppEndpointServer(AppEndpoint(host))
        app.start()
        self.addCleanup(app.stop)
        created = call(target, "document_create", {"name": "Wing", "pid": os.getpid()})["result"]
        self.assertFalse(created["isError"], created)
        self.assertEqual((created["structuredContent"]["document"], created["structuredContent"]["session_id"]),
                         ("Wing", "sid-Wing"))
        call(target, "session_attach", {"session_id": live.service.session_id})
        path = os.path.join(tmp.name, "live.FCStd")
        saved = call(target, "document_save", {"path": path})["result"]["structuredContent"]
        self.assertEqual(saved, {"document": live.service.document_id, "file_path": path, "saved": True,
                                 "revision": "rev-" + live.service.document_id})
        refused = call(target, "document_close", {"document": "Wing"})["result"]["structuredContent"]
        self.assertEqual(refused["code"], "INVALID_INPUT")  # must say save or discard
        refused = call(target, "document_close", {})["result"]["structuredContent"]
        self.assertEqual(refused["code"], "INVALID_INPUT")
        self.assertTrue(call(target, "session_status")["result"]["structuredContent"]["attached"],
                        "BUG-148: a refused close of the attached document keeps the session")
        closed = call(target, "document_close", {"discard_unsaved": True})["result"]["structuredContent"]
        self.assertEqual((closed["document"], closed["closed"], closed["saved"]), (live.service.document_id, True, False))
        self.assertNotIn("attached", call(target, "session_status")["result"]["structuredContent"])
        self.assertEqual(calls, [("save", live.service.document_id, path), ("close", live.service.document_id)])
        reopened = call(target, "document_open", {"path": path, "pid": os.getpid()})["result"]["structuredContent"]
        self.assertEqual((reopened["document"], reopened["file_path"], reopened["session_id"], reopened["opened"]),
                         ("Reopened", path, "sid-Reopened", True))
        again = call(target, "document_open", {"path": path, "pid": os.getpid()})["result"]["structuredContent"]
        self.assertFalse(again["opened"], "a retried open finds the open document")
        self.assertEqual(calls[-1], ("open", path))

    def test_view_capture_reaches_the_host_capturer(self):
        # BUG-006: screenshots through MCP, with no desktop control.
        from foamcad.agent.session import SessionServer, SessionService
        service = SessionService(_RecordingFacade(), owner_mode="headless")
        live = SessionServer(service)
        live.start()
        self.addCleanup(live.stop)
        target = server()
        self.assertTrue(call(target, "view_capture", {"path": "C:/x.png"})["result"]["isError"])  # not attached
        call(target, "session_attach", {"session_id": service.session_id})
        refused = call(target, "view_capture", {"path": "C:/x.png"})["result"]
        self.assertEqual(refused["structuredContent"]["code"], "UNSUPPORTED_OPERATION")  # no GUI view
        seen = []
        service.set_owner_dispatcher(lambda callback: callback())
        service.view_capturer = lambda args: seen.append(args) or {"path": args["path"]}
        self.assertEqual(call(target, "view_capture", {"path": "relative.png"})["result"]["structuredContent"]["code"],
                         "INVALID_INPUT")
        clip = {"point": [0, 0, 0], "normal": [0, 0, 1]}
        reply = call(target, "view_capture", {"path": "C:/shots/a.png", "view": "top", "clip": clip})
        self.assertEqual(reply["result"]["structuredContent"], {"path": "C:/shots/a.png"})
        self.assertEqual(seen, [{"path": "C:/shots/a.png", "view": "top", "clip": clip}])
        self.assertEqual(call(target, "view_capture", {"path": "C:/a.png", "view": "sideways"})["error"]["code"], -32602)
        # SM-34: the new arguments reach the host; a refused call never does.
        sm34 = {"path": "C:/shots/b.png", "display": "transparent", "direction": [0, 1, 0], "up": [0, 0, 1],
                "fit_target": ["Body"], "save_camera": "side"}
        call(target, "view_capture", sm34)
        self.assertEqual(seen[-1], sm34)
        refused = call(target, "view_capture", {"path": "C:/shots/c.png", "display": "curvature",
                                                 "curvature": {"quantity": "torsion"}})["result"]
        self.assertEqual(refused["structuredContent"]["code"], "INVALID_INPUT")
        self.assertIn("quantity", refused["structuredContent"]["message"])
        refused = call(target, "view_capture", {"path": "C:/shots/c.png", "clip": {"point": [0, 0, 0]}})["result"]
        self.assertEqual(refused["structuredContent"]["code"], "INVALID_INPUT")
        self.assertEqual(len(seen), 2)

    def test_query_answers_from_the_attached_document(self):
        # BUG-019: attached, QUERY.* read the MCP server's own empty document.
        from types import SimpleNamespace
        from unittest import mock
        from foamcad.agent.session import SessionServer, SessionService
        facade = _RecordingFacade()
        service = SessionService(facade, owner_mode="headless")
        live = SessionServer(service)
        live.start()
        self.addCleanup(live.stop)
        asked = []

        def query_facade(f, providers=None):  # BUG-2825: a live session also hands over the GUI providers
            def execute(query):
                asked.append((f, query.query_id, query.params))
                return SimpleNamespace(to_dict=lambda: {"document": f.document.Name})
            return SimpleNamespace(execute=execute)

        target = server()
        call(target, "session_attach", {"session_id": service.session_id})
        with mock.patch("foamcad.query.query_facade", query_facade):
            reply = call(target, "query", {"query_id": "QUERY.SEMANTIC_REGIONS", "params": {"a": 1}})["result"]
        self.assertFalse(reply["isError"], reply)
        self.assertEqual(reply["structuredContent"], {"document": "LiveDoc"})
        self.assertEqual(asked, [(facade, "QUERY.SEMANTIC_REGIONS", {"a": 1})])

    def test_step_export_writes_the_attached_document(self):
        # BUG-035: attached, geometry_export_step exported the MCP server's own empty document.
        from unittest import mock
        from foamcad.agent.session import SessionServer, SessionService
        facade = _RecordingFacade()
        service = SessionService(facade, owner_mode="headless")
        live = SessionServer(service)
        live.start()
        self.addCleanup(live.stop)
        exported = []
        target = server()
        call(target, "session_attach", {"session_id": service.session_id})
        with mock.patch("foamcad.agent.handoff.export_document_step",
                        lambda doc, directory, revision: exported.append((doc, directory, revision)) or {"ok": True}):
            self.assertEqual(call(target, "geometry_export_step", {"directory": "relative"})["result"]
                             ["structuredContent"]["code"], "INVALID_INPUT")
            reply = call(target, "geometry_export_step", {"directory": "C:/out"})["result"]
        self.assertFalse(reply["isError"], reply)
        self.assertEqual(exported, [(facade.document, "C:/out", "r0")])

    def test_step_export_takes_bodies_not_their_operands(self):
        # BUG-036: the export wrote every operand and link source beside the result (model 10: 22 overlapping solids).
        from types import SimpleNamespace
        from unittest import mock
        from foamcad.agent.handoff import export_document_step
        solid = SimpleNamespace(isNull=lambda: False, Solids=[object()])
        outer, inner = (SimpleNamespace(Name=n, Shape=solid, InList=[]) for n in ("Outer", "Inner"))
        cut = SimpleNamespace(Name="Room", Shape=solid, InList=[])
        outer.InList = inner.InList = [cut]
        doc = SimpleNamespace(Objects=[outer, inner, cut])
        with mock.patch("foamcad.agent.handoff.export_step", lambda objects, *a, **k: [o.Name for o in objects]):
            self.assertEqual(export_document_step(doc, "C:/out"), ["Room"])


class NonFiniteTests(unittest.TestCase):
    def test_nan_and_infinity_text_is_a_parse_error(self):
        for literal in ("NaN", "Infinity", "-Infinity", "1e999"):
            output = io.StringIO()
            serve(server().service, io.StringIO(json.dumps(INIT) + "\n" +
                  '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"workflow_checkpoint","arguments":{"label":' + literal + '}}}\n'), output)
            replies = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual(replies[1]["error"]["code"], -32700, literal)

    def test_non_finite_values_in_arguments_are_rejected(self):
        steps = [{"command_id": "CAD.PAD", "schema_version": 1, "params": {"length": math.nan}}]
        reply = call(server(), "workflow_put", {"name": "x", "steps": steps, "expected_revision": "r"})
        self.assertEqual(reply["error"]["code"], -32602)
        self.assertEqual(call(server(), "reference_resolve", {"body": "B", "radius": math.inf})["error"]["code"], -32602)

    def test_tool_errors_carry_an_error_code(self):
        reply = call(server(), "workflow_run", {"name": "missing", "expected_revision": "r"})
        self.assertTrue(reply["result"]["isError"])
        self.assertEqual(reply["result"]["structuredContent"]["code"], "INVALID_INPUT")


class StdioTests(unittest.TestCase):
    def test_metadata_only_stdio_lists_cfd_and_rejects_nan(self):
        env = dict(os.environ, PYTHONPATH=str(MODULE))
        lines = [json.dumps(INIT),
                 json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
                 json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "capabilities", "arguments": {"family": "cfd_domain"}}}),
                 '{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"workflow_checkpoint","arguments":{"label":NaN}}}']
        process = subprocess.run([python_interpreter(), "-m", "foamcad.agent.mcp", "--metadata-only"], input="\n".join(lines) + "\n",
                                 text=True, capture_output=True, env=env, timeout=120)
        self.assertEqual(process.returncode, 0, process.stderr)
        replies = [json.loads(line) for line in process.stdout.splitlines()]
        self.assertIn("query", [tool["name"] for tool in replies[1]["result"]["tools"]])
        cfd = {row["operation_id"]: row for row in replies[2]["result"]["structuredContent"]["operations"]}
        self.assertTrue(cfd["CFD.ENCLOSURE.BOX"]["available"], cfd["CFD.ENCLOSURE.BOX"])
        self.assertEqual(replies[3]["error"]["code"], -32700)


@unittest.skipUnless((FOAMCAD_BIN / "FoamApp.pyd").exists() or (FOAMCAD_BIN / "FoamApp.so").exists(), "requires the built FoamCAD runtime")
class NativeCfdStdioTests(unittest.TestCase):
    def test_cfd_enclosure_runs_over_mcp(self):
        bootstrap = (f"import sys; sys.path.insert(0,{str(FOAMCAD_BIN)!r}); import runpy,FoamApp; "
                     "[sys.modules.pop(n,None) for n in list(sys.modules) if n=='foamcad' or n.startswith('foamcad.')]; "
                     f"sys.path.insert(0,{str(MODULE)!r}); runpy.run_module('foamcad.agent.mcp',run_name='__main__')")
        steps = [JobStep("CAD.PRIMITIVE.CREATE", {"kind": "box", "name": "Car", "length": Quantity(40, "mm"),
                                                  "width": Quantity(20, "mm"), "height": Quantity(10, "mm")}, step_id="car"),
                 JobStep("CFD.ENCLOSURE.BOX", {"around": ["Car"], "name": "Domain",
                                               "margins": {name: Quantity(10, "mm") for name in ("upstream", "downstream", "side", "top", "bottom")}},
                         step_id="domain")]
        # own --checkpoints folder: the BUG-2908 host lock is per folder, so a server held elsewhere cannot refuse this one
        with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryFile("w+", encoding="utf-8") as errors:
            process = subprocess.Popen([python_interpreter(), "-c", bootstrap, "--checkpoints", temp], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=errors, text=True)
            def send(request_id, method, params):
                process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}) + "\n")
                process.stdin.flush()
                line = process.stdout.readline()
                if not line:  # say why: the server's stderr used to be discarded, so this failure had no cause
                    process.wait(timeout=30)
                    errors.seek(0)
                    self.fail("MCP server ended before reply (exit %s): %s" % (process.returncode, errors.read()[-3000:]))
                return json.loads(line)
            try:
                send(1, "initialize", {})
                revision = send(2, "tools/call", {"name": "workflow_state"})["result"]["structuredContent"]["revision"]
                put = send(3, "tools/call", {"name": "workflow_put", "arguments": {"name": "domain", "steps": [s.to_dict() for s in steps], "expected_revision": revision}})
                self.assertFalse(put["result"]["isError"], put)
                run = send(4, "tools/call", {"name": "workflow_run", "arguments": {"name": "domain", "expected_revision": revision}})
                self.assertTrue(run["result"]["structuredContent"]["ok"], run)
                self.assertEqual([s["command_id"] for s in run["result"]["structuredContent"]["steps"]], ["CAD.PRIMITIVE.CREATE", "CFD.ENCLOSURE.BOX"])
            finally:
                process.stdin.close()
                process.wait(timeout=30)
                process.stdout.close()


if __name__ == "__main__":
    unittest.main()
