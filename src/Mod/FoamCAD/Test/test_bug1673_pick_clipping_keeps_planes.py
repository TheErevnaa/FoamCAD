# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1673 (exact select): a pick refits the camera's clipping planes only when they cut the scene.

BUG-2567 made a pick refit nearDistance/farDistance to the scene box when the scene or the camera changed since
the last render. A selection change alters the scene's node id too, so the press after a clear refit planes the
render had just fitted (with Coin's own slack): the camera touch marked the partial-redraw buffers dirty
("full: change: OrthographicCamera.nearDistance" in FOAMCAD_PARTIAL_STATS, lane-K probe k13h2) and the click's
highlight took a full 40-50 ms frame at 2,000 occurrences. Planes that hold the scene's depth range are now
kept; planes that cut it (the BUG-2567 case: the camera moved, no render yet) are still refitted. The patch is
core C++, so this test pins it in the source.
"""
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
VIEWER = SRC / "Gui" / "View3DInventorViewer.cpp"


class PickClippingSourceTests(unittest.TestCase):
    def setUp(self):
        if not VIEWER.is_file():
            self.skipTest("core sources are not in this tree")
        source = VIEWER.read_text(encoding="utf-8")
        start = source.index("void View3DInventorViewer::refreshClippingForPick() const")
        self.body = source[start:source.index("\n}\n", start)]

    def test_planes_holding_the_scene_are_kept(self):
        self.assertIn("float front = nearval;  // the scene's own depth range, before the slack", self.body)
        self.assertIn("const float back = farval;", self.body)
        self.assertIn("if (cam->nearDistance.getValue() > front || cam->farDistance.getValue() < back) {",
                      self.body)

    def test_the_guard_is_taken_before_the_slack_and_after_the_perspective_limit(self):
        guard = self.body.index("float front = nearval;")
        self.assertLess(guard, self.body.index("nearval -= slack;"))
        self.assertLess(self.body.index("front = std::max(front, nearval);"),
                        self.body.index("if (cam->nearDistance.getValue() > front"))

    def test_every_camera_write_is_inside_the_guard(self):
        guard = self.body.index("if (cam->nearDistance.getValue() > front")
        writes = [m.start() for m in re.finditer(r"cam->(near|far)Distance\.setValue\(", self.body)]
        self.assertEqual(len(writes), 2)
        self.assertTrue(all(w > guard for w in writes))

    def test_the_pick_still_refreshes_when_the_scene_or_camera_changed(self):
        self.assertIn("if (root->getNodeId() == pickClipRootId && cam->getNodeId() == pickClipCameraId) {",
                      self.body)
        self.assertIn("notePickClipping();", self.body)


if __name__ == "__main__":
    unittest.main()
