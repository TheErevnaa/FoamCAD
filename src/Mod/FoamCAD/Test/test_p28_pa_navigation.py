# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 PA, navigation area: effects step aside for pick panels (NV06) and the model box holds still while a
task panel is open (NV07), as upstream SceneFX/pauses.py. Plain CPython; the live side is
Test/p28_pa_navigation_gui_check.py."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui.scene_fx import rig, scene_box  # noqa: E402


class PickPanels(unittest.TestCase):  # NV06
    def test_pick_panel_names(self):
        self.assertEqual(rig.PICK_PANELS, ("TaskFeaturePick", "TaskAttacher"))
        self.assertTrue(rig.is_pick_panel(["QWidget", "Gui::TaskView::TaskFeaturePick"]))
        self.assertTrue(rig.is_pick_panel(iter(["AttacherGui::TaskAttacher"])))
        self.assertTrue(rig.is_pick_panel(["TaskAttacher"]))
        self.assertFalse(rig.is_pick_panel(["PartDesignGui::TaskPadParameters", "QDockWidget"]))
        self.assertFalse(rig.is_pick_panel([]))


class HeldBox(unittest.TestCase):  # NV07
    def setUp(self):
        self._saved = dict(scene_box._BOXES)
        scene_box._BOXES.clear()

    def tearDown(self):
        scene_box._BOXES.clear()
        scene_box._BOXES.update(self._saved)

    def test_known_box_waits_while_a_panel_is_open(self):
        scene_box._BOXES["D"] = (0, 0, 0, 1, 1, 1)
        self.assertTrue(scene_box.held_back("D", True))
        self.assertFalse(scene_box.held_back("D", False))

    def test_first_box_is_measured_even_with_a_panel(self):
        self.assertFalse(scene_box.held_back("D", True))   # nothing to keep still yet
        scene_box._BOXES["D"] = None                       # known: nothing visible
        self.assertTrue(scene_box.held_back("D", True))

    def test_recheck_interval(self):
        self.assertEqual(scene_box.PANEL_RECHECK_MS, 500)


if __name__ == "__main__":
    unittest.main()
