# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamMesh hand-off lane A, F5: the match checks, pass and fail for each kind, the every-pair rules,
the stored result and the stale state. Plain CPython, on geometric signatures."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fmh_support import sig  # noqa: E402 - also puts the module root on sys.path

from foamcad.semantic import RegionTable
from foamcad.semantic import pair_checks as pc
from foamcad.semantic.ids import new_interface_id, new_revision_id, new_surface_region_id, new_volume_region_id
from foamcad.semantic.names import NameTriple
from foamcad.semantic.region import (
    InterfacePair,
    PublishIntent,
    SemanticRegion,
    SemanticRole,
    SurfaceType,
    TopologicalEntityRef,
)

CYL = SurfaceType.CYLINDER
A30 = math.radians(30.0)


def _sector_sides(angle=A30, area_b=1.0):
    a = [sig(1.0, (1.5, 0.0, 0.5), (0.0, -1.0, 0.0))]
    b = [sig(area_b, (1.5 * math.cos(angle), 1.5 * math.sin(angle), 0.5), (-math.sin(angle), math.cos(angle), 0.0))]
    return a, b


class Cyclic(unittest.TestCase):
    def test_translation_passes_and_transform_is_found(self):
        a = [sig(100, (0, 10, 2.5), (-1, 0, 0)), sig(50, (0, 25, 2.5), (-1, 0, 0))]
        b = [sig(100, (10, 10, 2.5), (1, 0, 0)), sig(50, (10, 25, 2.5), (1, 0, 0))]
        check, transform = pc.check_pair("cyclic", a, b)
        self.assertEqual(check["status"], "passed", check["reason"])
        self.assertEqual(transform, {"type": "translational", "separationVector": [10.0, 0.0, 0.0]})
        self.assertEqual(check["method"], "faceByFace")

    def test_rotation_passes_with_given_transform(self):
        a, b = _sector_sides()
        t = {"type": "rotational", "rotationCentre": [0, 0, 0], "rotationAxis": [0, 0, 1], "rotationAngleDegrees": 30}
        check, _ = pc.check_pair("periodic", a, b, transform=t)  # legacy kind read as cyclic
        self.assertEqual(check["status"], "passed", check["reason"])
        self.assertEqual(check["kind"], "cyclic")

    def test_face_count_mismatch_fails(self):
        a = [sig(50, (0, 5, 0), (-1, 0, 0)), sig(50, (0, 15, 0), (-1, 0, 0))]
        b = [sig(100, (10, 10, 0), (1, 0, 0))]
        check, _ = pc.check_pair("cyclic", a, b)
        self.assertEqual(check["status"], "failed")
        self.assertIn("face for face", check["reason"])

    def test_wrong_transform_fails(self):
        a, b = _sector_sides()
        t = {"type": "rotational", "rotationCentre": [0, 0, 0], "rotationAxis": [0, 0, 1], "rotationAngleDegrees": 31}
        check, _ = pc.check_pair("cyclic", a, b, transform=t)
        self.assertEqual(check["status"], "failed")


class NonConformal(unittest.TestCase):
    def test_different_face_split_passes_on_outline_and_area(self):
        a = [sig(50, (0, 5, 0), (-1, 0, 0)), sig(50, (0, 15, 0), (-1, 0, 0))]
        b = [sig(100, (10, 10, 0), (1, 0, 0))]
        check, transform = pc.check_pair("cyclicNonConformal", a, b)
        self.assertEqual(check["status"], "passed", check["reason"])
        self.assertEqual(transform["type"], "translational")

    def test_area_mismatch_fails(self):
        a = [sig(50, (0, 5, 0), (-1, 0, 0))]
        b = [sig(100, (10, 10, 0), (1, 0, 0))]
        check, _ = pc.check_pair("cyclicNonConformal", a, b,
                                 transform={"type": "translational", "separationVector": [10, 5, 0]})
        self.assertEqual(check["status"], "failed")
        self.assertIn("areas", check["reason"])

    def test_offset_beyond_tolerance_fails(self):
        a = [sig(100, (0, 10, 0), (-1, 0, 0))]
        b = [sig(100, (10, 10, 0), (1, 0, 0))]
        check, _ = pc.check_pair("cyclicNonConformal", a, b,
                                 transform={"type": "translational", "separationVector": [10, 1, 0]})
        self.assertEqual(check["status"], "failed")


