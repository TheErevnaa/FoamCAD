# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fix round lane g: the parts of the view, colour and light defects that need no window (BUG-5159, 5160, 5182,
5183, 5186, 5188, 5202). The screen scenarios are in the round's harness."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.scene import handlers as h  # noqa: E402
from foamcad.scene import model as m  # noqa: E402
from Gui import manipulator, native_calls, theme_lines  # noqa: E402


class Fit(unittest.TestCase):  # BUG-5182 / 5202
    part = (0, 0, 0, 50, 30, 20)

    def test_first_geometry_and_a_new_scale_are_framed(self):
        self.assertTrue(native_calls.grew(None, self.part))
        self.assertTrue(native_calls.grew(self.part, (-250, -250, -250, 500, 280, 270)))

    def test_an_ordinary_new_body_leaves_the_view(self):
        self.assertFalse(native_calls.grew(self.part, (60, 0, 0, 110, 30, 20)))


class NoBodyPicked(unittest.TestCase):  # BUG-5159 / 5183
    def test_the_handle_does_not_move_the_camera(self):
        handle = types.SimpleNamespace(edited_object=None)  # no view: touching it would raise
        self.assertIsNone(manipulator.ParameterHandle._keep_reachable(handle, None))


class Colours(unittest.TestCase):  # BUG-5160 / 5188
    def test_stock_annotation_colours_follow_the_background(self):
        for stock in (0x000000FF, 0x212529FF):
            self.assertEqual(theme_lines.updated_annotation_colour(stock, theme_lines.WHITE), theme_lines.WHITE)

    def test_a_chosen_colour_stays(self):
        self.assertIsNone(theme_lines.updated_annotation_colour(0xFF0000FF, theme_lines.WHITE))

    def test_only_vertices(self):
        def obj(kind, vertices, edges):  # BUG-5232: no Vertexes / Edges here: listing them froze a large model
            count = {"Vertex": vertices, "Edge": edges}
            shape = types.SimpleNamespace(ShapeType=kind, countElement=count.get, isNull=lambda: False)
            return types.SimpleNamespace(Shape=shape)

        self.assertTrue(theme_lines.only_vertices(obj("Vertex", 1, 0)))
        self.assertTrue(theme_lines.only_vertices(obj("Compound", 3, 0)))
        self.assertFalse(theme_lines.only_vertices(obj("Compound", 2, 1)))
        self.assertFalse(theme_lines.only_vertices(obj("Solid", 8, 12)))
        self.assertFalse(theme_lines.only_vertices(types.SimpleNamespace()))


class SunRig(unittest.TestCase):  # BUG-5186
    def test_the_sun_is_beside_the_viewer_at_45_degrees(self):
        for view in ((None, None), ([0.0, 1.0, 0.0], [0.0, 0.0, 1.0])):
            forward, right, _up = h.view_axes(*view)
            (_label, values), = h.rig_lights(m.RIG_SUN, *view)
            x, y, z = values["Direction"]  # the way the light travels
            self.assertAlmostEqual(z * z, x * x + y * y)
            self.assertLess(z, 0.0)
            self.assertGreater(x * right[0] + y * right[1], 0.5)  # from the left: shadows fall to the right


if __name__ == "__main__":
    unittest.main()
