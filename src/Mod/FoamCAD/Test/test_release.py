# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure FC11 recovery and migration checks."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.release import RecoveryError, RecoveryStore  # noqa: E402
from foamcad.revision.migration import MigrationError, migrate_payload  # noqa: E402
from foamcad.revision.persistence import decode  # noqa: E402
from foamcad.semantic import (  # noqa: E402
    NameTriple,
    PublishIntent,
    RegionTable,
    SemanticRegion,
    SemanticRole,
    new_surface_region_id,
)


class _Document:
    Name = "Duct Model"
    FileName = r"C:\projects\duct.FCStd"

    def __init__(self, payload=b"FCStd recovery payload"):
        self.payload = payload

    def saveCopy(self, path):
        Path(path).write_bytes(self.payload)


class TestRecoveryStore(unittest.TestCase):
    def test_checkpoint_is_hashed_and_restores_to_a_new_file(self):
        with tempfile.TemporaryDirectory() as directory:
            store = RecoveryStore(directory, clock_ns=lambda: 42)
            record = store.checkpoint(_Document(), reason="before migration")
            self.assertEqual(record.sha256, store.list("Duct Model")[0].sha256)
            restored = store.restore(record, Path(directory) / "restored.FCStd")
            self.assertEqual(restored.read_bytes(), b"FCStd recovery payload")

    def test_corruption_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            store = RecoveryStore(directory, clock_ns=lambda: 43)
            record = store.checkpoint(_Document())
            path = store._directory(record.document) / record.file
            path.write_bytes(b"corrupt")
            with self.assertRaisesRegex(RecoveryError, "integrity"):
                store.verify(record)

    def test_retention_is_bounded(self):
        ticks = iter((1, 2, 3))
        with tempfile.TemporaryDirectory() as directory:
            store = RecoveryStore(directory, keep=2, clock_ns=lambda: next(ticks))
            for payload in (b"one", b"two", b"three"):
                store.checkpoint(_Document(payload))
            self.assertEqual([r.created_ns for r in store.list("Duct Model")], [3, 2])

    def test_restore_never_overwrites(self):
        with tempfile.TemporaryDirectory() as directory:
            store = RecoveryStore(directory, clock_ns=lambda: 44)
            record = store.checkpoint(_Document())
            target = Path(directory) / "existing.FCStd"
            target.write_bytes(b"user data")
            with self.assertRaisesRegex(RecoveryError, "overwrite"):
                store.restore(record, target)
            self.assertEqual(target.read_bytes(), b"user data")

    def test_scan_isolates_corrupt_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            store = RecoveryStore(directory, clock_ns=lambda: 45)
            record = store.checkpoint(_Document())
            bad = Path(directory) / "Other" / "broken.json"
            bad.parent.mkdir()
            bad.write_text("{", "utf-8")
            catalog = store.scan()
            self.assertEqual(catalog.records, (record,))
            self.assertEqual(len(catalog.errors), 1)

    def test_pending_compares_source_timestamp_and_watermark(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.FCStd"
            source.write_bytes(b"saved")
            document = _Document()
            document.FileName = str(source)
            future = source.stat().st_mtime_ns + 10_000
            store = RecoveryStore(Path(directory) / "recovery", clock_ns=lambda: future)
            record = store.checkpoint(document)
            self.assertEqual(store.pending().records, (record,))
            self.assertEqual(store.pending(after_ns=0).records, (record,))
            self.assertEqual(store.pending(after_ns=future).records, ())

    def test_pending_watermark_keeps_only_newer_checkpoints(self):
        ticks = iter((100, 200, 300))
        with tempfile.TemporaryDirectory() as directory:
            store = RecoveryStore(directory, keep=3, clock_ns=lambda: next(ticks))
            records = tuple(store.checkpoint(_Document(payload)) for payload in (
                b"one", b"two", b"three",
            ))
            pending = store.pending(after_ns=200)
            self.assertEqual(pending.records, (records[2],))

    def test_unsafe_payload_name_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            store = RecoveryStore(directory, clock_ns=lambda: 46)
            record = store.checkpoint(_Document())
            unsafe = type(record)(**{**record.__dict__, "file": "../escape.FCStd"})
            with self.assertRaisesRegex(RecoveryError, "unsafe"):
                store.verify(unsafe)


class TestMetadataMigration(unittest.TestCase):
    def _legacy_payload(self):
        table = RegionTable()
        region = SemanticRegion(
            sem_id=new_surface_region_id(),
            names=NameTriple.from_display("Main Inlet"),
            role=SemanticRole.INLET,
            intent=PublishIntent.PUBLISH_AS_SURFACE,
        )
        table.add_region(region)
        return {
            "schema_version": 0,
            "regions": [{
                "sem_id": str(region.sem_id),
                "display_name": "Main Inlet",
                "export_name": "main_inlet",
                "role": "inlet",
            }],
            "memberships": [],
        }

    def test_v0_migrates_and_decodes(self):
        legacy = self._legacy_payload()
        migrated = migrate_payload(legacy)
        self.assertEqual(legacy["schema_version"], 0)
        self.assertEqual(migrated["schema_version"], 1)
        restored = decode(legacy)
        self.assertEqual(restored.find_by_export_name("main_inlet").role.value, "inlet")

    def test_unknown_future_schema_is_refused(self):
        with self.assertRaisesRegex(MigrationError, "newer"):
            migrate_payload({"schema_version": 99})

    def test_schema_less_payload_is_not_guessed(self):
        with self.assertRaisesRegex(MigrationError, "integer"):
            migrate_payload(json.loads('{"regions": []}'))


if __name__ == "__main__":
    unittest.main(verbosity=2)
