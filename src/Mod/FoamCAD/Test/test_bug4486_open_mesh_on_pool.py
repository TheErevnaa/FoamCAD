# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4486: restoring GuiDocument.xml in a stepped open meshed each visible shape on the GUI thread
(PropertyBool::Restore(Visibility) -> ViewProviderPartExt::onChanged -> updateVisual -> buildDisplayMesh, ERE-3
native samples r29 part2 / lane J s1), one open slice per view provider. While the document is half open every
shape now goes to the display mesh pool (requestDisplayMesh); the same mesh is drawn in DisplayApplyQueue slices.

The C++ needs a build and a GUI replay; this checks the source keeps the rule. Plain CPython; skipped where the
C++ sources are not next to the module (build tree)."""
import pathlib
import re
import unittest

SRC = pathlib.Path(__file__).resolve().parents[3]
VP = SRC / "Mod" / "Part" / "Gui" / "ViewProviderExt.cpp"


def text(path):
    if not path.is_file():
        raise unittest.SkipTest("C++ source not found at %s (build tree)" % path)
    return path.read_text(encoding="utf-8")


def body(source, signature):
    start = source.index(signature)
    end = re.compile(r"\n}\n").search(source, start)
    return source[start:end.end()]


class SteppedOpenMeshesOnThePool(unittest.TestCase):
    def test_half_open_document_sends_every_shape_to_the_pool(self):
        update = body(text(VP), "void ViewProviderPartExt::updateVisual()")
        stepped = update.index("isRestoringStepped()")
        # inside the background-meshing branch (a 0 threshold keeps stock synchronous meshing) ...
        self.assertLess(update.index("if (threshold > 0) {"), stepped)
        # ... before the face-count and node-estimate tests, and straight to the pool
        self.assertLess(stepped, update.index("TopExp::MapShapes(shape, TopAbs_FACE, faceMap)"))
        self.assertIn("requestDisplayMesh(shape);\n            return;", update[stepped:stepped + 200])
        # the synchronous mesh stays below, for documents that are not being opened
        self.assertLess(stepped, update.index("setupCoinGeometry("))


if __name__ == "__main__":
    unittest.main()
