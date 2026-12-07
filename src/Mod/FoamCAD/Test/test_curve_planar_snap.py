# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2310: curves.planar_snap puts a nearly planar closed curve's points exactly on their plane (no FoamCAD)."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad.curves import PLANAR_SNAP_FLOOR_MM, PLANAR_SNAP_MM, planar_snap  # noqa: E402


class Vec(tuple):
    """A Vector stand-in: indexable and built from three numbers."""

    def __new__(cls, x, y, z):
        return super().__new__(cls, (float(x), float(y), float(z)))


def tilted_ring(n=12, decimals=6, lift=0.0):
    """12 points of an ellipse normal to a direction 40 deg off X, rounded as the codec sends them;
    `lift` moves every other point that far along the normal."""
    t = math.radians(40)
    axis = (math.cos(t), math.sin(t), 0.0)
    e1 = (-math.sin(t), math.cos(t), 0.0)
    e2 = (0.0, 0.0, 1.0)
    out = []
    for k in range(n):
        a, b = 12 * math.cos(2 * math.pi * k / n), 8 * math.sin(2 * math.pi * k / n)
        h = lift if k % 2 else 0.0
        out.append(Vec(*(round(40 * axis[i] + a * e1[i] + b * e2[i] + h * axis[i], decimals) for i in range(3))))
    return out, axis


def off_plane(points, axis):
    return [sum(p[i] * axis[i] for i in range(3)) for p in points]


def flatness(points):
    """Spread of `points` across the plane through three of them."""
    a, b, c = points[0], points[len(points) // 3], points[2 * len(points) // 3]
    u = [b[i] - a[i] for i in range(3)]
    v = [c[i] - a[i] for i in range(3)]
    n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
    length = math.sqrt(sum(x * x for x in n))
    heights = [sum((p[i] - a[i]) * n[i] for i in range(3)) / length for p in points]
    return max(heights) - min(heights)


class PlanarSnap(unittest.TestCase):
    def test_rounded_tilted_ring_lands_exactly_on_its_plane(self):
        points, axis = tilted_ring()
        self.assertGreater(flatness(points), 1e-7)
        snapped = planar_snap(points)
        self.assertLess(flatness(snapped), 1e-11)
        self.assertAlmostEqual(off_plane(snapped, axis)[0], 40.0, places=5)
        self.assertTrue(all(isinstance(p, Vec) for p in snapped))
        self.assertLess(max(math.dist(p, q) for p, q in zip(points, snapped)), PLANAR_SNAP_MM)

    def test_a_curve_that_is_not_near_planar_is_untouched(self):
        points, _ = tilted_ring(lift=0.5)
        self.assertEqual(planar_snap(points), points)

    def test_just_over_the_tolerance_is_untouched(self):
        points, _ = tilted_ring(decimals=12, lift=3 * PLANAR_SNAP_MM)
        self.assertEqual(planar_snap(points), points)

    def test_points_rounded_to_four_or_three_decimals_are_snapped(self):
        # BUG-3534: the Mavic arm sections, sent with 4 decimals, lay up to 8.7e-5 mm off their oblique plane
        for decimals in (4, 3):
            points, axis = tilted_ring(decimals=decimals)
            self.assertGreater(flatness(points), PLANAR_SNAP_FLOOR_MM)
            self.assertLess(flatness(planar_snap(points)), 1e-10)

    def test_a_tiny_curve_is_snapped_only_within_its_share(self):
        # 0.024 mm across: 1e-4 of that is under the floor, so the floor (1e-5 mm) bounds the snap and a lift
        # of 5e-5 mm is kept (on a 24 mm ring it would be snapped)
        points = [Vec(*(c * 1e-3 for c in p)) for p in tilted_ring(decimals=12, lift=5e-2)[0]]
        self.assertEqual(planar_snap(points), points)

    def test_exact_axis_plane_points_are_kept(self):
        points = [Vec(math.cos(a), math.sin(a), 5.0) for a in (0.0, 2.0, 4.0)]
        self.assertEqual(planar_snap(points), points)

    def test_fewer_than_three_points_are_kept(self):
        points = [Vec(0, 0, 0), Vec(1, 0, 0)]
        self.assertEqual(planar_snap(points), points)


if __name__ == "__main__":
    unittest.main()
