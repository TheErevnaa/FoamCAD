# SPDX-License-Identifier: LGPL-2.1-or-later
"""The history observer's incremental snapshot equals the full walk (M4P-J, PLAN-015 W4)."""
import sys
import types
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui import history_observer as ho
from Gui.history_observer import HistoryObserver, snapshot
from foamcad.revision import RevisionGraph, OperationJournal
from foamcad.capability.modes import default_policy


class Shape:
    """Exports its text; no isEqual, so nothing is cached and hashes are deterministic."""
    def __init__(self, text):
        self.text = text

    def isNull(self):
        return False

    def exportBrepToString(self):
        return self.text


class Obj:
    reads = 0

    def __init__(self, doc, name, type_id='Part::Feature', **props):
        object.__setattr__(self, 'Document', doc)
        object.__setattr__(self, 'Name', name)
        object.__setattr__(self, 'TypeId', type_id)
        object.__setattr__(self, '_props', dict(props))

    @property
    def PropertiesList(self):
        Obj.reads += 1
        return list(self._props)

    @property
    def InList(self):
        return [o for o in self.Document.Objects if o._props.get('Target') == self.Name]

    def __getattr__(self, name):
        try:
            return object.__getattribute__(self, '_props')[name]
        except KeyError:
            raise AttributeError(name)

    def __setattr__(self, name, value):
        self._props[name] = value


class Doc:
    def __init__(self, name):
        self.Name = name
        self.Restoring = False
        self.Objects = []

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)

    def add(self, name, **props):
        obj = Obj(self, name, **props)
        self.Objects.append(obj)
        return obj


