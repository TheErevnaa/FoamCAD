# SPDX-License-Identifier: LGPL-2.1-or-later
"""E4 (wave E): the Fillet panel's Conic / Face fillet / Hold line modes and the Sweep panel's
second guide curve, as the requests they send (pure; no Qt, no FoamCAD)."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.facade import Quantity  # noqa: E402
from Gui import fillet_stations as fs  # noqa: E402
from Gui import surface_params as sp  # noqa: E402


def q(v, unit="mm"):
    return Quantity(v, unit)


def rows(**lists):
    """{key: [ref]} -> the rows a PickList hands its tool."""
    return {key: [{"ref": ref} for ref in refs] for key, refs in lists.items()}


class FilletModes(unittest.TestCase):
    VALUES = {"radius_mode": "Constant", "radius": q(2.0), "radius_start": q(2.0), "radius_end": q(4.0),
              "stations": "", "radius_rows": "", "width": q(3.0), "distance1": q(2.0), "distance2": q(5.0),
              "rho": 0.0, "hold_line": "", "propagate": True, "method": "Edge"}

    def req(self, edges=(3,), faces=(), **change):
        return fs.request(dict(self.VALUES, **change), "Block", list(edges), faces)

    def test_conic_sends_two_distances_and_rho(self):
        op, params = self.req(radius_mode="Conic", rho=0.5)
        self.assertEqual(op, "CAD.FILLET")
        self.assertEqual(params["distances"], [q(2.0), q(5.0)])
        self.assertEqual(params["rho"], Quantity(0.5, "ratio"))
        _op, circular = self.req(radius_mode="Conic")
        self.assertNotIn("rho", circular)

    def test_face_fillet_needs_two_faces(self):
        op, params = self.req(edges=(), faces=(2, 7), radius_mode="Face fillet", rho=0.3)
        self.assertEqual((op, params["face_fillet"]),
                         ("CAD.FILLET", {"faces": [2, 7], "radius": q(2.0), "rho": 0.3}))
        with self.assertRaisesRegex(ValueError, "exactly two"):
            self.req(edges=(), faces=(2,), radius_mode="Face fillet")

    def test_hold_line_sends_the_curve(self):
        op, params = self.req(radius_mode="Hold line", hold_line="Line.Edge1")
        self.assertEqual((op, params["hold_line"], params["edges"]), ("CAD.FILLET", "Line.Edge1", [3]))
        with self.assertRaisesRegex(ValueError, "Hold line: pick"):
            self.req(radius_mode="Hold line")

    def test_each_new_mode_shows_its_fields(self):
        self.assertEqual(fs.shown_fields("Conic"), {"distance1", "distance2", "rho", "propagate", "method"})
        self.assertEqual(fs.shown_fields("Face fillet"), {"radius", "rho", "propagate", "method"})
        self.assertEqual(fs.shown_fields("Hold line"), {"hold_line", "propagate", "method"})
        for mode in fs.MODES:
            self.assertLessEqual(set(fs.MODE_FIELDS[mode]), set(fs.ALL_FIELDS))
            self.assertIn(mode, fs.MODE_TABLES)


class SweepTwoGuides(unittest.TestCase):
    VALUES = {"solid": True, "mode": "Corrected", "binormal": "Z", "transition": "Right corner",
              "scale": 1.0, "twist": 0.0, "tolerance": q(0.01)}

    def test_two_guides_go_as_a_list(self):
        payload = sp.sweep(rows(profiles=["P"], path=["H"], guide=["G1", "G2"]), self.VALUES)
        self.assertEqual(payload["guide"], ["G1", "G2"])
        one = sp.sweep(rows(profiles=["P"], path=["H"], guide=["G1"]), self.VALUES)
        self.assertEqual(one["guide"], "G1")

    def test_two_guides_refuse_twist_and_orientation(self):
        with self.assertRaisesRegex(ValueError, "Twist to 0"):
            sp.sweep(rows(profiles=["P"], path=["H"], guide=["G1", "G2"]), dict(self.VALUES, twist=30.0))
        with self.assertRaisesRegex(ValueError, "Corrected"):
            sp.sweep(rows(profiles=["P"], path=["H"], guide=["G1", "G2"]), dict(self.VALUES, mode="Frenet"))


if __name__ == "__main__":
    unittest.main()