class Sliding(unittest.TestCase):
    def _sides(self, radius_b=5.0):
        a = [sig(100, (0, 0, 5), None, CYL, radius=5.0), sig(78.5, (0, 0, 10), (0, 0, 1))]
        b = [sig(100, (0, 0, 5), None, CYL, radius=radius_b), sig(78.5, (0, 0, 10), (0, 0, -1))]
        return a, b

    def test_coaxial_revolution_passes(self):
        check, transform = pc.check_pair("slidingInterface", *self._sides(), zone_axis=(0, 0, 1))
        self.assertEqual(check["status"], "passed", check["reason"])
        self.assertEqual(transform, {"type": "coincident"})

    def test_no_axis_fails(self):
        check, _ = pc.check_pair("slidingInterface", *self._sides())
        self.assertIn("no axis", check["reason"])

    def test_plane_not_square_to_axis_fails(self):
        check, _ = pc.check_pair("slidingInterface", *self._sides(), zone_axis=(1, 0, 0))
        self.assertEqual(check["status"], "failed")

    def test_radius_mismatch_fails(self):
        check, _ = pc.check_pair("slidingInterface", *self._sides(radius_b=5.5), zone_axis=(0, 0, 1))
        self.assertIn("radius", check["reason"])

    def test_non_coincident_transform_refused(self):
        check, _ = pc.check_pair("slidingInterface", *self._sides(), zone_axis=(0, 0, 1),
                                 transform={"type": "translational", "separationVector": [1, 0, 0]})
        self.assertEqual(check["status"], "failed")


class Coincident(unittest.TestCase):
    def test_mapped_between_bodies_passes(self):
        a = [sig(4, (0, 0, 1), (0, 0, 1), body="Air")]
        b = [sig(4, (0, 0, 1), (0, 0, -1), body="Plate")]
        for kind in ("mapped", "regionInterface", "coupled", "interface"):
            check, _ = pc.check_pair(kind, a, b)
            self.assertEqual(check["status"], "passed", (kind, check["reason"]))

    def test_apart_fails(self):
        check, _ = pc.check_pair("mapped", [sig(4, (0, 0, 1), (0, 0, 1))], [sig(4, (0, 0, 2), (0, 0, -1))])
        self.assertIn("overlap", check["reason"])

    def test_same_body_fails(self):
        check, _ = pc.check_pair("regionInterface", [sig(4, (0, 0, 1), (0, 0, 1), body="Air")],
                                 [sig(4, (0, 0, 1), (0, 0, -1), body="Air")])
        self.assertEqual(check["status"], "failed")
        self.assertIn("Air", check["reason"])

    def test_no_signature_fails_without_raising(self):
        check, _ = pc.check_pair("mapped", [], [sig(4, (0, 0, 1))])
        self.assertIn("no geometric signature", check["reason"])


