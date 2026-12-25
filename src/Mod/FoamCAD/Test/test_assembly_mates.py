# SPDX-License-Identifier: LGPL-2.1-or-later
"""A8 (AS-1, AS-2, AS-5..AS-11): pure logic of mates and assembly tools, plus registration.

Plain CPython, no FoamCAD: inference, native mapping, limits, pattern placements,
explode-step progress, indented/flat BOM and registration in the facade tables.
"""

import csv
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from foamcad.cad import assembly_mates as M  # noqa: E402
from foamcad.cad import assembly_tools as T  # noqa: E402

PLANE_Z = M.describe_kind("plane", (0, 0, 0), (0, 0, 1))
PLANE_Z2 = M.describe_kind("plane", (0, 0, 5), (0, 0, -1))
PLANE_X = M.describe_kind("plane", (0, 0, 0), (1, 0, 0))
PLANE_45 = M.describe_kind("plane", (0, 0, 0), (0, 0.7071067811865476, 0.7071067811865476))
CYL_Z = M.describe_kind("cylinder", (0, 0, 0), (0, 0, 1), 3.0)
CYL_Z_OFF = M.describe_kind("cylinder", (10, 0, 0), (0, 0, 1), 3.0)
CYL_X = M.describe_kind("cylinder", (0, 0, 0), (1, 0, 0), 3.0)
SPHERE = M.describe_kind("sphere", (0, 0, 0), None, 4.0)
POINT = M.describe_kind("point", (1, 2, 3))
LINE_X = M.describe_kind("line", (0, 0, 0), (1, 0, 0))
LINE_X2 = M.describe_kind("line", (0, 5, 0), (1, 0, 0))
LINE_Y = M.describe_kind("line", (0, 0, 0), (0, 1, 0))
COMPONENT = M.describe_kind("component")


class MateInference(unittest.TestCase):
    def infer(self, a, b):
        return M.infer_mate(a, b)

    def test_parallel_planes_are_coincident_with_gap(self):
        r = self.infer(PLANE_Z, PLANE_Z2)
        self.assertEqual(r["mate"], "Coincident")
        self.assertAlmostEqual(r["distance_mm"], 5.0)
        self.assertTrue(r["supported"])

    def test_perpendicular_and_oblique_planes(self):
        self.assertEqual(self.infer(PLANE_Z, PLANE_X)["mate"], "Perpendicular")
        r = self.infer(PLANE_Z, PLANE_45)
        self.assertEqual(r["mate"], "Angle")
        self.assertAlmostEqual(r["angle_deg"], 45.0, places=3)

    def test_cylinders_on_one_axis_are_concentric(self):
        self.assertEqual(self.infer(CYL_Z, CYL_Z_OFF)["mate"], "Concentric")

    def test_cylinder_on_plane_is_tangent_when_axis_parallel_to_plane(self):
        self.assertEqual(self.infer(CYL_X, PLANE_Z)["mate"], "Tangent")
        self.assertEqual(self.infer(PLANE_Z, CYL_X)["mate"], "Tangent")

    def test_pin_normal_to_plate_is_not_tangent(self):
        self.assertEqual(self.infer(CYL_Z, PLANE_Z)["mate"], "Perpendicular")

    def test_sphere_on_plane_is_tangent_and_two_spheres_concentric(self):
        self.assertEqual(self.infer(SPHERE, PLANE_Z)["mate"], "Tangent")
        self.assertEqual(self.infer(SPHERE, SPHERE)["mate"], "Concentric")

    def test_points(self):
        self.assertEqual(self.infer(POINT, POINT)["mate"], "Coincident")
        self.assertEqual(self.infer(POINT, PLANE_Z)["mate"], "Coincident")

    def test_edges(self):
        self.assertEqual(self.infer(LINE_X, LINE_X2)["mate"], "Parallel")
        self.assertEqual(self.infer(LINE_X, LINE_Y)["mate"], "Perpendicular")

    def test_whole_component_locks(self):
        self.assertEqual(self.infer(COMPONENT, PLANE_Z)["mate"], "Lock")

    def test_unsupported_pair_says_so(self):
        r = self.infer(LINE_X, SPHERE)
        self.assertFalse(r["supported"])
        self.assertIn("no native mate", r["reason"])

    def test_inferred_default_is_never_fixed_for_faces(self):
        for a, b in ((PLANE_Z, PLANE_Z2), (CYL_Z, CYL_Z_OFF), (SPHERE, PLANE_Z), (LINE_X, LINE_X2)):
            self.assertNotIn(self.infer(a, b)["mate"], ("Lock", "Fixed"))


