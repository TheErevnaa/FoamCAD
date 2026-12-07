"""Gate P0 / plan 15.2: CAD.BATCH and transaction cases through the real stdio MCP server.

    python Distribution/run_checks.py --no-units --filter mcp_batch_matrix

Headless ownership only: each case launches a fresh `foamcad.agent.mcp`
process (as mcp_plan_check does) and talks JSON-RPC to it over stdio. Nothing
reaches the model except through MCP tool calls. Cases:

- discovery: tools/list schemas, the CAD.BATCH and CAD.SURFACE.NETWORK
  operation resources, unknown tool / wrong argument type refused;
- reads (state, inspect, capabilities, resources) do not move the revision;
- a batch with a dependency barrier (box, box, fuse of both) commits as one
  journal entry, its retry returns the same receipt, and it builds the same
  solid as the three steps run one by one;
- a batch failing at its first, middle and last child leaves the model,
  revision and history exactly as before the batch, and names the child;
- cancellation between steps stops the run with only the committed step;
- stale revisions and a request ID reused with other inputs are refused;
- workflow_preview leaves the revision and the model unchanged.

Not covered here: attachment to a live GUI document and undo/redo, which
headless MCP does not expose (session_attach / the GUI's undo stack).
"""
import json
import queue
import subprocess
import sys
import threading
import time

import mcp_plan_check as P  # purges foamcad and puts this tree's module first
from foamcad.agent.job import JobStep
from foamcad.agent.codec import OutputRef
from foamcad.facade import Quantity

OUT = None
passed = failed = 0
records = []


def check(label, condition, detail=None):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    records.append({"check": label, "pass": bool(condition), "detail": detail})
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, "" if condition or detail is None else " -- %s" % detail),
          flush=True)


def mm(v):
    return Quantity(v, "mm")


class Server:
    """One stdio MCP server process with its own checkpoint directory."""

    def __init__(self, name):
        self.dir = OUT / name
        self.dir.mkdir()
        self.log = (self.dir / "server.log").open("w", encoding="utf-8")
        bootstrap = (f"import sys; sys.path.insert(0,{P.FOAMCAD_BIN!r}); import runpy,FoamApp; "
                     "[sys.modules.pop(n,None) for n in list(sys.modules) if n=='foamcad' or n.startswith('foamcad.')]; "
                     f"sys.path.insert(0,{str(P.MODULE)!r}); runpy.run_module('foamcad.agent.mcp',run_name='__main__')")
        self.process = subprocess.Popen([P.python_interpreter(), "-c", bootstrap, "--checkpoints", str(self.dir / "checkpoints")],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, text=True)
        self.lines = queue.Queue()
        threading.Thread(target=lambda: [self.lines.put(line) for line in self.process.stdout], daemon=True).start()
        self.transcript = []
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "FoamCAD batch matrix", "version": "1"}})

    def rpc(self, method, params):
        request = {"jsonrpc": "2.0", "id": len(self.transcript) + 1, "method": method, "params": params}
        self.process.stdin.write(json.dumps(request) + "\n")
        self.process.stdin.flush()
        reply = json.loads(self.lines.get(timeout=300))
        self.transcript.append({"request": request, "response": reply})
        return reply

    def tool(self, tool_name, /, **arguments):
        """structuredContent of a successful call; raises on a refusal."""
        reply = self.rpc("tools/call", {"name": tool_name, "arguments": arguments})
        assert "error" not in reply, reply
        assert not reply["result"]["isError"], reply["result"]["structuredContent"]
        return reply["result"]["structuredContent"]

    def outcome(self, tool_name, /, **arguments):
        """structuredContent of a step whose failure is a normal reply: isError is set exactly when it failed
        (PLAN-024 BUG-2819)."""
        reply = self.rpc("tools/call", {"name": tool_name, "arguments": arguments})
        assert "error" not in reply, reply
        content = reply["result"]["structuredContent"]
        assert reply["result"]["isError"] == (content.get("status") == "failed"), content
        return content

    def refused(self, tool_name, /, **arguments):
        """The refusal text of a call expected to fail, or None if it succeeded."""
        reply = self.rpc("tools/call", {"name": tool_name, "arguments": arguments})
        if "error" in reply:
            return reply["error"]["message"]
        if reply["result"]["isError"]:
            return json.dumps(reply["result"]["structuredContent"])
        return None

    def snapshot(self):
        """Revision, history length and every object's (type, volume, valid)."""
        state = self.tool("workflow_state")
        objects = {o["id"]: (o.get("type"), round(o.get("volume_mm3") or 0.0, 6), o.get("valid"))
                   for o in self.tool("document_inspect")["objects"]}
        return state["revision"], len(state["history"]), objects

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.log.close()
        (self.dir / "transcript.json").write_text(json.dumps(self.transcript, indent=1), encoding="utf-8")


def box(name, length, width, height):
    return {"kind": "box", "name": name, "length": mm(length), "width": mm(width), "height": mm(height)}


