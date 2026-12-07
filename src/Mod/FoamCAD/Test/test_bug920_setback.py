# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-920: pure geometry of the vertex setback facet (foamcad/cad/setback.py)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from foamcad.cad import setback as sbk  # noqa: E402


class FacetPlane(unittest.TestCase):
    def test_box_corner_facet(self):
        pts, n, apex = sbk.facet_plane((0, 0, 0), [(5, 0, 0), (0, 9, 0), (0, 0, 2)], 3.0)
        self.assertEqual(pts, [(3.0, 0.0, 0.0), (0.0, 3.0, 0.0), (0.0, 0.0, 3.0)])
        s = 3 ** -0.5
        for got, want in zip(n, (s, s, s)):
            self.assertAlmostEqual(got, want)
        self.assertTrue(all(c < 0 for c in apex))  # past the vertex, away from the material

    def test_normal_points_from_vertex_to_material(self):
        _pts, n, _a = sbk.facet_plane((1, 1, 1), [(-1, 0, 0), (0, -1, 0), (0, 0, -1)], 2.0)
        self.assertTrue(all(c < 0 for c in n))

    def test_needs_three_edges(self):
        with self.assertRaises(ValueError):
            sbk.facet_plane((0, 0, 0), [(1, 0, 0), (0, 1, 0)], 1.0)

    def test_setback_must_be_positive(self):
        with self.assertRaises(ValueError):
            sbk.facet_plane((0, 0, 0), [(1, 0, 0), (0, 1, 0), (0, 0, 1)], 0.0)

    def test_coplanar_edges_refused(self):
        with self.assertRaises(ValueError):
            sbk.facet_plane((0, 0, 0), [(1, 0, 0), (0, 1, 0), (-1, -1, 0)], 1.0)


if __name__ == "__main__":
    unittest.main()
