# SPDX-License-Identifier: LGPL-2.1-or-later
"""A zone split whose half is a Compound of solids commits, plain CPython with stand-in shapes.

r46 (ERE-3 full run_checks): CFD.ROTATING_REGION / CFD.POROUS_REGION hit an internal error whenever a half was a
Compound -- a porous slab or full-radius filter that cuts the fluid in two (cfd_corpus filter_full_radius,
porous_slab_thick, fc6 [7]), a fluid of two disjoint solids (cfd_split_integrity), a zone body of two solids
(cfd_share_topology ISSUE-26). The F4 inside point and the rotating zone's origin read `shape.CenterOfMass`, which
a Compound does not have.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foamcad.cad import volume as volume_mod  # noqa: E402
from foamcad.cfd import handlers as cfd  # noqa: E402


class Vec:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __mul__(self, k):
        return Vec(self.x * k, self.y * k, self.z * k)

    def __add__(self, other):
        return Vec(self.x + other.x, self.y + other.y, self.z + other.z)

    def tuple(self):
        return (self.x, self.y, self.z)


def _box(lo, hi):
    return SimpleNamespace(XMin=lo[0], YMin=lo[1], ZMin=lo[2], XMax=hi[0], YMax=hi[1], ZMax=hi[2],
                           DiagonalLength=sum((b - a) ** 2 for a, b in zip(lo, hi)) ** 0.5,
                           Center=Vec(*((a + b) / 2 for a, b in zip(lo, hi))))


def _solid(lo, hi):
    volume = (hi[0] - lo[0]) * (hi[1] - lo[1]) * (hi[2] - lo[2])
    return SimpleNamespace(ShapeType="Solid", Volume=volume, BoundBox=_box(lo, hi), Faces=["f"],
                           CenterOfMass=Vec(*((a + b) / 2 for a, b in zip(lo, hi))))


class NoCentre:
    """A Compound: reading its CenterOfMass is the r46 failure."""

    ShapeType = "Compound"

    def __init__(self, *solids):
        self.Solids = list(solids)
        self.Volume = sum(s.Volume for s in solids)
        self.Faces = ["f"] * len(solids)
        self.BoundBox = _box((0, 0, 0), (10, 10, 200))

    @property
    def CenterOfMass(self):
        raise AttributeError("'Part.Compound' object has no attribute 'CenterOfMass'")


# a pipe cut by a full-radius porous slab at z = 10..40: the free fluid is z = 0..10 and z = 40..200
LOWER, UPPER = _solid((0, 0, 0), (10, 10, 10)), _solid((0, 0, 40), (10, 10, 200))


class CompoundCentre(unittest.TestCase):
    def test_volume_weighted_over_the_solids(self):
        c = volume_mod.centre_of_mass(NoCentre(LOWER, UPPER)).tuple()
        expected_z = (1000 * 5 + 16000 * 120) / 17000
        self.assertAlmostEqual(c[0], 5.0)
        self.assertAlmostEqual(c[2], expected_z)

    def test_a_solid_keeps_its_own(self):
        self.assertIs(volume_mod.centre_of_mass(UPPER), UPPER.CenterOfMass)


class InsidePointOfACompoundHalf(unittest.TestCase):
    def test_sought_in_the_largest_solid(self):
        seen = []

        def contains(shape, point, tol, on_surface):
            seen.append(shape)
            box = shape.BoundBox
            return box.XMin < point.x < box.XMax and box.ZMin < point.z < box.ZMax

        part = SimpleNamespace(Compound=lambda faces: SimpleNamespace(
            distToShape=lambda vertex: (1.0, None, None)), Vertex=lambda p: p)
        with mock.patch.object(cfd, "_part", return_value=part), \
                mock.patch.object(cfd, "_foamcad", return_value=SimpleNamespace(Vector=Vec)), \
                mock.patch.object(cfd, "contains", side_effect=contains):
            found = cfd.volume_inside_point(NoCentre(LOWER, UPPER))
        self.assertIsNotNone(found)
        self.assertEqual(found[0], (5.0, 5.0, 120.0))
        self.assertTrue(seen and all(s is UPPER for s in seen))


class RotatingZoneOriginOfACompound(unittest.TestCase):
    def test_origin_from_the_solids(self):
        ctx = SimpleNamespace(command=SimpleNamespace(params={"zone": "cylinder", "axis": (0, 0, 1)}))
        origin, axis = cfd._zone_axis(ctx, NoCentre(LOWER, UPPER))
        self.assertEqual(axis, (0.0, 0.0, 1.0))
        self.assertAlmostEqual(origin[2], (1000 * 5 + 16000 * 120) / 17000, places=6)
        self.assertEqual(origin[:2], (0.0, 0.0))


class EnclosureSeeThrough(unittest.TestCase):
    """M7 D-B029-9: a new enclosure was opaque and hid the model and any cavity cut in it."""

    class _Obj:
        def __init__(self, view):
            self.ViewObject = view

        def addProperty(self, kind, name, *_):  # noqa: N802 - document object API
            setattr(self, name, None)

    def test_a_new_enclosure_is_stored_see_through_in_its_own_colour(self):
        from foamcad.cad import assembly_operations as ops  # noqa: PLC0415
        obj = self._Obj(SimpleNamespace(ShapeColor=(0.8, 0.8, 0.8, 0.0)))
        with mock.patch.object(ops, "apply_appearance") as shown:
            cfd._see_through(obj)
        self.assertEqual(getattr(obj, ops.TRANSPARENCY_PROPERTY), cfd.ENCLOSURE_TRANSPARENCY)
        self.assertEqual(tuple(getattr(obj, ops.COLOR_PROPERTY)), (0.8, 0.8, 0.8))
        shown.assert_called_once_with([obj], force=True)

    def test_without_a_view_the_values_are_stored_for_the_merge_to_show(self):
        from foamcad.cad import assembly_operations as ops  # noqa: PLC0415
        obj = self._Obj(None)
        with mock.patch.object(ops, "_default_shape_color", return_value=(0.5, 0.5, 0.5)):
            cfd._see_through(obj)
        self.assertEqual(getattr(obj, ops.TRANSPARENCY_PROPERTY), cfd.ENCLOSURE_TRANSPARENCY)
        self.assertEqual(tuple(getattr(obj, ops.COLOR_PROPERTY)), (0.5, 0.5, 0.5))


class ShareTopologyRefusal(unittest.TestCase):
    def test_names_and_a_rounded_tolerance(self):
        """M7 D-B030-9: "No two of ['A', 'B'] touch within 0.00011000113635776677 mm"."""
        text = cfd._no_shared_topology("PREP.SHARE_TOPOLOGY", ["Block", "Block001"], 0.00011000113635776677)
        self.assertIn("no two of Block, Block001 touch within 0.00011 mm", text)
        self.assertNotIn("[", text)



if __name__ == "__main__":
    unittest.main()
