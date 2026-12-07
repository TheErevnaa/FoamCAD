# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4233 (PLAN-027 audit-8 W4c): in the armed surface forms (Extend Surface, Thicken), Enter with the focus on a
combo (the Length unit after Tab, Thicken's Preset) put the form back to its defaults and applied nothing. The
application key filter took a combo for the view and ran `complete`, which looked for the armed tool's form by tool
id only: the form is "SurfaceExtend", the armed mode "Extend Surface", so the command ran again and rebuilt the
form. The form now also answers to its title, and a combo or check box of the form leaves Enter to the form.
"""
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import toolmode  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_GUI = Path(__file__).resolve().parents[1] / "Gui"


class SurfaceFormEnter(unittest.TestCase):
    def test_surface_form_is_the_armed_tools_own(self):
        mode = SimpleNamespace(tool_id="Extend Surface")
        dock = SimpleNamespace(_foamcad_tool_id="SurfaceExtend", _foamcad_title="Extend Surface")
        self.assertTrue(toolmode.is_own_form(dock, mode))
        self.assertTrue(toolmode.is_own_form(SimpleNamespace(_foamcad_tool_id="Pull"), SimpleNamespace(tool_id="Pull")))

    def test_another_form_or_a_summary_is_not(self):
        mode = SimpleNamespace(tool_id="Extend Surface")
        self.assertFalse(toolmode.is_own_form(SimpleNamespace(_foamcad_tool_id="SurfaceThicken",
                                                              _foamcad_title="Thicken"), mode))
        self.assertFalse(toolmode.is_own_form(SimpleNamespace(_foamcad_tool_id="SurfaceExtend",
                                                              _foamcad_title="Extend Surface",
                                                              _foamcad_context_summary=True), mode))
        self.assertFalse(toolmode.is_own_form(None, mode))
        self.assertFalse(toolmode.is_own_form(SimpleNamespace(), SimpleNamespace(tool_id="")))

    def test_enter_on_a_form_combo_is_the_forms(self):
        source = (_GUI / "toolmode.py").read_text(encoding="utf-8")
        self.assertIn("if apply is not None and is_own_form(dock, mode):", source)
        self.assertIn("own_form = is_own_form(dock, mode)", source)
        self.assertIn('elif dock is not None and focus is not None and dock.isAncestorOf(focus):\n'
                      '                kind = "text"', source.replace("\r\n", "\n"))
        self.assertEqual(toolmode.armed_key_action("enter", focus="text", form=True), "pass")
        self.assertIn("dock._foamcad_title = title", (_GUI / "options_host.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
