# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-31: the zebra / isophote stripe arithmetic (`foamcad.cad.zebra`)."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import zebra  # noqa: E402

_GUI = Path(__file__).resolve().parents[1] / "Gui" / "zebra.py"


class OptionTests(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(zebra.options(), {**zebra.DEFAULTS, "width": 0.5})

    def test_refusals_name_the_option(self):
        for bad, word in (({"style": "chrome"}, "style"), ({"direction": "w"}, "direction"),
                          ({"stripes": 0}, "stripes"), ({"stripes": 101}, "stripes"),
                          ({"stripes": 2.5}, "stripes"), ({"stripes": True}, "stripes"),
                          ({"width": 0.0}, "width"), ({"width": "half"}, "width"),
                          ({"colour": 1}, "unknown")):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as caught:
                    zebra.options(bad)
                self.assertIn(word, str(caught.exception))

    def test_world_axes_follow_the_model(self):
        self.assertFalse(zebra.world_fixed(zebra.options({"direction": "screen_y"})))
        self.assertTrue(zebra.world_fixed(zebra.options({"direction": "z"})))


class ReflectionTests(unittest.TestCase):
    def test_reflection_follows_opengl(self):
        # A ray straight in, onto a face turned 45 degrees, leaves sideways.
        r = zebra.reflect((0.0, 0.0, -1.0), (0.0, 1.0, 1.0))
        for a, e in zip(r, (0.0, 1.0, 0.0)):
            self.assertAlmostEqual(a, e, places=12)


class PhaseTests(unittest.TestCase):
    def test_isophote_bands_equal_angle_to_the_light(self):
        opts = zebra.options({"style": "isophote", "direction": "z", "stripes": 4})
        self.assertAlmostEqual(zebra.stripe_phase((0, 0, 1), opts), 0.0)
        self.assertAlmostEqual(zebra.stripe_phase((1, 0, 0), opts), 2.0)
        # The same angle around the axis is the same band.
        tilt = math.radians(30)
        a = zebra.stripe_phase((math.sin(tilt), 0, math.cos(tilt)), opts)
        b = zebra.stripe_phase((0, -math.sin(tilt), math.cos(tilt)), opts)
        self.assertAlmostEqual(a, b, places=12)

    def test_zebra_bars_are_constant_along_their_axis(self):
        opts = zebra.options({"direction": "screen_x", "stripes": 6})
        base = zebra.stripe_phase((0.0, 0.3, 1.0), opts)
        for x in (-2.0, -0.5, 0.7, 3.0):
            self.assertAlmostEqual(zebra.stripe_phase((x, 0.3, 1.0), opts), base, places=12)
        self.assertNotAlmostEqual(zebra.stripe_phase((0.0, 0.6, 1.0), opts), base)

    def test_width_is_the_dark_fraction(self):
        opts = zebra.options({"style": "isophote", "direction": "z", "stripes": 1, "width": 0.25})
        self.assertTrue(zebra.is_dark((math.sin(0.2), 0, math.cos(0.2)), opts))  # 0.064 of the period
        self.assertFalse(zebra.is_dark((1, 0, 0), opts))  # half a period


class ShaderParameterTests(unittest.TestCase):
    def test_parameters_carry_the_frame_and_the_options(self):
        opts = zebra.options({"style": "isophote", "direction": "y", "stripes": 7, "width": 0.3})
        got = zebra.shader_parameters(opts)
        a, b, c = zebra._frame(opts)
        self.assertEqual((got["axis"], got["across"], got["centre"]), (a, b, c))
        self.assertEqual((got["stripes"], got["width"], got["isophote"], got["world"]), (7.0, 0.3, 1, 1))
        self.assertIsInstance(got["stripes"], float)  # a GLSL float uniform

    def test_screen_zebra_is_camera_fixed(self):
        got = zebra.shader_parameters(zebra.options())
        self.assertEqual((got["isophote"], got["world"]), (0, 0))

    def test_the_fragment_shader_declares_every_parameter(self):
        source = _GUI.read_text(encoding="utf-8")
        kinds = {tuple: "vec3", int: "int", float: "float"}
        for name, value in zebra.shader_parameters(zebra.options()).items():
            with self.subTest(name=name):
                self.assertIn("uniform %s %s;" % (kinds[type(value)], name), source)


if __name__ == "__main__":
    unittest.main()
