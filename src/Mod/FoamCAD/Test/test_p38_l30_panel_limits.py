# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 30 (F-16-15): a pattern panel offers no more copies than the pattern can make."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class PanelLimits(unittest.TestCase):
    def test_count_fields_stop_at_the_instance_limit(self):
        limit = int(re.search(r"^MAX_INSTANCES = (\d+)", (ROOT / "foamcad/cad/pattern_ext.py").read_text("utf-8"), re.M)[1])
        source = (ROOT / "Gui/commands.py").read_text("utf-8")
        fields = re.findall(r'OptionField\("(count2?)", [^\n]*maximum=(\d+)', source)
        self.assertGreaterEqual(len(fields), 4)
        self.assertEqual([f for f in fields if int(f[1]) > limit], [])


if __name__ == "__main__":
    unittest.main()
