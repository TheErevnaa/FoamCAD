# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Publication Service (FC9, §17, Contract E).

Contract E.4 in one line: *the Publication Service refuses unless the
validation report is publishable.* So these tests are mostly about refusing.

That emphasis is the point. Everything a mesher and solver ever see comes
through this service, and a package that escapes with an unnamed boundary or a
duplicate export name produces a mesh that is confidently wrong -- discovered,
if at all, three products downstream from the person who could have fixed it.
The interesting behaviour of this module is what it declines to produce.

`test_an_unchecked_partition_is_not_a_pass` is the subtle one: "no geometry
could be read" must refuse, not publish. A validator that examined nothing
reports no findings, which looks exactly like success.

The geometry-writing paths need a kernel and live in fc-level checks; these run
on stubs.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct import stack  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    Facade,
    LifecycleState,
    Source,
)
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.publish.handlers import (  # noqa: E402
    REQUIRED_VALIDATION_CATEGORIES,
    VALIDATION_FINDING_CATEGORIES,
    finding_category,
)
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


class _FakeWire:
    OrderedEdges = ()
    Length = 4.0


class _FakeFace:
    Area = 1.0
    Wires = (_FakeWire(),)


class _FakeSolid:
    def isClosed(self):
        return True

    def isNull(self):
        return False

    def check(self, *_args):
        return None


class _FakeBounds:
    DiagonalLength = 10.0


class _FakeShape:
    # diagnose.analyze reads ShapeType since wave D1 (GEOM.NON_MANIFOLD walks the solids and shells).
    ShapeType = "Solid"

    def __init__(self, faces, *, valid=True, solid=True):
        self.Faces = [_FakeFace() for _ in range(faces)]
        self.Edges = []
        self.Solids = [_FakeSolid()] if solid else []
        self.Shells = list(self.Solids)
        self.Area = float(faces)
        self.Volume = 10.0 if solid else 0.0
        self.BoundBox = _FakeBounds()
        self._valid = valid

    def isNull(self):
        return False

    def isValid(self):
        return self._valid


class _FakeObject:
    def __init__(self, name, faces, **shape_options):
        self.Name = name
        self.Shape = _FakeShape(faces, **shape_options)


class _FakeDocument:
    Name = "doc"

    def __init__(self, objects):
        self.Objects = objects

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)


class _Publish(unittest.TestCase):
    def setUp(self):
        stack._VALID.clear()  # a stand-in another module left there is a partner of every shape
        self.document = _FakeDocument([_FakeObject("Body", 2)])
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(
            graph=self.graph,
            regions=self.regions,
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
            document=self.document,
        )
        register_naming(self.facade)
        self.bound = register_publish(self.facade)
        self._keys = 0
        self.out = tempfile.mkdtemp(prefix="foamcad_pub_")

    def run_command(self, command_id, **params):
        self._keys += 1
        return self.facade.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=self.graph.head,
                idempotency_key=f"pub-{self._keys}",
                params=params,
            )
        )

    def artifact(self, result, kind):
        return next((a.payload for a in result.artifacts if a.kind == kind), None)

    def name_everything(self):
        """A complete, publishable partition: both faces named, one volume."""
        self.run_command(
            "SEM.SURFACE.CREATE",
            name="Housing",
            role="wall",
            members=["doc#Body.Face1", "doc#Body.Face2"],
        )
        # A volume region refers to the solid itself, not to faces.
        self.run_command(
            "SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["doc#Body"]
        )


class TestRegistration(_Publish):
    def test_every_v1_publishing_operation_has_a_handler(self):
        registry = CapabilityRegistry.from_csv()
        v1 = {
            c.operation_id
            for c in registry.family("publishing")
            if c.release_class.value == "V1"
        }
        self.assertEqual(sorted(v1 - set(self.bound)), [])


