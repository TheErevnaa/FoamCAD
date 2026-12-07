# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3693: an assembly opened with a part file moved away names the part and the file it looked for (only a
generic 'errors while loading' box, with no file name, was shown and the part silently vanished). Plain CPython
on a minimal saved document."""
import os
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from _module_stubs import patch_modules  # noqa: E402
from Gui import open_session  # noqa: E402

_XML = ('<?xml version="1.0" encoding="utf-8"?><Document><ObjectData>'
        '<Object name="Shaft"><Properties><Property name="LinkedObject" type="App::PropertyXLink">'
        '<XLink file="parts/M7.foamcad" stamp="" name="Shaft"/></Property></Properties></Object>'
        '</ObjectData></Document>')


class MissingPartNote(unittest.TestCase):
    def _assembly(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "A1.foamcad")
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("Document.xml", _XML)
        return folder, path

    def _warnings(self, path):
        said = []
        stub = types.ModuleType("Gui.statusbar")
        stub.user_warning = said.append
        with patch_modules({"Gui.statusbar": stub}):
            open_session.note_missing_references(None, path)
        return said

    def test_moved_part_is_named_with_its_file(self):
        folder, path = self._assembly()
        said = self._warnings(path)
        self.assertEqual(len(said), 1)
        self.assertIn("Shaft -> " + os.path.join(folder, "parts", "M7.foamcad"), said[0])
        self.assertIn("file not found", said[0])
        self.assertIn("Missing References", said[0])

    def test_present_part_says_nothing(self):
        folder, path = self._assembly()
        os.makedirs(os.path.join(folder, "parts"))
        with zipfile.ZipFile(os.path.join(folder, "parts", "M7.foamcad"), "w") as archive:
            archive.writestr("Document.xml", '<Document><ObjectData><Object name="Shaft"><Properties/></Object>'
                                             '</ObjectData></Document>')
        self.assertEqual(self._warnings(path), [])

    def test_not_a_document_says_nothing(self):
        self.assertEqual(self._warnings(os.path.join(tempfile.mkdtemp(), "part.step")), [])

    def test_registered(self):
        source = Path(open_session.__file__).read_text(encoding="utf-8")
        self.assertIn("note_missing_references]", source)


if __name__ == "__main__":
    unittest.main()
