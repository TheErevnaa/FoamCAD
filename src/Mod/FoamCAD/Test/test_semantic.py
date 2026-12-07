# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for the semantic identity layer (Architecture Contract C).

Runs without FoamCAD: the App/semantic layer is pure Python by design.

Each test names the Master Plan clause it defends. A failure here is a product
requirement regressing, not a style nit.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.semantic import (  # noqa: E402
    FOAM_PROFILE,
    GeometricSignature,
    IdKind,
    NameTriple,
    PublishIntent,
    RegionTable,
    ReviewState,
    RevisionMembership,
    SemanticId,
    SemanticRegion,
    SemanticRole,
    SurfaceType,
    TopologicalEntityRef,
    disambiguate,
    new_revision_id,
    new_surface_region_id,
    new_volume_region_id,
    normalize,
    validate_export_name as validate,
)

FIXED_RANDOM = b"\x00" * 10


class TestSemanticId(unittest.TestCase):
    """Master Plan 12.2: stable machine identity."""

    def test_wire_format_matches_plan_examples(self):
        sid = new_surface_region_id()
        self.assertRegex(str(sid), r"^surfreg_[0-9A-HJKMNP-TV-Z]{26}$")
        self.assertEqual(len(str(sid)), len("surfreg_01J2M6W3JK8N8R4ZVX2E0B7H1A"))

    def test_roundtrip_through_parse(self):
        for factory in (new_surface_region_id, new_volume_region_id, new_revision_id):
            sid = factory()
            self.assertEqual(SemanticId.parse(str(sid)), sid)

    def test_ids_are_unique(self):
        ids = {new_surface_region_id() for _ in range(2000)}
        self.assertEqual(len(ids), 2000)

    def test_ids_sort_by_creation_time(self):
        early = new_surface_region_id(now_ms=1_000_000, randomness=FIXED_RANDOM)
        late = new_surface_region_id(now_ms=2_000_000, randomness=FIXED_RANDOM)
        self.assertLess(early.ulid, late.ulid)

    def test_timestamp_is_recoverable(self):
        sid = new_surface_region_id(now_ms=1_752_000_000_000)
        self.assertEqual(sid.timestamp_ms, 1_752_000_000_000)

    def test_frozen_and_hashable(self):
        sid = new_surface_region_id()
        with self.assertRaises(Exception):
            sid.ulid = "x"  # type: ignore[misc]
        self.assertIn(sid, {sid: 1})

    def test_malformed_ids_rejected(self):
        for bad in (
            "surfreg_TOOSHORT",
            "surfreg_01J2M6W3JK8N8R4ZVX2E0B7H1AEXTRA",
            "nosuchkind_01J2M6W3JK8N8R4ZVX2E0B7H1A",
            "01J2M6W3JK8N8R4ZVX2E0B7H1A",
            "surfreg_01J2M6W3JK8N8R4ZVX2E0B7H1I",  # I is not Crockford base32
            "",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    SemanticId.parse(bad)

    def test_unknown_kind_error_lists_known_kinds(self):
        with self.assertRaises(ValueError) as ctx:
            SemanticId.parse("bogus_01J2M6W3JK8N8R4ZVX2E0B7H1A")
        self.assertIn("surfreg", str(ctx.exception))

    def test_kind_is_part_of_identity(self):
        """A volume ID must never compare equal to a surface ID."""
        ulid = "01J2M6W3JK8N8R4ZVX2E0B7H1A"
        self.assertNotEqual(
            SemanticId(IdKind.SURFACE_REGION, ulid),
            SemanticId(IdKind.VOLUME_REGION, ulid),
        )


class TestExportNames(unittest.TestCase):
    """Master Plan 12.3: export-name rules."""

    def test_plan_examples_normalize_as_documented(self):
        cases = {
            "Main Supply Air Inlet": "main_supply_air_inlet",
            "Rotor Fluid Volume": "rotor_fluid_volume",
            "Heat Exchanger Solid": "heat_exchanger_solid",
            "Rotor/Stator Interface": "rotor_stator_interface",
            "wall-housing": "wall_housing",
            "  padded  name  ": "padded_name",
            "inletMain": "inlet_main",
            "Düse Oben": "duse_oben",
            "Inlet & Outlet": "inlet_and_outlet",
        }
        for display, expected in cases.items():
            with self.subTest(display=display):
                self.assertEqual(normalize(display), expected)

    def test_normalize_is_pure(self):
        """Contract C.3: deterministic, no counters, no clocks."""
        results = {normalize("Main Supply Air Inlet") for _ in range(100)}
        self.assertEqual(results, {"main_supply_air_inlet"})

    def test_leading_digit_is_prefixed_not_dropped(self):
        """Profile needs a leading letter; dropping it would lose meaning."""
        self.assertEqual(normalize("2nd Outlet"), "x2nd_outlet")

    def test_unusable_display_name_raises(self):
        for bad in ("", "   ", "!!!", "***"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    normalize(bad)

    def test_reserved_names_are_avoided(self):
        self.assertEqual(normalize("none"), "none_region")
        self.assertEqual(normalize("internalField"), "internal_field")

    def test_valid_names_pass(self):
        for good in ("inlet_main", "fluid_rotor", "interface_rotor_to_stator", "wall_1"):
            with self.subTest(good=good):
                self.assertEqual(validate(good), [])

    def test_plan_naming_patterns_all_valid(self):
        """Every example in 12.3 must pass our own validator."""
        for name in (
            "inlet_main",
            "inlet_cooling_01",
            "outlet_return",
            "wall_housing",
            "wall_blade",
            "symmetry_y",
            "farfield_top",
            "interface_rotor_to_stator",
            "interface_stator_to_rotor",
            "fluid_main",
            "fluid_rotor",
            "solid_housing",
            "porous_filter",
            "refinement_wake",
        ):
            with self.subTest(name=name):
                self.assertEqual(validate(name), [])

    def test_invalid_names_are_caught(self):
        cases = {
            "": "empty",
            "1inlet": "must_start_with_letter",
            "inlet main": "illegal_characters",
            "inlet-main": "illegal_characters",
            "Inlet_Main": "case_convention",
            "none": "reserved",
            "x" * 65: "too_long",
        }
        for name, code in cases.items():
            with self.subTest(name=name):
                codes = {v.code for v in validate(name)}
                self.assertIn(code, codes)

    def test_duplicate_detection(self):
        """12.16 / 20.5: 100% detection of duplicate export names."""
        violations = validate("inlet_main", existing=["inlet_main", "outlet_main"])
        self.assertIn("duplicate", {v.code for v in violations})

    def test_disambiguation_follows_plan_pattern(self):
        self.assertEqual(
            disambiguate("inlet_cooling", ["inlet_cooling"]), "inlet_cooling_01"
        )
        self.assertEqual(
            disambiguate("inlet_cooling", ["inlet_cooling", "inlet_cooling_01"]),
            "inlet_cooling_02",
        )

    def test_disambiguation_respects_max_length(self):
        long_name = "a" * FOAM_PROFILE.max_length
        result = disambiguate(long_name, [long_name])
        self.assertLessEqual(len(result), FOAM_PROFILE.max_length)
        self.assertEqual(validate(result), [])

    def test_disambiguation_is_a_noop_when_free(self):
        self.assertEqual(disambiguate("inlet_main", ["outlet_main"]), "inlet_main")


class TestNameTriple(unittest.TestCase):
    """Master Plan 12.2: renaming must not change identity."""

    def test_from_display_derives_export_name(self):
        triple = NameTriple.from_display("Main Supply Air Inlet")
        self.assertEqual(triple.display_name, "Main Supply Air Inlet")
        self.assertEqual(triple.export_name, "main_supply_air_inlet")

    def test_display_rename_leaves_export_name_alone(self):
        """17.4: renaming a display label must not break downstream mapping."""
        triple = NameTriple.from_display("Main Supply Air Inlet")
        triple.rename_display("Primary Air Inlet")
        self.assertEqual(triple.export_name, "main_supply_air_inlet")

    def test_export_rename_validates(self):
        triple = NameTriple.from_display("Main Supply Air Inlet")
        with self.assertRaises(ValueError):
            triple.rename_export("1_bad name")
        self.assertEqual(triple.export_name, "main_supply_air_inlet")

    def test_export_rename_rejects_duplicates(self):
        triple = NameTriple.from_display("Main Supply Air Inlet")
        with self.assertRaises(ValueError):
            triple.rename_export("outlet_return", existing=["outlet_return"])


class TestSemanticRegion(unittest.TestCase):
    """Master Plan 12.18 part 1."""

    def _region(self, display="Main Supply Air Inlet", role=SemanticRole.INLET):
        return SemanticRegion(
            sem_id=new_surface_region_id(),
            names=NameTriple.from_display(display),
            role=role,
        )

    def test_renaming_never_changes_sem_id(self):
        """12.2, the load-bearing rule of the whole system."""
        region = self._region()
        original = region.sem_id
        region.rename_display("Completely Different Label")
        region.rename_export("inlet_primary")
        region.classify(SemanticRole.OUTLET)
        self.assertEqual(region.sem_id, original)

    def test_critical_roles_flagged(self):
        """12.15: critical regions use stricter invariants."""
        for role in (
            SemanticRole.INLET,
            SemanticRole.OUTLET,
            SemanticRole.INTERFACE_SIDE,
            SemanticRole.PERIODIC_SIDE,
            SemanticRole.BAFFLE,
            SemanticRole.FAN_DISK,
            SemanticRole.POROUS_JUMP,
        ):
            with self.subTest(role=role):
                self.assertTrue(self._region(role=role).is_critical)

        for role in (SemanticRole.WALL, SemanticRole.ANALYSIS_GROUP):
            with self.subTest(role=role):
                self.assertFalse(self._region(role=role).is_critical)

    def test_publication_is_opt_in(self):
        """16.4: default must not be a publish state."""
        region = self._region()
        self.assertEqual(region.intent, PublishIntent.AUTHORING_GEOMETRY)
        self.assertFalse(region.is_published)

        region.intent = PublishIntent.PUBLISH_AS_SURFACE
        self.assertTrue(region.is_published)

    def test_construction_geometry_never_publishes(self):
        """16.4: caps and tools must not reach the mesher."""
        for intent in (
            PublishIntent.CONSTRUCTION_ONLY,
            PublishIntent.INTERMEDIATE_TOOL,
            PublishIntent.EXCLUDED,
            PublishIntent.SUPPRESSED,
        ):
            with self.subTest(intent=intent):
                region = self._region()
                region.intent = intent
                self.assertFalse(region.is_published)

    def test_locking_blocks_mutation(self):
        """12.4: lock a reviewed definition."""
        region = self._region()
        region.lock(owner="cfd_lead")
        self.assertEqual(region.review_state, ReviewState.LOCKED)
        with self.assertRaises(PermissionError):
            region.rename_display("Sneaky Edit")
        with self.assertRaises(PermissionError):
            region.classify(SemanticRole.WALL)

        region.unlock()
        region.rename_display("Approved Edit")
        self.assertEqual(region.display_name, "Approved Edit")

    def test_wrong_id_kind_rejected(self):
        with self.assertRaises(ValueError):
            SemanticRegion(
                sem_id=new_revision_id(), names=NameTriple.from_display("Bad")
            )


class TestRevisionMembership(unittest.TestCase):
    """Master Plan 12.18 part 2 / 12.14 split and merge."""

    def setUp(self):
        self.rev = new_revision_id()
        self.region = SemanticRegion(
            sem_id=new_surface_region_id(),
            names=NameTriple.from_display("Main Supply Air Inlet"),
            role=SemanticRole.INLET,
            intent=PublishIntent.PUBLISH_AS_SURFACE,
        )
        self.table = RegionTable()
        self.table.add_region(self.region)

    def _sig(self, area=100.0):
        return GeometricSignature(
            surface_type=SurfaceType.PLANE,
            area=area,
            centroid=(0.0, 0.0, 0.0),
            normal=(0.0, 0.0, 1.0),
        )

    def test_face_split_preserves_region_identity(self):
        """12.14: one face becoming several keeps the region's stable ID."""
        m = self.table.membership(self.region.sem_id, self.rev)
        m.add(TopologicalEntityRef("Cut001", "Face17"), self._sig(100.0))
        original_id = self.region.sem_id
        self.assertEqual(m.member_count, 1)

        # A Boolean splits Face17 into Face22 + Face23 in a new revision.
        rev2 = new_revision_id()
        m2 = self.table.membership(self.region.sem_id, rev2)
        m2.add(TopologicalEntityRef("Cut002", "Face22"), self._sig(60.0))
        m2.add(TopologicalEntityRef("Cut002", "Face23"), self._sig(40.0))

        self.assertEqual(self.region.sem_id, original_id)
        self.assertEqual(m2.member_count, 2)
        self.assertAlmostEqual(m2.total_area(), 100.0)
        # The old revision's membership is untouched.
        self.assertEqual(m.member_count, 1)

    def test_empty_membership_detected(self):
        """12.16 / 20.5: 100% detection of empty published regions."""
        m = self.table.membership(self.region.sem_id, self.rev)
        self.assertTrue(m.is_empty)

        m.add(TopologicalEntityRef("Box", "Face1"), self._sig())
        self.assertFalse(m.is_empty)

    def test_membership_requires_revision_kind_id(self):
        with self.assertRaises(ValueError):
            RevisionMembership(
                sem_id=self.region.sem_id, revision=new_surface_region_id()
            )

    def test_add_is_idempotent(self):
        m = self.table.membership(self.region.sem_id, self.rev)
        ref = TopologicalEntityRef("Box", "Face1")
        m.add(ref, self._sig())
        m.add(ref, self._sig())
        self.assertEqual(m.member_count, 1)

    def test_remove_drops_signature(self):
        m = self.table.membership(self.region.sem_id, self.rev)
        ref = TopologicalEntityRef("Box", "Face1")
        m.add(ref, self._sig())
        m.remove(ref)
        self.assertTrue(m.is_empty)
        self.assertEqual(m.signatures, {})


class TestRegionTable(unittest.TestCase):
    """Master Plan 12.9: overlapping groups vs exclusive publish partition."""

    def setUp(self):
        self.table = RegionTable()
        self.rev = new_revision_id()

    def _add(self, display, role, intent=PublishIntent.AUTHORING_GEOMETRY):
        region = SemanticRegion(
            sem_id=new_surface_region_id(),
            names=NameTriple.from_display(display),
            role=role,
            intent=intent,
        )
        self.table.add_region(region)
        return region

    def test_analysis_groups_may_overlap(self):
        """12.9: reusable selections may overlap; only the published partition
        must be exclusive."""
        face = TopologicalEntityRef("Box", "Face1")
        a = self._add("Monitor Surface", SemanticRole.ANALYSIS_GROUP)
        b = self._add("Housing Wall", SemanticRole.WALL)
        self.table.membership(a.sem_id, self.rev).add(face)
        self.table.membership(b.sem_id, self.rev).add(face)

        found = self.table.regions_containing(face, self.rev)
        self.assertEqual({r.sem_id for r in found}, {a.sem_id, b.sem_id})

    def test_published_regions_filtered(self):
        self._add("Scratch Group", SemanticRole.ANALYSIS_GROUP)
        published = self._add(
            "Main Inlet", SemanticRole.INLET, PublishIntent.PUBLISH_AS_SURFACE
        )
        for r in self.table.regions.values():
            self.table.membership(r.sem_id, self.rev)

        result = self.table.published_regions(self.rev)
        self.assertEqual([r.sem_id for r in result], [published.sem_id])

    def test_export_name_namespace_excludes_self(self):
        """A region must not collide with itself when renaming."""
        region = self._add("Main Inlet", SemanticRole.INLET)
        names = self.table.export_names(exclude=region.sem_id)
        self.assertNotIn("main_inlet", names)

    def test_duplicate_region_id_rejected(self):
        region = self._add("Main Inlet", SemanticRole.INLET)
        with self.assertRaises(ValueError):
            self.table.add_region(region)

    def test_lookup_of_missing_region_raises(self):
        with self.assertRaises(KeyError):
            self.table.get_region(new_surface_region_id())


if __name__ == "__main__":
    unittest.main(verbosity=2)
