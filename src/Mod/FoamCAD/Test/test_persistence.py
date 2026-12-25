# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for metadata persistence (Contract D.4, Master Plan 16.3).

Defends the FC2 exit criterion "save/open preserves semantic entities".

Runs without FoamCAD: the encode/decode format is pure Python. The FoamCAD
document round-trip is exercised by fc2_persistence_check.py on a runtime.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.revision.persistence import (  # noqa: E402
    SCHEMA_VERSION,
    PersistenceError,
    SchemaVersionError,
    decode,
    encode,
    from_json,
    to_json,
)
from foamcad.semantic import (  # noqa: E402
    GeometricSignature,
    InterfacePair,
    NameTriple,
    PublishIntent,
    RegionTable,
    ReviewState,
    SemanticRegion,
    SemanticRole,
    SurfaceType,
    TopologicalEntityRef,
    new_interface_id,
    new_revision_id,
    new_surface_region_id,
    new_volume_region_id,
)


def _sig(area=100.0, parent_volume=None):
    return GeometricSignature(
        surface_type=SurfaceType.PLANE,
        area=area,
        centroid=(1.0, 2.0, 3.0),
        normal=(0.0, 0.0, 1.0),
        loop_count=2,
        edge_count=4,
        edge_lengths=(10.0, 20.0, 10.0, 20.0),
        parent_body="Cut001",
        parent_volume=parent_volume,
    )


class _Fixture(unittest.TestCase):
    def setUp(self):
        self.table = RegionTable()
        self.rev = new_revision_id()

        self.fluid = SemanticRegion(
            sem_id=new_volume_region_id(),
            names=NameTriple.from_display("Duct Fluid Volume"),
            role=SemanticRole.FLUID_VOLUME,
            intent=PublishIntent.FLUID_VOLUME,
        )
        self.inlet = SemanticRegion(
            sem_id=new_surface_region_id(),
            names=NameTriple.from_display("Main Supply Air Inlet"),
            role=SemanticRole.INLET,
            intent=PublishIntent.PUBLISH_AS_SURFACE,
            owner="cfd_lead",
            description="primary air supply",
            tags=frozenset({"hvac", "reviewed"}),
            color=(0.2, 0.4, 0.8),
        )
        for region in (self.fluid, self.inlet):
            self.table.add_region(region)

        m = self.table.membership(self.inlet.sem_id, self.rev)
        m.add(TopologicalEntityRef("Cut001", "Face3", "doc"), _sig(50.0, self.fluid.sem_id))
        m.add(TopologicalEntityRef("Cut001", "Face7", "doc"), _sig(75.0, self.fluid.sem_id))

        self.table.membership(self.fluid.sem_id, self.rev).add(
            TopologicalEntityRef("Cut001", "", "doc"), _sig(160000.0)
        )


class TestRoundTrip(_Fixture):
    """FC2 exit criterion: save/open preserves semantic entities."""

    def test_semantic_ids_survive(self):
        restored = from_json(to_json(self.table))
        self.assertEqual(set(restored.regions), set(self.table.regions))

    def test_region_fields_survive(self):
        restored = from_json(to_json(self.table))
        inlet = restored.get_region(self.inlet.sem_id)

        self.assertEqual(inlet.display_name, "Main Supply Air Inlet")
        self.assertEqual(inlet.export_name, "main_supply_air_inlet")
        self.assertIs(inlet.role, SemanticRole.INLET)
        self.assertIs(inlet.intent, PublishIntent.PUBLISH_AS_SURFACE)
        self.assertEqual(inlet.owner, "cfd_lead")
        self.assertEqual(inlet.description, "primary air supply")
        self.assertEqual(inlet.tags, frozenset({"hvac", "reviewed"}))
        self.assertEqual(inlet.color, (0.2, 0.4, 0.8))
        self.assertTrue(inlet.is_critical)

    def test_membership_survives(self):
        restored = from_json(to_json(self.table))
        m = restored.membership(self.inlet.sem_id, self.rev)

        self.assertEqual(m.member_count, 2)
        self.assertIn(TopologicalEntityRef("Cut001", "Face3", "doc"), m.members)
        self.assertAlmostEqual(m.total_area(), 125.0)

    def test_signatures_survive(self):
        restored = from_json(to_json(self.table))
        m = restored.membership(self.inlet.sem_id, self.rev)
        sig = m.signatures["doc#Cut001.Face3"]

        self.assertIs(sig.surface_type, SurfaceType.PLANE)
        self.assertEqual(sig.centroid, (1.0, 2.0, 3.0))
        self.assertEqual(sig.normal, (0.0, 0.0, 1.0))
        self.assertEqual(sig.edge_lengths, (10.0, 20.0, 10.0, 20.0))
        self.assertEqual(sig.parent_volume, self.fluid.sem_id)

    def test_parent_volume_link_survives(self):
        """A cross-reference between regions must survive independently."""
        restored = from_json(to_json(self.table))
        sig = restored.membership(self.inlet.sem_id, self.rev).signatures[
            "doc#Cut001.Face3"
        ]
        self.assertIn(sig.parent_volume, restored.regions)

    def test_locked_state_survives(self):
        """12.4: a reviewed, locked definition must stay locked across a save."""
        self.inlet.lock(owner="cfd_lead")
        restored = from_json(to_json(self.table))
        inlet = restored.get_region(self.inlet.sem_id)

        self.assertTrue(inlet.locked)
        self.assertIs(inlet.review_state, ReviewState.LOCKED)
        with self.assertRaises(PermissionError):
            inlet.rename_display("Sneaky Edit")

    def test_round_trip_is_idempotent(self):
        once = to_json(self.table)
        twice = to_json(from_json(once))
        self.assertEqual(once, twice)

    def test_output_is_deterministic(self):
        """20.5: repeated processing of the same revision must be identical."""
        self.assertEqual(to_json(self.table), to_json(self.table))

    def test_empty_table_round_trips(self):
        restored = from_json(to_json(RegionTable()))
        self.assertEqual(len(restored.regions), 0)


