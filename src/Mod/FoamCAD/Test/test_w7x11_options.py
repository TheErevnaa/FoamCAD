# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X11: facade options a panel lacked (CLAUDE.md section 5), plain CPython.

BUG-3418 / BUG-3329: Pull Radius and Offset Face Grow selection and Name, Shell / Mirror / Combine / Draft / Hole /
Pad Name, Mirror pivot, Linear / Circular Pattern feature and spacings2; BUG-3376: Surface from Curves fill type;
BUG-3393: Title Block sheet, Revision Table X / Y, Base View and Make Drawing source; BUG-3392: the Broken View span
follows the part; BUG-3324: Underlay name, Support Bundle start folder; BUG-3366: Layers Space toggle, chosen row,
the last layer's folder; BUG-3369: dialogs report their fields to ui_state.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})


def _stub(name):
    module = sys.modules.get(name) or _STUBS.stubs.get(name)
    if module is None:
        module = types.ModuleType(name)
        _STUBS.stubs[name] = module
    return module


_stub("FoamApp").ActiveDocument = None
_gui = _stub("FoamGui")
if not hasattr(_gui, "Selection"):
    _gui.Selection = types.SimpleNamespace(getSelection=lambda: [], getSelectionEx=lambda: [])

with _STUBS:
    from Gui import commands as curated  # noqa: E402
    from Gui import commands_direct as direct  # noqa: E402
    from Gui import commands_support as support  # noqa: E402
    from Gui import drawing_panels as dp  # noqa: E402
    from Gui import drawing_panels_ext as dx  # noqa: E402
    from Gui import solid_options  # noqa: E402
    from Gui import structure  # noqa: E402
    from Gui import surface_d5_params as p5  # noqa: E402
    from Gui import toolmode  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _source(*parts):
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


def _block(text, start, end):
    begin = text.index(start)
    return text[begin:text.index(end, begin + len(start))]


class FaceEdits(unittest.TestCase):
    """BUG-3418: Pull Radius and Offset Face send Grow selection, Name and Relations to keep."""

    def test_picked_faces_and_defaults(self):
        got = direct.face_params("Box", [3], {"distance": 2.0, "intent": "Picked faces", "seed": "", "name": ""},
                                 "distance")
        self.assertEqual(got, {"base": "Box", "faces": [3], "distance": 2.0})

    def test_grow_selection_name_and_relations(self):
        got = direct.face_params("Cyl", [1], {"distance": 1.0, "intent": "Same radius", "seed": "Face1",
                                              "name": "Bore", "maintain_relations": True, "relations": ""},
                                 "distance")
        self.assertEqual((got["seed"], got["intent"], got["name"]), (1, "same_radius", "Bore"))
        self.assertNotIn("faces", got)
        self.assertNotIn("maintain_relations", got)

    def test_unticked_relations_are_sent(self):
        got = direct.face_params("Cyl", [1], {"distance": 1.0, "maintain_relations": False, "relations": ""},
                                 "distance")
        self.assertIs(got["maintain_relations"], False)

    def test_the_panels_offer_the_fields(self):
        body = _source("Gui", "commands.py")
        radius = _block(body, "class PullRadius", "class MoveFace")
        offset = _block(body, "class OffsetFace", "class Fill(")
        for block in (radius, offset):
            self.assertIn("grow_fields(faces)", block)
            self.assertIn("name_field()", block)
            self.assertIn("face_params(", block)
        self.assertIn("relation_fields()[1]", radius)


