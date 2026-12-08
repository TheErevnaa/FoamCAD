# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4643: the Model workflow dialog's "Active Session" line was #444 text, unreadable on the Dark theme.

It now takes the theme's own text colour. Source guard, plain CPython.
"""

import unittest
from pathlib import Path

PANEL = (Path(__file__).resolve().parents[1] / "Gui" / "workflow_panel.py").read_text(encoding="utf-8")


class WorkflowSessionReadable(unittest.TestCase):
    def test_session_line_has_no_fixed_text_colour(self):
        line = next(l for l in PANEL.splitlines() if "session_bar.setStyleSheet(" in l)
        self.assertNotIn("color", line)


if __name__ == "__main__":
    unittest.main()
