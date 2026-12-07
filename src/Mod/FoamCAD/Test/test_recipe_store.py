# SPDX-License-Identifier: LGPL-2.1-or-later
"""The document recipe store, checkpoint folders across Save / Save As, and the
session ``workflow`` message (live-agent-recipes plan 2.3, 2.4, phase 4)."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import uuid

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
from foamcad.agent import workflow
from foamcad.agent.discovery import register_families
from foamcad.agent.mcp import Server
from foamcad.agent.persistence import PROPERTY
from foamcad.agent.workflow import (RecipeStore, WorkflowConflict, WorkflowService, checkpoint_root,
                                    migrate_checkpoints, recipe_store)
from foamcad.capability import CapabilityRegistry
from foamcad.facade import Facade
from foamcad.revision import OperationJournal, RevisionGraph
from foamcad.semantic import RegionTable

STEPS = [{"command_id": "CAD.PAD", "schema_version": 1, "params": {}, "step_id": "pad"}]


class Document:
    """The part of a FoamCAD document the workflow property and checkpoints use."""

    def __init__(self, name="Doc"):
        self.Name, self.Label, self.FileName = name, name, ""

    def addProperty(self, _kind, name, *_args):
        setattr(self, name, "")

    def setPropertyStatus(self, *_args):
        pass

    def saveCopy(self, path):
        Path(path).write_bytes((getattr(self, PROPERTY, "") + uuid.uuid4().hex).encode())


def model(document=None):
    facade = Facade(graph=RevisionGraph(root_actor="agent"), journal=OperationJournal(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    facade._document = document if document is not None else Document()
    facade.register("CAD.PAD", lambda ctx: None)  # BUG-2821: workflow_put refuses an unregistered operation
    return facade


class _AppData(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        patcher = mock.patch.object(workflow, "_app_data_checkpoints", lambda: self.temp / "appdata")
        patcher.start()
        self.addCleanup(patcher.stop)


class RecipeStoreTests(_AppData):
    def test_panel_put_then_recorder_update_keeps_both(self):
        facade = model()
        panel = WorkflowService(facade, follow_document=True)
        recorder = WorkflowService(model(facade.document), follow_document=True)  # read before the put
        self.assertEqual(recorder.recipes, {})
        panel.put("panel", STEPS, str(facade.head))
        recorder.store.update("recorded", lambda latest: {**(latest or {}), "steps": STEPS, "base_revision": "r"})
        # A second, unregistered store on the same document never caches either.
        other = RecipeStore(facade)
        other.update("panel", lambda latest: {**latest, "note": "kept"})
        recipes, version = recipe_store(facade).snapshot()
        self.assertEqual(sorted(recipes), ["panel", "recorded"])
        self.assertEqual(recipes["panel"]["note"], "kept")
        self.assertEqual(version, 3)
        self.assertEqual(panel.store.version, 3)
        self.assertEqual(json.loads(getattr(facade.document, PROPERTY))["workflow_version"], 3)

    def test_stale_expected_version_is_a_conflict(self):
        facade = model()
        service = WorkflowService(facade, follow_document=True)
        store = recipe_store(facade)
        first = store.put("a", {"steps": STEPS}, expected_version=0)
        self.assertEqual(first, 1)
        with self.assertRaises(WorkflowConflict):
            store.put("a", {"steps": []}, expected_version=0)
        with self.assertRaises(WorkflowConflict):
            service.put("b", STEPS, str(facade.head), expected_version=0)
        with self.assertRaises(WorkflowConflict):
            service.edit("a", STEPS, str(facade.head), expected_version=0)
        self.assertEqual(store.snapshot()[0]["a"], {"steps": STEPS})
        self.assertEqual(service.put("b", STEPS, str(facade.head), expected_version=1)["base_revision"], str(facade.head))
        self.assertEqual(store.version, 2)

    def test_version_survives_graph_rewrites(self):
        from foamcad.agent.persistence import save_to_document
        facade = model()
        store = recipe_store(facade)
        store.put("a", {"steps": STEPS})
        save_to_document(facade)  # e.g. the history observer after a GUI command
        self.assertEqual(store.snapshot(), ({"a": {"steps": STEPS}}, 1))

    def test_consecutive_updates_parse_the_property_once(self):
        # BUG-039: every recorded step re-parsed (and deep-copied) the whole
        # history, so a long live session slowed down step by step.
        facade = model()
        store = recipe_store(facade)
        store.put("a", {"steps": []})
        with mock.patch.object(workflow.json, "loads", wraps=json.loads) as loads:
            for _ in range(5):
                store.update("a", lambda latest: {**latest, "steps": latest["steps"] + STEPS})
                self.assertEqual(store.steps("a"), len(store.snapshot()[0]["a"]["steps"]))
        self.assertEqual(loads.call_count, 5)  # the snapshot() checks only
        # A write through another store is still seen, never overwritten.
        RecipeStore(facade).update("b", lambda _latest: {"steps": STEPS})
        store.update("a", lambda latest: {**latest, "steps": latest["steps"] + STEPS})
        self.assertEqual(sorted(store.snapshot()[0]), ["a", "b"])
        self.assertEqual((store.steps("a"), store.version), (6, 8))


class CheckpointFolderTests(_AppData):
    def test_checkpoints_follow_save_and_save_as(self):
        document = Document()
        service = WorkflowService(model(document), follow_document=True)
        record = service.checkpoint("before save")
        identity = json.loads(getattr(document, PROPERTY))["document_id"]
        appdata = self.temp / "appdata" / identity
        self.assertTrue((appdata / (record["id"] + ".foamcad")).is_file())

        # First Save: FoamCAD sets FileName, then signals StartSave.
        document.FileName = str(self.temp / "work" / "part.FCStd")
        (self.temp / "work").mkdir()
        self.assertIsNone(migrate_checkpoints(document, str(self.temp / "elsewhere.FCStd")))  # a saveCopy
        moved = migrate_checkpoints(document, document.FileName)
        beside = self.temp / "work" / "part.workflow" / "checkpoints"
        self.assertEqual((Path(moved["to"]), moved["copied"]), (beside, 2))
        copied = beside / (record["id"] + ".foamcad")
        self.assertEqual(workflow._sha256(copied), record["sha256"])
        self.assertEqual(checkpoint_root(document), beside)
        self.assertEqual(service.checkpoint_directory, beside.resolve())
        self.assertTrue(appdata.is_dir(), "app-data copies are kept")
        self.assertIsNone(migrate_checkpoints(document, document.FileName))  # a later plain Save

        opened = []
        with mock.patch.object(WorkflowService, "_open_native", lambda self, path, label="": opened.append(path) or {}):
            for item in appdata.iterdir():
                item.unlink()
            service.restore_checkpoint(record["id"])
            self.assertEqual(Path(opened[-1]).parent, beside.resolve())

            # Save As: a new name, so the checkpoints are copied again.
            second = service.checkpoint("after save")
            self.assertEqual(Path(service.checkpoint_directory), beside.resolve())
            document.FileName = str(self.temp / "copy" / "renamed.FCStd")
            (self.temp / "copy").mkdir()
            moved = migrate_checkpoints(document, document.FileName)
            target = self.temp / "copy" / "renamed.workflow" / "checkpoints"
            self.assertEqual((Path(moved["to"]), moved["copied"]), (target, 4))
            for checkpoint_id in (record["id"], second["id"]):
                service.restore_checkpoint(checkpoint_id)
                self.assertEqual(Path(opened[-1]).parent, target.resolve())

    def test_a_file_copied_with_its_folder_never_reads_the_old_folder(self):
        # BUG-4122: an M9 copy (file and .workflow folder) still named its D: folder; Save read that drive on the
        # GUI thread (5 s on a spun-down disk). The copy's own checkpoints are its own: only the record changes.
        import shutil
        document = Document()
        service = WorkflowService(model(document), follow_document=True)
        record = service.checkpoint("before save")
        document.FileName = str(self.temp / "work" / "part.FCStd")
        (self.temp / "work").mkdir()
        migrate_checkpoints(document, document.FileName)
        beside = self.temp / "work" / "part.workflow" / "checkpoints"
        copy = self.temp / "copy" / "part.workflow" / "checkpoints"
        shutil.copytree(beside, copy)
        document.FileName = str(self.temp / "copy" / "part.FCStd")
        with mock.patch.object(workflow, "_sha256", side_effect=AssertionError("the old folder was read")):
            moved = migrate_checkpoints(document, document.FileName)
        self.assertEqual((moved["from"], Path(moved["to"]), moved["copied"]), (None, copy, 0))
        self.assertEqual(checkpoint_root(document), copy)
        self.assertTrue((copy / (record["id"] + ".foamcad")).is_file())

    def test_first_save_prunes_verified_app_data_checkpoints(self):
        # ISSUE-28: app-data checkpoints of an unsaved document no longer pile up.
        document = Document()
        service = WorkflowService(model(document), follow_document=True)
        record = service.checkpoint("unsaved")
        appdata = self.temp / "appdata" / json.loads(getattr(document, PROPERTY))["document_id"]
        document.FileName = str(self.temp / "work" / "part.FCStd")
        (self.temp / "work").mkdir()
        observer = workflow._CheckpointMigration()
        observer.slotStartSaveDocument(document, document.FileName)
        with mock.patch.object(workflow, "_prune_setting", lambda: False):
            observer.slotFinishSaveDocument(document, document.FileName)
        self.assertTrue((appdata / (record["id"] + ".foamcad")).is_file(), "setting off keeps them")
        observer.slotFinishSaveDocument(document, str(self.temp / "copy.FCStd"))  # a saveCopy
        self.assertTrue(appdata.is_dir())
        observer.slotFinishSaveDocument(document, document.FileName)
        self.assertFalse(appdata.exists())
        beside = self.temp / "work" / "part.workflow" / "checkpoints"
        self.assertEqual(workflow._sha256(beside / (record["id"] + ".foamcad")), record["sha256"])

    def test_prune_keeps_unverified_files_and_folders_with_branches(self):
        document = Document()
        service = WorkflowService(model(document), follow_document=True)
        record = service.checkpoint("unsaved")
        appdata = self.temp / "appdata" / json.loads(getattr(document, PROPERTY))["document_id"]
        document.FileName = str(self.temp / "part.FCStd")
        migrate_checkpoints(document, document.FileName)
        (appdata / "branches").mkdir()
        (appdata / "branches" / "open.foamcad").write_bytes(b"branch")
        self.assertEqual(workflow.prune_app_data_checkpoints(document), 0)
        (appdata / "branches" / "open.foamcad").unlink()
        (appdata / "branches").rmdir()
        beside = self.temp / "part.workflow" / "checkpoints" / (record["id"] + ".json")
        beside.write_text("changed", encoding="utf-8")
        self.assertEqual(workflow.prune_app_data_checkpoints(document), 1)
        self.assertEqual(sorted(p.name for p in appdata.iterdir()), [record["id"] + ".json"])

    def test_a_restored_app_data_checkpoint_keeps_its_folder(self):
        # BUG-082: a nested <ckpt>.workflow/checkpoints folder under app data pushed
        # FoamCAD's temporary save name past its path limit, so saves failed.
        document = Document()
        service = WorkflowService(model(document), follow_document=True)
        record = service.checkpoint("first")
        folder = self.temp / "appdata" / json.loads(getattr(document, PROPERTY))["document_id"]
        document.FileName = str(folder / (record["id"] + ".foamcad"))  # opened by restore_checkpoint
        self.assertEqual(checkpoint_root(document), folder)
        second = service.checkpoint("second")
        self.assertTrue((folder / (second["id"] + ".foamcad")).is_file())

    def test_restore_falls_back_to_app_data_by_document_id(self):
        document = Document()
        service = WorkflowService(model(document), follow_document=True)
        record = service.checkpoint("unsaved")
        document.FileName = str(self.temp / "never-migrated.FCStd")  # saved with no observer running
        opened = []
        with mock.patch.object(WorkflowService, "_open_native", lambda self, path, label="": opened.append(path) or {}):
            service.restore_checkpoint(record["id"])
        self.assertIn(json.loads(getattr(document, PROPERTY))["document_id"], str(opened[0]))


def _branch_open(self, path, label=""):
    """_open_native without FoamCAD: rebinds this service to a new document."""
    branch = model(Document("Branch"))
    self.facade, self.store = branch, recipe_store(branch)
    return {"document": branch.document.Name, "revision": str(branch.head), "previous_document_preserved": True}


class SessionWorkflowTests(_AppData):
    def test_branch_leaves_the_session_bound_to_its_document(self):
        from foamcad.agent.session import SessionService
        facade = model()
        session = SessionService(facade, owner_mode="headless")
        started = []
        session.branch_session_starter = lambda branch: started.append(branch) or "branch-session"
        record = session.workflow_call("checkpoint", {"label": "base"})
        with mock.patch.object(WorkflowService, "_open_native", _branch_open):
            value = session.workflow_call("restore_checkpoint", {"checkpoint_id": record["id"]})
        self.assertEqual((value["document"], value["session_id"]), ("Branch", "branch-session"))
        self.assertEqual(started[0].document.Name, "Branch")
        self.assertIs(session.facade, facade)
        self.assertIs(session.workflow.facade, facade)
        self.assertEqual(session.workflow_call("state", {})["revision"], str(facade.head))

    @unittest.skipUnless(os.name == "nt", "the session transport is a Windows named pipe")
    def test_workflow_tools_use_the_attached_session(self):
        from foamcad.agent.session import SessionServer, SessionService
        facade = model()
        live = SessionServer(SessionService(facade, owner_mode="headless"))
        live.start()
        self.addCleanup(live.stop)
        local = model()
        register_families(local)
        target = Server(WorkflowService(local, None))
        target.dispatch({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})

        def call(name, arguments):
            reply = target.dispatch({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                     "params": {"name": name, "arguments": arguments}})
            return reply["result"]

        self.assertFalse(call("session_attach", {"session_id": live.service.session_id})["isError"])
        put = call("workflow_put", {"name": "live", "steps": STEPS, "expected_revision": str(facade.head)})
        self.assertFalse(put["isError"], put)
        state = call("workflow_state", {})
        self.assertFalse(state["isError"], state)
        self.assertEqual((list(state["structuredContent"]["recipes"]), state["structuredContent"]["workflow_version"]),
                         (["live"], 1))
        self.assertIn("live", json.loads(getattr(facade.document, PROPERTY))["recipes"])
        self.assertEqual(target.service.recipes, {})
        refused = call("execution_status", {})
        self.assertTrue(refused["isError"])
        self.assertEqual(refused["structuredContent"]["code"], "UNSUPPORTED_OPERATION")
        stale = call("workflow_run", {"name": "missing", "expected_revision": "r"})
        self.assertEqual(stale["structuredContent"]["code"], "INVALID_INPUT")
        call("session_detach", {})
        self.assertEqual(call("workflow_state", {})["structuredContent"]["recipes"], {})


if __name__ == "__main__":
    unittest.main()
