"""BUG-3677/BUG-3834: after an open, a note says the undo history starts there (it is not saved in the file)."""

import os
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from _module_stubs import patch_modules  # noqa: E402
from Gui import open_session  # noqa: E402


class OpenUndoNote(unittest.TestCase):
    def test_note_names_the_document(self):
        said = []
        stub = types.ModuleType("Gui.statusbar")
        stub.user_message = said.append
        with patch_modules({"Gui.statusbar": stub}):
            open_session.note_undo_starts(types.SimpleNamespace(Label="saveas1", Name="saveas1"), "x")
        self.assertEqual(len(said), 1)
        self.assertIn("saveas1", said[0])
        self.assertIn("Undo history starts here", said[0])

    def test_registered_after_every_stepped_open(self):
        source = Path(open_session.__file__).read_text(encoding="utf-8")
        self.assertIn("AFTER_OPEN: list = [note_undo_starts, ", source)


if __name__ == "__main__":
    unittest.main()
