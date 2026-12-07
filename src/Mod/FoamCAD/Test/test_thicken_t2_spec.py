# SPDX-License-Identifier: LGPL-2.1-or-later
"""Thicken T2 spec and MCP contract (Plan/artifacts/thicken-t2-20261013, BUG-291/292/293).

CAD.SURFACE.THICKEN takes offset1 / offset2 / reverse (CATIA First Offset, Second Offset, Reverse
Direction) or the legacy thickness / side; the rules, bounds and typed refusals are checked here
without FoamCAD. Runtime evidence over the MCP server: spec-mcp/lane_b_mcp.py.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent.codec import OutputRef  # noqa: E402
from foamcad.agent.job import JobStep, StepOutcome  # noqa: E402
from foamcad.agent.discovery import declared_parameters  # noqa: E402
from foamcad.agent.workflow import WorkflowService  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402
from foamcad.facade import history, params  # noqa: E402
from foamcad.facade.params import RULES, SPEC, InvalidParameter  # noqa: E402

OP = "CAD.SURFACE.THICKEN"


def mm(value):
    return Quantity(value, "mm")


def call(**extra):
    return {"source": ["Src.Face1"], **extra}


class ThickenSpec(unittest.TestCase):
    def accepted(self, **extra):
        params.check(OP, call(**extra))

    def refused(self, fragment, **extra):
        with self.assertRaises(InvalidParameter) as caught:
            params.check(OP, call(**extra))
        self.assertIn(fragment, str(caught.exception))
        self.assertEqual(caught.exception.error_code, "INVALID_INPUT")

    def test_keys_and_required(self):
        self.assertEqual(set(SPEC[OP]), {"name", "offset1", "offset2", "reverse", "side",
                                         "source", "thickness", "tolerance", "walls", "wall_direction", "result", "target",
                                         "face_offsets", "replace"})
        self.assertEqual([k for k, p in SPEC[OP].items() if p.required], ["source"])
        text = " ".join(p.description for p in SPEC[OP].values())
        for words in ("First Offset", "Second Offset", "Reverse Direction"):
            self.assertIn(words, text)

    def test_valid_forms(self):
        self.accepted(thickness=mm(1))
        self.accepted(thickness=mm(2), side="symmetric")
        self.accepted(offset1=mm(1))
        self.accepted(offset1=mm(2), offset2=mm(-1), reverse=True)
        self.accepted(offset1=mm(-0.5), offset2=mm(1), tolerance=mm(0.1))

    def test_exactly_one_of_thickness_and_offset1(self):
        self.refused("exactly one of thickness / offset1")
        self.refused("exactly one of thickness / offset1", thickness=mm(1), offset1=mm(1))

    def test_side_only_with_thickness(self):
        self.refused("side only together with thickness", offset1=mm(1), side="normal")

    def test_offset2_and_reverse_only_with_offset1(self):
        self.refused("offset2 only together with offset1", thickness=mm(1), offset2=mm(1))
        self.refused("reverse only together with offset1", thickness=mm(1), reverse=False)
        self.refused("exactly one of", offset2=mm(1))

    def test_solid_thicker_than_tolerance(self):
        self.refused("greater than tolerance", offset1=mm(1), offset2=mm(-1))
        self.refused("greater than tolerance", offset1=mm(0.01))  # equal to the default tolerance
        self.refused("greater than tolerance", offset1=mm(0.5), tolerance=mm(0.6))
        self.refused("greater than tolerance", thickness=Quantity(1e-300, "mm"))
        self.accepted(offset1=Quantity(0.02, "mm"))
        self.accepted(offset1=Quantity(1, "cm"), tolerance=mm(9.99))  # units are converted

    def test_bounds_in_the_published_schema(self):
        from foamcad.facade.params import json_schema

        for key in ("thickness", "tolerance"):
            self.assertEqual(json_schema(OP, key)["properties"]["value"]["exclusiveMinimum"], 0, key)
        for key in ("offset1", "offset2"):
            self.assertEqual(json_schema(OP, key)["properties"]["value"], {"type": "number"}, key)
        self.refused("must be a positive length", thickness=mm(0))
        self.refused("must be a positive length", thickness=mm(-1))
        self.refused("must be a positive length", offset1=mm(1), tolerance=mm(0))

    def test_reverse_is_a_strict_boolean_and_null_is_absent(self):
        self.refused("reverse must be true or false", offset1=mm(1), reverse=1)
        self.refused("side must be", thickness=mm(1), side=" normal ")
        # Null is absent, as for every optional key (round-3 NEW-11).
        self.accepted(offset1=mm(1), reverse=None, offset2=None, tolerance=None)
        self.accepted(thickness=mm(1), side=None, tolerance=None, offset2=None, reverse=None)
        self.refused("exactly one of", thickness=None, offset1=None)
        self.accepted(thickness=mm(1), side="Symmetric")
        self.accepted(offset1=mm(1), reverse=False)

    def test_source_takes_faces_not_edges_or_vertices(self):
        for bad in ("Src.Edge1", "Src.Vertex1", ["Src.Edge2"], ["Src.Face1", "Src.Vertex3"]):
            with self.assertRaises(InvalidParameter, msg=bad):
                params.check(OP, {"source": bad, "thickness": mm(1)})
        for good in ("Src", "Src.Face12", ["Src", "Other.Face3"]):
            params.check(OP, {"source": good, "thickness": mm(1)})
        pattern = json.dumps(params.json_schema(OP, "source"))
        self.assertNotIn("Edge", pattern)
        self.assertNotIn("Vertex", pattern)

    def test_rules_published_in_discovery(self):
        declared = declared_parameters(OP)
        self.assertEqual(declared["required"], ["source"])
        self.assertEqual(declared["conditional"][:4], [
            "exactly one of thickness / offset1", "side only with thickness",
            "offset2 only with offset1", "reverse only with offset1"])
        self.assertEqual(len(declared["input_schema"]["allOf"]), 9)   # T2 5, T4 / T5 / T6 4 more (fix round 2 dropped the walls-with-face_offsets rule)
        json.dumps(declared)  # every fragment is JSON


class RecipeValidation(unittest.TestCase):
    """BUG-291: a bad step is refused when the recipe is put, typed."""

    @staticmethod
    def step(**given):
        return [JobStep(OP, {"source": ["Src.Face1"], **given}, step_id="s0").to_dict()]

    def refused(self, fragment, **given):
        with self.assertRaises(InvalidParameter) as caught:
            WorkflowService.validate_steps(self.step(**given))
        self.assertIn(fragment, str(caught.exception))
        self.assertIn("step s0", str(caught.exception))
        self.assertEqual(caught.exception.error_code, "INVALID_INPUT")

    def test_bad_input_is_refused_at_put(self):
        self.refused("does not accept parameter(s) ['foo']", thickness=mm(1), foo=1)
        self.refused("must be a positive length", thickness=mm(0))
        self.refused("exactly one of thickness / offset1", thickness=mm(1), offset1=mm(1))
        self.refused("side only together with thickness", offset1=mm(1), side="normal")
        self.refused("greater than tolerance", offset1=mm(0.005))
        self.refused("bare number", thickness=1.0)

    def test_valid_and_pending_steps_pass(self):
        WorkflowService.validate_steps(self.step(offset1=mm(1), offset2=mm(0.5), reverse=True))
        steps = [JobStep("CAD.PRIMITIVE.CREATE", {"kind": "box", "length": mm(1), "width": mm(1),
                                                   "height": mm(1)}, step_id="a").to_dict(),
                 JobStep(OP, {"source": [OutputRef("a", 0)], "offset1": mm(1)}, step_id="b").to_dict()]
        WorkflowService.validate_steps(steps)

    def test_missing_keys_are_left_to_execution(self):
        # a draft step may still be completed by a later edit; nothing given contradicts the spec
        WorkflowService.validate_steps([JobStep("CAD.PRIMITIVE.CREATE", {}, step_id="s0").to_dict()])
        WorkflowService.validate_steps(self.step(thickness=mm(1)))
        # ...but a step naming neither thickness nor offset1 can never run
        with self.assertRaises(InvalidParameter):
            WorkflowService.validate_steps(self.step(source="Patch"))

    def test_a_pending_value_is_not_type_checked_but_counts_as_given(self):
        steps = [JobStep("CAD.PRIMITIVE.CREATE", {"kind": "box", "length": mm(1), "width": mm(1),
                                                   "height": mm(1)}, step_id="a").to_dict(),
                 JobStep(OP, {"source": [OutputRef("a", 0)], "thickness": mm(1), "offset2": mm(1)},
                         step_id="b").to_dict()]
        with self.assertRaises(InvalidParameter) as caught:
            WorkflowService.validate_steps(steps)
        self.assertIn("offset2 only together with offset1", str(caught.exception))


class StepRefusalCode(unittest.TestCase):
    def test_step_outcome_carries_error_code(self):
        outcome = StepOutcome(1, OP, "ROLLED_BACK", False, error_code="INVALID_INPUT")
        self.assertEqual(outcome.to_dict()["error_code"], "INVALID_INPUT")
        self.assertEqual(StepOutcome(1, OP, "COMMITTED", True).to_dict()["error_code"], "")


class _Document:
    def __init__(self, execution):
        self.FoamCADWorkflow = json.dumps({"schema_version": 1, "execution": execution})
        self.saved = []

    def save(self):
        self.saved.append(json.loads(self.FoamCADWorkflow).get("execution"))


class SavedFileHasNoLiveExecution(unittest.TestCase):
    """BUG-293: a step that saves must not leave the file with a "ready" run."""

    def test_ready_execution_is_left_out_of_the_saved_file_and_kept_in_the_document(self):
        live = {"status": "ready", "next_step": 0, "run_id": "r"}
        document = _Document(live)
        before = document.FoamCADWorkflow
        with history._without_live_execution(document):
            document.save()
        self.assertEqual(document.saved, [{}])
        self.assertEqual(document.FoamCADWorkflow, before)

    def test_paused_is_left_out_too_and_finished_runs_are_kept(self):
        for status, expected in (("paused", {}), ("completed", {"status": "completed"}),
                                 ("cancelled", {"status": "cancelled"})):
            document = _Document({"status": status})
            with history._without_live_execution(document):
                document.save()
            self.assertEqual(document.saved, [expected], status)

    def test_no_execution_and_no_property(self):
        document = _Document({})
        with history._without_live_execution(document):
            document.save()
        self.assertEqual(document.saved, [{}])
        with history._without_live_execution(types_namespace()):
            pass


def types_namespace():
    import types
    return types.SimpleNamespace()


class ThickenCallerInputIsTyped(unittest.TestCase):
    """NEW-W2-10: every refusal of the wave-2 keys carries INVALID_INPUT (or MISSING_REFERENCE), never ''."""

    def spec_refused(self, **extra):
        with self.assertRaises(InvalidParameter) as caught:
            params.check(OP, call(offset1=mm(1), **extra))
        self.assertEqual(caught.exception.error_code, "INVALID_INPUT")

    def test_static_rules_refuse_at_the_spec(self):
        self.spec_refused(result="new", target="Tgt")                      # target only with add / cut
        self.spec_refused(walls="normal", wall_direction=[0, 0, 1])        # wall_direction only with direction
        self.spec_refused(walls=" normal")                                 # a padded enum value
        self.spec_refused(result=" add", target="Tgt")
        params.check(OP, call(offset1=mm(1), result="ADD", target="Tgt"))  # case is still free
        params.check(OP, call(offset1=mm(1), walls="Direction", wall_direction="Z"))

    def test_option_parsers_type_what_they_refuse(self):
        from foamcad.cad import surface_utils as su  # noqa: PLC0415
        # (a zero wall_direction needs the FoamCAD vector: covered by the MCP fuzz lane, lane_b_w2.py)
        cases = [({"offset1": mm(1), "walls": "x"}, su.thicken_options),
                 ({"offset1": mm(1), "walls": "direction"}, su.thicken_options),
                 ({"result": "add", "target": ["T"]}, su.result_options),
                 ({"result": "fuse", "target": "T"}, su.result_options)]
        for given, parse in cases:
            with self.assertRaises(Exception) as caught:
                su._caller_input(parse, given)
            self.assertEqual(caught.exception.error_code, "INVALID_INPUT", given)


if __name__ == "__main__":
    unittest.main()
