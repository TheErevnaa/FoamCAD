# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 parity lane PC: the SpaceMouse switches brought over from upstream (SM01-SM05).

Plain CPython: Gui/spacemouse_services with a stand-in parameter store, the ribbon commands, the ribbon entry,
the icons and the preference rows (FoamApp/FoamGui stand-ins while the GUI modules import)."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({name: types.ModuleType(name) for name in ("FoamApp", "FoamGui")})
with _STUBS:
    from Gui import commands_spacemouse as commands  # noqa: E402
    from Gui import icon_map, preferences_page, ribbon_spec  # noqa: E402
    from Gui import spacemouse_services as sm  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class Group:
    def __init__(self):
        self.values = {}

    def GetBool(self, key, default):  # noqa: N802 - parameter API
        return bool(self.values.get(key, default))

    def SetBool(self, key, value):  # noqa: N802
        self.values[key] = bool(value)

    def GetInt(self, key, default):  # noqa: N802
        return int(self.values.get(key, default))

    def SetInt(self, key, value):  # noqa: N802
        self.values[key] = int(value)

    def RemInt(self, key):  # noqa: N802
        self.values.pop(key, None)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.groups = {}
        self.saved = sm._param
        sm._param = lambda path: self.groups.setdefault(path, Group())
        sm._service[0] = None

    def tearDown(self):
        sm._param = self.saved
        sm._service[0] = None

    def group(self, path):
        return self.groups.setdefault(path, Group())


class Pivot:
    def __init__(self, pivot):
        self.pivot = pivot

    def current_pivot(self):
        return self.pivot

    def close(self):
        pass


class LockTests(StoreTest):
    def test_sm01_sm03_locks_are_the_spaceball_motion_switches(self):
        for parameter in (sm.ROTATIONS, sm.TRANSLATIONS, sm.ROLL):
            self.assertFalse(sm.is_locked(parameter))
            self.assertTrue(sm.toggle(parameter))
            self.assertIs(self.group(sm.MOTION_GROUP).values[parameter], False)  # off = locked
            self.assertFalse(sm.toggle(parameter))
        self.assertEqual(sm.MOTION_GROUP, "User parameter:BaseApp/Spaceball/Motion")

    def test_commands_toggle_and_show_the_state(self):
        command = commands.SpaceMouseLockRotation()
        self.assertTrue(command.IsActive())
        self.assertFalse(command.is_checked())
        command.Activated()
        self.assertTrue(command.is_checked() and sm.is_locked(sm.ROTATIONS))
        horizon = commands.SpaceMouseLockHorizon()
        horizon.Activated()
        self.assertTrue(sm.is_locked(sm.ROLL))
        self.assertTrue(commands.SpaceMouseLockTranslation.tool_tip.endswith(commands.NOTE))


class SketchLockTests(StoreTest):
    def test_sm05_rotation_locked_in_a_sketch_and_given_back(self):
        sm.check_sketch(inside_sketch=True)
        self.assertFalse(sm.is_locked(sm.ROTATIONS))  # the option is off by default
        self.group(sm.PREFS).SetBool(sm.SKETCH_PARAM, True)
        sm.check_sketch(inside_sketch=True)
        self.assertTrue(sm.is_locked(sm.ROTATIONS))
        self.assertEqual(self.group(sm.PREFS).values[sm.SKETCH_SAVED], 0)
        sm.check_sketch(inside_sketch=True)  # still inside: nothing changes
        sm.check_sketch(inside_sketch=False)
        self.assertFalse(sm.is_locked(sm.ROTATIONS))
        self.assertNotIn(sm.SKETCH_SAVED, self.group(sm.PREFS).values)

    def test_a_lock_on_before_the_sketch_stays_on(self):
        self.group(sm.PREFS).SetBool(sm.SKETCH_PARAM, True)
        sm.set_locked(sm.ROTATIONS, True)
        sm.check_sketch(inside_sketch=True)
        sm.check_sketch(inside_sketch=False)
        self.assertTrue(sm.is_locked(sm.ROTATIONS))

    def test_left_inside_after_the_option_went_off_gives_it_back(self):
        self.group(sm.PREFS).SetBool(sm.SKETCH_PARAM, True)
        sm.check_sketch(inside_sketch=True)
        self.group(sm.PREFS).SetBool(sm.SKETCH_PARAM, False)
        sm.check_sketch(inside_sketch=True)
        self.assertFalse(sm.is_locked(sm.ROTATIONS))


