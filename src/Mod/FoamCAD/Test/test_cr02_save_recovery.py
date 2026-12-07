# SPDX-License-Identifier: LGPL-2.1-or-later
"""CR-02 qualification: crash-safe save, recovery and schema handling (plain CPython).

Acceptance (Plan III.3 CR-02 / Q16): an interrupted save keeps the last valid
file; recovery restores what was saved; older schemas reopen; a newer schema is
refused without touching the stored data; a disk-full or read-only failure
leaves the original intact. The FoamCAD-document half is Test/cr02_save_recovery_check.py.
"""

from __future__ import annotations

import errno
import itertools
import json
import os
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import persistence as workflow_persistence  # noqa: E402
from foamcad.release import model as release_model  # noqa: E402
from foamcad.release.migration import (  # noqa: E402
    MigrationError, MigrationRegistry, MigrationStep, assert_semantic_invariants)
from foamcad.release.recovery import RecoveryError  # noqa: E402
from foamcad.release.recovery_store import RecoveryStore  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.revision import persistence as region_persistence  # noqa: E402
from foamcad.revision.persistence import PersistenceError, SchemaVersionError  # noqa: E402
from foamcad.semantic import (  # noqa: E402
    NameTriple, PublishIntent, RegionTable, SemanticRegion, SemanticRole,
    new_surface_region_id)
from foamcad.support import interrupted_save  # noqa: E402


def _enospc(*_a, **_k):
    raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))


def _fcstd(path: Path, marker: str) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Document.xml", "<Document marker='%s'/>" % marker)
    return path


def _files(folder: Path) -> list:
    return sorted(p.name for p in folder.iterdir())


def _partial_copy(src, dst, *_a, **_k):
    """A copy that wrote some bytes and then ran out of space."""
    Path(dst).write_bytes(Path(src).read_bytes()[:10])
    _enospc()


class _Tmp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)


class AtomicJsonTests(_Tmp):
    """Disk-full / read-only / killed write of a JSON record leaves the original."""

    def setUp(self):
        super().setUp()
        self.path = self.dir / "record.json"
        release_model.atomic_json(self.path, {"v": "original"})
        self.original = self.path.read_bytes()

    def _assert_intact(self):
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(_files(self.dir), ["record.json"], "temporary file left behind")

    def test_disk_full_on_fsync(self):
        with mock.patch.object(release_model.os, "fsync", _enospc), self.assertRaises(OSError):
            release_model.atomic_json(self.path, {"v": "new"})
        self._assert_intact()

    def test_disk_full_on_write(self):
        real = release_model.os.fdopen

        def failing(fd, *a, **k):
            stream = real(fd, *a, **k)
            stream.write = _enospc
            return stream

        with mock.patch.object(release_model.os, "fdopen", failing), self.assertRaises(OSError):
            release_model.atomic_json(self.path, {"v": "new"})
        self._assert_intact()

    def test_read_only_target_replace_refused(self):
        def denied(*_a, **_k):
            raise PermissionError(errno.EACCES, "denied")

        with mock.patch.object(release_model.os, "replace", denied), self.assertRaises(PermissionError):
            release_model.atomic_json(self.path, {"v": "new"})
        self._assert_intact()

    def test_kill_before_replace_leaves_original(self):
        class Killed(BaseException):
            pass

        def kill(*_a, **_k):
            raise Killed

        with mock.patch.object(release_model.os, "replace", kill), self.assertRaises(Killed):
            release_model.atomic_json(self.path, {"v": "new"})
        self._assert_intact()