class NameFields(unittest.TestCase):
    """BUG-3418: Shell, Mirror, Combine, Draft, Hole and Pad / Pocket name what they make."""

    def test_combine_fields_and_requests(self):
        for tools in ((), ("B", "C")):
            names = [f.name for f in direct.combine_fields("Merge", True, False, tools)]
            self.assertIn("name", names)
        op, params = direct.combine_request({"operation": "Subtract", "name": "Cut1"}, "A", "B")
        self.assertEqual((op, params["name"]), ("DIRECT.COMBINE.SUBTRACT", "Cut1"))
        op, params = direct.combine_request({"operation": "Merge", "name": "  "}, "A", "B")
        self.assertNotIn("name", params)
        op, params = direct.combine_request({"operation": "Merge", "name": "M", "body_merge": True}, "A", "B")
        self.assertEqual((op, params["name"]), ("CAD.BODY.MERGE", "M"))

    def test_multi_tool_names(self):
        (_op, params), = direct.combine_requests({"operation": "Merge", "name": "All"}, "A", ["B", "C"])
        self.assertEqual(params["name"], "All")

    def test_draft_name(self):
        values = {"faces": ("Box.Face1",), "neutral_face": "Box.Face5", "angle": 2.0, "name": ""}
        self.assertNotIn("name", direct._draft_params(values, "Box"))
        self.assertEqual(direct._draft_params(dict(values, name="D1"), "Box")["name"], "D1")

    def test_pad_and_pocket_name(self):
        for kind in ("pad", "pocket"):
            self.assertIn("name", [f.name for f in solid_options.fields(kind)])
            self.assertIn("name", solid_options.visible_fields(kind, {"end_condition": "Dimension"}))
        values = {"end_condition": "Dimension", "length": 10.0, "name": "Boss1"}
        self.assertEqual(solid_options.build_params("pad", values)["name"], "Boss1")
        self.assertNotIn("name", solid_options.build_params("pad", dict(values, name="")))

    def test_shell_hole_mirror_offer_name(self):
        body = _source("Gui", "commands.py")
        self.assertIn("name_field(),  # BUG-3418", _block(body, "class Shell", "\nclass "))
        hole = _block(body, "class Hole(", "\nclass ")
        self.assertIn('OptionField("name"', hole)
        self.assertIn('payload["name"]', hole)
        mirror = _block(body, "class Mirror(", "\ndef _named")
        self.assertIn('OptionField("pivot"', mirror)
        self.assertIn('OptionField("name"', mirror)


class Patterns(unittest.TestCase):
    """BUG-3418: what the picked faces make, and variable spacing in the second direction."""

    def test_feature(self):
        self.assertEqual(curated.PATTERN_FEATURES, ("Auto", "Boss", "Pocket"))
        self.assertEqual(curated.pattern_feature({"feature": "Pocket"}, True), {"feature": "pocket"})
        self.assertEqual(curated.pattern_feature({"feature": "Auto"}, True), {})
        self.assertEqual(curated.pattern_feature({"feature": "Boss"}, False), {})

    def test_panels(self):
        body = _source("Gui", "commands.py")
        linear = _block(body, "class PatternLinear", "class PatternCircular")
        circular = _block(body, "class PatternCircular", "class PatternDriven")
        self.assertIn('"spacings2"', linear)
        self.assertIn("pattern_feature_field()", linear)
        self.assertIn('pattern_feature_field("Instances")', circular)
        self.assertEqual([float(q.value) for q in curated.pattern_spacings("5; 7", "Variable spacing 2")], [5.0, 7.0])


class SurfaceFromCurves(unittest.TestCase):
    """BUG-3376: the Network build sends the chosen fill type."""

    def test_fill_type(self):
        picks = [("A", "Edge1", None), ("B", "Edge1", None), ("C", "Edge1", None)]
        op, payload, _ = p5.from_curves(picks, {"build": "Network", "fill_type": "Coons"}, None)
        self.assertEqual((op, payload["fill_type"]), ("CAD.SURFACE.NETWORK", "coons"))
        _op, payload, _ = p5.from_curves(picks, {"build": "Network"}, None)
        self.assertEqual(payload["fill_type"], "stretch")
        self.assertIn('OptionField("fill_type"', _block(_source("Gui", "commands_surface_d5.py"),
                                                        "class SurfaceFromCurves", "def payload"))


