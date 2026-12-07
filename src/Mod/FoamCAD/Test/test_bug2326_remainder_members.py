# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2326: SEM.SURFACE.CREATE with `remainder_of` and no members takes the unclaimed faces at creation,
and reconciliation fills a rule region that is empty (made by a build that did not)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.naming import register_all  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import (  # noqa: E402
    GeometricSignature, NameTriple, PublishIntent, RegionTable, SemanticRegion, SemanticRole, SurfaceType,
    TopologicalEntityRef, new_revision_id, new_surface_region_id)
from foamcad.semantic.reconcile import Outcome, Reconciler  # noqa: E402


class _Shape:
    def __init__(self, faces):
        self.Faces = [object()] * faces

    def isNull(self):
        return False


class _Object:
    def __init__(self, name, faces):
        self.Name, self.Shape = name, _Shape(faces)


class _Document:
    Name = "doc"

    def __init__(self, *objects):
        self.Objects = list(objects)

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)


class TestCreation(unittest.TestCase):
    def setUp(self):
        self.regions, self.graph, self._keys = RegionTable(), RevisionGraph(root_actor="user"), 0
        self.facade = Facade(graph=self.graph, regions=self.regions, capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=_Document(_Object("Body", 20)))
        register_all(self.facade)

    def run_command(self, command_id, **params):
        self._keys += 1
        return self.facade.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                                           expected_revision=self.graph.head, idempotency_key=f"b2326-{self._keys}",
                                           params=params))

    def members(self, result):
        region = next(a.payload for a in result.artifacts if a.kind == "semantic_region")
        return region["members"]

    def test_remainder_takes_every_unclaimed_face(self):
        self.assertTrue(self.run_command("SEM.SURFACE.CREATE", name="Base", members=["Body.Face3"]).succeeded)
        result = self.run_command("SEM.SURFACE.CREATE", name="Body surface", role="external_boundary",
                                  remainder_of=["Body"])
        self.assertTrue(result.succeeded, result.message)
        members = self.members(result)
        self.assertEqual(len(members), 19)
        self.assertNotIn("doc#Body.Face3", members)
        region = self.regions.get_region(result.semantic_impacts[0].sem_id)
        self.assertEqual(region.remainder_of, ("Body",))
        self.assertEqual(self.regions.membership(region.sem_id, self.graph.head).member_count, 19)

    def test_explicit_members_win_over_the_rule(self):
        result = self.run_command("SEM.SURFACE.CREATE", name="Wall", members=["Body.Face1"], remainder_of="Body")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.members(result), ["doc#Body.Face1"])

    def test_a_missing_object_is_refused(self):
        result = self.run_command("SEM.SURFACE.CREATE", name="Wall", remainder_of=["Nope"])
        self.assertFalse(result.succeeded)
        self.assertIn("Nope", result.message)


def _sig(x):
    return GeometricSignature(surface_type=SurfaceType.PLANE, area=10.0, centroid=(x, 0, 0), normal=(0, 0, 1),
                              parent_body="Body")


class TestReconcileFillsAnEmptyRuleRegion(unittest.TestCase):
    def setUp(self):
        self.table, self.r1, self.r2 = RegionTable(), new_revision_id(), new_revision_id()
        self.base = SemanticRegion(sem_id=new_surface_region_id(), names=NameTriple.from_display("Base"),
                                   role=SemanticRole.WALL, intent=PublishIntent.PUBLISH_AS_SURFACE)
        self.rest = SemanticRegion(sem_id=new_surface_region_id(), names=NameTriple.from_display("Rest"),
                                   role=SemanticRole.WALL, intent=PublishIntent.PUBLISH_AS_SURFACE)
        self.rest.remainder_of = ("Body",)
        for region in (self.base, self.rest):
            self.table.add_region(region)
        self.table.membership(self.base.sem_id, self.r1).add(TopologicalEntityRef("Body", "Face1", "doc"), _sig(0))
        self.after = {f"doc#Body.Face{i}": _sig(i - 1) for i in (1, 2, 3)}

    def reconcile(self):
        return Reconciler().reconcile(self.table, from_revision=self.r1, to_revision=self.r2, after=self.after)

    def test_the_empty_rule_region_is_filled(self):
        report = self.reconcile()
        outcome = next(o for o in report.outcomes if o.sem_id == self.rest.sem_id)
        self.assertIs(outcome.outcome, Outcome.ACCEPTED)
        self.assertEqual(sorted(str(r) for r in self.table.membership(self.rest.sem_id, self.r2).members),
                         ["doc#Body.Face2", "doc#Body.Face3"])
        self.assertFalse(report.review or report.invalidated)

    def test_members_given_in_this_command_are_left_alone(self):
        self.table.membership(self.rest.sem_id, self.r2).add(TopologicalEntityRef("Body", "Face2", "doc"), _sig(1))
        report = self.reconcile()
        self.assertFalse(any(o.sem_id == self.rest.sem_id for o in report.outcomes))
        self.assertEqual([str(r) for r in self.table.membership(self.rest.sem_id, self.r2).members],
                         ["doc#Body.Face2"])

    def test_nothing_free_leaves_it_empty(self):
        self.after = {"doc#Body.Face1": _sig(0)}
        report = self.reconcile()
        self.assertFalse(any(o.sem_id == self.rest.sem_id for o in report.outcomes))


if __name__ == "__main__":
    unittest.main()
