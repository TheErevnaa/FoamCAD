# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2721: the headless MCP server survives a kernel process that dies in a tool call.

`Host/mcp_supervisor.py` against a scripted child on in-process pipes: lines pass through unchanged, a child that
dies mid-call is answered with KERNEL_CRASH, restarted, initialised again and given the queued requests, and the
next call works. The real server with a real access violation is `Test/bug2721_mcp_crash_isolation_check.py`.
Plain CPython.
"""
import io
import json
import os
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Host import mcp_supervisor  # noqa: E402
from Host.mcp_supervisor import Supervisor, crash_reply, reply_key, supervised  # noqa: E402
from foamcad.agent import job, recovery  # noqa: E402
from foamcad.agent.errors import DOMAIN_CODES, ErrorCode  # noqa: E402
from foamcad.agent.step_errors import FIELDS  # noqa: E402

STEP = {"step_id": "loft", "step_index": 2, "kind": "CAD.LOFT", "object": "Hull"}


def _pipe():
    read, write = os.pipe()
    return os.fdopen(read, "rb"), os.fdopen(write, "wb", buffering=0)


class Child:
    """A kernel child that answers like the server, and dies (exit code 0xC0000005) in tool `crash`."""

    def __init__(self, revision, starts=True):
        self.revision, self.received, self.returncode = revision, [], None
        self.ended = threading.Event()
        inbox, self.stdin = _pipe()
        self.stdout, self.outbox = _pipe()
        threading.Thread(target=self.serve if starts else self.end, args=(inbox,), daemon=True).start()

    def say(self, value):
        self.outbox.write((json.dumps(value) + "\n").encode())

    def end(self, inbox=None, code=1):
        self.returncode = code
        self.outbox.close()
        self.ended.set()

    def serve(self, inbox):
        self.say({"foamcad/ready": {"document": "AgentModel", "revision": self.revision,
                                    "recovered": self.revision != "rev0"}})
        for line in iter(inbox.readline, b""):
            message = json.loads(line)
            self.received.append(message)
            name = message.get("params", {}).get("name")
            if name == "crash" or message["method"] == "resources/crash":
                self.say({"foamcad/step": STEP})
                return self.end(code=0xC0000005)
            if name == "exit":
                return self.end(code=7)
            if "id" in message:
                self.say({"jsonrpc": "2.0", "id": message["id"],
                          "result": {"structuredContent": {"tool": name, "revision": self.revision}, "isError": False}})
        self.end(code=0)

    def poll(self):
        return self.returncode

    def wait(self):
        self.ended.wait(10)
        return self.returncode


class Harness:
    def __init__(self, test, plan=()):
        self.children, self.plan = [], list(plan)  # plan: False = that start fails
        source, self.send_to = _pipe()
        self.replies, target = _pipe()
        self.supervisor = Supervisor(self.spawn, source, target, log=io.StringIO())
        self.exit = []
        self.thread = threading.Thread(target=lambda: self.exit.append(self.supervisor.run()) or target.close(),
                                       daemon=True)
        self.thread.start()
        test.addCleanup(self.close)

    def spawn(self):
        starts = self.plan.pop(0) if self.plan else True
        self.children.append(Child(f"rev{len(self.children)}", starts))
        return self.children[-1]

    def send(self, identifier, method="tools/call", name="workflow_state"):
        params = {"name": name, "arguments": {}} if method == "tools/call" else {}
        self.send_to.write((json.dumps({"jsonrpc": "2.0", "id": identifier, "method": method, "params": params})
                            + "\n").encode())

    def reply(self):
        return json.loads(self.replies.readline())

    def call(self, identifier, name="workflow_state", method="tools/call"):
        self.send(identifier, method, name)
        return self.reply()

    def close(self):
        if not self.send_to.closed:
            self.send_to.close()
        self.thread.join(10)


class PassThrough(unittest.TestCase):
    def test_replies_pass_unchanged_and_private_lines_stay_inside(self):
        harness = Harness(self)
        self.assertEqual(harness.call(1, method="initialize")["id"], 1)
        reply = harness.call("a")
        self.assertEqual(reply, {"jsonrpc": "2.0", "id": "a", "result": {
            "structuredContent": {"tool": "workflow_state", "revision": "rev0"}, "isError": False}})
        harness.close()
        self.assertEqual(harness.replies.read(), b"")  # no ready line, nothing extra
        self.assertEqual(harness.exit, [0])
        self.assertEqual(len(harness.children), 1)
        self.assertEqual(harness.supervisor.pending, {})

    def test_a_request_answered_without_its_id_does_not_stay_pending(self):
        harness = Harness(self)
        harness.supervisor.pending["99"] = (b"", {"id": 99, "method": "tools/call"})  # e.g. a parse error's
        harness.call(1)
        self.assertEqual(harness.supervisor.pending, {})

    def test_a_server_that_cannot_start_ends_with_its_exit_code(self):
        harness = Harness(self, plan=[False])
        harness.thread.join(10)
        self.assertEqual(harness.exit, [1])


class CrashInACall(unittest.TestCase):
    def test_the_call_gets_a_structured_error_and_the_next_call_works(self):
        harness = Harness(self)
        harness.call(1, method="initialize")
        reply = harness.call(2, "crash")
        self.assertEqual(reply["id"], 2)
        result = reply["result"]
        self.assertTrue(result["isError"])
        payload = result["structuredContent"]
        self.assertEqual(json.loads(result["content"][0]["text"]), payload)
        self.assertEqual((payload["code"], payload["retryable"]), ("KERNEL_CRASH", True))
        self.assertEqual(payload["details"]["exit_code"], 0xC0000005)
        self.assertEqual(payload["details"]["restored"],
                         {"document": "AgentModel", "revision": "rev1", "from": "recovery point"})
        self.assertTrue(payload["details"]["restarted"])
        self.assertIn("0xC0000005", payload["message"])
        self.assertEqual(tuple(payload["error"]), FIELDS)
        self.assertEqual({key: payload["error"][key] for key in STEP}, STEP)
        self.assertEqual(payload["error"]["code"], "KERNEL_CRASH")
        # The new child was initialised with the client's own request, and that reply stayed inside.
        self.assertEqual(harness.call(3)["result"]["structuredContent"]["revision"], "rev1")
        self.assertEqual([m["method"] for m in harness.children[1].received], ["initialize", "tools/call"])
        self.assertEqual(harness.children[1].received[0]["params"], harness.children[0].received[0]["params"])
        self.assertEqual(harness.supervisor.crashes, 1)
        self.assertIsNone(harness.supervisor.step)

    def test_a_second_crash_is_handled_the_same_way(self):
        harness = Harness(self)
        for identifier in (1, 2):
            self.assertEqual(harness.call(identifier, "crash")["result"]["structuredContent"]["code"], "KERNEL_CRASH")
        self.assertEqual(harness.call(3)["result"]["structuredContent"]["revision"], "rev2")

    def test_requests_queued_behind_the_crashed_one_run_on_the_new_child(self):
        harness = Harness(self)
        harness.send(1, name="crash")
        harness.send(2)
        harness.send(3)
        replies = [harness.reply() for _ in range(3)]
        self.assertEqual([r["id"] for r in replies], [1, 2, 3])
        self.assertTrue(replies[0]["result"]["isError"])
        self.assertEqual([r["result"]["structuredContent"]["revision"] for r in replies[1:]], ["rev1", "rev1"])
        self.assertEqual(len(harness.children), 2)

    def test_requests_piped_in_before_the_client_closes_are_all_answered(self):
        harness = Harness(self)
        harness.send(1, name="crash")
        harness.send(2)
        harness.send_to.close()
        self.assertEqual([harness.reply()["id"] for _ in range(2)], [1, 2])
        harness.thread.join(10)
        self.assertEqual(harness.exit, [0])

    def test_a_crash_outside_a_tool_call_is_a_json_rpc_error(self):
        harness = Harness(self)
        reply = harness.call(5, method="resources/crash")
        self.assertEqual(reply["error"]["code"], -32603)
        self.assertEqual(reply["error"]["data"]["code"], "KERNEL_CRASH")

    def test_a_dropped_live_session_is_named(self):
        harness = Harness(self)
        harness.call(1, "session_attach")
        payload = harness.call(2, "crash")["result"]["structuredContent"]
        self.assertTrue(payload["details"]["live_session_dropped"])
        self.assertIn("session_attach again", payload["error"]["hint"])
        self.assertFalse(harness.call(3, "crash")["result"]["structuredContent"]["details"]["live_session_dropped"])


class OtherEndings(unittest.TestCase):
    def test_a_child_that_ends_while_idle_is_replaced_without_an_error(self):
        harness = Harness(self)
        harness.call(1)
        harness.children[0].stdin.write(json.dumps({"jsonrpc": "2.0", "method": "tools/call",
                                                    "params": {"name": "exit"}}).encode() + b"\n")
        harness.children[0].ended.wait(10)
        self.assertEqual(harness.call(2)["result"]["structuredContent"]["revision"], "rev1")
        self.assertEqual(harness.supervisor.crashes, 1)

    def test_a_failed_restart_is_said_and_the_next_call_starts_the_kernel_again(self):
        harness = Harness(self, plan=[True, False])
        payload = harness.call(1, "crash")["result"]["structuredContent"]
        self.assertEqual(payload["code"], "KERNEL_CRASH")
        self.assertFalse(payload["details"]["restarted"])
        self.assertIsNone(payload["details"]["restored"])
        self.assertEqual(harness.call(2)["result"]["structuredContent"]["revision"], "rev2")

    def test_a_kernel_that_stays_down_answers_each_call(self):
        harness = Harness(self, plan=[True, False, False])
        harness.call(1, "crash")
        payload = harness.call(2)["result"]["structuredContent"]
        self.assertEqual((payload["code"], payload["details"]["restarted"]), ("KERNEL_CRASH", False))


class Pieces(unittest.TestCase):
    def test_the_code_is_published(self):
        self.assertEqual(mcp_supervisor.CODE, ErrorCode.KERNEL_CRASH.value)
        self.assertIn("KERNEL_CRASH", DOMAIN_CODES)
        workflow = (Path(__file__).resolve().parents[1] / "Host" / "MCP-WORKFLOW.md").read_text(encoding="utf-8")
        self.assertIn("| `KERNEL_CRASH` |", workflow)
        self.assertIn("## Crash isolation", workflow)

    def test_only_a_server_that_hosts_the_kernel_is_supervised(self):
        self.assertTrue(supervised([]))
        self.assertTrue(supervised(["--document", "a.foamcad", "--checkpoints", "cp"]))
        for arguments in (["--session", "s"], ["--session=s"], ["--unavailable", "why"], ["--metadata-only"],
                          ["--checkpoints", "cp", "--recovery", "dir"], ["--help"]):
            self.assertFalse(supervised(arguments), arguments)

    def test_reply_key_reads_the_id_without_the_result(self):
        for identifier in (7, "a,b", 'q"x', 1.5):
            line = (json.dumps({"jsonrpc": "2.0", "id": identifier, "result": {"big": "x" * 10000}}) + "\r\n").encode()
            self.assertEqual(reply_key(line), json.dumps(identifier))
        self.assertEqual(reply_key(b'{"id": 3, "jsonrpc": "2.0", "result": {}}\n'), "3")
        self.assertIsNone(reply_key(b"not json\n"))

    def test_crash_reply_without_a_step_has_every_key(self):
        reply = crash_reply({"id": 1, "method": "tools/call", "params": {"name": "model_rebuild"}}, 3, None, True,
                            {"document": "D", "revision": "r", "recovered": False})
        block = reply["result"]["structuredContent"]["error"]
        self.assertEqual(tuple(block), FIELDS)
        self.assertIsNone(block["step_id"])
        self.assertEqual(reply["result"]["structuredContent"]["details"]["restored"]["from"], "server start")


class RecoveryPoint(unittest.TestCase):
    """The child's side: when a recovery point is written, and what the supervisor is told."""

    def setUp(self):
        self.point = recovery.Recovery("unused")
        self.saved = []
        self.point._save = lambda service: (self.saved.append(str(service.facade.head)),
                                            setattr(self.point, "record", {}),
                                            setattr(self.point, "signature", self.point._signature(service)))
        self.document = SimpleNamespace(Name="AgentModel", FoamCADWorkflow="")
        self.service = SimpleNamespace(facade=SimpleNamespace(document=self.document, head="r0"),
                                       checkpoint_directory=None)
        self.out = io.StringIO()
        self.addCleanup(setattr, job, "STEP_OBSERVER", job.STEP_OBSERVER)
        self.point.start(self.service, self.out)

    def after(self, method="tools/call"):
        self.point.after({"jsonrpc": "2.0", "id": 1, "method": method}, self.service)

    def test_ready_is_the_first_line(self):
        self.assertEqual(json.loads(self.out.getvalue()), {"foamcad/ready": {
            "document": "AgentModel", "revision": "r0", "recovered": False}})
        self.assertTrue(self.out.getvalue().encode().startswith(mcp_supervisor.PRIVATE + b'ready"'))

    def test_a_point_is_written_after_the_first_call_and_after_each_change_only(self):
        self.after("tools/list")
        self.assertEqual(self.saved, [])
        self.after()
        self.after()
        self.assertEqual(self.saved, ["r0"])
        self.service.facade.head = "r1"
        self.after()
        self.document.FoamCADWorkflow = '{"recipes": {"a": {}}}'
        self.after()
        self.after()
        self.assertEqual(self.saved, ["r0", "r1", "r1"])

    def test_a_failed_save_does_not_fail_the_call_and_is_tried_again(self):
        save = self.point._save
        self.point._save = lambda service: (_ for _ in ()).throw(OSError("disk full"))
        stderr, sys.stderr = sys.stderr, io.StringIO()
        try:
            self.after()
            self.assertIn("disk full", sys.stderr.getvalue())
        finally:
            sys.stderr = stderr
        self.point._save = save
        self.after()
        self.assertEqual(self.saved, ["r0"])

    def test_each_step_is_named_before_it_runs(self):
        self.assertIs(job.STEP_OBSERVER.__self__, self.point)
        os.environ.pop(recovery.TEST_CRASH, None)
        job.STEP_OBSERVER("loft", 2, SimpleNamespace(command_id="CAD.LOFT", params={"name": "Hull"}))
        line = self.out.getvalue().splitlines()[-1]
        self.assertTrue(line.encode().startswith(mcp_supervisor.PRIVATE + b'step"'))
        self.assertEqual(json.loads(line), {"foamcad/step": STEP})


if __name__ == "__main__":
    unittest.main()
