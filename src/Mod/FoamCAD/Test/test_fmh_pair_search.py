# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamMesh hand-off lane A, F11 (the search, pure) and F13 (the selection intents). Plain CPython.

F11: a periodic model with no sector cut (translational and rotational), face sets, a coincident pair
between a fluid and a solid, a model with no match (nothing proposed) and a near miss beyond tolerance
(nothing proposed). F13: TRANSFORM_MATCH for a translation, a rotation and an inferred transform, and
SAME_TYPE_AND_SIZE.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fmh_support import sig  # noqa: E402

from foamcad.direct.selection import FaceInfo, SelectionIntent, expand  # noqa: E402
from foamcad.semantic.pair_search import Candidate, find_pairs  # noqa: E402

A30 = math.radians(30.0)


def _box(body="Box", x=10.0, y=20.0, z=5.0):
    return [Candidate(f"{body}.Face1", body, sig(y * z, (0, y / 2, z / 2), (-1, 0, 0))),
            Candidate(f"{body}.Face2", body, sig(y * z, (x, y / 2, z / 2), (1, 0, 0))),
            Candidate(f"{body}.Face3", body, sig(x * z, (x / 2, 0, z / 2), (0, -1, 0))),
            Candidate(f"{body}.Face4", body, sig(x * z, (x / 2, y, z / 2), (0, 1, 0)))]


def _sector(angle=A30, rc=1.5):
    return [Candidate("S.Face1", "S", sig(1.0, (rc, 0, 0.5), (0, -1, 0))),
            Candidate("S.Face2", "S", sig(1.0, (rc * math.cos(angle), rc * math.sin(angle), 0.5),
                                          (-math.sin(angle), math.cos(angle), 0)))]


class Find(unittest.TestCase):
    def test_translational_periodic_without_a_sector_cut(self):
        proposals = find_pairs(_box())
        found = {(tuple(p["sideA"]), tuple(p["sideB"])): p for p in proposals}
        self.assertEqual(set(found), {(("Box.Face1",), ("Box.Face2",)), (("Box.Face3",), ("Box.Face4",))})
        p = found[(("Box.Face1",), ("Box.Face2",))]
        self.assertEqual(p["kind"], "cyclic")
        self.assertEqual(p["transform"], {"type": "translational", "separationVector": [10.0, 0.0, 0.0]})
        self.assertEqual(p["check"]["status"], "passed")
        self.assertTrue(p["id"].startswith("prop_"))
        self.assertEqual([q["id"] for q in find_pairs(_box())], [q["id"] for q in proposals])  # stable

    def test_rotational_periodic_with_sector_count(self):
        (p,) = find_pairs(_sector())
        self.assertEqual(p["kind"], "cyclic")
        self.assertEqual(p["transform"]["type"], "rotational")
        self.assertAlmostEqual(p["transform"]["rotationAngleDegrees"], 30.0)
        self.assertEqual(p["sectorCount"], 12)
        self.assertEqual(p["warnings"], [])

    def test_axis_limits_rotations(self):
        self.assertEqual(find_pairs(_sector(), axis=((0, 0, 0), (1, 0, 0))), [])
        self.assertEqual(len(find_pairs(_sector(), axis=((0, 0, 0), (0, 0, 1)))), 1)

    def test_angle_not_whole_is_warned_not_blocked(self):
        (p,) = find_pairs(_sector(angle=math.radians(25.0)))
        self.assertIsNone(p["sectorCount"])
        self.assertIn("not a whole number", p["warnings"][0])

    def test_face_sets(self):
        faces = [Candidate("B.Face1", "B", sig(50, (0, 5, 0), (-1, 0, 0))),
                 Candidate("B.Face2", "B", sig(50, (0, 15, 0), (-1, 0, 0))),
                 Candidate("B.Face3", "B", sig(50, (10, 5, 0), (1, 0, 0))),
                 Candidate("B.Face4", "B", sig(50, (10, 15, 0), (1, 0, 0)))]
        proposals = [p for p in find_pairs(faces) if p["transform"]["type"] == "translational"
                     and p["transform"]["separationVector"] == [10.0, 0.0, 0.0]]
        self.assertEqual(len(proposals), 1)
        self.assertEqual(proposals[0]["sideA"], ["B.Face1", "B.Face2"])
        self.assertEqual(proposals[0]["sideB"], ["B.Face3", "B.Face4"])

    def test_coincident_fluid_solid_is_mapped_and_fluid_fluid_region_interface(self):
        faces = [Candidate("Air.Face1", "Air", sig(4, (0, 0, 1), (0, 0, 1), body="Air")),
                 Candidate("Plate.Face2", "Plate", sig(4, (0, 0, 1), (0, 0, -1), body="Plate"))]
        (p,) = find_pairs(faces, body_types={"Plate": "solid"})
        self.assertEqual((p["kind"], p["transform"]), ("mapped", {"type": "coincident"}))
        (p,) = find_pairs(faces)
        self.assertEqual(p["kind"], "regionInterface")

    def test_no_match_proposes_nothing(self):
        faces = [Candidate("A.Face1", "A", sig(10, (0, 0, 0), (0, 0, 1))),
                 Candidate("A.Face2", "A", sig(37, (5, 0, 0), (1, 0, 0)))]
        self.assertEqual(find_pairs(faces), [])

    def test_near_miss_beyond_tolerance_is_refused(self):
        gap = [Candidate("F.Face1", "F", sig(4, (0, 0, 1), (0, 0, 1))),
               Candidate("W.Face2", "W", sig(4, (0, 0, 1.01), (0, 0, -1)))]
        self.assertEqual(find_pairs(gap), [])  # facing each other across a gap: not periodic, not coincident
        skew = _box()
        skew[1] = Candidate("Box.Face2", "Box", sig(100 * 1.02, (10, 10, 2.5), (1, 0, 0)))  # area 2 % off
        self.assertNotIn(["Box.Face1"], [p["sideA"] for p in find_pairs(skew)])

    def test_a_face_is_in_one_proposal(self):
        refs = [r for p in find_pairs(_box()) for r in p["sideA"] + p["sideB"]]
        self.assertEqual(len(refs), len(set(refs)))


