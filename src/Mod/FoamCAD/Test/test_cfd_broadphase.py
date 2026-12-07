# SPDX-License-Identifier: LGPL-2.1-or-later
"""The AABB broad phase (IB-04): conservative, exact on boxes, sorted."""

from __future__ import annotations

import itertools
import random
import unittest

from foamcad.cfd.broadphase import candidate_pairs


def _brute(boxes, within):
    return [
        (i, j)
        for i, j in itertools.combinations(range(len(boxes)), 2)
        if all(
            boxes[i][k] <= boxes[j][k + 3] + within and boxes[j][k] <= boxes[i][k + 3] + within
            for k in range(3)
        )
    ]


class CandidatePairsTest(unittest.TestCase):
    def test_touching_boxes_are_kept(self):
        boxes = [(0, 0, 0, 1, 1, 1), (1, 0, 0, 2, 1, 1)]
        self.assertEqual(candidate_pairs(boxes), [(0, 1)])

    def test_separation_on_one_axis_drops_the_pair(self):
        boxes = [(0, 0, 0, 1, 1, 1), (0, 0, 1.5, 1, 1, 2)]
        self.assertEqual(candidate_pairs(boxes), [])
        self.assertEqual(candidate_pairs(boxes, within=0.5), [(0, 1)])

    def test_matches_brute_force(self):
        rng = random.Random(7)
        boxes = []
        for _ in range(300):
            x, y, z = (rng.uniform(0, 100) for _ in range(3))
            w, h, d = (rng.uniform(0.5, 8) for _ in range(3))
            boxes.append((x, y, z, x + w, y + h, z + d))
        for within in (0.0, 0.3, 2.0):
            self.assertEqual(candidate_pairs(boxes, within), _brute(boxes, within))

    def test_order_is_deterministic(self):
        boxes = [(5, 0, 0, 6, 1, 1), (0, 0, 0, 5.5, 1, 1), (5.2, 0, 0, 7, 1, 1)]
        self.assertEqual(candidate_pairs(boxes), [(0, 1), (0, 2), (1, 2)])

    def test_empty_and_single(self):
        self.assertEqual(candidate_pairs([]), [])
        self.assertEqual(candidate_pairs([(0, 0, 0, 1, 1, 1)]), [])


if __name__ == "__main__":
    unittest.main()
