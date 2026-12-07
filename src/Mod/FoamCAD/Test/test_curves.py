# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-12..16: the pure logic behind CAD.CURVE.* (no FoamCAD needed).

The kernel side is exercised by Test/curve_ops_native_check.py.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import curves as c  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402


class TestReferences(unittest.TestCase):
    def test_object_and_subelement(self):
        self.assertEqual(c.parse_ref("Box"), ("Box", ""))
        self.assertEqual(c.parse_ref("Box.Edge12"), ("Box", "Edge12"))
        self.assertEqual(c.parse_ref(" Body001.Face3 "), ("Body001", "Face3"))

    def test_bad_references_are_refused(self):
        for bad in ("", "Box.", "Box.Edge0", "Box.Solid1", "1Box", "Box.Edge1.Face2", 3, None):
            with self.subTest(bad=bad), self.assertRaises(GeometryError):
                c.parse_ref(bad)

    def test_kind_is_enforced(self):
        with self.assertRaises(GeometryError):
            c.parse_ref("Box.Face1", ("Edge",))
        self.assertEqual(c.parse_ref("Box", ("Edge",)), ("Box", ""))


class TestCurvature(unittest.TestCase):
    def test_circle_radius_and_direction(self):
        # x = R cos t, y = R sin t at t = 0: d1 = (0, R, 0), d2 = (-R, 0, 0).
        r = 7.0
        k = c.curvature_vector((0.0, r, 0.0), (-r, 0.0, 0.0))
        self.assertAlmostEqual(c.norm(k), 1.0 / r)
        self.assertLess(k[0], 0.0)  # toward the centre

    def test_independent_of_parameter_direction_and_speed(self):
        d1, d2 = (1.0, 2.0, 0.5), (0.3, -1.0, 2.0)
        k = c.curvature_vector(d1, d2)
        for k2 in (c.curvature_vector(c.scale(d1, -1), d2),
                   c.curvature_vector(c.scale(d1, 3.0), c.scale(d2, 9.0))):
            for a, b in zip(k, k2):
                self.assertAlmostEqual(a, b)

    def test_line_and_degenerate(self):
        self.assertEqual(c.curvature_vector((1, 0, 0), (0, 0, 0)), (0.0, 0.0, 0.0))
        self.assertEqual(c.curvature_vector((0, 0, 0), (1, 0, 0)), (0.0, 0.0, 0.0))

    def test_jump(self):
        self.assertEqual(c.curvature_jump((0, 0, 0), (0, 0, 0)), 0.0)
        self.assertAlmostEqual(c.curvature_jump((0, 0.1, 0), (0, 0, 0)), 1.0)
        self.assertAlmostEqual(c.curvature_jump((0, 0.1, 0), (0, -0.1, 0)), 2.0)
        self.assertAlmostEqual(c.curvature_jump((0, 0.1, 0), (0, 0.1, 0)), 0.0)


class TestJoins(unittest.TestCase):
    def test_angle(self):
        self.assertAlmostEqual(c.angle_deg((1, 0, 0), (1, 0, 0)), 0.0)
        self.assertAlmostEqual(c.angle_deg((1, 0, 0), (0, 1, 0)), 90.0)
        self.assertAlmostEqual(c.angle_deg((1, 0, 0), (1, 1, 0)), 45.0)
        self.assertEqual(c.angle_deg((0, 0, 0), (1, 0, 0)), 180.0)

    def test_classification(self):
        self.assertEqual(c.classify_join(0.5, 0, 0), "none")
        self.assertEqual(c.classify_join(0, 30, 0), "G0")
        self.assertEqual(c.classify_join(0, 0, 1.0), "G1")
        self.assertEqual(c.classify_join(0, 0, 0), "G2")
        self.assertEqual(c.classify_join(0.5, 0, 0, tolerance=1.0), "G2")

    def test_worst(self):
        self.assertEqual(c.worst(["G2", "G1", "G2"]), "G1")
        self.assertEqual(c.worst(["G2", "none"]), "none")
        self.assertIsNone(c.worst([]))


