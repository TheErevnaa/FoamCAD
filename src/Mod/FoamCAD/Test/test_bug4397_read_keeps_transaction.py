# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4397 / BUG-4398: a read-only facade op (CAD.SKETCH.STATUS over MCP session_execute) leaves the undo state as
it found it.

BUG-4397: with the sketcher's Dimension tool armed, the read opened its own transaction name, which replaced the
tool's (Esc then aborted nothing) and committed a tool transaction that already held a change (the dimension in its
in-place box) as a permanent 'Dimension' step. BUG-4398: the status read's solve was recorded under the facade's name,
so the document opened a transaction, and opening one clears the redo list, although the read was rolled back.

Plain CPython: a fake FoamApp with the application/document transaction rules of `App/AutoTransaction.cpp` and
`App/Document.cpp` (a new active name commits every pending document transaction; a document opens its transaction
on its first change while a name is active, clearing its redo list; a change with no name active is not recorded).
Headless replay on the real kernel: `_lane/r16b/probe4397.py` (worktree) and `probe4397old.py` (build).
"""
from __future__ import annotations

import contextlib
import pickle
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from _module_stubs import patch_modules
except ImportError:  # run as the Test package
    from Test._module_stubs import patch_modules

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad.sketch_edit import sketch_status_report  # noqa: E402
from foamcad.facade import Actor, Command, Facade, LifecycleState, Source  # noqa: E402
from foamcad.facade import history  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic.region import RegionTable  # noqa: E402


class FakeApp:
    def __init__(self):
        self.active = None          # (name, id)
        self.last_id = 0
        self.docs = {}

    def setActiveTransaction(self, name):
        for doc in self.docs.values():
            doc._commit()
        self.last_id += 1
        self.active = (name, self.last_id)
        return self.last_id

    def getActiveTransaction(self):
        return self.active

    def closeActiveTransaction(self, abort=False, tid=0):
        tid = tid or (self.active[1] if self.active else 0)
        if not tid:
            return
        self.active = None
        for doc in self.docs.values():
            if doc.pending and doc.pending[1] == tid:
                doc._abort() if abort else doc._commit()

    def listDocuments(self):
        return dict(self.docs)

    def activeDocument(self):
        return None

    def setActiveDocument(self, name):
        pass


class FakeDocument:
    Name = "Doc"

    def __init__(self, app):
        self.app = app
        app.docs[self.Name] = self
        self.state = {"FullyConstrained": False, "Constraints": 8, "Geometry": ((0.0, 0.0), (60.25, 3.0))}
        self.undo_stack = []        # (name, before) oldest first
        self.redo_stack = []
        self.pending = None         # (name, id, before)
        self.sketch = FakeSketch(self)

    # the document's undo surface
    @property
    def HasPendingTransaction(self):
        return self.pending is not None

    @property
    def UndoNames(self):
        names = [n for n, _ in reversed(self.undo_stack)]
        return ([self.pending[0]] if self.pending else []) + names

    @property
    def RedoCount(self):
        return len(self.redo_stack)

    @property
    def Objects(self):
        return [self.sketch]

    def getObject(self, name):
        return self.sketch if name == self.sketch.Name else None

    def findObjects(self, *args, **kw):
        return []

    def openTransaction(self, name):
        self.app.setActiveTransaction(name)

    def commitTransaction(self):
        if self.pending:
            self.app.closeActiveTransaction(False, self.pending[1])

    def abortTransaction(self):
        if self.pending:
            self.app.closeActiveTransaction(True, self.pending[1])

    def recompute(self, *args):
        pass

    def write(self, key, value):
        if self.pending is None and self.app.active:
            self.redo_stack.clear()                       # Document::_openTransaction -> _clearRedos
            self.pending = (self.app.active[0], self.app.active[1], dict(self.state))
        self.state[key] = value

    def undo(self):
        name, before = self.undo_stack.pop()
        self.redo_stack.append((name, dict(self.state)))
        self.state = before

    def _commit(self):
        if self.pending:
            self.undo_stack.append((self.pending[0], self.pending[2]))
            self.pending = None

    def _abort(self):
        if self.pending:
            self.state = self.pending[2]
            self.pending = None


class FakeSketch:
    Name = "Sketch"
    TypeId = "Sketcher::SketchObject"

    def __init__(self, doc):
        self.doc = doc
        self.State = []

    def addGeometry(self, *args):
        pass

    def isValid(self):
        return True

    def solve(self):
        # SketchObject::solve sets FullyConstrained on every clean solve, and Geometry when it moves a point (the
        # perturbed end goes back onto its Horizontal constraint); a Geometry write touches the sketch
        self.doc.write("FullyConstrained", True)
        (x0, y0), (x1, y1) = self.doc.state["Geometry"]
        if y1 != y0:
            self.doc.write("Geometry", ((x0, y0), (x1, y0)))
            self.State = ["Touched"]
        return 0

    def dumpPropertyContent(self, name, Compression=3):
        return pickle.dumps(self.doc.state[name])

    def restorePropertyContent(self, name, content):
        self.doc.write(name, pickle.loads(content))
        if name == "Geometry":
            self.State = ["Touched"]

    def purgeTouched(self):
        self.State = []

    @property
    def ConstraintCount(self):
        return self.doc.state["Constraints"]

    GeometryCount = 4
    DoF = 0
    Constraints = ()

    def getGeometryWithDependentParameters(self):
        return []


class ReadKeepsTransactionTests(unittest.TestCase):
    def setUp(self):
        self.app = FakeApp()
        patcher = patch_modules({"FoamApp": self.app})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.doc = FakeDocument(self.app)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        self.facade.register("CAD.SKETCH.STATUS", sketch_status_report)
        self.count = 0

    def status(self):
        self.count += 1
        result = self.facade.execute(Command(
            command_id="CAD.SKETCH.STATUS", actor=Actor.AGENT, source=Source.API,
            expected_revision=self.graph.head, idempotency_key=f"s{self.count}", params={"sketch": "Sketch"}))
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        return result

    def test_bug4397_an_armed_tools_transaction_survives_a_read(self):
        self.app.setActiveTransaction("Dimension")         # Dimension armed, nothing recorded yet
        self.status()
        active = self.app.getActiveTransaction()
        self.assertIsNotNone(active, "the read closed the armed tool's transaction")
        self.assertEqual(active[0], "Dimension")
        self.assertEqual(self.doc.UndoNames, [])
        self.app.closeActiveTransaction(True)              # Esc
        self.assertEqual(self.doc.UndoNames, [])

    def test_bug4397_a_tools_edit_in_progress_is_not_committed_by_a_read(self):
        self.app.setActiveTransaction("Dimension")
        self.doc.write("Constraints", 9)                   # the dimension in the in-place box
        self.status()
        self.assertTrue(self.doc.HasPendingTransaction, "the read committed the tool's open edit")
        self.assertEqual(self.doc.undo_stack, [])
        self.app.closeActiveTransaction(True)              # Esc takes the dimension out again
        self.assertEqual(self.doc.UndoNames, [])
        self.assertEqual(self.doc.state["Constraints"], 8)

    def test_bug5057_a_transaction_closed_by_its_id_keeps_the_id(self):
        """The property editor closes "Edit <object>.<property>" by its id: after a read gave the name a new id, the
        editor could not close it, and the next edit of another object went into the same undo step."""
        tid = self.app.setActiveTransaction("Edit Hatch.Scale")
        with mock.patch.object(history, "HELD_BY_ID", [lambda name: name == "Edit Hatch.Scale"]):
            self.status()
            self.assertEqual(self.app.getActiveTransaction(), ("Edit Hatch.Scale", tid))
            self.doc.write("Constraints", 9)
            self.status()
        self.assertEqual(self.doc.undo_stack, [], "the read committed the editor's open edit")
        self.app.closeActiveTransaction(False, tid)        # the editor closes
        self.assertIsNone(self.app.getActiveTransaction())
        self.assertEqual(self.doc.UndoNames, ["Edit Hatch.Scale"])

    def test_bug4398_a_read_keeps_the_redo_list(self):
        self.app.setActiveTransaction("Add DistanceX constraint")
        self.doc.write("Constraints", 9)
        self.app.closeActiveTransaction()
        self.doc.undo()
        self.assertEqual(self.doc.RedoCount, 1)
        self.status()
        self.assertEqual(self.doc.RedoCount, 1, "the read cleared the redo list")
        self.assertEqual(self.doc.UndoNames, [])
        self.assertIsNone(self.app.getActiveTransaction())

    def test_bug4398_a_read_leaves_the_sketch_exactly_as_it_was(self):
        """An under-constrained sketch the solver would move (its perturbed end goes back to y=0): the status read
        solves it for the answer, and every point, FullyConstrained and the touched state are as before, with the
        redo list intact and no transaction open."""
        self.app.setActiveTransaction("Add DistanceX constraint")
        self.doc.write("Constraints", 9)
        self.app.closeActiveTransaction()
        self.doc.undo()
        before = dict(self.doc.state)
        self.status()
        self.assertEqual(self.doc.state, before)                     # bit-equal: the same floats
        self.assertEqual(self.doc.state["Geometry"][1], (60.25, 3.0))
        self.assertEqual(self.doc.sketch.State, [])
        self.assertEqual(self.doc.RedoCount, 1)
        self.assertEqual(self.doc.UndoNames, [])
        self.assertIsNone(self.app.getActiveTransaction())
        self.doc.sketch.solve()                                       # the solver would have moved it
        self.assertEqual(self.doc.state["Geometry"][1], (60.25, 0.0))

    def test_a_read_with_nothing_open_leaves_nothing_open(self):
        self.status()
        self.assertIsNone(self.app.getActiveTransaction())
        self.assertFalse(self.doc.HasPendingTransaction)
        self.assertEqual(self.doc.UndoNames, [])

    def test_an_edit_still_opens_and_commits_its_own_step(self):
        def edit(ctx):
            self.doc.write("Constraints", 10)
            from foamcad.facade.envelope import EntityRef
            ctx.modified.append(EntityRef("object", "Sketch"))
        self.facade.register("CAD.SKETCH.CONSTRAINT.ADD", edit)
        result = self.facade.execute(Command(
            command_id="CAD.SKETCH.CONSTRAINT.ADD", actor=Actor.AGENT, source=Source.API,
            expected_revision=self.graph.head, idempotency_key="e1",
            params={"sketch": "Sketch", "constraint": "horizontal", "geometry": 0}))
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        self.assertEqual(len(self.doc.undo_stack), 1)


class _History:
    """The installed HistoryObserver, reduced to what `LiveAgentSession._dispatch` calls."""

    def reconcile(self, document, label):
        pass

    @contextlib.contextmanager
    def suspend(self, document):
        yield


class FakeGuiDocument:
    def __init__(self):
        self.Modified = False


class SessionBookkeepingTests(unittest.TestCase):
    """BUG-4397 (R17-B reopen) / BUG-4407: with the Dimension tool armed (its transaction name active, nothing
    recorded), the first session_execute CAD.SKETCH.STATUS left a 'Dimension' undo step and, after Esc, a document
    marked modified. The read itself recorded nothing (`ReadKeepsTransactionTests`); the session's own bookkeeping
    around it did: the agent session's base checkpoint (`SessionRecorder.before` -> `WorkflowService.checkpoint`, a
    saveCopy the GUI's save observers write view state during) and the first-request initialisation of sketch region
    view providers (`ensure_document_region_displays`). Both wrote under the tool's re-armed name, so the document
    opened a 'Dimension' transaction; Esc then rolled the writes back and left the tab '*'."""

    def setUp(self):
        from Gui import history_observer

        self.app = FakeApp()
        self.gui_doc = FakeGuiDocument()
        gui = types.ModuleType("FoamGui")
        gui.Control = types.SimpleNamespace(activeDialog=lambda: False)
        gui.getDocument = lambda name: self.gui_doc if name == "Doc" else None
        patcher = patch_modules({"FoamApp": self.app, "FoamGui": gui})
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(history_observer, "_INSTANCE", _History())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.doc = FakeDocument(self.app)

    def agent(self):
        from Gui.agent_session import LiveAgentSession

        agent = object.__new__(LiveAgentSession)
        agent.facade = types.SimpleNamespace(document=self.doc)
        agent._dispatcher = types.SimpleNamespace(call=lambda callback: callback())
        agent._live_document = lambda: self.doc
        return agent

    def test_bug4397_region_view_setup_after_a_request_is_not_an_undo_step(self):
        bridge = types.ModuleType("Gui.sketch_surface")

        def ensure(document):          # a region's view provider gets its Proxy: a view-provider property write
            document.write("RegionView", "initialised")
            self.gui_doc.Modified = True
        bridge.ensure_document_region_displays = ensure
        self.app.setActiveTransaction("Dimension")
        with patch_modules({"Gui.sketch_surface": bridge}):
            self.agent()._dispatch(lambda: "read")
        self.assertFalse(self.doc.HasPendingTransaction, "the region view setup was recorded under 'Dimension'")
        self.assertEqual(self.doc.UndoNames, [])
        self.assertEqual(self.app.getActiveTransaction()[0], "Dimension")
        self.assertFalse(self.gui_doc.Modified, "the region view setup marked the document modified")
        self.app.closeActiveTransaction(True)       # Esc
        self.assertEqual(self.doc.UndoNames, [])
        self.assertEqual(self.doc.state["RegionView"], "initialised")

    def test_bug4397_the_agent_base_checkpoint_is_not_an_undo_step(self):
        import tempfile
        from foamcad.agent import workflow

        service = object.__new__(workflow.WorkflowService)
        service.facade = types.SimpleNamespace(document=self.doc, head="rev_1")
        service.store = types.SimpleNamespace(document=None)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        service._checkpoint_directory, service._follow = Path(folder.name), False

        def save_copy(path):           # the GUI's save observers write view state while the copy is saved
            self.doc.write("ViewState", "saved")
            Path(path).write_bytes(b"copy")
        self.doc.saveCopy = save_copy
        self.app.setActiveTransaction("Dimension")
        with mock.patch.object(workflow, "save_to_document", return_value=("{}", {})), \
                mock.patch.object(workflow, "_record_checkpoint_folder", return_value=None), \
                mock.patch.object(workflow, "install_checkpoint_migration"), \
                mock.patch.object(workflow, "refuse_if_restoring"):
            record = service.checkpoint("Agent session base")
        self.assertEqual(record["label"], "Agent session base")
        self.assertFalse(self.doc.HasPendingTransaction, "the checkpoint was recorded under 'Dimension'")
        self.assertEqual(self.doc.UndoNames, [])
        self.assertEqual(self.app.getActiveTransaction()[0], "Dimension")

    def test_bug4407_a_read_leaves_the_modified_flag_as_it_was(self):
        from Gui.agent_session import LiveAgentSession

        agent = object.__new__(LiveAgentSession)
        agent.facade = types.SimpleNamespace(document=self.doc)
        agent._frame_import = lambda request, response: None

        def read(request):
            self.gui_doc.Modified = True   # whatever wrote during the read (a solve's FullyConstrained, a save hook)
            return types.SimpleNamespace(before_revision="r1", after_revision="r1")
        agent._execute_unguarded = read
        with mock.patch("Gui.agent_session.open_tool_panel", return_value=""):
            agent._execute_guarded(types.SimpleNamespace(mode="execute", operation_id="CAD.SKETCH.STATUS",
                                                         request_id="q"))
        self.assertFalse(self.gui_doc.Modified, "the read marked the document modified")

        def edit(request):
            self.gui_doc.Modified = True
            return types.SimpleNamespace(before_revision="r1", after_revision="r2")
        agent._execute_unguarded = edit
        with mock.patch("Gui.agent_session.open_tool_panel", return_value=""):
            agent._execute_guarded(types.SimpleNamespace(mode="execute", operation_id="CAD.SKETCH.CONSTRAINT.ADD",
                                                         request_id="e"))
        self.assertTrue(self.gui_doc.Modified, "an edit must still mark the document modified")


class FakeSheetDocument(FakeDocument):
    """A Spreadsheet document open beside the sketch's (R17-B sk5 / R18 PARTIAL): two earlier steps of its own."""
    Name = "shdoc2"

    def __init__(self, app):
        super().__init__(app)
        self.state = {"A1": 1.0}
        self.undo_stack = [("Set cell", {"A1": 0.0}), ("Set cell", {"A1": 0.5})]


