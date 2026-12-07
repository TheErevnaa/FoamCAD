# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-016 4.1: hidden-face state and index arithmetic (pure, no FoamCAD)."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.cad import face_visibility as fv  # noqa: E402


class FakeShape:
    def __init__(self, kinds, edges=12, vertices=8):
        self.Faces = [type("F", (), {"Surface": type(k, (), {})()}) for k in kinds]
        self.Edges = list(range(edges))
        self.Vertexes = list(range(vertices))


class FakeObject:
    def __init__(self, shape, hidden=(), topology=""):
        self.Shape = shape
        setattr(self, fv.HIDDEN_FACES_PROPERTY, list(hidden))
        setattr(self, fv.TOPOLOGY_PROPERTY, topology)


class TestCheckItems(unittest.TestCase):
    def counts(self, name):
        if name not in ("A", "B"):
            raise ValueError(f"{name} is not in the document")
        return 6

    def test_a_valid_list_is_normalised(self):
        self.assertEqual(fv.check_items([{"object": "A", "faces": [3, 2, 3]}, {"object": "B"}], self.counts),
                         [("A", [2, 3]), ("B", None)])

    def test_bad_shapes_are_refused_with_the_reason(self):
        for items, text in (([], "non-empty list of {object, faces}"), ("A", "non-empty list of {object, faces}"), ([["A", [1]]], "is not {object, faces}"),
                            ([{"object": "A", "faces": []}], "non-empty list of face numbers"),
                            ([{"object": "A", "faces": [True]}], "not a face number"),
                            ([{"object": "A", "faces": ["1"]}], "not a face number"),
                            ([{"object": "A", "faces": [0]}], "out of range"),
                            ([{"object": "A", "faces": [7]}], "the body has 6 faces"),
                            ([{"object": "A", "faces": [1], "x": 1}], "unknown key"),
                            ([{"object": "C", "faces": [1]}], "not in the document")):
            with self.assertRaises(ValueError, msg=repr(items)) as raised:
                fv.check_items(items, self.counts)
            self.assertIn(text, str(raised.exception))


class TestMerge(unittest.TestCase):
    def test_hide_adds_and_show_removes(self):
        self.assertEqual(fv.merge([2], [3, 5], False, 6), [2, 3, 5])
        self.assertEqual(fv.merge([2, 3, 5], [3], True, 6), [2, 5])

    def test_none_means_every_face(self):
        self.assertEqual(fv.merge([2, 3], None, True, 6), [])
        self.assertEqual(fv.merge([], None, False, 3), [1, 2, 3])

    def test_faces_past_the_count_are_dropped(self):
        self.assertEqual(fv.merge([9, 2], [3], False, 6), [2, 3])


class TestTopology(unittest.TestCase):
    def test_signature_changes_with_counts_and_surface_types(self):
        box = FakeShape(["Plane"] * 6)
        self.assertEqual(fv.topology_signature(box), fv.topology_signature(FakeShape(["Plane"] * 6)))
        self.assertNotEqual(fv.topology_signature(box), fv.topology_signature(FakeShape(["Plane"] * 5)))
        self.assertNotEqual(fv.topology_signature(box), fv.topology_signature(FakeShape(["Plane"] * 5 + ["Cylinder"])))
        self.assertNotEqual(fv.topology_signature(box), fv.topology_signature(FakeShape(["Plane"] * 6, edges=11)))

    def test_reconcile_keeps_faces_on_the_same_topology(self):
        shape = FakeShape(["Plane"] * 6)
        obj = FakeObject(shape, [2, 3], fv.topology_signature(shape))
        self.assertEqual(fv.reconcile(obj), [])
        self.assertEqual(fv.hidden_faces(obj), [2, 3])

    def test_reconcile_clears_and_names_faces_when_the_topology_changed(self):
        obj = FakeObject(FakeShape(["Plane"] * 6), [2, 3], fv.topology_signature(FakeShape(["Plane"] * 5)))
        self.assertEqual(fv.reconcile(obj), [2, 3])
        self.assertEqual(fv.hidden_faces(obj), [])
        self.assertEqual(getattr(obj, fv.TOPOLOGY_PROPERTY), "")

    def test_reconcile_with_nothing_hidden_does_nothing(self):
        self.assertEqual(fv.reconcile(FakeObject(FakeShape(["Plane"]))), [])


