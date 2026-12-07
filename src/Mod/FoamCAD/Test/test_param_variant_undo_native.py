"""Apply Variant is one undo step, and one Undo restores it (L7-002, TI-F-013).

The Parameters panel brackets PARAM.REGENERATE with two PARAM.COMPARE queries.
On a reopened document whose semantic undo record was absent, or stale because
the file was saved under another name, the first Compare -- a read -- wrote the
record and so became an undo step of its own ("FoamCAD: Compare"). Undoing the
variant then took two presses.
"""
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4
from pathlib import Path as _P
import sys as _sys
_sys.path.insert(0, str(_P(__file__).resolve().parent))
# Not a bare `import FoamApp`: see _native.py.
from _native import native_foamcad, native_reason
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if __name__ == '__main__':
    for name in tuple(sys.modules):
        if name == 'foamcad' or name.startswith('foamcad.'):
            del sys.modules[name]
from foamcad.facade import Facade, Command, Actor, Source, Quantity
from foamcad.capability import CapabilityRegistry
from foamcad.revision import OperationJournal, RevisionGraph
from foamcad.revision.persistence import (
    UNDO_RECORD_OBJECT, load_from_document, save_to_document)
from foamcad.agent import persistence as history
from foamcad.semantic import RegionTable
from foamcad.naming import register_all as register_naming
from foamcad.param import register_all as register_param


def _facade(doc, regions, graph=None, journal=None):
    facade = Facade(document=doc, graph=graph or RevisionGraph(root_actor='user'),
                    regions=regions, capabilities=CapabilityRegistry.from_csv(),
                    journal=journal if journal is not None else OperationJournal())
    register_param(facade)
    register_naming(facade)
    return facade


def _run(facade, command_id, **params):
    return facade.execute(Command(command_id, Actor.USER, Source.GUI,
                                  facade.head, uuid4().hex, params))


def _values(facade):
    return {row['export_name']: row['value'] for row in facade.parameters()}


