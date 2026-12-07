# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3855: Sketch > Mirror (stock Sketcher_Symmetry) left the copy free (4 DOF): "Create symmetry constraints" was
off. It is on by default now, as CAD.SKETCH.MIRROR ties its copies, and the boxes show the tool's state after every
reset (source guard: the handler is Sketcher C++, not reachable from plain CPython)."""
import re
import unittest
from pathlib import Path

_SOURCE = Path(__file__).resolve().parents[2] / "Sketcher" / "Gui" / "DrawSketchHandlerSymmetry.h"


class MirrorTiesByDefault(unittest.TestCase):
    def setUp(self):
        self.text = _SOURCE.read_text(encoding="utf-8")

    def test_default_is_tied(self):
        self.assertRegex(self.text, r",\s*createSymConstraints\(true\)")

    def test_boxes_follow_the_handler_on_every_reset(self):
        body = self.text.split("void DSHSymmetryController::configureToolWidget()", 1)[1].split("\ntemplate<>", 1)[0]
        tail = body.split("if (!init)", 1)[1]
        self.assertTrue(re.search(r"setCheckboxChecked\(WCheckbox::SecondBox,\s*handler->createSymConstraints\)", tail))
        self.assertTrue(re.search(r"setCheckboxChecked\(WCheckbox::FirstBox,\s*handler->deleteOriginal\)", tail))


if __name__ == "__main__":
    unittest.main()
