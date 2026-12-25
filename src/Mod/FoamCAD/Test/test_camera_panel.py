# SPDX-License-Identifier: LGPL-2.1-or-later
"""Gui/camera_panel.py: the pure panel-value parsing (the panels themselves need a GUI session).

BUG-2749/2750/2751/2856 (PLAN-024 1-I): every CAD.CAMERA.SET / RENDER / SOLVE key has a field, and the Camera
panel's preview is the camera Done stores (`camera_ops.camera_for_set`), from any view.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import camera_panel as panel  # noqa: E402
from foamcad.cad import camera as cam  # noqa: E402
from foamcad.cad import camera_ops as ops  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402

VALUES = {"name": " Hero ", "from": panel.THIS_VIEW, "projection": "Perspective", "eye_x": 1, "eye_y": -2,
          "eye_z": 3, "target_x": 0, "target_y": 0, "target_z": 0, "up_x": 0.0, "up_y": 0.0, "up_z": 1.0,
          "fov": 40.0, "focal_length": 0.0, "sensor_height": 24.0, "ortho_height": 250.0, "scale": 0.0,
          "width": 800, "height": 600, "fit": "No", "fit_objects": "", "photo": "", "photo_opacity": 50}
#: A Top view: looking straight down, image up is +Y (BUG-2750: the old fixed up (0, 0, 1) is refused here).
TOP = {**VALUES, "eye_x": 0, "eye_y": 0, "eye_z": 100, "up_x": 0.0, "up_y": 1.0, "up_z": 0.0}


def no_bounds(names):
    raise AssertionError("fit not asked for")


class CameraParamsTests(unittest.TestCase):
    def test_values_become_a_set_request(self):
        params = panel.camera_params(VALUES)
        self.assertEqual(params["name"], "Hero")
        self.assertEqual(params["eye"], [1.0, -2.0, 3.0])
        self.assertEqual(params["up"], [0.0, 0.0, 1.0])
        self.assertEqual((params["fov"].value, params["fov"].unit), (40.0, "deg"))  # BUG-2300: a unit
        self.assertEqual((params["sensor_height"].value, params["sensor_height"].unit), (24.0, "mm"))
        for absent in ("scale", "focal_length", "ortho_height", "from", "fit", "photo"):
            self.assertNotIn(absent, params)

    def test_scale_is_sent_only_when_given(self):
        self.assertEqual(panel.camera_params({**VALUES, "scale": 4.0})["scale"], 4.0)

    def test_orthographic_sends_the_typed_height_and_no_fov(self):
        # BUG-2749: the typed view height, not the height of the view the panel opened on
        params = panel.camera_params({**VALUES, "projection": "Orthographic"})
        self.assertNotIn("fov", params)
        self.assertEqual(params["ortho_height"].value, 250.0)
        scaled = panel.camera_params({**VALUES, "projection": "Orthographic", "scale": 2.0})
        self.assertNotIn("ortho_height", scaled)  # a scale replaces the height, never clashes with it

    def test_a_focal_length_replaces_the_fov(self):
        params = panel.camera_params({**VALUES, "focal_length": 50.0})
        self.assertNotIn("fov", params)
        self.assertEqual(params["focal_length"].value, 50.0)

    def test_from_fit_and_photo(self):
        params = panel.camera_params({**VALUES, "from": "Hero", "fit": "Listed objects", "fit_objects": "Box, Cyl",
                                      "photo": "C:/p.png", "photo_opacity": 30})
        self.assertEqual(params["from"], "Hero")
        self.assertEqual(params["fit"], ["Box", "Cyl"])
        self.assertEqual(params["photo"], {"file": "C:/p.png", "opacity": 0.3})
        self.assertIs(panel.camera_params({**VALUES, "fit": "Visible objects"})["fit"], True)
        with self.assertRaisesRegex(ValueError, "Fit objects"):
            panel.camera_params({**VALUES, "fit": "Listed objects"})


class PreviewIsTheStoredCameraTests(unittest.TestCase):
    """BUG-2750: the panel's params build a camera (no `name` reaches Camera.from_dict), from any view."""

    def test_panel_params_build_a_camera(self):
        camera = ops.camera_for_set(panel.camera_params(VALUES), {}, no_bounds)
        self.assertEqual(camera.eye, (1.0, -2.0, 3.0))
        self.assertAlmostEqual(camera.fov, 40.0)

    def test_name_reaching_from_dict_is_what_failed(self):
        with self.assertRaisesRegex(cam.CameraError, "unknown camera field"):
            cam.Camera.from_dict(panel.camera_params(VALUES))  # what the old preview did

    def test_a_top_view_previews(self):
        camera = ops.camera_for_set(panel.camera_params(TOP), {}, no_bounds)
        self.assertEqual(camera.up, (0.0, 1.0, 0.0))

    def test_orthographic_height_and_focal_length_reach_the_camera(self):
        ortho = ops.camera_for_set(panel.camera_params({**VALUES, "projection": "Orthographic"}), {}, no_bounds)
        self.assertAlmostEqual(ortho.ortho_height, 250.0)
        lens = ops.camera_for_set(panel.camera_params({**VALUES, "focal_length": 50.0, "sensor_height": 36.0}),
                                  {}, no_bounds)
        self.assertAlmostEqual(lens.fov, cam.fov_from_focal(50.0, 36.0))

    def test_fit_frames_the_listed_objects(self):
        asked = []

        def bounds(names):
            asked.append(names)
            return (-10.0, -10.0, -10.0, 10.0, 10.0, 10.0)

        ops.camera_for_set(panel.camera_params({**VALUES, "fit": "Listed objects", "fit_objects": "Box"}), {},
                           bounds)
        self.assertEqual(asked, [["Box"]])

    def test_an_unknown_start_camera_is_refused(self):
        with self.assertRaisesRegex(GeometryError, "no camera 'Nope'"):
            ops.camera_for_set(panel.camera_params({**VALUES, "from": "Nope"}), {}, no_bounds)

    def test_a_start_camera_is_the_base(self):
        store = {"Hero": {"camera": ops.stored_form(cam.Camera.from_dict(
            {"eye": [0, 0, 50], "target": [0, 0, 0], "up": [0, 1, 0], "fov": 30.0})), "photo": None}}
        camera = ops.camera_for_set({"name": "Copy", "from": "Hero", "width": 320, "height": 240}, store, no_bounds)
        self.assertEqual((camera.eye, camera.width), ((0.0, 0.0, 50.0), 320))

    def test_source_values_show_a_stored_camera(self):
        stored = ops.stored_form(cam.Camera.from_dict({"eye": [0, 0, 50], "target": [0, 0, 0], "up": [0, 1, 0],
                                                       "projection": "orthographic", "ortho_height": 80.0,
                                                       "width": 640, "height": 480}))
        shown = panel.source_values(stored)
        self.assertEqual(shown["projection"], "Orthographic")
        self.assertEqual((shown["up_x"], shown["up_y"], shown["up_z"]), (0.0, 1.0, 0.0))
        self.assertAlmostEqual(shown["ortho_height"], 80.0)
        camera = ops.camera_for_set(panel.camera_params({**VALUES, **shown}), {}, no_bounds)
        self.assertAlmostEqual(camera.ortho_height, 80.0)  # the shown camera round-trips
        perspective = panel.source_values(cam.Camera.from_dict({"eye": [1, -2, 3], "target": [0, 0, 0],
                                                                "fov": 30.0}).to_dict())
        self.assertAlmostEqual(perspective["fov"], 30.0)

    def test_a_solve_artifact_camera_reads_back(self):
        """W7-X32 (BUG-2301): Match Photo applies the CAD.CAMERA.SOLVE artifact's camera, a `to_dict` wire form
        with both fov and focal_length; read straight it was refused and the solved camera never reached the view."""
        solved = cam.Camera.from_dict({"eye": [300, -400, 200], "target": [0, 0, 10], "fov": 40.0, "width": 640,
                                       "height": 480})
        wire = solved.to_dict()
        self.assertIn("focal_length", wire)
        with self.assertRaises(cam.CameraError):
            cam.Camera.from_dict(wire)
        camera = panel.wire_camera(wire)
        self.assertEqual((camera.eye, camera.target, camera.width), (solved.eye, solved.target, 640))
        self.assertAlmostEqual(camera.fov, 40.0)