class MateMapping(unittest.TestCase):
    def test_native_types(self):
        self.assertEqual(M.NATIVE_TYPE["Concentric"], "Cylindrical")
        self.assertEqual(M.NATIVE_TYPE["Hinge"], "Revolute")
        self.assertEqual(M.NATIVE_TYPE["Lock"], "Fixed")
        for mate in M.MATE_TYPES:
            self.assertIn(mate, M.NATIVE_TYPE)

    def test_cylinder_cylinder_tangent_plans_a_distance_joint(self):
        # BUG-881: external contact at 0, inside a bore at -2 r of the pin
        plan = M.native_plan("Tangent", CYL_Z, CYL_Z_OFF)
        self.assertEqual(plan["joints"][0], {"type": "Distance", "distance": 0.0})
        bore = M.describe_kind("cylinder", (0, 0, 0), (0, 0, 1), 8.0, concave=True)
        self.assertAlmostEqual(M.native_plan("Tangent", bore, CYL_Z_OFF)["joints"][0]["distance"],
                               -6.0)
        self.assertAlmostEqual(M.native_plan("Tangent", CYL_Z_OFF, bore)["joints"][0]["distance"],
                               -6.0)
        self.assertEqual(M.native_plan("Tangent", SPHERE, CYL_Z)["joints"][0]["distance"], 0.0)
        self.assertEqual(M.native_plan("Tangent", SPHERE, SPHERE)["joints"][0]["type"], "Distance")

    def test_cone_on_plane_is_planned_and_cone_on_curved_is_refused(self):
        # BUG-881: cone-plane tangency is held (apex in the plane + axis tilt); other cone pairs stay refused
        cone = M.describe_kind("cone", (0, 0, 0), (0, 0, 1), 3.0)
        plan = M.native_plan("Tangent", cone, PLANE_Z)
        self.assertEqual([j["type"] for j in plan["joints"]], ["Distance", "Angle"])
        with self.assertRaises(ValueError):
            M.native_plan("Tangent", cone, CYL_Z)

    def test_tangent_residual_curved_pairs(self):
        a = M.describe_kind("cylinder", (0, 0, 0), (0, 0, 1), 5.0)
        b = M.describe_kind("cylinder", (8, 0, 0), (0, 0, -1), 3.0)
        self.assertAlmostEqual(M.residual("Tangent", a, b), 0.0)
        bore = M.describe_kind("cylinder", (0, 0, 0), (0, 0, 1), 8.0, concave=True)
        pin = M.describe_kind("cylinder", (3, 4, 0), (0, 0, 1), 3.0)
        self.assertAlmostEqual(M.residual("Tangent", bore, pin), 0.0)
        ball = M.describe_kind("sphere", (0, 9, 2), None, 4.0)
        self.assertAlmostEqual(M.residual("Tangent", a, ball), 0.0)
        skew = M.describe_kind("cylinder", (8, 0, 0), (1, 0, 0), 3.0)
        self.assertGreater(M.residual("Tangent", a, skew), 1.0)

    def test_distance_between_two_edges(self):
        # BUG-4964: held by a native Distance joint; measured between the edges, not between their start points
        a = M.describe_kind("line", (0, 0, 0), (0, 0, 1))
        b = M.describe_kind("line", (3, 4, 70), (0, 0, -10))
        self.assertEqual(M.native_plan("Distance", a, b)["joints"][0]["type"], "Distance")
        self.assertAlmostEqual(M.measured(a, b)["distance_mm"], 5.0)
        self.assertAlmostEqual(M.residual("Distance", a, b, distance=5.0), 0.0)
        self.assertAlmostEqual(M.residual("Distance", a, b, distance=12.0), 7.0)
        self.assertAlmostEqual(M.residual("Coincident", a, b), 5.0)

    def test_distance_between_round_axes_is_the_gap_between_them(self):
        # BUG-4970: the radii of cylinders, and of circular edges against another edge, are not part of the value
        circle = M.describe_kind("circle", (10, 0, 7), (0, 0, 1), 3.0)
        upright = M.describe_kind("line", (0, 0, 0), (0, 0, 1))
        for a, b, gap in ((CYL_Z, CYL_Z_OFF, 4.0), (circle, upright, 7.0), (upright, circle, 7.0),
                          (circle, M.describe_kind("circle", (0, 0, 0), (0, 0, -1), 2.0), 5.0), (CYL_Z, CYL_Z, -6.0)):
            self.assertEqual(M.native_plan("Distance", a, b)["joints"][0]["type"], "Distance")
            self.assertIn("Distance", M.infer_mate(a, b)["alternatives"])
            self.assertAlmostEqual(M.measured(a, b)["distance_mm"], gap)
            self.assertAlmostEqual(M.residual("Distance", a, b, distance=gap), 0.0)
            self.assertAlmostEqual(M.residual("Distance", a, b, distance=gap + 2), 2.0)
        for a, b in ((CYL_Z, circle), (CYL_Z, upright)):  # no native relation: not offered either
            self.assertRaises(ValueError, M.native_plan, "Distance", a, b)
            self.assertNotIn("Distance", M.infer_mate(a, b)["alternatives"])

    def test_sphere_against_cylinder_infers_tangent(self):
        self.assertEqual(M.infer_mate(SPHERE, CYL_Z)["mate"], "Tangent")
        self.assertIn("Tangent", M.infer_mate(CYL_Z, CYL_Z_OFF)["alternatives"])

    def test_tangent_plane_cylinder_plans_a_distance_joint(self):
        plan = M.native_plan("Tangent", CYL_X, PLANE_Z)
        self.assertEqual(plan["joints"][0]["type"], "Distance")

    def test_limits_only_where_native_joint_has_them(self):
        M.check_limits("Slider", {"length_min": 0, "length_max": 5})
        M.check_limits("Hinge", {"angle_min": -10, "angle_max": 10})
        M.check_limits("Concentric", {"length_min": 0, "angle_max": 5})
        with self.assertRaises(ValueError) as caught:
            M.check_limits("Coincident", {"length_min": 0})
        self.assertIn("Slider", str(caught.exception))
        with self.assertRaises(ValueError):
            M.check_limits("Hinge", {"length_max": 3})
        M.check_limits("Coincident", {"length_min": None})

    def test_extra_references(self):
        self.assertEqual(M.EXTRA_REFERENCES["Width"], ("reference3", "reference4"))


