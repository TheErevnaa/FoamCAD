# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-23: CAD.SWEEP modes and scale/twist laws: pure helpers and validation, without FoamCAD.

`sweep_laws_native_check.py` builds the real sweeps.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp')})

with _STUBS:
    from foamcad.cad import sweep_laws as sl  # noqa: E402
    from foamcad.cad.handlers import GeometryError  # noqa: E402
    from foamcad.cad.units import deg, mm  # noqa: E402
    from foamcad.facade import params  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def ctx(**p):
    return SimpleNamespace(command=SimpleNamespace(command_id=sl.OP, params=p),
                           artifacts=[], warnings=[])


class ParseLaw(unittest.TestCase):
    def test_single_value_is_a_linear_law_from_rest(self):
        self.assertEqual(sl.parse_law(2, "scale"), [(0.0, 1.0), (1.0, 2.0)])
        self.assertEqual(sl.parse_law(deg(90), "twist"), [(0.0, 0.0), (1.0, 90.0)])

    def test_table(self):
        self.assertEqual(sl.parse_law([[0, 1], [0.5, 1.6], [1, 1]], "scale"),
                         [(0.0, 1.0), (0.5, 1.6), (1.0, 1.0)])
        self.assertEqual(sl.parse_law([[0, deg(0)], [1, deg(45)]], "twist"),
                         [(0.0, 0.0), (1.0, 45.0)])

    def test_refusals(self):
        with self.assertRaisesRegex(ValueError, "start at s = 0 and end at s = 1"):
            sl.parse_law([[0.1, 1], [1, 2]], "scale")
        with self.assertRaisesRegex(ValueError, "increase strictly"):
            sl.parse_law([[0, 1], [0.5, 2], [0.5, 3], [1, 1]], "scale")
        with self.assertRaisesRegex(ValueError, "at least two rows"):
            sl.parse_law([[0, 1]], "scale")
        with self.assertRaisesRegex(ValueError, "positive everywhere"):
            sl.parse_law([[0, 1], [1, 0]], "scale")
        with self.assertRaisesRegex(ValueError, "same number of values"):
            sl.parse_law([[0, 1, 2], [1, 1]], "scale")
        with self.assertRaisesRegex(ValueError, "each row must be"):
            sl.parse_law([[0, 1, 2, 3], [1, 1, 1, 1]], "scale")
        with self.assertRaisesRegex(ValueError, "each row must be"):
            sl.parse_law([[0, 1, 2], [1, 1, 1]], "twist")
        # A twist angle needs its unit (Contract A.3).
        with self.assertRaises(ValueError):
            sl.parse_law(90, "twist")


class Evaluate(unittest.TestCase):
    def test_passes_through_the_table_and_is_linear_for_two_rows(self):
        table = [(0.0, 1.0), (1.0, 3.0)]
        self.assertAlmostEqual(sl.evaluate(table, 0.0), 1.0)
        self.assertAlmostEqual(sl.evaluate(table, 0.25), 1.5)
        self.assertAlmostEqual(sl.evaluate(table, 1.0), 3.0)

    def test_monotone_data_does_not_overshoot(self):
        table = [(0.0, 1.0), (0.1, 1.0), (0.2, 2.0), (1.0, 2.0)]
        values = [sl.evaluate(table, i / 200) for i in range(201)]
        self.assertTrue(all(1.0 - 1e-12 <= v <= 2.0 + 1e-12 for v in values))
        self.assertTrue(all(b >= a - 1e-12 for a, b in zip(values, values[1:])))

    def test_peak_stays_at_its_row(self):
        table = [(0.0, 1.0), (0.5, 1.6), (1.0, 1.0)]
        self.assertAlmostEqual(sl.evaluate(table, 0.5), 1.6)
        self.assertLessEqual(max(sl.evaluate(table, i / 100) for i in range(101)), 1.6 + 1e-12)

    def test_identity(self):
        self.assertTrue(sl.is_identity([(0.0, 1.0), (1.0, 1.0)], "scale"))
        self.assertTrue(sl.is_identity([(0.0, 0.0), (1.0, 0.0)], "twist"))
        self.assertFalse(sl.is_identity([(0.0, 1.0), (1.0, 2.0)], "scale"))


