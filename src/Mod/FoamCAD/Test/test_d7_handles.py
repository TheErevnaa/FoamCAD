# SPDX-License-Identifier: LGPL-2.1-or-later
"""D7: the lattice shift fields of the Deform panel feed the handle list (BUG-944; pure, no FoamCAD)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Gui"))

import surface_params as sp  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402


def picks(*refs):
    return [(r.partition(".")[0], r.partition(".")[2], None) for r in refs]


LATTICE = {"mode": "Lattice", "tolerance": Quantity(0.01, "mm"), "lattice": "3, 3, 3", "handles": "",
           "angle": Quantity(30, "deg"), "length": Quantity(100, "mm"), "axis": "Z", "direction": "X"}


def offsets(payload):
    return [(h["index"], [float(c.value) for c in h["offset"]]) for h in payload["handles"]]


class TestLatticeShift(unittest.TestCase):
    def test_dragged_shift_becomes_the_active_point_handle(self):
        values = dict(LATTICE, point_i=1, point_j=1, point_k=2, shift_x=Quantity(5, "mm"),
                      shift_y=Quantity(0, "mm"), shift_z=Quantity(-2, "mm"))
        self.assertEqual(offsets(sp.surface_deform(picks("S.Face1"), values)), [([1, 1, 2], [5.0, 0.0, -2.0])])

    def test_zero_shift_adds_nothing_and_still_needs_a_handle(self):
        values = dict(LATTICE, point_i=1, point_j=1, point_k=1, shift_x=Quantity(0, "mm"),
                      shift_y=Quantity(0, "mm"), shift_z=Quantity(0, "mm"))
        with self.assertRaisesRegex(ValueError, "handle"):
            sp.surface_deform(picks("S.Face1"), values)

    def test_typed_handles_stay_and_the_shift_is_added_last(self):
        values = dict(LATTICE, handles="0, 0, 0: 0, 0, 1", point_i=2, point_j=2, point_k=2,
                      shift_x=Quantity(0, "mm"), shift_y=Quantity(3, "mm"), shift_z=Quantity(0, "mm"))
        self.assertEqual(offsets(sp.surface_deform(picks("S.Face1"), values)),
                         [([0, 0, 0], [0.0, 0.0, 1.0]), ([2, 2, 2], [0.0, 3.0, 0.0])])

    def test_old_form_values_without_the_new_keys_still_work(self):
        values = dict(LATTICE, handles="1, 1, 1: 0, 0, 5")
        self.assertEqual(offsets(sp.surface_deform(picks("S.Face1"), values)), [([1, 1, 1], [0.0, 0.0, 5.0])])


class TestLatticePoint(unittest.TestCase):
    def test_corner_centre_and_clamp(self):
        low, size, counts = (10.0, 0.0, -5.0), (100.0, 40.0, 10.0), (3, 3, 5)
        self.assertEqual(sp.lattice_point(low, size, counts, (0, 0, 0)), (10.0, 0.0, -5.0))
        self.assertEqual(sp.lattice_point(low, size, counts, (1, 1, 2)), (60.0, 20.0, 0.0))
        self.assertEqual(sp.lattice_point(low, size, counts, (2, 2, 4)), (110.0, 40.0, 5.0))
        self.assertEqual(sp.lattice_point(low, size, counts, (9, -1, 7)), (110.0, 0.0, 5.0))


if __name__ == "__main__":
    unittest.main()
