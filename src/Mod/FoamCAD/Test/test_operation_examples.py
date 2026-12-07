# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-53: every surfacing-plan operation publishes a runnable example (no FoamCAD needed).

`mcp_operation_examples_check.py` runs them over the stdio MCP; this checks
that each plan operation has a recipe ending with it, that every step uses
declared keys only, and that the recipe survives the workflow round trip.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.agent import mcp  # noqa: E402
from foamcad.agent.codec import OutputRef, resolve_step  # noqa: E402
from foamcad.agent.examples import operation_examples  # noqa: E402
from foamcad.agent.workflow import WorkflowService  # noqa: E402
from foamcad.facade.params import DECLARED  # noqa: E402

#: The operations the surfacing plan adds or reworks (FOAMCAD_SURFACE_MODELING_PLAN.md).
PLAN_OPS = (
    'CAD.BATCH', 'CAD.CURVATURE', 'CAD.CURVE.ANALYZE', 'CAD.CURVE.BLEND', 'CAD.CURVE.CREATE', 'CAD.CURVE.EDIT',
    'CAD.CURVE.INTERSECT', 'CAD.CURVE.PROJECT', 'CAD.FILLET.VARIABLE', 'CAD.LOFT', 'CAD.MEASURE',
    'CAD.REFERENCE.IMAGE', 'CAD.SHELL', 'CAD.SKETCH.CREATE', 'CAD.SURFACE.BLEND', 'CAD.SURFACE.CONTINUITY',
    'CAD.SURFACE.DEVIATION', 'CAD.SURFACE.EDIT', 'CAD.SURFACE.EXTEND', 'CAD.SURFACE.FILL', 'CAD.SURFACE.MATCH',
    'CAD.SURFACE.NETWORK', 'CAD.SURFACE.OFFSET', 'CAD.SURFACE.SEW', 'CAD.SURFACE.SYMMETRIC', 'CAD.SURFACE.THICKEN',
    'CAD.SURFACE.TRIM', 'CAD.SWEEP',
)


class OperationExamples(unittest.TestCase):
    def setUp(self):
        self.published = mcp._examples()

    def test_every_plan_operation_has_a_recipe_ending_with_it(self):
        for op in PLAN_OPS:
            with self.subTest(op=op):
                example = mcp._example_workflow(op, self.published)
                self.assertIsNotNone(example)
                self.assertEqual(example['steps'][-1]['command_id'], op)

    def test_the_recipes_are_published_and_named_for_their_operation(self):
        for name, steps in operation_examples().items():
            self.assertIn(name, self.published)
            self.assertEqual(name, 'Op ' + steps[-1].command_id)

    def test_every_step_uses_declared_keys_and_round_trips(self):
        for name, steps in operation_examples().items():
            with self.subTest(recipe=name):
                for step in steps:
                    self.assertLessEqual(set(step.params), DECLARED[step.command_id], step.step_id)
                for child in steps[-1].params.get('steps', ()):  # CAD.BATCH children
                    self.assertLessEqual(set(child['params']), DECLARED[child['operation']], child['id'])
                decoded = WorkflowService.validate_steps([s.to_dict() for s in steps])
                self.assertEqual([s.to_dict() for s in decoded], [s.to_dict() for s in steps])


class BatchChildren(unittest.TestCase):
    """BUG-150: inside a workflow, a CAD.BATCH child may name an earlier child by OutputRef."""

    def batch(self, ref):
        from foamcad.agent.job import JobStep
        return JobStep('CAD.BATCH', {'steps': [
            {'id': 'a', 'operation': 'CAD.PRIMITIVE.CREATE', 'params': {'name': 'A'}},
            {'id': 'f', 'operation': 'CAD.BOOLEAN.FUSE', 'params': {'base': OutputRef('a'), 'tool': ref}}]},
            step_id='batch')

    def test_a_workflow_accepts_batch_local_refs_and_refuses_unknown_ones(self):
        from foamcad.agent.job import JobStep
        tool = JobStep('CAD.PRIMITIVE.CREATE', {'name': 'T'}, step_id='T')
        WorkflowService.validate_steps([tool.to_dict(), self.batch(OutputRef('T')).to_dict()])
        with self.assertRaisesRegex(ValueError, 'nope'):
            WorkflowService.validate_steps([tool.to_dict(), self.batch(OutputRef('nope')).to_dict()])
        with self.assertRaisesRegex(ValueError, 'a'):  # outside the batch its child ids mean nothing
            WorkflowService.validate_steps([self.batch(OutputRef('T')).to_dict(), tool.to_dict(),
                                            JobStep('CAD.MEASURE', {'target': OutputRef('a')}).to_dict()])

    def test_resolution_keeps_batch_local_refs_for_the_batch(self):
        from types import SimpleNamespace
        step = self.batch(OutputRef('T'))
        resolved = resolve_step(step.command_id, step.params, {'T': [SimpleNamespace(identifier='Tool')]})
        self.assertEqual(resolved['steps'][1]['params'], {'base': OutputRef('a'), 'tool': 'Tool'})
        with self.assertRaisesRegex(ValueError, 'Unavailable output a'):
            resolve_step('CAD.MEASURE', {'target': OutputRef('a')}, {})


if __name__ == "__main__":
    unittest.main()