class Drawing(unittest.TestCase):
    """BUG-3393 / BUG-3392."""

    def test_broken_span_follows_the_part(self):
        self.assertEqual(dx.broken_span(50.0), (15.0, 35.0))
        self.assertIsNone(dx.broken_span(0))
        box = (0.0, -80.0, 0.0, 50.0, -60.0, 10.0)
        geometry = {"box": box, "direction": (0.0, -1.0, 0.0), "xdirection": (1.0, 0.0, 0.0)}
        self.assertAlmostEqual(dx.break_length(geometry, "horizontal"), 50.0)
        self.assertAlmostEqual(dx.break_length(geometry, "vertical"), 10.0)
        start, end = (f for f in dx.panel_fields("broken") if f["name"] in ("start", "end"))
        self.assertFalse(start["remember"] or end["remember"])

    def test_revision_table_place(self):
        names = [f["name"] for f in dx.annotate_fields("revision")]
        self.assertIn("x", names)
        self.assertIn("y", names)

    def test_make_drawing_source(self):
        source = next(f for f in dx.panel_fields("make") if f["name"] == "source")
        self.assertEqual((source["kind"], source["default"]), ("pick", "@sources"))
        got = dx.build_params("make", {"source": ("XB", "XC.Face1"), "template": "A4_Landscape"}, ("Other",))
        self.assertEqual(got["source"], ["XB", "XC"])
        self.assertEqual(dx.build_params("make", {"source": ()}, ("Other",))["source"], ["Other"])

    def test_base_view_and_title_block(self):
        self.assertEqual(dp.picked_sources(("A", "B.Face2", "A", "")), ["A", "B"])
        self.assertEqual(dp.picked_sources("C"), ["C"])
        body = _source("Gui", "drawing_panels.py")
        self.assertIn('OptionField("source", "Draw", "pick"', _block(body, "def open_base_view", "def _sources_box"))
        self.assertIn("OptionField(TITLE_BLOCK_SHEET", _block(body, "def open_title_block", "def open_base_view"))
        self.assertIn("_follow_break_span", _source("Gui", "drawing_panels_ext.py"))


class SupportAndUnderlay(unittest.TestCase):
    """BUG-3324."""

    def test_start_folder(self):
        isdir = {"R", "G"}.__contains__
        self.assertEqual(support.support_start_folder("R", "G", "D", isdir), "R")
        self.assertEqual(support.support_start_folder("", "G", "D", isdir), "G")
        self.assertEqual(support.support_start_folder("gone", "", "D", isdir), "D")
        self.assertNotIn('Path.home() / "Documents" / f"FoamCAD-support', _source("Gui", "commands_support.py"))

    def test_underlay_name(self):
        panel = _block(_source("Gui", "commands.py"), "def underlay_panel", "\nclass ")
        self.assertIn('OptionField("name"', panel)
        self.assertIn('changed["name"]', panel)


class Layers(unittest.TestCase):
    """BUG-3366."""

    @staticmethod
    def _obj(name, kind, group=()):
        return types.SimpleNamespace(Name=name, Proxy=types.SimpleNamespace(Type=kind),
                                     Group=[types.SimpleNamespace(Name=g) for g in group])

    def test_last_layer_takes_its_folder(self):
        objects = [self._obj("Layer", "Layer"), self._obj("LayerContainer", "LayerContainer", ("Layer",))]
        self.assertEqual(structure.layer_delete_objects("Layer", objects), ["Layer", "LayerContainer"])
        objects = [self._obj("LayerContainer", "LayerContainer", ("Layer", "Layer001"))]
        self.assertEqual(structure.layer_delete_objects("Layer", objects), ["Layer"])

    def test_space_toggles(self):
        self.assertTrue(structure.layer_key_toggles(0x20, True))
        self.assertTrue(structure.layer_key_toggles(0x01010000, True))
        self.assertFalse(structure.layer_key_toggles(0x20, False))
        self.assertFalse(structure.layer_key_toggles(0x41, True))

    def test_chosen_row_is_a_selected_row(self):
        action = _block(_source("Gui", "structure.py"), "def _layer_action", "def _layer_add")
        self.assertIn("selectedItems()", action)
        self.assertNotIn("widget.currentItem()", action)


class DialogFields(unittest.TestCase):
    """BUG-3369: ui_state lists a dialog's controls, named by their option field where they have one."""

    def test_dialog_reports_fields(self):
        body = _source("Gui", "input_tools.py")
        dialog = _block(body, "def _dialog", "\ndef ")
        self.assertIn('out["fields"]', dialog)
        self.assertIn("def _owner_field", body)


class ArmedPickOpensForm(unittest.TestCase):
    """BUG-3376 (T270 / T278 / T294): armed with nothing picked, the pick opens the tool's panel."""

    def test_pick_opens_the_form(self):
        for command in ("FoamCAD_CurveIso", "FoamCAD_CurveMeshSection", "FoamCAD_Sketch3DEdit",
                        "FoamCAD_SurfaceExtend", "FoamCAD_SurfaceDeleteFace"):  # PLAN-027 BUG-3898
            self.assertTrue(toolmode.opens_form(command), command)
            self.assertTrue(toolmode.refires_on_pick(True, False, toolmode.opens_form(command), False), command)


if __name__ == "__main__":
    unittest.main()