class TestSearch(unittest.TestCase):
    def test_golden_max(self):
        x, fx = c.golden_max(lambda t: -(t - 0.3) ** 2 + 2.0, 0.0, 1.0)
        self.assertAlmostEqual(x, 0.3, places=6)
        self.assertAlmostEqual(fx, 2.0)

    def test_bisect(self):
        self.assertAlmostEqual(c.bisect_sign(lambda t: 0.4 - t, 0.0, 1.0), 0.4, places=9)
        self.assertAlmostEqual(c.bisect_sign(lambda t: t - 0.4, 0.0, 1.0), 0.4, places=9)

    def test_inflection_brackets_skip_straight_samples(self):
        ks = [(0, 1, 0), (0, 0.5, 0), (0, 0, 0), (0, 0, 0), (0, -0.5, 0), (0, -1, 0), (0, 1, 0)]
        self.assertEqual(c.inflection_brackets(ks, 1e-6), [(1, 4), (5, 6)])
        self.assertEqual(c.inflection_brackets([(0, 1, 0)] * 4, 1e-6), [])
        self.assertEqual(c.inflection_brackets([(0, 0, 0)] * 4, 1e-6), [])


class TestProjectionCoverage(unittest.TestCase):
    def test_missed_spans(self):
        f = [0.0, 0.25, 0.5, 0.75, 1.0]
        self.assertEqual(c.missed_spans(f, [True] * 5), [])
        self.assertEqual(c.missed_spans(f, [True, True, False, False, True]), [[0.5, 1.0]])
        self.assertEqual(c.missed_spans(f, [False, True, True, True, False]), [[0.0, 0.25], [1.0, 1.0]])
        self.assertEqual(c.missed_spans(f, [False] * 5), [[0.0, 1.0]])


class TestBlendParameters(unittest.TestCase):
    def test_sizes_follow_the_picked_ends(self):
        self.assertEqual(c.blend_sizes("end", "start", (1.0, 2.0)), (1.0, 2.0))
        self.assertEqual(c.blend_sizes("start", "end", (1.0, 2.0)), (-1.0, -2.0))
        self.assertEqual(c.blend_sizes("start", "start", (1.0, 1.0)), (-1.0, 1.0))

    def test_continuity(self):
        self.assertEqual(c.parse_continuity("G2"), (2, 2))
        self.assertEqual(c.parse_continuity(["g0", "G1"]), (0, 1))
        self.assertEqual(c.parse_continuity(1), (1, 1))
        for bad in ("G3", "C2", ["G1"], "x", ["G1", "G2", "G0"]):
            with self.subTest(bad=bad), self.assertRaises(GeometryError):
                c.parse_continuity(bad)

    def test_tension(self):
        self.assertEqual(c.parse_tension(1.5), (1.5, 1.5))
        self.assertEqual(c.parse_tension([0.5, Quantity(2.0, "")]), (0.5, 2.0))
        for bad in (0, -1.0, 101.0, Quantity(1.0, "mm"), math.nan, True):
            with self.subTest(bad=bad), self.assertRaises(GeometryError):
                c.parse_tension(bad)


class TestEditHelpers(unittest.TestCase):
    def test_preserve(self):
        self.assertEqual(c.parse_preserve("G1"), (1, 1))
        self.assertEqual(c.parse_preserve(["G2", "none"]), (2, None))
        self.assertEqual(c.parse_preserve([None, 0]), (None, 0))
        for bad in ("G3", ["G1"], "smooth"):
            with self.subTest(bad=bad), self.assertRaises(GeometryError):
                c.parse_preserve(bad)

    def test_end_poles(self):
        self.assertEqual(c.end_poles(0, "start", 6), [1])
        self.assertEqual(c.end_poles(2, "start", 6), [1, 2, 3])
        self.assertEqual(c.end_poles(1, "end", 6), [5, 6])
        self.assertEqual(c.end_poles(2, "end", 2), [1, 2])


class TestRegistration(unittest.TestCase):
    def test_every_curve_op_is_registered_and_declared(self):
        from foamcad.cad.handlers import _all_handlers
        from foamcad.facade.params import DECLARED

        ops = {"CAD.CURVE.CREATE", "CAD.CURVE.PROJECT", "CAD.CURVE.INTERSECT",
               "CAD.CURVE.BLEND", "CAD.CURVE.ANALYZE", "CAD.CURVE.EDIT"}
        self.assertEqual(set(c.CURVE_HANDLERS), ops)
        self.assertTrue(ops <= set(_all_handlers()))
        self.assertTrue(ops <= set(DECLARED))


