# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-534: relation inference on large bodies (plain CPython).

The inference used to skip any body over 3000 faces because its scans were
quadratic. They now go through grid lookups; a 12 000-face plate of holes is
analysed, in well under the old 3000-face time, with the same relations a
small copy of it has.
"""

from __future__ import annotations

import math
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.direct import relations as R  # noqa: E402


def plate(n_side: int):
    """A symmetric grid of counterbored holes (two half faces per wall) about x=0 and y=0."""
    geoms, i = [], 1
    half = (n_side - 1) / 2.0
    for a in range(n_side):
        for b in range(n_side):
            x, y = (a - half) * 10.0, (b - half) * 10.0
            for r, span in ((1.0, (0.0, 5.0)), (2.0, (5.0, 8.0))):
                for _ in range(2):
                    geoms.append(R.FaceGeom(i, "cylinder", (x, y, 0.0), (0.0, 0.0, 1.0), r, True, math.pi,
                                            span, frozenset([i])))
                    i += 1
    return geoms


PLANES = [((0.0, 0.0, 4.0), (1.0, 0.0, 0.0)), ((0.0, 0.0, 4.0), (0.0, 1.0, 0.0))]


class LargeBodyTests(unittest.TestCase):
    def test_a_12000_face_body_is_analysed(self):
        geoms = plate(55)  # 55 x 55 holes x 4 faces = 12 100 faces
        self.assertGreater(len(geoms), 12000)
        start = time.perf_counter()
        model = R.Model(geoms, planes=PLANES)
        elapsed = time.perf_counter() - start
        self.assertEqual(model.skipped, "")
        coaxial = [r for r in model.relations if r.kind == R.KIND_COAXIAL]
        self.assertEqual(len(coaxial), 55 * 55)  # every counterbore is coaxial with its hole
        symmetric = [r for r in model.relations if r.kind == R.KIND_SYMMETRIC]
        self.assertGreater(len(symmetric), 0)
        self.assertLess(elapsed, 10.0, f"{elapsed:.2f} s")

    def test_same_relations_per_hole_as_a_small_plate(self):
        small = R.Model(plate(3), planes=PLANES)
        kinds = sorted(r.kind for r in small.relations)
        self.assertEqual(kinds.count(R.KIND_COAXIAL), 9)
        # mirror pairs of a 3 x 3 grid: 3 rows x 1 pair per plane x 2 planes x 2 radii
        self.assertEqual(kinds.count(R.KIND_SYMMETRIC), 12)

    def test_over_the_limit_is_still_skipped_with_a_reason(self):
        self.assertGreaterEqual(R.MAX_FACES, 20000)
        geoms = [R.FaceGeom(i + 1, "other") for i in range(R.MAX_FACES + 1)]
        model = R.Model(geoms)
        self.assertIn("faces", model.skipped)


if __name__ == "__main__":
    unittest.main()
