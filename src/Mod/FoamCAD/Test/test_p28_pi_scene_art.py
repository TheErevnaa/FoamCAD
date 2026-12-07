# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 PI: the scene icons (OT05-OT10, OT12-OT17, GR27, SC15, GZ01) and the generated textures (TX13, TX16).

Plain CPython: the texture generator (size, seamless edges, fixed seeds, distinct materials, normal and roughness
maps), the gallery loading the shipped maps, and the icon map's scene keys resolving to the new SVGs."""

import os
import re
import struct
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from unittest import mock

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

import numpy as np  # noqa: E402

from foamcad.scene import model as m  # noqa: E402
from foamcad.scene import texture_gen as gen  # noqa: E402
from foamcad.scene import textures as tx  # noqa: E402
from Gui import icon_map  # noqa: E402
from _module_stubs import patch_modules  # noqa: E402

SCENE_KEYS = ("scenesettings", "scenelight", "scenerig", "scenestudio", "scenesun", "scenesunrig", "scenespot",
              "scenepoint", "turntablelive", "scenegrid", "scenefolder", "sceneshadows", "scenecatcher", "sceneao",
              "appearance")
#: ShowRoom 1.3.0's own icon on each control (the Pixmap of the matching ShowRoom command; the tree icon is its
#: scene folder's getIcon, the Lights menu its scene-config button, the grid its Dynamic Grid command)
SHOWROOM_FILES = {"scenesettings": "Settings.svg", "scenelight": "CreateCustomScene.svg",
                  "scenerig": "RigThreePoint.svg", "scenestudio": "RigStudio.svg", "scenesunrig": "RigSun.svg",
                  "scenesun": "CreateDirectionalLight.svg", "scenespot": "CreateSpotLight.svg",
                  "scenepoint": "CreatePointLight.svg", "turntablelive": "Turntable.svg",
                  "scenegrid": "CreateDynamicGrid.svg", "scenefolder": "FolderTreeIcon.svg",
                  "sceneshadows": "ToggleShadows.svg", "scenecatcher": "ToggleShadowCatcher.svg",
                  "sceneao": "ToggleAmbientOcclusion.svg", "appearance": "Appearance.svg"}
SHOWROOM = Path(os.environ.get("FOAMCAD_SHOWROOM_SRC", "F:/fOAMcad WORKTREES/showroom-upstream"))


def decode(png):
    """(width, height, colour type, pixels) of an unfiltered 8-bit PNG written by texture_gen.png."""
    width, height, _depth, colour = struct.unpack(">IIBB", png[16:26])
    at = png.index(b"IDAT")
    length = struct.unpack(">I", png[at - 4:at])[0]
    raw = np.frombuffer(zlib.decompress(png[at + 4:at + 4 + length]), np.uint8)
    channels = 3 if colour == 2 else 1
    rows = raw.reshape(height, width * channels + 1)[:, 1:]
    return width, height, colour, rows.reshape(height, width, channels)


