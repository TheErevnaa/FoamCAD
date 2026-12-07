# SPDX-License-Identifier: LGPL-2.1-or-later
"""NEW-1: the open-time interrupted-save check runs from slotCreatedDocument.

Python document observers never receive slotFinishRestoreDocument, so
``Gui/save_recovery._OpenObserver`` defers from slotCreatedDocument (which
fires before the file name is set) until the document has finished restoring.
"""

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))


def _load():
    stubs = {'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')}
    stubs['i18n'] = types.SimpleNamespace(tr=lambda text, context='FoamCAD': text)  # BUG-2459
    with patch_modules(stubs):
        spec = importlib.util.spec_from_file_location('_under_test_save_recovery',
                                                      _ROOT / 'Gui' / 'save_recovery.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class _Closed:
    @property
    def Restoring(self):  # noqa: N802 - FoamCAD API
        raise RuntimeError('Object was deleted')


class OpenObserverTest(unittest.TestCase):
    def setUp(self):
        self.sr = _load()
        self.queue = []  # (ms, callback) as QTimer.singleShot would get them
        self.observer = self.sr._OpenObserver(lambda ms, fn: self.queue.append((ms, fn)))
        self.scanned, self.offered = [], []
        self.sr.scan = lambda path: (self.scanned.append(path)
                                     or SimpleNamespace(state='newer_temp', path=path))
        self.sr.offer = self.offered.append

    def run_queue(self, document=None, finish_after=None):
        steps = 0
        while self.queue:
            _ms, fn = self.queue.pop(0)
            steps += 1
            if document is not None and steps == finish_after:
                document.Restoring = False
            fn()
        return steps

    def test_does_not_rely_on_the_unbridged_finish_restore_slot(self):
        self.assertFalse(hasattr(self.sr._OpenObserver, 'slotFinishRestoreDocument'))
        self.assertTrue(hasattr(self.sr._OpenObserver, 'slotCreatedDocument'))

    def test_opened_document_is_checked_after_restore(self):
        # created arrives with FileName '' and nothing read yet (probe order)
        doc = SimpleNamespace(FileName='', Restoring=False)
        self.observer.slotCreatedDocument(doc)
        self.assertEqual(self.scanned, [], 'checked inside the signal, before the file is read')
        doc.FileName, doc.Restoring = 'C:/m/part.FCStd', True  # openDocument continues
        steps = self.run_queue(doc, finish_after=3)
        self.assertEqual(steps, 3)
        self.assertEqual(self.scanned, ['C:/m/part.FCStd'])
        self.assertEqual(len(self.offered), 1)

    def test_new_unsaved_document_is_not_checked(self):
        self.observer.slotCreatedDocument(SimpleNamespace(FileName='', Restoring=False))
        self.run_queue()
        self.assertEqual(self.scanned, [])
        self.assertEqual(self.offered, [])

    def test_a_document_closed_before_the_check_is_skipped(self):
        self.observer.slotCreatedDocument(_Closed())
        self.run_queue()
        self.assertEqual(self.scanned, [])

    def test_only_a_newer_temp_is_offered_on_open(self):
        self.sr.scan = lambda path: SimpleNamespace(state='missing', path=path)
        self.observer.slotCreatedDocument(SimpleNamespace(FileName='C:/m/a.FCStd', Restoring=False))
        self.run_queue()
        self.assertEqual(self.offered, [])

    def test_a_document_that_never_finishes_restoring_stops_being_polled(self):
        self.observer.slotCreatedDocument(SimpleNamespace(FileName='C:/m/a.FCStd', Restoring=True))
        self.assertEqual(self.run_queue(), self.sr._OpenObserver.MAX_TRIES)
        self.assertEqual(self.scanned, [])

    def test_each_open_runs_one_check(self):
        doc = SimpleNamespace(FileName='C:/m/a.FCStd', Restoring=False)
        self.observer.slotCreatedDocument(doc)
        self.run_queue()
        self.assertEqual(self.scanned, ['C:/m/a.FCStd'])


if __name__ == '__main__':
    unittest.main()
