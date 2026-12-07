# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-42: the underlay panel's pure helpers (`Gui.underlay`)."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import underlay  # noqa: E402


def obj(name, type_id=underlay.TYPE):
    return SimpleNamespace(Name=name, TypeId=type_id)


class RayPlaneTest(unittest.TestCase):
    def test_straight_down_onto_xy(self):
        self.assertEqual(underlay.ray_plane((3, 4, 10), (0, 0, -1), (0, 0, 0), (0, 0, 1)), (3, 4, 0))

    def test_offset_plane_and_slanted_ray(self):
        # From (0, 0, 0) along (1, 1, 1) to the plane x = 5.
        self.assertEqual(underlay.ray_plane((0, 0, 0), (1, 1, 1), (5, 0, 0), (1, 0, 0)), (5, 5, 5))

    def test_parallel_ray_misses(self):
        self.assertIsNone(underlay.ray_plane((0, 0, 1), (1, 0, 0), (0, 0, 0), (0, 0, 1)))


class SelectedUnderlayTest(unittest.TestCase):
    def setUp(self):
        self.doc = SimpleNamespace(Objects=[obj("A"), obj("Box", "Part::Box"), obj("B")])

    def test_the_selected_one(self):
        self.assertEqual(underlay.selected_underlay(self.doc, [obj("B")]), "B")

    def test_two_selected_is_ambiguous(self):
        self.assertIsNone(underlay.selected_underlay(self.doc, [obj("A"), obj("B")]))

    def test_nothing_selected_needs_a_single_underlay(self):
        self.assertIsNone(underlay.selected_underlay(self.doc, []))
        single = SimpleNamespace(Objects=[obj("Only"), obj("Box", "Part::Box")])
        self.assertEqual(underlay.selected_underlay(single, []), "Only")
        self.assertEqual(underlay.selected_underlay(single, [obj("Box", "Part::Box")]), "Only")


class DistanceTest(unittest.TestCase):
    def test_distance(self):
        self.assertEqual(underlay.distance((0, 0, 0), (3, 4, 0)), 5.0)


if __name__ == "__main__":
    unittest.main()
