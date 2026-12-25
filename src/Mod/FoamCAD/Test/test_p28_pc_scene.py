# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 parity lane PC: turntable, catcher, effects and scene-box rows brought to the upstream behaviour.

Plain CPython: the pure parts of Gui/scene_fx (no Coin, no Qt) and foamcad.scene."""

from __future__ import annotations

import math
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.scene import fx  # noqa: E402


class TurntableTests(unittest.TestCase):
    def setUp(self):
        from Gui.scene_fx import turntable_live

        self.live = turntable_live

    def test_tt06_a_frame_turns_at_most_a_quarter_second(self):
        self.assertAlmostEqual(self.live.step_angle(0.016, 16.0), 2 * math.pi * 0.001)
        self.assertAlmostEqual(self.live.step_angle(3.0, 1.0), 2 * math.pi * 0.25)  # a stall never jumps
        self.assertEqual(self.live.step_angle(-1.0, 4.0), 0.0)

    def test_tt05_a_tiny_period_pauses(self):
        self.assertIsNone(self.live.step_angle(0.016, 0.05))
        self.assertIsNone(self.live.step_angle(0.016, -0.09))
        self.assertLess(self.live.step_angle(0.25, -1.0), 0.0)  # negative still turns the other way

    def test_tt03_axis_through_the_scene_centre(self):
        self.assertEqual(self.live.center_of((0, 0, 0, 100, 60, 40)), (50.0, 30.0, 20.0))
        self.assertEqual(self.live.center_of(None), (0.0, 0.0, 0.0))
        self.assertIsNone(self.live.pivot())


class CatcherSlopeTests(unittest.TestCase):
    def test_ca02_upstream_min_slope(self):
        self.assertEqual(fx.CATCHER_MIN_SLOPE, 0.25)
        sx, sy = fx.catcher_slopes((1.0, 0.0, 0.2))  # a light from below the horizon
        unit = fx.normalized((1.0, 0.0, 0.2))
        self.assertAlmostEqual(sx, unit[0] / 0.25)
        self.assertEqual(sy, 0.0)


class EndlessDatumTests(unittest.TestCase):
    """fix-Q (p28_pc_effects INT): a datum line's shape is endless (+-1e100 along it); it counts where it stands."""

    def test_endless_axes_collapse_to_the_datum_base(self):
        from foamcad.cad import scene_shapes

        low, high = scene_shapes.finite_corners((0.0, -500.0, -1e100, 0.0, -500.0, 1e100), (0.0, -500.0, 7.0))
        self.assertEqual(low, (0.0, -500.0, 7.0))
        self.assertEqual(high, (0.0, -500.0, 7.0))
        low, high = scene_shapes.finite_corners((-1e100, -1e100, 3.0, 1e100, 1e100, 3.0), (5.0, 6.0, 3.0))
        self.assertEqual((low, high), ((5.0, 6.0, 3.0), (5.0, 6.0, 3.0)))  # a datum plane: its base point
        finite = (-1.0, -2.0, -3.0, 1.0, 2.0, 3.0)
        self.assertEqual(scene_shapes.finite_corners(finite, (9.0, 9.0, 9.0)), (finite[:3], finite[3:]))


class SketchPauseTests(unittest.TestCase):
    """SH09: the pause rule (in edit, selected, a pick panel open)."""

    class _Obj:
        def __init__(self, kind):
            self.kind = kind

        def isDerivedFrom(self, name):  # noqa: N802 - FoamCAD API
            return name == self.kind

    def test_sh09_rule(self):
        from Gui.scene_fx import pauses

        sketch, box = self._Obj("Sketcher::SketchObject"), self._Obj("Part::Box")
        self.assertTrue(pauses.busy([sketch], [], []))
        self.assertTrue(pauses.busy([], [], [box, sketch]))
        self.assertTrue(pauses.busy([], ["TaskAttacher"], []))
        self.assertTrue(pauses.busy([], ["TaskFeaturePick"], []))
        self.assertFalse(pauses.busy([box, None], ["TaskPad"], [box]))
        self.assertEqual(pauses.RESUME_CHECK_MS, 500)

    def test_bug5042_a_sketch_of_a_hidden_copy_does_not_pause(self):
        from Gui.scene_fx import pauses

        def sketch(temporary):
            return types.SimpleNamespace(isDerivedFrom=lambda kind: kind == pauses.SKETCH_TYPE,
                                         Document=types.SimpleNamespace(Temporary=temporary))

        with mock.patch.object(pauses, "pause") as pause:
            pauses._Created().slotCreatedObject(sketch(True))
            pause.assert_not_called()
            pauses._Created().slotCreatedObject(sketch(False))
            pause.assert_called_once_with()


class OneTurntableEntryTests(unittest.TestCase):
    def test_both_turntable_functions_under_one_scene_button(self):
        from Gui import ribbon_spec

        display = [t for t in ribbon_spec.RIBBON_SPEC if t.label == "Display"][-1]
        entries = [(g.label, b, e) for g in display.groups for b in g.buttons for e in (b, *b.menu)]
        live = [(g, b) for g, b, e in entries if e.action == "FoamCAD_TurntableLive"]
        frames = [(g, b) for g, b, e in entries if e.action == "FoamCAD_Turntable"]
        self.assertEqual(len(live), 1)
        self.assertEqual(len(frames), 1)
        self.assertEqual(live[0][0], "Scene")
        self.assertIs(frames[0][1], live[0][1], "the frame export sits in the live turntable's menu")
        self.assertEqual(live[0][1].label, "Turntable")


if __name__ == "__main__":
    unittest.main()
