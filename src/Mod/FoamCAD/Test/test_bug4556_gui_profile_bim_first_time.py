# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4556 (b): the isolated GUI-evidence profile must not open BIM's first-run Welcome dialog.

BIM's InitGui.Activated queues BIM_Welcome while Mod/BIM FirstTime is true; its form.exec_() is a modal
nested loop that a scripted session never answers, so a workbench-switch probe stopped after
"BIM workbench activated" until the 570 s watchdog. The seeded profile sets FirstTime to false.
"""
import os
import unittest
import xml.etree.ElementTree as ET

_CFG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Distribution", "gui_profile", "user.cfg")


class GuiProfileBimFirstTimeTest(unittest.TestCase):
    def test_bim_first_time_is_false(self):
        node = ET.parse(_CFG).getroot()
        for name in ("Root", "BaseApp", "Preferences", "Mod", "BIM"):
            node = next((g for g in node.findall("FCParamGroup") if g.get("Name") == name), None)
            self.assertIsNotNone(node, "user.cfg lacks group %s" % name)
        values = [b.get("Value") for b in node.findall("FCBool") if b.get("Name") == "FirstTime"]
        self.assertEqual(values, ["0"], "Mod/BIM FirstTime must be seeded false (BIM_Welcome modal)")


if __name__ == "__main__":
    unittest.main()
