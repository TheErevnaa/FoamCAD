# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3715: an angle handle drag applies the pointer's travel along the ring, not its turn about the centre.

The audit (CP9-3) dragged the Draft angle handle 14-17 px along its path and read 2 -> 36..44 degrees: Coin's
rotate disc reports the pointer's angle about the ring centre, and a ring a few dozen pixels across turns 40
degrees for 15 px. Pure helpers of Gui/manipulator.py, tested with a plain orthographic projection.
"""
import sys
import types
import unittest
from math import cos, pi, radians, sin
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import manipulator  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _front(pixels_per_unit):
    """Looking down -Z: pixel = (x, -y) * pixels_per_unit."""
    return lambda p: (p[0] * pixels_per_unit, -p[1] * pixels_per_unit)


class RingDragFollowsThePointer(unittest.TestCase):

    def test_the_audit_drag_no_longer_jumps(self):
        # a ring 15 px in radius (CP9-3): a 15 px drag along it turned the dragger ~57 degrees
        project = _front(15.0)
        turn = 15.0 / 15.0 * 180 / pi
        applied = manipulator.ring_drag_degrees(project, (0, 0, 0), (0, 0, 1), (1, 0, 0), 0, turn)
        self.assertAlmostEqual(applied, 15.0 / manipulator.ANGLE_DRAG_PX_PER_DEGREE, delta=.1)
        self.assertLess(applied, 8.0)

    def test_the_same_pointer_travel_gives_the_same_angle_on_any_ring_size(self):
        travel = 40.0
        for radius_px in (12.0, 36.0, 120.0):
            turn = travel / radius_px * 180 / pi
            applied = manipulator.ring_drag_degrees(_front(radius_px), (0, 0, 0), (0, 0, 1), (1, 0, 0), 0, turn)
            self.assertAlmostEqual(applied, travel / manipulator.ANGLE_DRAG_PX_PER_DEGREE, delta=.2)

    def test_a_foreshortened_ring_counts_the_pixels_the_pointer_moved(self):
        # ring tilted 70 degrees away from the viewer about X: its Y extent is foreshortened to cos(70)
        tilt = radians(70)
        axis = (0.0, -sin(tilt), cos(tilt))
        project = _front(30.0)
        # the grabbed point at the foreshortened end of the ring; a 10 degree dragger turn there moves the
        # pointer about 30 px * 10 deg along the long axis of the ellipse
        start = (0.0, cos(tilt), sin(tilt))
        applied = manipulator.ring_drag_degrees(project, (0, 0, 0), axis, start, 0, 10)
        expected_px = 30.0 * radians(10)
        self.assertAlmostEqual(applied, expected_px / manipulator.ANGLE_DRAG_PX_PER_DEGREE, delta=.3)

    def test_sign_follows_the_dragger_and_the_pieces_add_up(self):
        args = (_front(20.0), (5, 5, 0), (0, 0, 1), (6, 5, 0))
        back = manipulator.ring_drag_degrees(*args, 0, -30)
        self.assertLess(back, 0)
        whole = manipulator.ring_drag_degrees(*args, 0, 30)
        pieces = sum(manipulator.ring_drag_degrees(*args, a, a + 3) for a in range(0, 30, 3))
        self.assertAlmostEqual(whole, -back, places=6)
        self.assertAlmostEqual(whole, pieces, delta=.05)
        self.assertEqual(manipulator.ring_drag_degrees(*args, 4, 4), 0.0)

    def test_no_axis_applies_nothing(self):
        self.assertEqual(manipulator.ring_drag_degrees(_front(1), (0, 0, 0), (0, 0, 0), (1, 0, 0), 0, 10), 0.0)


class _Rot:
    def __init__(self, x, y, z, w):
        self.q = (x, y, z, w)

    def getValue(self):
        return self


class _Field:
    def __init__(self, value):
        self.value = value

    def getValue(self):
        return self.value


class MotionUsesTheRing(unittest.TestCase):
    """ParameterHandle.motion turns the dragger's turn into the ring travel while a ring frame is known."""

    def test_motion_applies_the_ring_travel(self):
        handle = manipulator.ParameterHandle.__new__(manipulator.ParameterHandle)
        handle.closed, handle.moving, handle.name = False, True, 'angle'
        handle.fields = {'angle': types.SimpleNamespace(kind='angle', label='Angle')}
        seen = []

        class Widget:
            value_now = 2.0

            def minimum(self):
                return 0.0

            def maximum(self):
                return 89.999

            def setValue(self, value):
                seen.append(value)
                Widget.value_now = value

            def value(self):
                return Widget.value_now

        handle.dock = types.SimpleNamespace(_foamcad_fields={'angle': (Widget(), None)})
        handle.pill = None
        handle.dragger = object()
        handle.baseline, handle.last_amount, handle.accumulated, handle.turned = 2.0, 0.0, 0.0, 0.0
        handle.ring = ((0, 0, 0), (0, 0, 1), (1, 0, 0))
        handle.ring_degrees = lambda a, b: manipulator.ring_drag_degrees(_front(15.0), (0, 0, 0), (0, 0, 1),
                                                                         (1, 0, 0), a, b)
        handle.turn_heads = lambda value: None
        turn = 57.29578  # the dragger's turn for a 15 px drag on a 15 px ring
        half = turn / 2
        quaternion = _Rot(0, 0, sin(radians(half)), cos(radians(half)))
        dragger = types.SimpleNamespace(rotation=_Field(quaternion))
        quaternion.getValue = lambda: quaternion.q
        saved = manipulator.drag_event_position, manipulator.snapped_drag_value
        manipulator.drag_event_position = lambda dragger: None
        manipulator.snapped_drag_value = lambda owner, field, value, *rest: value
        try:
            manipulator.ParameterHandle.motion(handle, dragger)
        finally:
            manipulator.drag_event_position, manipulator.snapped_drag_value = saved
        self.assertTrue(seen)
        self.assertAlmostEqual(seen[-1], 2.0 + 15.0 / manipulator.ANGLE_DRAG_PX_PER_DEGREE, delta=.2)


if __name__ == '__main__':
    unittest.main()
