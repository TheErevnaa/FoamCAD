# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 PA, gizmos area: the pure parts of the light gizmos brought to the upstream ShowRoom behaviour
(hit radii, arrow length, pick order over every light, badge states, cursors, ghost, compass marks, the spot
cone). The Coin / Qt side is Test/p28_pa_gizmos_gui_check.py. Plain CPython."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui.scene_fx import gizmo_images as images  # noqa: E402
from Gui.scene_fx import gizmo_math as g  # noqa: E402


def close(a, b, tol=1e-6):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


class UpstreamValues(unittest.TestCase):
    def test_hit_radii_and_arrow_length(self):  # GZ22, GZ09
        self.assertEqual((g.BADGE_R, g.GRIP_R, g.ARROW_R, g.PLANE_R), (22, 14, 8, 11))
        self.assertEqual(g.ARROW_PX, 78)

    def test_image_constants(self):  # GZ01, GZ04, GZ05, GZ07
        self.assertEqual((images.ACCENT, images.WARM, images.DARK, images.OFF), ("#0a6fd6", "#f2a52b", "#1f2430",
                                                                                 "#6b7280"))
        self.assertEqual((images.BADGE, images.HANDLE), (64, 32))
        self.assertEqual(images.BADGE_STATES, ("idle", "hover", "selected", "ghost", "off"))

    def test_chip_text(self):  # GZ08
        self.assertEqual(g.chip_text("target", {}), "Target")
        self.assertEqual(g.chip_text("cone", {"CutOffAngle": 30.4}), "Cone 30°")
        self.assertEqual(g.chip_text("azimuth", {"Azimuth": 90}), "Azimuth 90°")
        self.assertEqual(g.chip_text("badge", {"Location": (1, 2, 3)}), "X 1.0   Y 2.0   Z 3.0")


class BadgeState(unittest.TestCase):  # GZ04, GZ05
    def test_selected_wins_then_hover_then_off(self):
        self.assertEqual(images.badge_state(True, True, False), "selected")
        self.assertEqual(images.badge_state(False, True, False), "hover")
        self.assertEqual(images.badge_state(False, False, False), "off")
        self.assertEqual(images.badge_state(False, False, True), "idle")


class PickAll(unittest.TestCase):  # GZ30, GZ22
    SPOT = {"badge": (100, 100), "target": (200, 100), "cone": (200, 140), "axis-x": (170, 100),
            "axis-y": (100, 30), "axis-z": (100, 170), "plane": (133, 67)}

    def test_any_shown_light_badge_is_picked(self):
        items = [("A", "Spot", False, {"badge": (100, 100)}), ("B", "Point", False, {"badge": (300, 300)})]
        self.assertEqual(g.pick_all(items, (305, 298)), ("B", "badge"))
        self.assertEqual(g.pick_all(items, (121, 100)), ("A", "badge"))  # inside BADGE_R 22
        self.assertIsNone(g.pick_all(items, (123, 100)))

    def test_selected_grips_come_first(self):
        # the target grip of the selected A sits on B's badge: the grip wins (it is drawn on top)
        items = [("B", "Point", False, {"badge": (201, 100)}), ("A", "Spot", True, dict(self.SPOT))]
        items.sort(key=lambda item: not item[2])
        self.assertEqual(g.pick_all(items, (201, 100)), ("A", "target"))

    def test_nearest_badge_wins(self):
        items = [("A", "Spot", False, {"badge": (100, 100)}), ("B", "Spot", False, {"badge": (110, 100)})]
        self.assertEqual(g.pick_all(items, (107, 100)), ("B", "badge"))

    def test_plane_radius(self):
        self.assertEqual(g.pick("Spot", True, self.SPOT, (133 + 10, 67)), "plane")
        self.assertNotEqual(g.pick("Spot", True, self.SPOT, (133 + 12, 67 - 6)), "plane")

    def test_size_factor_scales(self):
        items = [("A", "Point", False, {"badge": (0, 0)})]
        self.assertIsNone(g.pick_all(items, (25, 0), k=1.0))
        self.assertEqual(g.pick_all(items, (25, 0), k=1.25), ("A", "badge"))


