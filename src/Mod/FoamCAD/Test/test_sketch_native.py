# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 4-C (BUG-2765 Sketcher half, BUG-2844) unit tests: the pure parts of the stock Sketcher tools' ops.

Geometry on a real Sketcher is proved in Test/sketch_native_p24_check.py and over MCP in
Test/sketch_native_mcp_p24_check.py; these check the tables against the native dialogs, the index shifting of
Merge, the end picking of Join, the law of sines of the chamfer angle, and that every new op is declared
everywhere an operation must be.
"""

import csv
import math
import unittest
from pathlib import Path
from types import SimpleNamespace

from foamcad.cad import sketch_native as native
from foamcad.cad.sketch_edit import chamfer_distance2_for_angle
from foamcad.cad.sketch_transform import SKETCH_TRANSFORM_HANDLERS
from foamcad.facade import param_spec

ROOT = Path(__file__).resolve().parents[1]
NEW_OPS = ("CAD.SKETCH.ATTACH", "CAD.SKETCH.REORIENT", "CAD.SKETCH.MERGE", "CAD.SKETCH.MIRROR_SKETCH",
           "CAD.SKETCH.SLOT", "CAD.SKETCH.ARC_SLOT", "CAD.SKETCH.POLYGON", "CAD.SKETCH.POLYLINE", "CAD.SKETCH.SPLIT", "CAD.SKETCH.JOIN",
           "CAD.SKETCH.CARBON_COPY", "CAD.SKETCH.CONSTRUCTION", "CAD.SKETCH.CONSTRAINT.DRIVING")


class _V:
    def __init__(self, x, y, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __sub__(self, other):
        return _V(self.x - other.x, self.y - other.y, self.z - other.z)

    def __add__(self, other):
        return _V(self.x + other.x, self.y + other.y, self.z + other.z)

    def __mul__(self, k):
        return _V(self.x * k, self.y * k, self.z * k)

    @property
    def Length(self):  # noqa: N802 - the FoamApp.Vector name
        return math.sqrt(self.x ** 2 + self.y ** 2 + self.z ** 2)


class LineSegment:  # the Part type name the chamfer reads
    def __init__(self, a, b):
        self.StartPoint, self.EndPoint = _V(*a), _V(*b)


class Point:
    def __init__(self, a):
        self.X, self.Y = a


class Declarations(unittest.TestCase):
    def test_every_op_is_registered_declared_and_in_the_matrix(self):
        self.assertEqual(set(native.SKETCH_NATIVE_HANDLERS), set(NEW_OPS))
        self.assertLessEqual(set(NEW_OPS), set(SKETCH_TRANSFORM_HANDLERS))
        for op in NEW_OPS:
            self.assertIn(op, param_spec.SPEC, op)
        with open(ROOT / "Resources" / "capability-assurance-matrix.csv", encoding="utf-8", newline="") as fh:
            rows = {r["operation_id"]: r for r in csv.DictReader(fh)}
        for op in NEW_OPS:
            self.assertIn(op, rows, op)
        self.assertEqual(rows["CAD.SKETCH.MERGE"]["semantic_impact"], "creates")
        self.assertEqual(rows["CAD.SKETCH.MIRROR_SKETCH"]["semantic_impact"], "creates")

    def test_keys_the_handlers_read_are_declared(self):
        spec = param_spec.SPEC
        self.assertIn("angle", spec["CAD.SKETCH.CHAMFER"])
        self.assertIn("corner_radius", spec["CAD.SKETCH.RECTANGLE"])
        self.assertIn("unaligned", spec["CAD.SKETCH.CARBON_COPY"])
        self.assertIn("through", spec["CAD.SKETCH.GEOMETRY.CREATE"])
        self.assertTrue(spec["CAD.SKETCH.MIRROR_SKETCH"]["about"].required)
        self.assertFalse(spec["CAD.SKETCH.CONSTRUCTION"]["construction"].required)  # absent = toggle
        self.assertFalse(spec["CAD.SKETCH.CONSTRAINT.DRIVING"]["driving"].required)

    def test_point_is_a_geometry_kind(self):
        from foamcad.cad.sketch_operations import GEOMETRY_KINDS  # noqa: PLC0415
        self.assertIn("point", GEOMETRY_KINDS)


class Tables(unittest.TestCase):
    def test_reorient_quaternions_are_the_dialogs(self):
        # SketchOrientationDialog::accept: Rotation(x, y, z, w) per plane and reverse; offset along the normal axis
        want = {("XY", False): (0, 0, 0, 1), ("XY", True): (1, 0, 0, 0), ("XZ", False): (1, 0, 0, 1),
                ("XZ", True): (0, 1, 1, 0), ("YZ", False): (1, 1, 1, 1), ("YZ", True): (-1, 1, 1, -1)}
        self.assertEqual({k: v[1] for k, v in native._REORIENT.items()}, {k: tuple(map(float, v)) for k, v in want.items()})
        self.assertEqual(native._REORIENT[("XZ", True)][0], (0, 1, 0))
        self.assertEqual(native._REORIENT[("YZ", False)][0], (1, 0, 0))

    def test_mirror_references_are_the_dialogs(self):
        self.assertEqual(native.MIRROR_REFERENCES, {"x_axis": (-1, 0), "y_axis": (-2, 0), "origin": (-1, 1)})

    def test_attach_modes_are_the_plane_modes(self):
        self.assertEqual(native.ATTACH_MODES[0], "Deactivated")
        self.assertIn("FlatFace", native.ATTACH_MODES)
        self.assertEqual(len(set(native.ATTACH_MODES)), len(native.ATTACH_MODES))


class OblongCorners(unittest.TestCase):
    def test_points_are_the_stock_tools_picked_corners(self):
        from foamcad.cad.sketch_transform import _OBLONG_CORNER_POINTS, RECTANGLE_MODES  # noqa: PLC0415
        self.assertEqual(set(_OBLONG_CORNER_POINTS), set(RECTANGLE_MODES))
        # DrawSketchHandlerRectangle: Diagonal corner1 + corner3, CenterAndCorner corner3, ThreePoints
        # corner1..3, CenterAnd3Points corner1 + corner2 (the centre point comes separately)
        self.assertEqual(_OBLONG_CORNER_POINTS, {"corner": (0, 2), "centre": (2,), "three_point": (0, 1, 2),
                                                 "centre_three_point": (0, 1)})


class ThreePoint(unittest.TestCase):
    def test_circle_through_three_points(self):
        from foamcad.cad.sketch_operations import circle_through  # noqa: PLC0415
        cx, cy, r = circle_through([(5, 0), (0, 5), (-5, 0)])
        self.assertAlmostEqual(cx, 0)
        self.assertAlmostEqual(cy, 0)
        self.assertAlmostEqual(r, 5)

    def test_arc_runs_counter_clockwise_through_the_middle_point(self):
        from foamcad.cad.sketch_operations import arc_through  # noqa: PLC0415
        _cx, _cy, _r, start, end = arc_through([(5, 0), (0, 5), (-5, 0)])  # upper half, CCW
        self.assertAlmostEqual(start, 0)
        self.assertAlmostEqual(end, math.pi)
        _cx, _cy, _r, start, end = arc_through([(-5, 0), (0, 5), (5, 0)])  # same arc picked clockwise
        self.assertAlmostEqual(start % (2 * math.pi), 0)
        self.assertAlmostEqual(end - start, math.pi)
        _cx, _cy, _r, start, end = arc_through([(5, 0), (0, -5), (-5, 0)])  # lower half
        self.assertAlmostEqual(end - start, math.pi)
        self.assertAlmostEqual(math.sin((start + end) / 2), -1)

    def test_collinear_points_refused(self):
        from foamcad.cad.handlers import GeometryError  # noqa: PLC0415
        from foamcad.cad.sketch_operations import circle_through  # noqa: PLC0415
        with self.assertRaisesRegex(GeometryError, "one line"):
            circle_through([(0, 0), (1, 1), (2, 2)])


class Merge(unittest.TestCase):
    def test_shift_moves_only_own_geometry(self):
        c = SimpleNamespace(First=2, Second=-1, Third=-2000)
        native._shifted(c, 5)
        self.assertEqual((c.First, c.Second, c.Third), (7, -1, -2000))  # axes and GeoUndef stay

    def test_constraints_on_external_geometry_are_dropped_and_counted(self):
        sketch = SimpleNamespace(Constraints=[SimpleNamespace(First=0, Second=1, Third=-2000),
                                              SimpleNamespace(First=0, Second=-3, Third=-2000),
                                              SimpleNamespace(First=-1, Second=-2000, Third=-2000)])
        kept, dropped = native._own_constraints(sketch)
        self.assertEqual((len(kept), dropped), (2, 1))


class Join(unittest.TestCase):
    def test_closest_ends(self):
        points = {(0, 1): _V(0, 0), (0, 2): _V(5, 0), (1, 1): _V(9, 9), (1, 2): _V(5.1, 0)}
        sketch = SimpleNamespace(getPoint=lambda g, p: points[(g, p)])
        self.assertEqual(native._join_ends(sketch, 0, 1), (2, 2))


class ChamferAngle(unittest.TestCase):
    def _sketch(self, a_far, b_far):
        return SimpleNamespace(Geometry=[LineSegment((0, 0), a_far), LineSegment((0, 0), b_far), Point((1, 1))])

    def test_law_of_sines(self):
        sk = self._sketch((10, 0), (0, 10))
        self.assertAlmostEqual(chamfer_distance2_for_angle(sk, 0, 1, 2.0, 45.0), 2.0)
        self.assertAlmostEqual(chamfer_distance2_for_angle(sk, 0, 1, 2.0, 30.0),
                               2 * math.sin(math.radians(30)) / math.sin(math.radians(120)))
        sk = self._sketch((10, 0), (10 * math.cos(math.radians(60)), 10 * math.sin(math.radians(60))))
        self.assertAlmostEqual(chamfer_distance2_for_angle(sk, 0, 1, 3.0, 60.0), 3.0)  # equilateral cut

    def test_refusals(self):
        from foamcad.cad.handlers import GeometryError  # noqa: PLC0415
        sk = self._sketch((10, 0), (0, 10))
        with self.assertRaisesRegex(GeometryError, "between 0 and 90"):
            chamfer_distance2_for_angle(sk, 0, 1, 2.0, 90.0)
        with self.assertRaisesRegex(GeometryError, "not a line"):
            chamfer_distance2_for_angle(sk, 0, 2, 2.0, 30.0)
        with self.assertRaisesRegex(GeometryError, "parallel"):
            chamfer_distance2_for_angle(self._sketch((10, 0), (-10, 0)), 0, 1, 2.0, 30.0)


if __name__ == "__main__":
    unittest.main()
