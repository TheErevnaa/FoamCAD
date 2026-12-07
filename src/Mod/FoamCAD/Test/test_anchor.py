# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for signature-anchored targets (12.13 rungs 5-6, 12.15).

The policy under test is 12.15's: a similarity score is not sufficient;
acceptance requires a *unique* match. 20.4 sets the tie-break -- an incorrect
automatic mapping is more dangerous than asking -- so every ambiguous case here
must raise, not choose.

Runs without FoamCAD: `resolve` needs only `.Faces`, so a stub shape is enough
to exercise the whole policy.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.direct.anchor import (  # noqa: E402
    AnchorError,
    FaceSignature,
    resolve,
    resolve_all,
)


# Real named classes: FaceSignature.of reads type(surface).__name__, so the
# stub surfaces must genuinely be named Plane and Cylinder. An earlier version
# tried to fake this with a __class__ property and silently reported the wrong
# type.
class Plane:
    pass


class Cylinder:
    def __init__(self, radius):
        self.Radius = radius


class _Point:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class _Face:
    """The minimum `FaceSignature.of` reads."""

    def __init__(self, area, centre, surface):
        self.Area = area
        self.CenterOfMass = _Point(*centre)
        self.Surface = surface


class _Shape:
    def __init__(self, faces):
        self.Faces = faces


def plane(area, centre):
    return _Face(area, centre, Plane())


def cylinder(area, centre, radius):
    return _Face(area, centre, Cylinder(radius))


class TestSignature(unittest.TestCase):
    def test_round_trip(self):
        sig = FaceSignature("Plane", 123.456789, (1.0, -2.5, 3.0), None)
        self.assertEqual(FaceSignature.decode(sig.encode()), sig)

    def test_round_trip_with_radius(self):
        sig = FaceSignature("Cylinder", 50.0, (0.0, 0.0, 0.0), 5.25)
        self.assertEqual(FaceSignature.decode(sig.encode()), sig)

    def test_malformed_raises(self):
        for bad in ("", "Plane|1", "a|b|c|d|e|f|g"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    FaceSignature.decode(bad)

    def test_different_faces_differ(self):
        a = FaceSignature("Plane", 100.0, (0, 0, 0), None)
        b = FaceSignature("Plane", 100.0, (0, 0, 10.0), None)
        self.assertNotEqual(a, b)


class TestResolveByIndex(unittest.TestCase):
    """Rung 5: exact equivalence. Nothing moved, nothing to decide."""

    def test_unchanged_index_and_signature(self):
        shape = _Shape([plane(100.0, (0, 0, 0)), plane(200.0, (0, 0, 10))])
        sig = FaceSignature.of(shape.Faces[1])

        result = resolve(shape, "Face2", sig)
        self.assertEqual(result.index, 2)
        self.assertEqual(result.method, "index")
        self.assertFalse(result.moved)


class TestRelinkBySignature(unittest.TestCase):
    """Rung 6: the index moved, but the face is still there."""

    def test_renumbered_face_is_relinked(self):
        """An upstream edit inserted a face; ours shifted from 1 to 2."""
        original = _Shape([plane(100.0, (0, 0, 0))])
        sig = FaceSignature.of(original.Faces[0])

        renumbered = _Shape([plane(999.0, (5, 5, 5)), plane(100.0, (0, 0, 0))])
        result = resolve(renumbered, "Face1", sig)

        self.assertEqual(result.index, 2)
        self.assertEqual(result.reference, "Face2")
        self.assertEqual(result.method, "signature")
        self.assertTrue(result.moved)
        self.assertEqual(result.relinked_from, "Face1")

    def test_index_out_of_range_still_relinks(self):
        """The shape shrank, so the stored index no longer exists at all."""
        shape = _Shape([plane(100.0, (0, 0, 0))])
        sig = FaceSignature("Plane", 100.0, (0.0, 0.0, 0.0), None)
        result = resolve(shape, "Face7", sig)
        self.assertEqual(result.index, 1)
        self.assertTrue(result.moved)


class TestAmbiguityFails(unittest.TestCase):
    """12.15: acceptance requires a unique match. 20.4: never guess."""

    def test_two_identical_faces_raise_when_a_search_is_forced(self):
        """A symmetric part has genuinely identical faces.

        Ambiguity only arises when the stored index no longer matches and a
        search is required: here Face1 is something else, and two later faces
        both match. Picking either would be a coin flip, and a wrong relink
        silently edits the wrong face.
        """
        shape = _Shape(
            [
                plane(999.0, (9, 9, 9)),
                plane(100.0, (0, 0, 0)),
                plane(100.0, (0, 0, 0)),
            ]
        )
        sig = FaceSignature("Plane", 100.0, (0.0, 0.0, 0.0), None)

        with self.assertRaises(AnchorError) as ctx:
            resolve(shape, "Face1", sig)
        message = str(ctx.exception)
        self.assertIn("ambiguous", message)
        self.assertIn("2 faces match", message)
        self.assertIn("12.15", message)

    def test_a_matching_index_wins_without_searching(self):
        """Rung 5 beats rung 6: if the stored index still points at a matching
        face, nothing moved. Searching then -- and finding duplicates elsewhere
        -- would manufacture an ambiguity that does not exist.
        """
        shape = _Shape([plane(100.0, (0, 0, 0)), plane(100.0, (0, 0, 0))])
        sig = FaceSignature("Plane", 100.0, (0.0, 0.0, 0.0), None)

        result = resolve(shape, "Face1", sig)
        self.assertEqual(result.index, 1)
        self.assertEqual(result.method, "index")
        self.assertFalse(result.moved)

    def test_no_match_raises_with_the_reason(self):
        """The face was changed or removed, so the edit's meaning is unknown."""
        shape = _Shape([plane(999.0, (9, 9, 9))])
        sig = FaceSignature("Plane", 100.0, (0.0, 0.0, 0.0), None)

        with self.assertRaises(AnchorError) as ctx:
            resolve(shape, "Face1", sig)
        message = str(ctx.exception)
        self.assertIn("cannot be relinked", message)
        self.assertIn("changed or removed", message)
        # The user is told what the mechanism cannot do, not left guessing.
        self.assertIn("renumbering is survived", message)

    def test_a_changed_face_does_not_match_itself(self):
        """If the face grew, it is not the same face for our purposes.

        Matching it would reapply an edit authored against different geometry,
        which is a guess about intent, not a relink.
        """
        shape = _Shape([plane(150.0, (0, 0, 0))])
        sig = FaceSignature("Plane", 100.0, (0.0, 0.0, 0.0), None)
        with self.assertRaises(AnchorError):
            resolve(shape, "Face1", sig)


class TestBackwardCompatibility(unittest.TestCase):
    """Edits authored before anchoring must still load."""

    def test_no_signature_falls_back_to_index(self):
        shape = _Shape([plane(100.0, (0, 0, 0)), plane(200.0, (0, 0, 10))])
        result = resolve(shape, "Face2", None)
        self.assertEqual(result.index, 2)
        self.assertEqual(result.method, "index")

    def test_no_signature_and_bad_index_raises_clearly(self):
        shape = _Shape([plane(100.0, (0, 0, 0))])
        with self.assertRaises(AnchorError) as ctx:
            resolve(shape, "Face9", None)
        self.assertIn("predates signature anchoring", str(ctx.exception))


class TestResolveAll(unittest.TestCase):
    def test_mixed_targets(self):
        shape = _Shape([plane(999.0, (9, 9, 9)), plane(100.0, (0, 0, 0))])
        sig = FaceSignature("Plane", 100.0, (0.0, 0.0, 0.0), None)

        results = resolve_all(shape, ["Face1"], [sig.encode()])
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].index, 2)

    def test_shorter_signature_list_is_tolerated(self):
        """Older edits stored fewer signatures than targets."""
        shape = _Shape([plane(100.0, (0, 0, 0)), plane(200.0, (0, 0, 10))])
        results = resolve_all(shape, ["Face1", "Face2"], [])
        self.assertEqual([r.index for r in results], [1, 2])

    def test_malformed_signature_raises(self):
        shape = _Shape([plane(100.0, (0, 0, 0))])
        with self.assertRaises(AnchorError):
            resolve_all(shape, ["Face1"], ["garbage"])


