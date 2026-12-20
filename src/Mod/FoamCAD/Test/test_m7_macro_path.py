# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 D-B089-3: a typed macro save name gets the .foamcadmacro.json ending once (plain CPython, stubbed GUI)."""

from __future__ import annotations

import importlib
import sys
import types
import unittest
from pathlib import Path
from _module_stubs import patch_modules  # noqa: E402 - Test/ is on the path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

_STUBS = {"FoamApp": types.SimpleNamespace(), "FoamGui": types.SimpleNamespace(),
          "Gui.statusbar": types.SimpleNamespace(user_error=print, user_message=print),
          "Gui.commands": types.SimpleNamespace(_FoamCADCommand=object)}
commands_macro = None


def setUpModule():
    """A copy of commands_macro bound to the stand-ins; patch_modules puts sys.modules back after."""
    global commands_macro
    with patch_modules(_STUBS):
        sys.modules.pop("Gui.commands_macro", None)
        commands_macro = importlib.import_module("Gui.commands_macro")


class MacroPathTest(unittest.TestCase):
    def test_ending_added_once(self):
        path = commands_macro.macro_path
        self.assertEqual(path("C:/m/PullTen"), "C:/m/PullTen.foamcadmacro.json")
        self.assertEqual(path("C:/m/PullTen.foamcadmacro"), "C:/m/PullTen.foamcadmacro.json")
        self.assertEqual(path("C:/m/PullTen.foamcadmacro.json"), "C:/m/PullTen.foamcadmacro.json")
        self.assertEqual(path("C:/m/plain.json"), "C:/m/plain.json")


if __name__ == "__main__":
    unittest.main()
