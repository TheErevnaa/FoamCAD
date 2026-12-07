# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1653/850: the pooled hidden 3D view is on by default and can be switched off (source-level guard)."""
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3] / "Gui"


class ViewPoolDefault(unittest.TestCase):
    def setUp(self):
        self.text = (SRC / "Document.cpp").read_text(encoding="utf-8")

    def test_preference_defaults_on(self):
        self.assertRegex(self.text, r'GetBool\("PooledView",\s*true\)')

    def test_env_zero_turns_it_off(self):
        self.assertRegex(self.text, r'FOAMCAD_VIEW_POOL.*\n(?:.*\n){0,3}.*env != "0"')

    def test_pool_realises_gl_before_adoption(self):
        self.assertIn("grabFramebuffer()", self.text)

    def test_adopted_view_is_replenished(self):
        self.assertEqual(len(re.findall(r"replenishPooledView\(\);", self.text)), 1)
        self.assertIn("pooled->adoptDocument(this)", self.text)


if __name__ == "__main__":
    unittest.main()
