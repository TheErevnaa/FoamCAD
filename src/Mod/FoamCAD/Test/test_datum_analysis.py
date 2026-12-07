# SPDX-License-Identifier: LGPL-2.1-or-later
"""Datums, part compare, draft analysis: the pure arithmetic (FT-15/17/18, CF-10; plain CPython)."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import analysis_math as am  # noqa: E402


class FitPlane(unittest.TestCase):
    def test_exact_tilted_plane(self):
        pts = [(3, 0, 0), (0, 3, 0), (0, 0, 3), (1, 1, 1), (2, 0.5, 0.5)]
        fit = am.fit_plane(pts)
        s = 1 / math.sqrt(3)
        for got, want in zip(fit["normal"], (s, s, s)):
            self.assertAlmostEqual(got, want, places=9)
        self.assertLess(fit["rms"], 1e-9)
        self.assertLess(fit["max_deviation"], 1e-9)

    def test_noise_rms_is_the_offset(self):
        pts = [(0, 0, 0.1), (1, 0, -0.1), (0, 1, -0.1), (1, 1, 0.1)]
        fit = am.fit_plane(pts)
        self.assertAlmostEqual(abs(fit["normal"][2]), 1.0, places=6)
        self.assertAlmostEqual(fit["rms"], 0.1, places=9)
        self.assertAlmostEqual(fit["max_deviation"], 0.1, places=9)
        self.assertAlmostEqual(fit["centroid"][2], 0.0, places=12)

    def test_sign_is_deterministic(self):
        a = am.fit_plane([(0, 0, 0), (1, 0, 0), (0, 1, 0)])["normal"]
        b = am.fit_plane([(0, 0, 0), (0, 1, 0), (1, 0, 0)])["normal"]
        self.assertEqual(a, b)
        self.assertGreater(a[2], 0)

    def test_refusals(self):
        with self.assertRaisesRegex(ValueError, "at least 3"):
            am.fit_plane([(0, 0, 0), (1, 0, 0)])
        with self.assertRaisesRegex(ValueError, "one line"):
            am.fit_plane([(0, 0, 0), (1, 1, 1), (2, 2, 2), (5, 5, 5)])


class ParseXyz(unittest.TestCase):
    def test_delimiters_comments_header_scale(self):
        text = "x,y,z\n# note\n1,2,3\n4;5;6 // tail\n7\t8\t9\n\n10 11 12 99\n"
        self.assertEqual(am.parse_xyz(text, 2.0),
                         [(2, 4, 6), (8, 10, 12), (14, 16, 18), (20, 22, 24)])

    def test_bad_line_is_located(self):
        with self.assertRaisesRegex(ValueError, "line 3"):
            am.parse_xyz("1 2 3\n4 5 6\nfoo bar baz\n")
        with self.assertRaisesRegex(ValueError, "line 2.*2 column"):
            am.parse_xyz("1 2 3\n4 5\n")

    def test_empty_and_nonfinite(self):
        with self.assertRaisesRegex(ValueError, "no X Y Z"):
            am.parse_xyz("# nothing\n\n")
        with self.assertRaisesRegex(ValueError, "finite"):
            am.parse_xyz("1 2 nan\n")


class Draft(unittest.TestCase):
    def test_angle(self):
        self.assertAlmostEqual(am.draft_angle_deg((0, 0, 1), (0, 0, 1)), 90.0)
        self.assertAlmostEqual(am.draft_angle_deg((1, 0, 0), (0, 0, 1)), 0.0)
        self.assertAlmostEqual(am.draft_angle_deg((0, 0, -1), (0, 0, 1)), -90.0)
        s = math.sin(math.radians(3))
        self.assertAlmostEqual(am.draft_angle_deg((math.sqrt(1 - s * s), 0, s), (0, 0, 1)), 3.0)

    def test_classes(self):
        c = am.classify_face
        self.assertEqual(c([90, 90], 1, 3), "ok_top")
        self.assertEqual(c([-45, -50], 1, 3), "ok_bottom")
        self.assertEqual(c([2.0, 2.5], 1, 3), "marginal")
        self.assertEqual(c([0.0, 0.0], 1, 3), "insufficient")
        self.assertEqual(c([10, -10], 1, 3), "split")
        self.assertEqual(c([10, 10], 1, 3, shadowed=True), "undercut")
        self.assertEqual(c([1.0], 1, 3), "marginal")  # exactly the minimum passes it
        with self.assertRaises(ValueError):
            c([], 1, 3)

    def test_unit(self):
        self.assertEqual(am.unit((0, 0, 5)), (0, 0, 1))
        with self.assertRaisesRegex(ValueError, "zero"):
            am.unit((0, 0, 0))

    def test_every_class_has_a_colour(self):
        self.assertEqual(set(am.DRAFT_COLOURS), set(am.DRAFT_CLASSES))


class Inventories(unittest.TestCase):
    def test_diff(self):
        old = {"A": {"type_id": "Part::Box", "label": "A", "bbox": [0, 0, 0, 1, 1, 1], "volume": 1.0},
               "B": {"type_id": "Part::Box", "label": "B", "bbox": [0, 0, 0, 1, 1, 1], "volume": 1.0},
               "C": {"type_id": "Part::Box", "label": "C", "volume": 1.0}}
        new = {"A": dict(old["A"], volume=1.0000001),
               "B": dict(old["B"], bbox=[0, 0, 0, 2, 1, 1], volume=2.0),
               "D": {"type_id": "Part::Box", "label": "D"}}
        got = am.diff_inventories(old, new, 1e-6)
        self.assertEqual(got["added"], ["D"])
        self.assertEqual(got["removed"], ["C"])
        self.assertEqual(got["changed"], {"B": ["bbox", "volume"]})


if __name__ == "__main__":
    unittest.main()
