# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-924: a one-sided wall on an open thin sweep / loft section (plain CPython part).

thin_side takes left / right for an open section (the wall lies on that side of the wire's
travel direction, seen against the section plane's normal). The geometry itself is checked
natively in test_e4_sweep_loft_native.py.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foamcad.cad import feature_post as post  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402


class OpenWallSides(unittest.TestCase):
    def test_sides_include_left_and_right(self):
        self.assertEqual(post.OPEN_SIDES, ("left", "right"))
        self.assertEqual(post.ALL_SIDES, post.SIDES + post.OPEN_SIDES)

    def test_check_thin_accepts_open_sides_and_still_refuses_junk(self):
        self.assertEqual(post.check_thin(Quantity(2.0, "mm"), "left"), 2.0)
        self.assertEqual(post.check_thin(Quantity(2.0, "mm"), "right"), 2.0)
        with self.assertRaisesRegex(GeometryError, "thin_side must be one of"):
            post.check_thin(Quantity(2.0, "mm"), "above")

    def test_band_is_whole_is_steiners_strip_area(self):
        import math  # noqa: PLC0415

        # quarter arc r=10, 1 mm to the inside: the strip is pi/4 * (100 - 81) = pi/4 * 19
        self.assertTrue(post.band_is_whole(math.pi / 4 * 19, 5 * math.pi, 4.5 * math.pi, 1.0))
        # straight wire: the band is L * t
        self.assertTrue(post.band_is_whole(30.0, 30.0, 30.0, 1.0))
        # a bend tighter than the wall trims the offset: the area falls short of the untrimmed strip
        self.assertFalse(post.band_is_whole(24.0, 30.0, 30.0, 1.0))
        self.assertFalse(post.band_is_whole(0.0, 0.0, 0.0, 1.0))

    def test_published_schema_lists_left_right_for_sweep_and_loft(self):
        from foamcad.agent.discovery import declared_parameters  # noqa: PLC0415

        for op in ("CAD.SWEEP", "CAD.LOFT"):
            schema = declared_parameters(op)["input_schema"]["properties"]["thin_side"]
            text = repr(schema)
            self.assertIn("left", text, op)
            self.assertIn("right", text, op)


if __name__ == "__main__":
    unittest.main()
