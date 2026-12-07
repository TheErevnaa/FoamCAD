# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 PB: scene rows SC12, SC18, SC19, SC20 and PF01-PF07, PF09-PF10 on a stand-in document.

The GUI side (the new-document hook, the tree icon and double click) is Test/p28_pb_scene_gui_check.py.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_scene_ops import Doc, payload, run  # noqa: E402

from foamcad.facade import param_spec  # noqa: E402
from foamcad.scene import fx  # noqa: E402
from foamcad.scene import handlers as h  # noqa: E402
from foamcad.scene import model as m  # noqa: E402
from foamcad.scene import objects as so  # noqa: E402


class NavigationStringsTests(unittest.TestCase):
    """SC12: the reference's stored strings; the short ones still read and coerce."""

    def test_choices_are_the_reference_strings(self):
        self.assertEqual(m.NAVIGATION_MODES, ("Pause all effects", "Pause ambient occlusion", "Keep effects"))
        self.assertEqual(m.fields_by_name(m.SCENE_FIELDS)["WhileNavigating"].default, "Pause all effects")

    def test_legacy_names_coerce(self):
        field = m.fields_by_name(m.SCENE_FIELDS)["WhileNavigating"]
        for old, new in (("Pause all", m.NAV_PAUSE_ALL), ("pause ao", m.NAV_PAUSE_AO), ("Keep", m.NAV_KEEP),
                         ("keep effects", m.NAV_KEEP)):
            self.assertEqual(m.coerce(field, old), new)
        with self.assertRaises(m.SceneError):
            m.coerce(field, "Sometimes")

    def test_fx_reads_a_legacy_value(self):
        scene = type("S", (), {"FoamCADSceneType": m.TYPE_SCENE, "WhileNavigating": "Pause AO",
                               "PropertiesList": ["WhileNavigating"]})()
        self.assertEqual(fx.read_settings(scene).navigation_mode, m.NAV_PAUSE_AO)
        self.assertEqual(fx.paused_effects("Keep", True), {"shadows": False, "ao": False})

    def test_restored_enum_list_is_migrated(self):
        class Saved:
            PropertiesList = ["WhileNavigating"]

            def __init__(self):
                self.choices, self.value = ["Pause all", "Pause AO", "Keep"], "Keep"

            def getEnumerationsOfProperty(self, _name):
                return self.choices

            def __setattr__(self, key, value):
                if key == "WhileNavigating":
                    if isinstance(value, list):
                        object.__setattr__(self, "choices", value)
                    else:
                        object.__setattr__(self, "value", value)
                else:
                    object.__setattr__(self, key, value)

            def __getattr__(self, key):
                if key == "WhileNavigating":
                    return self.value
                raise AttributeError(key)

        obj = Saved()
        so.migrate(obj, m.SCENE_FIELDS)
        self.assertEqual(obj.choices, list(m.NAVIGATION_MODES))
        self.assertEqual(obj.value, m.NAV_KEEP)


class SwitchesTests(unittest.TestCase):
    """SC18 / PF09 / PF10: factory defaults on as in the reference; a scene made on the way keeps them off."""

    def setUp(self):
        self.doc = Doc()

    def test_factory_defaults_on(self):
        d = m.defaults(m.SCENE_FIELDS)
        self.assertTrue(d["Shadows"] and d["AmbientOcclusion"])
        self.assertFalse(d["ShadowCatcher"])

    def test_implicit_scene_keeps_switches_off(self):
        run(self.doc, m.OP_ENSURE)
        scene = so.scene_of(self.doc)
        self.assertFalse(scene.Shadows or scene.AmbientOcclusion or scene.ShadowCatcher)
        doc = Doc()
        run(doc, m.OP_LIGHT_ADD, kind="Point")
        self.assertFalse(so.scene_of(doc).Shadows)
        doc = Doc()
        run(doc, m.OP_GRID_SET, size=50)
        self.assertFalse(so.scene_of(doc).AmbientOcclusion)

    def test_scene_set_of_one_switch_leaves_the_other_off(self):
        run(self.doc, m.OP_SET, ambient_occlusion=True)
        scene = so.scene_of(self.doc)
        self.assertTrue(scene.AmbientOcclusion)
        self.assertFalse(scene.Shadows)


