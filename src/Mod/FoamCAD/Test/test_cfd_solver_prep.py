# SPDX-License-Identifier: LGPL-2.1-or-later
"""Wave D2 pure-Python tests: the arithmetic and tables behind the CFD solver-prep tools.

Plain CPython (no FoamCAD). Geometry behaviour is in `cfd_solver_prep_check.py` (native).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cfd import solver_hints as sh  # noqa: E402
from foamcad.semantic.region import THIN_SURFACE_INTERPRETATIONS  # noqa: E402


class RefinementPresets(unittest.TestCase):
    def test_body_of_influence_is_a_fraction_of_the_characteristic_length(self):
        v = sh.preset_values("body_of_influence", 200.0)
        self.assertAlmostEqual(v["margin_mm"], 30.0)
        self.assertEqual((v["upstream_mm"], v["downstream_mm"], v["needs_flow"]), (0.0, 0.0, False))

    def test_wake_extends_downstream_and_needs_a_flow(self):
        v = sh.preset_values("Wake", 100.0)
        self.assertAlmostEqual(v["downstream_mm"], 300.0)
        self.assertAlmostEqual(v["upstream_mm"], 25.0)
        self.assertTrue(v["needs_flow"])

    def test_unknown_preset_and_zero_length_are_refused_by_name(self):
        with self.assertRaises(ValueError) as caught:
            sh.preset_values("huge", 10.0)
        self.assertIn("body_of_influence", str(caught.exception))
        with self.assertRaises(ValueError):
            sh.preset_values("wake", 0.0)


class BaffleTreatment(unittest.TestCase):
    def test_two_sided_is_a_baffle_pair_and_one_sided_an_internal_wall(self):
        self.assertEqual(sh.baffle_treatment("two")[0], "baffle_pair")
        self.assertEqual(sh.baffle_treatment("one")[0], "internal_wall")

    def test_thickness_makes_a_cht_baffle_only_when_two_sided(self):
        interp, note = sh.baffle_treatment("two", 0.5)
        self.assertEqual(interp, "thickened_solid")
        self.assertIn("0.5", note)
        with self.assertRaises(ValueError):
            sh.baffle_treatment("one", 0.5)

    def test_every_interpretation_is_in_the_closed_set(self):
        for sides, t in (("two", 0), ("one", 0), ("two", 1.0)):
            self.assertIn(sh.baffle_treatment(sides, t)[0], THIN_SURFACE_INTERPRETATIONS)

    def test_bad_sides_and_negative_thickness_are_refused(self):
        with self.assertRaises(ValueError):
            sh.baffle_treatment("three")
        with self.assertRaises(ValueError):
            sh.baffle_treatment("two", -1.0)


class EnclosureTags(unittest.TestCase):
    def test_ground_symmetry_and_flow_ends_with_farfield_for_the_rest(self):
        tags = sh.enclosure_tags("+x", ground="-z", symmetry="-y")
        self.assertEqual(tags["-z"], "ground")
        self.assertEqual(tags["-y"], "symmetry")
        self.assertEqual((tags["-x"], tags["+x"]), ("inlet", "outlet"))
        self.assertEqual((tags["+y"], tags["+z"]), ("farfield", "farfield"))
        self.assertEqual(len(tags), 6)

    def test_flow_along_minus_z_swaps_the_ends(self):
        tags = sh.enclosure_tags("-z", flow_ends=True, rest=None)
        self.assertEqual(tags, {"+z": "inlet", "-z": "outlet"})

    def test_a_side_cannot_take_two_roles(self):
        with self.assertRaises(ValueError):
            sh.enclosure_tags("+x", ground="-x")

    def test_parse_refuses_unknown_side_and_role(self):
        with self.assertRaises(ValueError):
            sh.parse_face_tags({"top": "ground"})
        with self.assertRaises(ValueError):
            sh.parse_face_tags({"-z": "floor"})
        with self.assertRaises(ValueError):
            sh.parse_face_tags(["-z"])


class SizeHints(unittest.TestCase):
    def test_three_cells_across_a_gap(self):
        self.assertAlmostEqual(sh.proximity_hint_mm(1.5, 3), 0.5)

    def test_zero_gap_and_zero_cells_are_refused(self):
        with self.assertRaises(ValueError):
            sh.proximity_hint_mm(0.0)
        with self.assertRaises(ValueError):
            sh.proximity_hint_mm(1.0, 0)

    def test_finest_hint_wins(self):
        self.assertEqual(sh.merge_hint(None, 2.0), 2.0)
        self.assertEqual(sh.merge_hint(1.0, 2.0), 1.0)
        self.assertEqual(sh.merge_hint(3.0, 2.0), 2.0)

    def test_tag_roundtrip_replaces_the_old_value(self):
        tags = sh.with_tag(frozenset({"x"}), sh.SIZE_TAG, 2.5)
        tags = sh.with_tag(tags, sh.SIZE_TAG, 1.25)
        self.assertEqual(sh.tag_value(tags, sh.SIZE_TAG), 1.25)
        self.assertIn("x", tags)
        self.assertEqual(len([t for t in tags if t.startswith(sh.SIZE_TAG)]), 1)


class ShareTolerance(unittest.TestCase):
    def test_joint_gap_sets_the_tolerance_with_margin(self):
        tol, why = sh.estimate_tolerance([0.0, 0.02, 0.05], 1000.0)
        self.assertAlmostEqual(tol, 0.055)
        self.assertIn("joint gap", why)

    def test_a_real_gap_is_not_a_tolerance(self):
        tol, _ = sh.estimate_tolerance([5.0], 1000.0)  # 5 mm > 1e-3 * 1000 mm
        self.assertAlmostEqual(tol, 1e-3)

    def test_touching_bodies_get_the_numerical_glue(self):
        tol, why = sh.estimate_tolerance([], 200.0)
        self.assertAlmostEqual(tol, 2e-4)
        self.assertIn("diagonal", why)

    def test_overlap_owner(self):
        self.assertEqual(sh.overlap_owner_index("first", 0, 2), (0, 2))
        self.assertEqual(sh.overlap_owner_index("last", 0, 2), (2, 0))
        with self.assertRaises(ValueError):
            sh.overlap_owner_index("refuse", 0, 1)


class GapCloseDisclosure(unittest.TestCase):
    def test_a_body_whose_volume_changed_is_named(self):
        """D-B030-6: closing a 0.5 mm gap moved a face (16000 -> 16133.3 mm^3) and no message said so."""
        from types import SimpleNamespace as NS

        from foamcad.cfd.solver_prep import volume_changes

        def body(name, *volumes):
            return NS(Name=name, Shape=NS(Solids=[NS(Volume=v) for v in volumes]))

        fluid, solid = body("Fluid", 24000.0), body("Solid", 16133.333)
        lines = volume_changes((fluid, solid), {"Fluid": 24000.0, "Solid": 16000.0})
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("Solid: a face moved"))
        self.assertIn("+133.333 mm^3", lines[0])


if __name__ == "__main__":
    unittest.main()
