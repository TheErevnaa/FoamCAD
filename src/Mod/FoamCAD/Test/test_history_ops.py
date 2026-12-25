# SPDX-License-Identifier: LGPL-2.1-or-later
"""DOC.HISTORY.UNDO/REDO, DOC.SAVE/SAVE_AS/REVERT, DOC.RECOMPUTE (MCP plan P3, ADR-MCP-002).

Plain CPython: a fake document with FoamCAD's undo-stack surface (UndoNames
and RedoNames newest first, HasPendingTransaction, undo/redo).
"""
from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, LifecycleState, Quantity, Source  # noqa: E402
from foamcad.facade import history  # noqa: E402
from foamcad.facade.dispatch import undo_label  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic.region import RegionTable  # noqa: E402

EDIT = "CAD.PRIMITIVE.CREATE"


class FakeDocument:
    """Objects plus a linear undo stack of whole states, named like FoamCAD's."""

    Name = "Doc"

    def __init__(self):
        self.objects: dict = {}
        self._undo: list = []      # (label, state) oldest first
        self._redo: list = []
        self._label = None
        self._before = None
        self.FileName = ""
        self.Label = "Doc"
        self.saved = None
        self.recomputes = 0

    # FoamCAD surface ------------------------------------------------------
    @property
    def Objects(self):
        return list(self.objects.values())

    @property
    def UndoNames(self):
        return [label for label, _ in reversed(self._undo)]

    @property
    def RedoNames(self):
        return [label for label, _ in reversed(self._redo)]

    @property
    def HasPendingTransaction(self):
        return self._label is not None and self._state() != self._before

    def getObject(self, name):
        return self.objects.get(name)

    def addObject(self, name):
        self.objects[name] = types.SimpleNamespace(Name=name, Label=name, State=[], PropertiesList=[], isDerivedFrom=lambda kind: False)

    def openTransaction(self, label):
        self._label, self._before = label, self._state()

    def commitTransaction(self):
        if self._label is not None and self._state() != self._before:
            self._undo.append((self._label, self._before))
            self._redo.clear()
        self._label = None

    def abortTransaction(self):
        if self._before is not None:
            self._load(self._before)
        self._label = None

    def undo(self):
        label, state = self._undo.pop()
        self._redo.append((label, self._state()))
        self._load(state)

    def redo(self):
        label, state = self._redo.pop()
        self._undo.append((label, self._state()))
        self._load(state)

    def recompute(self):
        self.recomputes += 1
        for obj in self.objects.values():
            obj.State = []

    def save(self):
        self.saved = self.FileName

    def saveAs(self, path):
        self.FileName, self.Label = path, Path(path).stem
        self.save()

    def restore(self):
        self._load(self.saved_state)
        self._undo.clear()
        self._redo.clear()

    # helpers ---------------------------------------------------------------
    def _state(self):
        return tuple(sorted(self.objects))

    def _load(self, state):
        self.objects = {n: types.SimpleNamespace(Name=n, State=[]) for n in state}

    def native_edit(self, label, name):
        self.openTransaction(label)
        self.addObject(name)
        self.commitTransaction()


class _Fixture(unittest.TestCase):
    def setUp(self):
        self.document = FakeDocument()
        self.graph = RevisionGraph(root_actor="user")
        self.journal = OperationJournal()
        self.facade = Facade(graph=self.graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(),
                             journal=self.journal, document=self.document)
        self.count = 0

        def create(ctx):
            self.count += 1
            self.document.addObject(f"Box{self.count}")

        self.facade.register(EDIT, create)
        from foamcad.prep.handlers import HANDLERS  # the session registers these
        for op in sorted(history.UNRECORDED):
            self.facade.register(op, HANDLERS[op])

    def _run(self, op, params=None, mode=ExecutionMode.EXECUTE, actor=Actor.AGENT):
        return self.facade.execute(Command(
            command_id=op, actor=actor, source=Source.API if actor is Actor.AGENT else Source.GUI,
            expected_revision=self.graph.head, idempotency_key=f"k{len(self.journal)}",
            params=params if params is not None else {}, mode=mode))

    def _edit(self):
        result = self._run(EDIT, {"kind": "box", "length": Quantity(10.0, "mm")})
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        return result.new_revision