class TestValidateIsAQuery(_Publish):
    def test_it_reports_blockers_rather_than_raising(self):
        """Asked *before* committing to a publish, so it answers."""
        result = self.run_command("PUB.VALIDATE_PACKAGE")
        report = self.artifact(result, "package_validation")
        self.assertFalse(report["publishable"])
        self.assertTrue(report["blocking"])

    def test_a_complete_partition_is_publishable(self):
        self.name_everything()
        report = self.artifact(
            self.run_command("PUB.VALIDATE_PACKAGE"), "package_validation"
        )
        self.assertTrue(report["publishable"], report["blocking"])
        self.assertTrue(report["partition_checked"])
        evidence = {row["id"]: row for row in report["category_evidence"]}
        self.assertEqual(set(evidence), {row[0] for row in REQUIRED_VALIDATION_CATEGORIES})
        self.assertTrue(all(row["checked"] and row["passed"] for row in evidence.values()))
        self.assertTrue(all(row["checks"] for row in evidence.values()))

    def test_unreadable_geometry_leaves_dependent_categories_not_checked(self):
        facade = Facade(
            graph=(graph := RevisionGraph(root_actor="user")),
            regions=RegionTable(),
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
        )
        register_naming(facade)
        register_publish(facade)
        result = facade.execute(
            Command(
                command_id="PUB.VALIDATE_PACKAGE",
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=graph.head,
                idempotency_key="unchecked",
            )
        )
        payload = self.artifact(result, "package_validation")
        evidence = {row["id"]: row for row in payload["category_evidence"]}
        self.assertFalse(payload["publishable"])
        self.assertFalse(evidence["geometry"]["checked"])
        self.assertFalse(evidence["domain"]["checked"])
        self.assertFalse(evidence["naming"]["checked"])
        self.assertFalse(evidence["units"]["checked"])
        self.assertTrue(evidence["interfaces"]["checked"])
        self.assertTrue(evidence["interfaces"]["passed"])

    def test_invalid_kernel_shape_blocks_geometry_with_classified_evidence(self):
        self.document.Objects[0].Shape._valid = False
        self.name_everything()
        payload = self.artifact(
            self.run_command("PUB.VALIDATE_PACKAGE"), "package_validation"
        )
        evidence = {row["id"]: row for row in payload["category_evidence"]}
        self.assertFalse(payload["publishable"])
        self.assertTrue(evidence["geometry"]["checked"])
        self.assertFalse(evidence["geometry"]["passed"])
        self.assertIn("GEOM.INVALID_SHAPE", evidence["geometry"]["finding_ids"])
        finding = next(row for row in payload["blocking"] if row["id"] == "GEOM.INVALID_SHAPE")
        self.assertEqual(finding["category"], "geometry")


class TestFindingCategories(unittest.TestCase):
    """Every ID the composed validator can emit has one deliberate owner."""

    ACTUAL_FINDING_IDS = {
        "GEOM.INVALID_SHAPE", "GEOM.REBUILD_FAILED", "GEOM.EMPTY", "GEOM.FREE_EDGES", "GEOM.NO_SOLID",
        "GEOM.OPEN_SHELL", "GEOM.ZERO_VOLUME", "GEOM.SLIVER_FACES",
        "GEOM.SHORT_EDGES", "GEOM.MULTIPLE_SOLIDS",
        "VOLUME.NO_FLUID_VOLUME", "CFD.STALE_FLUID", "CFD.STALE_ZONE", "CFD.STALE_BODY", "PARTITION.OVERLAP",
        "PARTITION.UNASSIGNED_FACE", "PARTITION.UNREVIEWED_DEFAULT_WALL",
        "NAME.DUPLICATE_EXPORT", "NAME.EMPTY", "NAME.MUST_START_WITH_LETTER",
        "NAME.ILLEGAL_CHARACTERS", "NAME.TOO_LONG", "NAME.RESERVED",
        "NAME.CASE_CONVENTION", "NAME.EMPTY_REGION", "MEMBER.MISSING",
        "SEMANTIC.UNRESOLVED_REVIEW", "SEMANTIC.CRITICAL_UNREVIEWED",
        "INTERFACE.NO_SIDES", "INTERFACE.SAME_SIDE", "INTERFACE.MISSING_SIDE",
        "INTERFACE.SIDE_ROLE", "INTERFACE.EMPTY_SIDE", "INTERFACE.SHARED_FACE",
        "INTERFACE.PARENT_UNVERIFIED", "INTERFACE.WRONG_PARENT",
        "INTERFACE.PLAUSIBILITY_UNVERIFIED", "INTERFACE.DEGENERATE_PAIR",
        "INTERFACE.AREA_MISMATCH", "INTERFACE.PAIR_CHECK_STALE", "THIN.NO_INTERPRETATION",
        "INTERFACE.PERIODIC_NO_TRANSFORM", "INTERFACE.PERIODIC_TRANSFORM",
        "THIN.UNKNOWN_INTERPRETATION", "SCALE.SUSPICIOUSLY_SMALL",
        "SCALE.SUSPICIOUSLY_LARGE", "UNITS.INVALID_FRAME",
        # IB-06 interference keys, owned by prep.diagnose (A2).
        "GEOM.SELF_INTERSECT", "GEOM.OVERLAP", "GEOM.THIN_GAP",
        # BUG-4909: two bodies the kernel could not compare.
        "GEOM.OVERLAP_UNCHECKED",
        # D1 (R4-m13): an edge shared by more than two faces.
        "GEOM.NON_MANIFOLD",
    }

    def test_mapping_is_exhaustive_and_has_no_unowned_extras(self):
        self.assertEqual(set(VALIDATION_FINDING_CATEGORIES), self.ACTUAL_FINDING_IDS)

    def test_non_obvious_ids_map_to_the_right_rows(self):
        self.assertEqual(finding_category("VOLUME.NO_FLUID_VOLUME"), "domain")
        self.assertEqual(finding_category("MEMBER.MISSING"), "naming")
        self.assertEqual(finding_category("THIN.NO_INTERPRETATION"), "interfaces")
        self.assertEqual(finding_category("SCALE.SUSPICIOUSLY_SMALL"), "units")


