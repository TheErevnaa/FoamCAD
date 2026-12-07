# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2470 / BUG-2471 / BUG-2472: CAD.SWEEP scale laws, the parts that need no FoamCAD (plain CPython).

`sweep_scale_law_check.py` builds the real sweeps under FoamCADCmd.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp')})

with _STUBS:
    from foamcad.cad import sweep_laws as sl  # noqa: E402
    from foamcad.cad.handlers import GeometryError  # noqa: E402
    from foamcad.cad.units import deg  # noqa: E402
    from foamcad.facade.param_spec import SPEC  # noqa: E402
    from Gui import surface_params as sp  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class IdentityTableKeepsTheLaw(unittest.TestCase):
    """BUG-2470."""

    def test_identity_table_is_kept_and_needs_the_feature(self):
        opts = sl.options({"scale": [[0, 1], [0.5, 1], [1, 1]]})
        self.assertEqual(opts["scale"], [(0.0, 1.0), (0.5, 1.0), (1.0, 1.0)])
        self.assertTrue(sl.needs_feature(opts))
        opts = sl.options({"twist": [[0, deg(0)], [1, deg(0)]]})
        self.assertEqual(opts["twist"], [(0.0, 0.0), (1.0, 0.0)])

    def test_a_single_identity_value_is_still_no_law(self):
        self.assertIsNone(sl.options({"scale": 1})["scale"])
        self.assertIsNone(sl.options({"twist_turns": 0})["twist"])
        self.assertFalse(sl.needs_feature(sl.options({"scale": 1})))

    def test_identity_per_axis_table(self):
        self.assertTrue(sl.is_identity([(0.0, 1.0, 1.0), (1.0, 1.0, 1.0)], "scale"))
        self.assertFalse(sl.is_identity([(0.0, 1.0, 1.0), (1.0, 1.0, 0.5)], "scale"))
        self.assertTrue(sl.is_identity(None, "scale"))

    def test_properties_round_trip(self):
        uniform = [(0.0, 1.0), (0.5, 0.8), (1.0, 1.0)]
        self.assertEqual(sl._scale_props(uniform), ([0.0, 0.5, 1.0], [1.0, 0.8, 1.0], [], []))
        self.assertEqual(sl._scale_props(None), ([], [], [], []))
        axes = [(0.0, 1.0, 1.0), (0.5, 0.5, 1.5), (1.0, 1.0, 1.0)]
        s, k, kx, ky = sl._scale_props(axes)
        self.assertEqual((s, k, kx, ky), ([0.0, 0.5, 1.0], [], [1.0, 0.5, 1.0], [1.0, 1.5, 1.0]))
        obj = SimpleNamespace(ScaleS=s, Scale=k, ScaleX=kx, ScaleY=ky)
        self.assertEqual(sl._scale_input(obj), axes)
        old = SimpleNamespace(ScaleS=[0.0, 0.5, 1.0], Scale=[1.0, 0.8, 1.0])  # a document from before BUG-2472
        self.assertEqual(sl._scale_input(old), uniform)
        self.assertIsNone(sl._scale_input(SimpleNamespace(ScaleS=[], Scale=[], ScaleX=[], ScaleY=[])))


class Refinement(unittest.TestCase):
    """BUG-2471: `_adaptive_skin` steers by the stations its reported deviation is measured at."""

    def run_skin(self, deviation_of):
        """Run `_adaptive_skin` with the kernel stubbed: the deviation of pool station i, given the chosen set."""
        state = {"chosen": None}

        def skin(curves, rows, params):
            state["chosen"] = list(rows)
            return list(rows)

        with mock.patch.object(sl, "_skin", skin), \
                mock.patch.object(sl, "_section", lambda curves, row: row), \
                mock.patch.object(sl, "_deviation", lambda faces, i: deviation_of(i, set(faces))):
            pool = [(i / (sl.POOL - 1), None, None) for i in range(sl.POOL)]
            return sl._adaptive_skin(None, list(range(sl.POOL)), pool, 0.01)

    def test_a_check_station_off_the_law_is_refined_not_reported(self):
        # midpoints are always fine; pool station 72 (a check station, not a midpoint) is off until it is used
        faces, report = self.run_skin(lambda i, used: 0.0101 if i == 72 and 72 not in used else 0.001)
        self.assertIn(72, faces)
        self.assertLessEqual(report["max_deviation_mm"], 0.01)
        self.assertEqual((report["stations"], report["rounds"]), (10, 2))

    def test_the_bound_refuses_and_says_where(self):
        checks = range(0, sl.POOL, sl.CHECK_STEP)

        def off(i, used):  # only the first check station not yet used is off: one more station per round
            return 1.0 if i == min(j for j in checks if j not in used) else 0.001

        faces, report = self.run_skin(off)
        self.assertEqual(report["rounds"], sl.MAX_ROUNDS)
        self.assertEqual(report["stations"], sl.START_STATIONS + sl.MAX_ROUNDS - 1)
        self.assertEqual(report["max_deviation_mm"], 1.0)
        first_unused = min(j for j in checks if j not in set(faces))
        self.assertAlmostEqual(report["worst_s"], first_unused / (sl.POOL - 1))

    def test_a_law_within_tolerance_takes_one_round(self):
        faces, report = self.run_skin(lambda i, used: 0.0)
        self.assertEqual((report["stations"], report["rounds"]), (sl.START_STATIONS, 1))


