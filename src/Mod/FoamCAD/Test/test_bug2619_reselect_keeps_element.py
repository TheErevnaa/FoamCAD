# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2619: a plain click on the face that is already selected keeps the face selected.

Stock FreeCAD's SoFCUnifiedSelection ascends one level when the clicked element is already selected, so a
second click on an open tool's target face (Big.Face1) selected the whole body Big, and the click after that
put Face1 back. FoamCAD keeps an element selection (also one in a nested path, Pad.Face1); a selected object
(a path ending in '.') still ascends, and the whole body is the triple click (gestures.select_whole_body).
The patch is core C++; this test pins it in the source, the live proof is the BUG-2619 row of
surface_thicken_gui_check.py.
"""
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
UNIFIED = SRC / "Gui" / "Selection" / "SoFCUnifiedSelection.cpp"


class ReselectKeepsElementTests(unittest.TestCase):
    def setUp(self):
        if not UNIFIED.is_file():
            self.skipTest("core sources are not in this tree")
        self.source = UNIFIED.read_text(encoding="utf-8")

    def test_an_element_selection_does_not_ascend(self):
        self.assertIn("FoamCAD core patch (BUG-2619)", self.source)
        self.assertRegex(self.source, r"const bool elementSelected = selectedLength != 0 && "
                                      r"subSelected\[selectedLength - 1\] != '\.';")
        self.assertRegex(self.source, r"if \(!elementSelected && \(nextsub\.length\(\) \|\| \*subSelected != 0\)\) \{"
                                      r"\s*\n\s*hasNext = true;")

    def test_the_stock_unconditional_ascent_is_gone(self):
        self.assertIsNone(re.search(r"^\s*if \(nextsub\.length\(\) \|\| \*subSelected != 0\) \{", self.source,
                                    re.MULTILINE))


if __name__ == "__main__":
    unittest.main()
