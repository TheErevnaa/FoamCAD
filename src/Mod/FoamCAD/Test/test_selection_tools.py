# SPDX-License-Identifier: LGPL-2.1-or-later
"""D8 (UX-2): multi-select filter, edge loop / ring, select by size / colour.

Pure rules only (no FoamCAD, no Qt); the shape adapters and the live panels are
covered by `selection_tools_check.py` and `d8_selection_gui_check.py`.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

from Gui import selection_tools as st  # noqa: E402


class TestFilterSet(unittest.TestCase):
    def test_single_modes_round_trip(self):
        for mode in st.CHOICES:
            self.assertEqual(st.parse_filter(mode), (mode,))
            self.assertEqual(st.format_filter((mode,)), mode)

    def test_a_set_has_a_canonical_label(self):
        self.assertEqual(st.format_filter(("Edge", "Face")), "Face+Edge")
        self.assertEqual(st.parse_filter("Face+Edge"), ("Face", "Edge"))

    def test_smart_is_exclusive_and_empty_is_smart(self):
        self.assertEqual(st.format_filter(("Smart", "Face")), "Smart")
        self.assertEqual(st.format_filter(()), "Smart")

    def test_unknown_mode_is_refused_with_the_choices(self):
        with self.assertRaises(ValueError) as caught:
            st.parse_filter("Wire")
        self.assertIn("Vertex", str(caught.exception))

    def test_toggle_adds_and_removes(self):
        self.assertEqual(st.toggle_filter("Smart", "Face"), "Face")
        self.assertEqual(st.toggle_filter("Face", "Edge"), "Face+Edge")
        self.assertEqual(st.toggle_filter("Face+Edge", "Face"), "Edge")
        self.assertEqual(st.toggle_filter("Edge", "Edge"), "Smart")
        self.assertEqual(st.toggle_filter("Face+Edge", "Smart"), "Smart")

    def test_accepts_any_member_of_the_set(self):
        modes = st.parse_filter("Face+Edge")
        self.assertTrue(st.filter_accepts(modes, "Face3", "Face"))
        self.assertTrue(st.filter_accepts(modes, "Edge1", "Edge"))
        self.assertFalse(st.filter_accepts(modes, "Vertex2", "Vertex"))
        self.assertFalse(st.filter_accepts(modes, "", "Body"))
        self.assertTrue(st.filter_accepts(st.parse_filter("Body+Face"), "", "Body"))
        self.assertTrue(st.filter_accepts(st.parse_filter("Smart"), "Vertex2", "Vertex"))
        self.assertFalse(st.filter_accepts(st.parse_filter("Component"), "", "Body"))


class TestSimilar(unittest.TestCase):
    def test_within_relative_tolerance(self):
        values = {"Face1": 100.0, "Face2": 104.0, "Face3": 120.0, "Face4": 96.0}
        self.assertEqual(st.similar_keys(values, 100.0, 5.0), ["Face1", "Face2", "Face4"])
        self.assertEqual(st.similar_keys(values, 100.0, 0.0), ["Face1"])
        self.assertEqual(st.similar_keys(values, 100.0, 25.0), ["Face1", "Face2", "Face3", "Face4"])

    def test_zero_seed_matches_only_zero(self):
        self.assertEqual(st.similar_keys({"a": 0.0, "b": 0.001}, 0.0, 50.0), ["a"])

    def test_negative_tolerance_is_refused(self):
        with self.assertRaises(ValueError):
            st.similar_keys({"a": 1.0}, 1.0, -1.0)

    def test_same_colour_uses_one_8_bit_step(self):
        self.assertTrue(st.same_colour((0.2, 0.4, 0.6), (51 / 255, 102 / 255, 153 / 255)))
        self.assertFalse(st.same_colour((0.2, 0.4, 0.6), (0.2, 0.4, 0.7)))
        self.assertTrue(st.same_colour((0.2, 0.4, 0.6, 1.0), (0.2, 0.4, 0.6)))

    def test_colour_matches_group_by_colour(self):
        colours = {"Face1": (1, 0, 0), "Face2": (0, 0, 1), "Face3": (1.0, 0.0, 0.0, 1.0)}
        self.assertEqual(st.same_colour_keys(colours, (1, 0, 0)), ["Face1", "Face3"])


class _Box:
    """A cube's topology: faces F0..F5, edges E0..E11.

    Faces 0/1 are the +-X side, 2/3 the +-Y side, 4/5 the +-Z side. Each edge
    runs along one axis; the four edges of an axis are one ring.
    """

    EDGES = {  # edge -> (axis, vertices)
        0: ("x", {0, 1}), 1: ("x", {2, 3}), 2: ("x", {4, 5}), 3: ("x", {6, 7}),
        4: ("y", {0, 2}), 5: ("y", {1, 3}), 6: ("y", {4, 6}), 7: ("y", {5, 7}),
        8: ("z", {0, 4}), 9: ("z", {1, 5}), 10: ("z", {2, 6}), 11: ("z", {3, 7}),
    }
    FACES = {  # face -> its outer wire's edges, in order
        0: [4, 10, 6, 8], 1: [5, 9, 7, 11],
        2: [0, 9, 2, 8], 3: [1, 11, 3, 10],
        4: [0, 5, 1, 4], 5: [2, 7, 3, 6],
    }

    def faces_of(self, edge):
        return [f for f, edges in self.FACES.items() if edge in edges]

    def edges_of(self, face):
        return list(self.FACES[face])

    def verts_of(self, edge):
        return frozenset(self.EDGES[edge][1])


class TestEdgeLoopAndRing(unittest.TestCase):
    def setUp(self):
        self.box = _Box()

    def test_loop_is_the_edges_of_the_chosen_face(self):
        wires = {f: [edges] for f, edges in self.box.FACES.items()}
        self.assertEqual(st.edge_loop(wires, 0, face=2), [0, 9, 2, 8])
        self.assertEqual(st.edge_loop(wires, 0, face=4), [0, 5, 1, 4])

    def test_loop_defaults_to_the_first_face_holding_the_edge(self):
        wires = {f: [edges] for f, edges in self.box.FACES.items()}
        self.assertEqual(st.edge_loop(wires, 0), [0, 9, 2, 8])

    def test_loop_of_an_inner_wire_is_that_wire(self):
        wires = {0: [[0, 1, 2, 3], [4, 5]]}
        self.assertEqual(st.edge_loop(wires, 4), [4, 5])

    def test_loop_of_an_edge_on_no_face_is_just_the_edge(self):
        self.assertEqual(st.edge_loop({}, 7), [7])

    def test_ring_collects_the_parallel_edges_across_quad_faces(self):
        ring = st.edge_ring(0, self.box.faces_of, self.box.edges_of, self.box.verts_of)
        self.assertEqual(sorted(ring), [0, 1, 2, 3])
        self.assertEqual(ring[0], 0)
        ring = st.edge_ring(8, self.box.faces_of, self.box.edges_of, self.box.verts_of)
        self.assertEqual(sorted(ring), [8, 9, 10, 11])

    def test_ring_stops_at_a_face_that_is_not_a_quad(self):
        faces = {0: [0, 1, 2, 3, 4], 1: [0, 5, 6, 7]}
        verts = {0: {0, 1}, 1: {2, 3}, 2: {4, 5}, 3: {6, 7}, 4: {8, 9}, 5: {0, 2}, 6: {1, 3}, 7: {2, 3}}
        ring = st.edge_ring(0, lambda e: [f for f, es in faces.items() if e in es],
                            lambda f: faces[f], lambda e: frozenset(verts[e]))
        # face 0 has five edges: not crossed; face 1 is a quad: crossed to the edge sharing no vertex
        self.assertEqual(sorted(ring), [0, 7])


if __name__ == "__main__":
    unittest.main()