class InterruptedSaveTests(_Tmp):
    def setUp(self):
        super().setUp()
        self.target = _fcstd(self.dir / "Model.FCStd", "saved")
        os.utime(self.target, (1000, 1000))

    def test_truncated_temp_is_never_offered(self):
        temp = self.dir / "Model.FCStd.0a1b2c3d"
        temp.write_bytes(self.target.read_bytes()[:20])
        self.assertIsNone(interrupted_save.scan(str(self.target)))
        self.assertTrue(self.target.is_file())

    def test_complete_newer_temp_is_copied_beside_not_over_the_project_file(self):
        temp = _fcstd(self.dir / "Model.FCStd.0a1b2c3d", "newer")
        os.utime(temp, (2000, 2000))
        before = self.target.read_bytes()
        found = interrupted_save.scan(str(self.target))
        self.assertEqual(found.state, "newer_temp")
        path = interrupted_save.recover(found)
        self.assertNotEqual(Path(path), self.target)
        self.assertEqual(self.target.read_bytes(), before)
        self.assertTrue(interrupted_save.is_complete_document(path))
        self.assertTrue(temp.is_file(), "recovery must not delete the temp file")

    def test_missing_target_recovers_newest_complete_temp_over_backup(self):
        self.target.unlink()
        backup = _fcstd(self.dir / "Model.20260101-000000.FCBak", "backup")
        bad = self.dir / "Model.FCStd.ffffffff"
        bad.write_bytes(b"PK\x03\x04truncated")
        temp = _fcstd(self.dir / "Model.FCStd.0a1b2c3d", "temp")
        found = interrupted_save.scan(str(self.target))
        self.assertEqual(found.state, "missing")
        self.assertEqual(found.source, str(temp))
        interrupted_save.recover(found)
        with zipfile.ZipFile(self.target) as z:
            self.assertIn("temp", z.read("Document.xml").decode())
        self.assertTrue(backup.is_file())

    def test_missing_target_disk_full_leaves_no_partial_project_file(self):
        self.target.unlink()
        _fcstd(self.dir / "Model.20260101-000000.FCBak", "backup")
        found = interrupted_save.scan(str(self.target))
        with mock.patch.object(interrupted_save.shutil, "copy2", _partial_copy), self.assertRaises(OSError):
            interrupted_save.recover(found)
        self.assertFalse(self.target.exists(), "half-written project file would hide the backup from scan()")
        again = interrupted_save.scan(str(self.target))
        self.assertIsNotNone(again)
        self.assertEqual(again.state, "missing")

    def test_newer_temp_disk_full_leaves_no_partial_recovered_copy(self):
        temp = _fcstd(self.dir / "Model.FCStd.0a1b2c3d", "newer")
        os.utime(temp, (2000, 2000))
        found = interrupted_save.scan(str(self.target))
        before = _files(self.dir)
        with mock.patch.object(interrupted_save.shutil, "copy2", _partial_copy), self.assertRaises(OSError):
            interrupted_save.recover(found)
        self.assertEqual(_files(self.dir), before)


