# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2627 / BUG-2653: Dependency Graph must not wait for Graphviz on the GUI thread.

FoamCAD_DependencyGraph runs Std_DependencyGraph, whose view (src/Gui/GraphvizView.cpp) fed the graph through
unflatten and dot. The b8 code ran both with QProcess::waitForFinished inside GraphvizWorker, called from
GraphvizView::updateSvgItem on the GUI thread: 3.3 s per click in the b8 part-B sweep (box), 4-6.5 s on the pavilion
(BUG-2653). The source now writes the input and lets the processes' finished() signals carry the result, so neither
the worker class nor updateSvgItem may block on a process. GraphvizView::exportGraph (Save / Save As of the graph,
a file the user asked for) still waits and is not checked here.
"""
import re
import unittest
from pathlib import Path

#: src/Mod/FoamCAD/Test -> src/Gui; build/release/Mod/FoamCAD/Test -> <checkout>/src/Gui (the b9 runner uses the build copy)
_HERE = Path(__file__).resolve()
GRAPHVIZ = next((p for p in (_HERE.parents[3] / "Gui" / "GraphvizView.cpp",
                             _HERE.parents[5] / "src" / "Gui" / "GraphvizView.cpp") if p.is_file()),
                _HERE.parents[3] / "Gui" / "GraphvizView.cpp")
BLOCKING = ("waitForFinished", "waitForReadyRead", "waitForBytesWritten")


def block_after(text, start):
    """The text from `start` to the brace that closes the first `{` after it."""
    opening = text.index("{", start)
    depth = 0
    for index in range(opening, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    raise ValueError("unbalanced braces after %d" % start)


def code_only(text):
    """`text` without // and /* */ comments, so a comment naming the old call is not a finding."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


class GraphPathDoesNotWait(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = code_only(GRAPHVIZ.read_text(encoding="utf-8"))

    def blocking_calls(self, body):
        return [name for name in BLOCKING if name in body]

    def test_worker_class_never_waits(self):
        body = block_after(self.source, self.source.index("class GraphvizWorker"))
        self.assertEqual(self.blocking_calls(body), [], "GraphvizWorker blocks on a Graphviz process")

    def test_update_svg_item_never_waits(self):
        body = block_after(self.source, self.source.index("void GraphvizView::updateSvgItem"))
        self.assertEqual(self.blocking_calls(body), [], "updateSvgItem (GUI thread) blocks on a Graphviz process")

    def test_scanner_sees_a_wait(self):
        # the old shape of the worker, to show the check would catch it
        old = code_only("class GraphvizWorker {\n void run() override {\n  dotProc.write(str);\n"
                        "  dotProc.waitForFinished(); // done\n }\n};")
        self.assertEqual(self.blocking_calls(block_after(old, 0)), ["waitForFinished"])
        self.assertEqual(self.blocking_calls(code_only("x(); // waitForFinished\n")), [])


if __name__ == "__main__":
    unittest.main()