class SunForShadowsTests(unittest.TestCase):
    """SC20: the reference's plain 'Sun', Intensity 0.4, the default direction and colour."""

    def test_sun_values_and_message(self):
        doc = Doc()
        ctx = run(doc, m.OP_SET, shadows=True)
        (sun,) = so.lights_of(doc)
        self.assertEqual((sun.Label, sun.Kind, sun.Intensity), ("Sun", m.KIND_DIRECTIONAL, 0.4))
        self.assertEqual(tuple(round(c, 6) for c in sun.Direction),
                         tuple(round(c, 6) for c in m.normalise(m.DEFAULT_DIRECTION)))
        self.assertEqual(tuple(sun.Color), m.defaults(m.LIGHT_FIELDS)["Color"])
        self.assertIn("added the directional light 'Sun'", ctx.warnings[-1])
        self.assertIn("to cast the shadows", ctx.warnings[-1])


class PopulateTests(unittest.TestCase):
    """SC19 / PF01-PF04, PF07: CAD.SCENE.ENSURE with keys is the reference's autoscene.populate."""

    def setUp(self):
        self.doc = Doc()

    def test_populate_from_reference_defaults(self):
        ctx = run(self.doc, m.OP_ENSURE, populate=True)
        scene = so.scene_of(self.doc)
        self.assertTrue(scene.Shadows and scene.AmbientOcclusion)
        self.assertFalse(scene.ShadowCatcher)
        labels = [o.Label for o in so.lights_of(self.doc)]
        self.assertEqual(labels, ["Key light", "Fill light", "Rim light"])
        grid = so.grid_of(self.doc)
        self.assertEqual(grid.Style, "Grid")
        self.assertFalse(grid.GroundPlane)
        self.assertEqual(payload(ctx)["rig"], "Three-point")
        self.assertEqual(len(ctx.created), 5)

    def test_explicit_keys_win(self):
        run(self.doc, m.OP_ENSURE, populate=True, rig="none", grid=True, ground_plane=True,
            grid_style="compass rose")
        self.assertEqual(so.lights_of(self.doc), [])
        grid = so.grid_of(self.doc)
        self.assertEqual((grid.Style, grid.GroundPlane), ("Compass rose", True))

    def test_without_populate_only_the_keys_given(self):
        run(self.doc, m.OP_ENSURE, rig="Sun")
        self.assertEqual([o.Label for o in so.lights_of(self.doc)], ["Sun"])
        self.assertIsNone(so.grid_of(self.doc))
        self.assertFalse(so.scene_of(self.doc).Shadows)

    def test_switches_on_an_existing_scene(self):
        run(self.doc, m.OP_ENSURE)
        ctx = run(self.doc, m.OP_ENSURE, switches=True)
        self.assertTrue(so.scene_of(self.doc).Shadows)
        self.assertEqual([str(r) for r in ctx.modified], ["object:FoamCADScene"])

    def test_existing_grid_is_kept(self):
        run(self.doc, m.OP_GRID_SET, size=40)
        run(self.doc, m.OP_ENSURE, grid=True, grid_style="Compass rose")
        self.assertEqual(len(so.objects_of(self.doc, m.TYPE_GRID)), 1)
        self.assertEqual(so.grid_of(self.doc).Size, 40)

    def test_refusals(self):
        for bad in ({"rig": "Disco"}, {"grid": "yes"}, {"grid_style": "Hex"}, {"colour": 1}, {"populate": 1}):
            with self.assertRaises(Exception, msg=bad):
                run(Doc(), m.OP_ENSURE, **bad)

    def test_populate_defaults_read_the_preferences(self):
        stored = {"StartRig": "Studio", "AutoGrid": False, "DefGridStyle": "Compass rose"}
        out = h.populate_defaults(lambda key, default: stored.get(key, default))
        self.assertEqual(out, {"rig": "Studio", "grid": False, "ground_plane": False, "grid_style": "Compass rose",
                               "switches": True})

    def test_reference_preference_defaults(self):
        p = m.PB_PREFERENCES
        self.assertEqual((p["AutoScene"], p["StartRig"], p["AutoGrid"], p["AutoGroundPlane"], p["AutoSceneOnOpen"]),
                         (True, "Three-point", True, False, False))
        self.assertEqual((p["UserTextureDir"], p["DefGridStyle"], p["FontScale"]), ("", "Grid", 1.0))
        self.assertEqual(m.START_RIGS, ("None",) + m.RIGS)
        for key in p:
            self.assertIn(key, m.GUI_PREFERENCES)

    def test_param_spec_lists_the_keys(self):
        spec = param_spec.SPEC[m.OP_ENSURE]
        self.assertEqual(set(spec), set(m.POPULATE_KEYS))


if __name__ == "__main__":
    unittest.main()
