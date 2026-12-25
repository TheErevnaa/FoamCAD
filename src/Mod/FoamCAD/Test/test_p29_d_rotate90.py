"""PLAN-029 lane D, P29-194: the joint card's Rotate 90 button text (plain CPython)."""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib
import re
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class _Quantity:
    """Enough of FoamApp.Units.Quantity for "<number> deg" / "<number> rad"."""

    def __init__(self, text):
        match = re.fullmatch(r"\s*([-+0-9.eE]+)\s*(deg|°|rad)\s*", str(text))
        if not match:
            raise ValueError(text)
        value = float(match.group(1))
        self.deg = value * 57.29577951308232 if match.group(2) == "rad" else value

    def getValueAs(self, unit):  # noqa: N802 - stock API name
        assert unit == "deg"
        return self.deg


class RotateNinetyTests(unittest.TestCase):
    def setUp(self):
        fake_fc = types.ModuleType("FoamApp")
        fake_fc.GuiUp = False
        fake_fc.Units = types.SimpleNamespace(Quantity=_Quantity)
        fake_fc.Console = types.SimpleNamespace(PrintWarning=lambda *_: None, PrintLog=lambda *_: None)
        fake_statusbar = types.ModuleType("Gui.statusbar")
        fake_statusbar.user_warning = fake_statusbar.user_error = lambda *_: None
        modules = patch_modules({"FoamApp": fake_fc, "FoamGui": types.ModuleType("FoamGui"),
                                 "Gui.statusbar": fake_statusbar})
        modules.start()
        self.addCleanup(modules.stop)
        names = ("Gui.assembly_ui", "Gui.assembly_guidance", "Gui.assembly_context")
        for name in names:
            sys.modules.pop(name, None)
        self.addCleanup(lambda: [sys.modules.pop(name, None) for name in names])
        self.ui = importlib.import_module("Gui.assembly_ui")

    def test_adds_a_quarter_turn_and_wraps(self):
        self.assertEqual(self.ui.rotated_90("0 deg"), "90 deg")
        self.assertEqual(self.ui.rotated_90("30 deg"), "120 deg")
        self.assertEqual(self.ui.rotated_90("270 deg"), "0 deg")
        self.assertEqual(self.ui.rotated_90("300°"), "30 deg")

    def test_blank_and_bare_numbers_read_as_degrees(self):
        self.assertEqual(self.ui.rotated_90(""), "90 deg")
        self.assertEqual(self.ui.rotated_90("45"), "135 deg")

    def test_unparsable_text_is_left_for_apply_to_name(self):
        self.assertEqual(self.ui.rotated_90("ninety"), "ninety")


if __name__ == "__main__":
    unittest.main()
