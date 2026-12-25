# SPDX-License-Identifier: LGPL-2.1-or-later
"""Recovery checkpoint timer logic in Gui/autosave.py, with FoamCAD stubbed."""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

_MODULE_DIR = Path(__file__).resolve().parents[1]
if str(_MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULE_DIR))

import Gui  # noqa: E402,F401 - package imported once, outside the patched modules


class _Params:
    def __init__(self, **values):
        self.values = values

    def GetInt(self, name, default):
        return self.values.get(name, default)

    def GetBool(self, name, default):
        return self.values.get(name, default)


class _Store:
    def __init__(self, root, keep):
        self.root = root
        self.keep = keep
        self.saved = []

    def checkpoint(self, document):
        if getattr(document, "fail", False):
            raise RuntimeError("disk full")
        self.saved.append(document.Name)

    def checkpoint_async(self, document, on_done=None):
        self.checkpoint(document)  # a raise models a failure in the owner-thread part
        self.callbacks = getattr(self, "callbacks", []) + [on_done]
        return True


class _Tracker:
    """Stands in for the history observer (Gui.history_observer.HistoryObserver)."""

    def __init__(self):
        self.changed = set()
        self.busy = False

    def unsaved_changes(self, document):
        return document.Name in self.changed

    def mark_checkpointed(self, document):
        self.changed.discard(document.Name)

    def mark_changed(self, document):
        self.changed.add(document.Name)

    def interacting(self):
        return self.busy


class _Document:
    def __init__(self, name, modified=True, fail=False):
        self.Name = name
        self.fail = fail
        self._modified = modified

    def isModified(self):
        return self._modified