class VolumeExtractUndoName(unittest.TestCase):
    def test_both_routes_name_the_step_alike(self):
        """M7 D-B029-5: the panel's step read "Extract Prepared", the agent's "Extract Internal"."""
        self.assertEqual(undo_label("CFD.EXTRACT_PREPARED"), "FoamCAD: Volume Extract")
        self.assertEqual(undo_label("CFD.EXTRACT_INTERNAL"), "FoamCAD: Volume Extract")

    def test_cfd_region_tools_use_their_ribbon_names(self):
        """M7 D-B030-3: "Baffle Define", "Overset Region" and "Cht Split" in the undo list."""
        self.assertEqual(undo_label("CFD.BAFFLE_DEFINE"), "FoamCAD: Baffle/Membrane")
        self.assertEqual(undo_label("CFD.OVERSET_REGION"), "FoamCAD: Overset Volume")
        self.assertEqual(undo_label("CFD.CHT_SPLIT"), "FoamCAD: CHT Contact")


class UndoRedoTests(_Fixture):
    def test_three_edits_undo_two_redo_one(self):
        revs = [self._edit() for _ in range(3)]
        label = undo_label(EDIT)
        self.assertEqual(self.document.UndoNames, [label] * 3)
        for expected in (revs[1], revs[0]):
            result = self._run(history.UNDO)
            self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
            self.assertEqual(result.new_revision, expected)
            self.assertEqual(self.graph.head, expected)
        self.assertEqual(sorted(self.document.objects), ["Box1"])
        result = self._run(history.REDO)
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        self.assertEqual(self.graph.head, revs[1])
        self.assertEqual(sorted(self.document.objects), ["Box1", "Box2"])
        self.assertEqual(len(self.document.UndoNames), 2)
        self.assertEqual(len(self.document.RedoNames), 1)
        artifact = result.artifacts[0].payload
        self.assertEqual(artifact["undo"], [label, label])

    def test_undo_refuses_a_native_edit_on_top(self):
        before = self._edit()
        self.document.native_edit("Move", "Native")
        result = self._run(history.UNDO)
        self.assertIs(result.status, LifecycleState.FAILED)
        self.assertIn("'Move'", result.message)
        self.assertIn("ADR-MCP-002", result.message)
        self.assertEqual(self.graph.head, before)
        self.assertIn("Native", self.document.objects)

    def test_undo_refuses_when_the_head_is_not_a_facade_step(self):
        self._edit()
        checkpoint = self.graph.branch(actor="human")      # what the history observer journals
        self.graph.commit(checkpoint.rev_id, advance_head=True)
        result = self._run(history.UNDO)
        self.assertIs(result.status, LifecycleState.FAILED)
        self.assertIn("not a FoamCAD operation", result.message)

    def test_undo_refuses_an_open_native_edit(self):
        self._edit()
        self.document.openTransaction("Drag")
        self.document.addObject("Half")
        result = self._run(history.UNDO)
        self.assertIs(result.status, LifecycleState.FAILED)
        self.assertIn("still open", result.message)

    def test_a_new_commit_drops_the_redo_list(self):
        self._edit()
        self._edit()
        self.assertIs(self._run(history.UNDO).status, LifecycleState.COMMITTED)
        self._edit()
        result = self._run(history.REDO)
        self.assertIs(result.status, LifecycleState.FAILED)
        self.assertIn("nothing was undone", result.message)

    def test_redo_refuses_after_a_native_redo_stack_change(self):
        self._edit()
        self._edit()
        self._run(history.UNDO)
        self.document.redo()            # native Redo; the observer would journal a checkpoint
        result = self._run(history.REDO)
        self.assertIs(result.status, LifecycleState.FAILED)
        self.assertIn("ADR-MCP-002", result.message)

    def test_dry_run_changes_nothing(self):
        rev = self._edit()
        result = self._run(history.UNDO, mode=ExecutionMode.DRY_RUN)
        self.assertIs(result.status, LifecycleState.PLANNED, result.message)
        self.assertEqual(self.graph.head, rev)
        self.assertEqual(len(self.document.UndoNames), 1)

    def test_undo_of_nothing_refuses(self):
        result = self._run(history.UNDO)
        self.assertIs(result.status, LifecycleState.FAILED)


