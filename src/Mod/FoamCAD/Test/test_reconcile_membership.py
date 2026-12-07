# SPDX-License-Identifier: LGPL-2.1-or-later
"""A membership edit must survive its own command (§12.13-§12.15, §12.18).

The defect these tests were written for: `Facade._reconcile` runs after every
handler and `Reconciler._reconcile_region` *cleared* the child revision's
membership and rebuilt it from the parent revision. Reconciliation exists to
remap names across a **geometry** change; re-deriving from the parent threw away
anything the handler had deliberately written at the child revision. So:

  * `SEM.SURFACE.ADD_MEMBER` reported "added 2 member(s)", committed, and left
    the membership exactly as it was;
  * `SEM.SURFACE.MERGE` deleted the source region and did not move its faces
    into the target -- silent data loss, and the faces then belonged to nothing;
  * `SEM.SURFACE.SPLIT` left the source holding every face *and* gave the new
    region its two, so a clean split produced an overlapping partition.

Every one of those committed. Nothing warned.

`Test/test_naming.py` could not catch it: its `_FakeDocument` has no shapes, so
`document_signatures` returns None and `Facade._reconcile` returns early without
ever reaching the ladder. **The bug lives entirely in the branch a shapeless
document skips**, which is why these tests supply geometry.

The geometry here is a hand-built 100x60x40 box -- six planar faces and twelve
edges, in FoamCAD's `Part::Box` face order -- exposed through exactly the
attributes `foamcad.direct.handlers.face_info` reads. It is analytic data, not a
stub of the kernel: the areas, centroids, normals and edge sharing are the box's
real ones, so `document_signatures` produces genuine `GeometricSignature`s and
the real §12.13 ladder runs against them. That keeps this suite on plain CPython
(the module must import without FoamCAD, Contract 7) while still exercising the
branch. The same three operations are certified against a *kernel* box in
`Test/semantic_corpus_check.py`, which runs under FoamCADCmd.
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    Facade,
    LifecycleState,
    Source,
)
from foamcad.facade.dispatch import document_signatures  # noqa: E402
from foamcad.naming import register_all  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


# --------------------------------------------------------------- geometry
#
# A 100x60x40 box, analytically. `face_info` reads Surface (for its type name),
# CenterOfMass, Area, ParameterRange, normalAt, valueAt, BoundBox, Wires and
# Edges[].hashCode(); nothing else. Building those by hand is what lets this
# run without OCCT.


class _Vector:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = float(x), float(y), float(z)


class _Plane:
    """Only its class *name* is read -- `face_info` switches on it."""


class _BoundBox:
    """The face's own axis-aligned box (§12.8: an entity's bounds)."""

    def __init__(self, low, high):
        self.XMin, self.YMin, self.ZMin = (float(c) for c in low)
        self.XMax, self.YMax, self.ZMax = (float(c) for c in high)


class _Wire:
    """A boundary loop. A box face has exactly one, holding all four edges.

    `free_edge_hashes` walks `OrderedEdges` rather than `Face.Edges` so that a
    seam is counted twice; a box has no seams, so here the two are the same
    list.
    """

    def __init__(self, edges):
        self.OrderedEdges = list(edges)


class _Edge:
    def __init__(self, code):
        self._code = code

    def hashCode(self):
        return self._code


class _Face:
    def __init__(self, area, centroid, normal, edges, bounds):
        self.Surface = _Plane()
        self.Area = float(area)
        self.CenterOfMass = _Vector(*centroid)
        self.ParameterRange = (0.0, 1.0, 0.0, 1.0)
        self.Edges = [_Edge(c) for c in edges]
        self.Wires = [_Wire(self.Edges)]
        self.BoundBox = _BoundBox(bounds[:3], bounds[3:])
        self._normal = normal
        self._centroid = centroid

    def normalAt(self, u, v):
        return _Vector(*self._normal)

    def valueAt(self, u, v):
        # Any point on the plane will do: `face_info` uses it only to compute
        # the plane offset, which is constant over the face.
        return _Vector(*self._centroid)


class _Shape:
    def __init__(self, faces):
        self.Faces = faces
        # Deduplicated by hash code, the way a real shape lists its edges once
        # however many faces use them -- `free_edge_hashes` iterates this to
        # decide which edges border only one face.
        seen, self.Edges = set(), []
        for face in faces:
            for edge in face.Edges:
                if edge.hashCode() not in seen:
                    seen.add(edge.hashCode())
                    self.Edges.append(edge)

    def isNull(self):
        return False


class _Object:
    def __init__(self, name, shape):
        self.Name = name
        self.Shape = shape
        self.InList = []


class _Document:
    """A document with readable geometry, so `_signatures` is not None."""

    def __init__(self, name="doc", objects=()):
        self.Name = name
        self.Objects = list(objects)


def _box(length=100.0, width=60.0, height=40.0):
    """The six faces of a box, in `Part::Box` order.

    Face1 x=0, Face2 x=L, Face3 y=0, Face4 y=W, Face5 z=0, Face6 z=H.

    Edges are identified by the unordered pair of faces that share them, which
    is exactly what a box's twelve edges are: every pair of faces except the
    three opposite pairs. `Facade._with_neighbors` indexes faces by shared edge
    code, so this gives each face its four true neighbours -- rung 8's input.
    """
    opposite = {(1, 2), (3, 4), (5, 6)}

    def edges(index):
        return [
            hash((min(index, other), max(index, other)))
            for other in range(1, 7)
            if other != index and tuple(sorted((index, other))) not in opposite
        ]

    # Each face's own bounding box is the box flattened onto the face's plane,
    # which is closed form for a box: the two spanning extents, and the third
    # collapsed to the constant coordinate.
    specs = [
        (width * height, (0.0, width / 2, height / 2), (-1.0, 0.0, 0.0),
         (0.0, 0.0, 0.0, 0.0, width, height)),
        (width * height, (length, width / 2, height / 2), (1.0, 0.0, 0.0),
         (length, 0.0, 0.0, length, width, height)),
        (length * height, (length / 2, 0.0, height / 2), (0.0, -1.0, 0.0),
         (0.0, 0.0, 0.0, length, 0.0, height)),
        (length * height, (length / 2, width, height / 2), (0.0, 1.0, 0.0),
         (0.0, width, 0.0, length, width, height)),
        (length * width, (length / 2, width / 2, 0.0), (0.0, 0.0, -1.0),
         (0.0, 0.0, 0.0, length, width, 0.0)),
        (length * width, (length / 2, width / 2, height), (0.0, 0.0, 1.0),
         (0.0, 0.0, height, length, width, height)),
    ]
    return _Shape(
        [
            _Face(area, centroid, normal, edges(index), bounds)
            for index, (area, centroid, normal, bounds) in enumerate(specs, start=1)
        ]
    )


# ------------------------------------------------------------------ fixture


class _Shaped(unittest.TestCase):
    """A facade over a document whose geometry can actually be read."""

    def setUp(self):
        self.document = _Document("doc", [_Object("Block", _box())])
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(
            graph=self.graph,
            regions=self.regions,
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
            document=self.document,
        )
        register_all(self.facade)
        self._keys = 0
        self.faces = [f"doc#Block.Face{i}" for i in range(1, 7)]

    def run_command(self, command_id, **params):
        self._keys += 1
        return self.facade.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=self.graph.head,
                idempotency_key=f"rm-{self._keys}",
                params=params,
            )
        )

    def create(self, name, members, role="wall"):
        result = self.run_command(
            "SEM.SURFACE.CREATE", name=name, role=role, members=members
        )
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        return next(
            a.payload["sem_id"] for a in result.artifacts if a.kind == "semantic_region"
        )

    def region(self, sem_id):
        return next(r for r in self.regions.regions.values() if str(r.sem_id) == sem_id)

    def members(self, sem_id):
        """The region's members at the head revision, as sorted reference text."""
        membership = self.regions.membership(self.region(sem_id).sem_id, self.graph.head)
        return sorted(str(ref) for ref in membership.members)

    def artifact(self, result, kind):
        return next((a.payload for a in result.artifacts if a.kind == kind), None)


