# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2304: `Points[i].x` reaches a polyline's `Nodes`, and the hint no longer garbles the property name."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.facade.params import add_next_action  # noqa: E402
from foamcad.param import handlers  # noqa: E402


class V:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z


class Polygon:
    """A Part::Polygon: `Nodes`, no `Points`."""

    def __init__(self):
        self.Nodes = [V(0, 0, 0), V(1, 2, 3)]


class Spline:
    def __init__(self):
        self.Points = [V(5, 5, 5)]


class Nodes(unittest.TestCase):
    def test_points_path_reaches_nodes_of_a_polyline(self):
        poly = Polygon()
        self.assertTrue(handlers._has_path(poly, "Points[1].z"))
        self.assertEqual(handlers._read_path(poly, "Points[1].z"), 3)
        handlers._set_path(poly, ["Points[1]", "z"], 9.0)
        self.assertEqual(poly.Nodes[1].z, 9.0)

    def test_nodes_path_still_works_and_other_curves_keep_points(self):
        self.assertTrue(handlers._has_path(Polygon(), "Nodes[0].x"))
        spline = Spline()
        handlers._set_path(spline, ["Points[0]", "x"], 7.0)
        self.assertEqual(spline.Points[0].x, 7.0)

    def test_a_missing_indexed_property_message_is_not_garbled(self):
        text = add_next_action("PARAM.BIND.PROPERTY: Prof has no property 'Pts[1].x'. A binding fails later.")
        self.assertIn("'Pts[1].x'", text)
        self.assertNotIn("Points -- check", text)
        self.assertEqual(text.count("check the spelling"), 1)
        again = add_next_action(text)
        self.assertEqual(again, text)


if __name__ == "__main__":
    unittest.main()
