"""BUG-058: sub-tolerance boolean slivers and the interference noise threshold.

Pure parts only (no FoamCAD); the native half is
Test/facade_tolerance_native_check.py.
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.cad.handlers import interference_threshold, sliver_split  # noqa: E402
from foamcad.cad.units import UnitError, to_mm3  # noqa: E402
from foamcad.facade import params  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402


def cube(a):
    return (a ** 3, 6 * a * a)


class SliverSplitTests(unittest.TestCase):
    def test_a_tiny_separate_solid_is_a_sliver_with_a_separating_cutoff(self):
        slivers, cutoff, thickness = sliver_split([cube(10.0), cube(0.006)], diagonal_mm=30.0)
        self.assertEqual((slivers, thickness), ([1], 0.01))
        self.assertTrue(0.006 ** 3 < cutoff < 1000.0)

    def test_thin_but_large_sheet_is_a_sliver_too(self):
        sheet = (100.0 * 100.0 * 0.004, 2 * 100.0 * 100.0)  # 0.004 mm thick
        self.assertEqual(sliver_split([cube(50.0), sheet], diagonal_mm=200.0)[0], [1])

    def test_threshold_scales_down_with_a_small_model(self):
        # A 1 mm model: 1e-3 x diagonal (~0.0017 mm) is below the 0.01 mm tolerance.
        slivers, _cutoff, thickness = sliver_split([cube(1.0), cube(0.02)], diagonal_mm=1.7)
        self.assertAlmostEqual(thickness, 0.0017)
        self.assertEqual(slivers, [])  # a 0.02 mm cube (mean thickness 0.0067) is real here

    def test_no_slivers_all_slivers_or_overlapping_volumes_give_no_cutoff(self):
        self.assertEqual(sliver_split([cube(10.0), cube(5.0)], 20.0), ([], None, 0.01))
        self.assertIsNone(sliver_split([cube(0.001), cube(0.002)], 20.0)[1])
        sheet = (100.0 * 100.0 * 0.004, 2 * 100.0 * 100.0)  # 40 mm3, thinner than tolerance
        self.assertIsNone(sliver_split([cube(3.0), sheet], 200.0)[1])  # 27 mm3 kept < 40 mm3

    def test_explicit_tolerance(self):
        self.assertEqual(sliver_split([cube(10.0), cube(0.006)], 30.0, tolerance_mm=0.001)[0], [])


class InterferenceThresholdTests(unittest.TestCase):
    def test_quadcopter_tip_overlap_is_noise_under_the_default(self):
        # The PROP_Bored / PROP_ChkRing pair of the quadcopter benchmark.
        threshold = interference_threshold(1.650312396, 0.01)
        self.assertGreater(threshold, 0.002982543)

    def test_a_real_overlap_exceeds_it(self):
        self.assertLess(interference_threshold(400.0, 0.01), 500.0)

    def test_explicit_min_volume_wins_and_floor_is_kept(self):
        self.assertEqual(interference_threshold(1.65, 0.01, 0.001), 0.001)
        self.assertEqual(interference_threshold(0.0, 0.01), 1.0e-9)
        self.assertEqual(interference_threshold(1.65, 0.0, 0.0), 1.0e-9)


class VolumeUnitTests(unittest.TestCase):
    def test_to_mm3(self):
        self.assertEqual(to_mm3(Quantity(2.0, "mm3")), 2.0)
        self.assertEqual(to_mm3(Quantity(2.0, "mm^3")), 2.0)
        self.assertEqual(to_mm3(Quantity(1.0, "cm³")), 1000.0)
        self.assertAlmostEqual(to_mm3(Quantity(1.0, "in3")), 25.4 ** 3)
        for bad in (2.0, Quantity(2.0, "mm"), Quantity(2.0, "mm2"), Quantity(float("inf"), "mm3")):
            with self.subTest(bad=bad), self.assertRaises(UnitError):
                to_mm3(bad)


class InterferenceOptionsTests(unittest.TestCase):
    def test_options_are_declared_and_reachable_from_the_gui(self):
        declared = params.DECLARED["CAD.INTERFERENCE"]
        self.assertLessEqual({"min_volume", "tolerance"}, declared)
        params.check("CAD.INTERFERENCE", {"targets": ["A", "B"], "min_volume": Quantity(0.01, "mm3"),
                                          "tolerance": Quantity(0.01, "mm")})
        tree = ast.parse((ROOT / "Gui" / "commands_gp7.py").read_text(encoding="utf-8"))
        fields = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                      and n.name == "interference_fields")
        names = {c.args[0].value for c in ast.walk(fields) if isinstance(c, ast.Call)
                 and getattr(c.func, "id", None) == "OptionField"}
        self.assertEqual(names, {"min_volume", "tolerance"})


if __name__ == "__main__":
    unittest.main()