# ------------------------------------------------------------------- tests


class TestTheDocumentIsActuallyShaped(_Shaped):
    """The premise. If this fails, every test below passes vacuously.

    `Facade._reconcile` returns early when `document_signatures` is None, and a
    suite that silently took that exit would certify nothing while looking
    green -- which is exactly how the defect survived `test_naming.py`.
    """

    def test_signatures_are_readable(self):
        signatures = document_signatures(self.document)
        self.assertIsNotNone(signatures)
        self.assertEqual(len(signatures), 6)
        self.assertIn("doc#Block.Face1", signatures)

    def test_every_face_has_four_neighbours(self):
        signatures = document_signatures(self.document)
        for reference, signature in signatures.items():
            self.assertEqual(
                len(signature.neighbor_hashes), 4, f"{reference} has wrong adjacency"
            )

    def test_the_signature_walk_skips_smooth_edges(self):
        """RG6 (rg6_benchmark large 2.35 s against 2.0 s): BUG-3630 put `smooth_edge_hashes` into every
        `all_face_info`, a quarter of the signature walk, and no signature reads it. Selection still measures it."""
        from unittest import mock
        from foamcad.direct import handlers

        real = handlers.smooth_edge_hashes
        with mock.patch.object(handlers, "smooth_edge_hashes", side_effect=real) as smooth:
            signatures = document_signatures(self.document)
            self.assertEqual(len(signatures), 6)
            smooth.assert_not_called()
            infos = handlers.all_face_info(_box())
            smooth.assert_called_once()
        self.assertTrue(all(info.smooth_edges is not None for info in infos))

    def test_reconciliation_actually_ran(self):
        """A reconciliation artifact proves the ladder was reached."""
        sem_id = self.create("Walls", [self.faces[0]])
        result = self.run_command(
            "SEM.SURFACE.ADD_MEMBER", region=sem_id, members=[self.faces[1]]
        )
        self.assertIsNotNone(
            self.artifact(result, "reconciliation"),
            "no reconciliation artifact: the ladder never ran, so this suite "
            "would prove nothing",
        )


