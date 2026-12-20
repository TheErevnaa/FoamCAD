# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4523 (plain CPython, stubbed FoamApp/FoamGui): the first session of a just-opened document restored its whole
workflow history in one GUI turn (4-6 s and ~4 M objects for the airliner's 47 MB, from a ribbon IsActive poll or
the worker warmer). Now polls take the cheap answer while the history restores in slices between turns, and the
history restored in slices is the one a synchronous restore makes, down to the bytes the next save writes."""
import gc
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _module_stubs import ModuleStubs, patch_modules  # noqa: E402
from foamcad.agent import persistence  # noqa: E402
from test_persistence_load_cache import Document, _facade, _history  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock()})
with _STUBS:
    from Gui import commands  # noqa: E402
    from Gui import commands_param  # noqa: E402
    from Gui import commands_ux  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _saved_document():
    document = Document()
    graph, journal = _history()
    persistence.save_to_document(_facade(graph, journal, document), recipes={"r": {"steps": []}})
    return document


def _sliced(steps, gc_between=False):
    """Run a step generator one step per 'turn', with other work (a gc pass) between turns; (result, turns)."""
    turns = 0
    while True:
        try:
            next(steps)
        except StopIteration as stop:
            return stop.value, turns
        turns += 1
        if gc_between and turns % 97 == 0:
            gc.collect(0)


def _state(graph, journal):
    """Everything restore makes: the graph, the journal and the encoding seeds the next save reuses."""
    seeds_graph = persistence._ENCODED.get(graph)
    seeds_journal = persistence._ENCODED.get(journal)
    return (graph.to_dict(), [entry.to_dict() for entry in journal],
            {key: (hit[0], hit[1], hit[2]) for key, hit in (seeds_graph or {}).items()},
            [(hit[0].to_dict(), hit[1], hit[2]) for hit in (seeds_journal or [])])


class ParseSteps(unittest.TestCase):
    def test_the_property_parses_to_what_json_loads_makes_a_row_at_a_time(self):
        text = _saved_document().FoamCADWorkflow
        expected = json.loads(text)
        value, turns = _sliced(persistence.parse_steps(text))
        self.assertEqual(value, expected)
        self.assertEqual(json.dumps(value, sort_keys=True), json.dumps(expected, sort_keys=True))
        rows = len(expected["graph"]["items"]["revisions"]) + len(expected["journal"])
        self.assertEqual(turns, rows)  # one turn per revision row and journal entry, nothing larger

    def test_other_spacing_and_other_shapes_parse_the_same(self):
        payload = json.loads(_saved_document().FoamCADWorkflow)
        for text in (json.dumps(payload, indent=1), json.dumps(payload, separators=(",", ":")),
                     " \n" + json.dumps(payload) + " \n", json.dumps({"journal": {"not": "rows"}, "graph": [1, 2]}),
                     json.dumps({"journal": [], "graph": {"items": {"revisions": []}}}), "[1, 2]", '"text"'):
            self.assertEqual(_sliced(persistence.parse_steps(text))[0], json.loads(text))

    def test_malformed_text_fails_as_json_loads_does(self):
        text = _saved_document().FoamCADWorkflow
        for bad in (text[:-1], text + "}", text.replace('"journal": [', '"journal": [,', 1)):
            with self.assertRaises(json.JSONDecodeError):
                json.loads(bad)
            with self.assertRaises(json.JSONDecodeError):
                _sliced(persistence.parse_steps(bad))


class SlicedRestoreIsTheSynchronousOne(unittest.TestCase):
    def setUp(self):
        self.document = _saved_document()

    def _copy(self):
        document = Document()
        document.FoamCADWorkflow = self.document.FoamCADWorkflow
        return document

    def test_restore_steps_make_the_graph_journal_and_seeds_restore_makes(self):
        payload = json.loads(self.document.FoamCADWorkflow)
        (graph, journal), turns = _sliced(persistence.restore_steps(json.loads(self.document.FoamCADWorkflow)),
                                          gc_between=True)
        self.assertGreater(turns, 400)
        self.assertEqual(_state(graph, journal), _state(*persistence.restore(payload)))

    def test_a_sliced_load_is_the_synchronous_load_down_to_the_next_save(self):
        sync_graph, sync_journal = persistence.load_from_document(self.document)
        (graph, journal), _turns = _sliced(persistence.load_steps(self.document), gc_between=True)
        self.assertEqual(_state(graph, journal), _state(sync_graph, sync_journal))
        self.assertEqual(persistence._LOADED[graph], persistence._LOADED[sync_graph])
        sync_text, _ = persistence.save_to_document(_facade(sync_graph, sync_journal, self._copy()))
        text, _ = persistence.save_to_document(_facade(graph, journal, self._copy()))
        self.assertEqual(text, sync_text)

    def test_a_property_written_during_the_slices_is_restored_as_written(self):
        other = _saved_document()
        payload = json.loads(other.FoamCADWorkflow)
        payload["recipes"] = {"changed": {"steps": []}}
        written = json.dumps(payload, sort_keys=True)
        steps = persistence.load_steps(self.document)
        with mock.patch.object(persistence, "_WATCH", [object()]), mock.patch.dict(persistence._WRITES, {}):
            next(steps)
            next(steps)
            self.document.FoamCADWorkflow = written
            persistence._WRITES[id(self.document)] = 1
            (graph, _journal), _turns = _sliced(steps)
            self.assertEqual(persistence.unwritten_fields(graph, self.document)["recipes"], payload["recipes"])

    def test_an_empty_property_restores_nothing(self):
        document = Document()
        document.FoamCADWorkflow = ""
        self.assertEqual(_sliced(persistence.load_steps(document)), ((None, None), 0))


class DropRows(unittest.TestCase):
    """ERE-3 r33: the parsed rows were freed with the payload in one 44-106 ms turn; now a few at a time."""

    def test_the_rows_go_a_chunk_per_step(self):
        payload = {"graph": {"items": {"revisions": [{"r": i} for i in range(1000)]}},
                   "journal": [{"j": i} for i in range(300)], "recipes": {"r": 1}}
        steps = list(persistence.drop_rows(payload, chunk=64))
        self.assertEqual(len(steps), 16 + 5)
        self.assertEqual((payload["graph"]["items"]["revisions"], payload["journal"]), ([], []))
        self.assertEqual(payload["recipes"], {"r": 1})

    def test_other_shapes_are_left_alone(self):
        for payload in ({}, {"graph": None, "journal": "x"}, {"graph": {"items": []}}, [1, 2]):
            self.assertEqual(list(persistence.drop_rows(payload)), [])

    def test_load_steps_frees_the_rows_before_it_returns(self):
        document, freed = _saved_document(), []
        real = persistence.drop_rows

        def drop(payload):
            freed.append(payload)
            yield from real(payload)
        with mock.patch.object(persistence, "drop_rows", side_effect=drop):
            (graph, journal), _ = _sliced(persistence.load_steps(document))
        self.assertEqual(len(freed), 1)
        self.assertEqual((freed[0]["graph"]["items"]["revisions"], freed[0]["journal"]), ([], []))
        self.assertTrue(_state(graph, journal) == _state(*persistence.load_from_document(document)))


class Doc(Document):
    Restoring = False


class GuiRestore(unittest.TestCase):
    """The GUI side: polls start the sliced restore and get nothing until it ends; session() finishes it at once."""

    def setUp(self):
        self.doc = Doc()
        self.doc.FoamCADWorkflow = _saved_document().FoamCADWorkflow
        self.queue = []
        for patcher in (mock.patch.object(commands, "_later", side_effect=lambda fn, ms=0: self.queue.append(fn)),
                        mock.patch.dict(commands._SESSIONS, {}, clear=True),
                        mock.patch.dict(commands._RESTORES, {}, clear=True),
                        mock.patch.dict(commands._FAILED, {}, clear=True),
                        mock.patch.object(commands, "forget", side_effect=lambda name: None),
                        mock.patch.object(commands.FoamApp, "listDocuments", return_value={"Doc": self.doc}),
                        mock.patch.object(commands.FoamApp, "ActiveDocument", self.doc),
                        mock.patch.object(persistence, "_WATCH", [object()]),
                        mock.patch.object(commands, "_GC_HOLD", [0, None]),
                        mock.patch.object(commands, "_FROZEN", set()),
                        mock.patch.object(commands, "_CLOSE_OBSERVER", []),
                        mock.patch.dict("os.environ", {"FOAMCAD_GC_FREEZE": ""})):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.gc_calls = []
        for name in ("freeze", "unfreeze", "collect"):  # recorded, never run on the test process
            patcher = mock.patch.object(gc, name, side_effect=lambda *a, name=name: self.gc_calls.append(name))
            patcher.start()
            self.addCleanup(patcher.stop)
        self.threshold = gc.get_threshold()
        self.addCleanup(gc.set_threshold, *self.threshold)

    def _run_turns(self, limit=100000):
        turns = 0
        while self.queue and turns < limit:
            self.queue.pop(0)()
            turns += 1
        return turns

    def test_polls_get_the_cheap_answer_and_build_nothing_in_their_turn(self):
        with mock.patch.object(persistence, "load_from_document") as synchronous:
            self.assertEqual(commands_param.registered_parameter_count(poll=True), 0)
            self.assertEqual(commands_ux.isolated_names(self.doc, poll=True), [])
            self.assertIsNone(commands.session_if_ready(self.doc))
        synchronous.assert_not_called()
        self.assertNotIn("Doc", commands._SESSIONS)
        self.assertEqual(list(commands._RESTORES), ["Doc"])  # one restore, however many polls asked
        young, middle, full = self.threshold
        self.assertEqual(gc.get_threshold(), (max(young, commands.RESTORE_GC_YOUNG), middle,
                                              max(full, commands.RESTORE_GC_FULL)))

    def test_the_slices_build_the_session_on_the_synchronous_history(self):
        called = []
        commands.session_if_ready(self.doc, then=lambda: called.append(True))
        with mock.patch.object(commands, "RESTORE_SLICE_S", 0.0):  # one step per turn
            turns = self._run_turns()
        self.assertGreater(turns, 400)
        facade = commands._SESSIONS["Doc"]
        self.assertIs(commands.session_if_ready(self.doc), facade)
        self.assertEqual(called, [True])
        self.assertEqual(gc.get_threshold(), self.threshold)  # put back at the end
        self.assertEqual(_state(facade._graph, facade.journal),
                         _state(*persistence.load_from_document(self.doc)))
        self.assertIs(facade.document, self.doc)

    def test_a_session_asked_for_while_the_file_is_read_is_not_kept(self):
        """M7 D-B058-1: a panel that followed the new, still empty document of a stepped open kept a session built
        on nothing, and the reopened model had no parameters for good."""
        self.doc.Restoring = True
        early = commands.session(self.doc)
        self.assertNotIn("Doc", commands._SESSIONS)
        self.doc.Restoring = False
        later = commands.session(self.doc)
        self.assertIsNot(later, early)
        self.assertIs(commands._SESSIONS["Doc"], later)

    def test_a_queued_restore_is_not_finished_on_a_document_still_being_read(self):
        """M7 D-B027-5: with a restore queued (`session_if_ready`), a docked panel asking `session` while the file was
        read finished the restore on the empty document and kept it: the reopened model lost its revision history."""
        self.doc.Restoring = True
        commands.session_if_ready(self.doc)
        early = commands.session(self.doc)
        self.assertNotIn("Doc", commands._SESSIONS)
        self.assertIn("Doc", commands._RESTORES, "the queued restore waits for the file")
        self.doc.Restoring = False
        with patch_modules({"PySide": mock.MagicMock()}):
            later = commands.session(self.doc)
        self.assertIsNot(later, early)
        self.assertIs(commands._SESSIONS["Doc"], later)

    def test_a_caller_that_needs_the_session_waits_with_the_event_loop_turning(self):
        commands.session_if_ready(self.doc)
        pumped = []
        qt = mock.MagicMock()
        qt.QtGui.QApplication.processEvents.side_effect = lambda flags: pumped.append(flags)
        with mock.patch.object(commands, "RESTORE_SLICE_S", 0.0), \
                patch_modules({"PySide": qt}), \
                mock.patch.object(persistence, "load_from_document",
                                  side_effect=AssertionError("restored in one turn")) as synchronous:
            for _ in range(5):
                self.queue.pop(0)()
            facade = commands.session(self.doc)
        synchronous.assert_not_called()
        self.assertGreater(len(pumped), 400)  # one event-loop pass between slices of one step each
        self.assertEqual(set(pumped), {qt.QtCore.QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents})
        self.assertIs(commands._SESSIONS["Doc"], facade)
        self.assertEqual(commands._RESTORES, {})
        self.assertFalse(commands._WAITING[0])
        self.assertEqual(gc.get_threshold(), self.threshold)
        self.assertEqual(_state(facade._graph, facade.journal),
                         _state(*persistence.load_from_document(self.doc)))

    def test_each_event_loop_pass_of_a_wait_runs_at_most_one_queued_slice(self):
        # ERE-3 r33: every pass of the wait queued one more slice, and Qt runs the timers due when a pass starts, so
        # pass n ran n slices (113 to 560 ms)
        commands.session_if_ready(self.doc)
        per_pass = []

        def process_events(flags):
            due, self.queue[:] = list(self.queue), []
            per_pass.append(len(due))
            for fn in due:
                fn()
        qt = mock.MagicMock()
        qt.QtGui.QApplication.processEvents.side_effect = process_events
        with mock.patch.object(commands, "RESTORE_SLICE_S", 0.0), patch_modules({"PySide": qt}):
            self.queue.pop(0)()
            facade = commands.session(self.doc)
        self.assertGreater(len(per_pass), 100)
        self.assertLessEqual(max(per_pass), 1)
        self.assertIs(commands._SESSIONS["Doc"], facade)
        self.assertEqual(_state(facade._graph, facade.journal),
                         _state(*persistence.load_from_document(self.doc)))

    def test_a_built_history_is_frozen_before_the_thresholds_go_back(self):
        commands.session_if_ready(self.doc)
        seen = []
        gc.freeze.side_effect = lambda: seen.append(gc.get_threshold())
        self._run_turns()
        self.assertEqual(len(seen), 1)
        self.assertNotEqual(seen[0], self.threshold)  # frozen while held: the due full pass never runs
        self.assertEqual(gc.get_threshold(), self.threshold)
        self.assertEqual(commands._FROZEN, {"Doc"})
        commands.FoamApp.addDocumentObserver.assert_called_with(commands._CLOSE_OBSERVER[0])

    def test_closing_a_frozen_document_collects_it_one_turn_later(self):
        commands.session_if_ready(self.doc)
        self._run_turns()
        self.gc_calls.clear()
        commands.forget.reset_mock()
        commands._CLOSE_OBSERVER[0].slotDeletedDocument(self.doc)
        commands.forget.assert_called_once_with("Doc")
        self.assertEqual(commands._FROZEN, set())
        self.assertEqual(self.gc_calls, [])  # not in the close's own turn
        self._run_turns()
        self.assertEqual(self.gc_calls, ["unfreeze", "collect", "freeze"])
        commands._CLOSE_OBSERVER[0].slotDeletedDocument(self.doc)  # closed twice, or never frozen: nothing
        self._run_turns()
        self.assertEqual(self.gc_calls, ["unfreeze", "collect", "freeze"])

    def test_the_close_collection_waits_for_a_restore_under_way(self):
        commands.session_if_ready(self.doc)
        self._run_turns()
        commands._CLOSE_OBSERVER[0].slotDeletedDocument(self.doc)
        self.gc_calls.clear()
        with mock.patch.object(commands, "_GC_HOLD", [1, self.threshold]):
            self.queue.pop(0)()
        self.assertEqual(self.gc_calls, [])
        self.assertEqual(len(self.queue), 1)  # tried again later
        self._run_turns()
        self.assertEqual(self.gc_calls, ["unfreeze", "collect", "freeze"])

    def test_no_freeze_when_opted_out_or_not_built(self):
        with mock.patch.dict("os.environ", {"FOAMCAD_GC_FREEZE": "0"}):
            commands.session_if_ready(self.doc)
            self._run_turns()
        self.assertIn("Doc", commands._SESSIONS)
        self.assertEqual((commands._FROZEN, self.gc_calls), (set(), []))
        commands._SESSIONS.clear()
        commands.session_if_ready(self.doc)
        with mock.patch.object(commands.FoamApp, "listDocuments", return_value={}):
            self._run_turns()  # closed before it was built
        self.assertEqual((commands._FROZEN, self.gc_calls), (set(), []))

    def test_a_caller_nested_in_a_wait_finishes_the_restore_at_once(self):
        commands.session_if_ready(self.doc)
        with mock.patch.object(commands, "RESTORE_SLICE_S", 0.0):
            for _ in range(5):
                self.queue.pop(0)()
        with mock.patch.object(commands, "_WAITING", [True]):
            facade = commands.session(self.doc)
        self.assertIs(commands._SESSIONS["Doc"], facade)
        self.assertEqual(commands._RESTORES, {})
        self.assertEqual(gc.get_threshold(), self.threshold)
        self.assertEqual(_state(facade._graph, facade.journal),
                         _state(*persistence.load_from_document(self.doc)))
        self._run_turns()  # the queued slice finds nothing left to do
        self.assertIs(commands._SESSIONS["Doc"], facade)

    def test_a_closed_document_stops_its_restore(self):
        commands.session_if_ready(self.doc)
        with mock.patch.object(commands.FoamApp, "listDocuments", return_value={}):
            self._run_turns()
        self.assertEqual(commands._RESTORES, {})
        self.assertNotIn("Doc", commands._SESSIONS)
        self.assertEqual(gc.get_threshold(), self.threshold)

    def test_a_failed_restore_is_not_retried_by_every_poll(self):
        self.doc.FoamCADWorkflow = "{broken"
        commands.session_if_ready(self.doc)
        self._run_turns()
        self.assertEqual(commands._RESTORES, {})
        self.assertIsNone(commands.session_if_ready(self.doc))
        self.assertEqual(commands._RESTORES, {})  # left to session(doc), which reports why
        self.assertEqual(gc.get_threshold(), self.threshold)


if __name__ == "__main__":
    unittest.main()
