"""CAD.SURFACE.THICKEN T6 pure helpers (plain CPython; DRAFT, moves to Test/ at integration)."""
import unittest

from foamcad.cad import thicken_faces as su
from foamcad.cad.handlers import GeometryError
from foamcad.facade.envelope import Quantity

TOL = 0.01


def Q(v):
    return Quantity(v, "mm")


class SideReach(unittest.TestCase):
    def test_straddling_one_sided_and_negative(self):
        self.assertEqual(su.side_reach(2.0, 1.0, 1), (0.0, 2.0))
        self.assertEqual(su.side_reach(2.0, 1.0, -1), (0.0, 1.0))
        self.assertEqual(su.side_reach(2.0, -0.5, 1), (0.5, 2.0))     # [0.5, 2]: hollow under the face
        self.assertEqual(su.side_reach(2.0, -0.5, -1), (0.0, 0.0))
        self.assertEqual(su.side_reach(-0.5, 2.0, 1), (0.0, 0.0))     # [-2, -0.5]: all below
        self.assertEqual(su.side_reach(-0.5, 2.0, -1), (0.5, 2.0))

    def test_reach_span(self):
        self.assertEqual(su.reach_span(2.0, 1.0), (0.0, 2.0))
        self.assertEqual(su.reach_span(2.0, -0.5), (0.5, 2.0))
        self.assertEqual(su.reach_span(-0.5, 2.0), (0.5, 2.0))


class ConnectProblem(unittest.TestCase):
    shared = [(0, 1, None)]

    def test_overlapping_spans_connect(self):
        for offs in ([(2, 0), (4, 0)], [(1, 1), (3, 0)], [(2, -0.5), (3, 0)]):
            self.assertIsNone(su.connect_problem(self.shared, offs, TOL), offs)

    def test_touching_or_disjoint_spans_are_a_problem(self):
        for offs in ([(2, 0), (0, 4)], [(3, 0), (-1, 5)], [(2, 0), (0.005, 0)]):
            msg = su.connect_problem(self.shared, offs, TOL)
            self.assertIn("touch along the edge only", msg or "", offs)
            self.assertIn("faces 1 and 2", msg)


class FaceOffsetsOption(unittest.TestCase):
    def ok(self, raw, tol=TOL):
        return su.face_offsets_option(raw, tol)

    def test_pairs_in_mm(self):
        self.assertEqual(self.ok({"A.Face1": [Q(2), Q(0)], "A.Face2": [Q(4), Q(1)]}),
                         {"A.Face1": (2.0, 0.0), "A.Face2": (4.0, 1.0)})

    def test_refusals(self):
        two = [Q(2), Q(0)]
        for bad in ({}, [], "A.Face1", {"A.Face1": Q(2)}, {"A.Face1": [Q(2)]}, {"A.Face1": [Q(1)] * 3},
                    {"Face1": two}, {"A": two}, {"A.Edge1": two}, {"A.Face0": two}, {"A.Face1": [2, 0]},
                    {"A.Face1": [Q(0.005), Q(0)]}, {"A.Face1": [Q(1), Q(-1)]}, {"A.Face1": ["x", Q(0)]},
                    {"A.Face1": [float("nan"), Q(0)]}, {3: two}):
            with self.subTest(bad=bad), self.assertRaises(GeometryError):
                self.ok(bad)

    def test_pair_rule_uses_the_tolerance(self):
        with self.assertRaises(GeometryError):
            self.ok({"A.Face1": [Q(0.05), Q(0.04)]}, tol=0.1)


class ResolveFaceOffsets(unittest.TestCase):
    refs = ["A.Face1", "A.Face2", "B.Face7"]

    def test_listed_override_the_default(self):
        self.assertEqual(su.resolve_face_offsets(self.refs, {"B.Face7": (4.0, 0.0)}, (2.0, 0.0)),
                         [(2.0, 0.0), (2.0, 0.0), (4.0, 0.0)])

    def test_listed_face_outside_the_source_is_refused(self):
        for key in ("A.Face3", "C.Face1", "B.Face1"):
            with self.subTest(key=key), self.assertRaises(GeometryError) as cm:
                su.resolve_face_offsets(self.refs, {key: (4.0, 0.0)}, (2.0, 0.0))
            self.assertIn(key, str(cm.exception))


if __name__ == "__main__":
    unittest.main()
