# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4221 (PLAN-027 audit-8), lead ruling Q-A4: Make Drawing applied on the first Enter with untouched defaults
(+1 undo, a sheet made) because D5 asked only in forms showing a length/angle/number field. Every form with an
editable field (value, choice, tick, text, path, direction) now asks once on an untouched Enter and focuses its
first such field; a form of picks only applies at once.
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import options_host  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

F = options_host.OptionField
MAKE_DRAWING = (F("source", "Bodies", "pick"), F("template", "Sheet", "choice", "A3 Landscape", ("A3 Landscape", "A4")),
                F("iso", "Isometric view", "bool", True), F("name", "Name", "text", ""))
SHOWN = {f.name for f in MAKE_DRAWING}


class EnterAsksInEveryEditableForm(unittest.TestCase):
    def test_make_drawing_asks_once_then_applies(self):
        self.assertTrue(options_host.enter_prompts(MAKE_DRAWING, SHOWN, touched=False, primed=False))
        self.assertFalse(options_host.enter_prompts(MAKE_DRAWING, SHOWN, touched=False, primed=True))
        self.assertEqual(options_host.prompt_field(MAKE_DRAWING, SHOWN), "template")

    def test_a_changed_choice_is_the_edit_there(self):
        touched = options_host.counts_as_edit(MAKE_DRAWING, {"template"}, SHOWN)
        self.assertFalse(options_host.enter_prompts(MAKE_DRAWING, SHOWN, touched=touched, primed=False))

    def test_a_form_of_picks_only_applies_at_once(self):
        self.assertFalse(options_host.enter_prompts(MAKE_DRAWING[:1], {"source"}, touched=False, primed=False))
        self.assertIsNone(options_host.prompt_field(MAKE_DRAWING, {"source"}))

    def test_a_value_field_is_still_focused_first(self):
        fields = MAKE_DRAWING + (F("scale", "Scale", "number", 1.0),)
        self.assertEqual(options_host.prompt_field(fields, SHOWN | {"scale"}), "scale")

    def test_enter_focuses_the_prompt_field(self):
        host = (Path(__file__).resolve().parents[1] / "Gui" / "options_host.py").read_text(encoding="utf-8")
        enter = host[host.index("    def enter_values():"):host.index("    def clear_field_error(")]
        self.assertIn("name = prompt_field(fields, shown)", enter)


if __name__ == "__main__":
    unittest.main()
