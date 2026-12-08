# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4599: Help > Check for Updates compares the feed with the product version, not foamcad.__version__.

The 1.1.0 release passed the Python package's 0.0.1 as the installed version, so a feed announcing 1.1.0 said
"FoamCAD 1.1.0 is available (you have 0.0.1)".
"""

import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from Gui import update_check  # noqa: E402

FEED_1_1_0 = '{"version": "1.1.0", "url": "https://example.invalid/FoamCAD-1.1.0-win64.zip"}'


class InstalledVersionIsTheProductVersion(unittest.TestCase):
    def test_exe_version_is_the_installed_version(self):
        config = {"ExeVersion": "1.1.0"}
        self.assertEqual(update_check.installed_version(config.get), "1.1.0")

    def test_a_feed_equal_to_the_release_is_current(self):
        current = update_check.installed_version({"ExeVersion": "1.1.0"}.get)
        result = update_check.check(True, "https://example.invalid/feed.json", current, lambda _url: FEED_1_1_0)
        self.assertEqual(result["status"], "current", result["message"])
        self.assertNotIn("0.0.1", result["message"])

    def test_no_exe_version_falls_back_to_the_package(self):
        from foamcad import __version__
        self.assertEqual(update_check.installed_version(lambda _key: ""), __version__)

    def test_the_command_reads_the_product_version(self):
        source = (MODULE / "Gui" / "commands_views.py").read_text("utf-8")
        body = source[source.index("class CheckForUpdates"):source.index("COMMANDS = {")]
        self.assertIn("update_check.installed_version(FoamApp.ConfigGet)", body)
        self.assertNotIn("from foamcad import __version__", body)


if __name__ == "__main__":
    unittest.main()
