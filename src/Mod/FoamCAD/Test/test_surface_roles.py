# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A4-03 / A4-02: Surface tools read their picks into labelled slots that can be re-picked.

The two-input Surface tools (Project, Intersect, Trim, Match, Deviation, Trim Curve, Two-Rail Sweep, Ruled,
Surface from Profile) read the selection once, by click order, with no way to see or change which pick
was the curve and which the target. Each now declares roles; `assign_roles` fills them from the
selection in pick order and `role_picks` rebuilds the picks the payload builders read from the slots.
Surface from Curves arms on an empty selection instead of refusing. Source-level checks of the
declarations stand in for the GUI modules, which need the application to import.
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "Gui"))

import surface_params as sp  # noqa: E402

PROJECT = (("curve", "Curve", ("Edge", "Body"), 1), ("targets", "Onto", ("Face", "Body", "Edge"), 0))
TRIM = (("target", "Trim", ("Face", "Body"), 0), ("tool", "With", ("Face", "Edge", "Body"), 0))
SWEEP2 = (("profile", "Profile", ("Edge", "Body"), 1), ("rail1", "Rail 1", ("Edge", "Body"), 1),
          ("rail2", "Rail 2", ("Edge", "Body"), 1))


class TestAssign(unittest.TestCase):
    def test_project_curve_then_targets(self):
        picks = [("Sketch", "Edge1", None), ("Box", "Face6", None), ("Box", "Face2", None)]
        self.assertEqual(sp.assign_roles(PROJECT, picks),
                         {"curve": ("Sketch.Edge1",), "targets": ("Box.Face6", "Box.Face2")})

    def test_a_face_picked_first_skips_the_curve_slot(self):
        # A face cannot be the curve: it goes to Onto, and Curve is left for the user to pick.
        self.assertEqual(sp.assign_roles(PROJECT, [("Box", "Face6", None)]),
                         {"curve": (), "targets": ("Box.Face6",)})

    def test_trim_target_keeps_to_one_object(self):
        picks = [("Shell", "Face1", None), ("Shell", "Face2", None), ("Cutter", "Face1", None),
                 ("Cutter", "Edge3", None)]
        self.assertEqual(sp.assign_roles(TRIM, picks),
                         {"target": ("Shell.Face1", "Shell.Face2"), "tool": ("Cutter.Face1", "Cutter.Edge3")})

    def test_rails_in_order_and_whole_curve_objects(self):
        picks = [("P", "", None), ("R", "Edge1", None), ("S", "Edge1", None), ("T", "Edge1", None)]
        self.assertEqual(sp.assign_roles(SWEEP2, picks),
                         {"profile": ("P",), "rail1": ("R.Edge1",), "rail2": ("S.Edge1",)})

    def test_empty_selection_leaves_every_slot_empty(self):
        self.assertEqual(sp.assign_roles(SWEEP2, []), {"profile": (), "rail1": (), "rail2": ()})


class TestRebuild(unittest.TestCase):
    def test_slots_rebuild_the_pick_order_the_builders_read(self):
        # Re-picked in the form: the target before the curve. Order follows the roles, not the clicks.
        values = {"curve": "Sketch.Edge1", "targets": ("Box.Face6",), "mode": "Direction", "direction": "-Z"}
        picks = sp.role_picks(PROJECT, values)
        self.assertEqual(picks, [("Sketch", "Edge1", None), ("Box", "Face6", None)])
        self.assertEqual(sp.project(picks, values)["source"], "Sketch.Edge1")

    def test_a_picked_point_survives_for_keep_and_discard(self):
        original = [("Shell", "Face1", (1.0, 2.0, 3.0)), ("Cutter", "Face1", None)]
        values = {"target": ("Shell.Face1",), "tool": ("Cutter.Face1",)}
        self.assertEqual(sp.role_picks(TRIM, values, original)[0], ("Shell", "Face1", (1.0, 2.0, 3.0)))

    def test_an_empty_slot_reads_as_missing_and_the_builder_says_so(self):
        values = {"profile": "P", "rail1": "", "rail2": "S.Edge1", "stations": 33, "tolerance": 0.05}
        picks = sp.role_picks(SWEEP2, values)
        self.assertEqual(len(picks), 2)


