"""BUG-3641: the section view was placed beside its base view even when that is past the paper edge, and was clipped
in the PDF. It now takes the nearest free paper; with none free it stays and the warning says so."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.drawing import assembly_handlers as A  # noqa: E402
from foamcad.drawing import layout as LY  # noqa: E402

SHEET = (420.0, 297.0)
BASE = (80.0, 190.0, 200.0, 242.0)


class SectionOnPaper(unittest.TestCase):
    def test_off_the_left_edge_moves_inside(self):
        rect, moved = A.on_paper((-44.0, 192.5, 76.0, 244.5), SHEET, [BASE])
        self.assertTrue(moved)
        self.assertTrue(LY.inside(rect, SHEET))
        self.assertFalse(LY.overlaps(rect, BASE))
        self.assertEqual((rect[2] - rect[0], rect[3] - rect[1]), (120.0, 52.0))

    def test_a_view_on_the_paper_keeps_its_projection_place(self):
        rect = (220.0, 192.5, 340.0, 244.5)
        self.assertEqual(A.on_paper(rect, SHEET, [BASE]), (rect, False))

    def test_no_room_leaves_it_for_the_warning(self):
        rect = (-100.0, 0.0, 300.0, 290.0)
        self.assertEqual(A.on_paper(rect, SHEET, [BASE]), (rect, False))


if __name__ == "__main__":
    unittest.main()
