"""BUG-3982 (owner decision D9): New Sketch on XZ keeps the stock -Y normal, and the Offset row says which way a
positive offset goes; a picked face goes along its own normal."""
from __future__ import annotations

import math
import re
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "Test"))
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.ActiveDocument = None
_APP.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                                     PrintMessage=lambda *_: None, PrintError=lambda *_: None)
_GUI = types.ModuleType("FoamGui")
_GUI.addCommand = lambda *_: None
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": _GUI})

with _STUBS:
    from Gui import commands  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _normals():
    """The local Z of each plane, worked out from the rotations the operation uses."""
    source = (ROOT / "foamcad" / "cad" / "handlers.py").read_text(encoding="utf-8")
    body = source[source.index("def _sketch_rotations("):source.index("def _sketch_support(")]
    found = {"XY": "+Z"}   # the identity quaternion
    for plane, x, y, z, angle in re.findall(r'"(\w\w)": FoamApp\.Rotation\(FoamApp\.Vector\((\d), (\d), (\d)\), (-?\d+)\)',
                                            body):
        sine = round(math.sin(math.radians(int(angle))))
        axis = (int(x), int(y), int(z))
        # k x Z * sin(angle) for a quarter turn about X or Y
        vector = {(1, 0, 0): (0, -sine, 0), (0, 1, 0): (sine, 0, 0)}[axis]
        index = [i for i, v in enumerate(vector) if v][0]
        found[plane] = ("+" if vector[index] > 0 else "-") + "XYZ"[index]
    if '"YZ": FoamApp.Rotation(0.5, 0.5, 0.5, 0.5)' in body:
        found["YZ"] = "+X"  # D47: the stock YZ quaternion takes local Z to world +X
    return found


class SketchOffsetDirection(unittest.TestCase):
    def test_table_is_what_the_operation_does(self):
        normals = _normals()
        self.assertEqual(set(normals), {"XY", "XZ", "YZ"})
        self.assertEqual(normals["XZ"], "-Y")
        self.assertEqual(commands.SKETCH_NORMALS, normals)

    def test_label_names_the_direction(self):
        self.assertEqual(commands.sketch_offset_label("XZ"), "Offset (along -Y)")
        self.assertEqual(commands.sketch_offset_label("XY"), "Offset (along +Z)")

    def test_a_picked_face_takes_its_normal(self):
        self.assertIn("face normal", commands.sketch_offset_label("XZ", "Box.Face3"))
        self.assertIn("face normal", commands.sketch_offset_label(commands.PICKED_FACE_CHOICE))

    def test_the_form_follows_the_choice(self):
        source = Path(commands.__file__).read_text(encoding="utf-8")
        self.assertIn("plane_box.currentIndexChanged.connect(offset_direction)", source)
        self.assertIn("face_box.textChanged.connect(offset_direction)", source)


if __name__ == "__main__":
    unittest.main()
