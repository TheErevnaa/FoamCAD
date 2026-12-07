# SPDX-License-Identifier: LGPL-2.1-or-later
"""B4 / SF-9: surface transform, fair, deform and flatten (pure part: maps, solvers, options).

`surface_deform_native_check.py` builds the surfaces and measures them.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402

from foamcad.cad import surface_deform as sd  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from foamcad.facade import Quantity, params  # noqa: E402


def mmq(v):
    return Quantity(v, "mm")


def degq(v):
    return Quantity(v, "deg")


class Maps(unittest.TestCase):
    def test_bend_keeps_the_neutral_arc_length(self):
        # 90 deg over 100 mm: the point 50 mm along the neutral line sits on a circle of R = 100 / (pi/2).
        r = 100.0 / (math.pi / 2)
        x, y, z = sd.bend_map((50.0, 0.0, 0.0), (0, 0, 0), (0, 0, 1), (1, 0, 0), math.pi / 2, 100.0)
        phi = 50.0 / r
        self.assertAlmostEqual(x, r * math.sin(phi), places=9)
        self.assertAlmostEqual(y, r * (1 - math.cos(phi)), places=9)  # n = axis x direction = +y
        self.assertAlmostEqual(z, 0.0, places=9)

    def test_bend_is_identity_at_zero_angle_and_on_the_axis_plane(self):
        self.assertEqual(sd.bend_map((3, 4, 5), (0, 0, 0), (0, 0, 1), (1, 0, 0), 0.0, 100.0), (3, 4, 5))
        x, y, z = sd.bend_map((0.0, 0.0, 7.0), (0, 0, 0), (0, 0, 1), (1, 0, 0), 1.0, 100.0)
        self.assertAlmostEqual(x, 0.0)
        self.assertAlmostEqual(z, 7.0)

    def test_bend_moves_the_outer_fibre_less_than_the_inner(self):
        top = sd.bend_map((50.0, 0.0, 10.0), (0, 0, 0), (0, 1, 0), (1, 0, 0), math.pi / 2, 100.0)
        base = sd.bend_map((50.0, 0.0, 0.0), (0, 0, 0), (0, 1, 0), (1, 0, 0), math.pi / 2, 100.0)
        self.assertAlmostEqual(math.dist(top, base), 10.0, places=9)

    def test_twist_rotates_by_the_angle_share(self):
        x, y, z = sd.twist_map((10.0, 0.0, 50.0), (0, 0, 0), (0, 0, 1), math.pi / 2, 100.0)
        self.assertAlmostEqual(x, 10 * math.cos(math.pi / 4), places=9)
        self.assertAlmostEqual(y, 10 * math.sin(math.pi / 4), places=9)
        self.assertAlmostEqual(z, 50.0)
        # points on the axis never move
        self.assertEqual(sd.twist_map((0, 0, 30.0), (0, 0, 0), (0, 0, 1), 1.0, 100.0), (0, 0, 30.0))

    def test_lattice_identity_and_one_handle(self):
        box = ((0, 0, 0), (10, 10, 10))
        self.assertEqual(sd.lattice_map((3, 4, 5), box, (3, 3, 3), {}), (3, 4, 5))
        moved = sd.lattice_map((5, 5, 5), box, (3, 3, 3), {(1, 1, 1): (0, 0, 8.0)})
        self.assertAlmostEqual(moved[2], 5 + 8.0 / 8.0)  # Bernstein weight of the centre handle at the centre
        corner = sd.lattice_map((0, 0, 0), box, (3, 3, 3), {(0, 0, 0): (1, 2, 3)})
        self.assertEqual(corner, (1, 2, 3))


class Fair(unittest.TestCase):
    def grid(self):
        g = np.zeros((9, 9, 3))
        for i in range(9):
            for j in range(9):
                g[i, j] = (i * 10.0, j * 10.0, 0.0)
        g[4, 4, 2] = 3.0
        g[3, 5, 2] = -2.0
        return g

    def test_energy_drops_and_the_boundary_rows_stay(self):
        g = self.grid()
        out = sd.fair_poles(g, 1, 1e-6)
        self.assertLess(sd.pole_energy(out), sd.pole_energy(g))
        self.assertTrue(np.allclose(out[0], g[0]) and np.allclose(out[-1], g[-1]))
        self.assertTrue(np.allclose(out[:, 0], g[:, 0]) and np.allclose(out[:, -1], g[:, -1]))

    def test_hold_two_rows_keeps_the_next_row_too(self):
        g = self.grid()
        out = sd.fair_poles(g, 2, 1e-6)
        self.assertTrue(np.allclose(out[1], g[1]) and np.allclose(out[:, 1], g[:, 1]))

    def test_huge_weight_changes_nothing_and_small_changes_more(self):
        g = self.grid()
        self.assertLess(np.abs(sd.fair_poles(g, 1, 1e9) - g).max(), 1e-6)
        small = np.abs(sd.fair_poles(g, 1, 1e-4) - g).max()
        large = np.abs(sd.fair_poles(g, 1, 1.0) - g).max()
        self.assertGreater(small, large)

    def test_bound_search_meets_the_bound(self):
        g = self.grid()

        def deviation(p):
            return float(np.abs(p - g).max())

        free = deviation(sd.fair_poles(g, 1, 1e-9))
        for bound in (0.05, 0.3, free * 2):
            out, mu, reached = sd.fair_within(g, 1, deviation, bound)
            self.assertLessEqual(deviation(out), bound * 1.0001)
            self.assertEqual(reached, free > bound)
        self.assertGreater(free, 0.05)


class FairPeriodic(unittest.TestCase):
    """BUG-943: a periodic surface (cylinder, torus, closed loft) is faired around its seam, which is no boundary."""

    def ring(self, n=12, m=7, spike=0.8):
        g = np.zeros((n, m, 3))
        for i in range(n):
            a = 2 * math.pi * i / n
            for j in range(m):
                g[i, j] = (10 * math.cos(a), 10 * math.sin(a), j * 5.0)
        g[0, 3] += (spike, 0.0, 0.0)  # a bump exactly on the seam row (index 0)
        return g

    def test_the_seam_row_is_faired_like_any_other(self):
        g = self.ring()
        plain = sd.fair_poles(g, 1, 1e-6)  # non periodic: row 0 is a held boundary row
        self.assertTrue(np.allclose(plain[0], g[0]))
        wrapped = sd.fair_poles(g, 1, 1e-6, periodic=(True, False))
        self.assertGreater(np.abs(wrapped[0] - g[0]).max(), 0.05)
        self.assertLess(sd.pole_energy(wrapped, (True, False)), sd.pole_energy(g, (True, False)))

    def test_the_open_direction_still_holds_its_boundary_rows(self):
        g = self.ring()
        out = sd.fair_poles(g, 1, 1e-6, periodic=(True, False))
        self.assertTrue(np.allclose(out[:, 0], g[:, 0]) and np.allclose(out[:, -1], g[:, -1]))

    def test_wrap_energy_counts_the_second_difference_across_the_seam(self):
        g = np.zeros((6, 4, 3))
        g[0, :, 2] = 1.0  # a ridge on row 0
        open_e = sd.pole_energy(g)
        wrap_e = sd.pole_energy(g, (True, False))
        self.assertGreater(wrap_e, open_e)  # the neighbours of row 0 across the seam see the ridge too

    def test_a_both_periodic_net_needs_no_held_rows(self):
        n = 8
        g = np.zeros((n, n, 3))
        for i in range(n):
            for j in range(n):
                g[i, j] = (math.cos(2 * math.pi * i / n) * (3 + math.cos(2 * math.pi * j / n)),
                           math.sin(2 * math.pi * i / n) * (3 + math.cos(2 * math.pi * j / n)),
                           math.sin(2 * math.pi * j / n))
        g[2, 5] += (0.5, 0.0, 0.5)
        out = sd.fair_poles(g, 1, 1e-6, periodic=(True, True))
        self.assertLess(sd.pole_energy(out, (True, True)), sd.pole_energy(g, (True, True)))


class Flatten(unittest.TestCase):
    def cylinder_mesh(self, n=12, m=6, radius=20.0, sweep=math.pi / 2, height=50.0):
        pts, tris = [], []
        for i in range(n + 1):
            for j in range(m + 1):
                a = sweep * i / n
                pts.append((radius * math.cos(a), radius * math.sin(a), height * j / m))
        for i in range(n):
            for j in range(m):
                a = i * (m + 1) + j
                b = a + (m + 1)
                tris += [(a, b, b + 1), (a, b + 1, a + 1)]
        return np.array(pts), np.array(tris)

    def test_developable_mesh_flattens_without_stretch(self):
        pts, tris = self.cylinder_mesh()
        flat = sd.arap_flatten(pts, tris)
        stats = sd.strain_stats(pts, flat, tris)
        self.assertLess(stats["max_strain"], 2e-3)
        self.assertAlmostEqual(stats["area_ratio"], 1.0, places=2)

    def test_curved_mesh_reports_strain(self):
        pts = []
        tris = []
        n = 8
        for i in range(n + 1):
            for j in range(n + 1):
                x, y = (i - n / 2) * 5.0, (j - n / 2) * 5.0
                pts.append((x, y, 30.0 - math.sqrt(900.0 - x * x - y * y)))
        for i in range(n):
            for j in range(n):
                a = i * (n + 1) + j
                b = a + n + 1
                tris += [(a, b, b + 1), (a, b + 1, a + 1)]
        pts, tris = np.array(pts), np.array(tris)
        stats = sd.strain_stats(pts, sd.arap_flatten(pts, tris), tris)
        self.assertGreater(stats["max_strain"], 1e-3)

    def tube_mesh(self, n=24, m=6, radius=20.0, height=50.0):
        """A closed tube (the first and last column are the same vertices): an annulus, not a disc."""
        pts, tris = [], []
        for i in range(n):
            a = 2 * math.pi * i / n
            for j in range(m + 1):
                pts.append((radius * math.cos(a), radius * math.sin(a), height * j / m))
        for i in range(n):
            for j in range(m):
                a = i * (m + 1) + j
                b = ((i + 1) % n) * (m + 1) + j
                tris += [(a, b, b + 1), (a, b + 1, a + 1)]
        return np.array(pts), np.array(tris), n, m

    def dome_mesh(self, n=16, radius=30.0, span=40.0):
        pts, tris = [], []
        for i in range(n + 1):
            for j in range(n + 1):
                x, y = (i / n - 0.5) * span, (j / n - 0.5) * span
                pts.append((x, y, radius - math.sqrt(radius ** 2 - x * x - y * y)))
        for i in range(n):
            for j in range(n):
                a = i * (n + 1) + j
                b = a + n + 1
                tris += [(a, b, b + 1), (a, b + 1, a + 1)]
        return np.array(pts), np.array(tris)

    def test_lscm_start_is_conformal_on_a_developable_mesh(self):
        pts, tris = self.cylinder_mesh()
        flat = sd.lscm_flatten(pts, tris)
        stats = sd.strain_stats(pts, flat, tris)
        self.assertLess(stats["max_strain"], 0.05)
        self.assertEqual(stats["flipped"], 0)

    def test_a_seam_opens_a_closed_tube_into_a_strip(self):
        pts, tris, n, m = self.tube_mesh()
        closed = sd.unfold_mesh(pts, tris)
        self.assertGreater(closed["stats"]["max_strain"], 0.05)       # an annulus cannot lie flat uncut
        seam = {frozenset((j, j + 1)) for j in range(m)}     # one generator line: column 0, bottom to top
        cut = sd.unfold_mesh(pts, tris, cuts=seam)
        self.assertLess(cut["stats"]["max_strain"], 2e-3)
        self.assertEqual(cut["stats"]["flipped"], 0)
        self.assertEqual(len(cut["pieces"]), 1)
        self.assertAlmostEqual(cut["stats"]["area_ratio"], 1.0, places=3)
        # the two copies of a seam vertex end up one circumference (the 24-gon's perimeter) apart
        copies = np.flatnonzero(cut["origin"] == 0)
        self.assertEqual(len(copies), 2)
        gap = float(np.linalg.norm(cut["flat"][copies[0]] - cut["flat"][copies[1]]))
        self.assertAlmostEqual(gap, 2 * n * 20.0 * math.sin(math.pi / n), delta=0.3)

    def test_cut_mesh_duplicates_only_the_seam_vertices(self):
        pts, tris, n, m = self.tube_mesh()
        seam = {frozenset((j, j + 1)) for j in range(m)}
        new_pts, new_tris, origin = sd.cut_mesh(pts, tris, seam)
        self.assertEqual(len(new_pts), len(pts) + m + 1)
        self.assertEqual(len(new_tris), len(tris))

    def test_seam_path_follows_the_mesh_between_picked_points(self):
        pts, tris = self.dome_mesh()
        path = sd.seam_edges(pts, tris, [[(-20, -20, pts[0][2]), (20, -20, pts[16][2])]])
        self.assertGreater(len(path), 3)
        self.assertTrue(all(len(edge) == 2 for edge in path))

    def test_auto_seams_lower_the_strain_of_a_dome(self):
        pts, tris = self.dome_mesh()
        plain = sd.unfold_mesh(pts, tris)
        seamed = sd.unfold_mesh(pts, tris, auto_seams=4, max_strain=1e-6)
        self.assertEqual(len(seamed["auto"]), 4)
        self.assertLess(seamed["stats"]["mean_strain"], plain["stats"]["mean_strain"])
        self.assertTrue(seamed["cuts"])

    def test_arap_never_folds_a_dome_over(self):
        pts, tris = self.dome_mesh()
        self.assertEqual(sd.unfold_mesh(pts, tris)["stats"]["flipped"], 0)

    def test_outline_loops_orient_outer_and_hole(self):
        pts, tris = self.cylinder_mesh()
        loops = sd.boundary_loops(tris)
        self.assertEqual(len(loops), 1)
        self.assertEqual(len(loops[0]), 2 * (12 + 6))

    def test_flatten_options_take_seams(self):
        o = sd.flatten_options({"seams": [[[mmq(0), mmq(0), mmq(0)], [mmq(1), mmq(0), mmq(0)]], "Obj.Edge2"],
                                 "auto_seams": 3})
        self.assertEqual(o["auto_seams"], 3)
        self.assertEqual(len(o["seams"]), 2)
        self.assertEqual(sd.flatten_options({})["seams"], [])
        for bad in ({"seams": [[[mmq(0), mmq(0), mmq(0)]]]}, {"seams": "x"}, {"auto_seams": -1}, {"auto_seams": 1.5}):
            with self.assertRaises(GeometryError):
                sd.flatten_options(bad)

    def test_cone_and_cylinder_unroll(self):
        # cylinder: (u, v) -> (R u, v)
        self.assertEqual(sd.unroll_cylinder(20.0, 0.5, 7.0), (10.0, 7.0))
        # cone with radius 10 at v = 0, half angle 30 deg: apex slant 10 / sin(30) = 20
        x, y = sd.unroll_cone(10.0, math.radians(30), 0.0, 5.0)
        self.assertAlmostEqual(math.hypot(x, y), 25.0)
        x, y = sd.unroll_cone(10.0, math.radians(30), 2.0, 0.0)
        phi = 2.0 * math.sin(math.radians(30))
        self.assertAlmostEqual(x, 20 * math.cos(phi))
        self.assertAlmostEqual(y, 20 * math.sin(phi))


class Options(unittest.TestCase):
    def test_transform_modes(self):
        o = sd.transform_options({"mode": "move", "offset": [mmq(1), mmq(2), mmq(3)]})
        self.assertEqual((o["mode"], o["offset"], o["copy"]), ("move", (1.0, 2.0, 3.0), False))
        o = sd.transform_options({"mode": "rotate", "angle": degq(90), "axis": [0, 0, 1], "copy": True})
        self.assertEqual((o["angle"], o["axis"], o["copy"]), (90.0, (0.0, 0.0, 1.0), True))
        o = sd.transform_options({"mode": "scale", "factor": 2})
        self.assertEqual(o["factor"], (2.0, 2.0, 2.0))
        self.assertEqual(sd.transform_options({"mode": "scale", "factor": [1, 2, 3]})["factor"], (1.0, 2.0, 3.0))

    def test_transform_refusals(self):
        cases = [
            ({}, "mode is required"),
            ({"mode": "twirl"}, "mode must be"),
            ({"mode": "move"}, "offset is required"),
            ({"mode": "rotate"}, "angle is required"),
            ({"mode": "rotate", "angle": degq(10), "axis": [0, 0, 0]}, "axis"),
            ({"mode": "scale"}, "factor is required"),
            ({"mode": "scale", "factor": 0}, "factor must be positive"),
            ({"mode": "scale", "factor": [1, -1, 1]}, "factor must be positive"),
        ]
        for p, message in cases:
            with self.subTest(p=p), self.assertRaisesRegex(GeometryError, message):
                sd.transform_options(p)

    def test_fair_options(self):
        o = sd.fair_options({"max_deviation": mmq(0.2)})
        self.assertEqual((o["hold"], o["max_deviation"]), ("G1", 0.2))
        self.assertEqual(sd.fair_options({"max_deviation": mmq(1), "hold": "g0"})["hold"], "G0")
        for p, message in (({}, "max_deviation is required"), ({"max_deviation": mmq(0)}, "positive"),
                           ({"max_deviation": mmq(1), "hold": "G3"}, "hold must be")):
            with self.subTest(p=p), self.assertRaisesRegex(GeometryError, message):
                sd.fair_options(p)

    def test_deform_options(self):
        o = sd.deform_options({"mode": "bend", "angle": degq(30), "length": mmq(100)})
        self.assertEqual((o["mode"], o["axis"], o["direction"]), ("bend", (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)))
        o = sd.deform_options({"mode": "lattice", "lattice": [3, 3, 3],
                               "handles": [{"index": [1, 1, 1], "offset": [mmq(0), mmq(0), mmq(5)]}]})
        self.assertEqual(o["handles"], {(1, 1, 1): (0.0, 0.0, 5.0)})
        cases = [
            ({}, "mode is required"),
            ({"mode": "bend"}, "angle is required"),
            ({"mode": "bend", "angle": degq(30)}, "length is required"),
            ({"mode": "bend", "angle": degq(200), "length": mmq(10)}, "angle must be within"),
            ({"mode": "bend", "angle": degq(30), "length": mmq(10), "axis": [1, 0, 0], "direction": [1, 0, 0]},
             "direction must not be parallel"),
            ({"mode": "twist", "angle": degq(30)}, "length is required"),
            ({"mode": "lattice"}, "handles"),
            ({"mode": "lattice", "lattice": [1, 3, 3], "handles": [{"index": [0, 0, 0], "offset": [0, 0, 0]}]},
             "lattice must be"),
            ({"mode": "lattice", "lattice": [3, 3, 3], "handles": [{"index": [3, 0, 0], "offset": [0, 0, 0]}]},
             "outside the lattice"),
            ({"mode": "bend", "angle": degq(30), "length": mmq(10), "tolerance": mmq(0)}, "tolerance must be positive"),
        ]
        for p, message in cases:
            with self.subTest(p=p), self.assertRaisesRegex(GeometryError, message):
                sd.deform_options(p)

    def test_flatten_options(self):
        o = sd.flatten_options({})
        self.assertEqual((o["max_distortion"], o["tolerance"]), (1.0, 0.05))
        self.assertEqual(sd.flatten_options({"max_distortion": 5})["max_distortion"], 5.0)
        for p, message in (({"max_distortion": -1}, "max_distortion must be"), ({"tolerance": mmq(0)}, "positive")):
            with self.subTest(p=p), self.assertRaisesRegex(GeometryError, message):
                sd.flatten_options(p)

    def test_declared(self):
        for op in (sd.TRANSFORM, sd.FAIR, sd.DEFORM, sd.FLATTEN):
            self.assertIn(op, params.DECLARED, op)
            self.assertIn("source", params.DECLARED[op])
        self.assertTrue(params.bare_number_allowed(sd.TRANSFORM, "factor"))
        self.assertTrue(params.bare_number_allowed(sd.FLATTEN, "max_distortion"))


if __name__ == "__main__":
    unittest.main()
