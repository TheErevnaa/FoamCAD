# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2628: Remap Names and Check References read face signatures in the command, not on the GUI thread.

On the 2172-face pavilion the GUI read every face signature before submitting SEM.REMAP (3.3-3.8 s), and ran
SEMANTIC.REFERENCES.CHECK as an inline dry run (3.4-3.9 s). SEM.REMAP now reads the document's signatures itself when
`after` is absent, and the Check References panel executes CHECK (routed to a worker), which
`dispatch.READ_ONLY_OPERATIONS` keeps from adding a revision. Both give the same answer as before.
Plain CPython: the document's signatures are a stand-in for `dispatch.document_signatures`.
"""
from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, LifecycleState, Source  # noqa: E402
from foamcad.facade import dispatch  # noqa: E402
from foamcad.naming import register_all  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.semantic.region import GeometricSignature, SurfaceType  # noqa: E402

_GUI = Path(__file__).resolve().parents[1] / "Gui"


def _sig(x, area=10.0):
    return GeometricSignature(surface_type=SurfaceType.PLANE, area=area, centroid=(x, 0.0, 0.0), normal=(0, 0, 1))


#: The document's faces as `document_signatures` reads them: Face1 kept its place, Face2 moved.
LIVE = {"#Box.Face1": _sig(0.0), "#Box.Face2": _sig(5.0), "#Box.Face3": _sig(9.0, area=3.0)}


class _Facade(unittest.TestCase):
    def setUp(self):
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=self.regions, capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal())
        register_all(self.facade)
        try:
            from foamcad.naming.identity_handlers import register as register_identity  # noqa: PLC0415
        except ImportError:
            register_identity = None
        if register_identity is not None and "SEMANTIC.REFERENCES.CHECK" not in self.facade._handlers:
            register_identity(self.facade)
        self._keys = 0

    def run_command(self, command_id, mode=None, **params):
        self._keys += 1
        return self.facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI, expected_revision=self.graph.head,
            idempotency_key="b2628-%d" % self._keys, params=params, **({"mode": mode} if mode else {})))

    def named(self):
        with mock.patch.object(dispatch, "document_signatures", return_value=None):
            result = self.run_command("SEM.SURFACE.CREATE", name="Wall", members=["Box.Face1", "Box.Face2"])
        self.assertTrue(result.succeeded, result.message)
        return self.graph.head

    @staticmethod
    def payload(result, kind):
        return next((a.payload for a in result.artifacts if a.kind == kind), None)


class RemapReadsTheDocumentTests(_Facade):
    def test_absent_after_gives_the_report_of_the_documents_signatures(self):
        start = self.named()
        with mock.patch.object(dispatch, "document_signatures", return_value=dict(LIVE)):
            given = self.run_command("SEM.REMAP", mode=ExecutionMode.DRY_RUN, from_revision=str(start),
                                     after=dict(LIVE))
            read = self.run_command("SEM.REMAP", mode=ExecutionMode.DRY_RUN, from_revision=str(start))
        self.assertIsNotNone(self.payload(given, "reconciliation_report"), given.message)
        # the same report; only the id of the (dry-run) revision each run reconciled into differs
        read_report, given_report = (dict(self.payload(r, "reconciliation_report")) for r in (read, given))
        self.assertNotEqual(read_report.pop("to_revision"), given_report.pop("to_revision"))
        self.assertEqual(read_report, given_report)
        self.assertEqual(read.status, given.status)

    def test_absent_after_without_geometry_is_refused_as_before(self):
        start = self.named()
        with mock.patch.object(dispatch, "document_signatures", return_value=None):
            result = self.run_command("SEM.REMAP", from_revision=str(start))
        self.assertIsNot(result.status, LifecycleState.COMMITTED)
        self.assertIn("no readable face geometry", result.message)

    def test_the_gui_no_longer_reads_signatures_before_submitting(self):
        source = (_GUI / "commands_regions.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        remap = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "RemapNames")
        activated = next(n for n in remap.body if isinstance(n, ast.FunctionDef) and n.name == "Activated")
        self.assertNotIn("document_signatures", ast.unparse(activated))


class CheckIsAReadTests(_Facade):
    def test_executed_check_matches_the_dry_run_and_adds_no_revision(self):
        self.named()
        with mock.patch.object(dispatch, "document_signatures", return_value=dict(LIVE)):
            dry = self.run_command("SEMANTIC.REFERENCES.CHECK", mode=ExecutionMode.DRY_RUN)
            head = self.graph.head
            executed = self.run_command("SEMANTIC.REFERENCES.CHECK")
        self.assertIn("SEMANTIC.REFERENCES.CHECK", dispatch.READ_ONLY_OPERATIONS)
        self.assertIs(executed.status, LifecycleState.COMMITTED, executed.message)
        self.assertEqual(self.graph.head, head)
        self.assertIsNone(executed.new_revision)
        self.assertIsNotNone(self.payload(dry, "reference_identity"))
        self.assertEqual(self.payload(executed, "reference_identity"), self.payload(dry, "reference_identity"))

    def test_the_panel_executes_the_check(self):
        tree = ast.parse((_GUI / "identity_panel.py").read_text(encoding="utf-8"))
        run = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "run")
        calls = [ast.unparse(c) for c in ast.walk(run) if isinstance(c, ast.Call)
                 and ast.unparse(c.func) == "call"]
        self.assertEqual(calls, ["call(self._invoke, OP_CHECK, done)"])


if __name__ == "__main__":
    unittest.main()