class IncrementalSnapshotTests(unittest.TestCase):
    def setUp(self):
        ho._BREPS.clear()
        self.doc = Doc('Main')
        for i in range(60):
            self.doc.add('O%d' % i, Label='L%d' % i, Length=i, Shape=Shape('s%d' % i))
        self.facade = types.SimpleNamespace(_graph=RevisionGraph(root_actor='human'),
                                           journal=OperationJournal(), _policy=default_policy())
        self.observer = HistoryObserver(lambda _d: self.facade)
        self.observer.track_changes = True
        self.observer.state(self.doc)

    def tearDown(self):
        ho._BREPS.clear()

    def full(self):
        ref = types.SimpleNamespace(Name='Ref', Objects=self.doc.Objects, Restoring=False)
        ho._BREPS['Ref'] = {('seed', 'Shape'): (object(), 'x')}  # warm: not a cold baseline
        try:
            return snapshot(ref).objects
        finally:
            ho._BREPS.pop('Ref', None)

    def baseline(self):
        return self.observer.states['Main']['baseline'].objects

    def commit(self, label='edit', same=True):
        self.observer.slotOpenTransaction(self.doc, label)
        self.observer.slotCommitTransaction(self.doc)
        if same:
            self.assertEqual(self.baseline(), self.full())

    def test_uses_the_incremental_path_and_equals_the_full_walk(self):
        self.assertTrue(self.observer.incremental)
        self.doc.getObject('O3').Length = 99
        self.observer.slotChangedObject(self.doc.getObject('O3'), 'Length')
        Obj.reads = 0
        self.observer.slotOpenTransaction(self.doc, 'edit')
        self.observer.slotCommitTransaction(self.doc)
        self.assertEqual(Obj.reads, 1)  # O3 only, not the 60 objects of a full walk
        self.assertEqual(self.baseline(), self.full())
        self.assertEqual(self.baseline()['O3'].properties[1], ('Length', '99'))
        self.assertEqual(len(self.facade.journal), 1)

    def test_create_modify_delete_rename_sequence(self):
        obj = self.doc.add('New', Label='n', Shape=Shape('n'))
        self.observer.slotCreatedObject(obj)
        self.commit('create')
        self.assertIn('New', self.baseline())
        obj.Shape = Shape('changed')
        self.observer.slotChangedObject(obj, 'Shape')
        self.commit('shape')
        gone = self.doc.getObject('O10')
        self.observer.slotDeletedObject(gone)
        self.doc.Objects.remove(gone)
        self.commit('delete')
        self.assertNotIn('O10', self.baseline())
        renamed = self.doc.getObject('O11')
        renamed.Label = 'Renamed'
        self.observer.slotChangedObject(renamed, 'Label')
        self.commit('rename')
        self.assertIn(('Label', repr('Renamed')), self.baseline()['O11'].properties)
        # a no-op commit changes nothing and records nothing
        count = len(self.facade.journal)
        self.commit('nothing')
        self.assertEqual(len(self.facade.journal), count)

    def test_many_changes_in_one_transaction(self):
        for i in range(0, 60, 2):
            o = self.doc.getObject('O%d' % i)
            o.Length = -i
            self.observer.slotChangedObject(o, 'Length')
        self.commit('bulk')

    def test_undo_redo_take_the_full_walk_even_without_signals(self):
        self.observer.slotOpenTransaction(self.doc, 'x')
        self.doc.getObject('O5').Length = 500
        self.observer.slotChangedObject(self.doc.getObject('O9'), 'Length')  # only one object signalled
        self.observer.slotUndoDocument(self.doc)
        self.assertEqual(self.baseline(), self.full())
        self.assertEqual(self.baseline()['O5'].properties[1], ('Length', '500'))
        self.doc.getObject('O6').Length = 600
        self.observer.slotChangedObject(self.doc.getObject('O9'), 'Length')
        self.observer.slotRedoDocument(self.doc)
        self.assertEqual(self.baseline(), self.full())

    def test_abort_transaction_rebuilds_from_the_document(self):
        self.doc.getObject('O7').Length = 700  # no signal
        self.observer.slotAbortTransaction(self.doc)
        self.assertEqual(self.baseline(), self.full())

    def test_a_dependents_shape_is_read_again_without_a_signal_of_its_own(self):
        link = Obj(self.doc, 'Lnk', 'App::Link', Label='l', Target='O1', Shape=Shape('a'))
        self.doc.Objects.append(link)
        self.observer.slotCreatedObject(link)
        self.commit('link')
        link.Shape = Shape('moved target')  # a link's shape follows its target with no signal of its own
        self.doc.getObject('O1').Length = 1
        self.observer.slotChangedObject(self.doc.getObject('O1'), 'Length')
        self.commit('target')
        self.assertEqual(self.baseline()['Lnk'].shape_hash, self.full()['Lnk'].shape_hash)

    def test_a_view_only_change_does_not_follow_dependents(self):
        self.doc.Objects.append(Obj(self.doc, 'Lnk', 'App::Link', Target='O1', Shape=Shape('a')))
        self.observer.slotCreatedObject(self.doc.getObject('Lnk'))
        self.commit('link')
        self.doc.getObject('O1').Visibility = False
        self.observer.slotChangedObject(self.doc.getObject('O1'), 'Visibility')
        Obj.reads = 0
        self.observer.slotOpenTransaction(self.doc, 'x')
        self.observer.slotCommitTransaction(self.doc)
        self.assertEqual(Obj.reads, 1)
        self.assertEqual(self.baseline(), self.full())

    def test_too_many_dependents_fall_back_to_the_full_walk(self):
        for i in range(ho._DEPENDENTS_CAP + 5):
            self.doc.add('K%d' % i, Target='O1', Shape=Shape('k'))
            self.observer.slotCreatedObject(self.doc.getObject('K%d' % i))
        self.observer.slotOpenTransaction(self.doc, 'x')
        self.observer.slotCommitTransaction(self.doc)
        self.doc.getObject('K0').Shape = Shape('changed')  # unsignalled: only a full walk sees it
        self.observer.slotChangedObject(self.doc.getObject('O1'), 'Length')
        self.commit('fan-out')

    def test_idle_catch_up_leaves_little_for_the_save(self):
        queued = []
        self.observer.defer = lambda ms, fn: queued.append(fn)
        for i in range(60):
            o = self.doc.getObject('O%d' % i)
            o.Length = 1000 + i
            self.observer.slotChangedObject(o, 'Length')
        self.assertEqual(queued, [])  # below the catch-up threshold
        old = ho._CATCH_UP_MIN
        ho._CATCH_UP_MIN = 10
        try:
            self.observer.slotChangedObject(self.doc.getObject('O0'), 'Length')
        finally:
            ho._CATCH_UP_MIN = old
        self.assertEqual(len(queued), 1)
        queued.pop()()  # one idle slice reads everything (60 objects, well inside its budget)
        state = self.observer.states['Main']
        self.assertEqual(state['names'], set())
        self.doc.getObject('O3').Length = -3  # changed again after being refreshed
        self.observer.slotChangedObject(self.doc.getObject('O3'), 'Length')
        Obj.reads = 0
        self.observer.slotOpenTransaction(self.doc, 'x')
        self.observer.slotCommitTransaction(self.doc)
        self.assertEqual(Obj.reads, 1)
        self.assertEqual(self.baseline(), self.full())

    def test_catch_up_stops_when_history_makes_the_signals_untrustworthy(self):
        queued = []
        self.observer.defer = lambda ms, fn: queued.append(fn)
        ho._CATCH_UP_MIN, old = 1, ho._CATCH_UP_MIN
        try:
            self.observer.slotChangedObject(self.doc.getObject('O0'), 'Length')
        finally:
            ho._CATCH_UP_MIN = old
        self.doc.getObject('O5').Length = 5000
        self.observer.slotChangedObject(self.doc.getObject('O1'), 'Length')
        self.observer.slotUndoDocument(self.doc)
        queued.pop(0)()  # the catch-up queued before the undo: it must leave things to the full walk
        self.assertEqual(self.baseline(), self.full())

    def test_a_loading_document_and_missing_signals_fall_back(self):
        state = self.observer.states['Main']
        self.doc.getObject('O2').Length = 222  # no signal, but the document is loading: full walk
        state['loading'] = True
        self.observer.slotOpenTransaction(self.doc, 'x')
        self.assertEqual(self.baseline(), self.full())
        self.observer.track_changes = False
        self.doc.getObject('O4').Length = 444
        self.observer.reconcile(self.doc)
        self.assertEqual(self.baseline(), self.full())

    def test_object_whose_name_cannot_be_read_forces_a_full_walk(self):
        class Dead:
            Document = self.doc

            @property
            def Name(self):
                raise ReferenceError('deleted')
        self.doc.getObject('O8').Length = 8000
        self.observer.slotChangedObject(Dead())
        self.assertIsNone(self.observer.states['Main']['names'])
        self.commit('dead')
        self.assertEqual(self.observer.states['Main']['names'], set())

    def test_shape_cache_survives_incremental_refreshes(self):
        class Cached(Shape):
            def isEqual(self, other):
                return other is self
        a, b = Cached('a'), Cached('b')
        self.doc.add('S1', Shape=a)
        self.doc.add('S2', Shape=b)
        self.observer.slotCreatedObject(self.doc.getObject('S1'))
        self.observer.slotCreatedObject(self.doc.getObject('S2'))
        self.commit('shapes', same=False)  # new cacheable shapes carry a cold token, not a digest
        self.assertTrue(ho._is_cold(ho._BREPS['Main'][('S1', 'Shape')]))
        before = dict(ho._BREPS['Main'])
        self.doc.getObject('S1').Shape = Cached('a2')
        self.observer.slotChangedObject(self.doc.getObject('S1'), 'Shape')
        self.commit('s1', same=False)
        after = ho._BREPS['Main']
        self.assertIs(after[('S2', 'Shape')], before[('S2', 'Shape')])  # untouched entry kept
        self.assertIsNot(after[('S1', 'Shape')], before[('S1', 'Shape')])