class TestAutosave(unittest.TestCase):
    def setUp(self):
        self.params = _Params()
        self.documents = {}
        self.errors = []
        self.foamcad = types.ModuleType("FoamApp")
        self.foamcad.ParamGet = lambda _path: self.params
        self.foamcad.getUserAppDataDir = lambda: "userdata"
        self.foamcad.listDocuments = lambda: self.documents
        self.foamcad.Console = types.SimpleNamespace(PrintError=self.errors.append)
        patch_modules({"FoamApp": self.foamcad,
                                 "FoamGui": types.ModuleType("FoamGui")}).start()
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {"FOAMCAD_WORKER_SAVE": "0",            # these tests drive the inline checkpoint
                                "FOAMCAD_AUTOSAVE_SLICED": "0"}).start()
        sys.modules.pop("Gui.autosave", None)
        self.autosave = importlib.import_module("Gui.autosave")
        # Resolve at run time: other tests may re-import the foamcad package.
        release = importlib.import_module("foamcad.release")
        patch.object(release, "RecoveryStore", _Store).start()
        # No Qt here: no modal dialog, and a scheduled retry goes nowhere unless a test collects it.
        patch.object(self.autosave, "_modal_open", lambda: False, create=True).start()
        patch.object(self.autosave, "_busy", lambda: False).start()
        patch.object(self.autosave, "_single_shot", lambda ms, fn: None).start()
        for state in (self.autosave._FAILURES, self.autosave._DEFERRED):
            state[0] = 0
        self.autosave._STATE[0] = None

    def test_store_lives_under_user_data_and_is_created_once(self):
        first = self.autosave.recovery_store()
        self.assertIs(self.autosave.recovery_store(), first)
        self.assertEqual(first.root, os.path.join("userdata", "Recovery"))
        self.assertEqual(first.keep, 10)

    def test_keep_never_drops_below_one(self):
        self.params.values["AutosaveKeep"] = 0
        self.assertEqual(self.autosave.recovery_store().keep, 1)

    def test_disabled_autosave_writes_nothing(self):
        self.params.values["AutosaveEnabled"] = False
        self.documents["A"] = _Document("A")
        self.assertEqual(self.autosave.checkpoint_modified_documents(), 0)
        self.assertIsNone(self.autosave._STORE[0])

    def test_only_modified_documents_are_checkpointed(self):
        self.documents.update(A=_Document("A"), B=_Document("B", modified=False))
        self.assertEqual(self.autosave.checkpoint_modified_documents(), 1)
        self.assertEqual(self.autosave.recovery_store().saved, ["A"])

    def test_document_without_modified_flag_is_treated_as_modified(self):
        self.documents["A"] = types.SimpleNamespace(Name="A")
        self.assertEqual(self.autosave.checkpoint_modified_documents(), 1)

    def test_one_failing_document_does_not_stop_the_others(self):
        self.documents.update(
            A=_Document("A", fail=True), B=_Document("B"), C=_Document("C")
        )
        self.assertEqual(self.autosave.checkpoint_modified_documents(), 2)
        self.assertEqual(self.autosave.recovery_store().saved, ["B", "C"])
        self.assertEqual(len(self.errors), 1)
        self.assertIn("A", self.errors[0])
        self.assertIn("disk full", self.errors[0])

    def test_a_failure_on_the_worker_is_reported_by_name(self):
        self.documents["A"] = _Document("A")
        self.assertEqual(self.autosave.checkpoint_modified_documents(), 1)
        self.autosave.recovery_store().callbacks[0](None, OSError("disk full"))
        self.assertEqual(len(self.errors), 1)
        self.assertIn("A", self.errors[0])
        self.assertIn("disk full", self.errors[0])

    def test_a_successful_worker_completion_is_silent(self):
        self.documents["A"] = _Document("A")
        self.autosave.checkpoint_modified_documents()
        self.autosave.recovery_store().callbacks[0](object(), None)
        self.assertEqual(self.errors, [])

    def test_a_tick_during_a_drag_waits_and_retries(self):
        self.documents["A"] = _Document("A")
        later = []
        down = [True]
        patch.object(self.autosave, "_mouse_down", lambda: down[0]).start()
        patch.object(self.autosave, "_single_shot", lambda ms, fn: later.append((ms, fn))).start()
        self.assertEqual(self.autosave.checkpoint_when_idle(), 0)
        self.assertEqual(self.autosave.recovery_store().saved, [])
        self.assertEqual([ms for ms, _ in later], [self.autosave._RETRY_MS])
        down[0] = False
        self.assertEqual(later[0][1](), 1)
        self.assertEqual(self.autosave.recovery_store().saved, ["A"])
        self.assertEqual(self.autosave._DEFERRED, [0])

    def test_a_tick_during_a_recompute_always_waits(self):
        # BUG-2166: the view stays live mid-recompute, so the timer can fire then; never save a half-built model.
        self.documents["A"] = _Document("A")
        busy = [True]
        patch.object(self.autosave, "_busy", lambda: busy[0]).start()
        patch.object(self.autosave, "_mouse_down", lambda: False).start()
        later = []
        patch.object(self.autosave, "_single_shot", lambda ms, fn: later.append(fn)).start()
        for _ in range(self.autosave._MAX_DEFERRALS + 3):
            self.assertEqual(self.autosave.checkpoint_when_idle(), 0)
        self.assertEqual(self.autosave.recovery_store().saved, [])
        self.assertEqual(self.autosave._DEFERRED, [0])
        busy[0] = False
        self.assertEqual(later[-1](), 1)
        self.assertEqual(self.autosave.recovery_store().saved, ["A"])

    def test_a_tick_while_a_document_is_opening_waits_quietly(self):
        # BUG-2529: the airliner open printed "recovery checkpoint failed ... is still opening" to stderr each time.
        self.documents["A"] = _Document("A")
        self.documents["A"].Restoring = True
        patch.object(self.autosave, "_mouse_down", lambda: False).start()
        later = []
        patch.object(self.autosave, "_single_shot", lambda ms, fn: later.append(fn)).start()
        self.assertEqual(self.autosave.checkpoint_when_idle(), 0)
        self.assertEqual(self.errors, [])
        self.assertEqual(self.autosave.recovery_store().saved, [])
        self.assertEqual(self.autosave.deferred_state()["reason"], "opening")
        self.documents["A"].Restoring = False
        self.assertEqual(later[-1](), 1)
        self.assertEqual(self.autosave.recovery_store().saved, ["A"])

    def test_a_drag_cannot_postpone_the_checkpoint_forever(self):
        self.documents["A"] = _Document("A")
        patch.object(self.autosave, "_mouse_down", lambda: True).start()
        later = []
        patch.object(self.autosave, "_single_shot", lambda ms, fn: later.append(fn)).start()
        for _ in range(self.autosave._MAX_DEFERRALS):
            self.assertEqual(self.autosave.checkpoint_when_idle(), 0)
        self.assertEqual(self.autosave.checkpoint_when_idle(), 1)
        self.assertEqual(len(later), self.autosave._MAX_DEFERRALS)

    # BUG-343: skip documents unchanged since their last checkpoint.
    def _tracked(self):
        self.tracker = _Tracker()
        self.autosave.set_tracker(self.tracker)
        self.documents.update(A=types.SimpleNamespace(Name="A"), B=types.SimpleNamespace(Name="B"))

    def test_an_untouched_document_is_not_checkpointed(self):
        self._tracked()
        self.tracker.changed.add("A")
        self.assertEqual(self.autosave.checkpoint_modified_documents(), 1)
        self.assertEqual(self.autosave.recovery_store().saved, ["A"])

    def test_a_document_is_not_checkpointed_twice_without_a_change(self):
        self._tracked()
        # A fixed clock makes each checkpoint cost 0 s, so the time-budget throttle stays out of this
        # test (Python 3.13+ time.monotonic on Windows resolves microseconds, not 15.6 ms ticks).
        self.autosave._clock = lambda: 5.0
        self.tracker.changed.update(["A", "B"])
        self.assertEqual(self.autosave.checkpoint_modified_documents(), 2)
        self.assertEqual(self.autosave.checkpoint_modified_documents(), 0)
        self.tracker.mark_changed(self.documents["B"])
        self.assertEqual(self.autosave.checkpoint_modified_documents(), 1)
        self.assertEqual(self.autosave.recovery_store().saved, ["A", "B", "B"])

    def test_a_failed_worker_leaves_the_document_due_again(self):
        self._tracked()
        self.tracker.changed.add("A")
        self.autosave.checkpoint_modified_documents()
        self.assertFalse(self.tracker.unsaved_changes(self.documents["A"]))
        self.autosave.recovery_store().callbacks[0](None, OSError("disk full"))
        self.assertTrue(self.tracker.unsaved_changes(self.documents["A"]))

    def test_a_refused_start_keeps_the_document_due(self):
        self._tracked()
        self.tracker.changed.add("A")
        store = self.autosave.recovery_store()
        store.checkpoint_async = lambda document, on_done=None: False
        self.assertEqual(self.autosave.checkpoint_modified_documents(), 0)
        self.assertTrue(self.tracker.unsaved_changes(self.documents["A"]))

    # BUG-342: the GUI-thread cost bounds how often a document is checkpointed.
    def test_an_expensive_checkpoint_is_not_repeated_until_it_fits_the_time_budget(self):
        self._tracked()
        now = [100.0]
        self.autosave._clock = lambda: now[0]
        store = self.autosave.recovery_store()
        original = store.checkpoint_async

        def slow(document, on_done=None):
            now[0] += 3.0  # the GUI thread was held for 3 s
            return original(document, on_done=on_done)

        store.checkpoint_async = slow
        self.tracker.changed.add("A")
        self.assertEqual(self.autosave.checkpoint_modified_documents(), 1)
        self.tracker.mark_changed(self.documents["A"])
        now[0] += 60.0  # 3 s of 63 s is above the 2 % budget
        self.assertEqual(self.autosave.checkpoint_modified_documents(), 0)
        self.assertTrue(self.tracker.unsaved_changes(self.documents["A"]))
        now[0] += 100.0  # 3 s of 163 s is within it
        self.assertEqual(self.autosave.checkpoint_modified_documents(), 1)

    def test_a_cheap_checkpoint_is_never_throttled(self):
        self._tracked()
        self.autosave._clock = lambda: 5.0
        self.tracker.changed.add("A")
        self.assertEqual(self.autosave.checkpoint_modified_documents(), 1)
        self.tracker.mark_changed(self.documents["A"])
        self.assertEqual(self.autosave.checkpoint_modified_documents(), 1)

    def test_a_tick_during_a_governed_command_or_preview_waits_and_retries(self):
        self._tracked()
        self.tracker.changed.add("A")
        self.tracker.busy = True
        later = []
        patch.object(self.autosave, "_mouse_down", lambda: False).start()
        patch.object(self.autosave, "_single_shot", lambda ms, fn: later.append(fn)).start()
        self.assertEqual(self.autosave.checkpoint_when_idle(), 0)
        self.assertEqual(self.autosave.recovery_store().saved, [])
        self.assertEqual(len(later), 1)
        self.tracker.busy = False
        self.assertEqual(later[0](), 1)

    def test_a_busy_tick_with_nothing_to_save_does_not_retry(self):
        self._tracked()
        self.tracker.busy = True
        later = []
        patch.object(self.autosave, "_mouse_down", lambda: False).start()
        patch.object(self.autosave, "_single_shot", lambda ms, fn: later.append(fn)).start()
        self.assertEqual(self.autosave.checkpoint_when_idle(), 0)
        self.assertEqual(later, [])

    # PLAN-015 N9-03b: a held-off checkpoint is visible, retried, and its age is measurable.
    def _hold_off_harness(self):
        self._tracked()
        self.tracker.changed.add("A")
        self.later = []
        self.notes = []
        patch.object(self.autosave, "_mouse_down", lambda: False).start()
        patch.object(self.autosave, "_modal_open", lambda: False, create=True).start()
        patch.object(self.autosave, "_busy", lambda: False).start()
        patch.object(self.autosave, "_single_shot", lambda ms, fn: self.later.append((ms, fn))).start()
        patch.object(self.autosave, "_notify", self.notes.append, create=True).start()

    def test_a_checkpoint_held_off_by_a_command_shows_a_deferred_state(self):
        self._hold_off_harness()
        self.tracker.busy = True
        self.assertIsNone(self.autosave.deferred_state())
        self.autosave.checkpoint_when_idle()
        state = self.autosave.deferred_state()
        self.assertEqual(state["reason"], "command")
        self.assertEqual(state["count"], 1)
        self.assertTrue(self.notes and "autosave" in self.notes[-1].lower())
        self.tracker.busy = False
        self.later[0][1]()
        self.assertIsNone(self.autosave.deferred_state())
        self.assertEqual(self.notes[-1], "")  # the message is cleared once it has run

    def test_a_polled_hold_off_message_expires_on_its_own(self):
        # BUG-4116: "Autosave waiting: a mouse drag is in progress" stayed after a failed document switch
        timeout = self.autosave.message_timeout
        self.assertEqual(timeout("Autosave waiting: drag", {"reason": "drag", "count": 1}),
                         3 * self.autosave._RETRY_MS)
        self.assertEqual(timeout("Autosave waiting: retry", {"reason": "retry", "count": 1}), 0)
        self.assertEqual(timeout("", None), 1)

    def test_a_checkpoint_held_off_by_a_drag_or_a_modal_names_the_cause(self):
        self._hold_off_harness()
        patch.object(self.autosave, "_mouse_down", lambda: True).start()
        self.autosave.checkpoint_when_idle()
        self.assertEqual(self.autosave.deferred_state()["reason"], "drag")
        patch.object(self.autosave, "_mouse_down", lambda: False).start()
        patch.object(self.autosave, "_modal_open", lambda: True, create=True).start()
        self.autosave.checkpoint_when_idle()
        self.assertEqual(self.autosave.deferred_state()["reason"], "dialog")
        self.assertEqual(self.autosave.recovery_store().saved, [])

    def test_a_checkpoint_refused_because_the_previous_one_is_running_is_retried_soon(self):
        self._hold_off_harness()
        store = self.autosave.recovery_store()
        store.checkpoint_async = lambda document, on_done=None: False
        self.assertEqual(self.autosave.checkpoint_modified_documents(), 0)
        self.assertEqual(len(self.later), 1, "no retry until the next full interval")
        self.assertLessEqual(self.later[0][0], 60_000)
        self.assertEqual(self.autosave.deferred_state()["reason"], "worker")

    def test_a_failed_checkpoint_is_retried_soon_and_the_retries_are_bounded(self):
        self._hold_off_harness()
        self.autosave.checkpoint_modified_documents()
        store = self.autosave.recovery_store()
        for attempt in range(self.autosave._MAX_FAILURE_RETRIES + 2):
            store.callbacks[-1](None, OSError("disk full"))
            if attempt < self.autosave._MAX_FAILURE_RETRIES:
                self.assertEqual(len(self.later), attempt + 1)
                self.assertLessEqual(self.later[-1][0], 60_000)
                self.later[-1][1]()  # the retry runs and checkpoints again
            else:
                self.assertEqual(len(self.later), self.autosave._MAX_FAILURE_RETRIES)

    def test_unprotected_age_is_time_since_the_last_checkpoint_while_changes_are_unsaved(self):
        self._tracked()
        now = [1000.0]
        self.autosave._clock = lambda: now[0]
        doc = self.documents["A"]
        self.tracker.changed.add("A")
        self.autosave.checkpoint_modified_documents()
        self.assertIsNone(self.autosave.max_unprotected_age(doc))  # nothing unsaved
        self.tracker.mark_changed(doc)
        now[0] += 42.0
        self.assertAlmostEqual(self.autosave.max_unprotected_age(doc), 42.0)

    def test_worst_case_age_is_the_interval_plus_the_deferral_cap(self):
        cap = self.autosave._MAX_DEFERRALS * self.autosave._RETRY_MS / 1000.0
        self.assertEqual(self.autosave.worst_case_age_seconds(5), 5 * 60 + cap)
        self.assertLessEqual(self.autosave.worst_case_age_seconds(4), 300)


