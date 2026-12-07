# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3807: a plain click where a surface lies in a solid's face takes the surface.

The viewer's ray pick returned the body's face for a tie on depth (0/9 clicks in the top view, 2/9 in iso,
bug3807_coplanar_surface_pick_gui_check before the fix). ``gestures.coplanar_choice`` picks the hit the click
should take; the GUI half (``coplanar_tie``, ``_settle_coplanar``) is covered by that live check.
"""
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "Gui"))

from gestures import COPLANAR_TOLERANCE, coplanar_choice  # noqa: E402

BOX, SHEET, OTHER = ("D", "Box"), ("D", "Sheet"), ("D", "Other")


def sheets(*names):
    return lambda hits: (lambda i: hits[i][0] in names)


class CoplanarChoice(unittest.TestCase):

    def choose(self, hits, *sheet_owners):
        return coplanar_choice(hits, sheets(*sheet_owners)(hits))

    def test_a_surface_in_a_solid_face_wins_the_tie(self):
        hits = [(BOX, "Face6", (10, 10, 20)), (SHEET, "Face1", (10, 10, 20)), (BOX, "Face5", (10, 10, 0))]
        self.assertEqual(self.choose(hits, SHEET), 1)

    def test_a_surface_already_in_front_is_chosen_too(self):
        hits = [(SHEET, "Face1", (10, 10, 20)), (BOX, "Face6", (10, 10, 20))]
        self.assertEqual(self.choose(hits, SHEET), 0)

    def test_within_the_tolerance_only(self):
        near = COPLANAR_TOLERANCE / 2
        hits = [(BOX, "Face6", (10, 10, 20)), (SHEET, "Face1", (10, 10, 20 - near))]
        self.assertEqual(self.choose(hits, SHEET), 1)
        hits = [(BOX, "Face6", (10, 10, 20)), (SHEET, "Face1", (10, 10, 19.9))]
        self.assertIsNone(self.choose(hits, SHEET))  # the surface lies under the face: the face is in front

    def test_no_tie_no_choice(self):
        self.assertIsNone(self.choose([], SHEET))
        self.assertIsNone(self.choose([(SHEET, "Face1", (0, 0, 0))], SHEET))
        two_solids = [(BOX, "Face6", (1, 1, 1)), (OTHER, "Face2", (1, 1, 1))]
        self.assertIsNone(self.choose(two_solids))
        two_sheets = [(SHEET, "Face1", (1, 1, 1)), (OTHER, "Face2", (1, 1, 1))]
        self.assertIsNone(self.choose(two_sheets, SHEET, OTHER))
        own_faces = [(BOX, "Face6", (1, 1, 1)), (BOX, "Face2", (1, 1, 1))]
        self.assertIsNone(self.choose(own_faces))

    def test_an_edge_on_the_face_is_left_to_the_viewer(self):
        hits = [(BOX, "Edge3", (0, 0, 20)), (SHEET, "Edge1", (0, 0, 20))]
        self.assertIsNone(self.choose(hits, SHEET))

    def test_a_link_path_names_its_element_last(self):
        hits = [(("D", "Asm"), "Part.Box.Face6", (1, 1, 1)), (("D", "Asm2"), "Sheet.Face1", (1, 1, 1))]
        self.assertEqual(coplanar_choice(hits, lambda i: i == 1), 1)


if __name__ == "__main__":
    unittest.main()