class TestInterfacePairSurvives(_Fixture):
    """BUG-2254: a periodic pairing lived only in memory, so a reopen or a worker mirror dropped it."""

    def setUp(self):
        super().setUp()
        self.side_b = SemanticRegion(sem_id=new_surface_region_id(), names=NameTriple.from_display("Side B"),
                                     role=SemanticRole.PERIODIC_SIDE)
        self.table.add_region(self.side_b)
        self.cyclic = SemanticRegion(
            sem_id=new_interface_id(), names=NameTriple.from_display("Cyclic"),
            intent=PublishIntent.PUBLISH_AS_INTERFACE,
            pair=InterfacePair(side_a=self.inlet.sem_id, side_b=self.side_b.sem_id,
                               parent_a=self.fluid.sem_id, kind="periodic"),
            downstream_interpretation="cyclic")
        self.table.add_region(self.cyclic)

    def test_encode_decode_keeps_the_pair(self):
        restored = from_json(to_json(self.table)).get_region(self.cyclic.sem_id)
        self.assertEqual(restored.pair, self.cyclic.pair)
        self.assertEqual(restored.downstream_interpretation, "cyclic")
        self.assertEqual(to_json(from_json(to_json(self.table))), to_json(self.table))

    def test_worker_mirror_record_keeps_the_pair(self):
        from foamcad.revision.persistence import head_state, restore_head_state
        target = RegionTable()
        restore_head_state(target, head_state(self.table, self.rev), self.rev)
        self.assertEqual(target.get_region(self.cyclic.sem_id).pair, self.cyclic.pair)

    def test_a_file_without_the_key_reads_as_unpaired(self):
        payload = encode(self.table)
        for entry in payload["regions"]:
            entry.pop("pair", None)
            entry.pop("downstream_interpretation", None)
        restored = decode(payload).get_region(self.cyclic.sem_id)
        self.assertIsNone(restored.pair)
        self.assertEqual(restored.downstream_interpretation, "")

    def test_an_unpaired_region_writes_no_key(self):
        entry = next(e for e in encode(self.table)["regions"] if e["sem_id"] == str(self.inlet.sem_id))
        self.assertNotIn("pair", entry)
        self.assertNotIn("downstream_interpretation", entry)


