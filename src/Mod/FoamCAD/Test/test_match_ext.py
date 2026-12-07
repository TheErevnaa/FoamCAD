# SPDX-License-Identifier: LGPL-2.1-or-later
"""B4 / SF-8: the curvature-scale and chain options of CAD.SURFACE.MATCH (pure part).

`match_ext_native_check.py` builds the surfaces and measures the seam.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import match as mt  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from foamcad.facade import params  # noqa: E402


class Options(unittest.TestCase):
    def test_defaults(self):
        opts = mt.options({})
        self.assertEqual(opts["curvature_scale"], 1.0)

    def test_scale_accepts_zero_to_two(self):
        for value in (0, 0.5, 1, 2, "0.25"):
            opts = mt.options({"curvature_scale": value})
            self.assertEqual(opts["curvature_scale"], float(value))

    def test_scale_refusals(self):
        cases = [
            ({"curvature_scale": -0.1}, "curvature_scale must be from 0 to 2"),
            ({"curvature_scale": 2.5}, "curvature_scale must be from 0 to 2"),
            ({"curvature_scale": "wide"}, "curvature_scale must be a number"),
            ({"curvature_scale": 0.5, "continuity": "G1"}, "continuity G2"),
            ({"curvature_scale": 0.5, "continuity": "G0"}, "continuity G2"),
        ]
        for p, message in cases:
            with self.subTest(p=p), self.assertRaisesRegex(GeometryError, message):
                mt.options(p)

    def test_scale_one_is_allowed_at_any_continuity(self):
        self.assertEqual(mt.options({"curvature_scale": 1, "continuity": "G1"})["curvature_scale"], 1.0)

    def test_declared(self):
        self.assertIn("curvature_scale", params.DECLARED[mt.OP])
        self.assertTrue(params.bare_number_allowed(mt.OP, "curvature_scale"))


class Chain(unittest.TestCase):
    def test_references_of(self):
        self.assertEqual(mt.reference_keys({"reference": "A.Face1"}), ["A.Face1"])
        self.assertEqual(mt.reference_keys({"reference": ["A.Face1", "B.Face2"]}), ["A.Face1", "B.Face2"])

    def test_reference_list_refusals(self):
        for value, message in (([], "at least one"), (["A.Face1", "A.Face1"], "twice"),
                               (["A.Face1", 3], "'Obj.FaceN'")):
            with self.subTest(value=value), self.assertRaisesRegex(GeometryError, message):
                mt.reference_keys({"reference": value})

    def test_runs_split_samples(self):
        # Sample owners 0 0 0 1 1 1 2 2: three runs, in order, with their sample ranges.
        self.assertEqual(mt.runs_of([0, 0, 0, 1, 1, 1, 2, 2]), [(0, 0, 3), (1, 3, 6), (2, 6, 8)])

    def test_runs_refuse_a_face_met_twice(self):
        with self.assertRaisesRegex(mt.MatchError, "twice"):
            mt.runs_of([0, 0, 1, 1, 0])

    def test_reference_that_owns_no_sample(self):
        with self.assertRaisesRegex(mt.MatchError, "reference 2"):
            mt.runs_of([0, 0, 1, 1], count=3)


if __name__ == "__main__":
    unittest.main()
