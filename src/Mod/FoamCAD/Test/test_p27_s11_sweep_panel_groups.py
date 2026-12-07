# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3607: the Sweep panel was long enough to need scrolling (19 options always open besides six pick lists).
The scale/twist law and helix options now sit in collapsed groups (opened by a remembered value, BUG-2739); the
everyday options stay in view. Plain stand-ins (runs without FoamCAD).
"""
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.ActiveDocument = None
_APP.Console = SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                               PrintMessage=lambda *_: None, PrintError=lambda *_: None)
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import commands_surface  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class SweepPanelGroups(unittest.TestCase):
    def test_law_and_helix_options_are_grouped(self):
        fields = {f.name: f for f in commands_surface.Sweep.fields(commands_surface.Sweep(), {})}
        for name in ("helix_pitch", "helix_turns", "helix_axis", "helix_left"):
            self.assertEqual(fields[name].group, "Helix", name)
        for name in ("scale_law", "twist_turns", "tolerance"):
            self.assertEqual(fields[name].group, "Scale and twist laws", name)
        open_rows = [n for n, f in fields.items() if not f.group]
        self.assertEqual(open_rows, ["solid", "mode", "binormal", "transition", "scale", "twist", "orientation",
                                     "thin", "thin_wall"])


if __name__ == "__main__":
    unittest.main()
