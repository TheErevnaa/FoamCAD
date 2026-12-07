"""BUG-1051: Fillet 'Keep features' -- parameter, panel mapping and the pure parsing. Geometry: fillet_keep_native_check.py."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import fillet_keep, fillet_suite  # noqa: E402
from foamcad.facade import param_spec  # noqa: E402
from Gui import fillet_stations  # noqa: E402


class Parsing(unittest.TestCase):
    def test_faces_accept_numbers_and_names(self):
        self.assertEqual(fillet_keep.parse_faces([5, "Face3", "3"], 6), [3, 5])

    def test_bad_faces_are_named(self):
        with self.assertRaisesRegex(ValueError, "Face9"):
            fillet_keep.parse_faces([9], 6)
        with self.assertRaises(ValueError):
            fillet_keep.parse_faces([], 6)

    def test_panel_text(self):
        self.assertEqual(fillet_stations.parse_keep("4, 3 Face5;3"), [3, 4, 5])
        self.assertEqual(fillet_stations.parse_keep(""), [])
        with self.assertRaises(ValueError):
            fillet_stations.parse_keep("a")


class Wiring(unittest.TestCase):
    def test_op_declares_the_parameter_and_routes_to_the_suite(self):
        self.assertIn("keep_features", param_spec.SPEC["CAD.FILLET"])
        self.assertTrue(fillet_suite.wanted({"keep_features": [3], "radius": 1}))

    def test_panel_request_carries_it(self):
        op, params = fillet_stations.request({"keep_features": "3,4", "radius": 1}, "Box", [1])
        self.assertEqual(params["keep_features"], [3, 4])
        op, params = fillet_stations.request({"radius": 1}, "Box", [1])
        self.assertNotIn("keep_features", params)


if __name__ == "__main__":
    unittest.main()
