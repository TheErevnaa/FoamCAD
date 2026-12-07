# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for the 12.16 naming validation gates and Contract E manifest rules.

Master Plan 20.5 makes several of these "100% detection" release criteria. A
failure in this file is a release-gate failure, not a bug report.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.publication import (  # noqa: E402
    ManifestViolation,
    SoftwareVersions,
    assert_no_topological_tokens,
    build_manifest,
)
from foamcad.semantic import (  # noqa: E402
    GeometricSignature,
    NameTriple,
    PublishIntent,
    RegionTable,
    ReviewState,
    SemanticRegion,
    SemanticRole,
    SurfaceType,
    TopologicalEntityRef,
    new_publication_id,
    new_revision_id,
    new_surface_region_id,
    new_volume_region_id,
)
from foamcad.semantic.validate import Severity, validate_publication  # noqa: E402

SOFTWARE = SoftwareVersions(foamcad="0.0.1", core="1.0.0", occt="7.7.2")


def _sig(area=100.0, kind=SurfaceType.PLANE):
    return GeometricSignature(
        surface_type=kind, area=area, centroid=(0.0, 0.0, 0.0), normal=(0.0, 0.0, 1.0)
    )


class _Fixture(unittest.TestCase):
    def setUp(self):
        self.table = RegionTable()
        self.rev = new_revision_id()

    def add_surface(
        self,
        display,
        role,
        faces=("Face1",),
        intent=PublishIntent.PUBLISH_AS_SURFACE,
        area=100.0,
        export_name=None,
    ):
        region = SemanticRegion(
            sem_id=new_surface_region_id(),
            names=NameTriple.from_display(display),
            role=role,
            intent=intent,
        )
        if export_name is not None:
            region.names.export_name = export_name
        self.table.add_region(region)
        membership = self.table.membership(region.sem_id, self.rev)
        for face in faces:
            membership.add(TopologicalEntityRef("Fluid", face), _sig(area))
        return region

    def add_volume(self, display, role=SemanticRole.FLUID_VOLUME, volume=1000.0):
        region = SemanticRegion(
            sem_id=new_volume_region_id(),
            names=NameTriple.from_display(display),
            role=role,
            intent=PublishIntent.FLUID_VOLUME,
        )
        self.table.add_region(region)
        self.table.membership(region.sem_id, self.rev).add(
            TopologicalEntityRef("Fluid", ""), _sig(volume)
        )
        return region

    def codes(self, report, severity=Severity.BLOCKING):
        return {f.finding_id for f in report.findings if f.severity is severity}


class TestDuplicateExportNames(_Fixture):
    """20.5: 100% detection of duplicate export names."""

    def test_duplicate_blocks_publication(self):
        self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        self.add_surface(
            "Other Inlet", SemanticRole.INLET, ["Face2"], export_name="main_inlet"
        )
        self.add_volume("Fluid Main")

        report = validate_publication(self.table, self.rev)
        self.assertIn("NAME.DUPLICATE_EXPORT", self.codes(report))
        self.assertFalse(report.is_publishable)

    def test_unique_names_pass(self):
        self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        self.add_surface("Return Outlet", SemanticRole.OUTLET, ["Face2"])
        self.add_volume("Fluid Main")

        report = validate_publication(self.table, self.rev)
        self.assertNotIn("NAME.DUPLICATE_EXPORT", self.codes(report))

    def test_detection_is_exhaustive(self):
        """20.5 says 100%, so verify across many collisions, not one."""
        for i in range(25):
            self.add_surface(
                f"Region {i}", SemanticRole.WALL, [f"Face{i}"], export_name="collide"
            )
        self.add_volume("Fluid Main")
        report = validate_publication(self.table, self.rev)
        self.assertIn("NAME.DUPLICATE_EXPORT", self.codes(report))

    def test_unpublished_regions_may_collide(self):
        """Only the published namespace must be unique."""
        self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        self.add_surface(
            "Scratch",
            SemanticRole.ANALYSIS_GROUP,
            ["Face9"],
            intent=PublishIntent.AUTHORING_GEOMETRY,
            export_name="main_inlet",
        )
        self.add_volume("Fluid Main")

        report = validate_publication(self.table, self.rev)
        self.assertNotIn("NAME.DUPLICATE_EXPORT", self.codes(report))


