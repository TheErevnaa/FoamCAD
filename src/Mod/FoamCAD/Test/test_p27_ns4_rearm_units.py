# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane NS4 (plain CPython; each test fails on 9c2efcde80).

- BUG-3955: Thicken re-opened on its committed solid after Enter (2B.4 keep-open), so the dialog stayed up and the
  first Esc and Ctrl+Z went to it; like Pattern and Mirror (BUG-3719) it makes a new object from its target, so
  it goes back to targeting instead. Its tool id is the command class name, "SurfaceThicken".
- BUG-3628: the status bar's units chip opened Preferences on the last page used, with the unit-system combo
  reachable by Tab only; it opens the General page with that combo focused.
"""

from __future__ import annotations

import ast
import re
import sys
import types
import unittest
from pathlib import Path

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import options_host
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _source(*parts):
    return _MODULE.joinpath(*parts).read_text(encoding="utf-8")


class ThickenRearms(unittest.TestCase):
    def test_thicken_does_not_reopen_on_its_result(self):
        self.assertIn("class SurfaceThicken(_SurfaceTool)", _source("Gui", "commands_surface.py"))
        self.assertIn("show_options(self.__class__.__name__", _source("Gui", "commands_surface.py"))
        self.assertFalse(options_host.stays_on_result("SurfaceThicken"))
        self.assertTrue(options_host.stays_on_result("Pull"))


class UnitsChipOpensUnitPage(unittest.TestCase):
    def test_chip_opens_general_page_with_the_unit_combo(self):
        text = _source("Gui", "statusbar.py")
        page = next(node for node in ast.parse(text).body if isinstance(node, ast.Assign)
                    and any(getattr(t, "id", "") == "UNITS_PREFERENCES_PAGE" for t in node.targets))
        group, index, combo = ast.literal_eval(page.value)
        self.assertEqual((group, index), ("General", 0))
        self.assertIn("units.clicked.connect(open_units_preferences)", text)
        self.assertNotIn('units.clicked.connect(lambda: FoamGui.runCommand("Std_DlgPreferences"))', text)
        ui = _MODULE.parents[2] / "src" / "Gui" / "PreferencePages" / "DlgSettingsGeneral.ui"
        self.assertRegex(ui.read_text(encoding="utf-8"), r'class="QComboBox" name="%s"' % re.escape(combo))


if __name__ == "__main__":
    unittest.main()