class TestAddMemberSurvives(_Shaped):
    def test_added_faces_are_still_there_afterwards(self):
        """§12.4: the whole content of the command is the membership edit.

        Before the fix this committed, reported "added 2 member(s)", and left
        the region holding only Face1.
        """
        sem_id = self.create("Walls", [self.faces[0]])
        self.assertEqual(self.members(sem_id), ["doc#Block.Face1"])

        result = self.run_command(
            "SEM.SURFACE.ADD_MEMBER",
            region=sem_id,
            members=[self.faces[1], self.faces[2]],
        )

        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        self.assertEqual(
            self.members(sem_id),
            ["doc#Block.Face1", "doc#Block.Face2", "doc#Block.Face3"],
        )

    def test_the_impact_report_matches_the_membership(self):
        """A command that says "added 2" and adds 0 is worse than one that
        fails: the user has no reason to look."""
        sem_id = self.create("Walls", [self.faces[0]])
        result = self.run_command(
            "SEM.SURFACE.ADD_MEMBER",
            region=sem_id,
            members=[self.faces[1], self.faces[2]],
        )
        added = next(
            i for i in result.semantic_impacts if "added" in (i.note or "")
        )
        self.assertEqual(added.note, "added 2 member(s)")
        self.assertEqual(len(self.members(sem_id)), 3)

    def test_two_adds_in_a_row_accumulate(self):
        sem_id = self.create("Walls", [self.faces[0]])
        self.run_command("SEM.SURFACE.ADD_MEMBER", region=sem_id, members=[self.faces[1]])
        self.run_command("SEM.SURFACE.ADD_MEMBER", region=sem_id, members=[self.faces[2]])
        self.assertEqual(len(self.members(sem_id)), 3)

    def test_an_unrelated_region_is_untouched(self):
        """Reconciliation still runs for every region; the ones the command did
        not touch must come out exactly as they went in."""
        walls = self.create("Walls", [self.faces[0]])
        inlet = self.create("Inlet", [self.faces[4]], role="inlet")
        self.run_command("SEM.SURFACE.ADD_MEMBER", region=walls, members=[self.faces[1]])
        self.assertEqual(self.members(inlet), ["doc#Block.Face5"])
        self.assertEqual(len(self.members(walls)), 2)