class TestEveryFieldSurvives(unittest.TestCase):
    """BUG-2447: every dataclass field of a region, its pair, refs, signatures and memberships survives
    encode -> decode, compare=False fields included, so a field added later cannot be dropped silently."""

    def _all_set(self):
        from dataclasses import fields
        from foamcad.semantic.region import RegionStatus, RevisionMembership
        rev, fluid, other = new_revision_id(), new_volume_region_id(), new_surface_region_id()
        sig = GeometricSignature(
            surface_type=SurfaceType.CYLINDER, area=12.5, centroid=(1.0, -2.0, 3.5), normal=(0.0, 1.0, 0.0),
            radius=4.25, loop_count=3, edge_count=7, edge_lengths=(1.0, 2.0), parent_body="Body9",
            parent_volume=fluid, neighbor_hashes=("h1", "h2"), bbox=(0.0, 0.0, 0.0, 1.0, 2.0, 3.0),
            mapped_name=";g1;SKT", peers=(("a", 1.0), ("b", 2.0)), origins=("Face4;1f", "^Face2;1f"), alone=True)
        ref = TopologicalEntityRef("Body9", "Face4", "DocA")
        region = SemanticRegion(
            sem_id=new_interface_id(), names=NameTriple.from_display("Cyclic Pair"), role=SemanticRole.INLET,
            intent=PublishIntent.PUBLISH_AS_INTERFACE, review_state=ReviewState.REVIEWED_OK, owner="me",
            description="d", tags=frozenset({"t"}), color=(0.1, 0.2, 0.3),
            pair=InterfacePair(side_a=other, side_b=new_surface_region_id(), parent_a=fluid,
                               parent_b=new_volume_region_id(), kind="periodic",
                               transform={"type": "translational", "separationVector": [1.0, 0.0, 0.0]},
                               match_tolerance=0.01, check={"status": "passed", "revision": "r", "method": "m"},
                               zone=new_volume_region_id(), sector_count=6),
            downstream_interpretation="internal_wall", remainder_of=("Body9",), mesh_patch_type="wall",
            region_type="fluid", inside_point=(1.0, 2.0, 3.0), origin=(0.0, 0.0, 0.0), axis=(0.0, 0.0, 1.0),
            cad={"axis_source": "Hub.Face1"})
        region.locked = True
        table = RegionTable()
        table.add_region(region)
        membership = table.membership(region.sem_id, rev)
        membership.add(ref, sig)
        membership.status = RegionStatus.STALE
        membership.lost = [sig]
        membership.review_before = ReviewState.REVIEWED_OK
        defaults = {SemanticRegion: SemanticRegion(sem_id=new_interface_id(), names=NameTriple.from_display("x")),
                    InterfacePair: InterfacePair(side_a=new_surface_region_id(), side_b=new_surface_region_id()),
                    TopologicalEntityRef: TopologicalEntityRef("", ""),
                    GeometricSignature: GeometricSignature(surface_type=SurfaceType.PLANE, area=0.0,
                                                           centroid=(0.0, 0.0, 0.0)),
                    RevisionMembership: RevisionMembership(sem_id=region.sem_id, revision=rev)}
        built = {SemanticRegion: region, InterfacePair: region.pair, TopologicalEntityRef: ref,
                 GeometricSignature: sig, RevisionMembership: membership}
        for cls, obj in built.items():  # the fixture itself must set every field off its default
            for f in fields(cls):
                if f.name in ("sem_id", "revision"):
                    continue
                self.assertNotEqual(getattr(obj, f.name), getattr(defaults[cls], f.name),
                                    "%s.%s is left at its default in this test; set it" % (cls.__name__, f.name))
        return table, region, membership, ref, sig, rev

    def test_every_field_round_trips(self):
        from dataclasses import fields
        table, region, membership, ref, sig, rev = self._all_set()
        restored = from_json(to_json(table))
        back = restored.get_region(region.sem_id)
        for f in fields(SemanticRegion):
            self.assertEqual(getattr(back, f.name), getattr(region, f.name), "SemanticRegion." + f.name)
        for f in fields(InterfacePair):
            self.assertEqual(getattr(back.pair, f.name), getattr(region.pair, f.name), "InterfacePair." + f.name)
        m = restored.membership(region.sem_id, rev)
        self.assertEqual(m.status, membership.status)
        self.assertEqual((m.lost, m.review_before), (membership.lost, membership.review_before))
        (got_ref,) = m.members
        for f in fields(TopologicalEntityRef):
            self.assertEqual(getattr(got_ref, f.name), getattr(ref, f.name), "TopologicalEntityRef." + f.name)
        got_sig = m.signatures[str(ref)]
        for f in fields(GeometricSignature):
            self.assertEqual(getattr(got_sig, f.name), getattr(sig, f.name), "GeometricSignature." + f.name)

    def test_head_state_after_save_as_names_the_new_document(self):
        """BUG-2436: a memoised ref piece kept the old document name after Save As (document_name is compare=False)."""
        import os
        from foamcad.revision.persistence import _head_state_full, head_state
        table, _region, _m, _ref, _sig, rev = self._all_set()
        bare = SemanticRegion(sem_id=new_surface_region_id(), names=NameTriple.from_display("Bare"))
        table.add_region(bare)  # a member without a signature: only the ref carries the document name
        table.membership(bare.sem_id, rev).add(TopologicalEntityRef("Body9", "Face5", "DocA"))
        old = os.environ.pop("FOAMCAD_VERIFY_INCREMENTAL", None)
        try:
            self.assertEqual(head_state(table, rev), _head_state_full(table, rev))
            table.bind_document("DocB")      # what a Save As / reopen under another name does
            text = head_state(table, rev)
        finally:
            if old is not None:
                os.environ["FOAMCAD_VERIFY_INCREMENTAL"] = old
        self.assertEqual(text, _head_state_full(table, rev))
        self.assertIn("DocB", text)
        self.assertNotIn('"DocA"', text)


