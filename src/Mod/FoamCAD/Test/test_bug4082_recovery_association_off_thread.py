# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4082: the start-up recovery association must not scan the store on the GUI thread.

hang-41620-20261127-011905: HistoryObserver.finish_restores -> _associate_recovery_source ->
RecoveryStore.associate_source -> scan() parsed 994 metadata files (1.3 GB store) and hashed the source on the GUI
thread, 5.1 s inside the recovery dialog. The observer now hands the association to the store's worker
(`associate_source_async`): the calling thread reads only the document key and the source's stat. The result is
the one the synchronous association gives, and a save that lands while the worker looks still retires the
checkpoints it proved equal to the old source.
"""
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.release.recovery_store import RecoveryStore  # noqa: E402
from Gui.history_observer import HistoryObserver  # noqa: E402


class _Fixture:
    """A prior session's checkpoint equal to its source file, and a store restarted over it."""

    def __init__(self, root: Path):
        self.source = root / 'model.FCStd'
        self.source.write_bytes(b'saved content')
        os.utime(self.source, ns=(100, 100))
        original = types.SimpleNamespace(Name='Original', Label='Model', FileName=str(self.source),
                                         saveCopy=lambda path: Path(path).write_bytes(b'saved content'))
        self.record = RecoveryStore(root / 'recovery', clock_ns=lambda: 200).checkpoint(original)
        self.store = RecoveryStore(root / 'recovery')
        self.document = types.SimpleNamespace(Name='Reopened', Label='Model', FileName=str(self.source),
                                              Restoring=False)


class AssociationOffTheCallingThread(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fx = _Fixture(Path(self._tmp.name))

    def _observer(self):
        return HistoryObserver(lambda document: None, take_snapshot=lambda document: {},
                               recovery_store=self.fx.store)

    def test_the_observer_never_scans_on_the_calling_thread_and_returns_at_once(self):
        threads = []
        real_scan = self.fx.store.scan

        def slow_scan():
            threads.append(threading.current_thread())
            time.sleep(0.6)  # a cold 1.3 GB store under load: seconds, here 0.6 s
            return real_scan()

        with mock.patch.object(self.fx.store, 'scan', side_effect=slow_scan):
            started = time.perf_counter()
            self._observer()._associate_recovery_source(self.fx.document, str(self.fx.source))
            elapsed = time.perf_counter() - started
            self.assertTrue(self.fx.store.flush(timeout=10))
        self.assertLess(elapsed, 0.25, 'the association held the calling thread')
        self.assertEqual(len(threads), 1)
        self.assertIsNot(threads[0], threading.current_thread())
        # adopted as the synchronous association adopts it: the next save retires the prior checkpoint
        self.assertEqual(self.fx.store.retire(self.fx.document), 1)
        self.assertEqual(self.fx.store.pending().records, ())
        self.assertTrue(self.fx.store.verify(self.fx.record).is_file())  # retired, never deleted

    def test_finish_restores_associates_on_the_worker(self):
        observer = self._observer()
        self.fx.document.FileName = ''
        state = observer.state(self.fx.document)
        self.fx.document.FileName = str(self.fx.source)
        state['loading'] = False
        caller = threading.current_thread()
        seen = []
        real = RecoveryStore._associated_records

        def spy(store, plan):
            seen.append(threading.current_thread())
            return real(store, plan)

        with mock.patch.object(RecoveryStore, '_associated_records', spy):
            observer.finish_restores()
            self.assertTrue(self.fx.store.flush(timeout=10))
        self.assertEqual(len(seen), 1)
        self.assertIsNot(seen[0], caller)

    def test_a_save_while_the_worker_looks_still_retires_the_matches(self):
        gate = threading.Event()
        real = RecoveryStore._associated_records

        def held(store, plan):
            found = real(store, plan)
            gate.wait(5)
            return found

        with mock.patch.object(RecoveryStore, '_associated_records', held):
            self.assertTrue(self.fx.store.associate_source_async(self.fx.document))
            self.assertEqual(self.fx.store.retire(self.fx.document), 0)  # nothing owned yet
            gate.set()
            self.assertTrue(self.fx.store.flush(timeout=10))
        self.assertEqual(self.fx.store.pending().records, ())
        self.assertTrue(self.fx.store.verify(self.fx.record).is_file())

    def test_a_second_request_for_the_same_source_is_not_queued_twice(self):
        gate = threading.Event()
        real = RecoveryStore._associated_records

        def held(store, plan):
            gate.wait(5)
            return real(store, plan)

        with mock.patch.object(RecoveryStore, '_associated_records', held):
            self.assertTrue(self.fx.store.associate_source_async(self.fx.document))
            self.assertFalse(self.fx.store.associate_source_async(self.fx.document))
            gate.set()
            self.assertTrue(self.fx.store.flush(timeout=10))
        self.assertFalse(self.fx.store.associate_source_async(self.fx.document))  # bound: nothing to do

    def test_a_document_without_a_source_file_starts_nothing(self):
        self.fx.document.FileName = str(Path(self._tmp.name) / 'gone.FCStd')
        self.assertFalse(self.fx.store.associate_source_async(self.fx.document))


if __name__ == '__main__':
    unittest.main()
