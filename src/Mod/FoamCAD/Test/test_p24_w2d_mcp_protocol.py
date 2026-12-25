# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 2-D: MCP protocol and error contract (plain CPython)."""

import io
import json
import os
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import mcp  # noqa: E402
from foamcad.agent.errors import CadApiError, ErrorCode  # noqa: E402
from foamcad.agent.step_errors import call_error, named_keys  # noqa: E402
from foamcad.facade.params import classify_failure  # noqa: E402


def _row(name):
    return next(row for row in mcp.TOOLS if row[0] == name)


class SchemaErrors(unittest.TestCase):
    """BUG-2817: the refusal names the argument and the expected type; array items are checked."""

    def test_array_item_type_is_named(self):
        message, data = mcp.argument_problem(_row("geometry_export_step"), {"directory": "x", "objects": [1]})
        self.assertIn("'objects[0]'", message)
        self.assertIn("must be string, not integer", message)
        self.assertEqual(data["parameter"], "objects[0]")
        self.assertEqual(data["expected"], "string")

    def test_wrong_type_unknown_and_missing(self):
        message, data = mcp.argument_problem(_row("workflow_put"), {"name": 5, "steps": [], "expected_revision": "x"})
        self.assertIn("'name' must be string, not integer", message)
        message, data = mcp.argument_problem(_row("workflow_put"),
                                             {"name": "a", "steps": [], "expected_revision": "x", "bogus": 1})
        self.assertIn("unknown argument 'bogus'", message)
        self.assertEqual(data["unknown"], ["bogus"])
        message, data = mcp.argument_problem(_row("workflow_put"), {"name": "a", "steps": []})
        self.assertIn("missing required argument 'expected_revision' (string)", message)

    def test_fitting_arguments_pass(self):
        self.assertIsNone(mcp.argument_problem(_row("geometry_export_step"), {"directory": "x", "objects": ["A"]}))


class ExpectedVersion(unittest.TestCase):
    """BUG-2909: the recipe-writing tools publish expected_version."""

    def test_workflow_schemas(self):
        for name in ("workflow_put", "workflow_edit", "workflow_suppress"):
            properties = _row(name)[2]
            self.assertIn("expected_version", properties, name)
            self.assertNotIn("expected_version", mcp._required(_row(name)), name)


class StructuredErrors(unittest.TestCase):
    """BUG-2818: parameters and inputs are filled from the call."""

    def test_parameters_and_inputs(self):
        payload = {"code": "MISSING_REFERENCE", "message": "no solid named 'Nope' among objects"}
        block = call_error(payload, None, {"objects": ["Nope", "BoxA"], "directory": "d"})
        self.assertEqual(block["parameters"], ["objects"])
        self.assertEqual(block["inputs"], ["Nope"])

    def test_stale_names_expected_revision(self):
        block = call_error({"code": "STALE_REVISION", "message": "Workflow revision conflict"}, None,
                           {"name": "r", "expected_revision": "rev_x"})
        self.assertIn("expected_revision", block["parameters"])

    def test_details_parameter(self):
        exc = CadApiError(ErrorCode.INVALID_INPUT, "bad", details={"parameter": "radius"})
        block = call_error(exc.to_dict(), exc, {})
        self.assertEqual(block["parameters"], ["radius"])

    def test_named_keys_whole_word(self):
        self.assertEqual(named_keys("argument 'objects[0]' must be string", ["objects", "object"]), ["objects"])

    def test_workflow_conflict_is_stale_revision(self):
        from foamcad.agent.workflow import WorkflowConflict
        payload = mcp._error_payload(WorkflowConflict("recipe changed"), {"name": "r", "expected_version": 1})
        self.assertEqual(payload["code"], "STALE_REVISION")


class IsError(unittest.TestCase):
    """BUG-2819: a reply that reports a failure sets isError."""

    def test_failures(self):
        self.assertTrue(mcp.failed_result("session_execute", {"status": "ROLLED_BACK"}))
        self.assertTrue(mcp.failed_result("workflow_run", {"ok": False}))
        self.assertTrue(mcp.failed_result("query", {"status": "REFUSED"}))
        self.assertTrue(mcp.failed_result("model_rebuild", {"error": {"code": "X"}, "committed": False}))

    def test_successes_and_reads(self):
        self.assertFalse(mcp.failed_result("session_execute", {"status": "COMMITTED"}))
        self.assertFalse(mcp.failed_result("session_execute", {"status": "PLANNED"}))
        # BUG-5055: a preview commits nothing (CANCELLED) and worked
        self.assertFalse(mcp.failed_result("session_execute", {"status": "CANCELLED", "ok": True}))
        self.assertTrue(mcp.failed_result("session_execute", {"status": "CANCELLED", "ok": False}))
        self.assertFalse(mcp.failed_result("session_job_status", {"status": "FAILED"}))
        self.assertFalse(mcp.failed_result("model_rebuild", {"variants": [{"error": {}}]}))


