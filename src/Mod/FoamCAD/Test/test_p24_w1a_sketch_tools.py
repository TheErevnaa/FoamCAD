# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 1 lane 1-A: the pure parts of the Sketch tool fixes.

BUG-2735  Edit Dimension keeps the sign of DistanceX/DistanceY and an untouched value changes nothing.
BUG-2768  (BUG-3107: no longer a source-text test here; behavioural: test_bug2768_dimension_preview_native.py.)
BUG-3104  Sized Rectangle refuses a width or height that is not more than 0 mm, beside its field.
BUG-2744  Sized Rectangle sends CAD.SKETCH.CONSTRAIN the keys of exactly one placement.
BUG-2745  Convert passes a vertex-only pick on as it is (the facade refuses it, as over MCP).
BUG-2770  Extrude Region leaves edit after its command returned, rebuilt first (no "Sketch recompute" undo step).
BUG-2771  The pattern Copies preset finds the stock "Copies" box by its real label and confirms it.

The live halves are the `bug27*_p24_gui_check.py` checks. Runs without FoamCAD.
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
    from Gui import sketch_tools  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _segment(path, name):
    source = (_MODULE / path).read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name == name:
            return ast.get_source_segment(source, node)
    raise AssertionError(name)


class ConvertRefs(unittest.TestCase):
    def test_vertex_only_pick_is_not_widened_to_the_body(self):
        self.assertEqual(sketch_tools.convert_refs("Box", ["Vertex1"]), ["Box.Vertex1"])

    def test_faces_and_edges_win_over_vertices(self):
        self.assertEqual(sketch_tools.convert_refs("Box", ["Vertex1", "Face6", "Edge2"]), ["Box.Face6", "Box.Edge2"])

    def test_whole_object_only_when_nothing_inside_was_picked(self):
        self.assertEqual(sketch_tools.convert_refs("Box", []), ["Box"])
        self.assertEqual(sketch_tools.convert_refs("Box", [""]), ["Box"])

    def test_nested_names_keep_the_last_part(self):
        self.assertEqual(sketch_tools.convert_refs("Body", ["Pad.Face3"]), ["Body.Face3"])


class EditDimension(unittest.TestCase):
    def test_signed_dimensions_take_negative_values(self):
        for kind in ("DistanceX", "DistanceY"):
            self.assertLessEqual(sketch_tools.dimension_minimum(kind), -1.0e6)
        self.assertEqual(sketch_tools.dimension_minimum("Angle"), -3600.0)
        for kind in ("Distance", "Radius", "Diameter"):
            self.assertEqual(sketch_tools.dimension_minimum(kind), 0.0001)

    def test_untouched_value_is_recognised_within_the_shown_precision(self):
        self.assertTrue(sketch_tools.dimension_untouched(-20.0, -20.0))
        self.assertTrue(sketch_tools.dimension_untouched(-20.0, -20.00004))  # 4 decimals shown
        self.assertFalse(sketch_tools.dimension_untouched(-20.0, 0.0001))   # the BUG-2735 clamp
        self.assertFalse(sketch_tools.dimension_untouched(-20.0, 20.0))
        self.assertFalse(sketch_tools.dimension_untouched(-20.0, -30.0))
        self.assertTrue(sketch_tools.dimension_untouched(0.0012345, 0.0012345))
        self.assertFalse(sketch_tools.dimension_untouched(0.0012345, 0.0013))

    def test_panel_never_remembers_and_previews_the_solved_sketch(self):
        body = _segment("Gui/sketch_tools.py", "show_dimension")
        self.assertIn("remember=False", body)
        self.assertIn("dimension_minimum(constraint.Type)", body)
        self.assertIn("_unchanged(label)", body)  # BUG-2735: Enter on the old value runs nothing


