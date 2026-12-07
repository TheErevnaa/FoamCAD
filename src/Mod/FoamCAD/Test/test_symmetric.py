# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-44: pure helpers and option parsing of CAD.SURFACE.SYMMETRIC (no FoamCAD needed)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from foamcad.cad import symmetric as sy
    from foamcad.cad.handlers import GeometryError
    from foamcad.facade.envelope import Quantity
except ImportError as exc:  # pragma: no cover - the kernel side imports FoamCAD lazily
    sy = None
    REASON = str(exc)


def patch(nu=3, nv=4):
    """A pole grid leaning 45 degrees off XZ at its v0 side, on the +Y side."""
    return {(i, j): (10.0 * i, 0.5 + 2.0 * (j - 1), 3.0 * (j - 1) + 0.5 * i)
            for i in range(1, nu + 1) for j in range(1, nv + 1)}


@unittest.skipIf(sy is None, "symmetric not importable")
class SymmetricHelpers(unittest.TestCase):
    def test_seam_rows_pair_each_boundary_pole_with_its_neighbour(self):
        self.assertEqual(sy.seam_rows("v0", 2, 3), ([(1, 1), (2, 1)], [(1, 2), (2, 2)]))
        self.assertEqual(sy.seam_rows("u1", 3, 2), ([(3, 1), (3, 2)], [(2, 1), (2, 2)]))
        self.assertEqual(sy.seam_rows("v1", 2, 3), ([(1, 3), (2, 3)], [(1, 2), (2, 2)]))

    def test_g0_projects_only_the_boundary_row(self):
        grid = patch()
        out = sy.constrain(grid, "v0", 3, 4, "XZ", 0, 1.0)
        self.assertEqual([out[(i, 1)][1] for i in (1, 2, 3)], [0.0, 0.0, 0.0])
        self.assertEqual([out[(i, 1)][0::2] for i in (1, 2, 3)], [grid[(i, 1)][0::2] for i in (1, 2, 3)])
        self.assertEqual(sy.moved(grid, out).keys(), {(1, 1), (2, 1), (3, 1)})

    def test_g1_puts_the_next_row_straight_out_from_the_plane(self):
        grid = patch()
        out = sy.constrain(grid, "v0", 3, 4, "XZ", 1, 1.0)
        for i in (1, 2, 3):
            edge, cross = out[(i, 1)], out[(i, 2)]
            self.assertEqual((cross[0], cross[2]), (edge[0], edge[2]))
            self.assertEqual(cross[1], grid[(i, 2)][1])  # its distance from the plane is kept
        self.assertEqual(set(sy.moved(grid, out)), {(i, j) for i in (1, 2, 3) for j in (1, 2)})
        self.assertEqual(out, sy.constrain(grid, "v0", 3, 4, "XZ", 2, 1.0))  # G2 moves no further row

    def test_a_constrained_grid_does_not_move_again(self):
        out = sy.constrain(patch(), "v0", 3, 4, "XZ", 1, 1.0)
        self.assertEqual(sy.moved(out, sy.constrain(out, "v0", 3, 4, "XZ", 1, 1.0)), {})

    def test_a_cross_row_on_or_across_the_plane_is_refused(self):
        grid = patch()
        grid[(2, 2)] = (20.0, 0.0, 4.0)
        with self.assertRaisesRegex(sy.SymmetricError, r"pole \[2, 2\].*on the plane"):
            sy.constrain(grid, "v0", 3, 4, "XZ", 1, 1.0)
        with self.assertRaisesRegex(sy.SymmetricError, "across the plane"):
            sy.constrain(patch(), "v0", 3, 4, "XZ", 1, -1.0)

    def test_locks_name_the_poles_the_constraint_would_move(self):
        grid = patch()
        moves = sy.moved(grid, sy.constrain(grid, "v0", 3, 4, "XZ", 1, 1.0))
        conflicts = sy.lock_conflicts(moves, {"u0": 0}, 3, 4)
        self.assertEqual(set(conflicts), {(1, 1), (1, 2)})
        self.assertEqual(conflicts[(1, 1)][0], "u0")
        self.assertEqual(sy.lock_conflicts(moves, {"v1": 1}, 3, 4), {})

    def test_locks_text_round_trip(self):
        locks = {"u1": 2, "u0": 0}
        self.assertEqual(sy.locks_text(locks), ["u0:G0", "u1:G2"])
        self.assertEqual(sy.locks_from_text(sy.locks_text(locks)), locks)

    def test_registered_op(self):
        self.assertEqual(list(sy.SYMMETRIC_HANDLERS), ["CAD.SURFACE.SYMMETRIC"])


@unittest.skipIf(sy is None, "symmetric not importable")
class SymmetricOptions(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(sy.options({"plane": "xz"}),
                         {"plane": "XZ", "plane2": "", "continuity": "G2", "locks": {}, "tolerance": sy.DEFAULT_TOLERANCE_MM,
                          "solid": False, "max_deformation": None})

    def test_values(self):
        opts = sy.options({"plane": "YZ", "continuity": "g1", "locks": {"u0": "G1", "v1": "none"},
                           "tolerance": Quantity(0.01, "mm"), "solid": True,
                           "max_deformation": Quantity(0.002, "m")})
        self.assertEqual((opts["continuity"], opts["locks"], opts["solid"]), ("G1", {"u0": 1}, True))
        self.assertAlmostEqual(opts["tolerance"], 0.01)
        self.assertAlmostEqual(opts["max_deformation"], 2.0)

    def test_refusals(self):
        for bad in ({}, {"plane": "XYZ"}, {"plane": "XZ", "continuity": "G3"},
                    {"plane": "XZ", "locks": ["u0"]}, {"plane": "XZ", "locks": {"w0": "G1"}},
                    {"plane": "XZ", "locks": {"u0": "G4"}}, {"plane": "XZ", "solid": "yes"},
                    {"plane": "XZ", "tolerance": Quantity(0, "mm")}, {"plane": "XZ", "max_deformation": 2.0}):
            with self.assertRaises(GeometryError, msg=repr(bad)) as caught:
                sy.options(bad)
            self.assertIn("CAD.SURFACE.SYMMETRIC", str(caught.exception))
            self.assertNotIn("CAD.SURFACE.EDIT", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
