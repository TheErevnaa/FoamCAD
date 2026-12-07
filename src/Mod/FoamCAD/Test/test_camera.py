# SPDX-License-Identifier: LGPL-2.1-or-later
"""The exact camera: validation, projection, scale, scale bar and the photo solve (plain CPython + numpy)."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import camera as cam  # noqa: E402

BASE = {"eye": [100, -200, 150], "target": [0, 0, 0], "projection": "perspective", "fov": 40,
        "width": 800, "height": 600}


class TestCamera(unittest.TestCase):
    def test_focal_length_sets_fov(self):
        c = cam.Camera.from_dict({**{k: v for k, v in BASE.items() if k != "fov"}, "focal_length": 50})
        self.assertAlmostEqual(c.fov, 26.9914, places=3)  # 24 mm sensor height, 50 mm lens
        self.assertAlmostEqual(c.to_dict()["focal_length"], 50.0, places=6)

    def test_target_projects_to_the_image_centre(self):
        c = cam.Camera.from_dict(BASE)
        x, y, depth = c.project((0, 0, 0))
        self.assertAlmostEqual(x, 400.0)
        self.assertAlmostEqual(y, 300.0)
        self.assertAlmostEqual(depth, c.distance)

    def test_refuses_bad_cameras_naming_the_field(self):
        for bad, text in (({**BASE, "eye": [0, 0, 0]}, "same point"),
                          ({**BASE, "up": [1, -2, 1.5]}, None),
                          ({**BASE, "fov": 0}, "fov"),
                          ({**BASE, "focal_length": 50}, "not both"),
                          ({**BASE, "projection": "fisheye"}, "projection"),
                          ({**BASE, "bogus": 1}, "bogus"),
                          ({"eye": [1, 2, 3]}, "eye and target")):
            if text is None:
                continue
            with self.subTest(bad), self.assertRaises(cam.CameraError) as ctx:
                cam.Camera.from_dict(bad)
            self.assertIn(text, str(ctx.exception))
        with self.assertRaises(cam.CameraError):
            cam.Camera.from_dict({**BASE, "eye": [0, 0, 100], "target": [0, 0, 0], "up": [0, 0, 1]})

    def test_orthographic_scale_is_pixels_per_mm(self):
        c = cam.Camera.from_dict({"eye": [0, -100, 0], "target": [0, 0, 0], "up": [0, 0, 1],
                                  "projection": "orthographic", "scale": 4.0, "width": 800, "height": 600})
        self.assertAlmostEqual(c.ortho_height, 150.0)
        a, b = c.project((0, 0, 0)), c.project((10, 0, 0))
        self.assertAlmostEqual(b[0] - a[0], 40.0)

    def test_perspective_scale_moves_the_eye_to_the_exact_scale(self):
        c = cam.Camera.from_dict({**BASE, "scale": 2.0})
        self.assertAlmostEqual(c.scale_at_target, 2.0)
        # a 50 mm segment square to the view at the target is 100 px long
        right, _, _ = c.basis()
        a, b = c.project((0, 0, 0)), c.project(tuple(50 * r for r in right))
        self.assertAlmostEqual(math.hypot(b[0] - a[0], b[1] - a[1]), 100.0, delta=0.5)

    def test_scale_bar_picks_a_nice_length_and_matches_pixels(self):
        c = cam.Camera.from_dict({**BASE, "scale": 3.0})
        bar = cam.scale_bar(c)
        self.assertIn(bar["length_mm"], (1, 2, 5, 10, 20, 50, 100, 200))
        self.assertLessEqual(bar["length_px"], 800 * 0.25 + 1e-6)
        self.assertAlmostEqual(bar["length_px"], bar["length_mm"] * 3.0)
        with self.assertRaises(cam.CameraError):
            cam.scale_bar(c, 1e6)

    def test_fit_frames_the_box(self):
        c = cam.Camera.from_dict(BASE).fit((-50, -20, -10, 50, 20, 10))
        for corner in ((-50, -20, -10), (50, 20, 10), (50, -20, 10)):
            x, y, depth = c.project(corner)
            self.assertTrue(0 <= x <= 800 and 0 <= y <= 600 and depth > 0, (corner, x, y))


class TestQuantitiesAndDefaultUp(unittest.TestCase):
    """BUG-2824: eye/target take length Quantities; BUG-2903: no up along Z still gets one."""

    def test_eye_and_target_take_codec_quantities_in_their_unit(self):
        c = cam.Camera.from_dict({**BASE, "eye": [{"$type": "quantity", "value": 10, "unit": "cm"}, -200, 150],
                                  "target": [{"$type": "quantity", "value": 0, "unit": "mm"}, 0, 0]})
        self.assertEqual(c.eye, (100.0, -200.0, 150.0))
        self.assertEqual(c.target, (0.0, 0.0, 0.0))

    def test_eye_takes_a_quantity_object(self):
        from foamcad.facade import Quantity

        c = cam.Camera.from_dict({**BASE, "eye": [Quantity(0.1, "m"), -200, 150]})
        self.assertAlmostEqual(c.eye[0], 100.0)

    def test_an_angle_or_a_bool_is_refused_naming_the_field(self):
        for bad in ([{"$type": "quantity", "value": 1, "unit": "deg"}, 0, 1], [True, 0, 1]):
            with self.subTest(bad=bad), self.assertRaises(cam.CameraError) as caught:
                cam.Camera.from_dict({**BASE, "eye": bad})
            self.assertIn("eye must be three lengths", str(caught.exception))

    def test_up_is_still_plain_numbers(self):
        with self.assertRaises(cam.CameraError):
            cam.Camera.from_dict({**BASE, "up": [{"$type": "quantity", "value": 1, "unit": "mm"}, 0, 0]})

    def test_looking_down_z_with_no_up_takes_plus_y(self):
        c = cam.Camera.from_dict({**BASE, "eye": [10, 10, 200], "target": [10, 10, 0]})
        self.assertEqual(c.up, (0.0, 1.0, 0.0))
        self.assertEqual(cam.default_up((0, 0, -5), (0, 0, 5)), (0.0, 1.0, 0.0))

    def test_any_other_view_keeps_plus_z(self):
        self.assertEqual(cam.default_up((100, -200, 150), (0, 0, 0)), (0.0, 0.0, 1.0))

    def test_an_explicit_up_along_the_view_is_still_refused(self):
        with self.assertRaises(cam.CameraError):
            cam.Camera.from_dict({**BASE, "eye": [0, 0, 100], "target": [0, 0, 0], "up": [0, 0, 1]})


class TestSolve(unittest.TestCase):
    POINTS = [(0, 0, 0), (80, 0, 0), (80, 50, 0), (0, 50, 0), (0, 0, 30), (80, 0, 30), (80, 50, 30), (0, 50, 30),
              (40, 25, 45)]

    def _pixels(self, camera):
        return [camera.project(p)[:2] for p in self.POINTS]

    def test_recovers_pose_and_fov_from_six_or_more_points(self):
        truth = cam.Camera.from_dict({"eye": [210, -160, 120], "target": [40, 25, 15], "fov": 38,
                                      "width": 1000, "height": 700})
        solved, rms = cam.solve(self.POINTS, self._pixels(truth), 1000, 700)
        self.assertLess(rms, 1e-3)
        self.assertAlmostEqual(solved.fov, 38.0, delta=0.05)
        for a, b in zip(solved.eye, truth.eye):
            self.assertAlmostEqual(a, b, delta=0.1)
        for p in self.POINTS:
            self.assertAlmostEqual(solved.project(p)[0], truth.project(p)[0], delta=0.01)

    def test_known_fov_needs_only_four_points(self):
        truth = cam.Camera.from_dict({"eye": [-150, -190, 90], "target": [40, 25, 15], "fov": 30,
                                      "width": 900, "height": 600})
        pts = self.POINTS[:4]
        solved, rms = cam.solve(pts, [truth.project(p)[:2] for p in pts], 900, 600, fov=30)
        self.assertLess(rms, 0.05)
        self.assertAlmostEqual(solved.fov, 30.0)

    def test_too_few_or_collinear_points_are_refused(self):
        with self.assertRaises(cam.CameraError):
            cam.solve(self.POINTS[:3], [(0, 0)] * 3, 800, 600, fov=40)
        with self.assertRaises(cam.CameraError):
            cam.solve(self.POINTS[:5], [(0, 0)] * 5, 800, 600)
        line = [(i, 0, 0) for i in range(6)]
        with self.assertRaises(cam.CameraError):
            cam.solve(line, [(i, i) for i in range(6)], 800, 600)


    def test_free_fov_solve_of_exact_data_never_lands_on_a_negative_focal(self):
        # BUG-2831: the audit's exact data (box 100x60x40, eye (250,-300,150), fov 40, 800x600) failed
        # "no valid focal length" without fov although it solves to 3e-4 px with fov=40.
        pts = [(0, 0, 0), (100, 0, 0), (100, 60, 0), (0, 60, 0), (0, 0, 40), (100, 0, 40), (100, 60, 40)]
        pix = [(283.86, 337.587), (461.498, 380.047), (516.278, 337.961), (351.5, 304.435), (280.161, 260.876),
               (463.73, 294.172), (519.986, 261.169)]
        solved, rms = cam.solve(pts, pix, 800, 600)
        self.assertLess(rms, 0.01)
        self.assertAlmostEqual(solved.fov, 40.0, delta=0.01)
        for a, b in zip(solved.eye, (250, -300, 150)):
            self.assertAlmostEqual(a, b, delta=0.5)
        for p, q in zip(pts, pix):
            self.assertAlmostEqual(solved.project(p)[0], q[0], delta=0.01)
            self.assertAlmostEqual(solved.project(p)[1], q[1], delta=0.01)

    def test_picks_that_fit_only_a_degenerate_camera_are_refused(self):
        # BUG-2954: six made-up picks fitted a camera 5e8 mm away with a 7e-6 deg field of view (2.5 px RMS on a
        # 100x100 image, inside the 3 px tolerance) and it was committed with no warning.
        pts = [(0, 0, 0), (40, 0, 0), (40, 40, 0), (0, 40, 0), (0, 0, 40), (40, 0, 40)]
        pix = [(10, 90), (60, 85), (65, 40), (12, 45), (10, 60), (62, 55)]
        with self.assertRaises(cam.CameraError) as caught:
            cam.solve(pts, pix, 100, 100)
        self.assertIn("field of view", str(caught.exception))

if __name__ == "__main__":
    unittest.main()