class TestMergeSurvives(_Shaped):
    def test_absorbed_faces_arrive_in_the_target(self):
        """§12.14, and the worst of the three: this lost geometry silently.

        The source region is deleted either way. Before the fix its face was
        not added to the target, so Face3 belonged to nothing at all and the
        command still reported COMMITTED.
        """
        into = self.create("Housing left", [self.faces[0], self.faces[1]])
        source = self.create("Housing right", [self.faces[2]])

        result = self.run_command("SEM.SURFACE.MERGE", into=into, regions=[source])

        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        self.assertEqual(len(self.regions.regions), 1)
        self.assertEqual(
            self.members(into),
            ["doc#Block.Face1", "doc#Block.Face2", "doc#Block.Face3"],
        )

    def test_no_face_is_orphaned_by_a_merge(self):
        """The observable consequence: a complete partition stays complete.

        All six faces are named, then two of the regions are merged. A merge
        moves faces between names; it must not remove any from the model.
        """
        into = self.create("A", [self.faces[0], self.faces[1]])
        source = self.create("B", [self.faces[2], self.faces[3]])
        self.create("C", [self.faces[4], self.faces[5]])

        self.run_command("SEM.SURFACE.MERGE", into=into, regions=[source])

        report = self.artifact(
            self.run_command("SEM.FIND_UNASSIGNED"), "unassigned_report"
        )
        self.assertTrue(report["checked"])
        self.assertEqual(report["unassigned"], [])
        self.assertEqual(report["count"], 0)


class TestSplitSurvives(_Shaped):
    def test_the_source_gives_up_the_faces_that_moved(self):
        """§12.14: a split divides a patch. Before the fix the source kept all
        four faces while the new region also held two, so the partition
        overlapped and a clean split landed in REQUIRES_REVIEW."""
        sem_id = self.create("Housing", self.faces[0:4])

        result = self.run_command(
            "SEM.SURFACE.SPLIT",
            region=sem_id,
            members=[self.faces[2], self.faces[3]],
            name="Housing top",
        )

        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        new_id = self.artifact(result, "semantic_region")["sem_id"]
        self.assertEqual(
            self.members(sem_id), ["doc#Block.Face1", "doc#Block.Face2"]
        )
        self.assertEqual(
            self.members(new_id), ["doc#Block.Face3", "doc#Block.Face4"]
        )

    def test_a_clean_split_leaves_no_overlap(self):
        sem_id = self.create("Housing", self.faces[0:4])
        self.run_command(
            "SEM.SURFACE.SPLIT",
            region=sem_id,
            members=[self.faces[2], self.faces[3]],
            name="Housing top",
        )
        report = self.artifact(
            self.run_command("SEM.DETECT_OVERLAP"), "overlap_report"
        )
        self.assertEqual(report["overlaps"], {})
        self.assertEqual(report["count"], 0)


