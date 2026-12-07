# SPDX-License-Identifier: LGPL-2.1-or-later
"""IB-08: a periodic pair must be one rigid transform apart, face by face."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.semantic import (  # noqa: E402
    GeometricSignature,
    NameTriple,
    PublishIntent,
    RegionTable,
    SemanticRegion,
    SemanticRole,
    SurfaceType,
    TopologicalEntityRef,
)
from foamcad.semantic.region import InterfacePair  # noqa: E402
from foamcad.semantic.ids import (  # noqa: E402
    new_interface_id,
    new_revision_id,
    new_surface_region_id,
)
from foamcad.semantic.validate import (  # noqa: E402
    check_pairs_geometrically_plausible,
    periodic_transform,
)


def plane(area, centroid, normal):
    return GeometricSignature(SurfaceType.PLANE, area, tuple(centroid), tuple(normal))


def rotate_z(p, degrees):
    a = math.radians(degrees)
    return (p[0] * math.cos(a) - p[1] * math.sin(a), p[0] * math.sin(a) + p[1] * math.cos(a), p[2])


# Side A: two faces of a split periodic plane x = 0.
SIDE_A = [plane(60.0, (0, 3, 5), (-1, 0, 0)), plane(40.0, (0, 8, 5), (-1, 0, 0))]


class PeriodicTransformTest(unittest.TestCase):
    def test_translation_found_and_reported(self):
        side_b = [plane(60.0, (25, 3, 5), (1, 0, 0)), plane(40.0, (25, 8, 5), (1, 0, 0))]
        t = periodic_transform(SIDE_A, side_b)
        self.assertEqual(t["type"], "translation")
        self.assertEqual(t["vector"], [25.0, 0.0, 0.0])
        self.assertLess(t["max_deviation"], 1e-9)

    def test_rotation_found_and_reported(self):
        # A 30-degree sector about Z: side A in the plane y = 0 (x > 0), side B
        # that plane turned 30 degrees. Outward normals point out of the sector.
        side_a = [plane(50.0, (10, 0, 5), (0, -1, 0)), plane(50.0, (20, 0, 5), (0, -1, 0))]
        n_b = rotate_z((0, 1, 0), 30)
        side_b = [plane(50.0, rotate_z((10, 0, 5), 30), n_b), plane(50.0, rotate_z((20, 0, 5), 30), n_b)]
        t = periodic_transform(side_a, side_b)
        self.assertIsNotNone(t)
        self.assertEqual(t["type"], "rotation")
        self.assertAlmostEqual(abs(t["angle_deg"]), 30.0, places=6)
        self.assertAlmostEqual(abs(t["axis_direction"][2]), 1.0, places=9)
        self.assertAlmostEqual(t["axis_point"][0], 0.0, places=6)
        self.assertAlmostEqual(t["axis_point"][1], 0.0, places=6)

    def test_half_turn_sector_found(self):
        # A 180-degree sector (half annulus) about Z: side A in the plane y = 0
        # at x > 0, side B the same plane at x < 0 -- the normals are parallel,
        # so their cross product gives no axis.
        side_a = [plane(50.0, (10, 0, 5), (0, -1, 0)), plane(30.0, (20, 0, 5), (0, -1, 0))]
        side_b = [plane(50.0, rotate_z((10, 0, 5), 180), (0, -1, 0)),
                  plane(30.0, rotate_z((20, 0, 5), 180), (0, -1, 0))]
        t = periodic_transform(side_a, side_b)
        self.assertIsNotNone(t)
        self.assertEqual(t["type"], "rotation")
        self.assertAlmostEqual(abs(t["angle_deg"]), 180.0, places=6)
        self.assertAlmostEqual(abs(t["axis_direction"][2]), 1.0, places=9)
        self.assertAlmostEqual(t["axis_point"][0], 0.0, places=6)
        self.assertAlmostEqual(t["axis_point"][1], 0.0, places=6)
        self.assertLess(t["max_deviation"], 1e-9)

    def test_half_turn_about_the_normal_found(self):
        # Two faces in one plane z = 0, half a turn apart about the Z axis.
        side_a = [plane(20.0, (10, 2, 0), (0, 0, 1)), plane(10.0, (14, 6, 0), (0, 0, 1))]
        side_b = [plane(20.0, rotate_z((10, 2, 0), 180), (0, 0, 1)),
                  plane(10.0, rotate_z((14, 6, 0), 180), (0, 0, 1))]
        t = periodic_transform(side_a, side_b)
        self.assertIsNotNone(t)
        self.assertEqual(t["type"], "rotation")
        self.assertAlmostEqual(abs(t["angle_deg"]), 180.0, places=6)
        self.assertLess(t["max_deviation"], 1e-9)

    def test_half_turn_with_misplaced_faces_is_refused(self):
        side_a = [plane(50.0, (10, 0, 5), (0, -1, 0)), plane(30.0, (20, 0, 5), (0, -1, 0))]
        side_b = [plane(50.0, (-12, 0, 5), (0, -1, 0)), plane(30.0, (-20, 0, 5), (0, -1, 0))]
        self.assertIsNone(periodic_transform(side_a, side_b))

    def test_same_total_area_but_faces_misplaced_is_refused(self):
        # Totals and centroid shift agree with a translation; the face split
        # does not (60/40 swapped along y), so there is no rigid map.
        side_b = [plane(60.0, (25, 7, 5), (1, 0, 0)), plane(40.0, (25, 2, 5), (1, 0, 0))]
        self.assertIsNone(periodic_transform(SIDE_A, side_b))

    def test_non_parallel_single_faces_without_rotation_are_refused(self):
        side_b = [plane(100.0, (25, 5, 5), (0.6, 0.8, 0.0))]
        self.assertIsNone(periodic_transform([plane(100.0, (0, 5, 5), (0, 0, 1))], side_b))

    def test_different_face_counts_are_refused(self):
        self.assertIsNone(periodic_transform(SIDE_A, [plane(100.0, (25, 5, 5), (1, 0, 0))]))


class PeriodicGateTest(unittest.TestCase):
    def _table(self, side_b_sigs, kind="periodic"):
        table, rev = RegionTable(), new_revision_id()
        sides = []
        for label, sigs in (("a", SIDE_A), ("b", side_b_sigs)):
            region = SemanticRegion(
                sem_id=new_surface_region_id(),
                names=NameTriple.from_display(f"Periodic {label}"),
                role=SemanticRole.PERIODIC_SIDE,
                intent=PublishIntent.PUBLISH_AS_SURFACE,
            )
            table.add_region(region)
            membership = table.membership(region.sem_id, rev)
            for k, sig in enumerate(sigs, start=1):
                membership.add(TopologicalEntityRef(f"Body_{label}", f"Face{k}", "doc"), sig)
            sides.append(region.sem_id)
        interface = SemanticRegion(
            sem_id=new_interface_id(),
            names=NameTriple.from_display("Cyclic"),
            intent=PublishIntent.PUBLISH_AS_INTERFACE,
            pair=InterfacePair(side_a=sides[0], side_b=sides[1], kind=kind),
        )
        table.add_region(interface)
        return table, rev

    def ids(self, side_b, kind="periodic"):
        table, rev = self._table(side_b, kind)
        return {f.finding_id: f for f in check_pairs_geometrically_plausible(table, rev)}

    def test_matching_pair_reports_its_transform(self):
        found = self.ids([plane(60.0, (25, 3, 5), (1, 0, 0)), plane(40.0, (25, 8, 5), (1, 0, 0))])
        self.assertEqual(set(found), {"INTERFACE.PERIODIC_TRANSFORM"})
        self.assertEqual(found["INTERFACE.PERIODIC_TRANSFORM"].evidence["transform"]["type"], "translation")

    def test_mismatched_pair_blocks(self):
        found = self.ids([plane(60.0, (25, 7, 5), (1, 0, 0)), plane(40.0, (25, 2, 5), (1, 0, 0))])
        self.assertEqual(set(found), {"INTERFACE.PERIODIC_NO_TRANSFORM"})
        self.assertEqual(found["INTERFACE.PERIODIC_NO_TRANSFORM"].severity.value, "blocking_error")

    def test_plain_interface_is_not_transform_checked(self):
        found = self.ids([plane(60.0, (25, 7, 5), (1, 0, 0)), plane(40.0, (25, 2, 5), (1, 0, 0))], "interface")
        self.assertEqual(found, {})


if __name__ == "__main__":
    unittest.main()
