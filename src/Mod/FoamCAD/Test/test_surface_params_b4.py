# SPDX-License-Identifier: LGPL-2.1-or-later
"""B4: the payloads the Blend / Match panels and the SF-9 surface tools send (pure, no FoamCAD)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Gui"))

import surface_params as sp  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402

ROWS = {"first": [{"ref": "A.Edge1", "support": "auto"}], "second": [{"ref": "B.Edge2", "support": "auto"}]}
BLEND = {"continuity": "G2", "first_tension": 1.0, "second_tension": 1.0, "reverse": "Auto",
         "mode": "Hermite", "section": "Cubic", "rho": 0.5, "rho_end": 0.0, "first_tension_end": 0.0,
         "second_tension_end": 0.0, "radius": Quantity(5, "mm"), "ball_side": "Normal"}


def picks(*refs):
    return [(r.partition(".")[0], r.partition(".")[2], None) for r in refs]


class TestBlend(unittest.TestCase):
    def test_defaults_add_nothing(self):
        payload = sp.blend_surface(ROWS, dict(BLEND))
        self.assertEqual(set(payload), {"first_edge", "second_edge", "continuity", "first_tension",
                                        "second_tension", "reverse"})
        self.assertEqual(payload["continuity"], "G2")

    def test_conic_is_g1_with_rho(self):
        payload = sp.blend_surface(ROWS, dict(BLEND, section="Conic", rho=0.3, rho_end=0.6))
        self.assertEqual((payload["section"], payload["rho"], payload["rho_end"], payload["continuity"]),
                         ("conic", 0.3, 0.6, "G1"))

    def test_rolling_ball_needs_a_radius(self):
        payload = sp.blend_surface(ROWS, dict(BLEND, mode="Rolling ball", ball_side="Reverse"))
        self.assertEqual((payload["mode"], payload["ball_side"], payload["continuity"]),
                         ("rolling_ball", "reverse", "G1"))
        self.assertNotIn("section", payload)
        with self.assertRaisesRegex(ValueError, "Radius"):
            sp.blend_surface(ROWS, dict(BLEND, mode="Rolling ball", radius=Quantity(0, "mm")))

    def test_hold_lines_and_variable_tension(self):
        rows = dict(ROWS, first_hold=[{"ref": "A.Edge4"}])
        payload = sp.blend_surface(rows, dict(BLEND, first_tension_end=2.0))
        self.assertEqual(payload["first_hold"], "A.Edge4")
        self.assertEqual(payload["first_tension_end"], 2.0)
        self.assertNotIn("second_tension_end", payload)

    def test_rolling_ball_ignores_hold_lines(self):
        rows = dict(ROWS, first_hold=[{"ref": "A.Edge4"}])
        payload = sp.blend_surface(rows, dict(BLEND, mode="Rolling ball"))
        self.assertNotIn("first_hold", payload)


class TestMatch(unittest.TestCase):
    VALUES = {"side": "auto", "continuity": "G2", "max_deformation": 0.0, "curvature_scale": 1.0,
              "lock_u0": False, "lock_u1": False, "lock_v0": False, "lock_v1": False}

    def test_two_faces_is_a_single_reference(self):
        payload = sp.match(picks("T.Face1", "R.Face1"), dict(self.VALUES))
        self.assertEqual(payload["reference"], "R.Face1")
        self.assertNotIn("curvature_scale", payload)

    def test_more_faces_make_a_chain(self):
        payload = sp.match(picks("T.Face1", "R.Face1", "R.Face2"), dict(self.VALUES, curvature_scale=0.5))
        self.assertEqual(payload["reference"], ["R.Face1", "R.Face2"])
        self.assertEqual(payload["curvature_scale"], 0.5)

    def test_one_face_is_refused(self):
        with self.assertRaises(ValueError):
            sp.match(picks("T.Face1"), dict(self.VALUES))


class TestSurfaceBodyTools(unittest.TestCase):
    def test_transform_move(self):
        values = {"mode": "Move", "copy": True, "dx": Quantity(10, "mm"), "dy": Quantity(0, "mm"),
                  "dz": Quantity(5, "mm"), "center": ""}
        payload = sp.surface_transform(picks("S"), values)
        self.assertEqual((payload["mode"], payload["copy"], len(payload["offset"])), ("move", True, 3))
        values.update(dx=Quantity(0, "mm"), dz=Quantity(0, "mm"))
        with self.assertRaisesRegex(ValueError, "distance"):
            sp.surface_transform(picks("S"), values)

    def test_transform_rotate_and_scale(self):
        base = {"copy": False, "center": "1, 2, 3", "angle": Quantity(30, "deg"), "axis": "Y", "factor": 2.0,
                "scale_x": 0.0, "scale_y": 0.0, "scale_z": 0.0}
        rot = sp.surface_transform(picks("S"), dict(base, mode="Rotate"))
        self.assertEqual((rot["axis"], len(rot["center"])), ([0.0, 1.0, 0.0], 3))
        self.assertEqual(sp.surface_transform(picks("S"), dict(base, mode="Scale"))["factor"], 2.0)
        self.assertEqual(sp.surface_transform(picks("S"), dict(base, mode="Scale", scale_z=3.0))["factor"],
                         [2.0, 2.0, 3.0])

    def test_fair_and_flatten(self):
        fair = sp.surface_fair(picks("S"), {"hold": "G2", "max_deviation": Quantity(0.1, "mm")})
        self.assertEqual(fair["hold"], "G2")
        flat = sp.surface_flatten(picks("S.Face1"), {"max_distortion": 5.0, "tolerance": Quantity(0.05, "mm")})
        self.assertEqual(flat["max_distortion"], 5.0)
        with self.assertRaises(ValueError):
            sp.surface_flatten(picks("S.Face1", "S.Face2"), {"max_distortion": 5.0})

    def test_deform_bend_twist_lattice(self):
        base = {"tolerance": Quantity(0.01, "mm"), "angle": Quantity(90, "deg"), "length": Quantity(100, "mm"),
                "axis": "Y", "direction": "X", "lattice": "3, 3, 3", "handles": "", "center": ""}
        bend = sp.surface_deform(picks("S"), dict(base, mode="Bend"))
        self.assertEqual((bend["axis"], bend["direction"]), ([0.0, 1.0, 0.0], [1.0, 0.0, 0.0]))
        with self.assertRaisesRegex(ValueError, "differ"):
            sp.surface_deform(picks("S"), dict(base, mode="Bend", direction="Y"))
        self.assertNotIn("direction", sp.surface_deform(picks("S"), dict(base, mode="Twist")))
        with self.assertRaisesRegex(ValueError, "handle"):
            sp.surface_deform(picks("S"), dict(base, mode="Lattice"))
        lat = sp.surface_deform(picks("S"), dict(base, mode="Lattice", handles="1,1,1: 0,0,5; 2,1,1: 0,0,-3"))
        self.assertEqual(lat["lattice"], [3, 3, 3])
        self.assertEqual([h["index"] for h in lat["handles"]], [[1, 1, 1], [2, 1, 1]])

    def test_bad_handles_are_refused(self):
        with self.assertRaisesRegex(ValueError, "Handles"):
            sp.lattice_handles("1,1: 0,0,5")


if __name__ == "__main__":
    unittest.main()