class TestGeometryRemappingIsPreserved(_Shaped):
    """The behaviour the fix must NOT break.

    Reconciliation exists to remap names across a geometry change (§12.13). A
    fix that simply skipped regions the command touched would keep the edit and
    lose that -- so these check that the ladder still runs and still reaches its
    conservative verdicts.
    """

    def test_a_face_that_disappears_invalidates_its_region(self):
        """§12.14: the geometry a region named is gone, so the region is
        unmapped and publication blocks.

        A membership edit surviving must not mean a membership *claim* survives
        geometry that no longer exists -- that would trade one silent
        falsehood for another.
        """
        sem_id = self.create("Walls", [self.faces[0], self.faces[1]])

        # Replace the box with a distant plate: nothing resembles the old side
        # faces in type, area, position or normal.
        self.document.Objects[0].Shape = _Shape(
            [
                _Face(1.0, (500.0, 500.0, 500.0), (0.0, 0.0, 1.0), [1, 2],
                      (499.5, 499.5, 500.0, 500.5, 500.5, 500.0)),
                _Face(1.0, (500.0, 500.0, 501.0), (0.0, 0.0, -1.0), [1, 2],
                      (499.5, 499.5, 501.0, 500.5, 500.5, 501.0)),
            ]
        )

        result = self.run_command(
            "SEM.SURFACE.ADD_MEMBER", region=sem_id, members=["doc#Block.Face1"]
        )

        self.assertIs(result.status, LifecycleState.REQUIRES_REVIEW, result.message)
        self.assertIn("unmapped", {i.effect for i in result.semantic_impacts})
        self.assertEqual(self.members(sem_id), [])

    def test_a_moved_face_is_remapped_to_its_new_reference(self):
        """The point of the whole subsystem: `FaceN` is not an identity.

        The box's faces are renumbered (reversed) with no change to the shapes
        themselves. Exact geometric equivalence -- rung 5 -- must follow each
        named face to its new number rather than keeping the old token.
        """
        sem_id = self.create("Top", [self.faces[5]])  # Face6, z = 40
        self.assertEqual(self.members(sem_id), ["doc#Block.Face6"])

        self.document.Objects[0].Shape = _Shape(
            list(reversed(self.document.Objects[0].Shape.Faces))
        )
        # The z=40 face is now Face1.
        other = self.create("Bottom", ["doc#Block.Face6"])

        self.assertEqual(self.members(sem_id), ["doc#Block.Face1"])
        self.assertEqual(self.members(other), ["doc#Block.Face6"])

    def test_a_membership_edit_is_itself_remapped(self):
        """The two halves together, which is the case a "skip touched regions"
        fix would get wrong.

        The handler adds Face6 *and* the faces are renumbered in the same
        revision. The edit must survive, and it must survive as the face's new
        reference -- not as the token the caller typed.
        """
        sem_id = self.create("Patch", [self.faces[4]])  # Face5, z = 0

        original = self.document.Objects[0].Shape.Faces

        def renumber(ctx):
            from foamcad.naming.handlers import surface_add_member  # noqa: PLC0415

            surface_add_member(ctx)
            ctx.document.Objects[0].Shape = _Shape(list(reversed(original)))

        self.facade._handlers["SEM.SURFACE.ADD_MEMBER"] = renumber
        self.run_command(
            "SEM.SURFACE.ADD_MEMBER", region=sem_id, members=[self.faces[5]]
        )

        # z=0 was Face5 and is now Face2; z=40 was Face6 and is now Face1.
        self.assertEqual(
            self.members(sem_id), ["doc#Block.Face1", "doc#Block.Face2"]
        )


class TestShapelessDocumentsStillWork(unittest.TestCase):
    """The path `test_naming.py` exercises must be unchanged.

    With no readable geometry the Facade cannot reconcile, and the child's
    inherited membership is the right answer -- nothing says the references
    changed. That is a different branch from the one above and it has its own
    regression: `_carry_membership` is what a semantically inert command keeps.
    """

    def test_membership_survives_without_geometry(self):
        regions = RegionTable()
        graph = RevisionGraph(root_actor="user")
        facade = Facade(
            graph=graph,
            regions=regions,
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
            document=_Document("doc", []),
        )
        register_all(facade)

        def run(command_id, key, **params):
            return facade.execute(
                Command(
                    command_id=command_id,
                    actor=Actor.USER,
                    source=Source.GUI,
                    expected_revision=graph.head,
                    idempotency_key=key,
                    params=params,
                )
            )

        created = run(
            "SEM.SURFACE.CREATE", "s1", name="Walls", role="wall",
            members=["doc#Body.Face1"],
        )
        sem_id = next(
            a.payload["sem_id"] for a in created.artifacts if a.kind == "semantic_region"
        )
        region = next(r for r in regions.regions.values() if str(r.sem_id) == sem_id)

        run("SEM.SURFACE.ADD_MEMBER", "s2", region=sem_id, members=["doc#Body.Face2"])

        self.assertEqual(regions.membership(region.sem_id, graph.head).member_count, 2)


class TestOverlapSurvivesAnUnrelatedCommand(_Shaped):
    """TI-E-013: a face named by two published regions stays overlapping.

    Before the fix, naming a volume re-reconciled every surface region; the
    second region to claim the shared Face1 lost it (or was moved onto a
    look-alike face and sent to pending_review), so Detect Overlap and
    Validate reported nothing.
    """

    def test_overlap_is_still_reported_after_naming_a_volume(self):
        inlet = self.create("Inlet", [self.faces[0]], role="inlet")
        self.run_command(
            "SEM.SURFACE.CREATE", name="Walls", role="wall",
            members=[self.faces[0], self.faces[2]],
        )
        walls = next(
            str(r.sem_id) for r in self.regions.regions.values()
            if r.display_name == "Walls"
        )
        self.run_command(
            "SEM.VOLUME.CREATE", name="Air", role="fluid_volume",
            members=["doc#Block"],
        )

        self.assertEqual(self.members(inlet), ["doc#Block.Face1"])
        self.assertEqual(self.members(walls), ["doc#Block.Face1", "doc#Block.Face3"])
        self.assertNotEqual(self.region(walls).review_state.value, "pending_review")
        report = self.artifact(self.run_command("SEM.DETECT_OVERLAP"), "overlap_report")
        self.assertEqual(report["overlaps"], {"doc#Block.Face1": ["Inlet", "Walls"]})
        validation = self.artifact(self.run_command("SEM.VALIDATE"), "validation_report")
        self.assertIn(
            "PARTITION.OVERLAP", [f["id"] for f in validation["findings"]]
        )


