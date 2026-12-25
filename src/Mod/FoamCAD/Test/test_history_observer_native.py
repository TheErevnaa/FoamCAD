# SPDX-License-Identifier: LGPL-2.1-or-later
"""Exercise real App document signals, shared by headless and GUI runtimes."""
import sys
import types
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pathlib import Path as _P
import sys as _sys
_sys.path.insert(0, str(_P(__file__).resolve().parent))
# Not a bare `import FoamApp`: a stub left in sys.modules by another test
# module satisfies that and defeats the skip below. See _native.py.
from _native import native_foamcad, native_reason
FoamApp = native_foamcad()
import importlib.util
# Purge only a foamcad imported from elsewhere (e.g. build/release under
# FoamCADCmd). Purging this tree's own copy mid-collection left modules
# loaded earlier holding the old classes while later imports got new ones
# (BUG-132: `QueryStatus.ANSWERED is not QueryStatus.ANSWERED`).
_loaded = sys.modules.get('foamcad')
if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
    for module_name in tuple(sys.modules):
        if module_name == 'foamcad' or module_name.startswith('foamcad.'):
            del sys.modules[module_name]  # test-hygiene-ok: BUG-132: only when a foamcad from another tree (the build, under FoamCADCmd) is loaded
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Gui'))  # BUG-2459: its flat `from i18n import tr`
spec = importlib.util.spec_from_file_location('history_observer_under_test',
    Path(__file__).resolve().parents[1] / 'Gui' / 'history_observer.py')
observer_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(observer_module)
HistoryObserver = observer_module.HistoryObserver
from foamcad.facade import Facade
from foamcad.capability import CapabilityRegistry
from foamcad.revision import RevisionGraph
from foamcad.semantic import RegionTable
from foamcad.agent.persistence import save_to_document, load_from_document
from foamcad.release import RecoveryStore


@unittest.skipIf(FoamApp is None, native_reason())
class NativeObserverIntegration(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument('HistoryObserverTest')
        self.doc.UndoMode = 1
        self.box = self.doc.addObject('Part::Box', 'Box')
        self.doc.recompute()
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        self.observer = HistoryObserver(lambda _: self.facade, persist=save_to_document)
        self.observer.state(self.doc)
        FoamApp.addDocumentObserver(self.observer)

    def tearDown(self):
        FoamApp.removeDocumentObserver(self.observer)
        FoamApp.closeDocument(self.doc.Name)

    def test_link_shapes_are_not_reexported_until_they_move(self):
        # BUG-079: a Link's Shape is a new copy per read; the snapshot must
        # reuse its BREP digest, yet still see the link move.
        link = self.doc.addObject('App::Link', 'Link')
        link.LinkedObject = self.box
        self.doc.recompute()
        first = observer_module.snapshot(self.doc)
        exports = []
        original = observer_module.hashlib
        observer_module.hashlib = types.SimpleNamespace(
            sha256=lambda data: exports.append(1) or original.sha256(data))
        try:
            again = observer_module.snapshot(self.doc)
            self.assertEqual(exports, [])
            self.assertEqual(again.objects['Link'].shape_hash, first.objects['Link'].shape_hash)
            link.Placement.Base = FoamApp.Vector(5, 0, 0)
            moved = observer_module.snapshot(self.doc)
        finally:
            observer_module.hashlib = original
        self.assertNotEqual(moved.objects['Link'].shape_hash, first.objects['Link'].shape_hash)

    def test_real_transaction_undo_redo_callbacks_advance_history(self):
        initial = self.facade.head
        self.doc.openTransaction('Human changes height')
        self.box.Height = 20
        self.doc.recompute()
        self.doc.commitTransaction()
        self.assertNotEqual(initial, self.facade.head)
        self.assertEqual(len(list(self.facade.journal)), 1, [e.to_dict() for e in self.facade.journal])
        self.doc.undo()
        self.doc.recompute()
        self.assertEqual(len(list(self.facade.journal)), 2)
        self.doc.redo()
        self.doc.recompute()
        self.assertEqual(len(list(self.facade.journal)), 3)

    def test_a_native_edit_shows_in_the_body_inventory(self):
        # F-1-10: Compare Revisions reads the inventory; a property edit of a listed body was "0 body change(s)"
        from foamcad.revision.model import geometry_signature
        head = self.facade._graph.get(self.facade.head)
        head.body_inventory['Box'] = {'type': 'Part::Box', **geometry_signature(self.box)}
        before = dict(head.body_inventory['Box'])
        self.doc.openTransaction('Edit Box')
        self.box.Length = 40
        self.doc.recompute()
        self.doc.commitTransaction()
        self.observer.reconcile(self.doc)
        now = self.facade._graph.get(self.facade.head).body_inventory['Box']
        self.assertEqual(now['volume'], round(before['volume'] * 4, 6))
        self.assertEqual(head.body_inventory['Box'], before)
        self.doc.removeObject('Box')
        self.observer.reconcile(self.doc)
        self.assertNotIn('Box', self.facade._graph.get(self.facade.head).body_inventory)

    def test_real_governed_transaction_is_excluded(self):
        with self.observer.suspend(self.doc):
            self.doc.openTransaction('Governed edit')
            self.box.Length = 40
            self.doc.recompute()
            self.doc.commitTransaction()
        self.assertEqual(len(list(self.facade.journal)), 0, [e.to_dict() for e in self.facade.journal])

    def test_repeated_reads_do_not_manufacture_material_edits(self):
        with self.observer.suspend(self.doc):
            sketch = self.doc.addObject('Sketcher::SketchObject', 'Sketch')
            self.doc.recompute()
        initial = self.facade.head
        for _ in range(30):
            material = self.box.ShapeMaterial
            internal_shape = sketch.InternalShape
            self.assertEqual(self.observer.reconcile(self.doc), [])
        self.assertEqual(self.facade.head, initial)
        self.assertEqual(len(list(self.facade.journal)), 0)

    def test_real_save_signal_persists_native_change(self):
        import tempfile
        self.box.Width = 17
        self.doc.recompute()
        with tempfile.TemporaryDirectory() as directory:
            import shutil
            path = Path(directory) / 'observer.FCStd'
            self.doc.saveAs(str(path))
            copy = Path(directory) / 'reopened.FCStd'
            shutil.copy2(path, copy)
            reopened = None
            try:
                reopened = FoamApp.openDocument(str(copy))
                self.observer.finish_restores()
                reopened.openTransaction('No edit after restore')
                reopened.commitTransaction()
                self.assertEqual(len(list(self.facade.journal)), 1)
                graph, journal = load_from_document(reopened)
                self.assertEqual(str(graph.head), str(self.facade.head))
                self.assertEqual(len(list(journal)), 1)
            finally:
                if reopened is not None:
                    FoamApp.closeDocument(reopened.Name)

    def test_real_save_as_finish_retires_existing_checkpoint(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            store = RecoveryStore(Path(directory) / 'recovery')
            self.observer.recovery_store = store
            self.box.Height = 23
            self.doc.recompute()
            record = store.checkpoint(self.doc)
            self.assertEqual(store.pending().records, (record,))

            target = Path(directory) / 'renamed.FCStd'
            self.doc.saveAs(str(target))
            self.assertEqual(store.pending().records, ())
            self.assertTrue(store.verify(record).is_file())


if __name__ == '__main__':
    unittest.main()
