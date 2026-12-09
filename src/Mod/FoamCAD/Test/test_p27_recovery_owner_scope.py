# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3611 / BUG-3970 / BUG-3566 / BUG-3584: a new window offered other running windows' live documents.

RecoveryStore.pending() had no notion of the process that wrote a checkpoint, so every window started
while others held unsaved work listed their autosaves as crashed (18 documents in BUG-3970,
'Recovery available (264)' in BUG-3611). Each record now names its owner process; a checkpoint whose
owner still runs is not offered by another process. A dead owner, a reused pid and an old record
without an owner are offered as before.
"""
import os
import tempfile
import types
import unittest
from pathlib import Path

from foamcad.release import recovery_store
from foamcad.release.recovery_store import RecoveryStore, owner_alive, process_token


def _doc(root, label):
    return types.SimpleNamespace(Label=label, FileName="",
                                 saveCopy=lambda path: Path(path).write_bytes(b"work of " + label.encode()))


class RecoveryOwnerScope(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "Recovery"
        self.running = {"111:5"}

    def _store(self, owner):
        return RecoveryStore(self.root, clock_ns=iter(range(10**18, 10**18 + 100)).__next__,
                             owner=owner, alive=lambda token: token in self.running)

    def test_live_other_window_is_not_offered(self):
        record = self._store("111:5").checkpoint(_doc(self.root, "Other"))
        self.assertEqual(record.owner, "111:5")
        self.assertEqual(self._store("222:7").pending().records, ())

    def test_dead_owner_is_offered(self):
        record = self._store("333:9").checkpoint(_doc(self.root, "Crashed"))
        self.assertEqual(self._store("222:7").pending().records, (record,))

    def test_own_records_and_legacy_records_are_offered(self):
        own = self._store("222:7")
        record = own.checkpoint(_doc(self.root, "Mine"))
        self.assertEqual(own.pending().records, (record,))
        legacy = RecoveryStore(self.root, owner="", alive=lambda token: True)
        old = legacy.checkpoint(_doc(self.root, "Old"))
        self.assertEqual(old.owner, "")
        self.assertIn(old, self._store("222:7").pending().records)

    def test_metadata_without_owner_still_loads(self):
        record = self._store("333:9").checkpoint(_doc(self.root, "Crashed"))
        data = record.to_dict()
        data.pop("owner")
        self.assertEqual(recovery_store.CheckpointRecord(**data).owner, "")


class ProcessToken(unittest.TestCase):
    def test_this_process_is_alive_and_a_reused_pid_is_not(self):
        token = process_token()
        pid, start = token.split(":")
        self.assertEqual(int(pid), os.getpid())
        self.assertTrue(owner_alive(token))
        if int(start):
            self.assertFalse(owner_alive("%s:%d" % (pid, int(start) + 1)))

    def test_garbage_token_is_not_alive(self):
        self.assertFalse(owner_alive("not-a-token"))


class NativeDialogDefault(unittest.TestCase):
    """BUG-3970: in the native Document Recovery dialog a stray Enter started recovery of every entry."""

    def test_cancel_is_the_default_button(self):
        text = (Path(__file__).resolve().parents[3] / "Gui" / "DocumentRecovery.cpp").read_text(encoding="utf-8")
        self.assertIn("button(QDialogButtonBox::Cancel)->setDefault(true)", text)
        self.assertIn("button(QDialogButtonBox::Ok)->setAutoDefault(false)", text)

    def test_project_check_uses_the_full_path(self):
        """BUG-4289: isValidProject() opened the bare file name relative to the working directory, so an intact
        file reopened after a hang restart was listed as "Original file corrupted"; a stored Corrupted is rechecked."""
        text = (Path(__file__).resolve().parents[3] / "Gui" / "DocumentRecovery.cpp").read_text(encoding="utf-8")
        body = text[text.index("bool DocumentRecoveryPrivate::isValidProject"):]
        body = body[:body.index("\n}\n")]
        self.assertNotIn("fi.fileName()", body)
        # F10: an encrypted .foamcad is checked through a decrypted copy; otherwise the full path itself
        self.assertIn("plain.empty() ? fi.absoluteFilePath()", body)
        self.assertIn("plainArchiveCopy(fi.absoluteFilePath()", body)
        self.assertIn("zipDataIsValid(zipPath)", body)
        self.assertIn("xmlFilesAreValid(zipPath)", body)
        info = text[text.index("DocumentRecoveryPrivate::getRecoveryInfo(const QFileInfo& fi) const"):]
        info = info[:info.index("\n}\n")]
        self.assertNotIn('status == QLatin1String("Corrupted")', info)


def _recovery_source():
    return (Path(__file__).resolve().parents[3] / "Gui" / "DocumentRecovery.cpp").read_text(encoding="utf-8")


def _body(text, signature):
    body = text[text.index(signature):]
    return body[:body.index("\n}\n")]


class NativeLockScan(unittest.TestCase):
    """BUG-4300: a lock was skipped when its name merely contained this instance's pid."""

    def test_lock_pid_is_compared_exactly(self):
        body = _body(_recovery_source(), "void DocumentRecoveryHandler::checkForPreviousCrashes(")
        self.assertNotIn("indexOf(pid)", body)
        self.assertIn("bn.mid(lockPrefix.length()) != pid", body)
        self.assertIn("exeName + QLatin1Char('_')", body)