def _class_attrs(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            out[node.name] = {t.id: stmt.value for stmt in node.body if isinstance(stmt, ast.Assign)
                              for t in stmt.targets if isinstance(t, ast.Name)}
    return out


class TestDeclarations(unittest.TestCase):
    def test_every_two_input_tool_declares_its_roles(self):
        gui = HERE / "Gui"
        classes = {}
        for name in ("commands_surface.py", "commands_surface_d5.py", "commands_surface_b3.py"):
            classes.update(_class_attrs(gui / name))
        for tool in ("CurveProject", "CurveIntersect", "SurfaceTrim", "SurfaceMatch", "SurfaceDeviation",
                     "CurveTrim", "SurfaceSweep2", "SurfaceRuled", "SurfaceProfile"):
            self.assertIn("roles", classes[tool], tool)
            roles = ast.literal_eval(classes[tool]["roles"])
            self.assertGreaterEqual(len(roles), 2, tool)
            for name, label, kinds, limit in roles:
                self.assertTrue(set(kinds) <= {"Face", "Edge", "Vertex", "Body"}, (tool, kinds))
                self.assertIn(limit, (0, 1, 2, 3), tool)

    def test_surface_from_curves_arms_on_an_empty_selection(self):
        source = (HERE / "Gui" / "commands_surface_d5.py").read_text(encoding="utf-8")
        start = source.index("class SurfaceFromCurves")
        body = source[start:source.index("\nclass ", start + 10)]
        self.assertIn("_arm_tool(self)", body)
        self.assertIn("pick_kinds", body)


def _field_kinds(path, cls):
    """{field name: kind} of the OptionField calls in class *cls* (kind positional 3rd or kind=)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls)
    out = {}
    for call in ast.walk(node):
        if isinstance(call, ast.Call) and getattr(call.func, "id", "") == "OptionField":
            kind = call.args[2].value if len(call.args) > 2 else "length"
            kind = next((k.value.value for k in call.keywords if k.arg == "kind"), kind)
            kinds = next((ast.literal_eval(k.value) for k in call.keywords if k.arg == "kinds"), ())
            out[call.args[0].value] = (kind, tuple(kinds))
    return out


class TestDirectionAndPointFields(unittest.TestCase):
    """PLAN-021 A4-09 / A4-08: directions are 2B's direction field (axis, picked edge or face, flip);
    centre and target points are 2B's point field (a picked vertex or point on the model, or typed)."""

    def test_field_tables(self):
        gui = HERE / "Gui" / "commands_surface.py"
        direction, point = ("direction", ()), ("pick", ("Point",))
        expected = {
            "CurveHelix": {"axis": direction},
            "CurveProject": {"direction": direction, "target_direction": direction},
            "SurfaceTrim": {"direction": direction, "project": ("bool", ())},
            "SurfaceExtend": {"to_point": point},
            "SurfaceTransform": {"axis": direction, "center": point, "center_at": ("bool", ())},
            "SurfaceDeform": {"axis": direction, "direction": direction, "center": point,
                              "center_at": ("bool", ())},
        }
        for cls, fields in expected.items():
            kinds = _field_kinds(gui, cls)
            for name, kind in fields.items():
                self.assertEqual(kinds.get(name), kind, (cls, name))

    def test_direction_of_takes_a_vector_or_an_axis_name(self):
        self.assertEqual(sp.direction_of((0.0, 0.6, 0.8)), [0.0, 0.6, 0.8])
        self.assertEqual(sp.direction_of("-Z"), [0.0, 0.0, -1.0])
        self.assertEqual(sp.direction_of("+X"), [1.0, 0.0, 0.0])

    def test_point_of_takes_a_point_text_or_nothing(self):
        self.assertEqual([c.value for c in sp.point_of((1, 2, 3), "Point")], [1.0, 2.0, 3.0])
        self.assertEqual([c.value for c in sp.point_of("4, 5, 6", "Point")], [4.0, 5.0, 6.0])
        self.assertIsNone(sp.point_of("", "Point"))
        with self.assertRaises(ValueError):
            sp.point_of((1, 2), "Point")

    def test_transform_centre_only_when_ticked(self):
        picks = [("Shell", "Face1", None)]
        values = {"mode": "Rotate", "copy": False, "angle": 30.0, "axis": (0.0, 0.0, 1.0),
                  "center_at": False, "center": (5.0, 5.0, 0.0)}
        self.assertNotIn("center", sp.surface_transform(picks, values))
        payload = sp.surface_transform(picks, dict(values, center_at=True))
        self.assertEqual([c.value for c in payload["center"]], [5.0, 5.0, 0.0])
        self.assertEqual(payload["axis"], [0.0, 0.0, 1.0])

    def test_bend_refuses_a_direction_parallel_to_the_axis(self):
        values = {"mode": "Bend", "tolerance": 0.01, "angle": 30.0, "length": 100.0, "axis": (0.0, 0.0, 1.0),
                  "direction": (0.0, 0.0, -2.0), "center_at": False, "center": (0, 0, 0)}
        with self.assertRaises(ValueError):
            sp.surface_deform([("Shell", "Face1", None)], values)
        payload = sp.surface_deform([("Shell", "Face1", None)], dict(values, direction=(1.0, 0.0, 0.0)))
        self.assertEqual(payload["direction"], [1.0, 0.0, 0.0])

    def test_extend_to_a_picked_point(self):
        values = {"mode": "Natural", "until": "Point", "to_point": (1.0, 2.0, 3.0), "length": 10.0}
        payload = sp.extend([("Shell", "Edge2", None)], values)
        self.assertEqual([c.value for c in payload["to_point"]], [1.0, 2.0, 3.0])

    def test_trim_projects_only_when_asked(self):
        picks = [("Shell", "Face1", None), ("Cutter", "Edge1", None)]
        base = {"mode": "Split", "mutual": False, "points": ""}
        self.assertNotIn("direction", sp.trim(picks, dict(base, direction="Normal")))
        self.assertEqual(sp.trim(picks, dict(base, direction=(0.0, -1.0, 0.0)))["direction"], [0.0, -1.0, 0.0])



class TestContinuityIsOneTable(unittest.TestCase):
    """PLAN-021 A4-21: Continuity (Surface tab) and the Quality Report run the same continuity analysis; the
    thresholds they share are one field table (`commands_quality.seam_fields`)."""

    def test_the_shared_field_tables_are_equal(self):
        sys.path.insert(0, str(HERE / "Test"))
        from test_mcp_coverage import option_rows  # noqa: PLC0415 - the MCP tracer reads both tools' fields

        def table(command):
            return {(r["field"], r["field_kind"]) for r in option_rows()
                    if r["command"] == command and r["side"] == "gui_option"}

        quality = _class_attrs(HERE / "Gui" / "commands_quality.py")
        seam = next(ast.literal_eval(n.value) for n in ast.parse(
            (HERE / "Gui" / "commands_quality.py").read_text(encoding="utf-8")).body
            if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "SEAM_FIELDS")
        continuity = table("SurfaceContinuity")
        self.assertEqual({name for name, _kind in continuity}, set(seam))
        self.assertEqual(continuity, {row for row in table("QualityReport") if row[0] in seam})
        self.assertIn("QualityReport", quality)
        source = (HERE / "Gui" / "commands_surface.py").read_text(encoding="utf-8")
        body = source[source.index("class SurfaceContinuity"):source.index("class SurfaceDeviation")]
        self.assertNotIn("OptionField(", body)


class TestRecordedReEdit(unittest.TestCase):
    """PLAN-021 A2-07 / A4-11: a recorded Surface result re-opens with its stored values (3A's editor)."""

    def test_every_recorded_surface_op_is_registered(self):
        from foamcad.cad.replay_feature import RECORDED_OPERATIONS
        from ribbon_spec import TAB_BY_LABEL, iter_buttons
        surface = [b.facade for tab, _g, b in iter_buttons() if tab is TAB_BY_LABEL["Surface"]]
        ops = sp.surface_edit_ops(surface, RECORDED_OPERATIONS)
        self.assertIn("CAD.SURFACE.TRIM", ops)
        self.assertNotIn("CAD.HOLE", ops)   # 3A's own registration
        self.assertTrue(set(ops) <= set(RECORDED_OPERATIONS))
        source = (HERE / "Gui" / "commands_surface.py").read_text(encoding="utf-8")
        self.assertIn("fe.register_editor(op, names, sp.reference_params(declared.SPEC[op]), open_surface_edit)",
                      source)

    def test_references_come_from_the_declared_types(self):
        from foamcad.facade import params
        self.assertEqual(set(sp.reference_params(params.SPEC["CAD.SURFACE.TRIM"])), {"target", "tool"})
        self.assertIn("to_point", sp.reference_params(params.SPEC["CAD.SURFACE.EXTEND"]))

    def test_record_to_fields_and_back(self):
        record = {"target": ["Shell.Face1"], "tool": ["Cutter.Edge1"], "mutual": False, "direction": [0, 0, -1],
                  "keep": [[1.0, 2.0, 3.0]], "length": sp.Quantity(5.0, "mm"), "to_point": [sp.Quantity(1.0, "mm"),
                  sp.Quantity(2.0, "mm"), sp.Quantity(3.0, "mm")], "edge": "Shell.Edge2", "name": "Trim"}
        plan = sp.edit_plan(record, ("target", "tool", "edge", "to_point"))
        kinds = {name: (kind, default, limit) for name, kind, default, limit in plan}
        self.assertEqual(kinds["target"], ("pick", ("Shell.Face1",), 0))
        self.assertEqual(kinds["edge"], ("pick", "Shell.Edge2", 1))
        self.assertEqual(kinds["direction"], ("direction", (0.0, 0.0, -1.0), None))
        self.assertEqual(kinds["to_point"], ("point", (1.0, 2.0, 3.0), None))
        self.assertEqual(kinds["length"], ("length", 5.0, None))
        self.assertNotIn("keep", kinds)   # a point list stays as stored
        self.assertNotIn("name", kinds)
        values = {"target": ("Shell.Face1", "Shell.Face2"), "tool": ("Cutter.Edge1",), "edge": "Shell.Edge3",
                  "mutual": True, "direction": (0.0, 1.0, 0.0), "to_point": (4.0, 5.0, 6.0), "length": 7.5}
        out = sp.edit_params(plan, record, values)
        self.assertEqual(out["target"], ["Shell.Face1", "Shell.Face2"])
        self.assertEqual(out["edge"], "Shell.Edge3")
        self.assertEqual(out["direction"], [0.0, 1.0, 0.0])
        self.assertEqual([c.value for c in out["to_point"]], [4.0, 5.0, 6.0])
        self.assertEqual((out["length"].value, out["length"].unit), (7.5, "mm"))
        self.assertEqual(out["keep"], [[1.0, 2.0, 3.0]])
        self.assertIs(out["mutual"], True)


class TestUnitAwareReaders(unittest.TestCase):
    """BUG-2427: readers that took ``.value`` read a cm or rad entry as mm or deg; they use ``float()`` now."""

    def test_length_reader_is_mm(self):
        self.assertEqual(sp._length(sp.Quantity(2.0, "cm")), 20.0)
        self.assertEqual(sp._length(3.0), 3.0)

    def test_re_edit_keeps_a_cm_record_and_a_cm_entry(self):
        record = {"length": sp.Quantity(2.0, "cm"), "to_point": [sp.Quantity(1.0, "cm")] * 3}
        plan = sp.edit_plan(record, ())
        kinds = {name: (kind, default) for name, kind, default, _limit in plan}
        self.assertEqual(kinds["length"], ("length", 20.0))         # the field opens in mm
        self.assertEqual(kinds["to_point"], ("point", (10.0, 10.0, 10.0)))
        out = sp.edit_params(plan, record, {"length": sp.Quantity(3.0, "cm"), "to_point": (10.0, 10.0, 10.0)})
        self.assertEqual(float(out["length"]), 30.0)                # the entry's own unit is kept
        self.assertEqual(float(sp.edit_params(plan, record, {"length": 7.0, "to_point": (0, 0, 0)})["length"]), 7.0)

    def test_draft_analysis_angles_in_degrees(self):
        import math
        source = (HERE / "Gui" / "commands_datum_analysis.py").read_text(encoding="utf-8")
        start = source.index("def _deg(value):")
        namespace = {"Quantity": sp.Quantity}
        exec(source[start:source.index("\n\n\n", start)], namespace)  # noqa: S102 - the module needs the GUI
        self.assertAlmostEqual(namespace["_deg"](sp.Quantity(math.pi / 2, "rad")).value, 90.0)
        self.assertAlmostEqual(namespace["_deg"](sp.Quantity(3.0, "deg")).value, 3.0)
        self.assertAlmostEqual(namespace["_deg"](1.5).value, 1.5)

if __name__ == "__main__":
    unittest.main()
