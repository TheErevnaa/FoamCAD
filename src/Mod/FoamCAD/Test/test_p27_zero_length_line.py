"""BUG-3587: a typed line length of 0 was taken back without a word. The Line tool now says why, as Offset does
(source guard: the handler is C++, so the replay is Sketch > Line, click, type 0, Enter)."""
from __future__ import annotations

import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2] / "Sketcher" / "Gui" / "DrawSketchHandlerLine.h"


class ZeroLengthLine(unittest.TestCase):
    def setUp(self):
        if not SOURCE.is_file():
            self.skipTest("the Sketcher source is not here")
        text = SOURCE.read_text(encoding="utf-8")
        start = text.index("void DSHLineControllerBase::doEnforceControlParameters")
        self.body = text[start:text.index("template<>", start)]

    def test_the_refusal_is_said(self):
        self.assertIn("Gui::NotifyUserError", self.body)
        self.assertIn("The length of a line can't be 0.", self.body)

    def test_every_branch_that_takes_the_value_back_says_so(self):
        resets = self.body.count("unsetOnViewParameter(")
        self.assertEqual(resets, 5)  # two in Width and Height, one in Length and Angle, one pair at the end
        self.assertEqual(self.body.count("tellZeroLength();"), resets - 1)


if __name__ == "__main__":
    unittest.main()