class TestIndexArithmetic(unittest.TestCase):
    def test_drop_faces_removes_triangles_and_keeps_the_numbering(self):
        # three faces of 2, 1 and 2 triangles; four ints per triangle
        index = [10, 11, 12, -1, 13, 14, 15, -1,   20, 21, 22, -1,   30, 31, 32, -1, 33, 34, 35, -1]
        part = [2, 1, 2]
        self.assertEqual(fv.drop_faces(index, part, {2}),
                         (index[:8] + index[12:], [2, 0, 2]))
        self.assertEqual(fv.drop_faces(index, part, {1, 3}), (index[8:12], [0, 1, 0]))
        self.assertEqual(fv.drop_faces(index, part, set()), (index, part))

    def test_drop_edges_cuts_a_hidden_edge_to_a_zero_length_line_and_keeps_the_numbers(self):
        index = [0, 1, -1, 1, 2, 3, -1, 4, 5, -1]
        self.assertEqual(fv.drop_edges(index, {2}), [0, 1, -1, 1, 1, -1, 4, 5, -1])
        self.assertEqual(fv.drop_edges(index, set()), index)

    def test_bug_4294_every_polyline_keeps_two_vertices_for_coins_ray_pick(self):
        """Coin's SoIndexedLineSet::generatePrimitives takes the second index of a polyline unchecked; a one-point
        segment made a ray pick read coords[-1] (access violation on the pavilion after view_focus hidden)."""

        def coin_pick_walk(cindices):
            # the order Coin reads the array in: two indices per polyline unchecked, then until -1
            lines, at = [], 0
            while at + 1 < len(cindices):
                first, second = cindices[at], cindices[at + 1]
                at += 2
                self.assertGreaterEqual(first, 0)
                self.assertGreaterEqual(second, 0, "a polyline with one point: Coin reads coords[-1]")
                line = [first, second]
                while at < len(cindices) and cindices[at] >= 0:
                    line.append(cindices[at])
                    at += 1
                at += 1  # the -1
                lines.append(line)
            return lines

        index = [0, 1, -1, 1, 2, 3, -1, 4, 5, -1, 5, 6, -1]
        for hidden in ({1}, {2}, {4}, {1, 2, 3, 4}):
            lines = coin_pick_walk(fv.drop_edges(index, hidden))
            self.assertEqual(len(lines), 4, "every edge keeps its polyline, so EdgeN numbering holds")
            for number in hidden:
                self.assertEqual(len(set(lines[number - 1])), 1, "a hidden edge is a zero-length line")

    def test_hidden_only_edges_are_those_whose_faces_are_all_hidden(self):
        class Edge:
            def __init__(self, n):
                self.n = n

            def hashCode(self):
                return self.n

        class Face:
            def __init__(self, *edges):
                self.Edges = [Edge(e) for e in edges]

        class Shape:
            Edges = [Edge(n) for n in range(1, 6)]
            Faces = [Face(1, 2, 3), Face(3, 4, 5), Face(5, 2, 1)]
            looked_up = []

            @classmethod
            def countElement(cls, kind):  # noqa: N802 - the TopoShape API
                return len(cls.Faces if kind == "Face" else cls.Edges)

            @classmethod
            def getElement(cls, name):  # noqa: N802
                cls.looked_up.append(name)
                return cls.Faces[int(name[4:]) - 1]

            @staticmethod
            def findSubShape(edge):  # noqa: N802
                return ("Edge", edge.n)

        from unittest import mock

        # edge 3 (number 3) borders faces 1 and 2; edge 4 only face 2; edge 5 faces 2 and 3. Both paths: every edge on a
        # face (BUG-2582: only the shown faces are read), and an edge on no face (the whole-shape adjacency)
        for on_faces in (5, 4):
            with mock.patch.object(fv, "_face_edge_count", lambda _shape, n=on_faces: n):
                Shape.looked_up.clear()
                self.assertEqual(fv.hidden_only_edges(Shape, {2}), [4])
                self.assertEqual(fv.hidden_only_edges(Shape, {1, 2}), [3, 4])
                self.assertEqual(fv.hidden_only_edges(Shape, set()), [])
                self.assertEqual(Shape.looked_up, ["Face1", "Face3", "Face3"] if on_faces == 5 else [])


if __name__ == "__main__":
    unittest.main()
