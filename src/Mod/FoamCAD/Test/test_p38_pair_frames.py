# SPDX-License-Identifier: LGPL-2.1-or-later
"""The two sides of a pair are compared where their bodies stand (PLAN-038, F-11-3). Plain CPython.

Side B is on a body in a container moved by (100, 0, 0): its stored centroid is short of its place by that much.
"""
from __future__ import annotations

import unittest

from fmh_support import Harness, faces, sig
from foamcad.semantic import pair_checks
from foamcad.semantic.validate import check_pairs_geometrically_plausible, validate_publication

FACES = {"A.Face1": sig(100, (0, 0, 0), (-1, 0, 0)), "B.Face1": sig(100, (-50, 0, 0), (1, 0, 0))}


def frames(name):
    return (lambda p: (p[0] + 100, p[1], p[2]), lambda d: d) if name == "B" else None


class PairFramesTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        with faces(FACES):
            a = self.h.create("SEM.SURFACE.CREATE", "Side A", role="periodic_side", members=["A.Face1"])
            b = self.h.create("SEM.SURFACE.CREATE", "Side B", role="periodic_side", members=["B.Face1"])
            result = self.h.ok("SEM.INTERFACE.CREATE", name="Pair", side_a=str(a.sem_id), side_b=str(b.sem_id),
                               kind="cyclic", match_tolerance=0.1, transform={
                                   "type": "translational", "separationVector": [50, 0, 0]})
        self.region = self.h.region(self.h.payload(result, "interface_pair")["interface"])
        self.table, self.revision = self.h.regions, self.h.graph.head

    def test_a_side_is_read_where_its_body_stands(self):
        stored = pair_checks.side_signatures(self.table, self.region.pair.side_b, self.revision)
        placed = pair_checks.side_signatures(self.table, self.region.pair.side_b, self.revision, frames)
        self.assertEqual([s.centroid for s in stored], [(-50, 0, 0)])
        self.assertEqual([s.centroid for s in placed], [(50, 0, 0)])

    def test_the_check_needs_the_frames(self):
        local, _ = pair_checks.check_interface(self.table, self.region, self.revision)
        world, _ = pair_checks.check_interface(self.table, self.region, self.revision, frames=frames)
        self.assertEqual((local["status"], world["status"]), ("failed", "passed"))

    def test_a_moved_container_makes_the_check_stale(self):
        pair_checks.refresh_check(self.table, self.region, self.revision, frames=frames)
        region = self.table.get_region(self.region.sem_id)
        self.assertNotEqual(pair_checks.check_status(self.table, region, self.revision, frames), "stale")
        self.assertEqual(pair_checks.check_status(self.table, region, self.revision, lambda name: None), "stale")

    def test_a_face_that_is_elsewhere_now_makes_the_check_stale(self):
        """F-11-11: no command stored the new place; Validate names the pair, a command's own gate does not."""
        def now(name):
            return frames(name)

        pair_checks.refresh_check(self.table, self.region, self.revision, frames=frames)
        for face, stale in ((FACES["B.Face1"], False), (sig(100, (-45, 0, 0), (1, 0, 0)), True)):
            now.live = lambda key, face=face: face if key.endswith("B.Face1") else None
            for stage in ("publication", "authoring"):
                report = validate_publication(self.table, self.revision, require_fluid_volume=False, frames=now,
                                              stage=stage)
                named = "INTERFACE.PAIR_CHECK_STALE" in [f.finding_id for f in report.blocking]
                self.assertEqual(named, stale and stage == "publication", (stale, stage))

    def test_the_publication_gate_finds_the_same_shift(self):
        rows = check_pairs_geometrically_plausible(self.table, self.revision, frames)
        self.assertFalse([r for r in rows if r.severity.value in ("error", "blocking")], rows)


if __name__ == "__main__":
    unittest.main()
