# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C2, BUG-3841 (owner decision D36): hole alignment noise (plain CPython).

A hole was paired with every coaxial cylinder of the other part within twice its radius, including outer faces
larger than the hole (Housing's R60 outer face read as a MISALIGNED pin), and one hole gave several rows.
Now a convex face over 1.5 x the hole radius is skipped and each face appears in one row, the best match.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

_MODULE = Path(__file__).resolve().parent.parent
if str(_MODULE) not in sys.path:
    sys.path.insert(0, str(_MODULE))

from foamcad.cad import assembly_tools  # noqa: E402

Z = (0.0, 0.0, 1.0)


def _cyl(face, hole, radius, origin=(0.0, 0.0, 0.0)):
    return {"face": face, "hole": hole, "axis": Z, "origin": origin, "radius": radius, "surface": "cylinder"}


def _align(features_a, features_b):
    table = {"A": features_a, "B": features_b}
    with mock.patch.object(assembly_tools, "cylinder_features", side_effect=lambda shape: table[shape]):
        return assembly_tools.hole_alignment({"name": "A", "shape": "A"}, {"name": "B", "shape": "B"}, 0.01)


class HoleAlignmentNoise(unittest.TestCase):
    def test_outer_face_over_ratio_is_not_a_pin(self):
        rows = _align([_cyl("Face1", True, 5.0)], [_cyl("Face7", False, 60.0), _cyl("Face8", False, 7.4)])
        self.assertEqual([r["b_face"] for r in rows], ["Face8"])
        self.assertFalse(rows[0]["aligned"])  # a pin of 7.4 does not fit a hole of 5: still reported

    def test_one_row_per_hole_best_match(self):
        a = [_cyl("Face1", True, 5.0), _cyl("Face2", True, 5.0, origin=(40.0, 0.0, 0.0))]
        b = [_cyl("Face3", True, 5.0, origin=(0.5, 0.0, 0.0)),   # same hole, off by 0.5
             _cyl("Face4", True, 5.0),                           # same hole, aligned
             _cyl("Face5", False, 4.9, origin=(40.0, 0.0, 0.0))]  # pin in the second hole
        rows = _align(a, b)
        self.assertEqual([(r["a_face"], r["b_face"], r["aligned"]) for r in rows],
                         [("Face1", "Face4", True), ("Face2", "Face5", True)])

    def test_concave_bore_and_small_pins_kept(self):
        rows = _align([_cyl("Face1", True, 60.0)], [_cyl("Face2", False, 59.0)])
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["aligned"])


if __name__ == "__main__":
    unittest.main()
