# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3277: a Sketcher trim release the handler saw no press for must trim nothing.

The trim drag (PLAN-021 A3-12) trims on press and moves inside one 'Trim edges' step and ends it on release. A
release that reached the handler without its press (the press went to the handler it replaced, or a second release)
ran ``executeCommands`` again and opened a second 'Trim edge' step, so two Undos no longer restored the sketch. The
live side is ``Test/sketch_trim_drag_gui_check.py``; this reads the source, so it runs without a build.
"""
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
HANDLER = SRC / "Mod" / "Sketcher" / "Gui" / "DrawSketchHandlerTrimming.h"


@unittest.skipUnless(HANDLER.is_file(), "the Sketcher sources are not beside this tree (build copy)")
class TrimRelease(unittest.TestCase):
    def test_release_without_press_returns_before_trimming(self):
        text = HANDLER.read_text(encoding="utf-8")
        start = text.index("bool releaseButton(Base::Vector2d onSketchPos) override")
        body = text[start:text.index("mousePressed = false;", start)]
        guard = re.search(r"if \(!mousePressed\) \{\s*return true;\s*\}", body)
        self.assertIsNotNone(guard, "releaseButton has no 'no press seen' guard")
        self.assertLess(guard.start(), body.index("executeCommands(onSketchPos)"))

    def test_press_still_arms_the_release(self):
        text = HANDLER.read_text(encoding="utf-8")
        start = text.index("bool pressButton(")
        self.assertIn("mousePressed = true;", text[start:text.index("bool releaseButton(", start)])


if __name__ == "__main__":
    unittest.main()
