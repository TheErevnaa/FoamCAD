# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3157: the Start page does not re-read the recent-files list while it is behind a document.

Native samples of the GUI thread after a pavilion drop-open: the open ends, ``appendRecentFile`` signals
``recentFilesListModified`` and the Start page's ``RecentFilesModel::loadRecentFiles`` opened every recent file
to parse its Document.xml (``ProjectFile::loadDocument``): a 2 s turn (worker_save's "event-loop gap during the
open", up to 6.3 s). The page now marks the list stale and reads it when its window is activated again. This
test reads the core sources (the live side is Test/worker_save_gui_check.py).
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

START = Path(__file__).resolve().parents[2] / "Start" / "Gui" / "StartView.cpp"


@unittest.skipUnless(START.is_file(), "the core sources are not beside this tree (build copy)")
class RecentFilesDeferredTests(unittest.TestCase):
    def setUp(self):
        self.text = START.read_text(encoding="utf-8")

    def test_a_change_behind_a_document_only_marks_the_list(self):
        body = self.text[self.text.index("auto updateFun"):]
        body = body[:body.index("connect(recentFiles")]
        self.assertRegex(body, r"if \(!isActiveSubWindow\(\)\) \{\s*_recentFilesStale = true;\s*return;\s*\}")
        self.assertLess(body.index("isActiveSubWindow"), body.index("configureRecentFilesListWidget"))

    def test_activation_reads_a_stale_list(self):
        body = self.text[self.text.index("void StartView::onMdiSubWindowActivated"):]
        body = body[:body.index("\n}\n".replace("\n", "\r\n") if "\r\n" in body else "\n}\n")]
        self.assertTrue(re.search(r"if \(isOurWindow && _recentFilesStale", body))
        self.assertIn("configureRecentFilesListWidget(_recentFilesListWidget", body)


if __name__ == "__main__":
    unittest.main()
