# SPDX-License-Identifier: LGPL-2.1-or-later
"""B5 SK-7/SF-2: the pure parsing behind CAD.SKETCH3D.* (no FoamCAD needed).

The kernel side is exercised by Test/sketch3d_native_check.py.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import sketch3d as s3  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402


class TestPointSpecs(unittest.TestCase):
    def test_free_point(self):
        self.assertEqual(s3.parse_point([1, 2, 3]), {"kind": "free", "xyz": [1.0, 2.0, 3.0]})

    def test_vertex_edge_face_plane(self):
        self.assertEqual(s3.parse_point({"vertex": "Box.Vertex3"}), {"kind": "vertex", "ref": "Box.Vertex3"})
        self.assertEqual(s3.parse_point({"edge": "Box.Edge1", "t": 0.25}),
                         {"kind": "edge", "ref": "Box.Edge1", "t": 0.25})
        self.assertEqual(s3.parse_point({"edge": "Box.Edge1", "near": [0, 0, 1]})["near"], [0.0, 0.0, 1.0])
        self.assertEqual(s3.parse_point({"face": "Box.Face2", "near": [0, 1, 1]})["kind"], "face")
        self.assertEqual(s3.parse_point({"plane": "XY_Plane", "uv": [3, 4]})["uv"], [3.0, 4.0])
        self.assertEqual(s3.parse_point({"plane": "Box.Face1", "point": [1, 2, 3]})["point"], [1.0, 2.0, 3.0])

    def test_bad_specs_are_refused_with_the_reason(self):
        for bad, fragment in (([1, 2], "3 numbers"), ({"vertex": "Box"}, "Vertex"),
                              ({"edge": "Box.Edge1"}, "t or near"), ({"edge": "Box.Edge1", "t": 2}, "0..1"),
                              ({"face": "Box.Face1"}, "near"), ({"plane": "P"}, "uv or point"),
                              ({"vertex": "Box.Vertex1", "edge": "Box.Edge1"}, "one of"),
                              ({}, "one of"), ("x", "point"), ([1, "a", 3], "3 numbers")):
            with self.subTest(bad=bad), self.assertRaises(GeometryError) as cm:
                s3.parse_point(bad)
            self.assertIn(fragment, str(cm.exception))

    def test_refs_of_a_spec(self):
        self.assertEqual(s3.spec_refs({"kind": "free", "xyz": [0, 0, 0]}), [])
        self.assertEqual(s3.spec_refs({"kind": "edge", "ref": "Box.Edge1", "t": 0.5}), [("Box", "Edge1")])
        self.assertEqual(s3.spec_refs({"kind": "plane", "ref": "XY_Plane", "uv": [0, 0]}), [("XY_Plane", "")])


class TestElements(unittest.TestCase):
    def test_minimum_points_per_kind(self):
        self.assertEqual(s3.parse_element({"kind": "point", "points": [[0, 0, 0]]})["kind"], "point")
        self.assertEqual(s3.parse_element({"kind": "line", "points": [[0, 0, 0], [1, 0, 0]]})["kind"], "line")
        for bad, fragment in (({"kind": "line", "points": [[0, 0, 0]]}, "2 points"),
                              ({"kind": "line", "points": [[0, 0, 0], [1, 0, 0], [2, 0, 0]]}, "2 points"),
                              ({"kind": "spline", "points": [[0, 0, 0]]}, "at least 2"),
                              ({"kind": "polyline", "points": [[0, 0, 0], [1, 0, 0]], "closed": True}, "closed"),
                              ({"kind": "point", "points": [[0, 0, 0], [1, 0, 0]]}, "1 point"),
                              ({"kind": "circle", "points": []}, "kind"),
                              ({"points": []}, "kind")):
            with self.subTest(bad=bad), self.assertRaises(GeometryError) as cm:
                s3.parse_element(bad)
            self.assertIn(fragment, str(cm.exception))

    def test_tables(self):
        self.assertEqual(s3.ELEMENT_KINDS, ("line", "polyline", "spline", "point"))
        self.assertEqual(s3.EDIT_ACTIONS, ("add", "move_point", "delete", "constrain", "unconstrain"))


if __name__ == "__main__":
    unittest.main()


class TestEqualAndTangent(unittest.TestCase):
    """BUG-950: equal-length and tangent constraints in the 3D sketch solver (needs numpy only)."""

    @staticmethod
    def elements(*lists):
        out = []
        for kind, pts in lists:
            out.append({"kind": kind, "closed": False, "points": [{"kind": "free", "xyz": p} for p in pts]})
        return out

    def test_tables_list_the_new_kinds(self):
        self.assertIn("equal", s3.CONSTRAINT_KINDS)
        self.assertIn("tangent", s3.CONSTRAINT_KINDS)

    def test_equal_makes_two_segments_the_same_length(self):
        import numpy as np
        els = self.elements(("line", [[0, 0, 0], [10, 0, 0]]), ("line", [[0, 5, 0], [3, 5, 4]]))
        cons = [s3.parse_constraint({"kind": "equal", "a": [1, 1], "b": [2, 1]}, els),
                s3.parse_constraint({"kind": "fix", "a": [1, 1], "at": [0, 0, 0]}, els),
                s3.parse_constraint({"kind": "fix", "a": [1, 2], "at": [10, 0, 0]}, els)]
        pos = [[p["xyz"] for p in e["points"]] for e in els]
        out, _dof = s3.solve_points(els, pos, cons)
        self.assertAlmostEqual(float(np.linalg.norm(np.subtract(out[1][1], out[1][0]))), 10.0, places=6)

    def test_tangent_aligns_the_direction_of_two_segments(self):
        import numpy as np
        els = self.elements(("line", [[0, 0, 0], [10, 0, 0]]), ("polyline", [[10, 0, 0], [14, 3, 1], [20, 3, 1]]))
        cons = [s3.parse_constraint({"kind": "tangent", "a": [1, 1], "b": [2, 1]}, els),
                s3.parse_constraint({"kind": "fix", "a": [1, 1], "at": [0, 0, 0]}, els),
                s3.parse_constraint({"kind": "fix", "a": [1, 2], "at": [10, 0, 0]}, els),
                s3.parse_constraint({"kind": "coincident", "a": [1, 2], "b": [2, 1]}, els)]
        pos = [[p["xyz"] for p in e["points"]] for e in els]
        out, _dof = s3.solve_points(els, pos, cons)
        d = np.subtract(out[1][1], out[1][0])
        d = d / np.linalg.norm(d)
        self.assertAlmostEqual(float(d[0]), 1.0, places=5)

    def test_tangent_refuses_a_reversed_pair_and_takes_spline_chords(self):
        els = self.elements(("line", [[0, 0, 0], [10, 0, 0]]), ("spline", [[10, 0, 0], [14, 3, 1], [20, 3, 1]]))
        c = s3.parse_constraint({"kind": "tangent", "a": [1, 1], "b": [2, 2]}, els)   # chord 2 of a spline
        self.assertEqual(c["b"], [2, 2])
        with self.assertRaises(GeometryError):
            s3.parse_constraint({"kind": "tangent", "a": [1, 1], "b": [2, 3]}, els)   # a spline of 3 points has 2 chords
        with self.assertRaises(GeometryError):
            s3.parse_constraint({"kind": "parallel", "a": [1, 1], "b": [2, 1]}, els)  # spline chords are tangent-only


class TestSolvedPoints(unittest.TestCase):
    """PLAN-021 A4-18: the public reader the Edit 3D Sketch panel's pick-to-number uses."""

    def test_elements_with_their_points(self):
        import json
        from types import SimpleNamespace
        from unittest import mock

        vector = lambda *c: SimpleNamespace(x=float(c[0]), y=float(c[1]), z=float(c[2]))  # noqa: E731
        sketch = SimpleNamespace(Definition=json.dumps([s3.parse_element(e) for e in (  # as a 3D sketch stores them
            {"kind": "line", "points": [[0, 0, 0], [10, 0, 0]]},
            {"kind": "polyline", "points": [[0, 10, 0], [10, 10, 0], [10, 20, 0]], "closed": True})]),
            Constraints="[]")
        with mock.patch.object(s3, "_foamcad", return_value=SimpleNamespace(Vector=vector)):
            got = s3.solved_points(None, sketch)
        self.assertEqual(got, [("line", False, [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0)]),
                               ("polyline", True, [(0.0, 10.0, 0.0), (10.0, 10.0, 0.0), (10.0, 20.0, 0.0)])])
