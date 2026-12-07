# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4558: a sliced vertex-buffer build gets real frames again, so a new large shape stops costing every frame.

BUG-4500 builds a large shape's buffer in 6 ms slices, one per frame; an unfinished slice frame asks for the next
frame with a repaint 16 ms later. BUG-1673's PartialRedraw keeps a full frame and answers a repaint that follows no
scene change by copying that frame back without drawing the scene. So the slice frame's repaint drew nothing, and the
build went on only when something else changed the scene. In async_display G1c (lane K run 16, probes qn_async_b-e on
ERE-3) the earlier plates were never finished: each drew in immediate mode (about 3 ms a frame) and one carried a 6 ms
slice in every frame, so the scene grew 11 -> 16 -> 20 ms and the first frame of the third plate reached 52.5 ms
(view.redraw() and viewport.update() gave 0 render passes). Now a face set that leaves its buffer unfinished marks the
frame (SoGLVBOActivatedElement::markIncomplete) and PartialRedraw does not keep such a frame, so the repaint draws
the scene and the next slice runs. The patch is core C++; this test pins it in the source. The live proof is G1c.
"""
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
FACESET = SRC / "Mod" / "Part" / "Gui" / "SoBrepFaceSet.cpp"
ELEMENT_H = SRC / "Gui" / "SoFCInteractiveElement.h"
ELEMENT_CPP = SRC / "Gui" / "SoFCInteractiveElement.cpp"
VIEWER = SRC / "Gui" / "View3DInventorViewer.cpp"


class VboBuildFullFrameTests(unittest.TestCase):
    def setUp(self):
        if not FACESET.is_file() or not VIEWER.is_file():
            self.skipTest("core sources are not in this tree")

    def test_the_element_marks_an_unfinished_frame(self):
        header = ELEMENT_H.read_text(encoding="utf-8")
        self.assertIn("static void markIncomplete();", header)
        self.assertIn("static bool incomplete();", header)
        source = ELEMENT_CPP.read_text(encoding="utf-8")
        mark = source[source.index("void SoGLVBOActivatedElement::markIncomplete()"):]
        self.assertIn("incompleteAt = frames;", mark[:200])
        test = source[source.index("bool SoGLVBOActivatedElement::incomplete()"):]
        self.assertIn("return incompleteAt == frames;", test[:200])

    def test_an_unfinished_build_marks_the_frame_before_asking_for_the_next(self):
        source = FACESET.read_text(encoding="utf-8")
        render = source[source.index("bool SoBrepFaceSet::VBO::render("):source.index("void SoBrepFaceSet::renderShape(")]
        tail = render[render.index("if (!done) {"):]
        tail = tail[:tail.index("return false;")]
        self.assertIn("Gui::SoGLVBOActivatedElement::markIncomplete();", tail)
        self.assertLess(tail.index("markIncomplete();"), tail.index("widget->update();"))

    def test_the_viewer_does_not_keep_an_unfinished_frame(self):
        viewer = VIEWER.read_text(encoding="utf-8")
        end = viewer[viewer.index("    void endFull(const Key& now)"):]
        end = end[:end.index("\n    }\n")]
        check = end.index("else if (Gui::SoGLVBOActivatedElement::incomplete()) {")
        keep = end.index("usable = savedBeforeDelayed ? savedOk : blit(false);")
        self.assertLess(check, keep)
        self.assertIn("usable = false;", end[:check])


if __name__ == "__main__":
    unittest.main()