@unittest.skipIf(FoamApp is None, native_reason())
class NativeVariantUndoTests(unittest.TestCase):
    def _reopen(self, *, keep_record):
        """Author a named, parametric document; save it and reopen the copy."""
        doc = FoamApp.newDocument('VariantUndoAuthor')
        box = doc.addObject('Part::Box', 'Block')
        box.Length, box.Width = 100.0, 60.0
        doc.recompute()
        regions = RegionTable()
        author = _facade(doc, regions)
        for name, value in (('Block length', 100.0), ('Block width', 60.0)):
            self.assertTrue(_run(author, 'PARAM.REGISTER', name=name,
                                 value=Quantity(value, 'mm')).succeeded)
        _run(author, 'PARAM.BIND.PROPERTY', parameter='block_length',
             object='Block', property='Length')
        _run(author, 'PARAM.BIND.PROPERTY', parameter='block_width',
             object='Block', property='Width')
        _run(author, 'SEM.SURFACE.CREATE', name='Inlet', role='inlet',
             members=['Block.Face1'])
        save_to_document(doc, regions)
        history.save_to_document(author)
        if not keep_record:
            doc.removeObject(UNDO_RECORD_OBJECT)
        self.assertEqual(doc.getObject(UNDO_RECORD_OBJECT) is not None, keep_record)
        # Saved under another name: the record's member refs still carry the
        # author's document name, so a kept record is stale on reopen.
        path = str(Path(tempfile.mkdtemp()) / 'variant_undo.FCStd')
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)

        self.doc = FoamApp.openDocument(path)
        self.doc.UndoMode = 1
        graph, journal = history.load_from_document(self.doc)
        regions = load_from_document(self.doc)
        regions.bind_document(self.doc.Name)
        self.facade = _facade(self.doc, regions, graph, journal)

    def tearDown(self):
        if getattr(self, 'doc', None) is not None:
            FoamApp.closeDocument(self.doc.Name)

    def _apply_variant_and_undo(self):
        doc, facade = self.doc, self.facade
        block = doc.getObject('Block')
        values0 = _values(facade)
        self.assertEqual(values0, {'block_length': 100.0, 'block_width': 60.0})
        volume0 = block.Shape.Volume
        undo0 = doc.UndoCount

        # The panel's Apply Variant: Compare, Regenerate, Compare(baseline).
        before = _run(facade, 'PARAM.COMPARE')
        snapshot = next(a.payload for a in before.artifacts
                        if a.kind == 'geometry_snapshot')
        result = _run(facade, 'PARAM.REGENERATE',
                      values={'block_length': Quantity(70.0, 'mm'),
                              'block_width': Quantity(50.0, 'mm')})
        self.assertTrue(result.succeeded or result.needs_review, result.message)
        _run(facade, 'PARAM.COMPARE', baseline=snapshot)

        self.assertEqual((block.Length.Value, block.Width.Value), (70.0, 50.0))
        self.assertEqual(_values(facade), {'block_length': 70.0, 'block_width': 50.0})
        self.assertEqual(doc.UndoCount - undo0, 1, list(doc.UndoNames))
        self.assertEqual(list(doc.UndoNames)[0], 'FoamCAD: Generate Variant')

        # One Undo; the history observer then syncs the names (and the
        # parameter registry parked on the table) from the document.
        doc.undo()
        facade.sync_semantics_from_document()
        self.assertEqual(doc.UndoCount, undo0)
        self.assertEqual((block.Length.Value, block.Width.Value), (100.0, 60.0))
        self.assertAlmostEqual(block.Shape.Volume, volume0)
        self.assertEqual(_values(facade), values0)

    def test_reopened_without_undo_record(self):
        self._reopen(keep_record=False)
        self._apply_variant_and_undo()

    def test_reopened_with_stale_undo_record(self):
        self._reopen(keep_record=True)
        self._apply_variant_and_undo()

    def test_removing_the_last_name_without_a_record_is_undoable(self):
        # ISSUE-26: with no record on a reopened document, a command that
        # emptied the names wrote nothing ("an empty table needs no record"),
        # so it was no undo step and Undo could not bring the name back.
        doc = FoamApp.newDocument('LastNameAuthor')
        doc.addObject('Part::Box', 'Block')
        doc.recompute()
        regions = RegionTable()
        author = _facade(doc, regions)
        self.assertTrue(_run(author, 'PARAM.REGISTER', name='Block length',
                             value=Quantity(10.0, 'mm')).succeeded)
        save_to_document(doc, regions)
        history.save_to_document(author)
        doc.removeObject(UNDO_RECORD_OBJECT)
        path = str(Path(tempfile.mkdtemp()) / 'last_name.FCStd')
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)

        self.doc = doc = FoamApp.openDocument(path)
        doc.UndoMode = 1
        graph, journal = history.load_from_document(doc)
        regions = load_from_document(doc)
        regions.bind_document(doc.Name)
        facade = _facade(doc, regions, graph, journal)
        self.assertEqual(_values(facade), {'block_length': 10.0})
        undo0 = doc.UndoCount

        result = _run(facade, 'PARAM.UNREGISTER', parameter='block_length')
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(_values(facade), {})
        self.assertEqual(doc.UndoCount - undo0, 1, list(doc.UndoNames))

        doc.undo()
        facade.sync_semantics_from_document()
        self.assertEqual(_values(facade), {'block_length': 10.0})

    def test_a_read_writes_no_undo_step(self):
        # The by-design half: a read (PARAM.COMPARE) changes no names and no
        # geometry, so it writes no record and adds no undo step.
        self._reopen(keep_record=False)
        undo0 = self.doc.UndoCount
        self.assertTrue(_run(self.facade, 'PARAM.COMPARE').succeeded)
        self.assertEqual(self.doc.UndoCount, undo0, list(self.doc.UndoNames))

    def test_undo_of_a_regenerate_restores_the_regenerate_pending_mark(self):
        # BUG-2478 (lane 3E): Set Only -> valid Regenerate -> Undo, as history_observer undoes (doc.undo, then the
        # facade re-reads the document's semantics). The registry must again say the value is set but the model is
        # still built with the old one, and Redo must clear it.
        self.doc = doc = FoamApp.newDocument('PendingMarkUndo')
        doc.UndoMode = 1
        box = doc.addObject('Part::Box', 'Block')
        box.Length = 10.0
        doc.recompute()
        facade = _facade(doc, RegionTable())

        def pending():
            return {r['export_name']: (r['value'], r['model_value']) for r in facade.parameters()
                    if r.get('regenerate_pending')}

        self.assertTrue(_run(facade, 'PARAM.REGISTER', name='Lid', value=Quantity(10.0, 'mm')).succeeded)
        self.assertTrue(_run(facade, 'PARAM.BIND.PROPERTY', parameter='lid', object='Block',
                             property='Length').succeeded)
        self.assertEqual(pending(), {})
        self.assertTrue(_run(facade, 'PARAM.SET', parameter='lid', value=Quantity(12.0, 'mm')).succeeded)
        self.assertEqual(pending(), {'lid': (12.0, 10.0)})
        result = _run(facade, 'PARAM.REGENERATE')
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual((pending(), box.Length.Value), ({}, 12.0))

        doc.undo()
        facade.sync_semantics_from_document()
        self.assertEqual((pending(), box.Length.Value), ({'lid': (12.0, 10.0)}, 10.0))
        doc.redo()
        facade.sync_semantics_from_document()
        self.assertEqual((pending(), box.Length.Value), ({}, 12.0))


