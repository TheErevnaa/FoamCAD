# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2309: the tight box of a trimmed freeform solid is cut back to its tessellation. Plain CPython."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad.handlers import clamp_box  # noqa: E402


class Clamp(unittest.TestCase):
    def test_a_box_that_kept_the_uncut_extent_is_cut_back(self):
        # a loft reaching y = -57.6, cut at y = -45.5: the tessellation stops at the cut face
        uncut = (-10.0, -57.6, -5.0, 10.0, 0.0, 5.0)
        mesh = [(-9.9, -45.5, -4.9), (9.9, -45.5, 4.9), (0.0, 0.0, 0.0), (-10.0, -20.0, 5.0), (10.0, -30.0, -5.0)]
        out = clamp_box(uncut, mesh, 0.01)
        self.assertAlmostEqual(out[1], -45.51)
        self.assertAlmostEqual(out[4], 0.0 + 0.0, delta=0.011)
        self.assertEqual(out[0], -10.0)  # an extent the mesh reaches is kept

    def test_never_wider_than_the_kernel_box_and_never_inside_the_mesh(self):
        bounds = (0.0, 0.0, 0.0, 10.0, 10.0, 10.0)
        out = clamp_box(bounds, [(-5.0, 1.0, 1.0), (20.0, 9.0, 9.0)], 0.1)
        self.assertEqual((out[0], out[3]), (0.0, 10.0))
        self.assertLessEqual(out[1], 0.9)
        self.assertGreaterEqual(out[4], 9.0)


if __name__ == "__main__":
    unittest.main()
