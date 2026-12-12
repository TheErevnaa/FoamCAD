# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4619 (plain CPython): the File ribbon's group holding FoamCAD Options was labelled "Publish".

Its first button opens the general Preferences dialog; publishing lives on the Publish tab. The group is labelled
"Settings", and no File group is called Publish without a publish action in it."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import ribbon_spec  # noqa: E402


def file_tab():
    return next(tab for tab in ribbon_spec.RIBBON_SPEC if tab.label == "File")


class FileSettingsGroup(unittest.TestCase):
    def test_the_preferences_button_sits_under_settings(self):
        group = next(g for g in file_tab().groups if any(b.action == "ui:preferences" for b in g.buttons))
        self.assertEqual(group.label, "Settings")
        self.assertEqual([b.action for b in group.buttons], ["ui:preferences", "FoamCAD_DocumentRecovery"])  # BUG-4653

    def test_no_file_group_is_called_publish(self):
        self.assertNotIn("Publish", [g.label for g in file_tab().groups])

    def test_the_publish_tab_keeps_its_publish_group(self):
        publish = next(tab for tab in ribbon_spec.RIBBON_SPEC if tab.label == "Publish")
        self.assertIn("Publish", [g.label for g in publish.groups])


if __name__ == "__main__":
    unittest.main()