def _cad_session(name):
    from foamcad.cad.handlers import register_all as register_cad
    from foamcad.prep.handlers import register_all as register_prep
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    doc.MaxUndoStackSize = 200  # a console document keeps 20 steps; the GUI's default is 100 (BUG-242)
    facade = Facade(document=doc, graph=RevisionGraph(root_actor='user'), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal())
    register_cad(facade)
    register_prep(facade)  # DOC.HISTORY.* are registered with the prep handlers
    return doc, facade


def _content(doc):
    """What the model is, not how many steps it took: name, type, volume, faces."""
    def shape(o):
        s = getattr(o, 'Shape', None)
        return None if s is None or s.isNull() else (round(s.Volume, 6), len(s.Faces))
    return sorted((o.Name, o.TypeId, shape(o)) for o in doc.Objects)


@unittest.skipIf(FoamApp is None, native_reason())
class NativeUndoRedoCycleTests(unittest.TestCase):
    """N9-04 / PLAN-015 section 12.3 "Undo/redo": exact history and content at every boundary."""

    CYCLES = 100

    def _box(self, facade, edge):
        q = Quantity(float(edge), 'mm')
        return _run(facade, 'CAD.PRIMITIVE.CREATE', kind='box', length=q, width=q, height=q)

    def test_hundred_edit_undo_redo_cycles_across_two_documents(self):
        docs = {k: _cad_session('UndoCycle' + k) for k in 'AB'}
        try:
            expected = {k: [] for k in docs}  # per document: content after each kept edit
            for k, (doc, _) in docs.items():
                expected[k].append(_content(doc))
            for cycle in range(self.CYCLES):
                key = 'AB'[cycle % 2]            # strict interleaving; other document must not move
                other = 'BA'[cycle % 2]
                doc, facade = docs[key]
                other_doc, other_facade = docs[other]
                # As in the GUI, the document being edited is the active one. FoamCAD parks an empty
                # "-> label" placeholder on the active document when another one opens a transaction
                # (BUG-1441, see test_edit_on_a_background_document_parks_nothing_in_the_active_one).
                FoamApp.setActiveDocument(doc.Name)
                other_content = _content(other_doc)
                other_undo, other_head = list(other_doc.UndoNames), other_facade.head
                before = _content(doc)
                head0, undo0 = facade.head, list(doc.UndoNames)
                self.assertEqual(before, expected[key][-1], 'cycle %d %s drifted before the edit' % (cycle, key))

                result = self._box(facade, 5 + cycle)
                self.assertTrue(result.succeeded, result.message)
                after = _content(doc)
                self.assertEqual(len(after), len(before) + 1, 'cycle %d one object added' % cycle)
                added = [row for row in after if row not in before]
                self.assertEqual(len(added), 1)
                self.assertAlmostEqual(added[0][2][0], float(5 + cycle) ** 3, places=3)
                self.assertEqual(len(doc.UndoNames), len(undo0) + 1, 'cycle %d exactly one undo step' % cycle)
                self.assertNotEqual(facade.head, head0)
                head1 = facade.head

                undone = _run(facade, 'DOC.HISTORY.UNDO')
                self.assertTrue(undone.succeeded, undone.message)
                self.assertEqual(_content(doc), before, 'cycle %d undo restores the exact content' % cycle)
                self.assertEqual(facade.head, head0)
                self.assertEqual(list(doc.UndoNames), undo0)

                redone = _run(facade, 'DOC.HISTORY.REDO')
                self.assertTrue(redone.succeeded, redone.message)
                self.assertEqual(_content(doc), after, 'cycle %d redo restores the exact content' % cycle)
                self.assertEqual(facade.head, head1)
                self.assertEqual(len(doc.UndoNames), len(undo0) + 1)

                # A second redo has nothing to do and must not change anything.
                self.assertFalse(_run(facade, 'DOC.HISTORY.REDO').succeeded)
                self.assertEqual(_content(doc), after)

                # The other document saw none of it.
                self.assertEqual(_content(other_doc), other_content, 'cycle %d leaked into %s' % (cycle, other))
                self.assertEqual(list(other_doc.UndoNames), other_undo)
                self.assertEqual(other_facade.head, other_head)

                if cycle % 3 == 2:   # undo and keep it undone: a new edit must drop the redo list
                    self.assertTrue(_run(facade, 'DOC.HISTORY.UNDO').succeeded)
                    self.assertEqual(_content(doc), before)
                    self.assertTrue(self._box(facade, 5 + cycle).succeeded)
                    self.assertFalse(_run(facade, 'DOC.HISTORY.REDO').succeeded, 'redo list dropped by a new edit')
                expected[key].append(_content(doc))
            # Unwind everything: each document walks back through its exact recorded contents.
            for key, (doc, facade) in docs.items():
                for want in reversed(expected[key][:-1]):
                    self.assertTrue(_run(facade, 'DOC.HISTORY.UNDO').succeeded)
                    self.assertEqual(_content(doc), want)
                self.assertEqual(_content(doc), expected[key][0])
        finally:
            for doc, _ in docs.values():
                FoamApp.closeDocument(doc.Name)

    def test_edit_on_a_background_document_parks_nothing_in_the_active_one(self):
        active, _ = _cad_session('UndoActive')
        worker, facade = _cad_session('UndoBackground')
        try:
            FoamApp.setActiveDocument(active.Name)
            self.assertTrue(self._box(facade, 10).succeeded)  # e.g. an offloaded result landing, an MCP edit
            self.assertEqual(list(worker.UndoNames), ['FoamCAD: Primitive Create'])
            self.assertEqual(list(active.UndoNames), [], 'a dead "-> label" Undo press in the document the user is in')
        finally:
            FoamApp.closeDocument(worker.Name)
            FoamApp.closeDocument(active.Name)

    def test_a_refused_edit_leaves_no_record_and_no_step(self):
        doc, facade = _cad_session('UndoRefused')
        try:
            self.assertTrue(self._box(facade, 10).succeeded)
            content, undo, head = _content(doc), list(doc.UndoNames), facade.head
            revisions = len(list(facade._graph.revisions())) if hasattr(facade._graph, 'revisions') else None
            bad = _run(facade, 'CAD.PRIMITIVE.CREATE', kind='nonsense')
            self.assertFalse(bad.succeeded)
            self.assertEqual(_content(doc), content)
            self.assertEqual(list(doc.UndoNames), undo)
            self.assertEqual(facade.head, head)
            if revisions is not None:
                self.assertEqual(len(list(facade._graph.revisions())), revisions)
        finally:
            FoamApp.closeDocument(doc.Name)


if __name__ == '__main__':
    unittest.main()
