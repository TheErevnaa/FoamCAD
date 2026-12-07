# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2221: the stepped open hands large .brp entries to the native prefetch, largest first. Plain CPython."""
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


class PrefetchTests(unittest.TestCase):
    def test_large_brp_entries_only_largest_first(self):
        from Gui import open_session
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "m.FCStd")
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("Document.xml", "x" * 5000)
                z.writestr("PartShape.brp", b"a" * 3000)
                z.writestr("PartShape1.brp", b"b" * 9000)
                z.writestr("Small.brp", b"c" * 10)
                z.writestr("Shape.bin", b"d" * 9999)
            got = []
            thread = open_session.start_shape_prefetch(path, got.append, min_bytes=1000)
            thread.join(10)
            self.assertEqual([len(b) for b in got], [9000, 3000])

    def test_off_switch(self):
        from Gui import open_session
        os.environ["FOAMCAD_PREFETCH_BREP"] = "0"
        try:
            self.assertIsNone(open_session.start_shape_prefetch("x", lambda b: None))
        finally:
            del os.environ["FOAMCAD_PREFETCH_BREP"]


if __name__ == "__main__":
    unittest.main()