class TestEmptyRegions(_Fixture):
    """20.5: 100% detection of empty published regions."""

    def test_empty_published_region_blocks(self):
        self.add_surface("Ghost Inlet", SemanticRole.INLET, faces=())
        self.add_volume("Fluid Main")

        report = validate_publication(self.table, self.rev)
        self.assertIn("NAME.EMPTY_REGION", self.codes(report))
        self.assertFalse(report.is_publishable)

    def test_populated_region_passes(self):
        self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        self.add_volume("Fluid Main")

        report = validate_publication(self.table, self.rev)
        self.assertNotIn("NAME.EMPTY_REGION", self.codes(report))


class TestPartitionExclusivity(_Fixture):
    """12.9: published boundary partition must be exclusive."""

    def test_overlapping_published_patches_block(self):
        self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        self.add_surface("Housing Wall", SemanticRole.WALL, ["Face1", "Face2"])
        self.add_volume("Fluid Main")

        report = validate_publication(self.table, self.rev)
        self.assertIn("PARTITION.OVERLAP", self.codes(report))
        self.assertFalse(report.is_publishable)

    def test_overlapping_analysis_groups_are_legal(self):
        """12.9: reusable selections must not corrupt boundary definitions --
        overlap is only an error in the published partition."""
        self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        self.add_surface(
            "Monitor Plane",
            SemanticRole.ANALYSIS_GROUP,
            ["Face1"],
            intent=PublishIntent.AUTHORING_GEOMETRY,
        )
        self.add_volume("Fluid Main")

        report = validate_publication(self.table, self.rev)
        self.assertNotIn("PARTITION.OVERLAP", self.codes(report))
        self.assertTrue(report.is_publishable)


class TestUnassignedFaces(_Fixture):
    """20.5: 100% detection of unassigned required external boundary faces."""

    def test_unassigned_face_blocks(self):
        self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        self.add_volume("Fluid Main")
        required = {
            TopologicalEntityRef("Fluid", "Face1"),
            TopologicalEntityRef("Fluid", "Face2"),  # never named
        }

        report = validate_publication(
            self.table, self.rev, required_external_faces=required
        )
        self.assertIn("PARTITION.UNASSIGNED_FACE", self.codes(report))
        self.assertFalse(report.is_publishable)

    def test_full_coverage_passes(self):
        self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        self.add_surface("Housing Wall", SemanticRole.WALL, ["Face2"])
        self.add_volume("Fluid Main")
        required = {
            TopologicalEntityRef("Fluid", "Face1"),
            TopologicalEntityRef("Fluid", "Face2"),
        }

        report = validate_publication(
            self.table, self.rev, required_external_faces=required
        )
        self.assertTrue(report.is_publishable)

    def test_no_silent_default_wall(self):
        """12.16: leftovers may go to default_wall only as an explicit reviewed
        action, never as an invisible fallback."""
        self.add_volume("Fluid Main")
        required = {TopologicalEntityRef("Fluid", f"Face{i}") for i in range(1, 7)}

        report = validate_publication(
            self.table, self.rev, required_external_faces=required
        )
        unassigned = [
            f for f in report.findings if f.finding_id == "PARTITION.UNASSIGNED_FACE"
        ]
        self.assertEqual(len(unassigned), 6)
        self.assertFalse(any(f.auto_repair_available for f in unassigned))


