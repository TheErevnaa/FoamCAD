# SPDX-License-Identifier: LGPL-2.1-or-later
"""The setup block's pure measurements and the never-written rule (F15-F23, spec 9.3), plain CPython."""

import ast
import math
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MOD = os.path.dirname(HERE)
sys.path.insert(0, MOD)

from foamcad.publish import foammesh_measure as fm  # noqa: E402

PUBLISH = os.path.join(MOD, "foamcad", "publish")


class Units(unittest.TestCase):
    def test_lengths_areas_volumes(self):
        out = fm.in_units({"centre": [1000.0, 0.0, 5.0], "area": 1e6, "volume": 1e9, "axis": [0, 0, 1],
                           "count": 6}, 0.001)
        self.assertEqual(out["centre"], [1.0, 0.0, 0.005])
        self.assertAlmostEqual(out["area"], 1.0)
        self.assertAlmostEqual(out["volume"], 1.0)
        self.assertEqual(out["axis"], [0, 0, 1])
        self.assertEqual(out["count"], 6)

    def test_mass_and_inertia(self):
        out = fm.in_units({"mass": 1000.0, "inertia": [[1e9, 0, 0]]}, 0.001)
        self.assertAlmostEqual(out["mass"], 1.0)
        self.assertAlmostEqual(out["inertia"][0][0], 1.0)

    def test_nested_keys_inherit(self):
        out = fm.in_units({"boundingBox": {"min": [100, 0, 0], "max": [200, 0, 0]}}, 0.001)
        self.assertEqual(out["boundingBox"]["min"], [0.1, 0.0, 0.0])

    def test_bools_and_text_untouched(self):
        self.assertEqual(fm.in_units({"area": True, "centre": "x"}, 0.001), {"area": True, "centre": "x"})


class NeverWritten(unittest.TestCase):
    """No speed, rotation direction, gravity or BC value is ever a key of the setup block (9.3)."""

    BANNED = ["rotationSpeed", "rpm", "omega", "angular_velocity", "rotationDirection", "spinSense", "gravity",
              "inletVelocity", "outletPressure", "wallTemperature", "pressureLoss", "lossCoefficient", "fanCurve",
              "motionType", "MRF", "slidingMesh", "boundaryCondition", "solver", "openfoamDict", "su2Config",
              "flowRate", "massFlow", "turbulenceModel", "viscosity"]

    def test_every_banned_key_is_caught(self):
        for key in self.BANNED:
            self.assertEqual(fm.forbidden_keys({"rotatingParts": [{key: 1}]}), [f"$.rotatingParts[0].{key}"], key)

    def test_measured_keys_pass(self):
        allowed = {"axis": 1, "origin": 1, "bladeCount": 1, "bladeHand": "right", "tipRadius": 1, "hubRadius": 1,
                   "projectedArea": 1, "blockageRatio": 1, "flowAxis": 1, "insidePoint": 1, "density": 1,
                   "mass": 1, "inertia": 1, "sizeHint": 1, "wallThickness": 1, "sectorCount": 1}
        self.assertEqual(fm.forbidden_keys({"setup": allowed}), [])

    def test_no_writer_source_names_a_banned_key(self):
        """Every string literal used as a dict key in the setup writers passes the rule."""
        for name in ("foammesh_measure.py", "foammesh_handoff.py"):
            with open(os.path.join(PUBLISH, name), encoding="utf-8") as handle:
                tree = ast.parse(handle.read())
            keys = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Dict):
                    keys += [k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)]
                elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store) \
                        and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
                    keys.append(node.slice.value)
            offenders = fm.forbidden_keys({k: 0 for k in keys})
            self.assertEqual(offenders, [], f"{name} writes a banned key")


class Geometry(unittest.TestCase):
    def test_axis_helpers(self):
        self.assertEqual(fm.unit([0, 0, 2]), [0, 0, 1])
        self.assertIsNone(fm.unit([0, 0, 0]))
        u, v = fm.basis([0, 0, 1])
        self.assertAlmostEqual(sum(a * b for a, b in zip(u, v)), 0.0)
        self.assertEqual(fm.orient_axis([0, 0, -1], [0, 0, 1]), [0, 0, 1])
        r, theta, z = fm.cylindrical([3, 4, 7], [0, 0, 0], [0, 0, 1])
        self.assertAlmostEqual(r, 5.0)
        self.assertAlmostEqual(z, 7.0)

    def test_polygon_and_hull(self):
        square = [(0, 0), (2, 0), (2, 2), (0, 2)]
        self.assertAlmostEqual(abs(fm.polygon_area(square)), 4.0)
        hull = fm.convex_hull(square + [(1, 1), (1, 0.5)])
        self.assertEqual(len(hull), 4)

    def test_projected_area_of_a_square(self):
        tris = [((0, 0, 0), (10, 0, 0), (10, 10, 0)), ((0, 0, 0), (10, 10, 0), (0, 10, 0))]
        area = fm.projected_area(tris, [0, 0, 1])
        self.assertAlmostEqual(area, 100.0, delta=2.0)
        self.assertAlmostEqual(fm.projected_area(tris, [1, 0, 0]), 0.0, delta=1.0)

    def test_blade_count(self):
        features = [((math.cos(2 * math.pi * k / 5) * 50, math.sin(2 * math.pi * k / 5) * 50, 0.0), 10.0)
                    for k in range(5)]
        self.assertEqual(fm.blade_count(features, [0, 0, 0], [0, 0, 1], tolerance=0.5), 5)

    def test_sector_count(self):
        self.assertEqual(fm.sector_count(60.0), 6)
        self.assertEqual(fm.sector_count(-45.0), 8)
        self.assertIsNone(fm.sector_count(50.0))
        self.assertIsNone(fm.sector_count(None))

    def test_radii_and_extent(self):
        pts = [(10, 0, 0), (0, 30, 5), (-20, 0, 10)]
        self.assertEqual(fm.radii(pts, [0, 0, 0], [0, 0, 1]), (10.0, 30.0))
        self.assertAlmostEqual(fm.extent_along(pts, [0, 0, 1]), 10.0)
        self.assertAlmostEqual(fm.cross_section([0, 0, 0], [2, 3, 4], [1, 0, 0]), 12.0)


if __name__ == "__main__":
    unittest.main()