class GeneratorTests(unittest.TestCase):
    def test_every_material_gives_three_maps_of_the_asked_size(self):
        for name in m.TEXTURE_GALLERY:
            maps = gen.maps(name, 64)
            self.assertEqual(maps["color"].shape, (64, 64, 3), name)
            self.assertEqual(maps["normal"].shape, (64, 64, 3), name)
            self.assertEqual(maps["roughness"].shape, (64, 64), name)
            self.assertTrue(all(a.dtype == np.uint8 for a in maps.values()), name)

    def test_fixed_seeds_give_the_same_pixels(self):
        for name in m.TEXTURE_GALLERY:
            a, b = gen.maps(name, 64), gen.maps(name, 64)
            for kind in a:
                self.assertTrue(np.array_equal(a[kind], b[kind]), (name, kind))

    def test_tiles_meet_without_a_seam(self):
        """Across the wrap (last row/column to first) the step is like the steps between inner neighbours."""
        for name in m.TEXTURE_GALLERY:
            for kind in ("color", "normal"):
                img = gen.maps(name, 256)[kind].astype(float)
                for axis in (0, 1):
                    edge = np.abs(np.take(img, -1, axis) - np.take(img, 0, axis)).mean()
                    other = 1 - axis if img.ndim == 2 else tuple(a for a in range(img.ndim) if a != axis)
                    steps = np.abs(np.diff(img, axis=axis)).mean(axis=other)  # one mean step per neighbour pair
                    self.assertLessEqual(edge, np.percentile(steps, 99) + 1.0, (name, kind, axis, edge))

    def test_the_materials_look_different(self):
        stats = {}
        for name in m.TEXTURE_GALLERY:
            colour = gen.maps(name, 128)["color"].astype(float)
            stats[name] = np.concatenate((colour.reshape(-1, 3).mean(0), [colour.std()]))
        names = list(stats)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                self.assertGreater(np.abs(stats[a] - stats[b]).max(), 8.0, (a, b))

    def test_each_material_has_its_character(self):
        wood = gen.maps("Wood", 256)["color"].astype(float)
        self.assertGreater(wood[..., 0].mean() - wood[..., 2].mean(), 60)  # warm brown
        metal = gen.maps("Brushed metal", 256)["color"].astype(float).mean(-1)
        # brushed along x: the brightness changes far more across the streaks (down) than along them
        self.assertGreater(np.abs(np.diff(metal, axis=0)).mean(), 3 * np.abs(np.diff(metal, axis=1)).mean())
        carbon = gen.maps("Carbon fibre", 256)["color"].astype(float)
        self.assertLess(carbon.mean(), 90)  # dark weave
        checker = gen.maps("Checker", 256)["color"]
        self.assertEqual(len({tuple(p) for p in checker.reshape(-1, 3)}), 2)  # crisp: two colours only

    def test_a_flat_material_has_a_flat_normal_map(self):
        normal = gen.maps("Checker", 32)["normal"]
        self.assertTrue(np.all(normal == np.array([128, 128, 255], np.uint8)))
        bumpy = gen.maps("Concrete", 64)["normal"].astype(float)
        self.assertGreater(bumpy[..., 0].std(), 3.0)

    def test_roughness_table_is_the_maps_mean(self):
        for name in m.TEXTURE_GALLERY:
            mean = gen.maps(name, 256)["roughness"].mean() / 255.0
            self.assertAlmostEqual(gen.ROUGHNESS[name], mean, delta=0.03, msg=name)
        self.assertLess(gen.ROUGHNESS["Carbon fibre"], gen.ROUGHNESS["Concrete"])

    def test_png_round_trip(self):
        rgb = gen.maps("Wood", 16)["color"]
        width, height, colour, pixels = decode(gen.png(rgb))
        self.assertEqual((width, height, colour), (16, 16, 2))
        self.assertTrue(np.array_equal(pixels, rgb))
        grey = gen.maps("Wood", 16)["roughness"]
        self.assertTrue(np.array_equal(decode(gen.png(grey))[3][..., 0], grey))

    def test_make_textures_writes_every_map(self):
        sys.path.insert(0, str(MODULE / "Distribution"))
        try:
            import make_textures
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(gen, "SHIPPED_PIXELS", 16):
            make_textures.main(folder)
            wanted = {f for name in gen.STEMS for f in gen.map_files(name).values()}
            self.assertEqual(set(os.listdir(folder)), wanted)
            self.assertEqual(len(wanted), 18)


