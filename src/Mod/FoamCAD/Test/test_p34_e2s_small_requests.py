# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-034 step E2, small requests from the engineer's test: the pure parts (plain CPython).

Item 4   the shortcut dialog's Conflicts line writes keys pressed in turn as "G then A".
Item 11  Font and Size in the Drafting Text panel and the Drawing Dimension panel: written only when changed.
Item 14  an armed Sketch Mirror asks for the mirror line in the status line.
Item 17  Prepare > Enclosure's menu starts with the box, the same tool as the button.

The live halves are ``p34_e2s_small_requests_gui_check.py``. Runs without FoamCAD.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs, patch_modules  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock()})

with _STUBS:
    from Gui import draft_placement, drawing_panels, shortcuts, sketch_tool_settings  # noqa: E402
    from Gui.ribbon_spec import RIBBON_SPEC  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class EnclosureMenu(unittest.TestCase):
    def test_box_is_the_first_menu_entry_and_is_the_button_s_own_tool(self):
        prepare = next(tab for tab in RIBBON_SPEC if tab.label == "Prepare")
        button = next(b for group in prepare.groups for b in group.buttons if b.label == "Enclosure")
        first = button.menu[0]
        self.assertEqual(first.label, "Box (Rectangular) Enclosure")
        self.assertEqual((first.action, first.icon, first.facade, first.status),
                         (button.action, button.icon, button.facade, button.status))
        self.assertEqual(button.action, "FoamCAD_EnclosureBox")  # the button still makes the box
        self.assertEqual([entry.action for entry in button.menu[1:]],
                         ["FoamCAD_EnclosureCylinder", "FoamCAD_EnclosureSphere", "FoamCAD_EnclosureCustom"])


class ConflictsLine(unittest.TestCase):
    def test_keys_pressed_in_turn_read_then(self):
        # M7 D-B028-1: a Sketcher key clashes only with another Sketcher key, so the pair here is Draft's
        rows = [("Draft", "G, A", "Arc", "Draft_Arc"), ("Assembly", "G,A", "Align", "Assembly_Align"),
                ("Std", "Ctrl+P", "Print", "Std_Print"), ("Std", "Ctrl+P", "Palette", "Std_Palette")]
        text = shortcuts.conflicts_text(shortcuts.find_conflicts(rows))
        self.assertIn("G then A = Align, Arc", text)
        self.assertIn("Ctrl+P = Palette, Print", text)
        self.assertNotIn("G,", text)
        self.assertTrue(text.startswith("Conflicts: "))

    def test_no_conflict(self):
        self.assertEqual(shortcuts.conflicts_text({}), "No shortcut conflicts.")


class MirrorPrompt(unittest.TestCase):
    def test_the_armed_mirror_tool_asks_for_the_mirror_line(self):
        self.assertEqual(sketch_tool_settings.tool_prompt("DSH_Symmetry"),
                         "Mirror: pick the mirror line, axis or point.")

    def test_other_tools_keep_the_general_line(self):
        for name in ("DSH_Line", "", None):
            self.assertEqual(sketch_tool_settings.tool_prompt(name), "")


class DraftTextFont(unittest.TestCase):
    def test_untouched_fields_write_nothing(self):
        self.assertEqual(draft_placement.text_style("Arial", 3.5, "Arial", 3.5), (None, None))

    def test_only_the_changed_field_is_written(self):
        self.assertEqual(draft_placement.text_style("Consolas", 3.5, "Arial", 3.5), ("Consolas", None))
        self.assertEqual(draft_placement.text_style("Arial", 7.0, "Arial", 3.5), (None, 7.0))

    def test_a_font_or_size_alone_wraps_the_commit(self):
        strip = object()
        self.assertTrue(draft_placement.wants_commit_hook({"strip": strip, "name": "", "layer": None,
                                                           "font": "Consolas"}))
        self.assertTrue(draft_placement.wants_commit_hook({"strip": strip, "name": "", "layer": None, "size": 7.0}))
        self.assertFalse(draft_placement.wants_commit_hook({"strip": strip, "name": "", "layer": None,
                                                            "font": None, "size": None}))

    def test_the_commit_carries_font_and_size_before_the_recompute(self):
        out = draft_placement.wrap_commit(["t = make()", "doc.recompute()"], "", None, "Consolas", 7.0)
        self.assertEqual(out[-2], "_foamcad_placement.apply(name='', layer=None, font='Consolas', size=7.0)")
        self.assertEqual(out[-1], "doc.recompute()")

    def test_the_commit_is_unchanged_without_them(self):
        out = draft_placement.wrap_commit(["x = 1"], "Rail", None)
        self.assertEqual(out[-1], "_foamcad_placement.apply(name='Rail', layer=None)")

    def test_apply_sets_the_view_properties_of_what_the_commit_made(self):
        text = types.SimpleNamespace(Name="Text", ViewObject=types.SimpleNamespace(FontName="Arial", FontSize=3.5),
                                     Proxy=None)
        old = types.SimpleNamespace(Name="Old", ViewObject=types.SimpleNamespace(FontName="Arial", FontSize=3.5),
                                    Proxy=None)
        doc = types.SimpleNamespace(Objects=[old, text],
                                    getObject=lambda name: {"Text": text, "Old": old}.get(name))
        app = types.SimpleNamespace(ActiveDocument=doc)
        with patch_modules({"FoamApp": app}), \
                mock.patch.dict(draft_placement._STATE, {"before": {"Old"}}):
            draft_placement.apply(font="Consolas", size=7.0)
        self.assertEqual((text.ViewObject.FontName, text.ViewObject.FontSize), ("Consolas", 7.0))
        self.assertEqual((old.ViewObject.FontName, old.ViewObject.FontSize), ("Arial", 3.5))


class DimensionFont(unittest.TestCase):
    def test_untouched_fields_write_nothing(self):
        self.assertEqual(drawing_panels.dimension_font({"font": "osifont", "font_size": 5.0}, "osifont", 5.0), {})
        self.assertEqual(drawing_panels.dimension_font({}, "osifont", 5.0), {})

    def test_changed_fields_become_view_properties(self):
        size = types.SimpleNamespace(value=3.5, unit="mm")  # the panel gives a quantity
        self.assertEqual(drawing_panels.dimension_font({"font": "Arial", "font_size": size}, "osifont", 5.0),
                         {"Font": "Arial", "Fontsize": 3.5})
        self.assertEqual(drawing_panels.dimension_font({"font": "osifont", "font_size": 7}, "osifont", 5.0),
                         {"Fontsize": 7.0})

    def test_the_default_font_is_always_a_choice(self):
        self.assertEqual(drawing_panels.font_choices(["Arial", "Consolas", "Arial", ""], "osifont"),
                         ("osifont", "Arial", "Consolas"))
        self.assertEqual(drawing_panels.font_choices(["Arial", "osifont"], "osifont"), ("Arial", "osifont"))

    def test_the_made_dimension_is_read_from_the_result(self):
        made = types.SimpleNamespace(kind="drawing_dimension", payload={"dimension": "Dimension001"})
        other = types.SimpleNamespace(kind="drawing_view", payload={"view": "View"})
        self.assertEqual(drawing_panels.created_dimension(types.SimpleNamespace(artifacts=(other, made))),
                         "Dimension001")
        self.assertIsNone(drawing_panels.created_dimension(types.SimpleNamespace(artifacts=())))
        self.assertIsNone(drawing_panels.created_dimension(None))


if __name__ == "__main__":
    unittest.main()
