# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-40: the canvas pole editor's pure helpers and the Edit Surface / Edit Curve payloads."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.facade import Quantity  # noqa: E402
from Gui import pole_editor as pe  # noqa: E402
from Gui import surface_params as sp  # noqa: E402


def q(value, unit="mm"):
    return Quantity(value, unit)


class PickTest(unittest.TestCase):
    def test_nearest_pole_within_the_radius_wins(self):
        screen = {(1, 1): (100.0, 100.0), (1, 2): (106.0, 100.0), (2, 1): (300.0, 300.0)}
        self.assertEqual(pe.nearest(screen, (105.0, 101.0)), (1, 2))
        self.assertEqual(pe.nearest(screen, (99.0, 99.0)), (1, 1))
        self.assertIsNone(pe.nearest(screen, (200.0, 200.0)))
        self.assertIsNone(pe.nearest(screen, (112.0, 100.0), radius=5))

    def test_constrain_keeps_the_mode_component(self):
        d = (1.0, 2.0, 3.0)
        self.assertEqual(pe.constrain(d, "View plane"), d)
        self.assertEqual(pe.constrain(d, "X"), (1.0, 0.0, 0.0))
        self.assertEqual(pe.constrain(d, "Z"), (0.0, 0.0, 3.0))
        self.assertEqual(pe.constrain(d, "Normal", (0.0, 2.0, 0.0)), (0.0, 2.0, 0.0))


class PolesTextTest(unittest.TestCase):
    def test_parse_and_format_round_trip(self):
        self.assertEqual(pe.parse_poles("3,2; 2,2;", True), [(3, 2), (2, 2)])
        self.assertEqual(pe.parse_poles(" 2, 3, 2", False), [(2,), (3,)])
        self.assertEqual(pe.parse_poles("", True), [])
        self.assertEqual(pe.format_poles([(3, 2), (2, 2)]), "3,2; 2,2")
        self.assertEqual(pe.format_poles([(2,), (3,)]), "2, 3")
        self.assertEqual(pe.format_poles([]), "")

    def test_bad_text_is_refused_with_the_form_expected(self):
        for text, surface in (("3", True), ("0,1", True), ("a,b", True), ("0", False), ("x", False)):
            with self.assertRaises(ValueError):
                pe.parse_poles(text, surface)


class MovesTest(unittest.TestCase):
    def test_merged_adds_per_pole(self):
        totals = pe.merged({}, [(1, 1), (1, 2)], (0.0, 0.0, 1.0))
        totals = pe.merged(totals, [(1, 2)], {(1, 2): (1.0, 0.0, 0.0)})
        self.assertEqual(totals, {(1, 1): (0.0, 0.0, 1.0), (1, 2): (1.0, 0.0, 1.0)})

    def test_groups_share_equal_deltas_and_drop_zero_moves(self):
        totals = {(1, 1): (0.0, 0.0, 1.0), (2, 1): (0.0, 0.0, 1.0), (3, 1): (0.0, 0.0, 0.0),
                  (1, 2): (1.0, 0.0, 0.0)}
        self.assertEqual(pe.groups(totals), [{"poles": [[1, 1], [2, 1]], "delta": [0.0, 0.0, 1.0]},
                                             {"poles": [[1, 2]], "delta": [1.0, 0.0, 0.0]}])
        self.assertEqual(pe.groups({(2,): (0.0, 1.0, 0.0), (4,): (0.0, 1.0, 0.0)}),
                         [{"poles": [2, 4], "delta": [0.0, 1.0, 0.0]}])
        self.assertEqual(pe.groups({(1, 1): (0.0, 0.0, 0.0)}), [])

    def test_a_mirror_partner_is_left_to_the_handler(self):
        partners = {(1, 1): (3, 1), (3, 1): (1, 1), (2, 1): (2, 1)}
        self.assertEqual(pe.drop_partners([(1, 1), (2, 1), (3, 1)], partners), [(1, 1), (2, 1)])


