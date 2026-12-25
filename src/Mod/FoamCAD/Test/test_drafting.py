# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-6 (C1): the Drafting tab -- every button is a real stock Draft command or a routed FoamCAD command, every
DRAFT.* operation is declared, specified and in the capability matrix, and the converter panel's parameter
builder refuses what the facade would. Plain CPython (no FoamCAD)."""

from __future__ import annotations

import csv
import re
import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from Gui import ribbon_spec  # noqa: E402
from Gui.icon_map import ICON_MAP, missing_source_icons  # noqa: E402
from foamcad.facade.param_spec import SPEC  # noqa: E402
from foamcad.facade.params import DECLARED  # noqa: E402

DRAFT_TOOLS = MODULE.parents[1] / "Mod" / "Draft" / "draftguitools"
OPS = ("DRAFT.DRAW", "DRAFT.MODIFY", "DRAFT.SKETCH.BRIDGE", "DRAFT.LAYER", "DRAFT.HATCH")


def stock_draft_commands():
    names = set()
    for path in DRAFT_TOOLS.glob("*.py"):
        names.update(re.findall(r"addCommand\(\s*[\"'](Draft_\w+)[\"']", path.read_text(encoding="utf-8")))
    return names


class DraftingSelectionContextTests(unittest.TestCase):
    """BUG-991: Drafting buttons that act on a selection enable from the selected object kinds."""

    def kinds(self, proxy="", type_id="Part::Feature", shape=True):
        return ribbon_spec.draft_object_kinds(proxy, type_id, shape)

    def test_every_gated_button_is_on_the_drafting_tab(self):
        actions = {b.action for g in ribbon_spec.TAB_BY_LABEL["Drafting"].groups for t in g.buttons for b in (t, *t.menu)}
        self.assertLessEqual(set(ribbon_spec.DRAFT_SELECTION_NEEDS), actions)

    def test_split_needs_a_wire(self):
        reason = ribbon_spec.draft_selection_reason
        self.assertIn("select a wire", reason("Draft_Split", []))
        self.assertIn("no wire", reason("Draft_Split", [self.kinds("Circle")]))
        self.assertEqual(reason("Draft_Split", [self.kinds("Wire")]), "")
        self.assertEqual(reason("Draft_Split", [self.kinds("Circle"), self.kinds("BezCurve")]), "")

    def test_shape_tools_accept_any_geometry_and_refuse_empty_selection(self):
        reason = ribbon_spec.draft_selection_reason
        self.assertEqual(reason("Draft_Upgrade", [self.kinds("")]), "")
        self.assertNotEqual(reason("Draft_Downgrade", []), "")
        self.assertNotEqual(reason("Draft_Upgrade", [self.kinds("", "App::Annotation", False)]), "")

    def test_sketch_and_dimension_kinds(self):
        self.assertIn("sketch", self.kinds("", "Sketcher::SketchObject"))
        self.assertIn("dimension", self.kinds("LinearDimension", "App::FeaturePython", False))
        self.assertEqual(ribbon_spec.draft_selection_reason("Draft_Stretch", [self.kinds("", "Sketcher::SketchObject")]), "")

    def test_draw_tools_are_never_gated(self):
        self.assertEqual(ribbon_spec.draft_selection_reason("Draft_Line", []), "")
        self.assertEqual(ribbon_spec.draft_selection_reason("Draft_Dimension", []), "")


class DraftingTabTests(unittest.TestCase):
    def setUp(self):
        self.tab = ribbon_spec.TAB_BY_LABEL["Drafting"]
        self.buttons = [(g.label, b) for g in self.tab.groups for b in g.buttons]
        self.flat = [x for _, b in self.buttons for x in (b, *b.menu)]

    def test_tab_follows_drawing_and_has_the_planned_groups(self):
        order = ribbon_spec.TAB_ORDER
        self.assertEqual(order.index("Drafting"), order.index("Drawing") + 1)
        self.assertEqual([g.label for g in self.tab.groups],
                         ["Draw", "Modify", "Annotate", "Layers", "Snap", "Sketch Bridge"])

    def test_every_native_button_is_a_real_stock_draft_command(self):
        stock = stock_draft_commands()
        self.assertGreater(len(stock), 60)
        # Draft_ToggleGrid is registered by gui_grid, Draft_Layer by gui_layers: both found by the same scan.
        for button in self.flat:
            if button.status == "native":
                self.assertIn(button.action, stock, f"{button.label}: {button.action} is not a Draft command")

    def test_every_foamcad_button_routes_to_a_declared_operation(self):
        for button in self.flat:
            if button.status != "native":
                self.assertIn(button.facade, DECLARED, button.label)
                self.assertTrue(button.action.startswith("FoamCAD_"))

    def test_icons_are_stock_draft_art_and_exist(self):
        for button in self.flat:
            self.assertIn(button.icon, ICON_MAP, button.label)
        self.assertEqual({k: v for k, v in missing_source_icons().items() if k.startswith("df")}, {})

    def test_snap_strip_has_the_snaps_a_draughtsman_reaches_for(self):
        snap = {b.action for g, b in self.buttons if g == "Snap"} | {m.action for g, b in self.buttons if g == "Snap" for m in b.menu}
        for name in ("Endpoint", "Midpoint", "Center", "Intersection", "Perpendicular", "Near", "Ortho", "Angle"):
            self.assertIn("Draft_Snap_" + name, snap)

    def test_labels_are_unique_within_the_tab(self):
        labels = [b.label for b in self.flat]
        self.assertEqual(len(labels), len(set(labels)))


class DraftOperationTests(unittest.TestCase):
    def test_operations_are_declared_specified_and_in_the_matrix(self):
        rows = {r["operation_id"]: r for r in csv.DictReader(
            (MODULE / "Resources" / "capability-assurance-matrix.csv").open(encoding="utf-8", newline=""))}
        for op in OPS:
            self.assertIn(op, DECLARED, op)
            self.assertIn(op, SPEC, op)
            self.assertIn(op, rows, op)
            self.assertEqual(rows[op]["gui"], "required")

    def test_handler_table_matches_the_operations(self):
        from foamcad.cad.draft_2d import DRAFT_HANDLERS

        self.assertEqual(set(DRAFT_HANDLERS), set(OPS))

    def test_enums_read_the_handlers_own_tables(self):
        from foamcad.cad import draft_2d as D

        self.assertIn("rectangle", D.DRAW_KINDS)
        self.assertEqual(set(SPEC["DRAFT.MODIFY"]) & {"action"}, {"action"})
        for action in D.MODIFY_ACTIONS:
            self.assertTrue(action)
        self.assertEqual(set(D.BRIDGE_DIRECTIONS), {"to_sketch", "to_draft"})

    def test_fillet_delete_is_declared_off_by_default_and_reaches_make_fillet(self):
        """PLAN-021 A3-24: the Fillet card's "Delete original objects" is DRAFT.MODIFY ``delete``."""
        spec = SPEC["DRAFT.MODIFY"]["delete"]
        self.assertEqual(spec.default, "False")
        self.assertIn("delete", DECLARED["DRAFT.MODIFY"])
        source = (MODULE / "foamcad" / "cad" / "draft_2d.py").read_text(encoding="utf-8")
        self.assertIn('bool(params.get("delete", False))))', source)  # make_fillet's 4th argument
        stock = (MODULE.parents[1] / "Mod" / "Draft" / "draftmake" / "make_fillet.py").read_text(encoding="utf-8")
        self.assertIn("def make_fillet(objs, radius=100, chamfer=False, delete=False):", stock)

    def test_hatch_patterns_are_the_drawing_hatch_table(self):
        from foamcad.cad import draft_2d as D
        from foamcad.drawing import model_ext

        self.assertIs(D.HATCH_PATTERNS, model_ext.HATCH_PATTERNS)