def run_recipe(server, name, steps, prefix):
    """put + begin + one execution_step per step; returns the receipts."""
    revision = server.tool("workflow_state")["revision"]
    server.tool("workflow_put", name=name, steps=[s.to_dict() for s in steps], expected_revision=revision)
    server.tool("execution_begin", name=name, expected_revision=revision)
    receipts = []
    for index in range(len(steps)):
        receipt = server.outcome("execution_step", request_id=f"{prefix}-{index}", expected_revision=revision)
        receipts.append(receipt)
        revision = receipt["revision"]
        if receipt["status"] == "failed":
            break
    return receipts


CHILDREN = [
    {"id": "a", "operation": "CAD.PRIMITIVE.CREATE", "params": box("BatchA", 20, 10, 10)},
    {"id": "b", "operation": "CAD.PRIMITIVE.CREATE", "params": box("BatchB", 10, 10, 20)},
    {"id": "fuse", "operation": "CAD.BOOLEAN.FUSE", "params": {"base": OutputRef("a"), "tool": OutputRef("b"), "name": "BatchL"}},
]


def discovery():
    server = Server("discovery")
    try:
        tools = {t["name"]: t for t in server.rpc("tools/list", {})["result"]["tools"]}
        check("tools/list publishes the workflow, execution and inspection tools with input schemas",
              all(n in tools and tools[n]["inputSchema"]["type"] == "object" for n in
                  ("workflow_put", "workflow_preview", "execution_begin", "execution_step", "execution_control",
                   "execution_resume", "document_inspect", "capabilities")), sorted(tools))
        uris = {r["uri"] for r in server.rpc("resources/list", {})["result"]["resources"]}
        for op in ("CAD.BATCH", "CAD.SURFACE.NETWORK", "CAD.SURFACE.MATCH"):
            reply = server.rpc("resources/read", {"uri": "foamcad://operations/" + op})
            body = json.loads(reply["result"]["contents"][0]["text"]) if "result" in reply else {}
            check(f"{op} is listed and its resource publishes parameters",
                  "foamcad://operations/" + op in uris and bool(body.get("parameters")), sorted(body)[:8])
        reply = server.rpc("resources/read", {"uri": "foamcad://operations/CAD.NO_SUCH_OP"})
        check("an unknown operation resource is refused", "error" in reply, reply)
        reply = server.rpc("tools/call", {"name": "no_such_tool", "arguments": {}})
        check("an unknown tool is refused", reply.get("error", {}).get("code") == -32602, reply)
        reply = server.rpc("tools/call", {"name": "execution_step", "arguments": {"request_id": 5, "expected_revision": "x"}})
        check("a wrong argument type is refused by the schema", reply.get("error", {}).get("code") == -32602, reply)
        before = server.snapshot()
        server.tool("capabilities")
        server.tool("workflow_examples")
        server.rpc("resources/read", {"uri": "foamcad://operations/CAD.BATCH"})
        check("reads (state, inspect, capabilities, examples, resources) leave revision and model unchanged",
              server.snapshot() == before)
    finally:
        server.close()


def batch_and_sequential():
    server = Server("batch")
    try:
        steps = [JobStep("CAD.BATCH", {"steps": CHILDREN}, step_id="Batch")]
        revision = server.tool("workflow_state")["revision"]
        server.tool("workflow_put", name="batch", steps=[s.to_dict() for s in steps], expected_revision=revision)
        server.tool("execution_begin", name="batch", expected_revision=revision)
        first = server.tool("execution_step", request_id="batch-0", expected_revision=revision)
        retry = server.tool("execution_step", request_id="batch-0", expected_revision=revision)
        check("the batch commits and completes the run", first["status"] == "completed" and first["result"]["ok"], first["status"])
        check("its lost-reply retry returns the same receipt", retry == first)
        reused = server.refused("execution_step", request_id="batch-0", expected_revision=first["revision"])
        check("the request ID reused with other inputs is refused", reused is not None and "reused" in reused, reused)
        state = server.tool("workflow_state")
        check("the three children are one journal entry", len(state["history"]) == 1, len(state["history"]))
        rev, hist, objects = server.snapshot()
        batch = {k: v for k, v in objects.items() if k.startswith("Batch")}
    finally:
        server.close()
    server = Server("sequential")
    try:
        # step IDs equal the child IDs, so OutputRef('a') names the same output in both
        steps = [JobStep(c["operation"], c["params"], step_id=c["id"]) for c in CHILDREN]
        receipts = run_recipe(server, "sequential", steps, "seq")
        check("the same children run one by one complete", receipts[-1]["status"] == "completed",
              [r["status"] for r in receipts])
        rev, hist, objects = server.snapshot()
        sequential = {k: v for k, v in objects.items() if k.startswith("Batch")}
        check("the batch and the sequential run build the same objects and volumes (BatchL %s)"
              % (batch.get("BatchL"),), batch == sequential and batch.get("BatchL", (0, 0))[1] > 0,
              {"batch": batch, "sequential": sequential})
    finally:
        server.close()