class SurfacePayloadTest(unittest.TestCase):
    BASE = {"action": "Move poles", "mode": "View plane", "poles": "3,2; 2,2", "dx": q(0), "dy": q(0),
            "dz": q(5), "distance": q(0), "lock_u0": "G1", "lock_u1": "none", "lock_v0": "none",
            "lock_v1": "G0", "symmetry": "none", "zebra": False, "direction": "v", "parameter": 0.3,
            "multiplicity": 1, "u_degree": 4, "v_degree": 3}

    def test_typed_move_becomes_moves_with_locks(self):
        payload = sp.edit_surface("Patch.Face1", self.BASE)
        self.assertEqual(payload["moves"], [{"poles": [[3, 2], [2, 2]], "delta": [q(0), q(0), q(5)]}])
        self.assertEqual(payload["locks"], {"u0": "G1", "v1": "G0"})
        self.assertNotIn("symmetry", payload)

    def test_normal_distance_is_its_own_group(self):
        payload = sp.edit_surface("Patch", dict(self.BASE, dz=q(0), distance=q(2), symmetry="XZ"))
        self.assertEqual(payload["moves"], [{"poles": [[3, 2], [2, 2]], "normal": q(2)}])
        self.assertEqual(payload["symmetry"], "XZ")

    def test_session_moves_win_and_are_mm_quantities(self):
        moves = [{"poles": [[1, 1]], "delta": [0.0, 0.5, 0.0]}]
        payload = sp.edit_surface("Patch", self.BASE, moves)
        self.assertEqual(payload["moves"], [{"poles": [[1, 1]], "delta": [q(0.0), q(0.5), q(0.0)]}])
        with self.assertRaises(ValueError):
            sp.edit_surface("Patch", self.BASE, [])

    def test_nothing_to_move_or_bad_poles_is_refused(self):
        for values in (dict(self.BASE, dz=q(0)), dict(self.BASE, poles="3"), dict(self.BASE, poles="")):
            with self.assertRaises(ValueError):
                sp.edit_surface("Patch", values)

    def test_knot_and_degree_send_only_their_keys(self):
        knot = sp.edit_surface("Patch", dict(self.BASE, action="Insert knot"))
        self.assertEqual(knot, {"target": "Patch", "action": "insert_knot", "direction": "v",
                                "parameter": 0.3, "multiplicity": 1})
        degree = sp.edit_surface("Patch", dict(self.BASE, action="Raise degree"))
        self.assertEqual(degree, {"target": "Patch", "action": "raise_degree", "u_degree": 4, "v_degree": 3})

    def test_fields_cover_every_action(self):
        self.assertEqual(set(sp.SURFACE_EDIT_FIELDS), set(sp.SURFACE_EDIT_ACTIONS.values()))


class CurvePayloadTest(unittest.TestCase):
    def test_session_moves_replace_poles_and_delta(self):
        values = {"action": "Move poles", "poles": "2", "dx": q(1), "dy": q(0), "dz": q(0),
                  "preserve_start": "G1", "preserve_end": "none"}
        payload = sp.edit_curve("Spline", values, [{"poles": [2, 3], "delta": [0.0, 0.0, 1.0]}])
        self.assertEqual(set(payload), {"target", "action", "moves", "preserve"})
        self.assertEqual(payload["moves"][0]["poles"], [2, 3])
        self.assertEqual(payload["preserve"], ["G1", "none"])


class PoleNormalsTests(unittest.TestCase):
    """BUG-2578: the normal at each pole is projected on the first read, not when the panel opens."""

    class _Surface:
        def __init__(self):
            self.projected = 0

        def getPoles(self):  # noqa: N802 - FoamCAD's spelling
            return [[(0.0, 0.0, 0.0), (0.0, 1.0, 0.0)], [(1.0, 0.0, 0.0), (1.0, 1.0, 2.0)]]

        def parameter(self, pole):
            self.projected += 1
            return pole[0], pole[1]

        def normal(self, u, v):
            import types
            return types.SimpleNamespace(x=0.0, y=0.0, z=1.0 + u + v)

    def test_lazy_then_complete(self):
        s = self._Surface()
        normals = pe.PoleNormals(s)
        self.assertEqual(s.projected, 0)
        self.assertEqual(normals[(2, 2)], (0.0, 0.0, 3.0))
        self.assertEqual(sorted(normals), [(1, 1), (1, 2), (2, 1), (2, 2)])
        self.assertEqual(normals.get((9, 9), "none"), "none")
        self.assertEqual(s.projected, 4)  # once each, however often it is read


if __name__ == "__main__":
    unittest.main()
