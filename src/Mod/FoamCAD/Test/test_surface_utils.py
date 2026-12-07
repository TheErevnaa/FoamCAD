# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-25: pure helpers of the surface utilities (no FoamCAD needed)."""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from foamcad.cad import surface_utils as su
    from foamcad.cad.handlers import GeometryError
    from foamcad.facade.envelope import Quantity
except ImportError as exc:  # pragma: no cover - the kernel side imports FoamCAD lazily
    su = None
    REASON = str(exc)


def mm(v):
    return Quantity(float(v), "mm")


def bezier(poles, s):
    """de Casteljau value of a Bezier with `poles` at s."""
    pts = [list(p) for p in poles]
    while len(pts) > 1:
        pts = [[a + s * (b - a) for a, b in zip(p, q)] for p, q in zip(pts, pts[1:])]
    return pts[0]


@unittest.skipIf(su is None, "surface_utils not importable")
class ExtrapolateRow(unittest.TestCase):
    def test_continues_the_polynomial(self):
        poles = [(0, 0, 0, 1), (1, 2, 0, 1), (3, 1, 1, 1), (4, 3, 0, 1)]
        for t in (1.0, 1.3, 2.0):
            ext = su.extrapolate_row(poles, t)
            self.assertEqual(len(ext), len(poles))
            for s in (0.0, 0.25, 0.5, 0.9, 1.0):
                got = bezier(ext, s)
                want = bezier(poles, s * t)
                for g, w in zip(got, want):
                    self.assertAlmostEqual(g, w, places=10)

    def test_t_one_is_identity_and_ends_match(self):
        poles = [(0, 0, 0, 1), (1, 1, 0, 2), (2, 0, 0, 1)]
        ext = su.extrapolate_row(poles, 1.0)
        for a, b in zip(ext, poles):
            for x, y in zip(a, b):
                self.assertAlmostEqual(x, y)
        self.assertEqual(su.extrapolate_row(poles, 1.7)[0], list(poles[0]))


@unittest.skipIf(su is None, "surface_utils not importable")
class Solve(unittest.TestCase):
    def test_inverts_increasing_function(self):
        x = su.solve_increasing(lambda v: v * v + v, 6.0, 0.01)
        self.assertAlmostEqual(x, 2.0, places=8)

    def test_unreachable_target_refuses(self):
        with self.assertRaises(su.SurfaceUtilityError):
            su.solve_increasing(lambda v: math.atan(v), 5.0, 1.0)


