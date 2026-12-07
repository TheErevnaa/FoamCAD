"""BUG-3605: merging a hollow tube with hollow branches kept the tube wall across each bore (correct for a union)
and the Combine panel gave no hint. Its instructions now say so and how to open the bores (Subtract afterwards).
Whether Combine should also offer an "open bores" option is an owner question (D5 FIXES.md).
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
_APP.addDocumentObserver = lambda *_: None
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import commands_direct  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class CombineHollowHint(unittest.TestCase):
    def test_two_bodies(self):
        text = commands_direct.combine_instructions("Tube", ["Branch"])
        self.assertTrue(text.startswith("Selection order is base body, then tool body."))
        self.assertIn("hollow bodies keep their walls", text)
        self.assertIn("Subtract the bore bodies", text)

    def test_several_tools(self):
        text = commands_direct.combine_instructions("Tube", ["Branch", "Branch001"])
        self.assertIn("Base: Tube. Tools: Branch, Branch001.", text)
        self.assertIn("hollow bodies keep their walls", text)

    def test_panel_uses_it(self):
        source = (Path(__file__).resolve().parents[1] / "Gui" / "commands_direct.py").read_text(encoding="utf-8")
        self.assertIn("instructions=combine_instructions(base, tool_names)", source)


if __name__ == "__main__":
    unittest.main()