def _joined_boxes():
    """Two 10 mm cubes in one compound, touching at x=10 (Face2 and Face7).

    The joint faces coincide -- same type, area and centroid -- and face
    opposite ways, one per solid.
    """
    first = _box(10.0, 10.0, 10.0).Faces
    second = []
    for face in _box(10.0, 10.0, 10.0).Faces:
        c = face._centroid
        b = face.BoundBox
        second.append(_Face(
            face.Area, (c[0] + 10.0, c[1], c[2]), face._normal,
            [edge.hashCode() + 1000 for edge in face.Edges],
            (b.XMin + 10.0, b.YMin, b.ZMin, b.XMax + 10.0, b.YMax, b.ZMax)))
    return _Shape(first + second)


class TestJointFaceOfAMultiSolidCompound(unittest.TestCase):
    """ISSUE-26: naming a joint face no longer goes to review.

    Both joint faces are rung-5 exact candidates; the stored normal says which
    side was named, so the tie is broken deterministically.
    """

    def setUp(self):
        self.document = _Document("doc", [_Object("A", _joined_boxes())])
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(
            graph=self.graph, regions=self.regions,
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(), document=self.document,
        )
        register_all(self.facade)

    def test_each_joint_face_keeps_its_own_side(self):
        for key, face in (("j2", "doc#A.Face2"), ("j7", "doc#A.Face7")):
            result = self.facade.execute(Command(
                command_id="SEM.SURFACE.CREATE", actor=Actor.USER, source=Source.GUI,
                expected_revision=self.graph.head, idempotency_key=key,
                params={"name": f"Joint {key}", "role": "wall", "members": [face]},
            ))
            self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
            sem_id = next(a.payload["sem_id"] for a in result.artifacts
                          if a.kind == "semantic_region")
            region = next(r for r in self.regions.regions.values()
                          if str(r.sem_id) == sem_id)
            members = self.regions.membership(region.sem_id, self.graph.head).members
            self.assertEqual(sorted(str(m) for m in members), [face])


class TestBrokenInstallIsNotSilent(_Shaped):
    """ISSUE-26: a FoamCAD module that fails to import must not skip lineage.

    `document_signatures` used to treat *any* import failure as "no FoamCAD
    runtime" and return None, so with a half-copied `direct/` every command
    committed without reconciling and named regions went stale silently.
    """

    def test_a_failed_foamcad_import_refuses_the_command(self):
        from unittest import mock  # noqa: PLC0415

        sem_id = self.create("Walls", [self.faces[0]])
        head = self.graph.head
        with patch_modules({"foamcad.direct.handlers": None}):
            result = self.run_command(
                "SEM.SURFACE.ADD_MEMBER", region=sem_id, members=[self.faces[1]]
            )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)
        self.assertIn("incompletely installed", result.message)
        self.assertEqual(self.graph.head, head)
        self.assertEqual(self.members(sem_id), ["doc#Block.Face1"])
        # Unblocked, the same command goes through.
        result = self.run_command(
            "SEM.SURFACE.ADD_MEMBER", region=sem_id, members=[self.faces[1]]
        )
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)

    def test_a_missing_foamcad_runtime_is_still_not_an_error(self):
        from unittest import mock  # noqa: PLC0415

        missing = ModuleNotFoundError("No module named 'FoamCAD'", name="FoamApp")
        real_import = __import__

        def fake_import(name, *args, **kwargs):
            if name == "direct.handlers" or name.endswith("direct.handlers"):
                raise missing
            return real_import(name, *args, **kwargs)

        with mock.patch("builtins.__import__", fake_import):
            self.assertIsNone(document_signatures(self.document))


if __name__ == "__main__":
    unittest.main()
