# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-086: no facade, session or checkpoint work on a document still being read.

FoamCAD pumps GUI events while it reads a file, so queued agent work used to run
against the half-read model: its checkpoint (saveCopy) stored empty shapes, no
element maps and every property Touched, and its mutation could not be rolled
back. Each entry point must refuse while ``document.Restoring`` is true, and the
refusal must be retryable once the load has finished.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent.errors import CadApiError, ErrorCode  # noqa: E402
from foamcad.agent.protocol import ApiRequest  # noqa: E402
from foamcad.agent.session import SessionService  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    EntityRef,
    Facade,
    LifecycleState,
    Quantity,
    Source,
)
from foamcad.facade.dispatch import document_restoring  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic.region import RegionTable  # noqa: E402


class _Document:
    """A FoamCAD document stand-in that counts what is done to it."""

    def __init__(self, restoring=True):
        self.Name = "Doc"
        self.Label = "Doc"
        self.FileName = ""
        self.Restoring = restoring
        self.HasPendingTransaction = False
        self.saved = []
        self.transactions = 0
        self.Objects = []

    def saveCopy(self, path):
        self.saved.append(path)
        Path(path).write_bytes(b"copy")

    def openTransaction(self, name=""):
        self.transactions += 1

    def commitTransaction(self):
        pass

    def abortTransaction(self):
        pass

    def recompute(self):
        pass


class _Facade:
    def __init__(self, document):
        self.document = document
        self.head = "r0"
        self.calls = 0

    def execute(self, command):  # pragma: no cover - must never be reached here
        self.calls += 1
        raise AssertionError("facade.execute reached on a restoring document")


class TestFacadeRefusesRestoringDocument(unittest.TestCase):
    def setUp(self):
        self.document = _Document(restoring=True)
        self.graph = RevisionGraph(root_actor="user")
        self.journal = OperationJournal()
        self.facade = Facade(graph=self.graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(),
                             journal=self.journal, document=self.document)
        self.calls = []

        def handler(ctx):
            self.calls.append(ctx.command.command_id)
            ctx.created.append(EntityRef("object", "Box"))

        self.facade.register("CAD.PRIMITIVE.CREATE", handler)

    def _command(self):
        return Command(command_id="CAD.PRIMITIVE.CREATE", actor=Actor.AGENT,
                       source=Source.API, expected_revision=self.graph.head,
                       idempotency_key="same-key",
                       params={"kind": "box", "length": Quantity(10.0, "mm")})

    def test_execute_is_refused_without_running_the_handler(self):
        head = self.graph.head
        result = self.facade.execute(self._command())
        self.assertIs(result.status, LifecycleState.FAILED)
        self.assertIn("still opening", result.message)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.graph.head, head)
        self.assertEqual(self.document.transactions, 0)

    def test_refusal_is_not_replayed_once_the_document_has_loaded(self):
        self.facade.execute(self._command())
        self.document.Restoring = False
        result = self.facade.execute(self._command())
        self.assertNotIn("idempotent replay", result.message)
        self.assertEqual(self.calls, ["CAD.PRIMITIVE.CREATE"])
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)

    def test_document_restoring_reads_the_flag(self):
        self.assertTrue(document_restoring(self.document))
        self.assertFalse(document_restoring(None))
        self.assertFalse(document_restoring(object()))


class TestSessionRefusesRestoringDocument(unittest.TestCase):
    def setUp(self):
        self.document = _Document(restoring=True)
        self.facade = _Facade(self.document)
        self.service = SessionService(self.facade, owner_mode="live_gui")
        self.service.set_owner_dispatcher(lambda callback: callback())

    def _assert_busy(self, call):
        with self.assertRaises(CadApiError) as caught:
            call()
        self.assertEqual(caught.exception.code, ErrorCode.BUSY_DOCUMENT)
        self.assertTrue(caught.exception.retryable)
        self.assertIn("still opening", str(caught.exception))

    def test_execute_is_refused_before_the_recorder_checkpoint(self):
        with patch.object(SessionService, "_session_recorder",
                          side_effect=AssertionError("recorder reached")) as recorder:
            response = self.service.execute_command(ApiRequest(
                operation_id="CAD.PRIMITIVE.CREATE",
                params={"kind": "box", "length": Quantity(10.0, "mm")}, request_id="r-1"))
        self.assertFalse(response.ok)
        self.assertEqual(response.errors[0]["code"], ErrorCode.BUSY_DOCUMENT.value)
        self.assertTrue(response.errors[0]["retryable"])
        recorder.assert_not_called()
        self.assertEqual(self.facade.calls, 0)
        self.assertEqual(self.document.saved, [])

    def test_reads_and_workflow_calls_are_refused(self):
        with patch("foamcad.agent.session.inspect_document",
                   side_effect=AssertionError("inspected")):
            self._assert_busy(self.service.inspect)
        self._assert_busy(lambda: self.service.query({"kind": "bodies"}))
        self._assert_busy(lambda: self.service.workflow_call("checkpoint", {"label": "x"}))
        self.assertEqual(self.document.saved, [])

    def test_status_reports_restoring(self):
        self.assertTrue(self.service.status()["restoring"])
        self.document.Restoring = False
        self.assertFalse(self.service.status()["restoring"])


class TestCheckpointsRefuseRestoringDocument(unittest.TestCase):
    def test_workflow_checkpoint_does_not_save_a_copy(self):
        # Imported here, with the module under test: other suites reload foamcad.
        from foamcad.agent.workflow import WorkflowService
        from foamcad.facade.dispatch import DocumentRestoring

        document = _Document(restoring=True)
        with tempfile.TemporaryDirectory() as directory:
            service = WorkflowService(_Facade(document), directory)
            with self.assertRaises(DocumentRestoring):
                service.checkpoint("Agent session base")
            self.assertEqual(document.saved, [])
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_recovery_checkpoint_does_not_save_a_copy(self):
        from foamcad.facade.dispatch import DocumentRestoring
        from foamcad.release.recovery_store import RecoveryStore

        document = _Document(restoring=True)
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(DocumentRestoring):
                RecoveryStore(directory).checkpoint(document, reason="autosave")
            self.assertEqual(document.saved, [])
            self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
