# SPDX-License-Identifier: LGPL-2.1-or-later
"""The pure half of `foamcad.cad.surface_bound` (SM-28, ADR-RG7-001).

The kernel half -- conversion, refinement, the bound itself -- runs under
FoamCADCmd in `rg7_nurbs_check.py`. What is checked here is the bookkeeping
the bound's soundness rests on: that a reoriented net is the same surface's
net, that knot unions reach one knot vector, and that the pole distance is the
maximum over matched poles.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad.surface_bound import (  # noqa: E402
    ORIENTATIONS,
    corners_of,
    knot_insertions,
    midpoints,
    pole_bound,
    reflect_knots,
    transform_net,
    weights_agree,
)


def _net():
    """A 3 x 2 net with distinct poles, so every permutation is visible."""
    poles = [[(float(i), float(j), 0.0) for j in range(2)] for i in range(3)]
    return {
        "poles": poles,
        "weights": [[1.0 + i + 10 * j for j in range(2)] for i in range(3)],
        "uknots": [0.0, 0.25, 1.0], "umults": [2, 1, 2], "udeg": 1,
        "vknots": [0.0, 1.0], "vmults": [2, 2], "vdeg": 1,
    }


class TestOrientation(unittest.TestCase):
    def test_reflect_knots_runs_the_basis_backwards(self):
        knots, mults = reflect_knots([0.0, 0.25, 1.0], [4, 1, 3])
        self.assertEqual(knots, [0.0, 0.75, 1.0])
        self.assertEqual(mults, [3, 1, 4])

    def test_identity_is_identity(self):
        net = _net()
        self.assertEqual(transform_net(net, False, False, False)["poles"], net["poles"])

    def test_transpose_exchanges_every_direction_attribute(self):
        net = _net()
        out = transform_net(net, True, False, False)
        self.assertEqual(len(out["poles"]), 2)
        self.assertEqual(out["poles"][1][2], net["poles"][2][1])
        self.assertEqual(out["weights"][1][2], net["weights"][2][1])
        self.assertEqual(out["uknots"], net["vknots"])
        self.assertEqual(out["vmults"], net["umults"])

    def test_every_orientation_keeps_the_same_poles(self):
        net = _net()
        for orientation in ORIENTATIONS:
            with self.subTest(orientation=orientation):
                out = transform_net(net, *orientation)
                flat_in = sorted(p for row in net["poles"] for p in row)
                flat_out = sorted(p for row in out["poles"] for p in row)
                self.assertEqual(flat_in, flat_out, "poles were lost or invented")

    def test_corners_follow_the_transform(self):
        # Exchange then reverse the new u: new (0,0) came from old (0,1).
        self.assertEqual(corners_of(True, True, False)[0], (0.0, 1.0))
        self.assertEqual(corners_of(False, False, False),
                         [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0)])
        self.assertEqual(len(set(map(tuple, (corners_of(*o) for o in ORIENTATIONS)))), 8)


class TestKnots(unittest.TestCase):
    def test_insertions_reach_one_knot_vector(self):
        to_a, to_b = knot_insertions([0.0, 0.5, 1.0], [4, 1, 4],
                                     [0.0, 0.25, 0.5, 1.0], [4, 2, 2, 4])
        self.assertEqual(sorted(to_a), [(0.25, 2), (0.5, 1)])
        self.assertEqual(to_b, [])

    def test_matching_vectors_need_nothing(self):
        self.assertEqual(knot_insertions([0.0, 1.0], [3, 3], [0.0, 1.0], [3, 3]),
                         ([], []))

    def test_midpoints_skip_empty_spans(self):
        self.assertEqual(midpoints([0.0, 0.5, 0.5, 1.0]), [0.25, 0.75])


class TestPolesAndWeights(unittest.TestCase):
    def test_pole_bound_is_the_largest_matched_distance(self):
        a = [[(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)]]
        b = [[(0.0, 0.0, 0.5), (1.0, 2.0, 0.0)]]
        self.assertAlmostEqual(pole_bound(a, b), 2.0)

    def test_pole_bound_refuses_mismatched_nets(self):
        with self.assertRaises(ValueError):
            pole_bound([[(0.0, 0.0, 0.0)]], [[(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)]])

    def test_weights_agree_up_to_one_scale(self):
        self.assertTrue(weights_agree([[1.0, 2.0]], [[3.0, 6.0]]))
        self.assertFalse(weights_agree([[1.0, 2.0]], [[1.0, 2.5]]))


if __name__ == "__main__":
    unittest.main()
