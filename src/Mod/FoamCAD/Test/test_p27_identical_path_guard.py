"""BUG-3745: Save As to a new path warned 'Identical physical path' and listed every unsaved document.

QFileInfo::canonicalFilePath() is empty for an unsaved document and for a file not written yet, so
checkCanonicalPath grouped them all under the empty path. Empty canonical paths are skipped now.
(Source guard: the check is in the core GUI, not reachable from plain CPython.)
"""
import re
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[3] / "Gui" / "Document.cpp"


class IdenticalPathCheck(unittest.TestCase):
    def test_empty_canonical_path_is_skipped(self):
        text = SOURCE.read_text(encoding="utf-8")
        body = re.search(r"static bool checkCanonicalPath\(.*?\n\}", text, re.S).group(0)
        skip = body.find("canonicalFilePath().isEmpty()")
        self.assertNotEqual(skip, -1)
        self.assertLess(skip, body.find("auto& d = paths[info.canonicalFilePath()]"))


if __name__ == "__main__":
    unittest.main()
