# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4099 / BUG-4100: the main-window style sheet is built once and never reset from a stale copy.

BUG-4099: ``accessibility.apply`` kept the window sheet of its first call and set it back on every later call, so a
Preferences OK dropped the check-box contrast block that ``dock_style`` added after that first call.
BUG-4100: each window ``setStyleSheet`` repolishes the whole widget tree; start-up added the check-box block after
the docks were built, and every Preferences OK set an unchanged sheet again.
The live proof is ``Test/p27_aj_stylesheet_once_gui_check.py``.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE / "Gui"))

import accessibility as ax  # noqa: E402
import dock_style  # noqa: E402


class WindowSheet(unittest.TestCase):
    def setUp(self):
        self.contrast = dock_style.merged_qss("")

    def test_high_contrast_keeps_every_other_block(self):
        sheet = ax.window_sheet(self.contrast, "high-contrast")
        self.assertIn(self.contrast, sheet)
        self.assertIn(ax._HIGH_CONTRAST_QSS, sheet)

    def test_back_to_default_restores_the_sheet_exactly(self):
        for mode in ("default", "colour-blind"):
            self.assertEqual(ax.window_sheet(ax.window_sheet(self.contrast, "high-contrast"), mode), self.contrast)

    def test_a_block_added_after_high_contrast_survives(self):
        # the old order: high contrast first, then dock_style's block
        sheet = dock_style.merged_qss(ax.window_sheet("", "high-contrast"))
        self.assertEqual(ax.window_sheet(sheet, "default").strip(), self.contrast.strip())
        self.assertEqual(ax.window_sheet(sheet, "high-contrast"), sheet)

    def test_unchanged_mode_leaves_the_text_alone(self):
        self.assertEqual(ax.window_sheet(self.contrast, "default"), self.contrast)
        self.assertEqual(ax.window_sheet("", "default"), "")
        once = ax.window_sheet(self.contrast, "high-contrast")
        self.assertEqual(ax.window_sheet(once, "high-contrast"), once)


class Sources(unittest.TestCase):
    def test_apply_keeps_no_stale_sheet_and_skips_unchanged_sets(self):
        source = (_MODULE / "Gui" / "accessibility.py").read_text(encoding="utf-8")
        self.assertNotIn('_KEPT["sheet"]', source)
        self.assertIn("if wanted != window.styleSheet():", source)
        self.assertIn("if dock is not None and dock.styleSheet() != shade:", source)

    def test_contrast_block_is_installed_before_the_docks(self):
        source = (_MODULE / "InitGui.py").read_text(encoding="utf-8")
        contrast = source.index('("checkbox contrast", "Gui.dock_style", "install_checkbox_contrast")')
        self.assertLess(contrast, source.index('("ribbon", "Gui.ribbon", "install_ribbon")'))


if __name__ == "__main__":
    unittest.main()