def failures():
    variants = {
        "first": [{"id": "bad", "operation": "CAD.PRIMITIVE.CREATE", "params": box("Bad", -5, 10, 10)}] + CHILDREN[:2],
        "middle": [CHILDREN[0], {"id": "bad", "operation": "CAD.PRIMITIVE.CREATE", "params": box("Bad", -5, 10, 10)},
                   CHILDREN[1]],
        "last": CHILDREN[:2] + [{"id": "bad", "operation": "CAD.FILLET",
                                 "params": {"base": OutputRef("a"), "edges": [1], "radius": mm(50)}}],
    }
    for where, children in variants.items():
        server = Server("fail_" + where)
        try:
            base = [JobStep("CAD.PRIMITIVE.CREATE", box("Base", 30, 30, 5), step_id="Base")]
            run_recipe(server, "base", base, "base")
            before = server.snapshot()
            steps = [JobStep("CAD.BATCH", {"steps": children}, step_id="Batch")]
            receipts = run_recipe(server, "fail", steps, "fail")
            outcome = receipts[-1]
            text = json.dumps(outcome["result"])
            check(f"a batch failing at its {where} child fails the step and names the child",
                  outcome["status"] == "failed" and not outcome["result"]["ok"] and "'bad'" in text, text[:400])
            after = server.snapshot()
            check(f"after the {where}-child failure the model and revision are as before the batch",
                  after[0] == before[0] and after[2] == before[2], {"before": before, "after": after})
            # Failures are journaled by design (dispatch._record): one entry, not committed.
            added = server.tool("workflow_state")["history"][before[1]:]
            check(f"the {where}-child failure adds exactly one uncommitted CAD.BATCH journal entry",
                  len(added) == 1 and added[0]["command_id"] == "CAD.BATCH" and added[0]["status"] != "committed",
                  [(e["command_id"], e["status"]) for e in added])
            status = server.tool("execution_status")
            check(f"execution status reads failed after the {where}-child failure", status.get("status") == "failed",
                  status.get("status"))
        finally:
            server.close()


def cancellation_and_stale():
    server = Server("cancel")
    try:
        steps = [JobStep(c["operation"], c["params"], step_id=c["id"]) for c in CHILDREN[:2]]
        revision = server.tool("workflow_state")["revision"]
        stale = server.refused("workflow_put", name="c", steps=[s.to_dict() for s in steps], expected_revision="stale")
        check("workflow_put against a stale revision is refused", stale is not None, stale)
        server.tool("workflow_put", name="c", steps=[s.to_dict() for s in steps], expected_revision=revision)
        server.tool("execution_begin", name="c", expected_revision=revision)
        first = server.tool("execution_step", request_id="c-0", expected_revision=revision)
        stale = server.refused("execution_step", request_id="c-x", expected_revision=revision)
        check("execution_step against the superseded revision is refused", stale is not None and "conflict" in stale, stale)
        cancelled = server.tool("execution_control", action="cancel")
        check("execution_control cancel stops the run", cancelled.get("status") == "cancelled", cancelled.get("status"))
        after = server.refused("execution_step", request_id="c-1", expected_revision=first["revision"])
        check("no step runs after cancellation", after is not None and "not ready" in after, after)
        rev, hist, objects = server.snapshot()
        check("only the step committed before the cancel is in the model and history",
              "BatchA" in objects and "BatchB" not in objects and hist == 1 and rev == first["revision"],
              {"objects": sorted(objects), "history": hist})
        again = server.refused("execution_control", action="cancel")
        check("a second cancel is refused (the run has stopped)", again is not None, again)
    finally:
        server.close()


def preview():
    server = Server("preview")
    try:
        before = server.snapshot()
        steps = [JobStep("CAD.BATCH", {"steps": CHILDREN}, step_id="Batch")]
        server.tool("workflow_put", name="p", steps=[s.to_dict() for s in steps], expected_revision=before[0])
        before = server.snapshot()
        result = server.tool("workflow_preview", name="p", expected_revision=before[0])
        check("workflow_preview of the batch succeeds", result.get("preview") is True and result["result"]["ok"], str(result)[:300])
        check("workflow_preview leaves the revision, history and model unchanged", server.snapshot() == before)
    finally:
        server.close()


def main(output):
    global OUT
    OUT = output
    OUT.mkdir(parents=True, exist_ok=False)
    started = time.perf_counter()
    for case in (discovery, batch_and_sequential, failures, cancellation_and_stale, preview):
        try:
            case()
        except Exception as exc:  # a crashed case is a failure, not a skip
            check(f"{case.__name__} ran to the end", False, repr(exc))
    summary = {"passed": passed, "failed": failed, "seconds": round(time.perf_counter() - started, 1), "checks": records}
    (OUT / "results.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    print("MCP BATCH MATRIX: %d pass, %d fail" % (passed, failed), flush=True)
    return failed == 0 and passed > 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    from _native import check_output_root  # BUG-3289
    sys.exit(0 if main(check_output_root() / "mcp-batch-matrix") else 1)
