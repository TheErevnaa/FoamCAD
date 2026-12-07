"""CR-19 / AS-3: mobility, redundancy and conflict diagnostics (plain CPython + numpy)."""

from __future__ import annotations

import math
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402

from foamcad.cad import assembly_diagnostics as dx  # noqa: E402


def pose(x=0.0, y=0.0, z=0.0, deg=0.0):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return np.array([[c, -s, 0, x], [s, c, 0, y], [0, 0, 1, z], [0, 0, 0, 1.0]])


def body(name, world, grounded=False):
    return {"name": name, "label": name, "grounded": grounded, "world": world.tolist()}


def joint(name, kind, b1, b2, bodies, frame1, frame2=None, **extra):
    """A joint whose connector frames are given in world coordinates."""
    worlds = {b["name"]: np.array(b["world"]) for b in bodies}
    frame2 = frame1 if frame2 is None else frame2
    return {"name": name, "label": name, "type": kind, "body1": b1, "body2": b2,
            "local1": (np.linalg.inv(worlds[b1]) @ frame1).tolist(),
            "local2": (np.linalg.inv(worlds[b2]) @ frame2).tolist(), **extra}


def four_bar():
    th = 100.0
    a = np.array([0.0, 0.0])
    b = 10 * np.array([math.cos(math.radians(60)), math.sin(math.radians(60))])
    d = np.array([40.0, 0.0])
    c = d + 25 * np.array([math.cos(math.radians(th)), math.sin(math.radians(th))])
    bodies = [body("G", pose(), True), body("Crank", pose(0, 0, 0, 60)),
              body("Coupler", pose(b[0], b[1], 0, math.degrees(math.atan2(*(c - b)[::-1])))),
              body("Rocker", pose(d[0], d[1], 0, th))]
    joints = [joint("JA", "Revolute", "G", "Crank", bodies, pose(*a)),
              joint("JB", "Revolute", "Crank", "Coupler", bodies, pose(*b)),
              joint("JC", "Revolute", "Coupler", "Rocker", bodies, pose(*c)),
              joint("JD", "Revolute", "G", "Rocker", bodies, pose(*d))]
    return bodies, joints


def fixed_chain(count=3):
    bodies = [body("B0", pose(), True)] + [body("B%d" % i, pose(10.0 * i)) for i in range(1, count + 1)]
    joints = [joint("F%d" % i, "Fixed", "B%d" % (i - 1), "B%d" % i, bodies, pose(10.0 * i))
              for i in range(1, count + 1)]
    return bodies, joints