class TestVolumeGates(_Fixture):
    """12.16: all required fluid and solid volumes are named."""

    def test_missing_fluid_volume_blocks(self):
        self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        report = validate_publication(self.table, self.rev)
        self.assertIn("VOLUME.NO_FLUID_VOLUME", self.codes(report))

    def test_fluid_volume_satisfies_gate(self):
        self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        self.add_volume("Fluid Main")
        report = validate_publication(self.table, self.rev)
        self.assertNotIn("VOLUME.NO_FLUID_VOLUME", self.codes(report))

    def test_zone_split_volumes_are_fluid(self):
        # BUG-171: a porous/rotating split leaves stationary + zone volumes.
        for role in (SemanticRole.STATIONARY_VOLUME, SemanticRole.ROTATING_VOLUME,
                     SemanticRole.POROUS_VOLUME):
            with self.subTest(role=role):
                self.setUp()
                self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
                self.add_volume("Zone", role)
                report = validate_publication(self.table, self.rev)
                self.assertNotIn("VOLUME.NO_FLUID_VOLUME", self.codes(report))

    def test_solid_volume_alone_still_blocks(self):
        self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        self.add_volume("Block", SemanticRole.SOLID_VOLUME)
        report = validate_publication(self.table, self.rev)
        self.assertIn("VOLUME.NO_FLUID_VOLUME", self.codes(report))


class TestCriticalReview(_Fixture):
    """12.15: critical regions get stricter treatment."""

    def test_unreviewed_critical_region_warns(self):
        self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        self.add_volume("Fluid Main")
        report = validate_publication(self.table, self.rev)
        self.assertIn(
            "SEMANTIC.CRITICAL_UNREVIEWED", self.codes(report, Severity.WARNING)
        )

    def test_non_critical_region_does_not_warn(self):
        self.add_surface("Housing Wall", SemanticRole.WALL, ["Face1"])
        self.add_volume("Fluid Main")
        report = validate_publication(self.table, self.rev)
        self.assertNotIn(
            "SEMANTIC.CRITICAL_UNREVIEWED", self.codes(report, Severity.WARNING)
        )


class TestUnresolvedReviewGate(_Fixture):
    """12.16: "no unresolved low-confidence mappings" -- the FC7 hardening.

    The FC8 audit recorded the gap: a region reconciliation sent to review
    published anyway, while the reconciler printed "publication is blocked
    until resolved". These tests are that sentence, made true.
    """

    def test_pending_review_blocks_publication(self):
        region = self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        region.review_state = ReviewState.PENDING_REVIEW
        self.add_volume("Fluid Main")
        report = validate_publication(self.table, self.rev)
        self.assertIn("SEMANTIC.UNRESOLVED_REVIEW", self.codes(report))
        self.assertFalse(report.is_publishable)

    def test_a_non_critical_pending_region_blocks_too(self):
        """The recorded FC8 case was a *wall* group, not a critical region."""
        region = self.add_surface("Housing Wall", SemanticRole.WALL, ["Face1"])
        region.review_state = ReviewState.PENDING_REVIEW
        self.add_volume("Fluid Main")
        report = validate_publication(self.table, self.rev)
        self.assertIn("SEMANTIC.UNRESOLVED_REVIEW", self.codes(report))

    def test_a_rejected_mapping_blocks_publication(self):
        region = self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        region.review_state = ReviewState.INVALIDATED
        self.add_volume("Fluid Main")
        report = validate_publication(self.table, self.rev)
        self.assertIn("SEMANTIC.UNRESOLVED_REVIEW", self.codes(report))

    def test_a_resolved_region_publishes(self):
        region = self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        region.review_state = ReviewState.REVIEWED_OK
        self.add_volume("Fluid Main")
        report = validate_publication(self.table, self.rev)
        self.assertNotIn("SEMANTIC.UNRESOLVED_REVIEW", self.codes(report))
        self.assertTrue(report.is_publishable)

    def test_an_unpublished_region_in_review_does_not_block(self):
        """12.9: analysis groups are not the published partition. A selection
        set in review blocks nothing; only publication intent raises the gate."""
        region = self.add_surface(
            "Scratch selection",
            SemanticRole.ANALYSIS_GROUP,
            ["Face1"],
            intent=PublishIntent.AUTHORING_GEOMETRY,
        )
        region.review_state = ReviewState.PENDING_REVIEW
        self.add_surface("Housing Wall", SemanticRole.WALL, ["Face2"])
        self.add_volume("Fluid Main")
        report = validate_publication(self.table, self.rev)
        self.assertNotIn("SEMANTIC.UNRESOLVED_REVIEW", self.codes(report))
        self.assertTrue(report.is_publishable)


