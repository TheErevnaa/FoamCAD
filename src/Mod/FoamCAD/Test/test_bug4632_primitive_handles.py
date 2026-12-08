# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4632: a new primitive's size handles sit on the face, rim or cap they move, in the primitive's frame.

Plain CPython: ``primitive_handle`` is pure.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad.pick_anchor import primitive_handle  # noqa: E402


def tip(kind, name, sizes):
    start, direction = primitive_handle(kind, name, sizes)
    return tuple(s + d * sizes[name] for s, d in zip(start, direction)), direction


class PrimitiveHandles(unittest.TestCase):
    def test_box_sizes_sit_on_the_faces_they_move(self):
        sizes = {"length": 30.0, "width": 20.0, "height": 10.0}
        self.assertEqual(tip("box", "length", sizes), ((30.0, 10.0, 5.0), (1.0, 0.0, 0.0)))
        self.assertEqual(tip("box", "width", sizes), ((15.0, 20.0, 5.0), (0.0, 1.0, 0.0)))
        self.assertEqual(tip("box", "height", sizes), ((15.0, 10.0, 10.0), (0.0, 0.0, 1.0)))

    def test_cylinder_radius_on_its_side_and_height_on_its_cap(self):
        sizes = {"radius": 5.0, "height": 20.0}
        self.assertEqual(tip("cylinder", "radius", sizes), ((5.0, 0.0, 10.0), (1.0, 0.0, 0.0)))
        self.assertEqual(tip("cylinder", "height", sizes), ((0.0, 0.0, 20.0), (0.0, 0.0, 1.0)))

    def test_cone_sphere_and_torus(self):
        cone = {"radius1": 5.0, "radius2": 2.0, "height": 20.0}
        self.assertEqual(tip("cone", "radius1", cone)[0], (5.0, 0.0, 0.0))
        self.assertEqual(tip("cone", "radius2", cone)[0], (2.0, 0.0, 20.0))
        self.assertEqual(tip("sphere", "radius", {"radius": 5.0})[0], (5.0, 0.0, 0.0))
        torus = {"radius1": 10.0, "radius2": 2.0}
        self.assertEqual(tip("torus", "radius2", torus)[0], (10.0, 0.0, 2.0))

    def test_other_fields_and_kinds_have_no_frame(self):
        self.assertIsNone(primitive_handle("box", "x", {}))
        self.assertIsNone(primitive_handle("wedge", "length", {}))


if __name__ == "__main__":
    unittest.main()
