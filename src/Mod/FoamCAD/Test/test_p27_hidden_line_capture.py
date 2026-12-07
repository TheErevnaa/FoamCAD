"""BUG-3644: a captured image in Hidden Line was plain shaded (0 pixels differ from Shaded).

The live view draws Hidden Line through SoRenderManager::HIDDEN_LINE; the capture renders through
View3DInventorViewer::renderToFramebuffer (the FramebufferObject save method FoamCAD forces), with a
render action of its own that never used that mode. renderToFramebuffer now runs Coin's two passes
for Hidden Line: depth only with a polygon offset, then lines in base colour.
(Source guard: the render path is in the core GUI, not reachable from plain CPython.)
"""
import re
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[3] / "Gui" / "View3DInventorViewer.cpp"


class HiddenLineCapture(unittest.TestCase):
    def setUp(self):
        text = SOURCE.read_text(encoding="utf-8")
        self.body = re.search(r"void View3DInventorViewer::renderToFramebuffer\(.*?\n\}", text, re.S).group(0)

    def test_hidden_line_runs_depth_then_line_pass(self):
        body = self.body
        branch = body.find('overrideMode == "Hidden Line"')
        self.assertNotEqual(branch, -1)
        mask_off = body.find("glColorMask(GL_FALSE", branch)
        lines = body.find("SoDrawStyleElement::LINES", branch)
        scene = body.rfind("gl.apply(this->getSoRenderManager()->getSceneGraph());")
        self.assertTrue(-1 < mask_off < body.find("glColorMask(GL_TRUE", branch) < lines < scene)
        self.assertIn("setDrawStyleOverride(state, nullptr, true)", body)

    def test_overrides_end_before_the_foreground(self):
        self.assertLess(self.body.find("->pop()"), self.body.find("gl.apply(this->foregroundroot)"))


if __name__ == "__main__":
    unittest.main()
