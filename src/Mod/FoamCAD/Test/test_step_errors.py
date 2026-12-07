# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-022 R4: structured errors that name the failing step and feature. Plain CPython."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import JobManager, JobStep  # noqa: E402
from foamcad.agent.errors import DOMAIN_CODES, CadApiError, ErrorCode, StaleRevision  # noqa: E402
from foamcad.agent.inspection import CHECKS, mark_invalid_since  # noqa: E402
from foamcad.agent.job import SKIPPED  # noqa: E402
from foamcad.agent.mcp import _error_payload  # noqa: E402
from foamcad.agent.step_errors import FIELDS, call_error, classify, error_block, object_of  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Facade, Quantity  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

#: Messages the current build gives for the six forced failures (recorded headless, PLAN-022 P1 evidence).
LOFT_SPACING = ("CAD.LOFT: Lft001 failed to recompute (Lft001: Segments of a Loft/Pad do not have sufficient "
                "separation)")
FILLET = ("CAD.FILLET: Fillet failed to recompute (BRep_API: command not done). These edges fail even on their own "
          "at radius 20 mm: Edge1 (12, 0, 5). The same selection blends at radius 5 mm.")
EMPTY = "CAD.BOOLEAN.COMMON: the result has no solids. The operands may not intersect as expected."
REMOVES = "CAD.BOOLEAN.CUT: the result has no solids. The operands may not intersect as expected."
NO_OVERLAP = ("{}: Q does not overlap P, so nothing would be kept: move the bodies so they overlap, then intersect "
              "again.")
RANGE = "PARAM.SET: 'Width' = 500.0 is above its maximum 100.0"
MISSING = "CAD.BOOLEAN.FUSE: no object named 'Ghost' in document 'Unnamed'"


class TestClassify(unittest.TestCase):
    def test_the_six_forced_failures(self):
        self.assertEqual(classify("CAD.LOFT", LOFT_SPACING)[0], "LOFT_STATION_SPACING")
        code, hint = classify("CAD.FILLET", FILLET)
        self.assertEqual(code, "FILLET_RADIUS_TOO_LARGE")
        self.assertIn("20 mm fails on Edge1", hint)
        self.assertIn("builds at 5 mm", hint)
        self.assertEqual(classify("CAD.BOOLEAN.COMMON", EMPTY)[0], "BOOLEAN_EMPTY_RESULT")
        self.assertEqual(classify("CAD.BOOLEAN.CUT", REMOVES)[0], "BOOLEAN_REMOVES_BODY")
        for kind in ("CAD.BOOLEAN.COMMON", "DIRECT.COMBINE.INTERSECT"):  # BUG-4544 words, same code
            self.assertEqual(classify(kind, NO_OVERLAP.format(kind))[0], "BOOLEAN_EMPTY_RESULT")
        code, hint = classify("PARAM.SET", RANGE, "INVALID_INPUT")
        self.assertEqual((code, hint), ("PARAM_OUT_OF_RANGE", "'Width' = 500.0 is above its maximum 100.0"))
        self.assertEqual(classify("CAD.BOOLEAN.FUSE", MISSING)[0], "MISSING_REFERENCE")

    def test_a_handler_domain_code_wins(self):
        artifacts = [{"kind": "failure_detail", "payload": {"domain_code": "LOFT_SECTIONS_INCOMPATIBLE",
                                                           "hint": "make every section closed"}}]
        self.assertEqual(classify("CAD.LOFT", "CAD.LOFT: anything", "INVALID_INPUT", artifacts),
                         ("LOFT_SECTIONS_INCOMPATIBLE", "make every section closed"))

    def test_never_empty(self):
        self.assertEqual(classify("CAD.PAD", "the pad failed")[0], "INVALID_GEOMETRY")
        self.assertEqual(classify("CAD.PAD", "BRep_API: command not done")[0], "KERNEL_FAILURE")
        self.assertEqual(classify("CAD.PAD", "x", "UNSUPPORTED_OPERATION")[0], "UNSUPPORTED_OPERATION")
        self.assertEqual(classify("", "")[0], "INVALID_GEOMETRY")

    def test_every_code_is_published(self):
        self.assertEqual(set(DOMAIN_CODES), {code.value for code in ErrorCode})
        for code in ("LOFT_SECTIONS_INCOMPATIBLE", "BOOLEAN_EMPTY_RESULT", "BOOLEAN_REMOVES_BODY",
                     "FILLET_RADIUS_TOO_LARGE", "PARAM_OUT_OF_RANGE", "MISSING_REFERENCE"):
            self.assertIn(code, DOMAIN_CODES)

    def test_the_object_is_the_invalid_target_first(self):
        artifacts = [{"kind": "rollback_diagnostics",
                      "payload": {"findings": [{"code": "TARGET_INVALID", "object": "Lft001",
                                                "native_error": "Segments of a Loft/Pad do not have sufficient "
                                                                "separation"}]}}]
        self.assertEqual(object_of("CAD.LOFT", {"name": "Lft"}, artifacts), "Lft001")
        self.assertEqual(object_of("CAD.FILLET", {"name": "F", "base": "Box"}), "F")
        self.assertEqual(object_of("CAD.BOOLEAN.CUT", {"base": "Box.Face1", "tool": "Cyl"}), "Box")
        self.assertEqual(object_of("PARAM.SET", {"parameter": "Width", "value": 5}), "Width")
        block = error_block(step_id="L", step_index=3, command_id="CAD.LOFT", message=LOFT_SPACING,
                            artifacts=artifacts, params={"name": "Lft", "sections": ["A", "B", "C"]})
        self.assertEqual(tuple(block), FIELDS)
        self.assertEqual((block["object"], block["inputs"]), ("Lft001", ["A", "B", "C"]))
        self.assertIn("sufficient separation", block["kernel"])

    def test_bug2790_a_missing_reference_names_the_missing_object(self):
        message = ("DRAWING.VIEW.BASE: no object named 'NoSheet' in document 'AgentModel' (check the name in the "
                   "model tree -- names are case-sensitive -- or create the object first)")
        block = error_block(step_id="BadV", step_index=1, command_id="DRAWING.VIEW.BASE", message=message,
                            error_code="MISSING_REFERENCE", params={"sheet": "NoSheet", "source": "PartA"})
        self.assertEqual((block["code"], block["object"], block["inputs"]), ("MISSING_REFERENCE", "NoSheet", ["PartA"]))