class TestCheckpointAfterWorkerFallback(unittest.TestCase):
    """BUG-2349 r5: a checkpoint the worker cannot write (an unsaved document) is sliced, never one saveCopy."""

    def setUp(self):
        self.params = _Params()
        self.errors = []
        self.foamcad = types.ModuleType("FoamApp")
        self.foamcad.ParamGet = lambda _path: self.params
        self.foamcad.listDocuments = lambda: {}
        self.foamcad.Console = types.SimpleNamespace(PrintError=self.errors.append, PrintWarning=lambda _m: None)
        patch_modules({"FoamApp": self.foamcad, "FoamGui": types.ModuleType("FoamGui")}).start()
        self.addCleanup(patch.stopall)
        patch.dict(os.environ).start()
        os.environ.pop("FOAMCAD_AUTOSAVE_SLICED", None)
        sys.modules.pop("Gui.autosave", None)
        self.autosave = importlib.import_module("Gui.autosave")
        self.later = []
        patch.object(self.autosave, "_single_shot", lambda ms, fn: self.later.append((ms, fn))).start()
        self.tracker = _Tracker()
        self.autosave.set_tracker(self.tracker)
        self.autosave._FAILURES[0] = 0
        self.autosave._STATE[0] = None
        self.autosave._JOB[0] = None
        self.calls = []
        self.store = types.SimpleNamespace(
            begin_sliced=lambda document, on_done=None: self.calls.append(("sliced", document.Name)) or "job",
            checkpoint_async=lambda document, on_done=None: self.calls.append(("saveCopy", document.Name)) or True)
        self.document = _Document("Blk")
        self.tracker.changed.add("Blk")

    def test_sliced_checkpoints_are_on_by_default(self):
        self.assertTrue(self.autosave.sliced_enabled())
        self.params.values["AutosaveSliced"] = False
        self.assertFalse(self.autosave.sliced_enabled())

    def test_a_fallen_back_checkpoint_opens_a_sliced_session(self):
        self.assertTrue(self.autosave.checkpoint_inline(self.store, self.document, None))
        self.assertEqual(self.calls, [("sliced", "Blk")])
        self.assertEqual(self.autosave._JOB[0]["job"], "job")
        self.assertEqual([fn for _ms, fn in self.later], [self.autosave._sliced_tick])
        self.assertNotIn("Blk", self.tracker.changed)

    def test_while_a_session_is_open_the_document_stays_due_and_is_retried(self):
        self.autosave._JOB[0] = {"job": "other"}
        self.assertFalse(self.autosave.checkpoint_inline(self.store, self.document, None))
        self.assertEqual(self.calls, [])
        self.assertIn("Blk", self.tracker.changed)
        self.assertEqual(self.autosave.deferred_state()["reason"], "worker")
        self.assertEqual([fn for _ms, fn in self.later], [self.autosave.checkpoint_when_idle])

    def test_a_session_that_cannot_start_is_loud_and_retried(self):
        def refuse(document, on_done=None):
            raise RuntimeError("restoring")
        self.store.begin_sliced = refuse
        self.assertFalse(self.autosave.checkpoint_inline(self.store, self.document, None))
        self.assertEqual(self.calls, [])
        self.assertTrue(any("restoring" in e for e in self.errors))
        self.assertEqual(self.autosave.deferred_state()["reason"], "retry")
        self.assertIn("Blk", self.tracker.changed)

    def _step_raises(self, documents):
        def step(_ms):
            raise ReferenceError("Cannot access attribute 'stepSaveCopy' of deleted object")
        self.foamcad.listDocuments = lambda: documents
        patch.object(self.autosave, "_mouse_down", lambda: False).start()
        patch.object(self.autosave, "_modal_open", lambda: False).start()
        self.autosave._JOB[0] = {"job": types.SimpleNamespace(step=step), "document": self.document, "name": "Blk",
                                 "begin_ms": 0.0, "t0": 0.0, "held": 0}
        self.autosave._sliced_tick()
        self.assertIsNone(self.autosave._JOB[0])

    def test_a_document_closed_during_its_checkpoint_is_no_failure(self):
        """It said "recovery checkpoint failed ... of deleted object" and "the last checkpoint failed"."""
        self._step_raises({})
        self.assertEqual(self.errors, [])
        self.assertIsNone(self.autosave.deferred_state())

    def test_an_error_while_copying_an_open_document_is_loud_and_retried(self):
        self._step_raises({"Blk": self.document})
        self.assertEqual(len(self.errors), 1)
        self.assertEqual(self.autosave.deferred_state()["reason"], "retry")
        self.assertIn("Blk", self.tracker.changed)

    def test_with_sliced_checkpoints_off_the_inline_save_copy_remains(self):
        with patch.dict(os.environ, {"FOAMCAD_AUTOSAVE_SLICED": "0"}):
            self.assertTrue(self.autosave.checkpoint_inline(self.store, self.document, None))
        self.assertEqual(self.calls, [("saveCopy", "Blk")])

    def _streak(self, possible):
        self.foamcad.listDocuments = lambda: {"Blk": self.document}
        self.store.worker_busy = lambda document: False
        patch.object(self.autosave, "recovery_store", lambda: self.store).start()
        patch.object(self.autosave, "_worker_checkpoint", lambda document: False).start()
        patch.object(self.autosave, "_worker_possible", lambda document: possible).start()
        self.autosave.reset_sliced_stats()
        self.autosave._ABORT_STREAK["Blk"] = self.autosave._MAX_ABORTS
        return self.autosave._start_sliced_checkpoint()

    def test_repeated_aborts_with_a_worker_never_block(self):
        """BUG-2586: the worker checkpoint is not abortable, so aborts go on to it, not to one saveCopy."""
        self.assertEqual(self._streak(possible=True), 1)
        self.assertEqual(self.calls, [("sliced", "Blk")])
        self.assertEqual(self.autosave.sliced_stats()["sync_fallbacks"], 0)

    def test_repeated_aborts_without_a_worker_take_the_blocking_checkpoint(self):
        self.assertEqual(self._streak(possible=False), 1)
        self.assertEqual(self.calls, [("saveCopy", "Blk")])
        self.assertEqual(self.autosave.sliced_stats()["sync_fallbacks"], 1)

    def test_worker_possible_asks_the_save_driver_and_fails_closed(self):
        save_driver = importlib.import_module("Gui.save_driver")
        patch.object(save_driver, "worker_possible", lambda document: document.Name == "Blk").start()
        self.assertTrue(self.autosave._worker_possible(self.document))

        def boom(document):
            raise RuntimeError("no host")
        patch.object(save_driver, "worker_possible", boom).start()
        self.assertFalse(self.autosave._worker_possible(self.document))

    def test_the_worker_fallback_goes_through_the_sliced_path(self):
        save_driver = importlib.import_module("Gui.save_driver")
        driver = save_driver.SaveDriver()
        seen = []
        patch.object(self.autosave, "checkpoint_inline",
                     lambda store, doc, on_done: seen.append((store, doc.Name, on_done))).start()
        driver._checkpoint_fell_back("Blk", "the replica needs a saveCopy snapshot", self.store, self.document, "cb")
        self.assertEqual(seen, [(self.store, "Blk", "cb")])
        self.assertEqual(self.calls, [])