@unittest.skipIf(su is None, "surface_utils not importable")
class Options(unittest.TestCase):
    def test_side_distances(self):
        self.assertEqual(su.side_distances(4.0, "normal"), (4.0,))
        self.assertEqual(su.side_distances(4.0, "reverse"), (-4.0,))
        self.assertEqual(su.side_distances(4.0, "symmetric"), (2.0, -2.0))

    def test_legacy_offsets(self):
        self.assertEqual(su.legacy_offsets(4.0, "normal"), (4.0, 0.0, False))
        self.assertEqual(su.legacy_offsets(4.0, "reverse"), (4.0, 0.0, True))
        self.assertEqual(su.legacy_offsets(4.0, "symmetric"), (2.0, 2.0, False))

    def test_skin_positions_and_mode(self):
        self.assertEqual(su.skin_positions(2.0, 1.0), (2.0, -1.0))
        self.assertEqual(su.side_mode(2.0, 1.0), "both")
        self.assertEqual(su.side_mode(2.0, 0.0), "both")
        self.assertEqual(su.side_mode(0.0, 1.0), "both")
        self.assertEqual(su.side_mode(1.0, -0.5), "positive")   # skins at +1 and +0.5
        self.assertEqual(su.side_mode(-0.5, 1.0), "negative")   # skins at -0.5 and -1

    def test_quad_roots(self):
        self.assertEqual(sorted(su.quad_roots(2.0, -3.0, 1.0)), [1.0, 2.0])   # (s-1)(s-2)
        self.assertEqual(su.quad_roots(1.0, -0.5, 0.0), [2.0])                # linear
        self.assertEqual(su.quad_roots(1.0, 0.0, 1.0), [])                    # no real root

    def test_thicken_options_legacy(self):
        opts = su.thicken_options({"thickness": mm(3), "side": "Symmetric"})
        self.assertEqual(opts, {"offset1": 1.5, "offset2": 1.5, "reverse": False,
                                "tolerance": su.DEFAULT_TOLERANCE_MM, "thickness": 3.0, "side": "symmetric",
                                "walls": "normal", "wall_direction": None, "face_offsets": None})
        self.assertEqual(su.thicken_options({"thickness": mm(3)})["side"], "normal")
        rev = su.thicken_options({"thickness": mm(3), "side": "reverse"})
        self.assertEqual((rev["offset1"], rev["offset2"], rev["reverse"]), (3.0, 0.0, True))

    def test_thicken_options_offsets(self):
        opts = su.thicken_options({"offset1": mm(2), "offset2": mm(1), "reverse": True, "tolerance": mm(0.1)})
        self.assertEqual(opts, {"offset1": 2.0, "offset2": 1.0, "reverse": True, "tolerance": 0.1,
                                "thickness": None, "side": None,
                                "walls": "normal", "wall_direction": None, "face_offsets": None})
        one = su.thicken_options({"offset1": mm(2)})
        self.assertEqual((one["offset2"], one["reverse"]), (0.0, False))
        # Either offset may be negative while the solid stays thicker than the tolerance.
        neg = su.thicken_options({"offset1": mm(1), "offset2": mm(-0.5)})
        self.assertEqual((neg["offset1"], neg["offset2"]), (1.0, -0.5))
        neg = su.thicken_options({"offset1": mm(-0.5), "offset2": mm(1)})
        self.assertEqual((neg["offset1"], neg["offset2"]), (-0.5, 1.0))
        self.assertEqual(su.thicken_options({"offset1": mm(0), "offset2": mm(1)})["offset1"], 0.0)
        # None for an optional key is absent (round-3 NEW-11).
        self.assertEqual(su.thicken_options({"offset1": mm(2), "offset2": None, "reverse": None,
                                             "side": None, "thickness": None, "tolerance": None}),
                         su.thicken_options({"offset1": mm(2)}))

    def test_thicken_options_refusals(self):
        for bad in ({}, {"thickness": mm(0)}, {"thickness": mm(-1)}, {"thickness": 3},
                    {"thickness": mm(3), "side": "both"},
                    {"thickness": mm(3), "offset1": mm(1)},             # both forms
                    {"offset1": mm(1), "side": "normal"},               # side only with thickness
                    {"thickness": mm(3), "offset2": mm(1)},             # offset2 only with offset1
                    {"thickness": mm(3), "reverse": True},              # reverse only with offset1
                    {"offset2": mm(1)}, {"reverse": True}, {"side": "normal"},
                    {"offset1": mm(1), "reverse": "yes"}, {"offset1": mm(1), "reverse": 1},
                    {"offset1": 1}, {"offset1": mm(1), "offset2": 1},
                    {"offset1": mm(0)},                                  # zero thickness
                    {"offset1": mm(1), "offset2": mm(-1)},               # zero thickness
                    {"offset1": mm(1), "offset2": mm(-2)},               # negative thickness
                    {"offset1": mm(0.005), "offset2": mm(0.005)},        # = tolerance (0.01)
                    {"thickness": mm(0.01)},                              # BUG-286: not above tolerance
                    {"thickness": mm(0.001)},
                    {"offset1": mm(0.0005), "tolerance": mm(0.001)}):
            with self.assertRaises(GeometryError, msg=bad):
                su.thicken_options(bad)

    def test_element_name_survives_a_lost_element_map(self):
        for raw, want in (("Face1", "Face1"), ("?Face1", "Face1"), (";:H1b,F;:M2,F.Face12", "Face12"),
                          ("Edge3", "Edge3")):
            self.assertEqual(su._element(raw), want)

    def test_thicken_options_thicker_than_tolerance_is_accepted(self):
        self.assertEqual(su.thicken_options({"thickness": mm(0.011)})["offset1"], 0.011)
        self.assertEqual(su.thicken_options({"thickness": mm(0.0005), "tolerance": mm(1e-4)})["offset1"], 0.0005)

    def test_offset_options(self):
        self.assertEqual(su.offset_options({"distance": mm(-2), "tolerance": mm(0.1)}),
                         {"distance": -2.0, "tolerance": 0.1})
        for bad in ({}, {"distance": mm(0)}, {"distance": mm(2), "tolerance": mm(0)}):
            with self.assertRaises(GeometryError, msg=bad):
                su.offset_options(bad)

    def test_trim_options(self):
        self.assertEqual(su.trim_options({})["mode"], "split")
        opts = su.trim_options({"keep": [[mm(1), mm(2), mm(0)]], "direction": [0, 0, 1]})
        self.assertEqual((opts["mode"], opts["points"], opts["direction"]),
                         ("keep", [(1.0, 2.0, 0.0)], (0.0, 0.0, 1.0)))
        for bad in ({"keep": [], }, {"keep": [[1, 2, 3]]}, {"keep": [[mm(1)]]},
                    {"keep": [[mm(1), mm(0), mm(0)]], "discard": [[mm(1), mm(0), mm(0)]]},
                    {"direction": [0, 0, 0]}, {"direction": [0, 1]}, {"direction": [True, 0, 0]}):
            with self.assertRaises(GeometryError, msg=bad):
                su.trim_options(bad)


@unittest.skipIf(su is None, "surface_utils not importable")
class Components(unittest.TestCase):
    def test_counts_groups(self):
        self.assertEqual(su.components([], 1), 1)
        self.assertEqual(su.components([(0, 1), (1, 2)], 3), 1)
        self.assertEqual(su.components([(0, 1)], 3), 2)

    def test_orientation_flips_follow_the_first_face(self):
        # strip of 4: faces 1 and 3 (0-based) run each shared edge the same way as their neighbour.
        rel = [(0, 1, True), (1, 2, True), (2, 3, True)]
        self.assertEqual(su.orientation_flips(4, rel), {1, 3})
        self.assertEqual(su.orientation_flips(4, [(0, 1, False), (1, 2, False), (2, 3, False)]), set())
        self.assertEqual(su.orientation_flips(1, []), set())
        # the first face is never flipped, whatever the walk order
        self.assertEqual(su.orientation_flips(3, [(2, 1, True), (1, 0, False)]), {2})

    def test_orientation_flips_refuse_a_moebius_loop(self):
        self.assertIsNone(su.orientation_flips(3, [(0, 1, False), (1, 2, False), (2, 0, True)]))
        self.assertEqual(su.orientation_flips(3, [(0, 1, False), (1, 2, False), (2, 0, False)]), set())

    def test_ladder_starts_exact_and_grows(self):
        self.assertEqual(su.LADDER[0], (0.0, 9))
        self.assertEqual(sorted({s for _, s in su.LADDER}), [9, 17, 33])
        self.assertLessEqual(max(f for f, _ in su.LADDER), 1e-3)

    def test_ops_registered(self):
        self.assertEqual(set(su.SURFACE_UTILITY_HANDLERS), set(su.OPS.values()))


if __name__ == "__main__":
    unittest.main()
