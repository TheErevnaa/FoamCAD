"""BUG-3573: the two-body Combine panel had no base/tool pick boxes; which body is base and which is tool was only
implied by the status line ("Selection order is base body, then tool body"). It now shows Base body and Tool body
pick boxes (one body each, filled from the selection), and the request reads them: re-picking a box changes the
operands, the same body in both is refused in words.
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


class CombinePickBoxes(unittest.TestCase):
    def test_two_body_panel_shows_both_boxes(self):
        fields = {f.name: f for f in commands_direct.combine_fields("Subtract", True, False, (), "Box", "Cyl")}
        for name, value, label in (("base", "Box", "Base body"), ("tool", "Cyl", "Tool body")):
            self.assertEqual((fields[name].kind, fields[name].default, fields[name].label), ("pick", value, label))
            self.assertEqual((fields[name].kinds, fields[name].limit), (("Body",), 1))

    def test_request_reads_the_boxes(self):
        values = {"operation": "Subtract", "base": "Cyl", "tool": "Box.Face3", "refine": True}
        _op, params = commands_direct.combine_request(values, "Box", "Cyl")
        self.assertEqual((params["base"], params["tool"]), ("Cyl", "Box"))
        _op, params = commands_direct.combine_request({"operation": "Merge"}, "Box", "Cyl")
        self.assertEqual((params["base"], params["tool"]), ("Box", "Cyl"))  # no boxes (3+ bodies): the selection

    def test_same_body_or_empty_box_is_refused(self):
        with self.assertRaises(Exception) as same:
            commands_direct.combine_request({"operation": "Merge", "base": "Box", "tool": "Box"}, "Box", "Cyl")
        self.assertIn("is the base body", str(same.exception))
        with self.assertRaises(Exception) as empty:
            commands_direct.combine_request({"operation": "Merge", "base": "Box", "tool": ""}, "Box", "Cyl")
        self.assertIn("pick a body", str(empty.exception))


if __name__ == "__main__":
    unittest.main()