class ArcFractions(unittest.TestCase):
    def test_chord_fractions(self):
        self.assertEqual(sl.arc_fractions([(0, 0, 0), (0, 0, 30), (0, 40, 30)]),
                         [0.0, 30 / 70, 1.0])
        with self.assertRaisesRegex(ValueError, "no length"):
            sl.arc_fractions([(1, 1, 1), (1, 1, 1)])


class Options(unittest.TestCase):
    def test_defaults_are_the_stock_sweep(self):
        opts = sl.options({})
        self.assertEqual(opts["mode"], "corrected")
        self.assertFalse(sl.needs_feature(opts))
        self.assertEqual(sl.options({"frenet": True})["mode"], "frenet")
        self.assertFalse(sl.needs_feature(sl.options({"scale": 1})))

    def test_modes_that_need_the_feature(self):
        self.assertTrue(sl.needs_feature(sl.options({"mode": "fixed"})))
        opts = sl.options({"mode": "binormal", "binormal": [0, 1, 0]})
        self.assertEqual(opts["binormal"], (0.0, 1.0, 0.0))
        self.assertTrue(sl.needs_feature(opts))
        self.assertEqual(sl.options({"mode": "auxiliary", "auxiliary": "Aux"})["auxiliary"], "Aux")
        self.assertTrue(sl.needs_feature(sl.options({"twist": deg(30)})))

    def test_law_options(self):
        opts = sl.options({"scale": [[0, 1], [1, 0.5]], "tolerance": mm(0.05)})
        self.assertEqual(opts["scale"], [(0.0, 1.0), (1.0, 0.5)])
        self.assertEqual(opts["tolerance"], 0.05)
        self.assertEqual(sl.options({"scale": 2})["tolerance"], sl.DEFAULT_TOLERANCE_MM)

    def test_refusals(self):
        cases = [
            ({"mode": "frenet", "frenet": True}, "mode or frenet, not both"),
            ({"mode": "spiral"}, "mode must be one of"),
            ({"mode": "binormal"}, "binormal is required"),
            ({"binormal": [0, 1, 0]}, "applies to it only"),
            ({"mode": "binormal", "binormal": [0, 0, 0]}, "zero vector"),
            ({"mode": "binormal", "binormal": [0, 1]}, "direction"),
            ({"mode": "auxiliary"}, "auxiliary is required"),
            ({"tolerance": mm(0.1)}, "laws only"),
            ({"scale": 2, "tolerance": mm(0)}, "tolerance must be positive"),
            ({"scale": 2, "transition": "Round corner"}, "transition does not apply"),
            ({"scale": [[0, 1], [1, -1]]}, "positive everywhere"),
        ]
        for p, message in cases:
            with self.subTest(p=p), self.assertRaisesRegex(GeometryError, message):
                sl.options(p)


class PathEdges(unittest.TestCase):
    path = SimpleNamespace(Name="Path", Shape=SimpleNamespace(Edges=[1, 2, 3]))

    def test_names(self):
        self.assertEqual(sl.path_edges(ctx(), self.path, None), [])
        self.assertEqual(sl.path_edges(ctx(), self.path, [1, 3]), ["Edge1", "Edge3"])

    def test_refusals(self):
        with self.assertRaisesRegex(GeometryError, "not an edge of Path"):
            sl.path_edges(ctx(), self.path, [4])
        with self.assertRaisesRegex(GeometryError, "non-empty list"):
            sl.path_edges(ctx(), self.path, [])


class Declared(unittest.TestCase):
    def test_new_params_are_declared(self):
        for key in ("sections", "path_edges", "mode", "binormal", "auxiliary", "scale", "twist",
                    "tolerance"):
            self.assertIn(key, params.DECLARED[sl.OP])

    def test_scale_may_be_a_bare_number(self):
        self.assertTrue(params.bare_number_allowed(sl.OP, "scale"))
        self.assertFalse(params.bare_number_allowed(sl.OP, "twist"))


if __name__ == "__main__":
    unittest.main()
