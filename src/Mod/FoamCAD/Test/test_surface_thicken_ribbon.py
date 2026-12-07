# SPDX-License-Identifier: LGPL-2.1-or-later
"""T7 (SURFACE-THICKEN-PARITY-PLAN-20261013): Surface > Thicken ribbon entry, icon and search.

Pure Python: no FoamCAD or Qt needed. The live ribbon button is checked in
``surface_thicken_gui_check.py``.
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

from Gui.command_search import catalog, rank  # noqa: E402
from Gui.icon_map import ICON_MAP, missing_source_icons  # noqa: E402
from Gui.ribbon_spec import SEARCH_KEYWORDS, iter_buttons  # noqa: E402

ACTION = "FoamCAD_SurfaceThicken"


def _button():
    found = [(tab, group, button) for tab, group, button in iter_buttons() if button.action == ACTION]
    assert len(found) == 1, found
    return found[0]


class ThickenRibbonTests(unittest.TestCase):
    def test_button_lives_on_the_surface_tab_with_its_facade_op(self):
        tab, _group, button = _button()
        self.assertEqual(tab.label, "Surface")
        self.assertEqual(button.facade, "CAD.SURFACE.THICKEN")
        self.assertEqual(button.label, "Thicken")

    def test_icon_is_the_stock_part_thickness_svg(self):
        _tab, _group, button = _button()
        self.assertTrue(ICON_MAP[button.icon].endswith("Part_Thickness.svg"), ICON_MAP[button.icon])
        self.assertNotIn(button.icon, missing_source_icons(), "stock icon missing from the source tree")

    def test_search_finds_thicken_by_pad_and_by_its_new_name(self):
        entries = catalog()
        for query in ("pad", "thick surface", "thicken", "surface to solid"):
            with self.subTest(query=query):
                top = [entry.action for entry in rank(query, entries)[:3]]
                self.assertIn(ACTION, top, f"{query!r} -> {top}")

    def test_keywords_name_the_catia_terms(self):
        words = set(SEARCH_KEYWORDS[ACTION].split())
        self.assertTrue({"pad", "thicken", "thick", "surface"} <= words, words)

    def test_tooltip_is_thick_surface(self):
        source = (_MODULE / "Gui" / "commands_surface.py").read_text(encoding="utf-8")
        block = source[source.index("class SurfaceThicken("):]
        block = block[:block.index("\nclass ", 10)] if "\nclass " in block[10:] else block
        self.assertRegex(block, r'tool_tip\s*=\s*\(?\s*"Thick Surface')


if __name__ == "__main__":
    unittest.main()
