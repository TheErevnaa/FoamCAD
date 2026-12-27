"""Fix round 1.1.8, lane h: the parts of BUG-5161, 5162, 5163, 5179, 5180 and 5181 that need no window."""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.cad import assembly_diagnostics as AD  # noqa: E402
from foamcad.cad import bim_ops  # noqa: E402
from foamcad.drawing import dims_ext, handlers, render_ext, titleblock  # noqa: E402
from foamcad.sched import scheduler  # noqa: E402


def square(x, y, size):
    return [(x, y), (x + size, y), (x + size, y + size), (x, y + size)]


class Bug5161(unittest.TestCase):
    def test_bubble_is_a_part_of_the_narrowest_bay(self):
        self.assertAlmostEqual(bim_ops.bubble_size({"x": [0, 6000, 12000], "y": [0, 4000]}), 600.0)

    def test_grid_is_made_where_its_bubbles_can_be_drawn(self):
        self.assertTrue({"CAD.BIM.GRID", "CAD.BIM.AXIS"} <= scheduler.GUI_PROCESS)


class Bug5162(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder)
        self.path = os.path.join(self.folder, "sheet.svg")
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write('<svg><path id="first_angle_trapezoid"/><circle id="first_angle_outer circle"/></svg>')

    def test_first_angle_keeps_the_stock_template(self):
        self.assertEqual(handlers._symbol_for(self.path, "first"), self.path)

    def test_third_angle_moves_the_circles_left_of_the_cone(self):
        copy = handlers._symbol_for(self.path, "third")
        self.addCleanup(shutil.rmtree, os.path.dirname(copy))
        with open(copy, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn('id="first_angle_trapezoid" transform="translate(12,0)"', text)
        self.assertIn('id="first_angle_outer circle" transform="translate(-12,0)"', text)


class Bug5163(unittest.TestCase):
    def test_a_new_sheet_names_nobody(self):
        stock = {"creator": "A. Nemesis", "approval_person": "B. Hecate", "sheet_number": "0 / 1", "title": "Plate"}
        fields, _changed = titleblock.cleared_stock(stock)
        self.assertEqual(fields, {"creator": "", "approval_person": "", "sheet_number": "1 / 1", "title": "Plate"})


class Bug5179(unittest.TestCase):
    def test_spans_that_overlap_take_another_row_shortest_nearest(self):
        spans = [(50.0, "whole", 25.0), (10.0, "left", 5.0), (40.0, "rest", 30.0)]
        self.assertEqual({span[1]: row for row, span in dims_ext._lanes(spans)}, {"left": 0, "rest": 0, "whole": 1})


class Bug5180(unittest.TestCase):
    def test_only_the_outlines_directly_inside_are_holes(self):
        face, hole, island, other = square(0, 0, 100), square(10, 10, 30), square(15, 15, 10), square(200, 0, 20)
        self.assertEqual(render_ext.holes_of([face, hole, other, island], 0), [hole])


class Bug5181(unittest.TestCase):
    def test_a_loose_part_adds_its_freedom(self):
        text = AD._message({"classification": "under_constrained", "dof": 0, "unconnected_dof": 6,
                            "unconnected": ["BlockLink"]})
        self.assertEqual(text, "Under-constrained: 6 DOF; unconnected to ground: BlockLink")


if __name__ == "__main__":
    unittest.main()