class NativeEmptyDirSweep(unittest.TestCase):
    """BUG-4301: empty, lock-less FoamCAD_Doc_* folders were never removed (17 on ERE-3)."""

    def setUp(self):
        text = _recovery_source()
        self.finder = _body(text, "bool DocumentRecoveryFinder::checkForPreviousCrashes(bool requested)")
        self.sweep = _body(text, "void DocumentRecoveryFinder::removeOrphanedEmptyDirs()")

    def test_sweep_runs_at_startup_scan_only(self):
        self.assertIn("removeOrphanedEmptyDirs();", self.finder)
        self.assertLess(self.finder.index("handler.checkForPreviousCrashes("),
                        self.finder.index("removeOrphanedEmptyDirs();"))
        header = (Path(__file__).resolve().parents[3] / "Gui" / "DocumentRecovery.h").read_text(encoding="utf-8")
        self.assertIn("void removeOrphanedEmptyDirs();", header)

    def test_sweep_guards(self):
        s = self.sweep
        self.assertIn('exeName + QStringLiteral("_Doc_*")', s)
        # the pid is the last name section, must be a number and not this instance's
        self.assertIn("section(QLatin1Char('_'), -1)", s)
        self.assertIn("!isNumber || pid == ownPid", s)
        # a lock file for that pid keeps the folder (running or crashed instance)
        self.assertIn('tmp.exists(exeName + QLatin1Char(\'_\') + pid + QStringLiteral(".lock"))', s)
        # any entry, hidden or system included, keeps the folder
        self.assertIn("QDir::AllEntries | QDir::NoDotAndDotDot | QDir::Hidden | QDir::System", s)
        self.assertIn("!doc_dir.entryList().isEmpty()", s)
        # a lock-less headless instance: only folders untouched for a day
        self.assertIn("24 * 3600", s)
        self.assertIn("modified.secsTo(now) < minimumAgeSecs", s)
        # rmdir only (never a recursive removal)
        self.assertIn("tmp.rmdir(it.fileName())", s)
        self.assertNotIn("removeRecursively", s)
        self.assertNotIn("clearDirectory", s)
        # guards come before the removal
        for guard in ("pid == ownPid", ".lock", "entryList().isEmpty()", "minimumAgeSecs)"):
            self.assertLess(s.index(guard), s.index("tmp.rmdir("), guard)

    def test_cleanup_button_does_not_sweep(self):
        """The Cleanup button does not run the sweep."""
        text = _recovery_source()
        self.assertNotIn("removeOrphanedEmptyDirs", _body(text, "void DocumentRecovery::onButtonCleanupClicked()"))
        self.assertEqual(text.count("removeOrphanedEmptyDirs"), 2)


