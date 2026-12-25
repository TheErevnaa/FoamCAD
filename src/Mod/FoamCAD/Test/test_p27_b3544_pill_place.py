"""BUG-3544 (owner D8): the floating value pill has one predictable home beside the handle, off the edited body.

It used to jump to the view's top-right corner whenever a call had no point to project, and it floated 40 px from
the handle clear of the grip only, so it often sat over the part being edited."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui.manipulator import FloatingDimensionPill, pill_spot

SIZE = (148, 50)
AREA = (1000, 700)


def overlaps(spot, rect, size=SIZE):
    x, y = spot
    left, top, right, bottom = rect
    return not (x + size[0] < left or x > right or y + size[1] < top or y > bottom)


class PillSpotTests(unittest.TestCase):
    def test_no_body_keeps_the_old_corner(self):
        self.assertEqual(pill_spot((400, 400), SIZE, AREA), (440, 400 - 50 - 40))

    def test_body_under_the_corner_moves_the_pill_beside_the_body(self):
        body = (300, 200, 600, 500)  # handle in the middle of the body: every 40 px corner lands on it
        spot = pill_spot((450, 350), SIZE, AREA, avoid=body)
        self.assertFalse(overlaps(spot, body))
        # The nearest side of the body: above it, centred on the handle (closer than the right side).
        self.assertEqual(spot, (450 - 74, 200 - 50 - 16))

    def test_corner_already_clear_of_the_body_is_kept(self):
        body = (100, 380, 420, 600)  # the body is below-left of the handle
        self.assertEqual(pill_spot((400, 400), SIZE, AREA, avoid=body), (440, 310))

    def test_body_filling_the_view_falls_back_to_clear_of_the_grip(self):
        spot = pill_spot((500, 350), SIZE, AREA, keep_clear=[(500, 350)], avoid=(0, 0, 1000, 700))
        self.assertEqual(spot, (540, 260))

    def test_grip_points_are_never_covered(self):
        grip = [(560, 280)]  # the arrow runs up-right, through the first corner
        spot = pill_spot((500, 350), SIZE, AREA, keep_clear=grip)
        self.assertNotEqual(spot, (540, 260))
        self.assertFalse(any(spot[0] - 6 <= gx <= spot[0] + SIZE[0] + 6 and spot[1] - 6 <= gy <= spot[1] + SIZE[1] + 6
                             for gx, gy in grip))

    def test_the_other_arrows_of_the_tool_stay_free(self):
        """BUG-5130: the first corner lay over the Height arrow of the Box tool."""
        area, own, height = (656, 460), [(546, 328)], [(575, 255)]
        covered = pill_spot((546, 328), SIZE, area, keep_clear=own)
        self.assertTrue(covered[0] <= 575 <= covered[0] + SIZE[0] and covered[1] <= 255 <= covered[1] + SIZE[1])
        x, y = pill_spot((546, 328), SIZE, area, keep_clear=own, others=height)
        for px, py in own + height:
            self.assertFalse(x - 6 <= px <= x + SIZE[0] + 6 and y - 6 <= py <= y + SIZE[1] + 6)

    def test_other_arrows_everywhere_leave_the_old_spot(self):
        everywhere = [(x, y) for x in range(0, 1000, 20) for y in range(0, 700, 20)]
        self.assertEqual(pill_spot((400, 400), SIZE, AREA, others=everywhere), (440, 310))

    def test_dragged_spot_is_only_kept_inside(self):
        self.assertEqual(pill_spot((2000, -50), SIZE, AREA, near=False), (1000 - 148 - 10, 10))


class _Parent:
    def width(self): return 1000
    def height(self): return 700
    def devicePixelRatioF(self): return 1.0


class _Widget:
    def __init__(self):
        self.position = None
        self.parent = _Parent()

    def isVisible(self): return True
    def parentWidget(self): return self.parent
    def width(self): return SIZE[0]
    def height(self): return SIZE[1]
    def move(self, x, y): self.position = (x, y)


class _View:
    def __init__(self):
        self.projectable = True

    def getPointOnScreen(self, x, y, z):
        if not self.projectable:
            raise RuntimeError('no projection')
        return (x, 700 - 1 - y)  # Coin bottom-left: the Qt pixel is (x, y)


class UpdatePositionTests(unittest.TestCase):
    def pill(self):
        pill = FloatingDimensionPill.__new__(FloatingDimensionPill)
        pill.widget = _Widget()
        pill.view = _View()
        return pill

    def test_no_point_keeps_the_last_anchor_not_the_corner(self):
        pill = self.pill()
        pill.update_position((400, 400, 0))
        placed = pill.widget.position
        self.assertEqual(placed, (440, 310))
        pill.widget.position = None
        pill.update_position()  # a camera tick or a show without a point
        self.assertEqual(pill.widget.position, placed)

    def test_unprojectable_point_leaves_the_pill_where_it_is(self):
        pill = self.pill()
        pill.update_position((400, 400, 0))
        pill.view.projectable = False
        pill.widget.position = None
        pill.update_position((100, 100, 0))
        self.assertIsNone(pill.widget.position)  # not moved to the top-right corner

    def test_first_show_without_any_anchor_uses_the_corner(self):
        pill = self.pill()
        pill.update_position()
        self.assertEqual(pill.widget.position, (1000 - SIZE[0] - 30, 30))

    def test_edited_body_is_kept_clear(self):
        pill = self.pill()
        pill._model_rect = lambda parent: (300, 200, 600, 500)
        pill.update_position((450, 350, 0))
        self.assertFalse(overlaps(pill.widget.position, (300, 200, 600, 500)))


if __name__ == '__main__':
    unittest.main()
