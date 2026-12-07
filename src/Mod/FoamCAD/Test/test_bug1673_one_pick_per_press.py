# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1673 (exact select): a click makes one full ray pick, not three or four.

Lane-K's per-phase click trace on the 2000-body exact assembly (2000.exact, 24 clicks) found the same nearest pick
made up to four times per click, about 8 ms each:

- ViewerEventFilter asked isDraggerUnderCursor on every left press, to decide whether to arm the long-press
  timer; the test now runs when the timer fires, at the same press point;
- NavigationStyle::processClickEvent asks isDraggerUnderCursor for a press within the double-click time; it now
  uses the press handler's getObjectInfo pick when that pick has the same root, node id, viewport, point and radius;
- (reverted, BUG-4502 R38 replay run 2: one edge pick of 315 differed on 1000_exact) an edge or vertex front hit
  confirmed by a windowed pick-all; edge and vertex hits again go to the full pick-all, identical by construction.

Local trace: click median 86.9 -> 48.2 ms, press 26.9 -> 9.9 ms. Live proof: the BUG-4502 and M4P-I pick identity
checks (fast path against pick-all, 0 differences) and lane K's w3 rows. Core C++, so the source is pinned here.
"""
import unittest
from pathlib import Path

GUI = Path(__file__).resolve().parents[3] / "Gui"


def _read(path):
    return path.read_text(encoding="utf-8")


class OnePickPerPressTests(unittest.TestCase):
    def setUp(self):
        if not (GUI / "View3DInventorViewer.cpp").is_file():
            self.skipTest("core sources are not in this tree")

    def test_long_press_tests_the_dragger_when_the_timer_fires(self):
        source = _read(GUI / "View3DInventorViewer.cpp")
        start = source.index("class Gui::ViewerEventFilter")
        body = source[start:source.index("class SpaceNavigatorDevice", start)]
        timeout = body[body.index("&QTimer::timeout"):body.index("~ViewerEventFilter()")]
        self.assertIn("isDraggerUnderCursor(SbVec2s(pressPosition.x(), pressPosition.y()))", timeout)
        should = body[body.index("bool shouldEnableLongPress("):body.index("QTimer* longPressTimer;")]
        self.assertNotIn("isDraggerUnderCursor", should)

    def test_dragger_test_reuses_the_press_pick(self):
        source = _read(GUI / "Navigation" / "NavigationStyle.cpp")
        body = source[source.index("bool NavigationStyle::isDraggerUnderCursor"):]
        body = body[:body.index("\n}\n")]
        self.assertIn("Gui::findSharedPick(", body)
        self.assertIn("if (!known) {", body)

    def test_edge_and_vertex_hits_go_to_the_full_pick_all(self):
        source = _read(GUI / "Selection" / "SoFCUnifiedSelection.cpp")
        body = source[source.index("bool SoFCUnifiedSelection::getPickedListFast("):]
        body = body[:body.index("void SoFCUnifiedSelection::doAction")]
        edge = body[body.index("if (getPriority(front) >= 2) {"):]
        edge = edge[:edge.index("\n    }\n")]
        self.assertIn("return false;", edge)
        self.assertNotIn("SoFCConfirmPickAction", edge)


if __name__ == "__main__":
    unittest.main()
