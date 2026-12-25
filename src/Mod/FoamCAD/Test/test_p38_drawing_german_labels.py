# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 31, F-8-14: the panels' field labels Name and Part in German (a noun, and not left in English)."""
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

TS = Path(__file__).resolve().parents[1] / "Resources" / "translations" / "FoamCAD_de.ts"


class GermanLabels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.texts = {m.findtext("source"): m.findtext("translation") for m in ET.parse(TS).iter("message")}

    def test_control(self):
        self.assertEqual(self.texts["Rotation"], "Drehung")

    def test_name(self):
        self.assertEqual(self.texts["Name"], "Name")

    def test_part(self):
        self.assertEqual(self.texts["Part"], "Teil")


if __name__ == "__main__":
    unittest.main()
