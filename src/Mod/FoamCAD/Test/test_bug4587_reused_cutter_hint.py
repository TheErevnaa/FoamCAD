"""BUG-4587 (narrowed by PLAN-030 2): a body a Subtract consumed is hidden under its result, so a view pick cannot
reach it for a second cut. The Structure tree pick works (PLAN-030 release trace) but the Combine card never said
so. Its Tool body / Tool bodies boxes now name the tree route and that the results stay parametric on the body.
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


def _help(fields, name):
    return next(field.help for field in fields if field.name == name)


class ReusedCutterHint(unittest.TestCase):
    def test_tool_body_box_names_the_tree_route(self):
        fields = commands_direct.combine_fields("Subtract", True, False, (), "MRF", "Airframe")
        text = _help(fields, "tool")
        self.assertIn("Structure tree", text)
        self.assertIn("used as a cutter", text)
        self.assertIn("follows its edits", text)

    def test_tool_bodies_box_names_it_too(self):
        fields = commands_direct.combine_fields("Subtract", True, False, ("Airframe", "Propeller"))
        self.assertIn("Structure tree", _help(fields, "tools"))


if __name__ == "__main__":
    unittest.main()
