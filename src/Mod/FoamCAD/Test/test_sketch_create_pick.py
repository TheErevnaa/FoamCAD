# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A3-05: New Sketch with nothing selected picks a face in the view, and a new sketch opens drawing.

Before, the form offered only a plane choice and an offset; a face had to be selected before the command.
Now the form has a "face" pick field (2C.1: an empty selection starts picking at once), and the picked
face becomes the support. `draw_session.begin(created=True)` arms the stock Line tool.

The live half is `w2_family_sketch_gui_check.py` (New Sketch from the ribbon). Runs without FoamCAD.
"""

from __future__ import annotations

import ast
import sys
import types
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({_name: types.ModuleType(_name) for _name in ("FoamApp", "FoamGui")})

with _STUBS:
    from Gui import commands  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _source(name):
    return (_MODULE / "Gui" / name).read_text(encoding="utf-8")


def _segment(source, name):
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name == name:
            return ast.get_source_segment(source, node)
    raise AssertionError(name)


class TestThePickedFaceIsTheSupport(unittest.TestCase):
    def test_a_picked_face_replaces_the_plane(self):
        values, pick = commands.sketch_face_from_pick({"plane": "XY", "offset": 2.0, "face": "Box.Face3"}, None)
        self.assertEqual(pick, ("Box", 3))
        self.assertEqual(commands.sketch_arguments(values, pick),
                         {"offset": 2.0, "support": "Box", "support_face": 3})

    def test_no_pick_keeps_the_plane_and_drops_the_field(self):
        for face in ("", None, "Box.Edge2", "Box"):
            values, pick = commands.sketch_face_from_pick({"plane": "XZ", "offset": 0.0, "face": face}, None)
            self.assertIsNone(pick, face)
            self.assertEqual(commands.sketch_arguments(values, pick), {"plane": "XZ", "offset": 0.0})

    def test_the_form_has_a_face_pick_field(self):
        create = _segment(_source("commands.py"), "CreateSketch")
        self.assertIn('OptionField("face", "Or pick a face", "pick"', create)
        self.assertIn('kinds=("Face",), limit=1', create)
        self.assertIn("sketch_arguments(*sketch_face_from_pick(values, pick))", create)
        self.assertIn("face_box.textChanged.connect(lambda text: plane_box.setEnabled(not text.strip()))", create)  # BUG-3828


class TestANewSketchOpensDrawing(unittest.TestCase):
    def test_begin_arms_line_for_a_created_sketch(self):
        begin = _segment(_source("draw_session.py"), "begin")
        self.assertIn("if created:", begin)
        self.assertIn("_arm_line(gui, name)", begin)
        self.assertIn('run_command("Sketcher_CreateLine")', _segment(_source("draw_session.py"), "_arm_line"))


if __name__ == "__main__":
    unittest.main()
