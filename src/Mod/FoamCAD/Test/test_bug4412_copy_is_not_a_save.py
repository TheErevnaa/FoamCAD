# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4412 (R18), plain CPython: a save copy is not a save of the document.

R18: in a never-saved document holding a new sketch (tab "sk3 : 1*"), session_execute CAD.SKETCH.STATUS cleared the
'*' (ui_state document.modified true -> false). The agent session's base checkpoint (`WorkflowService.checkpoint`,
once per revision) writes `Document.saveCopy`, which fires FinishSave like a save. The history observer took it for
one: the document's saved point became "now" (BUG-4280 `saved_at` 0) and its unsaved flag was dropped, so the next
change the read made under the governed section (a status solve: a 'derived' change) queued the "back at the saved
state" clear of the '*'. `_restore_modified` (BUG-4407) runs before that queued clear, so it could not keep the mark.
"""
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

_TEST = os.path.dirname(os.path.abspath(__file__))
_MODULE = os.path.dirname(_TEST)
for _p in (_MODULE, _TEST):
    if _p not in sys.path:
        sys.path.insert(0, _p)


class _Mark:
    """The GUI document's modified mark (`_GuiModifiedMark`)."""

    def __init__(self):
        self.modified = {"Doc": True}

    def is_modified(self, name):
        return self.modified[name]

    def clear(self, name):
        self.modified[name] = False


class _Doc:
    def __init__(self, filename=""):
        self.Name, self.Label, self.FileName, self.Restoring, self.value = "Doc", "Doc", filename, False, 10
        self.HasPendingTransaction = self.Transacting = self.Recomputing = False
        self.UndoCount, self.RedoCount = 3, 0
        self.observers = []

    def saveCopy(self, path):           # the core: StartSave/FinishSave under the copy's name, FileName unchanged
        Path(path).write_bytes(b"copy")
        for observer in self.observers:
            observer.slotFinishSaveDocument(self, str(path))

    def getPropertyStatus(self, name):
        return []


class CopyIsNotASaveTests(unittest.TestCase):
    def setUp(self):
        from Gui.history_observer import HistoryObserver
        from foamcad.capability.modes import default_policy
        from foamcad.observer import DocumentSnapshot, ObjectSnapshot
        from foamcad.revision import OperationJournal, RevisionGraph

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.facade = types.SimpleNamespace(_graph=RevisionGraph(root_actor="human"), journal=OperationJournal(),
                                            _policy=default_policy())

        def capture(doc):
            result = DocumentSnapshot()
            result.add(ObjectSnapshot.of("Box", "Part::Box", properties={"Length": doc.value}))
            return result
        self.retired = []
        self.observer = HistoryObserver(lambda _doc: self.facade, capture, persist=lambda _s: None,
                                        before_save=lambda: None, defer=lambda _ms, run: run(),
                                        recovery_store=types.SimpleNamespace(
                                            retire=lambda document, **kw: self.retired.append(kw) or 1))
        self.mark = _Mark()
        self.observer.modified_mark = self.mark

    def edited(self, document):
        document.observers.append(self.observer)
        self.observer.state(document)
        self.observer.slotChangedObject(types.SimpleNamespace(Document=document), "Length")  # the sketch edit
        return document

    def checkpoint(self, document):
        """`WorkflowService.checkpoint` as the agent session's first request of a revision runs it."""
        from foamcad.agent import workflow

        service = object.__new__(workflow.WorkflowService)
        service.facade = types.SimpleNamespace(document=document, head="rev_3")
        service.store = types.SimpleNamespace(document=None)
        service._checkpoint_directory, service._follow = Path(self.tmp.name), False
        with mock.patch.object(workflow, "save_to_document", return_value=("{}", {})), \
                mock.patch.object(workflow, "_record_checkpoint_folder", return_value=None), \
                mock.patch.object(workflow, "install_checkpoint_migration"), \
                mock.patch.object(workflow, "refuse_if_restoring"):
            service.checkpoint("Agent session base")

    def read_under_the_session(self, document):
        """The STATUS read: a change made inside the governed section (a 'derived' change)."""
        self.observer.global_depth += 1
        try:
            self.observer.slotChangedObject(types.SimpleNamespace(Document=document), "FullyConstrained")
        finally:
            self.observer.global_depth -= 1

    def test_a_never_saved_document_keeps_its_mark_through_a_checkpoint_and_a_read(self):
        document = self.edited(_Doc(""))
        self.checkpoint(document)
        self.read_under_the_session(document)
        self.assertTrue(self.mark.modified["Doc"], "the session checkpoint's copy cleared the '*'")
        self.assertTrue(self.observer.unsaved_changes(document), "the copy marked the document saved")
        self.assertEqual(self.retired, [], "the copy retired crash recovery")

    def test_a_saved_then_edited_document_keeps_its_mark_too(self):
        own = os.path.join(self.tmp.name, "sk.foamcad")
        document = _Doc(own)
        document.observers.append(self.observer)
        self.observer.state(document)
        self.observer.slotFinishSaveDocument(document, own)                 # saved: at the saved state
        self.observer.slotChangedObject(types.SimpleNamespace(Document=document), "Length")  # the sketch entered
        self.mark.modified["Doc"] = True                                    # the core marks every change
        self.checkpoint(document)
        self.read_under_the_session(document)
        self.assertTrue(self.mark.modified["Doc"], "the session checkpoint's copy cleared the '*'")
        self.assertEqual(self.observer.states["Doc"]["source_path"], own)

    def test_a_real_save_still_counts(self):
        own = os.path.join(self.tmp.name, "sk.foamcad")
        document = self.edited(_Doc(own))
        self.observer.slotFinishSaveDocument(document, own.upper() if os.name == "nt" else own)
        self.assertFalse(self.observer.unsaved_changes(document))
        self.assertEqual(len(self.retired), 1)
        self.assertEqual(self.observer.saved_at["Doc"], 0)
        self.assertFalse(self.mark.modified["Doc"], "BUG-5030: a facade or script save left the '*'")

    def test_a_worker_save_decides_the_mark_itself(self):  # BUG-5030: edits made while it wrote are not in the file
        own = os.path.join(self.tmp.name, "sk.foamcad")
        document = self.edited(_Doc(own))
        self.observer.save_running = lambda doc: doc is document
        self.observer.slotFinishSaveDocument(document, own)
        self.assertTrue(self.mark.modified["Doc"])


if __name__ == "__main__":
    unittest.main()
