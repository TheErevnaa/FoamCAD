# SPDX-License-Identifier: LGPL-2.1-or-later
"""The design-point plan's shape is its safety property (Master Plan 18.5).

`design_point_plan` has to put publication last, so a point that fails
validation stops before it can publish. These tests pin that ordering and the
option switches that change the plan. Runs without FoamCAD.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent.job import JobStep  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.study import (  # noqa: E402
    DesignSpace,
    DesignVariable,
    design_point_plan,
    schedule,
    sweep,
)
from foamcad.study.plan import PLAN_OPERATIONS  # noqa: E402


def _point():
    space = DesignSpace()
    space.declare(
        DesignVariable(
            export_name="duct_width", param_id="p_width", unit="mm",
            minimum=10.0, maximum=50.0,
        )
    )
    return space, schedule(space, sweep({"duct_width": 20.0}, "duct_width", [30.0])).points[0]


def _ids(steps):
    return [step.command_id for step in steps]


class TestDesignPointPlan(unittest.TestCase):
    def setUp(self):
        self.space, self.point = _point()

    def test_default_plan_is_the_declared_operations_in_order(self):
        steps = design_point_plan(self.point, space=self.space, output_root="out")
        self.assertEqual(_ids(steps), list(PLAN_OPERATIONS))

    def test_regenerate_carries_values_with_their_units(self):
        steps = design_point_plan(self.point, space=self.space, output_root="out")
        values = steps[0].params["values"]
        self.assertEqual(values["duct_width"], Quantity(30.0, "mm"))
        self.assertIn(self.point.point_id, steps[0].note)

    def test_publication_goes_to_the_points_own_directory(self):
        steps = design_point_plan(self.point, space=self.space, output_root="C:\\runs\\a")
        self.assertEqual(steps[-1].command_id, "PUB.PUBLISH_PACKAGE")
        self.assertEqual(steps[-1].params["output_dir"], "C:/runs/a/" + self.point.point_id)

    def test_domain_steps_run_after_regeneration_and_before_validation(self):
        domain = (JobStep("CFD.EXTRACT", {}), JobStep("CFD.ENCLOSURE", {}))
        steps = design_point_plan(
            self.point, space=self.space, output_root="out", domain_steps=domain
        )
        self.assertEqual(
            _ids(steps),
            ["PARAM.REGENERATE", "CFD.EXTRACT", "CFD.ENCLOSURE", "SEM.VALIDATE",
             "PUB.VALIDATE_PACKAGE", "PUB.PUBLISH_PACKAGE"],
        )

    def test_screening_plan_validates_without_publishing(self):
        steps = design_point_plan(self.point, space=self.space, publish=False)
        self.assertEqual(_ids(steps), ["PARAM.REGENERATE", "SEM.VALIDATE", "PUB.VALIDATE_PACKAGE"])

    def test_package_validation_is_kept_when_name_validation_is_off(self):
        steps = design_point_plan(
            self.point, space=self.space, output_root="out", validate_names=False
        )
        self.assertEqual(
            _ids(steps), ["PARAM.REGENERATE", "PUB.VALIDATE_PACKAGE", "PUB.PUBLISH_PACKAGE"]
        )

    def test_a_publishing_plan_without_an_output_root_is_refused(self):
        with self.assertRaisesRegex(ValueError, "output_root"):
            design_point_plan(self.point, space=self.space)


if __name__ == "__main__":
    unittest.main()