class RecoveryStoreFailureTests(_Tmp):
    def setUp(self):
        super().setUp()
        ticks = itertools.count(1_000_000_000_000)
        self.store = RecoveryStore(self.dir / "rec", keep=3, clock_ns=lambda: next(ticks))
        self.doc = self._doc("Model", b"geometry-1")

    @staticmethod
    def _doc(label, content, fail=None):
        def save(path):
            Path(path).write_bytes(content[:4] if fail else content)
            if fail:
                fail()

        return types.SimpleNamespace(Label=label, Name=label, FileName="", saveCopy=save)

    def _folder(self):
        return self.dir / "rec" / "Model"

    def test_checkpoint_roundtrip_restores_bytes_and_never_overwrites(self):
        record = self.store.checkpoint(self.doc)
        out = self.store.restore(record, self.dir / "restored.FCStd")
        self.assertEqual(out.read_bytes(), b"geometry-1")
        with self.assertRaises(RecoveryError):
            self.store.restore(record, out)

    def test_disk_full_during_save_copy_keeps_previous_checkpoint_and_leaves_no_orphan(self):
        good = self.store.checkpoint(self.doc)
        before = _files(self._folder())
        with self.assertRaises(OSError):
            self.store.checkpoint(self._doc("Model", b"geometry-2", fail=_enospc))
        self.assertEqual(self.store.list("Model"), (good,))
        self.store.verify(good)
        self.assertEqual(_files(self._folder()), before, "partial payload left in the recovery folder")

    def test_disk_full_writing_record_keeps_previous_checkpoint(self):
        good = self.store.checkpoint(self.doc)
        with mock.patch("foamcad.release.recovery_store.atomic_json", _enospc), self.assertRaises(OSError):
            self.store.checkpoint(self._doc("Model", b"geometry-2"))
        self.assertEqual(self.store.list("Model"), (good,))
        self.assertEqual(self.store.verify(good).read_bytes(), b"geometry-1")

    def test_async_failure_is_reported_not_raised(self):
        seen = []
        self.assertTrue(self.store.checkpoint_async(self.doc, on_done=lambda r, e: seen.append((r, e))))
        self.assertTrue(self.store.flush(10))
        self.assertIsNone(seen[0][1])
        with mock.patch("foamcad.release.recovery_store.atomic_json", _enospc):
            self.assertTrue(self.store.checkpoint_async(
                self._doc("Model", b"x"), on_done=lambda r, e: seen.append((r, e))))
            self.assertTrue(self.store.flush(10))
        self.assertIsNone(seen[1][0])
        self.assertIsInstance(seen[1][1], OSError)

    def test_truncated_payload_is_refused_by_verify(self):
        record = self.store.checkpoint(self.doc)
        payload = self._folder() / record.file
        payload.write_bytes(payload.read_bytes()[:3])
        with self.assertRaises(RecoveryError):
            self.store.verify(record)
        with self.assertRaises(RecoveryError):
            self.store.restore(record, self.dir / "out.FCStd")
        self.assertFalse((self.dir / "out.FCStd").exists())

    def test_corrupt_metadata_does_not_hide_other_checkpoints(self):
        good = self.store.checkpoint(self.doc)
        (self._folder() / "1.json").write_text("{not json")
        catalog = self.store.scan()
        self.assertEqual(catalog.records, (good,))
        self.assertEqual(len(catalog.errors), 1)

    def test_restore_disk_full_leaves_no_partial_destination(self):
        record = self.store.checkpoint(self.doc)
        destination = self.dir / "restored.FCStd"
        with mock.patch("foamcad.release.recovery_store.shutil.copy2", _partial_copy), self.assertRaises(OSError):
            self.store.restore(record, destination)
        self.assertFalse(destination.exists(), "half-written restore would block the retry (never overwrites)")

    # PLAN-015 N9-03b: autosave injections the store must survive.
    def test_a_failed_record_write_leaves_no_orphan_payload(self):
        good = self.store.checkpoint(self.doc)
        before = _files(self._folder())
        with mock.patch("foamcad.release.recovery_store.atomic_json", _enospc), self.assertRaises(OSError):
            self.store.checkpoint(self._doc("Model", b"geometry-2"))
        self.assertEqual(self.store.list("Model"), (good,))
        self.assertEqual(_files(self._folder()), before, "a payload that no record names is never cleaned up")

    def test_old_unrecorded_payloads_from_a_killed_autosave_are_swept(self):
        self.store.checkpoint(self.doc)
        stale = self._folder() / "5.FCStd"
        stale_tmp = self._folder() / "6.FCStd.tmp123"
        fresh = self._folder() / "7.FCStd"  # a worker may still be about to record this one
        for path in (stale, stale_tmp, fresh):
            path.write_bytes(b"torn")
        old = 1_000_000_000
        for path in (stale, stale_tmp):
            os.utime(path, (old, old))
        self.store.checkpoint(self._doc("Model", b"geometry-2"))
        names = _files(self._folder())
        self.assertNotIn("5.FCStd", names)
        self.assertNotIn("6.FCStd.tmp123", names)
        self.assertIn("7.FCStd", names)
        self.assertEqual(len(self.store.list("Model")), 2)

    def test_retention_is_per_source_so_two_files_with_one_label_do_not_evict_each_other(self):
        store = RecoveryStore(self.dir / "rec2", keep=1, clock_ns=itertools.count(5_000_000_000_000).__next__)

        def doc(name, path, content):
            def save(target):
                Path(target).write_bytes(content)
            return types.SimpleNamespace(Label="Part", Name=name, FileName=path, saveCopy=save)

        first = store.checkpoint(doc("Part", str(self.dir / "a" / "Part.FCStd"), b"alpha"))
        second = store.checkpoint(doc("Part1", str(self.dir / "b" / "Part.FCStd"), b"bravo"))
        self.assertEqual(store.verify(first).read_bytes(), b"alpha", "document A lost its only checkpoint to B")
        self.assertEqual(store.verify(second).read_bytes(), b"bravo")

    def test_mark_recovered_retires_that_source_only(self):
        store = RecoveryStore(self.dir / "rec3", keep=5, clock_ns=itertools.count(7_000_000_000_000).__next__)

        def doc(name, path, content):
            def save(target):
                Path(target).write_bytes(content)
            return types.SimpleNamespace(Label=name, Name=name, FileName=path, saveCopy=save)

        a1 = store.checkpoint(doc("A", "", b"a1"))
        a2 = store.checkpoint(doc("A", "", b"a2"))
        b1 = store.checkpoint(doc("B", "", b"b1"))
        fresh = RecoveryStore(self.dir / "rec3", keep=5)  # the next session
        self.assertEqual({r.file for r in fresh.pending().records}, {a1.file, a2.file, b1.file})
        fresh.mark_recovered(a2, str(self.dir / "A-recovered.FCStd"))
        left = fresh.pending().records
        self.assertEqual([r.file for r in left], [b1.file], "restoring A must not hide B (or leave A's older ones)")


def _region_table():
    table = RegionTable()
    table.add_region(SemanticRegion(
        sem_id=new_surface_region_id(), names=NameTriple.from_display("Main Inlet"),
        role=SemanticRole.INLET, intent=PublishIntent.PUBLISH_AS_SURFACE))
    return table


