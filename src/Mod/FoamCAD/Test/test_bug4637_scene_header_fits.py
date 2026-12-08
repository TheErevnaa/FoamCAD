# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4637: Scene Settings' header was one row of four buttons and two chips side by side.

Its minimum width was wider than the Options panel, so the panel scrolled sideways, 'Sun' and 'Shadow casters'
were cut off and the Edit buttons stretched with their text off to the right. The chips now stack and wrap, the
buttons go two to a row. Plain CPython (source and data checks).
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Gui.scene_fx import panels  # noqa: E402

SOURCE = ROOT / "Gui" / "scene_fx" / "panels.py"


class SceneHeaderFits(unittest.TestCase):
    def header(self):
        text = SOURCE.read_text(encoding="utf-8")
        return text[text.index("def _scene_header"):text.index("def refresh():", text.index("def _scene_header"))]

    def test_buttons_two_to_a_row(self):
        self.assertEqual(panels.ACTION_COLUMNS, 2)
        self.assertEqual(len(panels.SCENE_ACTIONS) % panels.ACTION_COLUMNS, 0)
        header = self.header()
        self.assertIn("QGridLayout()", header)
        self.assertIn("divmod(index, ACTION_COLUMNS)", header)
        self.assertNotIn("QHBoxLayout()", header)

    def test_chips_stack_and_wrap(self):
        header = self.header()
        self.assertIn("setWordWrap(True)", header)
        self.assertIn("column.addWidget(label)", header)


if __name__ == "__main__":
    unittest.main()
