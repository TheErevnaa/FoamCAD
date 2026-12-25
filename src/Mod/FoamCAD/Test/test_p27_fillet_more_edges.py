"""BUG-3610: three branch roots were filleted in three operations. Several edges already round in one CAD.FILLET
(pre-selected, or Ctrl+click while Fillet is open: the owner's 2026-11-22 "extend" rule), but a plain click on the
next edge applies the open round first and the panel never said so. The Fillet panel now says how to add edges.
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
    from Gui import commands, options_host  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class FilletMoreEdges(unittest.TestCase):
    def test_hint_names_ctrl_click_and_the_plain_click(self):
        hint = commands.FILLET_MORE_EDGES_HINT
        self.assertIn("Ctrl+click", hint)
        self.assertIn("one undo step", hint)
        self.assertIn("plain click", hint)

    def test_single_body_panel_shows_the_hint(self):
        source = (Path(__file__).resolve().parents[1] / "Gui" / "commands.py").read_text(encoding="utf-8")
        block = source[source.index("class Fillet(_SelectionCommand):"):source.index("class Chamfer(")]
        self.assertIn("instructions=tr(FILLET_MORE_EDGES_HINT)", block)

    def test_ctrl_click_extends_the_open_tool(self):
        captured = (("Doc", "Body", ("Edge1",)),)
        larger = (("Doc", "Body", ("Edge1", "Edge7")),)
        self.assertEqual(options_host.selection_response(captured, larger, captured, can_retarget=True), "extend")

    def test_several_edges_are_one_request(self):
        op, params = commands.fillet_request({"radius_mode": "Constant", "radius": 3.0}, "Fusion", [4, 9, 15])
        self.assertEqual(op, "CAD.FILLET")
        self.assertEqual(params["edges"], [4, 9, 15])


if __name__ == "__main__":
    unittest.main()
