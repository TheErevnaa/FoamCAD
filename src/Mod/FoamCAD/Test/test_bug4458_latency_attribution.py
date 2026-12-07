# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4458: w3_latency_attribution_gui_check failed 2 of 17 on ERE-3.

(1) Real clicks hit bodies 0 of 30: the targets came from ``View.getPointOnScreen`` (Coin viewport pixels, device
pixels from the bottom-left) divided by the device pixel ratio but never flipped to Qt's top-left origin, so the
clicks landed mirrored about the viewport's middle (the lead PC's earlier 20 of 30 were points whose mirror image
still fell on a box). (2) One of 27 stalls named no stage: the check cleared the selection between its timed right
clicks outside any stage, and clearing the body the right click had selected runs the selection observers.
Plain CPython."""
import importlib.util
import re
import unittest
from pathlib import Path

CHECK = Path(__file__).resolve().parent / "w3_latency_attribution_gui_check.py"


def _load():
    spec = importlib.util.spec_from_file_location("w3_latency_check_under_test", CHECK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # not the run name: main() does not run
    return module


class CanvasPointTests(unittest.TestCase):
    def test_bottom_left_device_pixels_become_top_left_logical_pixels(self):
        point = _load().canvas_point
        self.assertEqual(point(100, 0, 800, 1.0), (100, 799))      # the bottom row of the viewport
        self.assertEqual(point(100, 799, 800, 1.0), (100, 0))      # the top row
        self.assertEqual(point(150, 300, 900, 1.5), (100, 399))    # a 150 % display: (900 - 300 - 1) / 1.5
        self.assertEqual(point(0, 449, 900, 1.25), (0, 360))

    def test_a_point_below_the_middle_is_no_longer_mirrored_above_it(self):
        point = _load().canvas_point
        x, y = point(400, 100, 800, 1.0)  # 100 px above the bottom edge in Coin terms
        self.assertGreater(y, 400)        # lower half of the widget in Qt terms


class CheckSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = CHECK.read_text(encoding="utf-8")

    def test_targets_use_the_flip_and_are_confirmed_by_the_pick(self):
        self.assertIn("QtCore.QPoint(*canvas_point(px, py, height, ratio))", self.source)
        self.assertNotIn("QtCore.QPoint(int(px / ratio), int(py / ratio))", self.source)
        self.assertIn("view.getObjectInfo((int(px), int(py)), 4.0)", self.source)

    def test_no_selection_clear_runs_outside_a_stage(self):
        bare = [m.start() for m in re.finditer(r"FoamGui\.Selection\.clearSelection\(\)", self.source)]
        self.assertEqual(bare, [], "every clearSelection in the timed scenarios is stamped")
        self.assertEqual(self.source.count(
            'stamp("input", "Selection.clearSelection (setup)", FoamGui.Selection.clearSelection)'), 2)


if __name__ == "__main__":
    unittest.main()