class TestManifestTokenGuard(unittest.TestCase):
    """Contract C.2 / Master Plan 12.18: no FaceN in a published manifest."""

    def test_face_token_rejected(self):
        for payload in (
            {"export_name": "Face17"},
            {"members": ["Face1", "Face2"]},
            {"nested": {"deep": {"ref": "Cut001.Face22"}}},
            ["Edge3"],
            {"a": [{"b": "Vertex9"}]},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(ManifestViolation):
                    assert_no_topological_tokens(payload)

    def test_error_names_the_path(self):
        with self.assertRaises(ManifestViolation) as ctx:
            assert_no_topological_tokens({"semantics": {"surfaces": ["Face17"]}})
        message = str(ctx.exception)
        self.assertIn("$.semantics.surfaces[0]", message)
        self.assertIn("12.18", message)

    def test_legitimate_content_passes(self):
        assert_no_topological_tokens(
            {
                "export_name": "inlet_main",
                "display_name": "Main Supply Air Inlet",
                "sem_id": "surfreg_01J2M6W3JK8N8R4ZVX2E0B7H1A",
                "note": "interface between rotor and stator",
                "count": 6,
                "area": 1234.5,
            }
        )

    def test_face_substring_in_prose_is_not_a_token(self):
        """'Faceted' or 'Surface1' must not trip the guard."""
        assert_no_topological_tokens(
            {"display_name": "Faceted Surface", "note": "interface1 pairing"}
        )


class TestManifestBuild(_Fixture):
    """Contract E: manifest generation."""

    def _build(self):
        return build_manifest(
            table=self.table,
            revision=self.rev,
            publication=new_publication_id(),
            project_id="proj_fc0",
            document_name="demo",
            software=SOFTWARE,
        )

    def test_manifest_contains_semantic_ids_not_faces(self):
        self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1", "Face2"])
        self.add_volume("Fluid Main")

        manifest = self._build()
        text = manifest.to_json()
        self.assertNotIn("Face1", text)
        self.assertIn("surfreg_", text)
        self.assertIn("main_inlet", text)

    def test_construction_geometry_excluded(self):
        """16.4: caps and tools must not reach the mesher."""
        self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        self.add_surface(
            "Cap Tool",
            SemanticRole.WALL,
            ["Face9"],
            intent=PublishIntent.CONSTRUCTION_ONLY,
        )
        self.add_volume("Fluid Main")

        manifest = self._build()
        names = {s.export_name for s in manifest.surfaces}
        self.assertEqual(names, {"main_inlet"})

    def test_manifest_is_deterministic(self):
        """20.5: repeated processing of the same revision must be identical."""
        self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        self.add_surface("Return Outlet", SemanticRole.OUTLET, ["Face2"])
        self.add_volume("Fluid Main")

        pub = new_publication_id()
        kwargs = dict(
            table=self.table,
            revision=self.rev,
            publication=pub,
            project_id="proj_fc0",
            document_name="demo",
            software=SOFTWARE,
        )
        first = build_manifest(**kwargs).to_json()
        second = build_manifest(**kwargs).to_json()
        self.assertEqual(first, second)
        self.assertEqual(
            build_manifest(**kwargs).content_hash(),
            build_manifest(**kwargs).content_hash(),
        )

    def test_manifest_is_valid_json_with_required_fields(self):
        self.add_surface("Main Inlet", SemanticRole.INLET, ["Face1"])
        self.add_volume("Fluid Main")

        payload = json.loads(self._build().to_json())
        for field_name in (
            "schema_version",
            "revision_id",
            "publication_id",
            "units",
            "software",
            "semantics",
            "content_hashes",
        ):
            self.assertIn(field_name, payload)
        self.assertEqual(payload["units"]["length_unit"], "mm")
        self.assertEqual(payload["software"]["core"], "1.0.0")

    def test_surface_ordering_is_stable(self):
        for name in ("Zulu Wall", "Alpha Inlet", "Mike Outlet"):
            self.add_surface(name, SemanticRole.WALL, [f"Face{len(name)}"])
        self.add_volume("Fluid Main")

        manifest = self._build()
        names = [s.export_name for s in manifest.surfaces]
        self.assertEqual(names, sorted(names))


if __name__ == "__main__":
    unittest.main(verbosity=2)
