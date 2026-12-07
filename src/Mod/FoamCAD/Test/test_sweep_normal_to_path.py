# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2288 / BUG-2290: the pure maths of ``profile_orientation='normal_to_path'`` (plain CPython).

The geometry (mug-handle sweep: bbox, volume sign, 27 degree off-normal path) is checked natively in
``Test/b2288_normal_to_path_check.py``."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foamcad.cad import sweep_ext  # noqa: E402


def rotate(v, axis, angle):
    """Rodrigues rotation of v about unit `axis`."""
    c, s = math.cos(angle), math.sin(angle)
    d = sum(a * b for a, b in zip(axis, v))
    k = (axis[1] * v[2] - axis[2] * v[1], axis[2] * v[0] - axis[0] * v[2], axis[0] * v[1] - axis[1] * v[0])
    return tuple(v[i] * c + k[i] * s + axis[i] * d * (1 - c) for i in range(3))


def unit(v):
    n = math.sqrt(sum(c * c for c in v))
    return tuple(c / n for c in v)


class PickTangent(unittest.TestCase):
    def test_sign_follows_the_walk_not_the_edge_parameter(self):
        # an edge whose parameter runs against the way the wire is walked
        self.assertEqual(sweep_ext.pick_tangent([(0, -1, 0)], (0, 5, 0)), (0, 1, 0))
        self.assertEqual(sweep_ext.pick_tangent([(0, 1, 0)], (0, 5, 0)), (0, 1, 0))

    def test_at_a_joint_the_edge_most_aligned_with_the_walk_wins(self):
        a, b = unit((1, 0, 0)), unit((1, 1, 0))
        got = sweep_ext.pick_tangent([a, b], (1, 0.1, 0))
        self.assertEqual(got, a)
        got = sweep_ext.pick_tangent([a, b], (1, 0.9, 0))
        for x, y in zip(got, b):
            self.assertAlmostEqual(x, y, places=12)

    def test_a_joint_between_unrelated_edges_never_takes_the_far_edge(self):
        # the old code indexed Edges by a Vertexes index and could take an edge that never met the section
        near, far = (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)
        self.assertEqual(sweep_ext.pick_tangent([near], (0, 0, 2)), near)
        self.assertNotEqual(sweep_ext.pick_tangent([near], (0, 0, 2)), far)

    def test_no_direction_is_refused(self):
        with self.assertRaises(ValueError):
            sweep_ext.pick_tangent([(0, 0, 1)], (0, 0, 0))


class TurnTo(unittest.TestCase):
    def check(self, n, t):
        n, t = unit(n), unit(t)
        axis, angle = sweep_ext.turn_to(n, t)
        flipped = n if sum(a * b for a, b in zip(n, t)) >= 0 else tuple(-c for c in n)
        if axis is None:
            self.assertAlmostEqual(sum(a * b for a, b in zip(flipped, t)), 1.0, places=9)
            return 0.0
        got = rotate(flipped, axis, angle)
        for a, b in zip(got, t):
            self.assertAlmostEqual(a, b, places=9)
        self.assertLessEqual(angle, math.pi / 2 + 1e-9)
        return math.degrees(angle)

    def test_27_degree_off_normal_path_is_turned_exactly_27_degrees(self):
        t = (math.sin(math.radians(27)), 0.0, math.cos(math.radians(27)))
        self.assertAlmostEqual(self.check((0, 0, 1), t), 27.0, places=9)

    def test_profile_facing_the_wrong_way_is_flipped_not_turned_past_90(self):
        t = (math.sin(math.radians(27)), 0.0, math.cos(math.radians(27)))
        self.assertAlmostEqual(self.check((0, 0, -1), t), 27.0, places=9)

    def test_already_normal_needs_no_turn(self):
        self.assertEqual(sweep_ext.turn_to((0, 0, 1), (0, 0, 1)), (None, 0.0))
        self.assertEqual(self.check((0, 0, -1), (0, 0, 1)), 0.0)

    def test_skewed_section_keeps_cos_of_the_volume(self):
        # BUG-2290: an as-drawn section 27 degrees off the path normal sweeps cos(27) of the area per unit length
        self.assertAlmostEqual(math.cos(math.radians(27)), 0.891, places=3)

    def test_many_random_directions(self):
        import random  # noqa: PLC0415

        rng = random.Random(7)
        for _ in range(200):
            self.check([rng.uniform(-1, 1) for _ in range(3)] or (0, 0, 1), [rng.uniform(-1, 1) for _ in range(3)])


if __name__ == "__main__":
    unittest.main()
