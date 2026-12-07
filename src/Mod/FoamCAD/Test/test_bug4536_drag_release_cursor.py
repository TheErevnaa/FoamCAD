# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4536, plain CPython: a sketch drag is committed where the cursor is released.

`ViewProviderSketch::mouseButtonPressed` replaced the event's cursor position with the picked point whenever a vertex
was under the cursor. On a drag's release that vertex is normally the dragged point itself, drawn at the last displayed
solve; with the threaded drag solver that frame lags the cursor, so the commit used the drawn position (ERE-3, r34:
moved 81.7 and 65.2 mm instead of 110 in p5_sketch_drag_gui_check; p4536b: a float32 end value 3879.982 with no
moveGeometries command, the worker frame adopted for a release 1 px further on). The drag release now keeps the cursor
position; a press still snaps onto the picked vertex. C++: checked here at the source; the GUI replay is
bug4536_drag_release_gui_check.py.
"""
import re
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
class DragReleaseCursorTests(unittest.TestCase):
    def setUp(self):
        source = (_SKETCHER / "ViewProviderSketch.cpp").read_text(encoding="utf-8")
        self.body = _body(source, "bool ViewProviderSketch::mouseButtonPressed(")

    def test_picked_vertex_override_skips_the_drag_release(self):
        flag = re.search(r"const bool (\w+) = Button == 1 && !pressed && Mode == STATUS_SKETCH_Drag;", self.body)
        self.assertIsNotNone(flag, "no drag-release flag before the picked-point override")
        name = flag.group(1)
        override = self.body.index("pos = pp->getPoint();")
        guard = self.body.rfind("if (pp", 0, override)
        self.assertGreater(guard, flag.start())
        self.assertRegex(self.body[guard:override], r"if \(pp && !%s\)" % name)

    def test_release_still_commits_through_the_snap_handle(self):
        release = self.body.index("case STATUS_SKETCH_Drag: {", self.body.index("snapHandle->compute()"))
        self.assertRegex(self.body[release:release + 300],
                         r"snappedPos = snapHandle->compute\(\);\s*commitDragMove\(snappedPos\.x, snappedPos\.y\);")


if __name__ == "__main__":
    unittest.main()
