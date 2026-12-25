# SPDX-License-Identifier: LGPL-2.1-or-later
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch
try:
    from _module_stubs import patch_modules
except ImportError:
    from Test._module_stubs import patch_modules
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui.history_observer import HistoryObserver
from foamcad.observer import DocumentSnapshot, ObjectSnapshot
from foamcad.revision import RevisionGraph, OperationJournal
from foamcad.capability.modes import default_policy


class NativeHistoryTests(unittest.TestCase):
    def setUp(self):
        # These tests cover the direct recompute; the scheduled one (P7-NAT, NF-014) needs a live GUI.
        env = patch.dict("os.environ", {"FOAMCAD_NATIVE_TASKS": "0"})
        env.start()
        self.addCleanup(env.stop)
        self.document = types.SimpleNamespace(Name='Doc', value=10, Restoring=False)
        self.facade = types.SimpleNamespace(_graph=RevisionGraph(root_actor='human'),
                                           journal=OperationJournal(), _policy=default_policy())
        def capture(doc):
            result = DocumentSnapshot()
            result.add(ObjectSnapshot.of('Box', 'Part::Box', properties={'Length': doc.value}))
            return result
        self.saved = []
        self.observer = HistoryObserver(lambda _doc: self.facade, capture,
                                        lambda facade: self.saved.append(str(facade._graph.head)))
        self.observer.state(self.document)

    def test_native_commit_advances_expected_revision_and_is_checkpoint_only(self):
        old = self.facade._graph.head
        self.observer.slotOpenTransaction(self.document, 'Edit height')
        self.document.value = 20
        self.observer.slotCommitTransaction(self.document)
        self.assertNotEqual(old, self.facade._graph.head)
        entries = list(self.facade.journal)
        self.assertEqual(len(entries), 1)
        self.assertIn('checkpoint-only', entries[0].source)
        self.assertEqual(entries[0].modified, ['Box'])

    def test_changes_since_checkpoint_are_tracked_per_document(self):
        # BUG-343: App.Document has no isModified(); the observer's own signals are the record.
        obj = types.SimpleNamespace(Document=self.document)
        self.assertFalse(self.observer.unsaved_changes(self.document))
        self.observer.slotChangedObject(obj, 'Length')
        self.assertTrue(self.observer.unsaved_changes(self.document))
        self.observer.mark_checkpointed(self.document)
        self.assertFalse(self.observer.unsaved_changes(self.document))
        self.observer.slotCreatedObject(obj)
        self.assertTrue(self.observer.unsaved_changes(self.document))
        self.observer.mark_checkpointed(self.document)
        self.observer.slotDeletedObject(obj)
        self.assertTrue(self.observer.unsaved_changes(self.document))

    def test_a_real_save_clears_the_unsaved_changes(self):
        obj = types.SimpleNamespace(Document=self.document)
        self.observer.slotChangedObject(obj, 'Length')
        self.observer.slotFinishSaveDocument(self.document, 'a.FCStd')
        self.assertFalse(self.observer.unsaved_changes(self.document))

    def test_interacting_while_a_governed_command_or_preview_owns_a_document(self):
        self.assertFalse(self.observer.interacting())
        with self.observer.suspend(self.document):
            self.assertTrue(self.observer.interacting())
        self.assertFalse(self.observer.interacting())
        with self.observer.suspend_all():
            self.assertTrue(self.observer.interacting())
        self.assertFalse(self.observer.interacting())

    def test_governed_and_nested_preview_changes_not_double_counted(self):
        with self.observer.suspend(self.document):
            with self.observer.suspend(self.document):
                self.document.value = 25
                self.observer.slotCommitTransaction(self.document)
        self.observer.slotCommitTransaction(self.document)
        self.assertEqual(len(list(self.facade.journal)), 0)

    def test_untracked_native_edit_before_governed_command_is_recorded(self):
        self.document.value = 11
        with self.observer.suspend(self.document):
            self.document.value = 20
        self.assertEqual(len(list(self.facade.journal)), 1)

    def test_undo_redo_create_honest_new_observations(self):
        self.document.value = 20
        self.observer.slotCommitTransaction(self.document)
        self.document.value = 10
        self.observer.slotUndoDocument(self.document)
        self.document.value = 20
        self.observer.slotRedoDocument(self.document)
        self.assertEqual(len(list(self.facade.journal)), 3)

    def test_undo_redo_fold_into_one_workflow_row(self):
        # TI-B-020: the journal stays append-only; the Workflow view folds a
        # run of Undo/Redo observations into one row after the real edit.
        from Gui.history_observer import journal_rows
        self.observer.slotOpenTransaction(self.document, 'Edit height')
        self.document.value = 20
        self.observer.slotCommitTransaction(self.document)
        for value, slot in ((10, self.observer.slotUndoDocument),
                            (20, self.observer.slotRedoDocument),
                            (10, self.observer.slotUndoDocument)):
            self.document.value = value
            slot(self.document)
        self.assertEqual(len(list(self.facade.journal)), 4)
        rows = journal_rows(self.facade.journal)
        self.assertEqual([row[0] for row in rows],
                         ['Edit height', 'Undo/Redo (Undo x2, Redo x1)'])
        self.assertEqual([child[1] for child in rows[1][3]], ['Undo', 'Redo', 'Undo'])

    def test_redo_recompute_is_deferred_and_not_a_new_edit(self):
        # TI-B-019: never recompute inside the undo/redo signal.
        queued = []
        self.observer.defer = lambda msec, callback: queued.append((msec, callback))
        recomputed = []
        self.document.Name = 'Doc'
        self.document.Objects = [types.SimpleNamespace(State=['Touched'])]
        self.document.recompute = lambda: recomputed.append(True)
        self.observer.states = {}
        self.observer.state(self.document)
        self.document.value = 20
        self.observer.slotRedoDocument(self.document)
        self.assertEqual(recomputed, [])
        self.assertEqual([msec for msec, _ in queued], [0])
        self.document.value = 30  # the recompute's own result
        queued[0][1]()
        self.assertEqual(recomputed, [True])
        self.observer.slotCommitTransaction(self.document)
        self.assertEqual(len(list(self.facade.journal)), 1)

    def test_deferred_recompute_skips_a_closed_document(self):
        queued = []
        self.observer.defer = lambda msec, callback: queued.append(callback)
        self.document.Name = 'Doc'
        self.observer.states = {}
        self.observer.state(self.document)
        self.observer.slotUndoDocument(self.document)
        self.observer.slotDeletedDocument(self.document)
        queued[0]()  # must not raise or touch the closed document
        self.assertNotIn('Doc', self.observer.states)

    def test_save_records_untransactioned_changes_and_persists_current_head(self):
        self.document.value = 30
        self.observer.slotStartSaveDocument(self.document, 'model.FCStd')
        self.assertEqual(self.saved, [str(self.facade._graph.head)])
        self.assertEqual(len(list(self.facade.journal)), 1)

    def test_only_finished_save_retires_recovery_candidates(self):
        calls = []
        self.observer.recovery_store = types.SimpleNamespace(
            retire=lambda document, **kwargs: calls.append((document, kwargs)) or 1)
        self.observer.slotStartSaveDocument(self.document, 'renamed.FCStd')
        self.assertEqual(calls, [])
        self.observer.slotFinishSaveDocument(self.document, 'renamed.FCStd')
        self.assertEqual(calls, [(self.document, {
            'reason': 'saved', 'saved_path': 'renamed.FCStd'})])

    def test_programmatic_close_forgets_ownership_without_retiring(self):
        calls = []
        self.observer.recovery_store = types.SimpleNamespace(
            forget=lambda document: calls.append(document))
        self.observer.slotDeletedDocument(self.document)
        self.assertEqual(calls, [self.document])
        self.assertNotIn(id(self.document), self.observer.states)

    def test_restore_is_not_a_human_edit(self):
        self.document.Restoring = True
        self.observer.slotCreatedObject(types.SimpleNamespace(Document=self.document))
        self.document.value = 30
        self.document.Restoring = False
        self.observer.finish_restores()
        self.observer.slotCommitTransaction(self.document)
        self.assertEqual(len(list(self.facade.journal)), 0)

    def test_noop_commit_does_not_add_history(self):
        self.observer.slotCommitTransaction(self.document)
        self.assertEqual(len(list(self.facade.journal)), 0)

    def test_temporary_preview_documents_are_excluded_and_released(self):
        temporary = types.SimpleNamespace(Name='Temporary', value=0, Restoring=False)
        with self.observer.suspend_all():
            self.observer.slotCreatedDocument(temporary)
            temporary.value = 100
            self.observer.slotCommitTransaction(temporary)
            self.observer.slotDeletedDocument(temporary)
        self.assertNotIn(id(temporary), self.observer.states)
        self.assertEqual(len(list(self.facade.journal)), 0)
        self.document.value = 11
        self.observer.slotCommitTransaction(self.document)
        self.assertEqual(len(list(self.facade.journal)), 1)