class NativeLater(unittest.TestCase):
    """BUG-3611 (owner decision 2026-11-30): Cancel is "Later"; deferred entries do not reopen the dialog at start."""

    def setUp(self):
        self.text = _recovery_source()

    def test_cancel_reads_later(self):
        body = _body(self.text, "DocumentRecovery::DocumentRecovery(const QList<QFileInfo>& dirs, QWidget* parent)")
        self.assertIn('button(QDialogButtonBox::Cancel)->setText(tr("Later"))', body)
        self.assertIn("button(QDialogButtonBox::Cancel)->setDefault(true)", body)

    def test_later_marks_listed_entries_deferred(self):
        body = _body(self.text, "void DocumentRecovery::reject()")
        self.assertIn("if (!d->recovered)", body)
        self.assertIn("info.deferred = true;", body)
        self.assertIn("d->writeRecoveryInfo(info);", body)
        self.assertIn("QDialog::reject();", body)
        self.assertNotIn("clearDirectory", body)  # data is kept
        close = _body(self.text, "void DocumentRecovery::closeEvent(QCloseEvent* e)")
        self.assertIn("reject();", close)

    def test_marker_is_written_read_and_kept(self):
        write = _body(self.text, "void DocumentRecoveryPrivate::writeRecoveryInfo(")
        self.assertIn('"  <Deferred>1</Deferred>\\n"', write)
        self.assertLess(write.index("<FileName>"), write.index("<Deferred>"))
        self.assertLess(write.index("<Deferred>"), write.index("</AutoRecovery>"))
        info = _body(self.text, "DocumentRecoveryPrivate::getRecoveryInfo(const QFileInfo& fi) const")
        self.assertIn('cfg.value(QStringLiteral("Deferred")) == QLatin1String("1")', info)
        # read before the status checks rewrite the file, so the Overage/Corrupted rewrite keeps it
        self.assertLess(info.index("info.deferred ="), info.index("writeRecoveryInfo(info)"))
        read = _body(self.text, "DocumentRecoveryPrivate::readXmlFile(const QString& fn) const")
        self.assertIn('filter << QStringLiteral("Deferred");', read)

    def test_startup_never_opens_the_dialog(self):
        """BUG-4653 (owner 2026-12-09): only a request runs the dialog; at start-up a new entry is kept as "Later"
        keeps it (deferred), so the status button offers it."""
        show = _body(self.text, "bool DocumentRecoveryFinder::showRecoveryDialogIfNeeded(bool requested)")
        self.assertIn("if (dlg.foundDocuments() && requested) {", show)
        self.assertEqual(show.count("dlg.exec();"), 1)
        self.assertLess(show.index("dlg.exec();"), show.index("else if (dlg.foundDocuments()) {"))
        self.assertLess(show.index("if (dlg.foundNewDocuments()) {"), show.index("dlg.reject();"))
        new = _body(self.text, "bool DocumentRecovery::foundNewDocuments() const")
        self.assertIn("if (!info.deferred)", new)
        header = (Path(__file__).resolve().parents[3] / "Gui" / "DocumentRecovery.h").read_text(encoding="utf-8")
        self.assertIn("bool checkForPreviousCrashes(bool requested = false);", header)
        self.assertIn("void reject() override;", header)

    def test_recover_clears_and_cleanup_skips_the_marker(self):
        accept = _body(self.text, "void DocumentRecovery::accept()")
        self.assertLess(accept.index("info.deferred = false;"), accept.index("transDir.rename(xfi.absoluteFilePath()"))
        cleanup = _body(self.text, "void DocumentRecovery::onButtonCleanupClicked()")
        self.assertLess(cleanup.index("recoveryInfo.clear();"), cleanup.index("reject();"))

    def test_status_button_command(self):
        commands = (Path(__file__).resolve().parents[3] / "Gui" / "CommandDoc.cpp").read_text(encoding="utf-8")
        body = _body(commands, "void StdCmdDocumentRecovery::activated(int iMsg)")
        self.assertIn("finder.checkForPreviousCrashes(true)", body)
        self.assertIn('Command("Std_DocumentRecovery")', commands)
        self.assertIn("rcCmdMgr.addCommand(new StdCmdDocumentRecovery());", commands)


if __name__ == "__main__":
    unittest.main()
