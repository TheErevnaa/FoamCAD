# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1483: the pure parts of the worker Save As (Gui/save_driver): path rules, the stock rename and its undo."""
import os
import sys
import types
import unittest

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from Gui import save_driver  # noqa: E402


class SaveAsHelpers(unittest.TestCase):
    def test_label_is_the_file_stem(self):
        self.assertEqual(save_driver.save_as_title(r"D:\models\Wing v2.foamcad"), "Wing v2")

    def test_extension_is_added_once(self):
        self.assertEqual(save_driver.normalise_save_as_path("a/b"), "a/b.foamcad")
        self.assertEqual(save_driver.normalise_save_as_path("a/b.FOAMCAD"), "a/b.FOAMCAD")

    def test_rename_and_restore(self):
        doc = types.SimpleNamespace(FileName="old.foamcad", Label="old")
        old = save_driver.rename_for_save_as(doc, "new.foamcad")
        self.assertEqual((doc.FileName, doc.Label), ("new.foamcad", "new"))
        save_driver.restore_after_failed_save_as(doc, old)
        self.assertEqual((doc.FileName, doc.Label), ("old.foamcad", "old"))


if __name__ == "__main__":
    unittest.main()
