# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3553: `view_capture target=window` and `ui_state screenshot` gave the 3D view as rainbow speckle.

The window grab repaints the GL widget of ``QMdiArea.activeSubWindow()`` from the view's own render, because
``QWidget.grab()`` reads a QOpenGLWidget back as garbage on this stack. ``activeSubWindow()`` is None whenever FoamCAD
is not the active application (an agent or harness drives it from another window), so the garbage was kept. The
current subwindow is set also while FoamCAD is inactive.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import agent_session  # noqa: E402


def _area(active, current):
    return SimpleNamespace(activeSubWindow=lambda: active, currentSubWindow=lambda: current)


class WindowGrabWhileInactive(unittest.TestCase):
    def test_an_inactive_window_still_finds_its_3d_view(self):
        view = object()
        self.assertIs(agent_session.capture_subwindow(_area(None, view)), view)

    def test_the_active_subwindow_wins_when_there_is_one(self):
        active, current = object(), object()
        self.assertIs(agent_session.capture_subwindow(_area(active, current)), active)

    def test_no_mdi_area(self):
        self.assertIsNone(agent_session.capture_subwindow(None))


if __name__ == "__main__":
    unittest.main()
