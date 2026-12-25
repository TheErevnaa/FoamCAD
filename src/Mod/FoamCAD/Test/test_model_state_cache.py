"""Document notifications invalidate exact state reuse, including undo/delete."""
import unittest
from types import SimpleNamespace
from Gui.model_state import ModelStateCache


class ModelStateCacheTests(unittest.TestCase):
    def test_reuses_unchanged_state_and_invalidates_native_edit(self):
        doc = SimpleNamespace(value=1)
        cache = ModelStateCache()
        builds = []
        def build(document):
            builds.append(document.value)
            return (document.value,)
        self.assertEqual(cache.get(doc, build), (1,))
        self.assertEqual(cache.get(doc, build), (1,))
        self.assertEqual(builds, [1])
        doc.value = 2
        cache.slotChangedObject(SimpleNamespace(Document=doc), 'Length')
        self.assertEqual(cache.get(doc, build), (2,))
        self.assertEqual(builds, [1, 2])

    def test_undo_recompute_and_close_release_cache(self):
        doc = SimpleNamespace()
        cache = ModelStateCache()
        for event in (cache.slotUndoDocument, cache.slotRedoDocument,
                      cache.slotRecomputedDocument, cache.slotDeletedDocument):
            cache.get(doc, lambda doc: ('state',))
            event(doc)
            self.assertNotIn(id(doc), cache.values)

    def test_an_aborted_transaction_puts_the_count_back(self):  # BUG-3173 r2
        doc = SimpleNamespace()
        cache = ModelStateCache()
        cache.slotCreatedObject(SimpleNamespace(Document=doc))
        opened_at = cache.generation(doc)
        cache.slotOpenTransaction(doc, 'dry run')
        made = SimpleNamespace(Document=doc)
        cache.slotCreatedObject(made)
        cache.slotChangedObject(made, 'Shape')
        cache.slotDeletedObject(made)
        self.assertNotEqual(cache.generation(doc), opened_at)
        cache.get(doc, lambda d: ('state',))
        cache.slotAbortTransaction(doc)
        self.assertEqual(cache.generation(doc), opened_at)
        self.assertNotIn(id(doc), cache.values)

    def test_a_committed_transaction_keeps_its_changes(self):
        doc = SimpleNamespace()
        cache = ModelStateCache()
        cache.slotOpenTransaction(doc, 'Pull')
        cache.slotCreatedObject(SimpleNamespace(Document=doc))
        cache.slotCommitTransaction(doc)
        changed = cache.generation(doc)
        self.assertEqual(changed, 1)
        cache.slotAbortTransaction(doc)  # nothing open: an abort without an open leaves the count
        self.assertEqual(cache.generation(doc), changed)

    def test_the_scene_of_a_new_document_is_not_a_model_change(self):  # BUG-5028
        doc = SimpleNamespace()
        cache = ModelStateCache()
        for name in ('FoamCADScene', 'FoamCADLight001', 'FoamCADGrid', 'FoamCADSceneFolder'):
            cache.get(doc, lambda d: ('state',))
            obj = SimpleNamespace(Document=doc, Name=name)
            cache.slotCreatedObject(obj)
            cache.slotChangedObject(obj, 'Placement')
            cache.slotDeletedObject(obj)
            self.assertNotIn(id(doc), cache.values)  # the exact digest lists every object
        self.assertEqual(cache.generation(doc), 0)
        cache.slotCreatedObject(SimpleNamespace(Document=doc, Name='Wall'))
        self.assertEqual(cache.generation(doc), 1)


if __name__ == '__main__':
    unittest.main()
