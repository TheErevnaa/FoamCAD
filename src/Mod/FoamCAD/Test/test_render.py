# SPDX-License-Identifier: LGPL-2.1-or-later
"""The headless renderer: exact scale, PNG validity, scale bar (plain CPython + numpy)."""

from __future__ import annotations

import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import camera as cam  # noqa: E402
from foamcad.cad import render  # noqa: E402


def cube(size=50.0):
    h = size / 2.0
    v = np.array([(x, y, z) for x in (-h, h) for y in (-h, h) for z in (-h, h)], dtype=float)
    faces = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6),
             (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    return [(v, np.array(faces), (200, 60, 60))]


def covered(image, background=render.BACKGROUND):
    return np.any(image != np.array(background, dtype=np.uint8), axis=2)


class TestRender(unittest.TestCase):
    def test_orthographic_front_view_has_the_exact_pixel_size(self):
        camera = cam.Camera.from_dict({"eye": [0, -300, 0], "target": [0, 0, 0], "projection": "orthographic",
                                       "scale": 4.0, "width": 400, "height": 300})
        mask = covered(render.render(cube(50.0), camera))
        cols, rows = np.where(mask.any(axis=0))[0], np.where(mask.any(axis=1))[0]
        self.assertEqual(cols.max() - cols.min() + 1, 200)  # 50 mm * 4 px/mm
        self.assertEqual(rows.max() - rows.min() + 1, 200)

    def test_perspective_scale_fixes_the_target_plane_size(self):
        camera = cam.Camera.from_dict({"eye": [0, -400, 0], "target": [0, 0, 0], "fov": 30, "scale": 2.0,
                                       "width": 400, "height": 300})
        mask = covered(render.render(cube(40.0), camera))
        cols = np.where(mask.any(axis=0))[0]
        # the near face (20 mm closer than the target plane) is a little larger than 80 px
        self.assertGreaterEqual(cols.max() - cols.min() + 1, 80)
        self.assertLessEqual(cols.max() - cols.min() + 1, 100)

    def test_png_is_valid_and_scale_bar_is_drawn_to_scale(self):
        camera = cam.Camera.from_dict({"eye": [0, -300, 100], "target": [0, 0, 0], "projection": "orthographic",
                                       "scale": 3.0, "width": 320, "height": 240})
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "shot.png")
            info = render.render_png(cube(30.0), camera, path, scale_bar=10)
            with open(path, "rb") as handle:
                data = handle.read()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II", data[16:24]), (320, 240))
        self.assertAlmostEqual(info["scale_bar"]["length_px"], 30.0)
        self.assertAlmostEqual(info["pixels_per_mm"], 3.0)
        image = render.render(cube(30.0), camera, bar=info["scale_bar"])
        row = image[240 - 24 + 1]  # a bar row
        dark = np.where((row < 40).all(axis=1))[0]
        self.assertEqual(dark.max() - dark.min() + 1, 30)

    def test_nearer_surface_hides_farther(self):
        camera = cam.Camera.from_dict({"eye": [0, -300, 0], "target": [0, 0, 0], "projection": "orthographic",
                                       "scale": 2.0, "width": 100, "height": 100})
        near = [(np.array([(-10, -50, -10), (10, -50, -10), (0, -50, 10)], float), np.array([(0, 1, 2)]),
                 (255, 0, 0))]
        far = [(np.array([(-30, 50, -30), (30, 50, -30), (0, 50, 30)], float), np.array([(0, 1, 2)]),
                (0, 0, 255))]
        image = render.render(far + near, camera)
        self.assertGreater(int(image[50, 50][0]), int(image[50, 50][2]))


if __name__ == "__main__":
    unittest.main()
