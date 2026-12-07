# SPDX-License-Identifier: LGPL-2.1-or-later
"""Opening proposals, ownership review, leak-to-opening mapping, adjacency (G1, CF-4 / CR-12).

The decisions the Volume Extract review makes, with no geometry kernel: which
detected loops may be offered as caps, which need a human first, which proposed
but unaccepted opening a leak path runs through, and which fluid volumes touch.
Runs without FoamCAD: this module is pure arithmetic and bookkeeping.

The geometry half (finding the loops on real shapes, building the caps) is
`Test/volume_extract_check.py`.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.cfd import volume_review as vr  # noqa: E402


def loop(obj, centre, area, planar=True, closed=True, normal=(0.0, 0.0, 1.0)):
    return {"object": obj, "centre": centre, "area_mm2": area, "planar": planar,
            "closed": closed, "normal": normal, "kind": "free_loop"}


class TestNumbering(unittest.TestCase):
    def test_ids_are_per_object_and_independent_of_input_order(self):
        a = [loop("Duct", (100, 0, 0), 50.0), loop("Duct", (0, 0, 0), 50.0),
             loop("Pipe", (5, 5, 5), 10.0)]
        first = vr.number_proposals(a)
        second = vr.number_proposals(list(reversed(a)))
        self.assertEqual(sorted(p["id"] for p in first), ["Duct:O1", "Duct:O2", "Pipe:O1"])
        by_centre = lambda ps: {tuple(p["centre"]): p["id"] for p in ps}  # noqa: E731
        self.assertEqual(by_centre(first), by_centre(second))
        # The id order follows position, not detection order: Duct:O1 is the lower x.
        self.assertEqual(by_centre(first)[(0, 0, 0)], "Duct:O1")


class TestClassification(unittest.TestCase):
    def test_a_plain_planar_loop_is_proposable(self):
        (p,) = vr.classify_proposals(vr.number_proposals([loop("Duct", (0, 0, 0), 50.0)]))
        self.assertEqual(p["status"], "proposed")
        self.assertEqual(p["reasons"], [])

    def test_a_nonplanar_loop_is_not_flat_cappable(self):
        (p,) = vr.classify_proposals(
            vr.number_proposals([loop("Duct", (0, 0, 0), 50.0, planar=False)]))
        self.assertEqual(p["status"], "needs_review")
        self.assertIn("not planar", p["reasons"][0])

    def test_an_unclosed_loop_is_not_cappable(self):
        (p,) = vr.classify_proposals(
            vr.number_proposals([loop("Duct", (0, 0, 0), 50.0, closed=False)]))
        self.assertEqual(p["status"], "needs_review")
        self.assertIn("not closed", p["reasons"][0])

    def test_coincident_loops_of_two_bodies_are_a_joint_not_an_opening(self):
        ps = vr.classify_proposals(vr.number_proposals(
            [loop("A", (0, 0, 10), 78.5), loop("B", (0, 0, 10), 78.5),
             loop("A", (50, 0, 0), 78.5)]), tol=1e-3)
        status = {p["id"]: p["status"] for p in ps}
        self.assertEqual(status["A:O1"], "needs_review")  # (0,0,10) shared with B
        self.assertEqual(status["B:O1"], "needs_review")
        self.assertEqual(status["A:O2"], "proposed")
        shared = next(p for p in ps if p["id"] == "A:O1")
        self.assertIn("B", " ".join(shared["reasons"]))

    def test_overlap_with_another_wall_is_ownership_review(self):
        (p,) = vr.classify_proposals(
            vr.number_proposals([loop("A", (0, 0, 0), 50.0)]), overlaps={"A:O1": ["Block"]})
        self.assertEqual(p["status"], "needs_review")
        self.assertIn("Block", p["reasons"][0])


class TestCloseGaps(unittest.TestCase):
    """BUG-460: the sew tolerance that closes every unclosed loop is one number the panel can apply."""

    def classified(self, *loops):
        return vr.classify_proposals(vr.number_proposals(list(loops)))

    def test_the_recommended_tolerance_is_the_widest_gap_with_margin(self):
        a = dict(loop("Duct", (0, 0, 0), 50.0, closed=False), gap_mm=0.02)
        b = dict(loop("Duct", (30, 0, 0), 50.0, closed=False), gap_mm=0.08)
        self.assertAlmostEqual(vr.recommended_sew_tolerance(self.classified(a, b)), 0.1, places=9)

    def test_nothing_to_close_is_none(self):
        self.assertIsNone(vr.recommended_sew_tolerance(self.classified(loop("Duct", (0, 0, 0), 50.0))))

    def test_an_unclosed_loop_with_no_single_gap_is_not_counted(self):
        broken = dict(loop("Duct", (0, 0, 0), 50.0, closed=False), gap_mm=None)
        self.assertIsNone(vr.recommended_sew_tolerance(self.classified(broken)))


class TestPairEnds(unittest.TestCase):
    """BUG-460 r2: a loop sewn at a tolerance is closed when every free end has a partner within it."""

    def test_corners_left_apart_by_sewing_pair_up_within_the_tolerance(self):
        ends = [(40.025, 40, 40), (40, 0, 40), (40.05, 40, 40), (40.05, 0, 40)]
        pairs = vr.pair_ends(ends, 0.0625)
        self.assertEqual(len(pairs), 2)
        self.assertTrue(all(math.dist(a, b) <= 0.0625 for a, b in pairs))

    def test_an_end_further_than_the_tolerance_leaves_the_loop_open(self):
        self.assertIsNone(vr.pair_ends([(0, 0, 0), (0.3, 0, 0)], 0.1))

    def test_an_odd_or_empty_set_of_ends_has_no_pairing(self):
        self.assertIsNone(vr.pair_ends([], 1.0))
        self.assertIsNone(vr.pair_ends([(0, 0, 0), (0, 0, 0.01), (5, 0, 0)], 1.0))


class TestAcceptance(unittest.TestCase):
    def setUp(self):
        self.ps = vr.classify_proposals(vr.number_proposals(
            [loop("D", (0, 0, 0), 5.0), loop("D", (9, 0, 0), 5.0),
             loop("D", (20, 0, 0), 5.0, planar=False)]))

    def test_accepting_none_is_valid(self):
        self.assertEqual(vr.accepted_proposals(self.ps, []), [])

    def test_accepting_known_ids_returns_those_proposals_in_order(self):
        got = vr.accepted_proposals(self.ps, ["D:O2", "D:O1"])
        self.assertEqual([p["id"] for p in got], ["D:O1", "D:O2"])

    def test_unknown_id_is_refused_with_the_known_ones_named(self):
        with self.assertRaises(vr.OpeningReviewError) as ctx:
            vr.accepted_proposals(self.ps, ["D:O9"])
        self.assertIn("D:O9", str(ctx.exception))
        self.assertIn("D:O1", str(ctx.exception))

    def test_ambiguous_id_is_refused_with_a_review_request(self):
        with self.assertRaises(vr.OpeningReviewError) as ctx:
            vr.accepted_proposals(self.ps, ["D:O1", "D:O3"])
        message = str(ctx.exception)
        self.assertIn("D:O3", message)
        self.assertIn("review", message)
        self.assertIn("not planar", message)

    def test_duplicate_ids_are_refused(self):
        with self.assertRaises(vr.OpeningReviewError):
            vr.accepted_proposals(self.ps, ["D:O1", "D:O1"])


class TestLeakToOpening(unittest.TestCase):
    def setUp(self):
        self.ps = vr.classify_proposals(vr.number_proposals(
            [loop("D", (0, 0, 0), math.pi * 25.0), loop("D", (100, 0, 0), math.pi * 25.0)]))

    def test_a_leak_at_an_unaccepted_opening_names_it(self):
        found = vr.unclosed_openings(self.ps, accepted=["D:O1"], points=[(101.0, 0.5, 0.0)])
        self.assertEqual([f["id"] for f in found], ["D:O2"])
        self.assertEqual(found[0]["centre"], [100, 0, 0])

    def test_a_leak_elsewhere_names_nothing(self):
        self.assertEqual(
            vr.unclosed_openings(self.ps, accepted=["D:O1"], points=[(50.0, 40.0, 0.0)]), [])

    def test_an_accepted_opening_is_never_reported_as_unclosed(self):
        self.assertEqual(
            vr.unclosed_openings(self.ps, accepted=["D:O1", "D:O2"], points=[(100.0, 0, 0)]), [])

    def test_a_path_through_the_opening_counts_even_if_the_location_is_far(self):
        found = vr.unclosed_openings(
            self.ps, accepted=["D:O1"],
            points=[(60.0, 40.0, 0.0), (99.0, 1.0, 0.0), (130.0, 0.0, 0.0)])
        self.assertEqual([f["id"] for f in found], ["D:O2"])


class TestAdjacency(unittest.TestCase):
    def test_pairs_inside_the_gap_bound_are_reported_with_their_kind(self):
        got = vr.adjacency({(0, 1): 0.0, (0, 2): 3.0, (1, 2): 50.0}, contact_tol=1e-6, max_gap=10.0)
        self.assertEqual(got, [
            {"a": 0, "b": 1, "gap_mm": 0.0, "kind": "shared_interface"},
            {"a": 0, "b": 2, "gap_mm": 3.0, "kind": "thin_wall"},
        ])

    def test_nothing_adjacent_is_an_empty_list_not_an_error(self):
        self.assertEqual(vr.adjacency({(0, 1): 50.0}, contact_tol=1e-6, max_gap=10.0), [])


class TestDescriptions(unittest.TestCase):
    def test_proposal_line_has_id_size_and_review_flag(self):
        ps = vr.classify_proposals(vr.number_proposals(
            [dict(loop("D", (0, 0, 0), math.pi * 16.0), equivalent_diameter_mm=8.0, normal=(1.0, 0.0, 0.0)),
             loop("D", (9, 0, 0), 5.0, planar=False)]))
        self.assertEqual(vr.describe_proposal(ps[0]), "D:O1  D=8 mm  A=50.27 mm2  out (1.00, 0.00, 0.00)")
        self.assertTrue(vr.describe_proposal(ps[1]).endswith("[needs review]"))

    def test_leak_lines(self):
        self.assertEqual(
            vr.describe_leak(1, {"location": [7.3, -20.0, 0.0], "gap_mm": 0.2, "between": [0, 1]}),
            "Leak 1: 0.2 mm gap at (7.3, -20.0, 0.0) between solids [0, 1]")
        self.assertEqual(
            vr.describe_leak(2, {"location": None, "gap_mm": None, "openings": [{"id": "M:O3"}]}),
            "Leak 2: passage through opening M:O3")


class TestReviewState(unittest.TestCase):
    """What the panel's checkboxes mean as operation parameters."""

    def setUp(self):
        self.ps = vr.classify_proposals(vr.number_proposals(
            [loop("D", (0, 0, 0), 5.0), loop("D", (9, 0, 0), 5.0),
             loop("D", (20, 0, 0), 5.0, planar=False)]))
        self.state = vr.ReviewState(self.ps)

    def test_nothing_is_accepted_until_the_user_ticks_it(self):
        self.assertEqual(self.state.params(), {})

    def test_ticked_ids_become_caps_accepted(self):
        self.state.set_accepted("D:O2", True)
        self.state.set_accepted("D:O1", True)
        self.assertEqual(self.state.params()["caps_accepted"], ["D:O1", "D:O2"])

    def test_an_ambiguous_proposal_cannot_be_ticked(self):
        with self.assertRaises(vr.OpeningReviewError):
            self.state.set_accepted("D:O3", True)

    def test_unticking_removes_it(self):
        self.state.set_accepted("D:O1", True)
        self.state.set_accepted("D:O1", False)
        self.assertEqual(self.state.params(), {})

    def test_a_seed_is_passed_through(self):
        self.state.seed = (1.0, 2.0, 3.0)
        self.assertEqual(self.state.params()["seed"], [1.0, 2.0, 3.0])


