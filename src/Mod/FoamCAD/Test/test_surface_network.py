# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-21: CAD.SURFACE.NETWORK's pure Gordon helpers and handler validation, without FoamCAD.

`surface_network_native_check.py` builds the real surfaces.
"""

from __future__ import annotations

import math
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
    from foamcad.cad import network  # noqa: E402
    from foamcad.cad.handlers import GeometryError, _all_handlers  # noqa: E402
    from foamcad.facade import params, preview  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def ctx(**p):
    return SimpleNamespace(command=SimpleNamespace(command_id=network.OP, params=p),
                           artifacts=[], warnings=[])


class Helpers(unittest.TestCase):
    def test_order_sorts_indices_by_value(self):
        self.assertEqual(network.order([0.7, 0.1, 0.4]), [1, 2, 0])

    def test_orient_flips_decreasing_curves(self):
        flags, out = network.orient([[0.0, 0.5, 1.0], [1.0, 0.4, 0.0]], [0, 1, 2], ["A", "B"])
        self.assertEqual(flags, [False, True])
        self.assertEqual(out[1], [0.0, 0.6, 1.0])

    def test_orient_follows_the_sequence_not_the_input_order(self):
        flags, _ = network.orient([[1.0, 0.0, 0.5]], [1, 2, 0], ["A"])
        self.assertEqual(flags, [False])

    def test_orient_refuses_a_curve_that_doubles_back(self):
        with self.assertRaisesRegex(network.NetworkError, "B meets the crossing curves out of order"):
            network.orient([[0.0, 0.5, 1.0], [0.0, 0.8, 0.3]], [0, 1, 2], ["A", "B"])

    def test_common_is_the_mean_pinned_to_the_ends(self):
        got = network.common([[0.02, 0.4, 0.98], [0.0, 0.6, 1.0]], [0, 1, 2])
        self.assertEqual(got[0], 0.0)
        self.assertEqual(got[-1], 1.0)
        self.assertAlmostEqual(got[1], 0.5)

    def test_common_refuses_coincident_crossings(self):
        with self.assertRaisesRegex(network.NetworkError, "same place"):
            network.common([[0.0, 0.5, 0.5, 1.0]], [0, 1, 2, 3])

    def test_piecewise_maps_spans_linearly(self):
        target, own = [0.0, 0.5, 1.0], [0.0, 0.2, 1.0]
        self.assertAlmostEqual(network.piecewise(target, own, 0.25), 0.1)
        self.assertAlmostEqual(network.piecewise(target, own, 0.75), 0.6)
        self.assertAlmostEqual(network.piecewise(target, own, 1.0), 1.0)
        self.assertAlmostEqual(network.piecewise(target, own, 0.5), 0.2)

    def test_sample_params_spans_and_endpoint(self):
        got = network.sample_params([0.0, 0.5, 1.0], 2)
        self.assertEqual(got, [0.0, 0.25, 0.5, 0.75, 1.0])

    def test_union_knots_keeps_the_largest_multiplicity(self):
        knots, mults = network.union_knots([([0.0, 0.5, 1.0], [4, 1, 4]),
                                            ([0.0, 0.3, 0.5 + 1e-12, 1.0], [4, 2, 3, 4])])
        self.assertEqual(len(knots), 4)
        self.assertEqual(mults, [4, 2, 3, 4])


class _Pt(tuple):
    def distanceToPoint(self, other):
        return sum((a - b) ** 2 for a, b in zip(self, other)) ** 0.5


class _Circle:
    """Unit circle; parameter() behaves as measured on OCCT (BUG-213): a periodic curve returns
    the angle in [0, 2pi); a bounded one (``span``) given a point just past an end, where no
    foot exists near it, returns the far-side extremum instead."""

    def __init__(self, span=None):
        self.span = span

    def isPeriodic(self):
        return self.span is None

    def period(self):
        return 2 * math.pi

    def parameter(self, p):
        a = math.atan2(p[1], p[0]) % (2 * math.pi)
        if self.span is not None and not self.span[0] <= a <= self.span[1]:
            a = (a + math.pi) % (2 * math.pi)
        return a


class _Edge:
    def __init__(self, curve, first, last):
        self.Curve, self.FirstParameter, self.LastParameter = curve, first, last

    def valueAt(self, t):
        return _Pt((math.cos(t), math.sin(t)))


class Normalized(unittest.TestCase):
    """BUG-213: a crossing's parameter is the bounded edge's, not the unbounded curve's."""

    def test_point_just_past_an_end_maps_to_that_end(self):
        edge = _Edge(_Circle(span=(0.0, math.pi)), 0.0, math.pi)
        self.assertAlmostEqual(network._normalized(edge, _Pt((1.0, -1e-4))), 0.0)
        self.assertAlmostEqual(network._normalized(edge, _Pt((-1.0, -1e-4))), 1.0)
        self.assertAlmostEqual(network._normalized(edge, _Pt((0.0, 1.0))), 0.5)

    def test_periodic_curve_across_its_seam(self):
        edge = _Edge(_Circle(), 1.5 * math.pi, 2.5 * math.pi)
        self.assertAlmostEqual(network._normalized(edge, _Pt((1.0, 0.0))), 0.5)
        self.assertAlmostEqual(network._normalized(edge, _Pt((0.0, 1.0))), 1.0)
        self.assertAlmostEqual(network._normalized(edge, _Pt((0.0, -1.0))), 0.0)
        p = _Pt((math.cos(2.25 * math.pi), math.sin(2.25 * math.pi)))
        self.assertAlmostEqual(network._normalized(edge, p), 0.75)


class Contract(unittest.TestCase):
    def test_registered_declared_and_previewable(self):
        self.assertIn(network.OP, _all_handlers())
        for key in ("boundaries", "fill_type", "profiles", "guides", "samples", "tolerance", "name"):
            self.assertIn(key, params.DECLARED[network.OP])
        self.assertIn(network.OP, preview.GEOMETRY_COMMANDS)


class Validation(unittest.TestCase):
    def refused(self, pattern, **p):
        with self.assertRaisesRegex(GeometryError, pattern):
            network.surface_network(ctx(**p))

    def test_mode_is_exclusive(self):
        self.refused("not neither")
        self.refused("not both", boundaries=["A"], profiles=["B"])

    def test_keys_of_the_other_mode_are_refused(self):
        self.refused("samples applies to profiles", boundaries=["A"], samples=8)
        self.refused("tolerance applies to profiles", boundaries=["A"], tolerance=0.1)
        self.refused("fill_type applies to boundaries", profiles=["A"], guides=["B"], fill_type="coons")

    def test_samples_range_and_type(self):
        for bad in (1, 65, 8.0, True, "8"):
            self.refused("samples must be an integer from 2 to 64", profiles=["A"], guides=["B"],
                         samples=bad)

    def test_edges_must_be_listed(self):
        self.refused("profiles must list edges", profiles=[], guides=["B"])


if __name__ == "__main__":
    unittest.main()