class TestLabelIndependence(_Fixture):
    """16.3: identity must not depend on FoamCAD object labels."""

    def test_no_label_field_is_stored(self):
        """A Label is a user-editable UI string. Storing it as identity would
        break every name the first time someone renames a body in the tree."""
        payload = to_json(self.table)
        self.assertNotIn('"label"', payload.lower())

    def test_identity_is_the_semantic_id_not_the_display_name(self):
        """Renaming everything must not change which region is which."""
        original_id = self.inlet.sem_id
        self.inlet.rename_display("Completely Different Label")

        restored = from_json(to_json(self.table))
        region = restored.get_region(original_id)
        self.assertEqual(region.sem_id, original_id)
        self.assertEqual(region.export_name, "main_supply_air_inlet")


class TestSchemaVersioning(_Fixture):
    """16.3: metadata must be migratable."""

    def test_version_is_recorded(self):
        self.assertEqual(encode(self.table)["schema_version"], SCHEMA_VERSION)

    def test_future_version_is_refused_loudly(self):
        payload = encode(self.table)
        payload["schema_version"] = SCHEMA_VERSION + 99

        with self.assertRaises(SchemaVersionError) as ctx:
            decode(payload)
        self.assertIn("newer FoamCAD", str(ctx.exception))

    def test_missing_version_is_refused(self):
        payload = encode(self.table)
        del payload["schema_version"]
        with self.assertRaises(PersistenceError):
            decode(payload)


class TestCorruptionHandling(_Fixture):
    """Silently dropping a region would mean a boundary quietly losing its
    name between save and open. Fail loudly instead."""

    def test_invalid_json_raises(self):
        with self.assertRaises(PersistenceError):
            from_json("{not json")

    def test_dangling_membership_costs_no_other_name(self):
        """F-11-22: the row without its region is left out and reported; it used to refuse every name."""
        payload = encode(self.table)
        lost = str(new_surface_region_id())
        row = {**payload["memberships"][0], "sem_id": lost}
        payload["memberships"].append(row)
        dropped = {}
        self.assertEqual(encode(decode(payload, dropped)), encode(self.table))
        self.assertEqual(list(dropped), [lost])
        self.assertEqual(len(dropped[lost]), len(row["members"]))

    def test_unknown_profile_raises(self):
        payload = encode(self.table)
        payload["regions"][0]["profile_name"] = "no_such_exporter"
        with self.assertRaises(PersistenceError) as ctx:
            decode(payload)
        self.assertIn("unknown exporter profile", str(ctx.exception))

    def test_malformed_semantic_id_raises(self):
        payload = encode(self.table)
        payload["regions"][0]["sem_id"] = "not-an-id"
        with self.assertRaises(ValueError):
            decode(payload)

    def test_non_dict_payload_raises(self):
        with self.assertRaises(PersistenceError):
            decode(["not", "a", "dict"])


class TestRegionOrderSurvives(unittest.TestCase):
    """BUG-2382: regions came back from Undo (and from save/open) in id order. A region id is a ULID whose tail
    is random within a millisecond, so regions created in the same millisecond could come back reordered."""

    def setUp(self):
        self.table, self.head = RegionTable(), new_revision_id()
        # created in this order, in the same millisecond; the later ids sort first
        for name, tail in (("Inlet", b"\xff" * 10), ("Outlet", b"\x80" * 10), ("Wall", b"\x00" * 10)):
            region = SemanticRegion(sem_id=new_surface_region_id(now_ms=1_700_000_000_000, randomness=tail),
                                    names=NameTriple.from_display(name), role=SemanticRole.WALL,
                                    intent=PublishIntent.PUBLISH_AS_SURFACE)
            self.table.add_region(region)
        self.order = [r.names.display_name for r in self.table.regions.values()]
        self.assertEqual(self.order, ["Inlet", "Outlet", "Wall"])
        self.assertNotEqual(sorted(self.table.regions, key=str), list(self.table.regions), "the case is real")

    def test_undo_restores_regions_in_creation_order(self):
        from foamcad.revision.persistence import head_state, restore_head_state

        restored = RegionTable()
        restore_head_state(restored, head_state(self.table, self.head), self.head)
        self.assertEqual([r.names.display_name for r in restored.regions.values()], self.order)

    def test_save_and_open_keep_creation_order(self):
        reopened = from_json(to_json(self.table))
        self.assertEqual([r.names.display_name for r in reopened.regions.values()], self.order)

    def test_the_same_table_still_encodes_to_the_same_bytes(self):
        self.assertEqual(to_json(self.table), to_json(from_json(to_json(self.table))))


if __name__ == "__main__":
    unittest.main(verbosity=2)