class TestCappedPortVolume(unittest.TestCase):
    """The Q10-lite closed form is itself checked against numeric integration."""

    def test_port_volume_matches_numeric_integration(self):
        import _volume_fixtures as vf  # pure helpers shared with the check

        R, r, L = 15.0, 4.0, 50.0
        steps = 20000
        total = 0.0
        for i in range(steps):
            rho = (i + 0.5) * r / steps
            total += 2 * math.pi * rho * (L - math.sqrt(R * R - rho * rho)) * (r / steps)
        self.assertAlmostEqual(vf.port_outside_sphere(R, r, L), total, delta=total * 1e-6)

    def test_plenum_volume_sums_sphere_and_ports(self):
        import _volume_fixtures as vf

        R, r = 15.0, 4.0
        v = vf.plenum_volume(R, r, [50.0, 50.0, 40.0])
        expect = 4.0 / 3.0 * math.pi * R ** 3 + 2 * vf.port_outside_sphere(R, r, 50.0) \
            + vf.port_outside_sphere(R, r, 40.0)
        self.assertAlmostEqual(v, expect, delta=1e-9)


def circle(centre, radius, normal=(0.0, 0.0, 1.0), n=48):
    """A planar outline for a loop centred at `centre`, in the plane normal to `normal`."""
    ref = (1.0, 0.0, 0.0) if abs(normal[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = (ref[1] * normal[2] - ref[2] * normal[1], ref[2] * normal[0] - ref[0] * normal[2],
         ref[0] * normal[1] - ref[1] * normal[0])
    un = math.sqrt(sum(x * x for x in u))
    u = tuple(x / un for x in u)
    v = (normal[1] * u[2] - normal[2] * u[1], normal[2] * u[0] - normal[0] * u[2],
         normal[0] * u[1] - normal[1] * u[0])
    return [[centre[k] + radius * (math.cos(2 * math.pi * i / n) * u[k] + math.sin(2 * math.pi * i / n) * v[k])
             for k in range(3)] for i in range(n)]


class TestCloseOpeningsAreNotConfused(unittest.TestCase):
    """BUG-462: a leak through one of two close openings names that one only."""

    def setUp(self):
        a = dict(loop("D", (0.0, 0.0, 0.0), math.pi * 16.0), outline=circle((0, 0, 0), 4.0))
        b = dict(loop("D", (5.0, 0.0, 0.0), math.pi * 16.0), outline=circle((5, 0, 0), 4.0))
        self.ps = vr.classify_proposals(vr.number_proposals([a, b]))

    def test_the_path_through_one_opening_names_only_that_one(self):
        path = [(-0.2, 0.0, -10.0), (-0.2, 0.0, 10.0)]
        found = vr.unclosed_openings(self.ps, accepted=[], points=[(-0.2, 0.0, 0.0)] + path, path=path)
        self.assertEqual([f["id"] for f in found], ["D:O1"])
        self.assertEqual(found[0]["how"], "crosses")

    def test_a_path_that_crosses_neither_names_the_nearest_as_near(self):
        path = [(2.5, 5.0, -1.0), (2.5, 5.0, 1.0)]
        found = vr.unclosed_openings(self.ps, accepted=[], points=path, path=path)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["how"], "near")

    def test_a_path_through_both_names_both(self):
        path = [(2.5, 0.0, -10.0), (2.5, 0.0, 10.0)]
        found = vr.unclosed_openings(self.ps, accepted=[], points=path, path=path)
        self.assertEqual(sorted(f["id"] for f in found), ["D:O1", "D:O2"])


class TestFilledCaps(unittest.TestCase):
    """BUG-460: a closed non-planar loop can be capped by a filled surface."""

    def test_a_fillable_nonplanar_loop_is_proposed_with_its_cap_kind(self):
        (p,) = vr.classify_proposals(vr.number_proposals(
            [dict(loop("Duct", (0, 0, 0), 50.0, planar=False), fillable=True)]))
        self.assertEqual(p["status"], "proposed")
        self.assertEqual(p["cap_kind"], "filled")
        self.assertEqual(p["reasons"], [])
        self.assertIn("filled", vr.describe_proposal(p))

    def test_a_nonplanar_loop_that_cannot_be_filled_still_needs_review(self):
        (p,) = vr.classify_proposals(vr.number_proposals(
            [dict(loop("Duct", (0, 0, 0), 50.0, planar=False), fillable=False)]))
        self.assertEqual(p["status"], "needs_review")

    def test_an_unclosed_loop_is_refused_even_if_marked_fillable(self):
        (p,) = vr.classify_proposals(vr.number_proposals(
            [dict(loop("Duct", (0, 0, 0), 50.0, planar=False, closed=False), fillable=True)]))
        self.assertEqual(p["status"], "needs_review")
        self.assertIn("not closed", p["reasons"][0])

    def test_a_planar_loop_has_a_flat_cap_kind(self):
        (p,) = vr.classify_proposals(vr.number_proposals([loop("Duct", (0, 0, 0), 50.0)]))
        self.assertEqual(p["cap_kind"], "flat")


class TestSeedPlacement(unittest.TestCase):
    """BUG-463: the seed goes where the fluid is, shrinking until it clears thin walls."""

    def test_the_first_clear_depth_wins(self):
        calls = []

        def clear(origin, point):
            calls.append(point[2])
            return abs(point[2]) <= 1.0

        got = vr.pick_seed((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), 8.0, clear)
        self.assertIsNotNone(got)
        point, depth = got
        self.assertLessEqual(abs(point[2]), 1.0)
        self.assertEqual(calls[0], 4.0)  # tries half the scale first
        self.assertGreater(len(calls), 1)

    def test_the_other_side_is_tried_when_asked(self):
        def clear(origin, point):
            return point[2] < 0.0

        self.assertIsNone(vr.pick_seed((0, 0, 0), (0, 0, 1), 8.0, clear))
        point, _ = vr.pick_seed((0, 0, 0), (0, 0, 1), 8.0, clear, sides=(1, -1))
        self.assertLess(point[2], 0.0)

    def test_nothing_clear_is_none_not_a_guess(self):
        self.assertIsNone(vr.pick_seed((0, 0, 0), (0, 0, 1), 8.0, lambda o, p: False, sides=(1, -1)))


if __name__ == "__main__":
    unittest.main()