class OtherDocumentTests(unittest.TestCase):
    """BUG-4397 (R18 PARTIAL): with Dimension armed and a Spreadsheet document open beside the sketch's, STATUS and
    the Esc after it leave every open document's undo list as it was, including a write the read causes in the other
    document (a spreadsheet cell bound to the sketch recomputing during the status solve)."""

    def setUp(self):
        from Gui import history_observer

        self.app = FakeApp()
        self.gui_docs = {"Doc": FakeGuiDocument(), "shdoc2": FakeGuiDocument()}
        gui = types.ModuleType("FoamGui")
        gui.Control = types.SimpleNamespace(activeDialog=lambda: False)
        gui.getDocument = self.gui_docs.get
        patcher = patch_modules({"FoamApp": self.app, "FoamGui": gui})
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(history_observer, "_INSTANCE", _History())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.doc = FakeDocument(self.app)
        self.sheet = FakeSheetDocument(self.app)
        solve = self.doc.sketch.solve

        def solve_and_recompute_the_sheet():
            self.sheet.write("A1", self.doc.state["Constraints"] * 1.0)
            return solve()
        self.doc.sketch.solve = solve_and_recompute_the_sheet
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        self.facade.register("CAD.SKETCH.STATUS", sketch_status_report)

    def undo_lists(self):
        return {d.Name: (list(d.UndoNames), d.RedoCount, d.HasPendingTransaction) for d in (self.doc, self.sheet)}

    def status_through_the_session(self):
        from Gui.agent_session import LiveAgentSession

        agent = object.__new__(LiveAgentSession)
        agent.facade = types.SimpleNamespace(document=self.doc)
        agent._dispatcher = types.SimpleNamespace(call=lambda callback: callback())
        agent._live_document = lambda: self.doc
        bridge = types.ModuleType("Gui.sketch_surface")

        def ensure(document):          # region view set-up after the request: a view-provider write in each document
            for each in (self.doc, self.sheet):
                each.write("RegionView", "initialised")
        bridge.ensure_document_region_displays = ensure

        def read():
            result = self.facade.execute(Command(
                command_id="CAD.SKETCH.STATUS", actor=Actor.AGENT, source=Source.API,
                expected_revision=self.graph.head, idempotency_key="s1", params={"sketch": "Sketch"}))
            self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
            return result
        with patch_modules({"Gui.sketch_surface": bridge}):
            return agent._dispatch(read)

    def test_bug4397_status_with_a_spreadsheet_document_open_changes_no_undo_list(self):
        self.app.setActiveTransaction("Dimension")            # the armed tool: its name active, nothing recorded
        before = self.undo_lists()
        self.status_through_the_session()
        self.assertEqual(self.undo_lists(), before, "STATUS changed an open document's undo list")
        self.assertEqual(self.app.getActiveTransaction()[0], "Dimension")
        self.app.closeActiveTransaction(True)                 # Esc
        self.assertEqual(self.undo_lists(), before, "the Esc after STATUS changed an open document's undo list")
        self.assertEqual(self.sheet.state["A1"], 8.0)         # the sheet's write happened, unrecorded


if __name__ == "__main__":
    unittest.main()