class PatternMath(unittest.TestCase):
    def test_linear_grid(self):
        rows = T.pattern_placements("linear", 3, direction=(1, 0, 0), spacing=10.0,
                                    direction2=(0, 1, 0), spacing2=20.0, count2=2)
        self.assertEqual(len(rows), 5)  # 3 x 2 grid minus the seed
        self.assertIn((10.0, 20.0, 0.0), [r["translation"] for r in rows])

    def test_linear_single_direction(self):
        rows = T.pattern_placements("linear", 4, direction=(0, 0, 1), spacing=2.5)
        self.assertEqual([r["translation"][2] for r in rows], [2.5, 5.0, 7.5])

    def test_circular_full_and_partial(self):
        full = T.pattern_placements("circular", 4, angle_deg=360.0)
        self.assertEqual([r["angle_deg"] for r in full], [90.0, 180.0, 270.0])
        part = T.pattern_placements("circular", 3, angle_deg=90.0)
        self.assertEqual([r["angle_deg"] for r in part], [45.0, 90.0])

    def test_bad_kind(self):
        with self.assertRaises(ValueError):
            T.pattern_placements("spiral", 3)

    def test_parse_direction(self):
        self.assertEqual(T.parse_direction("-Z"), (0.0, 0.0, -1.0))
        self.assertEqual(T.parse_direction([0, 3, 4]), (0.0, 0.6, 0.8))
        for bad in ("Q", [0, 0, 0], [1, 2]):
            with self.assertRaises(ValueError):
                T.parse_direction(bad)


