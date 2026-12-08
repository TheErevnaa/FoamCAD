# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4625: Render Camera Image said "no stored camera" and would not open, so a camera had to be made with
CAD.CAMERA.SET first.

A view kept with Named Views > Save View is a stored camera (CAD.CAMERA.SET into the same store), so the panel
lists it; and the panel now always offers "(this view)", the 3D view's own camera sent inline to
CAD.CAMERA.RENDER, so a picture can be drawn from the GUI alone with nothing stored.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_camera_ops import Doc, run  # noqa: E402

from foamcad.cad import camera_ops as ops  # noqa: E402
from Gui import camera_panel as panel  # noqa: E402

RENDER = {"path": "C:/out/view.png", "width": 0, "height": 0, "scale": 0.0, "fit": False, "objects": "",
          "scale_bar": "Off", "scale_bar_length": 10.0, "tolerance": 0.0}


class RenderFromView(unittest.TestCase):
    def test_a_saved_view_is_a_camera_the_render_panel_lists(self):
        doc = Doc()
        # what Save View sends (commands_views.save_view): the view's camera and its display state
        run(doc, ops.set_camera, "CAD.CAMERA.SET", name="View 1", eye=[0, -100, 0], target=[0, 0, 0],
            view={"style": "Shaded", "hidden": [], "shown": ["Box"]})
        names = run(doc, ops.get_camera, "CAD.CAMERA.GET")["names"]
        self.assertEqual(panel.render_choices(names), ["View 1", panel.THIS_VIEW])

    def test_with_nothing_stored_the_panel_still_offers_this_view(self):
        self.assertEqual(panel.render_choices([]), [panel.THIS_VIEW])

    def test_this_view_is_sent_as_an_inline_camera(self):
        camera = {"eye": [0, -100, 0], "target": [0, 0, 0], "width": 640, "height": 480}
        params = panel.render_params({**RENDER, "camera": panel.THIS_VIEW}, this_view=lambda: dict(camera))
        self.assertEqual(params, {"camera": camera, "path": "C:/out/view.png"})
        ops.build_camera(params["camera"])  # what CAD.CAMERA.RENDER builds from an inline camera

    def test_this_view_without_a_3d_view_is_refused_with_a_reason(self):
        with self.assertRaisesRegex(ValueError, "3D view"):
            panel.render_params({**RENDER, "camera": panel.THIS_VIEW})

    def test_a_stored_name_is_still_sent_by_name(self):
        params = panel.render_params({**RENDER, "camera": "View 1"}, this_view=lambda: self.fail("not read"))
        self.assertEqual(params["camera"], "View 1")


if __name__ == "__main__":
    unittest.main()
