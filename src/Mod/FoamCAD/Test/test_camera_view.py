# SPDX-License-Identifier: LGPL-2.1-or-later
"""Gui/camera_view.py: the pure Camera <-> Coin camera conversion (the Coin/Qt calls are native checks)."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import camera as cam  # noqa: E402
from Gui import camera_view  # noqa: E402


def round_trip(camera: cam.Camera) -> cam.Camera:
    aspect = camera.width / camera.height
    v = camera_view.coin_values(camera, aspect)
    return camera_view.camera_from_coin(
        v["position"], v["right"], v["up"], v["back"], v["focal_distance"], v["projection"],
        height_angle=v.get("height_angle", 0.0), height=v.get("height", 0.0),
        width_px=camera.width, height_px=camera.height)


class CoinConversionTests(unittest.TestCase):
    def test_landscape_perspective_round_trips(self):
        camera = cam.Camera(eye=(100, -200, 80), target=(5, 5, 5), fov=35, width=800, height=600)
        back = round_trip(camera)
        self.assertAlmostEqual(back.fov, 35, places=9)
        for a, b in zip(back.eye, camera.eye):
            self.assertAlmostEqual(a, b, places=9)
        for a, b in zip(back.target, camera.target):
            self.assertAlmostEqual(a, b, places=9)

    def test_portrait_vertical_fov_survives_the_narrow_side_rule(self):
        camera = cam.Camera(eye=(0, -300, 0), target=(0, 0, 0), up=(0, 0, 1), fov=40, width=300, height=600)
        v = camera_view.coin_values(camera, camera.aspect)
        # Coin's heightAngle is then the horizontal angle: tan(h/2) = tan(fov/2) * aspect.
        self.assertAlmostEqual(math.tan(v["height_angle"] / 2), math.tan(math.radians(40) / 2) * 0.5)
        self.assertAlmostEqual(round_trip(camera).fov, 40, places=9)

    def test_orthographic_scale_is_preserved(self):
        camera = cam.Camera(eye=(0, 0, 500), target=(0, 0, 0), up=(0, 1, 0), projection="orthographic",
                            ortho_height=75, width=400, height=300).with_scale(4.0)
        self.assertAlmostEqual(round_trip(camera).scale_at_target, 4.0, places=9)
        portrait = camera.with_size(300, 400)
        self.assertAlmostEqual(round_trip(portrait).scale_at_target, portrait.scale_at_target, places=9)

    def test_perspective_scale_is_preserved(self):
        camera = cam.Camera(eye=(0, -400, 0), target=(0, 0, 0), fov=30, width=640, height=480).with_scale(2.5)
        self.assertAlmostEqual(round_trip(camera).scale_at_target, 2.5, places=9)


if __name__ == "__main__":
    unittest.main()
