"""BUG-3557: M and the main Move button refused a whole selected body ("select faces, not the whole object").

Move now hands a selection of whole bodies (no face, edge or vertex picked) to Move Body.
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
    from Gui import commands  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _entry(subs=(), shape=True):
    # Lead decision (MERGE-ALL): Move uses A2's whole_object_pick (BUG-3707), which asks for a Placement
    obj = SimpleNamespace(Placement=object()) if shape else SimpleNamespace()
    return SimpleNamespace(SubElementNames=tuple(subs), Object=obj)


class MoveWholeBody(unittest.TestCase):
    def test_whole_bodies_go_to_move_body(self):
        self.assertTrue(commands.whole_object_pick([_entry()]))
        self.assertTrue(commands.whole_object_pick([_entry(), _entry()]))

    def test_a_picked_face_or_edge_stays_a_face_move(self):
        self.assertFalse(commands.whole_object_pick([_entry(["Face3"])]))
        self.assertFalse(commands.whole_object_pick([_entry(), _entry(["Edge1"])]))

    def test_nothing_or_no_placement_is_not_a_body_move(self):
        self.assertFalse(commands.whole_object_pick([]))
        self.assertFalse(commands.whole_object_pick([_entry(shape=False)]))

    def test_move_face_routes_before_refusing(self):
        text = (Path(__file__).resolve().parents[1] / "Gui" / "commands.py").read_text(encoding="utf-8")
        body = text[text.index("class MoveFace(_FaceCommand):"):]
        body = body[:body.index("obj, faces = self._require_faces()")]
        self.assertIn('runCommand("FoamCAD_DirectMoveBody")', body)


if __name__ == "__main__":
    unittest.main()
