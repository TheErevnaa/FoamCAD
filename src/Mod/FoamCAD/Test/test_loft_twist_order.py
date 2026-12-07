"""Unit test: loft_ext.net_twist, the turn that makes CAD.LOFT list clockwise sections last to first (BUG-2334)."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad.loft_ext import net_twist, starts_follow_twist  # noqa: E402


def ellipse(x, a, b, turn_deg, reverse=False, n=64):
    """Ellipse in the plane x = const, major axis turned about +X; its parameter runs counter-clockwise
    about +X (or clockwise with `reverse`)."""
    t = math.radians(turn_deg)
    points = []
    for k in range(n):
        phi = 2 * math.pi * k / n * (-1 if reverse else 1)
        u, v = a * math.cos(phi), b * math.sin(phi)
        points.append((x, u * math.cos(t) - v * math.sin(t), u * math.sin(t) + v * math.cos(t)))
    return points


class NetTwist(unittest.TestCase):
    def test_counter_clockwise_is_positive(self):
        sections = [ellipse(x, 20, 3, r) for x, r in ((0, 0), (30, 12), (60, 24), (100, 40))]
        self.assertAlmostEqual(net_twist(sections), 40.0, places=6)

    def test_clockwise_is_negative(self):
        sections = [ellipse(x, 20, 3, r) for x, r in ((0, 90), (30, 78), (60, 66), (100, 50))]
        self.assertAlmostEqual(net_twist(sections), -40.0, places=6)

    def test_listing_last_to_first_flips_the_sign(self):
        # the turn is about each section's own normal, which does not follow the list order
        sections = [ellipse(x, 20, 3, r) for x, r in ((0, 0), (30, -12), (60, -24), (100, -40))]
        self.assertAlmostEqual(net_twist(sections[::-1]), 40.0, places=6)

    def test_a_curve_running_the_other_way_flips_the_sign(self):
        sections = [ellipse(x, 20, 3, r, reverse=True) for x, r in ((0, 0), (30, 12), (60, 24))]
        self.assertAlmostEqual(net_twist(sections), -24.0, places=6)

    def test_turn_wraps_at_the_half_turn_symmetry(self):
        # an ellipse turned 170 deg is the same ellipse turned -10 deg
        self.assertAlmostEqual(net_twist([ellipse(0, 20, 3, 0), ellipse(30, 20, 3, 170)]), -10.0, places=6)

    def test_round_sections_have_no_turn(self):
        self.assertEqual(net_twist([ellipse(0, 10, 10, 0), ellipse(30, 10, 10, -30)]), 0.0)

    def test_untwisted_sections_have_no_turn(self):
        sections = [ellipse(x, 20 - x / 10, 3, 15) for x in (0, 30, 60)]
        self.assertAlmostEqual(net_twist(sections), 0.0, places=9)


class StartsFollowTwist(unittest.TestCase):
    """BUG-2358: twisting one-edge sections whose starts turn with them skip OCCT's compatibility step."""

    def test_ellipses_start_on_their_turning_major_axis(self):
        for turns in ((0, 12, 24, 40), (0, -12, -24, -40), (90, 78, 66, 50)):
            sections = [ellipse(x, 20, 3, r) for x, r in zip((0, 30, 60, 100), turns)]
            self.assertTrue(starts_follow_twist(sections), turns)

    def test_untwisted_sections_keep_the_check(self):
        self.assertFalse(starts_follow_twist([ellipse(x, 20, 3, 15) for x in (0, 30, 60)]))

    def test_round_sections_keep_the_check(self):
        self.assertFalse(starts_follow_twist([ellipse(0, 10, 10, 0), ellipse(30, 20, 3, 30)]))

    def test_a_start_left_behind_keeps_the_check(self):
        b = ellipse(30, 20, 3, 30)
        self.assertFalse(starts_follow_twist([ellipse(0, 20, 3, 0), b[16:] + b[:16]]))

    def test_sections_running_opposite_ways_keep_the_check(self):
        self.assertFalse(starts_follow_twist([ellipse(0, 20, 3, 0), ellipse(30, 20, 3, 12, reverse=True)]))


if __name__ == "__main__":
    unittest.main()
