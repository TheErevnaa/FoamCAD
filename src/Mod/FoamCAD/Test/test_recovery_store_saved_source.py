"""Saved work must not be offered again as crash recovery."""
import os
from pathlib import Path
import tempfile
import types
import unittest
from foamcad.release.recovery_store import RecoveryStore


class SavedSourceRecoveryTests(unittest.TestCase):
    def test_newer_native_save_retires_candidate_without_deleting_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'model.FCStd'
            source.write_bytes(b'original')
            os.utime(source, ns=(1000000000, 1000000000))
            doc = types.SimpleNamespace(Label='Model', FileName=str(source),
                saveCopy=lambda path: Path(path).write_bytes(b'checkpoint'))
            store = RecoveryStore(root / 'recovery', clock_ns=lambda: 2000000000)
            record = store.checkpoint(doc)
            self.assertEqual(store.pending().records, (record,))
            source.write_bytes(b'saved later')
            os.utime(source, ns=(3000000000, 3000000000))
            self.assertEqual(store.pending().records, ())
            self.assertTrue(store.verify(record).is_file())
            source.unlink()
            self.assertEqual(store.pending().records, (record,))

    def test_successful_save_as_retires_exact_checkpoint_without_deleting_it(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old_source = root / 'old.FCStd'
            old_source.write_bytes(b'old')
            doc = types.SimpleNamespace(Label='Model', FileName=str(old_source),
                saveCopy=lambda path: Path(path).write_bytes(b'checkpoint'))
            ticks = iter((10_000_000_000_000_000_000, 10_000_000_000_000_000_001))
            store = RecoveryStore(root / 'recovery', clock_ns=lambda: next(ticks))
            old_record = store.checkpoint(doc)

            new_source = root / 'renamed.FCStd'
            new_source.write_bytes(b'saved checkpoint contents')
            doc.FileName = str(new_source)
            self.assertEqual(store.retire(doc, saved_path=str(new_source)), 1)
            self.assertEqual(store.pending().records, ())
            self.assertTrue(store.verify(old_record).is_file())

            # Reopening the saved file does not revive the stale checkpoint,
            # while a later unsaved edit receives a new recoverable identity.
            reopened = types.SimpleNamespace(Label='Model', FileName=str(new_source),
                saveCopy=lambda path: Path(path).write_bytes(b'later edit'))
            new_record = store.checkpoint(reopened)
            self.assertEqual(store.pending().records, (new_record,))

    def test_failed_save_does_not_retire_without_success_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            doc = types.SimpleNamespace(Label='Model', FileName=str(root / 'old.FCStd'),
                saveCopy=lambda path: Path(path).write_bytes(b'checkpoint'))
            store = RecoveryStore(root / 'recovery', clock_ns=lambda: 100)
            record = store.checkpoint(doc)
            # A save attempt alone does not touch the store. The GUI observer
            # calls retire only from slotFinishSaveDocument.
            self.assertEqual(store.pending().records, (record,))

    def test_same_label_documents_retire_only_the_saving_documents_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ticks = iter((100, 200))
            store = RecoveryStore(root / 'recovery', clock_ns=lambda: next(ticks))
            first = types.SimpleNamespace(Name='First', Label='Shared', FileName='',
                saveCopy=lambda path: Path(path).write_bytes(b'first'))
            second = types.SimpleNamespace(Name='Second', Label='Shared', FileName='',
                saveCopy=lambda path: Path(path).write_bytes(b'second'))
            first_record = store.checkpoint(first)
            second_record = store.checkpoint(second)

            self.assertEqual(store.retire(first, saved_path=str(root / 'first.FCStd')), 1)
            self.assertEqual(store.pending().records, (second_record,))
            self.assertTrue(store.verify(first_record).is_file())
            self.assertTrue(store.verify(second_record).is_file())

    def test_forgotten_programmatic_document_remains_recoverable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            doc = types.SimpleNamespace(Name='Programmatic', Label='Model', FileName='',
                saveCopy=lambda path: Path(path).write_bytes(b'checkpoint'))
            store = RecoveryStore(root / 'recovery', clock_ns=lambda: 100)
            record = store.checkpoint(doc)
            store.forget(doc)
            self.assertEqual(store.pending().records, (record,))
            self.assertEqual(store.retire(doc), 0)

    def test_prior_session_content_equivalent_source_can_retire_after_save_as(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'old.FCStd'
            source.write_bytes(b'same content')
            os.utime(source, ns=(100, 100))
            original = types.SimpleNamespace(Name='Original', Label='Model',
                FileName=str(source),
                saveCopy=lambda path: Path(path).write_bytes(b'same content'))
            first = RecoveryStore(root / 'recovery', clock_ns=lambda: 200)
            record = first.checkpoint(original)

            restarted = RecoveryStore(root / 'recovery')
            reopened = types.SimpleNamespace(Name='Reopened', Label='Model',
                FileName=str(source))
            self.assertEqual(restarted.associate_source(reopened), 1)
            reopened.FileName = str(root / 'renamed.FCStd')
            self.assertEqual(restarted.retire(reopened, saved_path=reopened.FileName), 1)
            self.assertEqual(restarted.pending().records, ())
            self.assertTrue(restarted.verify(record).is_file())

    def test_prior_session_newer_unsaved_payload_is_not_retired_by_save_as(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'old.FCStd'
            source.write_bytes(b'older saved content')
            os.utime(source, ns=(100, 100))
            original = types.SimpleNamespace(Name='Original', Label='Model',
                FileName=str(source),
                saveCopy=lambda path: Path(path).write_bytes(b'newer unsaved work'))
            first = RecoveryStore(root / 'recovery', clock_ns=lambda: 200)
            record = first.checkpoint(original)

            restarted = RecoveryStore(root / 'recovery')
            reopened = types.SimpleNamespace(Name='Reopened', Label='Model',
                FileName=str(source))
            self.assertEqual(restarted.associate_source(reopened), 0)
            reopened.FileName = str(root / 'renamed.FCStd')
            self.assertEqual(restarted.retire(reopened, saved_path=reopened.FileName), 0)
            self.assertEqual(restarted.pending().records, (record,))

    def test_prior_session_association_preserves_same_label_other_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first_source = root / 'first.FCStd'
            second_source = root / 'second.FCStd'
            first_source.write_bytes(b'first')
            second_source.write_bytes(b'second')
            os.utime(first_source, ns=(100, 100))
            os.utime(second_source, ns=(100, 100))
            ticks = iter((200, 300))
            original = RecoveryStore(root / 'recovery', clock_ns=lambda: next(ticks))
            first_doc = types.SimpleNamespace(Name='First', Label='Shared',
                FileName=str(first_source),
                saveCopy=lambda path: Path(path).write_bytes(b'first'))
            second_doc = types.SimpleNamespace(Name='Second', Label='Shared',
                FileName=str(second_source),
                saveCopy=lambda path: Path(path).write_bytes(b'second'))
            first_record = original.checkpoint(first_doc)
            second_record = original.checkpoint(second_doc)

            restarted = RecoveryStore(root / 'recovery')
            reopened = types.SimpleNamespace(Name='Reopened', Label='Shared',
                FileName=str(first_source))
            self.assertEqual(restarted.associate_source(reopened), 1)
            self.assertEqual(restarted.retire(reopened), 1)
            self.assertEqual(restarted.pending().records, (second_record,))
            self.assertTrue(restarted.verify(first_record).is_file())


    def test_scan_reuses_unchanged_metadata_and_rereads_a_rewritten_file(self):
        # PLAN-027 X-H1: a document open scanned the whole store on the GUI thread, parsing every metadata file.
        from unittest import mock
        import foamcad.release.recovery_store as rs
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            doc = types.SimpleNamespace(Label='Model', FileName='',
                saveCopy=lambda path: Path(path).write_bytes(b'checkpoint'))
            store = RecoveryStore(root / 'recovery', clock_ns=lambda: 100)
            record = store.checkpoint(doc)
            self.assertEqual(store.scan().records, (record,))
            with mock.patch.object(rs, 'load_json', side_effect=AssertionError('re-parsed')):
                self.assertEqual(store.scan().records, (record,))
            metadata = next((root / 'recovery').glob('*/*.json'))
            text = metadata.read_text(encoding='utf-8').replace('"Model"', '"Renamed"')
            metadata.write_text(text + ' ', encoding='utf-8')
            self.assertEqual(store.scan().records[0].document, 'Renamed')

    def test_associate_source_hashes_only_a_named_source(self):
        from unittest import mock
        import foamcad.release.recovery_store as rs
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            other = root / 'other.FCStd'
            other.write_bytes(b'other')
            doc = types.SimpleNamespace(Label='Model', FileName=str(other),
                saveCopy=lambda path: Path(path).write_bytes(b'checkpoint'))
            store = RecoveryStore(root / 'recovery', clock_ns=lambda: 100)
            store.checkpoint(doc)
            source = root / 'unnamed.FCStd'
            source.write_bytes(b'unnamed')
            fresh = types.SimpleNamespace(Label='Fresh', FileName=str(source))
            with mock.patch.object(rs, 'digest_file', side_effect=AssertionError('hashed')):
                self.assertEqual(store.associate_source(fresh, str(source)), 0)

if __name__ == '__main__':
    unittest.main()
