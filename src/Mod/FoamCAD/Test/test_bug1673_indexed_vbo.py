# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1673 (exact select): SoBrepFaceSet's vertex buffer is indexed.

The BUG-4500 buffer held one vertex per triangle corner and drew with glDrawArrays: the 2000-body exact assembly
(26.6 M triangles) read about 80 M vertices (2.2 GB) a frame, a 44-48 ms render pass and a 90-100 ms repaint that
lands inside the click (lane-K probe 18). Corners with the same bytes now share one vertex (a hash map during the
build only), the indices go to the second buffer and the draw is glDrawElements. The patch is core C++; this test
pins it in the source. The live proof is probe 18's frame split, probe 5 A (look) and the w3 scale select rows.
"""
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
FACESET = SRC / "Mod" / "Part" / "Gui" / "SoBrepFaceSet.cpp"


class IndexedVboSourceTests(unittest.TestCase):
    def setUp(self):
        if not FACESET.is_file():
            self.skipTest("core sources are not in this tree")
        self.source = FACESET.read_text(encoding="utf-8")
        start = self.source.index("bool SoBrepFaceSet::VBO::render(")
        self.render = self.source[start:self.source.index("void SoBrepFaceSet::renderShape(", start)]

    def test_corners_are_deduplicated_during_the_build(self):
        self.assertIn("std::unordered_map<VboVertex, uint32_t, VboVertexHash, VboVertexEq> seen;", self.source)
        self.assertIn("buf.seen.try_emplace(v, at);", self.render)
        self.assertIn("ichunk.push_back(hit.first->second);", self.render)
        self.assertIn("releaseCornerMap(buf.seen);  // the corner map is only needed while building", self.render)  # freed once complete (BUG-2226)

    def test_indices_go_to_the_element_buffer_and_draw_indexed(self):
        self.assertIn("GL_ELEMENT_ARRAY_BUFFER_ARB, buf.myvbo[1]", self.render)
        self.assertIn("sizeof(uint32_t) * buf.indexed", self.render)
        self.assertIn("glDrawElements(GL_TRIANGLES, buf.indexed, GL_UNSIGNED_INT, nullptr);", self.render)
        self.assertNotIn("glDrawArrays(GL_TRIANGLES, 0, buf.written);", self.render)


class RayPickRejectSourceTests(unittest.TestCase):
    """BUG-1673 (exact select): a pick ray that misses every triangle of a face set, with a margin, skips Coin's
    generatePrimitives pass. Probe 19 (run 7): 768 grid picks on each 2000-body fixture give the same object and
    subname as before; hit-pick p95 18.0 -> 9.6 ms on the exact fixture."""

    def setUp(self):
        if not FACESET.is_file():
            self.skipTest("core sources are not in this tree")
        source = FACESET.read_text(encoding="utf-8")
        start = source.index("void SoBrepFaceSet::rayPick(SoRayPickAction* action)")
        self.body = source[start:source.index(chr(10) + "}" + chr(10), start)]
        self.header = FACESET.with_suffix(".h").read_text(encoding="utf-8")

    def test_declared_and_falls_back_to_coin(self):
        self.assertIn("void rayPick(SoRayPickAction* action) override;", self.header)
        self.assertIn("if (!this->shouldRayPick(action))", self.body)
        self.assertIn("this->computeObjectSpaceRay(action);", self.body)
        # every case it does not reject (a candidate, another layout, vertexProperty, 2D/4D) is Coin's own pick
        self.assertGreaterEqual(self.body.count("inherited::rayPick(action);"), 3)
        self.assertIn("ptr[at + 3] >= 0", self.body)  # not "v1 v2 v3 -1": Coin

    def test_reject_is_conservative(self):
        self.assertIn("const float slack = 1e-3f;", self.body)
        self.assertIn("u < -slack || u > 1.0f + slack", self.body)
        self.assertIn("v < -slack || u + v > 1.0f + slack", self.body)


if __name__ == "__main__":
    unittest.main()
