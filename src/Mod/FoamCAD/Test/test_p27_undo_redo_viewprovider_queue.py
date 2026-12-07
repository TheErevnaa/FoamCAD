# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3980 / BUG-3923: Ctrl+Z, Ctrl+Y, Ctrl+Z raised 'Exception: Access violation'.

Every BUG-3980 log line (FoamCAD.log, build e6aba94bbe) has the same stack:
Command::invoke -> View3DInventor::onMsg -> Gui::Document::redo+0xaf ->
Gui::Document::handleChildren3D+0x50, a virtual call on a freed view provider.
Gui::Document::slotNewObject queues the view provider of every object created while
_isTransacting is set, which covers undo as well as redo, but only redo drained the
queue. A view provider queued by an undo outlived its object and the next redo used it.
The C++ cannot run in CPython, so this guards the source of the fix.
"""
import re
import unittest
from pathlib import Path

DOC = Path(__file__).resolve().parents[3] / "Gui" / "Document.cpp"


def body(text, signature):
    start = text.index(signature)
    open_at = text.index("{", start)
    depth = 0
    for i in range(open_at, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[open_at:i + 1]
    raise AssertionError("unbalanced " + signature)


class UndoRedoViewProviderQueue(unittest.TestCase):
    def setUp(self):
        self.text = DOC.read_text(encoding="utf-8")

    def test_undo_drains_the_queue(self):
        undo = body(self.text, "void Document::undo(int iSteps)")
        self.assertIn("_redoViewProviders.clear()", undo)

    def test_redo_still_drains_the_queue(self):
        redo = body(self.text, "void Document::redo(int iSteps)")
        self.assertIn("_redoViewProviders.clear()", redo)

    def test_deleted_object_leaves_the_queue(self):
        deleted = body(self.text, "void Document::slotDeletedObject(const App::DocumentObject& Obj)")
        self.assertTrue(re.search(r"_redoViewProviders\.remove\(", deleted))


if __name__ == "__main__":
    unittest.main()
