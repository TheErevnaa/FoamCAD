# SPDX-License-Identifier: LGPL-2.1-or-later
"""D6 R1-m70: PARAM.CONFIG.FROM_TABLE turns design-table rows into configurations."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.param import configs  # noqa: E402

from test_param_configs import _Configured  # noqa: E402

TABLE = """Configuration,pad_length [mm],part_number,material,suppressed
M6,10,B-006,steel,
M8,20 mm,B-008,brass,Chamfer
M10,3 cm,B-010,,
"""


class ParseTable(unittest.TestCase):
    def test_header_units_and_cells(self):
        rows = configs.parse_table(TABLE)
        self.assertEqual([r["name"] for r in rows], ["M6", "M8", "M10"])
        self.assertEqual(rows[0]["cells"]["pad_length"], ("10", "mm"))
        self.assertEqual(rows[1]["cells"]["pad_length"], ("20 mm", "mm"))
        self.assertEqual(rows[1]["suppressed"], ["Chamfer"])
        self.assertEqual(rows[0]["properties"], {"part_number": "B-006", "material": "steel"})

    def test_semicolon_and_tab_separators(self):
        rows = configs.parse_table("name\tpad_length\nA\t5 mm\n")
        self.assertEqual(rows[0]["cells"]["pad_length"], ("5 mm", ""))
        rows = configs.parse_table("name;pad_length\nA;5 mm\n")
        self.assertEqual(rows[0]["name"], "A")

    def test_blank_and_duplicate_names_are_refused(self):
        with self.assertRaises(ValueError):
            configs.parse_table("name,pad_length\n,5 mm\n")
        with self.assertRaises(ValueError):
            configs.parse_table("name,pad_length\nA,5 mm\nA,6 mm\n")
        with self.assertRaises(ValueError):
            configs.parse_table("")


class FromTable(_Configured):
    def test_rows_become_configurations_in_one_step(self):
        result = self.ok("PARAM.CONFIG.FROM_TABLE", table=TABLE)
        self.assertEqual(self.names(), ["M6", "M8", "M10"])
        self.assertEqual((self.value("M6"), self.value("M8"), self.value("M10")), (10.0, 20.0, 30.0))
        row = configs.find(self.registry(), "M8")
        self.assertEqual(row["suppressed"], ["Chamfer"])
        self.assertEqual(row["properties"], {"part_number": "B-008", "material": "brass"})
        payload = self.artifact(result, "configuration_table")
        self.assertEqual(payload["added"], ["M6", "M8", "M10"])
        self.assertEqual(payload["updated"], [])

    def test_existing_names_are_updated_and_others_untouched(self):
        self.ok("PARAM.CONFIG.ADD", name="Keep", values={"pad_length": __import__("foamcad.facade", fromlist=["Quantity"]).Quantity(12.0, "mm")})
        result = self.ok("PARAM.CONFIG.FROM_TABLE", table="name,pad_length [mm]\nKeep,15\nNew,25\n")
        self.assertEqual(self.value("Keep"), 15.0)
        self.assertEqual(self.value("New"), 25.0)
        payload = self.artifact(result, "configuration_table")
        self.assertEqual((payload["added"], payload["updated"]), (["New"], ["Keep"]))

    def test_a_bad_row_changes_nothing(self):
        before = self.names()
        for table, word in (("name,pad_length [mm]\nA,5\nB,0.1\n", "B"),          # below minimum
                            ("name,pad_length\nA,5\n", "unit"),                   # bare dimensional number
                            ("name,nope [mm]\nA,5\n", "nope"),                    # unknown parameter
                            ("name,suppressed,pad_length [mm]\nA,Ghost,5\n", "Ghost")):
            result = self.run_command("PARAM.CONFIG.FROM_TABLE", table=table)
            self.assertFalse(result.succeeded, table)
            self.assertIn(word, result.message)
            self.assertEqual(self.names(), before)


if __name__ == "__main__":
    unittest.main()
