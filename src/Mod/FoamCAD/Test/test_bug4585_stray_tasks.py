# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4585: after New, an empty Tasks dock stood over the 3D view (its title and buttons; Qt: a visible dock in
NoDockWidgetArea). Nothing hid it: the layout context only hid Tasks when an edit ended. Out of edit and with no
task dialog, an empty Tasks dock outside the dock areas is hidden; a dialog shows it again (Control.showDialog).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui.layout_context import stray_tasks  # noqa: E402

SOURCE = Path(__file__).resolve().parents[1] / "Gui" / "layout_context.py"


class StrayTasks(unittest.TestCase):
    def test_an_empty_tasks_dock_over_the_view_is_hidden(self):
        self.assertTrue(stray_tasks(editing=False, dialog=False, visible=True))

    def test_tasks_in_use_or_placed_by_the_user_stays(self):
        base = dict(editing=False, dialog=False, visible=True, pinned=False)
        for key in ("editing", "dialog", "pinned"):  # BUG-4636: docked or floating no longer keeps it
            self.assertFalse(stray_tasks(**dict(base, **{key: True})), key)
        self.assertFalse(stray_tasks(**dict(base, visible=False)))

    def test_the_layout_context_applies_it(self):
        text = SOURCE.read_text(encoding="utf-8")
        refresh = text[text.index("def refresh():"):text.index("last = [None]")]
        self.assertIn("stray_tasks(", refresh)
        self.assertIn("Control.activeDialog()", refresh)


if __name__ == "__main__":
    unittest.main()
