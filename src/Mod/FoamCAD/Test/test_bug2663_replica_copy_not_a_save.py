# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2661 / BUG-2663, plain CPython: a worker's replica copy is not a save of the document.

`Document.beginSaveCopy` / `saveCopy` fire StartSave and FinishSave. Before the fix every warm replica copy
(`PoolExecutor.keep_warm` -> `SlicedSnapshot`) reached the user-save observers. On the GUI thread the history
observer persisted the workflow history (247 ms of a 249 ms `begin_snapshot` on the pavilion, CXX r12 a4) and cleared
the live preview. On FinishSave it retired crash recovery (reason "saved", saved_path = the replica's temp file),
marked the document unchanged and moved its source path to that temp file. The workflow observer copied checkpoints
beside the temp file, and the focus and ribbon observers ran their save steps. A copy also wrote the multi-MB
FoamCADWorkflow string in one unsliced call (BUG-2664).

These tests use fakes. Each observer test checks a replica copy (which must change nothing) and a real user save
(which must still do everything). The registry tests check that only a registered replica folder matches.
"""
import os
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path

_TEST = os.path.dirname(os.path.abspath(__file__))
_MODULE = os.path.dirname(_TEST)
for _p in (_MODULE, _TEST):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _module_stubs import patch_modules  # noqa: E402
from foamcad.replica import sliced_snapshot  # noqa: E402
from foamcad.replica.sliced_snapshot import (  # noqa: E402
    REPLICA_OMIT, is_replica_copy, register_copy_dir, unregister_copy_dir,
)


class _Registered:
    """A temporary replica folder (as `ReplicaMaster` makes: tempfile.mkdtemp(prefix="foamcad-replica-"))."""

    def __enter__(self):
        self.dir = tempfile.mkdtemp(prefix="foamcad-replica-")
        register_copy_dir(self.dir)
        self.copy = os.path.join(self.dir, "prime-p0-0123abcd.FCStd")
        return self

    def __exit__(self, *exc):
        unregister_copy_dir(self.dir)
        os.rmdir(self.dir)


class RegistryTests(unittest.TestCase):
    def test_only_a_file_directly_in_a_registered_replica_folder_is_a_copy(self):
        with _Registered() as reg:
            self.assertTrue(is_replica_copy(reg.copy))
            self.assertTrue(is_replica_copy(reg.copy.upper() if os.name == "nt" else reg.copy))
            # a user's file next to it, a sibling folder sharing the prefix, and a subfolder are not copies
            self.assertFalse(is_replica_copy(os.path.join(os.path.dirname(reg.dir), "model.FCStd")))
            self.assertFalse(is_replica_copy(reg.dir + "x" + os.sep + "model.FCStd"))
            self.assertFalse(is_replica_copy(os.path.join(reg.dir, "sub", "model.FCStd")))
            self.assertFalse(is_replica_copy(""))
            self.assertFalse(is_replica_copy(None))
        self.assertFalse(is_replica_copy(reg.copy), "an unregistered folder still matched")

    def test_the_omitted_property_is_the_workflow_history(self):
        from foamcad.agent.persistence import PROPERTY
        self.assertEqual(REPLICA_OMIT, (PROPERTY,))


class ExecutorTests(unittest.TestCase):
    """PoolExecutor registers its master's snapshot folder for its lifetime and primes with the omit list."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="foamcad-replica-")
        self.addCleanup(lambda: os.path.isdir(self.tmp) and os.rmdir(self.tmp))

    def test_bind_registers_and_shutdown_unregisters_the_snapshot_folder(self):
        from foamcad.sched import executors, pool_executor
        ex = object.__new__(pool_executor.PoolExecutor)
        master = types.SimpleNamespace(snapshot_dir=self.tmp, arm_file_base=lambda: None,
                                       attach_nowait=lambda name: None)
        ex.pool = types.SimpleNamespace(slots={}, close=lambda: None)
        ex.seen, ex.priming = {}, {}

        def bind(self, scheduler):
            self.master = master
        old_bind, old_shutdown = executors.ExecutorBase.bind, executors.ExecutorBase.shutdown
        executors.ExecutorBase.bind = bind
        executors.ExecutorBase.shutdown = lambda self: None
        self.addCleanup(setattr, executors.ExecutorBase, "bind", old_bind)
        self.addCleanup(setattr, executors.ExecutorBase, "shutdown", old_shutdown)
        copy = os.path.join(self.tmp, "snap-p0-7-0123abcd.FCStd")
        self.assertFalse(is_replica_copy(copy))
        ex.bind(object())
        self.assertTrue(is_replica_copy(copy))
        ex.shutdown()
        self.assertFalse(is_replica_copy(copy))

    def test_a_prime_copy_leaves_out_the_workflow_history(self):
        from test_prime_preview import Later, executor
        ex = executor(self.tmp)
        self.assertEqual(ex.prime_slot(Later()), "sliced")
        self.assertEqual(ex.master.api.omit, REPLICA_OMIT)


class OmitProbeTests(unittest.TestCase):
    """FoamAppApi.begin_snapshot passes `omit` only to a binding that has it, found once from its docstring."""

    def setUp(self):
        from foamcad.replica import changeset_api
        self.mod = changeset_api
        self.addCleanup(self.mod._OMIT_PROBE.clear)
        self.mod._OMIT_PROBE.clear()

    def doc(self, doc_text, error=None):
        calls = []

        def begin(*args):
            calls.append(args)
            if error is not None:
                raise error
        begin.__doc__ = doc_text
        return types.SimpleNamespace(beginSaveCopy=begin), calls

    def test_a_binding_with_omit_gets_it(self):
        doc, calls = self.doc("... omit: names of document properties left out ...")
        self.mod.FoamAppApi(types.SimpleNamespace()).begin_snapshot(doc, "c.FCStd", omit=REPLICA_OMIT)
        self.assertEqual(calls, [("c.FCStd", True, False, list(REPLICA_OMIT))])

    def test_an_older_binding_is_probed_once_and_logged_once(self):
        logged = []
        app = types.SimpleNamespace(Console=types.SimpleNamespace(PrintLog=logged.append))
        doc, calls = self.doc("FoamCAD: start a sliced save-copy session")
        api = self.mod.FoamAppApi(app)
        api.begin_snapshot(doc, "a.FCStd", omit=REPLICA_OMIT)
        api.begin_snapshot(doc, "b.FCStd", omit=REPLICA_OMIT)
        self.assertEqual(calls, [("a.FCStd", True), ("b.FCStd", True)])
        self.assertEqual(len(logged), 1)

    def test_a_type_error_from_the_save_itself_is_not_swallowed(self):
        doc, calls = self.doc("omit: ...", error=TypeError("raised inside the save"))
        with self.assertRaises(TypeError):
            self.mod.FoamAppApi(types.SimpleNamespace()).begin_snapshot(doc, "c.FCStd", omit=REPLICA_OMIT)
        self.assertEqual(len(calls), 1, "a TypeError from the save was retried without omit")


class HistoryObserverTests(unittest.TestCase):
    def setUp(self):
        from Gui.history_observer import HistoryObserver
        from foamcad.capability.modes import default_policy
        from foamcad.observer import DocumentSnapshot, ObjectSnapshot
        from foamcad.revision import OperationJournal, RevisionGraph

        self.document = types.SimpleNamespace(value=10, Restoring=False, Name="Doc", FileName="C:/work/model.FCStd")
        self.facade = types.SimpleNamespace(_graph=RevisionGraph(root_actor="human"), journal=OperationJournal(),
                                            _policy=default_policy())

        def capture(doc):
            result = DocumentSnapshot()
            result.add(ObjectSnapshot.of("Box", "Part::Box", properties={"Length": doc.value}))
            return result
        self.persisted, self.previews_cleared, self.retired = [], [], []
        self.observer = HistoryObserver(lambda _doc: self.facade, capture, persist=self.persisted.append,
                                        before_save=lambda: self.previews_cleared.append(1),
                                        recovery_store=types.SimpleNamespace(
                                            retire=lambda document, **kw: self.retired.append(kw) or 1))
        self.observer.state(self.document)
        obj = types.SimpleNamespace(Document=self.document)
        self.observer.slotChangedObject(obj, "Length")     # an edit: unsaved, recoverable

    def state(self):
        return self.observer.states["Doc"]

    def test_a_replica_copy_changes_nothing(self):
        with _Registered() as reg:
            self.observer.slotStartSaveDocument(self.document, reg.copy)
            self.observer.slotFinishSaveDocument(self.document, reg.copy)
        self.assertEqual(self.persisted, [], "the workflow was persisted for a replica copy")
        self.assertEqual(self.previews_cleared, [], "the live preview was cleared for a replica copy")
        self.assertEqual(self.retired, [], "crash recovery was retired by a replica copy")
        self.assertTrue(self.observer.unsaved_changes(self.document), "a replica copy marked the document saved")
        self.assertEqual(self.state()["source_path"], "C:/work/model.FCStd")

    def test_a_user_save_still_does_all_of_it(self):
        with _Registered():
            self.observer.slotStartSaveDocument(self.document, "C:/work/model.FCStd")
            self.document.FileName = "C:/work/saved-as.FCStd"   # Save As names the document first (the core)
            self.observer.slotFinishSaveDocument(self.document, "C:/work/saved-as.FCStd")
        self.assertEqual(len(self.persisted), 1)
        self.assertEqual(self.previews_cleared, [1])
        self.assertEqual(self.retired, [{"reason": "saved", "saved_path": "C:/work/saved-as.FCStd"}])
        self.assertFalse(self.observer.unsaved_changes(self.document))
        self.assertEqual(self.state()["source_path"], "C:/work/saved-as.FCStd")


class WorkflowCheckpointTests(unittest.TestCase):
    def setUp(self):
        from foamcad.agent import workflow
        self.workflow = workflow
        self.migrated = []
        real = workflow.migrate_checkpoints
        workflow.migrate_checkpoints = lambda document, filename, **_: self.migrated.append(filename)
        self.addCleanup(setattr, workflow, "migrate_checkpoints", real)
        self.observer = workflow._CheckpointMigration()
        self.document = types.SimpleNamespace(FileName="C:/work/model.FCStd")

    def test_a_replica_copy_migrates_no_checkpoints(self):
        with _Registered() as reg:
            self.observer.slotStartSaveDocument(self.document, reg.copy)
        self.assertEqual(self.migrated, [])

    def test_a_user_save_migrates_them(self):
        with _Registered():
            self.observer.slotStartSaveDocument(self.document, "C:/work/saved-as.FCStd")
        self.assertEqual(self.migrated, ["C:/work/saved-as.FCStd"])


class GuiObserverTests(unittest.TestCase):
    """The focus observer (prepare_save / finish_save) and the ribbon's refresh, under the ribbon tests' fakes."""

    @classmethod
    def setUpClass(cls):
        import test_ribbon_r5 as base
        cls.base = base
        base._STUBS.install()
        import Gui.commands_focus as commands_focus
        cls.commands_focus = commands_focus
        cls.ribbon = base.ribbon

    @classmethod
    def tearDownClass(cls):
        cls.base._STUBS.remove()

    def focus(self):
        calls = []
        state = types.SimpleNamespace(doc="Doc", prepare_save=lambda: calls.append("prepare"),
                                      finish_save=lambda: calls.append("finish"))
        fake = types.SimpleNamespace(active=lambda: True, state=lambda: state)
        real = self.commands_focus.face_focus
        self.commands_focus.face_focus = fake
        self.addCleanup(setattr, self.commands_focus, "face_focus", real)
        return self.commands_focus._Observer(), calls

    def test_focus_keeps_its_state_through_a_replica_copy(self):
        observer, calls = self.focus()
        doc = types.SimpleNamespace(Name="Doc")
        with _Registered() as reg:
            observer.slotStartSaveDocument(doc, reg.copy)
            observer.slotFinishSaveDocument(doc, reg.copy)
        self.assertEqual(calls, [])

    def test_focus_prepares_and_finishes_a_user_save(self):
        observer, calls = self.focus()
        doc = types.SimpleNamespace(Name="Doc")
        with _Registered():
            observer.slotStartSaveDocument(doc, "C:/work/model.FCStd")
            observer.slotFinishSaveDocument(doc, "C:/work/model.FCStd")
        self.assertEqual(calls, ["prepare", "finish"])

    def test_the_ribbon_refreshes_after_a_user_save_only(self):
        sched, refreshed = self.base._Scheduler(), []
        trigger = self.ribbon.RefreshTrigger(lambda: refreshed.append(1), sched)
        with _Registered() as reg:
            trigger.slotFinishSaveDocument(object(), reg.copy)
            self.assertEqual(sched.pending, [])
            trigger.slotFinishSaveDocument(object(), "C:/work/model.FCStd")
        self.assertEqual(len(sched.pending), 1)


class _PropDoc:
    """A document's dynamic properties as the header sees them: value, group, doc string, attr flags, status."""

    NAMES = {1: "ReadOnly", 2: "Transient", 4: "Hidden", 8: "Output", 16: "NoRecompute", 32: "NoPersist"}

    def __init__(self, legacy=False):
        object.__setattr__(self, "props", {})
        object.__setattr__(self, "legacy", legacy)   # an older peer's addProperty(type, name, group)

    @property
    def PropertiesList(self):
        return list(self.props)

    def getTypeIdOfProperty(self, n):
        return self.props[n]["type"]

    def getGroupOfProperty(self, n):
        return self.props[n]["group"]

    def getDocumentationOfProperty(self, n):
        return self.props[n]["doc"]

    def getTypeOfProperty(self, n):
        return [name for bit, name in self.NAMES.items() if self.props[n]["attr"] & bit]

    def getPropertyByName(self, n):
        return self.props[n]["value"]

    def getPropertyStatus(self, n):
        return sorted(self.props[n]["status"], key=str)

    def setPropertyStatus(self, n, change):
        for bit in change if isinstance(change, list) else [change]:
            if isinstance(bit, int) and bit < 0:
                self.props[n]["status"].discard(-bit)
            elif isinstance(bit, str) and bit.startswith("-"):
                self.props[n]["status"].discard(bit[1:])
            else:
                self.props[n]["status"].add(bit)

    def addProperty(self, type_id, name, group="", doc="", attr=0):
        if self.legacy and (doc or attr):
            raise AssertionError("an older peer's message must not need the new arguments")
        self.props[name] = {"type": type_id, "group": group, "doc": doc, "attr": attr, "status": {"Dynamic"},
                            "value": ""}

    def __setattr__(self, name, value):
        self.props[name]["value"] = value


class HeaderDescriptionTests(unittest.TestCase):
    """BUG-2665: a replica primed from a copy without FoamCADWorkflow (BUG-2664 omit) re-creates the property
    from the save header; the saved element must equal the master's: doc string, attr flags and status too."""

    def master(self):
        doc = _PropDoc()
        doc.addProperty("App::PropertyString", "FoamCADWorkflow", "FoamCAD", "Editable workflow history", 0)
        doc.FoamCADWorkflow = '{"schema_version": 1}'
        doc.setPropertyStatus("FoamCADWorkflow", ["Hidden", "Touched", 21])
        return doc

    def test_a_replica_without_the_property_re_creates_it_whole(self):
        from foamcad.replica import header
        master, replica = self.master(), _PropDoc()
        message = header.Sent().message(header.collect(master))
        self.assertEqual(header.apply(replica, message, {}), [])
        self.assertEqual(replica.props["FoamCADWorkflow"], master.props["FoamCADWorkflow"])

    def test_the_need_header_resend_re_creates_it_whole(self):
        from foamcad.replica import header
        master, replica = self.master(), _PropDoc()
        collected = header.collect(master)
        sent = header.Sent()
        sent.delivered(sent.message(collected))           # delivered to this process before the re-prime
        cache = {}                                          # Worker._snapshot clears it on every prime
        need = header.apply(replica, sent.message(collected), cache)
        self.assertEqual(need, ["FoamCADWorkflow"])
        self.assertEqual(header.apply(replica, sent.message(collected, force=tuple(need)), cache), [])
        self.assertEqual(replica.props["FoamCADWorkflow"], master.props["FoamCADWorkflow"])

    def test_attr_flags_are_carried(self):
        from foamcad.replica import header
        master, replica = self.master(), _PropDoc()
        master.props["FoamCADWorkflow"]["attr"] = 1 | 4
        header.apply(replica, header.Sent().message(header.collect(master)), {})
        self.assertEqual(replica.props["FoamCADWorkflow"]["attr"], 5)

    def test_status_is_reconciled_on_a_held_property_without_a_value(self):
        from foamcad.replica import header
        master, replica = self.master(), self.master()
        replica.setPropertyStatus("FoamCADWorkflow", ["-Hidden", "ReadOnly"])
        collected = header.collect(master)
        sent = header.Sent()
        sent.delivered(sent.message(collected))
        self.assertEqual(header.apply(replica, sent.message(collected), {}), [])
        self.assertEqual(replica.props["FoamCADWorkflow"]["status"], master.props["FoamCADWorkflow"]["status"])

    def test_an_older_peers_message_without_the_new_keys_still_applies(self):
        from foamcad.replica import header
        master, replica = self.master(), _PropDoc(legacy=True)
        message = header.Sent().message(header.collect(master))
        for item in message.values():
            for key in ("doc", "attr", "status"):
                item.pop(key, None)
        self.assertEqual(header.apply(replica, message, {}), [])
        prop = replica.props["FoamCADWorkflow"]
        self.assertEqual((prop["value"], prop["group"], prop["doc"], prop["attr"]),
                         ('{"schema_version": 1}', "FoamCAD", "", 0))
        self.assertIn("Hidden", prop["status"])


class _CopyDoc:
    """A document whose save copies emit FinishSave to `observers` while the copy is in flight, as the core does."""

    def __init__(self, name, filename=""):
        self.Name, self.Label, self.FileName, self.Restoring, self.value = name, name, filename, False, 10
        self.observers, self.during = [], []

    def _finish(self, path):
        for extra in self.during:             # e.g. a user save that finishes while the copy is open
            extra()
        for observer in self.observers:
            observer.slotFinishSaveDocument(self, str(path))

    def saveCopy(self, path):
        Path(path).write_bytes(b"payload")
        self._finish(path)

    def beginSaveCopy(self, path, skip_thumbnail=True, gui_only=False):
        self._sliced = path
        return {}

    def stepSaveCopy(self, budget_ms):
        self._finish(self._sliced)            # the final slice emits FinishSave
        return "running"                      # (kept open: the test inspects the state, nothing is finished)


class CheckpointCopyTests(unittest.TestCase):
    """BUG-2667: a recovery checkpoint's own save copy is not a user save for the history observer."""

    def setUp(self):
        from Gui.history_observer import HistoryObserver
        from foamcad.capability.modes import default_policy
        from foamcad.observer import DocumentSnapshot, ObjectSnapshot
        from foamcad.release import RecoveryStore
        from foamcad.revision import OperationJournal, RevisionGraph

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.user = os.path.join(self.tmp.name, "work", "model.FCStd")
        self.document = _CopyDoc("Doc", self.user)
        self.facade = types.SimpleNamespace(_graph=RevisionGraph(root_actor="human"), journal=OperationJournal(),
                                            _policy=default_policy())

        def capture(doc):
            result = DocumentSnapshot()
            result.add(ObjectSnapshot.of("Box", "Part::Box", properties={"Length": doc.value}))
            return result
        self.store = RecoveryStore(os.path.join(self.tmp.name, "Recovery"))
        self.observer = HistoryObserver(lambda _doc: self.facade, capture, persist=lambda _s: None,
                                        before_save=lambda: None, recovery_store=self.store)
        self.document.observers.append(self.observer)
        self.observer.state(self.document)
        self.observer.slotChangedObject(types.SimpleNamespace(Document=self.document), "Length")

    def state(self):
        return self.observer.states["Doc"]

    def test_a_checkpoint_copy_keeps_source_path_and_the_unsaved_flag(self):
        pending = self.store.begin_checkpoint(self.document, reason="test")
        self.assertTrue(Path(pending.payload).exists())
        self.assertEqual(self.state()["source_path"], self.user, "a checkpoint copy moved source_path")
        self.assertTrue(self.observer.unsaved_changes(self.document), "a checkpoint copy marked the document saved")

    def test_a_sliced_checkpoint_copy_keeps_them_too(self):
        sliced = self.store.begin_sliced(self.document, reason="test")
        self.assertEqual(sliced.step(5.0), "running")
        self.assertEqual(self.state()["source_path"], self.user)
        self.assertTrue(self.observer.unsaved_changes(self.document))

    def test_a_user_save_during_a_checkpoint_is_still_a_save(self):
        saved_as = os.path.join(self.tmp.name, "work", "saved-as.FCStd")
        self.document.during.append(lambda: (setattr(self.document, "FileName", saved_as),  # Save As names it first
                                             self.observer.slotFinishSaveDocument(self.document, saved_as)))
        self.store.begin_checkpoint(self.document, reason="test")
        self.assertEqual(self.state()["source_path"], saved_as)
        self.assertFalse(self.observer.unsaved_changes(self.document))

    def test_only_the_exact_copy_in_flight_matches(self):
        seen = []
        other = _CopyDoc("Other")

        def probe():
            path = self.store._copying_path
            seen.append((self.store.copy_in_flight(self.document, path),
                         self.store.copy_in_flight(self.document, path.upper()),        # another spelling
                         self.store.copy_in_flight(other, path),                         # another document
                         self.store.copy_in_flight(self.document, path + ".bak"),        # another file
                         self.store.copy_in_flight(self.document, "")))
        self.document.during.append(probe)
        pending = self.store.begin_checkpoint(self.document, reason="test")
        self.assertEqual(seen, [(True, os.name == "nt", False, False, False)])
        self.assertFalse(self.store.copy_in_flight(self.document, pending.payload), "the token outlived the copy")

    def test_a_user_save_after_the_checkpoint_updates_source_path(self):
        self.store.begin_checkpoint(self.document, reason="test")
        self.observer.slotFinishSaveDocument(self.document, self.user)
        self.assertEqual(self.state()["source_path"], self.user)
        self.assertFalse(self.observer.unsaved_changes(self.document))


class _FakeFoamApp(types.ModuleType):
    def __init__(self):
        super().__init__("FoamApp")
        self.observers = []

    def addDocumentObserver(self, observer):
        self.observers.append(observer)

    def listDocuments(self):
        return {}


class SaveDriverSupersedeTests(unittest.TestCase):
    """BUG-2666: a user save running on a worker is dropped only by a stock save of its own file, never by a
    keep_warm replica copy or a recovery checkpoint of the document finishing while it is in flight."""

    def setUp(self):
        from test_save_driver import Backend, EngineDoc, Sched
        from Gui import save_driver

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        app = _FakeFoamApp()
        saved = sys.modules.get("FoamApp")
        sys.modules["FoamApp"] = app
        self.addCleanup(lambda: sys.modules.__setitem__("FoamApp", saved) if saved is not None
                        else sys.modules.pop("FoamApp", None))
        gui = types.ModuleType("FoamGui")
        gui.addDocumentObserver = lambda _observer: None   # install() also watches the closing views (BUG-5022)
        patched = patch_modules({"FoamGui": gui})
        patched.start()
        self.addCleanup(patched.stop)
        self.driver = save_driver.SaveDriver()
        self.driver.install()
        self.observer = app.observers[0]
        self.sched, self.finished, self.fell = Sched(), [], []
        self.doc, self.backend = EngineDoc(self.tmp.name, seq=5), Backend(5)
        self.job = save_driver.WorkerSave(
            self.doc, self.backend, schedule=self.sched, after=self.sched.after,
            docs=lambda: {self.doc.Name: self.doc}, on_finished=self.finished.append, on_fallback=self.fell.append)
        self.assertTrue(self.job.start())
        self.sched.run()
        self.driver.jobs[self.doc.Name] = self.job

    def test_a_replica_copy_and_a_checkpoint_finishing_mid_flight_do_not_drop_the_save(self):
        with _Registered() as reg:
            self.observer.slotFinishSaveDocument(self.doc, reg.copy)                      # keep_warm's copy
        self.observer.slotFinishSaveDocument(
            self.doc, os.path.join(self.tmp.name, "Recovery", "Doc", "1794633094374478500.foamcad"))
        self.observer.slotFinishSaveDocument(self.doc, os.path.join(self.tmp.name, "export.FCStd"))
        self.assertFalse(self.job.superseded)
        self.backend.deliver()
        self.assertEqual(self.job.state, "finished")
        self.assertEqual(self.doc.finished, [(self.job.tmp, self.doc.FileName)])
        with zipfile.ZipFile(self.doc.FileName) as archive:
            self.assertEqual(archive.read("Document.xml"), b"<Document/>")   # the worker's file is in place

    def test_a_stock_save_of_the_same_file_still_supersedes_it(self):
        target = self.doc.FileName
        spelled = target.upper() if os.name == "nt" else target
        self.observer.slotFinishSaveDocument(self.doc, spelled)
        self.assertTrue(self.job.superseded)
        self.backend.deliver()
        self.assertEqual((self.job.state, self.doc.finished), ("dropped", []))

if __name__ == "__main__":
    unittest.main()
