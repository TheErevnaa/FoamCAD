# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 A1/A2/A4: the CAD.SCENE.* facade handlers on a stand-in document (runs without FoamCAD).

The undo step and save/reopen are FoamCAD runtime behaviour: Test/p28_sr1_scene_native_check.py (FoamCADCmd)
and the GUI checks Test/p28_sr1_*_gui_check.py cover them.
"""

from __future__ import annotations

import math
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.facade import param_spec, params  # noqa: E402
from foamcad.facade.dispatch import DISPLAY_ONLY_OPERATIONS, HandlerContext, iter_top_level_objects  # noqa: E402
from foamcad.facade.envelope import Actor, Command, Source  # noqa: E402
from foamcad.scene import handlers as h  # noqa: E402
from foamcad.scene import model as m  # noqa: E402
from foamcad.scene import objects as so  # noqa: E402
from foamcad.semantic.ids import IdKind, SemanticId  # noqa: E402


class Obj:
    def __init__(self, doc, type_id, name):
        self.Document, self.TypeId, self.Name, self.Label = doc, type_id, name, name
        self.PropertiesList = ["Label", "Visibility"]
        self.Visibility = True
        self.Group = []
        self.State = []
        self.InList = []
        self.modes = {}

    def addProperty(self, _type, name, *_args):
        self.PropertiesList.append(name)
        setattr(self, name, None)
        return self

    def setEditorMode(self, name, mode):
        self.modes[name] = mode

    def addObject(self, obj):
        self.Group.append(obj)

    def __setattr__(self, key, value):
        # an enumeration property is given its choices as a list, then a value
        if isinstance(value, list) and key not in ("PropertiesList", "Group", "State", "InList"):
            object.__setattr__(self, "_choices_" + key, value)
            value = value[0]
        object.__setattr__(self, key, value)
        proxy = self.__dict__.get("Proxy")
        if proxy is not None and hasattr(proxy, "onChanged") and key in self.__dict__.get("PropertiesList", ()):
            proxy.onChanged(self, key)


class Doc:
    Name = "D"
    Transacting = False

    def __init__(self):
        self.Objects = []

    def addObject(self, type_id, name):
        taken = {o.Name for o in self.Objects}
        unique, n = name, 0
        while unique in taken:
            n += 1
            unique = f"{name}{n:03d}"
        obj = Obj(self, type_id, unique)
        self.Objects.append(obj)
        return obj

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)

    def removeObject(self, name):
        obj = self.getObject(name)
        self.Objects.remove(obj)
        for other in self.Objects:
            if obj in other.Group:
                other.Group.remove(obj)


def run(doc, op, **kwargs):
    command = Command(op, Actor.USER, Source.API, SemanticId.new(IdKind.REVISION), op + "-t", kwargs)
    ctx = HandlerContext(command=command, revision=types.SimpleNamespace(body_inventory={}),
                         regions=types.SimpleNamespace(), policy=types.SimpleNamespace(), document=doc)
    h.SCENE_HANDLERS[op](ctx)
    return ctx


def payload(ctx):
    return ctx.artifacts[-1].payload


class SceneTests(unittest.TestCase):
    def setUp(self):
        self.doc = Doc()

    def test_ensure_makes_one_scene_with_defaults(self):
        ctx = run(self.doc, m.OP_ENSURE)
        self.assertEqual([str(r) for r in ctx.created], ["object:FoamCADScene"])
        out = payload(ctx)
        self.assertEqual(out["settings"]["shadow_darkness"], 0.5)
        self.assertEqual(out["settings"]["shadow_quality"], "High")
        ctx = run(self.doc, m.OP_ENSURE)
        self.assertEqual(ctx.created, [])
        self.assertEqual(len(so.objects_of(self.doc, m.TYPE_SCENE)), 1)

    def test_set_validates_and_writes(self):
        run(self.doc, m.OP_SET, shadow_darkness=0.8, ambient_occlusion=True, while_navigating="keep")
        scene = so.scene_of(self.doc)
        self.assertEqual(scene.ShadowDarkness, 0.8)
        self.assertTrue(scene.AmbientOcclusion)
        self.assertEqual(scene.WhileNavigating, "Keep effects")  # PLAN-028 PB (SC12): the alias "keep" coerces
        with self.assertRaisesRegex(Exception, "above the maximum"):
            run(self.doc, m.OP_SET, shadow_darkness=2.0)
        with self.assertRaisesRegex(Exception, "at least one"):
            run(self.doc, m.OP_SET)

    def test_shadows_on_without_caster_adds_a_sun(self):
        ctx = run(self.doc, m.OP_SET, shadows=True)
        lights = so.lights_of(self.doc)
        self.assertEqual(len(lights), 1)
        self.assertEqual(lights[0].Kind, m.KIND_DIRECTIONAL)
        self.assertTrue(lights[0].CastShadows)
        self.assertTrue(any("Sun" in w for w in ctx.warnings))
        run(self.doc, m.OP_SET, shadows=False)
        run(self.doc, m.OP_SET, shadows=True)
        self.assertEqual(len(so.lights_of(self.doc)), 1)   # one caster is enough

    def test_reset_factory(self):
        run(self.doc, m.OP_SET, shadow_softness=0.9, ao_quality="Low")
        run(self.doc, m.OP_RESET, factory=True)
        scene = so.scene_of(self.doc)
        self.assertEqual(scene.ShadowSoftness, 0.3)
        self.assertEqual(scene.AOQuality, "High")

    def test_preference_defaults_override_factory_and_bad_ones_are_ignored(self):
        stored = {"ShadowDarkness": 0.25, "ShadowQuality": "Medium", "AOIntensity": 99.0}
        out = h.preference_defaults(lambda f: stored.get(f.name))
        self.assertEqual(out["ShadowDarkness"], 0.25)
        self.assertEqual(out["ShadowQuality"], "Medium")
        self.assertEqual(out["AOIntensity"], 1.0)

    def test_scene_objects_are_not_bodies(self):
        run(self.doc, m.OP_RIG, rig="Studio")
        run(self.doc, m.OP_GRID_SET, size=500)
        self.assertEqual(list(iter_top_level_objects(self.doc)), [])


class LightTests(unittest.TestCase):
    def setUp(self):
        self.doc = Doc()

    def test_add_each_kind(self):
        for kind in m.LIGHT_KINDS:
            out = payload(run(self.doc, m.OP_LIGHT_ADD, kind=kind))
            self.assertEqual(out["light"]["kind"], kind)
        scene = so.scene_of(self.doc)
        self.assertEqual(len(scene.Group), 3)
        point, sun, spot = so.lights_of(self.doc)
        self.assertEqual(point.Intensity, 0.6)
        self.assertFalse(point.CastShadows)
        self.assertTrue(sun.CastShadows)
        az, el = m.angles_of(sun.Direction)
        self.assertAlmostEqual(sun.Azimuth, az)
        self.assertAlmostEqual(sun.Elevation, el)
        d = m.spot_direction(spot.Location, spot.Target)
        for a, b in zip(d, spot.Direction):
            self.assertAlmostEqual(a, b)
        self.assertEqual(point.modes.get("CutOffAngle"), 2)   # unused fields hidden

    def test_set_links_angles_and_direction(self):
        run(self.doc, m.OP_LIGHT_ADD, kind="Directional", label="Sun")
        run(self.doc, m.OP_LIGHT_SET, light="Sun", azimuth=90, elevation=30)
        sun = so.find_light(self.doc, "Sun")
        expected = m.direction_of(90, 30)
        for a, b in zip(sun.Direction, expected):
            self.assertAlmostEqual(a, b)
        run(self.doc, m.OP_LIGHT_SET, light=sun.Name, direction=[0, -1, -1])
        self.assertAlmostEqual(sun.Azimuth, 0.0)
        self.assertAlmostEqual(sun.Elevation, 45.0)

    def test_spot_move_keeps_it_aimed(self):
        run(self.doc, m.OP_LIGHT_ADD, kind="Spot", location=[0, 0, 100], target=[0, 0, 0])
        spot = so.lights_of(self.doc)[0]
        self.assertEqual(tuple(spot.Direction), (0.0, 0.0, -1.0))
        run(self.doc, m.OP_LIGHT_SET, light=spot.Name, location=[100, 0, 0])
        self.assertEqual(tuple(spot.Direction), (-1.0, 0.0, 0.0))
        self.assertEqual(tuple(spot.Target), (0.0, 0.0, 0.0))

    def test_refusals(self):
        run(self.doc, m.OP_LIGHT_ADD, kind="Point")
        name = so.lights_of(self.doc)[0].Name
        with self.assertRaisesRegex(Exception, "cannot cast shadows"):
            run(self.doc, m.OP_LIGHT_SET, light=name, cast_shadows=True)
        with self.assertRaisesRegex(Exception, "kind is fixed"):
            run(self.doc, m.OP_LIGHT_SET, light=name, kind="Spot")
        with self.assertRaisesRegex(Exception, "no light 'X'"):
            run(self.doc, m.OP_LIGHT_SET, light="X", intensity=0.1)
        with self.assertRaisesRegex(Exception, "above the maximum"):
            run(self.doc, m.OP_LIGHT_SET, light=name, intensity=3)
        with self.assertRaisesRegex(Exception, "one of"):
            run(self.doc, m.OP_LIGHT_ADD, kind="Area")

    def test_on_switch_and_label(self):
        run(self.doc, m.OP_LIGHT_ADD, kind="Point")
        light = so.lights_of(self.doc)[0]
        ctx = run(self.doc, m.OP_LIGHT_SET, light=light.Name, on=False, label="Lamp")
        self.assertFalse(light.Visibility)
        self.assertEqual(light.Label, "Lamp")
        self.assertEqual(sorted(payload(ctx)["changed"]), ["Label", "Visibility"])

    def test_delete(self):
        run(self.doc, m.OP_RIG, rig="Three-point")
        names = [o.Name for o in so.lights_of(self.doc)]
        ctx = run(self.doc, m.OP_LIGHT_DELETE, lights=names[:2])
        self.assertEqual(len(ctx.deleted), 2)
        self.assertEqual(len(so.lights_of(self.doc)), 1)
        with self.assertRaises(Exception):
            run(self.doc, m.OP_LIGHT_DELETE, light="nope")

    def test_property_editor_edit_stays_linked(self):
        run(self.doc, m.OP_LIGHT_ADD, kind="Directional")
        sun = so.lights_of(self.doc)[0]
        sun.Elevation = 10.0     # the property editor: the proxy links Direction
        az, el = m.angles_of(sun.Direction)
        self.assertAlmostEqual(el, 10.0)
        self.assertAlmostEqual(az, sun.Azimuth)


class RigBudgetGridTests(unittest.TestCase):
    def setUp(self):
        self.doc = Doc()

    def test_rigs(self):
        for rig, count in ((m.RIG_SUN, 1), (m.RIG_THREE_POINT, 3), (m.RIG_STUDIO, 3)):
            out = payload(run(self.doc, m.OP_RIG, rig=rig, view_direction=[0, 1, 0]))
            self.assertEqual(len(out["added"]), count)
            lights = so.lights_of(self.doc)
            self.assertEqual(len(lights), count)   # BUG-4638: a preset replaces the scene's lights
            casters = [o for o in lights if o.CastShadows]
            self.assertEqual(len(casters), 1)   # the sun, the key light or the top light
            for light in lights:
                self.assertAlmostEqual(math.sqrt(sum(c * c for c in light.Direction)), 1.0)
            if rig == m.RIG_THREE_POINT:
                key = so.find_light(self.doc, "Key light")
                self.assertLess(key.Direction[2], 0)   # key light comes from above
        with self.assertRaisesRegex(Exception, "rig must be one of"):
            run(self.doc, m.OP_RIG, rig="Disco")

    def test_budget_notice_names_left_out_lights(self):
        for _ in range(6):
            run(self.doc, m.OP_LIGHT_ADD, kind="Point")
        ctx = run(self.doc, m.OP_LIGHT_ADD, kind="Point")
        out = payload(ctx)
        self.assertEqual(len(out["budget"]["kept"]), 5)
        self.assertEqual(len(out["budget"]["left_out"]), 2)
        self.assertTrue(any("Left out" in w for w in ctx.warnings))

    def test_grid(self):
        ctx = run(self.doc, m.OP_GRID_SET, size=500, spacing=25, color="#808080", z_offset=-5)
        grid = so.grid_of(self.doc)
        self.assertEqual((grid.Size, grid.Spacing, grid.ZOffset), (500.0, 25.0, -5.0))
        self.assertIn(grid, so.scene_of(self.doc).Group)
        self.assertEqual(len([r for r in ctx.created if "Grid" in str(r)]), 1)
        run(self.doc, m.OP_GRID_SET, dynamic=False)
        self.assertFalse(grid.Dynamic)
        run(self.doc, m.OP_GRID_SET, remove=True)
        self.assertIsNone(so.grid_of(self.doc))
        with self.assertRaises(Exception):
            run(self.doc, m.OP_GRID_SET, remove=True)

    def test_cached_scene_box_places_without_measuring(self):
        # the GUI passes its cached box (PLAN-028: no scene walk on the GUI thread)
        run(self.doc, m.OP_LIGHT_ADD, kind="Point", scene_box=[0, 0, 0, 100, 100, 100])
        light = so.lights_of(self.doc)[-1]
        self.assertGreater(light.Location[2], 50.0)
        run(self.doc, m.OP_GRID_SET, fit=True, scene_box=[0, 0, 0, 100, 0, 0])
        self.assertEqual(so.grid_of(self.doc).Size, 200.0)
        for bad in ([1, 2, 3], [5, 0, 0, 0, 0, 0], ["a"] * 6):
            with self.assertRaises(Exception):
                run(self.doc, m.OP_LIGHT_ADD, kind="Point", scene_box=bad)


class SchemaTests(unittest.TestCase):
    def test_every_op_has_a_spec_and_is_display_only(self):
        for op in m.OPERATIONS:
            self.assertIn(op, param_spec.SPEC, op)
            self.assertIn(op, DISPLAY_ONLY_OPERATIONS, op)

    def test_spec_keys_cover_the_fields(self):
        self.assertEqual(set(param_spec.SPEC[m.OP_SET]), {f.key for f in m.SCENE_FIELDS})
        self.assertTrue({f.key for f in m.LIGHT_FIELDS} <= set(param_spec.SPEC[m.OP_LIGHT_ADD]))
        self.assertTrue({f.key for f in m.GRID_FIELDS} <= set(param_spec.SPEC[m.OP_GRID_SET]))

    def test_plain_numbers_allowed_where_no_unit_exists(self):
        self.assertTrue(params.bare_number_allowed(m.OP_SET, "shadow_darkness"))
        self.assertTrue(params.bare_number_allowed(m.OP_SET, "ao_radius"))       # mm
        self.assertTrue(params.bare_number_allowed(m.OP_LIGHT_SET, "elevation"))  # degrees
        self.assertTrue(params.bare_number_allowed(m.OP_LIGHT_SET, "intensity"))

    def test_spec_takes_the_short_navigation_names(self):
        """Lane R: the facade spec refused 'Pause all' before the handler could coerce it (SC12 aliases)."""
        for name in ("Pause all", "pause AO", "Keep", "Pause all effects", "keep effects"):
            params.check(m.OP_SET, {"while_navigating": name})
        with self.assertRaisesRegex(Exception, "while_navigating"):
            params.check(m.OP_SET, {"while_navigating": "Pause"})
        schema = param_spec.SPEC[m.OP_SET]["while_navigating"].type.schema()
        self.assertEqual(schema["enum"], list(m.NAVIGATION_MODES))  # the aliases are accepted, not advertised


if __name__ == "__main__":
    unittest.main()
