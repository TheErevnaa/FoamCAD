# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2303 / BUG-2305: a formula names a parameter the way it was registered. Plain CPython."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.param import Parameter, ParameterRegistry, dependencies, new_parameter_id  # noqa: E402
from foamcad.param import formula as F  # noqa: E402
from foamcad.semantic import NameTriple  # noqa: E402

#: the names the register lists as failing (BUG-2303), plus ones that always worked
NAMES = ["R", "A", "K", "N", "T", "C", "F", "V", "W", "L", "Rv", "Pa", "r_", "rr", "x1", "r0", "xx", "m"]


def param(name, **kw):
    kw.setdefault("value", 2.0)
    kw.setdefault("default", 2.0)
    return Parameter(param_id=new_parameter_id(), names=NameTriple.from_display(name), **kw)


class FormulaNames(unittest.TestCase):
    def test_every_listed_name_can_be_used_in_a_formula(self):
        for name in NAMES:
            with self.subTest(name=name):
                reg = ParameterRegistry()
                reg.add(param(name))
                export = reg.find_by_export_name(NameTriple.from_display(name).export_name).export_name
                reg.add(param("Out", formula=f"2*{name}", dimension="scalar", value=0.0, default=0.0))
                self.assertEqual(reg.evaluate()["out"], 4.0)
                self.assertEqual(dependencies(f"2*{name}"), {export})

    def test_the_export_name_and_the_display_name_mean_the_same_parameter(self):
        reg = ParameterRegistry()
        reg.add(param("R"))
        reg.add(param("Rn", formula="0.5*R", dimension="scalar", value=0.0, default=0.0))
        reg.add(param("Rm", formula="0.5*r", dimension="scalar", value=0.0, default=0.0))
        values = reg.evaluate()
        self.assertEqual((values["rn"], values["rm"]), (1.0, 1.0))

    def test_an_unknown_name_still_fails_and_lists_the_defined_ones(self):
        reg = ParameterRegistry()
        reg.add(param("R"))
        reg.add(param("Q", formula="2*Zed", dimension="scalar", value=0.0, default=0.0))
        with self.assertRaises(Exception) as ctx:
            reg.evaluate()
        self.assertIn("zed", str(ctx.exception))
        self.assertIn("r", str(ctx.exception))

    def test_a_long_formula_of_readable_names_is_accepted(self):
        # BUG-2733: 40 terms of a 30-character name (1317 characters) used to exceed the 1000-character cap
        reg = ParameterRegistry()
        reg.add(param("a_very_readable_parameter_name"))
        long_formula = " + ".join(["a_very_readable_parameter_name"] * 40)
        reg.add(param("Sum", formula=long_formula, dimension="scalar", value=0.0, default=0.0))
        self.assertEqual(reg.evaluate()["sum"], 80.0)
        with self.assertRaises(F.FormulaError):
            F.dependencies("1+" * 2000 + "1")

    def test_functions_and_constants_are_not_parameters(self):
        self.assertEqual(dependencies("sqrt(R) + pi"), {"r"})
        self.assertEqual(F.canonical_name("inletMain"), "inlet_main")


if __name__ == "__main__":
    unittest.main()
