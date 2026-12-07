# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2498: the kernel-free part of CAD.RELATION.* (request shape, directions, axes, slot records)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import feature_relations as fr  # noqa: E402


class TestRequest(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(fr.validate_request({"kind": "concentric", "features": ["A", "B"]}), "concentric")
        self.assertEqual(fr.validate_request({"kind": "equal", "sizes": ["A.LengthFwd", "B.LengthFwd"]}), "equal")
        self.assertEqual(fr.validate_request({"kind": "symmetric", "feature": "A", "plane": "xz"}), "symmetric")
        self.assertEqual(fr.validate_request({"kind": "tangent", "curve": "S", "end": "end", "direction": "+x"}),
                         "tangent")
        self.assertEqual(fr.validate_request({"kind": "tangent", "curve": "S", "end": "start", "along": "Rev"}),
                         "tangent")

    def test_refusals_name_the_form(self):
        cases = [
            ({"kind": "parallel"}, "kind"),
            ({"kind": "concentric", "features": ["A"]}, "two or more"),
            ({"kind": "concentric", "features": ["A", "A"]}, "different"),
            ({"kind": "equal", "sizes": ["A.L", "B"]}, "Object.property"),
            ({"kind": "symmetric", "feature": "A", "plane": "XW"}, "plane"),
            ({"kind": "symmetric", "plane": "XY"}, "feature"),
            ({"kind": "tangent", "curve": "S", "end": "middle", "direction": "+x"}, "end"),
            ({"kind": "tangent", "curve": "S", "end": "end"}, "one of"),
            ({"kind": "tangent", "curve": "S", "end": "end", "direction": "+x", "along": "R"}, "one of"),
            ({"kind": "tangent", "curve": "S", "end": "end", "direction": [0, 0, 0]}, "not all zero"),
            ({"kind": "concentric", "features": ["A", "B"], "plane": "XY"}, "does not take"),
        ]
        for params, word in cases:
            with self.subTest(params=params):
                with self.assertRaises(fr.RelationError) as caught:
                    fr.validate_request(params)
                self.assertIn(word, str(caught.exception))


class TestGeometryHelpers(unittest.TestCase):
    def test_axis_letter(self):
        self.assertEqual(fr.axis_letter((0, 0, 2)), "z")
        self.assertEqual(fr.axis_letter((-1, 0, 0)), "x")
        self.assertIsNone(fr.axis_letter((1, 1, 0)))
        self.assertIsNone(fr.axis_letter((0, 0, 0)))
        self.assertEqual(fr.across("y"), ("x", "z"))

    def test_parallel(self):
        self.assertTrue(fr.parallel((0, 0, 1), (0, 0, -3)))
        self.assertFalse(fr.parallel((0, 0, 1), (0, 0.01, 1)))
        self.assertFalse(fr.parallel((0, 0, 0), (0, 0, 1)))

    def test_parse_direction(self):
        self.assertEqual(fr.parse_direction("-Y"), (0.0, -1.0, 0.0))
        x, y, z = fr.parse_direction([3, 0, 4])
        self.assertAlmostEqual(x, 0.6)
        self.assertAlmostEqual(z, 0.8)
        with self.assertRaises(fr.RelationError):
            fr.parse_direction("up")

    def test_slots_round_trip(self):
        text = fr.slot_text("Sk1", "Placement.Base.x", "Sk0.Placement.Base.x")
        self.assertEqual(fr.parse_slot(text), ("Sk1", "Placement.Base.x", "Sk0.Placement.Base.x"))
        self.assertEqual(fr.parse_slot(fr.slot_text("P", "Symmetric", "1")), ("P", "Symmetric", "1"))
        self.assertEqual(fr.split_ref("Sk.Constraints.dia"), ("Sk", "Constraints.dia"))
        self.assertEqual(fr.norm_path(".Placement.Base.x"), "Placement.Base.x")


if __name__ == "__main__":
    unittest.main()