class FolderShowGuardTests(unittest.TestCase):
    """BUG-002: only a native show of a folder queues the operand re-hide."""

    def setUp(self):
        from Gui.history_observer import FolderShowGuard
        self.queued, self.is_busy = [], False
        self.guard = FolderShowGuard(lambda _doc: self.is_busy,
                                     lambda _ms, fn: self.queued.append(fn))
        self.doc = types.SimpleNamespace(Name='Doc', Restoring=False, Transacting=False)

    def obj(self, type_id='App::DocumentObjectGroup', visible=True):
        return types.SimpleNamespace(Name='Folder', Document=self.doc, Visibility=visible,
                                     isDerivedFrom=lambda t: t == type_id)

    def test_showing_a_folder_queues_one_rehide(self):
        self.guard.slotChangedObject(self.obj(), 'Visibility')
        self.assertEqual(len(self.queued), 1)

    def test_the_rehide_is_part_of_the_show_and_no_step_of_its_own(self):
        # BUG-5074: a client that asked for the revision between the show and the re-hide was refused as stale
        from contextlib import contextmanager
        from unittest import mock
        log = []

        class Operand:
            Name = 'Tool'
            Visibility = True

            def __setattr__(self, name, value):
                log.append((name, value))

        @contextmanager
        def suspend(document):
            log.append('recorded so far')
            yield
            log.append('taken as it is')
        folder, cut, tool = self.obj(), types.SimpleNamespace(Name='Cut', Visibility=True), Operand()
        self.doc.getObject = lambda name: folder
        app = types.SimpleNamespace(listDocuments=lambda: {'Doc': self.doc})
        with patch_modules({'FoamApp': app}), \
                mock.patch('Gui.history_observer.suspend', suspend), \
                mock.patch('foamcad.cad.assembly_operations._shown_tree', return_value=[cut]), \
                mock.patch('foamcad.cad.assembly_operations._consumed_operands', return_value=[tool]):
            self.guard._rehide('Doc', 'Folder', {('Doc', 'Tool'): tool})
        self.assertEqual(log, ['recorded so far', ('Visibility', False), 'taken as it is'])

    def test_hide_other_properties_bodies_and_governed_commands_are_ignored(self):
        self.guard.slotChangedObject(self.obj(visible=False), 'Visibility')
        self.guard.slotChangedObject(self.obj(), 'Label')
        self.guard.slotChangedObject(self.obj('Part::Feature'), 'Visibility')
        for flush in self.queued:  # BUG-4586: a body show is only noted; with no folder shown nothing is re-hidden
            flush()
        self.queued.clear()
        self.doc.Restoring = True
        self.guard.slotChangedObject(self.obj(), 'Visibility')
        self.doc.Restoring, self.is_busy = False, True
        self.guard.slotChangedObject(self.obj(), 'Visibility')
        self.assertEqual(self.queued, [])


if __name__ == '__main__':
    unittest.main()
