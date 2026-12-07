# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-902: a named view keeps the full structured camera (eye, target, up, projection, fov, scale), not only
Coin's Inventor text, so it can be restored exactly and handed to CAD.CAMERA.RENDER / view_capture.

Since BUG-2779 a named view is a camera in the document's camera store; the views an older file kept in its
Meta (``FoamCAD.NamedViews``) read from there as cameras, exact camera first."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import camera as cam  # noqa: E402
from foamcad.cad import camera_ops as ops  # noqa: E402

_INVENTOR = ("#Inventor V2.1 ascii\nPerspectiveCamera {\n  position 0 0 100\n  orientation 0 0 1  0\n"
             "  focalDistance 100\n  heightAngle 0.78539819\n}\n")


def _meta(**views):
    return {ops.VIEWS_KEY: json.dumps(views)}


class NamedViewCameraTests(unittest.TestCase):
    def camera(self):
        return cam.Camera(eye=(100, -200, 80), target=(0, 0, 10), fov=33, width=800, height=600)

    def test_exact_camera_of_an_older_file_round_trips(self):
        store = ops.load_store(_meta(Hero={"camera": _INVENTOR, "exact": self.camera().to_dict()}))
        restored = cam.Camera.from_dict(store["Hero"]["camera"])
        self.assertAlmostEqual(restored.fov, 33)
        self.assertEqual(restored.eye, (100, -200, 80))

    def test_the_stored_form_reads_back_without_a_fov_focal_clash(self):
        stored = ops.load_store(_meta(Hero={"camera": _INVENTOR, "exact": self.camera().to_dict()}))["Hero"]["camera"]
        self.assertNotIn("focal_length", stored)
        self.assertNotIn("scale", stored)

    def test_views_without_one_read_from_the_inventor_text(self):
        camera = cam.Camera.from_dict(ops.load_store(_meta(Old={"camera": _INVENTOR}))["Old"]["camera"])
        self.assertEqual(tuple(round(c, 6) for c in camera.eye), (0, 0, 100))
        self.assertAlmostEqual(camera.fov, 45, places=4)

    def test_a_damaged_exact_camera_falls_back_to_the_inventor_text(self):
        store = ops.load_store(_meta(Bad={"camera": _INVENTOR, "exact": {"eye": "nope"}},
                                     Worse={"camera": "#Inventor", "exact": {"eye": "nope"}}))
        self.assertEqual(sorted(store), ["Bad"])


if __name__ == "__main__":
    unittest.main()
