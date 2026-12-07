# SPDX-License-Identifier: LGPL-2.1-or-later
"""The live-session base checkpoint stays cheap on a large model: the workflow
property is parsed once, not four times, and the native copy is written with
binary BREP at zip level 1 without changing the user's own save preferences."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from foamcad.agent import workflow
from foamcad.agent.persistence import PROPERTY
from foamcad.agent.workflow import WorkflowService, checkpoint_root, recipe_store
from test_recipe_store import STEPS, Document, model
# Let discovery import test_recipe_store afresh: a native test module purges
# foamcad.* between here and there, and a cached copy would keep patching the
# old workflow module while its sessions import the new one (BUG-112).
del sys.modules["test_recipe_store"]  # test-hygiene-ok: BUG-112: lets discovery import test_recipe_store afresh


class _Group:
    """FoamCAD's ParamGet group, for the two Document save preferences."""

    def __init__(self, ints=None, bools=None):
        self.ints, self.bools, self.seen = dict(ints or {}), dict(bools or {}), []

    def GetInts(self):
        return list(self.ints)

    def GetBools(self):
        return list(self.bools)

    def GetInt(self, key, default):
        return self.ints.get(key, default)

    def GetBool(self, key, default):
        return self.bools.get(key, default)

    def SetInt(self, key, value):
        self.ints[key] = value

    def SetBool(self, key, value):
        self.bools[key] = value

    def RemInt(self, key):
        self.ints.pop(key, None)

    def RemBool(self, key):
        self.bools.pop(key, None)


def fake_foamcad(group):
    module = types.ModuleType("FoamApp")
    module.ParamGet = lambda path: group if path == workflow._DOCUMENT_PREFERENCES else None
    return patch_modules({"FoamApp": module})