class ExplodeProgress(unittest.TestCase):
    BASE = {"A": [0, 0, 0, 0, 0, 0, 1], "B": [10, 0, 0, 0, 0, 0, 1], "C": [20, 0, 0, 0, 0, 0, 1]}
    STEPS = [{"label": "1", "offsets": {"A": [0, 0, 10]}},
             {"label": "2", "offsets": {"B": [0, 0, 20], "C": [0, 0, 30]}}]

    def test_zero_is_assembled(self):
        self.assertEqual(T.progress_placements(self.BASE, self.STEPS, 0.0), {})

    def test_half_is_first_step_done(self):
        moved = T.progress_placements(self.BASE, self.STEPS, 0.5)
        self.assertEqual(moved["A"][:3], [0.0, 0.0, 10.0])
        self.assertNotIn("B", moved)

    def test_partway_through_second_step_interpolates(self):
        moved = T.progress_placements(self.BASE, self.STEPS, 0.75)
        self.assertEqual(moved["A"][2], 10.0)
        self.assertAlmostEqual(moved["B"][2], 10.0)
        self.assertAlmostEqual(moved["C"][2], 15.0)

    def test_full_and_clamped(self):
        full = T.progress_placements(self.BASE, self.STEPS, 1.0)
        self.assertEqual(full["C"][:3], [20.0, 0.0, 30.0])
        self.assertEqual(T.progress_placements(self.BASE, self.STEPS, 7), full)
        self.assertEqual(T.progress_placements(self.BASE, [], 1.0), {})

    def test_rotation_is_kept(self):
        base = {"A": [0, 0, 0, 0, 0, 0.5, 0.5]}
        moved = T.progress_placements(base, [{"offsets": {"A": [1, 0, 0]}}], 1.0)
        self.assertEqual(moved["A"][3:], [0, 0, 0.5, 0.5])


def _node(path, label, leaf, document="D", obj=None, **meta):
    return {"path": path, "leaf_part": leaf, "type": "Part" if leaf else "Assembly",
            "source": {"document": document, "object": obj or label, "label": label},
            "world_placement": None, "metadata": meta}


class BomRows(unittest.TestCase):
    NODES = [
        _node("Top/Bolt1", "Bolt", True), _node("Top/Bolt2", "Bolt", True),
        _node("Top/Sub1", "Sub", False),
        _node("Top/Sub1/Nut1", "Nut", True, part_number="N-1"),
        _node("Top/Sub1/Nut2", "Nut", True, part_number="N-1"),
        _node("Top/Sub2", "Sub", False),
        _node("Top/Sub2/Nut1", "Nut", True, part_number="N-1"),
        _node("Top/Sub2/Nut2", "Nut", True, part_number="N-1"),
    ]

    def test_indented_levels_items_and_quantities(self):
        rows = T.bom_rows(self.NODES, "indented")
        by = {r["item"]: r for r in rows}
        self.assertEqual(by["1"]["source_label"], "Bolt")
        self.assertEqual(by["1"]["quantity"], 2)
        self.assertEqual(by["2"]["type"], "assembly")
        self.assertEqual(by["2"]["quantity"], 2)
        self.assertEqual(by["2.1"]["level"], 2)
        self.assertEqual(by["2.1"]["quantity"], 2)
        self.assertEqual(by["2.1"]["total_quantity"], 4)

    def test_flat_totals_by_definition(self):
        rows = T.bom_rows(self.NODES, "flat")
        totals = {r["source_label"]: r["total_quantity"] for r in rows}
        self.assertEqual(totals, {"Bolt": 2, "Nut": 4})
        self.assertTrue(all(r["level"] == 1 and r["type"] == "part" for r in rows))  # M7 D-B054-13


