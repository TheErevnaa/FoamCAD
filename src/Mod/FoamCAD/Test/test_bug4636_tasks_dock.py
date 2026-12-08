# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4636: an empty Tasks dock stood as a strip beside Structure, and its overlay buttons scrambled the layout.

Owner decision 2026-12-08: Tasks is hidden while no task or edit is open (docked or floating alike) unless pinned;
it lives as a tab beside Structure on the left; a docked panel's title bar offers only Float and Close.
Plain CPython.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Gui.dock_style import default_dock_area  # noqa: E402
from Gui.layout_context import stray_tasks  # noqa: E402

LAYOUT = ROOT / "Gui" / "layout_context.py"
OVERLAY = ROOT.parents[1] / "Gui" / "OverlayManager.cpp"
WIDGETS = ROOT.parents[1] / "Gui" / "OverlayWidgets.cpp"
COMMANDS = ROOT.parents[1] / "Gui" / "CommandView.cpp"


class EmptyTasksIsHidden(unittest.TestCase):
    def test_an_idle_tasks_dock_is_hidden_wherever_it_sits(self):
        self.assertTrue(stray_tasks(editing=False, dialog=False, visible=True))

    def test_a_task_an_edit_or_the_pin_keeps_it(self):
        for key in ("editing", "dialog", "pinned"):
            base = dict(editing=False, dialog=False, visible=True, pinned=False)
            self.assertFalse(stray_tasks(**dict(base, **{key: True})), key)


class TasksBesideStructure(unittest.TestCase):
    def test_reset_layout_puts_tasks_on_the_left(self):
        self.assertEqual(default_dock_area("Tasks"), "left")

    def test_existing_layouts_move_tasks_once(self):
        text = LAYOUT.read_text(encoding="utf-8")
        refresh = text[text.index("def refresh():"):text.index("last = [None]")]
        self.assertIn("place_tasks_beside_structure(window, dock)", refresh)
        self.assertIn("'TasksPlacement'", refresh)
        place = text[text.index("def place_tasks_beside_structure"):text.index("def install")]
        self.assertIn("tabifyDockWidget(structure, dock)", place)


class TitleBarHasNoOverlayToggle(unittest.TestCase):
    def test_a_docked_panel_offers_only_float_and_close(self):
        text = OVERLAY.read_text(encoding="utf-8")
        start = text.index("qobject_cast<QDockWidget*>(parent)", text.index("QWidget* createTitleBar"))
        branch = text[start:text.index("else {", start)]
        self.assertNotIn("_actOverlay", branch)
        self.assertIn("_actFloat", branch)
        self.assertIn("_actClose", branch)


class NoPanelStartsInAnOverlay(unittest.TestCase):
    def test_saved_overlay_widgets_are_not_restored(self):
        text = WIDGETS.read_text(encoding="utf-8")
        restore = text[text.index("void OverlayTabWidget::restore"):text.index("QSize minimumSizeHint")]
        self.assertIn("const std::string widgets;", restore)
        self.assertNotIn('"Tasks,"', restore)

    def test_ctrl_arrows_do_not_toggle_overlays(self):
        text = COMMANDS.read_text(encoding="utf-8")
        for side in ("Left", "Right", "Top", "Bottom"):
            start = text.index('Command("Std_DockOverlayToggle%s")' % side)
            body = text[start:text.index("}", start)]
            self.assertIn('sAccel = "";', body, side)


if __name__ == "__main__":
    unittest.main()