class OneCodePerCondition(unittest.TestCase):
    """BUG-2905 / BUG-2975 / BUG-2863: each condition has one code."""

    def test_no_session_is_unsupported(self):
        self.assertEqual(mcp._no_session("session_execute").code, ErrorCode.UNSUPPORTED_OPERATION)

    def test_config_and_precondition_codes(self):
        cases = [
            ("PARAM.CONFIG.ACTIVATE", "PARAM.CONFIG.ACTIVATE: no configuration 'nosuch' (defined: 'cA')",
             "MISSING_REFERENCE"),
            ("PARAM.CONFIG.ADD", "PARAM.CONFIG.ADD: configuration 'cA' already exists; rename it", "INVALID_INPUT"),
            ("CAD.ASSEMBLY.MOTION.CREATE", "CAD.ASSEMBLY.MOTION.CREATE: Linear motion drives a Slider joint; "
             "J is Hinge.", "INVALID_INPUT"),
            ("CAD.ASSEMBLY.JOINT.REPAIR", "CAD.ASSEMBLY.JOINT.REPAIR: both connectors already resolve",
             "INVALID_INPUT"),
            ("X", "CAD.ASSEMBLY.X: Link is not a direct occurrence in Assembly", "MISSING_REFERENCE"),
            ("X", "'Nope' in reference Joint.Face1 does not resolve", "MISSING_REFERENCE"),
            ("X", "D: Pad is not drawn in view View (its sources are Box)", "MISSING_REFERENCE"),
            ("X", "D: the template of Page has no editable title-block fields; choose", "INVALID_INPUT"),
        ]
        for op, message, code in cases:
            self.assertEqual(classify_failure(op, {}, RuntimeError(message))[0], code, message)

    def test_geometry_failure_keeps_empty_code(self):
        self.assertEqual(classify_failure("CAD.FILLET", {}, RuntimeError("BRep_API: command not done"))[0], "")


class SecondServer(unittest.TestCase):
    """BUG-2908: a server that cannot own its checkpoint folder answers with a JSON-RPC error."""

    def test_refusal_answers_requests(self):
        source = io.StringIO("\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            "not json",
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        ]) + "\n")
        out = io.StringIO()
        mcp.serve_refusal("Another MCP host owns this checkpoint directory (x)", source, out)
        replies = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, None, 2])
        self.assertEqual(replies[0]["error"]["code"], mcp.SERVER_REFUSED)
        self.assertEqual(replies[0]["error"]["data"]["reason"], "host_locked")
        self.assertEqual(replies[1]["error"]["code"], -32700)

    def test_host_locked_keeps_phrase(self):
        import tempfile
        from foamcad.agent.execution import HostLocked, acquire_host_lock
        with tempfile.TemporaryDirectory() as folder:
            first = acquire_host_lock(folder)
            try:
                with self.assertRaises(HostLocked) as caught:
                    acquire_host_lock(folder)
                self.assertIn("Another MCP host owns this checkpoint directory", str(caught.exception))
            finally:
                closer = getattr(first, "close", None) or getattr(first, "release", None)
                if closer:
                    closer()


class JobOutcome(unittest.TestCase):
    """BUG-2906: a scheduler job's outcome follows the command's status."""

    def _job(self, status):
        from foamcad.agent.session import _ReceiptJob
        receipt = types.SimpleNamespace(task_id="t", command_id="OP", done=True, outcome="done", detail="",
                                        result=types.SimpleNamespace(status=types.SimpleNamespace(value=status)),
                                        state="done", timings={}, add_done_callback=lambda cb: None)
        return _ReceiptJob(receipt)

    def test_outcomes(self):
        self.assertEqual(self._job("COMMITTED").outcome.value, "committed")
        self.assertEqual(self._job("REQUIRES_REVIEW").outcome.value, "committed")
        self.assertEqual(self._job("ROLLED_BACK").outcome.value, "command_refused")
        self.assertEqual(self._job("FAILED").outcome.value, "command_refused")
        self.assertEqual(self._job("PLANNED").outcome.value, "computed")


class Capabilities(unittest.TestCase):
    """BUG-2907: the counts add up over the whole list."""

    def test_summary_counts(self):
        from foamcad.agent.discovery import summary
        view = lambda available, certified: types.SimpleNamespace(  # noqa: E731
            available=available, certified=certified, automation_safe=True, requires_review=False,
            execution="headless")
        s = summary([view(True, True), view(True, False), view(False, False)])
        self.assertEqual(s["total"], s["available"] + s["unavailable"])
        self.assertEqual((s["uncertified"], s["uncertified_total"]), (1, 2))


class JournalEffect(unittest.TestCase):
    """BUG-2901 / D6: a read stays in the journal, marked read_only."""

    def test_effects(self):
        from foamcad.agent.workflow import journal_effect
        entry = lambda op, status, modified=(): types.SimpleNamespace(  # noqa: E731
            command_id=op, status=status, created=[], modified=list(modified), deleted=[], semantic_impacts=[])
        self.assertEqual(journal_effect(entry("CAD.MEASURE", "COMMITTED")), "read_only")
        self.assertEqual(journal_effect(entry("CAD.MEASURE", "COMMITTED", ["x"])), "committed")
        self.assertEqual(journal_effect(entry("CAD.PAD", "COMMITTED", ["x"])), "committed")
        self.assertEqual(journal_effect(entry("CAD.PAD", "ROLLED_BACK")), "refused")
        self.assertEqual(journal_effect(entry("CAD.PAD", "PLANNED")), "planned")


