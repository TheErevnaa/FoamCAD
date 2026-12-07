# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4535, plain CPython: the threaded sketch drag shows each worker answer in the next frame, not one frame later.

`ViewProviderSketch::doDragStep` posted the target to the worker and set the cursor text at once. That scene edit
started a render of the old geometry. The GUI thread then sat about 9.4 ms in the present (ERE-3, r34). The worker's
answer arrived meanwhile and was drawn about 1.4 ms after the swap: p4535e saw a scene edit after the swap in 109 of
142 pump cycles threaded, and none inline. So the answer reached the screen one frame late. Move-to-frame latency
was the same as inline (7.3 vs 7.9 ms); the check's frame gap p95 was 31-32 ms against inline 19-20.
The threaded path now keeps the text and sets it in `onDragSolveResult`, with the frame it belongs to. C++: checked
here at the source; the lead replays p5_sketch_drag_gui_check on a build.
"""
import unittest
from pathlib import Path

_SKETCHER = Path(__file__).resolve().parents[2] / "Sketcher" / "Gui"


def _body(source, signature):
    at = source.index(signature)
    open_at = source.index("{", at)
    depth = 0
    for index in range(open_at, len(source)):
        depth += {"{": 1, "}": -1}.get(source[index], 0)
        if depth == 0:
            return source[open_at:index + 1]
    raise AssertionError(f"unbalanced body after {signature!r}")


@unittest.skipUnless(_SKETCHER.is_dir(), "the Sketcher sources are not beside FoamCAD")
class DragTextWithFrameTests(unittest.TestCase):
    def setUp(self):
        self.source = (_SKETCHER / "ViewProviderSketch.cpp").read_text(encoding="utf-8")

    def test_threaded_step_makes_no_scene_edit(self):
        body = _body(self.source, "void ViewProviderSketch::doDragStep(")
        start = body.index("if (dragSolve && dragSolve->ready) {")
        branch = body[start:body.index("return;", start)]
        self.assertIn("solver->post(vec)", branch)
        self.assertNotIn("setPositionText", branch)
        self.assertNotIn("draw(", branch)
        self.assertIn("dragSolve->haveText = true;", branch)

    def test_text_is_set_with_the_worker_frame(self):
        body = _body(self.source, "void ViewProviderSketch::onDragSolveResult(")
        text = body.index("setPositionText(dragSolve->textPos);")
        self.assertLess(body.index("applyDragParameters(result->params)"), text)
        self.assertLess(text, body.index("draw(true, false);"))


if __name__ == "__main__":
    unittest.main()