class PerAxisLaw(unittest.TestCase):
    """BUG-2472."""

    def test_parse(self):
        self.assertEqual(sl.parse_law([[0, 1, 1], [0.5, 0.5, 1.5], [1, 1, 1]], "scale"),
                         [(0.0, 1.0, 1.0), (0.5, 0.5, 1.5), (1.0, 1.0, 1.0)])
        self.assertEqual(sl.parse_law([[0, 1], [1, 2]], "scale"), [(0.0, 1.0), (1.0, 2.0)])  # unchanged

    def test_refusals(self):
        for raw, message in (([[0, 1, 1], [1, 2]], "same number of values"),
                             ([[0, 1, 1], [1, 1, 0]], "positive everywhere"),
                             ([[0, 1, 1, 1], [1, 1, 1, 1]], r"\[s, k\] or \[s, kx, ky\]"),
                             ([[0.2, 1, 1], [1, 1, 1]], "start at s = 0"),
                             ([[0, 1, 1], [0, 1, 1], [1, 1, 1]], "increase strictly")):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, message):
                sl.parse_law(raw, "scale")
        with self.assertRaisesRegex(GeometryError, "same number of values"):
            sl.options({"scale": [[0, 1, 1], [1, 2]]})
        with self.assertRaisesRegex(ValueError, r"each row must be \[s, value\]"):
            sl.parse_law([[0, deg(0), deg(0)], [1, deg(5), deg(5)]], "twist")

    def test_axis_tables_follow_the_uniform_interpolation(self):
        table = [(0.0, 1.0, 1.0), (0.5, 0.5, 1.5), (1.0, 1.0, 1.0)]
        xs, ys = sl.axis_tables(table)
        for s in (0.0, 0.1, 0.25, 0.5, 0.8, 1.0):
            self.assertEqual(sl.evaluate(xs, s), sl.evaluate([(0.0, 1.0), (0.5, 0.5), (1.0, 1.0)], s))
            self.assertEqual(sl.evaluate(ys, s), sl.evaluate([(0.0, 1.0), (0.5, 1.5), (1.0, 1.0)], s))

    def test_schema_takes_both_row_widths(self):
        spec = SPEC["CAD.SWEEP"]["scale"].type
        self.assertTrue(spec.accepts([[0, 1, 1], [1, 1, 1]]))
        self.assertTrue(spec.accepts([[0, 1], [1, 2]]))
        self.assertFalse(spec.accepts([[0, 1, 1, 1], [1, 1, 1, 1]]))


class Panel(unittest.TestCase):
    """BUG-2472: the Sweep panel's Scale law field."""

    VALUES = {"solid": True, "mode": "Binormal", "binormal": "Y", "transition": "Right corner",
              "scale": 1.0, "twist": 0.0, "tolerance": 0.01}

    def rows(self):
        return {"profiles": [{"ref": "P"}], "path": [{"ref": "H"}]}  # what a PickList hands its tool

    def test_scale_law_text(self):
        self.assertEqual(sp.scale_law("0: 1, 1; 0.5: 0.5, 1.5; 1: 1, 1"), [[0.0, 1.0, 1.0], [0.5, 0.5, 1.5],
                                                                          [1.0, 1.0, 1.0]])
        self.assertEqual(sp.scale_law("0:1; 1:2"), [[0.0, 1.0], [1.0, 2.0]])
        self.assertIsNone(sp.scale_law(""))
        for bad in ("0 1; 1 2", "0: 1, 2, 3", "0, 1: 2"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "Scale law"):
                sp.scale_law(bad)

    def test_payload_and_shown(self):
        values = dict(self.VALUES, scale_law="0: 1, 1; 0.5: 0.5, 1.5; 1: 1, 1")
        payload = sp.sweep(self.rows(), values)
        self.assertEqual(payload["scale"], [[0.0, 1.0, 1.0], [0.5, 0.5, 1.5], [1.0, 1.0, 1.0]])
        self.assertIn("tolerance", payload)
        self.assertNotIn("transition", payload)
        self.assertIn("scale_law", sp.sweep_shown(values))
        self.assertIn("tolerance", sp.sweep_shown(values))
        with self.assertRaisesRegex(ValueError, "not both"):
            sp.sweep(self.rows(), dict(values, scale=2.0))
        self.assertNotIn("scale", sp.sweep(self.rows(), self.VALUES))


if __name__ == "__main__":
    unittest.main()