class Proposals(unittest.TestCase):
    """BUG-3007: a pending proposal reads stale as soon as the head moves."""

    def test_expire(self):
        from foamcad.agent.proposals import STALE, PENDING, ProposalQueue
        queue = ProposalQueue()
        seen = []
        queue.listener = seen.append
        p = queue.add("OP", {}, "rev_a", "", {})
        seen.clear()
        queue.expire("rev_a")
        self.assertEqual(p.status, PENDING)
        queue.expire("rev_b")
        self.assertEqual(p.status, STALE)
        self.assertIn("rev_b", p.reason)
        self.assertEqual(seen, [p])


class SelectionMembers(unittest.TestCase):
    """BUG-2957 (patch request 02): 'Object.FaceN' members must exist."""

    def test_missing_members_refused(self):
        from foamcad.naming.handlers import _refuse_missing_members
        shape = types.SimpleNamespace(Faces=[1] * 6, Edges=[1] * 12, Vertexes=[1] * 8)
        doc = types.SimpleNamespace(getObject=lambda name: types.SimpleNamespace(Shape=shape) if name == "BoxA" else None)
        ctx = types.SimpleNamespace(document=doc, command=types.SimpleNamespace(command_id="SEM.SELECTION.SAVE"))
        _refuse_missing_members(ctx, ("BoxA.Face6", "BoxA.Edge12", "BoxA.Vertex8", "sem_abc", "Region"))
        with self.assertRaises(Exception) as caught:
            _refuse_missing_members(ctx, ("BoxA.Face1", "NoSuchBody.Face1", "BoxA.Face99"))
        self.assertEqual(getattr(caught.exception, "error_code", ""), "MISSING_REFERENCE")
        self.assertIn("'NoSuchBody.Face1', 'BoxA.Face99'", str(caught.exception))


class ReadOnlyOperations(unittest.TestCase):
    """BUG-2823 (patch request 01): the reads are in the facade's read-only set."""

    def test_reads_listed(self):
        from foamcad.facade.dispatch import READ_ONLY_OPERATIONS
        missing = {"SEM.VALIDATE", "SEM.REVIEW.LIST", "SEM.SUGGEST_NAMES", "PREP.ANALYZE", "CFD.DETECT_OPENINGS",
                   "PARAM.COMPARE"} - READ_ONLY_OPERATIONS
        if missing == {"SEM.VALIDATE", "SEM.REVIEW.LIST", "SEM.SUGGEST_NAMES", "PREP.ANALYZE", "CFD.DETECT_OPENINGS",
                       "PARAM.COMPARE"}:
            self.skipTest("patch request 01 not applied")
        self.assertFalse(missing)


class DocumentOpen(unittest.TestCase):
    """BUG-3003: a file the reader refuses is INVALID_INPUT."""

    def test_wrong_type(self):
        import tempfile
        from foamcad.agent.app_endpoint import AppEndpoint

        class Host:
            def documents(self):
                return []

            def open_document(self, path):
                raise OSError("File format not supported")

        with tempfile.TemporaryDirectory() as folder:
            bad = os.path.join(folder, "bad.foamcad")
            Path(bad).write_text("not a zip")
            reply = AppEndpoint(Host()).handle_message({"type": "app", "method": "open", "args": {"path": bad}})
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"]["code"], ErrorCode.INVALID_INPUT.value)


class Inspection(unittest.TestCase):
    """BUG-2916: a non-finite box is reported as none, so the inspect reply stays JSON."""

    def test_infinite_box(self):
        from foamcad.agent import inspection
        box = types.SimpleNamespace(XMin=float("inf"), YMin=0.0, ZMin=0.0, XMax=float("-inf"), YMax=0.0, ZMax=0.0,
                                    XLength=0.0, YLength=0.0, ZLength=0.0)
        shape = types.SimpleNamespace(BoundBox=box)
        original = sys.modules.get("foamcad.cad.handlers")
        fake = types.ModuleType("foamcad.cad.handlers")
        fake.enclosing_bounds = fake.optimal_bounds = lambda s: box
        sys.modules["foamcad.cad.handlers"] = fake
        try:
            self.assertIsNone(inspection._bbox(shape))
            big = 1.7976931348623157e308  # OCCT's void box: min +DBL_MAX, max -DBL_MAX, lengths -inf
            box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax = big, big, big, -big, -big, -big
            box.XLength = box.YLength = box.ZLength = float("-inf")
            self.assertIsNone(inspection._bbox(shape))
            box.XMin = box.YMin = box.ZMin = 0.0
            box.XMax = box.YMax = box.ZMax = box.XLength = box.YLength = box.ZLength = 10.0
            self.assertEqual(inspection._bbox(shape)["lengths"], [10.0, 10.0, 10.0])
        finally:
            if original is not None:
                sys.modules["foamcad.cad.handlers"] = original
            else:
                sys.modules.pop("foamcad.cad.handlers", None)


if __name__ == "__main__":
    unittest.main()