class OrbitTests(StoreTest):
    def test_sm04_window_center_while_on_and_the_mode_given_back(self):
        view = self.group(sm.VIEW_PREFS)
        view.SetInt("RotationMode", 2)
        sm.force_window_center()
        self.assertEqual(sm.rotation_mode(), sm.WINDOW_CENTER)
        sm.restore_rotation_mode()
        self.assertEqual(sm.rotation_mode(), 2)
        self.assertNotIn(sm.ORBIT_SAVED_MODE, self.group(sm.PREFS).values)
        view.SetInt("RotationMode", 1)
        sm.force_window_center()
        view.SetInt("RotationMode", 1)  # changed by hand meanwhile: kept
        sm.restore_rotation_mode()
        self.assertEqual(sm.rotation_mode(), 1)

    def test_sm04_pan_axes_off_only_with_a_selection(self):
        motion = self.group(sm.MOTION_GROUP)
        self.assertEqual(sm.pan_axes(motion), ("PanLREnable", "PanUDEnable"))
        sm._service[0] = Pivot(None)
        sm.update_pan(inside_sketch=False)
        self.assertNotIn("PanLREnable", motion.values)
        sm._service[0] = Pivot((1.0, 2.0, 3.0))
        sm.update_pan(inside_sketch=False)
        self.assertEqual((motion.values["PanLREnable"], motion.values["PanUDEnable"]), (False, False))
        sm.update_pan(inside_sketch=True)  # in a sketch: given back
        self.assertEqual((motion.values["PanLREnable"], motion.values["PanUDEnable"]), (True, True))
        self.group(sm.PREFS).SetBool(sm.LOCK_PAN_PARAM, False)
        sm.update_pan(inside_sketch=False)
        self.assertEqual(motion.values["PanLREnable"], True)

    def test_flip_yz_swaps_the_axes(self):
        motion = self.group(sm.MOTION_GROUP)
        motion.SetBool("FlipYZ", True)
        motion.SetBool("ZoomEnable", False)  # the user had it off: given back off
        sm._service[0] = Pivot((0.0, 0.0, 0.0))
        sm.update_pan(inside_sketch=False)
        self.assertEqual(sm.pan_axes(motion), ("PanLREnable", "ZoomEnable"))
        sm._service[0] = None
        sm.update_pan(inside_sketch=False)
        self.assertIs(motion.values["ZoomEnable"], False)
        self.assertIs(motion.values["PanLREnable"], True)

    def test_switching_off_stops_and_restores(self):
        self.group(sm.PREFS).SetBool(sm.ORBIT_PARAM, False)
        self.group(sm.VIEW_PREFS).SetInt("RotationMode", sm.WINDOW_CENTER)
        self.group(sm.PREFS).SetInt(sm.ORBIT_SAVED_MODE, 1)
        sm._service[0] = Pivot((0.0, 0.0, 0.0))
        sm.set_orbit(False)
        self.assertIsNone(sm._service[0])
        self.assertEqual(sm.rotation_mode(), 1)
        self.assertFalse(commands.SpaceMouseOrbitSelection().is_checked())
        state = sm.state()
        self.assertEqual((state["orbit_selection"], state["center_selection"], state["lock_pan"]),
                         (False, True, True))


class RouteTests(unittest.TestCase):
    def test_ribbon_menu_icons_and_preferences(self):
        orient = next(g for t in ribbon_spec.RIBBON_SPEC if t.label == "Display" for g in t.groups
                      if g.label == "Orient")
        button = next(b for b in orient.buttons if b.action == "FoamCAD_SpaceMouseLockRotation")
        self.assertEqual([b.action for b in button.menu], ["FoamCAD_SpaceMouseLockTranslation",
                                                           "FoamCAD_SpaceMouseLockHorizon",
                                                           "FoamCAD_SpaceMouseOrbitSelection"])
        for name, cls in commands.COMMANDS.items():
            self.assertIn(cls.icon_key, icon_map.ICON_MAP, name)
            self.assertTrue(icon_map.ICON_MAP[cls.icon_key].startswith("src/Gui/Icons/SpNav-"), name)
        keys = {row[1]: row for row in preferences_page.SETTINGS if row[0] == "/SpaceMouse"}
        self.assertEqual(sorted(keys), sorted((sm.ORBIT_PARAM, sm.CENTER_PARAM, sm.LOCK_PAN_PARAM,
                                               sm.SKETCH_PARAM)))
        self.assertEqual(preferences_page.ROOT + "/SpaceMouse", sm.PREFS)


if __name__ == "__main__":
    unittest.main()
