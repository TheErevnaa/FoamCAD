# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-882 (plain CPython): a Distance mate may carry length_min / length_max; the range residual is exact."""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.cad import assembly_mates as M  # noqa: E402


def plane(z):
    return {"kind": "plane", "origin": (0.0, 0.0, z), "dir": (0.0, 0.0, 1.0)}


class RangeTest(unittest.TestCase):
    def test_limits_are_accepted_on_distance(self):
        M.check_limits("Distance", {"length_min": 1, "length_max": 5})
        with self.assertRaises(ValueError):
            M.check_limits("Distance", {"angle_min": 1})
        with self.assertRaises(ValueError):
            M.check_limits("Angle", {"length_min": 1})

    def test_is_range(self):
        self.assertTrue(M.is_range_distance("Distance", {"length_max": 3}))
        self.assertFalse(M.is_range_distance("Distance", {"distance": 3}))
        self.assertFalse(M.is_range_distance("Hinge", {"length_max": 3}))

    def test_residual(self):
        self.assertEqual(M.range_residual(plane(0), plane(3), 1, 5), 0.0)
        self.assertAlmostEqual(M.range_residual(plane(0), plane(0.5), 1, 5), 0.5)
        self.assertAlmostEqual(M.range_residual(plane(0), plane(7), 1, 5), 2.0)
        self.assertEqual(M.range_residual(plane(0), plane(7), 1, None), 0.0)
        self.assertEqual(M.range_residual(plane(0), {"kind": "line", "origin": (0, 0, 1), "dir": (1, 0, 0)}, 1, 5), 1.0e3)


class ConePlaneTest(unittest.TestCase):
    """BUG-881: a cone of half-angle 30 deg resting on the z=0 plane, apex at the origin."""

    half = 0.5235987755982988

    def cone(self, tilt_deg):
        t = math.radians(tilt_deg)  # axis angle from the plane normal
        return {"kind": "cone", "origin": (0, 0, 0), "apex": (0.0, 0.0, 0.0),
                "dir": (math.sin(t), 0.0, math.cos(t)), "half_angle": self.half}

    def test_tangent_pose_has_zero_residual(self):
        self.assertAlmostEqual(M.cone_plane_residual(plane(0), self.cone(60.0)), 0.0, places=9)

    def test_wrong_tilt_or_floating_apex(self):
        self.assertGreater(M.cone_plane_residual(plane(0), self.cone(20.0)), 1.0)
        floating = dict(self.cone(60.0), apex=(0.0, 0.0, 2.0))
        self.assertAlmostEqual(M.cone_plane_residual(plane(0), floating), 2.0, places=9)

    def test_angles_offered(self):
        here, options = M.cone_plane_angles(self.cone(60.0), plane(0))
        self.assertAlmostEqual(options[0], 60.0)
        self.assertAlmostEqual(options[1], 120.0)

    def test_plan(self):
        plan = M.native_plan("Tangent", plane(0), self.cone(60.0))
        self.assertEqual([j["type"] for j in plan["joints"]], ["Distance", "Angle"])


class AngleRangeTest(unittest.TestCase):
    def test_angle_limits_accepted_and_residual(self):
        M.check_limits("Angle", {"angle_min": 10, "angle_max": 80})
        self.assertTrue(M.is_range_angle("Angle", {"angle_max": 80}))
        self.assertFalse(M.is_range_angle("Angle", {}))
        self.assertFalse(M.is_range_angle("Distance", {"angle_max": 80}))
        self.assertEqual(M.angle_range_residual(45, 10, 80), 0.0)
        self.assertAlmostEqual(M.angle_range_residual(5, 10, 80), 5.0)
        self.assertAlmostEqual(M.angle_range_residual(95, 10, 80), 15.0)
        self.assertEqual(M.angle_range_residual(95, None, None), 0.0)


if __name__ == "__main__":
    unittest.main()