class TestEdgeIndexer(unittest.TestCase):
    """BUG-2577: the edge index is a hash lookup confirmed by isSame, not a scan of every edge."""

    class _Edge:
        def __init__(self, shape, location=0, reversed_=False):
            self.shape, self.location, self.reversed = shape, location, reversed_
            self.compared = 0
            # Geometry for the BUG-2595 fallback: a unit line placed by shape and location.
            self.Curve = type("C", (), {"TypeId": "Part::GeomLine"})()
            self.ParameterRange, self.Length = (0.0, 1.0), 1.0
            self.valueAt = lambda u: TestEdgeIndexer._Point(hash(shape) % 1000, location, u)

        def hashCode(self):  # noqa: N802 - FoamCAD's spelling; orientation is not part of it
            return hash((self.shape, self.location))

        def isSame(self, other):  # noqa: N802
            self.compared += 1
            return (self.shape, self.location) == (other.shape, other.location)

    def test_finds_each_edge_and_its_reversed_copy(self):
        edges = [self._Edge(i) for i in range(500)]
        index_of = c.edge_indexer(edges)
        self.assertEqual([index_of(e) for e in edges], list(range(1, 501)))
        self.assertEqual(index_of(self._Edge(7, reversed_=True)), 8)
        self.assertIsNone(index_of(self._Edge(7, location=1)))
        self.assertLessEqual(sum(e.compared for e in edges), 502)  # one comparison per lookup, not a scan

    class _Point:
        def __init__(self, x, y, z):
            self.x, self.y, self.z = x, y, z

    def _geo(self, shape, a, b, kind="Part::GeomLine"):
        """An edge from point a to b; `shape` keeps isSame apart from the original's."""
        edge = self._Edge(shape)
        edge.Curve = type("C", (), {"TypeId": kind})()
        edge.ParameterRange = (0.0, 1.0)
        edge.Length = math.dist(a, b)
        edge.valueAt = lambda u: self._Point(*(p + (q - p) * u for p, q in zip(a, b)))
        return edge

    def test_a_rebuilt_copy_is_found_by_its_geometry(self):
        """BUG-2595: Part.sortEdges returns rebuilt edges that isSame() does not match."""
        edges = [self._geo(i, (i, 0.0, 0.0), (i + 1.0, 0.0, 0.0)) for i in range(20)]
        index_of = c.edge_indexer(edges)
        self.assertEqual(index_of(self._geo("copy", (5.0, 0.0, 0.0), (6.0, 0.0, 0.0))), 6)
        self.assertEqual(index_of(self._geo("copy", (6.0, 0.0, 0.0), (5.0, 0.0, 0.0))), 6)  # reversed
        self.assertEqual(index_of(self._geo("copy", (5.0, 0.0, 0.0), (6.0 + 1e-8, 0.0, 0.0))), 6)
        self.assertIsNone(index_of(self._geo("copy", (5.0, 0.0, 0.0), (6.1, 0.0, 0.0))))
        self.assertIsNone(index_of(self._geo("copy", (5.0, 0.0, 0.0), (6.0, 0.0, 0.0), "Part::GeomCircle")))



class TestAnalyzeCombBudget(unittest.TestCase):
    """BUG-2577: a whole body's per-edge combs (3 M values on the pavilion) blocked the GUI ~10 s on adoption."""

    class _Line:
        Curve = type("Line", (), {})()

        def __init__(self, x):
            self.x, self.ParameterRange, self.Length = x, (0.0, 1.0), 1.0

        @staticmethod
        def _v(x, y, z):
            return type("V", (), {"x": x, "y": y, "z": z})()

        def derivative1At(self, u):
            return self._v(1.0, 0.0, 0.0)

        def derivative2At(self, u):
            return self._v(0.0, 0.0, 0.0)

        def valueAt(self, u):
            return self._v(u, self.x, 0.0)

        def isClosed(self):
            return False

    def _analyze(self, count, samples):
        try:
            from _module_stubs import patch_modules  # noqa: PLC0415
        except ImportError:
            from Test._module_stubs import patch_modules  # noqa: PLC0415

        edges = [self._Line(float(i)) for i in range(count)]
        part = type(sys)("Part")
        part.sortEdges = lambda es: [[e] for e in es]
        with patch_modules({"Part": part}):
            return c.analyze_edges(edges, lambda e: int(e.x) + 1, samples, (1e-3, 0.05, 0.01))

    def test_a_few_edges_keep_their_combs(self):
        payload = self._analyze(3, 64)
        self.assertNotIn("comb_omitted", payload)
        self.assertTrue(all(len(r["comb"]) == 64 and len(r["comb"][0]) == 6 for r in payload["edges"]))

    def test_a_whole_body_leaves_the_combs_out_and_says_so(self):
        count = c.COMB_POINT_BUDGET // 64 + 1
        payload = self._analyze(count, 64)
        self.assertEqual(len(payload["edges"]), count)
        self.assertTrue(all(r["comb"] is None for r in payload["edges"]))
        self.assertIn(f"{count} edges x 64 samples", payload["comb_omitted"])

if __name__ == "__main__":
    unittest.main()