class Interaction(unittest.TestCase):
    def test_cursors(self):  # GZ29
        self.assertEqual(g.cursor_of("badge"), "pointing")
        for grip in ("target", "cone", "azimuth", "elevation", "axis-x", "plane"):
            self.assertEqual(g.cursor_of(grip), "size_all")
        self.assertIsNone(g.cursor_of(None))

    def test_drags(self):  # GZ30: a sun's badge selects, its grips drag
        self.assertFalse(g.drags("Directional", "badge"))
        self.assertTrue(g.drags("Directional", "azimuth"))
        self.assertTrue(g.drags("Spot", "badge"))
        self.assertTrue(g.drags("Point", "badge"))

    def test_ghost_only_for_moves(self):  # GZ06
        for grip in ("badge", "plane", "axis-x", "axis-y", "axis-z"):
            self.assertTrue(g.ghost_grip(grip))
        for grip in ("target", "cone", "azimuth", "elevation"):
            self.assertFalse(g.ghost_grip(grip))


class DragOwnsEsc(unittest.TestCase):
    """fix-Q (SR-1 Esc): the application's Esc handling (gestures) sees Esc wherever the focus is and runs before
    the view's own filters; during a light handle drag it cancels the drag instead of releasing the button, which
    committed it."""

    def test_esc_cancels_the_running_drag(self):
        from Gui import gestures
        from Gui.scene_fx import gizmo

        class Drag:
            cancelled = 0

            def cancel(self):
                self.cancelled += 1

        class Hook:
            drag = None
            held = False

        hook, drag = Hook(), Drag()
        try:
            gizmo._HOOKS.add(hook)
            self.assertFalse(gizmo.dragging() or gestures._light_drag())
            self.assertFalse(gizmo.cancel_drag())
            hook.drag = drag
            self.assertTrue(gizmo.dragging() and gestures._light_drag())
            self.assertTrue(gestures._light_drag(cancel=True))
            self.assertEqual((drag.cancelled, hook.drag), (1, None))
            self.assertFalse(gizmo.dragging())
            hook.held = True  # GZ30: a sun's badge press selects it and keeps its moves and release
            self.assertTrue(gizmo.pointer_taken() and gestures._light_drag(taken=True))
            self.assertFalse(gizmo.dragging())
        finally:
            gizmo._HOOKS.discard(hook)


class Geometry(unittest.TestCase):
    def test_compass_marks(self):  # GZ15
        ticks, letters = g.compass_marks((10.0, 20.0, 0.0), 100.0)
        self.assertEqual(len(ticks), 4)
        self.assertEqual(set(letters), set("NESW"))
        self.assertTrue(close(letters["N"], (10.0, 140.0, 0.0)))   # north = +Y, at 1.2 r
        self.assertTrue(close(letters["E"], (130.0, 20.0, 0.0)))
        inner, outer = ticks[0]
        self.assertTrue(close(inner, (10.0, 120.0, 0.0)))
        self.assertTrue(close(outer, (10.0, 128.0, 0.0)))          # to 1.08 r

    def test_cone_frame(self):  # GZ13
        middle, axis, height, radius = g.cone_frame((0.0, 0.0, 100.0), (0.0, 0.0, 0.0), 45.0)
        self.assertTrue(close(middle, (0.0, 0.0, 50.0)))
        self.assertTrue(close(g.unit(axis), (0.0, 0.0, 1.0)))       # +Y of the cone (its apex) to the light
        self.assertAlmostEqual(height, 100.0)
        self.assertAlmostEqual(radius, 100.0)
        _m, _a, _h, radius = g.cone_frame((0.0, 0.0, 100.0), (0.0, 0.0, 0.0), 30.0)
        self.assertAlmostEqual(radius, 100.0 * math.tan(math.radians(30.0)))
        # the base ring of the cone is the gizmo's ring
        _grips, _ring, ring_radius = g.spot_grips((0.0, 0.0, 100.0), (0.0, 0.0, 0.0), 30.0)
        self.assertAlmostEqual(radius, ring_radius)


if __name__ == "__main__":
    unittest.main()
