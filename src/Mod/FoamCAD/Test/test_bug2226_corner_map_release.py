# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2226 (merge 31 regression): the indexed vertex buffer's corner map (one node per distinct vertex, about 500,000
for plate900) was grown by rehashing inside a 6 ms build slice and freed in the frame that finished the build: GUI
turns of 54-130 ms in the plate900 G1c gate. It is now reserved for the shape's vertex count when a build starts, and a
big map is freed on a short-lived thread."""
import unittest
from pathlib import Path

_SRC = Path(__file__).resolve().parents[2] / "Part" / "Gui" / "SoBrepFaceSet.cpp"


class CornerMapReleaseTests(unittest.TestCase):
    def setUp(self):
        self.text = _SRC.read_text(encoding="utf-8")

    def test_a_big_map_is_freed_off_the_gui_thread(self):
        helper = self.text[self.text.index("void releaseCornerMap(Map& map)"):self.text.index("using VboClock")]
        self.assertIn("constexpr std::size_t kVboMapFreeInline = 20000;", self.text)
        self.assertIn("if (map.size() < kVboMapFreeInline) {", helper)
        self.assertIn("std::thread([doomed = std::move(map)]() mutable { Map().swap(doomed); }).detach();", helper)

    def test_the_build_reserves_and_releases_through_the_helper(self):
        build = self.text[self.text.index("bool SoBrepFaceSet::VBO::render("):self.text.index("void SoBrepFaceSet::renderShape(")]
        start = build.index("releaseCornerMap(buf.seen);")
        self.assertLess(start, build.index("buf.seen.reserve(static_cast<std::size_t>(std::max(numverts, 0)));"))
        self.assertEqual(build.count("releaseCornerMap(buf.seen);"), 2)
        self.assertNotIn("buf.seen.clear();", build)
        self.assertNotIn("decltype(buf.seen)().swap(buf.seen);", build)


if __name__ == "__main__":
    unittest.main()