class _OrientedFace(_Face):
    """A face that also answers `normalAt`, like a real Part.Face."""

    ParameterRange = (0.0, 1.0, 0.0, 1.0)

    def __init__(self, area, centre, normal):
        super().__init__(area, centre, Plane())
        self._normal = _Point(*normal)

    def normalAt(self, u, v):  # noqa: N802 - FoamCAD API name
        return self._normal


class TestTwinsFacingOppositeWays(unittest.TestCase):
    """ISSUE-26: coincident twins (the joint of a multi-solid compound) share
    type, area and centroid but face opposite ways; the stored normal picks
    the right one, and a tie the normal cannot break still raises."""

    def _shape(self):
        return _Shape([
            plane(999.0, (9, 9, 9)),
            _OrientedFace(100.0, (10, 5, 5), (1, 0, 0)),
            _OrientedFace(100.0, (10, 5, 5), (-1, 0, 0)),
        ])

    def test_the_normal_is_recorded_and_round_trips(self):
        sig = FaceSignature.of(self._shape().Faces[2])
        self.assertEqual(sig.normal, (-1, 0, 0))
        self.assertEqual(sig.encode().count("|"), 6)
        back = FaceSignature.decode(sig.encode())
        self.assertEqual(back.normal, (-1.0, 0.0, 0.0))

    def test_old_six_field_records_still_decode(self):
        sig = FaceSignature.decode("Plane|100.000000|10.000000|5.000000|5.000000|-")
        self.assertIsNone(sig.normal)

    def test_each_twin_relinks_to_its_own_side(self):
        shape = self._shape()
        for index in (2, 3):
            sig = FaceSignature.decode(FaceSignature.of(shape.Faces[index - 1]).encode())
            with self.subTest(index=index):
                # Face1 no longer matches, so rung 6 must search.
                result = resolve(shape, "Face1", sig)
                self.assertEqual(result.index, index)
                self.assertEqual(result.method, "signature")

    def test_twins_facing_the_same_way_still_raise(self):
        shape = _Shape([
            plane(999.0, (9, 9, 9)),
            _OrientedFace(100.0, (10, 5, 5), (1, 0, 0)),
            _OrientedFace(100.0, (10, 5, 5), (1, 0, 0)),
        ])
        sig = FaceSignature.of(shape.Faces[1])
        with self.assertRaises(AnchorError) as ctx:
            resolve(shape, "Face1", sig)
        self.assertIn("ambiguous", str(ctx.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
