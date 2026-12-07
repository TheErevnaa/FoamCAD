"""BUG-2296: a rule-based ("remainder") wall group survives a parametric edit without review."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.semantic import (  # noqa: E402
    GeometricSignature, NameTriple, PublishIntent, RegionTable, ReviewState, SemanticRegion, SemanticRole,
    SurfaceType, TopologicalEntityRef, new_revision_id, new_surface_region_id)
from foamcad.semantic.reconcile import Outcome, Reconciler  # noqa: E402
from foamcad.revision.persistence import _decode_region, _encode_region  # noqa: E402


def sig(area, centre, normal=(0, 0, 1)):
    return GeometricSignature(surface_type=SurfaceType.PLANE, area=area, centroid=centre, normal=normal,
                              parent_body="Fluid")


def ref(sub):
    return TopologicalEntityRef("Fluid", sub, "doc")


class TestRemainderRule(unittest.TestCase):
    def build(self, rule):
        self.table = RegionTable()
        self.r1, self.r2 = new_revision_id(), new_revision_id()
        self.inlet = SemanticRegion(sem_id=new_surface_region_id(), names=NameTriple.from_display("Inlet"),
                                    role=SemanticRole.INLET, intent=PublishIntent.PUBLISH_AS_SURFACE)
        self.wall = SemanticRegion(sem_id=new_surface_region_id(), names=NameTriple.from_display("Body wall"),
                                   role=SemanticRole.WALL, intent=PublishIntent.PUBLISH_AS_SURFACE,
                                   review_state=ReviewState.REVIEWED_OK)
        if rule:
            self.wall.remainder_of = ("Fluid",)
        for region in (self.inlet, self.wall):
            self.table.add_region(region)
        self.table.membership(self.inlet.sem_id, self.r1).add(ref("Face1"), sig(10.0, (0, 0, 0)))
        for name, area, x in (("Face2", 40.0, 5.0), ("Face3", 40.0, 9.0)):
            self.table.membership(self.wall.sem_id, self.r1).add(ref(name), sig(area, (x, 0, 1), (0, 1, 0)))

    def reconcile(self, after):
        return Reconciler().reconcile(self.table, from_revision=self.r1, to_revision=self.r2, after=after)

    def thicker(self, faces=("Fluid.Face2", "Fluid.Face3")):
        after = {"Fluid.Face1": sig(10.0, (0, 0, 0))}
        for index, name in enumerate(faces):
            after[name] = sig(55.0 + index, (6.5 + index, 3, 1), (0, 1, 0))
        return after

    def outcome(self, report, region):
        return next(o for o in report.outcomes if o.sem_id == region.sem_id)

    def test_without_the_rule_the_changed_wall_goes_to_review(self):
        self.build(rule=False)
        outcome = self.outcome(self.reconcile(self.thicker()), self.wall)
        self.assertIsNot(outcome.outcome, Outcome.ACCEPTED)
        self.assertIs(self.wall.review_state, ReviewState.PENDING_REVIEW)

    def test_with_the_rule_an_unchanged_partition_is_accepted(self):
        self.build(rule=True)
        report = self.reconcile(self.thicker())
        outcome = self.outcome(report, self.wall)
        self.assertIs(outcome.outcome, Outcome.ACCEPTED)
        self.assertIs(self.wall.review_state, ReviewState.REVIEWED_OK)
        self.assertEqual({str(r) for r in self.table.membership(self.wall.sem_id, self.r2).members},
                         {"doc#Fluid.Face2", "doc#Fluid.Face3"})
        self.assertFalse(report.review or report.invalidated)

    def test_the_inlet_is_never_swept_into_the_wall(self):
        self.build(rule=True)
        self.reconcile(self.thicker())
        self.assertEqual([str(r) for r in self.table.membership(self.inlet.sem_id, self.r2).members],
                         ["doc#Fluid.Face1"])

    def test_a_changed_face_count_still_needs_review(self):
        self.build(rule=True)
        after = self.thicker(("Fluid.Face2", "Fluid.Face3", "Fluid.Face4"))
        outcome = self.outcome(self.reconcile(after), self.wall)
        self.assertIsNot(outcome.outcome, Outcome.ACCEPTED)

    def test_the_rule_survives_persistence(self):
        self.build(rule=True)
        self.assertEqual(_decode_region(_encode_region(self.wall)).remainder_of, ("Fluid",))


if __name__ == "__main__":
    unittest.main()