class SizedRectangle(unittest.TestCase):
    @staticmethod
    def values(**over):
        base = {"width": 30.0, "height": 15.0, "plane": "XY", "offset": 0.0, "support": "", "name": "Sketch",
                "target": sketch_tools.NEW_SKETCH, "position": (0.0, 0.0, 0.0), "support_face": 0,
                "support_ref": "", "station": "none"}
        base.update(over)
        return base

    @staticmethod
    def plain(params):
        return {k: (getattr(v, "value", v) if not isinstance(v, (list, dict)) else v) for k, v in params.items()}

    def test_datum_plane_default(self):
        params = sketch_tools.sized_rectangle_params(self.values(), "Doc")
        self.assertEqual(sorted(params), ["height", "name", "plane", "width"])
        self.assertEqual(params["plane"], "XY")
        self.assertAlmostEqual(float(params["width"].value), 30.0)

    def test_plane_offset_and_position(self):
        params = sketch_tools.sized_rectangle_params(self.values(plane="XZ", offset=5.0, position=(1.0, 2.0, 0.0)),
                                                     "Doc")
        self.assertEqual(sorted(params), ["height", "name", "offset", "plane", "position", "width"])
        self.assertEqual([float(c.value) for c in params["position"]], [1.0, 2.0, 0.0])

    def test_existing_empty_sketch_target_sends_only_the_size(self):
        params = sketch_tools.sized_rectangle_params(self.values(target="Sketch001", offset=4.0), "Doc")
        self.assertEqual(sorted(params), ["height", "target", "width"])

    def test_station(self):
        params = sketch_tools.sized_rectangle_params(self.values(station="X", offset=12.0), "Doc")
        self.assertEqual(sorted(params), ["height", "name", "station", "width"])
        self.assertEqual(params["station"]["axis"], "X")
        self.assertAlmostEqual(float(params["station"]["offset"].value), 12.0)

    def test_picked_support_face(self):
        params = sketch_tools.sized_rectangle_params(self.values(support="Box.Face6"), "Doc")
        self.assertEqual(params["support"], "Box")
        self.assertEqual(params["support_face"], 6)
        self.assertEqual(params["support_ref"], {"schema": "foamcad.support-reference.v1", "document": "Doc",
                                                 "object": "Box", "subelement": "Face6"})
        self.assertNotIn("plane", params)

    def test_typed_support_and_face_number_override(self):
        params = sketch_tools.sized_rectangle_params(self.values(support_ref="Box.Face2", support_face=4), "Doc")
        self.assertEqual((params["support"], params["support_face"]), ("Box", 4))
        self.assertEqual(params["support_ref"]["subelement"], "Face4")

    def test_datum_plane_support_has_no_face(self):
        params = sketch_tools.sized_rectangle_params(self.values(support="DatumPlane"), "Doc")
        self.assertEqual(params["support"], "DatumPlane")
        self.assertNotIn("support_face", params)
        self.assertEqual(params["support_ref"]["subelement"], "")

    def test_a_size_that_is_not_more_than_zero_is_refused_beside_its_field(self):
        # BUG-3104: negative, zero, and text that is not a number (the box reads it as its -1e6 minimum)
        for key in ("width", "height"):
            for bad in (-5.0, 0.0, -1.0e6, None, "abc"):
                problem = sketch_tools.sized_rectangle_problem(self.values(**{key: bad}))
                self.assertIsNotNone(problem, (key, bad))
                self.assertEqual(problem[0], key)
                self.assertTrue(problem[1].startswith(key.capitalize()), problem[1])
        self.assertIn("more than 0 mm", sketch_tools.sized_rectangle_problem(self.values(width=-5.0))[1])
        self.assertIn("not a length", sketch_tools.sized_rectangle_problem(self.values(height="abc"))[1])
        self.assertIsNone(sketch_tools.sized_rectangle_problem(self.values()))
        self.assertIsNone(sketch_tools.sized_rectangle_problem(self.values(width=0.001, height=1.0e5)))

    def test_empty_sketches(self):
        doc = types.SimpleNamespace(Objects=[
            types.SimpleNamespace(Name="Sketch", TypeId="Sketcher::SketchObject", GeometryCount=0),
            types.SimpleNamespace(Name="Sketch001", TypeId="Sketcher::SketchObject", GeometryCount=4),
            types.SimpleNamespace(Name="Box", TypeId="Part::Box"),
        ])
        self.assertEqual(sketch_tools.empty_sketches(doc), ["Sketch"])

    def test_form_has_every_key_of_the_operation(self):
        body = _segment("Gui/sketch_tools.py", "show_sized_rectangle")
        for key in ("width", "height", "offset", "position", "name", "support", "support_face", "support_ref",
                    "station", "target", "plane"):
            self.assertIn('OptionField("%s"' % key, body)
        self.assertIn('preview("CAD.SKETCH.CONSTRAIN"', body)


class CommandsSketch(unittest.TestCase):
    def test_extrude_region_leaves_edit_after_the_command_rebuilt_first(self):
        body = _segment("Gui/commands_sketch.py", "SketchExtrudeRegion")
        leave = body[body.index("def leave_and_pull"):]
        # rebuilt through the facade (DOC.RECOMPUTE, no undo step), and the edit is left only once that has run
        self.assertIn("recompute_scheduled(document, then=leave", leave)
        self.assertNotIn("document.recompute()", leave)
        self.assertLess(leave.index("def leave("), leave.index("gui.resetEdit()"))
        # BUG-2770: not inside the command's own transaction guard
        self.assertIn("QtCore.QTimer.singleShot(0, leave_and_pull)", body)

    def test_copies_preset_uses_the_running_tool_and_confirms_the_value(self):
        body = _segment("Gui/commands_sketch.py", "preset_copies")
        self.assertIn('("DSH_Translate", "DSH_Rotate")', body)  # BUG-4842: the box's label is translated
        self.assertNotIn("QLabel", body)
        self.assertNotIn('"labelParameterOne"', body)
        self.assertIn("editingFinished.emit()", body)  # setValue alone emits no valueChanged


if __name__ == "__main__":
    unittest.main()