class Counted(Shape):
    """A cacheable shape (identity `isEqual`) that counts its BREP exports."""
    exports = 0

    def isEqual(self, other):
        return other is self

    def exportBrepToString(self):
        Counted.exports += 1
        return self.text


class JournalDoc(Doc):
    """A document whose change journal says which objects an undo/redo restored (BUG-2225's incremental path)."""
    def __init__(self, name):
        super().__init__(name)
        self.ChangeSeq = 0
        self.restored = []

    def changedSince(self, seq):
        return {'changed': [(0, n) for n in self.restored], 'deleted': []}


class UndoRedoRestoresKnownShapesTests(unittest.TestCase):
    """BUG-2224: undo/redo put back a shape the cache already knew; it is not exported again, and the history panel
    still records each step with the right shape identity."""

    def setUp(self):
        ho._BREPS.clear()
        self.addCleanup(ho._BREPS.clear)
        self.facade = types.SimpleNamespace(_graph=RevisionGraph(root_actor='human'),
                                           journal=OperationJournal(), _policy=default_policy())
        self.observer = HistoryObserver(lambda _d: self.facade)
        self.observer.track_changes = True

    def make(self, doc_type=Doc):
        doc = doc_type('Undo')
        self.a, self.b = Counted('geometry a'), Counted('geometry b')
        doc.add('Tool', Shape=Counted('tool'))
        doc.add('Base', Length=1, Shape=self.a)
        self.observer.state(doc)  # a baseline: tokens, no export
        self.doc = doc
        return doc

    def hashes(self):
        return self.observer.states['Undo']['baseline'].objects['Base'].shape_hash

    def edit(self):
        base = self.doc.getObject('Base')
        base.Shape, base.Length = self.b, 2
        self.observer.slotChangedObject(base, 'Shape')
        self.observer.slotOpenTransaction(self.doc, 'Edit base')
        self.observer.slotCommitTransaction(self.doc)

    def restore(self, shape, length, slot):
        base = self.doc.getObject('Base')
        base.Shape, base.Length = shape, length
        self.observer.slotChangedObject(base, 'Shape')  # the restore's property signal (names are reset by the slot)
        if isinstance(self.doc, JournalDoc):
            self.doc.ChangeSeq += 1
            self.doc.restored = ['Base']
        slot(self.doc)

    def run_round_trips(self):
        h0 = self.hashes()
        self.edit()
        h1 = self.hashes()
        self.assertNotEqual(h0, h1)
        Counted.exports = 0
        for _ in range(3):
            self.restore(self.a, 1, self.observer.slotUndoDocument)
            self.assertEqual(self.hashes(), h0)
            self.restore(self.b, 2, self.observer.slotRedoDocument)
            self.assertEqual(self.hashes(), h1)
        self.assertEqual(Counted.exports, 0)  # 420-680 ms each on the pavilion before
        sources = [e.source for e in self.facade.journal]
        self.assertEqual(sources[0], 'native/checkpoint-only: Edit base')
        self.assertEqual(sources[1:], ['native/checkpoint-only: Undo', 'native/checkpoint-only: Redo'] * 3)
        rows = ho.journal_rows(list(self.facade.journal))
        self.assertEqual([r[0] for r in rows], ['Edit base', 'Undo/Redo (Undo x3, Redo x3)'])
        self.assertEqual(len(rows[1][3]), 6)

    def test_full_walk_undo_redo_exports_nothing_and_records_every_step(self):
        self.make()
        self.run_round_trips()

    def test_journal_undo_redo_exports_nothing_and_records_every_step(self):
        self.make(JournalDoc)
        self.assertTrue(self.observer._history_names(self.observer.states['Undo'], self.doc) is not None)
        self.run_round_trips()

    def test_a_primed_result_keeps_the_shape_it_replaced(self):
        self.make()
        h0 = self.hashes()
        with self.observer.suspend(self.doc):  # a governed command whose worker result is primed
            base = self.doc.getObject('Base')
            base.Shape = self.b
            ho.prime_shape_digest(self.doc, 'Base', self.b, 'routed:rev-1:Base')
            self.observer.slotChangedObject(base, 'Shape')
        self.assertEqual(self.hashes(), 'routed:rev-1:Base')
        Counted.exports = 0
        self.restore(self.a, 1, self.observer.slotUndoDocument)
        self.assertEqual(self.hashes(), h0)
        self.restore(self.b, 1, self.observer.slotRedoDocument)
        self.assertEqual(self.hashes(), 'routed:rev-1:Base')
        self.assertEqual(Counted.exports, 0)
        self.assertEqual([e.source for e in self.facade.journal][-2:],
                         ['native/checkpoint-only: Undo', 'native/checkpoint-only: Redo'])

    def test_unchanged_geometry_still_reads_as_no_change_and_new_geometry_as_an_edit(self):
        self.make()
        self.edit()
        count = len(self.facade.journal)
        h1 = self.hashes()
        self.restore(self.b, 2, self.observer.slotUndoDocument)  # nothing restored: no step recorded
        self.assertEqual(len(self.facade.journal), count)
        Counted.exports = 0
        self.restore(Counted('geometry c'), 2, self.observer.slotRedoDocument)  # a shape never seen: read
        self.assertEqual(Counted.exports, 1)
        self.assertNotEqual(self.hashes(), h1)
        self.assertEqual(len(self.facade.journal), count + 1)

    def test_priors_are_bounded_and_dropped_with_the_object(self):
        doc = self.make()
        base = doc.getObject('Base')
        shapes = [Counted('g%d' % i) for i in range(5)]
        for shape in shapes:
            base.Shape = shape
            self.observer.slotChangedObject(base, 'Shape')
            self.observer.slotOpenTransaction(doc, 'e')
            self.observer.slotCommitTransaction(doc)
        prior = ho._BREPS['Undo'][('Base', 'Shape', ho._PRIOR)][1]
        self.assertEqual([e[0] for e in prior], [shapes[3], shapes[2]])
        self.observer.slotDeletedObject(base)
        doc.Objects.remove(base)
        self.observer.slotUndoDocument(doc)  # full walk: the deleted object's entries go
        self.assertFalse([k for k in ho._BREPS['Undo'] if k[0] == 'Base'])


if __name__ == '__main__':
    unittest.main()