class TestCallErrors(unittest.TestCase):
    def test_stale_revision_is_a_value_error_with_its_own_code(self):
        exc = StaleRevision("Model changed", expected_revision="a", current_revision="b")
        self.assertIsInstance(exc, ValueError)
        self.assertIsInstance(exc, CadApiError)
        payload = _error_payload(exc)
        self.assertEqual(payload["code"], "STALE_REVISION")
        self.assertEqual(payload["error"]["code"], "STALE_REVISION")
        self.assertEqual(payload["details"]["current_revision"], "b")

    def test_every_refused_call_has_every_key(self):
        payload = _error_payload(KeyError("Recipe"))
        self.assertEqual(set(payload["error"]), set(FIELDS))
        self.assertTrue(payload["error"]["code"])
        exc = ValueError("bad step")
        exc.step_id, exc.step_index, exc.kind = "L", 4, "CAD.LOFT"
        block = call_error({"code": "INVALID_INPUT", "message": "bad step"}, exc)
        self.assertEqual((block["step_id"], block["step_index"], block["kind"]), ("L", 4, "CAD.LOFT"))


class TestJobOutcomes(unittest.TestCase):
    def setUp(self):
        self.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal())
        register_naming(self.facade)
        register_param(self.facade)

    def run_steps(self):
        steps = [
            JobStep("PARAM.REGISTER", {"name": "Width", "value": Quantity(10.0, "mm"),
                                       "minimum": Quantity(1.0, "mm"), "maximum": Quantity(100.0, "mm")},
                    step_id="width"),
            JobStep("PARAM.SET", {"parameter": "Width", "value": Quantity(500.0, "mm")}, step_id="too_wide"),
            JobStep("PARAM.SET", {"parameter": "Width", "value": Quantity(20.0, "mm")}, step_id="after"),
            JobStep("PARAM.SET", {"parameter": "Width", "value": Quantity(30.0, "mm")}),
        ]
        return JobManager(self.facade).run(steps)

    def test_a_failed_step_is_named_and_the_rest_are_skipped(self):
        result = self.run_steps()
        self.assertEqual([s.status for s in result.steps][2:], [SKIPPED, SKIPPED])
        self.assertEqual([s.step_id for s in result.steps], ["width", "too_wide", "after", "4"])
        self.assertEqual(len(result.failed), 1)
        self.assertEqual(len(result.skipped), 2)
        error = result.steps[1].error
        self.assertEqual(error["code"], "PARAM_OUT_OF_RANGE")
        self.assertEqual((error["step_id"], error["step_index"], error["kind"]), ("too_wide", 2, "PARAM.SET"))
        self.assertEqual(error["object"], "Width")
        self.assertIn("Width", error["parameters"])
        self.assertIsNone(result.steps[0].error)
        payload = result.to_dict()
        self.assertEqual(payload["error"]["step_id"], "too_wide")
        self.assertEqual(payload["skipped"], 2)
        self.assertEqual(payload["steps"][1]["error"]["code"], "PARAM_OUT_OF_RANGE")
        self.assertEqual(payload["steps"][2]["message"], "not run: step too_wide failed")
        self.assertEqual(payload["steps"][1]["error_code"], "INVALID_INPUT")  # the legacy field is kept

    def test_a_missing_parameter_is_a_missing_reference(self):
        result = JobManager(self.facade).run([JobStep("PARAM.SET", {"parameter": "nope", "value": Quantity(1.0, "mm")},
                                                      step_id="s")])
        self.assertEqual(result.steps[0].error["code"], "MISSING_REFERENCE")
        self.assertEqual(result.steps[0].error["step_id"], "s")


class TestInvalidSince(unittest.TestCase):
    def test_the_root_of_the_bad_chain(self):
        entries = [
            {"id": "Sketch", "valid": True, "failed_checks": [], "children": []},
            {"id": "Pad", "valid": False, "failed_checks": ["self_intersecting"], "children": ["Sketch"]},
            {"id": "Fillet", "valid": False, "failed_checks": ["recompute_failed"], "children": ["Pad"]},
            {"id": "Other", "valid": True, "failed_checks": [], "children": []},
            {"id": "Blocked", "valid": None, "children": ["Fillet"]},
        ]
        mark_invalid_since(entries)
        by_id = {e["id"]: e for e in entries}
        self.assertEqual(by_id["Fillet"]["invalid_since"], "Pad")
        self.assertEqual(by_id["Pad"]["invalid_since"], "Pad")
        self.assertIsNone(by_id["Other"].get("invalid_since"))
        self.assertEqual(by_id["Blocked"]["invalid_since"], "Pad")  # never rebuilt: blocked by its input
        self.assertEqual(set(CHECKS) >= {"not_closed", "self_intersecting", "zero_volume", "tolerance_above_limit"},
                         True)


if __name__ == "__main__":
    unittest.main()