def _face(ref, kind, area, centroid, normal=None, radius=None, body="B"):
    return FaceInfo(reference=ref, surface_type=kind, area=area, centroid=centroid, normal=normal, radius=radius,
                    axis=None, is_internal=False, object_name=body)


class Select(unittest.TestCase):
    def setUp(self):
        self.faces = [_face("Face1", "Plane", 100.0, (0, 10, 2.5), (-1, 0, 0)),
                      _face("Face2", "Plane", 100.0, (10, 10, 2.5), (1, 0, 0)),
                      _face("Face3", "Plane", 100.0, (5, 0, 2.5), (0, -1, 0)),
                      _face("Face4", "Cylinder", 31.4, (0, 0, 0), None, 1.0),
                      _face("Face5", "Cylinder", 31.4, (9, 0, 0), None, 1.0),
                      _face("Face6", "Cylinder", 31.4, (20, 0, 0), None, 1.5)]

    def test_translation(self):
        t = {"type": "translational", "separationVector": [10, 0, 0]}
        self.assertEqual(expand(self.faces[0], self.faces, SelectionIntent.TRANSFORM_MATCH, t), ["Face1", "Face2"])
        t = {"type": "translational", "separationVector": [9, 0, 0]}
        self.assertEqual(expand(self.faces[0], self.faces, SelectionIntent.TRANSFORM_MATCH, t), ["Face1"])

    def test_rotation(self):
        a = A30
        faces = [_face("Face1", "Plane", 1.0, (1.5, 0, 0.5), (0, -1, 0)),
                 _face("Face2", "Plane", 1.0, (1.5 * math.cos(a), 1.5 * math.sin(a), 0.5), (-math.sin(a), math.cos(a), 0)),
                 _face("Face3", "Plane", 1.0, (0, 1.5, 0.5), (-1, 0, 0))]
        t = {"type": "rotational", "rotationCentre": [0, 0, 0], "rotationAxis": [0, 0, 1], "rotationAngleDegrees": 30}
        self.assertEqual(expand(faces[0], faces, SelectionIntent.TRANSFORM_MATCH, t), ["Face1", "Face2"])

    def test_inferred(self):
        self.assertEqual(expand(self.faces[0], self.faces, SelectionIntent.TRANSFORM_MATCH), ["Face1", "Face2"])
        self.assertEqual(expand(self.faces[0], self.faces, SelectionIntent.TRANSFORM_MATCH, "infer"),
                         ["Face1", "Face2"])

    def test_inferred_transform_is_named(self):  # M7 D-B033-3: Find Partner names the transform
        from foamcad.direct.selection import match_transform
        t = match_transform(self.faces[0], self.faces[1])
        self.assertEqual(t["type"], "translational")
        self.assertEqual([round(v, 6) for v in t["separationVector"]], [10, 0, 0])
        self.assertIsNone(match_transform(self.faces[0], self.faces[2]))

    def test_same_type_and_size(self):
        self.assertEqual(expand(self.faces[3], self.faces, SelectionIntent.SAME_TYPE_AND_SIZE), ["Face4", "Face5"])
        self.assertEqual(expand(self.faces[0], self.faces, SelectionIntent.SAME_TYPE_AND_SIZE),
                         ["Face1", "Face2", "Face3"])


if __name__ == "__main__":
    unittest.main()
