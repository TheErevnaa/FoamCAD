# SPDX-License-Identifier: LGPL-2.1-or-later
"""CR-03 / Q14: stable reference identity classification (pure data, plain CPython)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.semantic.identity import (  # noqa: E402
    EdgeSig, RefStatus, ReferenceRecord, classify_edge_reference, classify_references, face_extras)
from foamcad.semantic.region import GeometricSignature, SurfaceType  # noqa: E402


def plane(area, centroid, normal=(1.0, 0.0, 0.0), parent="Box", edges=()):
    return GeometricSignature(SurfaceType.PLANE, area, centroid, normal, None,
                              edge_count=len(edges), edge_lengths=tuple(edges), parent_body=parent)


def rec(key, sig):
    return ReferenceRecord(key=key, signature=sig)


def run_one(old_key, old_sig, live):
    return classify_references([rec(old_key, old_sig)], live)[0]


class Classify(unittest.TestCase):
    OLD = plane(100.0, (10.0, 5.0, 5.0))

    def test_same(self):
        r = run_one("d#Box.Face2", self.OLD, {"d#Box.Face2": self.OLD})
        self.assertEqual(r.status, RefStatus.SAME)
        self.assertEqual(r.confidence, 1.0)

    def test_same_but_renumbered(self):
        r = run_one("d#Box.Face2", self.OLD, {"d#Box.Face5": self.OLD, "d#Box.Face2": plane(7.0, (0, 0, 0), (0, 1, 0))})
        self.assertEqual(r.status, RefStatus.SAME)
        self.assertEqual(r.candidates[0].key, "d#Box.Face5")

    def test_moved_translation(self):
        moved = plane(100.0, (10.0, 5.0, 25.0))
        r = run_one("d#Box.Face2", self.OLD, {"d#Box.Face2": moved, "d#Box.Face1": plane(100.0, (0, 5, 25), (-1, 0, 0))})
        self.assertEqual(r.status, RefStatus.MOVED)
        self.assertEqual([c.key for c in r.candidates], ["d#Box.Face2"])

    def test_moved_ambiguous_never_picked(self):
        a = plane(100.0, (10.0, 5.0, 25.0), parent="BoxA")
        b = plane(100.0, (10.0, 5.0, -25.0), parent="BoxB")
        old = plane(100.0, (10.0, 5.0, 5.0), parent="Gone")
        r = run_one("d#Gone.Face2", old, {"d#BoxA.Face2": a, "d#BoxB.Face2": b})
        self.assertEqual(r.status, RefStatus.AMBIGUOUS)
        self.assertEqual(len(r.candidates), 2)
        self.assertFalse(r.safe_to_apply)

    def test_split_reports_both_fragments(self):
        left = plane(40.0, (10.0, 2.0, 5.0))
        right = plane(40.0, (10.0, 8.0, 5.0))
        r = run_one("d#Box.Face2", self.OLD, {"d#Cut.Face2": left, "d#Cut.Face9": right,
                                              "d#Cut.Face1": plane(100.0, (0, 5, 5), (-1, 0, 0))})
        self.assertEqual(r.status, RefStatus.SPLIT)
        self.assertEqual(sorted(c.key for c in r.candidates), ["d#Cut.Face2", "d#Cut.Face9"])
        self.assertFalse(r.safe_to_apply)

    def test_split_ignores_far_coplanar_faces(self):
        left = plane(40.0, (10.0, 2.0, 5.0))
        right = plane(40.0, (10.0, 8.0, 5.0))
        far = plane(40.0, (10.0, 500.0, 5.0))
        r = run_one("d#Box.Face2", self.OLD, {"a": left, "b": right, "c": far})
        self.assertEqual(sorted(c.key for c in r.candidates), ["a", "b"])

    def test_reshaped_single_smaller_face(self):
        r = run_one("d#Box.Face2", self.OLD, {"d#Cut.Face2": plane(80.0, (10.0, 5.0, 5.0))})
        self.assertEqual(r.status, RefStatus.RESHAPED)
        self.assertFalse(r.safe_to_apply)

    def test_merged_two_tagged_faces(self):
        a = plane(40.0, (10.0, 2.0, 5.0))
        b = plane(60.0, (10.0, 7.0, 5.0))
        merged_c = (10.0, (40 * 2.0 + 60 * 7.0) / 100.0, 5.0)
        out = classify_references([rec("d#A.Face1", a), rec("d#B.Face1", b)],
                                  {"d#Fuse.Face3": plane(100.0, merged_c)})
        self.assertEqual([o.status for o in out], [RefStatus.MERGED, RefStatus.MERGED])
        self.assertEqual(sorted(out[0].merged_with), ["d#A.Face1", "d#B.Face1"])
        self.assertEqual(out[0].candidates[0].key, "d#Fuse.Face3")

    def test_lost(self):
        r = run_one("d#Box.Face2", self.OLD, {"d#Cut.Face1": plane(5.0, (0, 0, 0), (0, 0, 1))})
        self.assertEqual(r.status, RefStatus.LOST)
        self.assertEqual(r.candidates, [])

    def test_lost_without_signature(self):
        r = classify_references([ReferenceRecord(key="d#Box.Face2", signature=None)], {"x": self.OLD})[0]
        self.assertEqual(r.status, RefStatus.LOST)

    def test_other_record_claims_exact_face_not_a_split_fragment(self):
        # Face "b" is exactly another tagged reference; it must not also count as a fragment of the first.
        left = plane(40.0, (10.0, 2.0, 5.0))
        other = plane(55.0, (10.0, 8.0, 5.0))
        out = classify_references([rec("old", self.OLD), rec("o2", other)], {"a": left, "b": other})
        self.assertEqual(out[1].status, RefStatus.SAME)
        self.assertEqual(out[0].status, RefStatus.RESHAPED)
        self.assertEqual([c.key for c in out[0].candidates], ["a"])

    def test_extras_bbox_used_for_split_containment(self):
        old = rec("old", self.OLD)
        old = ReferenceRecord(key="old", signature=self.OLD, bbox=(10, 0, 0, 10, 10, 10))
        left = plane(40.0, (10.0, 2.0, 5.0))
        right = plane(40.0, (10.0, 8.0, 5.0))
        outside = plane(30.0, (10.0, 12.5, 5.0))   # coplanar, near, but outside the old bbox
        r = classify_references([old], {"a": left, "b": right, "c": outside})[0]
        self.assertEqual(sorted(c.key for c in r.candidates), ["a", "b"])

    def test_extras_helper_roundtrip(self):
        self.assertEqual(face_extras(None, "Face1"), (None, ""))


def line(p0, p1):
    import math
    mid = tuple((a + b) / 2.0 for a, b in zip(p0, p1))
    return EdgeSig("Line", mid, math.dist(p0, p1), None, tuple(p0), tuple(p1))


def arc(center, radius, length, mid):
    return EdgeSig("Circle", tuple(mid), length, radius, None, None, tuple(center))


class ClassifyEdges(unittest.TestCase):
    """The edge twin of the face classifier: what a drawing dimension needs to know about its edge."""

    OLD = line((0, 0, 0), (100, 0, 0))

    def test_same_even_if_renumbered(self):
        r = classify_edge_reference(self.OLD, {"Edge9": self.OLD, "Edge1": line((0, 50, 0), (100, 50, 0))})
        self.assertEqual(r.status, RefStatus.SAME)
        self.assertEqual([c.key for c in r.candidates], ["Edge9"])

    def test_slot_splits_the_edge_into_two_pieces(self):
        live = {"Edge2": line((0, 0, 0), (40, 0, 0)), "Edge7": line((60, 0, 0), (100, 0, 0)),
                "Edge3": line((0, 50, 0), (100, 50, 0))}
        r = classify_edge_reference(self.OLD, live)
        self.assertEqual(r.status, RefStatus.SPLIT)
        self.assertEqual(sorted(c.key for c in r.candidates), ["Edge2", "Edge7"])
        self.assertFalse(r.safe_to_apply)

    def test_one_remaining_piece_is_reshaped_not_same(self):
        r = classify_edge_reference(self.OLD, {"Edge2": line((0, 0, 0), (60, 0, 0))})
        self.assertEqual(r.status, RefStatus.RESHAPED)
        self.assertFalse(r.safe_to_apply)

    def test_longer_collinear_edge_is_merged(self):
        r = classify_edge_reference(self.OLD, {"Edge4": line((-20, 0, 0), (100, 0, 0))})
        self.assertEqual(r.status, RefStatus.MERGED)
        self.assertEqual([c.key for c in r.candidates], ["Edge4"])
        self.assertFalse(r.safe_to_apply)

    def test_translated_edge_is_moved_when_it_is_the_only_one(self):
        r = classify_edge_reference(self.OLD, {"Edge1": line((0, 0, 30), (100, 0, 30)), "Edge2": line((0, 0, 0), (0, 10, 0))})
        self.assertEqual(r.status, RefStatus.MOVED)
        self.assertTrue(r.safe_to_apply)
        self.assertEqual([c.key for c in r.candidates], ["Edge1"])

    def test_several_look_alikes_are_ambiguous_and_never_picked(self):
        live = {"A": line((0, 0, 30), (100, 0, 30)), "B": line((0, 50, 0), (100, 50, 0))}
        r = classify_edge_reference(self.OLD, live)
        self.assertEqual(r.status, RefStatus.AMBIGUOUS)
        self.assertEqual(len(r.candidates), 2)
        self.assertFalse(r.safe_to_apply)

    def test_a_perpendicular_edge_of_the_same_length_is_not_the_old_edge(self):
        r = classify_edge_reference(self.OLD, {"Edge1": line((0, 0, 0), (0, 100, 0))})
        self.assertEqual(r.status, RefStatus.LOST)

    def test_lost_when_nothing_is_compatible(self):
        r = classify_edge_reference(self.OLD, {"Edge1": EdgeSig("Line", (0.0, 5.0, 0.0), 10.0, None, (0, 0, 0), (0, 10, 0))})
        self.assertEqual(r.status, RefStatus.LOST)
        self.assertEqual(r.candidates, [])

    def test_without_end_points_a_split_cannot_be_claimed(self):
        bare = EdgeSig("Line", (50.0, 0.0, 0.0), 100.0)
        r = classify_edge_reference(bare, {"Edge2": line((0, 0, 0), (40, 0, 0)), "Edge7": line((60, 0, 0), (100, 0, 0))})
        self.assertEqual(r.status, RefStatus.LOST)

    def test_circle_same_and_split_into_arcs(self):
        circle = arc((0, 0, 0), 5.0, 31.41592653589793, (5, 0, 0))
        self.assertEqual(classify_edge_reference(circle, {"Edge3": circle}).status, RefStatus.SAME)
        halves = {"Edge3": arc((0, 0, 0), 5.0, 15.707963267948966, (0, 5, 0)), "Edge4": arc((0, 0, 0), 5.0, 15.707963267948966, (0, -5, 0))}
        r = classify_edge_reference(circle, halves)
        self.assertEqual(r.status, RefStatus.SPLIT)
        self.assertEqual(sorted(c.key for c in r.candidates), ["Edge3", "Edge4"])

    def test_circle_removed_is_lost(self):
        circle = arc((0, 0, 0), 5.0, 31.41592653589793, (5, 0, 0))
        self.assertEqual(classify_edge_reference(circle, {"Edge1": self.OLD}).status, RefStatus.LOST)


class OldLocationAndCandidates(unittest.TestCase):
    def test_resolution_carries_where_the_reference_was_and_where_candidates_are(self):
        old = plane(100.0, (10.0, 5.0, 5.0))
        old_rec = ReferenceRecord(key="d#Box.Face2", signature=old, bbox=(10, 0, 0, 10, 10, 10))
        left, right = plane(40.0, (10.0, 2.0, 5.0)), plane(40.0, (10.0, 8.0, 5.0))
        data = classify_references([old_rec], {"a": left, "b": right})[0].to_dict()
        self.assertEqual(data["old"]["bbox"], [10, 0, 0, 10, 10, 10])
        self.assertEqual(data["old"]["centroid"], [10.0, 5.0, 5.0])
        self.assertEqual(sorted(c["centroid"] for c in data["candidates"]), [[10.0, 2.0, 5.0], [10.0, 8.0, 5.0]])


if __name__ == "__main__":
    unittest.main()