class SaveRevertTests(_Fixture):
    def setUp(self):
        super().setUp()
        persist = mock.patch.object(history, "_persist", lambda facade: None)
        persist.start()
        self.addCleanup(persist.stop)
        self.folder = tempfile.mkdtemp()

    def test_save_needs_a_file_name(self):
        result = self._run(history.SAVE)
        self.assertIs(result.status, LifecycleState.FAILED)
        self.assertIn("SAVE_AS", result.message)

    def test_save_as_then_save_create_no_revision(self):
        head = self._edit()
        path = os.path.join(self.folder, "a.FCStd")
        result = self._run(history.SAVE_AS, {"path": path})
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        self.assertIsNone(result.new_revision)
        self.assertEqual(self.document.FileName, path)
        self.assertIs(self._run(history.SAVE).status, LifecycleState.COMMITTED)
        self.assertEqual(self.graph.head, head)

    def test_save_as_rules(self):
        self.assertIs(self._run(history.SAVE_AS, {"path": "relative.FCStd"}).status, LifecycleState.FAILED)
        self.assertIs(self._run(history.SAVE_AS, {"path": os.path.join(self.folder, "a.step")}).status,
                      LifecycleState.FAILED)
        existing = os.path.join(self.folder, "b.FCStd")
        Path(existing).write_bytes(b"")
        refused = self._run(history.SAVE_AS, {"path": existing})
        self.assertIn("overwrite", refused.message)
        self.assertIs(self._run(history.SAVE_AS, {"path": existing, "overwrite": True}).status,
                      LifecycleState.COMMITTED)

    def test_failed_save_as_keeps_the_old_name(self):
        self.document.FileName = "C:/old.FCStd"
        with mock.patch.object(FakeDocument, "save", side_effect=OSError("disk full")):
            result = self._run(history.SAVE_AS, {"path": os.path.join(self.folder, "c.FCStd")})
        self.assertIs(result.status, LifecycleState.FAILED)
        self.assertEqual(self.document.FileName, "C:/old.FCStd")

    def test_revert_needs_explicit_discard(self):
        path = os.path.join(self.folder, "r.FCStd")
        Path(path).write_bytes(b"")
        self.document.FileName = path
        result = self._run(history.REVERT, {"discard_unsaved": False})
        self.assertIs(result.status, LifecycleState.FAILED)
        self.assertIn("discard_unsaved", result.message)


class RecomputeTests(_Fixture):
    def test_recompute_with_nothing_touched_creates_no_revision(self):
        head = self._edit()
        result = self._run("DOC.RECOMPUTE")
        self.assertIn(result.status, (LifecycleState.COMMITTED, LifecycleState.PLANNED), result.message)
        self.assertEqual(self.graph.head, head)
        self.assertEqual(self.document.recomputes, 0)

    def test_recompute_recomputes_touched_objects(self):
        self._edit()
        self.document.objects["Box1"].State = ["Touched"]
        result = self._run("DOC.RECOMPUTE")
        self.assertNotEqual(result.status, LifecycleState.FAILED, result.message)
        self.assertEqual(self.document.recomputes, 1)

    def test_a_recompute_that_rebuilds_objects_is_no_undo_step_and_no_revision(self):
        # BUG-2260: the deferred recompute after a native command belongs to that command's one Undo step.
        head = self._edit()
        undo_before = list(self.document.UndoNames)
        opened = []
        original = self.document.openTransaction
        self.document.openTransaction = lambda label: (opened.append(label), original(label))[1]
        self.document.objects["Box1"].State = ["Touched"]
        result = self._run("DOC.RECOMPUTE")
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        self.assertEqual(self.document.recomputes, 1)
        self.assertEqual(opened, [])
        self.assertEqual(self.document.UndoNames, undo_before)
        self.assertEqual(self.graph.head, head)

    def test_history_ops_are_not_recorded_as_recipe_steps(self):
        self.assertTrue(history.FACADE_LEVEL <= history.UNRECORDED)
        self.assertIn("DOC.RECOMPUTE", history.UNRECORDED)


if __name__ == "__main__":
    unittest.main()
