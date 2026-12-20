# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4630: the selection mini toolbar opened on top of the Pull handle's grip.

A tool is armed (`toolmode.armed`) only when its command started on an empty selection. Pull started on a
picked face opens its options form unarmed, so the minibar's `armed() is not None` test let it show over the
handle, and beside Create Cylinder's form. An open tool form now hides it too; the idle context summary does not."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))

import minibar  # noqa: E402


class MinibarKeepsClearOfATool(unittest.TestCase):
    def test_an_open_tool_form_hides_it_without_an_armed_mode(self):
        self.assertTrue(minibar.hides_for_tool(False, "Pull"))
        self.assertTrue(minibar.hides_for_tool(False, "Cylinder"))

    def test_an_armed_tool_hides_it(self):
        self.assertTrue(minibar.hides_for_tool(True, ""))
        self.assertTrue(minibar.hides_for_tool(True, "Pull", summary=True))

    def test_an_open_card_hides_it(self):  # M7 D-B053-2: it covered the Mate card's Swap references button
        self.assertTrue(minibar.hides_for_tool(False, "", card=True))
        self.assertTrue(minibar.hides_for_tool(False, "Select", summary=True, card=True))

    def test_no_tool_or_the_idle_summary_leaves_it(self):
        self.assertFalse(minibar.hides_for_tool(False, ""))
        self.assertFalse(minibar.hides_for_tool(False, "Select", summary=True))

    def test_both_show_paths_ask_it(self):
        source = (Path(minibar.__file__)).read_text(encoding="utf-8")
        body = source[source.index("def install_minibar"):]
        self.assertEqual(body.count("_tool_open()"), 2)  # show_at_cursor and the context timer
        self.assertNotIn("armed() is not None", body)


if __name__ == "__main__":
    unittest.main()
