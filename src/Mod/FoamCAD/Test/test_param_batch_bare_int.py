# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3150 (PLAN-024 4-D): PARAM.REGISTER.BATCH refuses a bare integer value as it refuses a bare float.

The batch checked ``isinstance(value, float)`` only, so ``{"name": "gw", "value": 40}`` registered a unit-less
40 while ``40.0`` was refused with the unit reason (and the panel's batch box refuses "gw = 40"). A flag is still a
flag: ``True`` is not a number here. Runs without FoamCAD (the fake document of test_param_fix_1fg).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.facade import Actor, Quantity  # noqa: E402
from test_param_fix_1fg import _Case  # noqa: E402


class TestBatchBareInteger(_Case):
    def test_a_bare_integer_value_is_refused_with_the_unit_reason(self):
        result = self.run_command("PARAM.REGISTER.BATCH", Actor.AGENT, parameters=[{"name": "gw", "value": 40}])
        self.refused(result, "parameters[0]", "bare number", "Quantity")
        registry = getattr(self.regions, "__foamcad_parameters__", None)
        self.assertTrue(registry is None or registry.find_by_export_name("gw") is None)

    def test_bare_integer_bounds_are_refused_too(self):
        for key in ("default", "minimum", "maximum"):
            entry = {"name": "gw", "value": Quantity(40.0, "mm"), key: 10}
            self.refused(self.run_command("PARAM.REGISTER.BATCH", Actor.AGENT, parameters=[entry]), "bare number")

    def test_the_float_and_the_integer_get_the_same_reason(self):
        a = self.run_command("PARAM.REGISTER.BATCH", Actor.AGENT, parameters=[{"name": "gw", "value": 40}])
        b = self.run_command("PARAM.REGISTER.BATCH", Actor.AGENT, parameters=[{"name": "gw", "value": 40.0}])
        self.assertEqual(a.message.replace("(40)", "(40.0)"), b.message)

    def test_a_quantity_and_a_flag_still_register(self):
        self.ok("PARAM.REGISTER.BATCH", Actor.AGENT, parameters=[
            {"name": "gw", "value": Quantity(40, "mm"), "may_change_topology": True}])
        self.assertAlmostEqual(self.registry().find_by_export_name("gw").value, 40.0)


if __name__ == "__main__":
    unittest.main()
