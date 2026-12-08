# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4631: a linear drag arrow that points into the screen is drawn longer, so it never reads as a stub.

Plain CPython: ``readable_scale`` is pure.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui.manipulator import READABLE_CAP, READABLE_SHARE, readable_scale  # noqa: E402


class ReadableScale(unittest.TestCase):
    def test_an_arrow_square_to_the_view_keeps_its_size(self):
        self.assertEqual(readable_scale(2.0, (1, 0, 0), (0, 0, -1)), 2.0)

    def test_a_foreshortened_arrow_keeps_its_share_on_screen(self):
        # 70 deg into the screen: sin 20 deg = .342 of its length would show
        import math
        d = (math.sin(math.radians(20)), 0, -math.cos(math.radians(20)))
        size = readable_scale(1.0, d, (0, 0, -1))
        self.assertAlmostEqual(size * math.sin(math.radians(20)), READABLE_SHARE, places=6)

    def test_an_end_on_arrow_grows_no_more_than_the_cap(self):
        self.assertEqual(readable_scale(1.0, (0, 0, 1), (0, 0, -1)), READABLE_CAP)
        self.assertEqual(readable_scale(1.0, (0, 0, 0), (0, 0, -1)), 1.0)


if __name__ == "__main__":
    unittest.main()
