# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4500 run 3: vertex buffers only where they win, built in slices, and the evidence profile matches the default.

With UseVBO on, SoBrepFaceSet uploaded a shape's whole buffer in its first frame (a 108-172 ms turn for the
457k-triangle plate900 of the G1 gate) and drew every small shape through a buffer too (400 links of 292 triangles:
12 -> 24 ms a frame). Now a shape under kVboMinTriangles keeps immediate mode; a larger one fills its buffer in
slices of the frame's budget (glBufferSubData, resumed next frame) and draws in immediate mode until the buffer is
complete, asking for the next frame itself. The viewer counts frames in SoGLVBOActivatedElement::set. The patch is
core C++; this test pins it in the source. The live proof is the G1 gate, probe 5 B/C and the 2000-body frame.
"""
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
MOD = Path(__file__).resolve().parents[1]
FACESET = SRC / "Mod" / "Part" / "Gui" / "SoBrepFaceSet.cpp"
ELEMENT_H = SRC / "Gui" / "SoFCInteractiveElement.h"
ELEMENT_CPP = SRC / "Gui" / "SoFCInteractiveElement.cpp"


def vbo_render(source):
    start = source.index("bool SoBrepFaceSet::VBO::render(")
    return source[start:source.index("void SoBrepFaceSet::renderShape(", start)]


class AdaptiveVboSourceTests(unittest.TestCase):
    def setUp(self):
        if not FACESET.is_file():
            self.skipTest("core sources are not in this tree")
        self.source = FACESET.read_text(encoding="utf-8")
        self.render = vbo_render(self.source)

    def test_small_shapes_keep_immediate_mode(self):
        self.assertIn("constexpr int kVboMinTriangles = 2048;", self.source)
        self.assertIn("if (num_indices / 4 < kVboMinTriangles) {\n        return false;", self.render)

    def test_the_buffer_is_filled_in_budgeted_slices(self):
        self.assertIn("constexpr double kVboSliceMs = 6.0;", self.source)
        self.assertIn("budget = std::min(kVboMaxSliceMs, std::max(kVboSliceMs, rest - kVboFastFrameMs));", self.source)
        # BUG-2226 (R31): no slice in the frame that builds a new shape's vertex-array runs
        self.assertIn("const double remaining = deferSlice ? 0.0 : frame.budget - frame.spent;", self.render)
        self.assertIn("cc_glglue_glBufferSubData(", self.render)
        self.assertIn("if (vboMs(start, VboClock::now()) >= remaining) {", self.render)
        # the whole buffer is reserved once per build, not uploaded in one call
        self.assertEqual(self.render.count("cc_glglue_glBufferData("), 2)  # BUG-1673: vertices + indices
        self.assertIn("nullptr,\n                    GL_DYNAMIC_DRAW_ARB", self.render)

    def test_an_incomplete_buffer_draws_in_immediate_mode_and_asks_for_the_next_frame(self):
        tail = self.render[self.render.index("if (!done) {"):]
        self.assertIn("SoCacheElement::invalidate(state);", tail)
        self.assertIn("Gui::SoGLWidgetElement::get(state, widget);", tail)
        # run 6t: the next build frame is paced, not chained in the same event-loop pass
        self.assertIn("constexpr int kVboRedrawGapMs = 16;", self.source)
        self.assertIn("QTimer::singleShot(kVboRedrawGapMs, widget, [widget]() { widget->update(); });", tail)
        self.assertNotIn("QTimer::singleShot(0, widget", tail)
        self.assertLess(tail.index("return false;"), tail.index("buf.vboLoaded = true;"))
        self.assertIn("if (PRIVATE(this)->render(", self.source)

    def test_draws_use_the_glue_entry_points(self):
        self.assertNotIn("cc_glglue_getprocaddress", self.render)
        self.assertIn("glDrawElements(GL_TRIANGLES, buf.indexed, GL_UNSIGNED_INT, nullptr);", self.render)  # BUG-1673
        self.assertIn("glColorPointer(4, GL_UNSIGNED_BYTE, sizeof(VboVertex)", self.render)

    def test_a_data_change_restarts_the_build(self):
        action = self.source[self.source.index("Gui::SoUpdateVBOAction::getClassTypeId()"):]
        self.assertIn("v.second.building = false;", action[:400])
        self.assertIn("if (!buf.building || buf.expected != num_indices) {", self.render)

    def test_the_moving_mesh_yields_only_to_a_complete_buffer(self):
        moving = self.source[self.source.index("bool SoBrepFaceSet::renderMoving("):]
        moving = moving[:moving.index("\n}\n")]
        self.assertIn("if (vbo && PRIVATE(this)->ready(action->getCacheContext(), this->coordIndex.getNum())) {",
                      moving)
        self.assertIsNone(re.search(r"if \(vbo\) \{\s*return false;", moving))

    def test_the_viewer_counts_frames(self):
        self.assertIn("static unsigned long long frame();", ELEMENT_H.read_text(encoding="utf-8"))
        element = ELEMENT_CPP.read_text(encoding="utf-8")
        setter = element[element.index("void SoGLVBOActivatedElement::set("):]
        self.assertIn("++frames;  // BUG-4500", setter[:400])


class EvidenceProfileTests(unittest.TestCase):
    def test_the_evidence_profile_holds_the_default(self):
        from foamcad.support import defaults
        value = [s.value for s in defaults.DEFAULTS if s.name == "UseVBO"]
        self.assertEqual(value, [True])
        cfg = (MOD / "Distribution" / "gui_profile" / "user.cfg").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r'<FCBool Name="UseVBO" Value="(\d)"/>', cfg), ["1"])


if __name__ == "__main__":
    unittest.main()