RENDER = {"camera": "Hero", "path": "C:/out/hero", "width": 0, "height": 0, "scale": 0.0, "fit": False,
          "objects": "", "scale_bar": "Off", "scale_bar_length": 10.0, "tolerance": 0.0}


class RenderParamsTests(unittest.TestCase):
    """BUG-2751: Render Camera Image sends every CAD.CAMERA.RENDER key the user sets."""

    def test_defaults_send_camera_and_path_only(self):
        self.assertEqual(panel.render_params(RENDER), {"camera": "Hero", "path": "C:/out/hero.png"})

    def test_every_key(self):
        params = panel.render_params({**RENDER, "width": 320, "height": 200, "scale": 2.5, "fit": True,
                                      "objects": "Box Cyl", "scale_bar": "Length", "scale_bar_length": 20.0,
                                      "tolerance": 0.05})
        self.assertEqual((params["width"], params["height"], params["scale"]), (320, 200, 2.5))
        self.assertIs(params["fit"], True)
        self.assertEqual(params["objects"], ["Box", "Cyl"])
        self.assertEqual((params["scale_bar"].value, params["scale_bar"].unit), (20.0, "mm"))
        self.assertEqual(params["tolerance"].value, 0.05)
        self.assertIs(panel.render_params({**RENDER, "scale_bar": "Automatic"})["scale_bar"], True)

    def test_refusals_name_the_problem(self):
        with self.assertRaisesRegex(ValueError, "PNG file"):
            panel.render_params({**RENDER, "path": " "})
        with self.assertRaisesRegex(ValueError, "full path"):
            panel.render_params({**RENDER, "path": "hero.png"})
        with self.assertRaisesRegex(ValueError, "Scale bar length"):
            panel.render_params({**RENDER, "scale_bar": "Length", "scale_bar_length": 0.0})


