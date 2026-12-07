# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-40: pure helpers and option parsing of CAD.SURFACE.EDIT (no FoamCAD needed)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from foamcad.cad import surface_edit as se
    from foamcad.cad.handlers import GeometryError
except ImportError as exc:  # pragma: no cover - the kernel side imports FoamCAD lazily
    se = None
    REASON = str(exc)


@unittest.skipIf(se is None, "surface_edit not importable")
class Locks(unittest.TestCase):
    def test_levels_map_to_row_counts(self):
        self.assertEqual(se.parse_locks({"u0": "G1", "v1": "g2", "u1": "none"}), {"u0": 1, "v1": 2})
        self.assertEqual(se.parse_locks(None), {})

    def test_bad_locks_are_refused(self):
        for bad in (["u0"], {"w0": "G1"}, {"u0": "G3"}):
            with self.assertRaises(GeometryError):
                se.parse_locks(bad)

    def test_a_lock_fixes_k_plus_one_rows_at_its_side(self):
        rows = se.locked_rows({"u0": 1}, 4, 3)
        self.assertEqual(sorted(rows), [(1, 1), (1, 2), (1, 3), (2, 1), (2, 2), (2, 3)])
        rows = se.locked_rows({"v1": 0}, 4, 3)
        self.assertEqual(sorted(rows), [(1, 3), (2, 3), (3, 3), (4, 3)])
        rows = se.locked_rows({"u1": 2}, 4, 2)
        self.assertEqual(sorted({i for i, _ in rows}), [2, 3, 4])

    def test_a_lock_never_runs_past_the_grid(self):
        self.assertEqual(sorted({i for i, _ in se.locked_rows({"u0": 2}, 2, 2)}), [1, 2])


@unittest.skipIf(se is None, "surface_edit not importable")
class Poles(unittest.TestCase):
    def test_pole_indices_are_one_based_and_bounded(self):
        self.assertEqual(se.parse_pole([2, 3], 4, 3), (2, 3))
        for bad in ([0, 1], [5, 1], [1, 4], [1], [1.0, 2], [True, 1], "1,2"):
            with self.assertRaises(GeometryError):
                se.parse_pole(bad, 4, 3)


@unittest.skipIf(se is None, "surface_edit not importable")
class Symmetry(unittest.TestCase):
    # a 3 x 2 grid symmetric across XZ (y -> -y); the middle row lies on the plane
    GRID = {(1, 1): (0.0, -10.0, 0.0), (1, 2): (10.0, -10.0, 0.0),
            (2, 1): (0.0, 0.0, 1.0), (2, 2): (10.0, 0.0, 1.0),
            (3, 1): (0.0, 10.0, 0.0), (3, 2): (10.0, 10.0, 0.0)}

    def test_partners_are_found_and_plane_poles_are_their_own(self):
        partners = se.mirror_partners(self.GRID, "XZ")
        self.assertEqual(partners[(1, 1)], (3, 1))
        self.assertEqual(partners[(3, 2)], (1, 2))
        self.assertEqual(partners[(2, 1)], (2, 1))

    def test_a_move_is_mirrored_onto_the_partner(self):
        moves, notes = se.symmetric_moves({(1, 2): (1.0, -2.0, 3.0)}, self.GRID, "XZ")
        self.assertEqual(moves[(3, 2)], (1.0, 2.0, 3.0))
        self.assertEqual(notes, [])

    def test_a_pole_on_the_plane_keeps_only_the_in_plane_move(self):
        moves, notes = se.symmetric_moves({(2, 2): (1.0, 4.0, 2.0)}, self.GRID, "XZ")
        self.assertEqual(moves[(2, 2)], (1.0, 0.0, 2.0))
        self.assertEqual(len(notes), 1)

    def test_partners_given_conflicting_moves_are_refused(self):
        with self.assertRaises(GeometryError):
            se.symmetric_moves({(1, 1): (0.0, 0.0, 1.0), (3, 1): (0.0, 0.0, 2.0)}, self.GRID, "XZ")

    def test_a_pole_without_a_partner_is_refused(self):
        grid = {**self.GRID, (1, 1): (0.0, -9.0, 0.0)}
        with self.assertRaises(GeometryError):
            se.symmetric_moves({(1, 1): (0.0, 0.0, 1.0)}, grid, "XZ")

    def test_mirror_negates_the_plane_normal_coordinate(self):
        self.assertEqual(se.mirror((1, 2, 3), "XY"), (1, 2, -3))
        self.assertEqual(se.mirror((1, 2, 3), "YZ"), (-1, 2, 3))


@unittest.skipIf(se is None, "surface_edit not importable")
class Steps(unittest.TestCase):
    def test_a_step_serialises_stably(self):
        a = se.step_json({"action": "raise_degree", "v": 4, "u": 3})
        b = se.step_json({"u": 3, "action": "raise_degree", "v": 4})
        self.assertEqual(a, b)

    def test_every_action_declares_its_parameters(self):
        self.assertEqual(set(se.ACTION_PARAMS), set(se.ACTIONS))


if __name__ == "__main__":
    unittest.main()