class GalleryTests(unittest.TestCase):
    def setUp(self):
        self.saved = dict(tx._GALLERY_CACHE)
        tx._GALLERY_CACHE.clear()

    def tearDown(self):
        tx._GALLERY_CACHE.clear()
        tx._GALLERY_CACHE.update(self.saved)

    def test_the_gallery_is_the_shipped_size(self):
        self.assertGreaterEqual(tx.GALLERY_PIXELS, 1024)
        self.assertEqual(tx.GALLERY_PIXELS, gen.SHIPPED_PIXELS)

    def test_the_shipped_map_is_loaded_not_drawn(self):
        with tempfile.TemporaryDirectory() as folder:
            shipped = os.path.join(folder, "wood.png")
            with open(shipped, "wb") as handle:
                handle.write(b"\x89PNG shipped")
            with mock.patch.object(tx, "shipped_map", return_value=shipped), \
                    mock.patch.object(gen, "maps", side_effect=AssertionError("drawn")):
                self.assertEqual(tx.gallery_png("Wood"), b"\x89PNG shipped")

    def test_a_small_picture_is_drawn_from_the_generator(self):
        png = tx.gallery_png("Concrete", 32)
        self.assertEqual(decode(png)[:2], (32, 32))
        self.assertTrue(np.array_equal(decode(png)[3], gen.maps("Concrete", 32)["color"]))

    def test_shipped_folder_is_resources_textures(self):
        self.assertEqual(Path(tx.shipped_folder()), MODULE / "Resources" / "textures")

    def test_the_relief_is_baked_into_the_colour(self):
        """No live bump in the viewer: the colour carries the normal map's light; a flat map leaves it as is."""
        flat = np.full((4, 4, 3), (127.5, 127.5, 255.0))
        self.assertTrue(np.allclose(gen._relief(flat), 1.0))
        wood = gen.maps("Wood", 64)
        factor = gen._relief(wood["normal"].astype(float))
        self.assertGreater(float(factor.std()), 0.02)
        self.assertTrue(np.allclose(gen.maps("Checker", 64)["color"][0, 0], gen._checker(64)[0][0, 0], atol=1))

    def test_the_shown_gallery_follows_the_model_not_the_copy_name(self):
        """The document's copy keeps its first file name (foamcad-texture-wood.png) and is rewritten; the gallery
        picture for the sheen comes from the model's texture."""
        fakes = {"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock()}
        with patch_modules(fakes):
            from Gui.scene_fx import texture_view as tv
        owner = mock.MagicMock()
        owner.Document.Name, owner.Name = "Doc", "Cube"
        copy = "C:/temp/" + tx.GALLERY_PREFIX + "wood.png"
        with mock.patch.object(tx, "has_texture", return_value=True),                 mock.patch.object(tx, "source_name", return_value="Concrete"), mock.patch.dict(tv._preview, {}):
            self.assertEqual(tv.gallery_of(owner, copy), "Concrete")
        with mock.patch.object(tx, "has_texture", return_value=True),                 mock.patch.object(tx, "source_name", return_value="Concrete.jpg"):
            self.assertIsNone(tv.gallery_of(owner, copy))
        with mock.patch.object(tx, "has_texture", return_value=False):
            self.assertEqual(tv.gallery_of(owner, copy), "Wood")  # the form's preview file
        source = (MODULE / "Gui" / "scene_fx" / "texture_view.py").read_text(encoding="utf-8")
        self.assertNotIn("SoBumpMap()", source)

    def test_gallery_roughness(self):
        self.assertEqual(tx.gallery_roughness("brushed_metal"), gen.ROUGHNESS["Brushed metal"])


class IconTests(unittest.TestCase):
    FOLDER = MODULE / "Resources" / "showroom-icons"

    def test_every_scene_key_resolves_to_its_showroom_icon(self):
        self.assertEqual(set(SHOWROOM_FILES), set(SCENE_KEYS))
        for key in SCENE_KEYS:
            rel = icon_map.ICON_MAP[key]
            self.assertEqual(rel, "src/Mod/FoamCAD/Resources/showroom-icons/" + SHOWROOM_FILES[key], key)
            self.assertTrue(Path(icon_map.icon_path(key)).is_file(), key)
        self.assertEqual(sorted(p.name for p in self.FOLDER.glob("*")), sorted(set(SHOWROOM_FILES.values())))
        self.assertFalse((MODULE / "Resources" / "scene-icons").exists(), "the drawn icons are gone")
        self.assertFalse((MODULE / "Distribution" / "make_scene_icons.py").exists())

    def test_the_icons_are_showroom_files_unchanged(self):
        source = SHOWROOM / "Resources" / "Icons"
        if not source.is_dir():
            self.skipTest("ShowRoom 1.3.0 checkout not available: %s" % source)
        for path in sorted(self.FOLDER.glob("*.svg")):
            self.assertEqual(path.read_bytes(), (source / path.name).read_bytes(), path.name)

    def test_the_icons_are_well_formed_svg_with_showroom_credit(self):
        for path in sorted(self.FOLDER.glob("*.svg")):
            root = ET.parse(path).getroot()
            self.assertTrue(root.tag.endswith("svg"), path.name)
        notice = (MODULE / "Distribution" / "NOTICE.txt").read_text(encoding="utf-8")
        self.assertIn("Resources/showroom-icons", notice)
        self.assertIn("light badge drawings are ShowRoom 1.3.0's", notice)

    def test_cmake_lists_every_icon_and_the_generators(self):
        text = (MODULE / "CMakeLists.txt").read_text(encoding="utf-8")
        for path in self.FOLDER.glob("*.svg"):
            self.assertIn("Resources/showroom-icons/" + path.name, text)
        self.assertNotIn("make_scene_icons", text)
        self.assertNotIn("Resources/scene-icons", text)
        for name in ("foamcad/scene/texture_gen.py", "Distribution/make_textures.py",
                     "Test/test_p28_pi_scene_art.py", "Test/p28_pi_scene_art_gui_check.py"):
            self.assertIn(name, text)
        self.assertRegex(text, re.compile(r"install\(FILES \$\{FoamCAD_Texture_OUTPUTS\}"))
        self.assertRegex(text, re.compile(r"install\(FILES \$\{FoamCAD_SceneIcon_SRCS\} DESTINATION "
                                          r"Mod/FoamCAD/Resources/showroom-icons\)"))

    def test_scene_tools_use_their_icons(self):
        from Gui import ribbon_spec

        grid = (MODULE / "Gui" / "commands_scene_display.py").read_text(encoding="utf-8")
        self.assertIn('icon_key = "scenegrid"', grid)
        source = (MODULE / "Gui" / "scene_fx" / "pb_scene.py").read_text(encoding="utf-8")
        self.assertIn('icon_path("scenefolder")', source)
        self.assertNotIn(":/icons/folder.svg", source)
        tab = next(t for t in ribbon_spec.RIBBON_SPEC if t.label == "Display")
        group = next(g for g in tab.groups if g.label == "Scene")
        keys = set()
        for button in group.buttons:
            keys.add(button.icon)
            keys.update(item.icon for item in (button.menu or ()))
        keys.discard("turntable")  # the frame export in the Turntable menu keeps its stock icon
        self.assertEqual(keys - set(SCENE_KEYS), set())
        self.assertTrue({"scenegrid", "turntablelive", "scenelight", "sceneshadows"} <= keys, keys)

    def test_the_light_badges_are_showroom_drawings(self):
        """GZ01: the badge glyph is ShowRoom's own Gizmos/images.py drawing, with no FoamCAD override."""
        source = (MODULE / "Gui" / "scene_fx" / "gizmo_images.py").read_text(encoding="utf-8")
        self.assertNotIn("_svg_glyph", source)
        self.assertNotIn("scenebadge", source)
        self.assertIn("ShowRoom Gizmos/images.py", source)
        original = SHOWROOM / "Gizmos" / "images.py"
        if not original.is_file():
            self.skipTest("ShowRoom 1.3.0 checkout not available: %s" % original)

        def body(text):
            text = text[text.index("def _glyph("):]
            text = text[text.index("warm = QtGui.QColor(WARM)"):text.index(chr(10) * 3)]
            for a, b in (("'", '"'), ('"SpotLight"', "m.KIND_SPOT"), ('"DirectionalLight"', "m.KIND_DIRECTIONAL")):
                text = text.replace(a, b)
            return [line.strip() for line in text.splitlines() if line.strip()]

        self.assertEqual(body(source), body(original.read_text(encoding="utf-8")))

    def test_a_scene_made_by_a_light_command_gets_the_folder_icon(self):
        """SC15: the created-object slot runs before the Scene's type mark exists; it must still pick the Scene."""
        from Gui.scene_fx import pb_scene

        self.assertTrue(pb_scene.may_be_scene("App::DocumentObjectGroupPython", m.SCENE_OBJECT))
        self.assertTrue(pb_scene.may_be_scene("App::DocumentObjectGroupPython", m.SCENE_OBJECT + "001"))
        self.assertFalse(pb_scene.may_be_scene("App::FeaturePython", m.LIGHT_OBJECT))
        self.assertFalse(pb_scene.may_be_scene("App::DocumentObjectGroup", "Group"))
        source = (MODULE / "Gui" / "scene_fx" / "pb_scene.py").read_text(encoding="utf-8")
        slot = source[source.index("def slotCreatedObject"):][:300]
        self.assertIn("may_be_scene(", slot)
        self.assertNotIn("scene_type(obj)", slot)
        attach = source[source.index("def attach_view_providers"):][:1200]
        self.assertIn("view.signalChangeIcon()", attach)  # the tree item was drawn before the provider came


if __name__ == "__main__":
    unittest.main()
