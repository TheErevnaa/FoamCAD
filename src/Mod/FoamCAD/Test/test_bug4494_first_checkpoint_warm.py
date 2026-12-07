# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4494: the first autosave checkpoint of the airliner held the GUI 766 ms (later calls 55 ms). Sampled on ERE-3:
585 ms re-parsing the 47 MB workflow property for the fields a save keeps (``workflow._previous_fields``) and 320 ms
encoding every revision row (a history from before BUG-077, which `restore` cannot seed). Now the open keeps those
fields (``persistence.loaded_fields``) and the rows are encoded between GUI turns after the open
(``persistence.warm``, scheduled by ``autosave.warm_workflow``). The bytes written are unchanged. Plain CPython."""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from foamcad.agent import persistence, workflow  # noqa: E402
from test_persistence_load_cache import REVISIONS, Document, _facade, _history, _step  # noqa: E402


def _legacy(document):
    """Rewrite the stored history as a pre-BUG-077 writer did (full inventories, no deltas): nothing can be seeded."""
    payload = json.loads(document.FoamCADWorkflow)
    for row in payload["graph"]["items"]["revisions"]:
        items = row["items"]
        items.pop("body_inventory_delta")
        items["body_inventory"] = {"$type": "mapping", "items": {}}
    document.FoamCADWorkflow = json.dumps(payload, sort_keys=True)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.document = Document()
        graph, journal = _history()
        persistence.save_to_document(_facade(graph, journal, self.document), recipes={"r": {"steps": []}})
        _legacy(self.document)
        self.stored = self.document.FoamCADWorkflow

    def reference(self):
        """The bytes the first write after opening makes with no warm-up and no kept fields."""
        other = Document()
        other.FoamCADWorkflow = self.stored
        with mock.patch.object(persistence, "_LOADED", {}):
            graph, journal = persistence.load_from_document(other)
        persistence._ENCODED.pop(graph, None)
        persistence._ENCODED.pop(journal, None)
        return workflow.persist(_facade(graph, journal, other))[0]


class KeptFields(Fixture):
    def test_the_first_persist_does_not_parse_the_property_again(self):
        graph, journal = persistence.load_from_document(self.document)
        facade = _facade(graph, journal, self.document)
        with mock.patch.object(workflow, "_previous_fields", wraps=workflow._previous_fields) as light, \
                mock.patch.object(workflow.json, "loads", wraps=json.loads) as loads:
            text, payload = workflow.persist(facade)
        self.assertEqual(light.call_count + loads.call_count, 0)
        self.assertEqual(text, self.reference())
        self.assertEqual(payload["recipes"], {"r": {"steps": []}})
        self.assertNotIn(graph, persistence._LOADED)  # given once

    def test_a_property_changed_since_the_open_is_read_again(self):
        graph, journal = persistence.load_from_document(self.document)
        changed = json.loads(self.document.FoamCADWorkflow)
        changed["recipes"]["s"] = {"steps": []}
        self.document.FoamCADWorkflow = json.dumps(changed, sort_keys=True)
        self.assertIsNone(persistence.loaded_fields(graph, self.document.FoamCADWorkflow))
        _text, payload = workflow.persist(_facade(graph, journal, self.document))
        self.assertEqual(sorted(payload["recipes"]), ["r", "s"])


class Counted(Document):
    """A document that counts reads of its workflow property and says it has one (PropertiesList)."""

    reads = 0

    def __getattribute__(self, name):
        if name == "FoamCADWorkflow":
            object.__setattr__(self, "reads", object.__getattribute__(self, "reads") + 1)
        return object.__getattribute__(self, name)

    @property
    def PropertiesList(self):  # noqa: N802 - FoamCAD attribute name
        return ["Label", "FoamCADWorkflow"] if "FoamCADWorkflow" in self.__dict__ else ["Label"]


class FirstSaveReadsNothing(Fixture):
    """R30 part B: the first checkpoint read the 47 MB property back twice (45 ms each: persist's compare and
    save_to_document's hasattr) and hashed it (9 ms). A document observer counts writes of the property from the
    open on; while there were none, the first save keeps the fields from the open and reads nothing."""

    def setUp(self):
        super().setUp()
        watch = mock.patch.object(persistence, "_WATCH", [object()])  # as if FoamApp took the observer
        writes = mock.patch.object(persistence, "_WRITES", {})
        watch.start(), writes.start()
        self.addCleanup(watch.stop)
        self.addCleanup(writes.stop)
        self.counted = Counted()
        self.counted.FoamCADWorkflow = self.stored

    def test_unwritten_since_the_open_reads_nothing_and_writes_the_same_bytes(self):
        graph, journal = persistence.load_from_document(self.counted)
        self.counted.reads = 0
        text, payload = workflow.persist(_facade(graph, journal, self.counted))
        self.assertEqual(self.counted.reads, 0)
        self.assertEqual(text, self.reference())
        self.assertEqual(payload["recipes"], {"r": {"steps": []}})
        self.assertNotIn(graph, persistence._LOADED)  # given once

    def test_a_write_since_the_open_is_read_again(self):
        graph, journal = persistence.load_from_document(self.counted)
        changed = json.loads(self.stored)
        changed["recipes"]["s"] = {"steps": []}
        self.counted.FoamCADWorkflow = json.dumps(changed, sort_keys=True)
        persistence._PropertyWrites().slotChangedDocument(self.counted, "FoamCADWorkflow")
        self.assertIsNone(persistence.unwritten_fields(graph, self.counted))
        _text, payload = workflow.persist(_facade(graph, journal, self.counted))
        self.assertEqual(sorted(payload["recipes"]), ["r", "s"])

    def test_other_properties_and_other_documents_do_not_count(self):
        graph, _journal = persistence.load_from_document(self.counted)
        persistence._PropertyWrites().slotChangedDocument(self.counted, "Label")
        persistence._PropertyWrites().slotChangedDocument(Document(), "FoamCADWorkflow")
        self.assertIsNotNone(persistence.unwritten_fields(graph, self.counted))

    def test_without_the_gui_counter_nothing_is_counted(self):
        with mock.patch.object(persistence, "_WATCH", [None]):  # the GUI has not registered the counter
            graph, _journal = persistence.load_from_document(self.counted)
        self.assertIsNone(persistence.unwritten_fields(graph, self.counted))  # the save reads it, as before


class WarmUp(Fixture):
    def test_warmed_rows_are_not_encoded_again_and_the_bytes_match(self):
        expected = self.reference()
        graph, journal = persistence.load_from_document(self.document)
        self.assertEqual(len(persistence._ENCODED.get(graph, {})), 0)  # legacy rows: nothing seeded
        rounds = 0
        while not persistence.warm(graph, journal, 0.002):  # small slices, as between GUI turns
            rounds += 1
            self.assertLess(rounds, 10000)
        self.assertGreater(rounds, 0)
        with mock.patch.object(persistence, "_inventory_delta", wraps=persistence._inventory_delta) as delta, \
                mock.patch.object(persistence, "_cached", wraps=persistence._cached) as cached, \
                mock.patch.object(persistence.json, "dumps", wraps=json.dumps) as dumps:
            text = workflow.persist(_facade(graph, journal, self.document))[0]
        self.assertEqual(text, expected)
        self.assertEqual(delta.call_count, 1)    # only the draft head; before: every revision
        self.assertEqual(cached.call_count, 1)
        self.assertLessEqual(dumps.call_count, 4)  # the shell and small parts, not a row each

    def test_nothing_left_after_a_warm_or_a_write(self):
        graph, journal = persistence.load_from_document(self.document)
        self.assertFalse(persistence.warm(graph, journal, 0.0))
        self.assertTrue(persistence.warm(graph, journal, 60.0))
        self.assertTrue(persistence.warm(graph, journal, 0.0))
        _step(graph, journal, REVISIONS + 1)   # more history: the new committed row is warmed next
        self.assertFalse(persistence.warm(graph, journal, 0.0))
        self.assertTrue(persistence.warm(graph, journal, 60.0))

    def test_gui_hooks(self):
        source = (HERE.parent / "Gui" / "history_observer.py").read_text(encoding="utf-8")
        self.assertIn("_INSTANCE.on_opened = warm_workflow", source)
        self.assertIn("self.on_opened(document)", source)
        autosave = (HERE.parent / "Gui" / "autosave.py").read_text(encoding="utf-8")
        self.assertIn("persistence.warm(facade._graph, facade.journal, _WARM_SLICE_S)", autosave)
        driver = (HERE.parent / "Gui" / "save_driver.py").read_text(encoding="utf-8")
        self.assertEqual(driver.count("warm=_warm_workflow"), 3)  # checkpoint, Save, Save As
        commands = (HERE.parent / "Gui" / "commands.py").read_text(encoding="utf-8")
        self.assertIn("FoamApp.addDocumentObserver(persistence._WATCH[0])", commands)  # the kernel side never imports FoamApp


class SaveFinishesTheWarmUpFirst(unittest.TestCase):
    """R30 part B (ERE-3): the warm-up from the open was still running when the first checkpoint came (it starts
    about 4 s after the open on the airliner), and beginExternalSave encoded the rest in one turn (139-429 ms). A
    worker save or checkpoint now takes the remaining warm-up slices one GUI turn each, then begins."""

    def setUp(self):
        import tempfile

        from Gui import save_driver
        from test_save_driver import Backend, EngineDoc, Sched

        self.save_driver = save_driver
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sched, self.fell, self.dropped = Sched(), [], []
        self.doc, self.backend = EngineDoc(self.tmp.name, seq=5), Backend(5)
        self.begun = []
        begin = self.doc.beginExternalSave
        self.doc.beginExternalSave = lambda target=None: (self.begun.append(target), begin(target))[1]

    def job(self, warm, docs=None):
        doc = self.doc
        return self.save_driver.WorkerSave(
            doc, self.backend, schedule=self.sched, after=self.sched.after,
            docs=docs or (lambda: {doc.Name: doc}), on_fallback=self.fell.append, on_dropped=self.dropped.append,
            warm=warm)

    def turn(self):
        timers, self.sched.timers = self.sched.timers, []
        for fn in timers:
            fn()

    def test_slices_one_a_turn_then_begins(self):
        left = [3]

        def warm(doc):
            left[0] -= 1
            return left[0] <= 0

        job = self.job(warm)
        self.assertTrue(job.start())                      # taken: the call itself ran one slice only
        self.assertEqual((job.state, left[0], self.begun), ("warming", 2, []))
        self.turn()
        self.assertEqual((job.state, left[0], self.begun), ("warming", 1, []))
        self.turn()                                       # the last slice: the save begins in the same turn
        self.assertEqual(left[0], 0)
        self.assertEqual(len(self.begun), 1)
        self.assertEqual(job.state, "sidecar")
        self.assertEqual(self.fell, [])

    def test_nothing_to_warm_begins_at_once(self):
        job = self.job(lambda doc: True)
        self.assertTrue(job.start())
        self.assertEqual((job.state, len(self.begun)), ("sidecar", 1))

    def test_a_failing_warm_up_never_stops_the_save(self):
        def warm(doc):
            raise RuntimeError("boom")

        job = self.job(warm)
        self.assertTrue(job.start())
        self.assertEqual((job.state, len(self.begun)), ("sidecar", 1))

    def test_a_document_closed_while_warming_is_dropped(self):
        docs = {self.doc.Name: self.doc}
        job = self.job(lambda doc: False, docs=lambda: docs)
        job.start()
        docs.clear()
        self.turn()
        self.assertEqual((job.state, self.begun, self.fell), ("dropped", [], []))
        self.assertEqual(self.dropped, [job])


if __name__ == "__main__":
    unittest.main()
