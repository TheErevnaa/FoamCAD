# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 parity lane PC: textures brought to the upstream behaviour (TX16, TX19, TX23, TX25).

Plain CPython: CAD.APPEARANCE.SET's Default look on the stand-in bodies of test_p28_sr3_textures, the pure
gallery helpers of foamcad.scene.textures and the chips text of Gui/commands_display (stand-ins while it
imports)."""

from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _module_stubs import ModuleStubs  # noqa: E402
from test_p28_sr3_textures import Body, Doc, run  # noqa: E402

from foamcad.cad import appearance_style as style  # noqa: E402
from foamcad.scene import model as m  # noqa: E402
from foamcad.scene import textures as tx  # noqa: E402

_STUBS = ModuleStubs({name: types.ModuleType(name) for name in ("FoamApp", "FoamGui")})
with _STUBS:
    from Gui import commands_display as display  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class View:
    """A view provider with the properties upstream's Default look writes."""

    def __init__(self):
        self.PointColor, self.PointSize = (1.0, 0.0, 0.0), 7.0
        self.Lighting, self.DrawStyle = "One side", "Dashed"


class DefaultLookTests(unittest.TestCase):
    def test_tx23_lines_points_lighting_and_draw_style(self):
        body = Body("Box")
        body.ViewObject = View()
        doc = Doc(body)
        run(doc, objects=["Box"], edge_color="#ff0000", line_width=6.0)
        run(doc, objects=["Box"], default_look=True)
        grey = 0x19 / 255.0
        self.assertEqual(tuple(round(c, 4) for c in getattr(body, style.EDGE_COLOR_PROPERTY)),
                         (round(grey, 4),) * 3)
        self.assertEqual(getattr(body, style.LINE_WIDTH_PROPERTY), 2.0)
        view = body.ViewObject
        self.assertEqual(tuple(round(c, 4) for c in view.PointColor), (round(grey, 4),) * 3)
        self.assertEqual((view.PointSize, view.Lighting, view.DrawStyle), (2.0, "Two side", "Solid"))

    def test_given_edges_win_over_the_default(self):
        body = Body("Box")
        doc = Doc(body)
        run(doc, objects=["Box"], default_look=True, line_width=4.0)
        self.assertEqual(getattr(body, style.LINE_WIDTH_PROPERTY), 4.0)


class UserFolderTests(unittest.TestCase):
    def test_tx19_labels_as_upstream(self):
        self.assertEqual(tx.image_label("oak_floor-darkWalnut.jpg"), "oak floor dark Walnut")
        self.assertEqual(tx.image_label("C:/x/BrushedSteel.PNG"), "Brushed Steel")
        self.assertEqual(tx.image_label("ABC.png"), "ABC")

    def test_tx19_pictures_of_the_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("b_tile.png", "aWood.JPG", "notes.txt"):
                with open(os.path.join(folder, name), "wb") as handle:
                    handle.write(b"x")
            os.mkdir(os.path.join(folder, "dir.png"))
            found = tx.user_images(folder)
            self.assertEqual([label for _p, label in found], ["a Wood", "b tile"])
            self.assertTrue(found[0][0].endswith("aWood.JPG"))
        self.assertEqual(tx.user_images(""), [])
        self.assertEqual(tx.user_images("Z:/no/such/folder"), [])

    def test_tx16_choices_gallery_user_then_custom(self):
        user = [("C:/t/oak.png", "oak"), ("C:/t/Wood.png", "Wood")]
        names, paths, start = tx.texture_choices("None", user)
        self.assertEqual(names, ["None", *m.TEXTURE_GALLERY, "oak", "Wood (2)"])
        self.assertEqual(paths, {"oak": "C:/t/oak.png", "Wood (2)": "C:/t/Wood.png"})
        self.assertEqual(start, "None")
        self.assertEqual(tx.texture_choices("oak.png", user)[2], "oak")  # textured from a folder picture
        names, _paths, start = tx.texture_choices("brick.jpg", user)
        self.assertEqual((names[-1], start), ("brick.jpg", "brick.jpg"))  # the body's own picture comes last
        self.assertEqual(tx.texture_choices("Wood", user)[2], "Wood")

    def test_the_folder_is_a_scene_preference(self):
        self.assertEqual(m.GUI_PREFERENCES[tx.USER_FOLDER_KEY], "")


class ChipsTests(unittest.TestCase):
    def test_tx25_note_and_chips(self):
        self.assertIn("Box projection", display.TEXTURE_NOTE)
        self.assertIn("Flat Lines and Shaded", display.TEXTURE_NOTE)
        self.assertEqual(display.texture_chips(2, (256, 128)), "Objects: 2   Texture: 256 × 128 px")
        self.assertEqual(display.texture_chips(1, None), "Objects: 1   Texture: none")


if __name__ == "__main__":
    unittest.main()
