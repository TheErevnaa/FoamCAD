# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5235: Pull, Move and every other direct edit of a house-sized body never finished (plain CPython).

The search width of the relation engine grows with the distance from the origin, while its grid cells stayed
0.01 mm wide on six axes, so one round wall some metres out asked for millions of empty cells.
"""

import math
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.direct import relations as R  # noqa: E402


def plate(offset):
    """2 x 2 counterbored holes, two half faces per wall, `offset` mm from the origin in x and y."""
    geoms = []
    for x in (0.0, 10.0):
        for y in (0.0, 10.0):
            for radius, span in ((1.0, (0.0, 5.0)), (2.0, (5.0, 8.0))):
                for _half in range(2):
                    i = len(geoms) + 1
                    geoms.append(R.FaceGeom(i, "cylinder", (x + offset, y + offset, 0.0), (0.0, 0.0, 1.0),
                                            radius, True, math.pi, span, frozenset([i])))
    return geoms


class FarFromOriginTests(unittest.TestCase):
    def test_same_walls_and_relations_at_any_distance(self):
        near = R.Model(plate(0.0))
        self.assertEqual(len(near.cylinders), 8)
        for offset in (2.0e4, 5.0e5, 1.0e7):  # 20 m first: slow, not endless, without the fix
            with self.subTest(offset=offset):
                start = time.perf_counter()
                far = R.Model(plate(offset))
                self.assertLess(time.perf_counter() - start, 1.0)
                self.assertEqual(far.cyl_of_face, near.cyl_of_face)
                self.assertEqual([r.id for r in far.relations], [r.id for r in near.relations])

    def test_a_lookup_visits_at_most_two_cells_per_axis(self):
        for slack in (1e-4, 0.08, 40.0):
            grid = R._Grid(0.01, slack)
            for value in (0.0, 123.456, -9.87e6):
                cells = math.floor((value + slack) / grid.cell) - math.floor((value - slack) / grid.cell) + 1
                self.assertLessEqual(cells, 2)


if __name__ == "__main__":
    unittest.main(failfast=True)
