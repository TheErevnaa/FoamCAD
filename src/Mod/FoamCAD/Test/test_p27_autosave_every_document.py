"""BUG-3859: each autosave tick checkpointed one document, the first modified one listed. A document that was edited
all the time took every tick, and the one edited by an agent beside it had no checkpoint in 17 minutes."""
from __future__ import annotations

import importlib
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "Test"))
from _module_stubs import patch_modules  # noqa: E402

import Gui  # noqa: E402,F401


class _Params:
    def GetInt(self, _name, default):  # noqa: N802
        return default

    def GetBool(self, _name, default):  # noqa: N802
        return default


class _Tracker:
    def __init__(self, changed):
        self.changed = set(changed)

    def unsaved_changes(self, document):
        return document.Name in self.changed

    def mark_checkpointed(self, document):
        self.changed.discard(document.Name)

    def mark_changed(self, document):
        self.changed.add(document.Name)


class EveryDocumentGetsItsTurn(unittest.TestCase):
    def setUp(self):
        app = types.ModuleType("FoamApp")
        app.ParamGet = lambda _path: _Params()
        self.documents = {n: types.SimpleNamespace(Name=n) for n in ("House_Model", "m9_c")}
        app.listDocuments = lambda: self.documents
        app.Console = types.SimpleNamespace(PrintError=self.fail, PrintWarning=self.fail)
        patch_modules({"FoamApp": app, "FoamGui": types.ModuleType("FoamGui")}).start()
        self.addCleanup(patch.stopall)
        patch.dict(os.environ).start()
        sys.modules.pop("Gui.autosave", None)
        self.autosave = importlib.import_module("Gui.autosave")
        self.later, self.written, self.now = [], [], [1000.0]
        store = types.SimpleNamespace(worker_busy=lambda _document: False)
        for name, value in (("_single_shot", lambda ms, fn: self.later.append(fn)),
                            ("recovery_store", lambda: store), ("_clock", lambda: self.now[0]),
                            ("_worker_checkpoint", lambda d: self.written.append(d.Name) or True)):
            patch.object(self.autosave, name, value).start()
        self.tracker = _Tracker(self.documents)
        self.autosave.set_tracker(self.tracker)

    def tick(self):
        """One timer tick and the follow-ups it asks for."""
        self.autosave._start_sliced_checkpoint()
        while self.later:
            self.later.pop(0)
            self.now[0] += 1
            self.autosave._start_sliced_checkpoint()

    def test_both_documents_are_written_by_one_tick(self):
        self.tick()
        self.assertEqual(sorted(self.written), ["House_Model", "m9_c"])

    def test_a_document_edited_all_the_time_does_not_starve_the_other(self):
        self.tick()
        del self.written[:]
        self.now[0] += 240
        self.tracker.changed |= {"House_Model", "m9_c"}
        self.autosave._start_sliced_checkpoint()
        first = self.written[0]
        self.tracker.mark_changed(self.documents[first])   # edited again at once
        while self.later:
            self.later.pop(0)
            self.autosave._start_sliced_checkpoint()
        self.assertEqual(sorted(self.written), ["House_Model", "m9_c"])   # and no endless repeat

    def test_an_unchanged_document_is_not_written(self):
        self.tracker.changed = {"m9_c"}
        self.tick()
        self.assertEqual(self.written, ["m9_c"])


if __name__ == "__main__":
    unittest.main()
