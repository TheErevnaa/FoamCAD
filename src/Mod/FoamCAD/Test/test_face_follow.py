# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-5-1: what a mapped name says about the ancestor of a face or edge (the geometry: p38_lost_face_native_check)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad.face_follow import _of_its_edges, _related, ancestors, name_of, split_name  # noqa: E402


class Shape:
    """A shape whose names an earlier step made short: "#2e:6" stands for a longer one."""

    Tag, ElementMapSize = 34, 1
    NAMES = {"Face3": "#2e:6;:M;CUT;:H20:7,F;:H22,F", "Face1": "Face1"}
    HISTORY = {"#2e:6;:M;CUT;:H20:7,F;:H22,F": (34, "#2e:6;:M;CUT;:H20:7,F", []),
               "#2e:6;:M;CUT;:H20:7,F": (32, "Face6;:H15,F;:H16:5,F", [])}

    def getElementMappedName(self, name):  # noqa: N802
        return self.NAMES.get(name, "")

    def getElementHistory(self, name):  # noqa: N802
        return self.HISTORY.get(name)


class NamesTest(unittest.TestCase):
    def test_modified_faces_keep_their_ancestor(self):
        for name in ("Face6;:Hd,F", "Face6;:M;CUT;:Hd:7,F", "Face6;:M2;CUT;:Hd:8,F;:H10,F",
                     "Face6;:M;CUT;:Hd:7,F;:M;CUT;:H10:7,F;:H11,F"):
            self.assertEqual(ancestors(name), {"Face6;d"}, name)

    def test_a_pulled_face_is_the_same_face(self):
        for name in ("Face6;:G0;XTR;:Hd:8,F;:H,F", "Face6;:G0;XTR;:Hd:8,F;:M;CUT;:Hd:7,F;:H,F"):
            self.assertEqual(ancestors(name), {"Face6;d"}, name)
        self.assertFalse(ancestors("Edge2;:G;XTR;:Hd:7,F") & ancestors("Face2;:Hd,F"))

    def test_the_end_of_an_extrusion_counts_only_without_the_face(self):
        class Result(Shape):
            HISTORY = {}

            def __init__(self, *names):
                self.NAMES = {f"Face{i}": name for i, name in enumerate(names, 1)}

            def countElement(self, _kind):  # noqa: N802
                return len(self.NAMES)

        end, other = "Face6;:G0;XTR;:Hd:8,F;:H,F", "Face5;:Hd,F;:H,F"
        self.assertEqual(_related("Face6;:Hd,F", "Face", Result(other, end)), [2])
        self.assertEqual(_related("Face6;:Hd,F", "Face", Result(other, end, "Face6;:M;FUS;:Hd:7,F")), [3])
        self.assertEqual(_related(end, "Face", Result(other, end, "Face6;:M;FUS;:Hd:7,F")), [2])
        self.assertEqual(_related("Face4;:Hd,F", "Face", Result(other, end)), [])

    def test_a_shape_without_a_map_names_its_faces_itself(self):
        class Box(Shape):
            ElementMapSize, NAMES = 0, {}

        self.assertEqual(name_of(Box(), "Face6"), "Face6;:H22,F")

    def test_a_face_named_after_its_own_edges(self):
        class Refined(Shape):
            NAMES = {"Face1": "g1;SKT;:G;XTR;:H49d:7,F;:L#451;RFI;:H189d:b,F;:H,F", "Face2": "Face6;:M2(a;:L1|b);CUT;:Hd,F"}

        self.assertTrue(_of_its_edges(Refined(), "Face1"))
        self.assertFalse(_of_its_edges(Refined(), "Face2"))

    def test_the_tool_of_the_same_kind_is_another(self):
        self.assertFalse(ancestors("Face6;:Hd,F") & ancestors("Face6;:M;CUT;:He:7,F"))

    def test_what_is_made_of_an_edge_is_not_the_edge(self):
        blend = ancestors("Edge4;:M;FUS;:H13:7,E;:G;FLT;:H12:7,F")
        self.assertEqual(blend, {"Edge4;13;:G;FLT;12"})
        self.assertFalse(blend & ancestors("Edge4;:M;FUS;:H13:7,E"))
        self.assertEqual(blend, ancestors("Edge4;:M;FUS;:H13:7,E;:G;FLT;:H12:7,F;:M;CUT;:H20:7,F"))

    def test_merged_faces_count(self):
        pulled = ancestors("Edge6;:G;XTR;:H15:7,F;:M;FUS;:H15:7,F;:M(Face6;:M;FUS;:H15:7,F|Face2;:H9,F);RFI;:H15:1e,F;:H,F")
        self.assertEqual(pulled, {"Edge6;15;:G;XTR;15", "Face6;15", "Face2;9"})

    def test_kept_names_are_written_in_full(self):
        self.assertEqual(name_of(Shape(), "Face3"), "Face6;:H15,F;:H16:5,F;:M;CUT;:H20:7,F;:H22,F")
        self.assertEqual(name_of(Shape(), "Face1"), "Face1;:H22,F")
        self.assertEqual(name_of(Shape(), "Face9"), "")

    def test_names_of_links(self):
        self.assertEqual([split_name(s) for s in ("Face6", "?Face6", "Part.Edge12", "")],
                         [("Face", 6), ("Face", 6), ("Edge", 12), ("", 0)])


if __name__ == "__main__":
    unittest.main()
