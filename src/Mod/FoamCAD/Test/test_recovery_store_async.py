# SPDX-License-Identifier: LGPL-2.1-or-later
"""Autosave checkpoints off the GUI thread: only saveCopy stays on it, and recovery stays correct."""
import itertools
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from foamcad.release import recovery_store
from foamcad.release.recovery_store import RecoveryStore


def _doc(label="Model", on_save=None, source=""):
    threads = []

    def save(path):
        threads.append(threading.get_ident())
        Path(path).write_bytes(b"checkpoint " + label.encode())
        if on_save:
            on_save()

    return types.SimpleNamespace(Label=label, Name=label, FileName=source, saveCopy=save, save_threads=threads)


class AsyncCheckpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        ticks = itertools.count(1_000_000_000_000)
        self.store = RecoveryStore(Path(self.tmp.name) / "rec", keep=2, clock_ns=lambda: next(ticks))
        self.addCleanup(lambda: self.store.flush(10))

    def test_only_save_copy_runs_on_the_calling_thread(self):
        seen = {}
        real_digest, real_json = recovery_store.digest_file, recovery_store.atomic_json
        real_retention = RecoveryStore._enforce_retention

        def digest(path, **kw):
            seen["digest"] = threading.get_ident()
            return real_digest(path, **kw)

        def write_json(path, value):
            seen["json"] = threading.get_ident()
            return real_json(path, value)

        def retention(store, label):
            seen["retention"] = threading.get_ident()
            return real_retention(store, label)

        doc = _doc()
        with mock.patch.object(recovery_store, "digest_file", digest), \
                mock.patch.object(recovery_store, "atomic_json", write_json), \
                mock.patch.object(RecoveryStore, "_enforce_retention", retention):
            self.assertTrue(self.store.checkpoint_async(doc))
            self.assertTrue(self.store.flush(10))
        me = threading.get_ident()
        self.assertEqual(doc.save_threads, [me])
        self.assertEqual(set(seen), {"digest", "json", "retention"})
        self.assertTrue(all(t != me for t in seen.values()), seen)
        (record,) = self.store.list("Model")
        self.assertEqual(self.store.verify(record).read_bytes(), b"checkpoint Model")

    def test_the_caller_is_not_held_by_a_slow_worker_and_checkpoints_do_not_overlap(self):
        gate = threading.Event()
        real_digest = recovery_store.digest_file

        def slow_digest(path, **kw):
            gate.wait(10)
            return real_digest(path, **kw)

        doc = _doc()
        with mock.patch.object(recovery_store, "digest_file", slow_digest):
            start = time.monotonic()
            self.assertTrue(self.store.checkpoint_async(doc))
            self.assertLess(time.monotonic() - start, 1.0)
            # The first is still being written: a second one is refused, and
            # does not even call saveCopy.
            self.assertFalse(self.store.checkpoint_async(doc))
            self.assertEqual(len(doc.save_threads), 1)
            self.assertFalse(self.store.flush(0.05))
            gate.set()
            self.assertTrue(self.store.flush(10))
        self.assertTrue(self.store.checkpoint_async(doc))
        self.assertTrue(self.store.flush(10))
        self.assertEqual(len(self.store.list("Model")), 2)

    def test_a_busy_document_does_not_hold_back_another(self):
        gate = threading.Event()
        real_digest = recovery_store.digest_file
        order = []

        def slow_digest(path, **kw):
            gate.wait(10)
            return real_digest(path, **kw)

        a, b = _doc("A"), _doc("B")
        with mock.patch.object(recovery_store, "digest_file", slow_digest):
            self.assertTrue(self.store.checkpoint_async(a, on_done=lambda r, e: order.append("A")))
            self.assertTrue(self.store.checkpoint_async(b, on_done=lambda r, e: order.append("B")))
            gate.set()
            self.assertTrue(self.store.flush(10))
        self.assertEqual(order, ["A", "B"])
        self.assertEqual(len(self.store.list("A")), 1)
        self.assertEqual(len(self.store.list("B")), 1)

    def test_retention_still_keeps_only_the_newest(self):
        doc = _doc()
        for _ in range(4):
            self.assertTrue(self.store.checkpoint_async(doc))
            self.assertTrue(self.store.flush(10))
        records = self.store.list("Model")
        self.assertEqual(len(records), 2)
        files = sorted(p.name for p in (self.store.root / "Model").glob("*.foamcad"))
        self.assertEqual(files, sorted(r.file for r in records))

    def test_a_crash_mid_write_leaves_the_last_good_checkpoint_intact(self):
        doc = _doc()
        first = self.store.checkpoint(doc)
        errors = []
        real_json = recovery_store.atomic_json

        def die(path, value):
            raise OSError("power cut")

        with mock.patch.object(recovery_store, "atomic_json", die):
            self.assertTrue(self.store.checkpoint_async(doc, on_done=lambda r, e: errors.append((r, e))))
            self.assertTrue(self.store.flush(10))
        self.assertEqual(len(errors), 1)
        self.assertIsNone(errors[0][0])
        self.assertIn("power cut", str(errors[0][1]))
        self.assertEqual(self.store.list("Model"), (first,))
        self.assertTrue(self.store.verify(first).is_file())
        self.assertEqual(self.store.pending().records, (first,))
        self.assertEqual(self.store.scan().errors, ())
        # The store keeps working afterwards.
        with mock.patch.object(recovery_store, "atomic_json", real_json):
            self.assertTrue(self.store.checkpoint_async(doc))
            self.assertTrue(self.store.flush(10))
        self.assertEqual(len(self.store.list("Model")), 2)

    def test_a_truncated_payload_still_fails_verification(self):
        doc = _doc()
        self.store.checkpoint_async(doc)
        self.store.flush(10)
        (record,) = self.store.list("Model")
        (self.store.root / "Model" / record.file).write_bytes(b"cut")
        with self.assertRaises(recovery_store.RecoveryError):
            self.store.verify(record)

    def test_previous_checkpoint_is_retired_only_once_the_new_record_is_durable(self):
        holder = {}
        doc = _doc(on_save=lambda: holder["store"].retire(holder["doc"], reason="saved"))
        holder.update(store=self.store, doc=doc)
        first = self.store.checkpoint(doc)  # nothing earlier to retire
        # The next checkpoint's own save signal asks to retire `first`...
        pending = self.store.begin_checkpoint(doc)
        # ...but until its record exists, `first` must stay recoverable.
        self.assertEqual(self.store.pending().records, (first,))
        second = self.store.finish_checkpoint(pending)
        self.assertEqual(self.store.pending().records, (second,))
        self.assertTrue(self.store.verify(first).is_file())  # retired, never deleted

    def test_a_failed_second_checkpoint_does_not_retire_the_first(self):
        holder = {}
        doc = _doc(on_save=lambda: holder["store"].retire(holder["doc"], reason="saved"))
        holder.update(store=self.store, doc=doc)
        first = self.store.checkpoint(doc)
        pending = self.store.begin_checkpoint(doc)
        pending.payload.unlink()  # the payload never made it to disk
        with self.assertRaises(recovery_store.RecoveryError):
            self.store.finish_checkpoint(pending)
        self.assertEqual(self.store.pending().records, (first,))

    def test_a_real_save_that_races_the_worker_retires_the_new_checkpoint_too(self):
        doc = _doc()
        pending = self.store.begin_checkpoint(doc)
        self.assertEqual(self.store.retire(doc, reason="saved"), 0)  # the user saves meanwhile
        record = self.store.finish_checkpoint(pending)
        self.assertEqual(self.store.pending().records, ())
        self.assertTrue(self.store.verify(record).is_file())
        later = self.store.checkpoint(doc)  # an edit after the save is recoverable again
        self.assertEqual(self.store.pending().records, (later,))

    def test_a_user_save_between_checkpoints_still_retires_what_exists(self):
        doc = _doc()
        record = self.store.checkpoint(doc)
        self.assertEqual(self.store.retire(doc, reason="saved"), 1)
        self.assertEqual(self.store.pending().records, ())
        self.assertTrue(self.store.verify(record).is_file())


if __name__ == "__main__":
    unittest.main()