class MotionHelpers(unittest.TestCase):
    def test_frame_moves_keep_only_what_moved(self):  # M7 D-B055-5: a frame preview draws the moved members
        still, turned = [0, 0, 0, 0, 0, 0, 1], [0, 0, 0, 0, 0, 0.7071, 0.7071]
        poses = [{"Base": still, "Rotor": still}, {"Base": still, "Rotor": turned}]
        self.assertEqual(T.frame_moves(poses), [{}, {"Rotor": turned}])
        self.assertIsNone(T.frame_moves(None))

    def test_unwrap_removes_jumps(self):
        self.assertEqual(T.unwrap([0, 170, 350, 10]), [0, 170, 350, 370])
        self.assertEqual(T.unwrap([350, 10]), [350, 370])
        self.assertEqual(T.unwrap([10, 350]), [10, -10])


class Registration(unittest.TestCase):
    OPS = ("CAD.ASSEMBLY.MATE.CREATE", "CAD.ASSEMBLY.MATE.INFER", "CAD.ASSEMBLY.INTERFERENCE",
           "CAD.ASSEMBLY.PATTERN", "CAD.ASSEMBLY.REPLACE", "CAD.ASSEMBLY.BOM",
           "CAD.ASSEMBLY.EXPLODE.LINES", "CAD.ASSEMBLY.EXPLODE.STEP",
           "CAD.ASSEMBLY.MOTION.CREATE", "CAD.ASSEMBLY.MOTION.RUN")

    def test_handlers_merge_into_the_assembly_table(self):
        from foamcad.cad import assembly_operations as AO
        for op in self.OPS:
            self.assertIn(op, AO.HANDLERS)

    def test_param_spec_and_matrix_rows(self):
        from foamcad.facade.param_spec import SPEC
        with open(os.path.join(os.path.dirname(__file__), "..", "Resources",
                               "capability-assurance-matrix.csv"), newline="", encoding="utf-8") as handle:
            rows = {r["operation_id"] for r in csv.DictReader(handle)}
        for op in self.OPS:
            self.assertIn(op, SPEC, op)
            self.assertIn(op, rows, op)
            self.assertIn("assembly", SPEC[op])

    def test_mate_enum_matches_the_module(self):
        from foamcad.facade.param_spec import SPEC
        values = set(SPEC["CAD.ASSEMBLY.MATE.CREATE"]["mate_type"].type.values)  # resolved from the module
        self.assertEqual(values, {"Auto", *M.MATE_TYPES})

    def test_explode_rows_store_steps(self):
        import inspect
        from foamcad.cad import assembly_configs
        self.assertIn('"steps"', inspect.getsource(assembly_configs.explode))


class GearConnectors(unittest.TestCase):  # PLAN-024 BUG-2754
    """Coaxial gear connectors (the audit's: a gear on the face its own revolute stands on) faulted the solver."""

    def test_connector_on_the_other_axis(self):
        from foamcad.cad import assembly_operations as AO
        z = (0.0, 0.0, 1.0)
        self.assertTrue(AO.connector_on_axis((5, 5, 10), z, (5, 5, 10), z))      # same point
        self.assertTrue(AO.connector_on_axis((5, 5, 10), z, (5, 5, 25), z))      # same axis, other height
        self.assertTrue(AO.connector_on_axis((5, 5, 10), z, (5, 5, 0), (1, 0, 0)))  # 2 on 1's axis only
        self.assertFalse(AO.connector_on_axis((5, 5, 10), z, (35, 5, 10), z))    # separate gear axes
        self.assertFalse(AO.connector_on_axis((0, 0, 0), z, (1e-3, 0, 0), z))
        self.assertEqual(AO.GEAR_TYPES, ("Gears", "Belt"))


class NativeAngle(unittest.TestCase):  # PLAN-024 BUG-2801
    def test_connector_against_its_normal_takes_the_supplement(self):
        x, mx = (1.0, 0.0, 0.0), (-1.0, 0.0, 0.0)
        self.assertEqual(M.native_angle(30.0, x, x, x, x), 30.0)       # both connectors along their normals
        self.assertEqual(M.native_angle(30.0, x, x, x, mx), 150.0)     # the second faces against its normal
        self.assertEqual(M.native_angle(180.0, mx, x, x, mx), 180.0)   # both flipped: the same angle
        self.assertEqual(M.native_angle(180.0, x, x, x, mx), 0.0)      # facing planes kept apart: parallel


if __name__ == "__main__":
    unittest.main()
