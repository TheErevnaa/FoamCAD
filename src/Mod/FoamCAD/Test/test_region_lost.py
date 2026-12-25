# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-11-28: a face that is not in the model now stays known to its region and becomes its member again."""

from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.revision import persistence  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.semantic.ids import IdKind, SemanticId, new_revision_id  # noqa: E402
from foamcad.semantic.reconcile import Reconciler  # noqa: E402
from foamcad.semantic.region import (  # noqa: E402
    GeometricSignature, NameTriple, RegionStatus, ReviewState, SemanticRegion, SemanticRole, SurfaceType,
    TopologicalEntityRef, signature_hash,
)


def face(origin, x, kind=SurfaceType.PLANE, area=100.0, alone=True, beside=()):
    return GeometricSignature(kind, area, (x, 0.0, 0.0), (1.0, 0.0, 0.0), parent_body="Body",
                              origins=(origin,) if origin else (), alone=alone and bool(origin), neighbor_hashes=tuple(beside))


def named(*faces):
    return {"D#Body.Face%d" % i: f for i, f in enumerate(faces, 1)}


class Lost(unittest.TestCase):
    def setUp(self):
        self.table, self.head = RegionTable(), new_revision_id()

    def region(self, name, signature, number, review=ReviewState.REVIEWED_OK):
        sem_id = SemanticId.new(IdKind.SURFACE_REGION)
        region = SemanticRegion(sem_id=sem_id, names=NameTriple(name, name), role=SemanticRole.WALL)
        region.review_state = review
        self.table.add_region(region)
        self.table.membership(sem_id, self.head).add(TopologicalEntityRef("Body", "Face%d" % number, "D"), signature)
        return region

    def edit(self, before, after):
        child = new_revision_id()
        Reconciler(before=before).reconcile(self.table, from_revision=self.head, to_revision=child, after=after)
        self.head = child

    def held(self, region):
        membership = self.table.membership(region.sem_id, self.head)
        return [m.subelement for m in membership.members], membership.status, region.review_state

    def test_a_gone_face_comes_back(self):
        low, high = face("Face5;a", 0), face("Face6;a", 50)
        hole = face("g1;b", 20, SurfaceType.CYLINDER, 30, beside=(signature_hash(low), signature_hash(high)))
        side = face("Face3;a", 90, area=400, beside=(signature_hash(low), signature_hash(high)))
        full, without = named(low, high, hole, side), named(low, high, side)
        pipe, walls = self.region("pipe", hole, 3), self.region("walls", low, 1)
        self.table.membership(walls.sem_id, self.head).add(TopologicalEntityRef("Body", "Face2", "D"), high)
        self.edit(full, without)
        self.assertEqual(self.held(pipe)[:2], ([], RegionStatus.UNMAPPED))  # not on the side the hole's neighbours touch
        self.assertEqual(self.held(walls), (["Face1", "Face2"], RegionStatus.CURRENT, ReviewState.REVIEWED_OK))
        self.table = persistence.from_json(persistence.to_json(self.table))
        pipe = self.table.regions[pipe.sem_id]
        self.edit(without, without)
        self.edit(without, named(low, high, side, hole))
        self.assertEqual(self.held(pipe), (["Face4"], RegionStatus.CURRENT, ReviewState.REVIEWED_OK))

    def test_the_origin_says_which_face_it_is_not_the_number(self):
        a, b = face("Face1;a", 0), face("Face2;a", 10)
        region = self.region("a", a, 1)
        self.edit(named(a, b), named(replace(b, area=300.0), replace(a, area=300.0, centroid=(-5.0, 0.0, 0.0))))
        self.assertEqual(self.held(region), (["Face2"], RegionStatus.CURRENT, ReviewState.REVIEWED_OK))

    def test_a_face_without_a_source_may_be_it(self):
        top, end = face("Face6;a", 0), face("Face2;a", 90)
        cylinder = face("Face1;b", 20, SurfaceType.CYLINDER, 30)
        region, pipe = self.region("top", top, 1), self.region("pipe", cylinder, 3)
        self.edit(named(top, end, cylinder), named(end, face("", 0, area=104)))  # a Fill closes the top anew
        self.assertEqual(self.held(region)[0], ["Face2"])
        self.assertEqual(self.held(pipe)[:2], ([], RegionStatus.UNMAPPED))

    def test_pieces_ask(self):
        whole = face("Face1;a", 0)
        region = self.region("a", whole, 1)
        self.edit(named(whole), named(face("Face1;a", -3, area=40, alone=False), face("Face1;a", 3, area=40, alone=False)))
        self.assertEqual(self.held(region)[0], ["Face1", "Face2"])
        self.assertIs(region.review_state, ReviewState.PENDING_REVIEW)

    def test_the_pieces_of_a_split_body_are_the_named_face_and_so_is_the_face_they_become(self):
        whole = GeometricSignature(SurfaceType.PLANE, 100.0, (50.0, 0.0, 0.0), (0.0, 0.0, 1.0), parent_body="Body",
                                   origins=("Face5;a",), alone=True)
        halves = {"D#%s.Face1" % n: replace(whole, area=50.0, centroid=(x, 0.0, 0.0), parent_body=n)
                  for n, x in (("Left", 25.0), ("Right", 75.0))}
        end = replace(whole, centroid=(100.0, 0.0, 50.0), normal=(1.0, 0.0, 0.0), parent_body="Whole", origins=(), alone=False)
        seat = self.region("seat", whole, 1)
        self.edit({"D#Body.Face1": whole}, halves)
        members = self.table.membership(seat.sem_id, self.head).members
        self.assertEqual(sorted(m.object_name for m in members), ["Left", "Right"])
        self.assertEqual(seat.review_state, ReviewState.PENDING_REVIEW)
        child = new_revision_id()
        after = {"D#Whole.Face1": replace(whole, parent_body="Whole", origins=(), alone=False), "D#Whole.Face2": end}
        Reconciler(before=halves, consumers={"Left": ["Whole"], "Right": ["Whole"]}).reconcile(
            self.table, from_revision=self.head, to_revision=child, after=after)
        self.assertEqual([str(m) for m in self.table.membership(seat.sem_id, child).members], ["D#Whole.Face1"])

    def test_the_pulled_face_is_the_named_one_unless_that_is_still_there(self):
        end = face("Face6;a", 0)
        region = self.region("end", end, 1)
        pulled = replace(end, centroid=(9.0, 0.0, 0.0), origins=("Face6;:G0;XTR;a", "^Face6;a"))
        rim = replace(end, area=60.0, alone=True)
        self.edit(named(end), named(pulled, rim))
        self.assertEqual(self.held(region)[0], ["Face2"])
        self.edit(named(pulled, rim), named(pulled))
        self.assertEqual(self.held(region)[0], [])  # the pulled face did not change: it is not the rim

    def test_a_pulled_face_keeps_its_name(self):
        end = face("Face6;a", 0)
        region = self.region("end", end, 1)
        self.edit(named(end), named(replace(end, centroid=(9.0, 0.0, 0.0), origins=("Face6;:G0;XTR;a", "^Face6;a"))))
        self.assertEqual(self.held(region)[0], ["Face1"])


if __name__ == "__main__":
    unittest.main()
