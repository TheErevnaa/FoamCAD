# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4580 / BUG-4581 / BUG-4588: scene light and dynamic grid rows in the Structure tree.

BUG-4580: their rows always showed a crossed eye and grey text: the stock provider has no display mode, so the
tree's eye read an empty mode switch. They get a provider whose eye shows the object's own Visibility.
BUG-4581: right-click on a light gave the generic 40-row body menu (Delete 32nd); it keeps a short light menu.
BUG-4581/4588: Delete, Shift+Delete and Ctrl+X sent lights and grids to Std_Delete (App removeObject); they go
through CAD.SCENE.LIGHT.DELETE and CAD.SCENE.GRID.SET remove.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test_display_commands as tdc  # noqa: E402

from foamcad.scene import model as m  # noqa: E402

with tdc._STUBS:
    from Gui.scene_fx import pb_scene  # noqa: E402
setUpModule, tearDownModule = tdc._STUBS.install, tdc._STUBS.remove
display = tdc.display


def _scene_obj(name, kind, visible=True):
    obj = tdc._Obj(name, "App::FeaturePython", shape=False)
    obj.PropertiesList = [m.TYPE_PROPERTY]
    setattr(obj, m.TYPE_PROPERTY, kind)
    obj.Visibility = visible
    obj.ViewObject = types.SimpleNamespace(Proxy=None, Object=obj, signalChangeIcon=lambda: None)
    obj.ViewObject.Object = obj
    return obj


class EyeFollowsTheObject(unittest.TestCase):
    def test_lights_and_grids_get_a_provider_whose_eye_reads_visibility(self):
        light = _scene_obj(m.LIGHT_OBJECT, m.TYPE_LIGHT, visible=False)
        grid = _scene_obj(m.GRID_OBJECT, m.TYPE_GRID, visible=True)
        body = tdc._Obj("Box")
        body.Visibility, body.ViewObject = True, types.SimpleNamespace(Proxy=None)
        doc = tdc._Doc(light, grid, body)
        self.assertEqual(pb_scene.attach_item_view_providers(doc), 2)
        self.assertIsInstance(light.ViewObject.Proxy, pb_scene.SceneItemViewProvider)
        self.assertIsNone(body.ViewObject.Proxy)
        self.assertFalse(light.ViewObject.Proxy.isShow())
        self.assertTrue(grid.ViewObject.Proxy.isShow())
        light.Visibility = True  # Show / the light card's On tick
        self.assertTrue(light.ViewObject.Proxy.isShow())
        self.assertEqual(pb_scene.attach_item_view_providers(doc), 0)  # once

    def test_a_new_light_or_grid_is_picked_up_at_creation(self):
        self.assertTrue(pb_scene.may_be_scene_item("App::FeaturePython", m.LIGHT_OBJECT + "001"))
        self.assertTrue(pb_scene.may_be_scene_item("App::FeaturePython", m.GRID_OBJECT))
        self.assertFalse(pb_scene.may_be_scene_item("Part::Feature", m.LIGHT_OBJECT))
        source = (tdc.MODULE / "Gui" / "scene_fx" / "pb_scene.py").read_text(encoding="utf-8")
        slot = source[source.index("def slotCreatedObject"):][:400]
        self.assertIn("may_be_scene_item(", slot)


class LightMenu(unittest.TestCase):
    def test_a_light_keeps_only_its_rows(self):
        names = ["FoamCADLightEdit", "FoamCAD_DirectCombineMerge", "FoamCAD_ToggleVisibility", "FoamCAD_Delete",
                 "FoamCAD_SuppressFeature", "Rename", "FoamCAD_MakeComponent"]
        self.assertEqual(display.light_menu_drops(names), [1, 4, 6])

    def test_only_an_all_light_selection_gets_it(self):
        light = _scene_obj(m.LIGHT_OBJECT, m.TYPE_LIGHT)
        self.assertTrue(display.lights_only([light]))
        self.assertFalse(display.lights_only([light, tdc._Obj("Box")]))
        self.assertFalse(display.lights_only([]))


class SceneDeleteRouting(unittest.TestCase):
    def test_delete_sends_lights_and_grids_through_the_scene_operations(self):
        light = _scene_obj(m.LIGHT_OBJECT, m.TYPE_LIGHT)
        grid = _scene_obj(m.GRID_OBJECT, m.TYPE_GRID)
        box = tdc._Obj("Box")
        with tdc._Env(light, grid, box) as env:
            display.Delete().Activated()
        self.assertEqual(env.invoked, [
            ("CAD.SCENE.LIGHT.DELETE", {"lights": [m.LIGHT_OBJECT]}),
            ("CAD.SCENE.GRID.SET", {"grid": m.GRID_OBJECT, "remove": True}),
            ("CAD.DELETE", {"objects": ["Box"]})])
        self.assertEqual(env.ran, [])  # no Std_Delete

    def test_cut_on_a_grid_deletes_through_the_facade(self):
        grid = _scene_obj(m.GRID_OBJECT, m.TYPE_GRID)
        with tdc._Env(grid) as env:
            env.gui.runCommand = lambda name: env.ran.append(name)
            display.Cut().Activated()
        self.assertEqual(env.invoked, [("CAD.SCENE.GRID.SET", {"grid": m.GRID_OBJECT, "remove": True})])
        self.assertNotIn("Std_Delete", env.ran)

    def test_a_refused_scene_delete_stops_the_rest(self):
        light = _scene_obj(m.LIGHT_OBJECT, m.TYPE_LIGHT)
        with tdc._Env(light, tdc._Obj("Box")) as env:
            env.result = types.SimpleNamespace(succeeded=False)
            display.Delete().Activated()
        self.assertEqual([cid for cid, _p in env.invoked], ["CAD.SCENE.LIGHT.DELETE"])


if __name__ == "__main__":
    unittest.main()