class TestRecoveryDialogOffer(unittest.TestCase):
    """Restoring retires exactly what was restored; no persistent watermark hides the rest."""

    def setUp(self):
        self.foamcad = types.ModuleType("FoamApp")
        self.foamcad.Console = types.SimpleNamespace(PrintWarning=lambda _m: None)
        patch_modules({"FoamApp": self.foamcad,
                                 "FoamGui": types.ModuleType("FoamGui")}).start()
        self.addCleanup(patch.stopall)
        sys.modules.pop("Gui.recovery_dialog", None)
        self.dialog = importlib.import_module("Gui.recovery_dialog")

    def test_restoring_retires_the_record_and_never_touches_the_watermark(self):
        calls = []
        store = types.SimpleNamespace(mark_recovered=lambda record, path: calls.append((record, path)))
        patch.object(self.dialog, "_set_watermark", lambda _v: self.fail("watermark written")).start()
        self.dialog._record_recovered(store, "rec", "C:/x.FCStd")
        self.assertEqual(calls, [("rec", "C:/x.FCStd")])

    def test_a_failure_to_retire_is_not_fatal(self):
        def boom(record, path):
            raise OSError("read-only")
        self.dialog._record_recovered(types.SimpleNamespace(mark_recovered=boom), "rec", "p")


if __name__ == "__main__":
    unittest.main()