class MobilityReport(unittest.TestCase):
    def test_four_bar_has_one_dof_and_benign_redundancy(self):
        report = dx.analyze(*four_bar())
        self.assertEqual(report["dof"], 1)
        self.assertEqual(report["classification"], "under_constrained")
        self.assertTrue(report["dof_exact"])
        self.assertEqual(report["redundant_equations"], 3)  # planar loop of spatial hinges
        self.assertEqual({k: v["dof"] for k, v in report["per_body"].items()},
                         {"G": 0, "Crank": 1, "Coupler": 1, "Rocker": 1})

    def test_fully_fixed_chain_is_zero_dof(self):
        report = dx.analyze(*fixed_chain())
        self.assertEqual((report["dof"], report["classification"]), (0, "fully_constrained"))
        self.assertEqual(report["redundant_equations"], 0)
        self.assertTrue(all(v["dof"] == 0 for v in report["per_body"].values()))

    def test_added_duplicate_is_redundant_not_inconsistent(self):
        bodies, joints = fixed_chain()
        joints.append(joint("Dup", "Fixed", "B2", "B3", bodies, pose(30.0)))
        report = dx.analyze(bodies, joints)
        self.assertEqual(report["classification"], "over_constrained_redundant")
        self.assertEqual(report["dof"], 0)
        self.assertEqual(report["redundant_equations"], 6)
        self.assertEqual([r["joint"] for r in report["redundant_joints"]], ["Dup"])
        self.assertEqual(report["conflicting_joints"], [])

    def test_conflicting_distances_are_inconsistent_and_named(self):
        bodies = [body("G", pose(), True), body("P", pose(0, 0, 20))]
        joints = [joint("D1", "Distance", "G", "P", bodies, pose(0, 0, 0), pose(0, 0, 20),
                        distance=20.0, distance_geometry="plane-plane"),
                  joint("D2", "Distance", "G", "P", bodies, pose(0, 0, 0), pose(0, 0, 20),
                        distance=35.0, distance_geometry="plane-plane")]
        report = dx.analyze(bodies, joints)
        self.assertEqual(report["classification"], "inconsistent")
        self.assertEqual(sorted(report["conflicting_joints"]), ["D1", "D2"])
        self.assertIn("D1", report["message"])
        self.assertIsNone(report["mechanism_dof"])

    def test_one_bad_relation_among_good_ones_is_the_one_named(self):
        bodies, joints = fixed_chain()
        extra = joint("Far", "Distance", "B0", "B3", bodies, pose(0, 0, 0), pose(30, 0, 0),
                      distance=5.0, distance_geometry="point-point")
        report = dx.analyze(bodies, joints + [extra])
        self.assertEqual(report["classification"], "inconsistent")
        self.assertIn("Far", report["conflicting_joints"])

    def test_no_ground_is_declared_not_guessed(self):
        bodies, joints = four_bar()
        bodies[0]["grounded"] = False
        report = dx.analyze(bodies, joints)
        self.assertEqual(report["classification"], "no_ground")
        self.assertIsNone(report["dof"])
        self.assertIn("-6", report["message"])

    def test_unconnected_body_and_suppressed_joint(self):
        bodies, joints = fixed_chain(2)
        bodies.append(body("Loose", pose(99)))
        joints[1]["suppressed"] = True
        report = dx.analyze(bodies, joints)
        self.assertEqual(report["suppressed_joints"], ["F2"])
        self.assertEqual(report["unconnected"], ["B2", "Loose"])
        self.assertEqual(report["per_body"]["Loose"]["state"], "unconnected")
        self.assertEqual(report["per_body"]["B1"]["dof"], 0)

    def test_coupler_makes_dof_an_upper_bound(self):
        bodies, joints = four_bar()
        joints.append(joint("Gear", "Gears", "Crank", "Rocker", bodies, pose()))
        report = dx.analyze(bodies, joints)
        self.assertFalse(report["dof_exact"])
        self.assertEqual(report["dof"], 1)
        self.assertEqual(report["dof_lower_bound"], 0)
        self.assertTrue(any("Gears" in text for text in report["limits"]))

    def test_unsolved_pose_is_solved_on_copies(self):
        bodies, joints = four_bar()
        bodies[1]["world"] = pose(0, 0, 0, 75).tolist()  # crank off its hinge angle
        before = [b["world"] for b in bodies]
        report = dx.analyze(bodies, joints)
        self.assertEqual(report["dof"], 1)
        self.assertFalse(report["pose_satisfied"])
        self.assertTrue(report["pose_satisfied_after_solve"])
        self.assertEqual(before, [b["world"] for b in bodies])  # inputs never move

    def test_slider_limit_state(self):
        bodies = [body("G", pose(), True), body("S", pose(0, 0, 8))]
        slider = joint("Sl", "Slider", "G", "S", bodies, pose(), pose(0, 0, 8),
                       length_max=8.0)
        slider["local2"] = (np.linalg.inv(np.array(bodies[1]["world"])) @ pose(0, 0, 8)).tolist()
        report = dx.analyze(bodies, [slider])
        self.assertEqual(report["limit_mates"][0]["state"], "at_max")
        self.assertEqual(report["dof"], 1)  # the limit is an inequality: no DOF is removed

    def test_twenty_part_chain_is_fast_and_exact(self):
        bodies = [body("B0", pose(), True)] + [body("B%d" % i, pose(10.0 * i)) for i in range(1, 21)]
        joints = [joint("R%d" % i, "Revolute", "B%d" % (i - 1), "B%d" % i, bodies, pose(10.0 * i))
                  for i in range(1, 21)]
        start = time.perf_counter()
        report = dx.analyze(bodies, joints)
        elapsed = time.perf_counter() - start
        self.assertEqual(report["dof"], 20)
        self.assertEqual(report["classification"], "under_constrained")
        self.assertLess(elapsed, 10.0)


class OperationWiring(unittest.TestCase):
    def test_dof_operation_is_registered_everywhere(self):
        from foamcad.cad import assembly_operations
        from foamcad.facade import param_spec
        self.assertIn("CAD.ASSEMBLY.DOF", assembly_operations.HANDLERS)
        self.assertIn("CAD.ASSEMBLY.DOF", param_spec.SPEC)
        matrix = (Path(__file__).resolve().parents[1] / "Resources"
                  / "capability-assurance-matrix.csv").read_text(encoding="utf-8")
        self.assertIn("\nCAD.ASSEMBLY.DOF,", matrix)


if __name__ == "__main__":
    unittest.main()