class FastNativeCopyTests(unittest.TestCase):
    def test_unset_preferences_are_removed_again(self):
        group = _Group()
        with fake_foamcad(group):
            with workflow._fast_native_copy():
                self.assertEqual((group.ints, group.bools),
                                 ({"CompressionLevel": 1}, {"SaveBinaryBrep": True}))
        self.assertEqual((group.ints, group.bools), ({}, {}))

    def test_set_preferences_are_restored_even_when_the_copy_fails(self):
        group = _Group({"CompressionLevel": 9, "Other": 3}, {"SaveBinaryBrep": False})
        with fake_foamcad(group), self.assertRaises(OSError):
            with workflow._fast_native_copy():
                self.assertEqual((group.ints["CompressionLevel"], group.bools["SaveBinaryBrep"]), (1, True))
                raise OSError("disk full")
        self.assertEqual((group.ints, group.bools), ({"CompressionLevel": 9, "Other": 3}, {"SaveBinaryBrep": False}))

    def test_a_lower_level_is_kept(self):
        group = _Group({"CompressionLevel": 0})
        with fake_foamcad(group):
            with workflow._fast_native_copy():
                self.assertEqual(group.ints["CompressionLevel"], 0)
        self.assertEqual(group.ints, {"CompressionLevel": 0})

    def test_no_foamcad_is_a_no_op(self):
        with patch_modules({"FoamApp": None}):
            with workflow._fast_native_copy():
                pass

    def test_the_checkpoint_copy_is_written_inside_it(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        group, seen = _Group(), []
        document = Document()
        original = document.saveCopy

        def save_copy(path):
            seen.append((dict(group.ints), dict(group.bools)))
            original(path)

        document.saveCopy = save_copy
        with fake_foamcad(group):
            WorkflowService(model(document), temp.name).checkpoint("base")
        self.assertEqual(seen, [({"CompressionLevel": 1}, {"SaveBinaryBrep": True})])
        self.assertEqual((group.ints, group.bools), ({}, {}))


class CheckpointParseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        patcher = mock.patch.object(workflow, "_app_data_checkpoints", lambda: self.temp / "appdata")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_checkpoint_does_not_reparse_the_property(self):
        document = Document()
        facade = model(document)
        service = WorkflowService(facade, follow_document=True)
        store = recipe_store(facade)
        store.put("a", {"steps": STEPS})
        with mock.patch.object(workflow.json, "loads", wraps=json.loads) as loads:
            first = service.checkpoint("first")   # also records the folder
            second = service.checkpoint("second")
        self.assertEqual(loads.call_count, 0)
        payload = json.loads(getattr(document, PROPERTY))
        self.assertEqual(payload["recipes"], {"a": {"steps": STEPS}})
        self.assertEqual(payload["checkpoint_folder"]["path"], str(service.checkpoint_directory))
        for record in (first, second):
            path = service.checkpoint_directory / (record["id"] + ".foamcad")
            self.assertEqual(workflow._sha256(path), record["sha256"])
        # The store's cache is the property as written: the next step needs no parse.
        self.assertEqual(store._raw, getattr(document, PROPERTY))
        self.assertEqual(store.names(), {"a"})

    def test_a_changed_property_is_still_read(self):
        # Another writer (the history observer, an MCP host) changed the property.
        document = Document()
        facade = model(document)
        service = WorkflowService(facade, follow_document=True)
        recipe_store(facade).put("a", {"steps": STEPS})
        other = json.loads(getattr(document, PROPERTY))
        other["recipes"]["b"] = {"steps": STEPS}
        setattr(document, PROPERTY, json.dumps(other, sort_keys=True))
        service.checkpoint("base")
        self.assertEqual(sorted(json.loads(getattr(document, PROPERTY))["recipes"]), ["a", "b"])

    def test_checkpoint_root_with_payload_matches(self):
        document = Document()
        service = WorkflowService(model(document), follow_document=True)
        service.checkpoint("base")
        payload = json.loads(getattr(document, PROPERTY))
        self.assertEqual(checkpoint_root(document, payload), checkpoint_root(document))
        document.FileName = str(self.temp / "work" / "part.FCStd")  # recorded folder no longer applies
        self.assertEqual(checkpoint_root(document, payload), checkpoint_root(document))
        self.assertEqual(checkpoint_root(document), self.temp / "work" / "part.workflow" / "checkpoints")


class RecipePartStartTests(unittest.TestCase):
    """BUG-106: a live recipe part's first command (base checkpoint, whose
    ``saveCopy`` runs the history observer's persist and the checkpoint
    migration, then the recorded step) parses the workflow property no time."""

    setUp = CheckpointParseTests.setUp

    def saving_document(self):
        # The document observers FoamCAD runs as saveCopy starts (Gui/history_observer
        # persist=workflow.persist; workflow._CheckpointMigration).
        document = Document()
        document.FileName = str(self.temp / "work" / "part.FCStd")
        facade = model(document)
        original, self.copies = document.saveCopy, []

        def save_copy(path):
            workflow.persist(facade)
            self.copies.append(workflow.migrate_checkpoints(document, path))
            original(path)

        document.saveCopy = save_copy
        return document, facade

    def test_a_part_start_does_not_parse_the_property(self):
        from foamcad.agent.recording import SessionRecorder
        document, facade = self.saving_document()
        service = WorkflowService(facade, follow_document=True)
        store = recipe_store(facade)
        store.put("a", {"steps": STEPS})
        recorder = SessionRecorder(store, service.checkpoint)
        revision = str(facade.head)
        with mock.patch.object(workflow.json, "loads", wraps=json.loads) as loads:
            for part in range(2):
                recorder._last = "native edit" if part else None
                recorder.before(revision)
                recorder.record("CAD.SKETCH.CREATE", {"name": "S%d" % part}, created=[],
                                before_revision=revision, after_revision=revision)
        self.assertEqual(loads.call_count, 0)
        self.assertEqual(self.copies, [None, None])
        # Recovery is unchanged: each part names its base checkpoint, whose file
        # matches its SHA-256 and holds the recipes recorded before it.
        recipes = json.loads(getattr(document, PROPERTY))["recipes"]
        parts = sorted(name for name in recipes if name != "a")
        self.assertEqual([len(recipes[name]["steps"]) for name in parts], [1, 1])
        for name in parts:
            record = recipes[name]["checkpoints"][0]
            path = service.checkpoint_directory / (record["id"] + ".foamcad")
            self.assertEqual(workflow._sha256(path), record["sha256"])
            self.assertTrue(path.with_suffix(".json").is_file())
            self.assertFalse(path.with_suffix(".pending").exists())
            saved = json.loads(path.read_text()[:-32])
            self.assertEqual(saved["recipes"]["a"], {"steps": STEPS})
        self.assertEqual(store._raw, getattr(document, PROPERTY))

    def test_persist_reads_a_property_another_writer_changed_once(self):
        document, facade = self.saving_document()
        recipe_store(facade).put("a", {"steps": STEPS})
        other = json.loads(getattr(document, PROPERTY))
        other["recipes"]["b"] = {"steps": STEPS}
        setattr(document, PROPERTY, json.dumps(other, sort_keys=True))
        # A parse is json.loads or the save's light read of the old property (q19 native remainder).
        with mock.patch.object(workflow.json, "loads", wraps=json.loads) as loads,                 mock.patch.object(workflow, "_previous_fields", wraps=workflow._previous_fields) as light:
            workflow.persist(facade)
            workflow.persist(facade)
        self.assertEqual(loads.call_count + light.call_count, 1)
        self.assertEqual(sorted(json.loads(getattr(document, PROPERTY))["recipes"]), ["a", "b"])

    def test_save_to_document_alone_parses_once(self):
        from foamcad.agent.persistence import save_to_document
        document, facade = self.saving_document()
        recipe_store(facade).put("a", {"steps": STEPS})
        with mock.patch.object(workflow.json, "loads", wraps=json.loads) as loads:
            save_to_document(facade)
        self.assertEqual(loads.call_count, 1)
        self.assertEqual(json.loads(getattr(document, PROPERTY))["recipes"], {"a": {"steps": STEPS}})


if __name__ == "__main__":
    unittest.main()
