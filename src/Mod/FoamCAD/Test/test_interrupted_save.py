# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-240: finding and recovering an interrupted document save."""

import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.support.interrupted_save import (  # noqa: E402
    is_complete_document,
    recover,
    scan,
    scan_many,
)


def _fcstd(path, marker):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Document.xml", f"<Document marker='{marker}'/>")
    return path


def _marker(path):
    with zipfile.ZipFile(path) as archive:
        return archive.read("Document.xml").decode()


def _age(path, seconds):
    stamp = time.time() - seconds
    os.utime(path, (stamp, stamp))


class InterruptedSaveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.target = os.path.join(self.dir, "doc.FCStd")

    def tearDown(self):
        self.tmp.cleanup()

    def test_clean_folder_has_nothing(self):
        _fcstd(self.target, "v1")
        self.assertIsNone(scan(self.target))
        self.assertIsNone(scan(os.path.join(self.dir, "absent.FCStd")))

    def test_missing_target_with_uuid_temp_restores_newer_state(self):
        # The ET-23 state: backup + complete stock (36-char UUID) temp, no doc.FCStd.
        _fcstd(os.path.join(self.dir, "doc.20261008-101010.FCBak"), "old")
        temp = _fcstd(os.path.join(self.dir, "doc.FCStd.0f8fad5b-d9cb-469f-a165-70867728950e"), "new")
        found = scan(self.target)
        self.assertEqual(found.state, "missing")
        self.assertEqual(found.source, temp)
        self.assertEqual(recover(found), self.target)
        self.assertIn("new", _marker(self.target))
        self.assertTrue(os.path.exists(os.path.join(self.dir, "doc.20261008-101010.FCBak")))
        self.assertIsNone(scan(self.target))

    def test_missing_target_with_only_new_style_backup_copies_backup(self):
        self.target = os.path.join(self.dir, "doc.foamcad")
        backup = _fcstd(os.path.join(self.dir, "doc.20261008-101010.foamcad.bak"), "old")
        found = scan(self.target)
        self.assertEqual(found.state, "missing")
        recover(found)
        self.assertIn("old", _marker(self.target))
        self.assertTrue(os.path.exists(backup), "recovery never deletes the backup")

    def test_missing_target_with_only_backup_copies_backup(self):
        backup = _fcstd(os.path.join(self.dir, "doc.20261008-101010.FCBak"), "old")
        found = scan(self.target)
        self.assertEqual(found.state, "missing")
        recover(found)
        self.assertIn("old", _marker(self.target))
        self.assertTrue(os.path.exists(backup), "recovery never deletes the backup")

    def test_partial_temp_is_ignored(self):
        _fcstd(self.target, "v1")
        partial = os.path.join(self.dir, "doc.FCStd.1a2b3c4d")
        Path(partial).write_bytes(b"PK\x03\x04 torn")
        self.assertFalse(is_complete_document(partial))
        self.assertIsNone(scan(self.target))

    def test_newer_complete_temp_offers_recovered_copy(self):
        _fcstd(self.target, "v1")
        _age(self.target, 60)
        _fcstd(os.path.join(self.dir, "doc.FCStd.1a2b3c4d"), "v2")
        found = scan(self.target)
        self.assertEqual(found.state, "newer_temp")
        copy = recover(found)
        self.assertNotEqual(copy, self.target)
        self.assertIn("-recovered-", os.path.basename(copy))
        self.assertIn("v2", _marker(copy))
        self.assertIn("v1", _marker(self.target), "the project file is left alone")

    def test_older_temp_is_not_offered(self):
        temp = _fcstd(os.path.join(self.dir, "doc.FCStd.1a2b3c4d"), "v0")
        _age(temp, 60)
        _fcstd(self.target, "v1")
        self.assertIsNone(scan(self.target))

    def test_other_documents_backups_do_not_count(self):
        _fcstd(os.path.join(self.dir, "doc.x.20261008-101010.FCBak"), "other")
        self.assertIsNone(scan(self.target))

    def test_scan_many_skips_duplicates_and_non_fcstd(self):
        _fcstd(os.path.join(self.dir, "doc.20261008-101010.FCBak"), "old")
        found = scan_many([self.target, self.target.upper() if os.name == "nt" else self.target,
                           os.path.join(self.dir, "notes.txt"), ""])
        self.assertEqual(len(found), 1)

    def test_unicode_and_spaces_in_the_path(self):
        folder = os.path.join(self.dir, "sp ace üñï 日本")
        os.makedirs(folder)
        target = os.path.join(folder, "mödel ñame ファイル.FCStd")
        _fcstd(target, "v1")
        _age(target, 60)
        _fcstd(target + ".0a1b2c3d", "v2")
        found = scan(target)
        self.assertEqual(found.state, "newer_temp")
        self.assertIn("v2", _marker(recover(found)))
        self.assertIn("v1", _marker(target))

    def test_failed_copy_leaves_no_partial_and_keeps_every_source(self):
        # disk full while recovering: ENOSPC from the copy; nothing deleted, nothing half-written
        import errno
        from unittest import mock

        _fcstd(self.target, "v1")
        _age(self.target, 60)
        temp = _fcstd(self.target + ".0a1b2c3d", "v2")
        found = scan(self.target)
        with mock.patch("shutil.copy2", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            with self.assertRaises(OSError):
                recover(found)
        self.assertEqual(sorted(os.listdir(self.dir)), sorted(["doc.FCStd", "doc.FCStd.0a1b2c3d"]))
        self.assertTrue(os.path.exists(temp))
        self.assertIn("v2", _marker(recover(scan(self.target))), "recovery succeeds once space is back")

    def test_missing_target_with_only_a_torn_temp_and_no_backup_offers_nothing(self):
        Path(os.path.join(self.dir, "doc.FCStd.1a2b3c4d")).write_bytes(b"PK torn")
        self.assertIsNone(scan(self.target))

    def test_missing_target_prefers_complete_temp_over_a_torn_newer_temp(self):
        _fcstd(os.path.join(self.dir, "doc.20261008-101010.FCBak"), "old")
        good = _fcstd(os.path.join(self.dir, "doc.FCStd.0a1b2c3d"), "new")
        _age(good, 30)
        Path(os.path.join(self.dir, "doc.FCStd.9f8e7d6c")).write_bytes(b"PK torn")
        found = scan(self.target)
        self.assertEqual(found.source, good)
        recover(found)
        self.assertIn("new", _marker(self.target))

    def test_recover_refuses_when_the_target_reappeared(self):
        _fcstd(os.path.join(self.dir, "doc.20261008-101010.FCBak"), "old")
        found = scan(self.target)
        _fcstd(self.target, "user-saved-meanwhile")
        with self.assertRaises(FileExistsError):
            recover(found)
        self.assertIn("user-saved-meanwhile", _marker(self.target))


class BackupMessageTest(unittest.TestCase):
    """BUG-248: a failed backup rename must not claim the file was not saved; the save continues."""

    OLD = b"File not saved: Cannot rename project file to backup file"
    NEW = b"No backup made: cannot rename project file to backup "

    def test_source_and_build_say_no_backup_was_made(self):
        source = Path(__file__).resolve().parents[3] / "App" / "BackupPolicy.cpp"
        text = source.read_bytes()
        self.assertNotIn(self.OLD, text)
        self.assertEqual(text.count(self.NEW), 2)
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from _layout import build_bin  # noqa: PLC0415
        dll = build_bin() / "FoamCADApp.dll"
        if dll.is_file():
            built = dll.read_bytes()
            self.assertFalse(self.OLD in built, f"{dll} is stale: rebuild FoamCADApp")
            self.assertTrue(b"No backup made: cannot rename project file to backup file; saving without a backup"
                            in built, f"{dll} lacks the BUG-248 message")


if __name__ == "__main__":
    unittest.main()
