# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 D-B092-4: the FoamCAD preferences page is split by headings, each naming a row that is on the page."""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})
if "FoamApp" not in sys.modules:
    _app = types.ModuleType("FoamApp")
    _app.Console = SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None)
    _STUBS.stubs["FoamApp"] = _app
if "FoamGui" not in sys.modules:
    _STUBS.stubs["FoamGui"] = types.ModuleType("FoamGui")
with _STUBS:
    from Gui import preferences_page as page  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class HeadingsTest(unittest.TestCase):
    def test_every_heading_names_a_row_and_the_first_row_has_one(self):
        keys = [row[1] for row in page.SETTINGS + page._pb_settings()]
        self.assertTrue(set(page._HEADINGS) <= set(keys), set(page._HEADINGS) - set(keys))
        self.assertIn(keys[0], page._HEADINGS)
        self.assertEqual(len(set(page._HEADINGS.values())), len(page._HEADINGS))

    def test_no_long_run_without_a_heading(self):
        keys = [row[1] for row in page.SETTINGS + page._pb_settings()]
        run = longest = 0
        for key in keys:
            run = 1 if key in page._HEADINGS else run + 1
            longest = max(longest, run)
        self.assertLessEqual(longest, 18)


if __name__ == "__main__":
    unittest.main()
