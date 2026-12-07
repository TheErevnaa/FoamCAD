# SPDX-License-Identifier: LGPL-2.1-or-later
"""view_capture with an exact camera, a pixels-per-mm scale and a scale bar (schema, validation, headless route)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import capture_headless as headless  # noqa: E402
from foamcad.agent import mcp  # noqa: E402
from foamcad.agent.errors import CadApiError  # noqa: E402

EXACT = {"eye": [100, -200, 50], "target": [0, 0, 0], "fov": 30, "width": 640, "height": 480}


def schema():
    return next(row for row in mcp.TOOLS if row[0] == "view_capture")[2]


class SchemaTests(unittest.TestCase):
    def test_camera_takes_a_name_or_an_exact_object(self):
        self.assertTrue(mcp._matches("side", schema()["camera"]))
        self.assertTrue(mcp._matches(EXACT, schema()["camera"]))
        self.assertFalse(mcp._matches(5, schema()["camera"]))

    def test_scale_and_scale_bar_are_declared(self):
        self.assertTrue(mcp._matches(4.0, schema()["scale"]))
        self.assertTrue(mcp._matches(True, schema()["scale_bar"]))
        self.assertTrue(mcp._matches(25, schema()["scale_bar"]))


class ValidationTests(unittest.TestCase):
    def check(self, **args):
        mcp.validate_view_capture({"path": "/x.png", **args})

    def test_a_good_exact_camera_passes(self):
        self.check(camera=EXACT, scale=4.0, scale_bar=True)

    def test_a_bad_exact_camera_is_refused_with_the_reason(self):
        with self.assertRaisesRegex(CadApiError, "eye"):
            self.check(camera={"target": [0, 0, 0]})
        with self.assertRaisesRegex(CadApiError, "fov"):
            self.check(camera={**EXACT, "fov": 300})

    def test_an_exact_camera_does_not_mix_with_a_preset(self):
        with self.assertRaisesRegex(CadApiError, "do not also pass"):
            self.check(camera=EXACT, view="top")

    def test_scale_must_be_positive(self):
        with self.assertRaisesRegex(CadApiError, "scale"):
            self.check(scale=0)
        with self.assertRaisesRegex(CadApiError, "scale_bar"):
            self.check(scale_bar=-5)


class HeadlessRouteTests(unittest.TestCase):
    def test_exact_camera_maps_straight_through(self):
        params = headless.render_params({"path": "/x.png", "camera": EXACT, "scale": 4.0, "scale_bar": 50})
        from foamcad.cad.units import mm  # noqa: PLC0415

        # BUG-2300: the documented mm number becomes the length Quantity CAD.CAMERA.RENDER declares
        self.assertEqual(params, {"path": "/x.png", "camera": EXACT, "scale": 4.0, "scale_bar": mm(50.0)})

    def test_a_preset_becomes_a_fitted_camera(self):
        params = headless.render_params({"path": "/x.png", "view": "top", "width": 400, "height": 300})
        self.assertEqual(params["camera"]["up"], [0.0, 1.0, 0.0])
        self.assertEqual(params["camera"]["eye"], [-0.0, -0.0, 1.0])
        self.assertTrue(params["fit"])

    def test_a_direction_along_z_gets_a_y_up(self):
        params = headless.render_params({"path": "/x.png", "direction": [0, 0, -1]})
        self.assertEqual(params["camera"]["up"], [0.0, 1.0, 0.0])

    def test_live_only_options_are_refused_not_dropped(self):
        for extra in ({"clip": {"point": [0, 0, 0], "normal": [0, 0, 1]}}, {"display": "zebra"},
                      {"target": "window"}, {"setup": {}}):
            with self.subTest(extra=extra), self.assertRaisesRegex(CadApiError, "cannot render this headless"):
                headless.render_params({"path": "/x.png", "camera": EXACT, **extra})

    def test_view_current_needs_the_live_view(self):
        with self.assertRaisesRegex(CadApiError, "keeps the user's camera"):
            headless.render_params({"path": "/x.png", "view": "current"})


class GuiDefinitionTests(unittest.TestCase):
    def test_exact_object_and_stored_name_become_an_exact_definition(self):
        from Gui.agent_session import _camera_definition

        definition, name = _camera_definition("Car", {"path": "p", "camera": EXACT}, "view")
        self.assertEqual(definition["exact"], EXACT)
        self.assertFalse(definition["fit"])
        self.assertIsNone(name)
        stored = {"Hero": {"camera": EXACT, "photo": None}}
        definition, name = _camera_definition("Car", {"path": "p", "camera": "Hero", "fit": True}, "view", stored)
        self.assertEqual((definition["exact"], definition["fit"], name), (EXACT, True, "Hero"))

    def test_an_unknown_name_lists_both_kinds_of_saved_camera(self):
        from Gui.agent_session import _camera_definition

        with self.assertRaisesRegex(CadApiError, "Hero"):
            _camera_definition("Car", {"path": "p", "camera": "Nope"}, "view", {"Hero": {"camera": EXACT}})


if __name__ == "__main__":
    unittest.main()
