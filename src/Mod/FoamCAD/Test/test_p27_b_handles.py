# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane B: handle geometry and drag scale (cause HG) of PLAN-026 rows.

Pure helpers of Gui/manipulator.py, tested without a view. GUI replay for the lead: the row's own replay in
Plan/artifacts/plan-027-20261124/B/FIXES.md.
"""
import sys
import types
import unittest
from math import sqrt
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import manipulator  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


class AngleRingFacesTheCamera(unittest.TestCase):
    """BUG-3715: a Draft ring seen edge-on ran 10 px to the 89.999 limit; a ring is turned toward the camera."""

    def test_a_ring_that_faces_the_camera_is_left_alone(self):
        self.assertEqual(manipulator.facing_disc_normal((0, 0, 1), (0, 0, -1)), (0.0, 0.0, 1.0))
        tilted = manipulator.facing_disc_normal((1, 0, 1), (0, 0, -1))
        self.assertAlmostEqual(tilted[0], 1 / sqrt(2))

    def test_an_edge_on_ring_turns_just_to_the_limit_keeping_its_side(self):
        for normal, view in (((1, 0, 0), (0, 0, -1)), ((0, 1, 0.1), (0, 0, -1)), ((0, 1, -0.1), (0, 0, -1)),
                             ((1, 1, 0), (-1, 1, 0.2))):
            drawn = manipulator.facing_disc_normal(normal, view)
            self.assertAlmostEqual(sqrt(_dot(drawn, drawn)), 1.0)
            toward = [-c for c in view]
            length = sqrt(_dot(toward, toward))
            facing = _dot(drawn, toward) / length
            self.assertAlmostEqual(abs(facing), manipulator.ANGLE_DISC_MIN_FACING)
            if abs(_dot(normal, toward)) > 1e-9:  # the side of the camera it faced is kept
                self.assertGreater(facing * _dot(normal, toward), 0)
            self.assertGreater(_dot(drawn, normal), 0.9)  # close to its hinge: about 20 degrees off at most

    def test_a_degenerate_view_leaves_the_normal(self):
        self.assertEqual(manipulator.facing_disc_normal((1, 0, 0), (0, 0, 0)), (1.0, 0.0, 0.0))


class HandleFollowsItsValue(unittest.TestCase):
    """BUG-3555: a Fillet/Chamfer/Shell/Pull-cylinder handle went back to its pick after a drag."""

    def test_the_arrow_stands_off_its_pick_by_what_the_drag_moved(self):
        self.assertEqual(manipulator.followed_travel(5.0, 2.0), 3.0)
        self.assertEqual(manipulator.followed_travel(1.0, 2.0), -1.0)
        self.assertEqual(manipulator.followed_travel(2.0, 1.0, 'cm'), 10.0)
        self.assertEqual(manipulator.followed_travel(3.0, 1.0, share=0.5), 1.0)  # a two-sided handle's half

    def test_rings_numbers_and_an_unknown_start_stay_on_the_pick(self):
        self.assertEqual(manipulator.followed_travel(30.0, 3.0, 'deg', kind='angle'), 0.0)
        self.assertEqual(manipulator.followed_travel(4.0, 2.0, '', kind='number'), 0.0)
        self.assertEqual(manipulator.followed_travel(4.0, None), 0.0)
        self.assertEqual(manipulator.followed_travel(float('inf'), 1.0), 0.0)

    def test_the_handle_point_uses_it_where_no_face_is_ridden(self):
        source = Path(manipulator.__file__).read_text(encoding='utf-8')
        body = source[source.index('    def handle_point(self):'):source.index('    def _place(self):')]
        self.assertIn("followed_travel(widget.value(), getattr(self, '_anchor_value', None)", body)
        start = source.index('    def rebuild(self, *_):')
        rebuild = source[start:source.index('        self.refresh_oblique()\n', start)]
        self.assertIn('self._mark_anchor(field)', rebuild)


class TriadDragsStep(unittest.TestCase):
    """BUG-3558: Move Body's triad drags were not stepped like the other handles (A1-07)."""

    def test_the_increment_rounds_in_the_field_unit(self):
        self.assertAlmostEqual(manipulator.increment_value(23.37, 'mm', .5), 23.5)
        self.assertAlmostEqual(manipulator.increment_value(2.337, 'cm', .5), 2.35)
        self.assertAlmostEqual(manipulator.increment_value(29.6, 'deg', 1.0), 30.0)
        self.assertAlmostEqual(manipulator.increment_value(23.37, 'mm', 0.0), 23.37)  # off
        self.assertAlmostEqual(manipulator.increment_value(23.37, 'mm', .5, maximum=20.0), 20.0)

    def test_the_triad_applies_it_unless_ctrl_is_held(self):
        source = Path(manipulator.__file__).read_text(encoding='utf-8')
        body = source[source.index('    def _move(self, dragger):'):source.index('    def _finish(self, dragger):')]
        self.assertRegex(body, r"if not still and not _ctrl_held\(\):[\s\S]+increment_value\(val, unit, drag_increment\(kind\)")


if __name__ == '__main__':
    unittest.main()