class TableRules(unittest.TestCase):
    def setUp(self):
        self.table, self.rev = RegionTable(), new_revision_id()

    def surface(self, name, faces, sigs):
        region = SemanticRegion(sem_id=new_surface_region_id(), names=NameTriple.from_display(name),
                                role=SemanticRole.PERIODIC_SIDE, intent=PublishIntent.PUBLISH_AS_SURFACE)
        self.table.add_region(region)
        m = self.table.membership(region.sem_id, self.rev)
        for face, s in zip(faces, sigs):
            m.add(TopologicalEntityRef("Box", face), s)
        return region

    def pair(self, a, b, kind="cyclic", **kw):
        region = SemanticRegion(sem_id=new_interface_id(), names=NameTriple.from_display(f"{a.display_name} pair"),
                                role=SemanticRole.PERIODIC_SIDE, intent=PublishIntent.PUBLISH_AS_INTERFACE)
        region.pair = InterfacePair(side_a=a.sem_id, side_b=b.sem_id, kind=kind, **kw)
        self.table.add_region(region)
        return region

    def test_stored_check_and_stale_after_change(self):
        a = self.surface("L", ["Face1"], [sig(100, (0, 10, 2.5), (-1, 0, 0))])
        b = self.surface("R", ["Face2"], [sig(100, (10, 10, 2.5), (1, 0, 0))])
        p = self.pair(a, b)
        check = pc.refresh_check(self.table, p, self.rev)
        self.assertEqual(check["status"], "passed", check["reason"])
        self.assertEqual(p.pair.check["revision"], str(self.rev))
        self.assertEqual(p.pair.transform["type"], "translational")
        self.assertEqual(pc.check_status(self.table, p, self.rev), "passed")
        m = self.table.membership(b.sem_id, self.rev)
        m.add(TopologicalEntityRef("Box", "Face9"), sig(5, (10, 30, 0), (1, 0, 0)))
        self.assertEqual(pc.check_status(self.table, p, self.rev), "stale")

    def test_rotational_pair_records_sector_count(self):
        sa, sb = _sector_sides()
        a, b = self.surface("A", ["Face1"], sa), self.surface("B", ["Face2"], sb)
        p = self.pair(a, b)
        pc.refresh_check(self.table, p, self.rev)
        self.assertEqual(p.pair.sector_count, 12)

    def test_every_whole_sector_is_found(self):
        """BUG-4817: the Interface panel has no Sector count because none is needed: 2 to 60 sectors, either way round."""
        for n in range(2, 61):
            for turn in (1, -1):
                sa, sb = _sector_sides(2.0 * math.pi / n)
                a, b = (sa, sb) if turn == 1 else (sb, sa)
                self.assertEqual(pc.sector_count(pc.infer_transform(a, b)), n)

    def test_side_in_two_pairs_fails(self):
        a = self.surface("L", ["Face1"], [sig(100, (0, 10, 2.5), (-1, 0, 0))])
        b = self.surface("R", ["Face2"], [sig(100, (10, 10, 2.5), (1, 0, 0))])
        c = self.surface("C", ["Face3"], [sig(100, (20, 10, 2.5), (1, 0, 0))])
        p1, p2 = self.pair(a, b), self.pair(a, c)
        failures = pc.pair_rule_failures(self.table, self.rev)
        self.assertIn(p1.sem_id, failures)
        self.assertIn(p2.sem_id, failures)
        check = pc.refresh_check(self.table, p1, self.rev)
        self.assertEqual(check["status"], "failed")
        self.assertIn("more than one pair", check["reason"])

    def test_sliding_without_zone_fails(self):
        a = self.surface("I", ["Face1"], [sig(100, (0, 0, 5), None, CYL, radius=5.0)])
        b = self.surface("O", ["Face2"], [sig(100, (0, 0, 5), None, CYL, radius=5.0)])
        p = self.pair(a, b, kind="slidingInterface")
        self.assertIn("zone", " ".join(pc.pair_rule_failures(self.table, self.rev)[p.sem_id]))

    def test_sliding_with_zone_axis_passes(self):
        zone = SemanticRegion(sem_id=new_volume_region_id(), names=NameTriple.from_display("Rotor"),
                              role=SemanticRole.ROTATING_VOLUME, intent=PublishIntent.FLUID_VOLUME, axis=(0, 0, 1))
        self.table.add_region(zone)
        a = self.surface("I", ["Face1"], [sig(100, (0, 0, 5), None, CYL, radius=5.0, body="Rotor")])
        b = self.surface("O", ["Face2"], [sig(100, (0, 0, 5), None, CYL, radius=5.0, body="Stator")])
        p = self.pair(a, b, kind="slidingInterface", zone=zone.sem_id, transform={"type": "coincident"})
        check = pc.refresh_check(self.table, p, self.rev)
        self.assertEqual(check["status"], "passed", check["reason"])


class Transforms(unittest.TestCase):
    def test_normalise_and_invert(self):
        t = pc.normalise_transform({"type": "rotational", "rotationCentre": [0, 0, 0], "rotationAxis": [0, 0, 2],
                                    "rotationAngleDegrees": 45})
        self.assertEqual(t["rotationAxis"], [0.0, 0.0, 1.0])
        self.assertEqual(pc.invert(t)["rotationAngleDegrees"], -45.0)
        self.assertEqual(pc.invert({"type": "translational", "separationVector": [1, 2, 3]})["separationVector"],
                         [-1.0, -2.0, -3.0])

    def test_malformed_refused(self):
        for raw in ({"type": "spiral"}, {"type": "translational", "separationVector": [1, 2]},
                    {"type": "rotational", "rotationCentre": [0, 0, 0], "rotationAxis": [0, 0, 0],
                     "rotationAngleDegrees": 1}, "coincident"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                pc.normalise_transform(raw)


if __name__ == "__main__":
    unittest.main()
