# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-51: the surfacing recipes are well-formed workflows that MCP publishes (no FoamCAD needed).

`mcp_surfacing_check.py` builds them; this checks their shape: every step is a
declared operation with declared keys, references only earlier steps, and
survives the workflow round trip that `workflow_put` does.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.agent import mcp  # noqa: E402
from foamcad.agent.codec import FaceQuery  # noqa: E402
from foamcad.agent.examples import surfacing_corpus  # noqa: E402
from foamcad.agent.workflow import WorkflowService  # noqa: E402
from foamcad.facade.params import DECLARED  # noqa: E402

NAMES = ['S01 Car body from a curve network', 'S02 Aircraft fairing',
         'S03 Duct with G2 transitions', 'S04 Fill a hole G1 to its surroundings']


def walk(value):
    yield value
    if isinstance(value, dict):
        for item in value.values():
            yield from walk(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from walk(item)


class SurfacingCorpus(unittest.TestCase):
    def setUp(self):
        self.corpus = surfacing_corpus()

    def test_the_four_planned_recipes(self):
        self.assertEqual(list(self.corpus), NAMES)

    def test_every_step_is_a_declared_operation_with_declared_keys(self):
        for name, steps in self.corpus.items():
            for step in steps:
                with self.subTest(recipe=name, step=step.step_id):
                    self.assertIn(step.command_id, DECLARED)
                    self.assertLessEqual(set(step.params), DECLARED[step.command_id])

    def test_steps_round_trip_and_reference_only_earlier_steps(self):
        for name, steps in self.corpus.items():
            with self.subTest(recipe=name):
                decoded = WorkflowService.validate_steps([s.to_dict() for s in steps])
                self.assertEqual([s.to_dict() for s in decoded], [s.to_dict() for s in steps])

    def test_subelements_are_queries_not_guessed_names(self):
        queries = [v for steps in self.corpus.values() for s in steps for v in walk(s.params)
                   if isinstance(v, FaceQuery)]
        self.assertTrue(queries)
        self.assertTrue(all(q.form == 'dotted' for q in queries))
        for q in queries:
            if q.query['type'] == 'edge':
                self.assertLess(q.query['min_length'], q.query['max_length'])

    def test_the_recipes_exercise_the_surfacing_operations(self):
        ops = {s.command_id for steps in self.corpus.values() for s in steps}
        self.assertLessEqual({'CAD.CURVE.CREATE', 'CAD.SURFACE.NETWORK', 'CAD.SURFACE.THICKEN', 'CAD.LOFT',
                              'CAD.SURFACE.BLEND', 'CAD.SURFACE.TRIM', 'CAD.SURFACE.FILL',
                              'CAD.SURFACE.CONTINUITY'}, ops)

    def test_mcp_publishes_them_as_workflow_examples(self):
        published = mcp._examples()
        for name in NAMES:
            self.assertIn(name, published)


if __name__ == "__main__":
    unittest.main()
