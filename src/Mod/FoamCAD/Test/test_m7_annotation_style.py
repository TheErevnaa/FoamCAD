# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 OD-5 (D-B080-5): the Annotation Style panel's values and DRAFT.ANNOTATION_STYLE's additions (plain CPython)."""

from __future__ import annotations

import importlib
import sys
import types
import unittest
from pathlib import Path
from _module_stubs import patch_modules  # noqa: E402 - Test/ is on the path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from Gui import ribbon_spec  # noqa: E402
from Gui.drafting_panels import FieldRefusal  # noqa: E402
from foamcad.cad import draft_native  # noqa: E402
from foamcad.facade.param_spec import SPEC  # noqa: E402

panel = None


def setUpModule():
    """A copy of the panel module bound to a stand-in Gui.commands; patch_modules puts sys.modules back after."""
    global panel
    with patch_modules({"Gui.commands": types.SimpleNamespace(_FoamCADCommand=object)}):
        sys.modules.pop("Gui.commands_annotation", None)
        panel = importlib.import_module("Gui.commands_annotation")

VALUES = {"name": "Notes", "objects": "Text, Dimension", "all": False, "font_name": "Arial", "font_size": 5.0,
          "bold": True, "italic": False, "justification": "Center", "text_color": "#ff0000", "line_spacing": 1.5,
          "arrow_type": "Tick", "arrow_size": 2.0, "decimals": 3, "unit": "cm", "show_unit": True,
          "line_color": "#000000"}


class AnnotationStyleTest(unittest.TestCase):
    def test_font_face(self):
        self.assertEqual(draft_native.font_face("Arial"), "Arial")
        self.assertEqual(draft_native.font_face("Arial:Bold", False, True), "Arial:Italic")
        self.assertEqual(draft_native.font_face("Arial", True, True), "Arial:Bold Italic")

    def test_new_style_keys(self):
        self.assertEqual(draft_native._style_value("justification", "justify", "Right"), "Right")
        with self.assertRaises(Exception):
            draft_native._style_value("justification", "justify", "Middle")
        for key in ("bold", "italic", "justification"):
            self.assertIn(key, draft_native.STYLE_KEYS)
            self.assertIn(key, SPEC["DRAFT.ANNOTATION_STYLE"])

    def test_colours(self):
        self.assertEqual(panel.hex_colour(0xFF0000FF), "#ff0000")
        self.assertEqual(panel.colour_value("c", "#00ff00"), [0.0, 1.0, 0.0])
        with self.assertRaises(FieldRefusal):
            panel.colour_value("text_color", "red")

    def test_params(self):
        params = panel.style_params(VALUES, set(), {"Text", "Dimension"})
        self.assertEqual(params["action"], "create")
        self.assertEqual(params["objects"], ["Text", "Dimension"])
        self.assertEqual((params["arrow_type_start"], params["arrow_type_end"]), ("Tick", "Tick"))
        self.assertEqual((params["unit_override"], params["decimals"], params["bold"]), ("cm", 3, True))
        self.assertEqual(params["text_color"], [1.0, 0.0, 0.0])
        self.assertEqual(set(params) - set(SPEC["DRAFT.ANNOTATION_STYLE"]), set())
        self.assertEqual(panel.style_params(dict(VALUES, all=True), {"Notes"}, ["T1"])["action"], "update")
        self.assertEqual(panel.style_params(dict(VALUES, all=True), {"Notes"}, ["T1"])["objects"], ["T1"])
        with self.assertRaises(FieldRefusal):
            panel.style_params(dict(VALUES, objects="Box"), set(), {"Text"})
        with self.assertRaises(FieldRefusal):
            panel.style_params(dict(VALUES, name=" "), set(), {"Text"})

    def test_runs_in_the_gui_process(self):
        from foamcad.sched.scheduler import GUI_PROCESS  # noqa: PLC0415

        self.assertIn("DRAFT.ANNOTATION_STYLE", GUI_PROCESS)

    def test_ribbon_button(self):
        buttons = [b for tab in ribbon_spec.RIBBON_SPEC for g in tab.groups for b in g.buttons]
        button = next(b for b in buttons if b.action == "FoamCAD_AnnotationStyle")
        self.assertEqual(button.facade, "DRAFT.ANNOTATION_STYLE")
        self.assertEqual([m.action for m in button.menu], ["Draft_AnnotationStyleEditor"])


if __name__ == "__main__":
    unittest.main()