class SchemaTests(_Tmp):
    def test_region_metadata_newer_schema_refused_and_stored_text_untouched(self):
        payload = json.loads(region_persistence.to_json(_region_table()))
        payload["schema_version"] = region_persistence.SCHEMA_VERSION + 1
        stored = json.dumps(payload)
        doc = types.SimpleNamespace(**{region_persistence.DOCUMENT_PROPERTY: stored})
        with self.assertRaises(SchemaVersionError):
            region_persistence.load_from_document(doc)
        self.assertEqual(getattr(doc, region_persistence.DOCUMENT_PROPERTY), stored)

    def test_region_metadata_malformed_version_is_a_persistence_error(self):
        for bad in ("2", None, 2.5, [1], {}):
            payload = json.loads(region_persistence.to_json(_region_table()))
            payload["schema_version"] = bad
            with self.subTest(version=bad), self.assertRaises(PersistenceError):
                region_persistence.decode(payload)

    def test_region_metadata_v0_fixture_reopens_with_conservative_defaults(self):
        payload = json.loads(region_persistence.to_json(_region_table()))
        payload["schema_version"] = 0
        for region in payload["regions"]:
            region.pop("intent", None)
            region.pop("review_state", None)
        restored = region_persistence.decode(payload)
        (region,) = restored.regions.values()
        self.assertEqual(region.display_name, "Main Inlet")
        self.assertIs(region.intent, PublishIntent.AUTHORING_GEOMETRY)

    def _workflow_payload(self):
        facade = types.SimpleNamespace(document=None, _graph=RevisionGraph(), journal=OperationJournal())
        payload = workflow_persistence.snapshot(facade)
        return json.loads(workflow_persistence._dumps(payload))

    def test_workflow_v1_roundtrips(self):
        graph, journal = workflow_persistence.restore(self._workflow_payload())
        self.assertEqual(len(journal), 0)
        self.assertIn(graph.head, graph)

    def test_workflow_newer_or_malformed_schema_refused_and_property_untouched(self):
        payload = self._workflow_payload()
        for bad in (2, 99, "2", None, 0):
            payload["schema_version"] = bad
            stored = json.dumps(payload)
            doc = types.SimpleNamespace(**{workflow_persistence.PROPERTY: stored})
            with self.subTest(version=bad), self.assertRaises(ValueError):
                workflow_persistence.load_from_document(doc)
            self.assertEqual(getattr(doc, workflow_persistence.PROPERTY), stored)

    def test_workflow_truncated_property_is_refused(self):
        text = json.dumps(self._workflow_payload())
        doc = types.SimpleNamespace(**{workflow_persistence.PROPERTY: text[: len(text) // 2]})
        with self.assertRaises(ValueError):
            workflow_persistence.load_from_document(doc)


class MigrationFixtureTests(unittest.TestCase):
    SCHEMA = "foamcad.cr02-fixture"

    def _registry(self):
        registry = MigrationRegistry()

        def to_v2(value):
            value = dict(value)
            value["schema_version"] = 2
            value["units"] = value.get("units", "mm")
            return value

        registry.register(MigrationStep(self.SCHEMA, 1, 2, "add-units", to_v2))
        return registry

    def _v1(self):
        return {"schema": self.SCHEMA, "schema_version": 1, "document_id": "doc-1",
                "source_revision": "rev-1", "regions": [{"sem_id": "r1"}, {"sem_id": "r2"}]}

    def test_older_fixture_upgrades_with_identity_preserved_and_backup_kept(self):
        original = self._v1()
        result = self._registry().migrate(original, schema=self.SCHEMA, target=2)
        self.assertEqual(result.value["schema_version"], 2)
        self.assertEqual(result.value["units"], "mm")
        self.assertEqual(assert_semantic_invariants(original, result.value), ())
        self.assertEqual(result.backup, original)
        self.assertEqual(original["schema_version"], 1, "input mutated")

    def test_newer_than_target_refuses_without_changing_input(self):
        newer = dict(self._v1(), schema_version=3)
        before = json.dumps(newer, sort_keys=True)
        with self.assertRaises(MigrationError):
            self._registry().migrate(newer, schema=self.SCHEMA, target=2)
        self.assertEqual(json.dumps(newer, sort_keys=True), before)

    def test_gap_in_chain_refuses(self):
        with self.assertRaises(MigrationError):
            self._registry().migrate(self._v1(), schema=self.SCHEMA, target=3)


if __name__ == "__main__":
    unittest.main()
