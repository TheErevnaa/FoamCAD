# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4499: a PropertyString's own archive file (BUG-4487, 1 MiB or more) was read in one file slice. It is now a
plain file of the stepped session, which inflates it in chunks over the slices (BUG-4498); only the copy into the
property is one slice. No SteppedRestoreFile is registered for it, so Document::registerSteppedRestoreFile needs no
unregister path: its map keeps only the Gui document's adapter, which lives as long as the document.

Test/p27s11j_large_string_check.py times it (FoamCADCmd: no slice over 50 ms for a 37 MB string). Plain CPython;
skipped where the C++ sources are not next to the module (build tree)."""
import pathlib
import unittest

SRC = pathlib.Path(__file__).resolve().parents[3]


def text(relative):
    path = SRC / relative
    if not path.is_file():
        raise unittest.SkipTest("C++ source not found at %s (build tree)" % path)
    return path.read_text(encoding="utf-8")


class LargeStringChunks(unittest.TestCase):
    def test_the_string_file_is_a_plain_file_of_the_session(self):
        standard = text("App/PropertyStandard.cpp")
        self.assertIn("reader.addFile(file.c_str(), this);", standard)
        self.assertNotIn("registerSteppedRestoreFile", standard)
        self.assertIn("else if (readFileChunks(s, timeUp)) {", text("App/RestoreSession.cpp"))

    def test_only_the_gui_document_registers_a_stepped_file(self):
        callers = [p for p in (SRC / "App").rglob("*.cpp") if "registerSteppedRestoreFile(" in p.read_text(
            encoding="utf-8", errors="replace") and p.name != "RestoreSession.cpp"]
        self.assertEqual(callers, [])
        self.assertIn("registerSteppedRestoreFile(this, d->restoreAdapter.get())", text("Gui/Document.cpp"))

    def test_the_check_has_the_slice_budget(self):
        self.assertIn('check("BUG-4499: no stepped slice over 50 ms", longest < 50.0',
                      text("Mod/FoamCAD/Test/p27s11j_large_string_check.py"))


if __name__ == "__main__":
    unittest.main()
