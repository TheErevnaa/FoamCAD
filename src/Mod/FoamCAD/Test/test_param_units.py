# SPDX-License-Identifier: LGPL-2.1-or-later
"""Unit-aware parameter expressions (CR-06 / PM-4).

A formula is arithmetic over named parameters *and* unit literals ("10 mm",
"45 deg"). Every value carries a dimension (length, angle, area, volume,
scalar); a sum of a length and an angle is refused when the formula is defined,
a cycle is refused with its path, and a range is enforced on driven values too.

Plain CPython; the facade tests reuse `test_param._Param`'s fake document.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.facade import LifecycleState, Quantity  # noqa: E402
from foamcad.param import (  # noqa: E402
    FormulaError,
    Parameter,
    ParameterError,
    ParameterRegistry,
    dependencies,
    new_parameter_id,
)
from foamcad.param import formula as F  # noqa: E402
from foamcad.semantic import NameTriple  # noqa: E402

from test_param import _Param  # noqa: E402


def param(name, **kw) -> Parameter:
    kw.setdefault("value", 1.0)
    kw.setdefault("default", 1.0)
    return Parameter(
        param_id=new_parameter_id(), names=NameTriple.from_display(name), **kw
    )


LENGTH = (1, 0)
ANGLE = (0, 1)
SCALAR = (0, 0)


class TestGrammar(unittest.TestCase):
    def ev(self, text, **scope):
        return F.evaluate_typed(text, scope)

    def test_arithmetic_and_functions(self):
        self.assertEqual(self.ev("(1 + 2) * 3 - 4 / 2")[0], 7.0)
        self.assertEqual(self.ev("min(3, 2, 5) + max(1, 4) + abs(-2)")[0], 8.0)
        self.assertAlmostEqual(self.ev("sqrt(16) + pi")[0], 4 + math.pi)

    def test_unit_literals_convert_to_canonical(self):
        self.assertEqual(self.ev("10 mm"), (10.0, LENGTH))
        self.assertAlmostEqual(self.ev("1 in")[0], 25.4)
        self.assertAlmostEqual(self.ev("2 m")[0], 2000.0)
        self.assertEqual(self.ev("45 deg"), (45.0, ANGLE))
        self.assertAlmostEqual(self.ev("1 rad")[0], 180 / math.pi)

    def test_dimension_algebra(self):
        self.assertEqual(self.ev("2 mm * 3 mm"), (6.0, (2, 0)))
        self.assertEqual(self.ev("2 mm * 3 mm * 4 mm"), (24.0, (3, 0)))
        self.assertEqual(self.ev("6 mm / 3 mm"), (2.0, SCALAR))
        self.assertEqual(self.ev("sqrt(4 mm * 1 mm)")[1], LENGTH)

    def test_trig_takes_an_angle_and_returns_a_scalar(self):
        value, dims = self.ev("sin(90 deg)")
        self.assertAlmostEqual(value, 1.0)
        self.assertEqual(dims, SCALAR)
        self.assertAlmostEqual(self.ev("cos(1 rad)")[0], math.cos(1.0))
        self.assertAlmostEqual(self.ev("tan(45 deg)")[0], 1.0)

    def test_length_plus_angle_is_refused_naming_both(self):
        with self.assertRaises(FormulaError) as ctx:
            self.ev("10 mm + 45 deg")
        self.assertIn("length", str(ctx.exception))
        self.assertIn("angle", str(ctx.exception))

    def test_bare_number_literal_takes_the_other_sides_unit(self):
        # BUG-600: as in SolidWorks, a bare number next to a length/angle is read in the stored unit (mm, deg)
        self.assertEqual(self.ev("w + 10", w=(5.0, LENGTH)), (15.0, LENGTH))
        self.assertEqual(self.ev("10 - w", w=(5.0, LENGTH)), (5.0, LENGTH))
        self.assertEqual(self.ev("max(w, 8)", w=(5.0, LENGTH)), (8.0, LENGTH))
        self.assertEqual(self.ev("w > 4", w=(5.0, LENGTH))[0], True)

    def test_a_computed_or_mixed_scalar_is_still_refused(self):
        with self.assertRaises(FormulaError):
            self.ev("w + s", w=(5.0, LENGTH), s=(2.0, SCALAR))  # a scalar parameter is not a bare literal
        with self.assertRaises(FormulaError):
            self.ev("w + (2 * 3)", w=(5.0, LENGTH))  # only a literal adopts, not an expression
        with self.assertRaises(FormulaError):
            self.ev("w * 1 deg + 1", w=(5.0, LENGTH))  # length*angle has no single unit to read 1 in

    def test_sin_of_a_length_is_refused(self):
        with self.assertRaises(FormulaError):
            self.ev("sin(3 mm)")

    def test_comparing_length_to_angle_is_refused(self):
        with self.assertRaises(FormulaError):
            self.ev("1 mm < 1 deg")

    def test_dependencies_ignore_unit_names(self):
        self.assertEqual(dependencies("2 * width + 10 mm"), {"width"})
        self.assertEqual(dependencies("1 in + w"), {"w"})

    def test_min_max_mix_dimensions_refused(self):
        with self.assertRaises(FormulaError):
            self.ev("min(1 mm, 1 deg)")

    def test_no_python_escape(self):
        for bad in ("__import__('os')", "a.b", "[1]", "lambda: 1", "x[0]",
                    "(1).real", "'s'"):
            with self.assertRaises(FormulaError, msg=bad):
                self.ev(bad, a=(1.0, SCALAR), x=(1.0, SCALAR))

    def test_evaluator_does_not_call_eval(self):
        src = (Path(__file__).resolve().parents[1] / "foamcad" / "param" / "formula.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        self.assertNotIn("eval(compile", code)
        self.assertNotIn("exec(", code)

    def test_huge_power_refused(self):
        with self.assertRaises(FormulaError):
            self.ev("2 ** w", w=(1000.0, SCALAR))

    def test_legacy_evaluate_still_untyped(self):
        self.assertEqual(F.evaluate("a + 1", {"a": 2.0}), 3.0)
        self.assertEqual(F.evaluate("a < 3 and a > 1", {"a": 2.0}), True)
        with self.assertRaises(FormulaError):
            F.evaluate("a + b", {"a": 1.0})


class TestUnitTables(unittest.TestCase):
    def test_tables_match_cad_units(self):
        from foamcad.cad import units
        from foamcad.param import dimensions
        ascii_len = {k: v for k, v in units._LENGTH_TO_MM.items() if k.isascii() and k.isidentifier()}
        ascii_ang = {k: v for k, v in units._ANGLE_TO_DEG.items() if k.isascii() and k.isidentifier()}
        self.assertEqual(dimensions._LENGTH_TO_MM, ascii_len)
        self.assertEqual(dimensions._ANGLE_TO_DEG, ascii_ang)

    def test_param_imports_before_cad(self):
        import subprocess
        code = "import sys; sys.path.insert(0, %r); import foamcad.param; import foamcad.agent.persistence" % str(Path(__file__).resolve().parents[1])
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr[-400:])


class TestRegistryDimensions(unittest.TestCase):
    def setUp(self):
        self.reg = ParameterRegistry()

    def add(self, name, **kw):
        p = param(name, **kw)
        self.reg.add(p)
        return p

    def test_length_formula_evaluates_with_unit_literal(self):
        self.add("Width", value=20.0, dimension="length", unit="mm")
        box = self.add("Box length", dimension="length", formula="2*width + 10 mm")
        values = self.reg.evaluate()
        self.assertAlmostEqual(values["box_length"], 50.0)
        self.assertEqual(box.dimension, "length")

    def test_inches_driver_gives_60_8(self):
        self.add("Width", value=1 * 25.4, dimension="length")
        self.add("Box length", dimension="length", formula="2*width + 10 mm")
        self.assertAlmostEqual(self.reg.evaluate()["box_length"], 60.8)

    def test_mismatch_refused_at_definition_and_registry_unchanged(self):
        self.add("Width", value=20.0, dimension="length")
        self.add("Tilt", value=10.0, dimension="angle")
        with self.assertRaises(ParameterError) as ctx:
            self.add("Bad", dimension="length", formula="width + tilt")
        self.assertIn("length", str(ctx.exception))
        self.assertIn("angle", str(ctx.exception))
        self.assertIsNone(self.reg.find_by_export_name("bad"))

    def test_formula_dimension_must_match_declared(self):
        self.add("Width", value=20.0, dimension="length")
        with self.assertRaises(ParameterError):
            self.add("Ratio", dimension="scalar", formula="width * 2")
        with self.assertRaises(ParameterError):
            self.add("Wrong", dimension="angle", formula="width * 2")
        self.add("Area", dimension="area", formula="width * width")
        self.add("Vol", dimension="volume", formula="width * width * width")
        self.add("Ratio2", dimension="scalar", formula="width / 4 mm")
        self.assertAlmostEqual(self.reg.evaluate()["area"], 400.0)

    def test_mismatch_via_replace_style_edit_refused(self):
        self.add("Width", value=20.0, dimension="length")
        other = self.add("Other", dimension="length", formula="width")
        other.formula = "width + 5 deg"
        with self.assertRaises(ParameterError):
            self.reg.validate()

    def test_cycle_refused_with_path(self):
        self.add("A", value=1.0, dimension="scalar")
        self.add("B", dimension="scalar", formula="a + 1")
        a = self.reg.find_by_export_name("a")
        a.formula = "b + 1"
        with self.assertRaises(ParameterError) as ctx:
            self.reg.validate()
        message = str(ctx.exception)
        self.assertIn("cycle", message)
        self.assertTrue("a -> b -> a" in message or "b -> a -> b" in message, message)

    def test_cycle_on_add_leaves_registry_unchanged(self):
        self.add("A", value=1.0, dimension="scalar", formula="b + 1")
        with self.assertRaises(ParameterError) as ctx:
            self.add("B", dimension="scalar", formula="a + 1")
        self.assertIn("->", str(ctx.exception))
        self.assertIsNone(self.reg.find_by_export_name("b"))

    def test_self_reference_is_a_cycle(self):
        with self.assertRaises(ParameterError) as ctx:
            self.add("A", dimension="scalar", formula="a + 1")
        self.assertIn("a -> a", str(ctx.exception))

    def test_forward_reference_still_allowed(self):
        self.add("Late", dimension="length", formula="early * 2")
        self.add("Early", value=3.0, dimension="length")
        self.assertEqual(self.reg.evaluate()["late"], 6.0)

    def test_driven_value_range_is_enforced(self):
        self.add("Width", value=20.0, dimension="length")
        self.add("Box", dimension="length", formula="2*width + 10 mm", maximum=60.0)
        values = self.reg.evaluate()
        self.assertEqual(self.reg.violations(values), [])
        self.reg.find_by_export_name("width").value = 40.0
        violations = self.reg.violations(self.reg.evaluate())
        self.assertEqual(len(violations), 1)
        self.assertIn("maximum", violations[0])

    def test_evaluation_order_is_deterministic_and_dependency_first(self):
        self.add("Z", value=1.0, dimension="scalar")
        self.add("A", dimension="scalar", formula="z + 1")
        self.add("M", value=2.0, dimension="scalar")
        names = [p.export_name for p in self.reg.evaluation_order()]
        self.assertEqual(names, ["m", "z", "a"])
        self.assertEqual(names, [p.export_name for p in self.reg.evaluation_order()])

    def test_round_trip_keeps_expression(self):
        self.add("Width", value=20.0, dimension="length", unit="mm")
        self.add("Box", dimension="length", formula="2*width + 10 mm", minimum=5.0)
        again = ParameterRegistry.from_dict(self.reg.to_dict())
        box = again.find_by_export_name("box")
        self.assertEqual(box.formula, "2*width + 10 mm")
        self.assertAlmostEqual(again.evaluate()["box"], 50.0)

    def test_infer_dimension(self):
        self.add("Width", value=20.0, dimension="length")
        self.add("Tilt", value=10.0, dimension="angle")
        self.assertEqual(self.reg.infer_dimension("2*width + 1 in"), "length")
        self.assertEqual(self.reg.infer_dimension("width / 1 mm"), "scalar")
        self.assertEqual(self.reg.infer_dimension("sin(tilt)"), "scalar")
        self.assertEqual(self.reg.infer_dimension("width * width"), "area")

    def test_row_error_reports_mismatch_and_range(self):
        from foamcad.param import row_errors
        self.add("Width", value=20.0, dimension="length")
        self.add("Box", dimension="length", formula="2*width + 10 mm", maximum=30.0)
        box = self.reg.find_by_export_name("box")
        box.value = 50.0
        errors = row_errors([p.to_dict() for p in self.reg])
        self.assertIn("maximum", errors["box"])
        self.assertEqual(errors.get("width", ""), "")


class TestCheckFormula(unittest.TestCase):
    ROWS = [
        {"export_name": "width", "dimension": "length", "formula": ""},
        {"export_name": "tilt", "dimension": "angle", "formula": ""},
        {"export_name": "box", "dimension": "length", "formula": "2*width + 10 mm"},
    ]

    def check(self, text, dimension, own=""):
        from foamcad.param import check_formula
        return check_formula(text, dimension, self.ROWS, own)

    def test_valid_is_empty(self):
        self.assertEqual(self.check("2*width + 10 mm", "length", "other"), "")
        self.assertEqual(self.check("", "length"), "")

    def test_mismatch_undefined_syntax_cycle(self):
        self.assertIn("angle", self.check("width + tilt", "length", "other"))
        self.assertIn("undefined", self.check("nope * 2", "length", "other"))
        self.assertNotEqual(self.check("2 *", "length", "other"), "")
        self.assertIn("-> width", self.check("box + 1 mm", "length", "width"))
        self.assertIn("a -> a", self.check("a + 1", "scalar", "a"))
        self.assertIn("scalar", self.check("width * 2", "scalar", "other"))


class TestFacade(_Param):
    def reg_width_box(self):
        r = self.run_command("PARAM.REGISTER", name="Width", value=Quantity(20, "mm"))
        self.assertTrue(r.succeeded, r.message)
        r = self.run_command("PARAM.REGISTER", name="Box length",
                             formula="2*width + 10 mm", maximum=Quantity(100, "mm"))
        self.assertTrue(r.succeeded, r.message)
        self.run_command("PARAM.BIND.PROPERTY", parameter="box_length",
                         object="Pad", property="Length")

    def test_register_infers_dimension_and_evaluates(self):
        self.reg_width_box()
        box = self.registry().find_by_export_name("box_length")
        self.assertEqual(box.dimension, "length")
        self.assertEqual(box.value, 50.0)
        self.assertEqual(box.unit, "mm")

    def test_regenerate_drives_the_model_from_the_expression(self):
        self.reg_width_box()
        r = self.run_command("PARAM.REGENERATE", values={"width": Quantity(1, "in")})
        self.assertTrue(r.succeeded, r.message)
        self.assertAlmostEqual(self.document.pad.Length, 60.8)

    def test_register_mismatch_is_refused(self):
        self.reg_width_box()
        self.run_command("PARAM.REGISTER", name="Tilt", value=Quantity(10, "deg"))
        r = self.run_command("PARAM.REGISTER", name="Bad", dimension="length",
                             formula="width + tilt")
        self.assertIsNot(r.status, LifecycleState.COMMITTED)
        self.assertIn("angle", r.message)
        self.assertIsNone(self.registry().find_by_export_name("bad"))

    def test_replace_to_a_cycle_is_refused_with_path_and_state_kept(self):
        self.run_command("PARAM.REGISTER", name="A", value=Quantity(1, "mm"))
        self.run_command("PARAM.REGISTER", name="B", formula="a + 1 mm")
        r = self.run_command("PARAM.REPLACE", parameter="a", formula="b + 1 mm")
        self.assertIsNot(r.status, LifecycleState.COMMITTED)
        self.assertIn("a -> b -> a", r.message)
        self.assertEqual(self.registry().find_by_export_name("a").formula, "")

    def test_replace_dimension_mismatch_is_refused_state_kept(self):
        self.reg_width_box()
        r = self.run_command("PARAM.REPLACE", parameter="box_length",
                             formula="width + 5 deg")
        self.assertIsNot(r.status, LifecycleState.COMMITTED)
        self.assertEqual(self.registry().find_by_export_name("box_length").formula,
                         "2*width + 10 mm")

    def test_range_violation_on_driver_refused_and_nothing_changes(self):
        self.reg_width_box()
        r = self.run_command("PARAM.SET", parameter="width", value=Quantity(200, "mm"))
        self.assertIsNot(r.status, LifecycleState.COMMITTED)
        self.assertEqual(self.registry().find_by_export_name("width").value, 20.0)
        self.assertEqual(self.registry().find_by_export_name("box_length").value, 50.0)
        r = self.run_command("PARAM.REGENERATE", values={"width": Quantity(200, "mm")})
        self.assertIsNot(r.status, LifecycleState.COMMITTED)
        self.assertEqual(self.registry().find_by_export_name("width").value, 20.0)

    def test_register_with_value_outside_range_refused_not_left_behind(self):
        r = self.run_command("PARAM.REGISTER", name="W", value=Quantity(500, "mm"),
                             maximum=Quantity(100, "mm"))
        self.assertIsNot(r.status, LifecycleState.COMMITTED)
        reg = getattr(self.regions, "__foamcad_parameters__", None)
        self.assertTrue(reg is None or reg.find_by_export_name("w") is None)

    def test_area_and_volume_dimensions_register(self):
        r = self.run_command("PARAM.REGISTER", name="Face", value=Quantity(2, "cm2"),
                             dimension="area")
        self.assertTrue(r.succeeded, r.message)
        self.assertAlmostEqual(self.registry().find_by_export_name("face").value, 200.0)
        r = self.run_command("PARAM.REGISTER", name="Vol", value=Quantity(1, "cm3"),
                             dimension="volume")
        self.assertTrue(r.succeeded, r.message)
        self.assertAlmostEqual(self.registry().find_by_export_name("vol").value, 1000.0)


if __name__ == "__main__":
    unittest.main()
