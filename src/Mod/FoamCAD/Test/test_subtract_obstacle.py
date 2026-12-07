# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2341 (A6-20): Subtract Obstacle takes any number of obstacles, picked by role.

The command used to demand exactly two selected objects (`required_selection = 2`) while its body
already built `obstacles=` from everything after the first, so the multi-obstacle path could not be
reached. The form now has two pick boxes, Enclosure (one) and Obstacles (any number); these tests
hold the parameters the form sends to CFD.SUBTRACT_OBSTACLE. Plain CPython; FoamApp/FoamGui stubbed.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_param_gui import _STUBS  # noqa: E402  BUG-2453: its FoamApp / FoamGui stand-ins, while this runs

with _STUBS:
    from Gui import commands  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class SubtractObstacleParams(unittest.TestCase):
    def params(self, **values):
        values.setdefault("name_walls", "None")
        values.setdefault("wall_prefix", "Wall")
        return commands.subtract_obstacle_params(values)

    def test_three_obstacles_go_as_one_list(self):
        found = self.params(enclosure="Box", obstacles=("Cyl", "Cyl001", "Cone"))
        self.assertEqual(found, {"enclosure": "Box", "obstacles": ["Cyl", "Cyl001", "Cone"]})

    def test_one_obstacle_keeps_the_single_key(self):
        self.assertEqual(self.params(enclosure="Box", obstacles=("Cyl",)), {"enclosure": "Box", "obstacle": "Cyl"})

    def test_each_body_goes_once(self):
        found = self.params(enclosure="Box", obstacles=("Cyl", "Cyl", "Cone"))
        self.assertEqual(found, {"enclosure": "Box", "obstacles": ["Cyl", "Cone"]})

    def test_the_enclosure_is_never_its_own_obstacle(self):
        self.assertEqual(self.params(enclosure="Box", obstacles=("Box", "Cyl")),
                         {"enclosure": "Box", "obstacle": "Cyl"})

    def test_missing_roles_are_refused_with_the_reason(self):
        with self.assertRaisesRegex(ValueError, "enclosure"):
            self.params(enclosure="", obstacles=("Cyl",))
        with self.assertRaisesRegex(ValueError, "obstacle"):
            self.params(enclosure="Box", obstacles=())

    def test_wall_naming_is_passed_on(self):
        found = self.params(enclosure="Box", obstacles=("A", "B"), name_walls="Per obstacle", wall_prefix="Pipe")
        self.assertEqual(found["name_walls"], "per_obstacle")
        self.assertEqual(found["wall_prefix"], "Pipe")

    def test_the_command_no_longer_demands_exactly_two_objects(self):
        self.assertIsNone(commands.SubtractObstacle.required_selection)

    def test_the_roles_are_pick_fields(self):
        fields = {field.name: field for field in commands.subtract_obstacle_fields("Box", ("Cyl", "Cone"))}
        self.assertEqual((fields["enclosure"].kind, fields["enclosure"].limit), ("pick", 1))
        self.assertEqual((fields["obstacles"].kind, fields["obstacles"].limit), ("pick", 0))
        self.assertEqual(fields["enclosure"].default, "Box")
        # A click in the view lands on a face; the 2B whole-body field lists its body.
        self.assertEqual((fields["enclosure"].kinds, fields["obstacles"].kinds), (("Body",), ("Body",)))
        self.assertEqual(tuple(fields["obstacles"].default), ("Cyl", "Cone"))


if __name__ == "__main__":
    unittest.main()
