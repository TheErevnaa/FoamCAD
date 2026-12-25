# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4468: the checkpoints of a first save are copied on a thread, not on the GUI thread as the save begins.

R29 item 6 saw the first Std_Save hold the GUI thread for about a second inside ``slotStartSaveDocument``: the
checkpoint migration hashed and copied every checkpoint beside the file before the save could start.
"""
import json
from pathlib import Path
import sys
import threading
import types
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import patch_modules  # noqa: E402
from test_recipe_store import Document, _AppData, model  # noqa: E402
from foamcad.agent import workflow  # noqa: E402
from foamcad.agent.persistence import PROPERTY  # noqa: E402
from foamcad.agent.workflow import WorkflowService, checkpoint_folders  # noqa: E402


class CheckpointCopyOffGuiTests(_AppData):
    def saved_once(self):
        """A document with a checkpoint, first saved to work/part.FCStd, then copied without its folder."""
        document = Document()
        service = WorkflowService(model(document), follow_document=True)
        record = service.checkpoint("before save")
        document.FileName = str(self.temp / "work" / "part.FCStd")
        (self.temp / "work").mkdir()
        workflow.migrate_checkpoints(document, document.FileName)
        old = self.temp / "work" / "part.workflow" / "checkpoints"
        document.FileName = str(self.temp / "copy" / "part.FCStd")   # opened from a copy made without its folder
        (self.temp / "copy").mkdir()
        return document, record, old, self.temp / "copy" / "part.workflow" / "checkpoints"

    def blocked_copy(self):
        release, started = threading.Event(), threading.Event()
        real = workflow.shutil.copy2

        def copy2(source, destination):
            started.set()
            self.assertTrue(release.wait(10), "the test never released the copy")
            return real(source, destination)

        patcher = mock.patch.object(workflow.shutil, "copy2", copy2)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(release.set)
        return release, started

    def test_the_save_starts_before_the_checkpoints_are_copied(self):
        document, record, old, new = self.saved_once()
        release, started = self.blocked_copy()
        observer = workflow._CheckpointMigration()
        observer.slotStartSaveDocument(document, document.FileName)   # returns with the copy still blocked
        self.assertTrue(started.wait(10), "the copy never started")
        self.assertFalse((new / (record["id"] + ".foamcad")).exists())
        recorded = json.loads(getattr(document, PROPERTY))["checkpoint_folder"]
        self.assertEqual((Path(recorded["path"]), recorded["file"]), (new, document.FileName))
        release.set()
        observer.slotFinishSaveDocument(document, document.FileName)   # the save's finish waits for the copy
        self.assertEqual(workflow._sha256(new / (record["id"] + ".foamcad")), record["sha256"])
        self.assertTrue((old / (record["id"] + ".foamcad")).is_file(), "the old folder is kept")

    def test_a_checkpoint_saveCopy_never_waits_for_the_copy(self):
        document, record, _old, new = self.saved_once()
        release, started = self.blocked_copy()
        observer = workflow._CheckpointMigration()
        observer.slotStartSaveDocument(document, document.FileName)
        self.assertTrue(started.wait(10))
        observer.slotStartSaveDocument(document, str(self.temp / "checkpoint.foamcad"))
        observer.slotFinishSaveDocument(document, str(self.temp / "checkpoint.foamcad"))
        self.assertFalse((new / (record["id"] + ".foamcad")).exists(), "a saveCopy joined the copy")
        release.set()
        observer.slotFinishSaveDocument(document, document.FileName)
        self.assertTrue((new / (record["id"] + ".foamcad")).is_file())

    def test_a_failed_copy_points_the_record_back_at_the_old_folder(self):
        document, record, old, new = self.saved_once()
        warnings = []
        console = types.SimpleNamespace(PrintWarning=warnings.append)
        with patch_modules({"FoamApp": types.SimpleNamespace(Console=console)}), \
                mock.patch.object(workflow.shutil, "copy2", side_effect=OSError("disk full")):
            observer = workflow._CheckpointMigration()
            observer.slotStartSaveDocument(document, document.FileName)
            observer.slotFinishSaveDocument(document, document.FileName)
        self.assertEqual(len(warnings), 1)
        self.assertIn("disk full", warnings[0])
        recorded = json.loads(getattr(document, PROPERTY))["checkpoint_folder"]
        self.assertEqual(Path(recorded["path"]), old)
        self.assertIn(old, checkpoint_folders(document))
        moved = workflow.migrate_checkpoints(document, document.FileName)   # the next save copies them again
        self.assertEqual((Path(moved["to"]), moved["copied"]), (new, 2))
        self.assertEqual(workflow._sha256(new / (record["id"] + ".foamcad")), record["sha256"])

    def test_a_later_save_does_not_parse_the_whole_property(self):
        # BUG-5107: 47 MB on the airliner, half a second at the start and again at the end of every save.
        document, _record, _old, _new = self.saved_once()
        workflow.migrate_checkpoints(document, document.FileName)
        self.assertIn("graph", json.loads(getattr(document, PROPERTY)))
        with mock.patch.object(workflow, "_payload", side_effect=AssertionError("parsed the whole property")):
            self.assertIsNone(workflow.migrate_checkpoints(document, document.FileName))
            self.assertEqual(workflow.prune_app_data_checkpoints(document), 2)  # the unsaved document's two files
            self.assertEqual(workflow.prune_app_data_checkpoints(document), 0)


if __name__ == "__main__":
    unittest.main()
