"""BUG-3744: an unedited file reopened through the stepped open is not flagged modified. Core C++ (SteppedOpen.cpp),
so this is a source guard; the behaviour needs a build and a GUI replay (plain CPython)."""

import os
import re
import unittest

_SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "Gui", "SteppedOpen.cpp"))


class ReopenUnmodified(unittest.TestCase):
    def setUp(self):
        with open(_SRC, encoding="utf-8") as handle:
            source = handle.read()
        self.finish = source[source.index("void finish("):source.index("void poll(")]

    def test_flag_reset_unless_a_migration_recompute_or_an_edit(self):
        body = self.finish
        migrate = body.index("RecomputeOnRestore")
        recompute = body.index("checkForRecomputes()")
        reset = body.index("setModified(doc->testStatus(App::Document::LinkStampChanged))")
        self.assertLess(migrate, recompute)   # read before checkForRecomputes clears it
        self.assertLess(recompute, reset)
        self.assertRegex(body, r"!migrate\s*&&\s*doc->getAvailableUndos\(\)\s*==\s*0")

    def test_drop_still_marks_clean(self):
        self.assertTrue(re.search(r"if \(gui && markClean\)\s*\{\s*gui->setModified\(false\);", self.finish))


if __name__ == "__main__":
    unittest.main()