class TestRefusal(_Publish):
    """Contract E.4: refusal is the default."""

    def test_an_unnamed_face_blocks_the_manifest(self):
        self.run_command(
            "SEM.SURFACE.CREATE", name="Housing", members=["doc#Body.Face1"]
        )
        self.run_command(
            "SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["doc#Body"]
        )
        # Face2 is still unnamed.
        result = self.run_command("PUB.GENERATE_MANIFEST", output_dir=self.out)
        self.assertIsNot(result.status, LifecycleState.COMMITTED)
        self.assertFalse(list(Path(self.out).glob("manifest.json")))

    def test_no_fluid_volume_blocks_the_package(self):
        self.run_command(
            "SEM.SURFACE.CREATE",
            name="Housing",
            members=["doc#Body.Face1", "doc#Body.Face2"],
        )
        result = self.run_command("PUB.PUBLISH_PACKAGE", output_dir=self.out)
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_an_unchecked_partition_is_not_a_pass(self):
        """The subtle one.

        With no readable geometry there is no face list, so the partition gate
        examines nothing and finds nothing -- which is indistinguishable from a
        clean partition unless someone insists on the difference. Publishing
        there would ship whatever nobody looked at.
        """
        facade = Facade(
            graph=(graph := RevisionGraph(root_actor="user")),
            regions=(regions := RegionTable()),
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
        )
        register_naming(facade)
        register_publish(facade)
        facade.execute(
            Command(
                command_id="SEM.VOLUME.CREATE",
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=graph.head,
                idempotency_key="k1",
                params={"name": "Air", "role": "fluid_volume", "members": ["Body"]},
            )
        )
        result = facade.execute(
            Command(
                command_id="PUB.GENERATE_MANIFEST",
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=graph.head,
                idempotency_key="k2",
                params={"output_dir": self.out},
            )
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)
        self.assertTrue(regions.regions)  # the setup did work; the publish refused

    def test_a_negative_deviation_is_refused(self):
        self.name_everything()
        result = self.run_command(
            "PUB.GENERATE_TESSELLATION", output_dir=self.out, deviation_mm=-1.0
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)


class TestManifestNeedsARuntime(_Publish):
    """§17.3 requires the manifest to record the FoamCAD and OCCT versions that
    produced the geometry.

    So publishing outside a runtime cannot succeed, and must not: a package
    whose provenance says "unknown" cannot be reproduced, and reproducing it is
    what the field is for. Refusing is the honest answer, not a limitation.

    The real path -- a manifest written from geometry OCCT built -- is proved in
    Test/fc9_publish_check.py, where there is a kernel to ask.
    """

    def test_generating_a_manifest_outside_a_runtime_refuses(self):
        self.name_everything()
        result = self.run_command("PUB.GENERATE_MANIFEST", output_dir=self.out)
        self.assertIsNot(result.status, LifecycleState.COMMITTED)
        self.assertFalse((Path(self.out) / "manifest.json").exists())

    def test_the_partition_gates_still_run_first(self):
        """The runtime is needed for provenance, not for validation -- so an
        invalid model is refused for *being invalid*, whichever comes first."""
        report = self.artifact(
            self.run_command("PUB.VALIDATE_PACKAGE"), "package_validation"
        )
        self.assertFalse(report["publishable"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
