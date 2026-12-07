# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-241: the receipt journal notices its file being deleted, replaced or cut."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent.receipt_journal import (  # noqa: E402
    ReceiptJournal,
    ReceiptJournalCorruptionError,
    ReceiptJournalPoisonedError,
    quarantine_journal,
)


def _commit(journal, request_id):
    journal.prepare(request_id, "fp-" + request_id, "CAD.TEST")
    journal.commit(request_id, "fp-" + request_id, {"id": request_id})


class LiveWriter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "receipts.jsonl"
        self.journal = ReceiptJournal(self.path)
        _commit(self.journal, "one")

    def tearDown(self):
        self.journal.close()
        self.tmp.cleanup()

    def _assert_poisoned(self):
        with self.assertRaises(ReceiptJournalPoisonedError):
            self.journal.prepare("two", "fp-two", "CAD.TEST")
        with self.assertRaises(ReceiptJournalPoisonedError):  # stays poisoned
            self.journal.prepare("three", "fp-three", "CAD.TEST")

    def test_deleted_file_poisons_writer(self):
        self.path.unlink()
        self._assert_poisoned()
        self.assertFalse(self.path.exists(), "the writer must not recreate a deleted journal")

    def test_renamed_away_file_poisons_writer(self):
        os.replace(self.path, self.path.with_name("moved.jsonl"))
        self._assert_poisoned()

    def test_replaced_file_poisons_writer(self):
        data = self.path.read_bytes()
        other = self.path.with_name("other.jsonl")
        other.write_bytes(data)
        os.replace(other, self.path)  # same bytes, different file
        self._assert_poisoned()

    def test_truncated_file_poisons_writer(self):
        with self.path.open("r+b") as stream:
            stream.truncate(10)
        self._assert_poisoned()

    def test_untouched_writer_keeps_working(self):
        for index in range(5):
            _commit(self.journal, f"r{index}")
        self.assertEqual(len(self.journal.receipts), 6)


class ClosedJournal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "receipts.jsonl"
        journal = ReceiptJournal(self.path)
        _commit(journal, "one")
        journal.close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_deleted_closed_journal_fails_closed(self):
        self.path.unlink()
        with self.assertRaises(ReceiptJournalCorruptionError) as caught:
            ReceiptJournal(self.path)
        self.assertIn("missing", str(caught.exception))

    def test_truncated_closed_journal_fails_closed(self):
        self.path.write_bytes(b"")
        with self.assertRaises(ReceiptJournalCorruptionError):
            ReceiptJournal(self.path)
        # a failed open must not rewrite the record and so pass the next time
        with self.assertRaises(ReceiptJournalCorruptionError):
            ReceiptJournal(self.path)

    def test_clean_reopen_keeps_receipts(self):
        journal = ReceiptJournal(self.path)
        self.assertIn("one", journal.receipts)
        _commit(journal, "two")
        journal.close()
        journal = ReceiptJournal(self.path)
        self.assertEqual(set(journal.receipts), {"one", "two"})
        journal.close()

    def test_quarantine_starts_a_new_journal(self):
        self.path.write_bytes(b"")
        moved = quarantine_journal(self.path)
        self.assertTrue(moved.exists())
        journal = ReceiptJournal(self.path)
        self.assertEqual(journal.receipts, {})
        journal.close()

    def test_compaction_keeps_state_consistent(self):
        journal = ReceiptJournal(self.path, max_receipts=2)
        for index in range(20):
            _commit(journal, f"r{index}")
        self.assertIsNone(journal.last_compaction_error)
        journal.close()
        reopened = ReceiptJournal(self.path, max_receipts=2)
        self.assertEqual(list(reopened.receipts), ["r18", "r19"])
        reopened.close()


if __name__ == "__main__":
    unittest.main()
