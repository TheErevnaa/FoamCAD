"""BUG-3832: a Hole with End Up To Surface / Vertex / Offset and an empty Up to box was refused in the
operation's words ("needs the face or vertex to end at (up_to=)"). The panel now refuses beside the Up to box,
in panel words, before the operation runs.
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


class HoleUpToWords(unittest.TestCase):
    def test_message_names_the_box_not_the_parameter(self):
        text = commands.hole_up_to_missing("Up To Surface")
        self.assertTrue(text.startswith("Up To Surface: pick the face or vertex"))
        self.assertIn("Up to box", text)
        self.assertNotIn("up_to", text)
        self.assertNotIn("Object.", text)

    def test_empty_up_to_is_refused_beside_its_box(self):
        source = (Path(__file__).resolve().parents[1] / "Gui" / "commands.py").read_text(encoding="utf-8")
        block = source[source.index("class Hole(_SelectionCommand):"):]
        block = block[:block.index("size = hole_size(")]
        self.assertIn('raise _field_error("up_to", hole_up_to_missing(end))', block)


if __name__ == "__main__":
    unittest.main()