class SolveParamsTests(unittest.TestCase):
    def test_sensor_height_is_sent(self):  # BUG-2856
        values = {"name": "", "opacity": 40, "fov": 0.0, "tolerance": 3.0, "sensor_height": 36.0}
        params = panel.solve_params(values, [((1, 2, 3), (10, 20))], "C:/p.png")
        self.assertEqual(params["sensor_height"].value, 36.0)
        self.assertEqual(params["name"], "Photo camera")
        self.assertEqual((params["points"], params["pixels"]), ([[1, 2, 3]], [[10, 20]]))
        self.assertEqual(params["photo"], {"file": "C:/p.png", "opacity": 0.4})
        self.assertNotIn("fov", params)
        self.assertEqual(panel.solve_params({**values, "fov": 30.0}, [], "C:/p.png")["fov"].value, 30.0)


class PhotoPairTests(unittest.TestCase):
    def test_lines_parse_with_comments_and_commas(self):
        points, pixels = panel.photo_pairs("# pairs\n1 2 3 100 200\n4,5,6,300,400\n\n")
        self.assertEqual(points, [[1, 2, 3], [4, 5, 6]])
        self.assertEqual(pixels, [[100, 200], [300, 400]])

    def test_a_bad_line_is_named(self):
        with self.assertRaisesRegex(ValueError, "line 2: need 5"):
            panel.photo_pairs("1 2 3 4 5\n1 2 3")
        with self.assertRaisesRegex(ValueError, "line 1: numbers only"):
            panel.photo_pairs("a b c d e")

    def test_a_decimal_comma(self):
        self.assertEqual(panel.photo_pairs("1,5; 2; 3; 100,25; 200"), ([[1.5, 2, 3]], [[100.25, 200]]))
        with self.assertRaisesRegex(ValueError, "line 1: "):
            panel.photo_pairs("1,5, 2, 3, 100, 200")

    def test_format_round_trips(self):
        points, pixels = panel.photo_pairs(panel.format_pair((1, 2, 3), (10.5, 20.5)))
        self.assertEqual((points, pixels), ([[1, 2, 3]], [[10.5, 20.5]]))


if __name__ == "__main__":
    unittest.main()
