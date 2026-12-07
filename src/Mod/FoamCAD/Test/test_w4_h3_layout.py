# SPDX-License-Identifier: LGPL-2.1-or-later
"""W4 H-3 (BUG-1822): pure checks of the default-placement arithmetic."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.drawing import layout as LY  # noqa: E402

A3 = (420.0, 297.0)


class FreeSlotTests(unittest.TestCase):
    def test_preferred_spot_kept_when_free(self):
        self.assertEqual(LY.free_slot(A3, (40, 20), (200, 150), []), (200.0, 150.0))

    def test_clamped_inside_margin(self):
        x, y = LY.free_slot(A3, (40, 20), (415, 2), [])
        rect = LY.around((x, y), (40, 20))
        self.assertTrue(LY.inside(rect, A3))

    def test_avoids_obstacle_with_gap(self):
        block = (100, 100, 200, 200)
        x, y = LY.free_slot(A3, (40, 20), (150, 150), [block])
        rect = LY.around((x, y), (40, 20))
        self.assertFalse(LY.overlaps(rect, LY.inflate(block, LY.GAP_MM)))
        self.assertTrue(LY.inside(rect, A3))

    def test_none_when_nothing_fits(self):
        self.assertIsNone(LY.free_slot(A3, (40, 20), (200, 150), [(0, 0, 420, 297)]))
        self.assertIsNone(LY.free_slot((50, 50), (40, 20), (25, 25), []))

    def test_deterministic(self):
        obstacles = [(50, 50, 150, 120), (160, 60, 260, 140)]
        self.assertEqual(LY.free_slot(A3, (60, 30), (150, 100), obstacles), LY.free_slot(A3, (60, 30), (150, 100), list(reversed(obstacles))))

    def test_table_size(self):
        w, h = LY.table_size([LY.column_px(30)] * 2, [LY.column_px(6)] * 3)
        self.assertAlmostEqual(w, 60, delta=0.5)
        self.assertAlmostEqual(h, 18, delta=0.5)


if __name__ == "__main__":
    unittest.main()