class BridgePanelTests(unittest.TestCase):
    def setUp(self):
        from Gui import drafting_panels as C

        self.C = C

    def test_selection_fills_in_and_options_pass_through(self):
        p = self.C.bridge_params("to_sketch", {"objects": "", "autoconstraints": False, "name": " Outline "}, ["Rectangle", "Wire"])
        self.assertEqual(p, {"direction": "to_sketch", "objects": ["Rectangle", "Wire"], "delete": False,
                             "autoconstraints": False, "name": "Outline"})

    def test_typed_names_beat_the_selection(self):
        p = self.C.bridge_params("to_draft", {"objects": "Sketch, Sketch001", "delete": True}, ["Other"])
        self.assertEqual(p, {"direction": "to_draft", "objects": ["Sketch", "Sketch001"], "delete": True})

    def test_nothing_selected_is_refused_with_what_to_do(self):
        with self.assertRaises(ValueError) as caught:
            self.C.bridge_params("to_sketch", {"objects": ""}, [])
        self.assertIn("select the Draft objects", str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            self.C.bridge_params("to_draft", {}, [])
        self.assertIn("select the sketch", str(caught.exception))

    def test_unknown_direction_is_refused(self):
        with self.assertRaises(ValueError):
            self.C.bridge_params("sideways", {}, ["A"])

    def test_a_bad_sketch_name_is_refused_beside_its_field(self):
        for bad in ("bad name", "1st", "a-b"):
            with self.assertRaises(self.C.FieldRefusal) as caught:
                self.C.bridge_params("to_sketch", {"objects": "", "name": bad}, ["Wire"])
            self.assertEqual(caught.exception.field, "name")
        self.assertIsNone(self.C.name_problem(""))
        self.assertIsNone(self.C.name_problem("Sketch_2"))

    def test_layer_choice_reaches_the_operation(self):
        layers = [("Layer", "Walls"), ("Layer001", "Doors")]
        choices = self.C.layer_choices(layers)
        self.assertEqual(choices, (self.C.NO_LAYER, "Walls", "Doors"))
        p = self.C.bridge_params("to_sketch", {"objects": "", "layer": "Doors"}, ["Wire"], layers)
        self.assertEqual(p["layer"], "Layer001")
        p = self.C.bridge_params("to_sketch", {"objects": "", "layer": self.C.NO_LAYER}, ["Wire"], layers)
        self.assertNotIn("layer", p)

    def test_duplicate_layer_labels_show_their_names(self):
        layers = [("Layer", "A"), ("Layer001", "A")]
        choices = self.C.layer_choices(layers)
        self.assertEqual(choices[1:], ("A (Layer)", "A (Layer001)"))
        self.assertEqual(self.C.layer_name("A (Layer001)", layers), "Layer001")


class TrimStretchRequestTests(unittest.TestCase):
    """BUG-990: the Trim/Extend and Stretch drags map onto DRAFT.MODIFY parameters."""

    def setUp(self):
        from Gui import drafting_panels as C
        self.C = C

    def test_extending_the_end_gives_a_positive_distance(self):
        old = [(0, 0, 0), (10, 0, 0)]
        self.assertEqual(self.C.trim_request(old, [(0, 0, 0), (14, 0, 0)]), ("end", 4.0))

    def test_trimming_the_start_gives_a_negative_distance(self):
        old = [(0, 0, 0), (10, 0, 0)]
        end, dist = self.C.trim_request(old, [(3, 0, 0), (10, 0, 0)])
        self.assertEqual(end, "start")
        self.assertAlmostEqual(dist, -3.0)

    def test_off_axis_or_interior_moves_stay_with_the_stock_tool(self):
        old = [(0, 0, 0), (5, 0, 0), (10, 0, 0)]
        self.assertIsNone(self.C.trim_request(old, [(0, 0, 0), (5, 1, 0), (10, 0, 0)]))
        self.assertIsNone(self.C.trim_request(old, [(0, 0, 0), (5, 0, 0), (10, 2, 0)]))
        self.assertIsNone(self.C.trim_request(old, old))

    def test_stretch_region_encloses_the_picked_points(self):
        region, delta = self.C.stretch_request([(1, 2, 0), (1, 5, 0)], (3, 0, 0))
        (x0, y0), (x1, y1) = region
        self.assertTrue(x0 < 1 < x1 and y0 < 2 and y1 > 5)
        self.assertEqual(delta, [3.0, 0.0, 0.0])

    def test_path_array_sends_the_picked_edges(self):  # BUG-4791
        from test_draft_helpers_install import _drafting_module  # noqa: PLC0415 - with stand-ins for the application
        path_array_params = _drafting_module()[0].path_array_params
        values = {"count": 4, "align": "Off (keep the base's orientation)", "link": True}
        params = path_array_params(values, "Peg", "Body", ["Edge2"])
        self.assertEqual((params["path"], params["path_edges"], params["link"]), ("Body", ["Edge2"], True))
        self.assertNotIn("path_edges", path_array_params(values, "Peg", "Body"))


class LayerLockTests(unittest.TestCase):
    """PLAN-021 layer lock: DRAFT.LAYER lock / unlock; DRAFT.MODIFY refuses a locked layer's objects."""

    class _Layer:
        def __init__(self, children=()):
            self.Name = self.Label = "Layer"
            self.Proxy = type("P", (), {"addObject": lambda *a: None})()
            self.Group, self.PropertiesList = list(children), ["Group"]

        def addProperty(self, kind, name, group, doc):  # noqa: N802 - FoamCAD API
            self.added = (kind, name, group)
            self.PropertiesList.append(name)
            setattr(self, name, False)

    def _ctx(self, command_id, **params):
        from types import SimpleNamespace  # noqa: PLC0415

        return SimpleNamespace(command=SimpleNamespace(command_id=command_id, params=params))

    def test_bug2398_an_agent_names_the_layer_on_each_draft_op(self):
        """BUG-2398: the GUI's current layer is session state; an MCP client sends `layer` with the op instead, and
        the object goes on that layer (a non-layer is refused)."""
        from types import SimpleNamespace  # noqa: PLC0415
        from unittest import mock  # noqa: PLC0415

        from foamcad.cad import draft_2d as D  # noqa: PLC0415
        from foamcad.cad.handlers import GeometryError  # noqa: PLC0415

        for op in ("DRAFT.DRAW", "DRAFT.HATCH", "DRAFT.MODIFY", "DRAFT.SKETCH.BRIDGE"):
            self.assertIn("layer", SPEC[op], op)
        layer, line = self._Layer(), SimpleNamespace(Name="Line")
        added = []
        layer.Proxy = SimpleNamespace(addObject=lambda target, obj: added.append((target, obj)))
        with mock.patch.object(D, "_object", return_value=layer):
            D._put_on_layer(self._ctx("DRAFT.DRAW", layer="Layer"), line)
        self.assertEqual(added, [(layer, line)])
        with mock.patch.object(D, "_object", return_value=SimpleNamespace(Name="Box", Proxy=None)), \
                self.assertRaisesRegex(GeometryError, "not a Draft layer"):
            D._put_on_layer(self._ctx("DRAFT.DRAW", layer="Box"), line)

    def test_lock_adds_the_state_once_and_unlock_clears_it(self):
        from unittest import mock  # noqa: PLC0415

        from foamcad.cad import draft_2d as D  # noqa: PLC0415

        layer = self._Layer()
        with mock.patch.object(D, "_draft"), mock.patch.object(D, "_doc"), \
                mock.patch.object(D, "_object", return_value=layer), mock.patch.object(D, "_finish") as finish:
            D.layer(self._ctx("DRAFT.LAYER", action="lock", layer="Layer"))
            self.assertEqual(layer.added, ("App::PropertyBool", "Locked", "Layer"))
            self.assertIs(layer.Locked, True)
            D.layer(self._ctx("DRAFT.LAYER", action="unlock", layer="Layer"))
            self.assertIs(layer.Locked, False)
            self.assertEqual(layer.PropertiesList.count("Locked"), 1)
        self.assertEqual([c.kwargs["action"] for c in finish.call_args_list], ["lock", "unlock"])
        self.assertIn("lock", SPEC["DRAFT.LAYER"]["action"].type.choices() if hasattr(
            SPEC["DRAFT.LAYER"]["action"].type, "choices") else D.LAYER_ACTIONS)

    def test_bug2913_layer_styling_is_refused_headless_and_kept_in_a_gui_session(self):
        """BUG-2913: Draft stores a layer's colours and width on its view provider only; headless they were
        accepted and lost. They are refused with the reason there, and passed on to Draft in a GUI session."""
        from types import SimpleNamespace  # noqa: PLC0415
        from unittest import mock  # noqa: PLC0415

        from foamcad.cad import draft_2d as D  # noqa: PLC0415
        from foamcad.cad.handlers import GeometryError  # noqa: PLC0415

        for gui in (False, True):
            draft = mock.Mock()
            with mock.patch.object(D, "_draft", return_value=draft), mock.patch.object(D, "_doc"),                     mock.patch.object(D, "_foamcad", return_value=SimpleNamespace(GuiUp=gui)),                     mock.patch.object(D, "_finish") as finish:
                if not gui:
                    with self.assertRaisesRegex(GeometryError, "line_color, line_width are display properties"):
                        D.layer(self._ctx("DRAFT.LAYER", name="Dims", line_color=[1, 0, 0], line_width=3))
                    draft.make_layer.assert_not_called()
                    D.layer(self._ctx("DRAFT.LAYER", name="Plain"))  # no styling asked: made headless
                    self.assertEqual(draft.make_layer.call_count, 1)
                else:
                    D.layer(self._ctx("DRAFT.LAYER", name="Dims", line_color=[1, 0, 0], line_width=3))
                    kwargs = draft.make_layer.call_args.kwargs
                    self.assertEqual((kwargs["line_color"], kwargs["line_width"]), ((1.0, 0.0, 0.0), 3.0))
                self.assertEqual(finish.call_count, 1)

    def test_modify_refuses_a_locked_layers_object_but_copies_it(self):
        from types import SimpleNamespace  # noqa: PLC0415
        from unittest import mock  # noqa: PLC0415

        from foamcad.cad import draft_2d as D  # noqa: PLC0415
        from foamcad.cad.handlers import GeometryError  # noqa: PLC0415

        line = SimpleNamespace(Name="Line", InList=[])
        layer = self._Layer([line])
        line.InList.append(layer)
        self.assertIsNone(D.locked_layer(line))  # never locked
        layer.PropertiesList.append("Locked")
        layer.Locked = True
        self.assertIs(D.locked_layer(line), layer)
        # BUG-2604: the layer's Group is a hidden link list, so the child has no InList entry (seen live on b8)
        hidden = SimpleNamespace(Name="Line001", InList=[])
        on_layer = self._Layer([hidden])
        on_layer.PropertiesList.append("Locked")
        on_layer.Locked = True
        hidden.Document = SimpleNamespace(Objects=[hidden, on_layer])
        self.assertIs(D.locked_layer(hidden), on_layer)
        on_layer.Locked = False
        self.assertIsNone(D.locked_layer(hidden))
        with mock.patch.object(D, "_draft"), mock.patch.object(D, "_foamcad"), \
                mock.patch.object(D, "_objects", return_value=[line]), \
                mock.patch.object(D, "_doc", side_effect=[None, None, AssertionError("past the lock check")]):
            with self.assertRaisesRegex(GeometryError, "locked layer"):
                D.modify(self._ctx("DRAFT.MODIFY", action="move", objects=["Line"]))
            with self.assertRaises(AssertionError):  # a copy goes on past the check
                D.modify(self._ctx("DRAFT.MODIFY", action="move", objects=["Line"], copy=True))

    def test_the_gui_reads_which_children_are_pickable(self):
        from types import SimpleNamespace  # noqa: PLC0415

        from Gui.drafting_panels import layer_lock_states  # noqa: PLC0415

        a, b, c = (SimpleNamespace(Name=n) for n in "ABC")
        locked, open_, never = self._Layer([a]), self._Layer([b]), self._Layer([c])
        locked.PropertiesList.append("Locked")
        open_.PropertiesList.append("Locked")
        locked.Locked, open_.Locked = True, False
        self.assertEqual(layer_lock_states([locked, open_, never, a]), {"A": False, "B": True})


if __name__ == "__main__":
    unittest.main()
